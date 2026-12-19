# -*- coding: utf-8 -*-
"""
The characters and groups of an approved sequence, as its issue page, its
text for the search index and the API, its credits and the compare page
show them: the same text and lists as before, while the appearances of the
sequence are read once, not again for each group, member and character.
"""

import re
from html import unescape

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Character, CharacterNameDetail, CharacterOrder,
                             CharacterOrderType, CharacterRelation,
                             CharacterRelationType, CharacterRole, Group,
                             GroupNameDetail, Issue, Multiverse, Publisher,
                             Series, Story, StoryCharacter, StoryGroup,
                             StoryType, Universe)
from apps.gcd.models.story import CharacterThroughOrder, show_characters
from apps.stddata.models import Country, Language

# the ids in the links, which differ from one test database to the next
LINK_ID = re.compile(r'/(character|group)/\d+/')
PANEL = re.compile(r'<div id="character-tabs-\d+">(.*?)<dl>', re.DOTALL)
TAG = re.compile(r'<[^>]+>')
# the appearances of characters and of groups, and the relations between
# characters
APPEARANCE_TABLES = ('gcd_story_character', 'gcd_group_character',
                     'gcd_character_relation')


def _masked(html):
    """html with the ids of its links left out."""
    return LINK_ID.sub(lambda link: '/%s/id/' % link.group(1), str(html))


def _text(html):
    """The text of a part of a page, without tags, its spaces collapsed."""
    return ' '.join(unescape(TAG.sub(' ', _masked(html))).split())


class Cast:
    """
    Two issues of 1940, a hero with the character of his civilian identity,
    a team with two members, a team without members in a second universe,
    a character of the second universe, a deleted appearance and a deleted
    group; with more, a further team with a member and a further hero with
    his civilian identity. The first universe belongs to a multiverse, and
    both universes are first published after the issue.
    """

    def __init__(self):
        """
        Create the issues, the story, the characters, the groups and the
        universes of the cast, as attributes of it.
        """
        country = Country.objects.get_or_create(
          code='zc', defaults={'name': 'Testland C'})[0]
        self.language = Language.objects.get_or_create(
          code='zc', defaults={'name': 'Testish C'})[0]
        publisher = Publisher.objects.create(
          name='Test Publisher', country=country, year_began=1940)
        series = Series.objects.create(
          name='Test Series', sort_name='Test Series', year_began=1940,
          country=country, language=self.language, publisher=publisher,
          is_comics_publication=True, has_gallery=False,
          publication_dates='1940')
        self.issues = [Issue.objects.create(
          number=str(number), series=series, sort_code=number,
          publication_date='1940', key_date='1940-0%d-00' % number)
          for number in (1, 2)]
        self.comic = StoryType.objects.get(name='comic story')
        self.alias = CharacterRelationType.objects.get_or_create(
          id=2, defaults={'type': 'alias of',
                          'reverse_type': 'secret identity of'})[0]
        for attribute, name, disambiguation in (
          ('hero', 'Some Hero', 'golden age'),
          ('person', 'Some Person', ''), ('first', 'First Member', ''),
          ('second', 'Second Member', ''), ('other', 'Other Hero', ''),
          ('gone', 'Deleted Character', ''), ('third', 'Third Member', ''),
          ('another', 'Another Hero', ''),
          ('civilian', 'Another Person', '')):
            setattr(self, attribute, self._name(name, disambiguation))
        self._identity(self.hero, self.person)
        self._identity(self.another, self.civilian)
        for attribute, name in (('team', 'Some Team'),
                                ('empty', 'Empty Team'),
                                ('dropped', 'Dropped Team'),
                                ('further', 'Further Team')):
            group = Group.objects.create(
              name=name, sort_name=name, disambiguation='',
              language=self.language, description='', notes='')
            setattr(self, attribute, GroupNameDetail.objects.create(
              name=name, sort_name=name, group=group, is_official_name=True))
        self.role = CharacterRole.objects.get_or_create(
          name='Some Role', defaults={'sort_code': 99})[0]
        self.universe = Universe.objects.create(
          name='Some Universe', designation='', year_first_published=1950,
          description='', notes='')
        self.universe.verse = Multiverse.objects.create(
          name='Some Multiverse', mainstream=self.universe)
        self.universe.save()
        self.other_universe = Universe.objects.create(
          name='Other Universe', designation='Earth-2',
          year_first_published=1960, description='', notes='')
        self.by_appearance = CharacterOrderType.objects.get_or_create(
          id=1, defaults={'name': 'appearance'})[0]

    def _name(self, name, disambiguation):
        """The official name of a new character."""
        character = Character.objects.create(
          name=name, sort_name=name, disambiguation=disambiguation,
          language=self.language, description='', notes='')
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, character=character,
          is_official_name=True)

    def _identity(self, hero, person):
        """person is the civilian identity of hero."""
        CharacterRelation.objects.create(
          from_character=hero.character, to_character=person.character,
          relation_type=self.alias, notes='')


@pytest.fixture
def cast(db):
    """The issue, characters, groups and universes of the sequences."""
    return Cast()


def _appear(story, name, universe, groups=(), **values):
    """The appearance of the character name in story."""
    values.setdefault('notes', '')
    appearance = StoryCharacter.objects.create(
      story=story, character=name, universe=universe, **values)
    appearance.group_name.set(groups)
    return appearance


def _sequence(cast, variant, issue=0):
    """
    A sequence of cast.issues[issue], with a text of characters, the cast
    and an order of the characters: the second member, then the hero, then
    the character of the second universe. 'plain' names its universe;
    'without a universe' names none, and the hero and his civilian
    identity appear without one; 'more' adds the further team with its
    member and the further hero with his civilian identity.
    """
    story = Story.objects.create(issue=cast.issues[issue], type=cast.comic,
                                 sequence_number=1, characters='a crowd')
    plain = variant != 'without a universe'
    if plain:
        story.universe.set([cast.universe])
    universe = cast.universe if plain else None
    hero = _appear(story, cast.hero, universe)
    _appear(story, cast.person, universe)
    in_team = {'group_universe': cast.universe, 'groups': [cast.team]}
    _appear(story, cast.first, cast.universe, **in_team)
    second = _appear(story, cast.second, cast.universe, role=cast.role,
                     notes='A note.', is_flashback=True, **in_team)
    StoryGroup.objects.create(story=story, group_name=cast.team,
                              universe=cast.universe, notes='A team note.')
    StoryGroup.objects.create(story=story, group_name=cast.empty,
                              universe=cast.other_universe, notes='')
    StoryGroup.objects.create(story=story, group_name=cast.dropped,
                              universe=cast.universe, notes='', deleted=True)
    other = _appear(story, cast.other, cast.other_universe)
    _appear(story, cast.gone, cast.universe, deleted=True)
    if variant == 'more':
        _appear(story, cast.third, cast.universe,
                group_universe=cast.universe, groups=[cast.further])
        StoryGroup.objects.create(story=story, group_name=cast.further,
                                  universe=cast.universe, notes='')
        _appear(story, cast.another, cast.universe)
        _appear(story, cast.civilian, cast.universe)
    order = CharacterOrder.objects.create(story=story,
                                          type=cast.by_appearance)
    for code, appearance in enumerate((second, hero, other)):
        CharacterThroughOrder.objects.create(
          order=order, story_character=appearance, order_code=code)
    return Story.objects.get(id=story.id)


def _listed(characters):
    """
    The groups and the characters that process_appearing_characters and
    process_ordered_appearing_characters give, by their names.
    """
    def named(entries):
        """The names of the characters of the entries, with their civilian
        identities and their universe."""
        return [[character.character.name,
                 [identity.character.name for identity in civilian],
                 str(universe) if universe else None]
                for character, civilian, universe in entries]
    groups, entries = characters
    return [[[group.group_name.name, str(universe) if universe else None,
              named(members)]
             for group, universe, members in groups], named(entries)]


def _shown(client, story):
    """
    The characters of story as each display shows them: the linked list of
    the credits, with and without its label, the text for the search index
    and the API, the compare cell, the lists of the issue page by name and
    by each order, and the characters panel of the issue page.
    """
    response = client.get(story.issue.get_absolute_url())
    assert response.status_code == 200
    return {
      'linked': _masked(story.show_characters(css_style=False)),
      'labelled': _masked(Story.objects.get(id=story.id).show_characters()),
      'text': Story.objects.get(id=story.id).show_characters_as_text(),
      'compare': _masked(show_characters(Story.objects.get(id=story.id),
                                         css_style=False, compare=True)),
      'by name': _listed(Story.objects.get(id=story.id)
                         .process_appearing_characters()),
      'by order': [_listed(order.process_ordered_appearing_characters())
                   for order in Story.objects.get(id=story.id)
                   .character_orders.all()],
      'issue page': [_text(panel) for panel in
                     PANEL.findall(response.content.decode())],
    }


# What each display showed on beta, before the appearances were
# read once.
EXPECTED = {
  'plain': {
    'linked': (
      '<a href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Some Team</b></a> (A team '
      'note.): <a href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Other Hero</a> <i>(Other Universe '
      '- Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd'),
    'labelled': (
      '<dt class="credit_tag"><span '
      'class="credit_label">Characters</span></dt><dd '
      'class="credit_def"><span class="credit_value"><a '
      'href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Some Team</b></a> (A team '
      'note.): <a href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Other Hero</a> <i>(Other Universe '
      '- Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd</span></dd>'),
    'text': (
      'Empty Team (Other Universe - Earth-2); Some Team (A team note.) '
      '[First Member; Second Member (flashback) (Some Role) (A note.)]; '
      'Other Hero (Other Universe - Earth-2); Some Hero [Some Person]; a '
      'crowd'),
    'compare': (
      '<a href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Some Team</b></a> (A team '
      'note.): <a href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Other Hero</a> <i>(Other Universe '
      '- Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd<br><br>For '
      'information, linked characters with disambiguation and '
      'universe:<br>Empty Team - Other Universe - Earth-2<br><br>Some Team - '
      'Some Universe: <br>&nbsp;&nbsp; First Member - Some Multiverse : Some '
      'Universe<br>&nbsp;&nbsp; Second Member - Some Multiverse : Some '
      'Universe<br><br>Other Hero - Other Universe - Earth-2<br>Some Hero '
      '[golden age] [Some Person] - Some Multiverse : Some '
      'Universe<br><br>Note: Universe "Some Multiverse : Some Universe" used '
      'before its year first published 1950.<br><br>Note: Universe "Other '
      'Universe - Earth-2" used before its year first published 1960.'),
    'by name': (
      [[['Empty Team', 'Other Universe - Earth-2', []],
        ['Some Team', None,
         [['First Member', [], None], ['Second Member', [], None]]]],
       [['Other Hero', [], 'Other Universe - Earth-2'],
        ['Some Hero', ['Some Person'], None]]]),
    'by order': (
      [[[['Empty Team', 'Other Universe - Earth-2', []],
         ['Some Team', None,
          [['Second Member', [], None], ['First Member', [], None]]]],
        [['Some Hero', ['Some Person'], None],
         ['Other Hero', [], 'Other Universe - Earth-2']]]]),
    'issue page': (
      ['Characters: Ordered by: Name Appearance Empty Team (Other Universe '
       '- Earth-2) Some Team (A team note.) First Member Second Member '
       '(flashback) (Some Role) (A note.) Other Hero (Other Universe - '
       'Earth-2) Some Hero [ Some Person ] Empty Team (Other Universe - '
       'Earth-2) Some Team (A team note.) Second Member (flashback) (Some '
       'Role) (A note.) First Member Some Hero [ Some Person ] Other Hero '
       '(Other Universe - Earth-2) a crowd']),
  },
  'without a universe': {
    'linked': (
      '<a href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Some Team</b></a> (A team '
      'note.): <a href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Other Hero</a> <i>(Other Universe '
      '- Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd'),
    'labelled': (
      '<dt class="credit_tag"><span '
      'class="credit_label">Characters</span></dt><dd '
      'class="credit_def"><span class="credit_value"><a '
      'href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Some Team</b></a> (A team '
      'note.): <a href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Other Hero</a> <i>(Other Universe '
      '- Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd</span></dd>'),
    'text': (
      'Empty Team (Other Universe - Earth-2); Some Team (A team note.) '
      '[First Member; Second Member (flashback) (Some Role) (A note.)]; '
      'Other Hero (Other Universe - Earth-2); Some Hero [Some Person]; a '
      'crowd'),
    'compare': (
      '<a href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Some Team</b></a> (A team '
      'note.): <a href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Other Hero</a> <i>(Other Universe '
      '- Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd<br><br>For '
      'information, linked characters with disambiguation and '
      'universe:<br>Empty Team - Other Universe - Earth-2<br><br>Some Team - '
      'Some Universe: <br>&nbsp;&nbsp; First Member - Some Multiverse : Some '
      'Universe<br>&nbsp;&nbsp; Second Member - Some Multiverse : Some '
      'Universe<br><br>Other Hero - Other Universe - Earth-2<br>Some Hero '
      '[golden age] [Some Person]<br><br>Note: Universe "Some Multiverse : '
      'Some Universe" used before its year first published '
      '1950.<br><br>Note: Universe "Other Universe - Earth-2" used before '
      'its year first published 1960.'),
    'by name': (
      [[['Empty Team', 'Other Universe - Earth-2', []],
        ['Some Team', None,
         [['First Member', [], None], ['Second Member', [], None]]]],
       [['Other Hero', [], 'Other Universe - Earth-2'],
        ['Some Hero', ['Some Person'], 'without a universe']]]),
    'by order': (
      [[[['Empty Team', 'Other Universe - Earth-2', []],
         ['Some Team', None,
          [['Second Member', [], None], ['First Member', [], None]]]],
        [['Some Hero', ['Some Person'], 'without a universe'],
         ['Other Hero', [], 'Other Universe - Earth-2']]]]),
    'issue page': (
      ['Characters: Ordered by: Name Appearance Empty Team (Other Universe '
       '- Earth-2) Some Team (A team note.) First Member Second Member '
       '(flashback) (Some Role) (A note.) Other Hero (Other Universe - '
       'Earth-2) Some Hero [ Some Person ] (without a universe) Empty Team '
       '(Other Universe - Earth-2) Some Team (A team note.) Second Member '
       '(flashback) (Some Role) (A note.) First Member Some Hero [ Some '
       'Person ] (without a universe) Other Hero (Other Universe - Earth-2) '
       'a crowd']),
  },
  'more': {
    'linked': (
      '<a href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Further Team</b></a>: <a '
      'href="/character/id/">Third Member</a><br><a '
      'href="/group/id/"><b>Some Team</b></a> (A team note.): <a '
      'href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Another Hero</a> [<a '
      'href="/character/id/">Another Person</a>]; <a '
      'href="/character/id/">Other Hero</a> <i>(Other Universe - '
      'Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd'),
    'labelled': (
      '<dt class="credit_tag"><span '
      'class="credit_label">Characters</span></dt><dd '
      'class="credit_def"><span class="credit_value"><a '
      'href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Further Team</b></a>: <a '
      'href="/character/id/">Third Member</a><br><a '
      'href="/group/id/"><b>Some Team</b></a> (A team note.): <a '
      'href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Another Hero</a> [<a '
      'href="/character/id/">Another Person</a>]; <a '
      'href="/character/id/">Other Hero</a> <i>(Other Universe - '
      'Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd</span></dd>'),
    'text': (
      'Empty Team (Other Universe - Earth-2); Further Team [Third Member]; '
      'Some Team (A team note.) [First Member; Second Member (flashback) '
      '(Some Role) (A note.)]; Another Hero [Another Person]; Other Hero '
      '(Other Universe - Earth-2); Some Hero [Some Person]; a crowd'),
    'compare': (
      '<a href="/group/id/"><b>Empty Team</b></a> <i>(Other Universe - '
      'Earth-2)</i><br><a href="/group/id/"><b>Further Team</b></a>: <a '
      'href="/character/id/">Third Member</a><br><a '
      'href="/group/id/"><b>Some Team</b></a> (A team note.): <a '
      'href="/character/id/">First Member</a>; <a '
      'href="/character/id/">Second Member</a> (flashback) (Some Role) (A '
      'note.)<br><a href="/character/id/">Another Hero</a> [<a '
      'href="/character/id/">Another Person</a>]; <a '
      'href="/character/id/">Other Hero</a> <i>(Other Universe - '
      'Earth-2)</i>; <a href="/character/id/">Some Hero</a> [<a '
      'href="/character/id/">Some Person</a>]; a crowd<br><br>For '
      'information, linked characters with disambiguation and '
      'universe:<br>Empty Team - Other Universe - Earth-2<br><br>Further '
      'Team - Some Universe: <br>&nbsp;&nbsp; Third Member - Some Multiverse '
      ': Some Universe<br><br>Some Team - Some Universe: <br>&nbsp;&nbsp; '
      'First Member - Some Multiverse : Some Universe<br>&nbsp;&nbsp; Second '
      'Member - Some Multiverse : Some Universe<br><br>Another Hero [Another '
      'Person] - Some Multiverse : Some Universe<br>Other Hero - Other '
      'Universe - Earth-2<br>Some Hero [golden age] [Some Person] - Some '
      'Multiverse : Some Universe<br><br>Note: Universe "Some Multiverse : '
      'Some Universe" used before its year first published '
      '1950.<br><br>Note: Universe "Other Universe - Earth-2" used before '
      'its year first published 1960.'),
    'by name': (
      [[['Empty Team', 'Other Universe - Earth-2', []],
        ['Further Team', None, [['Third Member', [], None]]],
        ['Some Team', None,
         [['First Member', [], None], ['Second Member', [], None]]]],
       [['Another Hero', ['Another Person'], None],
        ['Other Hero', [], 'Other Universe - Earth-2'],
        ['Some Hero', ['Some Person'], None]]]),
    'by order': (
      [[[['Empty Team', 'Other Universe - Earth-2', []],
         ['Further Team', None, [['Third Member', [], None]]],
         ['Some Team', None,
          [['Second Member', [], None], ['First Member', [], None]]]],
        [['Some Hero', ['Some Person'], None],
         ['Other Hero', [], 'Other Universe - Earth-2'],
         ['Another Hero', ['Another Person'], None]]]]),
    'issue page': (
      ['Characters: Ordered by: Name Appearance Empty Team (Other Universe '
       '- Earth-2) Further Team Third Member Some Team (A team note.) First '
       'Member Second Member (flashback) (Some Role) (A note.) Another Hero '
       '[ Another Person ] Other Hero (Other Universe - Earth-2) Some Hero '
       '[ Some Person ] Empty Team (Other Universe - Earth-2) Further Team '
       'Third Member Some Team (A team note.) Second Member (flashback) '
       '(Some Role) (A note.) First Member Some Hero [ Some Person ] Other '
       'Hero (Other Universe - Earth-2) Another Hero [ Another Person ] a '
       'crowd']),
  },
}


@pytest.mark.django_db
@pytest.mark.parametrize('variant', ['plain', 'without a universe', 'more'])
def test_characters_are_shown_as_before(client, cast, variant):
    """Each display shows the characters of a sequence as on beta."""
    story = _sequence(cast, variant)
    assert _shown(client, story) == EXPECTED[variant]


# The displays of _shown, as they are called.
DISPLAYS = {
  'linked': lambda client, story: story.show_characters(css_style=False),
  'labelled': lambda client, story: story.show_characters(),
  'text': lambda client, story: story.show_characters_as_text(),
  'compare': lambda client, story: show_characters(
    story, css_style=False, compare=True),
  'by name': lambda client, story: story.process_appearing_characters(),
  'by order': lambda client, story: [
    order.process_ordered_appearing_characters()
    for order in story.character_orders.all()],
  'issue page': lambda client, story: client.get(
    story.issue.get_absolute_url()),
}


def _appearance_reads(client, story, display):
    """The statements on each of APPEARANCE_TABLES of display for story."""
    story = Story.objects.get(id=story.id)
    with CaptureQueriesContext(connection) as queries:
        DISPLAYS[display](client, story)
    found = [re.search(r'\bFROM `(\w+)`', query['sql'])
             for query in queries.captured_queries]
    tables = [table.group(1) for table in found if table]
    return {table: tables.count(table) for table in APPEARANCE_TABLES}


@pytest.mark.django_db
@pytest.mark.parametrize('display', sorted(DISPLAYS))
def test_appearances_are_read_once(client, cast, display):
    """
    Each display reads the appearances of characters and of groups and
    the relations between characters as often for a sequence with a
    further team, its member and a further hero with his civilian identity
    as for one without them, the appearances of characters in one
    statement.
    """
    reads = [_appearance_reads(client, _sequence(cast, variant, issue),
                               display)
             for issue, variant in enumerate(('plain', 'more'))]
    assert reads[0] == reads[1]
    assert reads[0]['gcd_story_character'] == 1


def _bare_sequence(cast):
    """A sequence of the first issue in the first universe, no cast yet."""
    story = Story.objects.create(issue=cast.issues[0], type=cast.comic,
                                 sequence_number=1, characters='')
    story.universe.set([cast.universe])
    return story


@pytest.mark.django_db
def test_same_team_in_two_universes_keeps_its_members_apart(cast):
    """
    The same team appears in two universes, with one member in each: each
    team shows only the member of its own universe, as on beta.
    """
    story = _bare_sequence(cast)
    _appear(story, cast.first, cast.universe, group_universe=cast.universe,
            groups=[cast.team])
    _appear(story, cast.second, cast.other_universe,
            group_universe=cast.other_universe, groups=[cast.team])
    for universe in (cast.universe, cast.other_universe):
        StoryGroup.objects.create(story=story, group_name=cast.team,
                                  universe=universe, notes='')
    story = Story.objects.get(id=story.id)
    assert story.show_characters_as_text() == (
      'Some Team [First Member]; Some Team (Other Universe - Earth-2) '
      '[Second Member (Other Universe - Earth-2)]; ')
    assert _listed(Story.objects.get(id=story.id)
                   .process_appearing_characters()) == [
      [['Some Team', None, [['First Member', [], None]]],
       ['Some Team', 'Other Universe - Earth-2',
        [['Second Member', [], 'Other Universe - Earth-2']]]], []]


@pytest.mark.django_db
def test_civilian_identity_only_in_a_team_is_not_shown_with_the_hero(cast):
    """
    The hero appears without a team and his civilian identity appears only
    as a member of a team: the hero is shown without his civilian identity,
    as on beta, because the identities shown with a character are those
    among the characters without a team.
    """
    story = _bare_sequence(cast)
    _appear(story, cast.hero, cast.universe)
    _appear(story, cast.person, cast.universe, group_universe=cast.universe,
            groups=[cast.team])
    StoryGroup.objects.create(story=story, group_name=cast.team,
                              universe=cast.universe, notes='')
    story = Story.objects.get(id=story.id)
    assert story.show_characters_as_text() == (
      'Some Team [Some Person]; Some Hero')


@pytest.mark.django_db
def test_member_of_two_teams_is_shown_in_both(cast):
    """
    A character is a member of two teams of the sequence: each team shows
    the character, as on beta, where the members of a team are the
    appearances with its group name.
    """
    story = _bare_sequence(cast)
    _appear(story, cast.first, cast.universe, group_universe=cast.universe,
            groups=[cast.team, cast.further])
    for team in (cast.team, cast.further):
        StoryGroup.objects.create(story=story, group_name=team,
                                  universe=cast.universe, notes='')
    text = Story.objects.get(id=story.id).show_characters_as_text()
    assert 'Some Team [First Member]' in text
    assert 'Further Team [First Member]' in text


@pytest.mark.django_db
def test_civilian_identity_in_another_universe_is_shown(cast):
    """
    The hero appears in one universe and his civilian identity in another:
    the civilian identity is still shown, as on beta, where a civilian
    identity is left out only when its hero appears in the same universe.
    """
    story = _bare_sequence(cast)
    _appear(story, cast.hero, cast.universe)
    _appear(story, cast.person, cast.other_universe)
    text = Story.objects.get(id=story.id).show_characters_as_text()
    assert 'Some Hero' in text
    assert 'Some Person (Other Universe - Earth-2)' in text
