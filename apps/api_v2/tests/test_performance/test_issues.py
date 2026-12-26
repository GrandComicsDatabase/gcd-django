# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Performance tests for issue endpoints."""

from datetime import UTC, datetime
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.api_v2 import pagination
from apps.gcd.models import Brand, Cover, Issue, Story, StoryType


def _create_issue(
    series,
    *,
    number,
    sort_code,
    variant_of=None,
    variant_cover_status=3,
):
    """Create a minimal issue row for performance tests."""
    return series.issue_set.model.objects.create(
        number=number,
        title='',
        volume='',
        isbn='',
        valid_isbn='',
        variant_name='',
        barcode='',
        publication_date='',
        key_date='2024-01-01',
        on_sale_date='2024-01-08',
        sort_code=sort_code,
        indicia_frequency='',
        price='',
        editing='Editor One; Editor Two',
        notes='',
        indicia_printer_sourced_by='',
        series=series,
        variant_of=variant_of,
        variant_cover_status=variant_cover_status,
    )


def test_issue_list_query_count(api_client, series):
    """The issue list stays on the expected query budget."""
    brand = Brand.objects.create(
        name='Test Brand',
        year_began=1960,
        notes='',
    )
    series.is_comics_publication = True
    series.save()
    first = _create_issue(series, number='1', sort_code=1)
    second = _create_issue(series, number='2', sort_code=2)
    first.brand_emblem.add(brand)
    second.brand_emblem.add(brand)
    first.keywords.add('alpha')
    second.keywords.add('beta')
    Cover.objects.create(issue=first)
    Cover.objects.create(issue=second)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-issue-list'))

    assert response.status_code == 200
    assert len(context) == 9


def test_issue_detail_query_count(api_client, issue):
    """The issue detail endpoint avoids lazy-loading regressions."""
    story_type, _ = StoryType.objects.get_or_create(
        name='Comic Story',
        defaults={'sort_code': 19},
    )
    issue.series.is_comics_publication = True
    issue.series.save()
    issue.keywords.add('detail')
    Cover.objects.create(issue=issue)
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

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(
            reverse('api-v2-issue-detail', kwargs={'pk': issue.pk}),
        )

    assert response.status_code == 200
    assert len(context) == 10


def test_issue_list_variant_cover_query_count(api_client, series):
    """Variant cover fallback avoids per-row cover lookups."""
    series.is_comics_publication = True
    series.save()
    base = _create_issue(series, number='1', sort_code=1)
    first_variant = _create_issue(
        series,
        number='1/A',
        sort_code=2,
        variant_of=base,
        variant_cover_status=1,
    )
    second_variant = _create_issue(
        series,
        number='1/B',
        sort_code=3,
        variant_of=base,
        variant_cover_status=1,
    )
    Cover.objects.create(issue=base)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-issue-list'))

    assert response.status_code == 200
    assert response.data['count'] == 3
    assert response.data['results'][1]['id'] == first_variant.pk
    assert response.data['results'][2]['id'] == second_variant.pk
    cover_queries = [
        query['sql']
        for query in context.captured_queries
        if 'FROM `gcd_cover`' in query['sql']
    ]
    assert len(cover_queries) == 2


def test_issue_list_reads_the_ids_of_the_page_first(api_client, issue):
    """The issue list finds its page by id, from an index alone."""
    _create_issue(issue.series, number='2', sort_code=2)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-issue-list'))

    assert response.status_code == 200
    pages = [
        query['sql']
        for query in context
        if 'ORDER BY `gcd_issue`.`series_id`' in query['sql']
        and 'LIMIT' in query['sql']
    ]
    assert len(pages) == 1
    columns = pages[0].split(' FROM ')[0]
    assert '`gcd_issue`.`id`' in columns
    assert columns.count('`gcd_issue`.') == 1
    assert ',' not in columns


def test_issue_walk_by_created_stays_between_its_ids(
    api_client, issue, monkeypatch
):
    """A walk by ``created`` reads no issue outside the ids it can give."""
    monkeypatch.setattr(pagination, 'CURSOR_NEAR_IDS', 1, raising=False)
    rows = [
        _create_issue(issue.series, number=str(number), sort_code=number)
        for number in range(2, 8)
    ]
    Issue.objects.update(created=datetime(2020, 1, 1, tzinfo=UTC))
    wanted = [rows[2].id, rows[3].id]
    Issue.objects.filter(id__in=wanted).update(
        created=datetime(2026, 6, 1, tzinfo=UTC)
    )

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(
            reverse('api-v2-issue-list'),
            {'created__gte': '2026-01-01', 'cursor': ''},
        )

    assert [row['id'] for row in response.data['results']] == wanted
    statements = [query['sql'] for query in context]
    bounds = [
        sql
        for sql in statements
        if 'MIN(`gcd_issue`.`id`)' in sql and 'MAX(`gcd_issue`.`id`)' in sql
    ]
    assert len(bounds) == 1
    pages = [
        sql
        for sql in statements
        if 'ORDER BY `gcd_issue`.`id` ASC LIMIT' in sql
    ]
    first, last = wanted
    assert f'`gcd_issue`.`id` BETWEEN {first} AND {last}' in pages[-1]
