# -*- coding: utf-8 -*-
"""The number At Number gives the server, on every route of the band.

The issue change page shows At Number under the sequence table. The
user reads it as a place among the rows shown: "(1.5 will go between
1 & 2; -1 will go before 0)". Add Sequence & Edit and Copy Sequences
leave the page through the form of add_story; the server reads its
number against the numbers saved, and a decimal x > 0 as int(x + 1).
So the form first saves the list, which numbers the rows from 0 in the
order shown, and then sends the place minus one half, in a hidden
field; the field shown has no name. + Quick Add Sequence refuses text
and an empty field with the server's own messages.

Sources: the user's prompt, point 8 ("Vale per entrambi i pulsanti")
and lines 28, 34 and 100; decisione-O1-O2-v2.md, section 2 and its
tests 1 to 7; decisione-finale.md, section 4.1, as amended by the
final plan of the round, sections 1 and 3 (giro/piano-finale.md: the
add form leaves only after a save, also with nothing pending, and
both buttons send the place minus 0.5: -0.5 with no rows, -1 at place
0); the wiki page Sequence_Number (decimals, negatives); the S760
cover rule (a number below 0 goes before the cover, and the cover
keeps its type).

The layouts of the issue, (type, saved number) of each sequence:
G, comic stories at 0, 1, 2 and 5 (gaps); D, 0 to 3 and a row at 4
marked to delete; M, 0, 1, 3 and 4, with the row at 2 marked to
delete; P, a cover at 0 and stories at 1 to 5; E, no sequences; V, a
variant with other cover artwork and no sequences.
"""

import json
from collections import Counter
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlencode, urlparse

import pytest

from django.contrib.auth.models import Permission, User
from django.db import transaction
from django.test import RequestFactory
from django.urls import resolve, reverse

from apps.gcd.models import Issue, Story
from apps.oi import states
from apps.oi.models import CTYPES, IssueRevision, StoryRevision
from apps.oi.sequence_workbench import (add_sequence, save_sequences,
                                        sequence_version)
from apps.oi.tests.test_add_story_groups import GROUPS
from apps.oi.tests.test_sequence_workbench_add_at_number import (  # noqa
    COMIC_STORY, FIELD_NAME, NODE, NUMBER_FIELD, _Tree, _add_story_form,
    _numbered, _only, _quick_add_reply, _rendered_page, _run_page, _words,
    four_sequences, reference_types, workbench)
from apps.oi.tests.test_sequence_workbench_cover_order import (payload,
                                                               post)

COVER = 6
ADD_AND_EDIT = '#add_story'
COPY = '[name="copy"]'
COPY_COVER = '[name="copy_cover"]'
BUTTONS = [ADD_AND_EDIT, COPY]
# the texts of the server, copied from apps/oi/views.py
NOT_A_NUMBER = 'Sequence number must be a number.'
NO_NUMBER = 'You must supply a sequence number for the new story.'
USED_NUMBER = ('New stories must be added with a sequence number that '
               'is not already in use.')
CHANGED = 'Sequences changed in another window. Reload the page.'

G = [(19, 0), (19, 1), (19, 2), (19, 5)]
D = [(19, 0), (19, 1), (19, 2), (19, 3), (19, 4, True)]
M = [(19, 0), (19, 1), (19, 2, True), (19, 3), (19, 4)]
P = [(6, 0), (19, 1), (19, 2), (19, 3), (19, 4), (19, 5)]

needs_node = pytest.mark.skipif(NODE is None,
                                reason='the script runs in Node.js')


@pytest.fixture
def issue_change(reference_types, any_edit_story_rev, any_indexer,  # noqa
                 client):
    """An open change of an issue, its holder logged in to the client.

    The holder may reserve, as the copy views and + Quick Add Sequence
    need. The sequence has no feature and no genre, so that a save
    writes a row only for its number, type or title. The story of the
    sequence, a comic story, is the one the copy routes copy.
    """
    story = any_edit_story_rev
    story.feature = ''
    story.genre = ''
    story.type_id = COMIC_STORY
    story.save()
    Story.objects.filter(id=story.story_id).update(type_id=COMIC_STORY)
    changeset = story.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    any_indexer.user_permissions.add(Permission.objects.get(
        content_type__app_label='indexer', codename='can_reserve'))
    # a fresh user, with no permissions cached before the one added
    user = User.objects.get(pk=any_indexer.pk)
    client.force_login(user)
    return SimpleNamespace(
        changeset=changeset, user=user, client=client, story=story,
        issue=changeset.issuerevisions.get(issue=story.issue),
        source=Story.objects.get(id=story.story_id))


def _lay_out(change, layout):
    """Give the issue of the change the sequences of layout.

    layout: (type id, saved number) of each sequence, and True for a
    row marked to delete. Returns the ids of the rows in the order of
    layout.
    """
    rows = [change.story] + [
        StoryRevision.clone_revision(change.story, change.changeset,
                                     change.issue)
        for _ in layout[1:]]
    for row, (type_id, number, *deleted) in zip(rows, layout):
        row.type_id = type_id
        row.sequence_number = number
        row.deleted = bool(deleted and deleted[0])
        row.save()
    return [row.id for row in rows]


def _save_url(changeset):
    """The address the page saves the list to."""
    return reverse('save_changeset_sequences', kwargs={'id': changeset.id})


def _leave(page, changeset, button, typed=None, save=None):
    """Type in At Number, if typed is given, then send the add form.

    button: the selector of the button that sends the form; save: the
    reply of the server to a save of the list, by default a save that
    went through. Returns the result of the page (see _run_page).
    """
    steps = [] if typed is None else [
        {'type': 'type', 'selector': NUMBER_FIELD, 'value': typed}]
    steps.append({'type': 'submit', 'selector': button})
    save = save or (200, {'version': sequence_version(changeset),
                          'allowed': {}})
    return _run_page(page, steps, replies={_save_url(changeset): save})


def _number(text):
    """The value as a number, or the text if it is not one."""
    try:
        return float(text)
    except ValueError:
        return text


def _sent(result):
    """The values of added_sequence_number the form left with.

    'stayed' if the form did not leave the page.
    """
    if not result['left']:
        return 'stayed'
    return [_number(value) for name, value in result['left'][0]['values']
            if name == FIELD_NAME]


def _apply_saves(change, result):
    """Send each save of the page to the real save view, in order."""
    url = _save_url(change.changeset)
    for request in result['requests']:
        if request['url'] != url:
            continue
        sent = RequestFactory().post(url, request['body'],
                                     content_type='application/json')
        sent.user = change.user
        response = save_sequences(sent, change.changeset.id)
        assert response.status_code == 200, response.content


def _open(change, result):
    """GET the address the form left for, with its values."""
    left = result['left'][0]
    assert left['method'] == 'GET'
    query = urlencode([tuple(pair) for pair in left['values']])
    return change.client.get(left['action'] + '?' + query)


def _refusal(response, step):
    """What the server did instead of going on, as a text."""
    if response.status_code == 302:
        return '%s: went to %s' % (step, response['Location'])
    context = response.context
    if context is not None and 'error_text' in context:
        return '%s: %s' % (step, _words(str(context['error_text'])))
    return '%s: answered %d' % (step, response.status_code)


def _active(issue):
    """The active rows of the issue, in the order of their numbers."""
    return list(IssueRevision.objects.get(id=issue.id).active_stories()
                .order_by('sequence_number', 'id'))


def _place(change, before):
    """The place of the one new row among the active rows."""
    rows = _active(change.issue)
    new = [index for index, row in enumerate(rows) if row.id not in before]
    assert len(new) == 1, 'not one new row: %s' % new
    return new[0]


def _add_and_edit_place(change, page, typed):
    """Add Sequence & Edit with typed: the place of the new row.

    The form leaves (after its saves), the full form opens, and is sent
    with a comic story, as the user does.
    """
    result = _leave(page, change.changeset, ADD_AND_EDIT, typed)
    _apply_saves(change, result)
    if not result['left']:
        return 'stayed: %s' % result['error']
    response = _open(change, result)
    if response.status_code != 200 or \
       'credits_formset' not in response.context:
        return _refusal(response, 'add_story')
    data = {'sequence_number':
            response.context['form'].initial['sequence_number'],
            'type': COMIC_STORY, 'title': 'New Sequence',
            'page_count': '8', 'script': 'Writer', 'pencils': 'Penciller',
            'inks': 'Inker', 'no_colors': 'on', 'letters': 'Letterer',
            'no_editing': 'on',
            'language_code': change.issue.series.language.code}
    for prefix in ('story_credit_revisions', 'story_character_revisions',
                   GROUPS):
        data[prefix + '-TOTAL_FORMS'] = '0'
        data[prefix + '-INITIAL_FORMS'] = '0'
    before = {row.id for row in _active(change.issue)}
    response = change.client.post(urlparse(
        result['left'][0]['action']).path, data)
    if response.status_code != 302:
        return _refusal(response, 'add_story POST')
    return _place(change, before)


def _selection(change, page, typed):
    """Copy Sequences with typed, up to the page that picks the story.

    Returns the address of that page, or what happened instead.
    """
    result = _leave(page, change.changeset, COPY, typed)
    _apply_saves(change, result)
    if not result['left']:
        return None, 'stayed: %s' % result['error']
    response = _open(change, result)
    if response.status_code != 302 or 'select_multiple_sequences' != \
       resolve(urlparse(response['Location']).path).url_name:
        return None, _refusal(response, 'add_story?copy')
    return response['Location'], None


def _copy_selected_place(change, page, typed):
    """Copy Sequences with typed, then Copy Selected of the cached story.

    The story is cached, ticked, previewed and the copy confirmed, as
    on the page that picks it. Returns the place of the copy.
    """
    url, refused = _selection(change, page, typed)
    if refused:
        return refused
    client = change.client
    client.get(reverse('cache_story',
                       kwargs={'story_id': change.source.id}))
    before = {row.id for row in _active(change.issue)}
    preview = client.post(url, {
        'copy_selected_cached_objects': 'story',
        'cached_objects': 'story_%d' % change.source.id})
    if preview.status_code != 200 or 'copy_batch' not in preview.context:
        return _refusal(preview, 'preview')
    done = client.post(url, {'confirm_bulk_copy': '1',
                             'copy_batch': preview.context['copy_batch'],
                             'per_sequence_options': '1'})
    if done.status_code != 302:
        return _refusal(done, 'confirm')
    return _place(change, before)


def _single_copy_place(change, page, typed):
    """Copy Sequences with typed, then one story picked by its Select.

    The confirmation page is sent as rendered, with Confirm Copy.
    Returns the place of the copy.
    """
    url, refused = _selection(change, page, typed)
    if refused:
        return refused
    client = change.client
    before = {row.id for row in _active(change.issue)}
    chosen = client.post(url, {'select_object': 'Select',
                               'object_choice': 'story_%d' %
                               change.source.id})
    if chosen.status_code != 200:
        return _refusal(chosen, 'select')
    form = _only(_Tree(chosen.content.decode()).root.find_all(
        lambda e: e.tag == 'form' and e.attrs.get('id') == 'confirm'),
        'form of the confirmation')
    done = client.post(form.attrs['action'], {'confirm': 'Confirm Copy'})
    if done.status_code != 302:
        return _refusal(done, 'confirm')
    return _place(change, before)


def _quick_add_place(change, page, typed):
    """+ Quick Add Sequence with typed: the place of the new row."""
    url, reply = _quick_add_reply(change.changeset, change.issue,
                                  change.user)
    result = _run_page(page, [
        {'type': 'type', 'selector': NUMBER_FIELD, 'value': typed},
        {'type': 'click', 'selector': '[data-add-sequence]'}],
        replies={url: (200, reply)})
    ids = [row_id for row_id, number in result['rows']]
    if reply['row_id'] not in ids:
        return 'not added: %s' % result['error']
    return ids.index(reply['row_id'])


def _undone(run, *args):
    """The outcome of run, with every write to the database undone."""
    with transaction.atomic():
        outcome = run(*args)
        transaction.set_rollback(True)
    return outcome


@needs_node
@pytest.mark.parametrize('button', BUTTONS)
def test_add_form_saves_before_it_leaves(issue_change, button):
    """The add form saves the list first, also with nothing pending.

    Final plan, section 1: Add Sequence & Edit and Copy Sequences leave
    only after a save of the list through the page's flush, also when
    nothing is pending; the save sends the rows in the order shown.
    """
    ids = _lay_out(issue_change, G)
    page = _rendered_page(issue_change.changeset, issue_change.user)

    result = _leave(page, issue_change.changeset, button)

    url = _save_url(issue_change.changeset)
    saves = [index for index, request in enumerate(result['requests'])
             if request['url'] == url]
    assert result['left'], 'the form did not leave: %s' % result['error']
    assert saves and saves[0] < result['left'][0]['sent'], \
        'no save before the form left'
    body = json.loads(result['requests'][saves[0]]['body'])
    rows = [issue['rows'] for issue in body['issues']
            if issue['id'] == issue_change.issue.id]
    assert [[row['id'] for row in found] for found in rows] == [ids]


@needs_node
@pytest.mark.parametrize('button', BUTTONS)
def test_add_form_stays_when_the_save_fails(issue_change, button):
    """A failed save keeps the add form on the page, with its error.

    Final plan, section 1 and 4: the form leaves only after a
    successful save; on a failed save it stays, and the page's error
    line shows the server's text.
    """
    _lay_out(issue_change, G)
    page = _rendered_page(issue_change.changeset, issue_change.user)

    result = _leave(page, issue_change.changeset, button,
                    save=(409, {'error': CHANGED}))

    assert result['left'] == []
    assert result['error'] == CHANGED


@needs_node
def test_add_form_sends_the_place_minus_half(issue_change):
    """Both buttons send the place shown minus one half.

    Final plan, sections 1 and 3 (R3): on G (saved 0, 1, 2, 5; four
    rows, so the default is 4), the hidden added_sequence_number of the
    form that leaves: "3" 2.5; default 3.5; "9" 3.5 (after the last
    row); "2" 1.5; "1.5" 1.5; "2.5" 2.5; "1,5" 1.5 (comma as point);
    "0" -1 and "-1" -1 (place 0). The server reads 2.5 as 3.
    """
    _lay_out(issue_change, G)
    page = _rendered_page(issue_change.changeset, issue_change.user)
    expected = {'3': 2.5, None: 3.5, '9': 3.5, '2': 1.5, '1.5': 1.5,
                '2.5': 2.5, '1,5': 1.5, '0': -1, '-1': -1}

    sent = {(button, typed): _sent(_leave(page, issue_change.changeset,
                                          button, typed))
            for button in BUTTONS for typed in expected}

    assert sent == {(button, typed): [value] for button in BUTTONS
                    for typed, value in expected.items()}


@needs_node
@pytest.mark.parametrize('layout', [D, M], ids=['D', 'M'])
def test_add_form_with_a_row_marked_to_delete_is_not_refused(
        issue_change, layout):
    """A row marked to delete does not block the default number.

    Final plan, section 3 (R5): on D and on M the default gives 3.5
    for both buttons, and add_story with it opens the full form (Add
    Sequence & Edit) or the page that picks the story (Copy).
    """
    _lay_out(issue_change, layout)
    page = _rendered_page(issue_change.changeset, issue_change.user)

    found = {}
    for button in BUTTONS:
        result = _leave(page, issue_change.changeset, button)
        if result['left']:
            response = _undone(_open, issue_change, result)
            opened = response.status_code == 302 or (
                response.status_code == 200
                and 'credits_formset' in response.context)
        else:
            opened = False
        found[button] = (_sent(result), opened)

    assert found == {button: ([3.5], True) for button in BUTTONS}


@pytest.fixture
def no_rows(reference_types, any_added_issue, any_editing_changeset,  # noqa
            any_indexer):
    """E: an open change of an issue that has no sequences."""
    changeset = any_editing_changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    IssueRevision.clone(data_object=any_added_issue,
                        changeset=changeset).save()
    return changeset, User.objects.get(pk=any_indexer.pk)


@needs_node
def test_add_form_on_an_issue_without_rows(no_rows):
    """On an issue without sequences, "0" sends -0.5.

    Final plan, sections 1 and 3 (R6): with no active rows the value
    sent is -0.5, for both buttons.
    """
    changeset, user = no_rows
    page = _rendered_page(changeset, user)

    sent = {button: _sent(_leave(page, changeset, button, '0'))
            for button in BUTTONS}

    assert sent == {button: [-0.5] for button in BUTTONS}


@pytest.mark.parametrize('layout, number', [(D, '5'), (G, '6')],
                         ids=['D', 'G'])
def test_number_field_has_no_name_and_a_hidden_field_carries_it(
        issue_change, layout, number):
    """The field shown has no name; a hidden field holds the number.

    decisione-O1-O2-v2.md, section 2 (Modulo) and test 7: the visible
    field without name, one hidden added_sequence_number in the add
    form, with the next number of the issue: 5 on D (the row marked to
    delete holds 4), 6 on G.
    """
    _lay_out(issue_change, layout)
    tree = _Tree(_rendered_page(issue_change.changeset, issue_change.user))
    form = _add_story_form(tree, issue_change.changeset, issue_change.issue)
    shown = _only(tree.root.find_all(
        lambda e: 'data-next-sequence' in e.attrs), NUMBER_FIELD)
    hidden = form.find_all(
        lambda e: e.tag == 'input' and e.attrs.get('type') == 'hidden'
        and e.attrs.get('name') == FIELD_NAME)

    assert 'name' not in shown.attrs
    assert [field.attrs.get('value') for field in hidden] == [number]


@needs_node
@pytest.mark.parametrize('typed, text', [('abc', NOT_A_NUMBER),
                                         ('', NO_NUMBER)])
def test_quick_add_refuses_text_and_empty(four_sequences,  # noqa: F811
                                          typed, text):
    """+ Quick Add Sequence refuses text and an empty number.

    Final plan, section 3 (R8): "abc" and "" post nothing to the add
    address, and the error line shows the server's text for the same
    value (copied from apps/oi/views.py).
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    url, reply = _quick_add_reply(changeset, issue, user)

    result = _run_page(page, [
        {'type': 'type', 'selector': NUMBER_FIELD, 'value': typed},
        {'type': 'click', 'selector': '[data-add-sequence]'}],
        replies={url: (200, reply)})

    assert [request for request in result['requests']
            if request['url'] == url] == []
    assert result['error'] == text


@needs_node
def test_one_meaning_for_both_routes(issue_change):
    """Every route puts the new row at the same place for one number.

    Final plan, section 3 (R9); prompt point 8 ("Vale per entrambi i
    pulsanti"); S760 cover rule. On P (cover 0, stories 1 to 5), Add
    Sequence & Edit, Copy Selected, a single Copy and + Quick Add
    Sequence: "3" and "3.0" place 3; "1" place 1; "0", "-1" and "-0.5"
    place 0, before the cover, which keeps its type; "1.5" and "1,5"
    place 2; "9" the last place, 6.
    """
    ids = _lay_out(issue_change, P)
    page = _rendered_page(issue_change.changeset, issue_change.user)
    expected = {'3': 3, '3.0': 3, '1': 1, '0': 0, '-1': 0, '-0.5': 0,
                '1.5': 2, '1,5': 2, '9': 6}
    routes = {'Add Sequence & Edit': _add_and_edit_place,
              'Copy Selected': _copy_selected_place,
              'single Copy': _single_copy_place,
              'Quick Add': _quick_add_place}

    def outcome(route, typed):
        place = route(issue_change, page, typed)
        cover = StoryRevision.objects.get(id=ids[0]).type_id
        return place, cover == COVER

    found = {(name, typed): _undone(outcome, route, typed)
             for name, route in routes.items() for typed in expected}

    assert found == {(name, typed): (place, True) for name in routes
                     for typed, place in expected.items()}


@needs_node
def test_copy_places_at_the_place_on_an_issue_with_gaps(issue_change):
    """Both Copy routes place by the place shown, also with gaps.

    Final plan, sections 1 and 3 (R10): on G (saved 0, 1, 2, 5), Copy
    Selected and a single Copy: "3" place 3; the default the last
    place, 4; "1.5" place 2; the numbers end as 0 to 4.
    """
    _lay_out(issue_change, G)
    page = _rendered_page(issue_change.changeset, issue_change.user)
    expected = {'3': 3, None: 4, '1.5': 2}
    routes = {'Copy Selected': _copy_selected_place,
              'single Copy': _single_copy_place}

    def outcome(route, typed):
        place = route(issue_change, page, typed)
        return place, [row.sequence_number
                       for row in _active(issue_change.issue)]

    found = {(name, typed): _undone(outcome, route, typed)
             for name, route in routes.items() for typed in expected}

    assert found == {(name, typed): (place, [0, 1, 2, 3, 4])
                     for name in routes for typed, place in expected.items()}


@needs_node
def test_duplicate_ignores_the_number_typed_in_at_number(
        four_sequences):  # noqa: F811
    """Duplicate puts the copy where the server says, not at At Number.

    Final plan, section 3 (G1, M18): rows 0 to 3, "1.5" typed in At
    Number, Duplicate on row 1; the server gives the copy the number 4,
    so the order is r0, r1, r2, r3, copy.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    url = reverse('add_changeset_sequence', kwargs={'id': changeset.id})
    request = RequestFactory().post(url, data=json.dumps({
        'issue': issue.id, 'version': sequence_version(changeset),
        'duplicate': ids[1]}), content_type='application/json')
    request.user = user
    response = add_sequence(request, changeset.id)
    assert response.status_code == 200, response.content
    reply = json.loads(response.content)

    result = _run_page(page, [
        {'type': 'type', 'selector': NUMBER_FIELD, 'value': '1.5'},
        {'type': 'click',
         'selector': '[data-row="%d"] [data-duplicate-sequence]' % ids[1]}],
        replies={url: (200, reply)})

    assert result['rows'] == _numbered(ids + [reply['row_id']]), \
        result['error']


def test_hand_written_used_number_still_refused(issue_change):
    """add_story still refuses a whole number already in use.

    decisione-O1-O2-v2.md, test 5; final plan, section 3 (G2): a GET of
    add_story with "2" on G, as a hand-written address, shows the
    server's message.
    """
    _lay_out(issue_change, G)
    url = reverse('add_story', kwargs={
        'issue_revision_id': issue_change.issue.id,
        'changeset_id': issue_change.changeset.id})

    response = issue_change.client.get(url, {
        FIELD_NAME: '2', 'add': 'Add Sequence & Edit'})

    assert USED_NUMBER in _words(response.content.decode())


def test_add_story_decimal_is_not_refused_with_a_deleted_number(
        issue_change):
    """A decimal before a number held by a deleted row opens the form.

    Final plan, section 3 (G3): on D, a GET of add_story with 3.5 opens
    the full form.
    """
    _lay_out(issue_change, D)
    url = reverse('add_story', kwargs={
        'issue_revision_id': issue_change.issue.id,
        'changeset_id': issue_change.changeset.id})

    response = issue_change.client.get(url, {FIELD_NAME: '3.5'})

    assert response.status_code == 200
    assert 'credits_formset' in response.context


@needs_node
def test_copy_cover_on_a_variant_reaches_sequence_zero(
        reference_types, any_added_variant_rev, any_indexer,  # noqa
        client):
    """Copy Cover Sequence on a variant asks for sequence 0.

    decisione-O1-O2-v2.md, verification 5; final plan, section 3 (G4):
    on a variant with other cover artwork and no sequences, the form
    leaves with a value add_story turns into sequence 0.
    """
    variant = any_added_variant_rev
    variant.variant_cover_status = 3
    variant.save()
    any_indexer.user_permissions.add(Permission.objects.get(
        content_type__app_label='indexer', codename='can_reserve'))
    user = User.objects.get(pk=any_indexer.pk)
    client.force_login(user)
    change = SimpleNamespace(changeset=variant.changeset, user=user,
                             client=client)
    page = _rendered_page(variant.changeset, user)

    result = _leave(page, variant.changeset, COPY_COVER)
    _apply_saves(change, result)
    response = _open(change, result)

    assert response.status_code == 302
    key = resolve(urlparse(response['Location']).path).kwargs['select_key']
    assert client.session['%s_sequence_number' % key] == 0


def test_save_without_changes_writes_nothing(issue_change):
    """A save with nothing changed since the last one writes no row.

    Final plan, sections 1 and 3 (G5): the add form saves also with
    nothing pending; after a first save on G, the page's save of the
    same list changes no StoryRevision.
    """
    changeset = issue_change.changeset
    ids = _lay_out(issue_change, G)
    assert post(changeset, issue_change.user,
                payload(changeset)).status_code == 200
    modified = list(StoryRevision.objects.filter(id__in=ids)
                    .order_by('id').values_list('id', 'modified'))

    response = post(changeset, issue_change.user, payload(changeset))

    assert response.status_code == 200
    assert list(StoryRevision.objects.filter(id__in=ids).order_by('id')
                .values_list('id', 'modified')) == modified


@needs_node
@pytest.mark.parametrize('layout', [D, M], ids=['D', 'M'])
def test_add_form_counts_only_the_rows_not_marked_to_delete(
        issue_change, layout):
    """A typed number is a place among the rows not marked to delete.

    Final plan, sections 1, 3 (R3, R5) and 4: the place p is that of a
    new row among the active rows of the issue, sent as p - 0.5;
    maintainer rule D3 (deleted rows filtered out). On D and on M four
    rows are active, shown at 0 to 3: "3" 2.5; "2.5" 2.5; "1.5" 1.5;
    "9" 3.5 (after the last active row), for both buttons. On M, Add
    Sequence & Edit with "2.5" puts the new row between the rows shown
    at 2 and 3, at place 3 of the active rows.
    """
    _lay_out(issue_change, layout)
    page = _rendered_page(issue_change.changeset, issue_change.user)
    expected = {'3': 2.5, '2.5': 2.5, '1.5': 1.5, '9': 3.5}

    sent = {(button, typed): _sent(_leave(page, issue_change.changeset,
                                          button, typed))
            for button in BUTTONS for typed in expected}
    placed = (_undone(_add_and_edit_place, issue_change, page, '2.5')
              if layout is M else 3)

    assert sent == {(button, typed): [value] for button in BUTTONS
                    for typed, value in expected.items()}
    assert placed == 3


@pytest.fixture
def two_issues(issue_change):
    """A change of two issues, each with its own add form.

    The first issue, that of issue_change, is laid out as G (four
    rows, saved 0, 1, 2 and 5); the second, another issue of the same
    series, has two rows saved at 0 and 1. Returns issue_change and
    the revision of the second issue.
    """
    change = issue_change
    _lay_out(change, G)
    first = Issue.objects.get(id=change.issue.issue_id)
    other = Issue.objects.get(id=first.id)
    other.pk = None
    other.number = '%s2' % other.number
    other.sort_code += 1
    other.save()
    # the approved revision a change of the issue starts from
    approved = IssueRevision.objects.filter(
        issue=first, changeset__state=states.APPROVED).order_by('id').last()
    approved.pk = None
    approved.issue = other
    approved.save()
    second = IssueRevision.clone(data_object=other,
                                 changeset=change.changeset)
    second.save()
    for number in range(2):
        row = StoryRevision.clone_revision(change.story, change.changeset,
                                           second)
        row.sequence_number = number
        row.save()
    change.changeset.change_type = CTYPES['two_issues']
    change.changeset.save()
    return change, second


@needs_node
def test_add_form_reads_the_rows_of_its_own_issue(two_issues):
    """Each add form counts the rows of its own issue, not another's.

    Final plan, section 4: p is the place of a new row appended to the
    active rows of the form's issue. In a change of two issues the
    default of each form: 3.5 on the first (four rows), 1.5 on the
    second (two rows); "9" the same, after the last row of each.
    """
    change, second = two_issues
    page = _rendered_page(change.changeset, change.user)
    forms = {change.issue.id: 3.5, second.id: 1.5}

    sent = {}
    for issue_id in forms:
        form = 'add-sequence-%d' % issue_id
        buttons = {ADD_AND_EDIT: '#%s %s' % (form, ADD_AND_EDIT),
                   COPY: '%s[form="%s"]' % (COPY, form)}
        for name, button in buttons.items():
            for typed in (None, '9'):
                steps = [] if typed is None else [
                    {'type': 'type', 'value': typed,
                     'selector': '#%s %s' % (form, NUMBER_FIELD)}]
                steps.append({'type': 'submit', 'selector': button})
                save = (200, {'version': sequence_version(change.changeset),
                              'allowed': {}})
                result = _run_page(page, steps, replies={
                    _save_url(change.changeset): save})
                sent[(issue_id, name, typed)] = _sent(result)

    assert sent == {(issue_id, name, typed): [value]
                    for issue_id, value in forms.items()
                    for name in BUTTONS for typed in (None, '9')}


@needs_node
@pytest.mark.parametrize('typed, texts', [
    ('abc', {ADD_AND_EDIT: NOT_A_NUMBER, COPY: NOT_A_NUMBER}),
    # add_story asks for a number only on its own route; the copy route
    # reads the empty text as a number
    ('', {ADD_AND_EDIT: NO_NUMBER, COPY: NOT_A_NUMBER})],
    ids=['abc', 'empty'])
def test_add_form_sends_text_as_typed(issue_change, typed, texts):
    """Text or nothing in At Number goes to add_story as typed.

    Final plan, section 4: text that is not a number, or none, goes as
    typed, so that add_story answers with its own message for that
    value (texts copied from apps/oi/views.py, add_story and
    _get_initial_add_story_data), for both buttons.
    """
    _lay_out(issue_change, G)
    page = _rendered_page(issue_change.changeset, issue_change.user)

    found = {}
    for button in BUTTONS:
        result = _leave(page, issue_change.changeset, button, typed)
        response = _undone(_open, issue_change, result)
        found[button] = (_sent(result),
                         texts[button] in _words(response.content.decode()))

    assert found == {button: ([typed], True) for button in BUTTONS}


def test_page_reads_the_next_number_once_per_add_form(two_issues):
    """The page asks each issue for its next number once.

    Final plan, section 4: next_sequence_number is read once around
    the add form (each call costs about two queries), so the queries
    of the page stay few and constant; speed rule D7 (every request
    within 1 s on production). In a change of two issues, one call for
    each issue.
    """
    change, second = two_issues
    real = IssueRevision.next_sequence_number

    with mock.patch.object(IssueRevision, 'next_sequence_number',
                           autospec=True, side_effect=real) as spy:
        _rendered_page(change.changeset, change.user)

    assert Counter(call.args[0].id for call in spy.call_args_list) == \
        Counter([change.issue.id, second.id])
