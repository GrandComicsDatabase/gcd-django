"""Guards of the change pages of an "also known as" record.

Sources: #1179: the record holds "only the second series, the number
printed for it and its place in that series"; "These records are not
variant issues"; "the change goes through the editing queue like any
issue change". These pages already treat the record right and must
stay so: the compare table of a record, Submit Changes For Approval,
the base form and preview in a change that adds a record, the
preview of a new issue, Cancel of the add form, the heading of a
moved sequence and the pending variant adds of a cover compare.

Every page is reached from a rendered page and every form is posted as
the page renders it, as in test_also_known_as_change_pages.py, whose
helpers these tests share.
"""

from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from django.urls import reverse

from apps.gcd.models import Issue, StoryType
from apps.gcd.tests.test_also_known_as_pages import _read
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision
from apps.oi.tests.test_also_known_as_change_pages import (
    TYPED, _add_record, _add_variant, _approved_record, _base_revision,
    _compare, _comparison_tables, _field_names, _page_reserve,
    _published, _remove_new_variant, _save_variant_name, _submit, _text,
    _upload_cover, catalog, indexer, media_root)
from apps.oi.tests.test_also_known_as_editing import (
    _data, _edit_page, _forms, _open_add_form, _record_form, _series)
from apps.oi.tests.test_also_known_as_review_pages import (
    _edit_number, _form_to)

# the fixtures of the shared file, which pytest finds by these names
__all__ = ['catalog', 'indexer', 'media_root']

ALSO_KNOWN_AS = 2
MOVED_HEADING = 'The above sequence was moved from the following issue.'
VOLUME_ROWS = ['Volume', 'Display Volume With Number']


@pytest.fixture
def volumes(catalog, any_indexer):
    """Volume Series, with volumes, holding v2#50 and v2#51; Test
    Series #4 with its approved record "52" there, after v2#51."""
    series = _series(catalog.base_series.publisher,
                     catalog.base_series.language, 'Volume Series', 1997,
                     2)
    series.has_volume = True
    series.save()
    issues = [Issue.objects.create(
        series=series, number=number, sort_code=sort_code, volume='2',
        display_volume_with_number=True)
        for sort_code, number in ((50, '50'), (51, '51'))]
    known = _published(any_indexer, catalog.base_series, number='4')
    record = _approved_record(any_indexer, known, series, '52', issues[1])
    return SimpleNamespace(series=series, last=issues[1], known=known,
                           record=record)


def _record_add(client, catalog, series, after):
    """Add a record of Test Series #2 in `series` through the pages and
    submit it as rendered; return the changeset."""
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, series, after, '33')
    assert _submit(client, changeset).status_code == 302
    return changeset


# The row names of the record's compare table


@pytest.mark.django_db
@pytest.mark.parametrize('with_volumes', (False, True),
                         ids=('no_volumes', 'volumes'))
def test_compare_of_an_added_record_lists_its_fields(client, indexer,
                                                     catalog, volumes,
                                                     with_volumes):
    """The compare table of a pending added record has the rows
    "Add Issue After" and "Number", in a series with volumes also
    "Volume" and "Display Volume With Number", and no other field.

    #1179 "The record holds only the second
    series, the number printed for it and its place".
    """
    if with_volumes:
        changeset = _record_add(client, catalog, volumes.series,
                                volumes.last)
    else:
        changeset = _record_add(client, catalog, catalog.second,
                                catalog.numbers['13'])

    table = _comparison_tables(_compare(client, changeset))[0]

    expected = ['Add Issue After', 'Number']
    if with_volumes:
        expected += VOLUME_ROWS
    assert _field_names(table) == expected


@pytest.mark.django_db
@pytest.mark.parametrize('with_volumes', (False, True),
                         ids=('no_volumes', 'volumes'))
def test_compare_of_a_record_number_edit_lists_its_fields(client, indexer,
                                                          catalog, volumes,
                                                          with_volumes):
    """The compare table of an edit of a record's number has the row
    "Number", in a series with volumes also the two volume rows, and no
    other field."""
    pair = volumes if with_volumes else catalog
    changeset = _edit_number(client, SimpleNamespace(
        base=pair.known, record=pair.record), '34A')
    assert _submit(client, changeset).status_code == 302

    table = _comparison_tables(_compare(client, changeset))[0]

    expected = ['Number']
    if with_volumes:
        expected += VOLUME_ROWS
    assert _field_names(table) == expected


# Submit Changes For Approval


@pytest.mark.django_db
@pytest.mark.parametrize('change', ('add', 'edit'))
def test_record_change_is_submitted_through_the_page(client, indexer,
                                                     catalog, change):
    """Submit Changes For Approval, posted as rendered, sends an
    added record and an edited record into the queue.

    #1179: "the change goes through the editing queue like any issue
    change".
    """
    if change == 'add':
        changeset = _page_reserve(client, catalog.plain)
        changeset = _add_record(client, changeset, catalog.second,
                                catalog.numbers['13'], '33')
    else:
        changeset = _edit_number(client, SimpleNamespace(
            base=catalog.known, record=catalog.record), '34A')

    response = _submit(client, changeset)

    assert response.status_code == 302
    assert Changeset.objects.get(id=changeset.id).state == states.PENDING


# The base form in a change that adds a record


def _issue_form(client, changeset, revision):
    """Click Edit Issue Fields of `revision`; return its rendered form."""
    edit_url = reverse('edit_revision',
                       kwargs={'model_name': 'issue', 'id': revision.id})
    button = _form_to(_edit_page(client, changeset), edit_url)
    assert button is not None, 'no Edit Issue Fields'
    form = _form_to(client.get(edit_url, _data(button)),
                    reverse('process_revision',
                            kwargs={'model_name': 'issue',
                                    'id': revision.id}))
    assert form is not None
    return form


def _names(form):
    """Return the names of the fields and menus of a form."""
    return {name for name, _ in form['fields']} | set(form['selects'])


@pytest.mark.django_db
def test_base_form_of_a_record_add_asks_no_variant_name(client, indexer,
                                                        catalog):
    """In a change that adds a record, the base's issue form has no
    "Variant name"; once new notes of the base are saved, the compare
    has no "Variant Name" row.

    #1179 "These records are not variant
    issues".
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    revision = _base_revision(changeset, catalog.plain)

    form = _issue_form(client, changeset, revision)
    assert 'variant_name' not in _names(form)
    response = client.post(form['action'], _data(
        form, submit=('save_return', ''), notes='Notes of the base.'))
    assert response.status_code == 302
    assert IssueRevision.objects.get(id=revision.id).notes == \
        'Notes of the base.'

    tables = _comparison_tables(_compare(client, changeset))

    names = [name for table in tables for name in _field_names(table)]
    assert 'Notes' in names
    assert 'Variant Name' not in names


@pytest.mark.django_db
def test_base_form_of_a_variant_add_asks_the_variant_name(client, indexer,
                                                          catalog):
    """In a change that adds a variant, the base's issue form has
    "Variant name": the other side of the same rule."""
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_variant(client, changeset, catalog.plain)
    revision = _base_revision(changeset, catalog.plain)

    assert 'variant_name' in _names(_issue_form(client, changeset,
                                                revision))


# The preview of the base


@pytest.mark.django_db
def test_base_preview_in_a_record_add_has_no_variant(client, indexer,
                                                     catalog):
    """In a change that adds a record, the Preview link of the base
    on the changeset page shows no variant of it.

    #1179 "These records are not variant
    issues" (no "This issue has 1 variant").
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    url = reverse('preview_revision',
                  kwargs={'model_name': 'issue',
                          'id': _base_revision(changeset,
                                               catalog.plain).id})
    links = [href for href, label in _read(_edit_page(client,
                                                      changeset)).links
             if href == url]
    assert links, 'no Preview link of the base'

    text = _text(client.get(links[0]))

    assert 'Test Series' in text
    # the list of variants is printed only under this sentence
    assert 'This issue has' not in text


# The preview of a newly added issue


@pytest.mark.django_db
def test_preview_of_a_newly_added_issue(client, indexer, catalog):
    """An issue added with Add Issues, Add single, and its form
    posted as rendered: the Preview link of its compare page answers 200
    and shows the typed number; a newly added issue has no variants."""
    series_page = _read(client.get(catalog.base_series.get_absolute_url()))
    add_issues = reverse('add_issues',
                         kwargs={'series_id': catalog.base_series.id})
    assert add_issues in [href for href, _ in series_page.links]
    add_issue = reverse('add_issue',
                        kwargs={'series_id': catalog.base_series.id})
    single = _form_to(client.get(add_issues), add_issue)
    assert single is not None, 'no Add single'
    form = next(form for form in _forms(client.get(add_issue,
                                                   _data(single)))
                if form['action'] == add_issue)
    submit = next(s for s in form['submits'] if s[0] == 'add')

    response = client.post(add_issue, _data(
        form, submit=submit, number='4077', no_title='on',
        no_volume='on', no_isbn='on', no_rating='on', no_brand='on',
        no_indicia_frequency='on', no_barcode='on',
        publication_date='June 2026', key_date='2026-06-00',
        page_count='32'))

    assert response.status_code == 302
    revision = IssueRevision.objects.get(number='4077')
    url = reverse('preview_revision',
                  kwargs={'model_name': 'issue', 'id': revision.id})
    compare = _read(_compare(client, revision.changeset))
    assert url in [href for href, _ in compare.links]
    preview = client.get(url)
    assert preview.status_code == 200
    assert '4077' in _text(preview)


# Cancel of the add form


@pytest.mark.django_db
def test_cancel_of_the_record_form_adds_nothing(client, indexer, catalog):
    """Cancel on the Add Also Known As form, pressed as rendered,
    goes back to the changeset page and adds no record (the Cancel of
    templates/oi/edit/add_frame.html)."""
    changeset = _page_reserve(client, catalog.plain)
    form = _record_form(_open_add_form(client, changeset, catalog.second))
    assert form is not None, 'no form with "after" and "number"'
    cancel = next(s for s in form['submits'] if s[0] == 'cancel')

    response = client.post(form['action'], _data(form, submit=cancel))

    assert response.status_code == 302
    assert urlsplit(response['Location']).path == reverse(
        'edit', kwargs={'id': changeset.id})
    assert not IssueRevision.objects.filter(
        changeset=changeset, relation_type=ALSO_KNOWN_AS).exists()
    assert Changeset.objects.get(id=changeset.id).change_type == \
        CTYPES['issue']


# A moved sequence keeps its heading


@pytest.mark.django_db
def test_moved_cover_sequence_keeps_the_moved_heading(client, indexer,
                                                      catalog):
    """A variant added in the edit of its base, then the base's
    cover sequence moved to it with Move To Other Issue: the compare
    says "The above sequence was moved from the following issue.": the
    heading stays where a moved sequence is above it."""
    changeset = _page_reserve(client, catalog.base)
    story = changeset.storyrevisions.get()
    changeset = _add_variant(client, changeset, catalog.base)
    url = reverse('move_story_revision', kwargs={'id': story.id})
    move = _form_to(_edit_page(client, changeset), url)
    assert move is not None, 'no Move To Other Issue'
    button = next(s for s in move['submits']
                  if s[1] == 'Move To Other Issue')

    response = client.post(url, _data(move, submit=button))

    assert response.status_code == 302
    variant = changeset.issuerevisions.get(issue=None)
    assert [s.id for s in variant.ordered_story_revisions()] == [story.id]
    assert MOVED_HEADING in _text(_compare(client, changeset))


@pytest.mark.django_db
def test_new_cover_sequence_of_a_variant_has_no_moved_heading(
        client, indexer, catalog):
    """A variant added in the edit of its base, then Add Sequence on it:
    its first sequence is new, the base keeps its own, so the compare
    does not say that a sequence was moved."""
    changeset = _page_reserve(client, catalog.base)
    changeset = _add_variant(client, changeset, catalog.base)
    variant = changeset.issuerevisions.get(issue=None)
    url = reverse('add_story', kwargs={'issue_revision_id': variant.id,
                                       'changeset_id': changeset.id})
    add = _form_to(_edit_page(client, changeset), url)
    assert add is not None, 'no Add Sequence'
    button = next(s for s in add['submits'] if s[1] == 'Add Sequence')
    form = _form_to(client.get(url, _data(add, submit=button)), url)
    save = next(s for s in form['submits']
                if not (s[0] or '').startswith('cancel'))

    response = client.post(url, _data(
        form, submit=save, type=StoryType.objects.get(name='cover').id,
        title='New Cover', page_count='1', pencils='Penciller',
        inks='Inker', no_script='on', no_colors='on', no_letters='on',
        no_editing='on'))

    assert response.status_code == 302
    assert variant.ordered_story_revisions().get().added
    text = _text(_compare(client, changeset))
    assert 'new variant' in text
    assert MOVED_HEADING not in text


# A base with a variant keeps its variant name


@pytest.mark.django_db
def test_remove_new_variant_keeps_the_name_with_a_variant(client, indexer,
                                                          catalog):
    """A base with an approved record and a variant
    keeps the variant name typed on it after Remove New Variant.

    As beta's
    test_base_variant_name_kept_with_other_variants.
    """
    Issue.objects.create(series=catalog.base_series, number='3',
                         sort_code=50, variant_of=catalog.known,
                         variant_name='Cover A')
    changeset = _page_reserve(client, catalog.known)
    changeset = _add_variant(client, changeset, catalog.known)
    base_revision = _base_revision(changeset, catalog.known)
    _save_variant_name(client, changeset, base_revision, TYPED)

    _remove_new_variant(client, changeset)

    assert Changeset.objects.get(id=changeset.id).change_type == \
        CTYPES['issue']
    assert IssueRevision.objects.get(id=base_revision.id).variant_name == \
        TYPED


# A pending variant add is still named


@pytest.mark.django_db
def test_variant_cover_upload_page_names_a_pending_variant(client,
                                                           indexer,
                                                           catalog):
    """The variant cover upload page of a base whose variant add is
    pending names the "pending variant add"."""
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_variant(client, changeset, catalog.plain)
    assert _submit(client, changeset).status_code == 302
    assert Changeset.objects.get(id=changeset.id).state == states.PENDING

    text = _text(client.get(reverse('upload_variant',
                                    kwargs={'issue_id': catalog.plain.id})))

    assert 'pending variant add' in text


# The pending variant adds of the cover compare


@pytest.mark.django_db
@pytest.mark.parametrize('pending', ('record', 'variant'))
def test_cover_compare_names_only_pending_variant_adds(client, indexer,
                                                       catalog, media_root,
                                                       pending):
    """The compare of a pending cover upload of an issue lists a pending
    variant add of that issue under "pending variant add", and never a
    pending "also known as" record add.

    #1179 "These records are not variant issues". The compare is
    reached by Zoom / Compare of the page shown after the upload.
    """
    cover = _upload_cover(client, catalog.plain)
    changeset = _page_reserve(client, catalog.plain)
    if pending == 'record':
        changeset = _add_record(client, changeset, catalog.second,
                                catalog.numbers['13'], '33')
    else:
        changeset = _add_variant(client, changeset, catalog.plain)
    assert _submit(client, changeset).status_code == 302
    assert Changeset.objects.get(id=changeset.id).state == states.PENDING
    compare_url = reverse('compare', kwargs={'id': cover.changeset.id})
    complete = _read(client.get(reverse('upload_cover_complete',
                                        kwargs={'revision_id': cover.id})))
    assert compare_url in [href for href, _ in complete.links]

    page = _read(client.get(compare_url))

    listed = reverse('compare', kwargs={'id': changeset.id}) in \
        [href for href, _ in page.links]
    assert listed == (pending == 'variant')
    assert ('pending variant add' in page.text) == (pending == 'variant')
