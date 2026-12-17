"""The change history page reads its changes in a few queries.

The page lists every approved change of an object. Each row shows the
fields that the change changed, and for a change of an issue the
changed fields of each sequence. The queries of the page must not grow
with the number of changes it lists.
"""

import re

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision, StoryRevision
from apps.stddata.models import Country, Language


pytestmark = pytest.mark.django_db

SEQUENCES = 3


def _user(username, first_name, country):
    """Return a user with its indexer row, as the page links to it."""
    user = get_user_model().objects.create_user(
        username=username, first_name=first_name, last_name='Indexer')
    Indexer.objects.create(user=user, country=country)
    return user


@pytest.fixture
def history():
    """An issue with three sequences, added in one approved change."""
    country, _ = Country.objects.get_or_create(
        code='xh', defaults={'name': 'History test country'})
    language, _ = Language.objects.get_or_create(
        code='xhl', defaults={'name': 'History test language'})
    publisher = Publisher.objects.create(
        name='History Test Publisher', country=country, year_began=1950)
    series = Series.objects.create(
        name='History Test Series', sort_name='History Test Series',
        publisher=publisher, country=country, language=language,
        year_began=1950, is_comics_publication=True)
    issue = Issue.objects.create(
        series=series, number='1', sort_code=1, key_date='1950-01-00')
    story_type = StoryType.objects.get(name='comic story')
    stories = [Story.objects.create(
                 issue=issue, title='Story %d' % number, type=story_type,
                 sequence_number=number, page_count=1)
               for number in range(SEQUENCES)]
    indexer = _user('history_indexer', 'Some', country)
    approver = _user('history_approver', 'Other', country)

    added = _approved_change(indexer, approver)
    revision = IssueRevision.clone(issue, added, fork=True)
    revision.issue = issue
    revision.committed = True
    revision.save()
    for story in stories:
        revision = StoryRevision.clone(story, added, fork=True)
        revision.story = story
        revision.issue = issue
        revision.committed = True
        revision.save()
    return issue, stories, indexer, approver


def _approved_change(indexer, approver):
    """Return an approved change of an issue, as the queue leaves it."""
    return Changeset.objects.create(
        indexer=indexer, approver=approver, state=states.APPROVED,
        change_type=CTYPES['issue'])


def _add_changes(history, count):
    """
    Add count approved changes of the issue. Each one changes the notes
    of the issue and of one sequence; the other sequences are unchanged,
    as an edit of an issue has a revision of each of its sequences. The
    new notes go to the issue and the sequence too, as the approval
    copies them there.
    """
    issue, stories, indexer, approver = history
    for number in range(count):
        change = _approved_change(indexer, approver)
        revision = IssueRevision.clone(issue, change)
        revision.notes = issue.notes = 'Issue note %d' % number
        revision.committed = True
        revision.save()
        Issue.objects.filter(id=issue.id).update(notes=issue.notes)
        changed = stories[number % SEQUENCES]
        for story in stories:
            revision = StoryRevision.clone(story, change)
            if story == changed:
                revision.notes = story.notes = 'Sequence note %d' % number
                Story.objects.filter(id=story.id).update(notes=story.notes)
            revision.committed = True
            revision.save()


def _history_page(client, issue):
    """Return the change history page of the issue and its queries."""
    url = reverse('change_history',
                  kwargs={'model_name': 'issue', 'id': issue.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def _changed_fields(content):
    """Return the text of the Changed Fields cell of each row."""
    cells = re.findall(r'<tr>\s*<td><a href="[^"]*compare[^"]*">'
                       r'.*?</td>.*?</td>.*?</td>\s*<td>(.*?)</td>',
                       content, re.S)
    return [' '.join(re.sub(r'<[^>]+>', ' ', cell).split())
            for cell in cells]


def test_rows_show_the_changed_fields(client, history):
    """
    Each change shows the notes of the issue and the one sequence that
    it changed; the change that added the issue shows that.
    """
    _add_changes(history, 4)
    content, _ = _history_page(client, history[0])
    # the newest change first
    assert _changed_fields(content) == [
        'Notes Sequence 0 : Notes',
        'Notes Sequence 2 : Notes',
        'Notes Sequence 1 : Notes',
        'Notes Sequence 0 : Notes',
        'Issue added Sequence 0 : Sequence added '
        'Sequence 1 : Sequence added Sequence 2 : Sequence added',
    ]


def test_queries_do_not_grow_with_the_changes(client, history):
    """
    The page reads the changes of 1, 5 or 10 listed changes in the same
    number of queries.
    """
    _add_changes(history, 1)
    _, one = _history_page(client, history[0])
    _add_changes(history, 4)
    content, five = _history_page(client, history[0])
    assert len(_changed_fields(content)) == 6
    _add_changes(history, 5)
    content, ten = _history_page(client, history[0])
    assert len(_changed_fields(content)) == 11
    assert (one, five, ten) == (one, one, one)
