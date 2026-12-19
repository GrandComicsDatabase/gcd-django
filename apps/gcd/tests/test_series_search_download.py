"""
Checks the unique order of the series tables and the download of a
series search on the Elasticsearch path.
"""

import csv
import io
import re

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import Count
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Issue, Publisher, Series,
                             SeriesPublicationType)
from apps.gcd.models.series import (CharacterSeriesTable,
                                    CreatorSeriesTable,
                                    TypedSeriesPublisherTable)
from apps.gcd.views import search
from apps.stddata.models import Country, Language

TYPED_COLUMNS = [name for name, column in
                 TypedSeriesPublisherTable.base_columns.items()
                 if column.orderable is not False]


def _order_keys(table_class, column, descending, **kwargs):
    """
    Return the order_by keys of the queryset that the table sorts on the
    column, as the table of a search page sorts it from ?sort=. The
    queryset has the counts that the character and creator pages add.
    """
    series = Series.objects.annotate(
      appearances_count=Count('issue', distinct=True),
      issue_credits_count=Count('issue', distinct=True))
    table = table_class(series, **kwargs)
    table.order_by = ('-' if descending else '') + column
    return list(table.data.data.query.order_by)


def test_typed_series_table_sorts_on_every_orderable_column():
    """The typed series table of the search has its sortable columns."""
    assert set(TYPED_COLUMNS) == {'name', 'year_began', 'publisher',
                                  'issue_count', 'covers'}


@pytest.mark.parametrize('descending', [False, True])
@pytest.mark.parametrize('column', TYPED_COLUMNS)
def test_typed_series_table_order_ends_on_id(column, descending):
    """
    Each sort of the typed series table ends on the id, so two series
    with the same name and year keep one order between the queries of a
    page and of a download.
    """
    keys = _order_keys(TypedSeriesPublisherTable, column, descending)
    assert keys[-1] in ('id', '-id'), keys


@pytest.mark.parametrize('descending', [False, True])
@pytest.mark.parametrize('table_class,column,kwargs', [
    (CharacterSeriesTable, 'appearances_count', {'character': None}),
    (CreatorSeriesTable, 'credits_count', {'creator': None}),
])
def test_count_series_tables_order_ends_on_id(table_class, column, kwargs,
                                              descending):
    """The count columns of the character and creator series end on id."""
    keys = _order_keys(table_class, column, descending, **kwargs)
    assert keys[-1] in ('id', '-id'), keys


@pytest.mark.django_db
def test_es_series_download_reads_issues_in_the_series_query(
        client, settings, monkeypatch):
    """
    The download of a series search on the Elasticsearch path reads the
    first and last issues of the series in the query of the series, not
    in a query on gcd_issue with an id list as long as the rows (over
    about 3,700 ids MySQL then scans all of gcd_issue), nor in one query
    per row. The rows come in the unique order of the table.
    """
    settings.USE_ELASTICSEARCH = True
    country, _ = Country.objects.get_or_create(
        code='xa', defaults={'name': 'Download Country'})
    language, _ = Language.objects.get_or_create(
        code='zz', defaults={'name': 'Download Language'})
    publishers = [Publisher.objects.create(
        name=f'Test Publisher {letter}', country=country, year_began=1991)
        for letter in 'AB']
    term = 'Download Example'
    rows = 50
    # Pairs of series with the same name and year: only the id orders
    # the two series of a pair, which have different publishers.
    Series.objects.bulk_create([
        Series(name=f'{term} {i // 2:02d}', sort_name=f'{term} {i // 2:02d}',
               country=country, language=language, year_began=1991,
               publisher=publishers[i % 2])
        for i in range(rows)])
    all_series = list(Series.objects.filter(name__startswith=term))
    for series in all_series:
        first = Issue.objects.create(series=series, number='1', sort_code=1,
                                     publication_date='April 1991')
        last = Issue.objects.create(series=series, number='2', sort_code=2,
                                    publication_date='March 1992')
        Series.objects.filter(pk=series.pk).update(
            first_issue=first, last_issue=last, issue_count=2)
    expected = [series.pk for series in
                sorted(all_series, key=lambda s: (s.sort_name, s.pk))]
    ids = [str(pk) for pk in reversed(expected)]
    monkeypatch.setattr(search, '_series_search_ids', lambda name: ids)
    client.force_login(get_user_model().objects.create_user(
        'download_member'))

    with CaptureQueriesContext(connection) as captured:
        response = client.get('/series/name/Download%20Example/sort/alpha/',
                              {'_export': 'csv'})

    assert response.status_code == 200
    # "gcd_issue.id IN (1, 2)" or, as Django writes a prefetch,
    # "(gcd_issue.id) IN ((1), (2))".
    id_list = re.compile(r'\bgcd_issue\.id\)?\s+in\s*\(([\d\s,()]*)\)')
    for query in captured:
        sql = query['sql'].lower().replace('`', '').replace('"', '')
        for values in id_list.findall(sql):
            assert len(re.findall(r'\d+', values)) < rows, \
                query['sql'][:300]
        # Nor one query per row for the issue of a series.
        assert not re.search(
            r'\bfrom gcd_issue where\s+\(*gcd_issue\.id\s*=', sql), \
            query['sql'][:300]

    lines = list(csv.reader(io.StringIO(response.content.decode())))
    by_id = {series.pk: series for series in all_series}
    assert [(line[0], line[2]) for line in lines[1:]] == [
        (by_id[pk].name, by_id[pk].publisher.name) for pk in expected]
    assert all(line[-1] == 'April 1991 - March 1992' for line in lines[1:])


@pytest.mark.django_db
def test_es_series_page_reads_its_rows_without_joining_issues(
        client, settings, monkeypatch):
    """
    Guards the cost of the series search page on the Elasticsearch path.
    The paginated query of the series joins no gcd_issue: a join there
    makes MySQL read and sort every match before the LIMIT (on the full
    catalogue, "Batman" page +190 ms, " de " page +500 ms), so the page
    prefetches the issues of its rows instead. The rows still come in
    the unique order of the table. This test passes on beta too: it is
    a guard of the page, not the red test of the fix.
    """
    settings.USE_ELASTICSEARCH = True
    country, _ = Country.objects.get_or_create(
        code='xa', defaults={'name': 'Page Country'})
    language, _ = Language.objects.get_or_create(
        code='zz', defaults={'name': 'Page Language'})
    publishers = [Publisher.objects.create(
        name=f'Test Publisher {letter}', country=country, year_began=1991)
        for letter in 'AB']
    term = 'Page Example'
    rows = 12
    # Pairs of series with the same name and year: only the id orders
    # the two series of a pair.
    Series.objects.bulk_create([
        Series(name=f'{term} {i // 2:02d}', sort_name=f'{term} {i // 2:02d}',
               country=country, language=language, year_began=1991,
               publisher=publishers[i % 2])
        for i in range(rows)])
    all_series = list(Series.objects.filter(name__startswith=term))
    for series in all_series:
        first = Issue.objects.create(series=series, number='1', sort_code=1,
                                     publication_date='April 1991')
        Series.objects.filter(pk=series.pk).update(
            first_issue=first, last_issue=first, issue_count=1)
    expected = [series.pk for series in
                sorted(all_series, key=lambda s: (s.sort_name, s.pk))]
    ids = [str(pk) for pk in reversed(expected)]
    monkeypatch.setattr(search, '_series_search_ids', lambda name: ids)

    with CaptureQueriesContext(connection) as captured:
        response = client.get('/series/name/Page%20Example/sort/alpha/')

    assert response.status_code == 200
    paginated = []
    for query in captured:
        sql = query['sql'].lower().replace('`', '').replace('"', '')
        limit = re.search(r'\blimit\s+(\d+)', sql)
        if re.search(r'\bfrom gcd_series\b', sql) and limit \
                and int(limit.group(1)) > 1:
            paginated.append(sql)
            assert not re.search(r'\bjoin gcd_issue\b', sql), \
                query['sql'][:300]
    assert paginated, 'no paginated query of gcd_series'
    shown = [row.record.pk for row in
             response.context['table'].paginated_rows]
    assert shown == expected


def _series_in_countries(term, rows):
    """
    Make rows series that match term, each with its own publisher in its
    own country and its own publication type, and with a first and a last
    issue. Return the series ids as the search backend gives them, in an
    order that is not the order of the table.
    """
    language, _ = Language.objects.get_or_create(
        code='zz', defaults={'name': 'Count Language'})
    ids = []
    for i in range(rows):
        country, _ = Country.objects.get_or_create(
            code=f'q{i}', defaults={'name': f'Count Country {i}'})
        publisher = Publisher.objects.create(
            name=f'Count Publisher {i}', country=country, year_began=1991)
        publication_type = SeriesPublicationType.objects.create(
            name=f'Count Type {i}', notes='')
        series = Series.objects.create(
            name=f'{term} {i:02d}', sort_name=f'{term} {i:02d}',
            country=country, language=language, year_began=1991,
            publisher=publisher, publication_type=publication_type)
        first = Issue.objects.create(series=series, number='1', sort_code=1,
                                     publication_date='April 1991')
        last = Issue.objects.create(series=series, number='2', sort_code=2,
                                    publication_date='March 1992')
        Series.objects.filter(pk=series.pk).update(
            first_issue=first, last_issue=last, issue_count=2)
        ids.append(str(series.pk))
    return list(reversed(ids))


def _related_queries(captured):
    """
    Return the queries that read a publisher, a country or a publication
    type: the tables that the series search joins or prefetches.
    """
    tables = re.compile(r'\bfrom (gcd_publisher|stddata_country'
                        r'|gcd_series_publication_type)\b')
    return [query['sql'] for query in captured
            if tables.search(query['sql'].lower().replace('`', '')
                             .replace('"', ''))]


@pytest.mark.django_db
@pytest.mark.parametrize('export', ['csv', 'json'])
def test_es_series_download_reads_publishers_in_constant_queries(
        client, settings, monkeypatch, export):
    """
    A download of the series search on the Elasticsearch path reads the
    publishers, their countries and the publication types of the series
    with the series, not with one query per row: a download of 3 series
    and one of 8 series, each series with its own publisher, country and
    publication type, read these tables in the same number of queries.
    It passes on beta too: it guards the join of the download.
    """
    settings.USE_ELASTICSEARCH = True
    client.force_login(get_user_model().objects.create_user(
        'download_counter'))
    related = {}
    for rows, term in ((3, 'Small Count'), (8, 'Large Count')):
        ids = _series_in_countries(term, rows)
        monkeypatch.setattr(search, '_series_search_ids',
                            lambda name, ids=ids: ids)
        with CaptureQueriesContext(connection) as captured:
            response = client.get(f'/series/name/{term}/sort/alpha/',
                                  {'_export': export})
        assert response.status_code == 200
        assert response.content.decode().count('Count Publisher') == rows
        related[rows] = _related_queries(captured)
    assert len(related[8]) == len(related[3]), related[8]


@pytest.mark.django_db
def test_es_series_page_reads_its_rows_in_constant_queries(
        client, settings, monkeypatch):
    """
    The series search page on the Elasticsearch path reads the
    publishers, their countries, the publication types and the issues of
    its rows in a fixed number of queries: a page of 3 series and a page
    of 8 series, each series with its own publisher, country and
    publication type, make the same number of queries. It passes on
    beta too: it guards the prefetch of the page.
    """
    settings.USE_ELASTICSEARCH = True
    counts = {}
    for rows, term in ((3, 'Small Count'), (8, 'Large Count')):
        ids = _series_in_countries(term, rows)
        monkeypatch.setattr(search, '_series_search_ids',
                            lambda name, ids=ids: ids)
        with CaptureQueriesContext(connection) as captured:
            response = client.get(f'/series/name/{term}/sort/alpha/')
        assert response.status_code == 200
        assert len(response.context['table'].paginated_rows) == rows
        counts[rows] = [query['sql'] for query in captured]
    assert len(counts[8]) == len(counts[3]), counts[8]


def _dated_series(term, rows):
    """
    Make rows series that match term, each with a first and a last issue
    of its own years, and return the series ids as the search backend
    gives them, in an order that is not the order of the table, with the
    text that the Published column must show for each series.
    """
    country, _ = Country.objects.get_or_create(
        code='xd', defaults={'name': 'Dated Country'})
    language, _ = Language.objects.get_or_create(
        code='zz', defaults={'name': 'Dated Language'})
    publisher = Publisher.objects.create(
        name='Dated Publisher', country=country, year_began=1950)
    ids, published = [], {}
    for i in range(rows):
        year = 1950 + i
        series = Series.objects.create(
            name=f'{term} {i:02d}', sort_name=f'{term} {i:02d}',
            country=country, language=language, year_began=year,
            year_ended=year + 1, publisher=publisher)
        first = Issue.objects.create(
            series=series, number='1', sort_code=1,
            publication_date=f'January {year}', key_date=f'{year}-01-00')
        last = Issue.objects.create(
            series=series, number='2', sort_code=2,
            publication_date=f'December {year + 1}',
            key_date=f'{year + 1}-12-00')
        Series.objects.filter(pk=series.pk).update(
            first_issue=first, last_issue=last, issue_count=2)
        ids.append(str(series.pk))
        published[series.name] = f'January {year} - December {year + 1}'
    return list(reversed(ids)), published


def _issue_join_aliases(sql):
    """
    Return the names under which a query joins gcd_issue: the table name
    for its first join, an alias such as T5 for the next ones.
    """
    return [alias or 'gcd_issue' for alias in
            re.findall(r'\bjoin gcd_issue(?:\s+(?!on\b)(\w+))?\s+on\b', sql)]


@pytest.mark.django_db
def test_es_series_download_reads_no_wide_issue_column(
        client, settings, monkeypatch):
    """
    The download of a series search reads the first and the last issue
    of each series in the query of the series, but only the issue columns
    that its Published column shows: the text columns of the issues, such
    as gcd_issue.notes, are not read through the join. On the full
    catalogue, with " de " (9,257 series), they make this query take
    about 1.1 s.
    """
    settings.USE_ELASTICSEARCH = True
    ids, _ = _dated_series('Wide Column', 3)
    monkeypatch.setattr(search, '_series_search_ids', lambda name: ids)
    client.force_login(get_user_model().objects.create_user(
        'download_reader'))
    wide = [field.column for field in Issue._meta.concrete_fields
            if field.get_internal_type() == 'TextField']
    assert wide

    with CaptureQueriesContext(connection) as captured:
        response = client.get('/series/name/Wide%20Column/sort/alpha/',
                              {'_export': 'csv'})

    assert response.status_code == 200
    joined = 0
    for query in captured:
        sql = query['sql'].lower().replace('`', '').replace('"', '')
        select = sql.split(' from ', 1)[0]
        for alias in _issue_join_aliases(sql):
            joined += 1
            for column in wide:
                assert f'{alias}.{column}' not in select, query['sql']
    assert joined, 'no query joins the issues of the series'


@pytest.mark.django_db
def test_es_series_download_reads_dates_in_constant_queries(
        client, settings, monkeypatch):
    """
    The download of a series search shows in its Published column the
    publication dates of the first and the last issue of each series,
    and reads them in the same number of queries for 3 and for 30
    series: an issue column that the dates need and the query of the
    series does not read would be read again one row at a time. The
    COUNT queries are left out: they are those of the Issues and
    Covers columns, not of the dates.
    """
    settings.USE_ELASTICSEARCH = True
    client.force_login(get_user_model().objects.create_user(
        'download_dates'))
    counts = {}
    for rows, term in ((3, 'Few Dated'), (30, 'Many Dated')):
        ids, published = _dated_series(term, rows)
        monkeypatch.setattr(search, '_series_search_ids',
                            lambda name, ids=ids: ids)
        with CaptureQueriesContext(connection) as captured:
            response = client.get(f'/series/name/{term}/sort/alpha/',
                                  {'_export': 'csv'})
        assert response.status_code == 200
        lines = list(csv.reader(io.StringIO(response.content.decode())))
        assert lines[0][-1] == 'Published'
        assert {line[0]: line[-1] for line in lines[1:]} == published
        counts[rows] = [query['sql'] for query in captured
                        if not re.match(r'select count\(',
                                        query['sql'].lower())]
    assert len(counts[30]) == len(counts[3]), counts[30]
