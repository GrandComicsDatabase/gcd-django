"""
The labels of the activity queues and the lists of the change history,
for every change type, the bulk change included.
"""
import re
from types import SimpleNamespace

import pytest

from django.template.loader import render_to_string
from django.urls import reverse

from apps.gcd.templatetags.display import (
    changed_fields, changed_story_list)
from apps.oi import states
from apps.oi.models import (
    Changeset, IssueRevision, StoryRevision, CTYPES, CTYPES_INLINE)

# What the queues call a change that is not edited inline, by its type;
# they call any other such change 'issue variant add (with base)'.
QUEUE_LABELS = {
    CTYPES['issue']: 'issue',
    CTYPES['issue_add']: 'issue skeletons',
    CTYPES['issue_bulk']: 'issue bulk changes',
    CTYPES['bulk']: 'bulk changes',
}

# The change types whose history lists no sequences.
NO_SEQUENCES = (CTYPES['series'], CTYPES['issue_bulk'])

SEQUENCES = '<ul class="object-page-link-list">%s</ul>'


def _queue_rows(html):
    """
    Return the first two cells of each change in a queue, as (attributes
    of the first cell, content of the first, content of the second), with
    the spacing of the markup removed.
    """
    rows = []
    for row in re.findall(r'<tr class="hover:bg-blue-50[^"]*">(.*?)</tr>',
                          html, re.S):
        cells = re.findall(r'<td([^>]*)>(.*?)</td>', row, re.S)
        rows.append((cells[0][0], ' '.join(cells[0][1].split()),
                     ' '.join(cells[1][1].split())))
    return rows


def _as_type(changeset, change_type):
    """Return the changeset, read again with the given change type."""
    Changeset.objects.filter(id=changeset.id).update(change_type=change_type)
    return Changeset.objects.get(id=changeset.id)


@pytest.mark.django_db
def test_queue_labels_of_every_change_type(monkeypatch, any_indexer,
                                           bulk_change, any_added_issue):
    """
    Each change type has its label, linked to its compare page, and its
    current data: a change edited inline is named by the type of its
    object and links the object, an issue change links its issue.
    """
    monkeypatch.setattr(Changeset, 'changeset_action',
                        lambda self: 'action')
    monkeypatch.setattr(Changeset, '__str__',
                        lambda self: 'Change %d' % self.change_type)
    monkeypatch.setattr(
      Changeset, 'inline_revision',
      lambda self, cache_safe=False: SimpleNamespace(
        source_name='object %d' % self.change_type,
        source=SimpleNamespace(
          get_absolute_url='/object/%d/' % self.change_type)))
    changesets = [Changeset.objects.create(indexer=any_indexer,
                                           state=states.APPROVED,
                                           change_type=change_type)
                  for change_type in sorted(CTYPES.values())]
    bulk_change([any_added_issue], IssueRevision, changeset=[
      changeset for changeset in changesets
      if changeset.change_type == CTYPES['issue']][0])

    html = render_to_string('oi/bits/activity_queues.html',
                            {'items': changesets, 'CTYPES': CTYPES,
                             'no_indexer': True})

    expected = []
    for changeset in changesets:
        change_type = changeset.change_type
        data = 'Change %d' % change_type
        if change_type in CTYPES_INLINE:
            label = 'object %d' % change_type
            data = '<a href="/object/%d/">%s</a>' % (change_type, data)
        else:
            label = QUEUE_LABELS.get(change_type,
                                     'issue variant add (with base)')
            if change_type == CTYPES['issue']:
                data = '<a href="%s">%s</a>' % (
                  any_added_issue.get_absolute_url(), data)
        expected.append(
          (' class="action"', '<a href="%s">%s</a>' % (
            reverse('compare', kwargs={'id': changeset.id}), label), data))
    assert len(expected) == len(CTYPES)
    assert _queue_rows(html) == expected


@pytest.mark.django_db
def test_history_of_edits_for_every_change_type(bulk_change,
                                                approved_issues,
                                                approved_stories):
    """
    The history lists the changed fields of an edit and of its sequences.
    A bulk change lists its exact changes, spaces too, and the sequences
    only for their own issue; the other types compare without spaces and
    list every sequence of the change.
    """
    first, second = approved_stories
    issue = first.issue
    edit = bulk_change([first], StoryRevision, title='New')
    bulk_change([second], StoryRevision, changeset=edit, title='Story 2 ')
    bulk_change([issue], IssueRevision, changeset=edit, price='0.25 USD',
                indicia_frequency='monthly ')
    first_only = SEQUENCES % '<li>Sequence 1 : Title'

    for change_type in sorted(CTYPES.values()):
        changeset = _as_type(edit, change_type)
        lists = (changed_fields(changeset, issue),
                 changed_story_list(changeset, issue),
                 changed_story_list(changeset, second.issue),
                 changed_story_list(changeset, issue.series))
        if change_type == CTYPES['bulk']:
            assert lists == ('Indicia Frequency, Price', first_only,
                             SEQUENCES % '<li>Sequence 2 : Title', '')
        elif change_type in NO_SEQUENCES:
            assert lists == ('Price', '', '', '')
        else:
            assert lists == ('Price', first_only, first_only, first_only)


@pytest.mark.django_db
def test_history_of_adds_and_deletes_for_every_change_type(
        bulk_change, approved_issues, approved_stories,
        any_adding_changeset):
    """
    The history names an added or a deleted object and sequence.  A bulk
    change only edits objects, so it has no added or deleted revisions.
    """
    issue, last_issue = approved_issues[0], approved_issues[2]
    deletion = bulk_change([last_issue], IssueRevision, deleted=True)
    bulk_change([approved_stories[1]], StoryRevision, changeset=deletion,
                deleted=True)

    for change_type in sorted(CTYPES.values()):
        if change_type == CTYPES['bulk']:
            continue
        adding = _as_type(any_adding_changeset, change_type)
        deleting = _as_type(deletion, change_type)
        lists = (changed_fields(adding, issue),
                 changed_story_list(adding, issue),
                 changed_fields(deleting, last_issue),
                 changed_story_list(deleting, last_issue))
        if change_type in NO_SEQUENCES:
            assert lists == ('Issue added', '', 'Issue deleted', '')
        else:
            assert lists == (
              'Issue added',
              SEQUENCES % ('<li>Sequence 1 : Sequence added'
                           '<li>Sequence 2 : Sequence added'),
              'Issue deleted',
              SEQUENCES % '<li>Sequence 2 : Sequence deleted')
