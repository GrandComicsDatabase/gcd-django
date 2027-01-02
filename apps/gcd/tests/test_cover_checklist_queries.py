# -*- coding: utf-8 -*-
"""
The cover checklists of a creator, a feature, a character and a group
run as many queries for a page of many issues as for a page of few, and
show the cover credits of each row with the names of the visitor's
script (the maintainer on PR #1293).
"""
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail, Group,
                             GroupNameDetail, Issue, Story)
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
from apps.gcd.models.story import StoryCharacter, StoryGroup
from apps.gcd.tests.test_on_sale_queries import (  # noqa: F401
    _add_issues, _rows, _story, catalog)

pytestmark = pytest.mark.django_db


def _creator_covers(catalog):  # noqa: F811
    """Return the address of the covers of the writer of every cover."""
    return reverse('creator_covers', kwargs={
        'creator_id': catalog['name'].creator_id}), None


def _feature_covers(catalog):  # noqa: F811
    """Return the address of the covers of a new feature, and what adds
    the feature to a cover sequence."""
    feature = Feature.objects.create(
        name='Some Feature', sort_name='Some Feature',
        language=catalog['language'], year_first_published=1950,
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'character'})[0])
    name = FeatureNameDetail.objects.create(
        feature=feature, name='Some Feature', sort_name='Some Feature',
        is_official_name=True)
    return (reverse('feature_covers', kwargs={'feature_id': feature.id}),
            lambda cover: cover.feature_name.add(name))


def _character_covers(catalog):  # noqa: F811
    """Return the address of the covers of a new character, and what
    adds the character to a cover sequence."""
    character = Character.objects.create(
        name='Some Hero', sort_name='Some Hero',
        language=catalog['language'], year_first_published=1950)
    name = CharacterNameDetail.objects.create(
        character=character, name='Some Hero', sort_name='Some Hero',
        is_official_name=True)
    return (reverse('character_covers',
                    kwargs={'character_id': character.id}),
            lambda cover: StoryCharacter.objects.create(story=cover,
                                                        character=name))


def _group_covers(catalog):  # noqa: F811
    """Return the address of the covers of a new group, and what adds
    the group to a cover sequence."""
    group = Group.objects.create(
        name='Some Group', sort_name='Some Group',
        language=catalog['language'], year_first_published=1950)
    name = GroupNameDetail.objects.create(
        group=group, name='Some Group', sort_name='Some Group',
        is_official_name=True)
    return (reverse('group_covers', kwargs={'group_id': group.id}),
            lambda cover: StoryGroup.objects.create(story=cover,
                                                    group_name=name))


def _counted_rows(client, url):
    """Return the texts of the rows of the page at url, as a reader of
    English gets them, and the number of its queries."""
    client.get(url, HTTP_ACCEPT_LANGUAGE='en')
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, HTTP_ACCEPT_LANGUAGE='en')
    assert response.status_code == 200
    rows = [' '.join(re.sub(r'<[^>]+>', ' ', row).split())
            for row in _rows(response)]
    return rows, len(queries)


@pytest.mark.parametrize('covers', [_creator_covers, _feature_covers,
                                    _character_covers, _group_covers])
def test_a_cover_checklist_reads_its_rows_in_constant_queries(
        client, catalog, covers):  # noqa: F811
    """
    With four issues the page runs as many queries as with one, each
    issue with a variant that has its own cover sequence; each row shows
    the publisher and the cover credits, one of them set to a Cyrillic
    name, followed by the Latin one in brackets.
    """
    url, add_to_cover = covers(catalog)
    pages = []
    for count in (1, 3):
        known = set(Story.objects.values_list('id', flat=True))
        _add_issues(catalog, count)
        for variant in Issue.objects.filter(variant_cover_status=3,
                                            story=None):
            _story(catalog, variant, 0, 'cover', 1)
        for cover in Story.objects.filter(type=catalog['cover'])\
                                  .exclude(id__in=known):
            if add_to_cover:
                add_to_cover(cover)
        pages.append(_counted_rows(client, url))

    assert [len(rows) for rows, _ in pages] == [2, 8]
    for row in pages[1][0]:
        assert 'Test Publisher' in row
        assert 'Other Alias [Other Artist]' in row
        assert 'Some Writer' in row
    assert pages[1][1] == pages[0][1]
