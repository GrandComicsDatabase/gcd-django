# -*- coding: utf-8 -*-
"""The buttons that add sequences sit under the sequence table.

On the issue change page the buttons are split by what they act on.
Under the table, after the row of the totals, the band that adds rows:
"+ Quick Add Sequence" (an empty row on the page), "Add Sequence &
Edit" (the full sequence form), At Number, then on the right Copy
Sequences (or Copy Cover Sequence for a variant). Above the table, in a
band of its own right before it, the actions on the whole issue or on
every sequence: Reorder Issue Sequences, Edit Issue & Sequence Reprint
Links, Add Reprint and Migrate All Credits. No button is shown twice.

Sources: the user's request, point 8 ("Sotto la tabella, in
quest'ordine: + Quick Add Sequence ... Add Sequence & Edit"); the
maintainer on the pull request (2026-12-19: "for above / below see main
poll") and the web design decision that followed: the add loop stays
under the table, where Quick Add puts the new row; the issue-wide
actions go above the table, "near the top of the page" as the OI
Tutorial of the wiki says for Reorder and the reprint links, and no
button the page already has is added a second time. The variant notice
goes down with the add band, and Copy sends the number.
"""

from html.parser import HTMLParser

import pytest

from django.template.loader import render_to_string
from django.urls import reverse

from apps.gcd.models import StoryType
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision, StoryRevision
from apps.oi.sequence_workbench import workbench_context

VARIANT_NOTICE = 'A cover sequence can be added'


class _Element:
    """A tag of a rendered page: attributes, children, place in the page.

    order counts the tags from the top of the page, so that two tags
    can be compared by where they come.
    """

    def __init__(self, tag, attrs, parent, order):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.order = order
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

    def contains(self, other):
        """Whether other is this element or one under it."""
        while other is not None:
            if other is self:
                return True
            other = other.parent
        return False

    def next_element(self):
        """The next tag at the same level, or None if there is none."""
        siblings = [child for child in self.parent.children
                    if isinstance(child, _Element)]
        place = siblings.index(self)
        return siblings[place + 1] if place + 1 < len(siblings) else None


class _Tree(HTMLParser):
    """Parses a rendered page into _Element objects under self.root."""

    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'source', 'track', 'wbr'}

    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.root = _Element('root', [], None, 0)
        self.current = self.root
        self.count = 0
        self.feed(page)

    def _add(self, tag, attrs):
        """Append a new element to the current one and return it."""
        self.count += 1
        element = _Element(tag, attrs, self.current, self.count)
        self.current.children.append(element)
        return element

    def handle_starttag(self, tag, attrs):
        element = self._add(tag, attrs)
        if tag not in self.VOID:
            self.current = element

    def handle_startendtag(self, tag, attrs):
        self._add(tag, attrs)

    def handle_endtag(self, tag):
        element = self.current
        while element is not self.root and element.tag != tag:
            element = element.parent
        if element is not self.root:
            self.current = element.parent

    def handle_data(self, data):
        self.current.children.append(data)


def _only(found, name):
    """The one element of found; fails when there are none or more."""
    assert len(found) == 1, 'not exactly one %s: %d found' % (
        name, len(found))
    return found[0]


def _submit_text(element):
    """What a submit control shows: its value for an input, else text."""
    if element.tag == 'input':
        return element.attrs.get('value') or ''
    return element.text()


def _is_submit(element):
    """Whether the element sends its form when pressed."""
    if element.tag == 'input':
        return element.attrs.get('type') in ('submit', 'image')
    return element.tag == 'button' and \
        element.attrs.get('type', 'submit') == 'submit'


def _of_form(element, form):
    """Whether a control belongs to form: inside it, or with form=id."""
    if 'form' in element.attrs:
        return element.attrs['form'] == form.attrs.get('id')
    return form.contains(element)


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
    """An issue change with two sequences, as on the issue change page.

    Two sequences, so that Reorder Issue Sequences is shown; a change of
    an issue, so that the reprint links are shown.
    """
    story = any_edit_story_rev
    changeset = story.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    issue = changeset.issuerevisions.get(issue=story.issue)
    StoryRevision.clone_revision(story, changeset, issue)
    return changeset, issue, any_indexer


def _page(changeset, user):
    """The sequence part of the issue change page, as rendered."""
    return render_to_string('oi/edit/issue_changeset.html', {
        'changeset': changeset, 'user': user, 'CTYPES': CTYPES,
        **workbench_context(changeset)})


def _add_story_form(tree, changeset, issue):
    """The form of the page that opens the full sequence form."""
    url = reverse('add_story', kwargs={'issue_revision_id': issue.id,
                                       'changeset_id': changeset.id})
    return _only(tree.root.find_all(
        lambda e: e.tag == 'form' and e.attrs.get('action') == url),
        'form of add_story')


def _quick_add(tree):
    """The button that adds an empty row on the page."""
    return _only(tree.root.find_all(
        lambda e: e.tag == 'button' and 'data-add-sequence' in e.attrs),
        'Quick Add button')


def _add_and_edit(tree, form):
    """The control that sends the form of add_story, the full form."""
    return _only(tree.root.find_all(
        lambda e: _is_submit(e) and _of_form(e, form)
        and ' '.join(_submit_text(e).split()) == 'Add Sequence & Edit'),
        'Add Sequence & Edit control')


def _add_band(tree, changeset, issue, edit=True):
    """The buttons that add rows, in the order the sources give them.

    edit=False gives the form of add_story in place of its Add Sequence
    & Edit control, for where the band is whatever the names.
    """
    form = _add_story_form(tree, changeset, issue)
    return [('+ Quick Add Sequence', _quick_add(tree)),
            ('Add Sequence & Edit',
             _add_and_edit(tree, form) if edit else form),
            ('Copy Sequences', _only(tree.root.find_all(
                lambda e: e.attrs.get('name') == 'copy'), 'Copy'))]


def _issue_band(tree, changeset, issue):
    """The issue-wide buttons, in the order the sources give them.

    Each is found by its address, not by its text: "Add Reprint" is
    also in the menu of every row; Migrate All Credits by the action of
    its form, since the menu of a row with credits to migrate holds the
    same address in data-migrate-url. _only fails if one is shown twice.
    """
    links = [
        ('Reorder Issue Sequences', reverse('reorder_stories', kwargs={
            'issue_id': issue.source.id, 'changeset_id': changeset.id})),
        ('Edit Issue & Sequence Reprint Links',
         reverse('list_issue_reprints', kwargs={'id': issue.id})),
        ('Add Reprint', reverse('add_issue_reprint', kwargs={
            'issue_id': issue.id, 'changeset_id': changeset.id})),
    ]
    migrate = reverse('migrate_all_sequence_credits',
                      kwargs={'id': changeset.id})
    band = []
    for name, url in links:
        band.append((name, _only(tree.root.find_all(
            lambda e, url=url: e.tag == 'a'
            and e.attrs.get('href') == url), name)))
    band.append(('Migrate All Credits', _only(tree.root.find_all(
        lambda e: e.tag == 'form' and e.attrs.get('action') == migrate),
        'form of Migrate All Credits')))
    return band


def _table(tree):
    """The table of the sequences."""
    return _only(tree.root.find_all(lambda e: e.tag == 'table'), 'table')


def _totals(tree):
    """The element of the row of the totals that shows the total."""
    return _only(tree.root.find_all(lambda e: 'data-total' in e.attrs),
                 'total')


def test_band_comes_after_the_totals_and_before_the_import(workbench):
    """Every button that adds rows is under the totals, above the import.

    Request, point 8: "Sotto la tabella"; the design of the page: the
    add band follows the totals bar and comes before the import part and
    the Move to Series form.
    """
    changeset, issue, user = workbench
    assert issue.can_add_reprints()
    tree = _Tree(_page(changeset, user))
    total = _totals(tree)
    move = reverse('move_issue', kwargs={'issue_revision_id': issue.id,
                                         'series_id': 0})
    move_form = _only(tree.root.find_all(
        lambda e: e.tag == 'form' and e.attrs.get('action') == move),
        'form of Move to Series')
    imports = tree.root.find_all(
        lambda e: e.tag == 'form' and 'data-import' in e.attrs)
    assert imports, 'no import form'
    end = min([move_form.order] + [form.order for form in imports])

    for name, element in _add_band(tree, changeset, issue, edit=False):
        assert element.order > total.order, \
            '%s is not under the totals' % name
        assert element.order < end, \
            '%s is not above the import and Move to Series' % name


def test_nothing_of_the_band_above_the_table(workbench):
    """Above the table: no Quick Add, no add_story form, no Copy.

    Request, point 8: the buttons that add sequences are "Sotto la
    tabella".
    """
    changeset, issue, user = workbench
    page = _page(changeset, user)
    above = page[:page.index('<table')]
    url = reverse('add_story', kwargs={'issue_revision_id': issue.id,
                                       'changeset_id': changeset.id})

    assert 'data-add-sequence' not in above
    assert url not in above
    assert 'name="copy"' not in above


def test_add_buttons_have_their_new_names(workbench):
    """The empty row button and the full form button, by their names.

    Request, point 8: "+ Quick Add Sequence" adds an empty row on the
    page, "Add Sequence & Edit" opens the full form (view add_story).
    """
    changeset, issue, user = workbench
    tree = _Tree(_page(changeset, user))

    quick = _quick_add(tree)
    assert ' '.join(quick.text().split()) == '+ Quick Add Sequence'
    # the empty row is added on the page, the form is not sent
    assert quick.attrs.get('type') == 'button'
    form = _add_story_form(tree, changeset, issue)
    _add_and_edit(tree, form)


def test_band_keeps_the_order_of_the_sources(workbench):
    """Each button once, each band in the order of the sources.

    Request, point 8: Quick Add, Add Sequence & Edit, then on the right
    Copy Sequences; the design of the page: above the table Reorder
    Issue Sequences, Edit Issue & Sequence Reprint Links, Add Reprint,
    Migrate All Credits last.
    """
    changeset, issue, user = workbench
    assert issue.can_add_reprints()
    tree = _Tree(_page(changeset, user))

    for band in (_add_band(tree, changeset, issue),
                 _issue_band(tree, changeset, issue)):
        places = [element.order for name, element in band]
        assert places == sorted(places), \
            'not in this order: %s' % ', '.join(name for name, _ in band)


def test_issue_wide_buttons_are_one_band_right_before_the_table(workbench):
    """The four issue-wide buttons share one band just above the table.

    The maintainer, 2026-12-19: "for above / below see main poll"; the
    web design decision: Reorder Issue Sequences, Edit Issue & Sequence
    Reprint Links, Add Reprint and Migrate All Credits go in a band
    between the heading (and the compare links) and the table, each
    shown once (_only); no copy is left under the table. The band is the
    element that comes right before the one that holds the table.
    """
    changeset, issue, user = workbench
    assert issue.can_add_reprints()
    tree = _Tree(_page(changeset, user))
    table = _table(tree)
    band = _issue_band(tree, changeset, issue)
    holder = table.parent
    siblings = [child for child in holder.parent.children
                if isinstance(child, _Element)]
    place = siblings.index(holder)
    assert place > 0, 'nothing comes before the table'
    before = siblings[place - 1]

    for name, element in band:
        assert element.order < table.order, \
            '%s is not above the table' % name
        assert before.contains(element), \
            '%s is not in the band right before the table' % name


def test_copy_sends_the_number_of_the_add_story_form(workbench):
    """Copy belongs to the form of add_story, which holds the number.

    The design of the buttons: Copy sends the number (same form), as on
    beta, where Copy is a button of the form with added_sequence_number.
    """
    changeset, issue, user = workbench
    tree = _Tree(_page(changeset, user))
    form = _add_story_form(tree, changeset, issue)
    copy = _only(tree.root.find_all(
        lambda e: e.attrs.get('name') == 'copy'), 'Copy')

    assert _is_submit(copy)
    assert _of_form(copy, form), 'Copy is not a button of the add form'
    _only(form.find_all(
        lambda e: e.attrs.get('name') == 'added_sequence_number'),
        'number of the new sequence')


def test_variant_notice_comes_right_before_the_band(
        reference_types, any_added_variant_rev, any_indexer):
    """For a variant the notice moves down with the band, just above it.

    The design of the buttons: the notice "A cover sequence can be added
    ..." goes down with the band; the classic page on beta offers Copy
    Cover Sequence to a variant with other artwork (variant_cover_status
    3) and no sequence.
    """
    variant = any_added_variant_rev
    variant.variant_cover_status = 3
    variant.save()
    changeset = variant.changeset
    assert not variant.ordered_story_revisions().count()
    tree = _Tree(_page(changeset, any_indexer))
    total = _totals(tree)
    notice = _only(tree.root.find_all(
        lambda e: e.tag == 'p' and VARIANT_NOTICE in e.text()),
        'variant notice')
    quick = _quick_add(tree)
    copy = _only(tree.root.find_all(
        lambda e: e.attrs.get('name') == 'copy_cover'),
        'Copy Cover Sequence')

    assert notice.order > total.order, 'the notice is not under the totals'
    following = notice.next_element()
    assert following is not None and following.contains(quick), \
        'the band does not follow the notice'
    assert following.contains(copy), 'Copy Cover Sequence not in the band'
    assert ' '.join(copy.text().split()) == 'Copy Cover Sequence'


def test_copy_cover_sends_the_number_of_the_add_story_form(
        reference_types, any_added_variant_rev, any_indexer):
    """Copy Cover Sequence belongs to the form of add_story, as Copy.

    The design of the buttons: Copy sends the number (same form); on
    beta both Copy Sequences and Copy Cover Sequence are buttons of the
    form with added_sequence_number.
    """
    variant = any_added_variant_rev
    variant.variant_cover_status = 3
    variant.save()
    changeset = variant.changeset
    tree = _Tree(_page(changeset, any_indexer))
    form = _add_story_form(tree, changeset, variant)
    copy = _only(tree.root.find_all(
        lambda e: e.attrs.get('name') == 'copy_cover'),
        'Copy Cover Sequence')

    assert _is_submit(copy)
    assert _of_form(copy, form), \
        'Copy Cover Sequence is not a button of the add form'


def test_no_variant_notice_for_a_plain_issue(workbench):
    """The notice about cover sequences is shown for a variant only.

    The design of the buttons: the notice goes down with the band; on
    beta it is inside {% if issue_revision.variant_of %}, so a plain
    issue never shows it.
    """
    changeset, issue, user = workbench
    assert not issue.variant_of

    assert VARIANT_NOTICE not in _page(changeset, user)


def test_no_add_reprint_for_a_variant_with_sequences(
        reference_types, any_added_variant, any_added_story_rev,
        any_indexer):
    """A variant that has sequences gets no Add Reprint, keeps the list.

    IssueRevision.can_add_reprints in apps/oi/models.py: False for a
    variant with sequence revisions; the band shows Add Reprint only
    when it holds, while Edit Issue & Sequence Reprint Links depends on
    the source and the change type only, as on beta.
    """
    changeset = Changeset(state=states.OPEN, indexer=any_indexer,
                          change_type=CTYPES['issue'])
    changeset.save()
    variant = IssueRevision.clone(data_object=any_added_variant,
                                  changeset=changeset)
    StoryRevision.clone_revision(any_added_story_rev, changeset, variant)
    assert variant.source and not variant.can_add_reprints()
    tree = _Tree(_page(changeset, any_indexer))
    add_reprint = reverse('add_issue_reprint', kwargs={
        'issue_id': variant.id, 'changeset_id': changeset.id})
    reprint_list = reverse('list_issue_reprints', kwargs={'id': variant.id})

    assert not tree.root.find_all(
        lambda e: e.tag == 'a' and e.attrs.get('href') == add_reprint)
    _only(tree.root.find_all(
        lambda e: e.tag == 'a' and e.attrs.get('href') == reprint_list),
        'Edit Issue & Sequence Reprint Links')


def test_no_reprint_links_outside_a_change_of_an_issue(
        reference_types, any_added_variant_rev, any_added_issue,
        any_indexer):
    """The reprint links are shown in a change of an issue only.

    On beta the band shows Edit Issue & Sequence Reprint Links and Add
    Reprint when the issue has a source and the change type is issue;
    add_variant_to_issue_revision in apps/oi/views.py turns the change
    of an issue into a change of type variant_add, which holds the base
    issue, with its source, and the new variant.
    """
    changeset = any_added_variant_rev.changeset
    assert changeset.change_type == CTYPES['variant_add']
    base = IssueRevision.clone(data_object=any_added_issue,
                               changeset=changeset)
    assert base.source
    tree = _Tree(_page(changeset, any_indexer))
    add_reprint = reverse('add_issue_reprint', kwargs={
        'issue_id': base.id, 'changeset_id': changeset.id})
    reprint_list = reverse('list_issue_reprints', kwargs={'id': base.id})

    for url in (add_reprint, reprint_list):
        assert not tree.root.find_all(
            lambda e, url=url: e.tag == 'a'
            and e.attrs.get('href') == url), '%s is shown' % url
