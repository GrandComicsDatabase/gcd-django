"""
The approval of a change locks again only the rows whose counts other
approvals write: their number does not grow with the sequences.
"""
import pytest

from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.oi import states
from apps.oi.models import (
    Changeset, IssueRevision, StoryRevision, CTYPES, _get_revision_lock)


def _added_stories(changeset, story_add_values, count):
    """Add count sequences with changeset, then approve it."""
    stories = []
    for number in range(count):
        revision = StoryRevision(changeset=changeset, **dict(
            story_add_values, sequence_number=number))
        revision.save()
        revision.commit_to_display()
        stories.append(revision.story)
    changeset.state = states.APPROVED
    changeset.save()
    return stories


def _approved_edit(issue, stories, indexer):
    """
    Approve a change of issue that edits the notes of stories; return the
    statements of the approval.
    """
    changeset = Changeset.objects.create(state=states.REVIEWING,
                                         indexer=indexer, approver=indexer,
                                         change_type=CTYPES['issue'])
    assert _get_revision_lock(issue, changeset=changeset)
    IssueRevision.clone(data_object=issue, changeset=changeset)
    for story in stories:
        assert _get_revision_lock(story, changeset=changeset)
        revision = StoryRevision.clone(data_object=story, changeset=changeset)
        revision.notes = 'Edited notes'
        revision.save()
    with CaptureQueriesContext(connection) as queries:
        changeset.approve()
    return [query['sql'] for query in queries.captured_queries]


def _locks(statements):
    """The statements among statements that lock rows."""
    return [sql for sql in statements if 'FOR UPDATE' in sql]


@pytest.mark.django_db
def test_sequence_edits_add_no_row_locks(any_added_issue, story_add_values,
                                         any_adding_changeset, any_indexer):
    """
    An issue change that edits one sequence locks one row, that of the
    series; one that edits 50 sequences locks as many rows: the sequences
    are not read again with a lock.
    """
    stories = _added_stories(any_adding_changeset, story_add_values, 50)

    one = _approved_edit(any_added_issue, stories[:1], any_indexer)
    fifty = _approved_edit(any_added_issue, stories, any_indexer)

    assert len(_locks(one)) == 1 and 'gcd_series' in _locks(one)[0], (
        _locks(one))
    assert len(_locks(fifty)) == len(_locks(one)), (
        '%d statements, %d locks with 50 sequences; %d and %d with one' % (
            len(fifty), len(_locks(fifty)), len(one), len(_locks(one))))
