# -*- coding: utf-8 -*-
"""The import zones of the issue change page read on one line.

Under the sequences of an issue the zone that imports sequences from a
file is one line: "Import sequences: drop file here or click to browse
(CSV / TSV / JSON / YAML)". An issue with no sequences also shows
"Import issue: ..." on one line, in a zone of its own. The link to the
file format guide (the wiki page Indexing_Offline) sits beside the
import zones when there is room; "Move to Series ID" stays on a line of
its own. Addresses, field names and the file types accepted stay as
they are.
"""

from html.parser import HTMLParser

import pytest

from django.template.loader import render_to_string
from django.urls import reverse

from apps.gcd.models import StoryType
from apps.oi.models import CTYPES
from apps.oi.sequence_workbench import workbench_context

# the phrases of the request (prompt-changeset.md point 13) and of the
# architect's decision 13(b), each read as one line of text
SEQUENCES_LINE = ('Import sequences: drop file here or click to browse '
                  '(CSV / TSV / JSON / YAML)')
ISSUE_LINE = ('Import issue: drop file here or click to browse '
              '(CSV / TSV / JSON / YAML)')
GUIDE = 'https://docs.comics.org/wiki/Indexing_Offline'
ACCEPT = '.csv,.tsv,.json,.yaml,.yml'
VOID = {'input', 'br', 'img', 'meta', 'link', 'hr', 'source', 'wbr'}


class _Element:
    """One element of the rendered page, with its parent and children."""

    def __init__(self, tag, attrs, parent):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    def classes(self):
        """The class names of the element, as a set."""
        return set((self.attrs.get('class') or '').split())

    def text(self):
        """The text of the element, its spaces made single."""
        parts = []
        for child in self.children:
            parts.append(child if isinstance(child, str) else child.text())
        return ' '.join(' '.join(parts).split())

    def find_all(self, match):
        """Every element under this one for which match is true."""
        found = []
        for child in self.children:
            if isinstance(child, _Element):
                if match(child):
                    found.append(child)
                found.extend(child.find_all(match))
        return found

    def ancestors(self):
        """The elements that hold this one, nearest first."""
        node, chain = self.parent, []
        while node is not None:
            chain.append(node)
            node = node.parent
        return chain


class _Tree(HTMLParser):
    """The rendered page as a tree of _Element, for the tests below."""

    def __init__(self, page):
        super().__init__()
        self.root = _Element('root', [], None)
        self.current = self.root
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        element = _Element(tag, attrs, self.current)
        self.current.children.append(element)
        if tag not in VOID:
            self.current = element

    def handle_startendtag(self, tag, attrs):
        self.current.children.append(_Element(tag, attrs, self.current))

    def handle_endtag(self, tag):
        node = self.current
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self.current = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


@pytest.fixture
def reference_types(db):
    """The sequence types the page and its rules look up by id."""
    for pk, name in [(19, 'comic story'), (6, 'cover'),
                     (7, 'cover reprint (on interior page)'),
                     (8, 'credits')]:
        StoryType.objects.get_or_create(
            pk=pk, defaults={'name': name, 'sort_code': pk})


@pytest.fixture
def workbench(reference_types, any_edit_story_rev, any_indexer):
    """An issue change with one sequence, as on the issue change page."""
    story = any_edit_story_rev
    changeset = story.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    issue = changeset.issuerevisions.get(issue=story.issue)
    return changeset, issue, story, any_indexer


def _tree(changeset, user):
    """The sequence part of the issue change page, rendered and parsed."""
    return _Tree(render_to_string('oi/edit/issue_changeset.html', {
        'changeset': changeset, 'user': user, 'CTYPES': CTYPES,
        **workbench_context(changeset)})).root


def _form(root, action):
    """The one form of the page that posts or sends to action."""
    forms = root.find_all(
        lambda e: e.tag == 'form' and e.attrs.get('action') == action)
    assert len(forms) == 1, action
    return forms[0]


def _import_urls(changeset, issue):
    """The addresses of the two imports and of Move to Series."""
    ids = {'issue_id': issue.issue.id, 'changeset_id': changeset.id}
    return (reverse('import_stories', kwargs=ids),
            reverse('import_issue', kwargs=ids),
            reverse('move_issue', kwargs={'issue_revision_id': issue.id,
                                          'series_id': 0}))


def _zone(form):
    """The label of an import form: the zone tapped or dropped on."""
    labels = form.find_all(lambda e: e.tag == 'label')
    assert len(labels) == 1
    return labels[0]


def _shared(first, second):
    """The nearest element that holds both first and second."""
    return next(e for e in first.ancestors() if e in second.ancestors())


def _guide(root):
    """The one link of the page to the file format guide."""
    guides = root.find_all(
        lambda e: e.tag == 'a' and e.attrs.get('href') == GUIDE)
    assert len(guides) == 1
    return guides[0]


def test_sequence_import_is_one_line_apart_from_move_to_series(workbench):
    """The sequence import zone is one line; Move to Series has its own.

    Source: the maintainer on #1261 (comment 7854530037): "the move
    series in the same line is mixing functionality, should stay on a
    separate line", "File format guide could be next to both lines ?",
    "one line of text for each looks fine". So the guide link shares a
    row (one that wraps on a narrow screen) with the import zone, and
    Move to Series shares no row with either.
    """
    changeset, issue, story, user = workbench
    root = _tree(changeset, user)
    stories_url, issue_url, move_url = _import_urls(changeset, issue)
    zone = _zone(_form(root, stories_url))
    assert zone.text().startswith(SEQUENCES_LINE)
    guide = _guide(root)
    row = _shared(zone, guide)
    assert {'flex', 'flex-wrap'} <= row.classes()
    move = _form(root, move_url)
    assert row not in move.ancestors()
    # the block that holds the import row and Move to Series stacks them
    assert 'flex' not in _shared(row, move).classes()


def test_guide_is_beside_both_import_lines(workbench):
    """With no sequences, one guide link sits beside both import zones.

    Source: the maintainer on #1261 (comment 7854530037): "File format
    guide could be next to both lines ?". The two zones are stacked in
    one item of the wrapping row and the link is the next item, so the
    link stands beside both lines, not repeated under each.
    """
    changeset, issue, story, user = workbench
    story.delete()
    root = _tree(changeset, user)
    stories_url, issue_url, move_url = _import_urls(changeset, issue)
    issue_zone = _zone(_form(root, issue_url))
    sequences_zone = _zone(_form(root, stories_url))
    guide = _guide(root)
    row = _shared(issue_zone, guide)
    assert row is _shared(sequences_zone, guide)
    assert {'flex', 'flex-wrap'} <= row.classes()
    # both zones are in the same item of the row, the link is another
    item = _shared(issue_zone, sequences_zone)
    assert item.parent is row
    assert guide.parent is row


def test_issue_import_is_one_line_without_sequences(workbench):
    """With no sequences, the issue import zone also reads as one line.

    Source: decisione-architetto.md 13(b) ("Il riquadro 'Import issue'
    (solo quando non ci sono sequenze) resta un riquadro a parte, anche
    lui su una riga"), with the wording of prompt-changeset.md point 13.
    """
    changeset, issue, story, user = workbench
    story.delete()
    root = _tree(changeset, user)
    stories_url, issue_url, move_url = _import_urls(changeset, issue)
    issue_zone = _zone(_form(root, issue_url))
    assert issue_zone.text().startswith(ISSUE_LINE)
    # a zone of its own, apart from the sequence import
    assert _zone(_form(root, stories_url)) is not issue_zone


def test_import_forms_keep_addresses_fields_and_file_types(workbench):
    """Guard: the imports and Move to Series send what they sent before.

    Source: prompt-changeset.md line 28 ("URL, nomi dei campi dei form e
    viste esistenti non cambiano"). The zone stays a label around the
    file field, so a tap opens the file chooser and sequence_workbench.js
    still finds the form (data-import) and the drop zone (data-dropzone).
    """
    changeset, issue, story, user = workbench
    story.delete()
    root = _tree(changeset, user)
    stories_url, issue_url, move_url = _import_urls(changeset, issue)
    for url in (stories_url, issue_url):
        form = _form(root, url)
        assert form.attrs.get('method', '').upper() == 'POST'
        assert form.attrs.get('enctype') == 'multipart/form-data'
        assert 'data-import' in form.attrs
        zone = _zone(form)
        assert 'data-dropzone' in zone.attrs
        files = zone.find_all(lambda e: e.tag == 'input'
                              and e.attrs.get('type') == 'file')
        assert len(files) == 1
        assert files[0].attrs.get('name') == 'flatfile'
        assert files[0].attrs.get('accept') == ACCEPT
    move = _form(root, move_url)
    assert move.attrs.get('method', '').upper() == 'GET'
    assert move.find_all(lambda e: e.tag == 'input'
                         and e.attrs.get('name') == 'series_id')


def test_sequence_import_keeps_its_line_so_the_row_wraps(workbench):
    """The sequence zone is never squeezed: the row wraps instead.

    Source: prompt-changeset.md point 13 ("una riga sola") and the plan's
    outcome ("sul telefono va a capo"); the maintainer on #1261 (comment
    7854530037) put the guide link beside the import lines. In the
    wrapping row the item with the zone grows into the room left beside
    the guide link, but it may not shrink below its own line of text:
    min-w-0 lets a flex-1 item shrink to nothing, so the row never wraps
    and the line breaks into two to four lines beside the guide link
    (seen at 820 and 390 px). w-full would put the zone always on a line
    of its own, never beside the guide link.
    """
    changeset, issue, story, user = workbench
    root = _tree(changeset, user)
    stories_url, issue_url, move_url = _import_urls(changeset, issue)
    zone = _zone(_form(root, stories_url))
    guide = _guide(root)
    row = _shared(zone, guide)
    item = next(e for e in zone.ancestors() if e.parent is row)
    classes = item.classes()
    assert 'flex-1' in classes
    assert 'min-w-0' not in classes
    assert 'w-full' not in classes


def test_import_forms_carry_the_csrf_token(workbench):
    """Guard: each import form posts with its CSRF token, as before.

    Source: prompt-changeset.md line 28 ("URL, nomi dei campi dei form e
    viste esistenti non cambiano"): the import views stay behind Django's
    CSRF check, so a form without the token would be refused on upload.
    The token is rendered from the context, as a request would give it.
    """
    changeset, issue, story, user = workbench
    story.delete()
    root = _Tree(render_to_string('oi/edit/issue_changeset.html', {
        'changeset': changeset, 'user': user, 'CTYPES': CTYPES,
        'csrf_token': 'token-for-the-import-forms',
        **workbench_context(changeset)})).root
    stories_url, issue_url, move_url = _import_urls(changeset, issue)
    for url in (stories_url, issue_url):
        tokens = _form(root, url).find_all(
            lambda e: e.tag == 'input'
            and e.attrs.get('name') == 'csrfmiddlewaretoken')
        assert len(tokens) == 1, url
        assert tokens[0].attrs.get('value') == 'token-for-the-import-forms'


def test_variant_shows_no_import_only_move_to_series(workbench,
                                                     any_added_issue):
    """Guard: a variant has no import zones and no guide link, as before.

    Source: prompt-changeset.md line 28 (forms and views unchanged): the
    imports were shown only for an issue that is not a variant, and a
    variant still offers Move to Series ID.
    """
    changeset, issue, story, user = workbench
    story.delete()
    issue.variant_of = any_added_issue
    issue.save()
    root = _tree(changeset, user)
    stories_url, issue_url, move_url = _import_urls(changeset, issue)
    for url in (stories_url, issue_url):
        assert not root.find_all(
            lambda e, url=url: e.tag == 'form'
            and e.attrs.get('action') == url)
    assert not root.find_all(lambda e: 'data-import' in e.attrs)
    assert not root.find_all(
        lambda e: e.tag == 'a' and e.attrs.get('href') == GUIDE)
    _form(root, move_url)
