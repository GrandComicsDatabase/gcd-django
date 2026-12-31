"""The change pages of an "also known as" record.

Sources: #1179: "These records are not variant issues"; "The record
holds only the second series, the number printed for it and its
place in that series"; "cover, sequences and issue data are shown
from the indexed issue". The approver never reads the record as a
moved issue or a new variant.

Every page is reached from a rendered page and every form is posted as
the page renders it: Edit on the issue page, Add Also Known As Issue In
Series With ID, Add Variant Issue and Submit Changes For Approval on
the changeset page. The approver's steps (assign, approve) are the
queue's, as in the other tests of this feature.
"""

import io
import os
import re
from datetime import timedelta
from html import unescape
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest
from PIL import Image as pyImage
from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.gcd.models import Issue, Publisher, Story, StoryType
from apps.gcd.tests.test_also_known_as_pages import _read
from apps.oi import states
from apps.oi.models import (
    Changeset, CoverRevision, CTYPES, IssueRevision, StoryRevision)
from apps.oi.tests.test_also_known_as_editing import (
    _data, _edit_page, _forms, _open_add_form, _post_record, _record_form,
    _series)
from apps.oi.tests.test_also_known_as_review_pages import (
    _approved_record, _edit_number, _form_to)

ALSO_KNOWN_AS = 2
SECOND_NAME = 'Second Series (Test Publisher, 1995 series)'
MOVED = 'sequence was moved'
NO_STORIES = 'No stories for this issue/variant.'
TYPED = 'Typed by mistake'
NO_CHANGES = 'There are no changes to this issue.'


@pytest.fixture
def indexer(client, any_indexer):
    """Log in an indexer who may reserve and approve its own changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 20
    any_indexer.indexer.save()
    any_indexer.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    return any_indexer


def _published(indexer, series, **fields):
    """Return a new issue of `series`, added through an approved change,
    with the data its edit form asks for, so that the form posted as
    rendered is valid."""
    values = dict(no_title=True, no_volume=True, no_isbn=True,
                  no_rating=True, no_brand=True, no_indicia_frequency=True,
                  no_barcode=True, publication_date='May 2026',
                  key_date='2026-05-00', page_count=32)
    values.update(fields)
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN, change_type=CTYPES['issue_add'])
    revision = IssueRevision.objects.create(changeset=changeset,
                                            series=series, **values)
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return Issue.objects.get(id=revision.issue.id)


def _with_cover_sequence(indexer, issue):
    """Give `issue` an approved cover sequence; return its story."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN, change_type=CTYPES['issue'])
    revision = StoryRevision.objects.create(
        changeset=changeset, issue=issue, sequence_number=0,
        type=StoryType.objects.get(name='cover'), title='Front Cover',
        page_count=1, no_script=True, pencils='Penciller', inks='Inker',
        no_colors=True, no_letters=True, no_editing=True)
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return revision.story


@pytest.fixture
def catalog(any_indexer, any_country, any_language):
    """Test Series #1 with a cover sequence; #2, plain; #3 with its
    approved record "34" in Second Series after 13; Second Series with
    12, 13 and 35."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 3)
    numbers = {}
    for sort_code, number in ((12, '12'), (13, '13'), (20, '35')):
        numbers[number] = Issue.objects.create(
            series=second, number=number, sort_code=sort_code)
    base = _published(any_indexer, base_series, number='1')
    story = _with_cover_sequence(any_indexer, base)
    plain = _published(any_indexer, base_series, number='2')
    known = _published(any_indexer, base_series, number='3')
    record = _approved_record(any_indexer, known, second, '34',
                              numbers['13'])
    return SimpleNamespace(base_series=base_series, second=second,
                           numbers=numbers, base=base, story=story,
                           plain=plain, known=known, record=record)


class _Comparison(HTMLParser):
    """Collect the rows of the compare tables of a page: for each table
    of class "comparison", its rows as lists of (tag, text) cells."""

    def __init__(self):
        """Start with no tables and no open cell."""
        super().__init__(convert_charrefs=True)
        self.tables = []
        self._open = []
        self._cell = None

    def handle_starttag(self, tag, attrs):
        """Open a comparison table, a row of it or a cell of that row."""
        attrs = dict(attrs)
        if tag == 'table':
            classes = (attrs.get('class') or '').split()
            rows = [] if 'comparison' in classes else None
            if rows is not None:
                self.tables.append(rows)
            self._open.append(rows)
        elif not self._open or self._open[-1] is None:
            return
        elif tag == 'tr':
            self._open[-1].append([])
        elif tag in ('td', 'th') and self._open[-1]:
            self._cell = (tag, [])

    def handle_endtag(self, tag):
        """Close a table, or keep the tag and text of a closed cell."""
        if tag == 'table' and self._open:
            self._open.pop()
        elif tag in ('td', 'th') and self._cell is not None:
            name, chunks = self._cell
            self._open[-1][-1].append((name, ' '.join(
                ''.join(chunks).split())))
            self._cell = None

    def handle_data(self, data):
        """Add the text to the open cell."""
        if self._cell is not None:
            self._cell[1].append(data)


def _comparison_tables(response):
    """Return the compare tables of a 200 page."""
    assert response.status_code == 200
    parser = _Comparison()
    parser.feed(response.content.decode(response.charset))
    return parser.tables


def _field_rows(table):
    """Return the rows of a compare table whose first cell names a field:
    the header row and the "Reprint Links" row of every table aside."""
    return [row for row in table if row and row[0][0] == 'td' and
            row[0][1] != 'Reprint Links']


def _field_names(table):
    """Return the field names of the rows of a compare table."""
    return [row[0][1] for row in _field_rows(table)]


def _text(response):
    """Return the text of a response with its spaces collapsed."""
    return _read(response).text


def _page_reserve(client, issue):
    """Click Edit on the page of `issue`; return its open changeset."""
    url = reverse('reserve_revision',
                  kwargs={'model_name': 'issue', 'id': issue.id})
    form = _form_to(client.get(issue.get_absolute_url()), url)
    assert form is not None, 'no Edit on the page of %s' % issue
    assert client.post(url, _data(form)).status_code == 302
    return Changeset.objects.get(state=states.OPEN,
                                 issuerevisions__issue=issue)


def _add_record(client, changeset, series, after, number):
    """Add Also Known As Issue In Series With ID, then the record form,
    both as rendered; return the changeset read again."""
    form = _record_form(_open_add_form(client, changeset, series))
    assert form is not None, 'no form with "after" and "number"'
    assert _post_record(client, form, after, number).status_code == 302
    return Changeset.objects.get(id=changeset.id)


def _submit(client, changeset):
    """Post Submit Changes For Approval of the changeset page as
    rendered, its comment box left empty; return the response."""
    page = _edit_page(client, changeset)
    assert 'Submit Changes For Approval' in _text(page)
    url = reverse('process', kwargs={'id': changeset.id})
    form = _form_to(page, url)
    assert form is not None, 'no form of Submit Changes For Approval'
    button = next(s for s in form['submits'] if s[0] == 'submit')
    return client.post(url, _data(form, submit=button))


def _approve(changeset, approver):
    """Assign the submitted change and approve it, as the queue does."""
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=User.objects.get(id=approver.id), notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')


def _base_revision(changeset, issue):
    """Return the revision of an issue in a changeset."""
    return changeset.issuerevisions.get(issue=issue)


def _filled_variant_form(client, changeset, issue):
    """Click Add Variant Issue of the changeset page for the revision of
    `issue`; return the address of the variant form and its data as
    rendered, named "Cover B", with the button that saves it."""
    revision = _base_revision(changeset, issue)
    url = reverse('add_variant_to_issue_revision',
                  kwargs={'issue_revision_id': revision.id,
                          'changeset_id': changeset.id})
    button = _form_to(_edit_page(client, changeset), url)
    assert button is not None, 'no Add Variant Issue'
    page = client.get(url, _data(button))
    form = next((form for form in _forms(page)
                 if any(name == 'variant_name'
                        for name, _ in form['fields'])), None)
    assert form is not None, 'no variant form'
    submit = next(s for s in form['submits'] if s[0] == 'add')
    return form['action'], _data(form, submit=submit,
                                 variant_name='Cover B')


def _add_variant(client, changeset, issue):
    """Add the variant "Cover B" of `issue` through the changeset page;
    return the changeset read again."""
    url, data = _filled_variant_form(client, changeset, issue)
    response = client.post(url, data)
    assert response.status_code == 302
    changeset = Changeset.objects.get(id=changeset.id)
    assert changeset.issuerevisions.get(issue=None).variant_name == \
        'Cover B'
    return changeset


def _compare(client, changeset):
    """Return the response of the compare page of a changeset."""
    return client.get(reverse('compare', kwargs={'id': changeset.id}))


def _preview_url(revision):
    """Return the address of the preview page of an issue revision."""
    return reverse('preview_revision',
                   kwargs={'model_name': 'issue', 'id': revision.id})


def _record_revision(changeset):
    """Return the also known as revision of a changeset."""
    return changeset.issuerevisions.get(relation_type=ALSO_KNOWN_AS)


# "The above sequence was moved from the following issue."


@pytest.mark.django_db
def test_compare_of_an_added_record_moves_no_sequence(client, indexer,
                                                      catalog):
    """The compare of an added record has no "The above sequence was
    moved from the following issue.": no sequence is above it.

    #1179 "The record holds only the second series, the number printed
    for it and its place".
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    assert _submit(client, changeset).status_code == 302

    text = _text(_compare(client, changeset))

    assert 'also known as' in text
    assert MOVED not in text


@pytest.mark.django_db
def test_compare_of_a_variant_without_sequences_moves_none(client,
                                                           indexer,
                                                           catalog):
    """A variant added with Add Variant Issue in the edit of its
    base, with no sequence of its own: the compare does not say that a
    sequence was moved.

    The heading needs a sequence above it ("the above sequence").
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_variant(client, changeset, catalog.plain)
    variant = changeset.issuerevisions.get(issue=None)
    assert not variant.ordered_story_revisions().exists()

    text = _text(_compare(client, changeset))

    assert 'new variant' in text
    assert MOVED not in text


# The place of an approved record


@pytest.mark.django_db
def test_approved_record_add_keeps_its_place_in_the_compare(client,
                                                            indexer,
                                                            catalog):
    """After approval the compare of the change that added a record
    still shows where it was put: its rows are "Add Issue After" with
    issue 13 of the second series, then "Number".

    #1179: "The record holds only the second series, the number printed
    for it and its place in that series"; while added, the compare
    lists the place and the number.
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    assert _submit(client, changeset).status_code == 302
    _approve(changeset, indexer)
    assert Changeset.objects.get(id=changeset.id).state == states.APPROVED

    table = _comparison_tables(_compare(client, changeset))[0]

    assert _field_names(table) == ['Add Issue After', 'Number']
    after = _field_rows(table)[0]
    assert '#13' in ' '.join(text for _, text in after[1:])


# The changeset page


@pytest.mark.django_db
def test_changeset_page_lists_no_sequences_for_the_record(client, indexer,
                                                          catalog):
    """The changeset page names the record once, in its box, and
    prints no sequence list for it; the base's sequence stays.

    #1179: "cover, sequences and issue data are shown from the indexed
    issue".
    """
    changeset = _page_reserve(client, catalog.base)
    story = changeset.storyrevisions.get()
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')

    response = _edit_page(client, changeset)
    text = _text(response)

    assert text.count('%s #33' % SECOND_NAME) == 1
    assert NO_STORIES not in text
    assert reverse('edit_revision',
                   kwargs={'model_name': 'story', 'id': story.id}) in \
        response.content.decode(response.charset)


# R4: Remove New Variant


@pytest.mark.django_db
def test_remove_new_variant_clears_the_base_variant_name(client, indexer,
                                                         catalog):
    """A base with an approved record and no variant: Add Variant
    Issue, a variant name typed on the base, Remove New Variant; the
    base keeps no variant name.

    As beta's
    test_base_variant_name_cleared_without_other_variants; #1179 "These
    records are not variant issues".
    """
    changeset = _page_reserve(client, catalog.known)
    changeset = _add_variant(client, changeset, catalog.known)
    base_revision = _base_revision(changeset, catalog.known)
    _save_variant_name(client, changeset, base_revision, TYPED)

    _remove_new_variant(client, changeset)

    assert Changeset.objects.get(id=changeset.id).change_type == \
        CTYPES['issue']
    assert IssueRevision.objects.get(id=base_revision.id).variant_name == ''


def _save_variant_name(client, changeset, revision, name):
    """Edit Issue Fields of `revision`, then save it as rendered with
    `name` typed as its variant name."""
    edit_url = reverse('edit_revision',
                       kwargs={'model_name': 'issue', 'id': revision.id})
    button = _form_to(_edit_page(client, changeset), edit_url)
    assert button is not None, 'no Edit Issue Fields'
    form = _form_to(client.get(edit_url, _data(button)),
                    reverse('process_revision',
                            kwargs={'model_name': 'issue',
                                    'id': revision.id}))
    assert form is not None
    assert any(field == 'variant_name' for field, _ in form['fields'])
    response = client.post(form['action'], _data(
        form, submit=('save_return', ''), variant_name=name))
    assert response.status_code == 302
    assert IssueRevision.objects.get(id=revision.id).variant_name == name


def _remove_new_variant(client, changeset):
    """Click Remove New Variant on the changeset page and confirm."""
    remove = next((form for form in _forms(_edit_page(client, changeset))
                   if any(value == 'Remove New Variant'
                          for _, value in form['submits'])), None)
    assert remove is not None, 'no Remove New Variant'
    url = remove['action'].split('?', 1)[0]
    confirm = _form_to(client.get(url, _data(remove)), url)
    assert confirm is not None
    button = next(s for s in confirm['submits'] if s[0] != 'cancel')
    assert client.post(url, _data(confirm, submit=button)).status_code == 302
    assert not changeset.issuerevisions.filter(issue=None).exists()


# "Preview changes" of the record on the compare page


@pytest.mark.django_db
def test_compare_of_an_added_record_previews_only_the_base(client,
                                                           indexer,
                                                           catalog):
    """The compare of a pending added record links the preview of
    the base revision, not one of the record.

    #1179: "the page of the record leads to the page of the indexed
    issue".
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    assert _submit(client, changeset).status_code == 302

    page = _compare(client, changeset)
    content = page.content.decode(page.charset)

    assert _preview_url(_base_revision(changeset, catalog.plain)) in content
    assert _preview_url(_record_revision(changeset)) not in content


@pytest.mark.django_db
def test_compare_of_a_record_number_edit_has_no_preview(client, indexer,
                                                        catalog):
    """The compare of a pending edit of a record's number has no
    preview link at all."""
    changeset = _edit_number(client, SimpleNamespace(
        base=catalog.known, record=catalog.record), '34A')
    assert _submit(client, changeset).status_code == 302

    page = _compare(client, changeset)
    content = page.content.decode(page.charset)

    assert '34A' in _text(page)
    assert _preview_url(changeset.issuerevisions.get()) not in content
    assert 'Preview changes' not in _text(page)


# "Existing variants are"


@pytest.mark.django_db
@pytest.mark.parametrize('with_variant', (False, True),
                         ids=('only_record', 'record_and_variant'))
def test_new_variant_compare_lists_only_variants(client, indexer, catalog,
                                                 with_variant):
    """The compare of a new variant of a base with a record lists
    under "Existing variants are" the variants only, never the record.

    #1179 "These records are not variant
    issues".
    """
    variant = None
    if with_variant:
        variant = Issue.objects.create(
            series=catalog.base_series, number='3', sort_code=50,
            variant_of=catalog.known, variant_name='Cover A')
    changeset = _page_reserve(client, catalog.known)
    changeset = _add_variant(client, changeset, catalog.known)

    page = _compare(client, changeset)
    content = page.content.decode(page.charset)
    text = _text(page)

    assert 'new variant' in text
    assert catalog.record.get_absolute_url() not in content
    if variant:
        assert 'Existing variants are' in text
        assert variant.get_absolute_url() in content
    else:
        assert 'Existing variants are' not in text


@pytest.mark.django_db
def test_changeset_page_names_a_new_variant_as_variant_of(client, indexer,
                                                          catalog):
    """On the changeset page the heading of a new variant reads "variant
    of" before its base issue, as on beta; only a record reads "also
    known as name of" (#1179: "These records are not variant issues")."""
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_variant(client, changeset, catalog.plain)

    text = _text(_edit_page(client, changeset))

    assert '(variant of %s)' % catalog.plain in text
    assert 'also known as name of' not in text


@pytest.mark.django_db
def test_compare_of_a_new_variant_lists_the_fields_of_its_base(
        client, indexer, catalog):
    """The compare of a new variant shows the field table of its base
    issue, unchanged, as on beta: the note "There are no changes to this
    issue." stands in its place only for the base of an added record,
    whose data the record does not touch (#1179: "Its other fields stay
    empty")."""
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_variant(client, changeset, catalog.plain)

    page = _compare(client, changeset)

    assert NO_CHANGES not in _text(page)
    tables = [_field_names(table) for table in _comparison_tables(page)]
    assert len(tables) == 2
    assert all('number' in [name.lower() for name in names]
               for names in tables)


def _new_variant(client, base):
    """Submit the form of Add Variant Issue on the page of `base` as
    rendered, named "New Cover"; return its open change, which holds the
    new variant only."""
    url = reverse('add_variant_issue', kwargs={'issue_id': base.id})
    form = _form_to(client.get(url), url)
    assert form is not None, 'no variant form'
    submit = next(s for s in form['submits'] if s[0] == 'add')
    page = client.post(url, _data(form, submit=submit,
                                  variant_name='New Cover'))
    assert 'Submit Changes For Approval' in _text(page)
    changeset = Changeset.objects.get(
        state=states.OPEN, issuerevisions__variant_of=base)
    assert changeset.change_type == CTYPES['issue_add']
    assert changeset.issuerevisions.count() == 1
    return changeset


def _variant_in_a_change_of_the_base(client, base):
    """Add a variant in a change that also edits `base`; return the open
    change."""
    changeset = _add_variant(client, _page_reserve(client, base), base)
    assert changeset.change_type == CTYPES['variant_add']
    return changeset


def _in_state(client, indexer, changeset, state):
    """Bring an open change to `state`, by the steps of the queue."""
    if state != states.OPEN:
        assert _submit(client, changeset).status_code == 302
        changeset = Changeset.objects.get(id=changeset.id)
    if state == states.DISCARDED:
        changeset.discard(discarder=indexer)
    elif state == states.APPROVED:
        _approve(changeset, indexer)
    changeset = Changeset.objects.get(id=changeset.id)
    assert changeset.state == state
    return changeset


def _two_variants(base):
    """Give `base` two variants in its own series."""
    for sort_code in (201, 202):
        Issue.objects.create(
            series=base.series, number=base.number, sort_code=sort_code,
            variant_of=base, variant_name='Cover %s' % sort_code)


def _twelve_variants(base, language):
    """
    Give `base` 12 variants in two series, with every form of an issue
    name, and a deleted one; return the ids of the 12 in the order of the
    site: the sort name of the series, then the place in it.

    Every second one is created first, then the others, so their ids
    neither rise nor fall in that order, and the series that sorts first
    is the newer one, with the higher places: an order by an id or by the
    place alone does not pass.
    """
    series = base.series
    series.has_issue_title = True
    series.year_began_uncertain = True
    series.save()
    single = _series(series.publisher, language, 'Single Series', 2020, 1)
    single.is_singleton = True
    single.save()
    named = [dict(number=base.number, variant_name='Cover %s' % letter)
             for letter in 'CDEFG']
    rows = [
        (single, dict(number='[nn]')),
        (single, dict(number='[nn]', variant_name='Foil & Gold')),
        (single, dict(number='7')),
        (series, dict(number='3', title='A Title')),
        (series, dict(number='3', title='A Title', variant_name='B')),
        (series, dict(number='3', volume='2',
                      display_volume_with_number=True)),
        (series, dict(number='3', volume='2', volume_not_printed=True,
                      display_volume_with_number=True)),
    ] + [(series, fields) for fields in named]
    places = list(enumerate(rows))
    ids = {code: Issue.objects.create(
               series=place, variant_of=base,
               sort_code=(500 if place == single else 300) + code,
               **fields).id
           for code, (place, fields) in places[1::2] + places[::2]}
    Issue.objects.create(series=series, sort_code=400, number='3',
                         variant_of=base, variant_name='Deleted',
                         deleted=True)
    return [ids[code] for code, _ in places]


def _cover_uploads(indexer, base, *change_states):
    """Give `base` a cover upload in a change of its own for each state,
    each older than the one before; return the changes."""
    changesets = []
    for days, state in enumerate(change_states):
        changeset = Changeset.objects.create(
            indexer=indexer, state=state, change_type=CTYPES['cover'])
        upload = CoverRevision.objects.create(changeset=changeset,
                                              issue=base)
        CoverRevision.objects.filter(id=upload.id).update(
            created=timezone.now() - timedelta(days=days))
        changesets.append(changeset)
    return changesets


def _existing_variants(page):
    """Return (address, text) of each link of "Existing variants are" of
    a compare page, or None without that list."""
    content = page.content.decode(page.charset)
    _, found, rest = content.partition('Existing variants are')
    if not found:
        return None
    return [(address, unescape(text)) for address, text in re.findall(
        r'<li><a href="([^"]*)">(.*?)</a></li>',
        rest.partition('</ul>')[0])]


def _listed_uploads(page):
    """Return the address of each "Current cover upload for the base
    issue" of a compare page."""
    return re.findall(
        r'Current <a href="([^"]*)">cover upload</a> for the base issue',
        page.content.decode(page.charset))


def _statements(client, changeset):
    """Return the SQL that the compare page of a change sends, read the
    second time so that no first read of a cached table counts."""
    assert _compare(client, changeset).status_code == 200
    with CaptureQueriesContext(connection) as context:
        assert _compare(client, changeset).status_code == 200
    return [query['sql'] for query in context.captured_queries]


NOT_APPROVED = pytest.mark.parametrize(
    'state', (states.OPEN, states.PENDING, states.DISCARDED),
    ids=('open', 'pending', 'discarded'))
BOTH_WAYS = pytest.mark.parametrize(
    'add', (_new_variant, _variant_in_a_change_of_the_base),
    ids=('issue_add', 'variant_add'))


@pytest.mark.django_db
@NOT_APPROVED
@BOTH_WAYS
def test_variant_add_compare_reads_the_same_statements_for_any_count(
        client, indexer, catalog, any_language, add, state):
    """The compare of a new variant sends as many statements for a base
    with 12 variants and 5 cover uploads as for one with 2 variants and 1
    cover upload, and reads each of the two lists once."""
    small = catalog.plain
    _two_variants(small)
    _cover_uploads(indexer, small, states.PENDING)
    large = _published(indexer, catalog.base_series, number='4')
    _twelve_variants(large, any_language)
    _cover_uploads(indexer, large, states.PENDING, states.REVIEWING,
                   states.PENDING, states.OPEN, states.APPROVED)
    few = _statements(client, _in_state(
        client, indexer, add(client, small), state))
    many = _statements(client, _in_state(
        client, indexer, add(client, large), state))

    assert len(many) == len(few)
    variants = [sql for sql in many if re.search(
        r'`relation_type` = 1\b.* ORDER BY ', sql) and
        '`variant_of_id` = %d ' % large.id in sql]
    uploads = [sql for sql in many if 'FROM `oi_cover_revision`' in sql and
               '`oi_cover_revision`.`issue_id` = %d' % large.id in sql]
    assert (len(variants), len(uploads)) == (1, 1)


@pytest.mark.django_db
@NOT_APPROVED
@BOTH_WAYS
def test_variant_add_compare_names_the_existing_variants_in_order(
        client, indexer, catalog, any_language, add, state):
    """Under "Existing variants are" the compare of a new variant lists
    each variant of the base once, by its full name, in the order of the
    site; neither a deleted variant nor the also known as record of the
    base (#1179: "These records are not variant issues")."""
    ids = _twelve_variants(catalog.known, any_language)
    changeset = _in_state(client, indexer, add(client, catalog.known),
                          state)

    listed = _existing_variants(_compare(client, changeset))

    variants = [Issue.objects.get(id=variant_id) for variant_id in ids]
    assert listed == [(variant.get_absolute_url(), str(variant))
                      for variant in variants]


@pytest.mark.django_db
@NOT_APPROVED
def test_variant_add_compare_lists_the_cover_uploads_that_wait(
        client, indexer, catalog, state):
    """The compare of a new variant links the cover uploads of the base
    that wait for approval or are under review in another change, the
    newest first; no other upload, and not the one of its own change."""
    changesets = _cover_uploads(
        indexer, catalog.plain, states.PENDING, states.REVIEWING,
        states.PENDING, states.OPEN, states.DISCUSSED, states.APPROVED,
        states.DISCARDED)
    _cover_uploads(indexer, catalog.base, states.PENDING)
    changeset = _new_variant(client, catalog.plain)
    CoverRevision.objects.create(changeset=changeset, issue=catalog.plain)
    changeset = _in_state(client, indexer, changeset, state)

    listed = _listed_uploads(_compare(client, changeset))

    assert listed == [reverse('compare', kwargs={'id': upload.id})
                      for upload in changesets[:3]]


@pytest.mark.django_db
def test_variant_add_compare_of_a_base_without_variants_has_no_list(
        client, indexer, catalog):
    """The compare of the first variant of an issue has no "Existing
    variants are" and no cover upload."""
    changeset = _in_state(client, indexer, _new_variant(
        client, catalog.plain), states.PENDING)

    page = _compare(client, changeset)

    assert 'new variant' in _text(page)
    assert _existing_variants(page) is None
    assert _listed_uploads(page) == []


@pytest.mark.django_db
def test_compare_of_an_approved_variant_has_no_list(client, indexer,
                                                    catalog):
    """Once the variant is approved, its compare lists neither the other
    variants nor the cover uploads of the base."""
    _two_variants(catalog.plain)
    _cover_uploads(indexer, catalog.plain, states.PENDING)
    changeset = _in_state(client, indexer, _new_variant(
        client, catalog.plain), states.APPROVED)

    page = _compare(client, changeset)

    assert 'variant of' in _text(page)
    assert _existing_variants(page) is None
    assert _listed_uploads(page) == []


# The cover pages


@pytest.mark.django_db
def test_variant_cover_upload_page_has_no_pending_record(client, indexer,
                                                         catalog):
    """The variant cover upload page of a base whose record add is
    pending names no "pending variant add".

    #1179 "These records are not variant
    issues".
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    assert _submit(client, changeset).status_code == 302
    assert Changeset.objects.get(id=changeset.id).state == states.PENDING

    text = _text(client.get(reverse('upload_variant',
                                    kwargs={'issue_id': catalog.plain.id})))

    assert 'Upload variant cover' in text
    assert 'pending variant add' not in text


@pytest.fixture
def media_root(tmp_path):
    """Store the uploaded scans in a temporary media folder."""
    os.makedirs(tmp_path / 'img' / 'gcd' / 'new_covers' / 'tmp')
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


def _upload_cover(client, issue):
    """Upload a scan through the cover upload page of `issue`, its form
    posted as rendered; return the cover revision."""
    url = reverse('upload_cover', kwargs={'issue_id': issue.id})
    form = _form_to(client.get(url), url)
    assert form is not None, 'no cover upload form'
    scan = io.BytesIO()
    pyImage.new('RGB', (400, 600), 'white').save(scan, 'JPEG')
    data = _data(form, source='scanned myself')
    data['scan'] = SimpleUploadedFile('cover.jpg', scan.getvalue())
    client.post(url, data)
    return CoverRevision.objects.get(issue=issue)


@pytest.mark.django_db
def test_cover_upload_compare_does_not_list_the_record(client, indexer,
                                                       catalog,
                                                       media_root):
    """The compare of a pending cover upload for a base with an
    approved record does not list the record among the variants.

    #1179 "These records are not variant
    issues".
    """
    revision = _upload_cover(client, catalog.known)
    assert revision.changeset.state in states.ACTIVE

    page = _compare(client, revision.changeset)
    content = page.content.decode(page.charset)

    assert reverse('show_issue',
                   kwargs={'issue_id': catalog.record.id}) not in content
    assert 'Existing variant' not in _text(page)


# The record takes no sequence


@pytest.mark.django_db
def test_changeset_page_offers_no_move_of_a_sequence_to_the_record(
        client, indexer, catalog):
    """In a change that adds a record to a base with one sequence, the
    changeset page offers no "Move To Other Issue" for that sequence:
    the only other issue of the change is the record.

    #1179: "cover, sequences and issue data are shown from the indexed
    issue"; a record is never a variant.
    """
    changeset = _page_reserve(client, catalog.base)
    story = changeset.storyrevisions.get()
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')

    response = _edit_page(client, changeset)

    url = reverse('move_story_revision', kwargs={'id': story.id})
    assert _form_to(response, url) is None
    assert 'Move To Other Issue' not in _text(response)


# The base issue of a change that adds a record keeps its checks


def _base_story_revision(changeset, catalog):
    """Return the revision of the cover sequence of Test Series #1 in
    `changeset`, as its Edit on the changeset page opens it."""
    return changeset.storyrevisions.get(story=catalog.story)


@pytest.mark.django_db
@pytest.mark.parametrize('with_record', (False, True))
def test_submit_checks_the_page_count_of_the_base(client, indexer, catalog,
                                                  with_record):
    """Submit Changes For Approval refuses sequences longer than the
    issue, also when the change adds a record of the issue.

    Test Series #1 has 32 pages; its cover sequence gets 40 pages. Beta
    refuses the submission of an issue change with "Sum of the page
    count of all sequences is 40, which exceeds the issue page count of
    32." The record adds no sequences and no page count (#1179: "Its
    other fields stay empty: cover, sequences and issue data are shown
    from the indexed issue"), so the issue keeps this check.
    """
    changeset = _page_reserve(client, catalog.base)
    if with_record:
        changeset = _add_record(client, changeset, catalog.second,
                                catalog.numbers['13'], '33')
    story = _base_story_revision(changeset, catalog)
    story.page_count = 40
    story.page_count_uncertain = False
    story.save()

    response = _submit(client, changeset)

    assert 'which exceeds the issue page count of 32' in _text(response)
    assert Changeset.objects.get(id=changeset.id).state == states.OPEN


@pytest.mark.django_db
@pytest.mark.parametrize('with_record', (False, True))
def test_submit_checks_a_page_count_made_certain(client, indexer, catalog,
                                                 with_record):
    """Submit Changes For Approval refuses sequences longer than the
    issue when only the "uncertain" box of their page count is cleared,
    also when the change adds a record of the issue.

    Test Series #1 has 32 pages; its cover sequence has 40 pages,
    marked uncertain. The indexer clears that box only. Beta counts a
    change of the box as a page count change and refuses the submission
    with "Sum of the page count of all sequences is 40, which exceeds
    the issue page count of 32." The record adds no page count (#1179:
    "Its other fields stay empty: cover, sequences and issue data are
    shown from the indexed issue"), so the issue keeps this check.
    """
    # the approved sequence and its approved revision: 40 pages, uncertain
    Story.objects.filter(id=catalog.story.id).update(
        page_count=40, page_count_uncertain=True)
    StoryRevision.objects.filter(story=catalog.story).update(
        page_count=40, page_count_uncertain=True)
    changeset = _page_reserve(client, catalog.base)
    if with_record:
        changeset = _add_record(client, changeset, catalog.second,
                                catalog.numbers['13'], '33')
    story = _base_story_revision(changeset, catalog)
    assert (story.page_count, story.page_count_uncertain) == (40, True)
    story.page_count_uncertain = False
    story.save()

    response = _submit(client, changeset)

    assert 'which exceeds the issue page count of 32' in _text(response)
    assert Changeset.objects.get(id=changeset.id).state == states.OPEN


@pytest.mark.django_db
def test_compare_shows_a_sequence_change_of_the_base(client, indexer,
                                                     catalog):
    """The compare page of a change that adds a record shows a changed
    sequence of the issue, also when no issue field changed.

    Test Series #1 gets the record Second Series #33, and the title of
    its cover sequence changes from "Front Cover" to "Back Cover". The
    approver approves the sequence change with the record, so the
    compare page shows it; the issue fields, which are unchanged, still
    read "There are no changes to this issue."
    """
    changeset = _page_reserve(client, catalog.base)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    story = _base_story_revision(changeset, catalog)
    story.title = 'Back Cover'
    story.save()

    text = _text(_compare(client, changeset))

    assert 'Back Cover' in text
    assert 'There are no changes to this issue.' in text
