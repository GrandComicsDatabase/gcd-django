# -*- coding: utf-8 -*-
"""
The Character List and Group List pages of a creator, series, feature,
universe, character and group run as many queries for many rows as for
one row, and show each row with its name and its language.
"""
from itertools import count

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import CreditType, Issue, Publisher, Series, Story, \
                            StoryCredit, StoryType
from apps.gcd.models.character import Character, CharacterNameDetail, \
                                      Group, GroupNameDetail, Universe
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
from apps.gcd.models.story import StoryCharacter, StoryGroup
from apps.stddata.models import Country, Date, Language, Script

FEW = 'Few'
MANY = 'Many'
MANY_ROWS = 4
SCRIPT = 1
# the codes of the languages the tests create, each used once
LANGUAGE_CODES = count(1)

# each Character List or Group List page: its URL name, the object of the
# set whose list it is, and the kind of rows it shows
PAGES = [('creator_characters', 'creator_id', 'creator', 'character'),
         ('series_characters', 'series_id', 'series', 'character'),
         ('feature_characters', 'feature_id', 'feature', 'character'),
         ('universe_characters', 'universe_id', 'universe', 'character'),
         ('universe_groups', 'universe_id', 'universe', 'group'),
         ('character_characters', 'character_id', 'hero', 'character'),
         ('character_groups', 'character_id', 'hero', 'group'),
         ('group_characters', 'group_id', 'group', 'character')]


def _language(label):
    """Create a language of its own for the record named by label."""
    code = 'q%d' % next(LANGUAGE_CODES)
    return Language.objects.create(code=code, name='Language %s' % label)


def _character(label, universe=None):
    """Create a character with its own language and its official name."""
    character = Character.objects.create(
        name='Character %s' % label, sort_name='Character %s' % label,
        language=_language('C %s' % label), universe=universe)
    name = CharacterNameDetail.objects.create(
        name=character.name, sort_name=character.name,
        character=character, is_official_name=True)
    return character, name


def _group(label, universe=None):
    """Create a group with its own language and its official name."""
    group = Group.objects.create(
        name='Group %s' % label, sort_name='Group %s' % label,
        language=_language('G %s' % label), universe=universe)
    name = GroupNameDetail.objects.create(
        name=group.name, sort_name=group.name, group=group,
        is_official_name=True)
    return group, name


def _feature(label, feature_type):
    """Create a feature with its own language and its official name."""
    feature = Feature.objects.create(
        name='Feature %s' % label, sort_name='Feature %s' % label,
        genre='', notes='', language=_language('F %s' % label),
        feature_type=feature_type)
    name = FeatureNameDetail.objects.create(
        feature=feature, name=feature.name, sort_name=feature.name,
        is_official_name=True)
    return feature, name


def build_set(set_name, rows):
    """
    Create a set of `rows` comic stories, each in its own issue of one
    series, credited to one creator, with one feature, in one universe.
    Each story has a row of its own: a character, a group and a feature,
    each with its own language (the feature also with its own feature
    type). In every story the hero of the set appears as a member of the
    row's group, the row's character as a member of the group of the
    set, and the group of the set and the row's group appear as groups.
    Return the objects of the set and the rows.
    """
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    credit_type = CreditType.objects.get_or_create(
        id=SCRIPT, defaults={'name': 'script', 'sort_code': SCRIPT})[0]
    country = Country.objects.create(code='q%s' % set_name[0].lower(),
                                     name='Country %s' % set_name)
    publisher = Publisher.objects.create(
        name='Publisher %s' % set_name, country=country, year_began=1950)
    series = Series.objects.create(
        name='Series %s' % set_name, sort_name='Series %s' % set_name,
        year_began=1950, country=country,
        language=_language('S %s' % set_name), publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    creator = Creator.objects.create(
        gcd_official_name='Creator %s' % set_name,
        sort_name='Creator %s' % set_name,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    creator_name = CreatorNameDetail.objects.create(
        name=creator.gcd_official_name, creator=creator, in_script=script,
        is_official_name=True)
    universe = Universe.objects.create(name='Universe %s' % set_name)
    hero, hero_name = _character('Hero %s' % set_name)
    group, group_name = _group('Team %s' % set_name)
    feature, feature_name = _feature(
        'Main %s' % set_name,
        FeatureType.objects.get_or_create(id=1,
                                          defaults={'name': 'Feature'})[0])
    comic_story = StoryType.objects.get(name='comic story')
    shown = []
    for row in range(rows):
        label = '%s %d' % (set_name, row)
        issue = Issue.objects.create(
            number=str(row + 1), series=series, sort_code=row,
            publication_date='1950', key_date='1950-01-%02d' % (row + 1))
        story = Story.objects.create(issue=issue, sequence_number=0,
                                     title='Story %s' % label,
                                     type=comic_story)
        StoryCredit.objects.create(creator=creator_name, story=story,
                                   credit_type=credit_type)
        character, character_name = _character(label)
        row_group, row_group_name = _group(label)
        row_feature, row_feature_name = _feature(
            label, FeatureType.objects.create(name='Type %s' % label))
        story.feature_object.add(feature, row_feature)
        story.feature_name.add(feature_name, row_feature_name)
        appearance = StoryCharacter.objects.create(
            character=character_name, story=story, universe=universe)
        appearance.group_name.add(group_name)
        hero_appearance = StoryCharacter.objects.create(
            character=hero_name, story=story, universe=universe)
        hero_appearance.group_name.add(row_group_name)
        StoryGroup.objects.create(group_name=group_name, story=story,
                                  universe=universe)
        StoryGroup.objects.create(group_name=row_group_name, story=story,
                                  universe=universe)
        shown.append({'character': character, 'group': row_group,
                      'feature': row_feature})
    return {'creator': creator, 'series': series, 'feature': feature,
            'universe': universe, 'hero': hero, 'group': group,
            'rows': shown}


@pytest.fixture
def sets(db):
    """A set of stories with one row and a set with several rows."""
    return {FEW: build_set(FEW, 1), MANY: build_set(MANY, MANY_ROWS)}


def get_page(client, url_name, argument, record):
    """Return the text of the list page of the record and its queries."""
    url = reverse(url_name, kwargs={argument: record.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return response.content.decode(), len(queries)


@pytest.mark.parametrize(('url_name', 'argument', 'key', 'kind'), PAGES)
def test_list_queries_do_not_grow_with_rows(client, sets, url_name,
                                            argument, key, kind):
    """
    The list of the set with several rows runs as many queries as the
    list of the set with one row.
    """
    # the first page of the run also fills the caches of the site, with
    # queries that no later page makes
    get_page(client, url_name, argument, sets[FEW][key])
    _, few_queries = get_page(client, url_name, argument, sets[FEW][key])
    _, many_queries = get_page(client, url_name, argument, sets[MANY][key])

    assert many_queries == few_queries


@pytest.mark.parametrize(('url_name', 'argument', 'key', 'kind'), PAGES)
def test_list_shows_every_row(client, sets, url_name, argument, key, kind):
    """
    Each row of the set is listed with its name and, after it, the name
    of its language.
    """
    content, _ = get_page(client, url_name, argument, sets[MANY][key])

    for row in sets[MANY]['rows']:
        record = row[kind]
        assert '%s</a> (%s)' % (record.name, record.language.name) \
            in content
