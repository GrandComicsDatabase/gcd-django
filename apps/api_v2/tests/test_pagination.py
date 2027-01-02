# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Unit tests for v2 pagination helpers."""

from datetime import UTC, datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils.http import http_date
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
from apps.gcd.models import Issue, Reprint, Story, StoryType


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


# Lists by ``created``


LISTS_BY_CREATED = {'stories': Story, 'issues': Issue, 'reprints': Reprint}


@pytest.fixture(params=LISTS_BY_CREATED)
def by_created(request, issue):
    """Return the address of a list, its model and a function ``add``.

    ``add`` creates a row for each day of June 2026 it is given and
    returns their ids. The list shows them in the reverse order of ids.
    """
    model = LISTS_BY_CREATED[request.param]
    series = issue.series
    Issue.objects.update(created=datetime(2000, 1, 1, tzinfo=UTC))

    def add(*days):
        """Create one row for each of ``days``."""
        ids = []
        issues = (
            [
                Issue.objects.create(number=str(n), sort_code=n, series=series)
                for n in range(2, 2 + len(days))
            ]
            if model is Reprint
            else []
        )
        story_type, _ = StoryType.objects.get_or_create(
            name='Comic Story', defaults={'sort_code': 19}
        )
        for n, day in enumerate(days):
            if model is Story:
                row = Story.objects.create(
                    title='Story',
                    issue=issue,
                    type=story_type,
                    sequence_number=100 - n,
                )
            elif model is Issue:
                row = Issue.objects.create(
                    number=str(n), sort_code=100 - n, series=series
                )
            else:
                row = Reprint.objects.create(
                    origin_issue=issue, target_issue=issues[-1 - n], notes=''
                )
            model.objects.filter(id=row.id).update(
                created=datetime(2026, 6, day, 12, tzinfo=UTC)
            )
            ids.append(row.id)
        return ids

    return f'/api/v2/{request.param}/', model, add


def _ids(response):
    """Return the ids of the rows of a list answer."""
    assert response.status_code == 200
    return [row['id'] for row in response.data['results']]


def _walk(api_client, url, params):
    """Return the ids of each page of a walk forward and of its way back."""
    response = api_client.get(url, {**params, 'cursor': ''})
    forward = [_ids(response)]
    assert response.data['previous'] is None
    while response.data['next']:
        response = api_client.get(response.data['next'])
        forward.append(_ids(response))
    back = [_ids(response)]
    while response.data['previous']:
        response = api_client.get(response.data['previous'])
        back.insert(0, _ids(response))
    return forward, back


@pytest.mark.parametrize('cursor', [{}, {'cursor': ''}])
@pytest.mark.parametrize('lookup', ['created__gte', 'created__gt'])
def test_a_row_modified_before_it_was_created_is_listed(
    api_client, by_created, lookup, cursor
):
    """An import can leave ``modified`` before ``created``."""
    url, model, add = by_created
    old, wanted = add(1, 10)
    modified = datetime(2026, 6, 10, 11, tzinfo=UTC)
    model.objects.filter(id=old).update(
        modified=datetime(2026, 6, 1, 12, tzinfo=UTC)
    )
    model.objects.filter(id=wanted).update(modified=modified)

    response = api_client.get(url, {lookup: '2026-06-10T11:30:00', **cursor})

    assert _ids(response) == [wanted]
    assert response.data['count'] == (None if cursor else 1)
    assert response['Last-Modified'] == http_date(modified.timestamp())


@pytest.mark.parametrize('near', [1, 4])
def test_a_walk_by_created_gives_each_row_once(
    api_client, by_created, monkeypatch, near
):
    """The ids and the dates of the rows are not in the same order."""
    monkeypatch.setattr(pagination, 'CURSOR_NEAR_IDS', near, raising=False)
    url, _, add = by_created
    days = (1, 5, 8, 2, 3, 9, 7, 4, 1)
    wanted = [pk for pk, day in zip(add(*days), days) if 3 <= day <= 8]

    forward, back = _walk(
        api_client,
        url,
        {
            'created__gte': '2026-06-03',
            'created__lte': '2026-06-08T12:00:00',
            'page_size': 2,
        },
    )

    assert sum(forward, []) == wanted
    assert len(forward) == 3
    assert sum(back, []) == wanted


def test_a_walk_up_to_a_date_stops_at_its_last_row(
    api_client, by_created, issue, monkeypatch
):
    """``created__lt`` alone also keeps the walk between two ids."""
    monkeypatch.setattr(pagination, 'CURSOR_NEAR_IDS', 1, raising=False)
    url, model, add = by_created
    rows = add(5, 1, 20, 2, 21, 22, 23)
    wanted = [rows[0], rows[1], rows[3]]
    if model is Issue:
        wanted.insert(0, issue.id)

    with CaptureQueriesContext(connection) as context:
        forward, back = _walk(
            api_client, url, {'created__lt': '2026-06-10', 'page_size': 2}
        )

    assert sum(forward, []) == wanted
    assert sum(back, []) == wanted
    table = model._meta.db_table
    assert [q for q in context if f'MAX(`{table}`.`id`)' in q['sql']]
    between = f'`{table}`.`id` BETWEEN {wanted[0]} AND {wanted[-1]}'
    assert [q for q in context if between in q['sql']]


def test_a_cursor_without_a_date_looks_up_no_bounds(api_client, by_created):
    """An empty ``created`` filter leaves the walk as it is."""
    url, _, add = by_created
    rows = add(1, 2)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(url, {'created__gte': '', 'cursor': ''})

    assert _ids(response)[-2:] == rows
    assert not [q for q in context if 'MIN(' in q['sql']]


def test_a_page_filled_near_the_cursor_looks_up_no_bounds(
    api_client, by_created
):
    """Both directions stop at the ids next to the cursor."""
    url, _, add = by_created
    rows = add(5, 6, 7, 8, 9)
    created = {'created__gte': '2026-06-05', 'page_size': 1, 'cursor': ''}

    with CaptureQueriesContext(connection) as context:
        first = api_client.get(url, created)
        second = api_client.get(first.data['next'])
        third = api_client.get(second.data['next'])
        back = api_client.get(third.data['previous'])

    assert [_ids(page) for page in (first, second, third, back)] == [
        rows[:1],
        rows[1:2],
        rows[2:3],
        rows[1:2],
    ]
    assert not [q for q in context if 'MIN(' in q['sql']]


def test_a_page_by_created_keeps_the_order_of_the_list(api_client, by_created):
    """Pages of a list by ``created`` are pieces of the whole list."""
    url, _, add = by_created
    rows = add(5, 1, 6, 7, 8, 2, 9)
    wanted = [rows[6], rows[4], rows[3], rows[2], rows[0]]
    created = {'created__gte': '2026-06-05'}

    assert _ids(api_client.get(url, created)) == wanted
    response = api_client.get(url, {**created, 'page_size': 2, 'page': 2})

    assert _ids(response) == wanted[2:4]
    assert response.data['count'] == 5
    assert 'page=3' in response.data['next']
    assert 'page=1' not in response.data['previous']
    assert _ids(api_client.get(response.data['next'])) == wanted[4:]
    assert _ids(api_client.get(response.data['previous'])) == wanted[:2]


@pytest.mark.parametrize('cursor, count', [({}, 0), ({'cursor': ''}, None)])
def test_no_row_created_in_the_dates(api_client, by_created, cursor, count):
    """A list by ``created`` without rows is an empty page, no error."""
    url, _, add = by_created
    add(1, 2)

    response = api_client.get(url, {'created__gte': '2026-06-20', **cursor})

    assert _ids(response) == []
    assert response.data['count'] == count
    assert response.data['next'] is None
    assert response.data['previous'] is None
