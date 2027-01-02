"""
The copy of a sequence runs the same number of statements for one or many
credits, characters and groups, and stores the same rows as one copy per
item (speed rule: the queries of a request stay few and constant in the
items).
"""
import itertools
from types import SimpleNamespace

import pytest

from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    CharacterRole, Creator, CreatorNameDetail, CreatorSignature, CreditType,
    Story, StoryCharacter, StoryCredit, StoryGroup)
from apps.gcd.models.story import CREDIT_TYPES
from apps.gcd.models.character import (
    Character, CharacterNameDetail, Group, GroupNameDetail, Universe)
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, IssueRevision, StoryCharacterRevision,
    StoryCreditRevision, StoryGroupRevision, StoryRevision)
from apps.stddata.models import Date, Script

# the first copy of each test warms what is read once per process and is
# not counted; the others must run the same statements
WARM_UP, SIZES = 1, (1, 5, 50)
# the credit fields a copy leaves blank, with and without copy_credit_info
SOURCED_BLANK = {'is_sourced': False, 'sourced_by': ''}
INFO_BLANK = dict(SOURCED_BLANK, is_credited=False, credited_as='',
                  is_signed=False, signed_as='', signature=None,
                  credit_name='')


@pytest.fixture
def parts(any_language):
    """
    What the items of the sequences name: two creator names, two credit
    types, two universes, a role, the language of new characters and
    groups, and a counter that gives each item its own number.

    Each creator has one official name, as every creator has; the first
    credit name is that official name, the second another name of its
    creator, as a credit under another name. The credit types have the
    ids of CREDIT_TYPES, so that the pages show the credits whatever ran
    before in the test database.
    """
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    names = []
    for name, sort_name, credit_name in (
          ('Some Artist', 'Artist, Some', None),
          ('Other Artist', 'Artist, Other', 'O. Artist')):
        creator = Creator.objects.create(
          gcd_official_name=name, birth_date=Date.objects.create(),
          death_date=Date.objects.create())
        official = CreatorNameDetail.objects.create(
          name=name, sort_name=sort_name, creator=creator, in_script=script,
          is_official_name=True)
        names.append(official if credit_name is None else
                     CreatorNameDetail.objects.create(
                       name=credit_name, sort_name=credit_name,
                       creator=creator, in_script=script))
    credit_types = [CreditType.objects.get_or_create(
                      id=CREDIT_TYPES[role],
                      defaults={'name': role, 'sort_code': sort_code})[0]
                    for role, sort_code in (('script', 1), ('pencils', 2))]
    universes = [Universe.objects.create(
                   multiverse='Test', name=name, designation='1',
                   description='', notes='')
                 for name in ('Some Universe', 'Other Universe')]
    role = CharacterRole.objects.create(name='Test Role', sort_code=9901)
    return SimpleNamespace(names=names, credit_types=credit_types,
                           universes=universes, role=role,
                           language=any_language, numbers=itertools.count())


def _named(model, name, language):
    """Return the official name of a new character or group."""
    item = model.objects.create(name=name, sort_name=name, disambiguation='',
                                language=language, description='', notes='')
    if model is Character:
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, character=item, is_official_name=True)
    return GroupNameDetail.objects.create(
      name=name, sort_name=name, group=item, is_official_name=True)


def _credit_values(number, parts):
    """The values the test writes into the credit with this number."""
    creator = parts.names[number % 2]
    return {'creator': creator,
            'credit_type': parts.credit_types[number % 2],
            'is_credited': True, 'credited_as': 'Credited %d' % number,
            'is_signed': True, 'signed_as': 'Signed %d' % number,
            'signature': CreatorSignature.objects.create(
              name='Signature %d' % number, creator=creator.creator,
              notes=''),
            'uncertain': number % 2 == 1,
            'credit_name': 'Credit name %d' % number,
            'is_sourced': True, 'sourced_by': 'Source %d' % number}


def _character_values(number, parts):
    """
    The values the test writes into the appearance with this number, and
    its own group name and its own old group.
    """
    values = {'character': _named(Character, 'Character %d' % number,
                                  parts.language),
              'universe': parts.universes[0],
              'group_universe': parts.universes[1],
              'role': parts.role,
              'is_flashback': True, 'is_origin': number % 2 == 1,
              'is_death': number % 2 == 0, 'notes': 'Notes %d' % number}
    links = {'group_name': _named(Group, 'Team %d' % number, parts.language),
             'group': _named(Group, 'Old Team %d' % number,
                             parts.language).group}
    return values, links


def _group_values(number, parts):
    """The values the test writes into the group with this number."""
    return {'group_name': _named(Group, 'Group %d' % number, parts.language),
            'universe': parts.universes[1],
            'notes': 'Group notes %d' % number}


def _credit_row(credit):
    """The copied values of a credit, or the values written into one."""
    get = credit.get if isinstance(credit, dict) else \
        lambda name: getattr(credit, name)
    return (get('creator'), get('credit_type'), get('is_credited'),
            get('credited_as'), get('is_signed'), get('signed_as'),
            get('signature'), get('uncertain'), get('credit_name'),
            get('is_sourced'), get('sourced_by'))


def _character_row(values, links):
    """The values of an appearance with its group names and old groups."""
    return (values['character'], values['universe'],
            values['group_universe'], values['role'], values['is_flashback'],
            values['is_origin'], values['is_death'], values['notes'],
            links['group_name'], links['group'])


def _group_row(group):
    """The copied values of a group, or the values written into one."""
    get = group.get if isinstance(group, dict) else \
        lambda name: getattr(group, name)
    return (get('group_name'), get('universe'), get('notes'))


class Written(SimpleNamespace):
    """The rows a test expects a copy of its sequence to hold."""


def _sequence(base, n, parts, kinds=('credits', 'characters', 'groups')):
    """
    Return a new sequence in the issue of base with n items of each kind,
    and the rows the test wrote into them.
    """
    story = Story.objects.get(id=base.id)
    story.pk = None
    story.save()
    written = Written(credits=[], characters=[], groups=[])
    for _ in range(n):
        number = next(parts.numbers)
        if 'credits' in kinds:
            values = _credit_values(number, parts)
            StoryCredit.objects.create(story=story, **values)
            written.credits.append(values)
        if 'characters' in kinds:
            values, links = _character_values(number, parts)
            appearance = StoryCharacter.objects.create(story=story, **values)
            appearance.group_name.add(links['group_name'])
            appearance.group.add(links['group'])
            written.characters.append(_character_row(
              values, {'group_name': [links['group_name']],
                       'group': [links['group']]}))
        if 'groups' in kinds:
            values = _group_values(number, parts)
            StoryGroup.objects.create(story=story, **values)
            written.groups.append(values)
    return Story.objects.get(id=story.id), written


def _revision_sequence(changeset, base, n, parts, kinds):
    """
    Return a new sequence revision in the change with n revisions of each
    kind and one deleted revision of each kind, and the rows the test
    wrote into the ones that are not deleted.
    """
    revision = StoryRevision.clone(base, changeset, fork=True,
                                   exclude={'keywords'})
    written = Written(credits=[], characters=[], groups=[])
    for index in range(n + 1):
        number = next(parts.numbers)
        deleted = index == n
        common = {'changeset': changeset, 'story_revision': revision,
                  'deleted': deleted}
        if 'credits' in kinds:
            values = _credit_values(number, parts)
            StoryCreditRevision.objects.create(**common, **values)
            if not deleted:
                written.credits.append(values)
        if 'characters' in kinds:
            values, links = _character_values(number, parts)
            appearance = StoryCharacterRevision.objects.create(**common,
                                                               **values)
            appearance.group_name.add(links['group_name'])
            appearance.group.add(links['group'])
            if not deleted:
                written.characters.append(_character_row(
                  values, {'group_name': [links['group_name']],
                           'group': [links['group']]}))
        if 'groups' in kinds:
            values = _group_values(number, parts)
            StoryGroupRevision.objects.create(**common, **values)
            if not deleted:
                written.groups.append(values)
    return revision, written


def _statements(action):
    """Return the result of the action and the statements it sent."""
    with CaptureQueriesContext(connection) as queries:
        result = action()
    return result, len(queries.captured_queries)


def _copied(revision):
    """Return the credits, characters and groups of a new revision."""
    return (list(revision.story_credit_revisions.all()),
            list(revision.story_character_revisions.all()),
            list(revision.story_group_revisions.all()))


def _sizes(revision):
    """Return how many credits, characters and groups a revision holds."""
    return tuple(len(rows) for rows in _copied(revision))


def _expected_sizes(n, kinds):
    """Return how many items of each kind a copy with n items holds."""
    return tuple(n if kind in kinds else 0
                 for kind in ('credits', 'characters', 'groups'))


def _assert_copied(revision, changeset, written, blank):
    """
    The new revision holds exactly the rows the test wrote, with the
    credit fields in blank left blank; every row is a new revision of
    the change, of the new sequence, with no source and no previous
    revision.
    """
    credits, characters, groups = _copied(revision)
    assert sorted(map(_credit_row, credits), key=repr) == sorted(
      (_credit_row(dict(values, **blank)) for values in written.credits),
      key=repr)
    assert sorted((_character_row(
                     {name: getattr(character, name) for name in (
                       'character', 'universe', 'group_universe', 'role',
                       'is_flashback', 'is_origin', 'is_death', 'notes')},
                     {'group_name': list(character.group_name.all()),
                      'group': list(character.group.all())})
                   for character in characters), key=repr) == \
        sorted(written.characters, key=repr)
    assert sorted(map(_group_row, groups), key=repr) == sorted(
      map(_group_row, written.groups), key=repr)
    for row in credits + characters + groups:
        assert (row.changeset_id, row.story_revision_id, row.source,
                row.previous_revision_id, row.deleted, row.committed) == (
          changeset.id, revision.id, None, None, False, None)


def _copy(story, issue_revision, copy_credit_info=True):
    """Copy the sequence with its credits and characters into the issue."""
    return StoryRevision.copied_revision(
      story, issue_revision.changeset, issue_revision=issue_revision,
      copy_credit_info=copy_credit_info, copy_characters=True)


def _clone(revision, issue_revision, copy_credit_info=True):
    """Copy the sequence of the change with its credits and characters."""
    return StoryRevision.clone_revision(
      StoryRevision.objects.get(id=revision.id), issue_revision.changeset,
      issue_revision=issue_revision, copy_credit_info=copy_credit_info,
      copy_characters=True)


KINDS = pytest.mark.parametrize('kinds, copy_credit_info', [
    (('credits',), True), (('credits',), False), (('characters',), True),
    (('groups',), True)], ids=['credits with credit info',
                               'credits without credit info', 'characters',
                               'groups'])


@pytest.mark.django_db
@KINDS
def test_copy_runs_the_same_statements_for_1_5_and_50_items(
      kinds, copy_credit_info, parts, any_added_story, any_added_variant_rev):
    """
    The copy of a sequence from another issue (copied_revision) runs as
    many statements for 50 credits, characters or groups as for one.
    """
    counts = []
    for n in (WARM_UP,) + SIZES:
        story, _ = _sequence(any_added_story, n, parts, kinds)
        revision, count = _statements(lambda: _copy(
          story, any_added_variant_rev, copy_credit_info))
        assert _sizes(revision) == _expected_sizes(n, kinds)
        counts.append(count)

    assert counts[1:] == [counts[1]] * len(SIZES)


@pytest.mark.django_db
@KINDS
def test_copy_of_a_sequence_of_the_change_runs_the_same_statements(
      kinds, copy_credit_info, parts, any_added_story, any_added_variant_rev):
    """
    The copy of a sequence of the change into the change (clone_revision)
    runs as many statements for 50 credits, characters or groups as for
    one; the deleted revisions are not copied.
    """
    counts = []
    for n in (WARM_UP,) + SIZES:
        source, _ = _revision_sequence(any_added_variant_rev.changeset,
                                       any_added_story, n, parts, kinds)
        revision, count = _statements(lambda: _clone(
          source, any_added_variant_rev, copy_credit_info))
        assert _sizes(revision) == _expected_sizes(n, kinds)
        counts.append(count)

    assert counts[1:] == [counts[1]] * len(SIZES)


@pytest.mark.django_db
def test_copy_page_runs_the_same_statements_for_1_5_and_50_items(
      client, any_indexer, parts, any_added_story):
    """
    The Copy Sequence request (confirm_copy_story) for a sequence with 50
    credits, characters and groups runs as many statements as for one.
    """
    any_indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    client.force_login(any_indexer)
    changeset = Changeset.objects.create(indexer=any_indexer,
                                         state=states.OPEN,
                                         change_type=CTYPES['issue'])
    target = IssueRevision.clone(any_added_story.issue, changeset)
    counts = []
    for n in (WARM_UP,) + SIZES:
        story, _ = _sequence(any_added_story, n, parts)
        response, count = _statements(lambda: client.post(
          reverse('confirm_copy_story',
                  kwargs={'issue_revision_id': target.id,
                          'story_id': story.id, 'sequence_number': 1}),
          {'copy_credit_info': 'on', 'copy_characters': 'on'}))
        assert response.status_code == 302
        assert _sizes(changeset.storyrevisions.get()) == (n, n, n)
        counts.append(count)
        # each request copies into an issue without sequences
        changeset.storyrevisions.all().delete()

    assert counts[1:] == [counts[1]] * len(SIZES)


@pytest.mark.django_db
@pytest.mark.parametrize('copy_credit_info', [True, False],
                         ids=['with credit info', 'without credit info'])
def test_copy_stores_the_values_of_each_item(
      copy_credit_info, parts, any_added_story, any_added_variant_rev):
    """
    A copy of a sequence from another issue holds each credit, character
    and group with the values of its source, each character with exactly
    its own group names and old groups, and the credit fields the copy
    does not take left blank.
    """
    story, written = _sequence(any_added_story, 5, parts)

    revision = _copy(story, any_added_variant_rev, copy_credit_info)

    _assert_copied(revision, any_added_variant_rev.changeset, written,
                   SOURCED_BLANK if copy_credit_info else INFO_BLANK)


@pytest.mark.django_db
@pytest.mark.parametrize('copy_credit_info', [True, False],
                         ids=['with credit info', 'without credit info'])
def test_copy_of_a_sequence_of_the_change_stores_the_values_of_each_item(
      copy_credit_info, parts, any_added_story, any_added_variant_rev):
    """
    A copy of a sequence of the change holds each credit, character and
    group revision that is not deleted with its values, each character
    with exactly its own group names and old groups, and no deleted one.
    """
    source, written = _revision_sequence(
      any_added_variant_rev.changeset, any_added_story, 5, parts,
      ('credits', 'characters', 'groups'))

    revision = _clone(source, any_added_variant_rev, copy_credit_info)

    _assert_copied(revision, any_added_variant_rev.changeset, written,
                   SOURCED_BLANK if copy_credit_info else INFO_BLANK)
