"""
Compare Changes and the Preview of an issue change, and Compare & Copy of
one of its sequences, read what the credits show (the official name of a
creator, the relation of a ghost, house, joint or studio name, the scan
of a signature) for all the credits together: as many statements for 3
credits of each kind on a sequence as for one, for 10 sequences as for
2, and for 5 Editing credits of each kind on the issue as for one. The
credits show the same text as before, and the edit page of the change,
which shows no creator names, reads none of this.
"""

import re

import pytest

from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Creator, CreatorNameDetail, CreditType,
                             IssueCredit, NameType, StoryType)
from apps.gcd.models.creator import (NAME_TYPES, CreatorRelation,
                                     CreatorSignature, RelationType)
from apps.gcd.models.story import CREDIT_TYPES
from apps.gcd.tests.test_issue_page_credit_queries import _scan
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueCreditRevision,
                            IssueRevision, StoryCreditRevision,
                            StoryRevision)
from apps.oi.tests.test_sequence_credit_queries import (
  _Rows, _another_issue, _credit_cells, _page, _reserve, _reserve_again,
  _statements)
from apps.stddata.models import Date, Script


RELATION_KINDS = ('ghost', 'house', 'joint', 'studio')
ISSUE_KINDS = ('official', 'other_name', 'other_script') + RELATION_KINDS
KINDS = ISSUE_KINDS + ('signed',)
# what a credit reads to show its creator
NAME_TABLES = ('oi_story_credit_revision', 'oi_issue_credit_revision',
               'gcd_issue_credit', 'gcd_creator_name_detail', 'gcd_creator',
               'gcd_credit_type', 'gcd_creator_relation',
               'gcd_creator_signature', 'gcd_image', 'gcd_name_type')
# the text of a credit of each kind on Compare Changes, for the label of
# the credit
COMPARE_TEXT = {
  'official': 'Artist official {0} (credited)',
  'other_name': 'Artist other_name {0} (as Alias other_name {0}) Note: '
                'Non-official name selected without credited-flag.',
  'other_script': 'Artist other_script {0} (Alias other_script {0})',
  'ghost': 'Artist ghost {0} (ghosted for Owner ghost {0} as Alias ghost '
           '{0})',
  'house': 'Artist house {0} (under house name Owner house {0})',
  'joint': 'Artist joint {0} (under joint name Owner joint {0})',
  'studio': 'Artist studio {0} of Owner studio {0} (as Alias studio {0})',
  'signed': 'Artist signed {0} (signed as Signature {0})',
}
# the same on the Preview, which leaves out a plain other name
PREVIEW_TEXT = dict(COMPARE_TEXT, other_name='Artist other_name {0}')
# the text of a credit under a name whose relation is deleted
NO_RELATION_TEXT = {
  'ghost': 'Artist ghost {0} (ghosted for Alias ghost {0})',
  'house': 'Alias house {0} (house name)',
  'joint': 'Artist joint {0} (under joint name Alias joint {0})',
  'studio': 'Artist studio {0} (as Alias studio {0})',
}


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
def shared(db, settings, tmp_path):
    """
    What the creators and credits of the tests share; the scans of the
    signatures go to a temporary folder.
    """
    settings.MEDIA_ROOT = str(tmp_path)
    latin = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                'name': 'Latin'})[0]
    cyrillic = Script.objects.get_or_create(
      code='Cyrl', defaults={'number': 220, 'name': 'Cyrillic'})[0]
    for name, id in CREDIT_TYPES.items():
        CreditType.objects.get_or_create(
          id=id, defaults={'name': name, 'sort_code': id})
    return {'latin': latin, 'cyrillic': cyrillic,
            'name_type': NameType.objects.create(type='Test Name Type'),
            'relation_type': RelationType.objects.create(
              type='Test Relation', reverse_type='Test Relation')}


def _creator(shared, name):
    """Create a creator with name as its official name and return it."""
    creator = Creator.objects.create(
      gcd_official_name=name, sort_name=name,
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
      name=name, creator=creator, in_script=shared['latin'],
      is_official_name=True, type=shared['name_type'])
    return creator


def _name(shared, kind, label):
    """
    Create a creator Artist kind label and return the name of a credit of
    kind and the other values of that credit:
    - official: credited under the official name;
    - signed: under the official name, with a signature that has a scan;
    - other_name: uncredited, under another name in the script of the
      official one;
    - other_script: uncredited, under a name in another script;
    - ghost, house, joint or studio: uncredited, under a name of that
      type, with a relation to the creator Owner kind label it stands
      for.
    """
    creator = _creator(shared, 'Artist %s %s' % (kind, label))
    if kind == 'official':
        return creator.creator_names.get(), {'is_credited': True}
    if kind == 'signed':
        signature = CreatorSignature.objects.create(
          name='Signature %s' % label, creator=creator, notes='')
        _scan(signature)
        return creator.creator_names.get(), {'is_signed': True,
                                             'signature': signature}
    if kind in RELATION_KINDS:
        name = CreatorNameDetail.objects.create(
          name='Alias %s %s' % (kind, label), creator=creator,
          is_official_name=False, type_id=NAME_TYPES[kind],
          in_script=shared['latin'])
        relation = CreatorRelation.objects.create(
          from_creator=creator, notes='',
          to_creator=_creator(shared, 'Owner %s %s' % (kind, label)),
          relation_type=shared['relation_type'])
        relation.creator_name.add(name)
        return name, {}
    return CreatorNameDetail.objects.create(
      name='Alias %s %s' % (kind, label), creator=creator,
      is_official_name=False, type=shared['name_type'],
      in_script=shared['cyrillic' if kind == 'other_script'
                       else 'latin']), {}


def _add(client, editor, issue, shared, kinds, sequences, credits,
         editing=0):
    """
    Reserve issue and add sequences, each with as many pencils credits of
    each of kinds as credits says, and as many Editing credits of each of
    the kinds an issue can have to the issue itself as editing says.
    """
    changeset = _reserve(client, editor, issue)
    comic = StoryType.objects.get(name='comic story')
    pencils = CreditType.objects.get(id=CREDIT_TYPES['pencils'])
    for number in range(sequences):
        revision = StoryRevision.objects.create(
          changeset=changeset, issue=issue, type=comic,
          sequence_number=number, page_count=1, no_script=True,
          no_inks=True, no_colors=True, no_letters=True, no_editing=True)
        for kind in kinds:
            for n in range(credits):
                name, values = _name(shared, kind, '%d %d' % (number, n))
                StoryCreditRevision.objects.create(
                  changeset=changeset, story_revision=revision,
                  creator=name, credit_type=pencils, **values)
    issue_revision = changeset.issuerevisions.get()
    for kind in ISSUE_KINDS:
        for n in range(editing):
            name, values = _name(shared, kind, 'issue %d' % n)
            IssueCreditRevision.objects.create(
              changeset=changeset, issue_revision=issue_revision,
              creator=name,
              credit_type=CreditType.objects.get(id=CREDIT_TYPES['editing']),
              **values)
    return changeset


def _edit(client, editor, changeset):
    """
    Approve the added credits and reserve the issue again. Then in each
    sequence, and among the Editing credits of the issue, the first credit
    is deleted and the second is marked uncertain.
    """
    changeset = _reserve_again(client, editor, changeset)
    owners = [changeset.issuerevisions.get().issue_credit_revisions]
    owners += [sequence.story_credit_revisions
               for sequence in changeset.storyrevisions.all()]
    for credits in owners:
        ids = list(credits.order_by('id').values_list('id', flat=True)[:2])
        credits.filter(id__in=ids[:1]).update(deleted=True)
        credits.filter(id__in=ids[1:]).update(uncertain=True)
    return changeset


def _reads(client, editor, changeset, page):
    """The statements of page of changeset on each of NAME_TABLES."""
    with CaptureQueriesContext(connection) as queries:
        _page(client, editor, changeset, page)
    tables = [re.search(r'\bFROM `(\w+)`', query['sql'])
              for query in queries.captured_queries]
    return {table: sum(1 for found in tables
                       if found and found.group(1) == table)
            for table in NAME_TABLES}


def _issues(editor, issue):
    """Three issues of one series, as approved on the site."""
    return (issue, _another_issue(editor, issue),
            _another_issue(editor, issue))


def _bulk_change(editor, issue, shared, editing, changed):
    """
    A bulk change of issue, which has as many Editing credits of each
    kind as editing says; when changed, the change holds a revision of
    each credit, as after a credit was added or removed in bulk.
    """
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=editor, change_type=CTYPES['issue_bulk'])
    revision = IssueRevision.objects.create(
      changeset=changeset, issue=issue, series=issue.series,
      number=issue.number)
    credit_type = CreditType.objects.get(id=CREDIT_TYPES['editing'])
    for kind in ISSUE_KINDS:
        for n in range(editing):
            name, values = _name(shared, kind, 'issue %d' % n)
            credit = IssueCredit.objects.create(
              issue=issue, creator=name, credit_type=credit_type, **values)
            if changed:
                IssueCreditRevision.objects.create(
                  changeset=changeset, issue_revision=revision,
                  issue_credit=credit, creator=name,
                  credit_type=credit_type, **values)
    return changeset


def _shown(texts, kinds, label, count, edited=False, separator='; '):
    """
    The text of count credits of each of kinds as a page shows them
    together, after one another with separator between them (the Preview
    puts each credit of a sequence in its own block, with nothing
    between); texts gives the text of a kind for the label of a credit.
    edited leaves out the first credit, which _edit deletes, and marks
    the second, which it makes uncertain.
    """
    shown = [texts[kind].format('%s %d' % (label, n))
             for kind in kinds for n in range(count)]
    if edited:
        second = 'Artist %s %s 1' % (kinds[0], label)
        shown = [shown[1].replace(second, second + ' ?')] + shown[2:]
    return separator.join(shown)


def _text(response):
    """The text of a page without its tags and extra spaces."""
    return ' '.join(re.sub(r'<[^>]*>', '', response.content.decode())
                    .split())


def _rows(response, label):
    """The rows of a page that show the credits of the field label."""
    return [cell for cell in _credit_cells(response)
            if isinstance(cell, tuple) and cell[1] == label]


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['add', 'edit'])
@pytest.mark.parametrize('page', ['compare', 'preview'])
def test_reads_do_not_grow_with_sequence_credits(
      client, editor, shared, any_added_issue, change, page):
    """
    Compare Changes and the Preview read the credits and what they show
    as often for 3 credits of each kind on each sequence as for one, and
    for 10 sequences as for 2; for an edit, with the credits of the
    previous side, one of them deleted and one changed in each sequence.
    """
    reads = []
    for issue, (sequences, credits) in zip(_issues(editor, any_added_issue),
                                           ((2, 1), (2, 3), (10, 1))):
        changeset = _add(client, editor, issue, shared, KINDS, sequences,
                         credits)
        if change == 'edit':
            changeset = _edit(client, editor, changeset)
        if not reads:
            # the first request fills the caches of the process
            _page(client, editor, changeset, page)
        reads.append(_reads(client, editor, changeset, page))
    assert reads[1:] == reads[:1] * 2


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['add', 'edit', 'reserve again'])
@pytest.mark.parametrize('page', ['compare', 'preview'])
def test_reads_do_not_grow_with_issue_credits(
      client, editor, shared, any_added_issue, change, page):
    """
    Compare Changes and the Preview read the Editing credits of the issue
    and what they show as often for 5 credits of each kind as for one:
    when they are added, when one of them is deleted and one changed, and
    when the issue is reserved again with all of them as they were.
    """
    reads = []
    for issue, editing in zip(_issues(editor, any_added_issue), (1, 5)):
        changeset = _add(client, editor, issue, shared, [], 0, 0,
                         editing=editing)
        if change == 'edit':
            changeset = _edit(client, editor, changeset)
        elif change == 'reserve again':
            changeset = _reserve_again(client, editor, changeset)
        if not reads:
            # the first request fills the caches of the process
            _page(client, editor, changeset, page)
        reads.append(_reads(client, editor, changeset, page))
    assert reads[0] == reads[1]


@pytest.mark.django_db
@pytest.mark.parametrize('changed', [False, True])
def test_bulk_change_reads_do_not_grow_with_issue_credits(
      client, editor, shared, any_added_issue, changed):
    """
    Compare Changes of a bulk change reads the Editing credits and what
    they show as often for 5 credits of each kind as for one, and shows
    them all: those of the issue when the change holds no credit, those
    of the change when it does.
    """
    reads = []
    for issue, editing in zip(_issues(editor, any_added_issue), (1, 5)):
        changeset = _bulk_change(editor, issue, shared, editing, changed)
        if not reads:
            # the first request fills the caches of the process
            _page(client, editor, changeset, 'compare')
        reads.append(_reads(client, editor, changeset, 'compare'))
        response = _page(client, editor, changeset, 'compare')
        # the field shows the Editing text of the revision, then credits
        revision = changeset.issuerevisions.get()
        shown = '; '.join(filter(None, [revision.editing, _shown(
          COMPARE_TEXT, ISSUE_KINDS, 'issue', editing)]))
        assert [row[-1] for row in _rows(response, 'Editing')] == [shown]
    assert reads[0] == reads[1]


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['add', 'edit'])
def test_credits_show_the_same_text(client, editor, shared,
                                    any_added_issue, change):
    """
    Two credits of each kind on a sequence, and two Editing credits of
    each kind on the issue, show the text they showed before, in the
    order they were entered; after an edit the current side leaves out
    the deleted credit and marks the uncertain one, and the previous side
    of Compare Changes shows them all as they were.
    """
    issue = any_added_issue
    changeset = _add(client, editor, issue, shared, KINDS, 1, 2, editing=2)
    edited = change == 'edit'
    if edited:
        changeset = _edit(client, editor, changeset)

    def editing(texts, edited=False):
        """
        The Editing text of the issue, then its credits, as Compare
        Changes shows them.
        """
        return '; '.join(filter(None, [issue.editing, _shown(
          texts, ISSUE_KINDS, 'issue', 2, edited)]))

    def preview_editing(edited):
        """
        The Editing credits of the issue, then its Editing text, as the
        Preview shows them.
        """
        return '; '.join(filter(None, [_shown(
          PREVIEW_TEXT, ISSUE_KINDS, 'issue', 2, edited), issue.editing]))

    compare = _page(client, editor, changeset, 'compare')
    preview = _page(client, editor, changeset, 'preview')

    if edited:
        assert _rows(compare, 'Editing')[0] == (
          'changed', 'Editing', editing(COMPARE_TEXT),
          editing(COMPARE_TEXT, True))
        assert _rows(compare, 'Pencils') == [
          ('changed', 'Pencils', _shown(COMPARE_TEXT, KINDS, '0', 2),
           _shown(COMPARE_TEXT, KINDS, '0', 2, True))]
    else:
        assert _rows(compare, 'Editing')[0] == (
          'changed', 'Editing', issue.editing, editing(COMPARE_TEXT))
        assert _rows(compare, 'Pencils') == [
          ('added', 'Pencils', _shown(COMPARE_TEXT, KINDS, '0', 2))]
    assert _rows(preview, 'Pencils:') == [
      ('', 'Pencils:', _shown(PREVIEW_TEXT, KINDS, '0', 2, edited, ''))]
    assert 'Editing: %s ' % preview_editing(edited) in _text(preview)


@pytest.mark.django_db
@pytest.mark.parametrize('page', ['compare', 'preview'])
def test_deleted_relation_and_deleted_scan_do_not_show(
      client, editor, shared, any_added_issue, settings, page):
    """
    With the images shown, as on the production site: of two credits of
    each kind, the first shows the creator its name stands for and the
    scan of its signature; the second, whose relation and scan are
    deleted, shows neither.
    """
    settings.FAKE_IMAGES = False
    kinds = RELATION_KINDS + ('signed',)
    changeset = _add(client, editor, any_added_issue, shared, kinds, 1, 2)
    CreatorRelation.objects.filter(
      to_creator__gcd_official_name__endswith=' 0 1').update(deleted=True)
    kept, deleted = [signature.image_resources.get() for signature in
                     CreatorSignature.objects.order_by('id')]
    deleted.deleted = True
    deleted.save()

    response = _page(client, editor, changeset, page)

    texts = COMPARE_TEXT if page == 'compare' else PREVIEW_TEXT
    # the scan of the signature shows in the brackets, before their end
    texts = dict(texts, signed=texts['signed'][:-1] + ' )')
    shown = []
    for kind in kinds:
        shown.append(texts[kind].format('0 0'))
        shown.append(dict(texts, **NO_RELATION_TEXT)[kind].format('0 1'))
    shown[-1] = shown[-1].replace(' )', ')')
    label = 'Pencils' if page == 'compare' else 'Pencils:'
    separator = '; ' if page == 'compare' else ''
    assert [row[-1] for row in _rows(response, label)] == [
      separator.join(shown)]
    html = response.content.decode()
    assert html.count('<img src="%s"></span>' % kept.thumbnail_url) == 1
    assert deleted.thumbnail_url not in html


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['add', 'edit'])
def test_edit_page_reads_no_names(client, editor, shared, any_added_issue,
                                  change):
    """
    The edit page of the change lists the sequences without the names of
    their creators: it reads no creator, name, name type, relation,
    signature or scan, however many credits there are.
    """
    changeset = _add(client, editor, any_added_issue, shared, KINDS, 2, 2,
                     editing=2)
    if change == 'edit':
        changeset = _edit(client, editor, changeset)

    reads = _reads(client, editor, changeset, 'edit page')

    assert {table: reads[table] for table in NAME_TABLES[3:]} == {
      table: 0 for table in NAME_TABLES[3:]}


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['add', 'edit'])
def test_edit_page_reads_only_the_credits(client, editor, shared,
                                          any_added_issue, change):
    """
    The edit page of the change reads the credits of all its sequences
    with one statement, which joins no other table: no creator, name,
    signature or credit type. It does not read the credits as they were
    before the change, which it does not show.
    """
    changeset = _add(client, editor, any_added_issue, shared, KINDS, 2, 2)
    if change == 'edit':
        changeset = _edit(client, editor, changeset)

    with CaptureQueriesContext(connection) as queries:
        _page(client, editor, changeset, 'edit page')

    credits = _statements(queries, 'oi_story_credit_revision')
    assert len(credits) == 1
    assert ' JOIN ' not in credits[0]


@pytest.mark.django_db
@pytest.mark.parametrize('credit, letters', [
  ('linked', ['[S]', '[P]', '[I]', '[C]', '[L]', '[E]']),
  ('deleted', ['[]'] * 6),
  ('text', ['[S]', '[P]', '[I]', '[C]', '[L]', '[E]'])])
def test_edit_page_shows_a_letter_for_each_type(
      client, editor, shared, any_added_issue, credit, letters):
    """
    For six sequences with one credit each, of another type each, the edit
    page shows the letter of the type for a credit that is linked to a
    creator and for one entered as text, and none for a deleted credit.
    """
    changeset = _reserve(client, editor, any_added_issue)
    comic = StoryType.objects.get(name='comic story')
    for number, (field, credit_type) in enumerate(CREDIT_TYPES.items()):
        revision = StoryRevision.objects.create(
          changeset=changeset, issue=any_added_issue, type=comic,
          sequence_number=number, page_count=1,
          **({field: 'Some Artist'} if credit == 'text' else {}))
        if credit != 'text':
            StoryCreditRevision.objects.create(
              changeset=changeset, story_revision=revision,
              creator=_name(shared, 'official', field)[0],
              credit_type_id=credit_type, deleted=credit == 'deleted')

    response = _page(client, editor, changeset, 'edit page')

    assert _credit_cells(response) == letters


def _compare_and_copy_reads(client, editor, changeset):
    """
    The statements on each of NAME_TABLES of Compare & Copy of the first
    sequence of changeset with its second one.
    """
    first, second = changeset.storyrevisions.order_by('sequence_number')
    client.force_login(editor)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('compare_revisions_copy', kwargs={
          'story_revision_id': first.id, 'other_revision_id': second.id}))
    assert response.status_code == 200
    tables = [re.search(r'\bFROM `(\w+)`', query['sql'])
              for query in queries.captured_queries]
    return {table: sum(1 for found in tables
                       if found and found.group(1) == table)
            for table in NAME_TABLES}, response


def _copy_rows(response, label):
    """
    The two texts of each row of Compare & Copy that shows the field
    label: after the box to tick and the label, the other sequence, then
    the sequence of the change.
    """
    parser = _Rows()
    parser.feed(response.content.decode())
    return [tuple(row[3:]) for row in parser.rows
            if len(row) > 2 and row[2] == label]


@pytest.mark.django_db
def test_compare_and_copy_reads_do_not_grow_with_credits(
      client, editor, shared, any_added_issue):
    """
    Compare & Copy of one sequence with another reads the credits of both
    and what they show as often for 3 credits of each kind on each
    sequence as for one, and shows the credits of both.
    """
    reads = []
    for issue, credits in zip(_issues(editor, any_added_issue), (1, 3)):
        changeset = _add(client, editor, issue, shared, KINDS, 2, credits)
        if not reads:
            # the first request fills the caches of the process
            _compare_and_copy_reads(client, editor, changeset)
        found, response = _compare_and_copy_reads(client, editor,
                                                  changeset)
        reads.append(found)
        assert _copy_rows(response, 'Pencils') == [
          (_shown(COMPARE_TEXT, KINDS, '1', credits),
           _shown(COMPARE_TEXT, KINDS, '0', credits))]
    assert reads[0] == reads[1]


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['add', 'edit', 'reserve again'])
@pytest.mark.parametrize('page', ['compare', 'preview'])
def test_issue_credits_read_creators_with_the_credits(
      client, editor, shared, any_added_issue, change, page):
    """
    Compare Changes and the Preview of 5 Editing credits of each kind on
    the issue read the creators of their names (gcd_creator) in the same
    statement as the credits: no statement of its own reads that table,
    on either side of the change.
    """
    changeset = _add(client, editor, any_added_issue, shared, [], 0, 0,
                     editing=5)
    if change == 'edit':
        changeset = _edit(client, editor, changeset)
    elif change == 'reserve again':
        changeset = _reserve_again(client, editor, changeset)
    # the first request fills the caches of the process
    _page(client, editor, changeset, page)

    reads = _reads(client, editor, changeset, page)

    assert reads['gcd_creator'] == 0


@pytest.mark.django_db
@pytest.mark.parametrize('changed', [False, True])
def test_bulk_change_reads_creators_with_the_credits(
      client, editor, shared, any_added_issue, changed):
    """
    Compare Changes of a bulk change of an issue with 5 Editing credits of
    each kind reads the creators of their names (gcd_creator) in the same
    statement as the credits: no statement of its own reads that table,
    for the credits of the issue when the change holds no credit and for
    those of the change when it does.
    """
    changeset = _bulk_change(editor, any_added_issue, shared, 5, changed)
    # the first request fills the caches of the process
    _page(client, editor, changeset, 'compare')

    reads = _reads(client, editor, changeset, 'compare')

    assert reads['gcd_creator'] == 0
