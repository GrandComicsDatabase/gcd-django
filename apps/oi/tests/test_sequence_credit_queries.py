"""
The compare page, the preview and the edit page of an issue change read
the credits of its sequences together, not once for each sequence, and
show the same credits as before; the status cell of a sequence leaves out
its deleted credits. The total of the page counts is a sum in the
database, and the pages that list the sequences without their credits
read the credits together too.

Submitting a change compares the current and previous credits in batches,
without changing which sequences need validation or how they score.
"""

import re
from decimal import Decimal
from html.parser import HTMLParser

import pytest

from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Creator, CreatorNameDetail, CreditType,
                             NameType, Story, StoryType)
from apps.gcd.models.creator import NAME_TYPES
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueRevision,
                            ReprintRevision, StoryCreditRevision,
                            StoryRevision)
from apps.oi.templatetags.compare import field_value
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


def _reserve_again(client, editor, changeset):
    """Approve the added sequences and reserve their issue again."""
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=editor, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')
    return _reserve(client, editor, changeset.issuerevisions.get().issue)


def _edit(client, editor, changeset):
    """
    Approve the added sequences and reserve the issue again. Then the
    letters of the first sequence are deleted and its text credit
    changed; the script of the second is no longer credited and its
    pencils have no revision.
    """
    changeset = _reserve_again(client, editor, changeset)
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


# The credits as the pages showed them before they were read together,
# but for the status cell of the first sequence of the edit: its letters
# credit is deleted, so it no longer counts and the L is gone.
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
      '[S P I C E]',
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
    'edit page': ['[S P I C E]', '[S C E]', '[S P C E]'],
  },
}


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_credit_cells_are_unchanged(client, editor, people, any_added_issue,
                                    kind):
    """
    The credits on the pages of a change of 3 sequences, as on beta but
    for deleted credits in the status cell.
    """
    changeset = _add(client, editor, any_added_issue, 3, people)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset)
    cells = {page: _credit_cells(_page(client, editor, changeset, page))
             for page in PAGES}
    assert cells == EXPECTED_CELLS[kind]


def _statements(queries, table):
    """The statements of queries on table."""
    return [query['sql'] for query in queries.captured_queries
            if '`%s`' % table in query['sql']]


@pytest.mark.django_db
@pytest.mark.parametrize('edit, comment', [
    (True, ''), (True, 'Credit correction'), (False, '')])
def test_submit_credit_reads_do_not_grow(client, editor, people,
                                         any_added_issue, edit, comment):
    """Extra unchanged sequences cost no additional credit lookups."""
    reads = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        added = _add(client, editor, issue, n, people)
        changeset = _reserve_again(client, editor, added)
        if edit:
            first = changeset.storyrevisions.get(sequence_number=0)
            first.story_credit_revisions.filter(
              credit_type_id=CREDIT_TYPES['script']).update(is_credited=False)

        with CaptureQueriesContext(connection) as queries:
            response = client.post(
              reverse('submit', kwargs={'id': changeset.id}),
              {'comments': comment})
        changeset.refresh_from_db()
        if edit:
            assert response.status_code == 302
            assert changeset.state == states.PENDING
            assert changeset.imps == 1
        else:
            assert b'at least one change' in response.content
            assert changeset.state == states.OPEN
        reads.append([len(_statements(queries, table))
                      for table in CREDIT_TABLES])
    assert reads[0] == reads[1]


@pytest.mark.django_db
def test_submit_question_mark_reads_no_credit(client, editor, people,
                                              any_added_issue):
    """
    A "?" in the script field of 5 sequences, next to their unchanged
    script credits, scores nothing; a name there scores one IMP each.
    Submitting the "?" reads the credit tables as often as submitting
    the name: the check of the "?" uses the credits read together.
    """
    n = 5
    reads = []
    for issue, script in ((any_added_issue, '?'),
                          (_another_issue(editor, any_added_issue),
                           'Some Writer')):
        added = _add(client, editor, issue, n, people)
        # no inks and no letters, so that a submit accepts the sequences
        added.storyrevisions.filter(sequence_number__gt=0).update(
          no_inks=True, no_letters=True)
        changeset = _reserve_again(client, editor, added)
        for revision in changeset.storyrevisions.all():
            revision.script = script
            revision.save()

        with CaptureQueriesContext(connection) as queries:
            response = client.post(
              reverse('submit', kwargs={'id': changeset.id}),
              {'comments': 'Script corrected'})
        changeset.refresh_from_db()
        assert response.status_code == 302
        assert changeset.state == states.PENDING
        assert changeset.imps == (0 if script == '?' else n)
        reads.append([len(_statements(queries, table))
                      for table in CREDIT_TABLES])
    assert reads[0] == reads[1]


@pytest.mark.django_db
def test_submit_new_sequence_with_credits(client, editor, people,
                                          any_added_issue):
    """A sequence without a previous revision keeps its full credit score."""
    changeset = _add(client, editor, any_added_issue, 1, people)
    expected = sum(rev.calculate_imps() for rev in changeset.revisions)

    response = client.post(reverse('submit', kwargs={'id': changeset.id}),
                           {'comments': ''})
    changeset.refresh_from_db()
    assert response.status_code == 302
    assert changeset.state == states.PENDING
    assert changeset.imps == expected > 0


@pytest.mark.django_db
@pytest.mark.parametrize('deleted', [True, False])
def test_submit_detects_removed_credit(client, editor, people,
                                       any_added_issue, deleted):
    """A deleted or missing credit still makes its sequence need validation."""
    added = _add(client, editor, any_added_issue, 1, people)
    changeset = _reserve_again(client, editor, added)
    letters = changeset.storycreditrevisions.get(
      credit_type_id=CREDIT_TYPES['letters'])
    if deleted:
        letters.deleted = True
        letters.save()
    else:
        letters.delete()

    response = client.post(reverse('submit', kwargs={'id': changeset.id}),
                           {'comments': ''})
    changeset.refresh_from_db()
    assert changeset.state == states.OPEN
    assert b'Letters field or No Letters checkbox' in response.content


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_page_count_reads_no_sequence(client, editor, people,
                                      any_added_issue, kind):
    """
    The total of the page counts of the sequences on the compare page
    reads no credit and no sequence, only a count and a sum, with as many
    statements for 5 sequences as for 2.
    """
    statements = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        changeset = _add(client, editor, issue, n, people)
        if kind == 'edit':
            changeset = _edit(client, editor, changeset)
        revision = changeset.issuerevisions.get()
        with CaptureQueriesContext(connection) as queries:
            text = field_value(revision, 'page_count')
        assert text.endswith('total sum of story page counts is %d)' % n)
        assert _statements(queries, 'oi_story_credit_revision') == []
        assert all('COUNT(' in sql or 'SUM(' in sql
                   for sql in _statements(queries, 'oi_story_revision'))
        statements.append(len(queries.captured_queries))
    assert statements[0] == statements[1]


@pytest.mark.django_db
def test_page_count_total_of_an_issue(client, editor, people,
                                      any_added_issue):
    """
    The total of the page counts of an issue keeps quarter pages and
    leaves out a deleted sequence and one without a page count, as on
    beta.
    """
    changeset = _add(client, editor, any_added_issue, 3, people)
    sequences = list(changeset.storyrevisions.order_by('sequence_number'))
    for sequence, page_count in zip(sequences,
                                    (Decimal('0.25'), None, Decimal('1.5'))):
        StoryRevision.objects.filter(id=sequence.id).update(
          page_count=page_count)
    StoryRevision.objects.create(
      changeset=changeset, issue=any_added_issue, type=sequences[0].type,
      sequence_number=3, page_count=7, deleted=True)
    text = field_value(changeset.issuerevisions.get(), 'page_count')
    assert text.endswith('total sum of story page counts is 1.75)')


@pytest.mark.django_db
@pytest.mark.parametrize('case, total', [
  ('a cover of its own', '14.5'), ('no cover of its own', '13.5'),
  ('the base issue in the change', '12')])
def test_page_count_total_of_a_variant(request, editor, any_added_issue,
                                       case, total):
    """
    The total of the page counts of a new variant, as on beta: its cover
    sequence, if it has one, and the other sequences of the base issue,
    from the change when the base issue is in it; deleted sequences do
    not count.
    """
    issue = any_added_issue
    comic = StoryType.objects.get(name='comic story')
    cover = StoryType.objects.get(name='cover')
    for number, page_count, deleted in ((0, 1, False), (1, 10, False),
                                        (2, Decimal('2.5'), False),
                                        (3, 5, True)):
        Story.objects.create(issue=issue, type=cover if number == 0 else comic,
                             sequence_number=number, page_count=page_count,
                             deleted=deleted)
    if case == 'the base issue in the change':
        changeset = Changeset.objects.create(
          state=states.OPEN, indexer=editor, change_type=CTYPES['variant_add'])
        IssueRevision.objects.create(
          changeset=changeset, issue=issue, series=issue.series,
          number=issue.number, indicia_publisher=issue.indicia_publisher)
        for story in issue.active_stories():
            StoryRevision.objects.create(
              changeset=changeset, issue=issue, type=story.type,
              sequence_number=story.sequence_number,
              page_count=story.page_count, deleted=story.sequence_number == 2)
        variant = IssueRevision.objects.create(
          changeset=changeset, variant_of=issue, variant_name='Shiny',
          series=issue.series, indicia_publisher=issue.indicia_publisher)
    else:
        variant = request.getfixturevalue('any_added_variant_rev')
    StoryRevision.objects.create(
      changeset=variant.changeset, issue=None, type=cover, sequence_number=0,
      page_count=2, deleted=case == 'no cover of its own')
    text = field_value(variant, 'page_count')
    assert text.endswith('total sum of story page counts is %s)' % total)


def _list_url(changeset, issue, other_issue, page):
    """
    The page of changeset that lists its sequences without their credits:
    the reprint links of issue, or the choice of one of its sequences for
    the side of a reprint link from other_issue.
    """
    if page == 'reprint links':
        return reverse('list_issue_reprints',
                       kwargs={'id': changeset.issuerevisions.get().id})
    reprint = ReprintRevision.objects.create(
      changeset=changeset, origin_issue=other_issue,
      target_revision=changeset.storyrevisions.first(), target_issue=issue)
    return reverse('edit_reprint', kwargs={'id': reprint.id,
                                           'which_side': 'target_internal'})


@pytest.mark.django_db
@pytest.mark.parametrize('page', ['reprint links', 'internal reprint'])
def test_sequence_list_credit_reads_do_not_grow(client, editor, people,
                                                any_added_issue, page):
    """
    The pages that list the sequences of a change without their credits
    read the credit tables as often for 5 sequences as for 2.
    """
    issues = (any_added_issue, _another_issue(editor, any_added_issue))
    reads = []
    for issue, other_issue, n in ((issues[0], issues[1], 2),
                                  (issues[1], issues[0], 5)):
        changeset = _add(client, editor, issue, n, people)
        url = _list_url(changeset, issue, other_issue, page)
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url)
        assert response.status_code == 200
        reads.append([len(_statements(queries, table))
                      for table in CREDIT_TABLES])
    assert reads[0] == reads[1]
