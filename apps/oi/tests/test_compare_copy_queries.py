"""
Compare & Copy of the credits, characters and groups of a sequence runs the
same number of statements for one or many items, and stores the same rows
as one copy per item did: the queries of a request stay few and constant
in the items.
"""
import pytest

from django.contrib.auth.models import Permission
from django.db import reset_queries
from django.urls import reverse

from apps.gcd.models import (
    CharacterOrderType, CreditType, Issue, Series, StoryCharacter,
    StoryCredit, StoryGroup)
from apps.gcd.models.story import CREDIT_TYPES
from apps.gcd.models.character import Character, Group
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, CharacterOrderRevision, CharacterThroughOrderRevision,
    StoryCharacterRevision, StoryCreditRevision, StoryGroupRevision,
    StoryRevision)
from apps.oi.tests import test_copy_sequence_queries
from apps.oi.tests.test_copy_sequence_queries import (
    INFO_BLANK, SIZES, SOURCED_BLANK, WARM_UP, Written, _assert_copied,
    _character_values, _credit_row, _credit_values, _group_values,
    _revision_sequence, _sequence, _sizes, _statements)
from apps.oi.tests.test_copy_translation_links import (
    copied_characters, new, translated_pairs)
from apps.stddata.models import Language

ALL = ('credits', 'characters', 'groups')
# the parts give each item the credit type script or pencils
FIELDS = ['script', 'pencils', 'characters']
FORMS = pytest.mark.parametrize('form', [
    {'copy_select_with_qualifiers': 'Copy'}, {'copy_select': 'Copy'},
    {'copy_select_with_qualifiers': 'Copy', 'keep_characters': 'on'}],
    ids=['with qualifiers', 'without qualifiers', 'keeping the characters'])
QUALIFIERS = pytest.mark.parametrize('qualifiers', [True, False],
                                     ids=['with qualifiers',
                                          'without qualifiers'])
MODELS = (StoryCreditRevision, StoryCharacterRevision, StoryGroupRevision)
# more added items of each kind than the 100 ids delete() of Django deletes
# with one statement
REMOVED = 150
# the creator names, credit types, universes and role the items name
parts = test_copy_sequence_queries.parts


def _form(qualifiers):
    """Return the form of the page, with or without the qualifiers."""
    button = 'copy_select_with_qualifiers' if qualifiers else 'copy_select'
    return {'field_to_copy': FIELDS, button: 'Copy'}


@pytest.fixture(autouse=True)
def credit_types(db):
    """
    Give the credit types of the parts the ids by which the page selects
    them, before the parts read them by their names.
    """
    for name in FIELDS[:2]:
        CreditType.objects.get_or_create(
          id=CREDIT_TYPES[name],
          defaults={'name': name, 'sort_code': CREDIT_TYPES[name]})


@pytest.fixture
def changeset(client, any_indexer):
    """Log the indexer in and return an open change of the indexer."""
    any_indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    client.force_login(any_indexer)
    return Changeset.objects.create(indexer=any_indexer, state=states.OPEN,
                                    change_type=CTYPES['issue'])


def _empty(changeset, base):
    """Return a new sequence revision in the change with no items."""
    return StoryRevision.clone(base, changeset, fork=True,
                               exclude={'keywords'})


def _post(client, target, source, form):
    """Send the copy form of the page from source to target."""
    url = reverse('compare_revisions_copy',
                  kwargs={'story_revision_id': target.id,
                          'other_revision_id': source.id})
    response = client.post(url, dict({'field_to_copy': FIELDS}, **form))
    assert response.status_code == 302
    return response


def _expected(written, form):
    """
    Return the rows that a copy of the written rows holds, and the credit
    fields it leaves blank. Without the qualifiers, credits that differ
    only in them give one credit, the first of them.
    """
    if 'copy_select_with_qualifiers' in form:
        return written, SOURCED_BLANK
    credits, seen = [], set()
    for values in written.credits:
        row = _credit_row(dict(values, **INFO_BLANK))
        if row not in seen:
            seen.add(row)
            credits.append(values)
    return Written(credits=credits, characters=written.characters,
                   groups=written.groups), INFO_BLANK


def _rows(target):
    """Return the ids of the credits, characters and groups of target."""
    return [sorted(model.objects.filter(story_revision=target)
                   .values_list('id', 'deleted')) for model in MODELS]


def _unmatched(changeset, base, n, parts):
    """
    Return a sequence revision in the change with, of each kind, n changes
    of existing items, n added items and one deleted item, none equal to
    an item of another sequence; and the ids of the changes, of the added
    items and of the deleted item, by kind.
    """
    target, _ = _revision_sequence(changeset, base, 2 * n, parts, ALL)
    story, _ = _sequence(base, 1, parts)
    ids = []
    for model, field, item in (
          (StoryCreditRevision, 'story_credit',
           StoryCredit.objects.get(story=story)),
          (StoryCharacterRevision, 'story_character',
           StoryCharacter.objects.get(story=story)),
          (StoryGroupRevision, 'story_group',
           StoryGroup.objects.get(story=story))):
        rows = model.objects.filter(story_revision=target).order_by('id')
        alive = list(rows.filter(deleted=False).values_list('id', flat=True))
        model.objects.filter(id__in=alive[:n]).update(**{field: item})
        ids.append((alive[:n], alive[n:],
                    list(rows.filter(deleted=True)
                         .values_list('id', flat=True))))
    return target, ids


@pytest.mark.django_db
@FORMS
def test_copy_and_copy_again_run_the_same_statements(
      form, client, changeset, parts, any_added_story):
    """
    The first copy into an empty sequence, where each item is new, and a
    second copy, where each item is there already, each run as many
    statements for 50 credits, characters and groups as for one.
    """
    first, second = [], []
    for n in (WARM_UP,) + SIZES:
        source, written = _revision_sequence(changeset, any_added_story, n,
                                             parts, ALL)
        sizes = (len(_expected(written, form)[0].credits), n, n)
        target = _empty(changeset, any_added_story)
        _, count = _statements(lambda: _post(client, target, source, form))
        assert _sizes(target) == sizes
        first.append(count)
        _, count = _statements(lambda: _post(client, target, source, form))
        assert _sizes(target) == sizes
        second.append(count)

    assert first[1:] == [first[1]] * len(SIZES)
    assert second[1:] == [second[1]] * len(SIZES)


@pytest.mark.django_db
@QUALIFIERS
def test_copy_that_replaces_the_items_runs_the_same_statements(
      qualifiers, client, changeset, parts, any_added_story):
    """
    A copy into a sequence whose items all differ from the source marks
    the changes of existing items deleted and removes the added items,
    with as many statements for 50 items of each kind as for one.
    """
    counts = []
    for n in (WARM_UP,) + SIZES:
        source, written = _revision_sequence(changeset, any_added_story, n,
                                             parts, ALL)
        copied = len(_expected(written, _form(qualifiers))[0].credits)
        target, _ = _unmatched(changeset, any_added_story, n, parts)
        _, count = _statements(lambda: _post(client, target, source,
                                             _form(qualifiers)))
        assert [(sum(not deleted for _, deleted in rows),
                 sum(deleted for _, deleted in rows))
                for rows in _rows(target)] == [(copied, n + 1)] + \
            [(n, n + 1)] * 2
        counts.append(count)

    assert counts[1:] == [counts[1]] * len(SIZES)


@pytest.mark.django_db
@QUALIFIERS
def test_copy_stores_the_values_of_each_item(
      qualifiers, client, changeset, parts, any_added_story):
    """
    After the first copy the sequence holds one new revision for each item
    of the source that is not deleted, with its values, each character
    with exactly its own group names and old groups; the credit fields
    the copy does not take are blank, and credits that differ only in
    them give one credit. A second copy adds or changes nothing.
    """
    source, written = _revision_sequence(changeset, any_added_story, 5,
                                         parts, ALL)
    target = _empty(changeset, any_added_story)
    expected, blank = _expected(written, _form(qualifiers))

    _post(client, target, source, _form(qualifiers))
    _assert_copied(target, changeset, expected, blank)
    rows = _rows(target)
    _post(client, target, source, _form(qualifiers))

    assert _rows(target) == rows
    _assert_copied(target, changeset, expected, blank)


@pytest.mark.django_db
@QUALIFIERS
def test_copy_marks_deleted_the_changes_and_removes_the_added_items(
      qualifiers, client, changeset, parts, any_added_story):
    """
    An item of the sequence that no item of the source matches is marked
    deleted when it is the change of an existing item, and removed when it
    was added; an item already deleted stays as it is.
    """
    source, written = _revision_sequence(changeset, any_added_story, 3,
                                         parts, ALL)
    target, ids = _unmatched(changeset, any_added_story, 3, parts)

    _post(client, target, source, _form(qualifiers))

    for model, (changes, added, deleted) in zip(MODELS, ids):
        rows = dict(model.objects.filter(story_revision=target)
                    .values_list('id', 'deleted'))
        assert {id: rows.get(id) for id in changes + added + deleted} == \
            dict([(id, True) for id in changes + deleted] +
                 [(id, None) for id in added])
        # what is left of the sequence must be the copy alone
        model.objects.filter(id__in=changes + deleted).delete()
    _assert_copied(target, changeset,
                   *_expected(written, _form(qualifiers)))


@pytest.mark.django_db
def test_equal_items_of_the_source_give_one_item(client, changeset, parts,
                                                 any_added_story):
    """
    Two equal credits, characters or groups of the source give one item:
    the second matches the item the first one added. The character has the
    group names of one of the two.
    """
    source = _empty(changeset, any_added_story)
    common = {'changeset': changeset, 'story_revision': source}
    credit = _credit_values(next(parts.numbers), parts)
    character, links = _character_values(next(parts.numbers), parts)
    group = _group_values(next(parts.numbers), parts)
    names = [links['group_name'],
             new(Group, 'Second Team', parts.language).official_name()]
    for name in names:
        StoryCreditRevision.objects.create(**common, **credit)
        appearance = StoryCharacterRevision.objects.create(**common,
                                                           **character)
        appearance.group_name.add(name)
        StoryGroupRevision.objects.create(**common, **group)
    target = _empty(changeset, any_added_story)

    _post(client, target, source, _form(True))

    assert _sizes(target) == (1, 1, 1)
    assert list(target.story_character_revisions.get().group_name.all()) \
        in [[name] for name in names]


@pytest.mark.django_db
def test_a_matched_character_takes_the_group_names_of_the_source(
      client, changeset, parts, any_added_story):
    """
    A character of the sequence equal to one of the source stays, takes
    the group names of the source and keeps its old groups.
    """
    source = _empty(changeset, any_added_story)
    target = _empty(changeset, any_added_story)
    character, links = _character_values(next(parts.numbers), parts)
    theirs = StoryCharacterRevision.objects.create(
      changeset=changeset, story_revision=source, **character)
    theirs.group_name.add(links['group_name'])
    mine = StoryCharacterRevision.objects.create(
      changeset=changeset, story_revision=target, **character)
    mine.group_name.add(
      new(Group, 'Old Name', parts.language).official_name())
    mine.group.add(links['group'])

    _post(client, target, source, _form(True))

    assert list(target.story_character_revisions.values_list(
      'id', flat=True)) == [mine.id]
    assert list(mine.group_name.all()) == [links['group_name']]
    assert list(mine.group.all()) == [links['group']]


@pytest.mark.django_db
def test_equal_characters_of_the_source_give_the_last_group_names(
      client, changeset, parts, any_added_story):
    """
    Of two equal characters of the source with different group names, the
    first one adds the character and the second one matches it, so the
    character has the group names of the second one, as when each
    character was copied in turn; its groups are those of the first one.
    """
    source = _empty(changeset, any_added_story)
    character, links = _character_values(next(parts.numbers), parts)
    first = StoryCharacterRevision.objects.create(
      changeset=changeset, story_revision=source, **character)
    first.group_name.add(links['group_name'])
    first.group.add(links['group'])
    second = StoryCharacterRevision.objects.create(
      changeset=changeset, story_revision=source, **character)
    second_name = new(Group, 'Second Team', parts.language).official_name()
    second.group_name.add(second_name)
    target = _empty(changeset, any_added_story)

    _post(client, target, source, _form(True))

    copied = target.story_character_revisions.get()
    assert list(copied.group_name.all()) == [second_name]
    assert list(copied.group.all()) == [links['group']]


@pytest.mark.django_db
def test_only_the_first_of_two_equal_credits_of_the_sequence_stays(
      client, changeset, parts, any_added_story):
    """
    Of two equal credits of the sequence that match one of the source, the
    first in their order stays and the second is removed.
    """
    source = _empty(changeset, any_added_story)
    target = _empty(changeset, any_added_story)
    credit = _credit_values(next(parts.numbers), parts)
    StoryCreditRevision.objects.create(changeset=changeset,
                                       story_revision=source, **credit)
    first, second = [StoryCreditRevision.objects.create(
                       changeset=changeset, story_revision=target,
                       **dict(credit, **SOURCED_BLANK))
                     for _ in range(2)]

    _post(client, target, source, _form(True))

    assert list(target.story_credit_revisions.values_list(
      'id', flat=True)) == [first.id]


@pytest.mark.django_db
@pytest.mark.parametrize('qualifiers, stays', [(True, False),
                                               (False, True)],
                         ids=['with qualifiers', 'without qualifiers'])
def test_a_credit_matches_on_the_fields_the_copy_takes(
      qualifiers, stays, client, changeset, parts, any_added_story):
    """
    A credit of the sequence with the creator, credit type and uncertainty
    of the source and no qualifiers stays when the copy does not take the
    qualifiers, and is replaced when it takes them.
    """
    source = _empty(changeset, any_added_story)
    target = _empty(changeset, any_added_story)
    credit = _credit_values(next(parts.numbers), parts)
    StoryCreditRevision.objects.create(changeset=changeset,
                                       story_revision=source, **credit)
    mine = StoryCreditRevision.objects.create(
      changeset=changeset, story_revision=target,
      **dict(credit, **INFO_BLANK))

    _post(client, target, source, _form(qualifiers))

    assert target.story_credit_revisions.filter(id=mine.id).exists() == stays
    assert target.story_credit_revisions.get().credited_as == (
      credit['credited_as'] if qualifiers else '')


@pytest.mark.django_db
@pytest.mark.parametrize('field, mine, copied', [
    ('credited_as', 'George Pérez', 'George Perez'),
    ('signed_as', 'CARDY', 'Cardy'),
    ('credit_name', 'Plot', 'plot')],
    ids=['accent in credited as', 'case in signed as',
         'case in credit description'])
def test_a_credit_that_differs_only_in_case_or_accents_is_replaced(
      field, mine, copied, client, changeset, parts, any_added_story):
    """
    A credit of the sequence whose text differs from the source only in
    letter case or accents is replaced by the credit of the source. The
    wiki records these differences: "George Pérez (credited as George
    Perez)" (Creator Names), the text of a signature "including
    capitalization" (Creator Images), "Do not capitalize [...] credit
    clarifications" (Formatting Documentation).
    """
    source = _empty(changeset, any_added_story)
    target = _empty(changeset, any_added_story)
    credit = dict(_credit_values(next(parts.numbers), parts),
                  **{field: copied})
    StoryCreditRevision.objects.create(changeset=changeset,
                                       story_revision=source, **credit)
    old = StoryCreditRevision.objects.create(
      changeset=changeset, story_revision=target,
      **dict(credit, **SOURCED_BLANK, **{field: mine}))

    _post(client, target, source, _form(True))

    new = target.story_credit_revisions.get()
    assert new.id != old.id
    assert getattr(new, field) == copied


def _german_target(changeset, base, german):
    """Return a new sequence revision in the change in a German issue."""
    series = Series.objects.get(id=base.issue.series_id)
    series.pk = None
    series.language = german
    series.save()
    issue = Issue.objects.get(id=base.issue_id)
    issue.pk = None
    issue.series = series
    issue.number = '2'
    issue.save()
    target = _empty(changeset, base)
    target.issue = issue
    target.save()
    return target


@pytest.mark.django_db
def test_copy_to_another_language_runs_the_same_statements(
      client, changeset, parts, any_added_story, any_language):
    """
    A copy to a German sequence runs as many statements for 50 characters
    and groups as for one, each time it is sent; it holds the German
    names of the characters and of their groups, and of the groups. A
    character or a group with no German name is not copied.
    """
    german = Language.objects.create(code='XZG', name='Test German')
    first, second = [], []
    start = 0
    for n in (WARM_UP,) + SIZES:
        numbers = range(start, start + n)
        start += n
        source = _empty(changeset, any_added_story)
        for number in numbers:
            spider, team = translated_pairs(number, any_language, german)
            appearance = StoryCharacterRevision.objects.create(
              changeset=changeset, story_revision=source, character=spider,
              universe=parts.universes[0], role=parts.role, notes='')
            appearance.group_name.add(team)
            StoryGroupRevision.objects.create(
              changeset=changeset, story_revision=source, group_name=team,
              universe=parts.universes[1], notes='')
        StoryCharacterRevision.objects.create(
          changeset=changeset, story_revision=source, notes='',
          character=new(Character, 'Lone %d' % n,
                        any_language).official_name())
        StoryGroupRevision.objects.create(
          changeset=changeset, story_revision=source, notes='',
          group_name=new(Group, 'Alone %d' % n, any_language).official_name())
        target = _german_target(changeset, any_added_story, german)
        expected = sorted(('Spinne %d' % number, ['Mannschaft %d' % number])
                          for number in numbers)
        for counts in (first, second):
            _, count = _statements(lambda: _post(
              client, target, source,
              {'copy_select': 'Copy', 'field_to_copy': ['characters']}))
            assert copied_characters(target) == expected
            assert sorted(group.group_name.name for group
                          in target.story_group_revisions.all()) == sorted(
              'Mannschaft %d' % number for number in numbers)
            counts.append(count)

    assert first[1:] == [first[1]] * len(SIZES)
    assert second[1:] == [second[1]] * len(SIZES)


# 507 characters: the real sequence 4514303 (English) has 507 and was
# reprinted in the French sequence 4598854, the largest copy to another
# language in the catalog
KEPT_SIZES = (1, 10, 507)


def _kept_in_another_language(client, changeset, base, start, n, parts,
                              language, german):
    """
    Copy with keep, twice, a sequence with n characters in a group and n
    groups that have German names, one more of each whose German names
    the German target holds already, and a character and a group with no
    German name. Check after each copy that the target holds its own
    items, its text and the German copy of the others; return the
    statements of the two copies.
    """
    numbers = range(start, start + n)
    source = _empty(changeset, base)
    target = _german_target(changeset, base, german)
    target.characters = 'Some Hero'
    target.save()
    for number in list(numbers) + [start + n]:
        spider, team = translated_pairs(number, language, german)
        appearance = StoryCharacterRevision.objects.create(
          changeset=changeset, story_revision=source, character=spider,
          universe=parts.universes[0], role=parts.role, notes='')
        appearance.group_name.add(team)
        StoryGroupRevision.objects.create(
          changeset=changeset, story_revision=source, group_name=team,
          universe=parts.universes[1], notes='')
    # the target holds the German character and group of the last number
    StoryCharacterRevision.objects.create(
      changeset=changeset, story_revision=target, notes='',
      character=Character.objects.get(
        name='Spinne %d' % (start + n)).official_name(),
      universe=parts.universes[0])
    StoryGroupRevision.objects.create(
      changeset=changeset, story_revision=target, notes='',
      group_name=Group.objects.get(
        name='Mannschaft %d' % (start + n)).official_name(),
      universe=parts.universes[1])
    StoryCharacterRevision.objects.create(
      changeset=changeset, story_revision=source, notes='',
      character=new(Character, 'Lone %d' % start, language).official_name())
    StoryGroupRevision.objects.create(
      changeset=changeset, story_revision=source, notes='',
      group_name=new(Group, 'Alone %d' % start, language).official_name())
    expected = sorted([('Spinne %d' % (start + n), [])] + [
      ('Spinne %d' % number, ['Mannschaft %d' % number])
      for number in numbers])
    counts = []
    for _ in range(2):
        # Django logs at most 9000 statements of a connection: each copy
        # starts with an empty log, so earlier copies do not fill it
        reset_queries()
        _, count = _statements(lambda: _post(
          client, target, source,
          {'copy_select': 'Copy', 'field_to_copy': ['characters'],
           'keep_characters': 'on'}))
        counts.append(count)
        assert copied_characters(target) == expected
        assert sorted(group.group_name.name for group
                      in target.story_group_revisions.all()) == sorted(
          'Mannschaft %d' % number for number in range(start, start + n + 1))
        assert StoryRevision.objects.get(id=target.id).characters == \
            'Some Hero'
    return counts


@pytest.mark.django_db
def test_copy_with_keep_to_another_language_runs_the_same_statements(
      client, changeset, parts, any_added_story, any_language):
    """
    A copy with keep to a German sequence runs as many statements for 507
    characters and groups as for 10 or one, the first time and when it is
    sent again: the queries of a request stay few and constant in the items
    (speed rule). The characters and groups whose German names the target
    holds stay once, with the text of the characters; the others are added
    with their German names; one with no German name is not copied.
    """
    german = Language.objects.create(code='XZG', name='Test German')
    counts = []
    start = 0
    for n in (WARM_UP,) + KEPT_SIZES:
        counts.append(_kept_in_another_language(
          client, changeset, any_added_story, start, n, parts, any_language,
          german))
        start += n + 1

    assert counts[1:] == [counts[1]] * len(KEPT_SIZES)


def _replaced_in_the_same_language(client, changeset, base, n, parts):
    """
    Copy with the qualifiers one credit, character and group into a
    sequence with, of each kind, n changes of existing items, n added items
    and one deleted item. Check that the added items are gone, that the
    changes and the deleted item are marked deleted and that the copy is
    there; return the statements of the copy.
    """
    source, _ = _revision_sequence(changeset, base, 1, parts, ALL)
    target, ids = _unmatched(changeset, base, n, parts)

    _, count = _statements(lambda: _post(client, target, source,
                                         _form(True)))

    for model, (changes, added, deleted) in zip(MODELS, ids):
        rows = dict(model.objects.filter(story_revision=target)
                    .values_list('id', 'deleted'))
        assert {id: rows.get(id) for id in changes + added + deleted} == \
            dict([(id, True) for id in changes + deleted] +
                 [(id, None) for id in added])
    assert [(sum(not deleted for _, deleted in rows),
             sum(deleted for _, deleted in rows))
            for rows in _rows(target)] == [(1, n + 1)] * 3
    return count


def _replaced_in_another_language(client, changeset, base, n, parts,
                                  language, german):
    """
    Copy one character in a group and one group, with German names, into
    a German sequence with n added characters, each with a group name, and
    n added groups. Check that the added items are gone and that the
    German copy is there; return the statements of the copy.
    """
    target = _german_target(changeset, base, german)
    number = next(parts.numbers)
    lone = new(Character, 'Einzeln %d' % number, german).official_name()
    alone = new(Group, 'Allein %d' % number, german).official_name()
    for _ in range(n):
        appearance = StoryCharacterRevision.objects.create(
          changeset=changeset, story_revision=target, character=lone,
          notes='')
        appearance.group_name.add(alone)
        StoryGroupRevision.objects.create(
          changeset=changeset, story_revision=target, group_name=alone,
          notes='')
    added = [list(model.objects.filter(story_revision=target)
                  .values_list('id', flat=True)) for model in MODELS[1:]]
    source = _empty(changeset, base)
    spider, team = translated_pairs(number, language, german)
    appearance = StoryCharacterRevision.objects.create(
      changeset=changeset, story_revision=source, character=spider,
      universe=parts.universes[0], role=parts.role, notes='')
    appearance.group_name.add(team)
    StoryGroupRevision.objects.create(
      changeset=changeset, story_revision=source, group_name=team,
      universe=parts.universes[1], notes='')

    _, count = _statements(lambda: _post(
      client, target, source,
      {'copy_select': 'Copy', 'field_to_copy': ['characters']}))

    assert [len(ids) for ids in added] == [n, n]
    assert [model.objects.filter(id__in=ids).count()
            for model, ids in zip(MODELS[1:], added)] == [0, 0]
    assert copied_characters(target) == [
      ('Spinne %d' % number, ['Mannschaft %d' % number])]
    assert [group.group_name.name for group
            in target.story_group_revisions.all()] == [
      'Mannschaft %d' % number]
    return count


@pytest.mark.django_db
@pytest.mark.parametrize('same_language', [True, False],
                         ids=['same language', 'another language'])
def test_removing_over_a_hundred_added_items_runs_the_same_statements(
      same_language, client, changeset, parts, any_added_story,
      any_language):
    """
    A copy that removes 150 added items of each kind runs as many
    statements as one that removes one added item of each kind, in the
    same language and to another language: remove_uncopied removes them
    "with one statement for each kind of removal" (its docstring), and the
    queries of a request stay few and constant in the items (speed rule).
    150 is more than the 100 ids that delete() of Django deletes with one
    statement.
    """
    german = Language.objects.create(code='XZG', name='Test German')
    counts = []
    for n in (WARM_UP, 1, REMOVED):
        if same_language:
            counts.append(_replaced_in_the_same_language(
              client, changeset, any_added_story, n, parts))
        else:
            counts.append(_replaced_in_another_language(
              client, changeset, any_added_story, n, parts, any_language,
              german))

    assert counts[1:] == [counts[1]] * 2


@pytest.mark.django_db
def test_removed_added_characters_leave_no_links_or_order_places(
      client, changeset, parts, any_added_story):
    """
    The added characters that a copy removes leave no link to a group or
    to a group name and no place in a character order of the sequence, as
    when delete() removed them with their links. The changes of existing
    characters, marked deleted, keep their places, and the character order
    stays.
    """
    target, (_, (changes, added, _), _) = _unmatched(
      changeset, any_added_story, 2, parts)
    order = CharacterOrderRevision.objects.create(
      changeset=changeset, story_revision=target,
      type=CharacterOrderType.objects.get_or_create(name='Test order')[0])
    for code, id in enumerate(changes + added):
        CharacterThroughOrderRevision.objects.create(
          order=order, story_character_id=id, order_code=code)
    links = (StoryCharacterRevision.group.through,
             StoryCharacterRevision.group_name.through)
    assert [link.objects.filter(storycharacterrevision_id__in=added)
            .count() for link in links] == [2, 2]
    source, _ = _revision_sequence(changeset, any_added_story, 1, parts,
                                   ALL)

    _post(client, target, source, _form(True))

    assert not StoryCharacterRevision.objects.filter(id__in=added).exists()
    assert [link.objects.filter(storycharacterrevision_id__in=added)
            .count() for link in links] == [0, 0]
    assert sorted(CharacterThroughOrderRevision.objects.filter(order=order)
                  .values_list('story_character_id', flat=True)) == \
        sorted(changes)
    assert list(StoryCharacterRevision.objects.filter(id__in=changes)
                .values_list('deleted', flat=True)) == [True, True]
    assert CharacterOrderRevision.objects.filter(id=order.id).exists()
