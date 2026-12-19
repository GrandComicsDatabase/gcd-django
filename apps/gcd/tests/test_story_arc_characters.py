# -*- coding: utf-8 -*-
"""Tests of the list of the characters of a story arc."""

import re
import warnings
from types import SimpleNamespace

import pytest
from django.core.paginator import UnorderedObjectListWarning
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Character, CharacterNameDetail, Issue,
                             Publisher, Series, Story, StoryArc,
                             StoryCharacter, StoryType, Universe)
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


def _issue(series, number, variant_of=None):
    """
    Return issue `number` of `series`, with the key date month
    `number` % 12 + 1 of 1985; a variant of `variant_of` if given, with
    no cover difference, so that its grid shows the covers of that issue.
    """
    if variant_of:
        return Issue.objects.create(
            number=str(number), series=series, sort_code=number,
            publication_date='1985', variant_of=variant_of,
            variant_name='Variant', variant_cover_status=1,
            key_date='1985-%02d-00' % (number % 12 + 1))
    return Issue.objects.create(
        number=str(number), series=series, sort_code=number,
        publication_date='1985', key_date='1985-%02d-00' % (number % 12 + 1))


def _story(issue, story_arc=None, type_name='comic story', deleted=False):
    """
    Return a new story of `issue` of the type `type_name`, in `story_arc`
    if given, deleted if `deleted`.
    """
    story_type = StoryType.objects.get_or_create(
        id=STORY_TYPES[type_name],
        defaults={'name': 'arc-characters-%s' % type_name,
                  'sort_code': 99080 + STORY_TYPES[type_name]})[0]
    story = Story.objects.create(issue=issue, type=story_type,
                                 sequence_number=0, deleted=deleted)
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
    A story arc with stories in several issues. The hero appears in two
    comic stories of the first issue (key date 1985-02-00) and in one of
    the issue `later` (1985-04-00), both in the arc; outside the arc in
    the earlier issue `outside` (1985-01-00); in the arc only by a
    deleted story in the issue `gone` and by a deleted appearance in the
    issue `dropped`; in another arc in the issue `elsewhere`; in the arc
    only in an ad in the issue `ad_only`, whose comic story of the arc
    has no hero. A second hero, created after the first but first by
    name, appears in the arc in the first issue and in the issue
    `undated`, which has no key date. The others appear only outside the
    arc, in another arc, in an ad of the arc, in the deleted story, by a
    deleted appearance, or are deleted.
    """
    series = _series()
    language = series.language
    in_arc, later = _issue(series, 1), _issue(series, 3)
    outside, gone, dropped = (_issue(series, 0), _issue(series, 4),
                              _issue(series, 5))
    elsewhere, ad_only = _issue(series, 6), _issue(series, 7)
    undated = Issue.objects.create(
        number='8', series=series, sort_code=8, publication_date='1985',
        key_date='')
    story_arc = StoryArc.objects.create(
        name='Test Arc', sort_name='Test Arc', language=language)
    other_arc = StoryArc.objects.create(
        name='Other Arc', sort_name='Other Arc', language=language)
    first, second = _story(in_arc, story_arc), _story(in_arc, story_arc)
    third, other = _story(later, story_arc), _story(outside)
    ad = _story(in_arc, story_arc, type_name='ad')
    deleted_story = _story(gone, story_arc, deleted=True)
    fourth = _story(dropped, story_arc)
    in_other_arc = _story(elsewhere, other_arc)
    only_ad = _story(ad_only, story_arc, type_name='ad')
    _story(ad_only, story_arc)
    hero = _character('Some Hero', language,
                      [first, second, third, other, deleted_story,
                       (fourth, True), in_other_arc, only_ad])
    return SimpleNamespace(
      story_arc=story_arc, in_arc=in_arc, later=later, outside=outside,
      gone=gone, dropped=dropped, elsewhere=elsewhere, ad_only=ad_only,
      undated=undated, hero=hero,
      second_hero=_character('Another Hero', language,
                             [second, _story(undated, story_arc)]),
      others=[_character('Some Villain', language, [other]),
              _character('Some Stranger', language, [in_other_arc]),
              _character('Some Model', language, [ad]),
              _character('Some Phantom', language, [deleted_story]),
              _character('Some Sidekick', language, [(first, True)]),
              _character('Some Ghost', language, [first], deleted=True)])


def _page(client, url):
    """Return the page at `url`, which must open (status 200)."""
    response = client.get(url)
    assert response.status_code == 200, (url, response.status_code)
    return response.content.decode()


def _characters_url(story_arc):
    """Return the address of the character list of `story_arc`."""
    return '/story_arc/%d/characters/' % story_arc.id


def _issues_url(story_arc, character):
    """Return the address of the issues of `character` in `story_arc`."""
    return '/story_arc/%d/character/%d/issues/' % (story_arc.id,
                                                   character.id)


def _rows(page):
    """Return the cells of each row of the table body of `page`."""
    body = re.search(r'<tbody.*?</tbody>', page, re.S).group(0)
    return [[cell.strip()
             for cell in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
            for row in re.findall(r'<tr>(.*?)</tr>', body, re.S)]


def test_the_story_arc_page_links_to_its_character_list(client, arc):
    """
    The story arc page has one Character List link, after the Creator
    List link in the same list of links, and it opens the list.
    """
    page = _page(client, arc.story_arc.get_absolute_url())

    links = re.findall(r'<a href="([^"]+)">Character List</a>', page)
    link_list = re.search(r'<ul class="object-page-link-list">(.*?)</ul>',
                          page, re.S).group(1)

    assert links == [_characters_url(arc.story_arc)]
    assert re.findall(r'<a href="[^"]+">([^<]+)</a>', link_list) == [
        'Creator List', 'Character List']
    assert arc.hero.get_absolute_url() in _page(client, links[0])


def test_the_character_list_shows_the_appearances_in_the_arc(client, arc):
    """
    Only a character with an appearance in a comic story of the arc is
    listed, sorted by name, with its first appearance in the arc and the
    number of its issues in the arc leading to those issues; an issue
    without a key date is never the first appearance. The page is
    paginated over a list in a fixed order, and its title and header
    name the arc and count the characters, as the Character List of a
    feature does (feature_characters: "in feature ...", item "character").
    """
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        page = _page(client, _characters_url(arc.story_arc))

    rows = _rows(page)
    names = [re.search(r'href="([^"]+)"', row[0]).group(1) for row in rows]
    hero = rows[names.index(arc.hero.get_absolute_url())]
    second_hero = rows[names.index(arc.second_hero.get_absolute_url())]
    title = re.search(r'<title>(.*?)</title>', page, re.S).group(1)
    text = ' '.join(page.split())

    assert names == [arc.second_hero.get_absolute_url(),
                     arc.hero.get_absolute_url()]
    assert ' '.join(title.split()) == ('GCD :: in story arc %s'
                                       % arc.story_arc)
    assert '1 to 2 of 2 characters in story arc %s' % arc.story_arc in text
    assert 'href="?sort=-name"' in page
    assert hero[2] == '1985-02-00'
    assert hero[3] == '<a href="%s">2</a>' % _issues_url(arc.story_arc,
                                                         arc.hero)
    assert second_hero[2] == '1985-02-00'
    assert second_hero[3] == '<a href="%s">2</a>' % _issues_url(
        arc.story_arc, arc.second_hero)
    assert not [w for w in caught
                if issubclass(w.category, UnorderedObjectListWarning)]


def test_the_issue_count_opens_the_issues_in_the_arc(client, arc):
    """
    The issues of the count are those of the character in a comic story
    of the arc, each once, under a heading that names the character and
    the arc and counts them: not an issue of another arc, nor one where
    the character is only in an ad, as the issue count of the Character
    List of a feature (character_issues_feature) keeps the story types.
    """
    page = _page(client, _issues_url(arc.story_arc, arc.hero))
    title = re.search(r'<title>(.*?)</title>', page, re.S).group(1)

    assert 'for Some Hero' in title and 'in Test Arc' in title
    assert '1 to 2 of 2 issues for Some Hero' in ' '.join(page.split())
    assert page.count('href="%s"' % arc.in_arc.get_absolute_url()) == 1
    assert page.count('href="%s"' % arc.later.get_absolute_url()) == 1
    for issue in (arc.outside, arc.gone, arc.dropped, arc.elsewhere,
                  arc.ad_only, arc.undated):
        assert 'href="%s"' % issue.get_absolute_url() not in page


def test_an_unknown_or_deleted_arc_opens_no_list(client, arc):
    """
    An arc id that is not in the database gives the page not found (404)
    on both pages, as does a character id that is not in the database;
    a deleted arc sends its character list to the change history of the
    arc, as get_gcd_object does for every page of a deleted record.
    """
    client.raise_request_exception = False
    deleted = StoryArc.objects.create(name='Gone Arc', sort_name='Gone Arc',
                                      language=arc.story_arc.language,
                                      deleted=True)
    missing = SimpleNamespace(id=deleted.id + 1)
    nobody = SimpleNamespace(id=Character.objects.order_by('-id')
                             .first().id + 1)

    assert client.get(_characters_url(missing)).status_code == 404
    assert client.get(_issues_url(missing, arc.hero)).status_code == 404
    assert client.get(_issues_url(arc.story_arc, nobody)).status_code == 404
    response = client.get(_characters_url(deleted))
    assert (response.status_code, response.get('Location')) == (
        302, '/storyarc/%d/history/' % deleted.id)


def _queries(client, url):
    """
    Return the number of queries of a request for `url` and the text of
    its page, with its white space made single spaces.
    """
    with CaptureQueriesContext(connection) as captured:
        page = _page(client, url)
    return len(captured), ' '.join(page.split())


@pytest.mark.django_db
def test_the_queries_do_not_grow_with_the_stories(client):
    """
    The pages make the same number of queries for an arc of 1, 5 and 50
    stories, each story in its own issue with its own character and the
    hero in all of them, every odd issue a variant that shows the
    covers of its base issue: the speed rule wants the queries of a
    request few and constant in the items, never proportional to them.
    Each page shows all the items it counted: the hero and the extras of
    the arc, with the hero's issue count, and the issues of the hero.
    """
    counts = []
    for size in (1, 5, 50):
        series = _series()
        story_arc = StoryArc.objects.create(
            name='Arc of %d' % size, sort_name='Arc of %d' % size,
            language=series.language)
        stories = [
            _story(_issue(series, number,
                          variant_of=(_issue(series, number + 1000)
                                      if number % 2 else None)),
                   story_arc)
            for number in range(1, size + 1)]
        hero = _character('Some Hero %d' % size, series.language, stories)
        for number, story in enumerate(stories):
            _character('Some Extra %d-%d' % (size, number),
                       series.language, [story])
        characters, character_page = _queries(client,
                                              _characters_url(story_arc))
        issues, issue_page = _queries(client, _issues_url(story_arc, hero))
        grid, grid_page = _queries(client, _issues_url(story_arc, hero)
                                   + '?display=grid')
        counts.append((characters, issues, grid))

        assert '1 to %d of %d characters' % (size + 1, size + 1) \
            in character_page
        assert '<a href="%s">%d</a>' % (_issues_url(story_arc, hero),
                                        size) in character_page
        for page in (issue_page, grid_page):
            assert '1 to %d of %d issue%s' % (
                size, size, 's' if size > 1 else '') in page
            for story in stories:
                assert 'href="%s"' % story.issue.get_absolute_url() in page

    assert counts[0] == counts[1] == counts[2], counts


def _first_appearance(page, character):
    """Return the First Appearance cell of `character` in the list `page`."""
    for row in _rows(page):
        if 'href="%s"' % character.get_absolute_url() in row[0]:
            return row[2]
    raise AssertionError('%s is not listed' % character)


def test_an_undated_first_appearance_shows_no_sort_value(client, arc):
    """
    A character whose issues in the arc all have no key date has no
    known first appearance: the cell shows the empty value of the
    table, never the value 9999-99-99 that only sorts those issues
    last, as the First Credit column of the creator lists does
    (CreatorBaseTable, empty_values '9999-99-99').
    """
    undated_only = _character('Some Drifter', arc.hero.language,
                              [_story(arc.undated, arc.story_arc)])

    page = _page(client, _characters_url(arc.story_arc))

    assert _first_appearance(page, undated_only) == '\u2014'
    assert '9999-99-99' not in page
    assert _first_appearance(page, arc.hero) == '1985-02-00'


def test_an_undated_first_appearance_in_a_universe_shows_no_sort_value(
        client, arc):
    """
    The Character List of a universe, whose table the one of a story arc
    extends, shows the same empty value for a character seen in that
    universe only in issues without a key date, and the date for the
    others.
    """
    universe = Universe.objects.create(name='Test Universe')
    undated_only = _character('Some Drifter', arc.hero.language,
                              [_story(arc.undated)])
    dated = _character('Some Walker', arc.hero.language,
                       [_story(arc.in_arc)])
    StoryCharacter.objects.filter(
        character__character__in=[undated_only, dated]).update(
          universe=universe)

    page = _page(client, '/universe/%d/characters/' % universe.id)

    assert _first_appearance(page, undated_only) == '\u2014'
    assert '9999-99-99' not in page
    assert _first_appearance(page, dated) == '1985-02-00'
