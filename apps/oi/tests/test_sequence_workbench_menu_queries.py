"""
The reprint checks of the Actions menu of the sequence rows on the change
page of an issue (oi/bits/sequence_menu.html): the same entries as before,
and a number of queries that does not grow with the sequences.

Sources: the user's speed rule in the workspace rules ("the queries of a
request few and constant in the items, never proportional to them"); the
plan of the piece menu-reprint-checks-once (piano-S713-S721-2026-12-13.md,
section 2.3, tests 1-3) and its design (decisione-O1-O2-v2.md section 5,
points 3-5; decisione-O1-O2-v2-verifica.md detail 6: a link to a whole
issue, with no target story, counts as a reprint).

The expected menu entries are not written by hand: they come from running
the delete conditions of the menu as it was before this piece (lines 15-19
of oi/bits/sequence_menu.html at f88013d43, kept verbatim in
``TODAYS_DELETE_ENTRY``) on the same rows.
"""

import json
import re
from collections import Counter
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.template import Context, Template
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Story, StoryType
from apps.gcd.models.story import STORY_TYPES
from apps.oi.models import ReprintRevision, StoryRevision
from apps.oi.sequence_workbench import migrate_all_credits, sequence_version
from apps.oi.tests.test_moved_sequence_reprints import (
    _add_issue, _add_reprint, _approved_change)
from apps.oi.tests import test_sequence_workbench as bench

# The fixtures and request helpers of the workbench tests: the change of
# one issue with one saved sequence, and the Quick Add request.
reference_types = bench.reference_types
workbench = bench.workbench
add_request = bench.add_request
json_post = bench.json_post

# The delete conditions of the menu before this piece, verbatim from
# oi/bits/sequence_menu.html at f88013d43 (lines 15, 17 and 19), with the
# entries' names in place of their links and forms.
TODAYS_DELETE_ENTRY = Template(
    '{% if not story.story and not story.has_reprint_revisions %}'
    'Delete Sequence'
    '{% elif story.issue and story.deletable %}'
    'Mark To Delete'
    '{% endif %}')

DELETE = '>Delete Sequence</a>'
MARK = '>Mark To Delete</button>'


def todays_entry(row_id):
    """The delete entry the menu before this piece offers for the row."""
    story = StoryRevision.objects.get(pk=row_id)
    return TODAYS_DELETE_ENTRY.render(Context({'story': story})).strip()


def menu_entry(menu_html):
    """The delete entry offered by one rendered Actions menu, or ''."""
    if DELETE in menu_html:
        return 'Delete Sequence'
    if MARK in menu_html:
        return 'Mark To Delete'
    return ''


def menu_entries(html):
    """The delete entry of each Actions menu in html, by row id."""
    return {int(row_id): menu_entry(menu) for row_id, menu in re.findall(
        r'<div id="sequence-menu-(\d+)"(.*?)</div>', html, re.S)}


def edit_page(client, changeset):
    """The edit page of the change and the queries that built it."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('edit', kwargs={'id': changeset.pk}))
    assert response.status_code == 200
    return response.content.decode(), queries


def query_texts(queries):
    """
    The queries by text, with numbers, lists of numbers and savepoint
    names left out, to show which ones run more often.
    """
    texts = Counter()
    for query in queries.captured_queries:
        sql = re.sub(r'\bs\w+_x\w+', 'S', query['sql'])
        sql = re.sub(r'\b\d+\b', 'N', sql)
        texts[re.sub(r'\((?:\(?N\)?, )*\(?N\)?\)', '(N...)', sql)] += 1
    return texts


def growth(fewer, more):
    """The query texts run a different number of times, as (fewer, more)."""
    fewer, more = query_texts(fewer), query_texts(more)
    return {sql[:200]: (fewer[sql], more[sql]) for sql in fewer | more
            if fewer[sql] != more[sql]}


class Links:
    """
    Stories of other issues for the reprint links of the rows, and the
    helpers that put existing and new sequences in the change.
    """

    def __init__(self, changeset, issue, indexer):
        self.changeset = changeset
        self.issue = issue
        self.indexer = indexer
        self.other_issue = _add_issue(issue.issue, indexer, '99')
        self.count = 0
        # The sequence types a reprint check looks at, beyond comic story.
        for name in ('ad', 'preview', 'comics-form ad'):
            StoryType.objects.get_or_create(
                pk=STORY_TYPES[name],
                defaults={'name': name, 'sort_code': STORY_TYPES[name]})

    def story(self, issue=None, type_name='comic story'):
        """A new approved story, in the other issue unless one is given."""
        self.count += 1
        issue = issue or self.other_issue
        revision = _approved_change(
            self.indexer, StoryRevision, issue=issue,
            sequence_number=50 + self.count,
            title='Story %d' % self.count,
            type=StoryType.objects.get(pk=STORY_TYPES[type_name]),
            feature='Test Feature', page_count=8, script='Writer',
            pencils='Penciller', inks='Inker', no_colors=True,
            letters='Letterer', no_editing=True)
        return Story.objects.get(id=revision.story.id)

    def existing_row(self, type_name='comic story'):
        """
        An approved story of the issue of the change, and its revision in
        the change: a row with a saved story.
        """
        story = self.story(Issue.objects.get(pk=self.issue.issue_id),
                           type_name)
        revision = StoryRevision.clone(data_object=story,
                                       changeset=self.changeset)
        revision.sequence_number = self.changeset.storyrevisions.count()
        revision.save()
        return story, revision

    def new_row(self, model):
        """A new sequence of the change, without a saved story."""
        revision = StoryRevision.clone_revision(model, self.changeset,
                                                self.issue)
        revision.sequence_number = self.changeset.storyrevisions.count()
        revision.save()
        return revision

    def reprint(self, origin, target=None, target_issue=None):
        """An approved reprint link; without a target, to a whole issue."""
        if target is not None:
            return _add_reprint(self.indexer, origin, target)
        _approved_change(self.indexer, ReprintRevision, origin=origin,
                         origin_issue=origin.issue, target=None,
                         target_issue=target_issue)

    def pending_reprint(self, **values):
        """A reprint link added in the change, not approved yet."""
        revision = ReprintRevision(changeset=self.changeset, **values)
        revision.save()
        return revision


def linked_rows(links, model):
    """
    Add four rows: an origin and a target of approved reprints, an origin
    of a reprint added in the change and a new sequence with a reprint
    added in the change.
    """
    origin, _ = links.existing_row()
    links.reprint(origin, links.story())
    target, _ = links.existing_row()
    links.reprint(links.story(), target)
    pending, _ = links.existing_row()
    links.pending_reprint(origin=pending, origin_issue=pending.issue,
                          target=links.story(),
                          target_issue=links.other_issue)
    added = links.new_row(model)
    links.pending_reprint(origin_revision=added, origin_issue=added.issue,
                          target=links.story(),
                          target_issue=links.other_issue)


def two_linked_rows(links, story):
    """
    The change page with two sequences: the workbench story, origin of an
    approved reprint and of a reprint added in the change, and a target of
    an approved reprint.
    """
    story.sequence_number = 0
    story.save()
    links.reprint(story.story, links.story())
    links.pending_reprint(origin=story.story, origin_issue=story.story.issue,
                          target=links.story(),
                          target_issue=links.other_issue)
    target, _ = links.existing_row()
    links.reprint(links.story(), target)


def test_edit_page_queries_do_not_grow_with_linked_sequences(workbench,
                                                             client):
    """
    Test 1 of the plan: the change page makes the same number of queries
    with 2 and with 6 sequences, the rows linked by approved reprints in
    both directions and by reprints added in the change, one of them on a
    new sequence.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    links = Links(changeset, issue, user)
    two_linked_rows(links, story)
    html, two_rows = edit_page(client, changeset)
    assert len(menu_entries(html)) == 2
    linked_rows(links, story)
    html, six_rows = edit_page(client, changeset)
    assert len(menu_entries(html)) == 6
    assert len(six_rows) == len(two_rows), growth(two_rows, six_rows)


def test_menu_offers_the_same_delete_entries_as_before(workbench, client):
    """
    Test 2 of the plan: for each kind of row the menu offers Delete
    Sequence, Mark To Delete or neither exactly as the menu before this
    piece does on the same rows.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    links = Links(changeset, issue, user)
    rows = {}
    _, rows['no links'] = links.existing_row()
    origin, rows['origin of a reprint'] = links.existing_row()
    links.reprint(origin, links.story())
    for type_name in ('comic story', 'preview'):
        ad_origin, rows['%s, reprinted only in an ad' % type_name] = \
            links.existing_row(type_name)
        links.reprint(ad_origin, links.story(type_name='ad'))
    target, rows['target of a reprint'] = links.existing_row()
    links.reprint(links.story(), target)
    pending, rows['origin of a reprint added in the change'] = \
        links.existing_row()
    links.pending_reprint(origin=pending, origin_issue=pending.issue,
                          target=links.story(),
                          target_issue=links.other_issue)
    pending_target, rows['target of a reprint added in the change'] = \
        links.existing_row()
    links.pending_reprint(origin=links.story(),
                          origin_issue=links.other_issue,
                          target=pending_target,
                          target_issue=pending_target.issue)
    rows['new, no links'] = links.new_row(story)
    rows['new, reprint added in the change'] = links.new_row(story)
    links.pending_reprint(
        origin_revision=rows['new, reprint added in the change'],
        origin_issue=rows['new, reprint added in the change'].issue,
        target=links.story(), target_issue=links.other_issue)
    for saved, changed in (('comic story', 'preview'),
                           ('preview', 'comic story')):
        retyped, revision = links.existing_row(saved)
        links.reprint(retyped, links.story(type_name='ad'))
        revision.type = StoryType.objects.get(pk=STORY_TYPES[changed])
        revision.save()
        rows['saved as %s, now %s, reprinted in an ad' % (saved,
                                                          changed)] = revision
    to_issue, rows['origin of a link to a whole issue'] = \
        links.existing_row()
    links.reprint(to_issue, target_issue=links.other_issue)

    html, _ = edit_page(client, changeset)
    shown = menu_entries(html)
    expected = {name: todays_entry(row.pk) for name, row in rows.items()}
    # The rows cover every entry of the menu before this piece, and the
    # pairs that only the saved type or the missing target tell apart.
    assert set(expected.values()) == {'Delete Sequence', 'Mark To Delete',
                                      ''}
    for one, other in (
            ('comic story, reprinted only in an ad',
             'preview, reprinted only in an ad'),
            ('saved as comic story, now preview, reprinted in an ad',
             'saved as preview, now comic story, reprinted in an ad'),
            ('no links', 'origin of a link to a whole issue')):
        assert expected[one] != expected[other], (one, other)
    assert {name: shown[row.pk] for name, row in rows.items()} == expected


def test_menu_of_a_new_sequence_reprinted_in_the_change(workbench, client):
    """
    A new sequence that is the target of a reprint added in the change
    (the link has target_revision set) gets neither delete entry, exactly
    as the menu before this piece: has_reprint_revisions() and deletable()
    of StoryRevision look at the links of the change on both sides. No
    link of this change starts from a new sequence, so the check on the
    targets of the links is the only one that keeps the row from Mark To
    Delete. Plan item: a new sequence with a reprint in the change.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    links = Links(changeset, issue, user)
    added = links.new_row(story)
    links.pending_reprint(origin=links.story(),
                          origin_issue=links.other_issue,
                          target_revision=added, target_issue=added.issue)
    expected = {row.pk: todays_entry(row.pk)
                for row in changeset.storyrevisions.all()}
    assert expected[added.pk] == ''
    assert expected[story.pk] == 'Mark To Delete'
    html, _ = edit_page(client, changeset)
    assert menu_entries(html) == expected


def test_menu_of_a_comics_form_ad_reprinted_in_an_ad(workbench, client):
    """
    A saved comics-form ad reprinted in an ad keeps the reprint, like a
    preview, while a comic story reprinted only in an ad does not: the
    menu offers the same entries as the menu before this piece. Source:
    Story.has_reprints in apps/gcd/models/story.py, which ignores the ad
    targets except for a preview or a comics-form ad.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    links = Links(changeset, issue, user)
    rows = {}
    for type_name in ('comic story', 'comics-form ad'):
        origin, rows[type_name] = links.existing_row(type_name)
        links.reprint(origin, links.story(type_name='ad'))
    expected = {name: todays_entry(row.pk) for name, row in rows.items()}
    assert expected == {'comic story': 'Mark To Delete',
                        'comics-form ad': ''}
    html, _ = edit_page(client, changeset)
    shown = menu_entries(html)
    assert {name: shown[row.pk] for name, row in rows.items()} == expected


def fresh(user):
    """
    The user as a new request loads it, without the permissions an
    earlier request cached on the object.
    """
    return User.objects.get(pk=user.pk)


def added_row_queries(changeset, issue, user, story):
    """The queries of Quick Add and of Duplicate Sequence, one row each."""
    counts = []
    for extra in ({}, {'duplicate': story.pk}):
        request_user = fresh(user)
        with CaptureQueriesContext(connection) as queries:
            response = add_request(changeset, issue, request_user, **extra)
        assert response.status_code == 200, response.content
        assert 'sequence-menu-' in json.loads(response.content)['row_html']
        counts.append(queries)
    return counts


def migration_queries(changeset, user):
    """The queries of a credit migration that sends back every row."""
    request = json_post('/migrate/', {'version': sequence_version(changeset)})
    request.user = fresh(user)
    with patch.object(StoryRevision, 'migrate_credits', autospec=True), \
            patch.object(StoryRevision, 'migrate_feature', autospec=True), \
            CaptureQueriesContext(connection) as queries:
        response = migrate_all_credits(request, changeset.pk)
    assert response.status_code == 200, response.content
    return queries, len(json.loads(response.content)['rows'])


def test_rows_sent_back_make_the_same_queries_with_more_sequences(workbench):
    """
    Test 3 of the plan: the rows sent back after Quick Add and Duplicate
    Sequence, and after a credit migration (row_context serves all three),
    cost the same number of queries with fewer and with more linked
    sequences in the change.
    """
    changeset, issue, story, user = workbench
    links = Links(changeset, issue, user)
    two_linked_rows(links, story)
    fewer_added = added_row_queries(changeset, issue, user, story)
    fewer_migrated, fewer_rows = migration_queries(changeset, user)
    linked_rows(links, story)
    more_added = added_row_queries(changeset, issue, user, story)
    more_migrated, more_rows = migration_queries(changeset, user)
    # two rows from the first Quick Add and Duplicate, four linked ones
    assert more_rows == fewer_rows + 6
    for name, fewer, more in (
            ('Quick Add', fewer_added[0], more_added[0]),
            ('Duplicate Sequence', fewer_added[1], more_added[1]),
            ('credit migration', fewer_migrated, more_migrated)):
        assert len(more) == len(fewer), (name, growth(fewer, more))
