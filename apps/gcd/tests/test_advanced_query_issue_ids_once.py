"""
Checks that an Advanced Query of issues found by a story term reads the
matching issues once for its count and its page.

The story table has no index for a text condition such as a title that
contains a word (LIKE '%word%'), so each read of it with that condition
scans the whole table. The count of the issues and the ids of the page
were two such reads. The ids of the matching issues, at most one more
than the 50,000 results limit, are read once; the count is their number
and the page is read among them. An Issues search with no story term
keeps its count and its page as they were.

The guards pin what the results show: the count, the rows and their
order on each page and sort, the refusal over the limit and the
downloads. Their expected values come from the fixture data, not from
the code under test.
"""

import csv
import io
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Brand, Issue, Publisher, Series, Story, StoryType
from apps.gcd.tests.test_advanced_query_story_ids_once import (
    PAGE_HINT, _Connection, _page_slice, country, language, member,
)
from apps.gcd.tests.test_search_csv import RAW_DOWNLOADS, _ids, _raw
from apps.gcd.views import search_preview

# The fixtures of the story file, shared with it and not copied.
__all__ = ['country', 'language', 'member']

PROCESS = reverse('process_advanced_search')
WORDS = 'Fold Issue Tale'
QUERY = {'target': 'issue', 'method': 'icontains', 'logic': 'False',
         'title': WORDS}

# An Issues search with no story term: the series name of the fixture.
SERIES_WORDS = 'Fold Issue Series'
SERIES_QUERY = {'target': 'issue', 'method': 'icontains', 'logic': 'False',
                'series': SERIES_WORDS}

# More matching issues than the 100 rows of a page, so that the results
# have a second and last page.
ISSUES = 104

# Key dates that tie between issues, and two empty ones.
KEY_DATES = ['1975-01-00', '', '1971-01-00', '1975-01-00', '1973-01-00',
             '', '1971-01-00', '1979-01-00', '1975-01-00', '1973-01-00',
             '1977-01-00', '1971-01-00', '1979-01-00']

# The pages and sorts of the results that each read the matching
# issues: the default order, a click on the Issue header both ways, on
# the Publication Date header and on the Publisher header, the second
# page, a page past the end, which shows the last page, and the orders
# of the Advanced Query form that read another table: its preset First
# By Series Name and Second By Date, the publisher, a credit and the
# brand emblem.
PAGES = [
    {},
    {'sort': 'issue'},
    {'sort': '-issue'},
    {'sort': '-publication_date'},
    {'sort': 'publisher'},
    {'page': 2},
    {'page': 99},
    {'order1': 'series', 'order2': 'date'},
    {'order1': 'publisher'},
    {'order1': 'script'},
    {'order1': 'brand'},
]
PAGE_IDS = ['default', 'sort-issue', 'sort-minus-issue',
            'sort-minus-publication-date', 'sort-publisher', 'page-2',
            'last-page', 'order-series-then-date', 'order-publisher',
            'order-writer', 'order-brand']

# The orders of the form alone, for the read of the matching ids.
FORM_ORDERS = [options for options in PAGES
               if not options or 'order1' in options]
FORM_ORDER_IDS = ['no-order', 'series-then-date', 'publisher', 'writer',
                  'brand']


@pytest.fixture
def issues(country, language):
    """
    Make the issues of the tests and return the matching ones, each
    with the values its rows are sorted by.

    ISSUES issues in two series of two publishers, whose names sort the
    publishers the other way round than the series; sort codes that
    follow no other order; key dates that tie and empty ones; two of
    every three issues with one of two brand emblems. Each issue has
    two stories whose title holds WORDS, so the joined story rows find
    it twice. An issue with only an unrelated story, an issue whose
    only story with WORDS is deleted and a deleted issue with a story
    with WORDS must not be counted or shown.
    """
    publishers = [Publisher.objects.create(
        name=name, sort_name=name, country=country, year_began=1950)
        for name in ('Fold Issue Publisher A', 'Fold Issue Publisher Z')]
    series = [Series.objects.create(
        name=name, sort_name=name, year_began=1960, country=country,
        language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1960')
        for name, publisher in (('%s B' % SERIES_WORDS, publishers[0]),
                                ('%s A' % SERIES_WORDS, publishers[1]))]
    emblems = [Brand.objects.create(name='Fold Issue Emblem %s' % letter)
               for letter in 'BA']
    story_type = StoryType.objects.get_or_create(
        name='Fold Test Story Type', defaults={'sort_code': 99056})[0]
    matching = []
    stories = []
    for number in range(ISSUES):
        issue = Issue.objects.create(
            series=series[number % 2], number=str(number + 1),
            sort_code=(number * 7) % ISSUES,
            key_date=KEY_DATES[number % len(KEY_DATES)])
        emblem = emblems[number % 3 - 1] if number % 3 else None
        if emblem:
            issue.brand_emblem.add(emblem)
        stories.extend(
            Story(issue=issue, type=story_type, sequence_number=sequence,
                  title='%s %d' % (WORDS, sequence))
            for sequence in (1, 2))
        matching.append({
            'id': issue.id,
            'text': str(issue),
            'sort_code': issue.sort_code,
            'key_date': issue.key_date or None,
            'series': issue.series.sort_name,
            'publisher': issue.series.publisher.name,
            'emblem': emblem.name if emblem else None,
        })
    unrelated, story_deleted, issue_deleted = [
        Issue.objects.create(series=series[number % 2],
                             number='other %d' % number,
                             sort_code=ISSUES + number,
                             deleted=(number == 2))
        for number in range(3)]
    stories.extend([
        Story(issue=unrelated, type=story_type, sequence_number=1,
              title='Unrelated Tale'),
        Story(issue=story_deleted, type=story_type, sequence_number=1,
              deleted=True, title='%s deleted' % WORDS),
        Story(issue=issue_deleted, type=story_type, sequence_number=1,
              title='%s 1' % WORDS)])
    Story.objects.bulk_create(stories)
    return matching


def _expected_ids(issues, options):
    """
    Return the ids of the matching issues in the order of the results
    for the sort or the form order of options; every order ends with
    the id ascending (#873).

    No sort orders by the id. The Issue column sorts by the series sort
    name and the sort code, both descending for -issue; the Publication
    Date column descending by the key date with empty dates last, the
    series sort name, the sort code descending; the Publisher column by
    the publisher name, the series sort name and the sort code. The
    form orders put the sort code after their term: the series sort
    name, the publisher sort name, nothing for a credit (it belongs to
    the stories), the brand emblem name with the issues without an
    emblem first.
    """
    rows = sorted(issues, key=lambda row: row['id'])
    sort = options.get('sort')
    order = options.get('order1')
    if sort in ('issue', '-issue'):
        rows.sort(key=lambda row: row['sort_code'],
                  reverse=(sort == '-issue'))
        rows.sort(key=lambda row: row['series'], reverse=(sort == '-issue'))
    elif sort == '-publication_date':
        rows.sort(key=lambda row: row['sort_code'], reverse=True)
        rows.sort(key=lambda row: row['series'])
        rows.sort(key=lambda row: row['key_date'] or '', reverse=True)
        rows.sort(key=lambda row: row['key_date'] is None)
    elif sort == 'publisher':
        rows.sort(key=lambda row: (row['publisher'], row['series'],
                                   row['sort_code']))
    elif order in ('series', 'publisher'):
        rows.sort(key=lambda row: (row[order], row['sort_code']))
    elif order == 'script':
        rows.sort(key=lambda row: row['sort_code'])
    elif order == 'brand':
        rows.sort(key=lambda row: (row['emblem'] or '', row['sort_code']))
    return [row['id'] for row in rows]


def _statements(captured):
    """Return the SQL of the queries of captured, lower case, unquoted."""
    return [stat['sql'].lower().replace('`', '').replace('"', '')
            for stat in captured]


def _unrestricted_story_reads(captured):
    """
    Return the statements of captured that read the story table with
    the title condition of QUERY and without a restriction to listed
    issue ids: each of them scans the whole table on the real catalog.
    """
    return [sql for sql in _statements(captured)
            if WORDS.lower() in sql and 'gcd_story' in sql
            and 'gcd_issue.id in (' not in sql]


def _page_ids_reads(captured):
    """
    Return the statements of captured that read the ids of the rows of
    an issue page: the issue table with the limit of a page plus one
    lookahead row.
    """
    return [sql for sql in _statements(captured)
            if 'from gcd_issue' in sql and re.search(r'\blimit 101\s*$', sql)]


# The read of the matching issue ids: the ids that the count counted,
# in a derived table, with the limit outside it. On MySQL an optimizer
# hint follows the first SELECT.
IDS_READ = re.compile(
    r'select (?:/\*\+ .*? \*/ )?\* from '
    r'\((?P<inner>select distinct gcd_issue\.id .*)\) '
    r'matching limit (?P<limit>\d+)\s*', re.DOTALL)


@pytest.mark.django_db
@pytest.mark.parametrize('options', PAGES, ids=PAGE_IDS)
def test_an_issue_page_reads_the_matching_stories_once(client, issues,
                                                       options):
    """
    A results page of issues found by a story title reads the story
    table with the title condition once: the count and the page take
    the same read of the matching ids, on every sort, order and page.
    """
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, dict(QUERY, **options))

    assert response.status_code == 200
    assert len(_unrestricted_story_reads(captured)) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('order', FORM_ORDERS, ids=FORM_ORDER_IDS)
def test_the_matching_ids_are_read_with_the_limit_outside(client, issues,
                                                          order):
    """
    The read of the matching ids is a derived table of the distinct
    issue ids with the limit after it, one id past the 50,000 results
    limit, and with no limit and no order inside: a limit inside made
    MySQL walk the story table through an index that matches almost
    every row, and an order of the form would sort every match first.
    The page applies the order.
    """
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, dict(QUERY, **order))

    assert response.status_code == 200
    reads = [IDS_READ.fullmatch(sql)
             for sql in _unrestricted_story_reads(captured)]
    assert len(reads) == 1 and reads[0]
    assert reads[0]['limit'] == '50001'
    assert not re.search(r'\blimit\b|\border by\b', reads[0]['inner'])


@pytest.mark.django_db
def test_over_the_limit_the_refusal_reads_one_id_past_the_limit(
        client, issues, monkeypatch):
    """
    Over the results limit the refusal page comes after the one read of
    the matching ids, which stops one id past the limit, and no page is
    read.
    """
    limit = 5
    monkeypatch.setattr(search_preview, 'ISSUE_RESULT_LIMIT', limit)

    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, QUERY)

    assert 'More than 50,000 results' in response.content.decode()
    reads = _unrestricted_story_reads(captured)
    assert len(reads) == 1
    assert re.search(r'\) matching limit %d\s*$' % (limit + 1), reads[0])
    assert _page_ids_reads(captured) == []


@pytest.mark.django_db
def test_at_the_limit_the_page_reads_the_matching_stories_once(
        client, issues, monkeypatch):
    """
    As many matching issues as the limit give the results page, and the
    page is read among the ids already read: the story table is read
    with the title condition once, as below the limit.
    """
    monkeypatch.setattr(search_preview, 'ISSUE_RESULT_LIMIT', len(issues))

    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, QUERY)

    assert response.status_code == 200
    assert response.context['page'].paginator.count == len(issues)
    assert len(_unrestricted_story_reads(captured)) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('mariadb', [False, True], ids=['mysql', 'mariadb'])
def test_the_read_of_the_matching_ids_holds_the_hint_on_mysql_only(
        client, issues, mariadb):
    """
    On MySQL the read of the matching ids starts with PAGE_HINT, as the
    page-ids read does, and no other statement of the page holds an
    optimizer hint: a credit puts the long list of its story ids in the
    filter of that read. MariaDB has no such variable, so on MariaDB no
    statement holds a hint. Every statement of the page is sent as on
    the database of mariadb: the stand-in is the connection that the
    hint reads, not the code that puts the hint.
    """
    def as_database(execute, sql, params, many, context):
        """Send sql on as a connection of MySQL or MariaDB would."""
        return execute(sql, params, many,
                       dict(context, connection=_Connection(mariadb)))

    with connection.execute_wrapper(as_database):
        with CaptureQueriesContext(connection) as captured:
            response = client.get(PROCESS, QUERY)

    assert response.status_code == 200
    ids_reads = [sql for sql in _unrestricted_story_reads(captured)
                 if IDS_READ.fullmatch(sql)]
    assert len(ids_reads) == 1
    hinted = [sql for sql in _statements(captured) if '/*+' in sql]
    if mariadb:
        assert hinted == []
    else:
        assert ids_reads[0].startswith(PAGE_HINT + '* from (')
        assert hinted == ids_reads + _page_ids_reads(captured)


@pytest.mark.django_db
def test_an_issue_search_with_no_story_term_keeps_its_count(client, issues):
    """
    An Issues search by the series name alone joins no story: it sends
    no read of the matching ids and counts its issues as before, in one
    COUNT statement. Reading and sending back the ids of a long list
    costs more than its count.
    """
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, SERIES_QUERY)

    assert response.status_code == 200
    # The issue with an unrelated story and the one with a deleted
    # story are issues of the series too; the deleted issue is not.
    assert response.context['page'].paginator.count == len(issues) + 2
    statements = _statements(captured)
    assert [sql for sql in statements if ') matching limit' in sql] == []
    assert len([sql for sql in statements
                if sql.startswith('select count(*) from (select distinct '
                                  'gcd_issue.id ')]) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('options', PAGES, ids=PAGE_IDS)
def test_each_issue_page_keeps_its_count_rows_and_order(client, issues,
                                                        options):
    """
    Each page, sort and order of the results shows the count of the
    matching issues in the header and their rows of the page in that
    order, each issue once; the issue of an unrelated or deleted story
    and the deleted issue are neither counted nor shown.
    """
    response = client.get(PROCESS, dict(QUERY, **options))

    assert response.status_code == 200
    assert response.context['page'].paginator.count == len(issues)
    expected = _expected_ids(issues, options)
    shown = [row.record.pk
             for row in response.context['table'].paginated_rows]
    assert shown == expected[_page_slice(options, len(issues))]


@pytest.mark.django_db
@pytest.mark.parametrize(('extra', 'refused'), [(0, False), (1, True)],
                         ids=['at-the-limit', 'one-over-the-limit'])
def test_the_limit_refuses_one_issue_over_it(client, issues, monkeypatch,
                                             extra, refused):
    """
    As many matching issues as the limit give the results; one more
    gives the refusal page and no table.
    """
    limit = len(issues) - extra
    monkeypatch.setattr(search_preview, 'ISSUE_RESULT_LIMIT', limit)

    response = client.get(PROCESS, QUERY)

    body = response.content.decode()
    assert ('More than 50,000 results' in body) is refused
    if refused:
        assert 'table' not in (response.context or {})
    else:
        assert response.context['page'].paginator.count == len(issues)


@pytest.mark.django_db
def test_a_title_that_matches_no_story_shows_no_issues(client, issues):
    """
    A title that no story holds gives the results page with a count of
    zero and no rows, not an error: the page is read among no ids.
    """
    response = client.get(PROCESS, dict(QUERY, title='Absent Words'))

    assert response.status_code == 200
    assert response.context['page'].paginator.count == 0
    assert list(response.context['table'].paginated_rows) == []


@pytest.mark.django_db
@pytest.mark.parametrize('download', RAW_DOWNLOADS)
def test_a_raw_download_of_an_issue_query_holds_every_match(
        client, member, issues, download):
    """
    The CSV route and the raw downloads of the results page of an issue
    query found by a story title list every matching issue once, in the
    order of the pages, and no other issue.
    """
    client.force_login(member)

    __, rows = _raw(client, download, QUERY)

    assert _ids(rows) == _expected_ids(issues, {})


@pytest.mark.django_db
def test_the_table_download_of_an_issue_query_holds_every_match(
        client, member, issues):
    """
    The download of the shown table (?_export=csv) of an issue query
    found by a story title has one line for every matching issue, in
    the order of the pages, and no other line.
    """
    client.force_login(member)

    response = client.get(PROCESS, dict(QUERY, _export='csv'))

    assert response.status_code == 200
    lines = list(csv.DictReader(io.StringIO(
        response.getvalue().decode('utf-8-sig'))))
    texts = {row['id']: row['text'] for row in issues}
    assert [line['Issue'] for line in lines] == [
        texts[issue_id] for issue_id in _expected_ids(issues, {})]


# The downloads of a results page: the CSV route, the two raw downloads
# and the download of the shown table.
DOWNLOADS = RAW_DOWNLOADS + ['csv']


@pytest.mark.django_db
@pytest.mark.parametrize('target', ['issue', 'sequence'])
@pytest.mark.parametrize('download', DOWNLOADS)
def test_a_download_reads_the_rows_by_the_matching_ids_alone(
        client, member, issues, target, download):
    """
    A download of issues or stories found by a story title reads the
    story table with the title condition once, for the matching ids;
    its rows are read by those ids alone, and on MySQL each read by
    the ids starts with PAGE_HINT. The rows read with the title
    condition again and the list of ids outside the hint took 17 to 19
    s for the 16,159 rows of the CSV route of the Issues with Script
    "Stan Lee" on the real catalog: the list of 15,654 ids passed the
    memory of the range optimizer. A CSV file is streamed: its rows are
    read as the file is sent, after the view has returned, so the file
    is read whole here. The statements are sent as on MySQL: the
    stand-in is the connection that the hint reads.
    """
    def as_mysql(execute, sql, params, many, context):
        """Send sql on as a connection of MySQL would."""
        return execute(sql, params, many,
                       dict(context, connection=_Connection(False)))

    client.force_login(member)
    query = dict(QUERY, target=target)
    with connection.execute_wrapper(as_mysql):
        with CaptureQueriesContext(connection) as captured:
            if download == 'csv_route':
                response = client.get(
                    reverse('process_advanced_search_csv'), query)
            else:
                response = client.get(PROCESS,
                                      dict(query, _export=download))
            response.getvalue()

    assert response.status_code == 200
    statements = _statements(captured)
    assert len([sql for sql in statements if WORDS.lower() in sql]) == 1
    by_ids = [sql for sql in statements if '%s.id in (' % (
        'gcd_issue' if target == 'issue' else 'gcd_story') in sql]
    assert by_ids
    assert all(sql.startswith(PAGE_HINT) for sql in by_ids)
