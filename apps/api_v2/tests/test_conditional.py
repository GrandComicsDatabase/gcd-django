# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for the conditional-request helpers in ``api_v2.utils``."""

from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils.http import http_date

from apps.api_v2.utils.conditional import make_etag, make_last_modified
from apps.gcd.models import Award, Issue, Series


class _DummyModel:
    """Minimal stand-in model with a mock default manager."""

    _meta = Mock(label_lower='tests.dummy')
    _default_manager = Mock()


def test_make_last_modified_uses_queryset_getter_for_list_result_set():
    """A custom queryset getter scopes list timestamps to view results."""
    default_qs = Mock(name='default_qs')
    filtered_qs = Mock(name='filtered_qs')
    ordered_qs = Mock(name='ordered_qs')
    values_qs = Mock(name='values_qs')

    _DummyModel._default_manager = Mock()
    _DummyModel._default_manager.all.return_value = default_qs
    filtered_qs.filter.return_value = filtered_qs
    filtered_qs.order_by.return_value = ordered_qs
    ordered_qs.values_list.return_value = values_qs
    values_qs.first.return_value = 'filtered-latest'

    queryset_getter = Mock(return_value=filtered_qs)
    last_modified = make_last_modified(
        _DummyModel,
        queryset_getter=queryset_getter,
    )

    assert last_modified(request='request') == 'filtered-latest'
    queryset_getter.assert_called_once_with('request', pk=None)
    _DummyModel._default_manager.all.assert_not_called()
    filtered_qs.filter.assert_called_once_with(deleted=False)
    filtered_qs.order_by.assert_called_once_with('-modified')
    ordered_qs.values_list.assert_called_once_with('modified', flat=True)
    values_qs.first.assert_called_once_with()


def test_make_last_modified_applies_soft_delete_to_custom_queryset():
    """Custom queryset getters still honor the helper's soft-delete rule."""
    raw_qs = Mock(name='raw_qs')
    visible_qs = Mock(name='visible_qs')
    ordered_qs = Mock(name='ordered_qs')
    values_qs = Mock(name='values_qs')

    raw_qs.filter.return_value = visible_qs
    visible_qs.order_by.return_value = ordered_qs
    ordered_qs.values_list.return_value = values_qs
    values_qs.first.return_value = 'visible-latest'

    queryset_getter = Mock(return_value=raw_qs)
    last_modified = make_last_modified(
        _DummyModel,
        queryset_getter=queryset_getter,
    )

    assert last_modified(request='request') == 'visible-latest'
    raw_qs.filter.assert_called_once_with(deleted=False)
    visible_qs.order_by.assert_called_once_with('-modified')
    ordered_qs.values_list.assert_called_once_with('modified', flat=True)
    values_qs.first.assert_called_once_with()


def test_make_last_modified_caches_request_local_list_result():
    """List requests reuse cached metadata within a single request."""
    qs = Mock(name='qs')
    ordered_qs = Mock(name='ordered_qs')
    values_qs = Mock(name='values_qs')
    latest = datetime(2026, 5, 3, 12, 0, 0)

    _DummyModel._default_manager = Mock()
    _DummyModel._default_manager.all.return_value = qs
    qs.filter.return_value = qs
    qs.order_by.return_value = ordered_qs
    ordered_qs.values_list.return_value = values_qs
    values_qs.first.return_value = latest

    class _Request:
        """Minimal request object with a stable path."""

        def get_full_path(self):
            return '/api/v2/issues/'

    request = _Request()
    last_modified = make_last_modified(_DummyModel)

    assert last_modified(request=request) == latest
    assert last_modified(request=request) == latest
    qs.filter.assert_called_once_with(deleted=False)
    qs.order_by.assert_called_once_with('-modified')
    ordered_qs.values_list.assert_called_once_with('modified', flat=True)
    values_qs.first.assert_called_once_with()


def test_conditional_helpers_treat_an_unparsable_pk_as_a_missing_row():
    """A pk the model cannot parse gives no validators and no query."""
    last_modified = make_last_modified(Award)
    etag = make_etag(Award)

    assert last_modified(request='request', pk='recipients') is None
    assert etag(request='request', pk='recipients') is None


def _issue_changed(series, sort_code, day, deleted=False):
    """Create an issue whose last change is of that day of June 2026."""
    issue = Issue.objects.create(
        number=str(sort_code),
        sort_code=sort_code,
        series=series,
        deleted=deleted,
    )
    changed = datetime(2026, 6, day, tzinfo=UTC)
    Issue.objects.filter(id=issue.id).update(modified=changed)
    return changed


# The query that reads the newest change in the index on ``modified``.
NEWEST_CHANGE = 'SELECT `gcd_issue`.`modified` '


def test_issues_of_a_series_read_only_its_own_changes(api_client, series):
    """``?series=`` takes ``Last-Modified`` from the issues of the series."""
    other = Series.objects.create(
        name='Other Series',
        sort_name='Other Series',
        year_began=1990,
        publication_dates='',
        notes='',
        tracking_notes='',
        country=series.country,
        language=series.language,
        publisher=series.publisher,
    )
    _issue_changed(series, 1, 3)
    newest = _issue_changed(series, 2, 8)
    _issue_changed(series, 3, 5)
    _issue_changed(series, 4, 20, deleted=True)
    _issue_changed(other, 1, 25)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get('/api/v2/issues/', {'series': series.id})

    statements = [query['sql'] for query in context]
    assert [sql for sql in statements if 'MAX(`gcd_issue`.`modified`)' in sql]
    assert not [sql for sql in statements if sql.startswith(NEWEST_CHANGE)]
    assert response['Last-Modified'] == http_date(newest.timestamp())
    again = api_client.get(
        '/api/v2/issues/',
        {'series': series.id},
        HTTP_IF_NONE_MATCH=response['ETag'],
    )
    assert again.status_code == 304


@pytest.mark.parametrize('params', [{}, {'series': ''}])
def test_issues_of_every_series_read_the_newest_change_in_the_index(
        api_client, series, params):
    """Without a series, ``Last-Modified`` is the first row by ``modified``."""
    _issue_changed(series, 1, 3)
    newest = _issue_changed(series, 2, 8)
    _issue_changed(series, 3, 5)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get('/api/v2/issues/', params)

    statements = [query['sql'] for query in context]
    assert not [sql for sql in statements if 'MAX(' in sql]
    assert [sql for sql in statements if sql.startswith(NEWEST_CHANGE)]
    assert response['Last-Modified'] == http_date(newest.timestamp())
