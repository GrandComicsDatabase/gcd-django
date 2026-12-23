"""
Checks the queries of the series results of an Advanced Query: the page
and the downloads of the table read the related rows that the table
shows (publication type, country of the publisher, first and last issue)
in a number of queries that does not grow with the rows.
"""

import csv
import io
import json
import re

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Cover, Issue, Publisher, Series,
                             SeriesPublicationType)
from apps.gcd.models.issue import INDEXED
from apps.gcd.models.series import SeriesTable
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

# The form order of the series results: series name, then date.
FORM_ORDER = {'target': 'series', 'method': 'icontains', 'logic': 'False',
              'order1': 'series', 'order2': 'date'}


@pytest.fixture
def language(db):
    """A language for the series and the user."""
    return Language.objects.get_or_create(
        code='zx', defaults={'name': 'Testish X'})[0]


@pytest.fixture
def member(language):
    """A signed-in user with a collection, who may download the results."""
    country = Country.objects.get_or_create(
        code='zx', defaults={'name': 'Testland X'})[0]
    user = User.objects.create_user('aq_series_member')
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Test scale'), default_language=language)
    return user


def _make_series(term, rows, language):
    """
    Make rows series whose names start with term, each with its own
    publisher in its own country, its own publication type and two
    issues set as its first and last issue. The last series is current.

    Return, by series name, what its row must show: the initial of its
    publication type, the code of the country of its publisher and the
    text of its Published column.
    """
    expected = {}
    for i in range(rows):
        year = 1950 + i
        country = Country.objects.create(code=f'{term[:2].lower()}{i:02d}',
                                         name=f'{term} Country {i}')
        publisher = Publisher.objects.create(
            name=f'{term} Publisher {i}', country=country, year_began=1950)
        initial = chr(ord('A') + i)
        publication_type = SeriesPublicationType.objects.create(
            name=f'{initial} {term} Type', notes='')
        current = i == rows - 1
        series = Series.objects.create(
            name=f'{term} {i:02d}', sort_name=f'{term} {i:02d}',
            country=country, language=language, year_began=year,
            year_ended=None if current else year + 1, is_current=current,
            publisher=publisher, publication_type=publication_type,
            is_comics_publication=True, has_gallery=False)
        first = Issue.objects.create(
            series=series, number='1', sort_code=1,
            publication_date=f'January {year}', key_date=f'{year}-01-00')
        last = Issue.objects.create(
            series=series, number='2', sort_code=2,
            publication_date=f'December {year + 1}',
            key_date=f'{year + 1}-12-00')
        Series.objects.filter(pk=series.pk).update(
            first_issue=first, last_issue=last, issue_count=2)
        end = 'present' if current else f'December {year + 1}'
        expected[series.name] = (initial, country.code.upper(),
                                 f'January {year} - {end}')
    return expected


def _get(client, term, **extra):
    """Return the response and the captured queries of the results."""
    with CaptureQueriesContext(connection) as captured:
        response = client.get(reverse('process_advanced_search'),
                              dict(FORM_ORDER, series=term, **extra))
    assert response.status_code == 200
    return response, [query['sql'] for query in captured]


def _flat(sql):
    """Return the query in lower case without quotes around names."""
    return sql.lower().replace('`', '').replace('"', '')


def _row_of(html, name):
    """Return the table row of the page that links the series name."""
    rows = [row for row in html.split('<tr')
            if f'>{name}</a>' in row]
    assert len(rows) == 1, name
    return rows[0]


def _published(response, export):
    """Return the Published value of each row of a download, by name."""
    content = response.content.decode()
    if export == 'json':
        return {row['Series']: row['Published']
                for row in json.loads(content)}
    lines = list(csv.reader(io.StringIO(content)))
    column = lines[0].index('Published')
    return {line[0]: line[column] for line in lines[1:]}


@pytest.mark.django_db
def test_the_series_results_page_reads_its_rows_in_constant_queries(
        client, language):
    """
    The page of the series results of an Advanced Query reads the
    publication types, the countries of the publishers and the first and
    last issues of its rows in a fixed number of queries: a page of 2
    series and a page of 20 series make the same number of queries.
    Each row still shows the initial of its publication type, the flag
    of the country of its publisher and its publication dates.
    """
    cases = {2: 'Few Relation', 20: 'Many Relation'}
    expected = {rows: _make_series(term, rows, language)
                for rows, term in cases.items()}
    # A first request reads what the form keeps for later requests.
    _get(client, cases[2])

    counts = {}
    for rows, term in cases.items():
        response, queries = _get(client, term)
        html = response.content.decode()
        for name, (initial, code, dates) in expected[rows].items():
            row = _row_of(html, name)
            assert f'>{name}</a> [{initial}]' in row, row
            assert f'alt="{code}"' in row, row
            assert dates in row, row
        counts[rows] = queries
    assert len(counts[20]) == len(counts[2]), counts[20]


@pytest.mark.django_db
@pytest.mark.parametrize('export', ['csv', 'json'])
def test_the_series_results_download_reads_the_issues_in_constant_queries(
        client, language, member, export):
    """
    A download of the series results of an Advanced Query reads the
    first and last issues of the series in a fixed number of queries:
    the downloads of 2 and of 20 series make the same number of queries
    that are not a COUNT. The COUNT queries are those of the Issues and
    Covers columns, which another change reads at once. Each row still
    has the publication dates of its first and last issue.
    """
    client.force_login(member)
    cases = {2: 'Few Download', 20: 'Many Download'}
    expected = {rows: _make_series(term, rows, language)
                for rows, term in cases.items()}
    _get(client, cases[2], _export=export)

    counts = {}
    for rows, term in cases.items():
        response, queries = _get(client, term, _export=export)
        assert _published(response, export) == {
            name: dates for name, (_, _, dates) in expected[rows].items()}
        counts[rows] = [sql for sql in queries
                        if not _flat(sql).startswith('select count(')]
    assert len(counts[20]) == len(counts[2]), counts[20]


def _make_counted_series(term, rows, language):
    """
    Make rows series as _make_series does; series i gets i % 3 covers
    on its first issue and one deleted cover more, and, for an even i,
    a last issue that is fully indexed.

    Return, by series name, the Issues and the Covers values that its
    row of a download must have.
    """
    expected = {}
    for i, name in enumerate(sorted(_make_series(term, rows, language))):
        series = Series.objects.get(name=name)
        for _ in range(i % 3):
            Cover.objects.create(issue=series.first_issue)
        Cover.objects.create(issue=series.first_issue, deleted=True)
        indexed = int(i % 2 == 0)
        if indexed:
            Issue.objects.filter(pk=series.last_issue_id).update(
                is_indexed=INDEXED['full'])
        expected[name] = ('2 issues (%d indexed)' % indexed, str(i % 3))
    return expected


def _counts(response, export):
    """
    Return the Issues and Covers values of each row of a download, as
    text: the JSON download keeps the covers as a number.
    """
    content = response.content.decode()
    if export == 'json':
        return {row['Series']: (row['Issues'], str(row['Covers']))
                for row in json.loads(content)}
    lines = list(csv.reader(io.StringIO(content)))
    issues, covers = lines[0].index('Issues'), lines[0].index('Covers')
    return {line[0]: (line[issues], line[covers]) for line in lines[1:]}


@pytest.mark.django_db
@pytest.mark.parametrize('export', ['csv', 'json'])
def test_the_series_results_download_reads_the_counts_in_constant_queries(
        client, language, member, export):
    """
    A download of the series results of an Advanced Query writes in the
    Issues column the issues and the indexed issues of each series, and
    in the Covers column its covers that are not deleted, and reads them
    in the same number of queries for 2 and for 20 series, as the page
    of the results does: on the catalog the download of the 66 series
    "Zagor" read these counts with 2 queries for each row.
    """
    client.force_login(member)
    cases = {2: 'Few Counted', 20: 'Many Counted'}
    expected = {rows: _make_counted_series(term, rows, language)
                for rows, term in cases.items()}
    _get(client, cases[2], _export=export)

    counts = {}
    for rows, term in cases.items():
        response, queries = _get(client, term, _export=export)
        assert _counts(response, export) == expected[rows]
        counts[rows] = queries
    assert len(counts[20]) == len(counts[2]), counts[20]


@pytest.mark.django_db
def test_a_long_series_download_reads_the_counts_in_chunks(
        client, language, member, monkeypatch):
    """
    A download reads the counts of its series for a chunk of
    SeriesTable.counts_chunk series at a time, so that a list of ids
    longer than the range optimizer of MySQL holds is never sent: with
    chunks of 3 series, a download of 7 series reads the covers in 3
    queries, not in one for each row, and each row has its counts.
    """
    client.force_login(member)
    expected = _make_counted_series('Chunk Counted', 7, language)
    monkeypatch.setattr(SeriesTable, 'counts_chunk', 3, raising=False)

    response, queries = _get(client, 'Chunk Counted', _export='csv')

    assert _counts(response, 'csv') == expected
    cover_reads = [sql for sql in map(_flat, queries)
                   if re.search(r'\bfrom gcd_cover\b', sql)]
    assert len(cover_reads) == 3, cover_reads


def _series_queries(queries):
    """Return the queries that read from gcd_series, flattened."""
    return [sql for sql in map(_flat, queries)
            if re.search(r'\bfrom gcd_series\b', sql)]


def _issue_join_aliases(sql):
    """
    Return the names under which a query joins gcd_issue: the table name
    for its first join, an alias such as T5 for the next ones.
    """
    return [alias or 'gcd_issue' for alias in
            re.findall(r'\bjoin gcd_issue(?:\s+(?!on\b)(\w+))?\s+on\b', sql)]


@pytest.mark.django_db
def test_the_series_results_download_reads_no_issue_notes(
        client, language, member):
    """
    Guards the download of the series results of an Advanced Query: its
    query joins the first and the last issue of each series, but reads
    only the issue columns that the Published column shows, not the
    text columns of the issues such as gcd_issue.notes. It passes before
    the join of the issues too, as no query then joins gcd_issue.
    """
    client.force_login(member)
    _make_series('Wide Download', 3, language)
    wide = [field.column for field in Issue._meta.concrete_fields
            if field.get_internal_type() == 'TextField']
    assert 'notes' in wide

    _, queries = _get(client, 'Wide Download', _export='csv')

    for sql in map(_flat, queries):
        select = sql.split(' from ', 1)[0]
        for alias in _issue_join_aliases(sql):
            for column in wide:
                assert f'{alias}.{column}' not in select, sql


@pytest.mark.django_db
def test_the_series_results_download_joins_no_country_or_type(
        client, language, member):
    """
    Guards the download of the series results of an Advanced Query: its
    series query joins neither the countries nor the publication types,
    which a download does not write. The order of the form (series name,
    then date) can tie, and on the catalogue a join of these tables
    moved tied rows of a download.
    """
    client.force_login(member)
    _make_series('Join Download', 3, language)

    _, queries = _get(client, 'Join Download', _export='csv')

    series_queries = _series_queries(queries)
    assert series_queries
    for sql in series_queries:
        assert not re.search(
            r'\bjoin (stddata_country|gcd_series_publication_type)\b',
            sql), sql


@pytest.mark.django_db
def test_the_series_results_page_joins_no_issue_to_its_rows(
        client, language):
    """
    Guards the page of the series results of an Advanced Query: its
    paginated series query joins no gcd_issue, which would make MySQL
    read the issues of every match before the LIMIT; the page reads the
    issues of its rows in a query of their own.
    """
    _make_series('Page Join', 3, language)

    _, queries = _get(client, 'Page Join')

    paginated = [sql for sql in _series_queries(queries)
                 if re.search(r'\blimit\s+(\d+)', sql)
                 and int(re.search(r'\blimit\s+(\d+)', sql).group(1)) > 1]
    assert paginated, 'no paginated query of gcd_series'
    for sql in paginated:
        assert not re.search(r'\bjoin gcd_issue\b', sql), sql
