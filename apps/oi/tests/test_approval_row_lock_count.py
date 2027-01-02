"""
The approval of a change locks again only the rows whose counts other
approvals write: their number does not grow with the sequences or with
the issues of one series.
"""
import pytest

from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Issue
from apps.oi import states
from apps.oi.models import (
    Changeset, IssueRevision, SeriesRevision, StoryRevision, CTYPES,
    _get_revision_lock)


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


def _locks(statements, table=''):
    """
    The statements among statements that lock rows, of table only when
    table is given.
    """
    marker = 'FROM `%s`' % table if table else ''
    return [sql for sql in statements
            if 'FOR UPDATE' in sql and marker in sql]


def _other_series(series, changeset, count):
    """count more series like series, added with changeset."""
    made = []
    for number in range(count):
        revision = SeriesRevision.objects.create(
            changeset=changeset, name='Other %d' % number,
            year_began=1939, publication_type=series.publication_type,
            is_comics_publication=True, country=series.country,
            language=series.language, publisher=series.publisher,
            has_volume=True, has_issue_title=True,
            has_indicia_frequency=True, has_barcode=True, has_isbn=True,
            has_rating=True)
        revision.commit_to_display()
        made.append(revision.series)
    return made


def _added_issues(series, issue_add_values, indexer, count):
    """
    Approve an Add Issues change of count issues at the end of series,
    built as the add_issues view builds it; return the statements of the
    approval.
    """
    changeset = Changeset.objects.create(
        state=states.REVIEWING, indexer=indexer, approver=indexer,
        change_type=CTYPES['issue_add'])
    fields = dict(issue_add_values)
    for key in ('series', 'indicia_printer', 'brand_emblem', 'keywords',
                'number', 'after'):
        fields.pop(key, None)
    for number in range(count):
        revision = IssueRevision(number=str(100 + number),
                                 revision_sort_code=number, **fields)
        revision.save_added_revision(changeset=changeset, series=series)
    with CaptureQueriesContext(connection) as queries:
        changeset.approve()
    return [query['sql'] for query in queries.captured_queries]


def _bulk_changed(issues, indexer):
    """
    Approve an Issue Bulk Change that sets the price of issues; return the
    statements of the approval.
    """
    changeset = Changeset.objects.create(
        state=states.REVIEWING, indexer=indexer, approver=indexer,
        change_type=CTYPES['issue_bulk'])
    for issue in issues:
        assert _get_revision_lock(issue, changeset=changeset)
        revision = IssueRevision.clone(data_object=issue,
                                       changeset=changeset)
        revision.price = '0.25 USD'
        revision.save()
    with CaptureQueriesContext(connection) as queries:
        changeset.approve()
    return [query['sql'] for query in queries.captured_queries]


@pytest.mark.django_db
def test_sequence_edits_add_no_row_locks(any_added_issue, story_add_values,
                                         any_adding_changeset, any_indexer):
    """
    An issue change that edits one sequence or 50 sequences locks the row
    of the series once and no sequence row: the sequences are not read
    again with a lock.
    """
    stories = _added_stories(any_adding_changeset, story_add_values, 50)

    one = _approved_edit(any_added_issue, stories[:1], any_indexer)
    fifty = _approved_edit(any_added_issue, stories, any_indexer)

    for statements in (one, fifty):
        assert len(_locks(statements, 'gcd_series')) == 1, (
            _locks(statements))
        assert _locks(statements, 'gcd_story') == [], (
            '%d sequence locks in %d statements' % (
                len(_locks(statements, 'gcd_story')), len(statements)))


@pytest.mark.django_db
@pytest.mark.parametrize('change, series_count, expected', [
    ('add', 1, 1), ('bulk', 1, 1), ('bulk', 2, 2)])
def test_issue_changes_lock_each_series_once(change, series_count, expected,
                                             issue_add_values, any_indexer,
                                             any_adding_changeset):
    """
    An Add Issues or an Issue Bulk Change of 10 issues locks the row of
    each series once, at the first issue of that series that the approval
    commits: the row stays locked until the approval ends, so the later
    issues of that series do not lock it again.
    """
    first = issue_add_values['series']
    every = [first] + _other_series(first, any_adding_changeset,
                                    series_count - 1)
    if change == 'add':
        statements = _added_issues(first, issue_add_values, any_indexer, 10)
    else:
        for series in every:
            _added_issues(series, issue_add_values, any_indexer,
                          10 // series_count)
        issues = Issue.objects.filter(series__in=every).order_by('id')
        assert issues.count() == 10
        statements = _bulk_changed(issues, any_indexer)

    assert len(_locks(statements, 'gcd_series')) == expected, (
        '%d series locks in %d statements' % (
            len(_locks(statements, 'gcd_series')), len(statements)))
