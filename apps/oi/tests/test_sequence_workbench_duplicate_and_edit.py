# -*- coding: utf-8 -*-
"""Copying a sequence of the issue that is being edited.

On the issue change page the Actions menu of a row has "Duplicate
Sequence", which copies everything at once, and right under it
"Duplicate Sequence & Edit", a link to the page that asks what to copy
(credits with their qualifiers, characters, the details) and then opens
the full form of the copy. The link is shown where Duplicate Sequence
is: for an active row of a change with one issue that is no variant.

The copy page takes the sequence by its id: a sequence marked to delete
keeps its number, so two rows of an issue can have the same one.

The three choices of the page are tested in test_copy_story_details.py.
"""

import json

import pytest

from django.contrib.auth.models import Permission, User
from django.urls import reverse

from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision, StoryRevision
from apps.oi.tests import test_sequence_workbench as bench
from apps.oi.tests.test_sequence_workbench_add_at_number import (
    NODE, _added_rows, _rendered_page, _run_page, _run_with_server)
from apps.oi.tests.test_sequence_workbench_add_buttons import (
    _Tree, _only, _page)

# The fixtures of the workbench tests: the sequence types and the change
# of one issue with one saved sequence.
reference_types = bench.reference_types
workbench = bench.workbench

LINK = 'Duplicate Sequence & Edit'
HOLDER_ONLY = 'Only the reservation holder may add stories.'


def _words(text):
    """The text with its runs of spaces and line breaks as one space."""
    return ' '.join(text.split())


def _copy_url(issue, story):
    """The address of the page that asks what to copy of a row."""
    return reverse('confirm_copy_story_revision', kwargs={
        'issue_revision_id': issue.id, 'story_revision_id': story.id})


def _row(tree, story):
    """The table row of a sequence on the parsed page."""
    return _only(tree.root.find_all(
        lambda e: e.attrs.get('data-row') == str(story.id)),
        'row of sequence %d' % story.id)


def _links(element):
    """The links named Duplicate Sequence & Edit under the element."""
    return element.find_all(
        lambda e: e.tag == 'a' and _words(e.text()) == LINK)


def _ids(changeset):
    """The ids of the sequence revisions of the change, in their order."""
    return list(changeset.storyrevisions.order_by('id')
                .values_list('id', flat=True))


def _same_number_deleted(story, title='Deleted row'):
    """A row marked to delete with the number of story, in its change."""
    return StoryRevision.objects.create(
        changeset=story.changeset, issue=story.issue, type=story.type,
        sequence_number=story.sequence_number, page_count=1, title=title,
        deleted=True)


def test_menu_of_each_active_row_links_to_the_copy_page(workbench):
    """A saved row and a new one: the link, right after Duplicate."""
    changeset, issue, story, user = workbench
    new = StoryRevision.clone_revision(story, changeset, issue)
    assert story.story_id and not new.story_id
    tree = _Tree(_page(changeset, user))

    for row in (story, new):
        duplicate = _only(_row(tree, row).find_all(
            lambda e: 'data-duplicate-sequence' in e.attrs), 'Duplicate')
        link = duplicate.next_element()
        assert link.tag == 'a', _words(link.text())
        assert _words(link.text()) == LINK
        assert link.attrs['href'] == _copy_url(issue, row)


def test_no_link_on_a_row_marked_to_delete(workbench):
    """The active row has the link, the row marked to delete has not."""
    changeset, issue, story, user = workbench
    deleted = _same_number_deleted(story)
    tree = _Tree(_page(changeset, user))

    assert len(_links(_row(tree, story))) == 1
    assert not _links(_row(tree, deleted))


def test_no_link_on_a_variant(workbench, any_added_variant):
    """The row of an issue has the link, the row of a variant has not."""
    changeset, issue, story, user = workbench
    assert len(_links(_Tree(_page(changeset, user)).root)) == 1
    other = Changeset.objects.create(state=states.OPEN, indexer=user,
                                     change_type=CTYPES['issue'])
    variant = IssueRevision.clone(data_object=any_added_variant,
                                  changeset=other)
    cover = StoryRevision.clone_revision(story, other, variant)
    assert variant.variant_of
    row = _row(_Tree(_page(other, user)), cover)

    assert 'Compare & Copy' in row.text()
    assert not _links(row)


def test_no_link_in_a_change_of_two_issues(workbench):
    """The link goes once the change has a second issue."""
    changeset, issue, story, user = workbench
    assert len(_links(_Tree(_page(changeset, user)).root)) == 1
    bench.add_variant(issue)
    row = _row(_Tree(_page(changeset, user)), story)

    assert 'Compare & Copy' in row.text()
    assert not _links(row)


def test_row_returned_by_quick_add_and_duplicate_has_the_link(workbench):
    """A row added on the page has the link at once, to its own copy."""
    changeset, issue, story, user = workbench
    for extra in ({}, {'duplicate': story.pk}):
        response = bench.add_request(changeset, issue, user, **extra)
        assert response.status_code == 200, response.content
        reply = json.loads(response.content)
        added = changeset.storyrevisions.get(id=reply['row_id'])
        link = _only(_links(_Tree(reply['row_html']).root), LINK)
        assert link.attrs['href'] == _copy_url(issue, added)


def test_copy_page_shows_the_chosen_row_when_two_have_the_same_number(
        workbench, client):
    """The row is found by its id, also when its number is double."""
    changeset, issue, story, user = workbench
    story.title = 'Active row'
    story.save()
    _same_number_deleted(story)
    client.force_login(user)

    response = client.get(_copy_url(issue, story))

    assert response.status_code == 200
    page = response.content.decode()
    assert 'Active row' in page
    assert 'Deleted row' not in page
    form = _only(_Tree(page).root.find_all(
        lambda e: e.tag == 'form' and e.attrs.get('id') == 'confirm'),
        'form of the copy')
    assert form.attrs['action'] == _copy_url(issue, story)


def test_copy_page_refuses_a_deleted_row_and_a_row_of_another_change(
        workbench, client):
    """Both answer 404, opened or confirmed, and nothing is copied."""
    changeset, issue, story, user = workbench
    client.force_login(user)
    assert client.get(_copy_url(issue, story)).status_code == 200
    deleted = _same_number_deleted(story)
    other_change = Changeset.objects.create(
        state=states.OPEN, indexer=user, change_type=CTYPES['issue'])
    elsewhere = StoryRevision.objects.create(
        changeset=other_change, issue=story.issue, type=story.type,
        sequence_number=0, page_count=1, title='Other change')
    before = StoryRevision.objects.count()

    for row in (deleted, elsewhere):
        url = _copy_url(issue, row)
        assert client.get(url).status_code == 404, row.title
        assert client.post(url, {'confirm': 'Confirm Copy'}
                           ).status_code == 404, row.title
    assert StoryRevision.objects.count() == before


def test_only_the_holder_opens_and_confirms_the_copy(
        workbench, client, django_user_model):
    """Another editor reads who may copy, and nothing is copied."""
    changeset, issue, story, user = workbench
    other = django_user_model.objects.create_user('other-editor')
    other.user_permissions.add(
        Permission.objects.get(codename='can_reserve'))
    client.force_login(other)
    before = _ids(changeset)
    url = _copy_url(issue, story)

    for response in (client.get(url),
                     client.post(url, {'confirm': 'Confirm Copy'})):
        assert HOLDER_ONLY in response.content.decode()
    assert _ids(changeset) == before


def test_confirm_copies_last_and_opens_the_full_form(workbench, client):
    """The copy takes the next number, and its full form opens."""
    changeset, issue, story, user = workbench
    last = StoryRevision.clone_revision(story, changeset, issue)
    client.force_login(user)
    before = _ids(changeset)

    response = client.post(_copy_url(issue, story),
                           {'confirm': 'Confirm Copy'})

    copy_id = _only(_added_rows(changeset, before), 'copy')
    copy = changeset.storyrevisions.get(id=copy_id)
    assert copy.sequence_number == last.sequence_number + 1
    assert copy.title == story.title
    assert copy.issue_id == story.issue_id
    form = reverse('edit_revision', kwargs={'model_name': 'story',
                                            'id': copy_id})
    assert response.status_code == 302
    assert response.url == form
    assert client.get(form).status_code == 200


def test_cancel_copies_nothing(workbench, client):
    """Cancel goes back to the change page without a copy."""
    changeset, issue, story, user = workbench
    client.force_login(user)
    before = _ids(changeset)

    response = client.post(_copy_url(issue, story), {'cancel': 'Cancel'})

    assert response.status_code == 302
    assert response.url == reverse('edit', kwargs={'id': changeset.id})
    assert _ids(changeset) == before


def test_band_names_the_copy_from_other_issues(workbench):
    """The band's copy button says that it copies from other issues."""
    changeset, issue, story, user = workbench
    tree = _Tree(_page(changeset, user))
    copies = [e for e in tree.root.find_all(lambda e: e.tag == 'button')
              if _words(e.text()).startswith('Copy Sequences')]

    button = _only(copies, 'Copy Sequences button')
    assert _words(button.text()) == 'Copy Sequences From Other Issues'
    assert button.attrs.get('name') == 'copy'
    assert button.attrs.get('title') == \
        'To copy a sequence of this issue, use the menu of its row'


@pytest.fixture
def unsaved_order(workbench):
    """The page of three sequences and the steps of an unsaved move.

    The steps move the last row to the top, then click the link of the
    first saved row. Gives the change, the user, the rendered page, the
    steps, the ids in the saved order and the address of the link.
    """
    changeset, issue, story, user = workbench
    bench.add_rows(story, changeset, issue, 2)
    ids = [row.id for row in issue.ordered_story_revisions()]
    assert len(ids) == 3
    user = User.objects.get(pk=user.pk)
    url = _copy_url(issue, story)
    steps = [{'type': 'edit', 'value': '0',
              'selector': '[data-row="%d"] [data-sequence]' % ids[2]},
             {'type': 'leave'},
             {'type': 'click', 'selector': 'a[href="%s"]' % url}]
    return changeset, user, _rendered_page(changeset, user), steps, ids, url


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_link_saves_the_unsaved_order_then_leaves(unsaved_order):
    """A click on the link first saves the list, then opens the page."""
    changeset, user, page, steps, ids, url = unsaved_order

    result = _run_with_server(page, steps, user)

    assert result['error'] == ''
    assert result['followed'] == [{'href': url, 'sent': 1}]
    assert list(changeset.storyrevisions.order_by('sequence_number')
                .values_list('id', flat=True)) == [ids[2], ids[0], ids[1]]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_link_stays_on_the_page_when_the_save_fails(unsaved_order):
    """If the list cannot be saved, the page stays and shows why."""
    changeset, user, page, steps, ids, url = unsaved_order
    save = reverse('save_changeset_sequences', kwargs={'id': changeset.id})

    result = _run_page(page, steps, replies={
        save: (400, {'error': 'The save failed.'})})

    assert result['followed'] == []
    assert 'The save failed.' in result['error']
