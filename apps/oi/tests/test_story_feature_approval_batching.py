"""Exercise the three Story feature link sets through Issue approval."""

import threading
from unittest.mock import patch

import pytest

from django.db import OperationalError, connection, connections
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Feature, FeatureLogo, FeatureNameDetail,
                             FeatureType, Story)
from apps.oi import models, states
from apps.oi.models import StoryRevision
from apps.oi.tests.test_story_arc_approval_batching import (
    _approve, _prepare, _verify, arc_setup,
)


FEATURE_LINKS = ('feature_object', 'feature_name', 'feature_logo')
UNCHANGED = ((0,), (0,))


@pytest.fixture
def feature_setup(arc_setup):
    """Supply matching feature objects, names and logos, plus Story arcs."""
    feature_type = FeatureType.objects.create(name='Approval test feature')
    language = arc_setup[0].series.language
    choices = {field: [] for field in FEATURE_LINKS}
    for name in ('Feature A', 'Feature B', 'Feature C'):
        feature = Feature.objects.create(name=name, sort_name=name,
                                         language=language,
                                         feature_type=feature_type)
        detail = FeatureNameDetail.objects.create(feature=feature, name=name,
                                                   sort_name=name)
        logo = FeatureLogo.objects.create(name=name, sort_name=name)
        logo.feature.add(feature)
        logo.feature_name.add(detail)
        for field, target in zip(FEATURE_LINKS, (feature, detail, logo)):
            choices[field].append(target)
    return arc_setup, choices


def _prepare_features(setup, cases):
    arc_setup, choices = setup
    change, pairs = _prepare(arc_setup, [UNCHANGED] * len(cases))
    for (story, revision), case in zip(pairs, cases):
        for field, targets in choices.items():
            before, after = case.get(field, UNCHANGED)
            initial = [targets[index] for index in before]
            getattr(story, field).set(initial)
            getattr(revision.previous_revision, field).set(initial)
            getattr(revision, field).set([targets[index] for index in after])
    return change, pairs


def _ids(owner, field):
    return set(getattr(owner, field).values_list('pk', flat=True))


def _verify_features(setup, change, pairs, cases):
    arc_setup, choices = setup
    _verify(change, pairs, [{arc_setup[-1][0].pk}] * len(pairs))
    for (story, revision), case in zip(pairs, cases):
        for field, targets in choices.items():
            _, after = case.get(field, UNCHANGED)
            expected = {targets[index].pk for index in after}
            assert _ids(story, field) == _ids(revision, field) == expected


def _batch_supported():
    return (connection.vendor == 'mysql' and
            connection.isolation_level == 'read committed')


@pytest.mark.django_db
@pytest.mark.parametrize('field', FEATURE_LINKS)
def test_feature_approval_keeps_setter_for_real_changes(feature_setup, field):
    """Only differences call the setter, including stale public links."""
    cases = [{field: membership} for membership in (
        UNCHANGED, ((0,), (0, 1)), ((0, 1), (1,)), ((1,), ()), UNCHANGED,
    )]
    change, pairs = _prepare_features(feature_setup, cases)
    getattr(pairs[-1][0], field).set([feature_setup[1][field][2]])
    manager = getattr(Story, field).related_manager_cls
    original_set = manager.set
    setter_owners = []

    def set_links(relation, *args, **kwargs):
        setter_owners.append(relation.instance.pk)
        return original_set(relation, *args, **kwargs)

    with patch.object(manager, 'set', set_links):
        _approve(change)

    _verify_features(feature_setup, change, pairs, cases)
    changed = {story.pk for story, _ in pairs[1:]}
    assert changed <= set(setter_owners)
    if _batch_supported():
        assert set(setter_owners) == changed


@pytest.mark.django_db
def test_approval_batches_story_feature_reads(feature_setup):
    """Six fully populated sequences need two reads per relationship."""
    if not _batch_supported():
        pytest.skip('Requires MySQL READ COMMITTED')
    cases = [dict.fromkeys(FEATURE_LINKS, ((0, 1), (0, 1)))] * 6
    change, pairs = _prepare_features(feature_setup, cases)
    with CaptureQueriesContext(connection) as queries:
        _approve(change)
    for field in FEATURE_LINKS + ('story_arc',):
        tables = [getattr(model, field).through._meta.db_table
                  for model in (Story, StoryRevision)]
        reads = [entry['sql'] for entry in queries
                 if entry['sql'].lstrip().upper().startswith('SELECT')
                 and any(table in entry['sql'] for table in tables)]
        assert len(reads) == 2, (field, reads)
    _verify_features(feature_setup, change, pairs, cases)


@pytest.mark.django_db
def test_failed_feature_logo_set_rolls_back_earlier_link_writes(feature_setup):
    """A failing later setter rolls back feature-object writes and approval."""
    if not _batch_supported():
        pytest.skip('Requires MySQL READ COMMITTED batch order')
    change, pairs = _prepare_features(feature_setup, [
        {'feature_object': ((0,), (0, 1))},
        {'feature_logo': ((0,), ())},
    ])
    first_story, first_revision = pairs[0]
    choices = feature_setup[1]
    wanted_objects = {value.pk for value in choices['feature_object'][:2]}

    def reject_logo(*args, **kwargs):
        assert _ids(first_story, 'feature_object') == wanted_objects
        raise RuntimeError('Feature logo setter failed')

    with patch.object(Story.feature_logo.related_manager_cls, 'set',
                      side_effect=reject_logo):
        with pytest.raises(RuntimeError, match='Feature logo setter failed'):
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
        for field, targets in choices.items():
            assert _ids(story, field) == {targets[0].pk}
    assert _ids(first_revision, 'feature_object') == wanted_objects
    assert _ids(pairs[1][1], 'feature_logo') == set()


def _through(model, field):
    relation = model._meta.get_field(field)
    return (relation.remote_field.through.objects,
            relation.m2m_field_name(),
            relation.m2m_reverse_field_name())


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('field', FEATURE_LINKS)
def test_concurrent_feature_link_edits_are_serialized(feature_setup, field):
    """Compare freshly committed edits, then protect both owner/link tables."""
    if not _batch_supported():
        pytest.skip('Requires MySQL READ COMMITTED and InnoDB row locks')
    cases = [{field: membership} for membership in (
        UNCHANGED, ((1,), (1,)), ((2,), (2,)),
    )]
    change, pairs = _prepare_features(feature_setup, cases)
    a, b, c = feature_setup[1][field]
    first_story, first_revision = pairs[0]
    second_story, second_revision = pairs[1]
    unchanged_story, unchanged_revision = pairs[2]
    live, live_fk, live_target = _through(Story, field)
    draft, draft_fk, draft_target = _through(StoryRevision, field)
    live_remove = {live_fk: first_story, live_target: a}
    draft_remove = {draft_fk: second_revision, draft_target: b}
    live_insert = {live_fk: second_story, live_target: c}
    draft_insert = {draft_fk: first_revision, draft_target: c}
    live_unchanged = {live_fk: unchanged_story, live_target: c}
    draft_unchanged = {draft_fk: unchanged_revision, draft_target: c}

    before_batch, proceed = threading.Event(), threading.Event()
    compared, finish = threading.Event(), threading.Event()
    errors = []
    batch_class = models._StoryRelationApprovalBatch
    original_flush = batch_class.flush

    def pause_at_batch(batch):
        if len(batch.pending) < 2 or before_batch.is_set():
            return original_flush(batch)
        before_batch.set()
        assert proceed.wait(15), 'Timed out waiting for concurrent edits'
        result = original_flush(batch)
        compared.set()
        assert finish.wait(15), 'Timed out waiting for lock checks'
        return result

    def approve_in_worker():
        try:
            _approve(change)
        except Exception as error:
            errors.append(error)
        finally:
            connections.close_all()

    with patch.object(batch_class, 'flush', pause_at_batch):
        worker = threading.Thread(target=approve_in_worker)
        worker.start()
        try:
            assert before_batch.wait(10), errors
            with connection.cursor() as cursor:
                cursor.execute('SELECT @@innodb_lock_wait_timeout')
                timeout = cursor.fetchone()[0]
                cursor.execute('SET SESSION innodb_lock_wait_timeout = 1')
                try:
                    # Deletions alone do not need the parent-row FK lock.
                    assert live.filter(**live_remove).delete()[0] == 1
                    assert draft.filter(**draft_remove).delete()[0] == 1
                    proceed.set()
                    assert compared.wait(10), errors
                    # Inserts meet owner locks even with no matching link.
                    # Deletes meet through-row locks on unchanged links.
                    for edit in (
                            lambda: live.create(**live_insert),
                            lambda: draft.create(**draft_insert),
                            lambda: live.filter(**live_unchanged).delete(),
                            lambda: draft.filter(**draft_unchanged).delete()):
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
    cases[1] = {field: ((1,), ())}
    _verify_features(feature_setup, change, pairs, cases)
    live.create(**live_insert)
    draft.create(**draft_insert)
    assert _ids(second_story, field) == {c.pk}
    assert _ids(first_revision, field) == {a.pk, c.pk}
