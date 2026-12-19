# -*- coding: utf-8 -*-
"""Tests of the clean-up list of the series whose country is not the
country of their publisher."""

import csv
import io
import json
import re

import pytest

from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.models.issue import INDEXED
from apps.stddata.models import Country, Language


def _series(name, publisher, country, language, deleted=False):
    """Create a series of the publisher with the given country."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=1950, country=country,
        language=language, publisher=publisher, is_comics_publication=True,
        has_gallery=False, publication_dates='1950', deleted=deleted)


@pytest.fixture(autouse=True)
def empty_cache():
    """Each test starts and ends with an empty cache, so that a list kept
    there by one test is never read by another."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def catalog(db):
    """
    A publisher of one country, series of it and of another country.
    Return the language that the filter tests choose.
    """
    home = Country.objects.get_or_create(
        code='zu', defaults={'name': 'Testland U'})[0]
    away = Country.objects.get_or_create(
        code='zv', defaults={'name': 'Testland V'})[0]
    first = Language.objects.get_or_create(
        code='zu', defaults={'name': 'Testish U'})[0]
    second = Language.objects.get_or_create(
        code='zv', defaults={'name': 'Testish V'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=home, year_began=1950)
    _series('Series At Home', publisher, home, first)
    _series('Series Abroad', publisher, away, first)
    _series('Series Abroad Second', publisher, away, second)
    _series('Series Removed', publisher, away, first, deleted=True)
    return first


def test_the_list_has_the_series_of_another_country(client, catalog):
    """Only the series not deleted with another country are listed."""
    response = client.get(reverse('series_with_other_country'))
    page = response.content.decode()
    assert response.status_code == 200
    assert 'Series Abroad<' in page
    assert 'Series Abroad Second<' in page
    assert 'Series At Home' not in page
    assert 'Series Removed' not in page
    assert '2 series' in page


def test_the_list_is_filtered_by_language(client, catalog):
    """The language filter keeps the series of that language."""
    response = client.get(reverse('series_with_other_country'),
                          {'language': catalog.id})
    page = response.content.decode()
    assert 'Series Abroad<' in page
    assert 'Series Abroad Second' not in page


def test_the_list_is_downloaded_with_both_countries(client, catalog,
                                                    django_user_model):
    """The download gives each series with the two country names."""
    user = django_user_model.objects.create_user('list_reader')
    client.force_login(user)
    response = client.get(reverse('series_with_other_country'),
                          {'_export': 'csv', 'language': catalog.id})
    lines = response.content.decode().splitlines()
    assert lines[1].startswith('Series Abroad,1950,Testland V,')
    assert 'Test Publisher,Testland U,' in lines[1]
    assert len(lines) == 2


def test_the_projects_page_leads_to_the_list(client, catalog):
    """The overview of the data projects has a link that opens the list."""
    page = client.get(reverse('projects_toc')).content.decode()
    link = re.search(r'<a href="([^"]+)">\s*Series whose country', page)
    assert link
    assert 'Series Abroad<' in client.get(link.group(1)).content.decode()


def _abroad(count):
    """
    A publisher of one country with the given number of series of another
    country, each with one indexed issue. Return the series.
    """
    home = Country.objects.get_or_create(
        code='zu', defaults={'name': 'Testland U'})[0]
    away = Country.objects.get_or_create(
        code='zv', defaults={'name': 'Testland V'})[0]
    language = Language.objects.get_or_create(
        code='zu', defaults={'name': 'Testish U'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=home, year_began=1950)
    series = []
    for number in range(count):
        one = _series('Series Abroad %d' % number, publisher, away,
                      language)
        Issue.objects.create(
            series=one, number='1', sort_code=1, title='', volume='',
            isbn='', valid_isbn='', variant_name='', barcode='',
            publication_date='', key_date='', on_sale_date='',
            indicia_frequency='', price='', editing='', notes='',
            indicia_printer_sourced_by='', is_indexed=INDEXED['full'])
        series.append(one)
    return series


def _queries(client, params=None):
    """The status and the SQL of each query of one request of the list."""
    with CaptureQueriesContext(connection) as context:
        response = client.get(reverse('series_with_other_country'),
                              params or {})
    assert response.status_code == 200
    return response, [query['sql'] for query in context.captured_queries]


@pytest.mark.parametrize('params', [{}, {'sort': 'country'},
                                    {'sort': 'publisher_country'},
                                    {'sort': '-issue_count'}])
def test_the_queries_of_a_page_do_not_grow_with_its_rows(db, client,
                                                         params):
    """
    A page of 5 or 50 series asks the database as often as a page of 1,
    on the first visit and on the next one, in each sort order.
    """
    _abroad(1)
    first_one = len(_queries(client, params)[1])
    next_one = len(_queries(client, params)[1])
    for count in (5, 50):
        Issue.objects.filter(series__name__startswith='Series Abroad')\
                     .delete()
        Series.objects.filter(name__startswith='Series Abroad').delete()
        Publisher.objects.filter(name='Test Publisher').delete()
        cache.clear()
        _abroad(count)
        response, queries = _queries(client, params)
        assert 'Series Abroad %d<' % (count - 1) in \
            response.content.decode()
        assert len(queries) == first_one, count
        assert len(_queries(client, params)[1]) == next_one, count


def test_the_next_visit_does_not_read_every_series(db, client):
    """
    The series of the list are found with one reading of all series; the
    next visit reads only those series, found by their ids.
    """
    _abroad(2)
    _queries(client)
    response, queries = _queries(client)
    assert 'Series Abroad 1<' in response.content.decode()
    series_reads = [sql for sql in queries if '`gcd_series`' in sql]
    assert series_reads
    for sql in series_reads:
        assert '`gcd_series`.`id` IN (' in sql, sql


def test_a_corrected_series_leaves_the_list_at_once(db, client):
    """
    A series whose country is corrected after a visit is no longer listed
    on the next visit, while the other series stay.
    """
    corrected, kept = _abroad(2)
    _queries(client)
    corrected.country = corrected.publisher.country
    corrected.save()
    page = _queries(client)[0].content.decode()
    assert 'Series Abroad 0<' not in page
    assert 'Series Abroad 1<' in page
    assert '1 series' in page


def test_the_first_visit_reads_all_series_once_against_the_publishers(
        db, client):
    """
    The first visit, with an empty cache, finds the series of the list
    with one reading of all series, which checks each series against the
    publishers with NOT EXISTS and has no condition on deleted. No index
    serves the condition: on the catalog of 2026-12-01 the table read
    with one check against the publishers took 0.17 to 0.25 s, the join
    of each series to its publisher through the deleted index 0.83 to
    0.88 s. The deleted series are dropped on the ids.
    """
    _abroad(2)
    response, queries = _queries(client)
    assert 'Series Abroad 1<' in response.content.decode()
    scans = [sql for sql in queries if '`gcd_series`' in sql and
             '`gcd_series`.`id` IN (' not in sql]
    assert len(scans) == 1, scans
    assert 'NOT EXISTS' in scans[0], scans[0]
    assert '`gcd_publisher`' in scans[0], scans[0]
    assert 'JOIN' not in scans[0], scans[0]
    assert '`gcd_series`.`deleted`' not in scans[0], scans[0]


def test_a_series_deleted_after_a_visit_leaves_the_list_at_once(db, client):
    """
    A series deleted after a visit is no longer listed on the next visit,
    while the other series stay.
    """
    removed, kept = _abroad(2)
    _queries(client)
    removed.deleted = True
    removed.save()
    page = _queries(client)[0].content.decode()
    assert 'Series Abroad 0<' not in page
    assert 'Series Abroad 1<' in page
    assert '1 series' in page


def _download_rows(response, export):
    """The rows of a download of the list, without the header line."""
    content = response.content.decode()
    if export == 'json':
        return json.loads(content)
    return list(csv.DictReader(io.StringIO(content)))


@pytest.mark.parametrize('export', ['csv', 'json'])
def test_the_download_queries_do_not_grow_with_its_rows(
        db, client, django_user_model, export):
    """
    The download of the shown data of 5 or 50 series asks the database as
    often as the download of 1 series, and lists every series. The page
    holds 2 rows, so the download has more rows than the page.
    """
    client.force_login(django_user_model.objects.create_user(
        'list_downloader'))
    params = {'_export': export, 'per_page': 2}
    queries_of_one = None
    for count in (1, 5, 50):
        Issue.objects.filter(series__name__startswith='Series Abroad')\
                     .delete()
        Series.objects.filter(name__startswith='Series Abroad').delete()
        Publisher.objects.filter(name='Test Publisher').delete()
        cache.clear()
        _abroad(count)
        # the ids of the list go into the cache, as on a visit of the page
        _queries(client)
        response, queries = _queries(client, params)
        assert len(_download_rows(response, export)) == count
        if queries_of_one is None:
            queries_of_one = len(queries)
        assert len(queries) == queries_of_one, count


def test_the_download_shows_the_indexed_issues_of_each_series(
        db, client, django_user_model):
    """
    The Issues cell of the download counts the indexed issues of each
    series: a fully indexed issue counts, a skeleton issue does not.
    """
    client.force_login(django_user_model.objects.create_user(
        'list_downloader'))
    indexed, skeleton = _abroad(2)
    Issue.objects.filter(series=skeleton)\
                 .update(is_indexed=INDEXED['skeleton'])
    response, _ = _queries(client, {'_export': 'csv'})
    cells = {row['Series']: row['Issues']
             for row in _download_rows(response, 'csv')}
    assert cells[indexed.name].endswith('(1 indexed)'), cells
    assert cells[skeleton.name].endswith('(0 indexed)'), cells


def test_the_list_does_not_count_the_covers_it_does_not_show(
        db, client, django_user_model):
    """
    The list has no Covers column, so neither its page nor its download
    reads the covers to count them.
    """
    _abroad(5)
    # the ids of the list go into the cache, as on a visit of the page
    _queries(client)
    page, page_queries = _queries(client)
    assert 'Series Abroad 4<' in page.content.decode()
    client.force_login(django_user_model.objects.create_user(
        'list_downloader'))
    download, download_queries = _queries(client, {'_export': 'csv'})
    assert len(_download_rows(download, 'csv')) == 5
    for sql in page_queries + download_queries:
        assert '`gcd_cover`' not in sql, sql
