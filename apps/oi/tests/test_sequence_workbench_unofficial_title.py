"""
The unofficial title and the first line in the sequence list of an issue
change (the inline sequence workbench).

Each row has a "[ ]" toggle next to its Title field, bound to the
sequence's ``title_inferred``, highlighted when on and with
``aria-pressed``; the toggle is part of the snapshot sent to the page and
of the save. When the title is empty, the Title placeholder shows the
first line in double quotes followed by " (first line)", or "no title"
when there is no first line either. The first line is not edited from
the list.
"""
import json
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.conf import settings
from django.template.loader import render_to_string

from apps.gcd.models import StoryType
from apps.oi.models import CTYPES
from apps.oi.sequence_workbench import sequence_snapshot, workbench_context
from apps.oi.tests import test_sequence_workbench as sequence_tests
from apps.oi.tests.test_sequence_workbench import add_rows, payload, post

# The fixtures of the workbench tests, used here as they are.
reference_types = sequence_tests.reference_types
workbench = sequence_tests.workbench

VOID_TAGS = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
             'link', 'meta', 'source', 'track', 'wbr'}


class Elements(HTMLParser):
    """Every element of an HTML fragment with its attributes and text.

    Used by the tests below to find the title field and its toggle in the
    rendered sequence row, whatever the order of the attributes.
    """

    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.open = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        element = dict(attrs)
        element['<tag>'] = tag
        element['<text>'] = ''
        self.elements.append(element)
        if tag not in VOID_TAGS:
            self.open.append(element)

    def handle_endtag(self, tag):
        for index in range(len(self.open) - 1, -1, -1):
            if self.open[index]['<tag>'] == tag:
                del self.open[index:]
                break

    def handle_data(self, data):
        for element in self.open:
            element['<text>'] += data


def title_cell(html):
    """The elements of the table cell that holds the Title field."""
    cells = [chunk for chunk in html.split('<td')
             if 'data-field="title"' in chunk]
    assert len(cells) == 1, 'one Title cell expected in the row'
    return Elements('<td' + cells[0]).elements


def title_field(elements):
    """The Title input of a cell."""
    fields = [element for element in elements
              if element.get('data-field') == 'title']
    assert len(fields) == 1
    return fields[0]


def unofficial_toggle(elements):
    """The "[ ]" toggle of a cell, a button with aria-pressed, or None."""
    toggles = [element for element in elements
               if 'aria-pressed' in element and
               (element['<tag>'] == 'button' or
                element.get('role') == 'button') and
               '[ ]' in ' '.join(element['<text>'].split())]
    assert len(toggles) <= 1
    return toggles[0] if toggles else None


def render_row(workbench, story):
    changeset, issue, _, _ = workbench
    return render_to_string('oi/bits/sequence_row.html', {
        'story': story, 'issue_revision': issue, 'changeset': changeset,
        'sequence_types': StoryType.objects.all(), 'CTYPES': CTYPES,
    })


def snapshot_row(changeset, story):
    rows = [row for issue in sequence_snapshot(changeset)
            for row in issue['rows'] if row['id'] == story.pk]
    assert len(rows) == 1
    return rows[0]


@pytest.mark.parametrize('inferred', [True, False])
def test_snapshot_carries_the_unofficial_title(workbench, inferred):
    """The rows sent to the page say whether the title is unofficial."""
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = inferred
    story.save()
    row = snapshot_row(changeset, story)
    assert row.get('title_inferred') is inferred


@pytest.mark.parametrize('inferred', [True, False])
def test_save_stores_the_unofficial_title(workbench, inferred):
    """The toggle, sent with the row as the page sends it, is saved."""
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = not inferred
    story.save()
    data = payload(changeset)
    data['issues'][0]['rows'][0]['title_inferred'] = inferred
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.title_inferred is inferred
    assert story.title == 'Some Title'


def test_saved_unofficial_title_is_shown_after_a_reload(workbench):
    """After Save and a reload, the page has the saved title_inferred."""
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = False
    story.save()
    data = payload(changeset)
    data['issues'][0]['rows'][0]['title_inferred'] = True
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    context = workbench_context(changeset)
    rows = context['sequence_workbench']['issues'][0]['rows']
    assert rows[0].get('title_inferred') is True
    html = render_to_string('oi/edit/issue_changeset.html', dict(
        changeset=changeset, user=user, CTYPES=CTYPES, **context))
    toggle = unofficial_toggle(title_cell(html))
    assert toggle is not None, 'no "[ ]" toggle next to the title'
    assert toggle['aria-pressed'] == 'true'


@pytest.mark.parametrize('inferred, pressed', [(True, 'true'),
                                               (False, 'false')])
def test_row_has_the_toggle_next_to_the_title(workbench, inferred, pressed):
    """The toggle sits in the Title cell and tells its state."""
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = inferred
    story.save()
    toggle = unofficial_toggle(title_cell(render_row(workbench, story)))
    assert toggle is not None, 'no "[ ]" toggle next to the title'
    assert toggle['aria-pressed'] == pressed


def test_toggle_is_highlighted_when_on(workbench):
    """The toggle looks different when the title is unofficial."""
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    looks = {}
    for inferred in (True, False):
        story.title_inferred = inferred
        story.save()
        toggle = unofficial_toggle(title_cell(render_row(workbench, story)))
        assert toggle is not None, 'no "[ ]" toggle next to the title'
        looks[inferred] = set(toggle.get('class', '').split())
    assert looks[True] != looks[False]


@pytest.mark.parametrize('first_line, placeholder', [
    ('Once upon a time', '"Once upon a time" (first line)'),
    ('', 'no title'),
])
def test_title_placeholder_without_a_title(workbench, first_line,
                                           placeholder):
    """An empty title shows the first line, or "no title" without one;
    the first line has no field of its own in the list.
    """
    changeset, issue, story, user = workbench
    story.title = ''
    story.title_inferred = False
    story.first_line = first_line
    story.save()
    html = render_row(workbench, story)
    field = title_field(title_cell(html))
    assert field.get('value', '') == ''
    assert field.get('placeholder') == placeholder
    assert 'data-field="first_line"' not in html


def test_save_leaves_the_first_line_unchanged(workbench):
    """A first line sent with the row is not written."""
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = False
    story.first_line = 'Once upon a time'
    story.save()
    data = payload(changeset)
    data['issues'][0]['rows'][0].update(title_inferred=True,
                                        first_line='Something else')
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.title_inferred is True
    assert story.first_line == 'Once upon a time'


def test_save_leaves_deleted_sequences_untouched(workbench):
    """The toggle of a sequence marked to delete is not written."""
    changeset, issue, story, user = workbench
    deleted, = add_rows(story, changeset, issue, 1)
    deleted.title = 'Deleted Title'
    deleted.title_inferred = False
    deleted.deleted = True
    deleted.save()
    story.title = 'Some Title'
    story.title_inferred = False
    story.save()
    data = payload(changeset)
    for row in data['issues'][0]['rows']:
        row['title_inferred'] = True
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    deleted.refresh_from_db()
    assert story.title_inferred is True
    assert deleted.title_inferred is False


# The refusal of an unofficial empty title and the page script.
#
# Sources: the architect's point 9(b) (the save applies the full form's
# rule "Empty titles cannot be unofficial.", the toggle is off when the
# title is empty), the full form that strips the title before that rule
# (apps/oi/forms/story.py, clean of StoryRevisionForm), and point 9 of
# the prompt (the toggle counts in the check of unsaved edits).

EMPTY_TITLE_ERROR = 'Empty titles cannot be unofficial.'
WORKBENCH_JS = Path(settings.STATICFILES_DIRS[0], 'js',
                    'sequence_workbench.js')
NODE = shutil.which('node')
# Loads the page script with no workbench on the page, so that only its
# top-level functions run; then runs the code put in for %s, which reads
# the JSON on stdin as ``data`` and prints its result as JSON.
RUN_WORKBENCH = (
    "const fs = require('fs');"
    "globalThis.document = {getElementById: () => null,"
    "  querySelector: () => null, querySelectorAll: () => [],"
    "  addEventListener: () => {}};"
    "globalThis.window = {addEventListener: () => {}};"
    "require('vm').runInThisContext("
    "  fs.readFileSync(process.argv[1], 'utf8'));"
    "const data = JSON.parse(fs.readFileSync(0, 'utf8'));"
    "%s")


def run_workbench_js(code, data):
    """Run ``code`` after sequence_workbench.js in Node; return its JSON.

    Used by the tests of the script's top-level functions; the script is
    loaded as the browser loads it, without a page.
    """
    assert NODE, 'Node.js is needed to run sequence_workbench.js'
    result = subprocess.run(
        [NODE, '-e', RUN_WORKBENCH % code, str(WORKBENCH_JS)],
        input=json.dumps(data), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize('empty_title', ['', '   '])
def test_save_refuses_an_unofficial_empty_title(workbench, empty_title):
    """An empty title, or one of spaces only, cannot be unofficial: the
    save is refused with the full form's message and no row is written,
    not even a valid edit of another row of the same save.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = False
    story.save()
    other, = add_rows(story, changeset, issue, 1)
    other.title = 'Other Title'
    other.title_inferred = False
    other.save()
    data = payload(changeset)
    rows = {row['id']: row for row in data['issues'][0]['rows']}
    rows[story.pk].update(title='Edited Title')
    rows[other.pk].update(title=empty_title, title_inferred=True)
    response = post(changeset, user, data)
    assert response.status_code == 400, response.content
    assert EMPTY_TITLE_ERROR in response.content.decode()
    story.refresh_from_db()
    other.refresh_from_db()
    assert (story.title, story.title_inferred) == ('Some Title', False)
    assert (other.title, other.title_inferred) == ('Other Title', False)


@pytest.mark.parametrize('title, disabled', [('', True), ('   ', True),
                                             ('Some Title', False)])
def test_toggle_is_off_without_a_title(workbench, title, disabled):
    """The "[ ]" toggle cannot be used while the title is empty."""
    changeset, issue, story, user = workbench
    story.title = title
    story.title_inferred = False
    story.deleted = False
    story.save()
    toggle = unofficial_toggle(title_cell(render_row(workbench, story)))
    assert toggle is not None, 'no "[ ]" toggle next to the title'
    assert ('disabled' in toggle) is disabled


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_script_tells_a_title_from_an_empty_one():
    """hasTitle of the page script: a title needs a character other than
    white space.
    """
    titles = ['', '   ', '\t', None, 'Gli arretrati', ' x ']
    result = run_workbench_js(
        "console.log(JSON.stringify(typeof hasTitle !== 'function' ? null"
        "  : data.map(title => hasTitle(title))"
        "    .concat([hasTitle(undefined)])));", titles)
    assert result is not None, \
        'hasTitle is not a top-level function of sequence_workbench.js'
    assert result == [False, False, False, False, True, True, False]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_script_counts_the_toggle_as_an_unsaved_edit(workbench):
    """savedFields of the page script, the values that tell an unsaved
    edit of a row: equal rows give the same values, rows that differ in
    the title or only in the toggle do not.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = False
    story.save()
    row = dict(snapshot_row(changeset, story), title_inferred=False)
    rows = [row, dict(row), dict(row, title_inferred=True),
            dict(row, title='Other Title')]
    result = run_workbench_js(
        "console.log(JSON.stringify(typeof savedFields !== 'function' ?"
        "  null : data.map(row => JSON.stringify(savedFields(row)))));",
        rows)
    assert result is not None, \
        'savedFields is not a top-level function of sequence_workbench.js'
    saved, copy, unofficial, retitled = result
    assert saved == copy
    assert saved != unofficial
    assert saved != retitled
