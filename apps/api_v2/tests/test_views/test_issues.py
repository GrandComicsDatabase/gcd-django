# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for the issue v2 endpoints."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest import mock

from django.urls import reverse
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from apps.api_v2.serializers.issues import _cover_url
from apps.api_v2.views.issues import IssueViewSet
from apps.gcd.models import (
    Brand,
    Cover,
    IndiciaPublisher,
    Issue,
    Story,
    StoryType,
)
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, CoverRevision
from apps.stats.models import CountStats


def _create_issue(
    series,
    *,
    number,
    key_date,
    on_sale_date,
    sort_code,
    isbn='',
    barcode='',
    deleted=False,
):
    """Create a minimal issue row for view tests."""
    return series.issue_set.model.objects.create(
        number=number,
        title='',
        volume='',
        isbn=isbn,
        valid_isbn='',
        variant_name='',
        barcode=barcode,
        publication_date='',
        key_date=key_date,
        on_sale_date=on_sale_date,
        sort_code=sort_code,
        indicia_frequency='',
        price='',
        editing='',
        notes='',
        indicia_printer_sourced_by='',
        series=series,
        deleted=deleted,
    )


def test_issue_list_returns_paginated_results(
    api_client, issue, publisher, country
):
    """The list endpoint is anon-readable and paginated."""
    issue.series.is_comics_publication = True
    issue.series.save()
    indicia_publisher = IndiciaPublisher.objects.create(
        name='Test Indicia',
        year_began=1960,
        notes='',
        parent=publisher,
        country=country,
    )
    brand = Brand.objects.create(
        name='Test Brand',
        year_began=1960,
        notes='',
    )
    issue.title = 'Issue Title'
    issue.key_date = '2024-01-01'
    issue.on_sale_date = '2024-01-08'
    issue.editing = 'Editor One; Editor Two'
    issue.indicia_publisher = indicia_publisher
    issue.save()
    issue.brand_emblem.add(brand)
    issue.keywords.add('alpha')
    cover = Cover.objects.create(issue=issue)

    response = api_client.get(reverse('api-v2-issue-list'))

    assert response.status_code == 200
    assert response.data['count'] == 1
    assert response.data['next'] is None
    assert response.data['previous'] is None
    assert len(response.data['results']) == 1
    assert response.data['results'][0]['id'] == issue.pk
    assert response.data['results'][0]['series'] == {
        'id': issue.series_id,
        'name': issue.series.name,
    }
    assert response.data['results'][0]['editing_credits'] == [
        'Editor One',
        'Editor Two',
    ]
    assert response.data['results'][0]['cover_url'] == (
        f'{cover.get_base_url()}/w400/{cover.id}.jpg'
    )
    assert 'stories' not in response.data['results'][0]


def test_issue_detail_returns_expected_payload(
    api_client, issue, publisher, country
):
    """The detail endpoint returns the issue serializer payload."""
    issue.series.is_comics_publication = True
    issue.series.save()
    indicia_publisher = IndiciaPublisher.objects.create(
        name='Test Indicia',
        year_began=1960,
        notes='',
        parent=publisher,
        country=country,
    )
    brand = Brand.objects.create(
        name='Test Brand',
        year_began=1960,
        notes='',
    )
    story_type, _ = StoryType.objects.get_or_create(
        name='Comic Story',
        defaults={'sort_code': 19},
    )
    issue.title = 'Issue Title'
    issue.volume = '2'
    issue.variant_name = 'Direct Market'
    issue.publication_date = 'January 2024'
    issue.key_date = '2024-01-01'
    issue.on_sale_date = '2024-01-08'
    issue.price = '$4.99'
    issue.page_count = Decimal('32.000')
    issue.editing = 'Editor One; Editor Two'
    issue.indicia_publisher = indicia_publisher
    issue.isbn = '1111111111111'
    issue.barcode = '12345'
    issue.rating = 'Teen'
    issue.indicia_frequency = 'Monthly'
    issue.notes = 'Issue notes'
    issue.save()
    issue.brand_emblem.add(brand)
    issue.keywords.add('alpha', 'beta')
    story = Story.objects.create(
        title='Lead Story',
        feature='Feature Text',
        sequence_number=1,
        page_count=Decimal('10.000'),
        script='Writer One; Writer Two',
        pencils='Penciler One',
        inks='Inker One',
        colors='Colorist One',
        letters='Letterer One',
        editing='Story Editor',
        job_number='JOB-1',
        genre='superhero',
        characters='Batman',
        synopsis='Story synopsis',
        reprint_notes='',
        notes='Story notes',
        issue=issue,
        type=story_type,
    )
    story.keywords.add('story-alpha')

    response = api_client.get(
        reverse('api-v2-issue-detail', kwargs={'pk': issue.pk}),
    )

    assert response.status_code == 200
    assert response.data['id'] == issue.pk
    assert response.data['series'] == {
        'id': issue.series_id,
        'name': issue.series.name,
    }
    assert response.data['editing_credits'] == ['Editor One', 'Editor Two']
    assert response.data['brand_emblems'] == [
        {'id': brand.pk, 'name': brand.name},
    ]
    assert len(response.data['stories']) == 1
    assert response.data['stories'][0]['id'] == story.pk
    assert response.data['stories'][0]['type'] == {
        'id': story_type.pk,
        'name': story_type.name,
    }


def test_issue_list_applies_filter_query_params(api_client, issue, publisher):
    """The list endpoint applies django-filter query params."""
    issue.key_date = '2024-01-01'
    issue.on_sale_date = '2024-01-08'
    issue.isbn = '1111111111111'
    issue.barcode = '12345'
    issue.save()
    other_series = issue.series.__class__.objects.create(
        name='Other Series',
        sort_name='Other Series',
        year_began=1991,
        publication_dates='1991 - present',
        notes='',
        tracking_notes='',
        country=issue.series.country,
        language=issue.series.language,
        publisher=publisher,
    )
    _create_issue(
        other_series,
        number='1',
        key_date='2024-01-01',
        on_sale_date='2024-01-08',
        sort_code=1,
        isbn='1111111111111',
        barcode='12345',
    )

    response = api_client.get(
        reverse('api-v2-issue-list'),
        {
            'series': str(issue.series.pk),
            'number': '1',
            'isbn': '1111111111111',
            'barcode': '12345',
        },
    )

    assert response.status_code == 200
    assert response.data['count'] == 1
    assert response.data['results'][0]['id'] == issue.pk


def test_issue_list_applies_on_sale_iso_week_query_param(api_client, issue):
    """The list endpoint supports ISO-week on-sale filtering."""
    issue.key_date = '2025-03-17'
    issue.on_sale_date = '2025-03-17'
    issue.save()
    _create_issue(
        issue.series,
        number='2',
        key_date='2025-03-24',
        on_sale_date='2025-03-24',
        sort_code=2,
    )

    response = api_client.get(
        reverse('api-v2-issue-list'),
        {'on_sale_iso_week': '2025-W12'},
    )

    assert response.status_code == 200
    assert response.data['count'] == 1
    assert response.data['results'][0]['id'] == issue.pk


def test_issue_list_rejects_invalid_on_sale_iso_week(api_client, db):
    """Malformed ISO-week values return a validation error."""
    response = api_client.get(
        reverse('api-v2-issue-list'),
        {'on_sale_iso_week': '2025-12'},
    )

    assert response.status_code == 400
    assert response.data == {
        'on_sale_iso_week': ['Enter a valid ISO week in YYYY-Www format.'],
    }


def test_issue_list_rejects_invalid_variant_boolean(api_client, db):
    """Malformed variant values return a validation error."""
    response = api_client.get(
        reverse('api-v2-issue-list'),
        {'variant_of': 'not-a-boolean'},
    )

    assert response.status_code == 400
    assert response.data == {
        'variant_of': ['Enter either true or false.'],
    }


def test_issue_schema_documents_on_sale_iso_week_examples(api_client, db):
    """The issue schema documents both range and ISO-week query styles."""
    response = api_client.get(
        reverse('api-v2-schema'),
        {'format': 'json'},
    )

    assert response.status_code == 200
    schema = json.loads(response.content)
    parameters = {
        parameter['name']: parameter
        for parameter in schema['paths']['/api/v2/issues/']['get'][
            'parameters'
        ]
    }

    assert (
        parameters['on_sale_date__gte']['examples']['RangeStart']['value']
        == '2025-03-17'
    )
    assert (
        parameters['on_sale_date__lte']['examples']['RangeEnd']['value']
        == '2025-03-23'
    )
    assert (
        parameters['on_sale_iso_week']['examples']['IsoWeek']['value']
        == '2025-W12'
    )


def test_issue_list_uses_variant_base_cover_url(api_client, issue):
    """Variant issues reuse the base issue cover when configured to do so."""
    issue.series.is_comics_publication = True
    issue.series.save()
    base = issue
    base.key_date = '2024-01-01'
    base.on_sale_date = '2024-01-08'
    base.save()
    cover = Cover.objects.create(issue=base)
    variant = _create_issue(
        issue.series,
        number='1/A',
        key_date='2024-01-02',
        on_sale_date='2024-01-09',
        sort_code=2,
    )
    variant.variant_of = base
    variant.variant_cover_status = 1
    variant.save()

    response = api_client.get(reverse('api-v2-issue-list'))

    assert response.status_code == 200
    assert response.data['count'] == 2
    assert response.data['results'][1]['id'] == variant.pk
    assert response.data['results'][1]['cover_url'] == (
        f'{cover.get_base_url()}/w400/{cover.id}.jpg'
    )


def test_issue_cover_url_is_the_cover_shown_first(api_client, issue):
    """The cover URL is the cover an editor chose to show first."""
    issue.series.is_comics_publication = True
    issue.series.save()
    Cover.objects.create(issue=issue)
    chosen = Cover.objects.create(issue=issue)
    Cover.objects.filter(id=chosen.id).update(position=-1)
    expected = f'{chosen.get_base_url()}/w400/{chosen.id}.jpg'

    list_response = api_client.get(reverse('api-v2-issue-list'))
    detail_response = api_client.get(
        reverse('api-v2-issue-detail', kwargs={'pk': issue.pk})
    )

    assert list_response.data['results'][0]['cover_url'] == expected
    assert detail_response.data['cover_url'] == expected
    assert _cover_url(Issue.objects.get(pk=issue.pk)) == expected


def test_variant_cover_url_is_the_base_cover_shown_first(api_client, issue):
    """A variant that reuses the base cover gets the one shown first."""
    issue.series.is_comics_publication = True
    issue.series.save()
    Cover.objects.create(issue=issue)
    chosen = Cover.objects.create(issue=issue)
    Cover.objects.filter(id=chosen.id).update(position=-1)
    variant = _create_issue(
        issue.series,
        number='1/A',
        key_date='2024-01-02',
        on_sale_date='2024-01-09',
        sort_code=2,
    )
    variant.variant_of = issue
    variant.variant_cover_status = 1
    variant.save()
    expected = f'{chosen.get_base_url()}/w400/{chosen.id}.jpg'

    response = api_client.get(
        reverse('api-v2-issue-detail', kwargs={'pk': variant.pk})
    )

    assert response.data['cover_url'] == expected
    assert _cover_url(Issue.objects.get(pk=variant.pk)) == expected


def test_issue_list_queryset_uses_id_based_series_ordering():
    """The list queryset avoids the costly related-series default sort."""
    assert IssueViewSet.queryset.query.order_by == (
        'series_id',
        'sort_code',
        'id',
    )


def test_issue_list_queryset_uses_modified_ordering_for_delta_filters():
    """Modified delta requests switch to an index-friendly ordering."""
    view = IssueViewSet()
    request = APIRequestFactory().get(
        '/api/v2/issues/',
        {'modified__gt': '2025-01-01T00:00:00Z'},
    )
    view.request = Request(request)
    view.action = 'list'

    queryset = view.get_queryset()

    assert queryset.query.order_by == ('modified', 'id')


def test_issue_list_queryset_uses_variant_ordering_for_variant_filter():
    """Variant-only requests switch to variant-group ordering."""
    view = IssueViewSet()
    request = APIRequestFactory().get(
        '/api/v2/issues/',
        {'variant_of': 'true'},
    )
    view.request = Request(request)
    view.action = 'list'

    queryset = view.get_queryset()

    assert queryset.query.order_by == ('variant_of_id', 'sort_code', 'id')


def test_issue_list_skips_exact_count_for_modified_delta_filters():
    """Modified delta requests opt into no-count pagination."""
    view = IssueViewSet()
    request = APIRequestFactory().get(
        '/api/v2/issues/',
        {'modified__gt': '2025-01-01T00:00:00Z'},
    )

    assert view.should_skip_exact_count(Request(request)) is True


def test_issue_endpoints_hide_soft_deleted_records(api_client, issue):
    """Soft-deleted issues disappear from list and detail responses."""
    visible = issue
    visible.key_date = '2024-01-01'
    visible.on_sale_date = '2024-01-08'
    visible.save()
    deleted = _create_issue(
        issue.series,
        number='2',
        key_date='2024-01-02',
        on_sale_date='2024-01-09',
        sort_code=2,
        deleted=True,
    )

    list_response = api_client.get(reverse('api-v2-issue-list'))
    detail_response = api_client.get(
        reverse('api-v2-issue-detail', kwargs={'pk': deleted.pk}),
    )

    assert list_response.status_code == 200
    assert list_response.data['count'] == 1
    assert list_response.data['results'][0]['id'] == visible.pk
    assert detail_response.status_code == 404


def test_issue_list_returns_304_for_if_modified_since(
    authenticated_client,
    issue,
):
    """List responses support Last-Modified cache validation."""
    response = authenticated_client.get(reverse('api-v2-issue-list'))

    assert response.status_code == 200
    assert 'Last-Modified' in response
    assert 'ETag' in response

    cached_response = authenticated_client.get(
        reverse('api-v2-issue-list'),
        HTTP_IF_MODIFIED_SINCE=response['Last-Modified'],
    )

    assert cached_response.status_code == 304
    assert cached_response.content == b''


def test_issue_detail_returns_304_for_if_none_match(
    authenticated_client,
    issue,
):
    """Detail responses support ETag cache validation."""
    response = authenticated_client.get(
        reverse('api-v2-issue-detail', kwargs={'pk': issue.pk}),
    )

    assert response.status_code == 200
    assert 'Last-Modified' in response
    assert 'ETag' in response

    cached_response = authenticated_client.get(
        reverse('api-v2-issue-detail', kwargs={'pk': issue.pk}),
        HTTP_IF_NONE_MATCH=response['ETag'],
    )

    assert cached_response.status_code == 304
    assert cached_response.content == b''


def test_approved_cover_invalidates_cached_issue_responses(
    authenticated_client,
    authenticated_user,
    issue,
):
    """Approving the first cover invalidates cached issue responses."""
    Issue.objects.filter(pk=issue.pk).update(
        modified=datetime(2000, 1, 1, tzinfo=UTC),
    )
    url = reverse('api-v2-issue-detail', kwargs={'pk': issue.pk})
    response = authenticated_client.get(url)

    def revalidate():
        by_etag = authenticated_client.get(
            url,
            HTTP_IF_NONE_MATCH=response['ETag'],
        )
        by_date = authenticated_client.get(
            url,
            HTTP_IF_MODIFIED_SINCE=response['Last-Modified'],
        )
        synced = authenticated_client.get(
            reverse('api-v2-issue-list'),
            {'modified__gte': '2000-01-02T00:00:00Z'},
        )
        return (
            by_etag.status_code,
            by_date.status_code,
            [row['id'] for row in synced.data['results']],
        )

    assert revalidate() == (304, 304, [])

    changeset = Changeset.objects.create(
        indexer=authenticated_user,
        state=states.OPEN,
        change_type=CTYPES['cover'],
    )
    changeset.comments.create(
        commenter=authenticated_user,
        text='',
        old_state=states.OPEN,
        new_state=states.OPEN,
    )
    revision = CoverRevision.objects.create(changeset=changeset, issue=issue)
    # commit_to_display() calls update_count(), which needs CountStats rows
    CountStats.objects.init_stats()
    with mock.patch('apps.oi.covers.copy_approved_cover'):
        revision.commit_to_display()

    assert revalidate() == (200, 200, [issue.pk])
    assert response.data['cover_url'] == ''
    assert authenticated_client.get(url).data['cover_url'] != ''
