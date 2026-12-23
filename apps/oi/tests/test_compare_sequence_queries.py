"""
The Compare Changes page of an issue change reads the data of its
sequences, and the reprint links of each sequence, together for the page
of sequences it shows, not once for each sequence; it shows the same
reprint links in the same order as before.

Sources: the speed rule of the site ("the queries of a request few and
constant in the items, never proportional to them"); issue #639 of the
maintainer: "There can be too many sequences in these for our compare
view, more than a couple of hundred sequences with links can time-out
and get cancelled by cloudflare. Prevents approval on the frontend since
one cannot load it". The reprint links of the page are those of
compare_current_reprints in apps/oi/templatetags/compare.py: the links
the change adds, edits or deletes (marked [ADDED] and [DELETED]), and
the links of other approved changes that it keeps, with "reserved in a
different changeset" for a link that another change holds.
"""

import re

import pytest

from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Reprint, StoryType
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, ReprintRevision,
                            RevisionLock, StoryRevision)
from apps.oi.templatetags.compare import compare_current_reprints
from apps.oi.tests import test_moved_sequence_reprints as moved_tests
from apps.oi.tests import test_sequence_credit_queries as credit_tests
from apps.oi.tests.test_moved_sequence_reprints import (
    _add_issue, _add_reprint, _add_story, _move_story, _reserve_two_issues)
from apps.oi.tests.test_sequence_credit_queries import (
    _add, _another_issue, _reserve, _reserve_again)

pytestmark = pytest.mark.django_db

# The fixtures of those tests, used here too.
data = moved_tests.data
logged_in_indexer = moved_tests.logged_in_indexer
editor = credit_tests.editor
people = credit_tests.people

# The numbers of sequences of the two changes that the count compares.
SIZES = (2, 5)
NOT_PART = 'The following reprint links are not part of this change.'


def _compare(client, editor, changeset):
    """The Compare Changes page of changeset, as the editor sees it."""
    client.force_login(editor)
    response = client.get(reverse('compare', kwargs={'id': changeset.id}))
    assert response.status_code == 200
    return response


# The reads of the characters and groups of a sequence. The page still
# runs a few of them for each sequence: the open pull request #1171
# (Part of #639) reads them together in the same sequences_page.
CHARACTER_READ = re.compile(
  r'\bFROM [`"]?oi_story_(character|group)_revision[`"]?\b')


def _statements(client, editor, changeset):
    """
    The number of SQL statements of the Compare Changes page, without the
    reads of the characters and groups of the sequences (CHARACTER_READ).
    The page is shown once before the count: the first request fills the
    cache of the content types that Django keeps for the process.
    """
    _compare(client, editor, changeset)
    with CaptureQueriesContext(connection) as queries:
        _compare(client, editor, changeset)
    return len([query for query in queries.captured_queries
                if not CHARACTER_READ.search(query['sql'])])


def _issue_links(changeset, origin_issue):
    """
    Give each sequence of changeset a new link from the whole origin_issue,
    as the probe of the decision does.
    """
    for revision in changeset.storyrevisions.all():
        ReprintRevision.objects.create(
          changeset=changeset, origin_issue=origin_issue,
          target=revision.story, target_revision=revision,
          target_issue=revision.issue)


def _change(client, editor, people, issue, n, origin_issue, kind):
    """
    The change of issue with n sequences, each with credits and a link from
    the whole origin_issue. For 'edit' the added sequences and their links
    are approved, then the issue is reserved again and the inks of the
    first sequence change.
    """
    changeset = _add(client, editor, issue, n, people)
    _issue_links(changeset, origin_issue)
    if kind == 'edit':
        changeset = _reserve_again(client, editor, changeset)
        first = changeset.storyrevisions.get(sequence_number=0)
        first.inks = 'Other Inker'
        first.save()
    return changeset


@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_compare_reads_do_not_grow_with_the_sequences(
        client, editor, people, any_added_issue, kind):
    """
    The Compare Changes page of a change of 5 sequences, each with credits
    and a reprint link, runs as many statements as that of a change of 2,
    apart from the reads of characters and groups (CHARACTER_READ). In an
    edit the links are those of an approved change, kept by the edit.
    """
    origin_issue = _add_issue(any_added_issue, editor, '99')
    issues = (any_added_issue, _another_issue(editor, any_added_issue))
    counts = {}
    for issue, n in zip(issues, SIZES):
        changeset = _change(client, editor, people, issue, n, origin_issue,
                            kind)
        assert changeset.storyrevisions.count() == n
        counts[n] = _statements(client, editor, changeset)
    assert counts[SIZES[0]] == counts[SIZES[1]], counts


def _links_to_issue(changeset, target_issue):
    """
    Give each sequence of changeset a new link to the whole target_issue,
    so that the page names target_issue, the issue at the target side of
    each link.
    """
    for revision in changeset.storyrevisions.all():
        ReprintRevision.objects.create(
          changeset=changeset, origin=revision.story,
          origin_revision=revision, origin_issue=revision.issue,
          target_issue=target_issue)


@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_compare_reads_do_not_grow_with_the_links_from_the_sequences(
        client, editor, people, any_added_issue, kind):
    """
    The same count for links from each sequence to a whole other issue:
    the page names the issue at the target side of each link, with its
    publisher code number (Issue._publisher_code_suffix), read together
    for the page and not once for each link.
    """
    target_issue = _add_issue(any_added_issue, editor, '99')
    issues = (any_added_issue, _another_issue(editor, any_added_issue))
    counts = {}
    for issue, n in zip(issues, SIZES):
        changeset = _add(client, editor, issue, n, people)
        _links_to_issue(changeset, target_issue)
        if kind == 'edit':
            changeset = _reserve_again(client, editor, changeset)
            first = changeset.storyrevisions.get(sequence_number=0)
            first.inks = 'Other Inker'
            first.save()
        assert changeset.storyrevisions.count() == n
        counts[n] = _statements(client, editor, changeset)
    assert counts[SIZES[0]] == counts[SIZES[1]], counts


def _dated(issue, key_date):
    """issue with key_date, as approved on the site."""
    Issue.objects.filter(id=issue.id).update(key_date=key_date)
    return Issue.objects.get(id=issue.id)


@pytest.fixture
def stories(editor, any_added_issue):
    """
    'Story S' and 'Story T' of the issue that the tests change, and one
    story in each of five other issues. The key dates of the five issues
    go down as their ids go up; the issues of 'Story C' and 'Story E'
    share a key date.
    """
    base = _dated(any_added_issue, '1947-01-00')
    found = {'S': _add_story(base, editor, 0, 'Story S'),
             'T': _add_story(base, editor, 1, 'Story T')}
    after = base
    for name, key_date in (('A', '1960-01-00'), ('B', '1955-01-00'),
                           ('C', '1950-01-00'), ('D', '1945-01-00'),
                           ('E', '1950-01-00')):
        after = _dated(_add_issue(after, editor,
                                  str(Issue.objects.count() + 100)),
                       key_date)
        found[name] = _add_story(after, editor, 0, 'Story %s' % name)
    found['base'] = base
    return found


def _new_link(changeset, origin, target):
    """A new reprint link of origin in target, added by changeset."""
    return ReprintRevision.objects.create(
      changeset=changeset, origin=origin, origin_issue=origin.issue,
      target=target, target_issue=target.issue)


def _edited_link(changeset, saved, **values):
    """
    The revision of the saved reprint link in changeset, which holds its
    lock as the reprint pages do, with values set.
    """
    RevisionLock.objects.create(locked_object=saved, changeset=changeset)
    link = ReprintRevision.clone(data_object=saved, changeset=changeset)
    for field, value in values.items():
        setattr(link, field, value)
    link.save()
    return link


def _reprint_cells(response):
    """
    The cells of the 'Reprint Links' rows of the page, in the order of the
    page: the issue first, then the sequences. In an edit each row has the
    cell of the previous revision, then the cell of the change.
    """
    rows = re.findall(r'Reprint Links </td>(.*?)</tr>',
                      response.content.decode(), re.S)
    assert rows
    return [re.findall(r'<td>(.*?)</td>', row, re.S) for row in rows]


def _items(cell, names):
    """
    The links listed in cell: those of the change, then those it keeps.
    Each link is its direction, the name of the story it names and its
    marks.
    """
    parts = cell.split(NOT_PART)
    if len(parts) == 1:
        parts.append('')
    found = []
    for part in parts:
        links = []
        for item in re.findall(r'<li>(.*?)</li>', part, re.S):
            anchor = re.search(r'#(\d+)"', item)
            link = [item.split()[0],
                    names[int(anchor.group(1))] if anchor else 'issue']
            for mark in ('[ADDED]', '[DELETED]', '[Changed Notes]',
                         'reserved in a different changeset'):
                if mark in item:
                    link.append(mark)
            links.append(tuple(link))
        found.append(links)
    return found


def _names(stories):
    """The name of each story of the stories fixture, by its id."""
    return {story.id: name for name, story in stories.items()
            if name != 'base'}


def test_compare_keeps_the_order_of_the_kept_links(client, editor, stories):
    """
    The links of other approved changes that an edit keeps are listed
    in the order that beta gives them today: first the links from the
    sequence, then those to it, each part by id. On beta the filter
    sends a UNION of the two parts with no ORDER BY around it; MySQL
    drops the ORDER BY key_date of each part, which has no LIMIT, and
    reads each part by its index on origin_id or target_id, so the ids
    come in order without MySQL promising it. The key dates of the
    issues go against the ids, so a list by key date fails.
    """
    s = stories
    for origin, target in ((s['S'], s['A']), (s['B'], s['S']),
                           (s['S'], s['C']), (s['D'], s['S']),
                           (s['S'], s['E'])):
        _add_reprint(editor, origin, target)
    changeset = _reserve(client, editor, s['base'])

    cells = _reprint_cells(_compare(client, editor, changeset))

    kept = [('in', 'A'), ('in', 'C'), ('in', 'E'), ('from', 'B'),
            ('from', 'D')]
    previous, current = cells[1]
    assert _items(previous, _names(s)) == [[], kept]
    assert _items(current, _names(s)) == [[], kept]


def _issue_items(cell, stories):
    """
    The links listed in cell, as _items gives them, for links of whole
    issues: each link is its direction and the name of the story of the
    stories fixture whose issue it names.
    """
    names = {story.issue_id: name for name, story in stories.items()
             if name != 'base'}
    parts = cell.split(NOT_PART)
    if len(parts) == 1:
        parts.append('')
    return [[(item.split()[0],
              names[int(re.search(r'/issue/(\d+)/', item).group(1))])
             for item in re.findall(r'<li>(.*?)</li>', part, re.S)]
            for part in parts]


def test_compare_keeps_the_order_of_the_kept_links_of_an_issue(
        client, editor, stories):
    """
    The links of other approved changes that an issue edit keeps are
    listed as for a sequence: first the links from the issue, then those
    to it, each part by id. The links join the whole issues; the key
    dates of the issues go against the ids, so a list by key date or one
    that mixes the two parts fails.
    """
    s = stories
    base = s['base']
    for origin, target in ((base, s['A'].issue), (s['B'].issue, base),
                           (base, s['C'].issue), (s['D'].issue, base),
                           (base, s['E'].issue)):
        moved_tests._approved_change(editor, ReprintRevision,
                                     origin_issue=origin,
                                     target_issue=target)
    changeset = _reserve(client, editor, base)

    cells = _reprint_cells(_compare(client, editor, changeset))

    kept = [('in', 'A'), ('in', 'C'), ('in', 'E'), ('from', 'B'),
            ('from', 'D')]
    previous, current = cells[0]
    assert _issue_items(previous, s) == [[], kept]
    assert _issue_items(current, s) == [[], kept]


def _to_itself(link, origin_issue, origin=None):
    """
    The approved revision link and its reprint, changed to join
    origin_issue, or the story origin, to itself, as a link saved before
    ReprintRevision.save refused a link within an issue (#743, which left
    the old links in place). The update skips that check, as those old
    rows did.
    """
    values = {'target_issue': origin_issue}
    if origin is not None:
        values['target'] = origin
    ReprintRevision.objects.filter(id=link.id).update(**values)
    Reprint.objects.filter(id=link.reprint_id).update(**values)


def test_compare_lists_an_old_link_of_an_issue_to_itself_once(
        client, editor, stories):
    """
    An old kept link from an issue to the same issue is in both parts of
    the kept links of the issue, from it and to it. The page lists it
    once, in the first part, as beta lists it: beta's UNION drops the
    second row because the two rows are equal.
    """
    s = stories
    base = s['base']
    link = moved_tests._approved_change(editor, ReprintRevision,
                                        origin_issue=base,
                                        target_issue=s['A'].issue)
    _to_itself(link, base)
    moved_tests._approved_change(editor, ReprintRevision,
                                 origin_issue=s['B'].issue,
                                 target_issue=base)
    changeset = _reserve(client, editor, base)

    cells = _reprint_cells(_compare(client, editor, changeset))

    named = {'itself': s['S'], 'B': s['B']}
    kept = [('in', 'itself'), ('from', 'B')]
    previous, current = cells[0]
    assert _issue_items(previous, named) == [[], kept]
    assert _issue_items(current, named) == [[], kept]


def test_compare_lists_an_old_link_of_a_sequence_to_itself_once(
        client, editor, stories):
    """
    An old kept link from a sequence to the same sequence is in both
    parts of the kept links of the sequence. The page lists it once, in
    the first part, as beta lists it.
    """
    s = stories
    _add_reprint(editor, s['S'], s['A'])
    _to_itself(ReprintRevision.objects.get(origin=s['S']),
               s['base'], s['S'])
    _add_reprint(editor, s['B'], s['S'])
    changeset = _reserve(client, editor, s['base'])

    cells = _reprint_cells(_compare(client, editor, changeset))

    kept = [('in', 'S'), ('from', 'B')]
    previous, current = cells[1]
    assert _items(previous, _names(s)) == [[], kept]
    assert _items(current, _names(s)) == [[], kept]


def test_compare_keeps_the_order_of_the_links_of_the_change(
        client, editor, stories):
    """
    The links that the change adds are listed by the key date of the issue
    of their origin, then by id, as on beta. The ids of the links go
    against the key dates, and two pairs of links share a key date.
    """
    s = stories
    changeset = _reserve(client, editor, s['base'])
    for origin, target in ((s['S'], s['A']), (s['B'], s['S']),
                           (s['D'], s['S']), (s['S'], s['C']),
                           (s['E'], s['S']), (s['C'], s['S'])):
        _new_link(changeset, origin, target)

    cells = _reprint_cells(_compare(client, editor, changeset))

    added = [('from', 'D', '[ADDED]'), ('in', 'A', '[ADDED]'),
             ('in', 'C', '[ADDED]'), ('from', 'E', '[ADDED]'),
             ('from', 'C', '[ADDED]'), ('from', 'B', '[ADDED]')]
    previous, current = cells[1]
    assert _items(previous, _names(s)) == [[], []]
    assert _items(current, _names(s)) == [added, []]


@pytest.fixture
def tricky(client, editor, stories):
    """
    An edit of the issue of 'Story S' and 'Story T' with each kind of
    reprint link that Compare Changes lists, and a new sequence:
    - 'Story S' gets a new link to 'Story A', its link from 'Story C'
      gets new notes, and it keeps its link to 'Story D';
    - the change deletes the link of 'Story T' to 'Story B', and 'Story T'
      keeps its link from 'Story E', which another open change edits;
    - the new sequence 'Story N' gets a new link from 'Story E'.
    """
    s = stories
    from_c = _add_reprint(editor, s['C'], s['S'])
    _add_reprint(editor, s['S'], s['D'])
    to_b = _add_reprint(editor, s['T'], s['B'])
    held = _add_reprint(editor, s['E'], s['T'])
    other = Changeset.objects.create(state=states.OPEN, indexer=editor,
                                     change_type=CTYPES['reprint'])
    _edited_link(other, held, notes='Other Notes')

    changeset = _reserve(client, editor, s['base'])
    _new_link(changeset, s['S'], s['A'])
    _edited_link(changeset, from_c, notes='Changed Notes')
    _edited_link(changeset, to_b, deleted=True)
    new = StoryRevision.objects.create(
      changeset=changeset, issue=s['base'], sequence_number=2,
      title='Story N', type=StoryType.objects.get(name='comic story'),
      page_count=1, no_script=True, no_pencils=True, no_inks=True,
      no_colors=True, no_letters=True, no_editing=True)
    ReprintRevision.objects.create(
      changeset=changeset, origin=s['E'], origin_issue=s['E'].issue,
      target_revision=new, target_issue=s['base'])
    return {'changeset': changeset, 'names': _names(s), 'new': new}


def _approve(changeset, editor, state):
    """changeset submitted for approval, then approved if state says so."""
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    if state == 'approved':
        changeset.assign(approver=editor, notes='')
        changeset = Changeset.objects.get(id=changeset.id)
        changeset.approve(notes='')
        changeset = Changeset.objects.get(id=changeset.id)
    assert changeset.state == {'pending': states.PENDING,
                               'approved': states.APPROVED}[state]
    return changeset


# The links of the tricky change, for each sequence: the cell of the
# previous revision, then that of the change, each with the links of the
# change, then those it keeps. A link the change edits is listed in the
# previous cell as it was, without marks, and is no longer a kept one.
RESERVED = 'reserved in a different changeset'
TRICKY_CELLS = [
  # Story S
  [[[('from', 'C')], [('in', 'D')]],
   [[('in', 'A', '[ADDED]'), ('from', 'C', '[Changed Notes]')],
    [('in', 'D')]]],
  # Story T
  [[[('in', 'B')], [('from', 'E', RESERVED)]],
   [[('in', 'B', '[DELETED]')], [('from', 'E', RESERVED)]]],
  # Story N, new
  [[[('from', 'E', '[ADDED]')], []]],
]


@pytest.mark.parametrize('state', ['open', 'pending', 'approved'])
def test_compare_lists_each_kind_of_reprint_link(client, editor, tricky,
                                                 state):
    """
    Compare Changes lists the added, edited, deleted and kept links of the
    sequences of an open, pending and approved change, and the link that
    another change holds, as on beta.
    """
    changeset = tricky['changeset']
    if state != 'open':
        changeset = _approve(changeset, editor, state)

    cells = _reprint_cells(_compare(client, editor, changeset))

    assert [[_items(cell, tricky['names']) for cell in row]
            for row in cells[1:]] == TRICKY_CELLS


def _to_state(changeset, editor, state):
    """changeset in state: as it is when open, else discarded or approved."""
    if state == 'discarded':
        changeset.discard(discarder=editor, notes='')
        changeset = Changeset.objects.get(id=changeset.id)
        assert changeset.state == states.DISCARDED
    elif state != 'open':
        changeset = _approve(changeset, editor, state)
    return changeset


def _answers(changeset):
    """
    has_reprint_revisions() of each sequence revision of changeset, and the
    revisions for which the stored answers of reprint_checks() say yes.
    """
    checks = StoryRevision.reprint_checks(changeset)
    answers = {revision.id: revision.has_reprint_revisions()
               for revision in StoryRevision.objects.filter(
                 changeset=changeset)}
    return answers, checks['has_revisions']


STATES = ['open', 'pending', 'approved', 'discarded']


@pytest.mark.parametrize('state', STATES)
def test_stored_reprint_checks_answer_as_each_sequence(
        client, editor, tricky, state):
    """
    For the sequences of a change in each state, the stored answers of
    StoryRevision.reprint_checks() are those of has_reprint_revisions()
    of each sequence: the sequences with edited, deleted and added links,
    an unchanged one and a deleted one.
    """
    changeset = tricky['changeset']
    issue = changeset.issuerevisions.get().issue
    for number, title in ((3, 'Story U'), (4, 'Story V')):
        story = _add_story(issue, editor, number, title)
        RevisionLock.objects.create(locked_object=story, changeset=changeset)
        StoryRevision.clone(data_object=story, changeset=changeset)
    changeset.storyrevisions.get(story__title='Story V').toggle_deleted()
    changeset = _to_state(changeset, editor, state)

    answers, stored = _answers(changeset)

    assert len(answers) == 5
    assert {id for id, answer in answers.items() if answer} == stored
    assert sorted(answers.values()) == [False, False, True, True, True]


@pytest.mark.parametrize('state', STATES)
def test_stored_reprint_checks_answer_as_a_moved_sequence(
        client, logged_in_indexer, data, state):
    """
    The same for a sequence moved to the other issue of a change of two
    issues, whose links the change holds by the revision of the sequence.
    """
    changeset = _reserve_two_issues(client, data)
    _move_story(client, changeset, data['moved'], data['issue_b'])
    changeset = _to_state(changeset, logged_in_indexer, state)

    answers, stored = _answers(changeset)

    moved = StoryRevision.objects.get(changeset=changeset,
                                      story=data['moved'])
    assert answers[moved.id] is True
    assert {id for id, answer in answers.items() if answer} == stored


def test_compare_marks_only_the_held_link(client, editor, stories):
    """
    A kept link that another change holds is marked on the sequence, and
    only that link; a lock of another kind of object with the id of a kept
    link does not mark it.
    """
    s = stories
    held = _add_reprint(editor, s['S'], s['A'])
    free = _add_reprint(editor, s['B'], s['S'])
    _add_reprint(editor, s['D'], s['T'])
    other = Changeset.objects.create(state=states.OPEN, indexer=editor,
                                     change_type=CTYPES['reprint'])
    RevisionLock.objects.create(locked_object=held, changeset=other)
    RevisionLock.objects.create(
      content_type=ContentType.objects.get_for_model(StoryType),
      object_id=free.id, changeset=other)
    changeset = _reserve(client, editor, s['base'])

    cells = _reprint_cells(_compare(client, editor, changeset))

    for cell in cells[1]:
        assert _items(cell, _names(s)) == [
          [], [('in', 'A', RESERVED), ('from', 'B')]]
    for cell in cells[2]:
        assert _items(cell, _names(s)) == [[], [('from', 'D')]]


def _own_cells(changeset):
    """
    The cells of the 'Reprint Links' rows of the sequences, each found by
    compare_current_reprints for a new copy of the sequence revision and
    of its previous revision, which read their own links.
    """
    changeset = Changeset.objects.get(id=changeset.id)
    found = []
    for revision in StoryRevision.objects.filter(
            changeset=changeset).order_by('sequence_number', 'id'):
        row = [revision.previous()] if revision.previous() else []
        found.append([compare_current_reprints(object_type, changeset)
                      for object_type in row + [revision]])
    return found


@pytest.mark.parametrize('state', STATES)
def test_compare_lists_the_links_that_each_sequence_reads(
        client, editor, tricky, state):
    """
    The links that Compare Changes lists for the sequences of the tricky
    change in each state are those that compare_current_reprints finds
    for each sequence and each previous revision alone.
    """
    changeset = _to_state(tricky['changeset'], editor, state)

    cells = _reprint_cells(_compare(client, editor, changeset))

    assert [[cell.strip() for cell in row] for row in cells[1:]] == \
        _own_cells(changeset)


def test_compare_lists_the_links_that_a_moved_sequence_reads(
        client, logged_in_indexer, data):
    """
    The same for the sequences of a change of two issues, one of them
    moved to the other issue.
    """
    changeset = _reserve_two_issues(client, data)
    _move_story(client, changeset, data['moved'], data['issue_b'])

    cells = _reprint_cells(_compare(client, logged_in_indexer, changeset))

    sequences = [[cell.strip() for cell in row] for row in cells
                 if any(data['links'][0] in cell for cell in row)]
    assert sequences
    assert all(row in _own_cells(changeset) for row in sequences)


def test_compare_skips_a_kept_link_approved_after_the_change(
        client, editor, stories):
    """
    The page of an approved change lists the links that the change kept
    when it was approved, and not a link of its sequence that a change
    approved after it added, as on beta (a kept link is one of a change
    approved before the compared change).
    """
    s = stories
    _add_reprint(editor, s['S'], s['C'])
    changeset = _approve(_reserve(client, editor, s['base']), editor,
                         'approved')
    _add_reprint(editor, s['S'], s['A'])

    cells = _reprint_cells(_compare(client, editor, changeset))

    for cell in cells[1]:
        assert _items(cell, _names(s)) == [[], [('in', 'C')]]


def test_compare_skips_a_kept_link_deleted_before_the_change(
        client, editor, stories):
    """
    A link of the sequence that a change approved before the compared
    change deleted is not listed among the kept links, as on beta (the
    kept links exclude deleted link revisions).
    """
    s = stories
    _add_reprint(editor, s['S'], s['A'])
    gone = _add_reprint(editor, s['S'], s['C'])
    deletion = Changeset.objects.create(state=states.OPEN, indexer=editor,
                                        change_type=CTYPES['reprint'])
    _edited_link(deletion, gone, deleted=True)
    _approve(deletion, editor, 'approved')
    changeset = _reserve(client, editor, s['base'])

    cells = _reprint_cells(_compare(client, editor, changeset))

    for cell in cells[1]:
        assert _items(cell, _names(s)) == [[], [('in', 'A')]]


def _codes(issue, codes):
    """Publisher code numbers of issue: (number, type, deleted) each."""
    for number, number_type, deleted in codes:
        PublisherCodeNumber.objects.create(
          issue=issue, number=number, number_type=number_type,
          deleted=deleted)


def test_compare_shows_the_publisher_code_of_each_linked_issue(
        client, editor, stories):
    """
    The issue of each link of a sequence is named with its publisher code
    number when the issue has exactly one that is not deleted (the code
    number type with id 1), as Issue._publisher_code_suffix in
    apps/gcd/models/issue.py says, and as compare_current_reprints finds
    for the sequence alone. The issue of 'Story A' has one, with a deleted
    one and one of another type; that of 'Story B' has two; that of
    'Story C' has only a deleted one; that of 'Story D' has only one of
    another type. Each issue is in a kept link and in a link of the change.
    """
    s = stories
    publisher_code, _ = CodeNumberType.objects.get_or_create(
      pk=1, defaults={'name': 'Publisher code'})
    other_code = CodeNumberType.objects.create(name='Another code type')
    _codes(s['A'].issue, [('Code A', publisher_code, False),
                          ('Deleted A', publisher_code, True),
                          ('Other A', other_code, False)])
    _codes(s['B'].issue, [('First B', publisher_code, False),
                          ('Second B', publisher_code, False)])
    _codes(s['C'].issue, [('Deleted C', publisher_code, True)])
    _codes(s['D'].issue, [('Other D', other_code, False)])
    for name in ('A', 'B', 'C', 'D'):
        _add_reprint(editor, s['S'], s[name])
    changeset = _reserve(client, editor, s['base'])
    for name in ('A', 'B', 'C', 'D'):
        _new_link(changeset, s[name], s['S'])

    cells = _reprint_cells(_compare(client, editor, changeset))

    previous, current = cells[1]
    assert previous.count('(Code A)') == 1
    assert current.count('(Code A)') == 2
    for code in ('Deleted A', 'Other A', 'First B', 'Second B',
                 'Deleted C', 'Other D'):
        assert code not in previous + current
    assert [[cell.strip() for cell in row] for row in cells[1:]] == \
        _own_cells(changeset)
