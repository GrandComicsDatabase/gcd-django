# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for recent cover uploads grouped by issue."""

from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from apps.gcd.models import Cover, Issue
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import CTYPES, CoverRevision

URL = '/api/v2/issues/recent-cover-uploads/'
NOW = datetime(2026, 12, 18, 12, tzinfo=UTC)
CUTOFF = NOW - timedelta(days=settings.API_V2_RECENT_COVER_UPLOAD_DAYS)


@pytest.fixture(autouse=True)
def fixed_clock():
    """Keep the request window reproducible down to its endpoints."""
    with patch('django.utils.timezone.now', return_value=NOW):
        yield


@override_settings(URL_SIGN_SECRET_KEY='test-secret')
def test_only_matching_scans_of_the_owning_issue_are_returned(
    api_client, issue, approved_cover
):
    """Include secondary scans without leaking the primary or its variants."""
    old = approved_cover(issue, CUTOFF, position=-1)
    first = approved_cover(issue, NOW)
    second = approved_cover(issue, NOW)
    approved_cover(issue, NOW, deleted=True)
    approved_cover(issue, NOW, limit_display=True)
    Issue.objects.create(
        series=issue.series,
        sort_code=2,
        variant_of=issue,
        variant_cover_status=1,
    )

    response = api_client.get(URL, {'approved__gte': NOW.isoformat()})

    assert response.status_code == 200
    assert response.data['count'] is None
    (result,) = response.data['results']
    assert result['id'] == issue.pk
    assert result['number'] == issue.number
    assert result['series'] == {
        'id': issue.series_id,
        'name': issue.series.name,
    }
    uploads = result['cover_uploads']
    assert [row['id'] for row in uploads] == [first.pk, second.pk]
    for row in uploads:
        assert row['approved'] == '2026-12-18T12:00:00Z'
        assert f'/w400/{row["id"]}.jpg?verify=' in row['cover_url']

    detail = api_client.get(reverse('api-v2-issue-detail', args=[issue.pk]))
    assert f'/w400/{old.pk}.jpg?verify=' in detail.data['cover_url']
    assert 'cover_uploads' not in detail.data


@pytest.mark.parametrize('params', [{}, {'approved__gte': CUTOFF.isoformat()}])
def test_window_includes_both_boundaries(
    api_client, issue, approved_cover, params
):
    """Ignore missing, future and expired approvals."""
    Cover.objects.create(issue=issue, last_upload=NOW)
    for stamp in (
        CUTOFF - timedelta(microseconds=1),
        NOW + timedelta(seconds=1),
    ):
        approved_cover(issue, stamp)
    first = approved_cover(issue, CUTOFF)
    last = approved_cover(issue, NOW)
    response = api_client.get(URL, params)
    assert response.status_code == 200
    (result,) = response.data['results']
    assert [c['id'] for c in result['cover_uploads']] == [last.pk, first.pk]


@pytest.mark.parametrize(
    'value',
    [
        '',
        'not-a-date',
        (CUTOFF - timedelta(seconds=1)).isoformat(),
        '2026-12-18T12:00:01Z',
    ],
)
def test_reject_invalid_lower_bound(api_client, db, value):
    """Bad input cannot widen the rolling window."""
    response = api_client.get(URL, {'approved__gte': value})
    assert response.status_code == 400
    assert 'approved__gte' in response.data


@override_settings(API_V2_RECENT_COVER_UPLOAD_DAYS=7)
def test_configured_window_applies_to_default_and_filter(
    api_client, issue, approved_cover
):
    """Apply the same configured limit to results and input validation."""
    cutoff = NOW - timedelta(days=7)
    earlier = cutoff - timedelta(seconds=1)
    approved_cover(issue, earlier)
    included = approved_cover(issue, cutoff)

    response = api_client.get(URL)
    (result,) = response.data['results']
    assert [c['id'] for c in result['cover_uploads']] == [included.pk]

    response = api_client.get(URL, {'approved__gte': earlier.isoformat()})
    assert response.status_code == 400
    assert '7-day window' in str(response.data['approved__gte'])


def test_exclude_issues_without_visible_uploads(
    api_client, issue, approved_cover
):
    """Hidden issues and issues with only hidden or old scans are absent."""
    approved_cover(issue, NOW, limit_display=True)
    approved_cover(issue, NOW, deleted=True)
    approved_cover(issue, CUTOFF - timedelta(days=1))
    hidden = Issue.objects.create(
        series=issue.series, sort_code=2, deleted=True
    )
    approved_cover(hidden, NOW)
    response = api_client.get(URL)
    assert response.status_code == 200
    assert response.data['results'] == []


@pytest.mark.parametrize('extra', [{}, {'cursor': ''}])
def test_paginate_distinct_issues(api_client, issue, approved_cover, extra):
    """A second matching scan must not shift the next issue off its page."""
    other = Issue.objects.create(series=issue.series, sort_code=2)
    approved_cover(issue, NOW)
    approved_cover(issue, NOW)
    approved_cover(other, NOW - timedelta(seconds=1))
    params = {'approved__gte': '2026-12-18T12:59:59+01:00', 'page_size': 1}
    first = api_client.get(URL, params | extra)
    assert first.status_code == 200
    assert first.data['count'] is None
    assert first.data['results'][0]['id'] == issue.pk
    assert len(first.data['results'][0]['cover_uploads']) == 2
    assert 'approved__gte=' in first.data['next']
    second = api_client.get(first.data['next'])
    assert second.status_code == 200
    assert second.data['results'][0]['id'] == other.pk
    assert second.data['next'] is None


def test_replacement_retains_cover_id(
    api_client, issue, approved_cover, record_cover_change
):
    """The same cover enters the window again when its scan is replaced."""
    cover = approved_cover(issue, CUTOFF)
    params = {'approved__gte': NOW.isoformat()}
    assert api_client.get(URL, params).data['results'] == []
    record_cover_change(cover, NOW, replacement=True)
    response = api_client.get(URL, params)
    (result,) = response.data['results']
    (scan,) = result['cover_uploads']
    assert scan['id'] == cover.pk
    assert scan['approved'] == '2026-12-18T12:00:00Z'
    assert scan['cover_url'].split('?')[0] == (
        f'{cover.get_base_url()}/w400/{cover.pk}.jpg'
    )
    (row,) = api_client.get(URL).data['results']
    (latest,) = row['cover_uploads']
    assert latest['id'] == cover.pk
    assert latest['approved'] == scan['approved']


def test_cursor_cannot_extend_window(api_client, issue, approved_cover):
    """An old next link cannot keep a specified lower bound valid."""
    other = Issue.objects.create(series=issue.series, sort_code=2)
    for owner in (issue, other):
        approved_cover(owner, CUTOFF)
    first = api_client.get(
        URL,
        {'cursor': '', 'page_size': 1, 'approved__gte': CUTOFF.isoformat()},
    )
    with patch(
        'django.utils.timezone.now', return_value=NOW + timedelta(seconds=1)
    ):
        response = api_client.get(first.data['next'])
    assert response.status_code == 400
    assert 'approved__gte' in response.data


def test_cursor_rechecks_default_window(api_client, issue, approved_cover):
    """Keep the next visible issue when the first two uploads age out."""
    second = Issue.objects.create(series=issue.series, sort_code=2)
    third = Issue.objects.create(series=issue.series, sort_code=3)
    for owner in (issue, second):
        approved_cover(owner, CUTOFF)
    approved_cover(third, NOW)
    first = api_client.get(URL, {'cursor': '', 'page_size': 1})
    with patch(
        'django.utils.timezone.now', return_value=NOW + timedelta(seconds=1)
    ):
        response = api_client.get(first.data['next'])
    assert response.status_code == 200
    (result,) = response.data['results']
    assert result['id'] == third.pk
    assert response.data['next'] is None


def test_delayed_variant_approval(
    api_client, client, issue, country, django_user_model, tmp_path, settings
):
    """A late approval lists the scan only under the newly created variant."""
    settings.MEDIA_ROOT = f'{tmp_path}/'
    (tmp_path / settings.NEW_COVERS_DIR).mkdir(parents=True)
    (tmp_path / settings.COVERS_DIR).mkdir(parents=True)
    uploader = django_user_model.objects.create_user('uploader')
    editor = django_user_model.objects.create_user('editor')
    for user in (uploader, editor):
        Indexer.objects.create(user=user, country=country)
    image = BytesIO()
    Image.new('RGB', (400, 600)).save(image, 'JPEG')

    assigned = CUTOFF - timedelta(days=1)
    with patch('django.utils.timezone.now', return_value=assigned):
        client.force_login(uploader)
        upload = client.post(
            reverse('upload_variant', args=[issue.pk]),
            {
                'scan': SimpleUploadedFile('cover.jpg', image.getvalue()),
                'source': 'Scanned myself',
                'variant_name': 'Cover B',
            },
        )
        assert upload.status_code == 302
        revision = CoverRevision.objects.get(issue=issue)
        revision.changeset.assign(approver=editor)

    with patch('apps.oi.models.update_count'):
        revision.changeset.approve()
    revision.refresh_from_db()
    assert revision.cover.last_upload < CUTOFF
    assert revision.cover.issue.variant_of_id == issue.pk

    response = api_client.get(URL, {'approved__gte': NOW.isoformat()})
    assert response.status_code == 200
    (row,) = response.data['results']
    assert row['id'] == revision.cover.issue_id
    (scan,) = row['cover_uploads']
    assert scan['id'] == revision.cover_id
    assert scan['approved'] == '2026-12-18T12:00:00Z'


def test_unapproved_or_uncommitted_revision(
    api_client, issue, record_cover_change
):
    """Exclude pending, discarded and uncommitted changes."""
    for state, committed in [
        (states.PENDING, True),
        (states.DISCARDED, False),
        (states.APPROVED, False),
    ]:
        revision = record_cover_change(Cover.objects.create(issue=issue), NOW)
        revision.changeset.state = state
        revision.changeset.save()
        revision.committed = committed
        revision.save()
    assert api_client.get(URL).data['results'] == []


def test_later_comment_is_not_a_new_approval(
    api_client, issue, record_cover_change
):
    """A later discussion leaves the old approval outside the window."""
    revision = record_cover_change(
        Cover.objects.create(issue=issue), NOW - timedelta(days=14)
    )
    change = revision.changeset
    change.comments.create(
        commenter=change.indexer,
        old_state=states.APPROVED,
        new_state=states.APPROVED,
        text='Follow-up',
    )
    assert api_client.get(URL).data['results'] == []


def test_only_uploads(api_client, issue, record_cover_change):
    """Ignore approvals that only move or delete an old cover."""
    for kind in ['two_issues', 'variant_add', 'cover']:
        cover = Cover.objects.create(issue=issue, deleted=kind == 'cover')
        rev = record_cover_change(cover, NOW)
        rev.changeset.change_type = CTYPES[kind]
        rev.changeset.save()
        rev.deleted = cover.deleted
        rev.save()
    assert api_client.get(URL).data['results'] == []


@pytest.mark.parametrize('cursor', [False, True])
def test_approval_order(api_client, issue, approved_cover, cursor):
    """Check ties and ignore hidden scans when ordering issues."""
    tied_first, tied_second, oldest = [
        Issue.objects.create(series=issue.series, sort_code=i)
        for i in range(2, 5)
    ]
    old = NOW - timedelta(hours=4)
    latest = NOW - timedelta(seconds=1)
    first = approved_cover(issue, old)
    last = approved_cover(issue, NOW)
    approved_cover(tied_first, latest)
    approved_cover(tied_second, latest)
    approved_cover(oldest, old)
    approved_cover(oldest, NOW, limit_display=True)
    approved_cover(oldest, NOW, deleted=True)
    approved_cover(oldest, NOW + timedelta(hours=1))
    params = {'page_size': 2}
    if cursor:
        params['cursor'] = ''
    page1 = api_client.get(URL, params).data
    page2 = api_client.get(page1['next']).data
    previous = api_client.get(page2['previous']).data
    assert [row['id'] for row in previous['results']] == [
        row['id'] for row in page1['results']
    ]
    rows = page1['results'] + page2['results']
    tied = [tied_first.pk, tied_second.pk]
    if not cursor:
        tied.reverse()
    assert [row['id'] for row in rows] == [issue.pk, *tied, oldest.pk]
    assert [scan['id'] for scan in rows[0]['cover_uploads']] == [
        last.pk,
        first.pk,
    ]
    assert page2['next'] is None
