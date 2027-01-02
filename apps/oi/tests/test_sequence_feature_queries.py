"""
The compare page, the preview and the edit page of an issue change read
the feature names, feature logos, story arcs and universes of its
sequences together, not once for each sequence, and show the same text
as before. The total of the page counts, which walks all the sequences
of the change, reads none of them, nor do the lists of the sequences
that other code walks whole, and the pages that list the sequences with
their feature names read no other field. A sequence shown alone reads
its feature names as before, and comparing an issue revision reads the
ids of its many-to-many fields, not their rows.

Submission reads the same sequence links together for comparison and
form initialization, but still validates each changed sequence.
"""

import re
from html.parser import HTMLParser

import pytest

from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Feature, FeatureLogo, FeatureNameDetail,
                             FeatureType, Multiverse, StoryArc, StoryType,
                             Universe, STORY_TYPES)
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueRevision, PreviewIssue,
                            PreviewStory, ReprintRevision, StoryRevision)
from apps.oi.templatetags.compare import field_value
from apps.oi.views import validate_changeset_revisions

PAGES = ('compare', 'preview', 'edit page')
STORY_LINKS = ('feature_name', 'feature_logo', 'story_arc', 'universe')
# the rows of the fields, the feature and its type, the multiverse of a
# universe, and the tables that tie the fields to the sequences
FIELD_TABLES = ('gcd_feature_detail_name', 'gcd_feature_logo',
                'gcd_story_arc', 'gcd_universe', 'gcd_feature',
                'gcd_feature_type', 'gcd_multiverse',
                'oi_story_revision_feature_name',
                'oi_story_revision_feature_logo',
                'oi_story_revision_story_arc', 'oi_story_revision_universe')
# the tables of the logos, story arcs and universes, which the pages that
# list the sequences with their feature names do not show
UNSHOWN_TABLES = ('gcd_feature_logo', 'gcd_story_arc', 'gcd_universe',
                  'gcd_multiverse', 'oi_story_revision_feature_logo',
                  'oi_story_revision_story_arc',
                  'oi_story_revision_universe')
# those pages, for an added and for an edited issue; the removal of a new
# variant lists the new sequences of the variant
LISTS = (('edit page', 'add'), ('edit page', 'edit'),
         ('reprint links', 'add'), ('reprint links', 'edit'),
         ('internal reprint', 'add'), ('internal reprint', 'edit'),
         ('variant removal', 'add'))
# a statement on the brand emblems or the indicia printers of an issue
# revision, and one that reads ids only
ISSUE_LINKS = re.compile(
  r'JOIN `oi_issue_revision_(brand_emblem|indicia_printer)`')
IDS_ONLY = re.compile(r'SELECT `\w+`\.`id`( AS `id`)? FROM ')
FIELD_LABELS = ('Feature', 'Feature Name', 'Feature Logo', 'Story Arc',
                'Genre', 'Universe')
ROW_MARKS = ('added', 'changed', 'deleted')
SEQUENCE = re.compile(r'^\d+\. ')
CHANGES = re.compile(r'There are\s+(<u>no</u>\s+)?changes\s+to this (\w+)')
PREVIEW_LINE = re.compile(r'Feature|Genre|Story Arc|Universe')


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


def _field_cells(response, page):
    """
    The rows of the page that show the fields or the heading of a
    sequence, whether each sequence and issue has changes, and on the
    preview the lines with a feature, a genre, a story arc or a universe.
    """
    content = response.content.decode()
    parser = _Rows()
    parser.feed(content)
    cells = [tuple(row) for row in parser.rows if len(row) > 1 and
             (row[1] in FIELD_LABELS or SEQUENCE.match(row[1]))]
    cells.extend('%schanges to the %s' % ('no ' if no else '', what)
                 for no, what in CHANGES.findall(content))
    if page == 'preview':
        text = re.sub(r'<[^>]+>', ' ', content)
        cells.extend(' '.join(line.split()) for line in text.splitlines()
                     if PREVIEW_LINE.search(line))
    return cells


@pytest.fixture(autouse=True)
def comic_story_type():
    """A prior transaction test may have flushed the reference data."""
    StoryType.objects.get_or_create(
      id=STORY_TYPES['comic story'],
      defaults={'name': 'comic story', 'sort_code': 19})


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
def things(any_language):
    """
    Two features, each with its name, and a deleted name of the first; a
    logo of the first feature, a story arc, and a universe of a multiverse
    first published after the issue.
    """
    features = []
    for type_id, type_name, name, disambiguation, genre in (
      (1, 'Character', 'Some Feature', '', 'humor'),
      (2, 'Anthology', 'Other Feature', 'strip', 'western; humor')):
        feature_type = FeatureType.objects.get_or_create(
          id=type_id, defaults={'name': type_name})[0]
        feature = Feature.objects.create(
          name=name, sort_name=name, disambiguation=disambiguation,
          genre=genre, language=any_language, feature_type=feature_type,
          year_first_published=1940, notes='')
        features.append((feature, FeatureNameDetail.objects.create(
          feature=feature, name=name, sort_name=name,
          is_official_name=True)))
    old_name = FeatureNameDetail.objects.create(
      feature=features[0][0], name='Old Feature Name',
      sort_name='Old Feature Name', deleted=True)
    logo = FeatureLogo.objects.create(name='Some Logo', sort_name='Some Logo',
                                      notes='')
    logo.feature.add(features[0][0])
    logo.feature_name.add(features[0][1])
    arc = StoryArc.objects.create(name='Some Arc', sort_name='Some Arc',
                                  language=any_language, description='',
                                  notes='')
    universe = Universe.objects.create(name='Some Universe', designation='',
                                       year_first_published=1950,
                                       description='', notes='')
    universe.verse = Multiverse.objects.create(name='Some Multiverse',
                                               mainstream=universe)
    universe.save()
    return features, old_name, logo, arc, universe


def _reserve(client, editor, issue):
    """The change of issue that the editor reserves on the site."""
    client.force_login(editor)
    response = client.post(reverse('reserve_revision',
                                   kwargs={'model_name': 'issue',
                                           'id': issue.id}))
    assert response.status_code == 302
    return Changeset.objects.get(issuerevisions__issue=issue,
                                 state=states.OPEN)


def _add(client, editor, issue, n, things):
    """Reserve issue and add n sequences to it, as _sequences fills them."""
    changeset = _reserve(client, editor, issue)
    _sequences(changeset, issue, n, things)
    return changeset


def _variant(client, editor, issue, things):
    """
    Reserve issue and add a new variant of it with 3 new sequences, as
    _sequences fills them; the revision of the variant.
    """
    changeset = _reserve(client, editor, issue)
    variant = IssueRevision.objects.create(
      changeset=changeset, series=issue.series, variant_of=issue,
      variant_name='Shiny', number=issue.number,
      indicia_publisher=issue.indicia_publisher, no_title=True,
      no_volume=True, no_isbn=True, no_rating=True, no_brand=True,
      no_indicia_frequency=True, page_count=3)
    changeset.change_type = CTYPES['variant_add']
    changeset.save()
    # the new sequences of a new variant belong to no issue yet
    _sequences(changeset, None, 3, things)
    return variant


def _sequences(changeset, issue, n, things):
    """
    Add n sequences of issue to changeset with the first feature, its
    logo, the story arc and the universe; the first sequence has both
    features and the deleted name of the first one.
    """
    features, old_name, logo, arc, universe = things
    comic = StoryType.objects.get(name='comic story')
    for number in range(n):
        revision = StoryRevision.objects.create(
          changeset=changeset, issue=issue, type=comic,
          sequence_number=number, page_count=1, no_colors=True,
          no_editing=True, genre='humor')
        shown = features if number == 0 else features[:1]
        revision.feature_object.set([feature for feature, name in shown])
        revision.feature_name.set([name for feature, name in shown] +
                                  ([old_name] if number == 0 else []))
        revision.feature_logo.set([logo])
        revision.story_arc.set([arc])
        revision.universe.set([universe])


def _edit(client, editor, changeset):
    """
    Approve the added sequences and reserve the issue again. Then the
    first sequence loses the second feature, its name and the logo; the
    second one loses the story arc and the universe.
    """
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=editor, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')
    issue = changeset.issuerevisions.get().issue
    changeset = _reserve(client, editor, issue)
    first, second = changeset.storyrevisions.order_by('sequence_number')[:2]
    first.feature_object.remove(*first.feature_object.filter(
      disambiguation='strip'))
    first.feature_name.remove(*first.feature_name.filter(
      feature__disambiguation='strip'))
    first.feature_logo.clear()
    second.story_arc.clear()
    second.universe.clear()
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


def _tables(queries):
    """The table that each of the statements of queries reads from."""
    found = [re.search(r'\bFROM `(\w+)`', query['sql'])
             for query in queries.captured_queries]
    return [table.group(1) for table in found if table]


def _field_reads(client, editor, changeset):
    """For each page, the statements on each table of the fields."""
    reads = {}
    for page in PAGES:
        with CaptureQueriesContext(connection) as queries:
            _page(client, editor, changeset, page)
        tables = _tables(queries)
        reads[page] = {table: tables.count(table) for table in FIELD_TABLES}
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
def test_field_reads_do_not_grow_with_the_sequences(
      client, editor, things, any_added_issue, kind):
    """
    The pages of a change with 5 sequences read the tables of the fields
    as often as those of a change with 2.
    """
    reads = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        changeset = _add(client, editor, issue, n, things)
        if kind == 'edit':
            changeset = _edit(client, editor, changeset)
        reads.append(_field_reads(client, editor, changeset))
    assert reads[0] == reads[1]


@pytest.mark.django_db
@pytest.mark.parametrize('edit', [False, True])
def test_submit_reads_sequence_links_together(
      client, rf, editor, things, any_added_issue, edit):
    """Read each link table once per set of current or prior revisions."""
    changeset = _add(client, editor, any_added_issue, 3, things)
    if edit:
        changeset = _edit(client, editor, changeset)
    else:
        # The second feature is not allowed on a comic story.
        first = changeset.storyrevisions.get(sequence_number=0)
        features, *_ = things
        _, other_name = features[1]
        first.feature_name.remove(other_name)
    changeset.storyrevisions.update(no_script=True, no_pencils=True,
                                    no_inks=True, no_letters=True)
    request = rf.post('/submit/', {'comments': ''})
    request.user = editor

    with CaptureQueriesContext(connection) as queries:
        invalid = validate_changeset_revisions(changeset, request)

    assert invalid == []
    # The bound fields still check the selected objects independently.
    for field in STORY_LINKS:
        table = connection.ops.quote_name('oi_story_revision_' + field)
        reads = sum(table in query['sql'] for query in queries)
        assert reads == (2 if edit else 1), field


@pytest.mark.django_db
def test_submit_parent_reads_do_not_grow_with_edited_sequences(
      client, rf, editor, things, any_added_issue):
    """More changed sequences do not repeat issue, series or language reads."""
    request = rf.post('/submit/', {'comments': ''})
    request.user = editor
    reads = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        added = _add(client, editor, issue, n, things)
        changeset = _edit(client, editor, added)
        changeset.storyrevisions.update(no_script=True, no_pencils=True,
                                        no_inks=True, no_letters=True)
        with CaptureQueriesContext(connection) as queries:
            invalid = validate_changeset_revisions(changeset, request)
        assert invalid == []
        tables = _tables(queries)
        reads.append([tables.count(table) for table in
                      ('gcd_issue', 'gcd_series', 'stddata_language')])
    assert reads[0] == reads[1]


@pytest.mark.django_db
def test_submit_checks_sequences_of_a_new_variant(
      client, rf, editor, things, any_added_issue, story_add_values):
    """Only the new variant's sequences have the cover-only restriction."""
    changeset = _variant(client, editor, any_added_issue, things).changeset
    variant_ids = set(changeset.storyrevisions.values_list('pk', flat=True))
    base = changeset.storyrevisions.create(**story_add_values)
    request = rf.post('/submit/', {'comments': ''})
    request.user = editor

    invalid = validate_changeset_revisions(changeset, request)

    message = 'Sequence type not allowed for this issue or series.'
    rejected = {rev.pk for rev, errors in invalid
                if isinstance(rev, StoryRevision) and message in errors}
    assert rejected == variant_ids
    assert all(rev != base for rev, errors in invalid)


@pytest.mark.django_db
@pytest.mark.parametrize('field', STORY_LINKS)
def test_submit_revalidates_link_only_changes(
      rf, any_indexer, any_edit_story_rev, things, field):
    """Only a changed sequence needs its legacy mixed feature data fixed."""
    revision = any_edit_story_rev
    features, _, logo, arc, universe = things
    for story in (revision, revision.previous()):
        # the text names the linked feature, which is that of the logo too
        story.feature = 'Some Feature'
        story.save()
        story.feature_name.add(features[0][1])
        story.feature_logo.add(logo)
        story.story_arc.add(arc)
        story.universe.add(universe)
    request = rf.post('/submit/', {'comments': ''})
    request.user = any_indexer
    assert validate_changeset_revisions(revision.changeset, request) == []

    getattr(revision, field).clear()
    invalid = validate_changeset_revisions(revision.changeset, request)

    assert len(invalid) == 1
    assert invalid[0][0] == revision
    assert '"Some Feature" is already linked, remove it from the text ' \
           'feature field.' in invalid[0][1]


# The fields as the pages showed them before they were read together.
UNIVERSE = ('Some Multiverse : Some UniverseNote: Universe "Some Multiverse'
            ' : Some Universe" used before its year first published 1950.')
FIRST = '0. no title (Old Feature Name; Other Feature; Some Feature) ' \
        'comic story, 1p'
FIRST_EDITED = '0. no title (Old Feature Name; Some Feature) comic story, 1p'
OTHER = '%d. no title (Some Feature) comic story, 1p'
BOTH = 'Old Feature Name; Other Feature [strip] [A]; Some Feature'
EXPECTED_CELLS = {
  'add': {
    'compare': [
      ('', FIRST, '[C E]', 'edit sequence'),
      ('', 'Feature', ''),
      ('added', 'Feature Name', BOTH),
      ('added', 'Feature Logo', 'Some Logo'),
      ('added', 'Story Arc', 'Some Arc'),
      ('added', 'Genre', 'humor (from feature: western)'),
      ('added', 'Universe', UNIVERSE),
      ('', OTHER % 1, '[C E]', 'edit sequence'),
      ('', 'Feature', ''),
      ('added', 'Feature Name', 'Some Feature'),
      ('added', 'Feature Logo', 'Some Logo'),
      ('added', 'Story Arc', 'Some Arc'),
      ('added', 'Genre', 'humor'),
      ('added', 'Universe', UNIVERSE),
      ('', OTHER % 2, '[C E]', 'edit sequence'),
      ('', 'Feature', ''),
      ('added', 'Feature Name', 'Some Feature'),
      ('added', 'Feature Logo', 'Some Logo'),
      ('added', 'Story Arc', 'Some Arc'),
      ('added', 'Genre', 'humor'),
      ('added', 'Universe', UNIVERSE),
      'no changes to the issue',
      'changes to the sequence',
      'changes to the sequence',
      'changes to the sequence',
    ],
    'preview': [
      'Feature',
      'Feature Name',
      'Other Feature ; Some Feature',
      'Genre: humor; western',
      'Story Arc: Some Arc',
      'Feature Logo: Some Logo',
      'Universe: Some Multiverse : Some Universe',
      'Some Feature',
      'Genre: humor',
      'Story Arc: Some Arc',
      'Feature Logo: Some Logo',
      'Universe: Some Multiverse : Some Universe',
      'Some Feature',
      'Genre: humor',
      'Story Arc: Some Arc',
      'Feature Logo: Some Logo',
      'Universe: Some Multiverse : Some Universe',
      'Other Feature ; Some Feature',
      'Some Feature',
      'Some Feature',
    ],
    'edit page': [('', FIRST, '[C E]', ''), ('', OTHER % 1, '[C E]', ''),
                  ('', OTHER % 2, '[C E]', '')],
  },
  'edit': {
    'compare': [
      ('', FIRST_EDITED, '[C E]', 'edit sequence'),
      ('', 'Feature', '', ''),
      ('changed', 'Feature Name', BOTH, 'Old Feature Name; Some Feature'),
      ('changed', 'Feature Logo', 'Some Logo', ''),
      ('', 'Story Arc', 'Some Arc', 'Some Arc'),
      ('changed', 'Genre', 'humor (from feature: western)', 'humor'),
      ('', 'Universe', UNIVERSE, UNIVERSE),
      ('', OTHER % 1, '[C E]', 'edit sequence'),
      ('', 'Feature', '', ''),
      ('', 'Feature Name', 'Some Feature', 'Some Feature'),
      ('', 'Feature Logo', 'Some Logo', 'Some Logo'),
      ('changed', 'Story Arc', 'Some Arc', ''),
      ('', 'Genre', 'humor', 'humor'),
      ('changed', 'Universe', UNIVERSE, ''),
      ('', OTHER % 2, '[C E]', 'edit sequence'),
      ('', 'Feature', '', ''),
      ('', 'Feature Name', 'Some Feature', 'Some Feature'),
      ('', 'Feature Logo', 'Some Logo', 'Some Logo'),
      ('', 'Story Arc', 'Some Arc', 'Some Arc'),
      ('', 'Genre', 'humor', 'humor'),
      ('', 'Universe', UNIVERSE, UNIVERSE),
      'no changes to the issue',
      'changes to the sequence',
      'changes to the sequence',
      'no changes to the sequence',
    ],
    'preview': [
      'Feature',
      'Feature Name',
      'Some Feature',
      'Genre: humor',
      'Story Arc: Some Arc',
      'Universe: Some Multiverse : Some Universe',
      'Some Feature',
      'Genre: humor',
      'Feature Logo: Some Logo',
      'Some Feature',
      'Genre: humor',
      'Story Arc: Some Arc',
      'Feature Logo: Some Logo',
      'Universe: Some Multiverse : Some Universe',
      'Some Feature',
      'Some Feature',
      'Some Feature',
    ],
    'edit page': [('', FIRST_EDITED, '[C E]', ''),
                  ('', OTHER % 1, '[C E]', ''),
                  ('', OTHER % 2, '[C E]', '')],
  },
}


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_field_cells_are_unchanged(client, editor, things, any_added_issue,
                                   kind):
    """The fields on the pages of a change of 3 sequences, as on beta."""
    changeset = _add(client, editor, any_added_issue, 3, things)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset)
    cells = {page: _field_cells(_page(client, editor, changeset, page), page)
             for page in PAGES}
    assert cells == EXPECTED_CELLS[kind]


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_page_count_reads_no_field(client, editor, things, any_added_issue,
                                   kind):
    """
    The total of the page counts on the compare page, which covers all
    the sequences of the change, reads none of their fields.
    """
    changeset = _add(client, editor, any_added_issue, 3, things)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset)
    with CaptureQueriesContext(connection) as queries:
        text = field_value(changeset.issuerevisions.get(), 'page_count')
    assert text.endswith('total sum of story page counts is 3)')
    assert set(_tables(queries)).isdisjoint(FIELD_TABLES)


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_walked_sequence_lists_read_no_field(client, editor, things,
                                             any_added_issue, kind):
    """
    The lists of the sequences of a change that other code walks whole,
    to count, place, renumber, link or export them, read none of their
    fields.
    """
    changeset = _add(client, editor, any_added_issue, 3, things)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset)
    revision = changeset.issuerevisions.get()
    preview = PreviewIssue.init(revision)
    with CaptureQueriesContext(connection) as queries:
        list(revision.ordered_story_revisions())
        list(revision.active_stories())
        preview.active_stories()
    assert set(_tables(queries)).isdisjoint(FIELD_TABLES)


def _list_url(client, editor, issue, page, kind, things):
    """
    The url of one of the pages of LISTS for a change of 3 sequences of
    issue, added or edited as kind says.
    """
    if page == 'variant removal':
        variant = _variant(client, editor, issue, things)
        return reverse('remove_variant_revision', kwargs={'id': variant.id})
    changeset = _add(client, editor, issue, 3, things)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset)
    if page == 'edit page':
        return reverse('edit', kwargs={'id': changeset.id})
    if page == 'reprint links':
        return reverse('list_issue_reprints',
                       kwargs={'id': changeset.issuerevisions.get().id})
    reprint = ReprintRevision.objects.create(
      changeset=changeset, origin_issue=_another_issue(editor, issue),
      target_revision=changeset.storyrevisions.first(), target_issue=issue)
    return reverse('edit_reprint', kwargs={'id': reprint.id,
                                           'which_side': 'target_internal'})


@pytest.mark.django_db
@pytest.mark.parametrize('page, kind', LISTS)
def test_sequence_lists_read_no_field_they_do_not_show(
      client, editor, things, any_added_issue, page, kind):
    """
    The pages that list the sequences of a change with their feature
    names read none of the tables of the logos, story arcs and universes.
    """
    url = _list_url(client, editor, any_added_issue, page, kind, things)
    client.force_login(editor)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    assert set(_tables(queries)).isdisjoint(UNSHOWN_TABLES)


@pytest.mark.django_db
def test_sequence_alone_reads_its_feature_names_once(client, editor, things,
                                                     any_added_issue):
    """
    A sequence revision shown without the list, as on the pages of a
    reprint link, reads its feature names in one statement, as before,
    with a deleted name and without.
    """
    changeset = _add(client, editor, any_added_issue, 2, things)
    for revision in changeset.storyrevisions.order_by('sequence_number'):
        story = PreviewStory.init(revision)
        with CaptureQueriesContext(connection) as queries:
            text = story.show_feature()
        assert 'Some Feature' in text and 'Old' not in text
        assert len(queries.captured_queries) == 1


@pytest.mark.django_db
def test_issue_comparison_reads_ids_only(client, editor, things,
                                         any_added_issue):
    """
    Comparing an issue revision with its previous one reads the ids of
    its brand emblems and indicia printers, not their rows, as before.
    """
    changeset = _edit(client, editor,
                      _add(client, editor, any_added_issue, 2, things))
    revision = changeset.issuerevisions.get()
    with CaptureQueriesContext(connection) as queries:
        revision.compare_changes()
    linked = [query['sql'] for query in queries.captured_queries
              if ISSUE_LINKS.search(query['sql'])]
    assert linked
    assert [sql for sql in linked if not IDS_ONLY.match(sql)] == []
