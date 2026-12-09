"""Exercise Universe membership through the Issue approval transaction."""

import threading
from unittest.mock import patch

import pytest

from django.db import OperationalError, connection, connections
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Story, Universe
from apps.oi import models, states
from apps.oi.models import StoryRevision
from apps.oi.tests.test_story_arc_approval_batching import (
    _approve, _prepare, _verify, arc_setup,
)


@pytest.fixture
def universe_setup(arc_setup):
    """Supply populated Story arcs and distinguishable Universe memberships."""
    return arc_setup, [Universe.objects.create(name=name) for name in (
        'Universe A', 'Universe B', 'Universe C',
    )]


def _prepare_universes(setup, memberships):
    arc_setup, universes = setup
    change, pairs = _prepare(arc_setup, [((0,), (0,))] * len(memberships))
    for (story, revision), (before, after) in zip(pairs, memberships):
        initial = [universes[index] for index in before]
        story.universe.set(initial)
        revision.previous_revision.universe.set(initial)
        revision.universe.set([universes[index] for index in after])
    return change, pairs


def _universe_ids(owner):
    return set(owner.universe.values_list('pk', flat=True))


def _verify_universes(setup, change, pairs, memberships):
    arc_id = setup[0][-1][0].pk
    _verify(change, pairs, [{arc_id}] * len(pairs))
    for (story, revision), expected in zip(pairs, memberships):
        assert _universe_ids(story) == _universe_ids(revision) == expected


@pytest.mark.django_db
def test_universe_approval_preserves_legacy_membership_changes(universe_setup):
    """Approve unchanged, added, removed, cleared and stale public links."""
    a, b, c = universe_setup[1]
    change, pairs = _prepare_universes(universe_setup, [
        ((0,), (0,)),
        ((0,), (0, 1)),
        ((0, 1), (1,)),
        ((1,), ()),
        ((0,), (0,)),
    ])
    # Its proposed set still equals its previous version, but not the live set.
    pairs[-1][0].universe.set([c])
    manager = Story.universe.related_manager_cls
    original_set = manager.set
    setter_owners = []

    def set_universes(relation, *args, **kwargs):
        setter_owners.append(relation.instance.pk)
        return original_set(relation, *args, **kwargs)

    with patch.object(manager, 'set', set_universes):
        _approve(change)

    _verify_universes(universe_setup, change, pairs, [
        {a.pk}, {a.pk, b.pk}, {b.pk}, set(), {a.pk},
    ])
    changed_owners = {story.pk for story, _ in pairs[1:]}
    assert changed_owners <= set(setter_owners)
    if connection.vendor == 'mysql' and (
            connection.isolation_level == 'read committed'):
        assert set(setter_owners) == changed_owners


@pytest.mark.django_db
def test_approval_batches_universe_reads_for_unchanged_sets(universe_setup):
    """Two through-table reads suffice for six populated, unchanged sets."""
    if connection.vendor != 'mysql':
        pytest.skip('Only MySQL uses the locking batch')
    change, pairs = _prepare_universes(universe_setup, [((0, 1), (0, 1))] * 6)
    with CaptureQueriesContext(connection) as queries:
        _approve(change)

    for field in ('universe', 'story_arc'):
        through_tables = (
            getattr(Story, field).through._meta.db_table,
            getattr(StoryRevision, field).through._meta.db_table,
        )
        reads = [
            query['sql'] for query in queries
            if query['sql'].lstrip().upper().startswith('SELECT')
            and any(table in query['sql'] for table in through_tables)
        ]
        assert len(reads) == 2, reads
    expected = {universe.pk for universe in universe_setup[1][:2]}
    _verify_universes(universe_setup, change, pairs, [expected] * 6)


@pytest.mark.django_db
def test_failed_universe_set_rolls_back_approval(universe_setup):
    """A rejected Universe write rolls back the enclosing approval."""
    universe = universe_setup[1][0]
    change, pairs = _prepare_universes(universe_setup, [
        ((0,), (0,)), ((0,), ()),
    ])
    arc_a, arc_b, _ = universe_setup[0][-1]
    first_story, first_revision = pairs[0]
    first_revision.story_arc.add(arc_b)

    def fail_universe_set(*args, **kwargs):
        assert set(first_story.story_arc.values_list('pk', flat=True)) == {
            arc_a.pk, arc_b.pk,
        }
        raise RuntimeError('Universe link write failed')

    with patch.object(Story.universe.related_manager_cls, 'set',
                      side_effect=fail_universe_set):
        with pytest.raises(RuntimeError, match='Universe link write failed'):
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
        assert _universe_ids(story) == {universe.pk}
        assert set(story.story_arc.values_list('pk', flat=True)) == {arc_a.pk}
    assert set(first_revision.story_arc.values_list('pk', flat=True)) == {
        arc_a.pk, arc_b.pk,
    }


@pytest.mark.django_db(transaction=True)
def test_concurrent_edits_during_universe_batch(universe_setup):
    """The batch sees committed edits and prevents a stale comparison."""
    if connection.vendor != 'mysql':
        pytest.skip('Requires InnoDB row locks')
    a, b, c = universe_setup[1]
    change, pairs = _prepare_universes(universe_setup, [
        ((0,), (0,)), ((1,), (1,)), ((2,), (2,)),
    ])
    first_story, first_rev = pairs[0]
    second_story, second_rev = pairs[1]
    unchanged_story, unchanged_rev = pairs[2]
    live = Story.universe.through.objects
    proposed = StoryRevision.universe.through.objects
    before_batch, proceed = threading.Event(), threading.Event()
    compared, finish = threading.Event(), threading.Event()
    errors = []
    batch_class = models._StoryRelationApprovalBatch
    original_flush = batch_class.flush

    def pause_at_batch(batch):
        if len(batch.pending) >= 2 and not before_batch.is_set():
            before_batch.set()
            if not proceed.wait(15):
                raise AssertionError('Timed out waiting for through-row edits')
            result = original_flush(batch)
            compared.set()
            if not finish.wait(15):
                raise AssertionError('Timed out waiting for lock checks')
            return result
        return original_flush(batch)

    def run_approval():
        try:
            _approve(change)
        except Exception as error:
            errors.append(error)
        finally:
            connections.close_all()

    with patch.object(batch_class, 'flush', pause_at_batch):
        worker = threading.Thread(target=run_approval)
        worker.start()
        try:
            assert before_batch.wait(10), errors
            with connection.cursor() as cursor:
                cursor.execute('SELECT @@innodb_lock_wait_timeout')
                timeout = cursor.fetchone()[0]
                cursor.execute('SET SESSION innodb_lock_wait_timeout = 1')
                try:
                    # Deletes alone do not take the parent-row FK lock.
                    # Commit one on each side before the batch reads either.
                    live.filter(story=first_story, universe=a).delete()
                    proposed.filter(storyrevision=second_rev,
                                    universe=b).delete()
                    proceed.set()
                    assert compared.wait(10), errors

                    # Missing links are protected by the owner rows. The
                    # unchanged links are protected by the through-row locks.
                    for edit in (
                            lambda: live.create(story=second_story,
                                                universe=c),
                            lambda: proposed.create(storyrevision=first_rev,
                                                    universe=c),
                            lambda: live.filter(story=unchanged_story,
                                                universe=c).delete(),
                            lambda: proposed.filter(
                                storyrevision=unchanged_rev,
                                universe=c).delete()):
                        with pytest.raises(OperationalError) as error:
                            edit()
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
    _verify_universes(universe_setup, change, pairs, [
        {a.pk}, set(), {c.pk},
    ])
    live.create(story=second_story, universe=c)
    proposed.create(storyrevision=first_rev, universe=c)
    assert _universe_ids(second_story) == {c.pk}
    assert _universe_ids(first_rev) == {a.pk, c.pk}
