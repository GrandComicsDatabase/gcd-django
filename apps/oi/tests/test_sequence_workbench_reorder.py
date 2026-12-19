# -*- coding: utf-8 -*-
"""The sequences of an issue change place without dragging.

On the issue change page each row shows its sequence number in a small
field: a number typed there moves the row, then the sequences are
numbered again from 0; decimals and negatives work as on the classic
reorder page (1.5 goes between 1 and 2, -1 before 0), with a point or a
comma. Up and down buttons next to the number move a row by one place,
by tap as by click; the drag handle shows only its icon. The button to
the classic reorder page is back, under the condition it had before.
"""

import html
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from django.conf import settings
from django.template.loader import render_to_string
from django.urls import reverse

from apps.gcd.models import StoryType
from apps.oi.models import CTYPES, StoryRevision
from apps.oi.sequence_workbench import workbench_context

SEQUENCE_WORKBENCH_JS = Path(settings.STATICFILES_DIRS[0], 'js',
                             'sequence_workbench.js')
NODE = shutil.which('node')
# loads the script, with no page for its main block, and prints the
# rows that a function of it, put in for %s, returns for the arguments
# read from stdin: the rows of an issue in their order, the place of the
# row that is moved, and what is typed or the step of a button; each
# row of the result as [id, sequence number]; null when the script has
# no such function
RUN_PLACING = (
    "const fs = require('fs');"
    "globalThis.document = {getElementById: () => null};"
    "require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));"
    "const [rows, index, value] = JSON.parse(fs.readFileSync(0, 'utf8'));"
    "const placed = typeof %(name)s === 'function'"
    "  ? %(name)s(rows, rows[index], value) : null;"
    "console.log(JSON.stringify(placed && placed.map("
    "  row => [row.id, row.sequence])));")

# six sequences numbered 0 to 5; the ids differ from the numbers
IDS = [100, 101, 102, 103, 104, 105]


def _rows():
    """The rows of an issue as the page keeps them: id and number."""
    return [{'id': row_id, 'sequence': number}
            for number, row_id in enumerate(IDS)]


def _run(name, index, value):
    """Run a function of sequence_workbench.js in Node on the six rows.

    name: placeSequence (value: the text typed in the number field of
    the row) or stepSequence (value: -1 for the up button, 1 for down).
    Returns the rows in their new order as [id, number], or None when
    the script has no such function.
    """
    result = subprocess.run(
        [NODE, '-e', RUN_PLACING % {'name': name},
         str(SEQUENCE_WORKBENCH_JS)],
        input=json.dumps([_rows(), index, value]), capture_output=True,
        text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _numbered(ids):
    """The rows in the order of ids, numbered again from 0."""
    return [[row_id, number] for number, row_id in enumerate(ids)]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('index, typed, order', [
    # 1.5 goes between 1 and 2, from below and from above
    (4, '1.5', [100, 101, 104, 102, 103, 105]),
    (0, '1.5', [101, 100, 102, 103, 104, 105]),
    # the comma is accepted as the point
    (4, '1,5', [100, 101, 104, 102, 103, 105]),
    (0, '1,5', [101, 100, 102, 103, 104, 105]),
    # -1 goes before 0
    (3, '-1', [103, 100, 101, 102, 104, 105]),
    (5, '-1', [105, 100, 101, 102, 103, 104]),
    # a decimal below 0 goes before 0 as well
    (2, '-0,5', [102, 100, 101, 103, 104, 105]),
])
def test_decimals_and_negatives_as_on_the_classic_page(index, typed,
                                                       order):
    """A decimal or a negative places the row as the classic page does.

    User's request, point 1: "1.5 va tra 1 e 2, -1 va prima di 0.
    Accetta sia il punto sia la virgola", then "tutto viene rinumerato
    da 0".
    """
    assert _run('placeSequence', index, typed) == _numbered(order)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('index, typed, order', [
    # up: sequence 4 becomes sequence 1, 1 to 3 move down by one
    (4, '1', [100, 104, 101, 102, 103, 105]),
    (5, '0', [105, 100, 101, 102, 103, 104]),
    # down: sequence 1 becomes sequence 3, 2 and 3 move up by one
    (1, '3', [100, 102, 103, 101, 104, 105]),
    (0, '5', [101, 102, 103, 104, 105, 100]),
    # spaces around the number do not count
    (1, ' 3 ', [100, 102, 103, 101, 104, 105]),
    # the number the row already has: nothing moves
    (3, '3', [100, 101, 102, 103, 104, 105]),
])
def test_whole_number_moves_the_row_to_that_number(index, typed, order):
    """A whole number moves the row up or down to that number.

    The editors cite a sequence by its number ("Sequence 17 - ...",
    point 1 of the user's request): after the move the row has the
    number typed, and all rows are numbered again from 0.
    """
    assert _run('placeSequence', index, typed) == _numbered(order)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('index, typed', [
    (2, 'abc'),
    (2, ''),
    (2, '1.2.3'),
    (4, 'x1'),
])
def test_text_that_is_no_number_leaves_the_order(index, typed):
    """Text that is not a number moves nothing; the numbers stay 0-5."""
    assert _run('placeSequence', index, typed) == _numbered(IDS)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_rows_are_numbered_again_from_zero():
    """After a move the numbers start at 0 and have no gaps or decimals.

    Rows that came with numbers such as 0, 2, 7, 7.5 (an older order)
    get 0 to 3 after the move; the moved row is placed by the numbers
    it saw: 1.5 typed on the last row puts it between 0 and 2.
    """
    rows = [{'id': row_id, 'sequence': number}
            for row_id, number in [(100, 0), (101, 2), (102, 7),
                                   (103, 7.5)]]
    result = subprocess.run(
        [NODE, '-e', RUN_PLACING % {'name': 'placeSequence'},
         str(SEQUENCE_WORKBENCH_JS)],
        input=json.dumps([rows, 3, '1.5']), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    assert json.loads(result.stdout) == _numbered([100, 103, 101, 102])


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('index, step, order', [
    (2, -1, [100, 102, 101, 103, 104, 105]),
    (2, 1, [100, 101, 103, 102, 104, 105]),
    (1, -1, [101, 100, 102, 103, 104, 105]),
    (4, 1, [100, 101, 102, 103, 105, 104]),
])
def test_up_and_down_buttons_move_the_row_by_one(index, step, order):
    """Up and down move a row by one whole place (point 2 of the request).

    The maintainer on #782: "would think integer increases are more
    useful".
    """
    assert _run('stepSequence', index, step) == _numbered(order)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('index, step', [
    # up on the first row, down on the last row
    (0, -1),
    (5, 1),
])
def test_up_on_the_first_and_down_on_the_last_row(index, step):
    """The first row cannot go up nor the last down: the order stays."""
    assert _run('stepSequence', index, step) == _numbered(IDS)


class _Element:
    """A tag of a rendered page with its attributes and children."""

    def __init__(self, tag, attrs, parent):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    def text(self):
        """The text of the element and its children, as one string."""
        return ''.join(child if isinstance(child, str) else child.text()
                       for child in self.children)

    def find_all(self, test):
        """The elements under this one for which test(element) holds."""
        found = []
        for child in self.children:
            if isinstance(child, _Element):
                if test(child):
                    found.append(child)
                found.extend(child.find_all(test))
        return found

    def classes(self):
        """The class names of the element."""
        return (self.attrs.get('class') or '').split()


class _Tree(HTMLParser):
    """Parses a rendered page into _Element objects under self.root."""

    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'source', 'track', 'wbr'}

    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.root = _Element('root', [], None)
        self.current = self.root
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        element = _Element(tag, attrs, self.current)
        self.current.children.append(element)
        if tag not in self.VOID:
            self.current = element

    def handle_startendtag(self, tag, attrs):
        self.current.children.append(_Element(tag, attrs, self.current))

    def handle_endtag(self, tag):
        element = self.current
        while element is not self.root and element.tag != tag:
            element = element.parent
        if element is not self.root:
            self.current = element.parent

    def handle_data(self, data):
        self.current.children.append(data)


def _hidden(element):
    """Whether a class of the element or of a parent hides it.

    "hidden" at some width (lg:hidden, max-sm:hidden, ...) or only for
    screen readers (sr-only); the row and the table above it count as
    shown.
    """
    while element is not None and element.tag != 'tr':
        for name in element.classes():
            if name == 'sr-only' or name.split(':')[-1] == 'hidden':
                return True
        if element.tag == 'input' and \
                element.attrs.get('type') == 'hidden':
            return True
        element = element.parent
    return False


def _label(element, tree):
    """The accessible name of a control: aria-label, title or a label."""
    name = element.attrs.get('aria-label') or element.attrs.get('title')
    if name:
        return name
    labelled = element.attrs.get('aria-labelledby')
    if labelled:
        return ' '.join(
            found.text() for found in tree.root.find_all(
                lambda e: e.attrs.get('id') in labelled.split()))
    if element.attrs.get('id'):
        labels = tree.root.find_all(
            lambda e: e.tag == 'label'
            and e.attrs.get('for') == element.attrs['id'])
        return ' '.join(label.text() for label in labels)
    return ''


@pytest.fixture(autouse=True)
def reference_types(db):
    """The sequence types the page and its rules look up by id."""
    for pk, name in [(19, 'comic story'), (6, 'cover'),
                     (7, 'cover reprint (on interior page)'),
                     (8, 'credits')]:
        StoryType.objects.get_or_create(
            pk=pk, defaults={'name': name, 'sort_code': pk})


@pytest.fixture
def workbench(any_edit_story_rev, any_indexer):
    """An issue change with one sequence, as on the issue change page."""
    story = any_edit_story_rev
    changeset = story.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    issue = changeset.issuerevisions.get(issue=story.issue)
    return changeset, issue, story, any_indexer


def _page(changeset, user):
    """The sequence part of the issue change page, as rendered."""
    return render_to_string('oi/edit/issue_changeset.html', {
        'changeset': changeset, 'user': user, 'CTYPES': CTYPES,
        **workbench_context(changeset)})


def _first_cell(page, story):
    """The parsed page and the first cell of the row of the sequence."""
    tree = _Tree(page)
    rows = tree.root.find_all(
        lambda e: e.tag == 'tr' and e.attrs.get('data-row') == str(story.id))
    assert len(rows) == 1
    cells = rows[0].find_all(lambda e: e.tag == 'td')
    assert cells
    return tree, cells[0]


def test_row_shows_its_number_in_a_field(workbench):
    """The number is a small field with a name, shown at every width.

    Point 1 of the request: "Il numero resta visibile su ogni riga a
    tutte le larghezze ... Al posto dello <span data-sequence> metti un
    piccolo campo numerico."
    """
    changeset, issue, story, user = workbench
    number = str(story.sequence_number)
    tree, cell = _first_cell(_page(changeset, user), story)

    fields = cell.find_all(
        lambda e: e.tag == 'input' and e.attrs.get('value') == number)
    assert len(fields) == 1, 'no field with the sequence number'
    field = fields[0]
    assert 'disabled' not in field.attrs
    assert 'readonly' not in field.attrs
    assert not _hidden(field)
    assert 'sequence' in _label(field, tree).lower()
    # the field takes the place of the text, which is not shown twice
    assert not cell.find_all(
        lambda e: e.tag != 'input' and 'data-sequence' in e.attrs)


def test_row_has_up_and_down_buttons(workbench):
    """Up and down buttons next to the number, shown at every width.

    Point 2 of the request: "due pulsanti su/giu' (U+25B2 U+25BC) sempre
    visibili, a ogni larghezza"; each needs a name for screen readers.
    """
    changeset, issue, story, user = workbench
    tree, cell = _first_cell(_page(changeset, user), story)
    buttons = cell.find_all(lambda e: e.tag == 'button')

    for arrow, word in [('\u25b2', 'up'), ('\u25bc', 'down')]:
        found = [button for button in buttons if arrow in button.text()]
        assert len(found) == 1, 'no %s button' % word
        button = found[0]
        assert button.attrs.get('type') == 'button'
        assert not _hidden(button)
        assert word in _label(button, tree).lower()


def test_drag_handle_shows_only_its_icon(workbench):
    """The handle stays for dragging, without the word "Drag".

    Point 2 of the request: "la maniglia diventa la sola icona U+22EE
    U+22EE senza la parola 'Drag'".
    """
    changeset, issue, story, user = workbench
    tree, cell = _first_cell(_page(changeset, user), story)
    handles = cell.find_all(lambda e: 'data-handle' in e.attrs)

    assert len(handles) == 1
    handle = handles[0]
    assert handle.attrs.get('draggable') == 'true'
    assert re.sub(r'\s', '', html.unescape(handle.text())) == \
        '\u22ee\u22ee'


def test_number_buttons_and_menu_stay_on_one_line(workbench):
    """The number, the arrows, Edit and the menu share one line.

    The maintainer on #1256 (issuecomment-7865679006): "on medium /
    large screens each sequence now has two rows, the menu is on its
    own line". The first cell has a fixed width in the table, so a
    line that may wrap puts the menu under the number when the
    controls are a few pixels wider than the cell (another font).
    """
    changeset, issue, story, user = workbench
    tree, cell = _first_cell(_page(changeset, user), story)
    number = cell.find_all(lambda e: 'data-sequence' in e.attrs)[0]
    menu = cell.find_all(lambda e: 'data-menu-toggle' in e.attrs)[0]

    line = number.parent
    assert 'flex' in line.classes()
    assert line.find_all(lambda e: e is menu), \
        'the menu is not on the line of the number'
    wraps = [name for name in line.classes()
             if name.split(':')[-1] in ('flex-wrap', 'flex-wrap-reverse')]
    assert not wraps, 'the line of the number may wrap: %s' % wraps


def test_reorder_button_follows_the_condition_of_before(workbench):
    """The button to the classic reorder page, under its old condition.

    Point 2 of the request: "Rimetti inoltre il pulsante 'Reorder Issue
    Sequences' ... (issue_revision.source and
    issue_revision.story_set.count > 1)".
    """
    changeset, issue, story, user = workbench
    url = reverse('reorder_stories', kwargs={
        'issue_id': issue.source.id, 'changeset_id': changeset.id})

    # one sequence: nothing to reorder
    page = _page(changeset, user)
    assert 'Reorder Issue Sequences' not in page
    assert url not in page

    # two sequences of an issue that exists
    StoryRevision.clone_revision(story, changeset, issue)
    page = _page(changeset, user)
    assert page.count('Reorder Issue Sequences') == 1
    assert page.count(url) == 1

    # an issue that is being added, here a variant of the issue, has no
    # classic reorder page
    changeset.change_type = CTYPES['issue_add']
    changeset.save()
    issue.variant_of = issue.issue
    issue.issue = None
    issue.save()
    changeset.storyrevisions.update(issue=None)
    page = _page(changeset, user)
    assert 'Reorder Issue Sequences' not in page


# loads the script, with no page for its main block, and prints what a
# function of it, put in for %s, returns for the list of arguments read
# from stdin, as JSON; each row of a list of rows as its id; null when
# the script has no such function
RUN_FUNCTION = (
    "const fs = require('fs');"
    "globalThis.document = {getElementById: () => null};"
    "require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));"
    "const args = JSON.parse(fs.readFileSync(0, 'utf8'));"
    "const out = typeof %(name)s === 'function' ? %(name)s(...args) : null;"
    "console.log(JSON.stringify(Array.isArray(out)"
    "  ? out.map(row => row.id) : out === undefined ? null : out));")


def _call(name, *args):
    """Run a function of sequence_workbench.js in Node on args.

    Returns what it gives, read as JSON (a list of rows as their ids),
    or None when the script has no such function.
    """
    result = subprocess.run(
        [NODE, '-e', RUN_FUNCTION % {'name': name},
         str(SEQUENCE_WORKBENCH_JS)],
        input=json.dumps(list(args)), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('index, count, step, cover, allowed', [
    # six rows, no cover: up off on the first row, down off on the last
    (0, 6, -1, False, False),
    (0, 6, 1, False, True),
    (5, 6, 1, False, False),
    (5, 6, -1, False, True),
    (2, 6, -1, False, True),
    (2, 6, 1, False, True),
    # six rows, the first is the cover: it moves like any other row, so
    # the answer is the same with or without a cover
    (0, 6, -1, True, False),
    (1, 6, -1, True, True),
    (2, 6, -1, True, True),
    (0, 6, 1, True, True),
    (5, 6, 1, True, False),
    # the cover alone: it can go nowhere
    (0, 1, 1, True, False),
    # one row: it can go nowhere
    (0, 1, -1, False, False),
    (0, 1, 1, False, False),
])
def test_up_and_down_off_where_the_row_cannot_move(index, count, step,
                                                   cover, allowed):
    """canStep says whether the up (-1) or down (1) button of a row works.

    Architect, point 2(d): "frecce spente sulla prima e ultima riga".
    A cover moves like any other row: the user's request for the
    number field of each row, "Devono valere i decimali e i negativi
    come nella pagina classica: 1.5 va tra 1 e 2, -1 va prima di 0", as
    on the classic Reorder page, which puts a row before the cover. index
    is the place of the row among the count rows not marked to delete;
    cover, whether the first of them is a cover, changes nothing.
    """
    assert _call('canStep', index, count, step, cover) is allowed


def _issue_rows(ids, deleted=()):
    """The rows of an issue in order: id, and deleted for those marked."""
    return [{'id': row_id, 'deleted': row_id in deleted} for row_id in ids]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_deleted_rows_keep_their_places():
    """A row marked to delete stays where it is when the others move.

    The base move() never moves a deleted row; the maintainer's rule:
    deleted rows are filtered out (#1147 r4751096882). Rows a, b
    (deleted), c, d with the others placed as d, a, c give d, b, a, c.
    """
    rows = _issue_rows([1, 2, 3, 4], deleted={2})
    placed = [rows[3], rows[0], rows[2]]

    assert _call('withDeletedInPlace', rows, placed) == [4, 2, 1, 3]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_no_deleted_row_gives_the_new_order():
    """With no row marked to delete the rows are the placed ones."""
    rows = _issue_rows([1, 2, 3, 4])
    placed = [rows[2], rows[0], rows[3], rows[1]]

    assert _call('withDeletedInPlace', rows, placed) == [3, 1, 4, 2]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_all_rows_deleted_stay_as_they_are():
    """With every row marked to delete nothing is placed or moved."""
    rows = _issue_rows([1, 2, 3], deleted={1, 2, 3})

    assert _call('withDeletedInPlace', rows, []) == [1, 2, 3]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('index, typed, order', [
    # 5.5 on six rows numbered 0 to 5: after sequence 5
    (0, '5.5', [101, 102, 103, 104, 105, 100]),
    (2, '5,5', [100, 101, 103, 104, 105, 102]),
    # a decimal far past the last number goes last as well
    (3, '99.5', [100, 101, 102, 104, 105, 103]),
])
def test_decimal_past_the_last_number_goes_last(index, typed, order):
    """A decimal larger than every number places the row last.

    Keeps the classic page's rule for decimals at the end of the list:
    wiki Sequence_Number, "a sequence number of 0.5 will insert the next
    sequence in between existing Sequence 0 and Sequence 1", so 5.5
    comes after sequence 5; user's request, point 1, "Devono valere i
    decimali ... come nella pagina classica".
    """
    assert _run('placeSequence', index, typed) == _numbered(order)


def _sequence_field(cell):
    """The field of the first cell that shows the sequence number."""
    fields = cell.find_all(
        lambda e: e.tag == 'input' and e.attrs.get('aria-label')
        == 'Sequence number')
    assert len(fields) == 1, 'no field named Sequence number'
    return fields[0]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_up_button_moves_up_and_down_button_moves_down(workbench):
    """The step of each rendered arrow moves the row its way.

    Keeps the up button (U+25B2) moving a row up by one place and the
    down button (U+25BC) moving it down: the step each renders is given
    to the real stepSequence. User's request, point 2, "due pulsanti
    su/giu'"; the maintainer on #782: "would think integer increases are
    more useful".
    """
    changeset, issue, story, user = workbench
    tree, cell = _first_cell(_page(changeset, user), story)
    steps = {}
    for arrow in ['\u25b2', '\u25bc']:
        found = cell.find_all(
            lambda e: e.tag == 'button' and arrow in e.text())
        assert len(found) == 1
        steps[arrow] = int(found[0].attrs['data-step'])

    assert _run('stepSequence', 2, steps['\u25b2']) == \
        _numbered([100, 102, 101, 103, 104, 105])
    assert _run('stepSequence', 2, steps['\u25bc']) == \
        _numbered([100, 101, 103, 102, 104, 105])


def test_number_field_is_the_one_the_script_reads(workbench):
    """The number field carries data-sequence, and nothing else does.

    Keeps the field that the script reads and writes back: the change
    handler and calculate() of sequence_workbench.js find the number of
    a row by data-sequence, and calculate() stops on a row without it.
    User's request, point 1: "Al posto dello <span data-sequence> metti
    un piccolo campo numerico."
    """
    changeset, issue, story, user = workbench
    tree, cell = _first_cell(_page(changeset, user), story)
    field = _sequence_field(cell)

    assert 'data-sequence' in field.attrs
    assert field.attrs.get('value') == str(story.sequence_number)
    assert cell.find_all(lambda e: 'data-sequence' in e.attrs) == [field]


def test_number_field_opens_the_decimal_keypad(workbench):
    """On touch screens the number field opens the decimal keypad.

    Keeps the approved keypad: the design, "con tastiera numerica;
    niente freccette su/giu' del browser" (a text field), and decimals
    as on the classic page (request, point 1), so the keypad has the
    decimal point; inputmode decimal stays ("it changes the approved
    'tastiera numerica'").
    """
    changeset, issue, story, user = workbench
    tree, cell = _first_cell(_page(changeset, user), story)
    field = _sequence_field(cell)

    assert field.attrs.get('type') == 'text'
    assert field.attrs.get('inputmode') == 'decimal'


def _place(element, order):
    """The place of element in order, a list of elements of the page.

    Compared by identity: two elements with the same tag and attributes
    are different places.
    """
    places = [place for place, found in enumerate(order)
              if found is element]
    assert len(places) == 1
    return places[0]


def _only(found, name):
    """The one element of found; fails, naming it, if there are more."""
    assert len(found) == 1, 'not exactly one %s' % name
    return found[0]


def test_number_comes_before_the_up_and_down_buttons(workbench):
    """In the row: handle, number, up, down, then Edit.

    The design of the page: the handle, the sequence number field, Move
    up, Move down, in this order in the first cell; Edit in the cell
    after. User's request, point 2: "Accanto al numero aggiungi due
    pulsanti su/giu'"; point 6: Edit and the menu "restano all'inizio
    della riga". Only the order among them is checked.
    """
    changeset, issue, story, user = workbench
    tree, cell = _first_cell(_page(changeset, user), story)
    order = cell.find_all(lambda e: True)

    handle = _only(cell.find_all(lambda e: 'data-handle' in e.attrs),
                   'handle')
    number = _only(cell.find_all(
        lambda e: e.tag == 'input' and 'data-sequence' in e.attrs),
        'number field')
    up = _only(cell.find_all(
        lambda e: e.tag == 'button' and e.attrs.get('data-step') == '-1'),
        'up button')
    down = _only(cell.find_all(
        lambda e: e.tag == 'button' and e.attrs.get('data-step') == '1'),
        'down button')

    places = [_place(element, order)
              for element in [handle, number, up, down]]
    assert places == sorted(places), \
        'handle, number, up and down are not in this order'

    # Edit stays after the buttons, in the whole row
    row = _only(tree.root.find_all(
        lambda e: e.tag == 'tr'
        and e.attrs.get('data-row') == str(story.id)), 'row')
    row_order = row.find_all(lambda e: True)
    edit_url = reverse('edit_revision', kwargs={'model_name': 'story',
                                                'id': story.id})
    edits = row.find_all(
        lambda e: e.tag == 'a' and e.attrs.get('href') == edit_url)
    assert edits, 'no Edit link in the row'
    assert _place(edits[0], row_order) > _place(down, row_order)


def test_reorder_button_comes_before_the_reprint_links(workbench):
    """Reorder, the reprint links, Add Reprint, in this order.

    The classic page on beta, templates/oi/edit/issue_changeset.html:
    Reorder, then the reprint links; the web design decision after the
    maintainer's comment on the pull request (2026-12-19, "for above /
    below see main poll"): the three go in the band above the table,
    Copy Sequences stays under it with the buttons that add rows
    (test_sequence_workbench_add_buttons.py checks the bands). Only the
    order among the three is checked here.
    """
    changeset, issue, story, user = workbench
    StoryRevision.clone_revision(story, changeset, issue)
    assert issue.can_add_reprints()
    page = _page(changeset, user)

    marks = [
        ('Reorder Issue Sequences', reverse('reorder_stories', kwargs={
            'issue_id': issue.source.id, 'changeset_id': changeset.id})),
        ('Edit Issue & Sequence Reprint Links',
         reverse('list_issue_reprints', kwargs={'id': issue.id})),
        ('Add Reprint', reverse('add_issue_reprint', kwargs={
            'issue_id': issue.id, 'changeset_id': changeset.id})),
    ]
    for name, mark in marks:
        assert page.count(mark) == 1, 'not exactly one %s' % name

    places = [page.index(mark) for name, mark in marks]
    assert places == sorted(places), \
        'Reorder, reprint links and Add Reprint not in this order'


def _menu_toggle(cell):
    """The button of the first cell that opens the menu of the row."""
    return _only(cell.find_all(
        lambda e: e.tag == 'button' and 'data-menu-toggle' in e.attrs),
        'menu button')


def _shown_text(toggle):
    """The text of the menu button without its "M" mark, no spaces."""
    def text(element):
        if 'data-migration-needed' in element.attrs:
            return ''
        return ''.join(child if isinstance(child, str) else text(child)
                       for child in element.children)
    return re.sub(r'\s', '', html.unescape(text(toggle)))


def test_menu_button_shows_the_mark_and_keeps_its_name(workbench):
    """The menu button shows U+22EF, its name for screen readers stays.

    User's request, point 6: "il menu e' un pulsante" U+22EF "che si
    apre al click o al tap"; the design of the page. The mark lets the
    first cell fit on one line, and the label "Sequence actions" stays
    for screen readers.
    """
    changeset, issue, story, user = workbench
    for field in ('script', 'pencils', 'inks', 'colors', 'letters',
                  'editing'):
        setattr(story, field, '')
    story.save()
    tree, cell = _first_cell(_page(changeset, user), story)
    toggle = _menu_toggle(cell)

    assert _shown_text(toggle) == '\u22ef'
    assert toggle.attrs.get('aria-label') == 'Sequence actions'
    assert not toggle.find_all(
        lambda e: 'data-migration-needed' in e.attrs)


def test_menu_button_keeps_the_mark_of_credits_to_migrate(workbench):
    """A row with credits to migrate keeps its "M" on the menu button.

    The "M" says that the row has credits in text to migrate, and the
    name for screen readers says it too; the mark U+22EF of point 6 of
    the user's request only takes the place of the word "Actions".
    """
    changeset, issue, story, user = workbench
    story.script = 'Some Writer'
    story.save()
    tree, cell = _first_cell(_page(changeset, user), story)
    toggle = _menu_toggle(cell)

    marks = toggle.find_all(lambda e: 'data-migration-needed' in e.attrs)
    assert len(marks) == 1
    assert marks[0].text().strip() == 'M'
    assert _shown_text(toggle) == '\u22ef'
    assert toggle.attrs.get('aria-label') == \
        'Sequence actions: credits to migrate'


def test_menu_button_title_names_the_menu(workbench):
    """The hint of the menu button names the menu, not "Actions".

    The design of the buttons: in the title "open Actions" becomes "open
    the menu", because the button no longer shows the word "Actions".
    The part "Credits to migrate \u2014 " is the one of the base
    template, sequence_row.html line 12.
    """
    changeset, issue, story, user = workbench
    story.script = 'Some Writer'
    story.save()
    tree, cell = _first_cell(_page(changeset, user), story)
    toggle = _menu_toggle(cell)

    title = toggle.attrs.get('title')
    assert title == 'Credits to migrate \u2014 open the menu'
    assert 'Actions' not in title


def test_menu_button_of_a_plain_row_has_no_title(workbench):
    """A row without credits to migrate gets no hint on its menu button.

    The base template, sequence_row.html line 12, gives the title
    "Credits to migrate ..." only to a row with credits to migrate; any
    other row has no title and the name "Sequence actions".
    """
    changeset, issue, story, user = workbench
    for field in ('script', 'pencils', 'inks', 'colors', 'letters',
                  'editing'):
        setattr(story, field, '')
    story.save()
    tree, cell = _first_cell(_page(changeset, user), story)
    toggle = _menu_toggle(cell)

    assert 'title' not in toggle.attrs
    assert toggle.attrs.get('aria-label') == 'Sequence actions'


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_second_row_without_a_cover_can_go_up():
    """Without a cover the second row can take the place of the first.

    canStep's docstring: "the first row cannot go up and the last cannot
    go down"; wiki Sequence_Number: the first sequence is "usually the
    cover", so an issue may start with another sequence, which moves.
    """
    assert _call('canStep', 1, 3, -1, False) is True


def test_menu_button_of_a_row_to_delete_has_no_mark(workbench):
    """A row marked to delete gets the plain menu button, credits or not.

    The base template, sequence_row.html lines 12-13, gives the name
    "...: credits to migrate", the title and the "M" mark only under
    "not story.deleted and story.old_credits": a row marked to delete
    that has old credits keeps the name "Sequence actions", no title
    and no "M".
    """
    changeset, issue, story, user = workbench
    story.script = 'Some Writer'
    story.deleted = True
    story.save()
    assert story.old_credits()
    tree, cell = _first_cell(_page(changeset, user), story)
    toggle = _menu_toggle(cell)

    assert toggle.attrs.get('aria-label') == 'Sequence actions'
    assert 'title' not in toggle.attrs
    assert not toggle.find_all(
        lambda e: 'data-migration-needed' in e.attrs)


def test_menu_button_names_the_menu_of_its_row(workbench):
    """The menu button controls the menu of its own row, shown closed.

    The base template, sequence_row.html line 12, gives the button
    aria-expanded="false" and aria-controls="sequence-menu-<id>", the
    id of the menu of sequence_menu.html in the same row; the script
    turns aria-expanded to "true" when it opens the menu.
    """
    changeset, issue, story, user = workbench
    tree, cell = _first_cell(_page(changeset, user), story)
    toggle = _menu_toggle(cell)
    menu = _only(cell.find_all(lambda e: 'data-menu' in e.attrs), 'menu')

    assert menu.attrs.get('id')
    assert toggle.attrs.get('aria-controls') == menu.attrs['id']
    assert toggle.attrs.get('aria-expanded') == 'false'


def test_menu_button_mark_is_hidden_from_screen_readers(workbench):
    """The "M" of the menu button is hidden from screen readers.

    The base template, sequence_row.html line 13, gives the "M" span
    aria-hidden="true": the name of the button already says "credits to
    migrate", so a screen reader that also read the "M" would say it
    twice.
    """
    changeset, issue, story, user = workbench
    story.script = 'Some Writer'
    story.save()
    tree, cell = _first_cell(_page(changeset, user), story)
    toggle = _menu_toggle(cell)

    mark = _only(toggle.find_all(
        lambda e: 'data-migration-needed' in e.attrs), 'M mark')
    assert mark.attrs.get('aria-hidden') == 'true'
    assert 'credits to migrate' in toggle.attrs.get('aria-label')


# loads the script on a stub page that has one issue with the rows read
# from stdin, so that its main block runs calculate() on them, and
# prints, row by row in the order of the table, the id and whether its
# up and its down button are off
RUN_CALCULATE = """
const fs = require('fs');
const state = JSON.parse(fs.readFileSync(0, 'utf8'));
const any = () => ({
  dataset: {}, children: [],
  classList: {toggle() {}, add() {}, remove() {}, contains: () => false},
  addEventListener() {}, replaceChildren() {}, append() {},
  setAttribute() {}, querySelector: () => any(), querySelectorAll: () => []});
const body = any();
Object.defineProperty(body, 'firstElementChild',
  {get: () => body.children[0] || null});
body.insertBefore = (element, before) => {
  body.children.splice(body.children.indexOf(element), 1);
  const at = body.children.indexOf(before);
  body.children.splice(at < 0 ? body.children.length : at, 0, element);
};
const rows = new Map(state.issues[0].rows.map(row => {
  const element = any();
  element.id = row.id;
  element.steps = ['-1', '1'].map(
    step => Object.assign(any(), {dataset: {step}, disabled: false}));
  element.querySelectorAll = found =>
    found === '[data-step]' ? element.steps : [];
  Object.defineProperty(element, 'nextElementSibling', {get: () =>
    body.children[body.children.indexOf(element) + 1] || null});
  body.children.push(element);
  return [String(row.id), element];
}));
const section = any();
section.querySelector = found => found === 'tbody' ? body : any();
const root = any();
root.dataset = {saveUrl: '/save/'};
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
globalThis.localStorage = {getItem: () => null, length: 0};
require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
console.log(JSON.stringify(body.children.map(
  element => [element.id, element.steps.map(step => step.disabled)])));
"""


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_page_turns_off_up_on_the_first_row_and_down_on_the_last():
    """On the page only up on the first row and down on the last are off.

    Runs the script's own calculate() on an issue of a cover and two
    stories. A cover moves like any other row: the user's request for
    the number field of each row, "Devono valere i decimali e i negativi
    come nella pagina classica: 1.5 va tra 1 e 2, -1 va prima di 0", as
    on the classic Reorder page, which puts a row before the cover.
    So up is off on the cover, the first row, and down on the last row;
    the others work.
    """
    def row(row_id, sequence_type):
        return {'id': row_id, 'sequence': row_id - 10,
                'type': sequence_type, 'deleted': False, 'pages': '1',
                'title': '', 'feature': '', 'feature_text': '',
                'selected_features': []}
    state = {'version': 1, 'coverType': 6, 'noFeatureTypes': [],
             'issues': [{'id': 1, 'declared': None,
                         'rows': [row(10, 6), row(11, 19), row(12, 19)]}]}
    result = subprocess.run(
        [NODE, '-e', RUN_CALCULATE, str(SEQUENCE_WORKBENCH_JS)],
        input=json.dumps(state), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    # each row: id, [up off, down off]
    assert json.loads(result.stdout) == [
        [10, [True, False]],
        [11, [False, False]],
        [12, [False, True]],
    ]
