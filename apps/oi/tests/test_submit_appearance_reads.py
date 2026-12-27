"""
The comparison that counts the points of a change reads the character
appearances and the group rows of its sequences together, not row by row:
it sends the same statements for a sequence with many rows as for one
with few. The points, the marks of the changed fields and the result of
the submit stay the same.
"""

import re
from collections import Counter
from types import SimpleNamespace

import pytest

from django.contrib.auth.models import Group as SiteGroup, User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail,
                             CharacterOrderType, CharacterRole, Group,
                             GroupMembership, GroupNameDetail, StoryType,
                             Universe)
from apps.gcd.models.character import GroupMembershipType
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (Changeset, CharacterOrderRevision,
                            CharacterThroughOrderRevision, CTYPES,
                            IssueRevision, StoryCharacterRevision,
                            StoryGroupRevision, StoryRevision)
from apps.oi.views import _do_reserve

# the rows of the small sequence; the large one has twice as many
FEW = 3
MANY = 2 * FEW

# the texts of the edit form and of the submit
NO_GROUP = 'Cannot select a group universe without a group.'
EMPTY_CHANGE = ('A submission needs to consists of at least one change to '
                'the data or have a comment.')
ORDER_ONLY = 'Auto-approved since there are only character order changes.'


@pytest.fixture
def cast(any_indexer, any_country, any_language):
    """
    The indexer who edits, an approver, and what the rows of a sequence
    name: a role, two universes, the kind of a group membership and the
    kind of a character order.
    """
    # the promotion of an indexer on approval needs the groups of the site
    for name in ('member', 'indexer', 'editor'):
        SiteGroup.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    approver = User.objects.create_user(
      'someeditor', email='editor@example.org', is_superuser=True)
    # a full member already, so that no approval promotes him
    Indexer.objects.create(user=approver, country=any_country, imps=5000)
    role, _ = CharacterRole.objects.get_or_create(
      name='Test Role', defaults={'sort_code': 900})
    universe, group_universe = (
      Universe.objects.create(
        multiverse='Test Multiverse', name=name, designation=designation,
        description='', notes='')
      for name, designation in (('Test Universe', 'Earth-T'),
                                ('Other Universe', 'Earth-O')))
    member, _ = GroupMembershipType.objects.get_or_create(
      type='member', defaults={'reverse_type': 'members'})
    return SimpleNamespace(
      indexer=any_indexer, approver=approver, country=any_country,
      language=any_language,
      role=role, universe=universe, group_universe=group_universe,
      member=member,
      order_type=CharacterOrderType.objects.create(name='Test order'))


def _hero(name, cast):
    """
    The official names of a new character and of a new group of which the
    character is a member. The character, the group and the membership
    have ids that differ, as on the site, so that none of them can stand
    for another one.
    """
    hero = Character.objects.create(
      name=name, sort_name=name, disambiguation='',
      year_first_published=1980, language=cast.language, description='',
      notes='')
    team = Group.objects.create(
      id=hero.id + 1000, name=name + ' Team',
      sort_name=name + ' Team', disambiguation='',
      year_first_published=1980, language=cast.language, description='',
      notes='')
    GroupMembership.objects.create(
      id=hero.id + 2000, character=hero, group=team,
      membership_type=cast.member, notes='')
    return (CharacterNameDetail.objects.create(
              name=name, sort_name=name, character=hero,
              is_official_name=True),
            GroupNameDetail.objects.create(
              name=team.name, sort_name=team.name, group=team,
              is_official_name=True))


def _add_rows(story, cast, names):
    """
    Give the sequence revision, for each name, an appearance of a new
    character and the group of the character as a group row. The rows
    come in three kinds by turns: every field filled in; a universe and a
    group only; a universe only. Return the appearances.
    """
    appearances = []
    for number, name in enumerate(names):
        hero, team = _hero(name, cast)
        kind = number % 3
        filled = {'role': cast.role, 'is_origin': True,
                  'group_universe': cast.group_universe,
                  'notes': 'Note on ' + name} if kind == 0 else {}
        appearance = StoryCharacterRevision.objects.create(
          changeset=story.changeset, story_revision=story, character=hero,
          universe=cast.universe, **filled)
        if kind < 2:
            appearance.group_name.add(team)
        appearances.append(appearance)
        StoryGroupRevision.objects.create(
          changeset=story.changeset, story_revision=story, group_name=team,
          universe=None if kind == 1 else cast.universe,
          notes='Note on ' + team.name if kind == 0 else '')
    return appearances


def _another_issue(cast, issue):
    """A second issue of the series of issue, as approved on the site."""
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=cast.indexer,
      change_type=CTYPES['issue_add'])
    revision = IssueRevision.objects.create(
      changeset=changeset, series=issue.series, after=issue, number='43',
      indicia_publisher=issue.indicia_publisher, no_title=True,
      no_volume=True, no_isbn=True, no_barcode=True, no_rating=True,
      indicia_frequency='monthly', page_count=8)
    revision.brand_emblem.set(issue.brand_emblem.all())
    revision.indicia_printer.set(issue.indicia_printer.all())
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return revision.issue


def _approve(changeset, cast):
    """Submit the change, give it to the approver and approve it."""
    Changeset.objects.get(id=changeset.id).submit(notes='')
    Changeset.objects.get(id=changeset.id).assign(approver=cast.approver,
                                                  notes='')
    Changeset.objects.get(id=changeset.id).approve(notes='')


def _sequence(issue, cast, count, label, added=True, order=True):
    """
    The revision of the one sequence of the issue in an open change. The
    sequence has count approved appearances and group rows, which the
    change holds as revisions with a previous revision. If added, the
    change adds count more of each. If order, a character order of the
    change holds the approved appearances that have a group.
    """
    changeset = _do_reserve(cast.indexer, issue, 'issue')
    story = StoryRevision.objects.create(
      changeset=changeset, issue=issue, sequence_number=0,
      type=StoryType.objects.get(name='comic story'), title='Story',
      page_count=8, script='Writer', pencils='Penciller', inks='Inker',
      no_colors=True, letters='Letterer', no_editing=True)
    _add_rows(story, cast,
              ['%s Old %d' % (label, number) for number in range(count)])
    _approve(changeset, cast)
    changeset = _do_reserve(cast.indexer, issue, 'issue')
    story = changeset.storyrevisions.get()
    if order:
        character_order = CharacterOrderRevision.objects.create(
          changeset=changeset, story_revision=story, type=cast.order_type)
        in_order = story.story_character_revisions.filter(
          group_name__isnull=False).order_by('id')
        for code, appearance in enumerate(in_order):
            CharacterThroughOrderRevision.objects.create(
              order=character_order, story_character=appearance,
              order_code=code)
    if added:
        _add_rows(story, cast, ['%s New %d' % (label, number)
                                for number in range(count)])
    return story


def _two_sequences(cast, issue):
    """A sequence with FEW rows of each kind and one with MANY."""
    return (_sequence(issue, cast, FEW, 'Few'),
            _sequence(_another_issue(cast, issue), cast, MANY, 'Many'))


def _tables(queries):
    """How many of the statements read each table."""
    tables = (re.search(r'\bFROM `(\w+)`', query['sql'])
              for query in queries.captured_queries)
    return dict(Counter(found.group(1) if found else 'other'
                        for found in tables))


def _compare_rows(changeset):
    """
    Walk the revisions of the change as the count of the points does and
    compare each appearance and each group row with its previous
    revision. Return the rows compared and the tables read.
    """
    rows = 0
    with CaptureQueriesContext(connection) as queries:
        for revision in changeset.revisions_for_comparison():
            if isinstance(revision, (StoryCharacterRevision,
                                     StoryGroupRevision)):
                revision.compare_changes()
                rows += 1
    return rows, _tables(queries)


@pytest.mark.django_db
def test_comparing_the_rows_reads_the_same_for_few_and_many(
      cast, any_added_issue):
    """
    Comparing the appearances and the group rows of a change, approved
    and added ones, reads each table as often for a sequence with MANY
    rows of each kind as for one with FEW.
    """
    few, many = _two_sequences(cast, any_added_issue)

    few_rows, few_reads = _compare_rows(few.changeset)
    many_rows, many_reads = _compare_rows(many.changeset)

    # approved and added appearances, approved and added group rows
    assert (few_rows, many_rows) == (4 * FEW, 4 * MANY)
    assert few_reads == many_reads


def _appearance(story, name):
    """The appearance of the character with the name in the sequence."""
    return story.story_character_revisions.get(character__name=name)


def _group_row(story, name):
    """The group row of the group of the character with the name."""
    return story.story_group_revisions.get(group_name__name=name + ' Team')


def _edit(story, cast, edit):
    """Change the saved rows of the sequence revision as edit says."""
    if edit == 'appearance notes':
        StoryCharacterRevision.objects.filter(
          id=_appearance(story, 'T Old 0').id).update(notes='Changed note')
    elif edit == 'appearance group':
        _appearance(story, 'T Old 1').group_name.clear()
    elif edit == 'group row notes':
        StoryGroupRevision.objects.filter(
          id=_group_row(story, 'T Old 0').id).update(notes='Changed note')
    elif edit == 'rows added':
        _add_rows(story, cast, ['T New %d' % number
                                for number in range(FEW)])
    elif edit == 'appearance removed':
        StoryCharacterRevision.objects.filter(
          id=_appearance(story, 'T Old 2').id).update(deleted=True)
    elif edit == 'group row removed':
        StoryGroupRevision.objects.filter(
          id=_group_row(story, 'T Old 2').id).update(deleted=True)
    else:
        raise ValueError(edit)


@pytest.mark.django_db
@pytest.mark.parametrize('edits, points', [
    ((), 0),
    (('appearance notes',), 1),
    (('appearance group',), 1),
    (('group row notes',), 1),
    (('rows added',), 1),
    (('appearance notes', 'appearance group', 'group row notes',
      'rows added'), 1),
    (('appearance removed',), 2),
    (('group row removed',), 2),
    (('appearance notes', 'appearance removed', 'group row removed'), 3),
])
def test_points_of_changed_rows(cast, any_added_issue, edits, points):
    """
    The characters and groups of a sequence are one logical field, and
    the wiki page IMPs gives "1 point for any logical field changed",
    however many of the rows change. Each removed row gives one point
    more, for its deletion.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    for edit in edits:
        _edit(story, cast, edit)

    changeset = Changeset.objects.get(id=story.changeset_id)
    changeset.calculate_imps()

    assert changeset.imps == points


@pytest.mark.django_db
def test_comparison_marks_the_changed_fields_of_each_row(
      cast, any_added_issue):
    """
    The comparison of the rows of a change marks, for each appearance and
    each group row, the fields that differ from the approved row; an
    added row has every filled field marked.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    StoryCharacterRevision.objects.filter(
      id=_appearance(story, 'T Old 0').id).update(role=None, is_death=True)
    _appearance(story, 'T Old 1').group_name.clear()
    StoryGroupRevision.objects.filter(
      id=_group_row(story, 'T Old 0').id).update(
        universe=cast.group_universe)
    _add_rows(story, cast, ['T New 0'])

    marks = {}
    changeset = Changeset.objects.get(id=story.changeset_id)
    for revision in changeset.revisions_for_comparison():
        if isinstance(revision, StoryCharacterRevision):
            name = revision.character.name
        elif isinstance(revision, StoryGroupRevision):
            name = revision.group_name.name
        else:
            continue
        revision.compare_changes()
        marks[name] = sorted(field for field, changed
                             in revision.changed.items() if changed)

    assert marks == {
      'T Old 0': ['is_death', 'role'],
      'T Old 1': ['group_name'],
      'T Old 2': [],
      'T New 0': ['character', 'group_name', 'group_universe', 'is_origin',
                  'notes', 'role', 'universe'],
      'T Old 0 Team': ['universe'],
      'T Old 1 Team': [],
      'T Old 2 Team': [],
      'T New 0 Team': ['group_name', 'notes', 'universe']}


@pytest.mark.django_db
@pytest.mark.parametrize('rows, comment, state, points, text', [
    ('added', '', states.PENDING, 1, ''),
    ('untouched', '', states.OPEN, None, EMPTY_CHANGE),
    ('untouched', 'Please review', states.PENDING, 0, 'Please review'),
    ('wrong', '', states.OPEN, None, NO_GROUP),
    ('order only', '', states.APPROVED, 0, ORDER_ONLY),
])
def test_submit_of_a_change_to_the_rows(client, cast, any_added_issue, rows,
                                        comment, state, points, text):
    """
    The submit of a change with added rows sends it to the queue with one
    point. An untouched change needs a comment. A change with a wrong
    row stays open and the page gives the message of the row. A change
    that only has a character order is approved at once.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T',
                      added=rows in ('added', 'wrong'),
                      order=rows == 'order only')
    if rows == 'wrong':
        _appearance(story, 'T New 0').group_name.clear()
    # the user who approves a change that only has a character order
    Indexer.objects.create(user=User.objects.create_user('anon'),
                           country=cast.country)
    client.force_login(cast.indexer)

    response = client.post(
      reverse('submit', kwargs={'id': story.changeset_id}),
      {'comments': comment})

    changeset = Changeset.objects.get(id=story.changeset_id)
    assert changeset.state == state
    if state == states.OPEN:
        assert response.status_code == 200
        assert text in response.content.decode()
        assert changeset.comments.count() == 1
    else:
        assert (response.status_code, response.url) == (302,
                                                        reverse('editing'))
        assert changeset.imps == points
        assert changeset.comments.latest('id').text == text
