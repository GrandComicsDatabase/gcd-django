# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Unit tests for v2 pagination helpers."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory
from rest_framework.throttling import AnonRateThrottle

from apps.api_v2 import pagination
from apps.api_v2.pagination import (
    CachedCountPaginator,
    PageTooDeep,
    V2IssuePageNumberPagination,
    V2PageNumberPagination,
)
from apps.gcd.models import Issue


class _DeltaView:
    """Minimal stand-in view that opts into no-count pagination."""

    def should_skip_exact_count(self, request):
        del request
        return True


def test_issue_pagination_skips_exact_count_for_delta_requests():
    """Delta issue pagination returns links without paying for COUNT(*)."""
    paginator = V2IssuePageNumberPagination()
    request = Request(APIRequestFactory().get('/api/v2/issues/?page=2'))

    page = paginator.paginate_queryset(
        list(range(120)),
        request,
        view=_DeltaView(),
    )
    response = paginator.get_paginated_response(page)

    assert page == list(range(50, 100))
    assert response.data['count'] is None
    assert response.data['next'] == 'http://testserver/api/v2/issues/?page=3'
    assert response.data['previous'] == 'http://testserver/api/v2/issues/'


# Deep pages, cursor walks and cached counts


@pytest.fixture
def max_offset(monkeypatch):
    """Page numbers reach 100 results in these tests."""
    monkeypatch.setattr(pagination, 'MAX_PAGE_OFFSET', 100)


def _paginate(url, paginator=None, view=None, rows=300):
    paginator = paginator or V2PageNumberPagination()
    request = Request(APIRequestFactory().get(url))
    return paginator.paginate_queryset(list(range(rows)), request, view=view)


@pytest.mark.parametrize(
    'url',
    [
        '/api/v2/issues/?page=2',  # rows 50-99
        '/api/v2/issues/?page=5&page_size=20',  # rows 80-99
    ],
)
def test_page_numbers_within_the_limit(max_offset, url):
    """Serve pages whose rows end before the limit."""
    assert _paginate(url)


@pytest.mark.parametrize(
    'url',
    [
        '/api/v2/issues/?page=3',  # from row 100
        '/api/v2/issues/?page=6&page_size=20',
        '/api/v2/issues/?page=last',  # row 250
    ],
)
def test_page_numbers_beyond_the_limit(max_offset, url):
    """Refuse pages past the limit with a 400 that names ?cursor=."""
    with pytest.raises(PageTooDeep) as refusal:
        _paginate(url)

    assert refusal.value.status_code == 400
    assert '?cursor=' in str(refusal.value.detail)


def test_the_limit_holds_without_counting_too(max_offset):
    """Refuse a deep page also in the no-count delta mode."""
    with pytest.raises(PageTooDeep):
        _paginate(
            '/api/v2/issues/?page=3',
            paginator=V2IssuePageNumberPagination(),
            view=_DeltaView(),
        )


def _issues(series, count, first=0):
    """Issues numbered from ``first``, sorted in reverse of their ids."""
    return [
        Issue.objects.create(
            number=str(n),
            sort_code=-n,
            series=series,
            title='',
            volume='',
            isbn='',
            valid_isbn='',
            variant_name='',
            barcode='',
            publication_date='',
            key_date='',
            on_sale_date='',
            indicia_frequency='',
            price='',
            editing='',
            notes='',
            indicia_printer_sourced_by='',
        )
        for n in range(first, first + count)
    ]


def test_a_deep_page_is_refused_with_a_hint(api_client, series, max_offset):
    """Answer a deep page of the issues route with page_too_deep."""
    response = api_client.get('/api/v2/issues/?page=3')

    assert response.status_code == 400
    assert response.data['detail'].code == 'page_too_deep'


def test_walking_a_list_with_the_cursor(api_client, series, max_offset):
    """Walk all issues by cursor, in id order and without a count."""
    issues = _issues(series, 5)

    response = api_client.get('/api/v2/issues/?cursor=&page_size=2')
    seen = [row['id'] for row in response.data['results']]
    assert response.data['count'] is None
    assert response.data['previous'] is None
    while response.data['next']:
        assert 'cursor=' in response.data['next']
        response = api_client.get(response.data['next'])
        assert response.status_code == 200
        seen += [row['id'] for row in response.data['results']]

    # ordered by id, not by the browse ordering of series and sort code
    assert seen == sorted(issue.id for issue in issues)


def test_the_cursor_keeps_the_filters(api_client, series, max_offset):
    """Apply the filters of the request to a cursor walk too."""
    issues = _issues(series, 3)

    response = api_client.get(
        f'/api/v2/issues/?cursor=&number={issues[1].number}'
    )

    assert [row['id'] for row in response.data['results']] == [issues[1].id]


def test_large_counts_are_cached_per_query(series, monkeypatch):
    """Count a large list once, and a list with other filters apart."""
    monkeypatch.setattr(pagination, 'COUNT_CACHE_MINIMUM', 2)
    _issues(series, 3)
    everything = Issue.objects.filter(deleted=False)

    with CaptureQueriesContext(connection) as queries:
        assert CachedCountPaginator(everything, 2).count == 3
        assert CachedCountPaginator(everything, 2).count == 3
        assert (
            CachedCountPaginator(everything.filter(number='1'), 2).count == 1
        )
    assert len(queries) == 2  # counted once, the filtered list on its own


def test_small_counts_are_not_cached(series):
    """Count a small list again on each request, so new rows show."""
    _issues(series, 3)

    assert CachedCountPaginator(Issue.objects.all(), 2).count == 3
    _issues(series, 1, first=3)
    assert CachedCountPaginator(Issue.objects.all(), 2).count == 4


def test_throttles_take_the_address_cloudflare_saw(settings):
    """Throttle by the address Cloudflare saw, the last forwarded one."""
    # One proxy, Cloudflare, in front of the site. settings_dev.py sets
    # this, but the CI settings start from settings.py, which does not.
    settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, 'NUM_PROXIES': 1}
    request = Request(
        APIRequestFactory().get(
            '/api/v2/issues/',
            HTTP_X_FORWARDED_FOR='10.9.8.7, 203.0.113.5',
            REMOTE_ADDR='172.70.1.1',
        )
    )

    assert AnonRateThrottle().get_ident(request) == '203.0.113.5'


def test_counting_an_empty_filter(db):
    """Count an empty id__in filter as 0, with no SQL to cache."""
    assert CachedCountPaginator(Issue.objects.filter(id__in=[]), 2).count == 0
