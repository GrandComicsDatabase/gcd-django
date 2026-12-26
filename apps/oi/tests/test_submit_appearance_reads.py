"""
A change reads the character appearances and the group rows of its
sequences together, not row by row: the comparison that counts the
points, the check of a sequence with its edit form at the submit, and the
rows of the edit form send the same statements for a sequence with many
rows as for one with few. The points, the messages of the check and the
rows that the edit form saves stay the same.
"""

import re
from collections import Counter
from types import SimpleNamespace

import pytest

from django.contrib.auth.models import Group as SiteGroup, User
from django.core.exceptions import ValidationError
from django.db import connection
from django.http import QueryDict
from django.test import RequestFactory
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
from apps.oi.tests.test_add_story_groups import post_data
from apps.oi.views import (_add_form_data, _add_formset_data, _do_reserve,
                           validate_revision_for_transition)

# the rows of the small sequence; the large one has twice as many
FEW = 3
MANY = 2 * FEW

CHARACTERS = 'story_character_revisions'
GROUPS = 'story_group_revisions'

# the texts of the edit form and of the submit
NO_GROUP = 'Cannot select a group universe without a group.'
NO_SUCH_CHOICE = ('Select a valid choice. That choice is not one of the '
                  'available choices.')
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


def _join(hero, team, cast, **values):
    """Make the character a member of the group."""
    GroupMembership.objects.create(
      character=hero, group=team, membership_type=cast.member, notes='',
      **values)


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
    _join(hero, team, cast, id=hero.id + 2000)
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


def _two_sequences(cast, issue, **kinds):
    """A sequence with FEW rows of each kind and one with MANY."""
    return (_sequence(issue, cast, FEW, 'Few', **kinds),
            _sequence(_another_issue(cast, issue), cast, MANY, 'Many',
                      **kinds))


def _tables(queries):
    """How many of the statements read each table."""
    tables = (re.search(r'\bFROM `(\w+)`', query['sql'])
              for query in queries.captured_queries)
    return dict(Counter(found.group(1) if found else 'other'
                        for found in tables))


def _request(user):
    """A request of the user, as the submit of a change sends it."""
    request = RequestFactory().post('/submit/', {'comments': ''})
    request.user = user
    return request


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


def _check(story, cast):
    """The messages of the check of the sequence and the tables read."""
    story = StoryRevision.objects.get(id=story.id)
    with CaptureQueriesContext(connection) as queries:
        messages = validate_revision_for_transition(story,
                                                    _request(cast.indexer))
    return messages, _tables(queries)


@pytest.mark.django_db
def test_form_check_reads_the_same_for_few_and_many(cast, any_added_issue):
    """
    The check of a sequence with its edit form reads each table as often
    for MANY appearances and group rows as for FEW. The rows are of the
    three kinds, and the approved appearances that have a group are in a
    character order.
    """
    few, many = _two_sequences(cast, any_added_issue)

    few_messages, few_reads = _check(few, cast)
    many_messages, many_reads = _check(many, cast)

    assert (few_messages, many_messages) == ([], [])
    assert few_reads == many_reads


@pytest.mark.django_db
def test_form_check_of_a_sequence_without_rows(cast, any_added_issue):
    """
    The check of a sequence without appearances and group rows, such as
    a text page, has nothing to read together: it asks for the
    appearances five times and for the group rows once, as before.
    """
    story = _sequence(any_added_issue, cast, 0, 'T', added=False,
                      order=False)

    messages, reads = _check(story, cast)

    assert messages == []
    assert (reads['oi_story_character_revision'],
            reads['oi_story_group_revision']) == (5, 1)


def _row_forms(story, cast):
    """
    Build the unbound row forms of the edit form of the sequence. Return
    the number of appearance and group row forms and the tables read.
    """
    story = StoryRevision.objects.get(id=story.id)
    request = RequestFactory().get('/')
    request.user = cast.indexer
    with CaptureQueriesContext(connection) as queries:
        formsets = story.extra_forms(request)
        forms = [len(formsets[name].forms)
                 for name in ('characters_formset', 'groups_formset')]
    return forms, _tables(queries)


@pytest.mark.django_db
def test_row_forms_read_the_same_for_few_and_many(cast, any_added_issue):
    """
    Building the row forms of the edit form of a sequence reads each
    table as often for MANY appearances and group rows as for FEW. Each
    formset has one empty row more than the sequence has rows.
    """
    few, many = _two_sequences(cast, any_added_issue)

    few_forms, few_reads = _row_forms(few, cast)
    many_forms, many_reads = _row_forms(many, cast)

    assert few_forms == [2 * FEW + 1, 2 * FEW + 1]
    assert many_forms == [2 * MANY + 1, 2 * MANY + 1]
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
def test_form_check_gives_the_messages_of_the_rows_in_their_order(
      cast, any_added_issue):
    """
    The check gives the message of each wrong row once, in the order of
    the rows on the edit form, which is that of the character names: two
    rows with a group universe and no group, then a row whose character
    is not a member of its group.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', order=False)
    for name in ('T New 0', 'T Old 0'):
        _appearance(story, name).group_name.clear()
    outsider = _appearance(story, 'T Old 1')
    hero = outsider.character.character
    team = outsider.group_name.get().group
    GroupMembership.objects.filter(character=hero).delete()

    messages, _ = _check(story, cast)

    assert messages == [
      NO_GROUP, '%s is not member of the group %s' % (hero, team)]


def _saved_rows(story):
    """
    The rows of the sequence revision as saved: for the name of each
    character the values of its appearance, and the group rows as (group
    name, universe, notes, deleted) in the order of their text.
    """
    def name(thing):
        return thing and thing.name

    appearances = {
      row.character.name: {
        'role': name(row.role), 'universe': name(row.universe),
        'groups': sorted(name(group) for group in row.group_name.all()),
        'group_universe': name(row.group_universe),
        'flags': (row.is_flashback, row.is_origin, row.is_death),
        'notes': row.notes, 'deleted': row.deleted}
      for row in StoryCharacterRevision.objects.filter(story_revision=story)}
    groups = sorted(
      ((row.group_name.name, name(row.universe), row.notes, row.deleted)
       for row in StoryGroupRevision.objects.filter(story_revision=story)),
      key=str)
    return appearances, groups


def _page_data(client, story):
    """
    Open the edit page of the sequence. Return the data that a browser
    sends when the page is saved as it is, and the prefix of each row of
    the page: by the name of its character or group, or by 'new' and the
    prefix of its rows for the empty row.
    """
    response = client.get(reverse(
      'edit_revision', kwargs={'model_name': 'story', 'id': story.id}))
    assert response.status_code == 200
    data = QueryDict(mutable=True)
    _add_form_data(data, response.context['form'])
    prefixes = {}
    for formset in (response.context['credits_formset'],
                    response.context['characters_formset'],
                    response.context['groups_formset']):
        _add_formset_data(data, formset)
        for form in formset.forms:
            if not form.instance.pk:
                prefixes['new ' + formset.prefix] = form.prefix
            elif formset.prefix == CHARACTERS:
                prefixes[form.instance.character.name] = form.prefix
            else:
                prefixes[form.instance.group_name.name] = form.prefix
    data['save'] = 'Save And Continue Editing'
    return data, prefixes


@pytest.mark.django_db
def test_edit_page_sends_the_id_of_each_row_out_of_sight(
      client, cast, any_added_issue):
    """
    The edit page of a sequence holds the id of each appearance and of
    each group row in a hidden input, and an empty one in the empty rows.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    client.force_login(cast.indexer)

    page = client.get(reverse(
      'edit_revision',
      kwargs={'model_name': 'story', 'id': story.id})).content.decode()

    for prefix, rows in ((CHARACTERS, story.story_character_revisions),
                         (GROUPS, story.story_group_revisions)):
        inputs = re.findall(r'<input type="hidden" name="%s-\d+-id"[^>]*>'
                            % prefix, page)
        ids = [re.search(r'value="(\d+)"', tag) for tag in inputs]
        assert sorted(int(found.group(1)) for found in ids if found) == \
            sorted(rows.values_list('id', flat=True))
        assert ids.count(None) == 1


def _save_page(client, story, data):
    """Send the data of the edit page of the sequence to be saved."""
    return client.post(
      reverse('process_revision',
              kwargs={'model_name': 'story', 'id': story.id}),
      dict(data.lists()))


@pytest.mark.django_db
def test_saving_the_edit_page_saves_the_rows(client, cast, any_added_issue):
    """
    Saving the edit page of a sequence changes the rows that the indexer
    changed, removes those marked for removal with the values they had,
    adds the filled empty rows and keeps the others. A row with a group
    and a universe gets, as the help text of the group universe says,
    "the selected universe for the character" when that field is empty.
    Each group of an appearance that has no group row with the group
    universe of the appearance gets one.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T')
    extra, extra_team = _hero('T Extra', cast)
    client.force_login(cast.indexer)
    expected_appearances, groups_before = _saved_rows(story)
    assert groups_before == [
      ('T New 0 Team', 'Test Universe', 'Note on T New 0 Team', False),
      ('T New 1 Team', None, '', False),
      ('T New 2 Team', 'Test Universe', '', False),
      ('T Old 0 Team', 'Test Universe', 'Note on T Old 0 Team', False),
      ('T Old 1 Team', None, '', False),
      ('T Old 2 Team', 'Test Universe', '', False)]
    data, prefixes = _page_data(client, story)

    # an approved row that is in the character order: fields changed
    row = prefixes['T Old 0']
    data[row + '-notes'] = 'Changed note'
    data[row + '-is_death'] = 'on'
    del data[row + '-is_origin']
    expected_appearances['T Old 0'].update(
      notes='Changed note', flags=(False, False, True))
    # an added row: its group and its group universe taken off
    row = prefixes['T New 0']
    del data[row + '-group_name']
    data[row + '-group_universe'] = ''
    expected_appearances['T New 0'].update(groups=[], group_universe=None)
    # an approved row: changed and removed in the same save
    row = prefixes['T Old 2']
    data[row + '-notes'] = 'Lost note'
    data[row + '-DELETE'] = 'on'
    expected_appearances['T Old 2'].update(deleted=True)
    # an added row: removed
    data[prefixes['T New 2'] + '-DELETE'] = 'on'
    del expected_appearances['T New 2']
    # the empty row: a new appearance with a group and a universe
    row = prefixes['new ' + CHARACTERS]
    data[row + '-character'] = str(extra.id)
    data[row + '-additional_information'] = 'on'
    data[row + '-universe'] = str(cast.universe.id)
    data.setlist(row + '-group_name', [str(extra_team.id)])
    expected_appearances['T Extra'] = {
      'role': None, 'universe': 'Test Universe', 'groups': ['T Extra Team'],
      'group_universe': 'Test Universe', 'flags': (False, False, False),
      'notes': '', 'deleted': False}
    # the two untouched rows with a group, a universe, no group universe
    for name in ('T Old 1', 'T New 1'):
        expected_appearances[name].update(group_universe='Test Universe')
    # the group rows: one changed, one changed and removed in the same
    # save, one added row removed, one added in the empty row
    row = prefixes['T Old 0 Team']
    data[row + '-notes'] = 'Changed group note'
    data[row + '-universe'] = str(cast.group_universe.id)
    row = prefixes['T Old 1 Team']
    data[row + '-notes'] = 'Lost note'
    data[row + '-DELETE'] = 'on'
    data[prefixes['T New 2 Team'] + '-DELETE'] = 'on'
    row = prefixes['new ' + GROUPS]
    data[row + '-group_name'] = str(extra_team.id)
    data[row + '-universe'] = str(cast.universe.id)
    data[row + '-notes'] = 'Extra note'

    response = _save_page(client, story, data)

    assert (response.status_code, response.url) == (302, reverse(
      'edit_revision', kwargs={'model_name': 'story', 'id': story.id}))
    appearances, groups = _saved_rows(story)
    assert appearances == expected_appearances
    assert groups == [
      ('T Extra Team', 'Test Universe', 'Extra note', False),
      ('T New 0 Team', 'Test Universe', 'Note on T New 0 Team', False),
      ('T New 1 Team', 'Test Universe', '', False),
      ('T New 1 Team', None, '', False),
      ('T Old 0 Team', 'Other Universe', 'Changed group note', False),
      ('T Old 1 Team', 'Test Universe', '', False),
      ('T Old 1 Team', None, '', True),
      ('T Old 2 Team', 'Test Universe', '', False)]


@pytest.mark.django_db
@pytest.mark.parametrize('wrong, rows, errors', [
    ('character that is gone', 'characters_formset',
     [{'character': [NO_SUCH_CHOICE]}]),
    ('character that is no number', 'characters_formset',
     [{'character': [NO_SUCH_CHOICE]}]),
    ('group that is gone', 'characters_formset',
     [{'group_name': ['Select a valid choice. 999999 is not one of the '
                      'available choices.']}]),
    ('one group of two that is gone', 'characters_formset',
     [{'group_name': ['Select a valid choice. 999999 is not one of the '
                      'available choices.']}]),
    ('group universe without a group', 'characters_formset',
     [{'__all__': [NO_GROUP]}]),
    ('no group name', 'groups_formset',
     [{'group_name': ['This field is required.']}]),
])
def test_edit_page_with_a_wrong_row_is_shown_again(
      client, cast, any_added_issue, wrong, rows, errors):
    """
    The edit page of a sequence is not saved and shows the text of
    Django at the wrong row: a character or a group that is not in the
    database, also when the row has another group that is, a character
    that is not sent as a number, a group row without a group; or the
    text of the form for a group universe without a group.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T')
    client.force_login(cast.indexer)
    before = _saved_rows(story)
    data, prefixes = _page_data(client, story)
    row, group_row = prefixes['T Old 0'], prefixes['T Old 0 Team']
    if wrong == 'character that is gone':
        data[row + '-character'] = '999999'
    elif wrong == 'character that is no number':
        data[row + '-character'] = 'T Old 0'
    elif wrong == 'group that is gone':
        data.setlist(row + '-group_name', ['999999'])
    elif wrong == 'one group of two that is gone':
        data.appendlist(row + '-group_name', '999999')
    elif wrong == 'group universe without a group':
        del data[row + '-group_name']
    elif wrong == 'no group name':
        data[group_row + '-group_name'] = ''
    else:
        raise ValueError(wrong)

    response = _save_page(client, story, data)

    assert response.status_code == 200
    assert [{field: list(texts) for field, texts in form.errors.items()}
            for form in response.context[rows].forms
            if form.errors] == errors
    assert _saved_rows(story) == before


@pytest.mark.django_db
def test_appearance_with_two_groups_keeps_both(
      client, cast, any_added_issue):
    """
    An appearance whose character is a member of two groups is saved with
    both, and each group gets its group row with the group universe of
    the appearance. The check of the sequence then has no message.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    _, second_team = _hero('T Second', cast)
    appearance = _appearance(story, 'T Old 0')
    first_team = appearance.group_name.get()
    _join(appearance.character.character, second_team.group, cast)
    client.force_login(cast.indexer)
    data, prefixes = _page_data(client, story)
    data.setlist(prefixes['T Old 0'] + '-group_name',
                 [str(first_team.id), str(second_team.id)])

    response = _save_page(client, story, data)

    assert response.status_code == 302
    appearances, groups = _saved_rows(story)
    assert appearances['T Old 0']['groups'] == ['T Old 0 Team',
                                                'T Second Team']
    assert [row for row in groups if row[1] == 'Other Universe'] == [
      ('T Old 0 Team', 'Other Universe', '', False),
      ('T Second Team', 'Other Universe', '', False)]
    messages, _ = _check(story, cast)
    assert messages == []


@pytest.mark.django_db
@pytest.mark.parametrize('foreign', ['A Foreign', 'Z Foreign'])
def test_appearance_with_one_group_of_two_not_its_own_is_refused(
      client, cast, any_added_issue, foreign):
    """
    An appearance with two groups is not saved when its character is a
    member of only one of them, whether the other group comes before or
    after it in the order of the names. The row shows which group.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    _, foreign_team = _hero(foreign, cast)
    appearance = _appearance(story, 'T Old 0')
    own_team = appearance.group_name.get()
    client.force_login(cast.indexer)
    before = _saved_rows(story)
    data, prefixes = _page_data(client, story)
    teams = sorted((own_team, foreign_team), key=lambda team: team.name)
    data.setlist(prefixes['T Old 0'] + '-group_name',
                 [str(team.id) for team in teams])

    response = _save_page(client, story, data)

    assert response.status_code == 200
    assert [form.errors for form
            in response.context['characters_formset'].forms
            if form.errors] == [
      {'__all__': ['%s is not member of the group %s' % (
        appearance.character.character, foreign_team.group)]}]
    assert _saved_rows(story) == before


def _check_page_with_added_rows(client, story, cast, count):
    """
    Fill count empty rows of each kind on the edit page of the sequence
    and check the rows as the save of the page does. Return the errors of
    the rows and the tables read.
    """
    data, _ = _page_data(client, story)
    for prefix in (CHARACTERS, GROUPS):
        first = int(data[prefix + '-INITIAL_FORMS'])
        data[prefix + '-TOTAL_FORMS'] = str(first + count)
    for number in range(count):
        hero, team = _hero('Added %d %d' % (count, number), cast)
        row = '%s-%d' % (CHARACTERS,
                         int(data[CHARACTERS + '-INITIAL_FORMS']) + number)
        data[row + '-character'] = str(hero.id)
        data[row + '-role'] = str(cast.role.id)
        data[row + '-universe'] = str(cast.universe.id)
        data.setlist(row + '-group_name', [str(team.id)])
        data[row + '-group_universe'] = str(cast.group_universe.id)
        row = '%s-%d' % (GROUPS,
                         int(data[GROUPS + '-INITIAL_FORMS']) + number)
        data[row + '-group_name'] = str(team.id)
        data[row + '-universe'] = str(cast.universe.id)
    request = RequestFactory().post('/', dict(data.lists()))
    request.user = cast.indexer
    story = StoryRevision.objects.get(id=story.id)
    with CaptureQueriesContext(connection) as queries:
        formsets = story.extra_forms(request)
        errors = [formsets[name].errors
                  for name in ('characters_formset', 'groups_formset')]
    return errors, _tables(queries)


@pytest.mark.django_db
def test_check_of_added_rows_reads_the_same_for_few_and_many(
      client, cast, any_added_issue):
    """
    The check of an edit page on which the indexer filled MANY empty rows
    reads each table as often as with FEW.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    client.force_login(cast.indexer)

    few_errors, few_reads = _check_page_with_added_rows(
      client, story, cast, FEW)
    many_errors, many_reads = _check_page_with_added_rows(
      client, story, cast, MANY)

    assert few_errors == [[{}] * (FEW + FEW)] * 2
    assert many_errors == [[{}] * (FEW + MANY)] * 2
    assert few_reads == many_reads


@pytest.mark.django_db
def test_a_check_of_the_model_still_refuses_a_row(
      client, cast, any_added_issue, monkeypatch):
    """
    The links that the selects found are not checked again by the model,
    but its check of every other field stays: a check that the model puts
    on the notes refuses the row and shows its text there.
    """
    def no_changed_note(value):
        """Refuse one note."""
        if value == 'Changed note':
            raise ValidationError('Not this note.')

    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    monkeypatch.setattr(StoryCharacterRevision._meta.get_field('notes'),
                        'validators', [no_changed_note])
    client.force_login(cast.indexer)
    data, prefixes = _page_data(client, story)
    data[prefixes['T Old 0'] + '-notes'] = 'Changed note'

    response = _save_page(client, story, data)

    assert response.status_code == 200
    assert [form.errors for form
            in response.context['characters_formset'].forms
            if form.errors] == [{'notes': ['Not this note.']}]


@pytest.mark.django_db
def test_two_rows_that_send_one_id_save_the_later_row(
      client, cast, any_added_issue):
    """
    When two rows of the edit page send the id of the same appearance,
    that appearance gets the values of the later row, and the appearance
    whose id was not sent stays as it was.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    first, later = (_appearance(story, name)
                    for name in ('T Old 0', 'T Old 2'))
    client.force_login(cast.indexer)
    data, prefixes = _page_data(client, story)
    assert prefixes['T Old 0'] < prefixes['T Old 2']
    data[prefixes['T Old 2'] + '-id'] = str(first.id)
    data[prefixes['T Old 2'] + '-notes'] = 'Later note'

    response = _save_page(client, story, data)

    assert response.status_code == 302
    first, later = (StoryCharacterRevision.objects.get(id=row.id)
                    for row in (first, later))
    assert (first.character.name, first.role, first.notes,
            list(first.group_name.all())) == ('T Old 2', None, 'Later note',
                                              [])
    assert (later.character.name, later.notes, later.deleted) == (
      'T Old 2', '', False)


@pytest.mark.django_db
def test_add_sequence_saves_its_rows(client, cast, any_added_issue):
    """
    The form to add a sequence saves its appearances with their groups
    and its group rows. An appearance with a group and a universe gets
    the universe as group universe when that field is empty. Each group
    of an appearance that has no group row with the group universe of
    the appearance gets one.
    """
    story = _sequence(any_added_issue, cast, FEW, 'T', added=False,
                      order=False)
    changeset = story.changeset
    first, first_team = _hero('Added One', cast)
    second, second_team = _hero('Added Two', cast)
    client.force_login(cast.indexer)
    data = post_data(group_name=first_team.id, notes='Group note',
                     universe=cast.universe.id)
    data[CHARACTERS + '-TOTAL_FORMS'] = '2'
    rows = [{'character': first.id, 'additional_information': 'on',
             'role': cast.role.id, 'universe': cast.universe.id,
             'group_name': [first_team.id],
             'group_universe': cast.group_universe.id, 'is_flashback': 'on',
             'notes': 'A note'},
            {'character': second.id, 'additional_information': 'on',
             'universe': cast.universe.id, 'group_name': [second_team.id]}]
    for number, row in enumerate(rows):
        data.update({'%s-%d-%s' % (CHARACTERS, number, field): value
                     for field, value in row.items()})

    response = client.post(
      reverse('add_story',
              kwargs={'issue_revision_id': changeset.issuerevisions.get().id,
                      'changeset_id': changeset.id}), data)

    assert response.status_code == 302
    added = changeset.storyrevisions.get(title='New Sequence')
    assert _saved_rows(added) == (
      {'Added One': {
         'role': 'Test Role', 'universe': 'Test Universe',
         'groups': ['Added One Team'], 'group_universe': 'Other Universe',
         'flags': (True, False, False), 'notes': 'A note',
         'deleted': False},
       'Added Two': {
         'role': None, 'universe': 'Test Universe',
         'groups': ['Added Two Team'], 'group_universe': 'Test Universe',
         'flags': (False, False, False), 'notes': '', 'deleted': False}},
      [('Added One Team', 'Other Universe', '', False),
       ('Added One Team', 'Test Universe', 'Group note', False),
       ('Added Two Team', 'Test Universe', '', False)])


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
