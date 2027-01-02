# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Performance tests for reprint endpoints."""

from datetime import UTC, datetime
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.api_v2 import pagination
from apps.gcd.models import Reprint, Story, StoryType


def _create_story_type(name='Comic Story', sort_code=19):
    """Create or return a story type row for performance tests."""
    story_type, _ = StoryType.objects.get_or_create(
        name=name,
        defaults={'sort_code': sort_code},
    )
    return story_type


def _create_issue(series, *, number, sort_code):
    """Create a minimal issue row for reprint performance tests."""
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
        editing='',
        notes='',
        indicia_printer_sourced_by='',
        series=series,
    )


def _create_story(issue, *, title, sequence_number):
    """Create a story row for performance tests."""
    return Story.objects.create(
        title=title,
        feature='Feature Text',
        sequence_number=sequence_number,
        page_count=Decimal('10.000'),
        script='',
        pencils='',
        inks='',
        colors='',
        letters='',
        editing='',
        job_number='',
        genre='',
        characters='',
        synopsis='',
        reprint_notes='',
        notes='',
        issue=issue,
        type=_create_story_type(),
    )


def _create_reprint(origin, target):
    """Create a reprint row for performance tests."""
    return Reprint.objects.create(
        origin=origin,
        target=target,
        origin_issue=origin.issue,
        target_issue=target.issue,
        notes='Translated and recolored.',
    )


def test_reprint_list_query_count(api_client, issue):
    """The reprint list stays on the expected query budget."""
    target_issue = _create_issue(issue.series, number='2', sort_code=2)
    origin = _create_story(issue, title='Original Story', sequence_number=1)
    first_target = _create_story(
        target_issue,
        title='First Target Story',
        sequence_number=1,
    )
    second_target = _create_story(
        target_issue,
        title='Second Target Story',
        sequence_number=2,
    )
    _create_reprint(origin, first_target)
    _create_reprint(origin, second_target)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-reprint-list'))

    assert response.status_code == 200
    assert len(context) == 4


def test_reprint_detail_query_count(api_client, issue):
    """The reprint detail endpoint avoids lazy-loading regressions."""
    target_issue = _create_issue(issue.series, number='2', sort_code=2)
    origin = _create_story(issue, title='Original Story', sequence_number=1)
    target = _create_story(
        target_issue,
        title='Target Story',
        sequence_number=1,
    )
    reprint = _create_reprint(origin, target)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(
            reverse('api-v2-reprint-detail', kwargs={'pk': reprint.pk}),
        )

    assert response.status_code == 200
    assert len(context) == 2


def test_reprint_list_reads_the_ids_of_the_page_first(api_client, issue):
    """The reprint list finds its page by id, from an index alone."""
    target_issue = _create_issue(issue.series, number='2', sort_code=2)
    origin = _create_story(issue, title='Original Story', sequence_number=1)
    for number in (1, 2):
        target = _create_story(
            target_issue,
            title='Target Story',
            sequence_number=number,
        )
        _create_reprint(origin, target)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-reprint-list'))

    assert response.status_code == 200
    pages = [
        query['sql']
        for query in context
        if 'ORDER BY `gcd_reprint`.`origin_issue_id`' in query['sql']
        and 'LIMIT' in query['sql']
    ]
    assert len(pages) == 1
    columns = pages[0].split(' FROM ')[0]
    assert '`gcd_reprint`.`id`' in columns
    assert columns.count('`gcd_reprint`.') == 1
    assert ',' not in columns


def test_reprint_walk_by_created_stays_between_its_ids(
    api_client, issue, monkeypatch
):
    """A walk by ``created`` reads no reprint outside the ids it can give."""
    monkeypatch.setattr(pagination, 'CURSOR_NEAR_IDS', 1, raising=False)
    target_issue = _create_issue(issue.series, number='2', sort_code=2)
    origin = _create_story(issue, title='Original Story', sequence_number=1)
    targets = [
        _create_story(
            target_issue,
            title='Target Story',
            sequence_number=number,
        )
        for number in range(1, 7)
    ]
    rows = [_create_reprint(origin, target) for target in targets]
    Reprint.objects.update(created=datetime(2020, 1, 1, tzinfo=UTC))
    wanted = [rows[2].id, rows[3].id]
    Reprint.objects.filter(id__in=wanted).update(
        created=datetime(2026, 6, 1, tzinfo=UTC)
    )

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(
            reverse('api-v2-reprint-list'),
            {'created__gte': '2026-01-01', 'cursor': ''},
        )

    assert [row['id'] for row in response.data['results']] == wanted
    statements = [query['sql'] for query in context]
    bounds = [
        sql
        for sql in statements
        if 'MIN(`gcd_reprint`.`id`)' in sql
        and 'MAX(`gcd_reprint`.`id`)' in sql
    ]
    assert len(bounds) == 1
    pages = [
        sql
        for sql in statements
        if 'ORDER BY `gcd_reprint`.`id` ASC LIMIT' in sql
    ]
    first, last = wanted
    assert f'`gcd_reprint`.`id` BETWEEN {first} AND {last}' in pages[-1]
