# -*- coding: utf-8 -*-
"""
The answers of API v1 for series, issue searches, on-sale weeks and
publishers: a number of queries that does not grow with the rows of the
answer, and the values that those rows hold.
"""
import pytest

from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db

ON_SALE_WEEK = '/api/issue/on_sale_weekly/2025/week/13/'


@pytest.fixture
def api(client, django_user_model):
    """A signed-in client: anonymous requests are limited per hour."""
    client.force_login(django_user_model.objects.create_user(
      username='some-reader', password='some-password'))
    return client


@pytest.fixture
def code_types():
    """The publisher code number shown with an issue, and another type."""
    shown, _ = CodeNumberType.objects.get_or_create(
      id=1, defaults={'name': 'Publisher Code Number'})
    other, _ = CodeNumberType.objects.get_or_create(
      name='Some Other Number')
    return shown, other


def _country(code):
    """Return the country with this code, made if it is missing."""
    return Country.objects.get_or_create(
      code=code, defaults={'name': 'Country %s' % code})[0]


def _language(code):
    """Return the language with this code, made if it is missing."""
    return Language.objects.get_or_create(
      code=code, defaults={'name': 'Language %s' % code})[0]


def _publisher(number=0):
    """Create a publisher with a country of its own."""
    return Publisher.objects.create(
      name='Test Publisher %d' % number, year_began=1980,
      sort_name='Test Publisher %02d' % number,
      country=_country('p%d' % number))


def _series(publisher, number=0, name='Test Comics', **fields):
    """Create a series with a country and a language of its own."""
    values = {'name': name, 'sort_name': '%s %02d' % (name, number),
              'year_began': 1990, 'publisher': publisher,
              'country': _country('c%d' % number),
              'language': _language('l%d' % number)}
    values.update(fields)
    return Series.objects.create(**values)


def _issue(series, sort_code, number='1', **fields):
    """Create an issue of 1990 that went on sale on 2025-03-26."""
    values = {'series': series, 'sort_code': sort_code, 'number': number,
              'key_date': '1990-01-00', 'on_sale_date': '2025-03-26'}
    values.update(fields)
    return Issue.objects.create(**values)


def _code(issue, number_type, number, deleted=False):
    """Give an issue a code number."""
    return PublisherCodeNumber.objects.create(
      issue=issue, number_type=number_type, number=number, deleted=deleted)


def _add_issues(series, start, stop, code_type):
    """
    Add issues at the sort codes from start up to stop: each has a
    publisher code, and every second one is an unnamed variant of a base
    issue of its own in another series.
    """
    for sort_code in range(start, stop):
        base = None
        if sort_code % 2:
            other = _series(series.publisher, 50 + sort_code, 'Base Comics')
            base = _issue(other, 1, on_sale_date='')
        issue = _issue(series, sort_code, variant_of=base)
        _code(issue, code_type, 'C-%d' % sort_code)


def _get(api, path):
    """Return the JSON answer of an address and its number of queries."""
    cache.clear()
    with CaptureQueriesContext(connection) as queries:
        response = api.get(path, {'format': 'json'})
    assert response.status_code == 200
    return response.json(), len(queries)


def _issue_url(issue):
    """Return the address of an issue as the JSON answers give it."""
    return 'http://testserver/api/issue/%d/?format=json' % issue.id


def test_series_queries_do_not_grow_with_its_issues(api, code_types):
    series = _series(_publisher())
    path = '/api/series/%d/' % series.id
    _add_issues(series, 0, 2, code_types[0])
    few, few_queries = _get(api, path)
    _add_issues(series, 2, 12, code_types[0])
    many, many_queries = _get(api, path)

    assert len(few['issue_descriptors']) == 2
    assert len(many['issue_descriptors']) == 12
    assert many_queries == few_queries


@pytest.mark.parametrize('path', [
    '/api/series/',
    '/api/series/name/test/',
    '/api/series/name/test/year/1990/',
])
def test_series_list_queries_do_not_grow_with_the_series(
        api, code_types, path):
    publisher = _publisher()
    for number in range(2):
        _issue(_series(publisher, number), 1)
    few, few_queries = _get(api, path)
    for number in range(2, 12):
        _issue(_series(publisher, number), 1)
    many, many_queries = _get(api, path)

    assert few['count'] == len(few['results']) == 2
    assert many['count'] == len(many['results']) == 12
    assert many_queries == few_queries


@pytest.mark.parametrize('path', [
    '/api/series/name/test/',
    '/api/series/name/test/year/1990/',
])
def test_series_search_queries_do_not_grow_with_the_issues(
        api, code_types, path):
    series = _series(_publisher())
    _add_issues(series, 0, 2, code_types[0])
    few, few_queries = _get(api, path)
    _add_issues(series, 2, 12, code_types[0])
    many, many_queries = _get(api, path)

    assert len(few['results'][0]['active_issues']) == 2
    assert len(many['results'][0]['active_issues']) == 12
    assert many_queries == few_queries


@pytest.mark.parametrize('path', [
    '/api/series/name/test/issue/1/',
    '/api/series/name/test/issue/1/year/1990/',
    ON_SALE_WEEK,
])
def test_issue_list_queries_do_not_grow_with_the_issues(
        api, code_types, path):
    publisher = _publisher()
    for number in range(2):
        _add_issues(_series(publisher, number), number, number + 1,
                    code_types[0])
    few, few_queries = _get(api, path)
    for number in range(2, 12):
        _add_issues(_series(publisher, number), number, number + 1,
                    code_types[0])
    many, many_queries = _get(api, path)

    assert few['count'] == len(few['results']) == 2
    assert many['count'] == len(many['results']) == 12
    assert many_queries == few_queries


def test_publisher_list_queries_do_not_grow_with_the_publishers(api):
    for number in range(2):
        _publisher(number)
    few, few_queries = _get(api, '/api/publisher/')
    for number in range(2, 12):
        _publisher(number)
    many, many_queries = _get(api, '/api/publisher/')

    assert few['count'] == len(few['results']) == 2
    assert [row['country'] for row in many['results']] == [
        'p0', 'p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7', 'p8', 'p9', 'p10',
        'p11']
    assert many_queries == few_queries


def test_series_answer_lists_its_active_issues_in_order(api, code_types):
    shown, other = code_types
    series = _series(_publisher(), country=_country('it'),
                     language=_language('fr'))
    # Created against their order: the answer sorts by the sort code.
    brackets = _issue(series, 9, '52', volume='2', volume_not_printed=True,
                      display_volume_with_number=True)
    volume = _issue(series, 8, '52', volume='2',
                    display_volume_with_number=True)
    deleted = _issue(series, 7, '7', deleted=True)
    other_type = _issue(series, 4, '4')
    _code(other_type, other, 'X-4')
    one_deleted_code = _issue(series, 3, '3')
    _code(one_deleted_code, shown, 'C-3')
    _code(one_deleted_code, shown, 'C-3 old', deleted=True)
    two_codes = _issue(series, 2, '2')
    _code(two_codes, shown, 'C-2a')
    _code(two_codes, shown, 'C-2b')
    one_code = _issue(series, 1, '1')
    _code(one_code, shown, 'C-1')
    named = _issue(series, 5, '1', variant_of=one_code,
                   variant_name='Newsstand')
    _code(named, shown, 'C-5')
    unnamed = _issue(series, 6, '1', variant_of=one_code)

    detail, _ = _get(api, '/api/series/%d/' % series.id)
    search, _ = _get(api, '/api/series/name/test/')

    assert _issue_url(deleted) not in detail['active_issues']
    assert detail['active_issues'] == [
        _issue_url(issue) for issue in (
          one_code, two_codes, one_deleted_code, other_type, named, unnamed,
          volume, brackets)]
    assert detail['issue_descriptors'] == [
        '1 (C-1)', '2', '3 (C-3)', '4', '1 [Newsstand] (C-5)',
        '1 [unnamed variant]', 'v2#52', '[v2]#52']
    assert detail['country'] == 'it'
    assert detail['language'] == 'fr'
    assert search['results'] == [detail]


def test_series_answer_of_a_singleton_with_no_number(api):
    series = _series(_publisher(), is_singleton=True)
    issue = _issue(series, 1, '[nn]')

    answer, _ = _get(api, '/api/series/%d/' % series.id)

    assert answer['active_issues'] == [_issue_url(issue)]
    assert answer['issue_descriptors'] == ['']


def test_series_answer_with_issue_titles(api):
    series = _series(_publisher(), has_issue_title=True)
    _issue(series, 1, '1', title='The First Story')
    _issue(series, 2, '2')

    answer, _ = _get(api, '/api/series/%d/' % series.id)

    assert answer['issue_descriptors'] == ['1 - The First Story', '2']


def test_series_answer_without_issues(api):
    series = _series(_publisher())

    answer, _ = _get(api, '/api/series/%d/' % series.id)

    assert answer['active_issues'] == []
    assert answer['issue_descriptors'] == []


@pytest.mark.parametrize('path', [
    '/api/series/name/test/issue/1/',
    '/api/series/name/test/issue/1/year/1990/',
    ON_SALE_WEEK,
])
def test_issue_list_names_the_series_and_the_issue(api, code_types, path):
    shown, other = code_types
    publisher = _publisher()
    first = _series(publisher, 1)
    base = _issue(first, 1)
    _code(base, shown, 'C-1')
    _code(base, other, 'X-1')
    _code(base, shown, 'C-1 old', deleted=True)
    _issue(first, 2, variant_of=base)
    _issue(_series(publisher, 2, 'Other Test', year_began=2001), 1,
           variant_of=base, variant_name='Newsstand')

    answer, _ = _get(api, path)

    assert [(row['series_name'], row['descriptor'])
            for row in answer['results']] == [
        ('Other Test (2001 series)', '1 [Newsstand]'),
        ('Test Comics (1990 series)', '1 (C-1)'),
        ('Test Comics (1990 series)', '1 [unnamed variant]')]
