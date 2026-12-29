"""The import table of the change page of an issue.

Sources: #1179: "cover, sequences and issue data are shown from the
indexed issue" and "The record holds only the second series, the number
printed for it and its place in that series"; the comment of
add_variant_to_issue_revision, which adds the variant to the open edit of
its base. The file goes to the reserved issue, thus the table stays when
an "also known as" record or a variant joins the change, and the file
never goes to that new record or variant.

Every page is reached from a rendered page and every file is sent with
the form that the change page shows.
"""

import csv
import io
import json

import pytest
import yaml
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision, StoryRevision
from apps.oi.tests.test_also_known_as_change_guards import (
    _approved_variant)
from apps.oi.tests.test_also_known_as_change_pages import (
    _add_record, _add_variant, _base_revision, _new_variant,
    _page_reserve, catalog, indexer)
from apps.oi.tests.test_also_known_as_editing import (
    _data, _edit_page, _forms)

# the fixtures of the shared file, which pytest finds by these names
__all__ = ['catalog', 'indexer']

FORMATS = ('TSV', 'CSV', 'JSON', 'YAML')
SEQUENCE = {'title': 'Imported Story', 'type': 'comic story',
            'page_count': '8', 'script': 'None', 'pencils': 'None',
            'inks': 'None', 'colors': 'None', 'letters': 'None',
            'editing': 'None', 'feature': ''}
SEQUENCE_COLUMNS = ('title', 'type', 'feature', 'page_count', 'script',
                    'pencils', 'inks', 'colors', 'letters', 'editing')


def _with_record(client, changeset, catalog, issue):
    """Add the "also known as" record #33 of the reserved issue in Second
    Series; return the changeset."""
    return _add_record(client, changeset, catalog.second,
                       catalog.numbers['13'], '33')


def _with_variant(client, changeset, catalog, issue):
    """Add the variant "Cover B" of the reserved issue; return the
    changeset."""
    return _add_variant(client, changeset, issue)


ADDED = pytest.mark.parametrize('add', (_with_record, _with_variant),
                                ids=('record', 'variant'))


def _import_forms(client, changeset):
    """Return the forms of the import table as {kind: form}, where kind is
    "Issue" or "Sequences"; no kind is on the page two times."""
    found = {}
    for form in _forms(_edit_page(client, changeset)):
        for kind in ('Issue', 'Sequences'):
            if any(value.startswith('Import %s (' % kind)
                   for _, value in form['submits']):
                assert kind not in found, 'two forms Import %s' % kind
                found[kind] = form
    return found


def _import_urls(client, changeset):
    """Return the addresses of the import table as {kind: address}."""
    return {kind: form['action']
            for kind, form in _import_forms(client, changeset).items()}


def _urls(changeset, issue, *kinds):
    """Return the addresses that import `kinds` into `issue`."""
    names = {'Issue': 'import_issue', 'Sequences': 'import_stories'}
    return {kind: reverse(names[kind], kwargs={
        'issue_id': issue.id, 'changeset_id': changeset.id})
        for kind in kinds}


def _file(file_format, number=None):
    """Return a file in the format with one sequence and, when `number`
    is given, the issue line that sets price and publication date."""
    if file_format in ('JSON', 'YAML'):
        content = {'story_set': [SEQUENCE]}
        if number:
            content.update(number=number, price='9.95 USD',
                           publication_date='June 2026', page_count='48')
        dump = json.dumps if file_format == 'JSON' else yaml.safe_dump
        return dump(content)
    lines = [[SEQUENCE[name] for name in SEQUENCE_COLUMNS]]
    if number:
        lines.insert(0, [number, '', '', '', 'June 2026', '', '',
                         '9.95 USD', '48', ''])
    output = io.StringIO()
    csv.writer(output, delimiter=',' if file_format == 'CSV' else '\t',
               lineterminator='\n').writerows(lines)
    return output.getvalue()


def _import(client, changeset, kind, file_format, number=None):
    """Choose a file in the import table of the change page and click the
    button of its format."""
    form = _import_forms(client, changeset).get(kind)
    assert form is not None, 'no Import %s on the change page' % kind
    button = next(submit for submit in form['submits']
                  if submit[1] == 'Import %s (%s)' % (kind, file_format))
    data = _data(form, submit=button)
    data['flatfile'] = SimpleUploadedFile(
        'upload', _file(file_format, number).encode())
    response = client.post(form['action'], data)
    assert response.status_code == 302
    assert response.url == reverse('edit', kwargs={'id': changeset.id})


def _values(revision):
    """Return the stored fields of an issue revision, read again."""
    return IssueRevision.objects.filter(id=revision.id).values().get()


def _reserve_two(client, first, second):
    """Confirm Edit With Another Issue for the two issues; return their
    changeset."""
    response = client.post(reverse('reserve_two_issues', kwargs={
        'issue_one_id': first.id, 'issue_two_id': second.id}))
    assert response.status_code == 302
    changeset = Changeset.objects.get(issuerevisions__issue=first,
                                      change_type=CTYPES['two_issues'])
    assert changeset.issuerevisions.count() == 2
    return changeset


def _page_reserve_record(client, record):
    """Reserve the record itself, as its Edit does; return its change."""
    response = client.post(reverse('reserve_revision', kwargs={
        'model_name': 'issue', 'id': record.id}))
    assert response.status_code == 302
    return Changeset.objects.get(issuerevisions__issue=record,
                                 change_type=CTYPES['issue'])


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@ADDED
def test_import_issue_after_an_added_issue_fills_the_reserved_issue(
        client, indexer, catalog, add, file_format):
    """Reserve #2, which has no sequences, add the record or the variant,
    then import: #2 gets the data and the sequence, and the added record
    or variant keeps every field."""
    issue = catalog.plain
    changeset = add(client, _page_reserve(client, issue), catalog, issue)
    added = changeset.issuerevisions.get(issue=None)
    before = _values(added)

    _import(client, changeset, 'Issue', file_format, number='2')

    base = _base_revision(changeset, issue)
    assert (base.number, base.price, base.publication_date,
            base.page_count) == ('2', '9.95 USD', 'June 2026', 48)
    story = StoryRevision.objects.get(changeset=changeset)
    assert (story.title, story.issue) == ('Imported Story', issue)
    assert _values(added) == before


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@ADDED
def test_import_sequences_after_an_added_issue_go_to_the_reserved_issue(
        client, indexer, catalog, add, file_format):
    """Reserve #1, which has a cover sequence, add the record or the
    variant, then import a sequence: it follows the cover sequence of #1."""
    issue = catalog.base
    changeset = add(client, _page_reserve(client, issue), catalog, issue)

    _import(client, changeset, 'Sequences', file_format)

    stories = StoryRevision.objects.filter(changeset=changeset).order_by(
        'sequence_number')
    assert [(story.title, story.sequence_number, story.issue)
            for story in stories] == [('Front Cover', 0, issue),
                                      ('Imported Story', 1, issue)]


@pytest.mark.django_db
@ADDED
def test_an_added_issue_changes_no_import_form(client, indexer, catalog,
                                               add):
    """The page offers the same import forms before and after the record
    or the variant: both for #2, and only Import Sequences for #1, which
    has a sequence."""
    for issue, kinds in ((catalog.plain, ('Issue', 'Sequences')),
                         (catalog.base, ('Sequences',))):
        changeset = _page_reserve(client, issue)
        wanted = _urls(changeset, issue, *kinds)
        assert _import_urls(client, changeset) == wanted

        if add is _with_record:
            number = '%s0' % issue.number
            changeset = _add_record(client, changeset, catalog.second,
                                    catalog.numbers['13'], number)
        else:
            changeset = add(client, changeset, catalog, issue)

        assert changeset.change_type == CTYPES['variant_add']
        assert _import_urls(client, changeset) == wanted


@pytest.mark.django_db
def test_a_change_of_a_variant_and_its_base_imports_into_the_base(
        client, indexer, catalog):
    """A variant reserved with its base: the table is there, for the
    base, as in the change that adds the variant."""
    issue = catalog.plain
    variant = _approved_variant(indexer, issue, 'Cover B')

    changeset = _reserve_two(client, variant, issue)

    assert _import_urls(client, changeset) == _urls(
        changeset, issue, 'Issue', 'Sequences')


@pytest.mark.django_db
def test_a_change_of_two_issues_keeps_one_import_table(client, indexer,
                                                       catalog):
    """Two issues with no variant link: one table, for the issue on which
    Edit With Another Issue was clicked, as before."""
    changeset = _reserve_two(client, catalog.plain, catalog.known)

    assert _import_urls(client, changeset) == _urls(
        changeset, catalog.plain, 'Issue', 'Sequences')


@pytest.mark.django_db
def test_a_change_without_an_indexed_issue_has_no_import_table(
        client, indexer, catalog):
    """No import into an "also known as" record or a variant alone in its
    change, reserved or new, nor into an issue that is not approved."""
    record = _page_reserve_record(client, catalog.record)
    assert _import_urls(client, record) == {}

    variant = _approved_variant(indexer, catalog.plain, 'Cover B')
    assert _import_urls(client, _page_reserve(client, variant)) == {}

    assert _import_urls(client, _new_variant(client, catalog.base)) == {}

    new = Changeset.objects.create(indexer=indexer, state=states.OPEN,
                                   change_type=CTYPES['issue_add'])
    IssueRevision.objects.create(changeset=new, series=catalog.second,
                                 number='36', after=catalog.numbers['35'])
    assert _import_urls(client, new) == {}
