"""
Tests that approving a cover change updates the modified field of the issue.
"""
from datetime import datetime, timezone
from unittest import mock

import pytest

from apps.gcd.models import Cover, Issue
from apps.oi import states
from apps.oi.models import Changeset, CoverRevision, CTYPES, IssueRevision

OLD = datetime(2000, 1, 1, tzinfo=timezone.utc)
THEIRS = 'Their value'


def _changeset(indexer, change_type):
    """Create an open changeset with a comment for the approval to read."""
    changeset = Changeset.objects.create(indexer=indexer, state=states.OPEN,
                                         change_type=CTYPES[change_type])
    changeset.comments.create(commenter=indexer, text='',
                              old_state=states.OPEN, new_state=states.OPEN)
    return changeset


def _approve_meanwhile(revision, *issues):
    """Approve the revision while another request edits the issues."""
    Issue.objects.filter(id__in=[issue.id for issue in issues]) \
                 .update(modified=OLD)
    save = Issue.save

    # another request changes the notes right before each save, to verify
    # that only the modified time is written
    def another_request_first(instance, *args, **kwargs):
        Issue.objects.filter(id=instance.id).update(modified=OLD,
                                                    notes=THEIRS)
        return save(instance, *args, **kwargs)

    with mock.patch.object(Issue, 'save', autospec=True,
                           side_effect=another_request_first), \
            mock.patch('apps.oi.covers.copy_approved_cover'):
        CoverRevision.objects.get(id=revision.id).commit_to_display()
    return [Issue.objects.get(id=one.id) for one in issues]


@pytest.mark.django_db
def test_added_cover_updates_issue_modified(any_added_issue, any_indexer):
    revision = CoverRevision.objects.create(
      changeset=_changeset(any_indexer, 'cover'), issue=any_added_issue)

    stored, = _approve_meanwhile(revision, any_added_issue)

    assert stored.notes == THEIRS
    assert stored.modified != OLD


@pytest.mark.django_db
def test_replaced_cover_updates_issue_modified(any_added_issue, any_indexer):
    # a replaced cover keeps its id
    cover = Cover.objects.create(issue=any_added_issue)
    revision = CoverRevision.objects.create(
      changeset=_changeset(any_indexer, 'cover'), issue=any_added_issue,
      cover=cover, is_replacement=True)

    stored, = _approve_meanwhile(revision, any_added_issue)

    assert stored.notes == THEIRS
    assert stored.modified != OLD


@pytest.mark.django_db
def test_deleted_cover_updates_issue_modified(any_added_issue, any_indexer):
    cover = Cover.objects.create(issue=any_added_issue)
    revision = CoverRevision.objects.create(
      changeset=_changeset(any_indexer, 'cover'), issue=any_added_issue,
      cover=cover, deleted=True)

    stored, = _approve_meanwhile(revision, any_added_issue)

    assert stored.notes == THEIRS
    assert stored.modified != OLD


@pytest.mark.django_db
def test_moved_cover_updates_modified_of_both_issues(any_added_issue,
                                                     any_added_series,
                                                     any_indexer):
    cover = Cover.objects.create(issue=any_added_issue)
    target = Issue.objects.create(series=any_added_series, number='1',
                                  sort_code=0)
    changeset = _changeset(any_indexer, 'two_issues')
    for issue in (any_added_issue, target):
        IssueRevision.objects.create(changeset=changeset, issue=issue,
                                     series=issue.series, number=issue.number)
    revision = CoverRevision.objects.create(
      changeset=changeset, issue=any_added_issue, cover=cover)

    # only the cover revision is committed, so the issue revisions can't
    # update the issues
    old, new = _approve_meanwhile(revision, any_added_issue, target)

    assert old.notes == THEIRS
    assert old.modified != OLD
    assert new.notes == THEIRS
    assert new.modified != OLD


@pytest.mark.django_db
def test_cover_uploaded_with_a_new_variant_updates_the_variant(
  any_added_variant_rev, any_indexer):
    # the cover is uploaded on the base but ends up on the new variant;
    # adding the variant after its base leaves the sort code of the base
    base = any_added_variant_rev.variant_of
    IssueRevision.objects.filter(id=any_added_variant_rev.id) \
                         .update(after=base)
    changeset = any_added_variant_rev.changeset
    changeset.comments.create(commenter=any_indexer, text='',
                              old_state=states.OPEN, new_state=states.OPEN)
    revision = CoverRevision.objects.create(changeset=changeset, issue=base)

    stored_base, = _approve_meanwhile(revision, base)

    variant = IssueRevision.objects.get(id=any_added_variant_rev.id).issue
    assert Cover.objects.get(issue=variant)
    assert variant.notes == THEIRS
    assert variant.modified != OLD
    assert stored_base.modified == OLD
