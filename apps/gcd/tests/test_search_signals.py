"""The search index is updated in the background, after the commit."""

from unittest import mock

import pytest

from django.apps import apps
from django.db import transaction
from haystack import connection_router, connections

from apps.gcd import search_signals
from apps.gcd.models import School


@pytest.fixture
def queue():
    queue = mock.Mock()
    with mock.patch.object(search_signals, 'get_queue',
                           return_value=queue) as get_queue:
        queue.get_queue = get_queue
        yield queue


@pytest.fixture
def processor():
    """A processor of the test's own, the only one on the model signals.

    With search on, settings_dev.py makes the app-wide haystack processor
    an RQueueSignalProcessor too, so each save would queue a second job.
    It is off for the test and on again after it.
    """
    app_processor = apps.get_app_config('haystack').signal_processor
    app_processor.teardown()
    processor = search_signals.RQueueSignalProcessor(connections,
                                                     connection_router)
    yield processor
    processor.teardown()
    app_processor.setup()


@pytest.fixture
def backend():
    """The search backend, and no closing of the test's db connection."""
    backend = mock.Mock()
    with mock.patch.object(search_signals, 'connection'), \
         mock.patch('haystack.indexes.SearchIndex.get_backend',
                    return_value=backend):
        yield backend


@pytest.mark.parametrize('identifier, expected', [
    ('gcd.issue.23', ('gcd.issue', '23')),
    ('app.model.127.0.0.1', ('app.model', '127.0.0.1')),
    ('gcd.issue', (None, None)),
    ('', (None, None)),
])
def test_split_obj_identifier(identifier, expected):
    assert search_signals.split_obj_identifier(identifier) == expected


def test_saving_queues_the_update_after_the_commit(
        db, queue, processor, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        school = School.objects.create(school_name='Kubert School')
        queue.enqueue.assert_not_called()

    assert len(callbacks) == 1
    queue.get_queue.assert_called_once_with(search_signals.QUEUE_NAME)
    queue.enqueue.assert_called_once_with(search_signals.index_update_obj,
                                          'gcd.school.%d' % school.id)


def test_deleting_queues_the_removal_after_the_commit(
        db, queue, processor, django_capture_on_commit_callbacks):
    school = School.objects.create(school_name='Kubert School')
    school_id = school.id
    with django_capture_on_commit_callbacks(execute=True):
        school.delete()
        queue.enqueue.assert_not_called()

    queue.enqueue.assert_called_once_with(search_signals.index_delete_obj,
                                          'gcd.school.%d' % school_id)


def test_a_rolled_back_save_queues_nothing(
        db, queue, processor, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(RuntimeError):
            with transaction.atomic():
                School.objects.create(school_name='Kubert School')
                raise RuntimeError

    assert callbacks == []
    queue.enqueue.assert_not_called()


def test_linked_change_queues_the_job_after_the_commit(
        db, queue, processor, django_capture_on_commit_callbacks):
    # Any indexed object: the receiver only queues its identifier.
    school = School.objects.create(school_name='Kubert School')
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        search_signals.linked_data_changed.send(sender=School,
                                                instance=school)
        queue.enqueue.assert_not_called()

    assert len(callbacks) == 1
    queue.enqueue.assert_called_once_with(search_signals.index_update_linked,
                                          'gcd.school.%d' % school.id)


def test_a_rolled_back_linked_change_queues_nothing(
        db, queue, processor, django_capture_on_commit_callbacks):
    school = School.objects.create(school_name='Kubert School')
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(RuntimeError):
            with transaction.atomic():
                search_signals.linked_data_changed.send(sender=School,
                                                        instance=school)
                raise RuntimeError

    assert callbacks == []
    queue.enqueue.assert_not_called()


def test_teardown_disconnects_the_signals(
        db, queue, processor, django_capture_on_commit_callbacks):
    processor.teardown()
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        School.objects.create(school_name='Kubert School')

    assert callbacks == []
    queue.enqueue.assert_not_called()


def test_update_job_indexes_the_object(db, backend):
    school = School.objects.create(school_name='Kubert School')

    search_signals.index_update_obj('gcd.school.%d' % school.id)

    backend.update.assert_called_once()
    index, objects = backend.update.call_args.args
    assert index.get_model() is School
    assert objects == [school]


@pytest.mark.parametrize('identifier', [
    'gcd.school.0',            # no longer in the database
    'gcd.nosuchmodel.1',       # unknown model
    'gcd.storytype.1',         # model without a search index
    'nonsense',
])
def test_update_job_skips_what_it_cannot_index(db, backend, identifier):
    search_signals.index_update_obj(identifier)

    backend.update.assert_not_called()


def test_delete_job_removes_the_object_from_the_index(backend):
    search_signals.index_delete_obj('gcd.school.42')

    backend.remove.assert_called_once_with('gcd.school.42')


@pytest.mark.parametrize('model_path', [
    'gcd.nosuchmodel',         # unknown model
    'gcd.storytype',           # model without a search index
])
def test_batch_job_skips_what_it_cannot_index(db, backend, model_path):
    search_signals.index_update_objs(model_path, [1])

    backend.update.assert_not_called()


def test_linked_job_queues_nothing_for_a_model_without_copies(db, queue,
                                                              backend):
    school = School.objects.create(school_name='Test School')

    search_signals.index_update_linked('gcd.school.%d' % school.id)

    queue.enqueue.assert_not_called()
