"""
The numbers of the sequences of an issue in a change.  Add Sequence, Copy
Sequence, Move To Other Issue and Reorder Issue Sequences give the
sequences of the issue their numbers again; the statements of each of
these requests do not grow with the sequences of the issue.

Sources: the speed rule of the site ("the queries of a request few and
constant in the items, never proportional to them").  For the numbers,
the wiki page Sequence_Number: "The first sequence, which is usually the
cover, is assigned a Sequence of "0" and each subsequent story or item
is automatically assigned the next number up in order.", "a sequence
number of 0.5 will insert the next sequence in between existing Sequence
0 and Sequence 1. The new sequence will become Sequence 1 and the
following sequences will be renumbered automatically to the next whole
number.", "Sequences can be reordered using the 'Reorder issue stories'
button."  For the time of the change: issue_revision_modified in
apps/oi/coordinators.py takes the latest time of change of the sequences
of a change to tell when its reservation was last touched, so each of
these actions keeps writing that time on the sequences it numbers.

Only the tests that count statements fail without the single write; the
others hold before and after it, because the rows written stay the same.
"""

from datetime import datetime, timezone

import pytest

from django.contrib.auth.models import Permission
from django.db import connection
from django.db.models.signals import post_save
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone as django_timezone

from apps.gcd.models import Issue, Series, StoryType
from apps.gcd.models.story import STORY_TYPES
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision, StoryRevision
from apps.oi.tests.test_moved_sequence_reprints import _add_issue, _add_story
from apps.oi.views import _reorder_children

pytestmark = pytest.mark.django_db

OLD = datetime(2000, 1, 1, tzinfo=timezone.utc)

# The numbers of sequences of the issue at which the statements of a
# request are counted.
SIZES = (1, 2, 5, 20, 50)


@pytest.fixture
def indexer(client, any_indexer):
    """The logged-in indexer of the changes, who may reserve."""
    any_indexer.user_permissions.add(Permission.objects.get(
        content_type__app_label='indexer', codename='can_reserve'))
    # the open changes of the fixtures count as reservations too
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


def reserve(client, issue):
    """Reserve issue on its page and return its revision in the change."""
    response = client.post(reverse('reserve_revision',
                                   kwargs={'model_name': 'issue',
                                           'id': issue.id}))
    assert response.status_code == 302
    return IssueRevision.objects.get(issue=issue,
                                     changeset__state=states.OPEN)


@pytest.fixture
def change(client, indexer, any_added_issue):
    """
    The reserved revision of an issue with the saved sequences 'First',
    'Second' and 'Third', numbered 0, 1 and 2.
    """
    for number, title in enumerate(('First', 'Second', 'Third')):
        _add_story(any_added_issue, indexer, number, title)
    return reserve(client, any_added_issue)


@pytest.fixture
def source_story(indexer, any_added_issue):
    """A saved sequence of another issue, to copy."""
    other_issue = _add_issue(any_added_issue, indexer, '99')
    return _add_story(other_issue, indexer, 0, 'Source')


def new_sequence(issue_revision, number, title='New'):
    """A sequence added to the issue in the change, not saved before."""
    return StoryRevision.objects.create(
        changeset=issue_revision.changeset, issue=issue_revision.issue,
        sequence_number=number, title=title,
        type=StoryType.objects.get(name='comic story'), page_count=8,
        script='Writer', pencils='Penciller', inks='Inker', no_colors=True,
        letters='Letterer', no_editing=True)


def resize(issue_revision, size):
    """
    Give the issue exactly size sequences in the change, numbered from 0:
    the last ones are taken away, or new ones are added after the last.
    """
    revisions = list(issue_revision.active_stories())
    for surplus in revisions[size:]:
        surplus.delete()
    for number in range(len(revisions), size):
        new_sequence(issue_revision, number)
    numbers = [revision.sequence_number
               for revision in issue_revision.active_stories()]
    assert numbers == list(range(size))


def make_old(changeset):
    """Mark every sequence of the change as not changed for a long time."""
    changeset.storyrevisions.update(modified=OLD)


def by_title(changeset):
    """The number of each sequence of the change, by its title."""
    return {revision.title: revision.sequence_number
            for revision in changeset.storyrevisions.all()}


def written(changeset):
    """The titles of the sequences whose time of change was written."""
    return {revision.title for revision in changeset.storyrevisions.all()
            if revision.modified != OLD}


def add_url(issue_revision):
    """The address of the form that adds a sequence to the issue."""
    return reverse('add_story',
                   kwargs={'issue_revision_id': issue_revision.id,
                           'changeset_id': issue_revision.changeset_id})


def form_number(client, issue_revision, number):
    """
    The number that the form to add a sequence is filled with, when the
    Add Sequence button of the change page asks for it with the number
    typed there.
    """
    response = client.get(add_url(issue_revision),
                          {'added_sequence_number': str(number)})
    assert response.status_code == 200
    return response.context['form'].initial['sequence_number']


def save_sequence(client, issue_revision, number, type_name='comic story'):
    """Save the form to add a sequence, filled with number."""
    data = {'sequence_number': number,
            'language_code': 'XZZ',
            'type': StoryType.objects.get(name=type_name).id,
            'title': 'Added',
            'page_count': '8',
            'script': 'Writer',
            'pencils': 'Penciller',
            'inks': 'Inker',
            'no_colors': 'on',
            'letters': 'Letterer',
            'no_editing': 'on'}
    for prefix in ('story_credit_revisions', 'story_character_revisions',
                   'story_group_revisions'):
        data[prefix + '-TOTAL_FORMS'] = '0'
        data[prefix + '-INITIAL_FORMS'] = '0'
    return client.post(add_url(issue_revision), data)


def add_sequence(client, issue_revision, number, type_name='comic story'):
    """Add a sequence as the change page does: the form, then its save."""
    return save_sequence(client, issue_revision,
                         form_number(client, issue_revision, number),
                         type_name)


def copy_sequence(client, issue_revision, story, number):
    """Confirm the copy of story into the issue at number."""
    return client.post(
        reverse('confirm_copy_story',
                kwargs={'issue_revision_id': issue_revision.id,
                        'story_id': story.id, 'sequence_number': number}),
        {'confirm': 'Confirm Copy'})


def titled(issue_revision, *titles):
    """The sequences of the issue in the change with the titles, in order."""
    found = {revision.title: revision
             for revision in issue_revision.active_stories()}
    return [found[title] for title in titles]


def reorder(client, issue_revision, revisions):
    """Save the Reorder Issue Sequences page with the sequences in order."""
    return client.post(
        reverse('reorder_stories',
                kwargs={'issue_id': issue_revision.issue_id,
                        'changeset_id': issue_revision.changeset_id}),
        {'sequence_number_%d' % revision.id: str(number)
         for number, revision in enumerate(revisions)})


def move(client, revision):
    """Move the sequence to the other issue of its change."""
    return client.post(reverse('move_story_revision',
                               kwargs={'id': revision.id}))


def statements(request):
    """The statements of one request that ends with a redirect."""
    with CaptureQueriesContext(connection) as queries:
        response = request()
    assert response.status_code == 302
    return queries.captured_queries


def number_writes(queries):
    """
    The statements that write the numbers of sequences and nothing else
    of them but the time: an UPDATE of the sequences of changes that sets
    the number and not the title (a save of a whole row sets both).
    """
    writes = []
    for query in queries:
        columns = query['sql'].split(' WHERE ')[0]
        if columns.startswith('UPDATE `oi_story_revision`') and \
           '`sequence_number`' in columns and '`title`' not in columns:
            writes.append(query['sql'])
    return writes


def counted(queries):
    """The statements of a request, and those that write the numbers."""
    return len(queries), len(number_writes(queries))


def add_after_the_last(client, issue_revision, source_story, size):
    """The save of Add Sequence with the number after the last sequence."""
    number = form_number(client, issue_revision, size)
    return lambda: save_sequence(client, issue_revision, number)


def copy_after_the_last(client, issue_revision, source_story, size):
    """Copy Sequence with the number after the last sequence."""
    return lambda: copy_sequence(client, issue_revision, source_story, size)


def reorder_backwards(client, issue_revision, source_story, size):
    """The save of Reorder Issue Sequences, the last sequence first."""
    revisions = list(issue_revision.active_stories())
    return lambda: reorder(client, issue_revision, revisions[::-1])


@pytest.mark.parametrize('action', [add_after_the_last, copy_after_the_last,
                                    reorder_backwards])
def test_statements_do_not_grow_with_the_sequences(client, change,
                                                   source_story, action):
    """
    Add Sequence, Copy Sequence and Reorder Issue Sequences make the same
    number of statements for an issue of 1, 2, 5, 20 and 50 sequences, and
    one of them writes the numbers of all the sequences.
    """
    # the first request of a session reads what later ones have cached
    resize(change, SIZES[0])
    action(client, change, source_story, SIZES[0])()
    found = {}
    for size in SIZES:
        resize(change, size)
        found[size] = counted(statements(
            action(client, change, source_story, size)))

    assert len(set(found.values())) == 1, found
    assert found[SIZES[0]][1] == 1, found


@pytest.fixture
def two_issues(client, indexer, any_added_issue):
    """
    The change of two issues, with their revisions: the first issue has
    the saved sequences 'First', 'Second' and 'Third', the other one
    'Other'.
    """
    other_issue = _add_issue(any_added_issue, indexer, '43')
    for number, title in enumerate(('First', 'Second', 'Third')):
        _add_story(any_added_issue, indexer, number, title)
    _add_story(other_issue, indexer, 0, 'Other')
    response = client.post(reverse(
        'reserve_two_issues', kwargs={'issue_one_id': any_added_issue.id,
                                      'issue_two_id': other_issue.id}))
    assert response.status_code == 302
    changeset = Changeset.objects.get(state=states.OPEN,
                                      change_type=CTYPES['two_issues'])
    return (changeset.issuerevisions.get(issue=any_added_issue),
            changeset.issuerevisions.get(issue=other_issue))


def test_move_statements_do_not_grow_with_the_sequences(client, two_issues):
    """
    Move To Other Issue makes the same number of statements when the
    issue that the sequence leaves has 2, 5, 20 or 50 sequences, and one
    of them writes the numbers of all the sequences that stay.  From an
    issue of one sequence nothing stays, so it is not counted.  The same
    saved sequence leaves each time, moved back in between: the reads of
    a move differ between a saved sequence and a new one.
    """
    first_issue, other_issue = two_issues
    leaving = first_issue.changeset.storyrevisions.get(title='First')
    # the first request of a session reads what later ones have cached
    move(client, leaving)
    found = {}
    for size in SIZES[1:]:
        resize(first_issue, size - 1)
        # back to its issue, after the last sequence
        assert move(client, leaving).status_code == 302
        assert first_issue.active_stories().count() == size
        found[size] = counted(statements(lambda: move(client, leaving)))

    assert len(set(found.values())) == 1, found
    assert found[SIZES[1]][1] == 1, found


def test_add_after_the_last_sequence(client, change):
    """
    A sequence added with the next number goes after the last one; the
    time of the change is written on every sequence of the issue.
    """
    changeset = change.changeset
    make_old(changeset)

    response = add_sequence(client, change, 3)

    assert response.status_code == 302
    assert response.url == reverse('edit', kwargs={'id': changeset.id})
    assert by_title(changeset) == {'First': 0, 'Second': 1, 'Third': 2,
                                   'Added': 3}
    assert written(changeset) == {'First', 'Second', 'Third', 'Added'}


def test_add_between_two_sequences(client, change):
    """
    With 0.5 the new sequence becomes number 1 and the following ones
    get the next whole numbers.
    """
    changeset = change.changeset
    make_old(changeset)

    response = add_sequence(client, change, '0.5')

    assert response.status_code == 302
    assert by_title(changeset) == {'First': 0, 'Added': 1, 'Second': 2,
                                   'Third': 3}
    assert written(changeset) == {'First', 'Second', 'Third', 'Added'}


def test_add_before_the_first_sequence(client, change):
    """With a negative number the new sequence becomes number 0."""
    changeset = change.changeset

    response = add_sequence(client, change, '-1')

    assert response.status_code == 302
    assert by_title(changeset) == {'Added': 0, 'First': 1, 'Second': 2,
                                   'Third': 3}


def test_add_the_first_sequence_of_an_issue(client, change):
    """
    The first sequence of an issue without sequences gets number 0, and
    no statement writes the number of another sequence.
    """
    changeset = change.changeset
    resize(change, 0)

    queries = statements(lambda: add_sequence(client, change, 0))

    assert by_title(changeset) == {'Added': 0}
    assert number_writes(queries) == []


def test_add_closes_the_gaps_of_the_numbers(client, change):
    """
    The sequences of an issue numbered 0, 3 and 7 get the numbers 0, 1
    and 2 when a sequence is added.
    """
    changeset = change.changeset
    for title, number in (('Second', 3), ('Third', 7)):
        changeset.storyrevisions.filter(title=title).update(
            sequence_number=number)

    response = add_sequence(client, change, 8)

    assert response.status_code == 302
    numbers = by_title(changeset)
    assert 'Added' in numbers
    del numbers['Added']
    assert numbers == {'First': 0, 'Second': 1, 'Third': 2}


def test_add_leaves_a_sequence_marked_to_delete_alone(client, change):
    """
    A sequence marked to delete in the change keeps its number and its
    time of change; the others are numbered without it.
    """
    changeset = change.changeset
    changeset.storyrevisions.filter(title='Second').update(deleted=True)
    make_old(changeset)

    response = add_sequence(client, change, '0.5')

    assert response.status_code == 302
    assert by_title(changeset) == {'First': 0, 'Added': 1, 'Third': 2,
                                   'Second': 1}
    assert written(changeset) == {'First', 'Third', 'Added'}


def test_add_about_comics_sequence(client, change):
    """
    An "about comics" sequence is numbered like the others, and the
    request goes on to the form of its bibliographic entry.
    """
    changeset = change.changeset
    Series.objects.filter(id=change.series_id).update(has_about_comics=True)
    StoryType.objects.get_or_create(
        pk=STORY_TYPES['about comics'],
        defaults={'name': 'about comics',
                  'sort_code': STORY_TYPES['about comics']})

    response = add_sequence(client, change, '0.5', 'about comics')

    assert response.status_code == 302
    added = changeset.storyrevisions.get(title='Added')
    assert response.url == reverse('edit_revision',
                                   kwargs={'model_name': 'biblio_entry',
                                           'id': added.id})
    assert by_title(changeset) == {'First': 0, 'Added': 1, 'Second': 2,
                                   'Third': 3}


def test_add_in_a_change_of_two_issues(client, two_issues):
    """
    A sequence added to one issue of a change of two issues leaves the
    sequences of the other issue alone.
    """
    first_issue, other_issue = two_issues
    changeset = first_issue.changeset
    make_old(changeset)

    response = add_sequence(client, first_issue, '0.5')

    assert response.status_code == 302
    assert by_title(changeset) == {'First': 0, 'Added': 1, 'Second': 2,
                                   'Third': 3, 'Other': 0}
    assert written(changeset) == {'First', 'Second', 'Third', 'Added'}


def test_add_the_cover_of_a_new_variant(client, indexer,
                                        any_added_variant_rev):
    """
    The one sequence of a variant that is not approved yet gets number
    0, and no statement writes the number of another sequence.
    """
    changeset = any_added_variant_rev.changeset

    queries = statements(
        lambda: add_sequence(client, any_added_variant_rev, 0, 'cover'))

    assert by_title(changeset) == {'Added': 0}
    assert number_writes(queries) == []


def test_copy_between_two_sequences(client, change, source_story):
    """A sequence copied to number 1 moves the following ones up."""
    changeset = change.changeset
    make_old(changeset)

    response = copy_sequence(client, change, source_story, 1)

    assert response.status_code == 302
    copied = changeset.storyrevisions.get(title='Source')
    assert response.url == reverse('edit_revision',
                                   kwargs={'model_name': 'story',
                                           'id': copied.id})
    assert by_title(changeset) == {'First': 0, 'Source': 1, 'Second': 2,
                                   'Third': 3}
    assert written(changeset) == {'First', 'Second', 'Third', 'Source'}


def test_copy_before_the_first_sequence(client, change, source_story):
    """A sequence copied to a number below 0 becomes number 0."""
    changeset = change.changeset

    response = copy_sequence(client, change, source_story, -1)

    assert response.status_code == 302
    assert by_title(changeset) == {'Source': 0, 'First': 1, 'Second': 2,
                                   'Third': 3}


def test_move_to_the_other_issue(client, two_issues):
    """
    The moved sequence goes after the last one of the other issue; the
    sequences that stay close the gap and get the time of the change, the
    ones of the other issue are left alone.
    """
    first_issue, other_issue = two_issues
    changeset = first_issue.changeset
    make_old(changeset)
    leaving = changeset.storyrevisions.get(title='First')

    response = move(client, leaving)

    assert response.status_code == 302
    assert response.url == reverse('edit', kwargs={'id': changeset.id})
    assert by_title(changeset) == {'Second': 0, 'Third': 1, 'Other': 0,
                                   'First': 1}
    assert changeset.storyrevisions.get(title='First').issue_id == \
        other_issue.issue_id
    assert written(changeset) == {'First', 'Second', 'Third'}


def test_reorder_gives_the_numbers_of_the_new_order(client, change):
    """Reorder Issue Sequences numbers the sequences in the order sent."""
    changeset = change.changeset
    make_old(changeset)

    response = reorder(client, change,
                       titled(change, 'Third', 'First', 'Second'))

    assert response.status_code == 302
    assert response.url == reverse('edit', kwargs={'id': changeset.id})
    assert by_title(changeset) == {'Third': 0, 'First': 1, 'Second': 2}
    assert written(changeset) == {'First', 'Second', 'Third'}


def test_reorder_that_moves_nothing_still_touches_the_reservation(client,
                                                                  change):
    """
    A Save of Reorder Issue Sequences in the same order keeps the numbers
    and moves the time of the last change of the sequences to the time of
    the request, which is what keeps the reservation.
    """
    changeset = change.changeset
    make_old(changeset)
    before = django_timezone.now()

    response = reorder(client, change,
                       titled(change, 'First', 'Second', 'Third'))

    assert response.status_code == 302
    assert by_title(changeset) == {'First': 0, 'Second': 1, 'Third': 2}
    assert written(changeset) == {'First', 'Second', 'Third'}
    assert changeset.storyrevisions.latest('modified').modified >= before


def test_numbers_are_written_without_the_other_columns(change):
    """
    The sequences were read before the numbers are written: a title that
    another request saved in between stays.
    """
    changeset = change.changeset
    early = list(change.active_stories())
    changeset.storyrevisions.filter(title='Second').update(
        title='Their Title', modified=OLD)

    _reorder_children(None, change, early[::-1], 'sequence_number',
                      change.active_stories(), commit=True, unique=False)

    assert by_title(changeset) == {'Third': 0, 'Their Title': 1, 'First': 2}
    assert 'Their Title' in written(changeset)


def test_numbers_are_written_without_the_mark_to_delete(change):
    """
    The sequences were read before the numbers are written: a Mark To
    Delete that another request saved in between stays, and the sequence
    keeps its number.
    """
    changeset = change.changeset
    early = list(change.active_stories())
    changeset.storyrevisions.filter(title='Second').update(
        deleted=True, modified=OLD)

    _reorder_children(None, change, early[::-1], 'sequence_number',
                      change.active_stories(), commit=True, unique=False)

    assert by_title(changeset) == {'Third': 0, 'Second': 1, 'First': 2}
    assert {revision.title
            for revision in changeset.storyrevisions.filter(
                deleted=True)} == {'Second'}


def test_reorder_of_issues_saves_each_issue(any_added_series):
    """
    The issues of a series are saved one by one when they are ordered
    again, the deleted ones after the others: each save sends the signal
    that updates the search index of that issue.
    """
    issues = [Issue.objects.create(series=any_added_series, number=str(code),
                                   sort_code=code)
              for code in (10, 20, 30)]
    saved = []

    def note_save(sender, instance, **kwargs):
        saved.append((instance.id, kwargs['update_fields']))

    post_save.connect(note_save, sender=Issue)
    try:
        _reorder_children(None, any_added_series, [issues[1], issues[0]],
                          'sort_code',
                          Issue.objects.filter(series=any_added_series),
                          True, extras=[issues[2]])
    finally:
        post_save.disconnect(note_save, sender=Issue)

    fields = frozenset(('sort_code', 'modified'))
    assert saved == [(issues[1].id, fields), (issues[0].id, fields),
                     (issues[2].id, fields)]
    assert [Issue.objects.get(id=issue.id).sort_code
            for issue in issues] == [2, 1, 3]
