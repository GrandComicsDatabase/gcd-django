# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for the story v2 endpoints."""

from decimal import Decimal

import pytest
from django.urls import reverse
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from apps.api_v2.views.stories import (
    ACTIVE_STORY_CHARACTER_PREFETCH,
    StoryViewSet,
    story_etag,
)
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
    """Create or return a story type row for view tests."""
    story_type, _ = StoryType.objects.get_or_create(
        name=name,
        defaults={'sort_code': sort_code},
    )
    return story_type


def _create_issue(series, *, number, sort_code):
    """Create a minimal issue row for story view tests."""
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


def _create_story(
    issue,
    *,
    title,
    sequence_number,
    story_type=None,
    genre='superhero',
    deleted=False,
):
    """Create a story row for view tests."""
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
        genre=genre,
        characters='Legacy Character',
        synopsis='Story synopsis',
        first_line='First line',
        reprint_notes='',
        notes='Story notes',
        issue=issue,
        type=story_type or _create_story_type(),
        deleted=deleted,
    )


def _result_ids(response):
    """Return the story ids of a list response, in its order."""
    return [result['id'] for result in response.data['results']]


def _create_feature_name(language, genre):
    """Create a feature of a genre and return its official name."""
    feature = Feature.objects.create(
        name='Space Feature',
        sort_name='Space Feature',
        disambiguation='',
        genre=genre,
        language=language,
        feature_type=FeatureType.objects.create(name='Character'),
        year_first_published=1939,
        notes='',
    )
    return FeatureNameDetail.objects.create(
        feature=feature,
        name='Space Feature',
        sort_name='Space Feature',
        is_official_name=True,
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
    """Attach nested detail rows to ``story`` and return expectations."""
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
    creator, creator_name = _create_creator('Writer One', 'Writer, One')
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
    character, character_name = _create_character(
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
    origin_reprint = Reprint.objects.create(
        origin=origin,
        target=story,
        origin_issue=origin.issue,
        target_issue=story.issue,
        notes='',
    )
    issue_origin_reprint = Reprint.objects.create(
        origin=None,
        target=story,
        origin_issue=issue_level_origin,
        target_issue=story.issue,
        notes='Issue-level origin.',
    )
    target_reprint = Reprint.objects.create(
        origin=story,
        target=target,
        origin_issue=story.issue,
        target_issue=target.issue,
        notes='',
    )
    issue_target_reprint = Reprint.objects.create(
        origin=story,
        target=None,
        origin_issue=story.issue,
        target_issue=issue_level_target,
        notes='Issue-level target.',
    )
    story.keywords.add('alpha', 'beta')
    return (
        feature,
        logo,
        creator,
        character,
        origin,
        target,
        origin_reprint,
        issue_origin_reprint,
        target_reprint,
        issue_target_reprint,
        issue_level_origin,
        issue_level_target,
    )


def test_story_list_returns_paginated_results(api_client, issue):
    """The list endpoint is anon-readable and paginated."""
    story = _create_story(issue, title='Lead Story', sequence_number=1)

    response = api_client.get(reverse('api-v2-story-list'))

    assert response.status_code == 200
    assert response.data['count'] == 1
    assert response.data['next'] is None
    assert response.data['previous'] is None
    assert len(response.data['results']) == 1
    assert response.data['results'][0]['id'] == story.pk
    assert response.data['results'][0]['type'] == {
        'id': story.type_id,
        'name': story.type.name,
    }
    assert response.data['results'][0]['issue'] == {
        'id': issue.pk,
        'descriptor': issue.issue_descriptor,
    }
    assert 'credits' not in response.data['results'][0]
    assert 'characters' not in response.data['results'][0]


def test_story_list_queryset_uses_id_based_issue_ordering():
    """The list queryset avoids the costly related-issue default sort."""
    assert StoryViewSet.queryset.query.order_by == (
        'issue_id',
        'sequence_number',
        'id',
    )


def test_story_character_prefetch_avoids_parent_character_join():
    """Character appearances only join the name detail and role rows."""
    assert ACTIVE_STORY_CHARACTER_PREFETCH.queryset.query.select_related == {
        'character': {},
        'role': {},
    }


def test_story_list_queryset_uses_modified_ordering_for_delta_filters():
    """Modified delta requests switch to an index-friendly ordering."""
    view = StoryViewSet()
    request = APIRequestFactory().get(
        '/api/v2/stories/',
        {'modified__gt': '2025-01-01T00:00:00Z'},
    )
    view.request = Request(request)
    view.action = 'list'

    queryset = view.get_queryset()

    assert queryset.query.order_by == ('modified', 'id')


def test_story_list_skips_exact_count_for_modified_delta_filters():
    """Modified delta requests opt into no-count pagination."""
    view = StoryViewSet()
    request = APIRequestFactory().get(
        '/api/v2/stories/',
        {'modified__gt': '2025-01-01T00:00:00Z'},
    )

    assert view.should_skip_exact_count(Request(request)) is True


def test_story_detail_returns_expected_payload(api_client, issue):
    """The detail endpoint returns the story detail serializer payload."""
    story = _create_story(issue, title='Lead Story', sequence_number=1)
    (
        feature,
        logo,
        creator,
        character,
        origin,
        target,
        origin_reprint,
        issue_origin_reprint,
        target_reprint,
        issue_target_reprint,
        issue_level_origin,
        issue_level_target,
    ) = _add_story_detail_relations(story)

    response = api_client.get(
        reverse('api-v2-story-detail', kwargs={'pk': story.pk})
    )

    assert response.status_code == 200
    assert response.data['id'] == story.pk
    assert response.data['feature_object'] == [
        {
            'id': feature.pk,
            'name': 'The Bat-Man',
            'feature_type': {
                'id': feature.feature_type_id,
                'name': 'Character',
            },
        },
    ]
    assert response.data['feature_logo'] == [
        {
            'id': logo.pk,
            'name': 'Bat Logo',
            'year_began': 1940,
            'year_ended': 1945,
        },
    ]
    assert response.data['credits'] == [
        {
            'creator': {
                'id': creator.pk,
                'name': 'Writer One',
            },
            'role': 'script',
        },
    ]
    assert response.data['characters'] == [
        {
            'character': {
                'id': character.pk,
                'name': 'Batman',
            },
            'role': 'cameo',
        },
    ]
    assert response.data['text_credits'] == {
        'script': ['Legacy Writer'],
        'pencils': [],
        'inks': [],
        'colors': [],
        'letters': [],
        'editing': [],
    }
    assert response.data['text_characters'] == 'Legacy Character'
    assert response.data['keywords'] == ['alpha', 'beta']
    assert response.data['reprint_origins'] == [
        {
            'id': origin_reprint.pk,
            'origin_story': {
                'id': origin.pk,
                'title': 'Original Story',
            },
            'origin_issue': {
                'id': origin.issue_id,
                'descriptor': origin.issue.issue_descriptor,
                'series_name': origin.issue.series.name,
            },
            'target_story': {
                'id': story.pk,
                'title': 'Lead Story',
            },
            'target_issue': {
                'id': story.issue_id,
                'descriptor': story.issue.issue_descriptor,
                'series_name': story.issue.series.name,
            },
            'notes': '',
        },
        {
            'id': issue_origin_reprint.pk,
            'origin_story': None,
            'origin_issue': {
                'id': issue_level_origin.pk,
                'descriptor': issue_level_origin.issue_descriptor,
                'series_name': issue_level_origin.series.name,
            },
            'target_story': {
                'id': story.pk,
                'title': 'Lead Story',
            },
            'target_issue': {
                'id': story.issue_id,
                'descriptor': story.issue.issue_descriptor,
                'series_name': story.issue.series.name,
            },
            'notes': 'Issue-level origin.',
        },
    ]
    assert response.data['reprint_targets'] == [
        {
            'id': target_reprint.pk,
            'origin_story': {
                'id': story.pk,
                'title': 'Lead Story',
            },
            'origin_issue': {
                'id': story.issue_id,
                'descriptor': story.issue.issue_descriptor,
                'series_name': story.issue.series.name,
            },
            'target_story': {
                'id': target.pk,
                'title': 'Reprint Story',
            },
            'target_issue': {
                'id': target.issue_id,
                'descriptor': target.issue.issue_descriptor,
                'series_name': target.issue.series.name,
            },
            'notes': '',
        },
        {
            'id': issue_target_reprint.pk,
            'origin_story': {
                'id': story.pk,
                'title': 'Lead Story',
            },
            'origin_issue': {
                'id': story.issue_id,
                'descriptor': story.issue.issue_descriptor,
                'series_name': story.issue.series.name,
            },
            'target_story': None,
            'target_issue': {
                'id': issue_level_target.pk,
                'descriptor': issue_level_target.issue_descriptor,
                'series_name': issue_level_target.series.name,
            },
            'notes': 'Issue-level target.',
        },
    ]


def test_story_list_applies_filter_query_params(api_client, issue, publisher):
    """The list endpoint applies django-filter query params."""
    comic_story = _create_story_type('Comic Story', 19)
    text_story = _create_story_type('Text Story', 7)
    matching = _create_story(
        issue,
        title='Lead Story',
        sequence_number=1,
        story_type=comic_story,
        genre='superhero',
    )
    _create_story(
        issue,
        title='Text Story',
        sequence_number=2,
        story_type=text_story,
        genre='superhero',
    )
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
    other_issue = _create_issue(other_series, number='1', sort_code=1)
    _create_story(
        other_issue,
        title='Other Story',
        sequence_number=1,
        story_type=comic_story,
        genre='superhero',
    )

    response = api_client.get(
        reverse('api-v2-story-list'),
        {
            'title': 'lead',
            'type': str(comic_story.pk),
            'genre': 'superhero',
            'issue': str(issue.pk),
            'issue__series': str(issue.series_id),
        },
    )

    assert response.status_code == 200
    assert response.data['count'] == 1
    assert response.data['results'][0]['id'] == matching.pk


def test_story_list_filters_by_linked_feature_genre(api_client, issue):
    """The list endpoint matches genres stored on linked feature rows."""
    matching = _create_story(
        issue,
        title='Feature Genre Story',
        sequence_number=1,
        genre='',
    )
    feature_type = FeatureType.objects.create(name='Character')
    feature = Feature.objects.create(
        name='Space Feature',
        sort_name='Space Feature',
        disambiguation='',
        genre='science fiction; superhero',
        language=issue.series.language,
        feature_type=feature_type,
        year_first_published=1939,
        notes='',
    )
    feature_name = FeatureNameDetail.objects.create(
        feature=feature,
        name='Space Feature',
        sort_name='Space Feature',
        is_official_name=True,
    )
    matching.feature_name.add(feature_name)
    _create_story(
        issue,
        title='Western Story',
        sequence_number=2,
        genre='western',
    )

    response = api_client.get(
        reverse('api-v2-story-list'),
        {'genre': 'superhero'},
    )

    assert response.status_code == 200
    assert response.data['count'] is None
    assert _result_ids(response) == [matching.pk]


def test_story_endpoints_hide_soft_deleted_records(api_client, issue):
    """Soft-deleted stories disappear from list and detail responses."""
    visible = _create_story(issue, title='Visible Story', sequence_number=1)
    deleted = _create_story(
        issue,
        title='Deleted Story',
        sequence_number=2,
        deleted=True,
    )

    list_response = api_client.get(reverse('api-v2-story-list'))
    detail_response = api_client.get(
        reverse('api-v2-story-detail', kwargs={'pk': deleted.pk}),
    )

    assert list_response.status_code == 200
    assert list_response.data['count'] == 1
    assert list_response.data['results'][0]['id'] == visible.pk
    assert detail_response.status_code == 404


def test_story_list_returns_304_for_if_modified_since(
    authenticated_client,
    issue,
):
    """List responses support Last-Modified cache validation."""
    _create_story(issue, title='Lead Story', sequence_number=1)

    response = authenticated_client.get(reverse('api-v2-story-list'))

    assert response.status_code == 200
    assert 'Last-Modified' in response
    assert 'ETag' in response

    cached_response = authenticated_client.get(
        reverse('api-v2-story-list'),
        HTTP_IF_MODIFIED_SINCE=response['Last-Modified'],
    )

    assert cached_response.status_code == 304
    assert cached_response.content == b''


def test_story_detail_returns_304_for_if_none_match(
    authenticated_client,
    issue,
):
    """Detail responses support ETag cache validation."""
    story = _create_story(issue, title='Lead Story', sequence_number=1)

    response = authenticated_client.get(
        reverse('api-v2-story-detail', kwargs={'pk': story.pk}),
    )

    assert response.status_code == 200
    assert 'Last-Modified' in response
    assert 'ETag' in response

    cached_response = authenticated_client.get(
        reverse('api-v2-story-detail', kwargs={'pk': story.pk}),
        HTTP_IF_NONE_MATCH=response['ETag'],
    )

    assert cached_response.status_code == 304
    assert cached_response.content == b''


WIDE_SEARCHES = [{'title': 'venus'}, {'genre': 'superhero'}]


@pytest.mark.parametrize('params', WIDE_SEARCHES)
def test_wide_text_search_has_no_count_and_no_validators(
    api_client,
    issue,
    params,
):
    """A title or genre search of all stories is paged without a count."""
    first = _create_story(issue, title='Venus One', sequence_number=1)
    second = _create_story(issue, title='Venus Two', sequence_number=2)
    _create_story(issue, title='Mars', sequence_number=3, genre='western')
    url = reverse('api-v2-story-list')

    page = api_client.get(url, {**params, 'page_size': 1})
    last_page = api_client.get(page.data['next'])

    assert _result_ids(page) == [first.pk]
    assert _result_ids(last_page) == [second.pk]
    assert last_page.data['next'] is None
    assert last_page.data['previous'] is not None
    for response in (page, last_page):
        assert response.status_code == 200
        assert response.data['count'] is None
        assert 'ETag' not in response
        assert 'Last-Modified' not in response


@pytest.mark.parametrize('method', ['get', 'head'])
@pytest.mark.parametrize('header', ['etag', 'date'])
def test_wide_text_search_answers_a_conditional_request_in_full(
    api_client,
    issue,
    method,
    header,
):
    """Validators that a client kept do not give a 304 for a title search."""
    story = _create_story(issue, title='Venus One', sequence_number=1)
    url = reverse('api-v2-story-list')
    params = {'title': 'Venus'}
    if header == 'etag':
        etag = story_etag(APIRequestFactory().get(url, params))
        kept = {'HTTP_IF_NONE_MATCH': f'"{etag}"'}
    else:
        kept = {'HTTP_IF_MODIFIED_SINCE': 'Fri, 01 Jan 2100 00:00:00 GMT'}

    response = getattr(api_client, method)(url, params, **kept)

    assert response.status_code == 200
    assert _result_ids(response) == [story.pk]


def _kept_validators(response):
    """Return the conditional headers a client sends for a kept response."""
    names = {
        'ETag': 'HTTP_IF_NONE_MATCH',
        'Last-Modified': 'HTTP_IF_MODIFIED_SINCE',
    }
    return {names[name]: response[name] for name in names if name in response}


def test_wide_title_search_shows_that_an_older_match_was_renamed(
    api_client,
    issue,
):
    """A repeated title search leaves out an older match with a new title."""
    older = _create_story(issue, title='Venus One', sequence_number=1)
    newest = _create_story(issue, title='Venus Two', sequence_number=2)
    url = reverse('api-v2-story-list')
    params = {'title': 'Venus'}

    before = api_client.get(url, params)
    older.title = 'Mars'
    older.save()
    after = api_client.get(url, params, **_kept_validators(before))

    assert _result_ids(before) == [older.pk, newest.pk]
    assert after.status_code == 200
    assert _result_ids(after) == [newest.pk]


def test_wide_genre_search_shows_that_a_feature_changed_its_genre(
    api_client,
    issue,
):
    """A repeated genre search follows the genre of a linked feature."""
    newest = _create_story(
        issue,
        title='Venus Two',
        sequence_number=2,
        genre='',
    )
    older = _create_story(
        issue,
        title='Venus One',
        sequence_number=1,
        genre='',
    )
    feature_name = _create_feature_name(issue.series.language, 'superhero')
    older.feature_name.add(feature_name)
    newest.feature_name.add(feature_name)
    _create_story(issue, title='Mars', sequence_number=3)
    url = reverse('api-v2-story-list')
    params = {'genre': 'superhero'}

    before = api_client.get(url, params)
    feature_name.feature.genre = 'western'
    feature_name.feature.save()
    after = api_client.get(url, params, **_kept_validators(before))

    assert len(_result_ids(before)) == 3
    assert after.status_code == 200
    assert len(_result_ids(after)) == 1


@pytest.mark.parametrize('params', WIDE_SEARCHES)
@pytest.mark.parametrize('scope', ['issue', 'issue__series'])
def test_text_search_in_one_issue_or_series_keeps_count_and_validators(
    api_client,
    issue,
    params,
    scope,
):
    """A title or genre search in an issue or series is counted as before."""
    first = _create_story(issue, title='Venus One', sequence_number=1)
    _create_story(issue, title='Venus Two', sequence_number=2)
    ids = {'issue': issue.pk, 'issue__series': issue.series_id}
    url = reverse('api-v2-story-list')
    params = {**params, scope: ids[scope], 'page_size': 1}

    response = api_client.get(url, params)
    repeat = api_client.get(
        url,
        params,
        HTTP_IF_NONE_MATCH=response['ETag'],
    )

    assert response.data['count'] == 2
    assert _result_ids(response) == [first.pk]
    assert 'Last-Modified' in response
    assert repeat.status_code == 304


@pytest.mark.parametrize('params', [{'title': ' '}, {'genre': ''}])
def test_blank_text_search_keeps_count_and_validators(
    api_client,
    issue,
    params,
):
    """A blank title or genre is no search: the full list is counted."""
    _create_story(issue, title='Venus One', sequence_number=1)
    _create_story(issue, title='Mars', sequence_number=2)

    response = api_client.get(reverse('api-v2-story-list'), params)

    assert response.data['count'] == 2
    assert 'ETag' in response
    assert 'Last-Modified' in response


def test_wide_text_search_without_a_match_is_an_empty_page(api_client, issue):
    """No match gives an empty page; a page past the end gives 404."""
    _create_story(issue, title='Mars', sequence_number=1)
    url = reverse('api-v2-story-list')

    empty = api_client.get(url, {'title': 'Venus'})
    past_end = api_client.get(url, {'title': 'Mars', 'page': 2})

    assert empty.status_code == 200
    assert empty.data == {
        'count': None,
        'next': None,
        'previous': None,
        'results': [],
    }
    assert past_end.status_code == 404


def test_last_page_of_a_wide_text_search_is_counted(api_client, issue):
    """The last page is found by its count, so the count is given."""
    _create_story(issue, title='Venus One', sequence_number=1)
    last = _create_story(issue, title='Venus Two', sequence_number=2)

    response = api_client.get(
        reverse('api-v2-story-list'),
        {'title': 'Venus', 'page': 'last', 'page_size': 1},
    )

    assert response.data['count'] == 2
    assert _result_ids(response) == [last.pk]


@pytest.mark.parametrize(
    'params',
    [{'title': 'Venus'}, {'modified__gt': '2000-01-01T00:00:00Z'}, {}],
)
def test_last_page_is_counted_only_without_a_cursor(
    api_client,
    issue,
    params,
):
    """A cursor comes before page=last, and its answer has no count."""
    _create_story(issue, title='Venus One', sequence_number=1)
    url = reverse('api-v2-story-list')

    last = api_client.get(url, {**params, 'page': 'last'})
    cursor = api_client.get(url, {**params, 'page': 'last', 'cursor': ''})

    assert last.data['count'] == 1
    assert cursor.data['count'] is None
    assert _result_ids(cursor) == _result_ids(last)


@pytest.mark.parametrize(
    ('params', 'skipped'),
    [
        ({'title': 'Venus'}, True),
        ({'genre': 'superhero'}, True),
        ({'title': 'Venus', 'type': '19'}, True),
        ({'title': 'Venus', 'issue': '', 'issue__series': ''}, True),
        ({'title': 'Venus', 'issue': '1'}, False),
        ({'genre': 'superhero', 'issue__series': '1'}, False),
        ({'title': ' ', 'genre': ''}, False),
        ({'type': '19'}, False),
        ({}, False),
    ],
)
def test_story_list_skips_exact_count_for_wide_text_searches(params, skipped):
    """Only a title or genre search of all stories opts out of the count."""
    request = APIRequestFactory().get('/api/v2/stories/', params)

    assert StoryViewSet().should_skip_exact_count(Request(request)) is skipped
