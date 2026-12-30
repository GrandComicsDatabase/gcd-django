"""
Checks that an Advanced Query of stories reads the matching stories
once for its count and its page.

The story table has no index for a text condition such as a title that
contains a word (LIKE '%word%'), so each read of it with that condition
scans the whole table. The count and the ids of the page were
two such reads. The ids of the matching stories, at most one more than
the 50,000 results limit, are read once, as the Query Preview of issues
does (search_preview.project_issues); the count is their number and the
page is read among them. Over the limit the refusal page comes after
reading the first 50,001 ids, not after counting every match.

The guards pin what the results show: the count, the rows and their
order on each page and sort, the refusal over the limit and the CSV
download. Their expected values come from the fixture data, not from
the code under test.
"""

import csv
import io
import re

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.gcd.views import search, search_preview
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

PROCESS = reverse('process_advanced_search')
WORDS = 'Fold Story'
QUERY = {'target': 'sequence', 'method': 'icontains', 'logic': 'False',
         'title': WORDS}

# More matching stories than the 100 rows of a page, so that the
# results have a second and last page.
MATCHING_PER_ISSUE = 10
ISSUES = 13

# The pages and sorts of the results that each read the matching
# stories: the default order, a click on the Story header both ways,
# a click on the Publication Date header, the second page and a page
# past the end, which shows the last page.
PAGES = [
    {},
    {'sort': 'story'},
    {'sort': '-story'},
    {'sort': '-publication_date'},
    {'page': 2},
    {'page': 99},
]
PAGE_IDS = ['default', 'sort-story', 'sort-minus-story',
            'sort-minus-publication-date', 'page-2', 'last-page']


@pytest.fixture
def country(db):
    """A country for the publisher, the series and the user."""
    return Country.objects.get_or_create(
        code='zf', defaults={'name': 'Testland F'})[0]


@pytest.fixture
def language(db):
    """A language for the series and the user."""
    return Language.objects.get_or_create(
        code='zf', defaults={'name': 'Testish F'})[0]


@pytest.fixture
def stories(country, language):
    """
    Make the stories of the tests and return the matching ones, each
    with the values its rows are sorted by.

    ISSUES issues in two series, with key dates that tie between
    issues and two empty ones, each with MATCHING_PER_ISSUE stories
    whose title holds WORDS; each title comes once in every issue, so
    the Story sort goes on to the series, issue and sequence number.
    The stories are made issue by issue in an order that differs from
    every sort, so only a correct sort gives the expected order.
    Unrelated and deleted stories with or without WORDS must not be
    counted or shown.
    """
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1950)
    series = [Series.objects.create(
        name=name, sort_name=name, year_began=1960, country=country,
        language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1960')
        for name in ('Fold Series B', 'Fold Series A')]
    story_type = StoryType.objects.get_or_create(
        name='Fold Test Story Type', defaults={'sort_code': 99056})[0]
    key_dates = ['1975-01-00', '', '1971-01-00', '1975-01-00',
                 '1973-01-00', '', '1971-01-00', '1979-01-00',
                 '1975-01-00', '1973-01-00', '1977-01-00', '1971-01-00',
                 '1979-01-00']
    matching = []
    for number in range(ISSUES):
        issue = Issue.objects.create(
            series=series[number % 2], number=str(number + 1),
            sort_code=(number * 7) % ISSUES, key_date=key_dates[number])
        for sequence in range(MATCHING_PER_ISSUE):
            story = Story.objects.create(
                issue=issue, type=story_type,
                sequence_number=MATCHING_PER_ISSUE - sequence,
                title='%s %02d' % (WORDS,
                                   (sequence * 3) % MATCHING_PER_ISSUE))
            matching.append({
                'id': story.id,
                'title': story.title,
                'sequence_number': story.sequence_number,
                'key_date': issue.key_date or None,
                'sort_name': issue.series.sort_name,
                'sort_code': issue.sort_code,
            })
        Story.objects.create(issue=issue, type=story_type,
                             sequence_number=20, title='Unrelated Tale')
        Story.objects.create(issue=issue, type=story_type,
                             sequence_number=21, deleted=True,
                             title='%s deleted' % WORDS)
    return matching


def _expected_ids(stories, options):
    """
    Return the ids of the matching stories in the order of the results
    for the sort of options: no sort orders by the id; the Story column
    by the title, the series sort name, the issue sort code and the
    sequence number (StoryColumn.order), each descending for -story;
    the Publication Date column descending by the key date with empty
    dates last, the series sort name, the issue sort code descending;
    every order ends with the id ascending (#873).
    """
    rows = sorted(stories, key=lambda row: row['id'])
    sort = options.get('sort')
    if sort in ('story', '-story'):
        rows.sort(key=lambda row: (row['title'], row['sort_name'],
                                   row['sort_code'],
                                   row['sequence_number']),
                  reverse=(sort == '-story'))
    elif sort == '-publication_date':
        rows.sort(key=lambda row: row['sort_code'], reverse=True)
        rows.sort(key=lambda row: row['sort_name'])
        rows.sort(key=lambda row: row['key_date'] or '', reverse=True)
        rows.sort(key=lambda row: row['key_date'] is None)
    return [row['id'] for row in rows]


def _page_slice(options, total):
    """Return the slice of the ordered ids that the page of options shows."""
    last_page = (total - 1) // 100 + 1
    page = min(int(options.get('page', 1)), last_page)
    return slice((page - 1) * 100, page * 100)


def _unrestricted_story_reads(captured):
    """
    Return the queries of captured that read the story table with the
    title condition of QUERY and without a restriction to listed ids:
    each of them scans the whole table on the real catalog.
    """
    reads = []
    for stat in captured:
        sql = stat['sql'].lower().replace('`', '').replace('"', '')
        if (WORDS.lower() in sql and 'from gcd_story' in sql
                and 'gcd_story.id in (' not in sql):
            reads.append(sql)
    return reads


@pytest.mark.django_db
@pytest.mark.parametrize('options', PAGES, ids=PAGE_IDS)
def test_a_story_page_reads_the_matching_stories_once(client, stories,
                                                      options):
    """
    A results page of stories found by title reads the story table with
    the title condition once: the count and the page take the same read
    of the matching ids, on every sort and page.
    """
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, dict(QUERY, **options))

    assert response.status_code == 200
    assert len(_unrestricted_story_reads(captured)) == 1


@pytest.mark.django_db
def test_over_the_limit_the_refusal_reads_one_id_past_the_limit(
        client, stories, monkeypatch):
    """
    Over the results limit the refusal page comes after reading one id
    past the limit, not after counting every matching story: on the
    real catalog a common word stops at the 50,001st id.
    """
    limit = 5
    monkeypatch.setattr(search_preview, 'ISSUE_RESULT_LIMIT', limit)

    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, QUERY)

    assert 'More than 50,000 results' in response.content.decode()
    reads = _unrestricted_story_reads(captured)
    assert len(reads) == 1
    assert re.search(r'\blimit %d\s*$' % (limit + 1), reads[0])


@pytest.mark.django_db
@pytest.mark.parametrize('options', PAGES, ids=PAGE_IDS)
def test_each_story_page_keeps_its_count_rows_and_order(client, stories,
                                                        options):
    """
    Each page and sort of the results shows the count of the matching
    stories in the header and their rows of the page in the order of
    the sort; unrelated and deleted stories are neither counted nor
    shown.
    """
    response = client.get(PROCESS, dict(QUERY, **options))

    assert response.status_code == 200
    assert response.context['page'].paginator.count == len(stories)
    expected = _expected_ids(stories, options)
    shown = [row.record.pk
             for row in response.context['table'].paginated_rows]
    assert shown == expected[_page_slice(options, len(stories))]


@pytest.mark.django_db
def test_a_story_found_twice_by_its_keywords_counts_once(client, stories):
    """
    A story whose two keywords both match the keyword condition is found
    twice by the joined keyword rows, yet counts and shows once.
    """
    twice, once = (Story.objects.get(pk=row['id']) for row in stories[:2])
    twice.keywords.add('foldkw-first', 'foldkw-second')
    once.keywords.add('foldkw-third')

    response = client.get(PROCESS, dict(QUERY, keywords='foldkw'))

    assert response.status_code == 200
    assert response.context['page'].paginator.count == 2
    assert [row.record.pk
            for row in response.context['table'].paginated_rows] == sorted(
        [twice.pk, once.pk])


@pytest.mark.django_db
@pytest.mark.parametrize(('extra', 'refused'), [(0, False), (1, True)],
                         ids=['at-the-limit', 'one-over-the-limit'])
def test_the_limit_refuses_one_story_over_it(client, stories, monkeypatch,
                                             extra, refused):
    """
    As many matching stories as the limit give the results; one more
    gives the refusal page and no table.
    """
    limit = len(stories) - extra
    monkeypatch.setattr(search_preview, 'ISSUE_RESULT_LIMIT', limit)

    response = client.get(PROCESS, QUERY)

    body = response.content.decode()
    assert ('More than 50,000 results' in body) is refused
    if refused:
        assert 'table' not in (response.context or {})
    else:
        assert response.context['page'].paginator.count == len(stories)


@pytest.mark.django_db
def test_at_the_limit_the_page_reads_the_matching_stories_once(
        client, stories, monkeypatch):
    """
    As many matching stories as the limit give the results page, and
    the page is read among the ids already read: the story table is
    read with the title condition once, as below the limit.
    """
    monkeypatch.setattr(search_preview, 'ISSUE_RESULT_LIMIT', len(stories))

    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, QUERY)

    assert response.status_code == 200
    assert response.context['page'].paginator.count == len(stories)
    assert len(_unrestricted_story_reads(captured)) == 1


# The orders of the Advanced Query form: none, its preset First By
# Series Name and Second By Date, and a credit.
FORM_ORDERS = [
    {},
    {'order1': 'series', 'order2': 'date'},
    {'order1': 'script'},
]
FORM_ORDER_IDS = ['no-order', 'series-then-date', 'writer']


@pytest.mark.django_db
@pytest.mark.parametrize('order', FORM_ORDERS, ids=FORM_ORDER_IDS)
def test_the_read_of_the_matching_ids_keeps_no_order_of_the_form(
        client, stories, order):
    """
    The read of the matching ids sorts by none of the columns of the
    order chosen on the form: with the series name or the date the
    database must find, join and sort every match before it can stop
    at one id past the limit, so a common word could not get the
    refusal page after the first 50,001 ids. The page applies the order.
    """
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, dict(QUERY, **order))

    assert response.status_code == 200
    reads = _unrestricted_story_reads(captured)
    assert len(reads) == 1
    assert not re.search(r'order by (?!gcd_story\.id asc limit)',
                         reads[0])


@pytest.fixture
def member(country, language):
    """A signed-in user with a collection, who may download the results."""
    user = User.objects.create_user('aq_story_ids_once_member')
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Test scale'), default_language=language)
    return user


@pytest.mark.django_db
def test_the_csv_download_of_a_story_query_holds_every_match(
        client, member, stories):
    """
    The CSV download of a story query lists every matching story once,
    in the order of the pages, and no other story.
    """
    client.force_login(member)

    response = client.get(reverse('process_advanced_search_csv'), QUERY)

    assert response.status_code == 200
    lines = list(csv.reader(io.StringIO(
        response.getvalue().decode('utf-8-sig'))))
    assert lines[0][0].lower() == 'id'
    assert [int(line[0]) for line in lines[1:]] == _expected_ids(stories,
                                                                 {})


@pytest.mark.django_db
def test_a_title_that_matches_no_story_shows_no_results(client, stories):
    """
    A title that no story holds gives the results page with a count of
    zero and no rows, not an error: the page is read among no ids.
    """
    response = client.get(PROCESS, dict(QUERY, title='Absent Words'))

    assert response.status_code == 200
    assert response.context['page'].paginator.count == 0
    assert list(response.context['table'].paginated_rows) == []


# Matching stories past the about 13,000 ids that the range optimizer
# of MySQL holds as one list in its default 8 MB, and under the 50,000
# results limit.
MANY_WORDS = 'Many Fold Story'
MANY_MATCHING = 20_000

# The warning of MySQL when a list of ids passes the memory of its
# range optimizer: it then gives up the read by id and reads the whole
# table ("Memory capacity of 8388608 bytes for
# 'range_optimizer_max_mem_size' exceeded").
RANGE_MEMORY_EXCEEDED = 3170


@pytest.fixture
def many_stories(country, language):
    """
    Make MANY_MATCHING active stories whose title holds MANY_WORDS, in
    one issue, and return their number.
    """
    publisher = Publisher.objects.create(
        name='Many Publisher', country=country, year_began=1950)
    series = Series.objects.create(
        name='Many Series', sort_name='Many Series', year_began=1960,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1960')
    issue = Issue.objects.create(series=series, number='1', sort_code=1)
    story_type = StoryType.objects.get_or_create(
        name='Fold Test Story Type', defaults={'sort_code': 99056})[0]
    Story.objects.bulk_create(
        [Story(issue=issue, type=story_type, sequence_number=number,
               title='%s %05d' % (MANY_WORDS, number))
         for number in range(MANY_MATCHING)], batch_size=2000)
    return MANY_MATCHING


def _page_ids_reads(captured):
    """
    Return the SQL of the queries of captured that read the ids of the
    rows of a page among the listed matching ids: the story table with
    an id list and the limit of a page plus one lookahead row.
    """
    reads = []
    for stat in captured:
        sql = stat['sql'].lower().replace('`', '').replace('"', '')
        if ('from gcd_story' in sql and 'gcd_story.id in (' in sql
                and re.search(r'\blimit 101\s*$', sql)):
            reads.append(stat['sql'])
    return reads


@pytest.mark.django_db
def test_the_page_of_many_matches_is_read_by_their_ids(client,
                                                       many_stories):
    """
    The page of a story query with more matches than the range
    optimizer of MySQL holds by default is read among their ids by id:
    the statement that the page sends ends with no warning that the
    memory of the range optimizer was exceeded. With that warning MySQL
    reads the whole story table a second time, after the read of the
    matching ids (on the real catalog: Stories "batman", 14,828
    matches). The statement is sent again on the same connection, as
    the page sent it, and SHOW WARNINGS reads its warnings.
    """
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, dict(QUERY, title=MANY_WORDS))

    assert response.status_code == 200
    assert response.context['page'].paginator.count == many_stories
    reads = _page_ids_reads(captured)
    assert len(reads) == 1
    with connection.cursor() as cursor:
        cursor.execute(reads[0])
        assert len(cursor.fetchall()) == 101
        cursor.execute('SHOW WARNINGS')
        codes = [row[1] for row in cursor.fetchall()]
    assert RANGE_MEMORY_EXCEEDED not in codes


# The optimizer hint of the page-ids read on MySQL, in lower case: it
# gives the range optimizer search.ID_LIST_RANGE_MEMORY for that one
# statement.
PAGE_HINT = 'select /*+ set_var(range_optimizer_max_mem_size=%d) */ ' % (
    64 * 1024 * 1024)


@pytest.mark.django_db
def test_only_the_page_ids_read_carries_the_optimizer_hint(client,
                                                           stories):
    """
    On MySQL the page-ids read of a story page starts with PAGE_HINT,
    and no other statement of the page holds an optimizer hint: the
    hint is for the long list of ids of that read only. MariaDB has no
    such variable, so on MariaDB no statement holds a hint.
    """
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, QUERY)

    assert response.status_code == 200
    reads = _page_ids_reads(captured)
    assert len(reads) == 1
    expected = [] if connection.mysql_is_mariadb else [reads[0]]
    hinted = [stat['sql'] for stat in captured if '/*+' in stat['sql']]
    assert hinted == expected
    if not connection.mysql_is_mariadb:
        assert reads[0].lower().replace('`', '').startswith(PAGE_HINT)


class _Connection:
    """The one value of a database connection that the hint reads."""

    def __init__(self, mysql_is_mariadb):
        """Keep mysql_is_mariadb, as a MySQL connection of Django has it."""
        self.mysql_is_mariadb = mysql_is_mariadb


def _sent_sql(mysql_is_mariadb):
    """
    Return the SQL that search._range_memory_for_id_lists sends for a
    page-ids read on a connection of MySQL or MariaDB. The execute it
    calls is a stand-in that keeps the SQL it gets; it is the
    collaborator of the wrapper, not the wrapper.
    """
    sent = []

    def execute(sql, params, many, context):
        sent.append(sql)

    sql = 'SELECT DISTINCT `gcd_story`.`id` FROM `gcd_story` LIMIT 101'
    search._range_memory_for_id_lists(
        execute, sql, (), False,
        {'connection': _Connection(mysql_is_mariadb)})
    assert len(sent) == 1
    return sql, sent[0]


def test_the_page_ids_read_on_mariadb_holds_no_hint():
    """
    On MariaDB the page-ids read goes out as the query made it: MariaDB
    has no range_optimizer_max_mem_size and no such memory limit.
    """
    sql, sent = _sent_sql(mysql_is_mariadb=True)
    assert sent == sql


def test_the_page_ids_read_on_mysql_starts_with_the_hint():
    """
    On MySQL the page-ids read starts with PAGE_HINT and goes on with
    the query that was made.
    """
    sql, sent = _sent_sql(mysql_is_mariadb=False)
    assert sent.lower() == PAGE_HINT + sql[len('SELECT '):].lower()
