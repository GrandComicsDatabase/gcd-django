"""
The reprint checks of the sequence list on the change page of an issue
(oi/edit/issue_changeset.html): the same Remove New Sequence and Mark To
Delete buttons as before, and a number of queries that does not grow with
the sequences.

Sources: the speed rule of the site ("the queries of a request few and
constant in the items, never proportional to them"); the same checks of
the sequence menu in the changeset-inline-sequence-editor branch (#1268,
apps/oi/tests/test_sequence_workbench_menu_queries.py), whose helpers and
cases are taken over here for the list of beta.

The expected buttons are not written by hand: they come from running the
button conditions of the list as it was before this change (lines 219-238
of oi/edit/issue_changeset.html at f9a9d433a, kept verbatim in
``TODAYS_DELETE_BUTTON``) on the same rows.
"""

import re
from collections import Counter

import pytest

from django.contrib.auth.models import Permission
from django.db import connection
from django.template import Context, Template
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Story, StoryType
from apps.gcd.models.story import STORY_TYPES
from apps.oi.models import (
    CTYPES, IssueRevision, ReprintRevision, StoryRevision)
from apps.oi.tests.test_moved_sequence_reprints import (
    _add_issue, _add_reprint, _approved_change)

pytestmark = pytest.mark.django_db

# The button conditions of the list before this change, verbatim from
# oi/edit/issue_changeset.html at f9a9d433a (lines 219, 225, 235), with
# the buttons' names in place of their forms.
TODAYS_DELETE_BUTTON = Template(
    '{% if not story.story and not story.has_reprint_revisions %}'
    'Remove New Sequence'
    '{% else %}{% if story.issue %}{% if story.deletable %}'
    'Mark To Delete'
    '{% endif %}{% endif %}{% endif %}')

REMOVE = 'value="Remove New Sequence"'
MARK = 'value="Mark To Delete"'
ROW = re.compile(r'<tr class="max-sm:flex(.*?)</tr>', re.S)
ROW_ID = re.compile(r'id="edit_(\d+)"')

# The numbers of sequences at which the queries of the page are counted.
# From two sequences on the page offers Reorder Issue Sequences, and the
# condition of that button (oi/edit/issue_changeset.html, line 116) then
# skips two counts that it makes, once per page, for one sequence.
SIZES = (2, 5, 20, 50)


@pytest.fixture
def workbench(any_edit_story_rev, any_indexer):
    """
    The change of one issue with one saved sequence, and its indexer, who
    may reserve (the edit page asks for it).
    """
    story = any_edit_story_rev
    changeset = story.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    # The issue revision that any_edit_story_rev puts in the change: a
    # second clone of the issue would find no approved revision to follow.
    issue = changeset.issuerevisions.get(issue=story.issue)
    any_indexer.user_permissions.add(
        Permission.objects.get(codename='can_reserve'))
    return changeset, issue, story, any_indexer


def todays_button(row_id):
    """The delete button the list before this change shows for the row."""
    story = StoryRevision.objects.get(pk=row_id)
    return TODAYS_DELETE_BUTTON.render(Context({'story': story})).strip()


def row_button(row_html):
    """The delete button shown in one rendered row of the list, or ''."""
    if REMOVE in row_html:
        return 'Remove New Sequence'
    if MARK in row_html:
        return 'Mark To Delete'
    return ''


def row_buttons(html):
    """The delete button of each row of the list in html, by row id."""
    buttons = {}
    for row in ROW.findall(html):
        found = ROW_ID.search(row)
        if found:
            buttons[int(found.group(1))] = row_button(row)
    return buttons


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


@pytest.mark.parametrize('kind', ['new', 'existing'])
def test_edit_page_queries_do_not_grow_with_the_sequences(workbench, client,
                                                          kind):
    """
    The change page makes the same number of queries with 2, 5, 20 and 50
    sequences, the added rows new sequences or revisions of saved ones;
    every row is listed with its delete button as before this change.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    links = Links(changeset, issue, user)
    # the first request of a session reads what later ones have cached
    edit_page(client, changeset)
    counted = {}
    for size in SIZES:
        while changeset.storyrevisions.count() < size:
            if kind == 'new':
                links.new_row(story)
            else:
                links.existing_row()
        html, counted[size] = edit_page(client, changeset)
        shown = row_buttons(html)
        assert len(shown) == size
        assert shown == {row_id: todays_button(row_id)
                         for row_id in shown}
    for size in SIZES[1:]:
        assert len(counted[size]) == len(counted[SIZES[0]]), \
            (size, growth(counted[SIZES[0]], counted[size]))


def test_list_shows_the_same_delete_buttons_as_before(workbench, client):
    """
    For each kind of row the list shows Remove New Sequence, Mark To
    Delete or neither exactly as the list before this change does on the
    same rows.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    links = Links(changeset, issue, user)
    rows = {}
    _, rows['no links'] = links.existing_row()
    origin, rows['origin of a reprint'] = links.existing_row()
    links.reprint(origin, links.story())
    for type_name in ('comic story', 'preview', 'comics-form ad'):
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
    rows['new, origin of a reprint added in the change'] = \
        links.new_row(story)
    links.pending_reprint(
        origin_revision=rows['new, origin of a reprint added in the change'],
        origin_issue=rows['new, origin of a reprint added in the change']
        .issue,
        target=links.story(), target_issue=links.other_issue)
    rows['new, target of a reprint added in the change'] = \
        links.new_row(story)
    links.pending_reprint(
        origin=links.story(), origin_issue=links.other_issue,
        target_revision=rows['new, target of a reprint added in the change'],
        target_issue=rows['new, target of a reprint added in the change']
        .issue)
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
    shown = row_buttons(html)
    expected = {name: todays_button(row.pk) for name, row in rows.items()}
    # The rows cover every button of the list before this change, and the
    # pairs that only the saved type or the missing target tell apart.
    assert set(expected.values()) == {'Remove New Sequence',
                                      'Mark To Delete', ''}
    for one, other in (
            ('comic story, reprinted only in an ad',
             'preview, reprinted only in an ad'),
            ('comic story, reprinted only in an ad',
             'comics-form ad, reprinted only in an ad'),
            ('saved as comic story, now preview, reprinted in an ad',
             'saved as preview, now comic story, reprinted in an ad'),
            ('no links', 'origin of a link to a whole issue'),
            ('new, no links',
             'new, target of a reprint added in the change')):
        assert expected[one] != expected[other], (one, other)
    assert {name: shown[row.pk] for name, row in rows.items()} == expected


def test_list_of_a_saved_sequence_moved_to_a_new_variant(workbench, client):
    """
    A saved cover moved to a new variant of the change gets neither delete
    button, exactly as the list before this change. Move To Other Issue
    (move_story_revision in apps/oi/views.py) gives the sequence revision
    the issue of the variant, which has none yet, so its issue is empty.
    The list offers Mark To Delete only on a row with an issue (the
    comment in oi/edit/issue_changeset.html), and deletable() of this row
    is true: the check of the issue alone keeps the button out.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    links = Links(changeset, issue, user)
    _, cover = links.existing_row('cover')
    base_issue = Issue.objects.get(pk=issue.issue_id)
    IssueRevision.objects.create(
        changeset=changeset, series=base_issue.series,
        variant_of=base_issue, variant_name='Shiny',
        number=base_issue.number,
        indicia_publisher=base_issue.indicia_publisher,
        no_title=True, no_volume=True, no_isbn=True, no_rating=True,
        no_brand=True, no_indicia_frequency=True,
        publication_date='February 1947', key_date='1947-02-00',
        page_count=32)
    changeset.change_type = CTYPES['variant_add']
    changeset.save()
    response = client.post(reverse('move_story_revision',
                                   kwargs={'id': cover.id}))
    assert response.status_code == 302
    moved = StoryRevision.objects.get(pk=cover.pk)
    assert moved.issue_id is None and moved.story_id is not None
    assert moved.deletable()
    expected = {row.pk: todays_button(row.pk)
                for row in changeset.storyrevisions.all()}
    assert expected[moved.pk] == ''
    assert expected[story.pk] == 'Mark To Delete'
    html, _ = edit_page(client, changeset)
    assert row_buttons(html) == expected


def test_list_of_a_new_sequence_reprinted_in_the_change(workbench, client):
    """
    A new sequence that is the target of a reprint added in the change
    (the link has target_revision set) gets neither delete button, exactly
    as the list before this change: has_reprint_revisions() and
    deletable() of StoryRevision look at the links of the change on both
    sides. No link of this change starts from a new sequence, so the check
    on the targets of the links is the only one that keeps the row from
    Mark To Delete.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    links = Links(changeset, issue, user)
    added = links.new_row(story)
    links.pending_reprint(origin=links.story(),
                          origin_issue=links.other_issue,
                          target_revision=added, target_issue=added.issue)
    expected = {row.pk: todays_button(row.pk)
                for row in changeset.storyrevisions.all()}
    assert expected[added.pk] == ''
    assert expected[story.pk] == 'Mark To Delete'
    html, _ = edit_page(client, changeset)
    assert row_buttons(html) == expected
