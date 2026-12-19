# -*- coding: utf-8 -*-
"""Tests of the list of the characters of a story arc."""

import re
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail, Issue,
                             Publisher, Series, Story, StoryArc,
                             StoryCharacter, StoryType)
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Language


def _series():
    """Return a new series, with its country, language and publisher."""
    country = Country.objects.get_or_create(
        id=918, defaults={'code': 'q3', 'name': 'Testland F'})[0]
    language = Language.objects.get_or_create(
        id=918, defaults={'code': 'q4', 'name': 'Testish F'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1985)
    return Series.objects.create(
        name='Arc Test Series', sort_name='Arc Test Series',
        year_began=1985, country=country, language=language,
        publisher=publisher, is_comics_publication=True, has_gallery=False,
        publication_dates='1985')


def _issue(series, number):
    """Return issue `number` of `series`."""
    return Issue.objects.create(
        number=str(number), series=series, sort_code=number,
        publication_date='1985', key_date='1985-%02d-00' % (number % 12 + 1))


def _story(issue, story_arc=None):
    """Return a new comic story of `issue`, in `story_arc` if given."""
    story_type = StoryType.objects.get_or_create(
        id=STORY_TYPES['comic story'],
        defaults={'name': 'arc-characters-story', 'sort_code': 99080})[0]
    story = Story.objects.create(issue=issue, type=story_type,
                                 sequence_number=0)
    if story_arc:
        story.story_arc.add(story_arc)
    return story


def _character(name, language, appearances, deleted=False):
    """
    Return a new character called `name`, appearing in each story of
    `appearances`; a pair of a story and True is a deleted appearance.
    """
    character = Character.objects.create(name=name, sort_name=name,
                                         language=language, deleted=deleted)
    character_name = CharacterNameDetail.objects.create(
        name=name, sort_name=name, character=character)
    for appearance in appearances:
        story, *gone = (appearance if isinstance(appearance, tuple)
                        else (appearance,))
        StoryCharacter.objects.create(story=story, character=character_name,
                                      deleted=bool(gone))
    return character


@pytest.fixture
def arc(db):
    """
    A story arc with two stories in the first of two issues. The hero
    appears in both of them and in the second issue, outside the arc; the
    others do not appear in the arc, or only by a deleted appearance, or
    are deleted.
    """
    series = _series()
    in_arc, outside = _issue(series, 1), _issue(series, 2)
    story_arc = StoryArc.objects.create(
        name='Test Arc', sort_name='Test Arc', language=series.language)
    first, second = _story(in_arc, story_arc), _story(in_arc, story_arc)
    other = _story(outside)
    language = series.language
    return SimpleNamespace(
      story_arc=story_arc, in_arc=in_arc, outside=outside,
      hero=_character('Some Hero', language, [first, second, other]),
      others=[_character('Some Villain', language, [other]),
              _character('Some Sidekick', language, [(first, True)]),
              _character('Some Ghost', language, [first], deleted=True)])


def _page(client, url):
    """Return the page at `url`."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _characters_url(story_arc):
    """Return the address of the character list of `story_arc`."""
    return reverse('story_arc_characters',
                   kwargs={'story_arc_id': story_arc.id})


def _issues_url(story_arc, character):
    """Return the address of the issues of `character` in `story_arc`."""
    return reverse('story_arc_character_issues',
                   kwargs={'story_arc_id': story_arc.id,
                           'character_id': character.id})


def test_the_story_arc_page_links_to_its_character_list(client, arc):
    """
    The story arc page keeps its Creator List link and has one Character
    List link, which opens the list.
    """
    page = _page(client, arc.story_arc.get_absolute_url())

    links = re.findall(r'<a href="([^"]+)">Character List</a>', page)

    assert links == [_characters_url(arc.story_arc)]
    assert len(re.findall(r'>Creator List</a>', page)) == 1
    assert arc.hero.get_absolute_url() in _page(client, links[0])


def test_the_character_list_shows_the_appearances_in_the_arc(client, arc):
    """
    Only a character with an appearance in the arc is listed, with the
    number of its issues in the arc leading to those issues.
    """
    page = _page(client, _characters_url(arc.story_arc))

    assert arc.hero.get_absolute_url() in page
    assert ('<a href="%s">1</a>' % _issues_url(arc.story_arc, arc.hero)
            in page)
    for character in arc.others:
        assert character.get_absolute_url() not in page


def test_the_issue_count_opens_the_issues_in_the_arc(client, arc):
    """The issues of the count are those of the character in the arc."""
    page = _page(client, _issues_url(arc.story_arc, arc.hero))

    assert arc.in_arc.get_absolute_url() in page
    assert arc.outside.get_absolute_url() not in page


def _queries(client, url):
    """Return the number of queries of a request for `url`."""
    with CaptureQueriesContext(connection) as captured:
        _page(client, url)
    return len(captured)


@pytest.mark.django_db
def test_the_queries_do_not_grow_with_the_stories(client):
    """
    The pages make the same number of queries for an arc of 1, 5 and 50
    stories, each story in its own issue with its own character and the
    hero in all of them: the speed rule wants the queries of a request
    few and constant in the items, never proportional to them.
    """
    counts = []
    for size in (1, 5, 50):
        series = _series()
        story_arc = StoryArc.objects.create(
            name='Arc of %d' % size, sort_name='Arc of %d' % size,
            language=series.language)
        stories = [_story(_issue(series, number), story_arc)
                   for number in range(1, size + 1)]
        hero = _character('Some Hero %d' % size, series.language, stories)
        for number, story in enumerate(stories):
            _character('Some Extra %d-%d' % (size, number),
                       series.language, [story])
        counts.append((
            _queries(client, _characters_url(story_arc)),
            _queries(client, _issues_url(story_arc, hero)),
            _queries(client, _issues_url(story_arc, hero)
                     + '?display=grid')))

    assert counts[0] == counts[1] == counts[2], counts
