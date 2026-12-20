"""
The search documents of issues and stories copy data of their series and
publisher (apps/gcd/search_indexes.py: the series name in the title and
the text, the sort name, and the country, language and publisher
facets). An approved change of that data in a series or a publisher must
also reindex those documents, else a search by the new name does not find
them until a full rebuild of the index (issue #158).

The jobs of the RQ queue run at once here, as the worker would run them,
and the search backend is a mock that collects what it is sent.
"""

from unittest import mock

import pytest

from django.apps import apps
from haystack import connection_router, connections

from apps.gcd import search_signals
from apps.gcd.models import Brand, Issue, Publisher
from apps.oi.models import PublisherRevision, SeriesRevision
from apps.stddata.models import Country, Language


@pytest.fixture
def no_processor():
    """
    No search signal processor on the model signals during the test.

    With search on, settings_dev.py makes the app-wide haystack processor
    an RQueueSignalProcessor, which would queue jobs of its own. It is off
    for the test and on again after it.
    """
    app_processor = apps.get_app_config('haystack').signal_processor
    app_processor.teardown()
    yield
    app_processor.setup()


@pytest.fixture
def processor(no_processor):
    """The RQ signal processor of production, the only one of the test."""
    processor = search_signals.RQueueSignalProcessor(connections,
                                                     connection_router)
    yield processor
    processor.teardown()


@pytest.fixture
def queue():
    """An RQ queue whose jobs run at once, as the worker runs them."""
    queue = mock.Mock()
    queue.enqueue.side_effect = lambda func, *args: func(*args)
    with mock.patch.object(search_signals, 'get_queue', return_value=queue):
        yield queue


@pytest.fixture
def backend():
    """The search backend, and no closing of the test's db connection."""
    backend = mock.Mock()
    with mock.patch.object(search_signals, 'connection'), \
         mock.patch('haystack.indexes.SearchIndex.get_backend',
                    return_value=backend):
        yield backend


def indexed(backend):
    """Every object that the jobs sent to the search backend."""
    return [obj for call in backend.update.call_args_list
            for obj in call.args[1]]


def approve(revision, capture_on_commit):
    """Approve the revision and run what it queued for after the commit."""
    revision.save()
    with capture_on_commit(execute=True):
        revision.commit_to_display()


def series_edit(series, changeset):
    """A revision that edits the series, in the given changeset."""
    return SeriesRevision.clone(data_object=series, changeset=changeset)


@pytest.mark.django_db
def test_series_rename_reindexes_its_issues_and_stories(
        any_added_story, any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    issue = any_added_story.issue
    series = issue.series
    deleted_issue = Issue.objects.create(series=series, number='43',
                                         sort_code=issue.sort_code + 1,
                                         deleted=True)
    revision = series_edit(series, any_editing_changeset)
    revision.name = 'Renamed Series'

    approve(revision, django_capture_on_commit_callbacks)

    objects = indexed(backend)
    assert set(objects) == {series, issue, any_added_story}
    assert deleted_issue not in objects


def other_country():
    """A country that no series of the fixtures has."""
    return Country.objects.create(code='XZY', name='Other Country')


def other_language():
    """A language that no series of the fixtures has."""
    return Language.objects.create(code='XZY', name='Other Language')


def other_publisher():
    """A publisher that no series of the fixtures has."""
    return Publisher.objects.create(name='Other Publisher',
                                    country=other_country(),
                                    year_began=1940)


@pytest.mark.django_db
@pytest.mark.parametrize('field, new_value', [
    ('country', other_country),
    ('language', other_language),
    ('publisher', other_publisher),
    # "Series for Issues" then sorts as "for Issues".
    ('leading_article', lambda: True),
])
def test_series_change_of_copied_data_reindexes_its_issues_and_stories(
        any_added_story, any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks, field, new_value):
    issue = any_added_story.issue
    revision = series_edit(issue.series, any_editing_changeset)
    setattr(revision, field, new_value())

    approve(revision, django_capture_on_commit_callbacks)

    objects = indexed(backend)
    assert issue in objects
    assert any_added_story in objects


@pytest.mark.django_db
def test_series_notes_edit_reindexes_only_the_series(
        any_added_story, any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    series = any_added_story.issue.series
    revision = series_edit(series, any_editing_changeset)
    revision.notes = 'Some other notes'

    approve(revision, django_capture_on_commit_callbacks)

    assert indexed(backend) == [series]


@pytest.mark.django_db
def test_publisher_rename_reindexes_what_copies_its_name(
        any_added_story, any_added_brand, any_editing_changeset, processor,
        queue, backend, django_capture_on_commit_callbacks):
    issue = any_added_story.issue
    publisher = issue.series.publisher
    brand_group = any_added_brand.group.get()
    # Adding a brand group also adds a brand of its name
    # (BrandGroupRevision._handle_dependents).
    group_brand = Brand.objects.get(name=brand_group.name)
    revision = PublisherRevision.clone(data_object=publisher,
                                       changeset=any_editing_changeset)
    revision.name = 'Renamed Publisher'

    approve(revision, django_capture_on_commit_callbacks)

    assert set(indexed(backend)) == {
        publisher, issue.series, issue, any_added_story,
        issue.indicia_publisher, brand_group, any_added_brand,
        group_brand}


@pytest.mark.django_db
def test_rename_without_the_rq_processor_queues_nothing(
        any_added_story, any_editing_changeset, no_processor, queue,
        backend, django_capture_on_commit_callbacks):
    revision = series_edit(any_added_story.issue.series,
                           any_editing_changeset)
    revision.name = 'Renamed Series'

    approve(revision, django_capture_on_commit_callbacks)

    queue.enqueue.assert_not_called()
    backend.update.assert_not_called()


@pytest.mark.django_db
def test_linked_documents_are_reindexed_in_batches(
        any_added_story, any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    issue = any_added_story.issue
    second_issue = Issue.objects.create(series=issue.series, number='43',
                                        sort_code=issue.sort_code + 1)
    revision = series_edit(issue.series, any_editing_changeset)
    revision.name = 'Renamed Series'

    with mock.patch.object(search_signals, 'BATCH_SIZE', 1):
        approve(revision, django_capture_on_commit_callbacks)

    issue_batches = [list(call.args[1])
                     for call in backend.update.call_args_list
                     if call.args[0].get_model() is Issue]
    assert issue_batches == [[issue], [second_issue]]


def linked_jobs(queue):
    """The index_update_linked jobs that were queued."""
    return [call for call in queue.enqueue.call_args_list
            if call.args[0] is search_signals.index_update_linked]


@pytest.mark.django_db
def test_publisher_notes_edit_reindexes_only_the_publisher(
        any_added_story, any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    # For a big publisher, a linked job queues hundreds of jobs.
    publisher = any_added_story.issue.series.publisher
    revision = PublisherRevision.clone(data_object=publisher,
                                       changeset=any_editing_changeset)
    revision.notes = 'Some other notes'

    approve(revision, django_capture_on_commit_callbacks)

    assert indexed(backend) == [publisher]
    assert linked_jobs(queue) == []


@pytest.mark.django_db
def test_linked_batches_follow_the_ids(
        any_added_story, any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    issue = any_added_story.issue
    # Sorts before the first issue in its series, with a higher id.
    earlier_issue = Issue.objects.create(series=issue.series, number='0',
                                         sort_code=issue.sort_code - 1)
    revision = series_edit(issue.series, any_editing_changeset)
    revision.name = 'Renamed Series'

    with mock.patch.object(search_signals, 'BATCH_SIZE', 1):
        approve(revision, django_capture_on_commit_callbacks)

    issue_batches = [list(call.args[1])
                     for call in backend.update.call_args_list
                     if call.args[0].get_model() is Issue]
    assert issue_batches == [[issue], [earlier_issue]]


@pytest.mark.django_db
def test_added_series_queues_no_linked_job(
        any_adding_changeset, series_add_values, processor, queue, backend,
        django_capture_on_commit_callbacks):
    revision = SeriesRevision(changeset=any_adding_changeset,
                              **series_add_values)

    approve(revision, django_capture_on_commit_callbacks)

    assert revision.series in indexed(backend)
    assert linked_jobs(queue) == []


@pytest.mark.django_db
def test_deleted_series_queues_no_linked_job(
        any_added_series, any_deleting_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    revision = series_edit(any_added_series, any_deleting_changeset)
    revision.deleted = True

    approve(revision, django_capture_on_commit_callbacks)

    assert any_added_series in indexed(backend)
    assert linked_jobs(queue) == []


@pytest.mark.django_db
def test_brand_in_two_groups_of_the_publisher_is_queued_once(
        any_added_story, any_added_brand, any_added_brand_group2,
        any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    any_added_brand.group.add(any_added_brand_group2)
    revision = PublisherRevision.clone(
        data_object=any_added_story.issue.series.publisher,
        changeset=any_editing_changeset)
    revision.name = 'Renamed Publisher'

    with mock.patch.object(search_signals, 'BATCH_SIZE', 1):
        approve(revision, django_capture_on_commit_callbacks)

    assert indexed(backend).count(any_added_brand) == 1


@pytest.mark.django_db
def test_teardown_disconnects_the_linked_signal(
        any_added_story, any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    processor.teardown()
    revision = series_edit(any_added_story.issue.series,
                           any_editing_changeset)
    revision.name = 'Renamed Series'

    approve(revision, django_capture_on_commit_callbacks)

    queue.enqueue.assert_not_called()


@pytest.mark.django_db
def test_series_rename_that_keeps_the_sort_name_reindexes_its_issues(
        any_added_story, any_editing_changeset, processor, queue, backend,
        django_capture_on_commit_callbacks):
    issue = any_added_story.issue
    revision = series_edit(issue.series, any_editing_changeset)
    # Still sorts as "Series for Issues", but the issue title changes.
    revision.name = 'The Series for Issues'
    revision.leading_article = True

    approve(revision, django_capture_on_commit_callbacks)

    objects = indexed(backend)
    assert issue in objects
    assert any_added_story in objects
