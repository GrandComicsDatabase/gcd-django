# -*- coding: utf-8 -*-
"""
The characters and groups of an approved sequence, as its issue page, its
text for the search index and the API, its credits and the compare page
show them: the same text and lists as before, while the appearances of the
sequence are read once, not again for each group, member and character;
and those of a sequence revision, as the compare pages and the preview of
a change show them.
"""

import itertools
import re
from collections import Counter
from datetime import timedelta
from html import unescape
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail, CharacterOrder,
                             CharacterOrderType, CharacterRelation,
                             CharacterRelationType, CharacterRole, Group,
                             GroupNameDetail, Issue, Multiverse, Publisher,
                             Series, Story, StoryCharacter, StoryGroup,
                             StoryType, Universe)
from apps.gcd.models.story import (CharacterThroughOrder,
                                   _build_character_identity_cache,
                                   show_characters)
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, CharacterOrderRevision,
                            CharacterThroughOrderRevision, IssueRevision,
                            PreviewStory, RevisionLock,
                            StoryCharacterRevision,
                            StoryGroupRevision, StoryRevision)
from apps.oi.templatetags.compare import field_value
from apps.stats.models import CountStats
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


# What the credit, the text and the compare cell showed on beta for a
# member of a team with his civilian identity in the sequence.
EXPECTED_MEMBER = {
  'linked': (
    '<a href="/group/id/"><b>Some Team</b></a>: <a '
    'href="/character/id/">Masked Member</a> [<a '
    'href="/character/id/">Member Person</a>]<br>a crowd'),
  'text': 'Some Team [Masked Member [Member Person]]; a crowd',
  'compare': (
    '<a href="/group/id/"><b>Some Team</b></a>: <a '
    'href="/character/id/">Masked Member</a> [<a '
    'href="/character/id/">Member Person</a>]<br>a crowd<br><br>For '
    'information, linked characters with disambiguation and '
    'universe:<br>Some Team - Some Universe: <br>&nbsp;&nbsp; Masked '
    'Member [Member Person] - Some Multiverse : Some '
    'Universe<br><br><br><br>Note: Universe "Some Multiverse : Some '
    'Universe" used before its year first published 1950.'),
}


@pytest.mark.django_db
def test_group_member_shows_his_civilian_identity(cast):
    """
    A member of a team whose civilian identity appears in the same
    universe without a group: the credit, the text and the compare cell
    show the civilian identity after the member, as on beta.
    """
    member = cast._name('Masked Member', '')
    person = cast._name('Member Person', '')
    cast._identity(member, person)
    story = Story.objects.create(issue=cast.issues[0], type=cast.comic,
                                 sequence_number=1, characters='a crowd')
    story.universe.set([cast.universe])
    _appear(story, member, cast.universe, group_universe=cast.universe,
            groups=[cast.team])
    _appear(story, person, cast.universe)
    StoryGroup.objects.create(story=story, group_name=cast.team,
                              universe=cast.universe, notes='')
    shown = {
      'linked': _masked(Story.objects.get(id=story.id)
                        .show_characters(css_style=False)),
      'text': Story.objects.get(id=story.id).show_characters_as_text(),
      'compare': _masked(show_characters(Story.objects.get(id=story.id),
                                         css_style=False, compare=True)),
    }
    assert shown == EXPECTED_MEMBER


# What each display showed on beta for a team in two universes, with
# its members in the first universe only.
EXPECTED_TWO_UNIVERSES = {
  'linked': (
    '<a href="/group/id/"><b>Some Team</b></a>: <a '
    'href="/character/id/">First Member</a>; <a '
    'href="/character/id/">Second Member</a><br><a '
    'href="/group/id/"><b>Some Team</b></a> <i>(Other Universe - '
    'Earth-2)</i><br>'),
  'labelled': (
    '<dt class="credit_tag"><span '
    'class="credit_label">Characters</span></dt><dd '
    'class="credit_def"><span class="credit_value"><a '
    'href="/group/id/"><b>Some Team</b></a>: <a '
    'href="/character/id/">First Member</a>; <a '
    'href="/character/id/">Second Member</a><br><a '
    'href="/group/id/"><b>Some Team</b></a> <i>(Other Universe '
    '- Earth-2)</i><br></span></dd>'),
  'text': (
    'Some Team [First Member; Second Member]; Some Team (Other '
    'Universe - Earth-2)'),
  'compare': (
    '<a href="/group/id/"><b>Some Team</b></a>: <a '
    'href="/character/id/">First Member</a>; <a '
    'href="/character/id/">Second Member</a><br><a '
    'href="/group/id/"><b>Some Team</b></a> <i>(Other Universe - '
    'Earth-2)</i><br><br><br>For information, linked characters '
    'with disambiguation and universe:<br>Some Team - Some '
    'Universe: <br>&nbsp;&nbsp; First Member - Some Multiverse : '
    'Some Universe<br>&nbsp;&nbsp; Second Member - Some '
    'Multiverse : Some Universe<br><br>Some Team - Other '
    'Universe - Earth-2<br><br><br><br>Note: Universe "Some '
    'Multiverse : Some Universe" used before its year first '
    'published 1950.'),
  'by name': (
    [[['Some Team', None,
       [['First Member', [], None], ['Second Member', [], None]]],
      ['Some Team', 'Other Universe - Earth-2', []]],
     []]),
  'by order': [],
  'issue page': (
    ['Characters: Some Team First Member Second Member Some '
     'Team (Other Universe - Earth-2)']),
}


@pytest.mark.django_db
def test_group_in_two_universes_lists_its_members_once(client, cast):
    """
    A team that appears in two universes, with its members in the first
    universe only: each display lists the members under the team of the
    first universe and none under the team of the second, as on beta.
    """
    story = Story.objects.create(issue=cast.issues[0], type=cast.comic,
                                 sequence_number=1)
    story.universe.set([cast.universe])
    in_team = {'group_universe': cast.universe, 'groups': [cast.team]}
    _appear(story, cast.first, cast.universe, **in_team)
    _appear(story, cast.second, cast.universe, **in_team)
    for universe in (cast.universe, cast.other_universe):
        StoryGroup.objects.create(story=story, group_name=cast.team,
                                  universe=universe, notes='')
    assert _shown(client, story) == EXPECTED_TWO_UNIVERSES


# What each display showed on beta for a hero whose civilian identity
# appears only as a member of a team.
EXPECTED_IDENTITY_IN_GROUP = {
  'linked': (
    '<a href="/group/id/"><b>Some Team</b></a>: <a '
    'href="/character/id/">Some Person</a><br><a '
    'href="/character/id/">Some Hero</a>; a crowd'),
  'labelled': (
    '<dt class="credit_tag"><span '
    'class="credit_label">Characters</span></dt><dd '
    'class="credit_def"><span class="credit_value"><a '
    'href="/group/id/"><b>Some Team</b></a>: <a '
    'href="/character/id/">Some Person</a><br><a '
    'href="/character/id/">Some Hero</a>; a crowd</span></dd>'),
  'text': 'Some Team [Some Person]; Some Hero; a crowd',
  'compare': (
    '<a href="/group/id/"><b>Some Team</b></a>: <a '
    'href="/character/id/">Some Person</a><br><a '
    'href="/character/id/">Some Hero</a>; a crowd<br><br>For '
    'information, linked characters with disambiguation and '
    'universe:<br>Some Team - Some Universe: <br>&nbsp;&nbsp; '
    'Some Person - Some Multiverse : Some Universe<br><br>Some '
    'Hero [golden age] - Some Multiverse : Some '
    'Universe<br><br>Note: Universe "Some Multiverse : Some '
    'Universe" used before its year first published 1950.'),
  'by name': (
    [[['Some Team', None, [['Some Person', [], None]]]],
     [['Some Hero', ['Some Person'], None]]]),
  'by order': [],
  'issue page': (
    ['Characters: Some Team Some Person Some Hero [ Some '
     'Person ] a crowd']),
}


@pytest.mark.django_db
def test_civilian_identity_only_in_a_group_is_not_shown_after_the_hero(
        client, cast):
    """
    A hero who appears without a group, while the character of his
    civilian identity appears only as a member of a team: each display
    shows the civilian identity as a member of the team; the credit, the
    text and the compare cell do not show it again after the hero, while
    the list by name and the characters panel of the issue page show it
    after the hero too, as on beta.
    """
    story = Story.objects.create(issue=cast.issues[0], type=cast.comic,
                                 sequence_number=1, characters='a crowd')
    story.universe.set([cast.universe])
    _appear(story, cast.hero, cast.universe)
    _appear(story, cast.person, cast.universe,
            group_universe=cast.universe, groups=[cast.team])
    StoryGroup.objects.create(story=story, group_name=cast.team,
                              universe=cast.universe, notes='')
    assert _shown(client, story) == EXPECTED_IDENTITY_IN_GROUP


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


def _revision(cast, variant, issue=0):
    """
    A sequence revision of an open change with the appearances of the
    sequence of _sequence that are not deleted, as copying the sequence
    gives them.
    """
    story = _sequence(cast, variant, issue)
    indexer = User.objects.get_or_create(username='tester')[0]
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=indexer, change_type=CTYPES['issue'])
    revision = StoryRevision.clone(story, changeset, fork=True)
    for character in story.active_characters:
        StoryCharacterRevision.clone(character, changeset, fork=True,
                                     story_revision=revision)
    for group in story.active_groups:
        StoryGroupRevision.clone(group, changeset, fork=True,
                                 story_revision=revision)
    return StoryRevision.objects.get(id=revision.id)


# The displays of a sequence revision: the compare cell of the compare
# pages, and the characters credit and the list by name of the preview
# of a change.
REVISION_DISPLAYS = {
  'compare': lambda revision: field_value(revision, 'characters'),
  'labelled': lambda revision: PreviewStory.init(revision)
  .show_characters(),
  'by name': lambda revision: PreviewStory.init(revision)
  .process_appearing_characters(),
}


@pytest.mark.django_db
@pytest.mark.parametrize('variant', ['plain', 'without a universe', 'more'])
def test_revision_characters_are_shown_as_before(cast, variant):
    """
    The compare cell and the preview show the characters of a sequence
    revision as the compare cell and the characters credit of the
    sequence showed them on beta.
    """
    revision = _revision(cast, variant)
    shown = {
      'compare': _masked(REVISION_DISPLAYS['compare'](revision)),
      'labelled': _masked(REVISION_DISPLAYS['labelled'](revision)),
      'by name': _listed(REVISION_DISPLAYS['by name'](revision)),
    }
    assert shown == {display: EXPECTED[variant][display]
                     for display in REVISION_DISPLAYS}


@pytest.mark.django_db
@pytest.mark.parametrize('display', sorted(REVISION_DISPLAYS))
def test_revision_characters_read_as_often_for_more_items(cast, display):
    """
    The compare cell and the preview make as many statements for a
    sequence revision with a further team, its member and a further hero
    with his civilian identity as for one without them, the further member
    and hero with a role: the universe, the multiverse, the role and the
    group of each appearance come with the appearances.
    """
    counts = []
    for issue, variant in enumerate(('plain', 'more')):
        revision = _revision(cast, variant, issue)
        revision.story_character_revisions.filter(
          character__in=[cast.third, cast.another]).update(role=cast.role)
        with CaptureQueriesContext(connection) as queries:
            REVISION_DISPLAYS[display](revision)
        counts.append(len(queries.captured_queries))
    assert counts[0] == counts[1]


def _edited_revision(cast, variant, issue=0):
    """
    The revision of an open change that edits an approved sequence, with
    the revision of each of its appearances, all as approved: each has
    the approved revision as its previous one. The further member and
    hero have a role.
    """
    approved = _revision(cast, variant, issue)
    approved.story_character_revisions.filter(
      character__in=[cast.third, cast.another]).update(role=cast.role)
    story = Story.objects.get(issue=cast.issues[issue])
    story.appearing_characters.filter(
      character__in=[cast.third, cast.another]).update(role=cast.role)
    StoryRevision.objects.filter(id=approved.id).update(
      story=story, committed=True)
    for character in story.active_characters:
        approved.story_character_revisions.filter(
          character=character.character).update(
          story_character=character, committed=True)
    for group in story.active_groups:
        approved.story_group_revisions.filter(
          group_name=group.group_name).update(
          story_group=group, committed=True)
    Changeset.objects.filter(id=approved.changeset_id).update(
      state=states.APPROVED)
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=approved.changeset.indexer,
      change_type=CTYPES['issue'])
    revision = StoryRevision.clone(story, changeset)
    for character in story.active_characters:
        StoryCharacterRevision.clone(character, changeset,
                                     story_revision=revision)
    for group in story.active_groups:
        StoryGroupRevision.clone(group, changeset, story_revision=revision)
    return StoryRevision.objects.get(id=revision.id)


@pytest.mark.django_db
def test_comparing_a_revision_reads_as_often_for_more_items(cast):
    """
    The compare pages look for a change in each appearance of a sequence
    revision. They make as many statements for a sequence with a further
    team, its member and a further hero with his civilian identity as for
    one without them: the previous revision of each appearance, and the
    names, roles, universes and groups of both, come with the appearances.
    """
    counts = []
    for issue, variant in enumerate(('plain', 'more')):
        revision = _edited_revision(cast, variant, issue)
        with CaptureQueriesContext(connection) as queries:
            revision.compare_changes()
        assert not revision.changed['characters']
        counts.append(len(queries.captured_queries))
    assert counts[0] == counts[1]


@pytest.mark.django_db
@pytest.mark.parametrize('edit', ['character', 'role', 'universe', 'group',
                                  'group universe', 'team universe'])
def test_an_edited_appearance_marks_the_characters_as_changed(cast, edit):
    """
    One edited value of one appearance of a character or a team marks the
    characters of the sequence revision as changed on the compare pages.
    """
    revision = _edited_revision(cast, 'more')
    member = revision.story_character_revisions.get(character=cast.third)
    if edit == 'group':
        member.group_name.set([cast.team])
    elif edit == 'team universe':
        revision.story_group_revisions.filter(
          group_name=cast.further).update(universe=cast.other_universe)
    else:
        field, value = {
          'character': ('character', cast.gone),
          'role': ('role', None),
          'universe': ('universe', cast.other_universe),
          'group universe': ('group_universe', cast.other_universe),
        }[edit]
        setattr(member, field, value)
        member.save()
    revision.compare_changes()
    assert revision.changed['characters']
    assert revision.is_changed


def _remove(revision, names=(), group_names=()):
    """
    Mark the appearances of the characters names and of the teams
    group_names as removed in revision, as the form of a sequence does.
    """
    for appearance in itertools.chain(
      revision.story_character_revisions.filter(character__in=names),
      revision.story_group_revisions.filter(group_name__in=group_names)):
        appearance.deleted = True
        appearance.save()


@pytest.mark.django_db
@pytest.mark.parametrize('removed', ['character', 'team'])
def test_a_removed_appearance_marks_the_characters_as_changed(cast,
                                                              removed):
    """
    A change that only removes the appearance of a character, or of a
    team, from a sequence marks the characters of the sequence revision
    as changed on the compare pages.
    """
    revision = _edited_revision(cast, 'more')
    if removed == 'character':
        _remove(revision, names=[cast.another])
    else:
        _remove(revision, group_names=[cast.empty])
    revision.compare_changes()
    assert revision.changed['characters']
    assert revision.is_changed


@pytest.mark.django_db
def test_removed_appearances_of_a_revision_are_not_shown(cast):
    """
    A change removes the further team, its member, the further hero and
    his civilian identity from a sequence. The compare cell and the
    preview then show the characters of the sequence revision as beta
    showed those of the sequence without them.
    """
    revision = _edited_revision(cast, 'more')
    _remove(revision, names=[cast.third, cast.another, cast.civilian],
            group_names=[cast.further])
    revision = StoryRevision.objects.get(id=revision.id)
    shown = {
      'compare': _masked(REVISION_DISPLAYS['compare'](revision)),
      'labelled': _masked(REVISION_DISPLAYS['labelled'](revision)),
      'by name': _listed(REVISION_DISPLAYS['by name'](revision)),
    }
    assert shown == {display: EXPECTED['plain'][display]
                     for display in REVISION_DISPLAYS}


def _twin(cast, name):
    """A new character whose official name sorts as 'Twin'."""
    character = Character.objects.create(
      name=name, sort_name='Twin', disambiguation='',
      language=cast.language, description='', notes='')
    return CharacterNameDetail.objects.create(
      name=name, sort_name='Twin', character=character,
      is_official_name=True)


@pytest.mark.django_db
def test_revision_appearances_are_ordered_up_to_their_id(cast):
    """
    A sequence revision reads its appearances of characters and of groups
    in an order that ends with the id of the revision of the appearance,
    so that appearances with the same sort name come in one defined
    order on the compare pages and in the preview of a change.
    """
    revision = _revision(cast, 'plain')
    orders = {}
    for model, appearances in (
      (StoryCharacterRevision, lambda: list(revision.active_characters)),
      (StoryGroupRevision, lambda: list(revision.active_groups))):
        with CaptureQueriesContext(connection) as queries:
            appearances()
        assert len(queries.captured_queries) == 1
        orders[model._meta.db_table] = queries.captured_queries[0][
          'sql'].rsplit(' ORDER BY ', 1)[-1].strip()

    for table, order in orders.items():
        assert order.endswith('`%s`.`id` ASC' % table), order


@pytest.mark.django_db
def test_same_sort_names_of_a_revision_are_shown_in_revision_order(cast):
    """
    Two appearances of a sequence revision whose characters have the
    same sort name are shown in the order of their revisions, in the
    compare cell and in the preview: the first one names the character
    created last, so neither the name nor its id gives this order.
    """
    revision = _revision(cast, 'plain')
    first_name = _twin(cast, 'Twin Alpha')
    last_name = _twin(cast, 'Twin Beta')
    for name in (last_name, first_name):
        StoryCharacterRevision(character=name).save_added_revision(
          changeset=revision.changeset, story_revision=revision)

    for display in ('compare', 'labelled'):
        shown = str(REVISION_DISPLAYS[display](revision))
        assert 0 < shown.index('Twin Beta') < shown.index('Twin Alpha')
    by_name = _listed(REVISION_DISPLAYS['by name'](revision))[1]
    assert [entry[0] for entry in by_name][-2:] == ['Twin Beta',
                                                    'Twin Alpha']


def _unsorted_names(cast):
    """
    Two characters and two teams: the first of each pair, by the id and
    by the name itself, is the last one by its sort name.
    """
    characters, teams = [], []
    for name, sort_name in (('Alice Young', 'Young, Alice'),
                            ('Zelda Abbot', 'Abbot, Zelda')):
        character = cast._name(name, '')
        character.sort_name = sort_name
        character.save()
        characters.append(character)
    for name, sort_name in (('A Yellow Team', 'Yellow Team'),
                            ('The Azure Team', 'Azure Team')):
        group = Group.objects.create(
          name=name, sort_name=sort_name, disambiguation='',
          language=cast.language, description='', notes='')
        teams.append(GroupNameDetail.objects.create(
          name=name, sort_name=sort_name, group=group,
          is_official_name=True))
    return characters, teams


def _linked_names(html):
    """The characters and the teams that html links, in its order."""
    return (re.findall(r'<a href="/character/\d+/">([^<]+)</a>', html),
            re.findall(r'<a href="/group/\d+/"><b>([^<]+)</b></a>', html))


# _unsorted_names by the sort names.
BY_SORT_NAME = (['Zelda Abbot', 'Alice Young'],
                ['The Azure Team', 'A Yellow Team'])


@pytest.mark.django_db
def test_a_sequence_lists_its_appearances_by_sort_name(client, cast):
    """
    The issue page, and the credit of a sequence that the page did not
    load, list the characters and the teams by their sort name, as beta
    does, and not in the order in which they were added.
    """
    story = Story.objects.create(issue=cast.issues[0], type=cast.comic,
                                 sequence_number=1)
    characters, teams = _unsorted_names(cast)
    for character in characters:
        _appear(story, character, None)
    for team in teams:
        StoryGroup.objects.create(story=story, group_name=team, notes='')

    response = client.get(story.issue.get_absolute_url())

    assert _linked_names(response.content.decode()) == BY_SORT_NAME
    assert _linked_names(Story.objects.get(id=story.id)
                         .show_characters()) == BY_SORT_NAME


@pytest.fixture
def unsorted_change(client, cast):
    """
    An open change of an issue with a sequence of the characters and the
    teams of _unsorted_names, added in their order, seen by its indexer.
    """
    revision = _revision(cast, 'plain')
    changeset, issue = revision.changeset, revision.issue
    IssueRevision.objects.create(
      changeset=changeset, issue=issue, series=issue.series,
      number=issue.number, key_date=issue.key_date)
    Indexer.objects.create(user=changeset.indexer,
                           country=issue.series.country,
                           seen_privacy_policy=True)
    revision.story_character_revisions.all().delete()
    revision.story_group_revisions.all().delete()
    characters, teams = _unsorted_names(cast)
    for character in characters:
        StoryCharacterRevision(character=character).save_added_revision(
          changeset=changeset, story_revision=revision)
    for team in teams:
        StoryGroupRevision(group_name=team).save_added_revision(
          changeset=changeset, story_revision=revision)
    client.force_login(changeset.indexer)
    return changeset


@pytest.mark.django_db
@pytest.mark.parametrize('page', ['compare', 'preview'])
def test_pages_of_a_change_list_appearances_by_sort_name(
        client, unsorted_change, page):
    """
    The compare page and the preview of a change list the characters and
    the teams of a sequence by their sort name, as beta does, and not in
    the order in which the editor added them.
    """
    if page == 'compare':
        url = reverse('compare', kwargs={'id': unsorted_change.id})
    else:
        url = reverse('preview_revision', kwargs={
          'model_name': 'issue',
          'id': unsorted_change.issuerevisions.get().id})
    response = client.get(url)
    assert response.status_code == 200
    assert _linked_names(response.content.decode()) == BY_SORT_NAME


def _preview_html(client, change):
    """The preview of the issue of change."""
    response = client.get(reverse('preview_revision', kwargs={
      'model_name': 'issue', 'id': change.issuerevisions.get().id}))
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('kept', ['characters', 'groups', 'none'])
def test_preview_shows_the_characters_block_of_what_a_change_keeps(
        client, unsorted_change, kept):
    """
    Without a text of characters, the preview shows the Characters block
    of a sequence that has only characters, and of one that has only
    groups, as the issue page does once it is approved; not when the
    change deletes all of them.
    """
    revision = unsorted_change.storyrevisions.get()
    revision.characters = ''
    revision.save()
    revision.story_character_revisions.update(deleted=kept != 'characters')
    revision.story_group_revisions.update(deleted=kept != 'groups')

    html = _preview_html(client, unsorted_change)

    assert _linked_names(html) == (
      BY_SORT_NAME[0] if kept == 'characters' else [],
      BY_SORT_NAME[1] if kept == 'groups' else [])
    assert html.count('Characters:') == (0 if kept == 'none' else 1)


@pytest.mark.django_db
def test_preview_reads_the_appearances_of_a_sequence_once(client,
                                                          unsorted_change):
    """
    The preview of a sequence without characters reads the appearances of
    characters and those of groups once each: the check of the content,
    the check of the Characters block and the block use the same rows.
    """
    revision = unsorted_change.storyrevisions.get()
    # the check of the content comes to the synopsis after the characters
    revision.characters = revision.job_number = revision.genre = ''
    revision.synopsis = 'Synopsis of the sequence'
    revision.save()
    revision.story_character_revisions.update(deleted=True)
    revision.story_group_revisions.update(deleted=True)

    with CaptureQueriesContext(connection) as queries:
        html = _preview_html(client, unsorted_change)

    assert 'Synopsis of the sequence' in html
    assert 'Characters:' not in html
    for table in ('oi_story_character_revision', 'oi_story_group_revision'):
        assert sum(f'FROM `{table}`' in query['sql']
                   for query in queries) == 1


@pytest.mark.django_db
def test_preview_shows_the_characters_text_without_linked_ones(
        client, unsorted_change):
    """
    The preview of a sequence that has a characters text, but no linked
    character or group, shows the label and the text.
    """
    revision = unsorted_change.storyrevisions.get()
    revision.characters = 'Character of the text'
    revision.save()
    revision.story_character_revisions.update(deleted=True)
    revision.story_group_revisions.update(deleted=True)

    html = _preview_html(client, unsorted_change)

    assert 'Characters:' in html
    assert 'Character of the text' in html


@pytest.mark.django_db
def test_preview_lists_the_characters_by_the_order_of_the_change(
        client, cast, unsorted_change):
    """
    The preview lists the characters by sort name, then in the order by
    appearance that the change gives, here the reverse one.
    """
    revision = unsorted_change.storyrevisions.get()
    order = CharacterOrderRevision.objects.create(
      changeset=unsorted_change, story_revision=revision,
      type=cast.by_appearance)
    shown = revision.story_character_revisions.order_by('id')
    for code, appearance in enumerate(shown):
        CharacterThroughOrderRevision.objects.create(
          order=order, story_character=appearance, order_code=code)

    html = _preview_html(client, unsorted_change)

    assert _linked_names(html)[0] == [
      'Zelda Abbot', 'Alice Young', 'Alice Young', 'Zelda Abbot']


@pytest.mark.django_db
def test_remove_page_lists_appearances_by_sort_name(client, cast,
                                                    unsorted_change):
    """
    The page that asks before a sequence is taken out of a change shows
    the sequence with the template of the issue page: it lists the
    characters and the teams of the sequence revision by their sort name.
    """
    unsorted_change.indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    revision = unsorted_change.storyrevisions.get()
    response = client.get(reverse('remove_story_revision',
                                  args=[revision.id]))
    assert response.status_code == 200
    assert _linked_names(response.content.decode()) == BY_SORT_NAME


@pytest.mark.django_db
def test_approved_sequence_lists_its_appearances_as_the_preview(
        client, cast, unsorted_change):
    """
    The issue page lists the characters and the teams of an approved
    sequence in the order that the preview of the change showed, two
    characters with the same sort name too. The approval updates the
    totals of the site, which the test makes anew: the test database has
    them only after a test of apps/oi.
    """
    CountStats.objects.all().delete()
    CountStats.objects.init_stats()
    Story.objects.all().delete()
    revision = unsorted_change.storyrevisions.get()
    for name in (_twin(cast, 'Twin Beta'), _twin(cast, 'Twin Alpha')):
        StoryCharacterRevision(character=name).save_added_revision(
          changeset=unsorted_change, story_revision=revision)
    issue = cast.issues[0]
    preview = client.get(reverse('preview_revision', kwargs={
      'model_name': 'issue',
      'id': unsorted_change.issuerevisions.get().id}))
    RevisionLock.objects.create(changeset=unsorted_change,
                                locked_object=issue)
    approver = User.objects.create_user('approver')
    Indexer.objects.create(user=approver, country=issue.series.country,
                           seen_privacy_policy=True)
    unsorted_change.approver = approver
    unsorted_change.state = states.REVIEWING
    unsorted_change.save()
    unsorted_change.approve()

    page = client.get(issue.get_absolute_url())

    shown = (['Zelda Abbot', 'Twin Beta', 'Twin Alpha', 'Alice Young'],
             BY_SORT_NAME[1])
    assert _linked_names(preview.content.decode()) == shown
    assert _linked_names(page.content.decode()) == shown


def _discarded_revision(cast, variant, issue=0, edit=None):
    """
    The revision of _edited_revision after its indexer discarded the
    change; edit changes a value of it before that.
    """
    revision = _edited_revision(cast, variant, issue)
    if edit:
        edit(revision)
    revision.changeset.discard(revision.changeset.indexer, 'Not wanted.')
    return StoryRevision.objects.get(id=revision.id)


@pytest.mark.django_db
def test_comparing_a_discarded_revision_reads_as_often_for_more_items(cast):
    """
    The compare page of a discarded change makes as many statements for a
    sequence with a further team, its member and a further hero with his
    civilian identity as for one without them: the approved revision of
    each appearance, and the names, roles, universes and groups of both,
    are read for all appearances together.
    """
    counts = []
    for issue, variant in enumerate(('plain', 'more')):
        revision = _discarded_revision(cast, variant, issue)
        assert revision.discarded
        with CaptureQueriesContext(connection) as queries:
            revision.compare_changes()
        assert not revision.changed['characters']
        counts.append(len(queries.captured_queries))
    assert counts[0] == counts[1]


def _edit_role(cast):
    """The edit that takes the role of the further member away."""
    def edit(revision):
        revision.story_character_revisions.filter(
          character=cast.third).update(role=None)
    return edit


def _edit_group(cast):
    """The edit that moves the further member to the first team."""
    def edit(revision):
        revision.story_character_revisions.get(
          character=cast.third).group_name.set([cast.team])
    return edit


def _edit_team_universe(cast):
    """The edit that moves the further team to the second universe."""
    def edit(revision):
        revision.story_group_revisions.filter(
          group_name=cast.further).update(universe=cast.other_universe)
    return edit


@pytest.mark.django_db
@pytest.mark.parametrize('edit', [_edit_role, _edit_group,
                                  _edit_team_universe])
def test_a_discarded_edit_marks_the_characters_as_changed(cast, edit):
    """
    The compare page of a discarded change marks the characters of a
    sequence revision as changed for one edited value of one appearance
    of a character or of a team, as that of an open change does.
    """
    revision = _discarded_revision(cast, 'more', edit=edit(cast))
    revision.compare_changes()
    assert revision.changed['characters']
    assert revision.is_changed


@pytest.mark.django_db
def test_a_discarded_revision_is_compared_with_the_data_of_its_time(cast):
    """
    A discarded change is compared with the approved revision of each
    appearance that was the last one when the change was made. An older
    approved revision with another role, and a revision with another
    universe that was approved after the change was made, do not mark the
    characters as changed.
    """
    revision = _edited_revision(cast, 'more')
    made = revision.story_character_revisions.get(character=cast.another)
    approved = made.previous_revision
    for created, values in (
      (approved.created - timedelta(days=1), {'role': None}),
      (made.created + timedelta(days=1),
       {'universe': cast.other_universe})):
        other = StoryCharacterRevision.objects.create(
          changeset=approved.changeset,
          story_revision=approved.story_revision,
          story_character=approved.story_character,
          character=approved.character, committed=True,
          **{'role': approved.role, 'universe': approved.universe,
             **values})
        StoryCharacterRevision.objects.filter(id=other.id).update(
          created=created)
    revision.changeset.discard(revision.changeset.indexer, 'Not wanted.')
    revision = StoryRevision.objects.get(id=revision.id)

    revision.compare_changes()

    assert not revision.changed['characters']


@pytest.mark.django_db
def test_a_discarded_edit_is_compared_with_the_last_of_one_time(cast):
    """
    Approved revisions of an appearance made at the same time as the
    discarded one count as approved before it, and the last of them by
    its id is the one it is compared with: only that one has the role of
    the discarded revision, so the characters are not marked as changed.
    """
    revision = _edited_revision(cast, 'more')
    made = revision.story_character_revisions.get(character=cast.another)
    approved = made.previous_revision
    StoryCharacterRevision.objects.filter(id=approved.id).update(role=None)
    for role in (None, made.role):
        other = StoryCharacterRevision.objects.create(
          changeset=approved.changeset,
          story_revision=approved.story_revision,
          story_character=approved.story_character,
          character=approved.character, committed=True, role=role,
          universe=approved.universe)
        StoryCharacterRevision.objects.filter(id=other.id).update(
          created=made.created)
    revision.changeset.discard(revision.changeset.indexer, 'Not wanted.')
    revision = StoryRevision.objects.get(id=revision.id)

    revision.compare_changes()

    assert not revision.changed['characters']


@pytest.mark.django_db
def test_a_discarded_edit_needs_no_approved_revision_after_a_change(cast):
    """
    The comparison of a discarded change stops at the first appearance
    that changed. A later one that has no approved revision, as data
    older than the revisions, does not stop the page with an error.
    """
    revision = _edited_revision(cast, 'more')
    edited = revision.story_character_revisions.get(character=cast.another)
    edited.role = None
    edited.save()
    later = revision.story_character_revisions.get(character=cast.third)
    StoryCharacterRevision.objects.filter(
      id=later.previous_revision_id).update(committed=None)
    revision.changeset.discard(revision.changeset.indexer, 'Not wanted.')
    revision = StoryRevision.objects.get(id=revision.id)

    revision.compare_changes()

    assert revision.changed['characters']


def _discarded_additions(cast):
    """
    The revision of an approved sequence in a discarded change, whose
    only appearance the change adds.
    """
    revision = _edited_revision(cast, 'plain')
    revision.story_character_revisions.all().delete()
    StoryCharacterRevision(character=cast.third).save_added_revision(
      changeset=revision.changeset, story_revision=revision)
    revision.changeset.discard(revision.changeset.indexer, 'Not wanted.')
    return StoryRevision.objects.get(id=revision.id)


@pytest.mark.django_db
@pytest.mark.parametrize('change', [
  lambda cast: _edited_revision(cast, 'more'), _discarded_additions],
  ids=['open edit', 'discarded additions'])
def test_no_approved_revision_is_looked_for_when_none_is_needed(cast,
                                                                change):
    """
    The appearances of an open change store their approved revision, and
    those that a discarded change adds have none: the comparison reads
    the revisions of the appearances once and looks for no other.
    """
    revision = change(cast)
    with CaptureQueriesContext(connection) as queries:
        revision.compare_changes()
    reads = [query['sql'] for query in queries.captured_queries
             if 'FROM `oi_story_character_revision`' in query['sql']]
    assert len(reads) == 1, reads


@pytest.mark.django_db
def test_other_relations_of_characters_show_no_civilian_identity(client,
                                                                 cast):
    """
    A relation of another type between two characters of a sequence does
    not make one the civilian identity of the other: each display shows
    the characters as without the relation.
    """
    other_type = CharacterRelationType.objects.get_or_create(
      id=3, defaults={'type': 'related to', 'reverse_type': 'related to'})[0]
    CharacterRelation.objects.create(
      from_character=cast.first.character,
      to_character=cast.second.character, relation_type=other_type,
      notes='')
    story = Story.objects.create(issue=cast.issues[0], type=cast.comic,
                                 sequence_number=1)
    for name in (cast.first, cast.second):
        _appear(story, name, None)

    shown = _shown(client, story)

    assert shown['text'] == 'First Member; Second Member'
    assert shown['by name'] == [[], [['First Member', [], None],
                                     ['Second Member', [], None]]]
    assert shown['issue page'] == ['Characters: First Member Second Member']


@pytest.mark.django_db
@pytest.mark.parametrize('display', ['linked', 'issue page'])
def test_only_relations_of_the_characters_shown_are_read(client, cast,
                                                         display):
    """
    The read of the relations between characters names the characters of
    the sequence, so that it does not read those of all characters.
    """
    story = _sequence(cast, 'plain')
    with CaptureQueriesContext(connection) as queries:
        DISPLAYS[display](client, story)
    reads = [query['sql'] for query in queries.captured_queries
             if 'FROM `gcd_character_relation`' in query['sql']]
    assert len(reads) == 1, reads
    named = re.search(r'`from_character_id` IN \(([\d, ]+)\)', reads[0])
    assert {int(number) for number in named.group(1).split(',')} == {
      name.character_id for name in (cast.hero, cast.person, cast.first,
                                     cast.second, cast.other)}


@pytest.mark.django_db
def test_identities_of_a_query_read_as_often_for_more_items(cast):
    """
    The forms of a change give the identities a query of the appearances,
    not a list: the characters come with it, in as many statements for a
    sequence with more characters.
    """
    counts = []
    for issue, variant in enumerate(('plain', 'more')):
        story = _sequence(cast, variant, issue)
        with CaptureQueriesContext(connection) as queries:
            _build_character_identity_cache(story.appearing_characters.all())
        counts.append(len(queries.captured_queries))
    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_no_universe_note_for_an_issue_without_a_date(cast):
    """
    The compare cell of a sequence whose issue has no key date shows its
    universes without a note that they were used before their year.
    """
    story = _sequence(cast, 'plain')
    Issue.objects.filter(id=story.issue_id).update(key_date='')
    shown = show_characters(Story.objects.get(id=story.id),
                            css_style=False, compare=True)
    assert 'Some Multiverse : Some Universe' in shown
    assert 'Note: Universe' not in shown


class _Appearance:
    """
    An appearance as _build_character_identity_cache reads it: its id, its
    universe id and its character name, whose character_id is the id of
    the character. Each read of the character name adds one to reads.
    """

    def __init__(self, appearance_id, character_id, universe_id, reads):
        self.id = appearance_id
        self.universe_id = universe_id
        self._name = SimpleNamespace(character_id=character_id)
        self._reads = reads

    @property
    def character(self):
        """The character name of the appearance; the read is counted."""
        self._reads['character'] += 1
        return self._name


def test_identities_read_each_appearance_a_bounded_number_of_times():
    """
    For 300 appearances in one universe, a hero with his civilian identity
    among them, the identities of the sequence read the character of each
    appearance fewer than 5 times, not once more for each appearance of
    the universe.
    """
    reads = Counter()
    appearances = [_Appearance(number, number, 1, reads)
                   for number in range(1, 301)]
    # the character 2 is the civilian identity of the character 1
    hero, person = appearances[0], appearances[1]
    civilian, has_alias = _build_character_identity_cache(
        appearances, [(1, 2)])
    assert civilian[hero.id] == [person]
    assert has_alias[person.id]
    assert reads['character'] < 5 * len(appearances)


def _identities(*appearances, relations):
    """
    The identities of a sequence for appearances given as (appearance id,
    character id, universe id) and the alias relations given as (from,
    to) character ids, by appearance id: the ids of the civilian
    identities shown with it, and whether it is left out because its
    alias appears in its universe.
    """
    reads = Counter()
    listed = [_Appearance(*appearance, reads) for appearance in appearances]
    civilian, has_alias = _build_character_identity_cache(listed, relations)
    return {appearance.id: ([item.id for item in civilian[appearance.id]],
                            has_alias[appearance.id])
            for appearance in listed}


def test_civilian_identity_in_the_same_universe_is_shown():
    """
    A hero and his civilian identity in one universe: the civilian
    identity is shown with the hero and not on its own.
    """
    assert _identities((1, 10, 5), (2, 20, 5), (3, 30, 5),
                       relations=[(10, 20)]) == {
        1: ([2], False), 2: ([], True), 3: ([], False)}


def test_alias_in_another_universe_does_not_hide_the_character():
    """
    A hero in one universe and his civilian identity in another: each is
    shown on its own, the hero without a civilian identity.
    """
    assert _identities((1, 10, 5), (2, 20, 6),
                       relations=[(10, 20)]) == {
        1: ([], False), 2: ([], False)}


def test_civilian_identities_keep_the_order_of_the_appearances():
    """
    A hero with two civilian identities: they are shown in the order of
    the appearances, which here is neither the order of the appearance
    ids nor that of the character ids.
    """
    assert _identities((1, 10, 5), (9, 30, 5), (4, 20, 5),
                       relations=[(10, 20), (10, 30)]) == {
        1: ([9, 4], False), 9: ([], True), 4: ([], True)}


def test_civilian_identity_that_appears_twice_is_shown_twice():
    """
    A civilian identity with two appearances in the universe of the hero:
    both appearances are shown with the hero, in the order of the list,
    as on beta, which keeps every appearance of the universe.
    """
    assert _identities((1, 10, 5), (7, 20, 5), (3, 20, 5),
                       relations=[(10, 20)]) == {
        1: ([7, 3], False), 7: ([], True), 3: ([], True)}


@pytest.mark.django_db
def test_a_member_who_appears_alone_too_is_listed_with_both(cast):
    """
    A character who appears in a team and once more without it: the
    linked list and the text name both appearances after the team, as
    beta does, and the lists of the issue page only the one without it.
    """
    story = Story.objects.create(issue=cast.issues[0], type=cast.comic,
                                 sequence_number=1)
    StoryGroup.objects.create(story=story, group_name=cast.team, notes='')
    _appear(story, cast.first, None, groups=[cast.team], notes='in it')
    _appear(story, cast.first, None, notes='alone')

    assert story.show_characters_as_text() == (
      'Some Team [First Member (in it)]; '
      'First Member (in it); First Member (alone)')
    assert _listed(story.process_appearing_characters()) == [
      [['Some Team', None, [['First Member', [], None]]]],
      [['First Member', [], None]]]


@pytest.mark.django_db
def test_a_hero_with_two_civilian_identities_shows_both(client, cast):
    """
    The issue page, which reads the relations of all its characters at
    once, shows both civilian identities of a hero, as the text does.
    """
    cast._identity(cast.hero, cast.civilian)
    story = Story.objects.create(issue=cast.issues[0], type=cast.comic,
                                 sequence_number=1)
    for name in (cast.hero, cast.person, cast.civilian):
        _appear(story, name, None)

    shown = _shown(client, story)

    assert shown['text'] == 'Some Hero [Another Person; Some Person]'
    assert shown['issue page'] == [
      'Characters: Some Hero [ Another Person ; Some Person ]']


@pytest.mark.django_db
@pytest.mark.parametrize('shown', ['sequence', 'revision'])
def test_teams_of_another_multiverse_read_as_often_for_more_teams(cast,
                                                                  shown):
    """
    Teams of a universe of another multiverse are shown with its name:
    a sequence, and the preview of a change, make as many statements for
    three such teams as for one, since the multiverse comes with them.
    """
    far = Universe.objects.create(name='Far Universe')
    far.verse = Multiverse.objects.create(name='Far Multiverse',
                                          mainstream=far)
    far.save()
    counts = []
    for issue, teams in enumerate((
      [cast.team], [cast.team, cast.empty, cast.further])):
        story = Story.objects.create(issue=cast.issues[issue],
                                     type=cast.comic, sequence_number=1)
        story.universe.set([cast.universe])
        for team in teams:
            StoryGroup.objects.create(story=story, group_name=team,
                                      universe=far, notes='')
        if shown == 'revision':
            changeset = Changeset.objects.create(
              state=states.OPEN, change_type=CTYPES['issue'],
              indexer=User.objects.get_or_create(username='tester')[0])
            revision = StoryRevision.clone(story, changeset, fork=True)
            for group in story.active_groups:
                StoryGroupRevision.clone(group, changeset, fork=True,
                                         story_revision=revision)
            story = PreviewStory.init(revision)
        else:
            story = Story.objects.get(id=story.id)
        with CaptureQueriesContext(connection) as queries:
            groups = _listed(story.process_appearing_characters())[0]
        assert [group[1] for group in groups] == [
          'Far Multiverse : Far Universe'] * len(teams)
        counts.append(len(queries.captured_queries))
    assert counts[0] == counts[1]
