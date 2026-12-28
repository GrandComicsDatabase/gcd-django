# -*- coding: utf-8 -*-
"""A row marked to delete does not repeat the number of another row.

On the issue change page every row shows its sequence number in a small
field. A sequence marked to delete keeps its number in the data until
the change is approved, so after a move and Save its number can be the
one of an active sequence ("Gli arretrati" 4 and "Notte", to delete, 4).
The wiki page Sequence_Number says the number is "An integer, unique to
every story/item in the issue": the row to delete shows its number field
empty, and "Mark to delete" in its Range column says why.
"""

import json
import subprocess

import pytest

from apps.oi.models import CTYPES, StoryRevision
# reference_types is autouse: imported here, it puts the sequence types
# in the test DB before any fixture that needs them (any_edit_story_rev
# reads 'comic story'), also after a transactional test emptied the DB
from apps.oi.tests.test_sequence_workbench_reorder import (  # noqa: F401
    NODE, SEQUENCE_WORKBENCH_JS, _Tree, _page, reference_types)


@pytest.fixture
def two_rows_with_number_4(db, any_edit_story_rev, any_indexer):
    """An issue change with two sequences numbered 4, one to delete.

    Returns the changeset, the active sequence, the sequence marked to
    delete and the indexer who sees the page.
    """
    active = any_edit_story_rev
    changeset = active.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    active.sequence_number = 4
    active.deleted = False
    active.save()
    deleted = StoryRevision.objects.create(
        changeset=changeset, issue=active.issue, type=active.type,
        sequence_number=4, page_count=1, title='Notte', deleted=True)
    return changeset, active, deleted, any_indexer


def _number_field(tree, story):
    """The number field of the row of the sequence on the parsed page."""
    rows = tree.root.find_all(
        lambda e: e.tag == 'tr' and e.attrs.get('data-row') == str(story.id))
    assert len(rows) == 1, 'no single row for sequence %d' % story.id
    fields = rows[0].find_all(
        lambda e: e.tag == 'input' and 'data-sequence' in e.attrs)
    assert len(fields) == 1, 'no single number field in the row'
    return fields[0]


def test_row_to_delete_shows_no_number(two_rows_with_number_4):
    """The row to delete has an empty number field, the active one 4.

    Wiki Sequence_Number, line 14: "An integer, unique to every
    story/item in the issue"; a check of the page found that the
    sequence to delete showed 4 next to the active sequence 4.
    """
    changeset, active, deleted, user = two_rows_with_number_4
    tree = _Tree(_page(changeset, user))

    assert _number_field(tree, active).attrs.get('value') == '4'
    assert not _number_field(tree, deleted).attrs.get('value'), \
        'the row to delete repeats the number of an active row'


def test_number_field_of_row_to_delete_stays_off(two_rows_with_number_4):
    """The number field of a row to delete stays disabled (a guard).

    OI_Tutorial, line 167: "Mark To Delete: This button allows you to
    delete any sequences that existed before you reserved the issue"; a
    row marked so is not moved (the maintainer's rule: deleted rows are
    filtered out, #1147 r4751096882), so its number field takes no
    typing.
    """
    changeset, active, deleted, user = two_rows_with_number_4
    tree = _Tree(_page(changeset, user))

    assert 'disabled' in _number_field(tree, deleted).attrs
    assert 'disabled' not in _number_field(tree, active).attrs


def _step_buttons(tree, story):
    """The up and down buttons of the row of the sequence, by data-step."""
    rows = tree.root.find_all(
        lambda e: e.tag == 'tr' and e.attrs.get('data-row') == str(story.id))
    assert len(rows) == 1, 'no single row for sequence %d' % story.id
    buttons = rows[0].find_all(
        lambda e: e.tag == 'button' and 'data-step' in e.attrs)
    return {button.attrs['data-step']: button for button in buttons}


def test_up_and_down_of_row_to_delete_stay_off(two_rows_with_number_4):
    """The up and down buttons of a row to delete are disabled.

    The script skips a row marked to delete when it turns the buttons
    on and off, so only the page as sent keeps them off.
    """
    changeset, active, deleted, user = two_rows_with_number_4
    tree = _Tree(_page(changeset, user))

    buttons = _step_buttons(tree, deleted)
    assert sorted(buttons) == ['-1', '1']
    assert 'disabled' in buttons['-1'].attrs
    assert 'disabled' in buttons['1'].attrs
    active_buttons = _step_buttons(tree, active)
    assert sorted(active_buttons) == ['-1', '1']
    assert 'disabled' not in active_buttons['-1'].attrs
    assert 'disabled' not in active_buttons['1'].attrs


def test_active_row_without_old_credits_shows_its_number(
        two_rows_with_number_4):
    """An active row with no credits to migrate shows its own number.

    Wiki Sequence_Number, line 14: "An integer, unique to every
    story/item in the issue"; the request of the editor, point 1: the
    number stays visible on every row. Only a row marked to delete has an empty
    field, whatever its credits: "Lettere", with no old credits, shows
    2 in the page as sent, before the script numbers the rows again.
    """
    changeset, active, deleted, user = two_rows_with_number_4
    plain = StoryRevision.objects.create(
        changeset=changeset, issue=active.issue, type=active.type,
        sequence_number=2, page_count=1, title='Lettere', deleted=False)
    assert not plain.old_credits()
    tree = _Tree(_page(changeset, user))

    assert _number_field(tree, plain).attrs.get('value') == '2'


# loads the script on a page of the rows read from stdin (the state of
# the page), each row with its number field as the page sends it (empty
# on a row marked to delete); then, when the input says so, types a
# number in the field of one row and leaves it, as the user does; prints
# each row in its order on the page as [id, value of its number field]
RUN_PAGE = """
const fs = require('fs');
const {state, typed} = JSON.parse(fs.readFileSync(0, 'utf8'));
const any = () => ({
  dataset: {}, children: [],
  classList: {toggle() {}, add() {}, remove() {}, contains: () => false},
  addEventListener() {}, replaceChildren() {}, append() {},
  setAttribute() {}, focus() {}, querySelector: () => any(),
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
  // the value of a field is a string, as in a browser
  let value = row.deleted ? '' : String(row.sequence);
  element.field = any();
  Object.defineProperty(element.field, 'value',
    {get: () => value, set: text => { value = String(text); }});
  element.field.closest = found => found === '[data-sequence]'
    ? element.field : element.closest(found);
  element.closest = found => found === '[data-row]' ? element
    : found === '[data-issue]' ? section : null;
  element.querySelector = found =>
    found === '[data-sequence]' ? element.field : any();
  Object.defineProperty(element, 'nextElementSibling', {get: () =>
    body.children[body.children.indexOf(element) + 1] || null});
  body.children.push(element);
  return [String(row.id), element];
}));
const listeners = [];
const root = any();
root.dataset = {saveUrl: '/save/'};
root.addEventListener = (type, listener) => listeners.push([type, listener]);
root.querySelector = found => {
  const row = /^\\[data-row="(\\d+)"\\]$/.exec(found);
  if (row) return rows.get(row[1]);
  return found.startsWith('[data-issue=') ? section : any();
};
globalThis.document = {
  getElementById: id => id === 'sequence-workbench' ? root
    : id === 'sequence-workbench-data'
      ? {textContent: JSON.stringify(state)} : null,
  querySelector: () => null, addEventListener() {}, activeElement: null};
globalThis.window = {addEventListener() {}};
globalThis.localStorage = {
  getItem: () => null, setItem() {}, removeItem() {}, length: 0};
require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
if (typed) {
  const field = rows.get(String(typed.row)).field;
  field.value = typed.value;
  for (const [type, listener] of listeners) {
    if (type === 'change') listener({target: field});
  }
}
console.log(JSON.stringify(body.children.map(
  element => [element.id, element.field.value])));
"""


def _number_fields(typed=None):
    """The number fields on the page of four sequences, one to delete.

    The rows as on the page of that check after a move and Save: 10
    numbered 0, "Notte" (11) marked to delete and numbered 1, 12
    numbered 1 like it, 13 numbered 2. typed: {'row': id, 'value': text}
    typed in the number field of that row, or None for the page just
    loaded. Returns [id, value of its number field] for each row in its
    order on the page.
    """
    def row(row_id, sequence, deleted=False):
        return {'id': row_id, 'sequence': sequence, 'type': 19,
                'deleted': deleted, 'pages': '1', 'title': '',
                'feature': '', 'feature_text': '',
                'selected_features': []}
    state = {'version': 1, 'coverType': 6, 'noFeatureTypes': [],
             'issues': [{'id': 1, 'declared': None,
                         'rows': [row(10, 0), row(11, 1, deleted=True),
                                  row(12, 1), row(13, 2)]}]}
    result = subprocess.run(
        [NODE, '-e', RUN_PAGE, str(SEQUENCE_WORKBENCH_JS)],
        input=json.dumps({'state': state, 'typed': typed}),
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_script_leaves_the_number_of_a_row_to_delete_empty():
    """The script numbers the active rows and skips the row to delete.

    Wiki Sequence_Number, line 14: "An integer, unique to every
    story/item in the issue"; the design: calculate already skips the
    rows marked to delete and does not write their number. The page as
    loaded and after 0 is typed on the last row (13 moves first): the
    row to delete keeps its field empty, the others are numbered from 0.
    """
    assert dict(_number_fields()) == {
        10: '0', 11: '', 12: '1', 13: '2'}
    assert dict(_number_fields({'row': 13, 'value': '0'})) == {
        13: '0', 10: '1', 11: '', 12: '2'}
