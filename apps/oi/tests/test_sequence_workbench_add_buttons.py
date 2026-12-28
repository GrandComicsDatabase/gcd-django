# -*- coding: utf-8 -*-
"""The buttons that add sequences sit above the sequence table.

On the issue change page all the buttons of an issue share one band
right above the table: "+ Quick Add Sequence" (an empty row on the
page), "Add Sequence & Edit" (the full sequence form), At Number, Copy
Sequences From Other Issues (or Copy Cover Sequence for a variant), then
the actions on the whole issue or on every sequence: Reorder Issue
Sequences, Edit Issue & Sequence Reprint Links, Add Reprint and Migrate
All Credits.
Each button is shown once, and none of them is under the table.

Why: with many sequences the buttons above the table are reached
without a scroll through the list, and the OI Tutorial of the wiki has
Reorder and the reprint links "near the top of the page". The variant
notice goes with the add buttons, and Copy sends the number.
"""

from collections import Counter
from html.parser import HTMLParser
from unittest import mock

import pytest

from django.template.loader import render_to_string
from django.urls import reverse

from apps.gcd.models import StoryType
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision, StoryRevision
from apps.oi.sequence_workbench import workbench_context

VARIANT_NOTICE = 'A cover sequence can be added'
VARIANT_HAS_COVER = 'A cover sequence exists for the cover artwork'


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


def _quick_adds(tree):
    """The buttons that add an empty row, from the top of the page."""
    return tree.root.find_all(
        lambda e: e.tag == 'button' and 'data-add-sequence' in e.attrs)


def _quick_add(tree):
    """The one button that adds an empty row on the page."""
    return _only(_quick_adds(tree), 'Quick Add button')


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
            ('Copy Sequences From Other Issues', _only(tree.root.find_all(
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


def test_each_button_is_shown_once_above_the_table(workbench):
    """No button of the band is shown twice or under the table.

    Under the table come the totals, the import part and the Move to
    Series form; no add button, copy button or number field is there.
    """
    changeset, issue, user = workbench
    assert issue.can_add_reprints()
    tree = _Tree(_page(changeset, user))
    table = _table(tree)

    # the helpers refuse a button that is found twice
    for name, element in _add_band(tree, changeset, issue) + \
            _issue_band(tree, changeset, issue):
        assert element.order < table.order, \
            '%s is not above the table' % name
    form = _add_story_form(tree, changeset, issue)
    assert not [e for e in tree.root.find_all(
        lambda e: 'data-next-sequence' in e.attrs
        or 'data-add-sequence' in e.attrs or _of_form(e, form))
        if e.order > table.order], 'a part of the band is under the table'


def test_add_buttons_have_their_new_names(workbench):
    """The empty row button and the full form button, by their names.

    "+ Quick Add Sequence" adds an empty row on the page, "Add Sequence
    & Edit" opens the full form (view add_story).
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
    """Each button once, in the order of the sources.

    Quick Add, Add Sequence & Edit, Copy Sequences From Other Issues,
    then Reorder Issue Sequences, Edit Issue & Sequence Reprint Links,
    Add Reprint, and Migrate All Credits last.
    """
    changeset, issue, user = workbench
    assert issue.can_add_reprints()
    tree = _Tree(_page(changeset, user))
    band = _add_band(tree, changeset, issue) + \
        _issue_band(tree, changeset, issue)

    places = [element.order for name, element in band]
    assert places == sorted(places), \
        'not in this order: %s' % ', '.join(name for name, _ in band)


def test_all_the_buttons_are_one_band_right_before_the_table(workbench):
    """The add, copy and issue-wide buttons share the band above the table.

    Quick Add, Add Sequence & Edit, Copy Sequences From Other Issues,
    Reorder Issue Sequences, Edit Issue & Sequence Reprint Links, Add
    Reprint and Migrate All Credits go in a band between the heading
    (and the compare links) and the table. The band is the element that comes
    right before the one that holds the table.
    """
    changeset, issue, user = workbench
    assert issue.can_add_reprints()
    tree = _Tree(_page(changeset, user))
    holder = _table(tree).parent
    siblings = [child for child in holder.parent.children
                if isinstance(child, _Element)]
    place = siblings.index(holder)
    assert place > 0, 'nothing comes before the table'
    before = siblings[place - 1]

    for name, element in _add_band(tree, changeset, issue) + \
            _issue_band(tree, changeset, issue):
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
    """For a variant the notice is above the table, just above the band.

    The design of the buttons: the notice "A cover sequence can be added
    ..." goes with the add buttons; the classic page on beta offers Copy
    Cover Sequence to a variant with other artwork (variant_cover_status
    3) and no sequence.
    """
    variant = any_added_variant_rev
    variant.variant_cover_status = 3
    variant.save()
    changeset = variant.changeset
    assert not variant.ordered_story_revisions().count()
    tree = _Tree(_page(changeset, any_indexer))
    notice = _only(tree.root.find_all(
        lambda e: e.tag == 'p' and VARIANT_NOTICE in e.text()),
        'variant notice')
    quick = _quick_add(tree)
    copy = _only(tree.root.find_all(
        lambda e: e.attrs.get('name') == 'copy_cover'),
        'Copy Cover Sequence')

    assert notice.order < _table(tree).order, \
        'the notice is not above the table'
    following = notice.next_element()
    assert following is not None and following.contains(quick), \
        'the band does not follow the notice'
    assert following.contains(copy), 'Copy Cover Sequence not in the band'
    assert ' '.join(copy.text().split()) == 'Copy Cover Sequence'


def test_variant_with_its_sequence_reads_that_the_cover_exists(
        reference_types, any_added_variant_rev, any_added_issue,
        story_add_values, any_indexer):
    """A variant with its cover sequence does not read "can be added".

    The page on beta tells such a variant that the cover sequence
    exists, whatever its variant_cover_status; here too, once, above
    the table. The change holds the base issue as well, as every change
    that adds a variant does.
    """
    variant = any_added_variant_rev
    IssueRevision.clone(any_added_issue, variant.changeset)
    StoryRevision(changeset=variant.changeset, **dict(
        story_add_values, issue=None, sequence_number=0,
        type=StoryType.objects.get(name='cover'))).save()
    for cover_status in (3, 2):
        variant.variant_cover_status = cover_status
        variant.save()
        page = _page(variant.changeset, any_indexer)
        section = _only(_Tree(page).root.find_all(
            lambda e: e.attrs.get('data-issue') == str(variant.id)),
            'part of the variant')

        assert VARIANT_NOTICE not in page
        assert page.count(VARIANT_HAS_COVER) == 1
        notice = _only(section.find_all(
            lambda e: e.tag == 'p' and VARIANT_HAS_COVER in e.text()),
            'text of the existing cover sequence')
        table = _only(section.find_all(lambda e: e.tag == 'table'), 'table')
        assert notice.order < table.order


def test_variant_reads_of_a_cover_only_when_it_can_be_added(
        reference_types, any_added_variant_rev, any_indexer):
    """Without a sequence only other cover artwork gets the notice.

    On beta the text "A cover sequence can be added ..." is shown for
    variant_cover_status 3 only, with the button that adds it.
    """
    variant = any_added_variant_rev
    shown = {}
    for cover_status in (3, 2, 1):
        variant.variant_cover_status = cover_status
        variant.save()
        page = _page(variant.changeset, any_indexer)
        assert VARIANT_HAS_COVER not in page
        shown[cover_status] = VARIANT_NOTICE in page

    assert shown == {3: True, 2: False, 1: False}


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

    The design of the buttons: the notice goes with the band; on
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


@pytest.mark.parametrize('cover_status, sequence, shown', [
    # other cover artwork and no sequence yet: a cover can be added
    (3, False, True),
    # it has its cover sequence: no second one
    (3, True, False),
    # the same artwork as the base issue: no cover sequence
    (2, False, False),
])
def test_quick_add_follows_the_rule_of_a_variant(
        reference_types, any_added_variant_rev, any_edit_story_rev,
        any_indexer, cover_status, sequence, shown):
    """A variant shows + Quick Add Sequence only when it takes a cover.

    add_sequence in apps/oi/sequence_workbench.py takes a sequence for a
    variant only with variant_cover_status 3 and no sequence; a button
    that it refuses is not shown. The change is Add Variant without an
    edit of the base issue: an issue_add.
    """
    variant = any_added_variant_rev
    variant.changeset.change_type = CTYPES['issue_add']
    variant.changeset.save()
    variant.variant_cover_status = cover_status
    variant.save()
    if sequence:
        StoryRevision.clone_revision(any_edit_story_rev, variant.changeset,
                                     variant)
    assert variant.ordered_story_revisions().count() == int(sequence)
    tree = _Tree(_page(variant.changeset, any_indexer))

    assert len(_quick_adds(tree)) == int(shown)


def test_no_quick_add_for_an_issue_not_yet_in_the_catalog(
        reference_types, any_added_issue_rev, any_indexer):
    """A new issue shows no + Quick Add Sequence.

    add_sequence answers "Create the issue before adding sequences." for
    an issue revision with no issue, so the page offers no such button.
    """
    revision = any_added_issue_rev
    assert revision.issue is None and revision.variant_of is None

    assert not _quick_adds(_Tree(_page(revision.changeset, any_indexer)))


def test_page_asks_for_the_sequences_of_a_variant_once(
        reference_types, any_added_variant_rev, any_indexer):
    """The add buttons and the table share one list of the sequences.

    The speed rule: the queries of a page do not grow. Whether a variant
    has a sequence is asked above the table, and the answer comes from
    the list that the table shows.
    """
    variant = any_added_variant_rev
    variant.variant_cover_status = 3
    variant.save()
    changeset = variant.changeset
    context = {'changeset': changeset, 'user': any_indexer, 'CTYPES': CTYPES,
               **workbench_context(changeset)}
    real = IssueRevision.ordered_story_revisions

    with mock.patch.object(IssueRevision, 'ordered_story_revisions',
                           autospec=True, side_effect=real) as spy:
        page = render_to_string('oi/edit/issue_changeset.html', context)

    assert len(_quick_adds(_Tree(page))) == 1
    assert [call.args[0].id for call in spy.call_args_list] == [variant.id]


def test_no_id_twice_in_a_change_of_two_issues(
        workbench, any_added_variant_rev):
    """With two issues on the page, each with its buttons, ids are unique.

    HTML: the id of an element must be unique in the page. The change
    holds a base issue with sequences and a variant that takes a cover.
    """
    changeset, issue, user = workbench
    variant = any_added_variant_rev
    variant.variant_cover_status = 3
    variant.changeset = changeset
    variant.save()
    tree = _Tree(_page(changeset, user))
    assert len(_quick_adds(tree)) == 2

    ids = Counter(e.attrs['id'] for e in tree.root.find_all(
        lambda e: 'id' in e.attrs))
    assert [name for name, count in ids.items() if count > 1] == []
