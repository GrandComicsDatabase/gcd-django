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

from apps.gcd.models import Issue, Publisher, Reprint, Series, Story, \
                            StoryType
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision, \
                           ReprintRevision, StoryRevision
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
    # the first request also reads the issue content type, which Django
    # then keeps in memory; the counts start from the second request
    _history_page(client, history[0])
    _, one = _history_page(client, history[0])
    _add_changes(history, 4)
    content, five = _history_page(client, history[0])
    assert len(_changed_fields(content)) == 6
    _add_changes(history, 5)
    content, ten = _history_page(client, history[0])
    assert len(_changed_fields(content)) == 11
    assert (one, five, ten) == (one, one, one)


def _reprint_change(history, **links):
    """
    Return an approved change of the issue that changes no field of the
    issue or of its sequences and has one reprint revision with links.
    """
    issue, stories, indexer, approver = history
    change = _approved_change(indexer, approver)
    for revision in [IssueRevision.clone(issue, change)] + \
                    [StoryRevision.clone(story, change) for story in stories]:
        revision.committed = True
        revision.save()
    ReprintRevision.objects.create(changeset=change, **links)
    return change


def _marked(change, issue, prefetched):
    """
    Return has_reprint_revisions of the issue revision and of each
    sequence revision of the change: of the rows that the change history
    page reads with the list of changes, or of rows read one by one.
    """
    if prefetched:
        change = Changeset.objects.prefetch_related(
          *Changeset.history_prefetches(
            'issuerevisions', IssueRevision.objects.filter(issue=issue))) \
          .get(id=change.id)
        [revision] = change.issuerevisions.all()
        stories = change.storyrevisions.all()
    else:
        revision = IssueRevision.objects.get(changeset=change)
        stories = StoryRevision.objects.filter(changeset=change)
    return (revision.has_reprint_revisions(),
            [story.has_reprint_revisions() for story in
             sorted(stories, key=lambda story: story.sequence_number)])


@pytest.fixture
def other_issue(history):
    """A second issue of the series, with one sequence."""
    issue = history[0]
    other = Issue.objects.create(
        series=issue.series, number='2', sort_code=2, key_date='1950-02-00')
    story = Story.objects.create(
        issue=other, title='Other story', type=issue.story_set.first().type,
        sequence_number=0, page_count=1)
    return other, story


@pytest.mark.parametrize('prefetched', [False, True])
def test_sequence_reprint_link_marks_the_sequence(history, other_issue,
                                                  prefetched):
    """
    A reprint revision that links a sequence marks that sequence as
    changed, and not the issue or the other sequences.
    """
    issue, stories, _, _ = history
    change = _reprint_change(history, origin=stories[1], origin_issue=issue,
                             target=other_issue[1],
                             target_issue=other_issue[0])
    assert _marked(change, issue, prefetched) == (
      False, [False, True, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_issue_reprint_link_marks_the_issue(history, other_issue,
                                            prefetched):
    """
    A reprint revision that links the issue itself marks the issue as
    changed, and not its sequences.
    """
    issue = history[0]
    change = _reprint_change(history, origin_issue=issue,
                             target_issue=other_issue[0])
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_moved_reprint_link_marks_the_issue_it_left(history, other_issue,
                                                    prefetched):
    """
    A reprint revision whose previous revision linked a sequence of the
    issue marks the issue as changed once the change is approved.
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')
    previous = ReprintRevision.objects.create(
      changeset=_approved_change(*history[2:]), origin=stories[0],
      origin_issue=issue, target=other_story, target_issue=other)
    change = _reprint_change(history, previous_revision=previous,
                             origin_issue=third, target=other_story,
                             target_issue=other)
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_changed_reprint_link_marks_what_it_linked(history, other_issue,
                                                   prefetched):
    """
    A reprint revision of an existing reprint link that now links another
    issue marks the sequence and the issue that the link connected.
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')
    from_sequence = Reprint.objects.create(
      origin=stories[2], origin_issue=issue, target=other_story,
      target_issue=other)
    from_issue = Reprint.objects.create(
      origin_issue=issue, target_issue=other)
    change = _reprint_change(history, reprint=from_sequence,
                             origin_issue=third, target=other_story,
                             target_issue=other)
    assert _marked(change, issue, prefetched) == (
      False, [False, False, True])
    ReprintRevision.objects.filter(changeset=change).update(
      reprint=from_issue, target=None)
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_reprint_link_of_an_added_sequence_marks_it(history, other_issue,
                                                    prefetched):
    """
    A reprint revision that links a sequence added in the same change, by
    its revision as the target or as the origin, marks that sequence and
    not the others.
    """
    issue, stories, _, _ = history
    change = _reprint_change(history, origin_issue=other_issue[0],
                             target_issue=issue)
    added = StoryRevision.clone(stories[0], change)
    added.story = None
    added.sequence_number = SEQUENCES
    added.save()
    ReprintRevision.objects.filter(changeset=change).update(
      target_revision=added)
    assert _marked(change, issue, prefetched) == (
      False, [False, False, False, True])
    ReprintRevision.objects.filter(changeset=change).update(
      origin_revision=added, origin_issue=issue, target_revision=None,
      target_issue=other_issue[0])
    assert _marked(change, issue, prefetched) == (
      False, [False, False, False, True])
