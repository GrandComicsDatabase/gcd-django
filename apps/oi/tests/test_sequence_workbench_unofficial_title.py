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
from django.core.serializers.json import DjangoJSONEncoder
from django.template.loader import render_to_string

from apps.gcd.models import StoryType
from apps.oi.forms.story import get_story_revision_form
from apps.oi.models import CTYPES
from apps.oi.sequence_workbench import sequence_snapshot, workbench_context
from apps.oi.tests import test_sequence_workbench as sequence_tests
from apps.oi.tests.test_sequence_workbench import add_rows, payload, post
from apps.oi.tests.test_trailing_semicolons import _post_data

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


# Guards of the unofficial title rule in the full and the inline editor.


@pytest.mark.parametrize('inferred, valid', [(True, False), (False, True)])
def test_full_form_refuses_an_unofficial_empty_title(workbench, inferred,
                                                     valid):
    """The full sequence form keeps refusing an empty unofficial title
    after its rule moved into validate_unofficial_title, shared with the
    inline save; the same form without the mark is accepted.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = False
    story.save()
    form_class = get_story_revision_form(revision=story, user=user)
    data = _post_data(form_class(instance=story))
    data['story_credit_revisions-TOTAL_FORMS'] = '0'
    data['title'] = ''
    data.pop('title_inferred', None)
    if inferred:
        data['title_inferred'] = 'on'
    form = form_class(data, instance=story)
    assert form.is_valid() is valid, form.errors
    assert (EMPTY_TITLE_ERROR in form.non_field_errors()) is not valid


def test_save_without_the_mark_is_refused(workbench):
    """A row sent without 'title_inferred' is refused like a row without
    any other field the page sends, and nothing of it is saved: the page
    sends the mark of every row, so a row without it is not a row of the
    page.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = True
    story.save()
    data = payload(changeset)
    row = data['issues'][0]['rows'][0]
    del row['title_inferred']
    row['title'] = 'Edited Title'
    response = post(changeset, user, data)
    assert response.status_code == 400, response.content
    story.refresh_from_db()
    assert (story.title, story.title_inferred) == ('Some Title', True)


def test_toggle_of_a_deleted_sequence_is_disabled(workbench):
    """A sequence marked to delete cannot change its mark: its "[ ]"
    toggle is disabled like its other fields, even with a title.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = False
    story.deleted = True
    story.save()
    toggle = unofficial_toggle(title_cell(render_row(workbench, story)))
    assert toggle is not None, 'no "[ ]" toggle next to the title'
    assert 'disabled' in toggle


# Guards of the unofficial title mark of the inline save and toggle.

OUTPUT_CSS = Path(settings.STATICFILES_DIRS[0], 'css', 'output.css')
# The classes of the toggle when on and when off.
TOGGLE_ON = ['bg-blue-100', 'hover:bg-blue-100', 'font-semibold',
             'text-blue-800']
TOGGLE_OFF = ['hover:bg-stone-200']


@pytest.mark.parametrize('empty_title', ['', '   '])
def test_save_refuses_the_mark_on_a_stored_empty_title(workbench,
                                                       empty_title):
    """Turning the mark on for a title that stays empty is refused, as
    the full form refuses it ("Empty titles cannot be unofficial."):
    the rule is checked when the mark changes, not only when the title
    changes. Nothing is stored.
    """
    changeset, issue, story, user = workbench
    story.title = empty_title
    story.title_inferred = False
    story.save()
    data = payload(changeset)
    row = data['issues'][0]['rows'][0]
    row.update(title=empty_title, title_inferred=True)
    response = post(changeset, user, data)
    assert response.status_code == 400, response.content
    assert EMPTY_TITLE_ERROR in response.content.decode()
    story.refresh_from_db()
    assert (story.title, story.title_inferred) == (empty_title, False)


def test_unedited_legacy_row_does_not_block_a_save(workbench):
    """A stored row with an empty title and the mark on, left as it is,
    does not block the save of an edit of another row: the rule is
    checked only on rows whose title or mark changes.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = False
    story.save()
    legacy, = add_rows(story, changeset, issue, 1)
    legacy.title = ''
    legacy.title_inferred = True
    legacy.save()
    data = payload(changeset)
    rows = {row['id']: row for row in data['issues'][0]['rows']}
    rows[story.pk].update(title='Edited Title')
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    legacy.refresh_from_db()
    assert (story.title, story.title_inferred) == ('Edited Title', False)
    assert (legacy.title, legacy.title_inferred) == ('', True)


@pytest.mark.parametrize('inferred', [True, False])
def test_toggle_classes_when_on_and_off(workbench, inferred):
    """The toggle has these classes: when on light blue,
    bold and blue text, with a hover of the same blue so that a tap on a
    touch screen does not show the darker hover of btn-blue-editing; when
    off only the light gray hover. Every class is in output.css.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = inferred
    story.save()
    toggle = unofficial_toggle(title_cell(render_row(workbench, story)))
    assert toggle is not None, 'no "[ ]" toggle next to the title'
    classes = set(toggle.get('class', '').split())
    present, absent = ((TOGGLE_ON, TOGGLE_OFF) if inferred
                       else (TOGGLE_OFF, TOGGLE_ON))
    assert set(present) <= classes, sorted(classes)
    assert not set(absent) & classes, sorted(classes)
    css = OUTPUT_CSS.read_text(encoding='utf-8')
    for name in TOGGLE_ON + TOGGLE_OFF:
        assert '.' + name.replace(':', '\\:') in css, name


# Guards of a title emptied while its stored mark stays on.


@pytest.mark.parametrize('empty_title', ['', '   '])
def test_full_form_refuses_emptying_a_title_that_stays_unofficial(
        workbench, empty_title):
    """The full sequence form refuses to empty the title of a sequence
    whose stored mark is on while the mark stays on ("Empty titles
    cannot be unofficial.", StoryRevisionForm in apps/oi/forms/story.py);
    nothing is stored.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = True
    story.save()
    form_class = get_story_revision_form(revision=story, user=user)
    data = _post_data(form_class(instance=story))
    data['story_credit_revisions-TOTAL_FORMS'] = '0'
    data['title'] = empty_title
    data['title_inferred'] = 'on'
    form = form_class(data, instance=story)
    assert not form.is_valid()
    assert EMPTY_TITLE_ERROR in form.non_field_errors()
    story.refresh_from_db()
    assert (story.title, story.title_inferred) == ('Some Title', True)


@pytest.mark.parametrize('empty_title', ['', '   '])
def test_save_refuses_emptying_a_title_that_stays_unofficial(workbench,
                                                             empty_title):
    """The inline save applies the same rule as the full form: emptying
    the title of a sequence whose stored mark is on, with the mark left
    on, is refused with the full form's message; the rule is checked when
    the title changes, not only when the mark changes. Nothing is stored.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = True
    story.save()
    data = payload(changeset)
    row = data['issues'][0]['rows'][0]
    row.update(title=empty_title, title_inferred=True)
    response = post(changeset, user, data)
    assert response.status_code == 400, response.content
    assert EMPTY_TITLE_ERROR in response.content.decode()
    story.refresh_from_db()
    assert (story.title, story.title_inferred) == ('Some Title', True)


# Guard of the look of an unavailable toggle.


@pytest.mark.parametrize('title, deleted, dimmed', [
    ('', False, True), ('   ', False, True), ('Some Title', True, True),
    ('Some Title', False, False)])
def test_toggle_is_dimmed_only_when_disabled(workbench, title, deleted,
                                             dimmed):
    """Unavailable, the toggle looks unavailable: dimmed with opacity-50
    as the Save button of the page when disabled; available, it is not
    dimmed.

    Sources: the design (mockup-changeset.html, ".btn:disabled
    { opacity:.5 }"); the page's own mechanism for a disabled button,
    the Save button of templates/oi/edit/changeset.html with opacity-50
    and showStatus() in static/js/sequence_workbench.js, which toggles
    opacity-50 with disabled.
    """
    changeset, issue, story, user = workbench
    story.title = title
    story.title_inferred = False
    story.deleted = deleted
    story.save()
    toggle = unofficial_toggle(title_cell(render_row(workbench, story)))
    assert toggle is not None, 'no "[ ]" toggle next to the title'
    classes = set(toggle.get('class', '').split())
    assert ('disabled' in toggle) is dimmed
    assert ('opacity-50' in classes) is dimmed, sorted(classes)
    assert '.opacity-50' in OUTPUT_CSS.read_text(encoding='utf-8')


@pytest.mark.parametrize('title, inferred', [
    ('Some Title', True), ('Some Title', False), ('', False)])
def test_toggle_comes_before_the_title_field(workbench, title, inferred):
    """The "[ ]" toggle comes before the Title field in its cell, on,
    off and without a title.

    Sources: the design (mockup-changeset.html, cell c-title: first the
    button with data-inferred, then the input with data-f="title"); the
    request, point 9 ("Accanto al campo Title", next to the Title
    field); the maintainer's rule of a control next to the field it acts
    on (#870).
    """
    changeset, issue, story, user = workbench
    story.title = title
    story.title_inferred = inferred
    story.save()
    elements = title_cell(render_row(workbench, story))
    toggle = unofficial_toggle(elements)
    assert toggle is not None, 'no "[ ]" toggle next to the title'
    field = title_field(elements)
    toggle_at = next(index for index, element in enumerate(elements)
                     if element is toggle)
    field_at = next(index for index, element in enumerate(elements)
                    if element is field)
    assert toggle_at < field_at, 'the "[ ]" toggle is after the title'


# The page script on a page: the mark it sends with Save.
#
# Sources: the decision of 2026-12-13 on the unofficial mark of a stored
# sequence with an empty title (section 0 and photo F6: such a sequence,
# left as it is while another row is edited and the issue is saved,
# keeps its mark; until then the page took it off as soon as it opened),
# and the rule of the full editor that an emptied title cannot stay
# unofficial ("Empty titles cannot be unofficial.").

# A page for sequence_workbench.js in Node: the workbench element, one
# section per issue with one row per sequence and its Title field, a Save
# button, localStorage, and a fetch that keeps what Save sends. The JSON
# on stdin holds the state the template puts in sequence-workbench-data,
# the titles to type, by row id, and, when given, a draft already kept in
# this browser and the rows whose "[ ]" toggle to click. The script notes
# the aria-pressed of each toggle as the page opens, types each title in
# its field, as an input event does, clicks the toggles and Save, and
# prints the toggles it noted and the bodies sent.
PAGE_WITH_WORKBENCH = r"""
const fs = require('fs');
const given = JSON.parse(fs.readFileSync(0, 'utf8'));
function element(extra = {}) {
  const classes = new Set(), found = {}, listeners = {};
  const node = {
    dataset: {}, attributes: {}, textContent: '', value: '',
    disabled: false, listeners, found,
    classList: {
      toggle(name, on = !classes.has(name)) {
        if (on) classes.add(name); else classes.delete(name);
        return on;
      },
      add: name => classes.add(name),
      remove: name => classes.delete(name),
      contains: name => classes.has(name)},
    setAttribute(name, value) { node.attributes[name] = String(value); },
    getAttribute: name => node.attributes[name] ?? null,
    hasAttribute: name => name in node.attributes,
    querySelector: selector => (found[selector] ??= element()),
    querySelectorAll: () => [],
    addEventListener(type, listener) {
      (listeners[type] ??= []).push(listener);
    },
    replaceChildren() {}, checkValidity: () => true,
    closest: () => null, focus() {}};
  return Object.assign(node, extra);
}
const root = element({dataset: {saveUrl: '/save/'}});
const fields = {}, toggles = {};
for (const issue of given.state.issues) {
  const section = element({dataset: {issue: String(issue.id)}});
  const rows = [];
  const body = element({insertBefore(row, before) {
    if (rows.includes(row)) rows.splice(rows.indexOf(row), 1);
    const at = before ? rows.indexOf(before) : -1;
    rows.splice(at < 0 ? rows.length : at, 0, row);
  }});
  Object.defineProperty(body, 'firstElementChild', {
    get: () => rows[0] ?? null});
  section.found.tbody = body;
  root.found[`[data-issue="${issue.id}"]`] = section;
  for (const row of issue.rows) {
    const line = element({dataset: {row: String(row.id)}});
    Object.defineProperty(line, 'nextElementSibling', {
      get: () => rows[rows.indexOf(line) + 1] ?? null});
    rows.push(line);
    const title = element({dataset: {field: 'title'}});
    const parents = {'[data-field]': title, '[data-row]': line,
      '[data-issue]': section};
    title.closest = selector => parents[selector] ?? null;
    line.closest = selector => parents[selector] ?? null;
    line.found['[data-field="title"]'] = title;
    const toggle = element();
    toggle.closest = selector => ({...parents,
      '[data-title-inferred]': toggle})[selector] ?? null;
    line.found['[data-title-inferred]'] = toggle;
    toggles[row.id] = toggle;
    root.found[`[data-row="${row.id}"]`] = line;
    fields[row.id] = title;
  }
}
const saveButton = element();
const data = element({textContent: JSON.stringify(given.state)});
const token = element({value: 'token'});
globalThis.document = element({
  activeElement: null,
  getElementById: id => ({'sequence-workbench': root,
    'sequence-workbench-data': data})[id] ?? null,
  querySelector: selector => ({'[data-save-sequences]': saveButton,
    '[name="csrfmiddlewaretoken"]': token})[selector] ?? null,
  createElement: () => element()});
globalThis.window = element();
const stored = new Map();
globalThis.localStorage = {
  getItem: key => stored.get(key) ?? null,
  setItem: (key, value) => stored.set(key, String(value)),
  removeItem: key => stored.delete(key),
  key: index => Array.from(stored.keys())[index] ?? null,
  get length() { return stored.size; }};
if (given.draft) stored.set('sequence-draft:/save/',
  JSON.stringify(given.draft));
const sent = [];
globalThis.fetch = async (url, options) => {
  sent.push(JSON.parse(options.body));
  return {ok: true, json: async () => ({version: given.state.version})};
};
require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
const pressed = {};
for (const [id, toggle] of Object.entries(toggles)) {
  pressed[id] = toggle.getAttribute('aria-pressed');
}
for (const [id, value] of Object.entries(given.titles)) {
  fields[id].value = value;
  for (const listener of root.listeners.input || []) {
    listener({target: fields[id]});
  }
}
for (const id of given.toggles || []) {
  for (const listener of root.listeners.click || []) {
    listener({target: toggles[id]});
  }
}
(async () => {
  for (const listener of saveButton.listeners.click || []) {
    await listener({target: saveButton});
  }
  console.log(JSON.stringify({pressed, sent}));
})();
"""


def page_state(changeset):
    """The state the template puts in sequence-workbench-data, as the page
    reads it from JSON; used for the page script and for its drafts."""
    return json.loads(json.dumps(
        workbench_context(changeset)['sequence_workbench'],
        cls=DjangoJSONEncoder))


def run_the_page(changeset, titles, draft=None, toggles=()):
    """Open the issue's sequences in the page script, with ``draft``
    already kept in this browser; type ``titles`` ({row id: title}) in
    their Title fields, click the "[ ]" toggles of the ``toggles`` row ids
    and click Save. Return what the script prints: 'pressed', the
    aria-pressed of each toggle as the page opened, and 'sent', the list
    of bodies Save sends (empty when Save has nothing to send).

    Used by open_the_page and by the tests that check that Save sends
    nothing; the page gets the state the template puts in
    sequence-workbench-data.
    """
    assert NODE, 'Node.js is needed to run sequence_workbench.js'
    given = json.dumps({'state': page_state(changeset), 'titles': titles,
                        'draft': draft, 'toggles': list(toggles)},
                       cls=DjangoJSONEncoder)
    result = subprocess.run(
        [NODE, '-e', PAGE_WITH_WORKBENCH, str(WORKBENCH_JS)],
        input=given, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def open_the_page(changeset, titles, draft=None, toggles=()):
    """Run the page as run_the_page does and check that Save sends one
    body. Return the aria-pressed of each toggle as the page opened
    ({row id: 'true' or 'false'}) and the one body Save sends.

    Used by the tests of the unofficial mark that the page itself shows
    and sends.
    """
    shown = run_the_page(changeset, titles, draft=draft, toggles=toggles)
    assert len(shown['sent']) == 1, shown['sent']
    pressed = {int(key): value for key, value in shown['pressed'].items()}
    return pressed, shown['sent'][0]


def save_from_the_page(changeset, titles):
    """Open the issue's sequences in the page script, type ``titles``
    ({row id: title}) in their Title fields and click Save; return the
    one body Save sends to the server.

    Used by the tests of the unofficial mark that the page itself sends.
    """
    return open_the_page(changeset, titles)[1]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_page_keeps_the_mark_of_an_untouched_empty_title(workbench):
    """A stored sequence with an empty title and the unofficial mark,
    left as it is while the title of another row is edited and the
    issue is saved, keeps its mark in what the page sends, and so in
    the database.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = False
    story.save()
    legacy, = add_rows(story, changeset, issue, 1)
    legacy.title = ''
    legacy.title_inferred = True
    legacy.save()
    sent = save_from_the_page(changeset, {story.pk: 'Edited Title'})
    rows = {row['id']: row for row in sent['issues'][0]['rows']}
    assert rows[story.pk]['title'] == 'Edited Title'
    assert rows[legacy.pk]['title'] == ''
    assert rows[legacy.pk]['title_inferred'] is True
    response = post(changeset, user, sent)
    assert response.status_code == 200, response.content
    legacy.refresh_from_db()
    assert (legacy.title, legacy.title_inferred) == ('', True)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('empty_title', ['', '   '])
def test_page_takes_the_mark_off_an_emptied_title(workbench, empty_title):
    """A sequence whose title the editor empties loses its unofficial
    mark in what the page sends, and the save stores it without the
    mark.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = True
    story.save()
    sent = save_from_the_page(changeset, {story.pk: empty_title})
    row, = [row for row in sent['issues'][0]['rows']
            if row['id'] == story.pk]
    assert row['title'] == empty_title
    assert row['title_inferred'] is False
    response = post(changeset, user, sent)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.title_inferred is False


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_page_shows_the_stored_mark_of_a_draft_without_it(workbench):
    """A draft kept in the browser by the page before the "[ ]" toggle
    existed has no mark. When the page restores it, the toggle shows the
    stored mark, and one click takes the mark off: the click and Save
    store the title of the draft without the mark.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = True
    story.save()
    draft = page_state(changeset)
    row, = [row for row in draft['issues'][0]['rows']
            if row['id'] == story.pk]
    del row['title_inferred']
    row['title'] = 'Edited Title'
    pressed, sent = open_the_page(changeset, {}, draft=draft,
                                  toggles=[story.pk])
    assert pressed[story.pk] == 'true'
    row, = [row for row in sent['issues'][0]['rows']
            if row['id'] == story.pk]
    assert (row['title'], row['title_inferred']) == ('Edited Title', False)
    response = post(changeset, user, sent)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert (story.title, story.title_inferred) == ('Edited Title', False)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_page_keeps_the_mark_that_a_draft_has(workbench):
    """A draft with the mark taken off keeps it off when the page
    restores it: the stored mark replaces only a mark that the draft does
    not have. Save then stores the draft without the mark.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = True
    story.save()
    draft = page_state(changeset)
    row, = [row for row in draft['issues'][0]['rows']
            if row['id'] == story.pk]
    row.update(title='Edited Title', title_inferred=False)
    pressed, sent = open_the_page(changeset, {}, draft=draft)
    assert pressed[story.pk] == 'false'
    row, = [row for row in sent['issues'][0]['rows']
            if row['id'] == story.pk]
    assert (row['title'], row['title_inferred']) == ('Edited Title', False)
    response = post(changeset, user, sent)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert (story.title, story.title_inferred) == ('Edited Title', False)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_page_drops_a_draft_that_differs_only_by_the_mark(workbench):
    """A draft kept by the page before the "[ ]" toggle existed has no
    mark. When it equals the stored sequences in all else, the page
    gives it the stored mark before it compares the draft with them, so
    it finds no unsaved edit: it does not restore the draft and Save
    sends nothing.
    """
    changeset, issue, story, user = workbench
    story.title = 'Some Title'
    story.title_inferred = True
    story.save()
    draft = page_state(changeset)
    row, = [row for row in draft['issues'][0]['rows']
            if row['id'] == story.pk]
    del row['title_inferred']
    shown = run_the_page(changeset, {}, draft=draft)
    assert shown['pressed'][str(story.pk)] == 'true'
    assert shown['sent'] == [], shown['sent']
