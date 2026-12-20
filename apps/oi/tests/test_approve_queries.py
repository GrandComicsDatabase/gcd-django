"""
An approval commits the credits of the issue and the credits, characters
and groups of the sequences of a change without reading each of them again
by its id: those reads do not grow with the sequences. A sequence deleted
in the change still takes its credits, characters and groups with it.
"""

import re
from types import SimpleNamespace

import pytest

from django.contrib.auth.models import Group as UserGroup, User
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Character, CharacterNameDetail, Creator,
                             CreatorNameDetail, CreditType, Group,
                             GroupNameDetail, StoryType)
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (Changeset, IssueCreditRevision,
                            StoryCharacterRevision, StoryCreditRevision,
                            StoryGroupRevision, StoryRevision)
from apps.oi.tests.test_discard_queries import _review
from apps.oi.views import _do_reserve
from apps.stddata.models import Date, Script

# the tables of the revisions an approval commits without a second read
SUB_TABLES = ('oi_issue_credit_revision', 'oi_story_credit_revision',
              'oi_story_character_revision', 'oi_story_group_revision')
# a read of one row of a revision table by its id, as refresh_from_db and
# a foreign key read it
BY_ID = re.compile(r'^SELECT .* FROM `(oi_\w+_revision)` '
                   r'WHERE `\1`\.`id` = (\d+) LIMIT 21$')


@pytest.fixture
def people(any_indexer, any_country, any_language):
    """
    The indexer, an approver, and the creator, credit types, character and
    group that the issue and its sequences name: those of
    test_discard_queries.py with a group, here as a fixture imported from a
    test module is flagged by flake8 (F811) where a test names it.
    """
    for name in ('member', 'indexer', 'editor'):
        UserGroup.objects.get_or_create(name=name)
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    approver = User.objects.create_user(
      'someeditor', email='editor@example.org', is_superuser=True)
    # a full member already, so that no approval promotes him
    Indexer.objects.create(user=approver, country=any_country, imps=5000)
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    creator = Creator.objects.create(
      gcd_official_name='Some Artist', birth_date=Date.objects.create(),
      death_date=Date.objects.create())
    name = CreatorNameDetail.objects.create(
      name='Some Artist', sort_name='Artist, Some', creator=creator,
      in_script=script)
    credit_types = [CreditType.objects.get_or_create(
                      name=role, defaults={'sort_code': sort_code})[0]
                    for role, sort_code in (('script', 1), ('pencils', 2))]
    character = Character.objects.create(
      name='Some Character', sort_name='Some Character', disambiguation='',
      year_first_published=1980, language=any_language, description='',
      notes='')
    character_name = CharacterNameDetail.objects.create(
      name='Some Character', sort_name='Some Character',
      character=character, is_official_name=True)
    group = Group.objects.create(
      name='Some Group', sort_name='Some Group', disambiguation='',
      year_first_published=1980, language=any_language, description='',
      notes='')
    group_name = GroupNameDetail.objects.create(
      name='Some Group', sort_name='Some Group', group=group,
      is_official_name=True)
    return SimpleNamespace(indexer=any_indexer, approver=approver,
                           name=name, credit_types=credit_types,
                           character=character_name, group=group_name)


def _add_sequences(changeset, issue, numbers, people):
    """
    Add a sequence with two credits, a character and a group for each
    number, and a credit of the issue for each.
    """
    comic = StoryType.objects.get(name='comic story')
    issue_revision = changeset.issuerevisions.get()
    for number in numbers:
        IssueCreditRevision.objects.create(
          changeset=changeset, issue_revision=issue_revision,
          creator=people.name, credit_type=people.credit_types[0],
          credit_name='Credit %d' % number)
        story = StoryRevision.objects.create(
          changeset=changeset, issue=issue, type=comic,
          sequence_number=number, page_count=1, no_colors=True,
          no_editing=True)
        for credit_type in people.credit_types:
            StoryCreditRevision.objects.create(
              changeset=changeset, story_revision=story,
              creator=people.name, credit_type=credit_type)
        StoryCharacterRevision.objects.create(
          changeset=changeset, story_revision=story,
          character=people.character)
        StoryGroupRevision.objects.create(
          changeset=changeset, story_revision=story,
          group_name=people.group, group=people.group.group)


def _adding(issue, people, count):
    """
    A change under review that adds count sequences to the issue, and
    edits those it has.
    """
    changeset = _do_reserve(people.indexer, issue, 'issue')
    _add_sequences(changeset, issue,
                   range(issue.active_stories().count(),
                         issue.active_stories().count() + count), people)
    return _review(changeset, people.approver)


def _editing(issue, people, count):
    """
    A change under review that edits the whole issue, after an approved
    one that gave it count sequences more.
    """
    _adding(issue, people, count).approve(notes='')
    return _review(_do_reserve(people.indexer, issue, 'issue'),
                   people.approver)


def _reads_by_id(changeset):
    """
    Approve the change; return, per revision table, how many times a
    revision of the change was read again by its id.
    """
    own = {}
    for revision in changeset.revisions:
        own.setdefault(revision._meta.db_table, set()).add(revision.id)
    with CaptureQueriesContext(connection) as queries:
        changeset.approve(notes='')
    reads = {}
    for query in queries.captured_queries:
        match = BY_ID.match(query['sql'])
        if match and int(match.group(2)) in own.get(match.group(1), ()):
            reads[match.group(1)] = reads.get(match.group(1), 0) + 1
    return reads


@pytest.mark.django_db
@pytest.mark.parametrize('change', [_adding, _editing])
def test_approve_reads_credits_characters_and_groups_once(
      any_added_issue, people, change):
    """
    The approval of a change of 2 sequences, then of a larger one of the
    same issue, with 5 sequences more, added or edited: the credits of the
    issue and the credits, characters and groups of the sequences of the
    change are not read again one by one.
    """
    small = _reads_by_id(change(any_added_issue, people, 2))
    large = _reads_by_id(change(any_added_issue, people, 5))

    for table in SUB_TABLES:
        assert large.get(table, 0) == small.get(table, 0), (small, large)


@pytest.mark.django_db
def test_approve_deletes_the_credits_of_a_deleted_sequence(
      any_added_issue, people):
    """
    A sequence deleted in an edit: its credits, character and group are
    deleted with it; those of the sequence kept stay. A credit edited before
    the deletion keeps, as the record of the deletion, the values of the
    credit that was deleted, which the commit of the sequence writes back.
    A credit of the issue deleted in the same edit is deleted, the other
    one stays.
    """
    _adding(any_added_issue, people, 2).approve(notes='')
    changeset = _do_reserve(people.indexer, any_added_issue, 'issue')
    gone, kept = changeset.storyrevisions.order_by('sequence_number')
    gone.story_credit_revisions.update(is_credited=True)
    gone.toggle_deleted()
    gone_credit, kept_credit = changeset.issuecreditrevisions.order_by(
      'credit_name')
    gone_credit.deleted = True
    gone_credit.save()
    changeset = _review(changeset, people.approver)

    changeset.approve(notes='')

    assert Changeset.objects.get(id=changeset.id).state == states.APPROVED
    for story, deleted in ((gone.story, True), (kept.story, False)):
        story.refresh_from_db()
        assert story.deleted is deleted
        for rows, count in ((story.credits.all(), 2),
                            (story.appearing_characters.all(), 1),
                            (story.appearing_groups.all(), 1)):
            assert [row.deleted for row in rows] == [deleted] * count
    assert [credit.credit_name for credit in
            any_added_issue.active_credits] == [kept_credit.credit_name]
    for revision in changeset.revisions:
        assert revision.committed is True
        if getattr(revision, 'story_revision_id', None) == gone.id:
            assert revision.deleted is True
            if isinstance(revision, StoryCreditRevision):
                assert revision.is_credited is False


@pytest.mark.django_db
def test_approve_reads_a_sequence_again_before_its_commit(
      any_added_issue, people):
    """
    The other types keep their second read: a sequence with no credits,
    characters or groups, whose revision nothing else reads by its id,
    is read again once before its commit.
    """
    changeset = _do_reserve(people.indexer, any_added_issue, 'issue')
    StoryRevision.objects.create(
      changeset=changeset, issue=any_added_issue,
      type=StoryType.objects.get(name='comic story'), sequence_number=0,
      page_count=1, no_colors=True, no_editing=True)

    reads = _reads_by_id(_review(changeset, people.approver))

    assert reads.get('oi_story_revision', 0) == 1
