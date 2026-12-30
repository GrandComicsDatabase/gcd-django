"""
The issue list of a My Comics collection runs as many queries for many
items as for few, for its owner and for a visitor of a public collection,
and still shows the first cover of each issue and its full name with the
publisher code and the variant name. Its filter offers the publishers of
the items.
"""
import importlib
import re

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.models.cover import Cover
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.stddata.models import Country, Language

NOTICE = 'These issues of the collection were deleted from the GCD:'


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def mycomics_site():
    """All the pages of My Comics exist only with MYCOMICS = True."""
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield
    _reload_urls()


@pytest.fixture
def site(db, mycomics_site):
    """
    The owner of a collection, with 100 items on a page, and what the
    issues of the collection share: country, language, publisher, the
    type 1 of the publisher codes and another type.
    """
    country = Country.objects.get_or_create(
      id=933, defaults={'code': 'n3', 'name': 'Testland P'})[0]
    language = Language.objects.get_or_create(
      id=933, defaults={'code': 'n3', 'name': 'Testish P'})[0]
    user = User.objects.create_user('some.owner')
    Indexer.objects.create(user=user, country=country, items_per_page=100)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='A Scale'),
      default_language=language)
    return {
      'owner': user, 'country': country, 'language': language,
      'collection': user.collector.default_have_collection,
      'publisher': Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990),
      'code_type': CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Test Code'})[0],
      'other_type': CodeNumberType.objects.get_or_create(
        id=2, defaults={'name': 'Other Code'})[0],
      'batches': 0}


def _add_batch(site):
    """
    Adds to the collection one issue of each kind that the list shows in
    its own way, in a new comics series and a new series that is no comics
    publication, and returns them by kind:
    - plain: two covers, the one shown first created last;
    - one_code: one active type 1 code, besides a deleted type 1 code and
      an active code of another type, and a cover;
    - two_codes: two active type 1 codes;
    - named: a variant of plain with a name and its own cover;
    - unnamed: a variant of one_code with no name and the cover of its
      base issue;
    - limited: a cover that may only be shown small;
    - deleted_cover: only a deleted cover;
    - no_comics: an issue of the other series, not indexed, so it cannot
      have a cover;
    - deleted: a deleted issue with one active type 1 code;
    - deleted_unnamed: a deleted variant of one_code with no name.
    """
    site['batches'] += 1
    n = site['batches']
    shared = {'year_began': 1990, 'country': site['country'],
              'language': site['language'], 'publisher': site['publisher'],
              'publication_dates': '1990'}
    comics = Series.objects.create(
      name='Comics %d' % n, sort_name='Comics %d' % n,
      is_comics_publication=True, **shared)
    other = Series.objects.create(
      name='Other %d' % n, sort_name='Other %d' % n,
      is_comics_publication=False, **shared)
    issues = {}

    def issue(kind, number, series=comics, **fields):
        """Creates the issue of a kind and adds it to the collection."""
        issues[kind] = Issue.objects.create(
          number=number, series=series, sort_code=len(issues) + 1,
          publication_date='1990', key_date='1990-01-00', **fields)
        CollectionItem.objects.create(issue=issues[kind]).collections.add(
          site['collection'])
        return issues[kind]

    def code(issue, number, number_type=site['code_type'], deleted=False):
        """Gives the issue a publisher code."""
        PublisherCodeNumber.objects.create(
          issue=issue, number=number, number_type=number_type,
          deleted=deleted)

    Cover.objects.create(issue=issue('plain', '1'), position=0)
    Cover.objects.create(issue=issues['plain'], position=-1)
    code(issue('one_code', '2'), 'A-%d' % n)
    code(issues['one_code'], 'D-%d' % n, deleted=True)
    code(issues['one_code'], 'O-%d' % n, number_type=site['other_type'])
    Cover.objects.create(issue=issues['one_code'])
    code(issue('two_codes', '3'), 'B-%d' % n)
    code(issues['two_codes'], 'C-%d' % n)
    Cover.objects.create(issue=issue(
      'named', '1', variant_of=issues['plain'],
      variant_name='Variant %d' % n, variant_cover_status=3))
    issue('unnamed', '2', variant_of=issues['one_code'],
          variant_cover_status=1)
    Cover.objects.create(issue=issue('limited', '4'), limit_display=True)
    Cover.objects.create(issue=issue('deleted_cover', '5'), deleted=True)
    issue('no_comics', '1', series=other)
    code(issue('deleted', '6', deleted=True), 'E-%d' % n)
    issue('deleted_unnamed', '2', variant_of=issues['one_code'],
          variant_cover_status=1, deleted=True)
    return issues


def _get(client, site, user, query=''):
    """
    The response of the issue list, with the query string of its filter,
    and the number of its queries.
    """
    if user:
        client.force_login(user)
    url = reverse('view_collection',
                  kwargs={'collection_id': site['collection'].id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url + query)
    assert response.status_code == 200
    return response, len(queries)


@pytest.mark.parametrize('owner', [True, False])
def test_queries_do_not_grow_with_the_items(client, site, owner):
    """
    The list of two batches of items runs as many queries as the list of
    one, for the owner and for a visitor of the public collection; the
    deleted issues of the notice are counted in too.
    """
    site['collection'].public = True
    site['collection'].save()
    user = site['owner'] if owner else None
    _add_batch(site)
    # The first request fills the caches of the process.
    _get(client, site, user)
    response, few = _get(client, site, user)
    assert len(response.context['table'].page.object_list) == 10

    _add_batch(site)
    response, many = _get(client, site, user)

    assert len(response.context['table'].page.object_list) == 20
    assert len(response.context['deleted_items']) == 4
    assert many == few


@override_settings(FAKE_IMAGES=False)
def test_rows_show_the_first_cover_and_the_full_name(client, site):
    """
    Each row shows the first active cover of its issue, or of the base
    issue for a variant with the base cover, small when it may only be
    shown small, and the image of a missing cover or of an issue that
    cannot have one; the name carries the type 1 publisher code when the
    issue has exactly one active, and the name of a variant.
    """
    issues = _add_batch(site)
    response, _ = _get(client, site, site['owner'])
    page = response.content.decode()
    rows = {}
    for kind, issue in issues.items():
        url = reverse('view_item', kwargs={
          'item_id': issue.collectionitem_set.get().id,
          'collection_id': site['collection'].id})
        start = page.index('<a href="%s">' % url)
        rows[kind] = page[start:page.index('</button>', start)]

    def shown(kind):
        """The id of the cover in the row of an issue of that kind."""
        cover = rows[kind].split('.jpg', 1)[0].rsplit('/', 1)[1]
        return int(cover)

    first = Cover.objects.get(issue=issues['plain'], position=-1)
    assert shown('plain') == first.id
    assert shown('named') == issues['named'].cover_set.get().id
    assert shown('one_code') == issues['one_code'].cover_set.get().id
    assert shown('unnamed') == issues['one_code'].cover_set.get().id
    assert '/w100/%d.jpg' % issues['limited'].cover_set.get().id \
        in rows['limited']
    assert 'img/nocover_medium.png' in rows['deleted_cover']
    assert 'img/noupload_medium.png' in rows['no_comics']

    series = 'Comics 1 (Test Publisher, 1990 series)'
    names = {'plain': series + ' #1',
             'one_code': series + ' #2 (A-1)',
             'two_codes': series + ' #3',
             'named': series + ' #1 [Variant 1]',
             'unnamed': series + ' #2 [unnamed variant]',
             'no_comics': 'Other 1 (Test Publisher, 1990 series) #1'}
    for kind, name in names.items():
        # the alt text of a cover image and the box, the link, the question
        with_image = kind not in ('two_codes', 'no_comics')
        assert rows[kind].count(name + '"') == 1 + with_image, kind
        assert rows[kind].count(name + '</a>') == 1, kind
        assert rows[kind].count(name + '&lt;/b&gt;') == 1, kind

    notice = page[page.index(NOTICE):]
    notice = notice[:notice.index('</div>')]
    assert series + ' #6 (E-1)</a>' in notice
    assert series + ' #2 [unnamed variant]</a>' in notice


def test_publisher_filter_offers_and_shows_the_publishers_of_the_items(
        client, site):
    """
    The publisher filter offers each publisher of the items once, by name,
    and no publisher without an item in the collection; with one chosen,
    the list shows all the items of its series and no other item.
    """
    def publisher(name, **fields):
        """Creates a publisher."""
        return Publisher.objects.create(
          name=name, sort_name=name, country=site['country'],
          year_began=1990, **fields)

    def item(publisher, **fields):
        """Adds an issue of a new series of the publisher."""
        series = Series.objects.create(
          name='A Series', sort_name='A Series', year_began=1990,
          country=site['country'], language=site['language'],
          publisher=publisher, publication_dates='1990', **fields)
        added = CollectionItem.objects.create(issue=Issue.objects.create(
          number='1', series=series, sort_code=1, publication_date='1990',
          key_date='1990-01-00'))
        added.collections.add(site['collection'])
        return added

    second, first = publisher('Publisher B'), publisher('Publisher A')
    # A series of the collection has the id of a publisher that is not in
    # it: only the id of the publisher of a series may count.
    outside = publisher('Publisher C', id=933001)
    items = [item(first), item(second), item(first, id=outside.id)]

    def shown(query):
        """The items in the list and the options of the filter."""
        response, _ = _get(client, site, site['owner'], query)
        page = response.content.decode()
        select = page[page.index('<select name="publisher"'):]
        options = re.findall(r'<option value="(\d+)"( selected)?>([^<]*)<',
                             select[:select.index('</select>')])
        # the links of a filtered page keep its query, for the way back
        links = [each for each in items if '<a href="%s%s">' % (reverse(
          'view_item', kwargs={'item_id': each.id, 'collection_id':
                               site['collection'].id}), query) in page]
        return links, [(int(value), name, bool(selected))
                       for value, selected, name in options]

    assert shown('') == (items, [(first.id, 'Publisher A', False),
                                 (second.id, 'Publisher B', False)])
    assert shown('?publisher=%d' % first.id) == (
      [items[0], items[2]], [(first.id, 'Publisher A', True),
                             (second.id, 'Publisher B', False)])
    assert shown('?publisher=%d' % second.id) == (
      [items[1]], [(first.id, 'Publisher A', False),
                   (second.id, 'Publisher B', True)])
