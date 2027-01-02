"""
Submit Changes for Approval compares each sequence of an issue change two
times, or three times when the change has 0 IMPs. The reprint links of an
unchanged sequence are read for all sequences together, not once for each
sequence and comparison; the sequences that Submit validates stay the
same.

Sources: the speed rule of the site ("the queries of a request few and
constant in the items, never proportional to them"); the validation of
the sequences that a change edits, and only those, as in
test_submission_validation.py
(test_submission_validation_skips_unchanged_invalid_story). A sequence
whose reprint links the change edits is a changed sequence
(Revision.compare_changes in apps/oi/models.py).
"""

import re

import pytest

from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Story, StoryType
from apps.gcd.models.story import STORY_TYPES
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, ReprintRevision, StoryRevision
from apps.oi.tests.test_moved_sequence_reprints import (
    _add_issue, _add_reprint, _add_story)
from apps.oi.tests.test_submission_validation import (
    _add_feature_object, _request_for)
from apps.oi.views import submit

pytestmark = pytest.mark.django_db

# The numbers of unchanged sequences next to the one changed sequence.
SIZES = (2, 10)
# What a comparison reads for the reprint links of one sequence: the
# reprint revisions of the change, the saved reprints, and the story of
# the sequence, read by its id.
READS = ('oi_reprint_revision', 'gcd_reprint', 'story by id')
STORY_BY_ID = re.compile(
    r'\bFROM `gcd_story` WHERE `gcd_story`\.`id` = \d+\b')


@pytest.fixture
def editor(any_indexer):
    """An editor who can reserve and look at every page."""
    # promotions of the indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        Group.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    return any_indexer


def _reserve(client, editor, issue):
    """The change of issue that the editor reserves on the site."""
    client.force_login(editor)
    response = client.post(reverse('reserve_revision',
                                   kwargs={'model_name': 'issue',
                                           'id': issue.id}))
    assert response.status_code == 302
    return Changeset.objects.get(issuerevisions__issue=issue,
                                 state=states.OPEN)


def _issue_change(client, editor, issue, unchanged):
    """
    The change of issue reserved on the site, with one sequence more than
    unchanged; the sequences are saved, in the order of their numbers.
    """
    for number in range(unchanged + 1):
        _add_story(issue, editor, number, 'Story %d' % number)
    return _reserve(client, editor, issue)


def _reads(queries):
    """The statements of queries for each of READS."""
    reads = dict.fromkeys(READS, 0)
    for query in queries.captured_queries:
        sql = query['sql']
        for table in READS[:2]:
            if re.search(r'\bFROM `%s`' % table, sql):
                reads[table] += 1
        if STORY_BY_ID.search(sql):
            reads['story by id'] += 1
    return reads


def _submit(client, changeset, comment):
    """Submit the change on the site; the statements and the change."""
    with CaptureQueriesContext(connection) as queries:
        response = client.post(reverse('submit', kwargs={'id': changeset.id}),
                               {'comments': comment})
    assert response.status_code == 302
    assert response.url == reverse('editing')
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING
    return _reads(queries), changeset.imps


def _issues(editor, any_added_issue):
    """One issue for each of SIZES, in the same series."""
    issues = [any_added_issue]
    while len(issues) < len(SIZES):
        issues.append(_add_issue(issues[-1], editor, str(len(issues) + 1)))
    return issues


@pytest.mark.parametrize('comment', ['', 'Title correction'])
def test_submit_reprint_reads_do_not_grow_with_the_sequences(
        client, editor, any_added_issue, comment):
    """
    The title of one sequence changes. Submit reads the reprint links
    with as many statements next to 10 unchanged sequences as next to 2,
    and the change gets the same IMPs. Without a comment Submit
    calculates the IMPs in the view, with a comment in
    Changeset.submit().
    """
    reads, imps = {}, {}
    for issue, unchanged in zip(_issues(editor, any_added_issue), SIZES):
        changeset = _issue_change(client, editor, issue, unchanged)
        changeset.storyrevisions.filter(sequence_number=0).update(
            title='Changed Title')
        reads[unchanged], imps[unchanged] = _submit(client, changeset,
                                                    comment)
    assert imps[SIZES[0]] == imps[SIZES[1]] > 0
    assert reads[SIZES[0]] == reads[SIZES[1]], reads


def test_submit_with_no_imps_reads_the_reprint_links_once(
        client, editor, any_added_issue):
    """
    The change only gives two sequences a new order: 0 IMPs, yet a change
    of the data, so Submit compares the sequences a third time to find
    it. The reprint links are read with as many statements next to 10
    unchanged sequences as next to 2.
    """
    reads, imps = {}, {}
    for issue, unchanged in zip(_issues(editor, any_added_issue), SIZES):
        changeset = _issue_change(client, editor, issue, unchanged)
        first = changeset.storyrevisions.get(sequence_number=0)
        second = changeset.storyrevisions.get(sequence_number=1)
        # the two sequences saved first, so the third comparison meets
        # the unchanged ones before it finds the new order
        response = client.post(
            reverse('reorder_stories', kwargs={'issue_id': issue.id,
                                               'changeset_id': changeset.id}),
            {'sequence_number_%d' % first.id: '2',
             'sequence_number_%d' % second.id: '1'})
        assert response.status_code == 302
        reads[unchanged], imps[unchanged] = _submit(client, changeset, '')
    assert imps == dict.fromkeys(SIZES, 0)
    assert reads[SIZES[0]] == reads[SIZES[1]], reads


@pytest.fixture
def legacy_invalid(any_edit_story_rev):
    """
    A sequence of an issue change with data that its form refuses today,
    the same in its previous revision, so the change does not edit it.
    """
    revision = any_edit_story_rev
    changeset = revision.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    feature = _add_feature_object(revision, revision.issue.series.language)
    revision.previous().feature_name.add(feature)
    return revision


def _other_story(revision, title):
    """A saved story of another issue of the series of revision."""
    issue = revision.issue
    other_issue = _add_issue(issue, revision.changeset.indexer,
                             str(Issue.objects.count() + 1))
    return _add_story(other_issue, revision.changeset.indexer, 1, title)


def _link(revision, kind):
    """
    In the change of revision, edit a reprint link of its story as kind
    says: a new link from it or to it, or a saved link of it that now
    starts at or goes to another story.
    """
    story = revision.story
    other = _other_story(revision, 'Other Story')
    changeset = revision.changeset
    if kind == 'new link from it':
        ReprintRevision.objects.create(
            changeset=changeset, origin=story, origin_issue=story.issue,
            target=other, target_issue=other.issue)
    elif kind == 'new link to it':
        ReprintRevision.objects.create(
            changeset=changeset, origin=other, origin_issue=other.issue,
            target=story, target_issue=story.issue)
    else:
        third = _other_story(revision, 'Third Story')
        if kind == 'its link moved to another origin':
            saved = _add_reprint(changeset.indexer, story, other)
        else:
            saved = _add_reprint(changeset.indexer, other, story)
        link = ReprintRevision.clone(data_object=saved, changeset=changeset)
        if kind == 'its link moved to another origin':
            link.origin, link.origin_issue = third, third.issue
        else:
            link.target, link.target_issue = third, third.issue
        link.save()
        assert link.reprint == saved


@pytest.mark.parametrize('kind', [
    'new link from it', 'new link to it',
    'its link moved to another origin', 'its link moved to another target'])
def test_submit_validates_a_sequence_whose_reprint_link_the_change_edits(
        legacy_invalid, any_indexer, kind):
    """
    The change edits only a reprint link of the sequence: the sequence is
    changed, so Submit validates it, refuses the change and names the
    sequence.
    """
    _link(legacy_invalid, kind)

    response = submit.__wrapped__(_request_for(any_indexer),
                                  legacy_invalid.changeset.id)

    changeset = Changeset.objects.get(id=legacy_invalid.changeset.id)
    assert response.status_code == 200
    assert changeset.state == states.OPEN
    content = response.content.decode()
    assert 'invalid issue or sequence data' in content
    assert reverse('edit_revision',
                   kwargs={'model_name': 'story',
                           'id': legacy_invalid.id}) in content
    assert 'Either use the text feature field or the database objects.' \
        in content


def test_submit_skips_a_sequence_whose_reprint_links_stay(
        legacy_invalid, any_indexer):
    """
    The change edits a reprint link of another sequence of the issue
    only: the legacy data of the unchanged sequence does not stop the
    submission.
    """
    changeset = legacy_invalid.changeset
    other = _add_story(legacy_invalid.issue, changeset.indexer, 2,
                       'Second Story')
    other_revision = StoryRevision.clone(data_object=other,
                                         changeset=changeset)
    _link(other_revision, 'new link from it')

    response = submit.__wrapped__(_request_for(any_indexer), changeset.id)

    changeset = Changeset.objects.get(id=changeset.id)
    assert response.status_code == 302
    assert changeset.state == states.PENDING


# The statements of IssueRevision.has_reprint_revisions, which asks for
# the links of the whole issue: they filter on the issue of a link.
ISSUE_LINKS = re.compile(r'`(origin|target)_issue_id` = \d+')
# The read of the reprint revisions of the change themselves, which
# Submit compares like its other revisions.
LINK_ROWS = re.compile(r'^SELECT `oi_reprint_revision`\.`id`, ')
# The IMPs of each case of _linked_change, as the change had them before
# Submit read the reprint links of all sequences with one statement.
LINKED_IMPS = {'without a comment': 4, 'with a comment': 4,
               'with no imps': 0}
# The sequence numbers of the sequences that each case of _linked_change
# edits; Submit asks for the reprint links of the others.
LINKED_EDITS = {'without a comment': (0, 5), 'with a comment': (0, 5),
                'with no imps': (0, 1)}
# The id of a story read by its id.
STORY_ID = re.compile(r'\bFROM `gcd_story` WHERE `gcd_story`\.`id` = (\d+)\b')


def _linked_change(client, editor, issue, case):
    """
    The change of issue reserved on the site, with 11 saved sequences.
    Saved reprint links name three of them: one is an origin, one is a
    target, one is the origin of a link to an advertisement. Unless case
    is 'with no imps', the change edits the issue, the title of the first
    sequence and adds a reprint link from the sixth sequence; with no
    imps it only gives the first two sequences a new order, and checks
    that the second comes before the first.
    """
    stories = [_add_story(issue, editor, number, 'Story %d' % number)
               for number in range(11)]
    other_issue = _add_issue(issue, editor, 'Other')
    other = _add_story(other_issue, editor, 1, 'Other Story')
    advert = _add_story(other_issue, editor, 2, 'Advert')
    advert.type = StoryType.objects.get(id=STORY_TYPES['ad'])
    advert.save()
    _add_reprint(editor, stories[2], other)
    _add_reprint(editor, other, stories[3])
    _add_reprint(editor, stories[4], advert)
    changeset = _reserve(client, editor, issue)
    if case == 'with no imps':
        first = changeset.storyrevisions.get(sequence_number=0)
        second = changeset.storyrevisions.get(sequence_number=1)
        response = client.post(
            reverse('reorder_stories', kwargs={'issue_id': issue.id,
                                               'changeset_id': changeset.id}),
            {'sequence_number_%d' % first.id: '2',
             'sequence_number_%d' % second.id: '1'})
        assert response.status_code == 302
        order = list(changeset.storyrevisions.order_by(
            'sequence_number', 'id').values_list('id', flat=True))
        assert order[:2] == [second.id, first.id]
        return changeset
    changeset.issuerevisions.update(notes='Changed Notes')
    changeset.storyrevisions.filter(sequence_number=0).update(
        title='Changed Title')
    ReprintRevision.objects.create(
        changeset=changeset, origin=stories[5], origin_issue=issue,
        target=other, target_issue=other_issue)
    return changeset


@pytest.mark.parametrize('case', list(LINKED_IMPS))
def test_submit_reads_the_reprint_links_of_all_sequences_once(
        client, editor, any_added_issue, case):
    """
    Submit reads the reprint links of the sequences of the change with
    one statement for all of them, next to the statements that ask for
    the links of the whole issue; it reads the story of no unchanged
    sequence by its id, and the change gets the IMPs it had before.
    """
    changeset = _linked_change(client, editor, any_added_issue, case)
    unchanged = set(Story.objects.filter(issue=any_added_issue).exclude(
        title__in=['Story %d' % number for number in LINKED_EDITS[case]])
        .values_list('id', flat=True))
    with CaptureQueriesContext(connection) as queries:
        response = client.post(reverse('submit', kwargs={'id': changeset.id}),
                               {'comments': 'Title correction'
                                if case == 'with a comment' else ''})
    assert response.status_code == 302
    assert response.url == reverse('editing')
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING
    links = [query['sql'] for query in queries.captured_queries
             if re.search(r'\bFROM `(oi_reprint_revision|gcd_reprint)`',
                          query['sql'])
             and not ISSUE_LINKS.search(query['sql'])
             and not LINK_ROWS.search(query['sql'])]
    assert len(links) == 1, links
    read = {int(story_id) for query in queries.captured_queries
            for story_id in STORY_ID.findall(query['sql'])}
    assert not read & unchanged, read
    assert changeset.imps == LINKED_IMPS[case]
