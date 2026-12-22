# -*- coding: utf-8 -*-
"""
The csv and json downloads of the series lists (the series of a
publisher, its current series, the Advanced Query series results) read
the issue and cover counts of all their rows in a fixed number of
queries, and still write the counts of each series.
"""
import csv
import io
import json

import pytest
from django.db import connection
from django.db.models import Count, Min
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.character import Character
from apps.gcd.models.issue import INDEXED
from apps.gcd.models.series import CharacterSeriesTable
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

FEW = 'Download Few'
MANY = 'Download Many'
SIZES = {FEW: 2, MANY: 20}


def _counts_issues_without_covers(sql):
    """
    Tell whether a query counts the issues without a cover of several
    series, the count the Covers column of a page shows and a download
    does not write: it counts distinct issues and reads the covers.
    """
    return 'COUNT(DISTINCT `gcd_issue`.`id`)' in sql and '`gcd_cover`' in sql


def _counts_by_series(sql):
    """
    Tell whether a query counts the issues or covers of several series at
    once: it selects the series of the issues and groups by it.
    """
    return sql.startswith('SELECT `gcd_issue`.`series_id`') and \
        'GROUP BY' in sql


def _make_series(prefix, size, country, language):
    """
    Create a publisher with `size` series named after `prefix`, each with
    two issues. A series with an even index has its first issue indexed,
    one cover on its first issue and one deleted cover on its second,
    a second live cover on its second issue when the index is a multiple
    of four, and two issues that a download does not count: a deleted
    indexed issue and an indexed variant of its first issue. A series
    with an odd index has no cover and no indexed issue: its first issue
    has some data (index 1, 5, 9, ...) or is a skeleton. Return the
    publisher and, by series name, the Issues and Covers values a
    download writes for it.
    """
    publisher = Publisher.objects.create(name='Publisher %s' % prefix,
                                         country=country, year_began=1950)
    expected = {}
    for index in range(size):
        name = '%s %02d' % (prefix, index)
        series = Series.objects.create(
            name=name, sort_name=name, year_began=1950, country=country,
            language=language, publisher=publisher,
            is_comics_publication=True, is_current=True, has_gallery=False,
            publication_dates='1950', issue_count=2)
        even = index % 2 == 0
        first = Issue.objects.create(
            number='1', series=series, sort_code=0, publication_date='1950',
            key_date='1950-01-00',
            is_indexed=(INDEXED['full'] if even else
                        INDEXED['some_data'] if index % 4 == 1 else
                        INDEXED['skeleton']))
        second = Issue.objects.create(
            number='2', series=series, sort_code=1, publication_date='1950',
            key_date='1950-02-00')
        Series.objects.filter(pk=series.pk).update(first_issue=first,
                                                   last_issue=second)
        if even:
            Cover.objects.create(issue=first)
            Cover.objects.create(issue=second, deleted=True)
            covers = 1
            if index % 4 == 0:
                Cover.objects.create(issue=second)
                covers = 2
            Issue.objects.create(
                number='3', series=series, sort_code=2, deleted=True,
                is_indexed=INDEXED['full'], key_date='1950-03-00')
            Issue.objects.create(
                number='1', series=series, sort_code=3, variant_of=first,
                variant_name='v', is_indexed=INDEXED['full'],
                key_date='1950-01-00')
            expected[name] = ('2 issues (1 indexed)', str(covers))
        else:
            expected[name] = ('2 issues (0 indexed)', '0')
    return publisher, expected


@pytest.fixture
def series_lists(db):
    """
    Two publishers, one with two series and one with twenty, built as
    _make_series says; return, by name prefix, the publisher and the
    values expected in its download.
    """
    country = Country.objects.get_or_create(
        code='zy', defaults={'name': 'Testland Y'})[0]
    language = Language.objects.get_or_create(
        code='zy', defaults={'name': 'Testish Y'})[0]
    lists = {prefix: _make_series(prefix, size, country, language)
             for prefix, size in SIZES.items()}
    lists['country'], lists['language'] = country, language
    return lists


def _url(route, prefix, series_lists):
    """Return the path and the parameters of one series list."""
    publisher = series_lists[prefix][0]
    if route == 'publisher':
        return reverse('show_publisher',
                       kwargs={'publisher_id': publisher.id}), {}
    if route == 'current':
        return '/publisher/%d/current_series/' % publisher.id, {}
    return reverse('process_advanced_search'), {
        'target': 'series', 'method': 'icontains', 'logic': 'False',
        'series': prefix}


def _download(client, route, prefix, series_lists, export):
    """
    Download one series list; return its rows, parsed from the csv or
    json body, and the queries the request ran.
    """
    path, params = _url(route, prefix, series_lists)
    params['_export'] = export
    with CaptureQueriesContext(connection) as queries:
        response = client.get(path, params)
    assert response.status_code == 200
    content = (b''.join(response.streaming_content) if response.streaming
               else response.content).decode()
    if export == 'json':
        rows = json.loads(content)
    else:
        rows = list(csv.DictReader(io.StringIO(content)))
    return rows, queries.captured_queries


def _written_counts(rows):
    """Return, by series name, the Issues and Covers values of the rows."""
    return {row['Series']: (row['Issues'], str(row['Covers']))
            for row in rows}


def _login(client, django_user_model, series_lists, name):
    """
    Sign a user in, with the indexer and collector records the Advanced
    Query form reads: only a signed-in user may download.
    """
    user = django_user_model.objects.create_user(name)
    Indexer.objects.create(user=user, country=series_lists['country'])
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Test scale'), default_language=series_lists['language'])
    client.force_login(user)


@pytest.mark.parametrize('export', ['csv', 'json'])
def test_the_publisher_series_download_queries_do_not_grow_with_the_series(
        client, django_user_model, series_lists, export):
    """
    The download of the series of a publisher runs as many queries for
    twenty series as for two, and writes the issue, indexed issue and
    cover counts of each series.
    """
    _login(client, django_user_model, series_lists,
           'series_download_user')
    # the first request of the run also fills Django's cache of content
    # types, with a query that no later request makes
    _download(client, 'publisher', FEW, series_lists, export)
    few_rows, few_queries = _download(client, 'publisher', FEW,
                                      series_lists, export)
    many_rows, many_queries = _download(client, 'publisher', MANY,
                                        series_lists, export)

    assert len(many_queries) == len(few_queries)
    assert len(few_rows) == SIZES[FEW]
    assert len(many_rows) == SIZES[MANY]
    assert _written_counts(few_rows) == series_lists[FEW][1]
    assert _written_counts(many_rows) == series_lists[MANY][1]


@pytest.mark.parametrize('export', ['csv', 'json'])
@pytest.mark.parametrize('route', ['current', 'advanced'])
def test_a_series_list_download_counts_no_series_one_by_one(
        client, django_user_model, series_lists, route, export):
    """
    The downloads of the current series of a publisher and of the
    Advanced Query series results run as many count queries for twenty
    series as for two, and write the counts of each series.

    These lists still read the first issue of each row on its own (the
    current series until #1039 reads them with the list), so only the
    queries that count are compared.
    """
    _login(client, django_user_model, series_lists,
           'series_list_download_user')
    _download(client, route, FEW, series_lists, export)
    few_rows, few_queries = _download(client, route, FEW, series_lists,
                                      export)
    many_rows, many_queries = _download(client, route, MANY, series_lists,
                                        export)

    def counts(queries):
        """Return the number of COUNT queries."""
        return sum(query['sql'].startswith('SELECT COUNT(*)')
                   for query in queries)

    assert counts(many_queries) == counts(few_queries)
    assert len(many_rows) == SIZES[MANY]
    assert _written_counts(few_rows) == series_lists[FEW][1]
    assert _written_counts(many_rows) == series_lists[MANY][1]


@pytest.mark.parametrize('route', ['publisher', 'advanced'])
def test_a_series_list_download_reads_no_issues_without_covers(
        client, django_user_model, series_lists, route):
    """
    Guard: a download writes the count of the covers of each series,
    never the issues without a cover that the Covers column of the page
    shows, so it does not count them.

    It also passes on the code before the change, which counts nothing
    for a download in one query; it keeps the batched download from
    reading that count.
    """
    _login(client, django_user_model, series_lists,
           'series_cover_status_user')

    rows, queries = _download(client, route, MANY, series_lists, 'csv')

    assert len(rows) == SIZES[MANY]
    assert not [query['sql'] for query in queries
                if _counts_issues_without_covers(query['sql'])]


def test_a_series_list_without_counts_columns_downloads_no_counts(
        series_lists):
    """
    Guard: the series of a character have no Issues and Covers columns
    of the series, so their download reads no issue or cover count of
    the series.

    It also passes on the code before the change, where this table has
    no download of its own; it keeps the batched download of the other
    series lists from counting for this table.
    """
    publisher = series_lists[MANY][0]
    character = Character.objects.create(
        name='Test Character', sort_name='Test Character',
        language=publisher.series_set.first().language)
    series = (Series.objects.filter(publisher=publisher)
              .select_related('publisher')
              .annotate(appearances_count=Count('issue', distinct=True),
                        first_appearance=Min('issue__key_date')))
    table = CharacterSeriesTable(series, character=character)

    with CaptureQueriesContext(connection) as queries:
        rows = list(table.as_values())

    # the header and one row for each series
    assert len(rows) == 1 + SIZES[MANY]
    assert not [query['sql'] for query in queries.captured_queries
                if _counts_by_series(query['sql'])]


@pytest.mark.parametrize('export', ['csv', 'json'])
def test_the_download_of_a_publisher_without_series_has_no_rows(
        client, django_user_model, series_lists, export):
    """
    The series download of a publisher without series answers with an
    empty list: the csv has the header line only and the json has no
    row. With no row there is nothing to count.
    """
    _login(client, django_user_model, series_lists,
           'empty_series_download_user')
    publisher = Publisher.objects.create(
        name='Publisher Without Series', country=series_lists['country'],
        year_began=1950)

    response = client.get(reverse('show_publisher',
                                  kwargs={'publisher_id': publisher.id}),
                          {'_export': export})

    assert response.status_code == 200
    content = (b''.join(response.streaming_content) if response.streaming
               else response.content).decode()
    if export == 'json':
        assert json.loads(content) == []
    else:
        lines = content.splitlines()
        assert len(lines) == 1
        assert 'Series' in lines[0]
