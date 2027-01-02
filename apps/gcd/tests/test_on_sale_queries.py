# -*- coding: utf-8 -*-
"""
The weekly and monthly on-sale lists, and the other lists of their table,
run as many queries for a page of many issues as for a page of few, and
still show the cover, the publisher, the code number, the cover credits
and the longest comic story of each row.
"""
import re
from datetime import date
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
                                     CreatorRelation, CreatorSignature,
                                     NameType, NAME_TYPES, RelationType)
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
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


def _add_issues(catalog, count, in_series=None):
    """
    Create count issues on sale in week 10 of 2020, each in its own series
    or all in in_series, with a cover, a code number, a cover sequence and
    two comic stories, and two variants without sequences: one with the
    cover of its issue, one with its own cover.
    """
    first = Issue.objects.count()
    for n in range(first, first + count):
        series = in_series or Series.objects.create(
            name='Series %d' % n, sort_name='Series %d' % n,
            year_began=2020, country=catalog['country'],
            language=catalog['language'], publisher=catalog['publisher'],
            is_comics_publication=True, has_gallery=True,
            publication_dates='2020')
        issue = Issue.objects.create(
            number=str(n), series=series, sort_code=3 * n + 1,
            publication_date='March 2020', key_date='2020-03-00',
            on_sale_date='2020-03-04', page_count=Decimal('32'))
        Cover.objects.create(issue=issue)
        PublisherCodeNumber.objects.create(
            issue=issue, number='A-%d' % n, number_type=catalog['code_type'])
        _story(catalog, issue, 0, 'cover', 1)
        _story(catalog, issue, 1, 'comic_story', 20)
        _story(catalog, issue, 2, 'comic_story', 10)
        for sort_code, status in [(3 * n + 2, 1), (3 * n + 3, 3)]:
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


def _name_of_kind(catalog, kind, related):
    """
    Make the alias of the artist a name of the kind, linked by a relation
    to the creator of Some Writer if related, and return the relation.
    """
    alias = catalog['alias']
    CreatorNameDetail.objects.filter(id=alias.id).update(
        type_id=NAME_TYPES[kind])
    if related:
        relation = CreatorRelation.objects.create(
            to_creator=catalog['name'].creator, from_creator=alias.creator,
            notes='', relation_type=RelationType.objects.create(
              type='Test Relation', reverse_type='Test Relation'))
        relation.creator_name.add(alias)
        return relation
    return None


def _alias_credit(catalog, kind, related):
    """Return how a credit under the alias of that kind shows."""
    artist = catalog['alias'].get_absolute_url()
    writer = catalog['name'].get_absolute_url()
    return {
      ('ghost', False): '(ghosted for <a href="%s">Other Alias</a>)'
                        % artist,
      ('ghost', True): '(ghosted for <a href="%s">Some Writer</a> as '
                       'Other Alias)' % writer,
      ('house', False): '<a href="%s">Other Alias</a> (house name)'
                        % artist,
      ('house', True): '(under house name <a href="%s">Some Writer</a>)'
                       % writer,
      ('joint', False): '(under joint name <a href="%s">Other Alias</a>)'
                        % artist,
      ('joint', True): '(under joint name <a href="%s">Some Writer</a>)'
                       % writer,
      ('studio', False): '<a href="%s">Other Artist</a> (<a href="%s">'
                         'Other Alias</a>)' % (artist, artist),
      ('studio', True): '<a href="%s">Other Artist</a> of <a href="%s">'
                        'Some Writer</a> (<a href="%s">Other Alias</a>)'
                        % (artist, writer, artist)}[kind, related]


@pytest.mark.parametrize('related', [False, True])
@pytest.mark.parametrize('kind', ['ghost', 'house', 'joint', 'studio'])
@pytest.mark.parametrize('name, kwargs', PAGES)
def test_names_of_other_creators_add_no_queries(client, catalog, name,
                                                kwargs, kind, related):
    """
    Credits under a ghost, house, joint or studio name, linked by a
    relation to the creator it stands for or not, add no queries per row:
    a page of 12 rows runs as many queries as a page of 6 rows. Each
    shown sequence shows the credit as it does elsewhere.
    """
    _name_of_kind(catalog, kind, related)
    _add_issues(catalog, 2)
    _get(client, name, kwargs)
    response, few = _get(client, name, kwargs)
    _add_issues(catalog, 2)
    response, many = _get(client, name, kwargs)

    assert many == few
    signed = '(signed as <a href="%s">Other Signature</a>)' \
             % catalog['signature'].get_absolute_url()
    expected = _alias_credit(catalog, kind, related)
    rows = _rows(response)
    assert len(rows) == 12
    for row in rows:
        assert row.count(signed) > 0
        assert row.count(expected) == row.count(signed)
    # elsewhere the credit reads its name and relation from the database
    credit = StoryCredit.objects.filter(creator=catalog['alias']).first()
    assert expected in credit.creator.display_credit(credit)


def test_ghost_name_with_deleted_relation(client, catalog):
    """
    A ghost name whose relation to another creator was deleted shows as a
    ghost name without a relation.
    """
    relation = _name_of_kind(catalog, 'ghost', True)
    CreatorRelation.objects.filter(id=relation.id).update(deleted=True)
    _add_issues(catalog, 1)
    response, _ = _get(client, *PAGES[0])

    expected = _alias_credit(catalog, 'ghost', False)
    rows = _rows(response)
    assert len(rows) == 3
    assert all(expected in row for row in rows)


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


OVERVIEWS = ['series_overview', 'creator_overview', 'feature_overview',
             'publisher_monthly_issues_on_sale']


@pytest.mark.parametrize('name', OVERVIEWS)
def test_overview_queries_do_not_grow_with_the_rows(client, catalog, name):
    """
    The other lists of the table, the overviews of a series, a creator
    and a feature and the issues of a publisher in a month, run as many
    queries for four issues as for two, and show the longest comic story
    of each issue.
    """
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=2020,
        country=catalog['country'], language=catalog['language'],
        publisher=catalog['publisher'], is_comics_publication=True,
        has_gallery=True, publication_dates='2020')
    feature = Feature.objects.create(
        name='Test Feature', sort_name='Test Feature', genre='',
        language=catalog['language'], description='', notes='',
        feature_type=FeatureType.objects.get_or_create(
          id=1, defaults={'name': 'character'})[0])
    feature_name = FeatureNameDetail.objects.create(
        feature=feature, name='Test Feature', sort_name='Test Feature',
        is_official_name=True)
    kwargs = {'series_overview': {'series_id': series.id},
              'creator_overview': {'creator_id': catalog['name'].creator_id},
              'feature_overview': {'feature_id': feature.id},
              'publisher_monthly_issues_on_sale': {
                'publisher_id': catalog['publisher'].id, 'year': 2020,
                'month': 3}}[name]

    def add_issues():
        """Add two issues to the series, their stories of the feature."""
        _add_issues(catalog, 2, series)
        for story in Story.objects.filter(type=catalog['comic_story']):
            story.feature_name.add(feature_name)

    add_issues()
    _get(client, name, kwargs)
    response, few = _get(client, name, kwargs)
    assert len(response.context['table'].rows) == 2

    add_issues()
    response, many = _get(client, name, kwargs)

    assert len(response.context['table'].rows) == 4
    assert many == few
    for issue in Issue.objects.filter(variant_of=None):
        longest = Story.objects.get(issue=issue, sequence_number=1)
        assert longest.get_absolute_url() in response.content.decode()


def _story_rows(client, name, kwargs):
    """Return the rows that the list read from sequences and credits."""
    _get(client, name, kwargs)
    rows = []

    def count_rows(execute, sql, params, many, context):
        """Count the rows of the queries on sequences and credits."""
        result = execute(sql, params, many, context)
        if re.search(r'FROM `gcd_story(_credit)?`', sql):
            rows.append(context['cursor'].rowcount)
        return result

    with connection.execute_wrapper(count_rows):
        response = client.get(reverse(name, kwargs=kwargs))
    assert response.status_code == 200
    return sum(rows)


@pytest.mark.parametrize('name, kwargs', PAGES)
def test_only_the_shown_story_is_read(client, catalog, name, kwargs):
    """
    The lists read as many rows of sequences and credits for issues of
    eight comic stories as for issues of two: the longest comic story of
    each row, not all the comic stories of its issue.
    """
    _add_issues(catalog, 2)
    few = _story_rows(client, name, kwargs)
    for issue in Issue.objects.filter(variant_of=None):
        for number in range(3, 9):
            _story(catalog, issue, number, 'comic_story', 5)

    assert _story_rows(client, name, kwargs) == few


@pytest.mark.parametrize('name, kwargs', PAGES)
def test_export_has_the_longest_story_of_each_row(client, catalog, name,
                                                  kwargs):
    """
    An export of a list has all its rows, each with its longest comic
    story, a variant without one with that of its base issue.
    """
    client.force_login(User.objects.create_user('on_sale_exporter'))
    _add_issues(catalog, 2)
    response = client.get(reverse(name, kwargs=kwargs), {'_export': 'csv'})

    assert response.status_code == 200
    export = response.content.decode()
    assert len(export.splitlines()) == 7
    for issue in Issue.objects.filter(variant_of=None):
        assert export.count('Story %s 1' % issue.number) == 3
        assert 'Story %s 2' % issue.number not in export


CALENDARS = ['publisher_monthly_issues_on_sale',
             'publisher_monthly_issues_pub_date',
             'publisher_monthly_covers_on_sale',
             'publisher_monthly_covers_pub_date']


def _dated(catalog, count, on_sale, key_date=None):
    """
    Add count issues, each with a cover, to the one series of the
    publisher, on sale on on_sale and with key_date, or on_sale, as their
    key date, and return their numbers.
    """
    series = Series.objects.filter(name='Dated Series').first() or \
        Series.objects.create(
          name='Dated Series', sort_name='Dated Series', year_began=2000,
          country=catalog['country'], language=catalog['language'],
          publisher=catalog['publisher'], is_comics_publication=True,
          has_gallery=True, publication_dates='2000')
    first = Issue.objects.count()
    for n in range(first, first + count):
        issue = Issue.objects.create(
            number=str(n), series=series, sort_code=n,
            on_sale_date=on_sale, key_date=key_date or on_sale)
        Cover.objects.create(issue=issue)
    return [str(n) for n in range(first, first + count)]


def _calendar(client, catalog, name, year=None, month=None):
    """
    Return the month calendar of the publisher, of the current month
    without a year, and the statements it ran on the table of its rows:
    the issues, or the covers for a calendar of covers.
    """
    kwargs = {'publisher_id': catalog['publisher'].id}
    if year:
        kwargs.update(year=year, month=month)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse(name, kwargs=kwargs))
    table = 'gcd_cover' if 'covers' in name else 'gcd_issue'
    return response, [query['sql'] for query in queries.captured_queries
                      if ' FROM `%s` ' % table in query['sql']]


def _shown(response, name, when=''):
    """
    Check that the calendar has the heading of its date type for the
    time when, or one without a date, and return the numbers of the
    issues of its rows.
    """
    assert response.status_code == 200
    heading = 'for comics ' if 'covers' in name else ''
    if when:
        heading += 'on-sale in ' if name.endswith('on_sale') else \
                   'with a publication date of '
        heading += when + ' '
    assert response.context['heading'] == heading + 'from Test Publisher'
    return sorted(getattr(row.record, 'issue', row.record).number
                  for row in response.context['table'].page.object_list)


@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_of_50_shows_them_all(client, catalog, name):
    """
    The calendar of a publisher with 50 issues or covers shows them all,
    of any date, and names no date in its heading.
    """
    numbers = _dated(catalog, 30, '2019-05-10')
    numbers += _dated(catalog, 20, '2020-03-04')

    response, _ = _calendar(client, catalog, name, 2020, 3)

    assert _shown(response, name) == sorted(numbers)


@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_of_51_shows_the_year(client, catalog, name):
    """
    The calendar of a publisher with 51 issues or covers, 21 of them in
    the year asked for, shows those 21 and names the year.
    """
    _dated(catalog, 30, '2019-05-10')
    numbers = _dated(catalog, 21, '2020-03-04')

    response, _ = _calendar(client, catalog, name, 2020, 3)

    assert _shown(response, name, '2020') == sorted(numbers)


@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_of_50_in_the_year_shows_the_year(client, catalog, name):
    """
    With 50 issues or covers in the year asked for, of a publisher with
    more, the calendar shows the 50 of the year and names the year.
    """
    _dated(catalog, 10, '2019-05-10')
    numbers = _dated(catalog, 5, '2020-03-04')
    numbers += _dated(catalog, 45, '2020-06-10')

    response, _ = _calendar(client, catalog, name, 2020, 3)

    assert _shown(response, name, '2020') == sorted(numbers)


@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_of_51_in_the_year_shows_the_month(client, catalog, name):
    """
    With 51 issues or covers in the year asked for, the calendar shows
    those of the month asked for and names the month.
    """
    _dated(catalog, 10, '2019-05-10')
    numbers = _dated(catalog, 5, '2020-03-04')
    _dated(catalog, 46, '2020-06-10')

    response, _ = _calendar(client, catalog, name, 2020, 3)

    assert _shown(response, name, 'March 2020') == sorted(numbers)


def _this_month(client, catalog, name, dated):
    """
    Return the calendar of the current month, asked for with its year
    and month if dated, or without.
    """
    today = date.today()
    if dated:
        return _calendar(client, catalog, name, today.year, today.month)
    return _calendar(client, catalog, name)


@pytest.mark.parametrize('dated', [False, True])
@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_with_nothing_this_month_goes_to_the_latest(
        client, catalog, name, dated):
    """
    The calendar of the current month of a publisher with nothing in it
    sends to the month of its latest issue or cover: by on-sale date
    without the dates that hold a question mark, by key date with them.
    """
    _dated(catalog, 60, '2019-05-10', key_date='2019-07-00')
    _dated(catalog, 1, '2019-1?-10', key_date='2019-06-00')

    response, _ = _this_month(client, catalog, name, dated)

    assert response.status_code == 302
    month = '05' if name.endswith('on_sale') else '07'
    assert response['Location'] == reverse(name, kwargs={
      'publisher_id': catalog['publisher'].id, 'year': '2019',
      'month': month})


@pytest.mark.parametrize('latest, month', [
  ('2019-00-00', '01'), ('2019', '01'), ('2019-13-00', '12')])
@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_goes_to_a_month_of_the_year(client, catalog, name,
                                              latest, month):
    """
    The latest date can lack its month or, as a key date, hold the month
    13: the calendar of the current month then sends to January or to
    December of that year.
    """
    _dated(catalog, 60, latest)

    response, _ = _this_month(client, catalog, name, True)

    assert response.status_code == 302
    assert response['Location'] == reverse(name, kwargs={
      'publisher_id': catalog['publisher'].id, 'year': '2019',
      'month': month})


@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_with_nothing_at_all_stays(client, catalog, name):
    """
    The calendar of the current month of a publisher without issues or
    covers shows an empty page, with no date in its heading.
    """
    response, _ = _this_month(client, catalog, name, True)

    assert _shown(response, name) == []


@pytest.mark.parametrize('name', ['publisher_monthly_issues_on_sale',
                                  'publisher_monthly_covers_on_sale'])
def test_calendar_with_only_unsure_on_sale_dates_stays(client, catalog,
                                                       name):
    """
    When every on-sale date of the publisher holds a question mark, the
    calendar of the current month by on-sale date has no month to send
    to: it shows an empty page for the current year.
    """
    _dated(catalog, 60, '2019-0?-10')

    response, _ = _this_month(client, catalog, name, True)

    assert _shown(response, name, str(date.today().year)) == []


def _checks(statements):
    """
    Return how the statements of a calendar on its rows ask before the
    rows are read: 'count' for a count of rows, 'over 50' for a look at
    the 51st row, 'any' for a look at the first row, 'latest date' for
    the highest date alone, 'row' for a whole row.
    """
    kinds = []
    for sql in statements:
        if 'COUNT(' in sql:
            kinds.append('count')
        elif sql.endswith('LIMIT 1 OFFSET 50'):
            kinds.append('over 50')
        elif sql.startswith('SELECT 1 AS `a`'):
            kinds.append('any')
        elif sql.startswith('SELECT MAX('):
            kinds.append('latest date')
        elif sql.endswith('LIMIT 1'):
            kinds.append('row')
    return kinds


@pytest.mark.parametrize('issues, current, checks', [
  (5, False, ['over 50', 'count']),
  (60, False, ['over 50', 'over 50', 'count']),
  (60, True, ['over 50', 'over 50', 'any', 'count'])])
@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_counts_only_its_page(client, catalog, name, issues,
                                       current, checks):
    """
    A calendar counts rows once, for its page numbers. Whether the
    publisher has more than 50 issues or covers it asks by looking for a
    51st one, and for the year only when the publisher has more than 50;
    whether the month has any it asks only for the current month.
    """
    today = date.today()
    year, month = (today.year, today.month) if current else (2020, 3)
    numbers = _dated(catalog, issues, '%d-%02d-04' % (year, month))

    response, statements = _calendar(client, catalog, name, year, month)

    when = date(year, month, 1).strftime('%B %Y') if issues > 50 else ''
    # The page holds the first 50 by issue order; _shown sorts them as
    # text.
    assert _shown(response, name, when) == \
        sorted(sorted(numbers, key=int)[:50])
    assert _checks(statements)[:len(checks)] == checks


@pytest.mark.parametrize('name', CALENDARS)
def test_calendar_reads_the_latest_date_alone(client, catalog, name):
    """
    To send to the month of the latest issue or cover, the calendar reads
    the highest date in one statement, not a whole row after a check.
    """
    _dated(catalog, 60, '2019-05-10')

    response, statements = _this_month(client, catalog, name, True)

    assert response.status_code == 302
    assert _checks(statements) == ['over 50', 'over 50', 'any',
                                   'latest date']


def test_month_list_reads_each_cover_once(client, catalog):
    """
    The list of the issues of a month reads one row of the covers for
    each cover it shows.
    """
    _dated(catalog, 6, '2020-03-04')
    rows = []

    def count_rows(execute, sql, params, many, context):
        """Count the rows of the queries on covers."""
        result = execute(sql, params, many, context)
        if ' FROM `gcd_cover` ' in sql:
            rows.append(context['cursor'].rowcount)
        return result

    with connection.execute_wrapper(count_rows):
        response = client.get(reverse(
          'publisher_monthly_issues_on_sale',
          kwargs={'publisher_id': catalog['publisher'].id, 'year': 2020,
                  'month': 3}))

    assert response.status_code == 200
    assert len(response.context['table'].rows) == 6
    assert sum(rows) == 6
