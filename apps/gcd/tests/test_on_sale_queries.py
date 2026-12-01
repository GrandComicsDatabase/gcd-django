# -*- coding: utf-8 -*-
"""
The weekly and monthly on-sale lists run as many queries for a page of many
issues as for a page of few, and still show the cover, the publisher, the
code number, the cover credits and the longest comic story of each row.
"""
import re
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CreditType, Issue, Publisher, Series, Story,
                             StoryCredit, StoryType)
from apps.gcd.models.cover import Cover
from apps.gcd.models.creator import (Creator, CreatorNameDetail,
                                     CreatorSignature, NameType, NAME_TYPES)
from apps.gcd.models.image import Image
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.indexer.models import Indexer
from apps.stddata.models import Country, Date, Language, Script

PAGES = [('on_sale_weekly', {'year': 2020, 'week': 10}),
         ('on_sale_monthly', {'year': 2020, 'month': 3})]


@pytest.fixture
def catalog(db):
    """Return what the issues of the lists share."""
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Q'})[0]
    language = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Q'})[0]
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name='Some Writer', sort_name='Writer, Some',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    name = CreatorNameDetail.objects.create(
        name='Some Writer', creator=creator, in_script=script,
        is_official_name=True,
        type=NameType.objects.create(type='Test Name Type'))
    artist = Creator.objects.create(
        gcd_official_name='Other Artist', sort_name='Artist, Other',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    signature = CreatorSignature.objects.create(
        name='Other Signature', creator=artist, notes='')
    Image.objects.create(
        content_type=ContentType.objects.get_for_model(signature),
        object_id=signature.id, type_id=7, image_file='')
    CreatorNameDetail.objects.create(
        name='Other Artist', creator=artist, in_script=script,
        is_official_name=True, type=name.type)
    return {
      'country': country, 'language': language, 'name': name,
      'artist': artist.creator_names.get(),
      'alias': CreatorNameDetail.objects.create(
        name='Other Alias', creator=artist, is_official_name=False,
        type=name.type, in_script=Script.objects.get_or_create(
          code='Cyrl', defaults={'number': 220, 'name': 'Cyrillic'})[0]),
      'signature': signature,
      'publisher': Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1950),
      'credit_type': CreditType.objects.get_or_create(
        id=1, defaults={'name': 'script', 'sort_code': 1})[0],
      'pencils': CreditType.objects.get_or_create(
        id=2, defaults={'name': 'pencils', 'sort_code': 10})[0],
      'inks': CreditType.objects.get_or_create(
        id=3, defaults={'name': 'inks', 'sort_code': 20})[0],
      'code_type': CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Test Code'})[0],
      'cover': StoryType.objects.get(id=6),
      'comic_story': StoryType.objects.get(id=19)}


def _story(catalog, issue, number, kind, pages):
    """
    Create a sequence of the issue and return it, with a script credit,
    an uncredited pencils credit under a name in another script than the
    official one, and a signed inks credit whose signature has a scan.
    A cover has the letters 'typeset' and no letters credit.
    """
    story = Story.objects.create(
        issue=issue, sequence_number=number, type=catalog[kind],
        page_count=Decimal(pages),
        letters='typeset' if kind == 'cover' else '',
        title='Story %s %d' % (issue.number, number))
    StoryCredit.objects.create(creator=catalog['name'], story=story,
                               credit_type=catalog['credit_type'])
    StoryCredit.objects.create(creator=catalog['alias'], story=story,
                               credit_type=catalog['pencils'])
    StoryCredit.objects.create(creator=catalog['artist'], story=story,
                               credit_type=catalog['inks'], is_signed=True,
                               signature=catalog['signature'])
    return story


def _add_issues(catalog, count):
    """
    Create count issues on sale in week 10 of 2020, each in its own series,
    with a cover, a code number, a cover sequence and two comic stories,
    and two variants without sequences: one with the cover of its issue,
    one with its own cover.
    """
    first = Series.objects.count()
    for n in range(first, first + count):
        series = Series.objects.create(
            name='Series %d' % n, sort_name='Series %d' % n,
            year_began=2020, country=catalog['country'],
            language=catalog['language'], publisher=catalog['publisher'],
            is_comics_publication=True, has_gallery=True,
            publication_dates='2020')
        issue = Issue.objects.create(
            number=str(n), series=series, sort_code=1,
            publication_date='March 2020', key_date='2020-03-00',
            on_sale_date='2020-03-04', page_count=Decimal('32'))
        Cover.objects.create(issue=issue)
        PublisherCodeNumber.objects.create(
            issue=issue, number='A-%d' % n, number_type=catalog['code_type'])
        _story(catalog, issue, 0, 'cover', 1)
        _story(catalog, issue, 1, 'comic_story', 20)
        _story(catalog, issue, 2, 'comic_story', 10)
        for sort_code, status in [(2, 1), (3, 3)]:
            variant = Issue.objects.create(
                number=str(n), series=series, sort_code=sort_code,
                variant_of=issue, variant_name='Variant %d' % status,
                variant_cover_status=status, publication_date='March 2020',
                key_date='2020-03-00', on_sale_date='2020-03-05')
            if status == 3:
                Cover.objects.create(issue=variant)


def _get(client, name, kwargs):
    """Return the response of the list and the queries it ran."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse(name, kwargs=kwargs))
    assert response.status_code == 200
    return response, len(queries)


def _rows(response):
    """
    Return the HTML of each row of the table of the page. The credits in
    a row are tables of their own, so only the rows of the outer table
    start a new row.
    """
    html = response.content.decode()
    html = html[html.index('<tbody class="sortable_listing'):]
    starts, depth = [], 0
    for tag in re.finditer(r'<(/?)(table|tr)\b', html):
        closing, name = tag.groups()
        if name == 'table':
            depth += -1 if closing else 1
            if depth < 0:
                starts.append(tag.start())
                break
        elif depth == 0 and not closing:
            starts.append(tag.start())
    return [html[start:end] for start, end in zip(starts, starts[1:])]


@pytest.mark.parametrize('indexer', [False, True])
@pytest.mark.parametrize('name, kwargs', PAGES)
def test_queries_do_not_grow_with_the_rows(client, catalog, name, kwargs,
                                           indexer):
    """
    A page of 12 rows runs as many queries as a page of 6 rows, for a
    visitor and for an indexer who sees the cover letters 'typeset' only
    with a letters credit.
    """
    if indexer:
        user = User.objects.create_user('on_sale_indexer')
        Indexer.objects.create(user=user, country=catalog['country'],
                               cover_letterer_creator_only=True)
        client.force_login(user)
    _add_issues(catalog, 2)
    # The first request fills the caches of the process.
    _get(client, name, kwargs)
    response, few = _get(client, name, kwargs)
    assert len(response.context['table'].rows) == 6

    _add_issues(catalog, 2)
    response, many = _get(client, name, kwargs)

    assert len(response.context['table'].rows) == 12
    assert ('typeset' in response.content.decode()) == (not indexer)
    assert many == few


@pytest.mark.parametrize('name, kwargs', PAGES)
def test_rows_show_what_they_showed(client, catalog, name, kwargs):
    """
    Each row shows its cover, its publisher, its code number, the credits
    of its cover sequence and its longest comic story; a variant shows
    those of its issue, the cover only when it has none of its own.
    """
    _add_issues(catalog, 2)
    response, _ = _get(client, name, kwargs)

    rows = _rows(response)
    assert len(rows) == 6
    for issue in Issue.objects.all():
        modal = reverse('show_issue_modal', kwargs={'issue_id': issue.id})
        [row] = [row for row in rows if 'hx-get="%s"' % modal in row]
        base = issue.variant_of or issue
        cover_issue = issue if issue.variant_cover_status == 3 else base
        longest = Story.objects.get(issue=base, sequence_number=1)

        cover = Cover.objects.get(issue=cover_issue)
        assert cover.get_absolute_url() in row
        assert 'Test Publisher' in row and 'Testland Q' in row
        assert issue.get_absolute_url() in row
        assert ('(A-%s)' % base.number in row) == (issue == base)
        assert ('Cover credits:' in row) == (cover_issue == base)
        assert row.count('Some Writer') == (2 if cover_issue == base else 1)
        assert row.count('(<a href="%s">Other Alias</a>)'
                         % catalog['alias'].get_absolute_url()) == \
            row.count('Some Writer')
        assert row.count('(signed as <a href="%s">Other Signature</a>)'
                         % catalog['signature'].get_absolute_url()) == \
            row.count('Some Writer')
        assert longest.title in row
        assert longest.get_absolute_url() in row
        assert 'Story %s 2' % base.number not in row


@pytest.mark.parametrize('name, kwargs', PAGES)
def test_house_name_noted_once_in_each_row(client, catalog, name, kwargs):
    """
    The two variants of an issue show the same credits of its longest
    story, and the credit of a house name is noted as such once in each
    row, not once more in each row after the first.
    """
    CreatorNameDetail.objects.filter(id=catalog['name'].id).update(
        type=NameType.objects.get(id=NAME_TYPES['house']))
    _add_issues(catalog, 1)
    response, _ = _get(client, name, kwargs)

    rows = _rows(response)
    assert len(rows) == 3
    for row in rows:
        assert row.count('Some Writer') > 0
        assert row.count('(house name)') == row.count('Some Writer')


@pytest.mark.parametrize('name, kwargs', PAGES)
def test_longest_story_tie_goes_to_sequence_order(client, catalog, name,
                                                  kwargs):
    """
    Of two comic stories of the same page count an issue and its variants
    show the first in sequence order, whether it was entered first, as in
    the first issue, or last, as in the second.
    """
    _add_issues(catalog, 2)
    stories = []
    for issue in Issue.objects.filter(variant_of=None).order_by('id'):
        older, newer = Story.objects.filter(
            issue=issue, type=catalog['comic_story']).order_by('id')
        Story.objects.filter(id=newer.id).update(page_count=older.page_count)
        if stories:
            Story.objects.filter(id=older.id).update(sequence_number=2)
            Story.objects.filter(id=newer.id).update(sequence_number=1)
            older, newer = newer, older
        stories.append((older, newer))
    response, _ = _get(client, name, kwargs)

    rows = _rows(response)
    assert len(rows) == 6
    for first, other in stories:
        assert sum('href="%s"' % first.get_absolute_url() in row
                   for row in rows) == 3
        assert not any('href="%s"' % other.get_absolute_url() in row
                       for row in rows)
