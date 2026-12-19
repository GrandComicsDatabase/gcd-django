# -*- coding: utf-8 -*-
"""Tests of the clean-up list of the series whose country is not the
country of their publisher."""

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
