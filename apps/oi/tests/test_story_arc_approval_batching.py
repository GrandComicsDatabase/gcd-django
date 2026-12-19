"""Exercise Story arc membership through the actual approval transaction."""

import threading
from unittest.mock import patch

import pytest

from django.contrib.auth.models import User
from django.db import OperationalError, connection, connections, transaction
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Story, StoryArc, StoryType, STORY_TYPES
from apps.indexer.models import Indexer
from apps.oi import models, states
from apps.oi.models import (Changeset, CTYPES, IssueRevision, RevisionLock,
                            StoryRevision)


@pytest.fixture
def arc_setup(any_added_issue, any_indexer, any_country):
    """Return the existing Issue, two contributors and reference records."""
    any_indexer.indexer.imps = 5000
    any_indexer.indexer.save(update_fields=['imps'])
    editor = User.objects.create_user('arc-editor')
    Indexer.objects.create(user=editor, country=any_country, imps=5000)
    comic, _ = StoryType.objects.get_or_create(
        pk=STORY_TYPES['comic story'],
        defaults={'name': 'comic story', 'sort_code': 19})
    arcs = [
        StoryArc.objects.create(name=name, sort_name=name,
                                language=any_added_issue.series.language)
        for name in ('Arc A', 'Arc B', 'Arc C')
    ]
    return any_added_issue, any_indexer, editor, comic, arcs


def _prepare(setup, memberships):
    """Create existing Stories and ordinary Issue edits for them."""
    issue, indexer, editor, comic, arcs = setup
    approved = Changeset.objects.create(
        state=states.APPROVED, indexer=indexer, approver=editor,
        change_type=CTYPES['issue'])
    change = Changeset.objects.create(
        state=states.REVIEWING, indexer=indexer, approver=editor,
        change_type=CTYPES['issue'])
    offset = issue.story_set.count()
    IssueRevision.clone(issue, change)
    RevisionLock.objects.create(changeset=change, locked_object=issue)
    pairs = []
    for number, (before, after) in enumerate(memberships, offset + 1):
        baseline = StoryRevision.objects.create(
            changeset=approved, issue=issue, type=comic,
            sequence_number=number, page_count=1, notes='Before approval.')
        baseline.story_arc.add(*(arcs[index] for index in before))
        baseline.commit_to_display()
        story = baseline.story
        revision = StoryRevision.clone(story, change)
        revision.story_arc.set([arcs[index] for index in after])
        revision.notes = 'New notes.'
        revision.save(update_fields=['notes'])
        RevisionLock.objects.create(changeset=change, locked_object=story)
        pairs.append((story, revision))
    return change, pairs


def _approve(change):
    """Take the request's Changeset lock and commit as its editor."""
    with transaction.atomic():
        Changeset.objects.select_for_update().get(pk=change.pk).approve(
            notes='Verified Story arc links.')


def _members(owner):
    return set(owner.story_arc.values_list('pk', flat=True))


def _require_batch_isolation():
    if (connection.vendor != 'mysql' or
            connection.isolation_level != 'read committed'):
        pytest.skip('Approval batching requires MySQL READ COMMITTED')


def _verify(change, pairs, expected):
    change.refresh_from_db()
    assert change.state == states.APPROVED
    assert not change.revision_locks.exists()
    assert change.issuerevisions.get().committed is True
    assert list(change.comments.values_list('new_state', 'text')) == [
        (states.APPROVED, 'Verified Story arc links.')]
    for (story, revision), arc_ids in zip(pairs, expected):
        story.refresh_from_db()
        revision.refresh_from_db()
        assert revision.committed is True
        assert story.notes == 'New notes.'
        assert _members(story) == _members(revision) == arc_ids


@pytest.mark.django_db
def test_story_arc_approval_preserves_legacy_membership_changes(arc_setup):
    """Mixed unchanged, add, remove, clear and stale-live cases agree."""
    a, b, c = arc_setup[-1]
    change, pairs = _prepare(arc_setup, [
        ((0,), (0,)),
        ((0,), (0, 1)),
        ((0, 1), (1,)),
        ((1,), ()),
        ((0,), (0,)),
    ])
    # The last revision matches the previous revision, not the live Story.
    pairs[-1][0].story_arc.set([c])
    manager = Story.story_arc.related_manager_cls
    original_set = manager.set
    setter_owners = []

    def set_arcs(relation, *args, **kwargs):
        setter_owners.append(relation.instance.pk)
        return original_set(relation, *args, **kwargs)

    with patch.object(manager, 'set', set_arcs):
        _approve(change)

    _verify(change, pairs, [{a.pk}, {a.pk, b.pk}, {b.pk}, set(), {a.pk}])
    assert set(pair[0].pk for pair in pairs[1:]) <= set(setter_owners)


@pytest.mark.django_db
def test_approval_batches_arc_reads_for_unchanged_populated_sets(arc_setup):
    """Through-table SELECTs stay bounded across a multi-Story approval."""
    _require_batch_isolation()
    change, pairs = _prepare(arc_setup, [((0, 1), (0, 1))] * 6)
    with CaptureQueriesContext(connection) as queries:
        _approve(change)

    through_tables = (Story.story_arc.through._meta.db_table,
                      StoryRevision.story_arc.through._meta.db_table)
    reads = [
        query['sql'] for query in queries
        if query['sql'].lstrip().upper().startswith('SELECT')
        and any(table in query['sql'] for table in through_tables)
    ]
    assert len(reads) == 2, reads
    expected = set(arc.pk for arc in arc_setup[-1][:2])
    _verify(change, pairs, [expected] * 6)


@pytest.mark.django_db
def test_failed_story_arc_set_rolls_back_approval(arc_setup):
    """A setter failure also rolls back earlier Story and revision saves."""
    a = arc_setup[-1][0]
    change, pairs = _prepare(arc_setup, [((0,), (0,)), ((0,), ())])
    with patch.object(Story.story_arc.related_manager_cls, 'set',
                      side_effect=RuntimeError('Story arc write failed')):
        with pytest.raises(RuntimeError, match='Story arc write failed'):
            _approve(change)

    change.refresh_from_db()
    assert change.state == states.REVIEWING
    assert change.revision_locks.count() == 3
    assert not change.comments.exists()
    for story, revision in pairs:
        story.refresh_from_db()
        revision.refresh_from_db()
        assert story.notes == 'Before approval.'
        assert revision.committed is None
        assert _members(story) == {a.pk}


@pytest.mark.django_db(transaction=True)
def test_concurrent_membership_edits_during_arc_batch(arc_setup):
    """Current through rows are reread, and FK inserts wait on owners."""
    _require_batch_isolation()
    a, b, c = arc_setup[-1]
    change, pairs = _prepare(arc_setup, [
        ((0,), (0,)), ((1,), (1,)), ((2,), (2,))])
    first_story, first_rev = pairs[0]
    second_story, second_rev = pairs[1]
    unchanged_story, unchanged_rev = pairs[2]
    before_batch, proceed = threading.Event(), threading.Event()
    compared, finish = threading.Event(), threading.Event()
    errors = []
    original_flush = models._StoryRelationApprovalBatch.flush

    def pause_at_batch(batch):
        if len(batch.pending) >= 2 and not before_batch.is_set():
            before_batch.set()
            if not proceed.wait(15):
                raise AssertionError('Timed out waiting for through-row edits')
            result = original_flush(batch)
            compared.set()
            if not finish.wait(15):
                raise AssertionError('Timed out waiting for insert checks')
            return result
        return original_flush(batch)

    def run_approval():
        try:
            _approve(change)
        except Exception as error:
            errors.append(error)
        finally:
            connections.close_all()

    with patch.object(models._StoryRelationApprovalBatch, 'flush',
                      pause_at_batch):
        worker = threading.Thread(target=run_approval)
        worker.start()
        try:
            assert before_batch.wait(10), errors
            # Removing a child row does not need the parent-row FK lock.
            # These changes must be visible to the subsequent comparison.
            Story.story_arc.through.objects.filter(
                story_id=first_story.pk, storyarc_id=a.pk).delete()
            StoryRevision.story_arc.through.objects.filter(
                storyrevision_id=second_rev.pk, storyarc_id=b.pk).delete()
            proceed.set()
            assert compared.wait(10), errors

            # A new link on either side checks its owner's FK, so it must
            # wait until approval commits rather than invalidating parity.
            with connection.cursor() as cursor:
                cursor.execute('SELECT @@innodb_lock_wait_timeout')
                timeout = cursor.fetchone()[0]
                cursor.execute('SET SESSION innodb_lock_wait_timeout = 1')
                try:
                    for table, owner in (
                            (Story.story_arc.through, {'story': second_story}),
                            (StoryRevision.story_arc.through,
                             {'storyrevision': first_rev})):
                        with pytest.raises(OperationalError) as error:
                            table.objects.create(storyarc=c, **owner)
                        assert error.value.args[0] == 1205
                    for members in (
                            Story.story_arc.through.objects.filter(
                                story_id=unchanged_story.pk, storyarc_id=c.pk),
                            StoryRevision.story_arc.through.objects.filter(
                                storyrevision_id=unchanged_rev.pk,
                                storyarc_id=c.pk)):
                        with pytest.raises(OperationalError) as error:
                            members.delete()
                        assert error.value.args[0] == 1205
                finally:
                    cursor.execute('SET SESSION innodb_lock_wait_timeout = %s',
                                   [timeout])
        finally:
            proceed.set()
            finish.set()
            worker.join(20)
    assert not worker.is_alive()
    assert not errors
    _verify(change, pairs, [{a.pk}, set(), {c.pk}])
    # The same writers can acquire those locks once the approval commits.
    Story.story_arc.through.objects.create(story=second_story, storyarc=c)
    StoryRevision.story_arc.through.objects.create(
        storyrevision=first_rev, storyarc=c)
    assert _members(second_story) == {c.pk}
    assert _members(first_rev) == {a.pk, c.pk}
