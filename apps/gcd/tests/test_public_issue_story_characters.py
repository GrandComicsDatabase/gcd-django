"""
The characters and groups of the sequences on a published issue page: the
page reads their appearances, names, universes, roles and civilian
identities once for all its sequences, and shows them as when each sequence
read them on its own.

Each sequence has a text of characters too, which the page shows after the
linked ones. The check whether a sequence has characters at all is tested in
test_public_issue_sequence_details.py.
"""

import re
from itertools import count
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail,
                             CharacterRelation, CharacterRelationType,
                             CharacterRole, Group, GroupNameDetail, Issue,
                             Multiverse, Publisher, Series, Story,
                             StoryCharacter, StoryGroup, StoryType,
                             Universe)
from apps.gcd.models.story import (CharacterThroughOrder, STORY_TYPES,
                                   show_characters)
from apps.gcd.views import details
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision, StoryRevision
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db

# The tables the characters panel of a sequence reads.
CHARACTER_TABLES = {
    model._meta.db_table for model in (
        StoryCharacter, StoryGroup, CharacterRelation, CharacterNameDetail,
        Character, GroupNameDetail, Group, CharacterRole, Universe,
        Multiverse, StoryCharacter.group_name.through,
        CharacterThroughOrder)
}
TABLE = re.compile(r'\b(?:FROM|JOIN) `(\w+)`')
TOKEN = re.compile(
    rb'(name="csrfmiddlewaretoken"\s+value="|"X-CSRFToken"\s*:\s*")[^"]+')


class World:
    """
    One series of 1950 and the universes of its characters: the reference
    universe, the mainstream of the first multiverse; a second universe of
    the same multiverse for the characters; the universe of the groups, in
    a second multiverse; and a universe of a third multiverse, used by
    deleted appearances only.
    """

    def __init__(self):
        country = Country.objects.get_or_create(
            code='xw', defaults={'name': 'Character page test country'})[0]
        self.language = Language.objects.get_or_create(
            code='xw-qa',
            defaults={'name': 'Character page test language'})[0]
        publisher = Publisher.objects.create(
            name='Character page test publisher', country=country,
            year_began=1950)
        self.series = Series.objects.create(
            name='Character page test series',
            sort_name='Character page test series', publisher=publisher,
            country=country, language=self.language, year_began=1950,
            is_comics_publication=True)
        self.numbers = count(1)
        self.comic = StoryType.objects.get_or_create(
            pk=STORY_TYPES['comic story'],
            defaults={'name': 'comic story', 'sort_code': 1019})[0]
        self.alias = CharacterRelationType.objects.get_or_create(
            id=2, defaults={'type': 'alias of',
                            'reverse_type': 'secret identity of'})[0]
        self.role = CharacterRole.objects.get_or_create(
            name='Test Role', defaults={'sort_code': 99})[0]
        self.reference = self._universe('Reference World', 'First Verse')
        self.other = Universe.objects.create(
            name='Other World', designation='Earth-B',
            verse=self.reference.verse)
        self.group_universe = self._universe('Group World', 'Second Verse')
        self.far = self._universe('Far World', 'Third Verse')

    def _universe(self, name, verse):
        """A new universe, the mainstream of a new multiverse verse."""
        universe = Universe.objects.create(name=name)
        universe.verse = Multiverse.objects.create(name=verse,
                                                   mainstream=universe)
        universe.save()
        return universe

    def issue(self):
        """A new issue of the series."""
        number = next(self.numbers)
        return Issue.objects.create(series=self.series, number=str(number),
                                    sort_code=number,
                                    key_date='1950-01-00')

    def character(self, name):
        """The official name of a new character."""
        character = Character.objects.create(
            name=name, sort_name=name, disambiguation='',
            language=self.language, description='', notes='')
        return CharacterNameDetail.objects.create(
            name=name, sort_name=name, character=character,
            is_official_name=True)

    def appear(self, story, name, universe, groups=(), **values):
        """The appearance of the character name in story."""
        values.setdefault('notes', '')
        appearance = StoryCharacter.objects.create(
            story=story, character=self.character(name), universe=universe,
            **values)
        appearance.group_name.set(groups)
        return appearance

    def unit(self, story):
        """
        In story: a team in the group universe with a note, its member in
        the other universe with a role, a flashback and a note, and a
        hero in the other universe with his civilian identity.
        """
        number = next(self.numbers)
        name = 'Team %03d' % number
        group = Group.objects.create(
            name=name, sort_name=name, disambiguation='',
            language=self.language, description='', notes='')
        team = GroupNameDetail.objects.create(
            name=name, sort_name=name, group=group, is_official_name=True)
        StoryGroup.objects.create(story=story, group_name=team,
                                  universe=self.group_universe,
                                  notes='Team note %d' % number)
        self.appear(story, 'Member %03d' % number, self.other,
                    groups=[team], group_universe=self.group_universe,
                    role=self.role, is_flashback=True,
                    notes='Member note %d' % number)
        hero = self.appear(story, 'Hero %03d' % number, self.other)
        person = self.appear(story, 'Person %03d' % number, self.other)
        CharacterRelation.objects.create(
            from_character=hero.character.character,
            to_character=person.character.character,
            relation_type=self.alias, notes='')

    def sequence(self, issue, units=1, universe=True, deleted=False):
        """
        A sequence of issue with units units; with universe, it names the
        reference universe; with deleted, it has a deleted appearance in
        the universe of the third multiverse.
        """
        story = Story.objects.create(
            issue=issue, type=self.comic, page_count=1,
            sequence_number=next(self.numbers), characters='a crowd')
        if universe:
            story.universe.set([self.reference])
        for _ in range(units):
            self.unit(story)
        if deleted:
            self.appear(story, 'Gone %03d' % next(self.numbers), self.far,
                        deleted=True)
        return story


@pytest.fixture
def world():
    """The series and universes of the sequences."""
    return World()


def _published(client, issue):
    """The HTML of the published page of issue and its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]),
                              {'issue_detail': 2})
    assert response.status_code == 200
    return TOKEN.sub(rb'\1TOKEN', response.content), list(queries)


def _unbatched(client, issue):
    """The page of issue as each sequence read its characters alone."""
    with patch.object(details, '_load_public_story_characters',
                      return_value=None, create=True):
        return _published(client, issue)


def _character_reads(queries):
    """The statements of queries that read CHARACTER_TABLES."""
    return [query['sql'] for query in queries
            if set(TABLE.findall(query['sql'])) & CHARACTER_TABLES]


def _four_sequences(world):
    """
    An issue with a sequence in the reference universe, one without a
    universe whose characters lie in one multiverse, one without a
    universe with a deleted appearance in a second multiverse, and one
    more in the reference universe.
    """
    issue = world.issue()
    world.sequence(issue)
    world.sequence(issue, universe=False)
    world.sequence(issue, universe=False, deleted=True)
    world.sequence(issue)
    return issue


def test_character_reads_do_not_grow_with_the_sequences(client, world):
    """
    The page reads the characters tables as often for four sequences as
    for two.
    """
    two = world.issue()
    world.sequence(two)
    world.sequence(two, universe=False)
    four = _four_sequences(world)

    reads = [_character_reads(_published(client, issue)[1])
             for issue in (two, four)]

    assert len(reads[1]) == len(reads[0]), reads


def test_character_reads_do_not_grow_with_the_appearances(client, world):
    """
    The page reads the characters tables as often for a sequence with
    three teams, members, heroes and civilian identities as for a
    sequence with one of each.
    """
    one = world.issue()
    world.sequence(one, units=1)
    three = world.issue()
    world.sequence(three, units=3)

    reads = [_character_reads(_published(client, issue)[1])
             for issue in (one, three)]

    assert len(reads[1]) == len(reads[0]), reads


def test_sequence_reads_do_not_grow_with_the_appearances(world):
    """
    Outside the issue page (the text for the search index and the API,
    the compare page), a sequence reads the characters tables as often
    for three teams, members, heroes and civilian identities as for one:
    the names, universes, multiverses and roles come with the
    appearances.
    """
    stories = [world.sequence(world.issue(), units=units)
               for units in (1, 3)]
    reads = []
    for story in stories:
        story = Story.objects.get(id=story.id)
        with CaptureQueriesContext(connection) as queries:
            show_characters(story, compare=True)
            story.process_appearing_characters()
        reads.append(_character_reads(queries))

    assert len(reads[1]) == len(reads[0]), reads


def test_characters_are_shown_as_each_sequence_read_them(client, world):
    """
    The page shows the same HTML as when each sequence read its
    characters alone: groups and universes, roles, notes, civilian
    identities, the reference universe of a sequence without a universe,
    and no reference universe when its appearances, the deleted one too,
    lie in two multiverses.
    """
    issue = _four_sequences(world)
    one_sequence = world.issue()
    world.sequence(one_sequence, units=3)

    for page in (issue, one_sequence):
        html = _published(client, page)[0]
        assert html == _unbatched(client, page)[0]
    html = _published(client, issue)[0]
    assert b'Team note' in html
    assert b'Test Role' in html
    assert b'Member note' in html
    assert b'Person 0' in html
    assert b'Other World - Earth-B' in html
    assert b'Second Verse : Group World' in html


def test_issue_preview_does_not_load_the_page_characters(client, world):
    """An OI preview of an issue reads the characters per sequence."""
    issue = world.issue()
    sequence = world.sequence(issue)
    editor = get_user_model().objects.create_user('story-character-editor')
    Indexer.objects.create(user=editor, country=issue.series.country,
                           seen_privacy_policy=True)
    change = Changeset.objects.create(
        state=states.OPEN, indexer=editor, change_type=CTYPES['issue'])
    revision = IssueRevision.objects.create(
        changeset=change, issue=issue, series=issue.series,
        number=issue.number, key_date=issue.key_date)
    StoryRevision.objects.create(
        changeset=change, issue=issue, story=sequence, type=sequence.type,
        title=sequence.title, sequence_number=sequence.sequence_number,
        page_count=sequence.page_count, characters='a crowd')
    client.force_login(editor)
    url = reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': revision.pk,
    })

    with patch.object(details, '_load_public_story_characters',
                      create=True) as load:
        response = client.get(url)

    load.assert_not_called()
    assert response.status_code == 200


def _same_sort_name(world, name):
    """A new character whose official name sorts as 'Twin'."""
    character = Character.objects.create(
        name=name, sort_name='Twin', disambiguation='',
        language=world.language, description='', notes='')
    return CharacterNameDetail.objects.create(
        name=name, sort_name='Twin', character=character,
        is_official_name=True)


def test_sequence_appearances_are_ordered_up_to_their_id(world):
    """
    Outside the issue page, a sequence reads its appearances of
    characters and of groups in an order that ends with the id of the
    appearance, so that appearances with the same sort name come in one
    defined order, the order of the issue page.
    """
    story = Story.objects.get(id=world.sequence(world.issue()).id)
    tables = {}
    for model, appearances in (
            (StoryCharacter, lambda: list(story.active_characters)),
            (StoryGroup, lambda: list(story.active_groups))):
        with CaptureQueriesContext(connection) as queries:
            appearances()
        table = model._meta.db_table
        reads = [query['sql'] for query in queries
                 if TABLE.findall(query['sql'])[:1] == [table]]
        assert len(reads) == 1, reads
        tables[table] = reads[0].rsplit(' ORDER BY ', 1)[-1].strip()

    for table, order in tables.items():
        assert order.endswith('`%s`.`id` ASC' % table), order


def test_same_sort_names_are_shown_in_appearance_order(client, world):
    """
    Two appearances in one sequence whose characters have the same sort
    name are shown in the order of the appearances, as each sequence
    read them alone: the first appearance names the character created
    last, so neither the name nor its id gives this order.
    """
    issue = world.issue()
    story = Story.objects.create(
        issue=issue, type=world.comic, page_count=1,
        sequence_number=next(world.numbers), characters='a crowd')
    first_name = _same_sort_name(world, 'Twin Alpha')
    last_name = _same_sort_name(world, 'Twin Beta')
    for name in (last_name, first_name):
        StoryCharacter.objects.create(story=story, character=name,
                                      notes='')

    html = _published(client, issue)[0]

    assert html.index(b'Twin Beta') < html.index(b'Twin Alpha')
    assert html == _unbatched(client, issue)[0]
