# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Performance tests for story endpoints."""

from datetime import UTC, datetime
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.api_v2 import pagination
from apps.gcd.models import (
    CREDIT_TYPES,
    Character,
    CharacterNameDetail,
    CharacterRole,
    Creator,
    CreatorNameDetail,
    CreditType,
    Feature,
    FeatureLogo,
    FeatureNameDetail,
    FeatureType,
    Reprint,
    Story,
    StoryCharacter,
    StoryCredit,
    StoryType,
)
from apps.stddata.models import Script


def _create_script():
    """Return a Latin script row fit for name-detail fixtures."""
    obj, _ = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={
            'number': 215,
            'name': 'Latin',
        },
    )
    return obj


def _create_story_type(name='Comic Story', sort_code=19):
    """Create or return a story type row for performance tests."""
    story_type, _ = StoryType.objects.get_or_create(
        name=name,
        defaults={'sort_code': sort_code},
    )
    return story_type


def _create_issue(series, *, number, sort_code):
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
        script='Legacy Writer',
        pencils='',
        inks='',
        colors='',
        letters='',
        editing='',
        job_number='',
        genre='superhero',
        characters='Legacy Character',
        synopsis='Story synopsis',
        first_line='First line',
        reprint_notes='',
        notes='Story notes',
        issue=issue,
        type=_create_story_type(),
    )


def _create_creator(name, sort_name):
    """Return a creator plus official name-detail row."""
    creator = Creator.objects.create(
        gcd_official_name=name,
        sort_name=sort_name,
        disambiguation='',
        birth_province='',
        birth_city='',
        death_province='',
        death_city='',
        bio='',
        notes='',
    )
    name_detail = CreatorNameDetail.objects.create(
        creator=creator,
        name=name,
        sort_name=sort_name,
        is_official_name=True,
        given_name='',
        family_name='',
        in_script=_create_script(),
    )
    return creator, name_detail


def _create_credit_type(name, sort_code):
    """Return a credit type with the canonical v2 test id."""
    credit_type, _ = CreditType.objects.update_or_create(
        id=CREDIT_TYPES[name],
        defaults={
            'name': name,
            'sort_code': sort_code,
        },
    )
    return credit_type


def _create_character(name, sort_name, language):
    """Return a character plus official name-detail row."""
    character = Character.objects.create(
        name=name,
        sort_name=sort_name,
        disambiguation='',
        year_first_published=1939,
        language=language,
        description='',
        notes='',
    )
    name_detail = CharacterNameDetail.objects.create(
        character=character,
        name=name,
        sort_name=sort_name,
        is_official_name=True,
    )
    return character, name_detail


def _add_story_detail_relations(story):
    """Attach nested detail rows to ``story``."""
    language = story.issue.series.language
    feature_type = FeatureType.objects.create(name='Character')
    feature = Feature.objects.create(
        name='Batman',
        sort_name='Batman',
        disambiguation='',
        genre='superhero',
        language=language,
        feature_type=feature_type,
        year_first_published=1939,
        notes='',
    )
    feature_name = FeatureNameDetail.objects.create(
        feature=feature,
        name='The Bat-Man',
        sort_name='Bat-Man, The',
        is_official_name=False,
    )
    logo = FeatureLogo.objects.create(
        name='Bat Logo',
        sort_name='Bat Logo',
        generic=False,
        year_began=1940,
        year_ended=1945,
        notes='',
    )
    logo.feature_name.add(feature_name)
    story.feature_name.add(feature_name)
    story.feature_logo.add(logo)
    _creator, creator_name = _create_creator('Writer One', 'Writer, One')
    script_type = _create_credit_type('script', 1)
    StoryCredit.objects.create(
        creator=creator_name,
        credit_type=script_type,
        story=story,
        signed_as='',
        credited_as='',
        sourced_by='',
        credit_name='',
    )
    _character, character_name = _create_character(
        'Batman',
        'Batman',
        language,
    )
    role = CharacterRole.objects.create(name='cameo', sort_code=1)
    StoryCharacter.objects.create(
        character=character_name,
        story=story,
        role=role,
        notes='',
    )
    series = story.issue.series
    origin = _create_story(
        _create_issue(series, number='2', sort_code=2),
        title='Original Story',
        sequence_number=2,
    )
    target = _create_story(
        _create_issue(series, number='3', sort_code=3),
        title='Reprint Story',
        sequence_number=3,
    )
    issue_level_origin = _create_issue(series, number='4', sort_code=4)
    issue_level_target = _create_issue(series, number='5', sort_code=5)
    Reprint.objects.create(
        origin=origin,
        target=story,
        origin_issue=origin.issue,
        target_issue=story.issue,
        notes='',
    )
    Reprint.objects.create(
        origin=None,
        target=story,
        origin_issue=issue_level_origin,
        target_issue=story.issue,
        notes='Issue-level origin.',
    )
    Reprint.objects.create(
        origin=story,
        target=target,
        origin_issue=story.issue,
        target_issue=target.issue,
        notes='',
    )
    Reprint.objects.create(
        origin=story,
        target=None,
        origin_issue=story.issue,
        target_issue=issue_level_target,
        notes='Issue-level target.',
    )
    story.keywords.add('alpha', 'beta')


def test_story_list_query_count(api_client, issue):
    """The story list stays on the expected query budget."""
    _create_story(issue, title='Lead Story', sequence_number=1)
    _create_story(issue, title='Backup Story', sequence_number=2)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-story-list'))

    assert response.status_code == 200
    assert len(context) == 4


def test_story_detail_query_count(api_client, issue):
    """The story detail endpoint avoids lazy-loading regressions."""
    story = _create_story(issue, title='Lead Story', sequence_number=1)
    _add_story_detail_relations(story)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(
            reverse('api-v2-story-detail', kwargs={'pk': story.pk}),
        )

    assert response.status_code == 200
    assert len(context) == 9


def test_story_list_reads_the_ids_of_the_page_first(api_client, issue):
    """The story list finds its page by id, from an index alone."""
    _create_story(issue, title='Lead Story', sequence_number=1)
    _create_story(issue, title='Backup Story', sequence_number=2)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-story-list'))

    assert response.status_code == 200
    pages = [
        query['sql']
        for query in context
        if 'ORDER BY `gcd_story`.`issue_id`' in query['sql']
        and 'LIMIT' in query['sql']
    ]
    assert len(pages) == 1
    columns = pages[0].split(' FROM ')[0]
    assert '`gcd_story`.`id`' in columns
    assert columns.count('`gcd_story`.') == 1
    assert ',' not in columns


def test_story_walk_by_created_stays_between_its_ids(
    api_client, issue, monkeypatch
):
    """A walk by ``created`` reads no story outside the ids it can give."""
    monkeypatch.setattr(pagination, 'CURSOR_NEAR_IDS', 1, raising=False)
    rows = [
        _create_story(issue, title='Story', sequence_number=number)
        for number in range(1, 7)
    ]
    Story.objects.update(created=datetime(2020, 1, 1, tzinfo=UTC))
    wanted = [rows[2].id, rows[3].id]
    Story.objects.filter(id__in=wanted).update(
        created=datetime(2026, 6, 1, tzinfo=UTC)
    )

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(
            reverse('api-v2-story-list'),
            {'created__gte': '2026-01-01', 'cursor': ''},
        )

    assert [row['id'] for row in response.data['results']] == wanted
    statements = [query['sql'] for query in context]
    bounds = [
        sql
        for sql in statements
        if 'MIN(`gcd_story`.`id`)' in sql and 'MAX(`gcd_story`.`id`)' in sql
    ]
    assert len(bounds) == 1
    pages = [
        sql
        for sql in statements
        if 'ORDER BY `gcd_story`.`id` ASC LIMIT' in sql
    ]
    first, last = wanted
    assert f'`gcd_story`.`id` BETWEEN {first} AND {last}' in pages[-1]
