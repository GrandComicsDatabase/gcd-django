"""Advanced Search Issue totals and page fetching."""

import re
from unittest.mock import MagicMock

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.db import connection
from django.db.models import QuerySet
from django.http import HttpResponse
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.gcd.views import ResponsePaginator, search
from apps.stddata.models import Country, Language


PROCESS = '/search/advanced/process/'
SERIES = 'Exact Count Fixture'

# The start of the page select of an Advanced Query on MySQL: an
# optimizer hint that gives the range optimizer the memory for the list
# of the matching ids (search._range_memory_for_id_lists).
PAGE_HINT = 'select /*+ set_var(range_optimizer_max_mem_size='


def page_select_start():
    """
    Return how the page select of an Advanced Query starts on the test
    database, in lower case: with PAGE_HINT on MySQL, with no hint on
    MariaDB, which has no such variable.
    """
    if connection.mysql_is_mariadb:
        return 'select distinct '
    return PAGE_HINT


def request_for(target='issue', **values):
    request = RequestFactory().get(
        PROCESS, dict(target=target, series=SERIES, method='iexact', **values))
    request.user = AnonymousUser()
    return request


@pytest.fixture
def count_series(db):
    country, _ = Country.objects.get_or_create(
        code='xt', defaults={'name': 'Count fixture country'})
    language, _ = Language.objects.get_or_create(
        code='zzt', defaults={'name': 'Count fixture language'})
    publisher = Publisher.objects.create(
        country=country, name='Count Fixture Publisher', year_began=1991)
    return Series.objects.create(
        name=SERIES, sort_name=SERIES, year_began=1991,
        publisher=publisher, country=country, language=language)


@pytest.mark.django_db
def test_advanced_issue_count_and_page_queries(client, count_series):
    Issue.objects.bulk_create([
        Issue(series=count_series, number=str(i), sort_code=i, deleted=(i == 103))
        for i in range(1, 104)
    ])
    matching = list(Issue.objects.filter(series=count_series, deleted=False)
                    .order_by('-sort_code'))

    # An out-of-range request shows the last page: the header's paginator
    # clamps to page two and the table shows the rows of that page. The
    # count reuse does not change either paginator.
    for requested_page, header_page, visible, absent, has_next, slice_count in (
        (1, 1, matching[:100], matching[100], True, 1),
        (2, 2, matching[-2:], matching[-3], False, 1),
        (99, 2, matching[-2:], matching[-3], False, 1),
    ):
        with CaptureQueriesContext(connection) as captured:
            response = client.get(PROCESS, {
                'target': 'issue', 'series': SERIES, 'method': 'iexact',
                'sort': '-issue', 'page': requested_page,
            })
        assert response.status_code == 200
        page = response.context['page']
        assert page.number == header_page
        assert page.paginator.count == 102
        assert page.paginator.per_page == 100
        table = response.context['table']
        records = [row.record for row in table.paginated_rows]
        assert table.page.has_next() == has_next
        assert [record.pk for record in records] == [issue.pk for issue in visible]
        with CaptureQueriesContext(connection) as related_reads:
            for record in records:
                assert not record.get_deferred_fields()
                assert record.series.publisher == count_series.publisher
        assert not related_reads
        body = response.content.decode()
        for issue in visible:
            assert f'href="{issue.get_absolute_url()}"' in body
        assert f'href="{absent.get_absolute_url()}"' not in body

        counts = []
        page_selects = []
        hydrations = []
        for stat in captured:
            sql = stat['sql'].lower().replace('`', '').replace('"', '')
            if re.match(r'\s*select count\(\*\) from \(select distinct gcd_issue\.id\b',
                        sql):
                counts.append(sql)
            # On MySQL the page select, and only it, starts with an
            # optimizer hint (search._range_memory_for_id_lists); the
            # hint selects no column.
            page_sql = re.sub(r'^select /\*\+.*?\*/\s*', 'select ', sql)
            if (page_sql.startswith('select distinct gcd_issue.id')
                    and 'limit 101' in sql):
                assert sql.startswith(page_select_start())
                page_selects.append(page_sql.split(' from ', 1)[0])
            else:
                assert '/*+' not in sql, sql
            if sql.startswith('select gcd_issue.id') and 'gcd_issue.id in (' in sql:
                hydrations.append(sql)
        assert len(counts) == 1
        assert re.match(
            r'\s*select count\(\*\) from \(select distinct gcd_issue\.id'
            r'(?:\s+as\s+\w+)?\s+from\b', counts[0])
        assert len(page_selects) == slice_count
        for projection in page_selects:
            assert 'gcd_series.sort_name' in projection
            assert 'gcd_issue.sort_code' in projection
            assert 'gcd_issue.notes' not in projection
            assert 'gcd_publisher.' not in projection
        assert len(hydrations) == 1
        assert 'join gcd_series' in hydrations[0] and 'join gcd_publisher' in hydrations[0]
        assert ' order by ' not in hydrations[0]


@pytest.mark.django_db
def test_advanced_issue_count_deduplicates_story_matches(client, count_series):
    first, second, nonmatch, deleted = [
        Issue.objects.create(
            series=count_series, number=str(i), sort_code=i, deleted=(i == 4))
        for i in range(1, 5)
    ]
    story_type, _ = StoryType.objects.get_or_create(
        name='count-test-sequence', defaults={'sort_code': 99001})
    Story.objects.bulk_create([
        Story(issue=issue, type=story_type, sequence_number=sequence,
              title='Matching Story', deleted=is_deleted)
        for issue, sequence, is_deleted in [
            (first, 0, False), (first, 1, False), (second, 0, False),
            (nonmatch, 0, True), (deleted, 0, False),
        ]
    ])
    search_args = {'title': 'Matching Story', 'order1': 'series'}
    items, _ = search.do_advanced_search(request_for(**search_args))
    joined_ids = items.order_by().values_list('pk', flat=True)
    joined_ids.query.distinct = False
    assert sorted(joined_ids) == [first.pk, first.pk, second.pk]

    response = client.get(PROCESS, dict(
        target='issue', series=SERIES, method='iexact', **search_args))

    assert response.status_code == 200
    assert response.context['page'].paginator.count == 2
    assert [row.record.pk for row in response.context['table'].paginated_rows] == [
        first.pk, second.pk,
    ]


@pytest.mark.django_db
def test_advanced_issue_count_leaves_multibrand_ordering_unchanged(
    client, count_series,
):
    issue = Issue.objects.create(series=count_series, number='1', sort_code=1)
    middle = Issue.objects.create(series=count_series, number='2', sort_code=2)
    group = count_series.publisher.brandgroup_set.create(name='Fixture Group')
    issue.brand_emblem.add(group.brand_set.create(name='First Emblem'),
                           group.brand_set.create(name='Third Emblem'))
    middle.brand_emblem.add(group.brand_set.create(name='Second Emblem'))

    response = client.get(PROCESS, {
        'target': 'issue', 'series': SERIES, 'method': 'iexact', 'order1': 'brand',
    })

    assert response.status_code == 200
    assert response.context['page'].paginator.count == 2
    assert [row.record.pk for row in response.context['table'].paginated_rows] == [
        issue.pk, middle.pk, issue.pk,
    ]


@pytest.mark.django_db
def test_advanced_issue_count_with_populated_keywords(client, count_series):
    issue = Issue.objects.create(series=count_series, number='1', sort_code=1)
    Issue.objects.create(series=count_series, number='2', sort_code=2)
    issue.keywords.add('count-test-keyword')

    response = client.get(PROCESS, {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'keywords': 'count-test-keyword',
    })

    assert response.status_code == 200
    assert response.context['page'].paginator.count == 1
    assert [row.record.pk for row in response.context['table'].paginated_rows] == [
        issue.pk,
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(('options', 'status'), [
    ({'sort': 'issue', '_export': 'db_json'}, 403),
    ({'sort': 'issue', 'per_page': 101}, 200),
])
def test_advanced_issue_page_keeps_original_fetch_outside_optimized_scope(
    client, count_series, monkeypatch, options, status,
):
    issue = Issue.objects.create(series=count_series, number='1', sort_code=1)
    hydrate = MagicMock(side_effect=AssertionError('Should use the original fetch'))
    monkeypatch.setattr(QuerySet, 'in_bulk', hydrate)

    response = client.get(PROCESS, dict(
        target='issue', series=SERIES, method='iexact', **options))

    assert response.status_code == status
    hydrate.assert_not_called()
    if status == 200:
        assert [row.record.pk for row in response.context['table'].paginated_rows] == [
            issue.pk,
        ]


@pytest.mark.django_db
def test_advanced_issue_page_keeps_original_fetch_for_unordered_rows(
    count_series, monkeypatch,
):
    """
    Unordered rows keep the original fetch (#1128): an id slice of an
    unordered DISTINCT query is no defined page. An Advanced Query is
    always ordered now (its order ends with the id), so the rows here
    are made unordered directly.
    """
    issue = Issue.objects.create(series=count_series, number='1',
                                 sort_code=1)
    hydrate = MagicMock(
        side_effect=AssertionError('Should use the original fetch'))
    monkeypatch.setattr(QuerySet, 'in_bulk', hydrate)

    data = search._AdvancedPageData(
        Issue.objects.filter(series=count_series).order_by(),
        Issue.objects.all())

    assert [row.pk for row in data[0:101]] == [issue.pk]
    hydrate.assert_not_called()


@pytest.mark.django_db
def test_advanced_issue_page_refetches_if_hydration_is_incomplete(
    client, count_series, monkeypatch,
):
    issue = Issue.objects.create(series=count_series, number='1', sort_code=1)
    hydrate = MagicMock(return_value={})
    monkeypatch.setattr(QuerySet, 'in_bulk', hydrate)

    response = client.get(PROCESS, {
        'target': 'issue', 'series': SERIES, 'method': 'iexact', 'sort': 'issue',
    })

    assert response.status_code == 200
    hydrate.assert_called_once_with([issue.pk])
    assert [row.record.pk for row in response.context['table'].paginated_rows] == [
        issue.pk,
    ]


def test_paginator_uses_a_known_zero_without_counting():
    class EmptyResults(list):
        def count(self):
            pytest.fail('The paginator should use the known zero count')

    response_paginator = ResponsePaginator(EmptyResults(), known_count=0)
    page = response_paginator.paginate(request_for(page=99))
    assert page.number == 1
    assert page.paginator.count == 0
    assert page.start_index() == page.end_index() == 0


@pytest.mark.parametrize(('target', 'count', 'page_size'), [
    ('issue', 50000, 100),
    ('issue', 50001, None),
    ('cover', 101, 50),
    ('issue_cover', 101, 50),
])
def test_guard_and_cover_page_sizes(monkeypatch, target, count, page_size):
    items = MagicMock()
    cleared_order = items.order_by.return_value
    row_ids = cleared_order.values.return_value
    id_count = row_ids.distinct.return_value.count
    id_count.return_value = count
    rendered = HttpResponse('results')
    rejected = HttpResponse('too many')
    render_results = MagicMock(return_value=rendered)
    render_error = MagicMock(return_value=rejected)
    monkeypatch.setattr(search, 'do_advanced_search', lambda req: (items, target))
    monkeypatch.setattr(search, 'generic_sortable_list', render_results)
    monkeypatch.setattr(search, 'render_error', render_error)
    monkeypatch.setattr(search, 'AdvancedSearchIssueTable', MagicMock())
    monkeypatch.setattr(search, 'CoverIssuePublisherEditTable', MagicMock())

    response = search.process_advanced(request_for(target))
    items.order_by.assert_called_once_with()
    cleared_order.values.assert_called_once_with('pk')
    row_ids.distinct.assert_called_once_with()
    id_count.assert_called_once_with()
    items.count.assert_not_called()
    if page_size is None:
        assert response is rejected
        assert 'More than 50,000 results' in render_error.call_args.args[1]
        render_results.assert_not_called()
    else:
        assert response is rendered
        render_error.assert_not_called()
        render_results.assert_called_once()
        call = render_results.call_args
        assert call.kwargs['known_count'] == count
        size = call.args[5] if len(call.args) > 5 else call.kwargs.get('per_page', 100)
        assert size == page_size


@pytest.mark.parametrize(('count', 'allowed'), [(50000, True), (50001, False)])
def test_dedicated_csv_counts_issues_once(monkeypatch, count, allowed):
    request = request_for()
    request.user = User()
    items = MagicMock(model=Issue)
    cleared_order = items.order_by.return_value
    id_count = cleared_order.values.return_value.distinct.return_value.count
    id_count.return_value = count
    render_csv = MagicMock(return_value=HttpResponse('csv'))
    render_error = MagicMock(return_value=HttpResponse('too many'))
    monkeypatch.setattr(search, 'do_advanced_search',
                        lambda req: (items, 'issue'))
    monkeypatch.setattr(search, 'raw_export_response', render_csv)
    monkeypatch.setattr(search, 'render_error', render_error)

    response = search.process_advanced(request, export_csv=True)
    cleared_order.values.assert_called_once_with('pk')
    id_count.assert_called_once_with()
    items.count.assert_not_called()
    if not allowed:
        assert response is render_error.return_value
        assert 'More than 50,000 results' in render_error.call_args.args[1]
        items.values.assert_not_called()
        render_csv.assert_not_called()
        return

    assert response is render_csv.return_value
    render_error.assert_not_called()
    render_csv.assert_called_once_with(items, 'db_csv')


def test_random_result_still_redirects_before_rendering(monkeypatch):
    items = MagicMock()
    items.count.return_value = 1
    item = items.order_by.return_value.__getitem__.return_value
    item.get_absolute_url.return_value = '/issue/234/'
    render_results = MagicMock()
    monkeypatch.setattr(search, 'do_advanced_search', lambda req: (items, 'issue'))
    monkeypatch.setattr(search, 'generic_sortable_list', render_results)

    response = search.process_advanced(request_for(random_search='on'))
    assert response.status_code == 302
    assert response['Location'] == '/issue/234/'
    render_results.assert_not_called()
