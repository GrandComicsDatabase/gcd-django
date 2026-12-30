# -*- coding: utf-8 -*-
"""
The links that open the same list by another date, for another user or on
the other site: the box to my.comics.org and www.comics.org of the on-sale
lists, "Show issues by ..." and "Show covers by ..." of a publisher, and
the switch between all and my covers or changes of a day.

The tests take the address of each link from the page, as a browser reads
it, open it, and read which rows the other list shows and in which order.
"""

import re
from datetime import date, datetime, timezone
from html import escape
from html.parser import HTMLParser
from runpy import run_path
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import include, path, reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import (Collection, CollectionItem, Collector,
                                  ConditionGradeScale)
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, CoverRevision,
                            PublisherRevision)
from apps.stddata.models import Country, Language

# apps.mycomics.urls has the pages of my.comics.org only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]

WWW, MY = 'www.comics.org', 'my.comics.org'

# ISO week 11 of 2025 runs from Monday 10 March to Sunday 16 March.
WEEK = {'year': 2025, 'week': 11}
MONTH = {'year': 2025, 'month': 3}
ON_SALE = [('on_sale_weekly', WEEK), ('on_sale_weekly_no_variant', WEEK),
           ('on_sale_monthly', MONTH), ('on_sale_monthly_no_variant', MONTH)]
ON_SALE_TODAY = ['on_sale_this_week', 'on_sale_this_week_no_variant',
                 'on_sale_this_month', 'on_sale_this_month_no_variant']

DAY = '2020-05-04'
NOON = datetime(2020, 5, 4, 12, tzinfo=timezone.utc)

# Each list of a publisher and the one that its link opens.
PUBLISHER = [('publisher_monthly_%s_%s' % (kind, start),
              'publisher_monthly_%s_%s' % (kind, end))
             for kind in ('issues', 'covers')
             for start, end in (('on_sale', 'pub_date'),
                                ('pub_date', 'on_sale'))]
COVERS = [('covers_by_date', 'my_covers_by_date'),
          ('my_covers_by_date', 'covers_by_date')]
CHANGES = [('changes_by_date', 'my_changes_by_date'),
           ('my_changes_by_date', 'changes_by_date')]

# A value with the characters that end an address, an attribute or a tag.
ODD = 'a&b"c\'<i>d e'


class Links(HTMLParser):
    """The links of a page: their address as written, and their text."""

    def __init__(self, response):
        """Read the page of the response, which must answer 200."""
        super().__init__()
        assert response.status_code == 200
        self.found = []
        self._open = None
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        """Open a link."""
        if tag == 'a':
            self._open = [self.get_starttag_text(), dict(attrs).get('href'),
                          '']

    def handle_data(self, data):
        """Add the text to the link that is open."""
        if self._open:
            self._open[2] += data

    def handle_endtag(self, tag):
        """Close the link."""
        if tag == 'a' and self._open:
            self.found.append(self._open)
            self._open = None


def link(response, words):
    """
    Return the address behind the one link whose text has these words, as
    a browser reads it. In the page every "&" of it must be escaped.
    """
    found = [entry for entry in Links(response).found
             if re.search(words, entry[2])]
    assert len(found) == 1, words
    tag, href, _ = found[0]
    assert escape(href) in tag
    return href


def query(address):
    """Return the names and values of the query of an address, in order."""
    return parse_qsl(urlsplit(address).query, keep_blank_values=True)


def ids(response, kind='issue'):
    """Return the ids of the issues or publishers listed, in page order."""
    assert response.status_code == 200
    return list(dict.fromkeys(
      int(found) for found in re.findall(
        r'href="/%s/(\d+)/' % kind, response.content.decode())))


@pytest.fixture
def places(db):
    """Three countries, three languages and three publishers."""
    countries = [Country.objects.create(code='q%d' % i,
                                        name='Testland %d' % i)
                 for i in range(3)]
    return {
      'country': countries,
      'language': [Language.objects.create(code='q%d' % i,
                                           name='Testish %d' % i)
                   for i in range(3)],
      'publisher': [Publisher.objects.create(
                      name='Test Publisher %d' % i,
                      sort_name='Test Publisher %d' % i, year_began=1960,
                      country=countries[i]) for i in range(3)]}


@pytest.fixture
def issues(places):
    """
    Issues on sale on 12 March 2025, by the name of their series.

    The filter chosen() leaves Alpha and Beta: of the others each one has
    one value that the filter does not name.
    """
    made = {}
    for name, country, language, publisher in (
            ('Gamma', 2, 0, 0), ('Beta', 1, 1, 1), ('Delta', 0, 2, 0),
            ('Alpha', 0, 0, 0), ('Epsilon', 0, 0, 2)):
        series = Series.objects.create(
          name=name, sort_name=name, year_began=2025,
          publication_dates='2025', is_comics_publication=True,
          has_gallery=True, country=places['country'][country],
          language=places['language'][language],
          publisher=places['publisher'][publisher])
        made[name] = Issue.objects.create(
          series=series, number='1', sort_code=1, on_sale_date='2025-03-12',
          publication_date='March 2025', key_date='2025-03-00')
    made['Variant'] = Issue.objects.create(
      series=made['Beta'].series, number='1', sort_code=2,
      variant_of=made['Beta'], variant_name='Some Variant',
      on_sale_date='2025-03-12', publication_date='March 2025',
      key_date='2025-03-00')
    return made


@pytest.fixture
def user(client, places):
    """A signed-in indexer who has changes and two collections."""
    User.objects.get_or_create(username=django_settings.ANON_USER_NAME)
    user = User.objects.create_user('some_indexer')
    Indexer.objects.create(user=user, country=places['country'][0], imps=1)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='A Scale'),
      default_language=places['language'][0])
    client.force_login(user)
    return user


def chosen(places, sort):
    """Return a filter with two values of each field, and an order."""
    return [(field, str(place.id)) for field, two in places.items()
            for place in two[:2]] + [('sort', sort)]


def on_site(settings, site):
    """Serve the next pages as this site does."""
    settings.MYCOMICS = site == MY
    settings.ROOT_URLCONF = __name__ if site == MY else 'urls'


def other_site(client, settings, site, address):
    """
    Open a list on a site and click the box to the other site. Return the
    address of the box, and the page that the other site shows there.
    """
    on_site(settings, site)
    other = WWW if site == MY else MY
    href = link(client.get(address), 'on-sale list at %s' % other)
    parts = urlsplit(href)
    assert (parts.scheme, parts.netloc) == ('https', other)
    assert parts.path == urlsplit(address).path
    on_site(settings, other)
    return href, client.get(href[len('https://' + other):])


def names(issues, order, variants=True):
    """Return the ids of these issues, without the variant if asked."""
    return [issues[name].id for name in order
            if variants or name != 'Variant']


# The orders of the issues that chosen() leaves.
SORTED = {'issue': ['Alpha', 'Beta', 'Variant'],
          '-issue': ['Variant', 'Beta', 'Alpha']}


@pytest.mark.parametrize('signed_in', [False, True])
@pytest.mark.parametrize('site', [WWW, MY])
@pytest.mark.parametrize('sort', SORTED)
@pytest.mark.parametrize('route, kwargs', ON_SALE)
def test_the_box_opens_the_filtered_list_on_the_other_site(
        client, settings, request, places, issues, route, kwargs, sort, site,
        signed_in):
    """
    The other site lists the same issues in the same order. Signed in, on
    my.comics.org these are the issues that come checked.
    """
    if signed_in:
        request.getfixturevalue('user')
    pairs = chosen(places, sort)
    href, page = other_site(
      client, settings, site,
      reverse(route, kwargs=kwargs) + '?' + urlencode(pairs))
    assert query(href) == pairs
    expected = names(issues, SORTED[sort], 'no_variant' not in route)
    assert ids(page) == expected
    checked = re.findall(r'value="issue_(\d+)"[^>]* checked>',
                         page.content.decode())
    assert [int(found) for found in checked] == (
      expected if signed_in and site == WWW else [])


@pytest.mark.parametrize('site', [WWW, MY])
@pytest.mark.parametrize('route', ON_SALE_TODAY)
def test_the_box_keeps_the_filters_of_a_list_without_a_date(
        client, settings, places, issues, route, site):
    """The lists of this week and this month have no date in the address."""
    Issue.objects.update(on_sale_date=date.today().isoformat())
    pairs = chosen(places, '-issue')
    href, page = other_site(client, settings, site,
                            reverse(route) + '?' + urlencode(pairs))
    assert query(href) == pairs
    assert ids(page) == names(issues, SORTED['-issue'],
                              'no_variant' not in route)


@pytest.mark.parametrize('route, kwargs', ON_SALE)
def test_the_box_leaves_the_collection_on_my_comics_org(
        client, settings, places, issues, user, route, kwargs):
    """www.comics.org has no such filter; the other filters go along."""
    collection = Collection.objects.filter(collector=user.collector).first()
    CollectionItem.objects.create(
      issue=issues['Alpha']).collections.add(collection)
    pairs = chosen(places, '-issue')
    address = '%s?%s' % (
      reverse(route, kwargs=kwargs),
      urlencode([('collection', collection.id)] + pairs))
    on_site(settings, MY)
    assert ids(client.get(address)) == [issues['Alpha'].id]
    href, page = other_site(client, settings, MY, address)
    assert query(href) == pairs
    assert ids(page) == names(issues, SORTED['-issue'],
                              'no_variant' not in route)


@pytest.fixture
def monthly(places):
    """
    Three issues of a publisher with their covers. The numbers, the on-sale
    dates and the publication dates give three different orders.
    """
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1960,
      publication_dates='1960', is_comics_publication=True,
      has_gallery=True, country=places['country'][0],
      language=places['language'][0], publisher=places['publisher'][0])
    made = []
    for number, day, month in ((1, 20, 6), (2, 4, 7), (3, 11, 5)):
        made.append(Issue.objects.create(
          series=series, number=str(number), sort_code=number,
          on_sale_date='1965-05-%02d' % day,
          publication_date=date(1965, month, 1).strftime('%B %Y'),
          key_date='1965-%02d-00' % month))
        Cover.objects.create(issue=made[-1], last_upload=NOON)
    return made


def publisher_url(route, places):
    """Return the address of a list of the publisher for May 1965."""
    return reverse(route, kwargs={
      'publisher_id': places['publisher'][0].id, 'year': 1965, 'month': 5})


@pytest.mark.parametrize('view', [[], [('display', 'grid')]])
@pytest.mark.parametrize('sort', ['issue', '-issue'])
@pytest.mark.parametrize('start, end', PUBLISHER)
def test_the_other_date_of_a_publisher_keeps_order_and_view(
        client, places, monthly, start, end, sort, view):
    """The issues stay in the order and in the view that the reader chose."""
    pairs = [('sort', sort)] + view
    href = link(client.get(publisher_url(start, places) + '?' +
                           urlencode(pairs)),
                '^(on-sale|publication) date$')
    assert urlsplit(href).path == publisher_url(end, places)
    assert query(href) == pairs
    page = client.get(href)
    numbers = [issue.id for issue in monthly]
    assert ids(page) == (numbers if sort == 'issue' else numbers[::-1])
    # The lists of covers have only the grid.
    templates = {template.name for template in page.templates}
    assert ('gcd/bits/tw_sortable_grid.html' in templates) == (
      bool(view) or 'covers' in end)


def approved(user, kind):
    """Return a change of this kind that was approved on the day."""
    changeset = Changeset.objects.create(
      indexer=user, approver=user, state=states.APPROVED,
      change_type=CTYPES[kind])
    comment = changeset.comments.create(
      commenter=user, text='', old_state=states.REVIEWING,
      new_state=states.APPROVED)
    changeset.comments.filter(id=comment.id).update(created=NOON)
    Changeset.objects.filter(id=changeset.id).update(modified=NOON)
    return changeset


@pytest.fixture
def uploads(places, issues, user):
    """
    A cover of each issue, uploaded by the user on the day, and one more
    in Alpha that another user uploaded.
    """
    del issues['Variant']
    other = User.objects.create_user('other_indexer')
    issues['Other'] = Issue.objects.create(
      series=issues['Alpha'].series, number='2', sort_code=2,
      publication_date='April 2025', key_date='2025-04-00')
    for name, issue in issues.items():
        cover = Cover.objects.create(issue=issue, last_upload=NOON)
        CoverRevision.objects.create(
          changeset=approved(other if name == 'Other' else user, 'cover'),
          cover=cover, issue=issue, committed=True)
    return issues


def day_url(route):
    """Return the address of a list of the day."""
    return reverse(route, kwargs={'show_date': DAY})


@pytest.mark.parametrize('sort', ['issue', '-issue'])
@pytest.mark.parametrize('start, end', COVERS)
def test_the_switch_of_the_covers_keeps_filters_and_order(
        client, places, uploads, start, end, sort):
    """The other list shows only the covers that the filter leaves."""
    pairs = chosen(places, sort)
    href = link(client.get(day_url(start) + '?' + urlencode(pairs)),
                'uploaded covers$')
    assert urlsplit(href).path == day_url(end)
    assert query(href) == pairs
    order = ['Alpha', 'Beta'] if 'my_' in end else ['Alpha', 'Other', 'Beta']
    if sort == '-issue':
        order.reverse()
    assert ids(client.get(href)) == names(uploads, order)


@pytest.fixture
def changes(places, user):
    """Two publishers changed by the user, a third by another user."""
    other = User.objects.create_user('other_indexer')
    for publisher, who in zip(places['publisher'], (user, user, other)):
        PublisherRevision.objects.create(
          changeset=approved(who, 'publisher'), publisher=publisher,
          name=publisher.name, country=publisher.country, committed=True)
    return places['publisher']


@pytest.mark.parametrize('sort', ['name', '-name'])
@pytest.mark.parametrize('start, end', CHANGES)
def test_the_switch_of_the_changes_keeps_the_order(client, changes, start,
                                                   end, sort):
    """The tables of the other list are in the same order."""
    href = link(client.get(day_url(start) + '?sort=' + sort),
                '(my|all) changes$')
    assert urlsplit(href).path == day_url(end)
    assert query(href) == [('sort', sort)]
    listed = [publisher.id for publisher in changes]
    if 'my_' in end:
        listed.pop()
    if sort == '-name':
        listed.reverse()
    assert ids(client.get(href), 'publisher') == listed


# Every list with such a link, and the words of the link.
EVERY = ([(route, 'on-sale list at') for route, _ in ON_SALE] +
         [(start, '^(on-sale|publication) date$') for start, _ in PUBLISHER] +
         [(start, 'uploaded covers$') for start, _ in COVERS] +
         [(start, '(my|all) changes$') for start, _ in CHANGES])


def first_link(client, places, route, words, pairs):
    """Return the address of the link on this list opened with a query."""
    if route.startswith('on_sale'):
        address = reverse(route, kwargs=dict(ON_SALE)[route])
    elif route.startswith('publisher'):
        address = publisher_url(route, places)
    else:
        address = day_url(route)
    if pairs:
        address += '?' + urlencode(pairs)
    return link(client.get(address), words)


@pytest.mark.parametrize('route, words', EVERY)
def test_the_page_number_stays_behind(client, places, issues, user, route,
                                      words):
    """The other list has other pages, so it opens on its first one."""
    href = first_link(client, places, route, words,
                      [('page', '1'), ('sort', '-issue')])
    assert query(href) == [('sort', '-issue')]


@pytest.mark.parametrize('route, words', EVERY)
def test_a_value_with_special_characters_stays_one_value(
        client, places, issues, user, route, words):
    """It reaches the other list as it is and ends no attribute or tag."""
    pairs = [('sort', ODD), ('display', 'list')]
    href = first_link(client, places, route, words, pairs)
    assert query(href) == pairs


@pytest.mark.parametrize('route, words', EVERY)
def test_a_list_without_a_query_gives_a_plain_address(
        client, places, issues, user, route, words):
    """Nothing chosen: the address of the other list ends with its date."""
    assert '?' not in first_link(client, places, route, words, [])
