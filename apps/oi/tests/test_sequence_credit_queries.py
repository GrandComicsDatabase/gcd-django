"""
The compare page, the preview and the edit page of an issue change read
the credits of its sequences together, not once for each sequence, and
show the same credits as before.
"""

import re
from html.parser import HTMLParser

import pytest

from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Creator, CreatorNameDetail, CreditType,
                             NameType, StoryType)
from apps.gcd.models.creator import NAME_TYPES
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueRevision,
                            StoryCreditRevision, StoryRevision)
from apps.stddata.models import Date, Script

PAGES = ('compare', 'preview', 'edit page')
CREDIT_TABLES = ('oi_story_credit_revision', 'gcd_creator_name_detail',
                 'gcd_creator', 'gcd_credit_type')
CREDIT_LABELS = ('script', 'pencils', 'inks', 'colors', 'letters',
                 'editing')
ROW_MARKS = ('added', 'changed', 'deleted')
STATUS = re.compile(r'^\[[A-Z ]*\]$')
CHANGES = re.compile(r'There are\s+(<u>no</u>\s+)?changes\s+to this (\w+)')


class _Rows(HTMLParser):
    """
    The rows of the tables of a page: the comparison mark of the row, if
    any, then the text of each cell.
    """

    def __init__(self):
        super().__init__()
        self.rows = []
        self.open_rows = []

    def handle_starttag(self, tag, attrs):
        """Open a row with its mark, or a cell in the open row."""
        if tag == 'tr':
            classes = (dict(attrs).get('class') or '').split()
            self.open_rows.append([' '.join(mark for mark in ROW_MARKS
                                            if mark in classes)])
        elif tag in ('td', 'th') and self.open_rows:
            self.open_rows[-1].append('')

    def handle_endtag(self, tag):
        """Keep a row when it ends, its cells without extra spaces."""
        if tag == 'tr' and self.open_rows:
            row = self.open_rows.pop()
            self.rows.append(row[:1] + [' '.join(cell.split())
                                        for cell in row[1:]])

    def handle_data(self, data):
        """Add text to the last cell of the innermost open row."""
        if self.open_rows and len(self.open_rows[-1]) > 1:
            self.open_rows[-1][-1] += data


def _credit_cells(response):
    """
    The rows of the page that show the credits of a field, the cells with
    the status of the credit fields of a sequence, and whether each
    sequence and issue has changes.
    """
    content = response.content.decode()
    parser = _Rows()
    parser.feed(content)
    cells = []
    for row in parser.rows:
        if len(row) > 1 and row[1].lower().rstrip(':') in CREDIT_LABELS:
            cells.append(tuple(row))
        cells.extend(cell for cell in row[1:] if STATUS.match(cell))
    cells.extend('%schanges to the %s' % ('no ' if no else '', what)
                 for no, what in CHANGES.findall(content))
    return cells


@pytest.fixture
def editor(any_indexer):
    """An editor who can reserve, approve and look at every page."""
    # promotions of the indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        Group.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    return any_indexer


@pytest.fixture
def people():
    """An artist with an official name, and a house name of another one."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    for name, id in CREDIT_TYPES.items():
        CreditType.objects.get_or_create(
          id=id, defaults={'name': name, 'sort_code': id})
    names = []
    for name, sort_name, name_type in (
      ('Some Artist', 'Artist, Some', None),
      ('Some House Name', 'House Name, Some',
       NameType.objects.get(id=NAME_TYPES['house']))):
        creator = Creator.objects.create(
          gcd_official_name=name, sort_name=sort_name,
          birth_date=Date.objects.create(), death_date=Date.objects.create())
        names.append(CreatorNameDetail.objects.create(
          name=name, sort_name=sort_name, creator=creator, type=name_type,
          is_official_name=True, in_script=script))
    return names


def _credit(revision, name, credit_type, **values):
    """Add a credit of credit_type for name to the sequence revision."""
    StoryCreditRevision.objects.create(
      changeset=revision.changeset, story_revision=revision, creator=name,
      credit_type=CreditType.objects.get(id=CREDIT_TYPES[credit_type]),
      **values)


def _reserve(client, editor, issue):
    """The change of issue that the editor reserves on the site."""
    client.force_login(editor)
    response = client.post(reverse('reserve_revision',
                                   kwargs={'model_name': 'issue',
                                           'id': issue.id}))
    assert response.status_code == 302
    return Changeset.objects.get(issuerevisions__issue=issue,
                                 state=states.OPEN)


def _add(client, editor, issue, n, people):
    """
    Reserve issue and add n sequences with two credits each; the first
    one has a house name, a third credit and a credit as text.
    """
    artist, house_name = people
    changeset = _reserve(client, editor, issue)
    comic = StoryType.objects.get(name='comic story')
    for number in range(n):
        revision = StoryRevision.objects.create(
          changeset=changeset, issue=issue, type=comic,
          sequence_number=number, page_count=1, no_colors=True,
          no_editing=True, inks='Text Inker' if number == 0 else '')
        _credit(revision, artist, 'script', is_credited=True)
        _credit(revision, house_name if number == 0 else artist, 'pencils')
        if number == 0:
            _credit(revision, artist, 'letters')
    return changeset


def _edit(client, editor, changeset):
    """
    Approve the added sequences and reserve the issue again. Then the
    letters of the first sequence are deleted and its text credit
    changed; the script of the second is no longer credited and its
    pencils have no revision.
    """
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=editor, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')
    issue = changeset.issuerevisions.get().issue
    changeset = _reserve(client, editor, issue)
    first, second = changeset.storyrevisions.order_by('sequence_number')[:2]
    first.inks = 'Other Inker'
    first.save()
    first.story_credit_revisions.filter(
      credit_type_id=CREDIT_TYPES['letters']).update(deleted=True)
    second.story_credit_revisions.filter(
      credit_type_id=CREDIT_TYPES['script']).update(is_credited=False)
    second.story_credit_revisions.filter(
      credit_type_id=CREDIT_TYPES['pencils']).delete()
    return changeset


def _page(client, editor, changeset, page):
    """One of PAGES of changeset, as the editor sees it."""
    client.force_login(editor)
    if page == 'compare':
        response = client.get(reverse('compare',
                                      kwargs={'id': changeset.id}))
    elif page == 'preview':
        response = client.get(reverse(
          'preview_revision',
          kwargs={'model_name': 'issue',
                  'id': changeset.issuerevisions.get().id}))
    else:
        response = client.get(reverse('edit', kwargs={'id': changeset.id}))
    assert response.status_code == 200
    return response


def _credit_reads(client, editor, changeset):
    """For each page, the statements on each table of the credits."""
    reads = {}
    for page in PAGES:
        with CaptureQueriesContext(connection) as queries:
            _page(client, editor, changeset, page)
        tables = [re.search(r'\bFROM `(\w+)`', query['sql'])
                  for query in queries.captured_queries]
        reads[page] = {table: sum(1 for found in tables
                                  if found and found.group(1) == table)
                       for table in CREDIT_TABLES}
    return reads


def _another_issue(editor, issue):
    """A second issue of the series of issue, as approved on the site."""
    changeset = Changeset.objects.create(state=states.OPEN, indexer=editor,
                                         change_type=CTYPES['issue_add'])
    revision = IssueRevision.objects.create(
      changeset=changeset, series=issue.series, after=issue, number='43',
      indicia_publisher=issue.indicia_publisher, no_title=True,
      no_volume=True, no_isbn=True, no_barcode=True, no_rating=True,
      indicia_frequency='monthly', page_count=8)
    revision.brand_emblem.set(issue.brand_emblem.all())
    revision.indicia_printer.set(issue.indicia_printer.all())
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return revision.issue


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_credit_reads_do_not_grow_with_the_sequences(
      client, editor, people, any_added_issue, kind):
    """
    The pages of a change with 5 sequences read the credit tables as often
    as those of a change with 2.
    """
    reads = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        changeset = _add(client, editor, issue, n, people)
        if kind == 'edit':
            changeset = _edit(client, editor, changeset)
        reads.append(_credit_reads(client, editor, changeset))
    assert reads[0] == reads[1]


# The credits as the pages showed them before they were read together.
EXPECTED_CELLS = {
  'add': {
    'compare': [
      ('', 'Editing', 'Some One', 'Some One'),
      '[S P I C L E]',
      ('added', 'Script', 'Some Artist (credited)'),
      ('added', 'Pencils', 'Some House Name (house name)'),
      ('added', 'Inks', 'Text Inker'),
      ('', 'Colors', ''),
      ('added', 'Letters', 'Some Artist'),
      ('', 'Editing', ''),
      '[S P C E]',
      ('added', 'Script', 'Some Artist (credited)'),
      ('added', 'Pencils', 'Some Artist'),
      ('', 'Inks', ''),
      ('', 'Colors', ''),
      ('', 'Letters', ''),
      ('', 'Editing', ''),
      '[S P C E]',
      ('added', 'Script', 'Some Artist (credited)'),
      ('added', 'Pencils', 'Some Artist'),
      ('', 'Inks', ''),
      ('', 'Colors', ''),
      ('', 'Letters', ''),
      ('', 'Editing', ''),
      'no changes to the issue',
      'changes to the sequence',
      'changes to the sequence',
      'changes to the sequence',
    ],
    'preview': [
      ('', 'Script:', 'Some Artist (credited)'),
      ('', 'Pencils:', 'Some House Name (house name)'),
      ('', 'Inks:', 'Text Inker'),
      ('', 'Letters:', 'Some Artist'),
      ('', 'Script:', 'Some Artist (credited)'),
      ('', 'Pencils:', 'Some Artist'),
      ('', 'Script:', 'Some Artist (credited)'),
      ('', 'Pencils:', 'Some Artist'),
    ],
    'edit page': ['[S P I C L E]', '[S P C E]', '[S P C E]'],
  },
  'edit': {
    'compare': [
      ('', 'Editing', 'Some One', 'Some One'),
      '[S P I C L E]',
      ('', 'Script', 'Some Artist (credited)', 'Some Artist (credited)'),
      ('', 'Pencils', 'Some House Name (house name)',
       'Some House Name (house name)'),
      ('changed', 'Inks', 'Text Inker', 'Other Inker'),
      ('', 'Colors', '', ''),
      ('changed', 'Letters', 'Some Artist', ''),
      ('', 'Editing', '', ''),
      '[S C E]',
      ('changed', 'Script', 'Some Artist (credited)', 'Some Artist'),
      ('changed', 'Pencils', 'Some Artist', ''),
      ('', 'Inks', '', ''),
      ('', 'Colors', '', ''),
      ('', 'Letters', '', ''),
      ('', 'Editing', '', ''),
      '[S P C E]',
      ('', 'Script', 'Some Artist (credited)', 'Some Artist (credited)'),
      ('', 'Pencils', 'Some Artist', 'Some Artist'),
      ('', 'Inks', '', ''),
      ('', 'Colors', '', ''),
      ('', 'Letters', '', ''),
      ('', 'Editing', '', ''),
      'no changes to the issue',
      'changes to the sequence',
      'changes to the sequence',
      'no changes to the sequence',
    ],
    'preview': [
      ('', 'Script:', 'Some Artist (credited)'),
      ('', 'Pencils:', 'Some House Name (house name)'),
      ('', 'Inks:', 'Other Inker'),
      ('', 'Script:', 'Some Artist'),
      ('', 'Script:', 'Some Artist (credited)'),
      ('', 'Pencils:', 'Some Artist'),
    ],
    'edit page': ['[S P I C L E]', '[S C E]', '[S P C E]'],
  },
}


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_credit_cells_are_unchanged(client, editor, people, any_added_issue,
                                    kind):
    """The credits on the pages of a change of 3 sequences, as on beta."""
    changeset = _add(client, editor, any_added_issue, 3, people)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset)
    cells = {page: _credit_cells(_page(client, editor, changeset, page))
             for page in PAGES}
    assert cells == EXPECTED_CELLS[kind]
