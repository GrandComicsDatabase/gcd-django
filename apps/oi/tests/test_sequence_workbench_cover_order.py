# -*- coding: utf-8 -*-
"""The change page keeps the sequences before the cover and extra covers.

The request for the number field of each row: decimals and negative
numbers work as on the classic page (1.5 goes between 1 and 2, -1 goes
before 0), then everything is numbered again from 0. The classic Reorder
page (_process_reorder_form and _reorder_children in apps/oi/views.py)
sorts the sequences by the number typed and numbers them again from 0 in
that order, and never changes their type. Wiki Sequence_Number: "The first
sequence, which is usually the cover, is assigned a Sequence of "0""
and "Negative and decimal numbers can be used."

The catalog has issues that need this: 892 with one or more sequences
before the cover (870 of them with the dust jacket first), and 3775
with more than one sequence of type cover. A save of any edit on the
change page must not move those sequences nor change their type.
"""

import json
import re
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission
from django.test import RequestFactory

from apps.gcd.models import StoryType
from apps.oi.models import CTYPES, StoryRevision
from apps.oi.sequence_workbench import (
    save_sequences, sequence_snapshot, sequence_version,
)

# sequence types with the ids and names of the catalog
COVER = 6
COVER_REPRINT = 7
DUST_JACKET = 11
STORY = 19
BLANK = 24
TYPE_NAMES = {COVER: 'cover', COVER_REPRINT: 'cover reprint (on interior '
              'page)', DUST_JACKET: 'insert or dust jacket',
              STORY: 'comic story', BLANK: 'blank page(s)'}

SEQUENCE_WORKBENCH_JS = Path(settings.STATICFILES_DIRS[0], 'js',
                             'sequence_workbench.js')
NODE = shutil.which('node')


@pytest.fixture
def reference_types(db):
    """The sequence types the tests use, as in the catalog."""
    for pk, name in TYPE_NAMES.items():
        StoryType.objects.get_or_create(
            pk=pk, defaults={'name': name, 'sort_code': pk})


@pytest.fixture
def workbench(reference_types, any_edit_story_rev, any_indexer):
    """An issue change with one sequence, its issue and its editor."""
    story = any_edit_story_rev
    changeset = story.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    issue = changeset.issuerevisions.get(issue=story.issue)
    any_indexer.user_permissions.add(
        Permission.objects.get(codename='can_reserve'))
    return changeset, issue, story, any_indexer


def make_rows(workbench, layout):
    """Give the issue of the change the sequences of layout.

    layout: (type id, sequence number) of each sequence, in order. The
    sequences have no feature and no genre, so that a save writes a
    sequence only for its number, type or title. Returns the sequence
    revisions in the order of layout, read back from the database.
    """
    changeset, issue, story, user = workbench
    story.feature = ''
    story.genre = ''
    story.save()
    rows = [story] + [StoryRevision.clone_revision(story, changeset, issue)
                      for _ in layout[1:]]
    for row, (type_id, number) in zip(rows, layout):
        row.type_id = type_id
        row.sequence_number = number
        row.save()
        row.refresh_from_db()
    return rows


def payload(changeset):
    """The data the page sends on Save, before any edit."""
    return {'issues': deepcopy(sequence_snapshot(changeset)),
            'version': sequence_version(changeset)}


def post(changeset, user, data):
    """Save the rows of data as the page does."""
    request = RequestFactory().post('/sequences/', json.dumps(data),
                                    content_type='application/json')
    request.user = user
    return save_sequences(request, changeset.pk)


def saved(rows):
    """(sequence number, type id) of each row, read from the database."""
    for row in rows:
        row.refresh_from_db()
    return [(row.sequence_number, row.type_id) for row in rows]


def test_title_save_keeps_rows_before_the_cover(workbench):
    """A title saved on an issue with the dust jacket first moves nothing.

    The first sequences of issue 568689 (Ninja High School Textbook #1):
    0 insert or dust jacket, 1 blank page(s), 2 cover, 3 comic story.
    The request: -1 goes before 0, as on the classic page, so a
    sequence may stand before the cover; 892 issues of the catalog have
    one. Saving the title of the story keeps the numbers and the types,
    and does not write the three sequences before it.
    """
    changeset, issue, story, user = workbench
    rows = make_rows(workbench, [(DUST_JACKET, 0), (BLANK, 1), (COVER, 2),
                                 (STORY, 3)])
    before = [row.modified for row in rows[:3]]
    data = payload(changeset)
    data['issues'][0]['rows'][3]['title'] = 'A new title'

    response = post(changeset, user, data)

    assert response.status_code == 200, response.content
    assert saved(rows) == [(0, DUST_JACKET), (1, BLANK), (2, COVER),
                           (3, STORY)]
    assert rows[3].title == 'A new title'
    assert [row.modified for row in rows[:3]] == before


def test_rows_after_a_deleted_row_numbered_without_a_gap(workbench):
    """A row marked to delete takes no number; the rows after it close up.

    The request: then everything is numbered again from 0; the classic
    page (_reorder_children in apps/oi/views.py) numbers from 0 with no
    gaps. Cover 0, A 1 marked to delete, B 2: a save gives B the number
    1, the types unchanged.
    """
    changeset, issue, story, user = workbench
    cover, deleted, last = make_rows(workbench, [(COVER, 0), (STORY, 1),
                                                 (STORY, 2)])
    deleted.deleted = True
    deleted.save()
    data = payload(changeset)
    data['issues'][0]['rows'][2]['title'] = 'A new title'

    response = post(changeset, user, data)

    assert response.status_code == 200, response.content
    assert saved([cover, last]) == [(0, COVER), (1, STORY)]


def test_title_save_keeps_a_second_cover(workbench):
    """A second cover stays a cover when a title is saved.

    3775 issues of the catalog have more than one sequence of type cover
    (e.g. issue 607, covers 0 and 5). The classic Reorder page never
    changes a type; the save of a title keeps the second cover a cover,
    at its number, and does not write it.
    """
    changeset, issue, story, user = workbench
    rows = make_rows(workbench, [(COVER, 0), (STORY, 1), (COVER, 2)])
    before = rows[2].modified
    data = payload(changeset)
    data['issues'][0]['rows'][1]['title'] = 'A new title'

    response = post(changeset, user, data)

    assert response.status_code == 200, response.content
    assert saved(rows) == [(0, COVER), (1, STORY), (2, COVER)]
    assert rows[2].modified == before


def test_rows_sent_before_the_cover_keep_that_order(workbench):
    """Rows the page puts before the cover are saved there.

    The page sends B, cover, A after "-1" or "0" typed in the number of
    B on cover 0, A 1, B 2. The request: -1 goes before 0, then
    everything is numbered again from 0; the classic page numbers the
    sequences from 0 in the order of the numbers typed, the type
    unchanged: B 0, cover 1, A 2.
    """
    changeset, issue, story, user = workbench
    cover, first, second = make_rows(workbench, [(COVER, 0), (STORY, 1),
                                                 (STORY, 2)])
    data = payload(changeset)
    sent = data['issues'][0]['rows']
    data['issues'][0]['rows'] = [sent[2], sent[0], sent[1]]

    response = post(changeset, user, data)

    assert response.status_code == 200, response.content
    assert saved([second, cover, first]) == [(0, STORY), (1, COVER),
                                             (2, STORY)]


def test_rows_numbered_from_zero_in_the_order_sent(workbench):
    """A save numbers the sequences 0, 1, 2 in the order of the list.

    The request: then everything is numbered again from 0; the classic
    page (_reorder_children in apps/oi/views.py) numbers from 0 with no
    gaps. Cover 0, A 2, B 5 become 0, 1, 2, the types unchanged.
    """
    changeset, issue, story, user = workbench
    rows = make_rows(workbench, [(COVER, 0), (STORY, 2), (STORY, 5)])
    data = payload(changeset)
    data['issues'][0]['rows'][1]['title'] = 'A new title'

    response = post(changeset, user, data)

    assert response.status_code == 200, response.content
    assert saved(rows) == [(0, COVER), (1, STORY), (2, STORY)]


# loads the script on a stub page that has one issue with the rows read
# from stdin, so that its main block runs calculate() on them; with
# "change", puts the text in the number field of that row and sends the
# page's change event; then prints, row by row in the order of the
# table, the id, the value of the number field, the value of the type
# field, whether the up and the down button are off and the text of the
# Range column; the drafts the page stores in localStorage are counted.
# With "drop", drags the handle of the first row given and drops it on
# the lower (after) or upper half of the second; with "key", presses
# Alt and the arrow key on the handle of that row.
RUN_PAGE = """
const fs = require('fs');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const state = input.state;
const any = () => ({
  dataset: {}, children: [],
  classList: {toggle() {}, add() {}, remove() {}, contains: () => false},
  addEventListener() {}, replaceChildren() {}, append() {},
  setAttribute() {}, closest: () => null, querySelector: () => any(),
  querySelectorAll: () => []});
const body = any();
Object.defineProperty(body, 'firstElementChild',
  {get: () => body.children[0] || null});
body.insertBefore = (element, before) => {
  body.children.splice(body.children.indexOf(element), 1);
  const at = body.children.indexOf(before);
  body.children.splice(at < 0 ? body.children.length : at, 0, element);
};
const section = any();
section.dataset = {issue: String(state.issues[0].id)};
section.querySelector = found => found === 'tbody' ? body : any();
const rows = new Map(state.issues[0].rows.map(row => {
  const element = any();
  element.id = row.id;
  element.dataset = {row: String(row.id)};
  element.closest = found => found === '[data-row]' ? element
    : found === '[data-issue]' ? section : null;
  element.steps = ['-1', '1'].map(
    step => Object.assign(any(), {dataset: {step}, disabled: false}));
  const fields = {};
  element.querySelector = found => {
    if (!fields[found]) {
      const field = any();
      field.closest = wanted => wanted === found ? field
        : element.closest(wanted);
      fields[found] = field;
    }
    return fields[found];
  };
  element.querySelectorAll = found =>
    found === '[data-step]' ? element.steps : [];
  Object.defineProperty(element, 'nextElementSibling', {get: () =>
    body.children[body.children.indexOf(element) + 1] || null});
  Object.defineProperty(element, 'previousElementSibling', {get: () =>
    body.children[body.children.indexOf(element) - 1] || null});
  element.offsetHeight = 10;
  element.getBoundingClientRect = () => ({top: 0});
  element.handle = Object.assign(any(), {getAttribute: () => 'true',
    matches: found => found === '[data-handle]', focus() {}});
  element.handle.closest = found => found === '[data-handle]'
    ? element.handle : element.closest(found);
  body.children.push(element);
  return [String(row.id), element];
}));
const handlers = {};
const root = any();
root.dataset = {saveUrl: '/save/'};
root.addEventListener = (type, handler) =>
  (handlers[type] = handlers[type] || []).push(handler);
root.querySelector = found => {
  const prefix = '[data-row="';
  if (found.startsWith(prefix)) return rows.get(found.slice(prefix.length,
    -2));
  return found.startsWith('[data-issue=') ? section : any();
};
globalThis.document = {
  getElementById: id => id === 'sequence-workbench' ? root
    : id === 'sequence-workbench-data'
      ? {textContent: JSON.stringify(state)} : null,
  querySelector: () => null, addEventListener() {}, activeElement: null,
  createElement: () => any()};
globalThis.window = {addEventListener() {}};
let stored = 0;
globalThis.localStorage = {getItem: () => null,
  setItem() { stored += 1; }, removeItem() {}, key: () => null,
  length: 0};
require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
if (input.change) {
  const field = rows.get(String(input.change.row))
    .querySelector('[data-sequence]');
  field.value = input.change.value;
  (handlers.change || []).forEach(handler => handler({target: field}));
}
const fire = (type, event) =>
  (handlers[type] || []).forEach(handler => handler(event));
if (input.drop) {
  const [from, to, after] = input.drop;
  fire('dragstart', {target: rows.get(String(from)).handle,
                     dataTransfer: {setData() {}}});
  fire('drop', {target: rows.get(String(to)), preventDefault() {},
                clientY: after ? 9 : 1});
}
if (input.key) {
  fire('keydown', {target: rows.get(String(input.key[0])).handle,
                   key: input.key[1], altKey: true, preventDefault() {}});
}
console.log(JSON.stringify({stored, rows: body.children.map(element => [
  element.id, element.querySelector('[data-sequence]').value,
  Number(element.querySelector('[data-field="type"]').value),
  element.steps.map(step => step.disabled),
  element.querySelector('[data-range]').textContent])}));
"""


def page_row(row_id, number, type_id, pages='1', deleted=False):
    """A row of the page's data, as sequence_snapshot gives it.

    pages: the page count shown in the row; deleted: the row is marked
    to delete.
    """
    return {'id': row_id, 'sequence': number, 'type': type_id,
            'deleted': deleted, 'pages': pages, 'uncertain': False,
            'title': '', 'feature': '', 'feature_text': '',
            'selected_features': []}


def run_page(layout, change=None, drop=None, key=None):
    """The rows of run_page_output, in the order of the table."""
    return run_page_output(layout, change, drop, key)['rows']


def run_page_output(layout, change=None, drop=None, key=None):
    """Run sequence_workbench.js in Node on the rows of layout.

    layout: (id, type id) of each row, numbered from 0 in that order;
    a third item gives its page count (text, '1' when left out), a
    fourth True marks it to delete.
    change: (row id, text) typed in the number field of that row, or
    None. drop: (dragged row id, row id dropped on, True for its lower
    half), or None. key: (row id, 'ArrowUp' or 'ArrowDown') pressed with
    Alt on the handle of that row, or None. Returns 'rows', in the order
    of the table, [id, number, type id, [up off, down off], Range text] of
    each row, and 'stored', how many times the draft went to
    localStorage.
    """
    state = {'version': 1, 'coverType': COVER,
             'noFeatureTypes': [8, 22, 24, 25],
             'issues': [{'id': 1, 'declared': None, 'uncertain': False,
                         'rows': [page_row(row[0], number, *row[1:])
                                  for number, row
                                  in enumerate(layout)]}]}
    data = {'state': state}
    if change:
        data['change'] = {'row': change[0], 'value': change[1]}
    if drop:
        data['drop'] = list(drop)
    if key:
        data['key'] = list(key)
    result = subprocess.run(
        [NODE, '-e', RUN_PAGE, str(SEQUENCE_WORKBENCH_JS)],
        input=json.dumps(data), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def order(result):
    """[id, number, type id] of each row of a run_page result."""
    return [row[:3] for row in result]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_page_shows_rows_before_the_cover_as_saved():
    """The page shows the dust jacket before the cover as it is saved.

    The rows of issue 568689: 0 insert or dust jacket, 1 blank page(s),
    2 cover, 3 comic story. The request: -1 goes before 0, as on the
    classic page; the page keeps their order and types.
    """
    result = run_page([(10, DUST_JACKET), (11, BLANK), (12, COVER),
                       (13, STORY)])

    assert order(result) == [[10, 0, DUST_JACKET], [11, 1, BLANK],
                             [12, 2, COVER], [13, 3, STORY]]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_page_keeps_a_second_cover_a_cover():
    """The page shows a second cover with the type cover.

    3775 issues of the catalog have more than one cover (issue 607:
    covers 0 and 5); the classic page never changes a type.
    """
    result = run_page([(10, COVER), (11, STORY), (12, COVER)])

    assert order(result) == [[10, 0, COVER], [11, 1, STORY],
                             [12, 2, COVER]]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('row_id, typed, ids', [
    # below 0, and 0 (a phone keypad may have no minus): before the cover
    (13, '-1', [13, 10, 11, 12]),
    (13, '-0,5', [13, 10, 11, 12]),
    (13, '0', [13, 10, 11, 12]),
    # between the cover and the row at 1
    (13, '0.5', [10, 13, 11, 12]),
    # the cover typed 1 goes after the row at 1 and stays a cover
    (10, '1', [11, 10, 12, 13]),
])
def test_number_typed_places_the_row_around_the_cover(row_id, typed, ids):
    """A number typed places a row before or after the cover.

    Cover 0, A 1, B 2, C 3. The request for the number field of each
    row: decimals and negative numbers work as on the classic page (1.5
    goes between 1 and 2, -1 goes before 0), then everything is numbered
    again from 0; wiki Sequence_Number: "Negative and decimal numbers
    can be used." The cover keeps the type cover wherever it goes.
    """
    types = {10: COVER, 11: STORY, 12: STORY, 13: STORY}

    result = run_page([(10, COVER), (11, STORY), (12, STORY), (13, STORY)],
                      (row_id, typed))

    assert order(result) == [[row, number, types[row]]
                             for number, row in enumerate(ids)]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('layout, buttons', [
    ([(10, COVER), (11, STORY), (12, STORY)],
     [[10, [True, False]], [11, [False, False]], [12, [False, True]]]),
    ([(10, DUST_JACKET), (11, COVER), (12, STORY)],
     [[10, [True, False]], [11, [False, False]], [12, [False, True]]]),
])
def test_cover_buttons_move_like_any_row(layout, buttons):
    """The up and down buttons of the cover work as on any other row.

    The request for the number field of each row: decimals and negative
    numbers work as on the classic page (1.5 goes between 1 and 2, -1
    goes before 0), and the classic page puts a row before the
    cover; 870 issues of the catalog have the dust jacket before the
    cover. Only up on the first row and down on the last are off.
    """
    result = run_page(layout)

    assert [[row[0], row[3]] for row in result] == buttons


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('drop, key, ids', [
    # C dropped on the upper half of the cover: before it
    ((13, 10, False), None, [13, 10, 11, 12]),
    # the cover dropped on the lower half of B: after it
    ((10, 12, True), None, [11, 12, 10, 13]),
    # Alt and the up arrow on the handle of A: before the cover
    (None, (11, 'ArrowUp'), [11, 10, 12, 13]),
])
def test_dragged_row_numbered_from_zero_around_the_cover(drop, key, ids):
    """A row dragged or moved with Alt and an arrow is numbered again.

    Cover 0, A 1, B 2, C 3. The request: -1 goes before 0, then
    everything is numbered again from 0; the classic page numbers from 0
    in the new order and never changes a type, so the cover stays a
    cover wherever it goes.
    """
    types = {10: COVER, 11: STORY, 12: STORY, 13: STORY}

    result = run_page([(10, COVER), (11, STORY), (12, STORY), (13, STORY)],
                      drop=drop, key=key)

    assert order(result) == [[row, number, types[row]]
                             for number, row in enumerate(ids)]


def page_numbers(range_text):
    """(first, last) page of a Range text: its first and last integer.

    A single integer gives first = last. Reading only the integers holds
    for "[4..6]" and for any other way of writing the same pages.
    """
    numbers = [int(n) for n in re.findall(r'\d+', range_text)]
    assert numbers, 'no page number in %r' % range_text
    return numbers[0], numbers[-1]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_range_counts_pages_of_rows_before_the_cover():
    """The Range counts the pages of the rows in the order shown.

    The first rows of issue 568689 (Ninja High School Textbook #1) keep
    the dust jacket before the cover, as the request "-1 goes before 0"
    allows. Dust jacket 1 page, cover 2, comic story 3: the cover
    is not the first row, so it does not wrap around the issue and every
    row takes its own pages, 1, 2-3 and 4-6, with no overlap and no page
    skipped.
    """
    result = run_page([(10, DUST_JACKET, '1'), (11, COVER, '2'),
                       (12, STORY, '3')])

    ranges = [row[4] for row in result]
    assert [page_numbers(text) for text in ranges] == [
        (1, 1), (2, 3), (4, 6)]
    assert 'wraparound' not in ranges[1]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_row_before_a_cover_of_two_pages_shows_no_wraparound():
    """No row wraps around when the first row is not the cover.

    Dust jacket 1 page, cover 2, comic story 3, as the first rows of
    issue 568689: only a cover that is the first row not marked to
    delete is the outside of the issue ([1, last] with "wraparound").
    The dust jacket before it is one page of its own, so no row of the
    table reads [1, last], wraparound or gatefold.
    """
    result = run_page([(10, DUST_JACKET, '1'), (11, COVER, '2'),
                       (12, STORY, '3')])

    ranges = {row[0]: row[4] for row in result}
    for text in ranges.values():
        assert 'wraparound' not in text
        assert 'gatefold' not in text
        assert '[1,' not in text
    assert page_numbers(ranges[10]) == (1, 1)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('layout', [
    # a row marked to delete before the cover does not count
    [(10, STORY, '1', True), (11, COVER, '2'), (12, STORY, '3')],
    # the cover first
    [(11, COVER, '2'), (12, STORY, '3')],
])
def test_cover_wraps_when_only_a_row_to_delete_is_before_it(layout):
    """A cover of two pages that is the first active row wraps around.

    The cover of two pages is the outside of the issue: its Range is
    [1, last] with "wraparound", and the story after it starts on page 2
    (2-4). A row marked to delete is not a page of the issue, so a cover
    after it is still the first row.
    """
    result = run_page(layout)

    ranges = {row[0]: row[4] for row in result}
    assert 'wraparound' in ranges[11]
    assert page_numbers(ranges[12]) == (2, 4)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_number_that_keeps_the_row_in_place_makes_no_unsaved_edit():
    """A number that leaves the row where it is changes nothing.

    Cover 0, A 1, B 2; "0.5" typed in the number field of A puts it
    between the cover and B, where it already is. The order stays the
    same and no draft is stored, so the page has no unsaved edit to
    warn about.
    """
    output = run_page_output([(10, COVER), (11, STORY), (12, STORY)],
                             (11, '0.5'))

    assert order(output['rows']) == [[10, 0, COVER], [11, 1, STORY],
                                     [12, 2, STORY]]
    assert output['stored'] == 0


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_range_of_a_row_to_delete_reads_mark_to_delete():
    """A row marked to delete reads "Mark to delete" in its Range.

    Its number field stays empty (wiki Sequence_Number: "An integer,
    unique to every story/item in the issue"), and the Range column says
    why. Cover 2 pages, A 1 page marked to delete, B 3 pages.
    """
    result = run_page([(10, COVER, '2'), (11, STORY, '1', True),
                       (12, STORY, '3')])

    ranges = {row[0]: row[4] for row in result}
    assert ranges[11] == 'Mark to delete'
