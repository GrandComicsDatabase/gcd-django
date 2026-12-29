# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Performance tests for issue endpoints."""

import re
from decimal import Decimal

from django.db import connection
from django.db.models.query import QuerySet
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    CREDIT_TYPES,
    Brand,
    Cover,
    Creator,
    CreatorNameDetail,
    CreditType,
    Story,
    StoryCredit,
    StoryType,
)
from apps.stddata.models import Script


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


def _create_name_detail(name):
    """Create the creator name that a story credit points to."""
    script, _ = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'number': 215, 'name': 'Latin'},
    )
    creator = Creator.objects.create(
        gcd_official_name=name,
        sort_name=name,
        disambiguation='',
        birth_province='',
        birth_city='',
        death_province='',
        death_city='',
        bio='',
        notes='',
    )
    return CreatorNameDetail.objects.create(
        creator=creator,
        name=name,
        sort_name=name,
        is_official_name=True,
        given_name='',
        family_name='',
        in_script=script,
    )


def _add_credit(story, credit_type, name, *, deleted=False):
    """Credit a new creator with that name on ``story``."""
    credit_type, _ = CreditType.objects.get_or_create(
        id=CREDIT_TYPES[credit_type],
        defaults={
            'name': credit_type,
            'sort_code': CREDIT_TYPES[credit_type],
        },
    )
    return StoryCredit.objects.create(
        creator=_create_name_detail(name),
        credit_type=credit_type,
        story=story,
        deleted=deleted,
    )


def _create_credited_story(issue, sequence_number):
    """Create a sequence with keywords and with linked and text credits."""
    story_type, _ = StoryType.objects.get_or_create(
        name='Comic Story',
        defaults={'sort_code': 19},
    )
    story = Story.objects.create(
        title='',
        feature='',
        sequence_number=sequence_number,
        page_count=Decimal('10.000'),
        script='Text Writer',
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
        type=story_type,
    )
    _add_credit(story, 'script', 'Writer B')
    _add_credit(story, 'pencils', 'Penciler')
    _add_credit(story, 'script', 'Removed Writer', deleted=True)
    _add_credit(story, 'script', 'Writer A')
    story.keywords.add('alpha', 'beta')
    return story


def _get_issue_detail(api_client, issue):
    """Return the detail answer of ``issue`` and its SELECT statements."""
    with CaptureQueriesContext(connection) as context:
        response = api_client.get(
            reverse('api-v2-issue-detail', kwargs={'pk': issue.pk}),
        )
    assert response.status_code == 200
    return response, [query['sql'] for query in context.captured_queries]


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
    assert len(context) == 8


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


def test_issue_detail_story_credits_query(api_client, issue):
    """The credits query reads only what the answer shows, in id order."""
    _create_credited_story(issue, 1)

    _, queries = _get_issue_detail(api_client, issue)

    (credits_query,) = [
        sql for sql in queries if 'FROM `gcd_story_credit`' in sql
    ]
    columns = re.findall(
        r'`(\w+)`\.`(\w+)`',
        credits_query.partition(' FROM ')[0],
    )
    assert set(columns) == {
        ('gcd_story_credit', 'id'),
        ('gcd_story_credit', 'story_id'),
        ('gcd_story_credit', 'credit_type_id'),
        ('gcd_story_credit', 'creator_id'),
        ('gcd_story_credit', 'deleted'),
        ('gcd_creator_name_detail', 'id'),
        ('gcd_creator_name_detail', 'name'),
    }
    assert '`gcd_credit_type`' not in credits_query
    assert 'ORDER BY `gcd_story_credit`.`id`' in credits_query


def test_issue_detail_work_does_not_grow_with_the_sequences(
    api_client,
    issue,
    monkeypatch,
):
    """More sequences need no more queries and no more querysets.

    A queryset that is never sent costs time too: an issue can have more
    than 1,000 sequences.
    """
    built = []
    build = QuerySet.__init__

    def count_and_build(self, *args, **kwargs):
        """Count the queryset, then build it as always."""
        built.append(1)
        build(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, '__init__', count_and_build)

    def measure():
        """Return the sequences, queries and querysets of one answer."""
        built.clear()
        response, queries = _get_issue_detail(api_client, issue)
        return len(response.data['stories']), len(queries), len(built)

    _create_credited_story(issue, 1)
    # The first answer of a process also fills the content type cache.
    measure()
    one = measure()
    for sequence_number in range(2, 6):
        story = _create_credited_story(issue, sequence_number)
    # A sequence without keywords must not read them again.
    story.keywords.clear()
    five = measure()

    assert (one[0], five[0]) == (1, 5)
    assert five[1:] == one[1:]


def test_issue_detail_story_credits_and_keywords(api_client, issue):
    """Linked credits come in id order, then the text; deleted ones do not."""
    _create_credited_story(issue, 1)
    plain = _create_credited_story(issue, 2)
    plain.keywords.clear()
    plain.credits.all().delete()

    response, _ = _get_issue_detail(api_client, issue)

    credited, plain = response.data['stories']
    assert credited['script'] == ['Writer B', 'Writer A', 'Text Writer']
    assert credited['pencils'] == ['Penciler']
    assert credited['inks'] == []
    assert sorted(credited['keywords']) == ['alpha', 'beta']
    assert plain['script'] == ['Text Writer']
    assert plain['pencils'] == []
    assert plain['keywords'] == []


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
