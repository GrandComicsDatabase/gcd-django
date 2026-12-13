# -*- coding: utf-8 -*-
"""The totals of the sequence list count the sequences with incomplete
credits.

Sources: the testers' request, point 7 ("Nella riga dei totali aggiungi un
avviso tipo '\u26a0 2 with incomplete credits'"); the design of the page,
where the warning sits in the totals row between the total and the page
check, with the text "\u26a0 N with incomplete credits" and nothing when
there are none; the maintainer's rule that deleted revisions are filtered
out (#1147 r4751096882).
"""

import json
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from django.conf import settings
from django.template.loader import render_to_string

from apps.oi.models import CTYPES
from apps.oi.sequence_workbench import workbench_context

SEQUENCE_WORKBENCH_JS = Path(settings.STATICFILES_DIRS[0], 'js',
                             'sequence_workbench.js')
NODE = shutil.which('node')
# loads the script without a page and prints what incompleteCreditsText
# gives for the rows read from stdin; null when the script has no such
# function
RUN_COUNT = (
    "const fs = require('fs');"
    "globalThis.document = {getElementById: () => null};"
    "require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));"
    "const rows = JSON.parse(fs.readFileSync(0, 'utf8'));"
    "console.log(JSON.stringify(typeof incompleteCreditsText === 'function'"
    "  ? incompleteCreditsText(rows) : null));")

WARNING = '\u26a0 %d with incomplete credits'


def _count_text(rows):
    """Return the totals text incompleteCreditsText gives for rows.

    rows: a list of (deleted, incomplete) pairs, passed to the script as
    objects {deleted, incomplete}; None when the script has no such
    function.
    """
    data = [{'deleted': deleted, 'incomplete': incomplete}
            for deleted, incomplete in rows]
    result = subprocess.run([NODE, '-e', RUN_COUNT,
                             str(SEQUENCE_WORKBENCH_JS)],
                            input=json.dumps(data), capture_output=True,
                            text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('rows, expected', [
    # two sequences with incomplete credits and one complete
    ([(False, True), (False, True), (False, False)], WARNING % 2),
    # no sequence with incomplete credits: no warning
    ([(False, False), (False, False)], ''),
    ([], ''),
    # a sequence marked to delete does not count
    ([(True, True), (False, True), (False, True)], WARNING % 2),
    ([(True, True), (False, False)], ''),
], ids=['two-of-three', 'none', 'no-rows', 'deleted-left-out',
        'only-deleted'])
def test_count_of_incomplete_credits_leaves_out_deleted_rows(rows,
                                                             expected):
    """The warning counts the incomplete rows that are not deleted.

    Request point 7 and the design: "\u26a0 2 with incomplete credits", and
    nothing when no row is incomplete; rule D3: deleted rows are filtered
    out.
    """
    assert _count_text(rows) == expected


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_one_incomplete_row_keeps_the_same_text():
    """One row gives the text of the design with 1, not another form."""
    assert _count_text([(False, True), (False, False)]) == WARNING % 1


class _TotalsParser(HTMLParser):
    """Record, for the totals markers, their parent and their order.

    marks: the attribute name of each marker found (data-total,
    data-incomplete-credits, data-page-check), in the order of the page,
    with the serial number of the element that holds it.
    """

    MARKERS = ('data-total', 'data-incomplete-credits', 'data-page-check')
    VOID = {'input', 'br', 'img', 'col', 'meta', 'link', 'hr', 'source'}

    def __init__(self):
        """Start with no open element and no marker found."""
        super().__init__()
        self.stack = []
        self.serial = 0
        self.marks = []

    def handle_starttag(self, tag, attrs):
        """Note a marker with its parent; keep the open elements."""
        names = {name for name, value in attrs}
        for marker in self.MARKERS:
            if marker in names:
                parent = self.stack[-1] if self.stack else None
                self.marks.append((marker, parent))
        if tag not in self.VOID:
            self.serial += 1
            self.stack.append((tag, self.serial))

    def handle_endtag(self, tag):
        """Close the innermost open element of this tag."""
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break


@pytest.mark.django_db
def test_incomplete_credits_sit_in_the_totals_row(any_edit_story_rev,
                                                  any_indexer):
    """The warning is in the totals row, after the total, before the check.

    The design puts it between "N sequences \u00b7 P pages" and the page
    check of the totals row.
    """
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    context = dict(changeset=changeset, user=any_indexer, CTYPES=CTYPES,
                   **workbench_context(changeset))
    parser = _TotalsParser()
    parser.feed(render_to_string('oi/edit/issue_changeset.html', context))

    markers = [marker for marker, parent in parser.marks]
    assert markers == ['data-total', 'data-incomplete-credits',
                       'data-page-check']
    parents = {parent for marker, parent in parser.marks}
    assert len(parents) == 1
