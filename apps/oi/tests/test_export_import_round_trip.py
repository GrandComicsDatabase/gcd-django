import csv
import json

import pytest
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.gcd.models import (BrandUse, IndiciaPrinter, IndiciaPublisher, Issue,
                             Story)
from apps.oi.models import CTYPES, IssueRevision

FORMATS = ('tsv', 'csv')
EXPORTS = {'tsv': 'export_issue', 'csv': 'export_issue_csv'}
REVISION_EXPORTS = {'tsv': 'export_issue_revision',
                    'csv': 'export_issue_revision_csv'}
BOTH = pytest.mark.parametrize('file_format', FORMATS)

pytestmark = pytest.mark.django_db


@pytest.fixture
def revision(client, any_indexer, any_added_issue, any_editing_changeset):
    """The issue in a change of the user, in a series with printers."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    any_added_issue.series.has_indicia_printer = True
    any_added_issue.series.save()
    # the import finds only the brands which the publisher uses, by their
    # name without spaces around it
    brand = any_added_issue.brand_emblem.get()
    brand.name = brand.name.strip()
    brand.save()
    BrandUse.objects.create(publisher=any_added_issue.series.publisher,
                            emblem=brand, year_began=1939)
    any_editing_changeset.change_type = CTYPES['issue']
    any_editing_changeset.save()
    return IssueRevision.clone(data_object=any_added_issue,
                               changeset=any_editing_changeset)


@pytest.fixture
def printers(any_country, any_added_printer):
    """Two printers, with characters that a page has to escape."""
    return [IndiciaPrinter.objects.create(
              name=name, parent=any_added_printer, country=any_country)
            for name in ("Test & Sons", "Printer's Test")]


@pytest.fixture
def publisher(revision, any_country):
    """An indicia publisher of the series, one which a page has to escape."""
    return IndiciaPublisher.objects.create(
      name="Test & Sons' Press", country=any_country,
      parent=revision.series.publisher)


def _export(client, url_name, issue_id):
    """Download the file of an issue or of a change of it."""
    response = client.get(reverse(url_name, kwargs={'issue_id': issue_id}))
    assert response.status_code == 200
    return response.content


def _rows(content, file_format):
    """The lines of an exported file, each a list of its values."""
    return list(csv.reader(content.decode().splitlines(),
                           'excel' if file_format == 'csv' else 'excel-tab'))


def _import(client, revision, content, file_format, url_name='import_issue'):
    """Upload a file to the change, return the revision as it is then."""
    response = client.post(
      reverse(url_name, kwargs={'issue_id': revision.issue_id,
                                'changeset_id': revision.changeset_id}),
      {'flatfile': SimpleUploadedFile('upload', content),
       file_format: '1'})
    # a refused file leads to a page with the reason
    page = client.get(response.url).content.decode()
    assert response.url == reverse(
      'edit', kwargs={'id': revision.changeset_id}), page
    return IssueRevision.objects.get(id=revision.id)


def _names(revision):
    """The names of the printers of the revision, sorted."""
    return sorted(revision.indicia_printer.values_list('name', flat=True))


@BOTH
@pytest.mark.parametrize('not_printed', (True, False))
@pytest.mark.parametrize('number', (0, 1, 2))
def test_the_printers_of_an_issue_come_back(client, revision, printers,
                                            number, not_printed, file_format):
    """Names and mark of the printers survive a download and an import."""
    issue = revision.issue
    issue.indicia_printer.set(printers[:number])
    Issue.objects.filter(id=issue.id).update(
      indicia_printer_not_printed=not_printed)
    content = _export(client, EXPORTS[file_format], issue.id)
    revision.indicia_printer.set(printers[number:])
    revision.indicia_printer_not_printed = not not_printed
    revision.save()

    imported = _import(client, revision, content, file_format)

    assert imported.indicia_printer_not_printed is not_printed
    assert _names(imported) == sorted(p.name for p in printers[:number])


@BOTH
def test_the_printers_of_a_change_come_back(client, revision, printers,
                                            file_format):
    """The file of a change brings back its printers and their mark."""
    revision.indicia_printer.set(printers)
    revision.indicia_printer_not_printed = True
    revision.save()
    content = _export(client, REVISION_EXPORTS[file_format], revision.id)
    revision.indicia_printer.clear()
    revision.indicia_printer_not_printed = False
    revision.save()

    imported = _import(client, revision, content, file_format)

    assert imported.indicia_printer_not_printed is True
    assert _names(imported) == sorted(p.name for p in printers)


@pytest.mark.parametrize('text, names, not_printed', (
  (' [not printed on item]', [], True),
  ('Test Printer [not printed on item]', ['Test Printer'], True),
  ('None', [], True),
  ('', [], False),
  ('Test Printer', ['Test Printer'], False)))
def test_a_file_exported_before_is_read(
  client, revision, any_country, any_added_printer, text, names, not_printed):
    """Each form of the printer column in older files is read."""
    IndiciaPrinter.objects.create(name='Test Printer', country=any_country,
                                  parent=any_added_printer)
    revision.indicia_printer.clear()
    revision.indicia_printer_not_printed = not not_printed
    revision.save()
    line = ['7'] + 14 * [''] + [text] + 3 * ['']

    imported = _import(client, revision, '\t'.join(line).encode(), 'tsv')

    assert imported.number == '7'
    assert imported.indicia_printer_not_printed is not_printed
    assert _names(imported) == names


@BOTH
@pytest.mark.parametrize('no_value', (True, False))
@pytest.mark.parametrize('field', ('indicia_frequency', 'isbn', 'barcode',
                                   'title', 'rating', 'editing'))
def test_an_empty_value_of_an_issue_keeps_its_box(client, revision, field,
                                                  no_value, file_format):
    """An empty field sets its no_-field only if it was set before."""
    Issue.objects.filter(id=revision.issue_id).update(
      **{field: '', 'no_' + field: no_value})
    content = _export(client, EXPORTS[file_format], revision.issue_id)
    setattr(revision, field, 'Other')
    setattr(revision, 'no_' + field, not no_value)
    revision.save()

    imported = _import(client, revision, content, file_format)

    assert getattr(imported, field) == ''
    assert getattr(imported, 'no_' + field) is no_value


@BOTH
@pytest.mark.parametrize('no_value', (True, False))
def test_a_missing_brand_and_publisher_keep_their_box(client, revision,
                                                      no_value, file_format):
    """Without brand and publisher, only their boxes are read."""
    issue = revision.issue
    issue.brand_emblem.clear()
    Issue.objects.filter(id=issue.id).update(
      no_brand=no_value, indicia_publisher=None,
      indicia_pub_not_printed=no_value)
    content = _export(client, EXPORTS[file_format], issue.id)
    revision.no_brand = not no_value
    revision.indicia_pub_not_printed = not no_value
    revision.save()

    imported = _import(client, revision, content, file_format)

    assert not imported.brand_emblem.exists()
    assert imported.no_brand is no_value
    assert imported.indicia_publisher is None
    assert imported.indicia_pub_not_printed is no_value


@BOTH
@pytest.mark.parametrize('uncertain', (True, False))
def test_uncertain_values_of_an_issue_come_back(client, revision, uncertain,
                                                file_format):
    """Page count and on-sale date keep their uncertainty."""
    Issue.objects.filter(id=revision.issue_id).update(
      page_count=36, page_count_uncertain=uncertain,
      on_sale_date='1946-11-23', on_sale_date_uncertain=uncertain)
    content = _export(client, EXPORTS[file_format], revision.issue_id)
    revision.page_count_uncertain = not uncertain
    revision.on_sale_date_uncertain = not uncertain
    revision.save()

    imported = _import(client, revision, content, file_format)

    assert imported.page_count == 36
    assert imported.page_count_uncertain is uncertain
    assert imported.on_sale_date_uncertain is uncertain


@BOTH
@pytest.mark.parametrize('no_value', (True, False))
def test_an_empty_credit_of_a_sequence_keeps_its_box(
  client, revision, any_added_story, no_value, file_format):
    """An empty credit sets its no_-field only if it was set before."""
    # an empty editing of a sequence is always read as no editing
    fields = ('script', 'pencils', 'inks', 'colors', 'letters')
    values = dict.fromkeys(fields, '')
    values.update(('no_' + field, no_value) for field in fields)
    Story.objects.filter(id=any_added_story.id).update(**values)
    content = _export(client, EXPORTS[file_format], revision.issue_id)

    _import(client, revision, content, file_format)

    story = revision.changeset.storyrevisions.get()
    assert {name: getattr(story, name) for name in values} == values


@BOTH
def test_a_credit_comes_back_as_it_was_typed(client, revision,
                                             any_added_story, file_format):
    """Characters that a page has to escape are plain in the file."""
    credit = "Test O'Person & Co. <studio>"
    Issue.objects.filter(id=revision.issue_id).update(
      editing=credit, no_editing=False)
    Story.objects.filter(id=any_added_story.id).update(script=credit)
    content = _export(client, EXPORTS[file_format], revision.issue_id)

    imported = _import(client, revision, content, file_format)

    assert imported.editing == credit
    assert revision.changeset.storyrevisions.get().script == credit


@BOTH
@pytest.mark.parametrize('of_a_change', (False, True))
@pytest.mark.parametrize('not_printed', (True, False))
@pytest.mark.parametrize('named', (True, False))
def test_the_publisher_and_its_box_come_back(
  client, revision, publisher, named, not_printed, of_a_change, file_format):
    """Name and mark of the publisher survive a download and an import."""
    kept = publisher if named else None
    if of_a_change:
        source, exports = revision, REVISION_EXPORTS
    else:
        source, exports = revision.issue, EXPORTS
    type(source).objects.filter(id=source.id).update(
      indicia_publisher=kept, indicia_pub_not_printed=not_printed)
    content = _export(client, exports[file_format], source.id)
    IssueRevision.objects.filter(id=revision.id).update(
      indicia_publisher=None if named else publisher,
      indicia_pub_not_printed=not not_printed)

    imported = _import(client, revision, content, file_format)

    assert imported.indicia_pub_not_printed is not_printed
    assert imported.indicia_publisher == kept


@BOTH
@pytest.mark.parametrize('named, not_printed, text', (
  (True, True, "Test & Sons' Press [not printed on item]"),
  (True, False, "Test & Sons' Press"),
  (False, True, 'None'),
  (False, False, '')))
def test_the_publisher_column_of_a_file(client, revision, publisher, named,
                                        not_printed, text, file_format):
    """The exact text of the publisher in the file."""
    Issue.objects.filter(id=revision.issue_id).update(
      indicia_publisher=publisher if named else None,
      indicia_pub_not_printed=not_printed)

    content = _export(client, EXPORTS[file_format], revision.issue_id)

    assert _rows(content, file_format)[0][2] == text


@pytest.mark.parametrize('text, named, not_printed', (
  ("Test & Sons' Press [not printed on item]", True, True),
  ("Test & Sons' Press", True, False),
  ('None', False, True),
  ('', False, False)))
def test_a_publisher_typed_by_hand_is_read(client, revision, publisher, text,
                                           named, not_printed):
    """The publisher column of a file made by hand is read."""
    IssueRevision.objects.filter(id=revision.id).update(
      indicia_publisher=None if named else publisher,
      indicia_pub_not_printed=not not_printed)
    line = ['7', '', text] + 16 * ['']

    imported = _import(client, revision, '\t'.join(line).encode(), 'tsv')

    assert imported.indicia_publisher == (publisher if named else None)
    assert imported.indicia_pub_not_printed is not_printed


def test_none_in_a_file_still_means_no_credit(client, revision):
    """Files exported before have None for each empty credit."""
    revision.no_editing = False
    revision.save()
    issue_line = ['7'] + 8 * [''] + ['None'] + 9 * ['']
    sequence_line = ['', 'comic story', '', '1'] + 6 * ['None'] + 8 * ['']
    content = '\n'.join('\t'.join(line)
                        for line in (issue_line, sequence_line))

    imported = _import(client, revision, content.encode(), 'tsv')

    assert imported.editing == ''
    assert imported.no_editing is True
    story = revision.changeset.storyrevisions.get()
    for field in ('script', 'pencils', 'inks', 'colors', 'letters',
                  'editing'):
        assert getattr(story, field) == ''
        assert getattr(story, 'no_' + field) is True


@BOTH
@pytest.mark.parametrize('no_value', (True, False))
def test_exported_sequences_are_imported_alone(
  client, revision, any_added_story, no_value, file_format):
    """The sequence lines of a file can be imported without the issue."""
    Story.objects.filter(id=any_added_story.id).update(
      script="Test O'Person & Co.", no_script=False, inks='', no_inks=no_value)
    content = _export(client, EXPORTS[file_format], revision.issue_id)
    sequences = content.split(b'\n', 1)[1]

    _import(client, revision, sequences, file_format, 'import_stories')

    story = revision.changeset.storyrevisions.get()
    assert story.script == "Test O'Person & Co."
    assert story.no_script is False
    assert story.inks == ''
    assert story.no_inks is no_value


def test_an_exported_issue_is_added_to_a_series(client, revision, printers,
                                                publisher):
    """The issue line of a file makes a new issue with the same marks."""
    issue = revision.issue
    issue.indicia_printer.set(printers)
    Issue.objects.filter(id=issue.id).update(
      indicia_printer_not_printed=True, indicia_publisher=publisher,
      indicia_pub_not_printed=True, editing='', no_editing=False)
    content = _export(client, 'export_issue_csv', issue.id)

    response = client.post(
      reverse('import_issues_to_series',
              kwargs={'series_id': issue.series_id}),
      {'file': SimpleUploadedFile('issues.csv', content.splitlines()[0])})

    page = client.get(response.url).content.decode()
    assert response.url == reverse('editing'), page
    added = IssueRevision.objects.get(issue=None)
    assert _names(added) == sorted(p.name for p in printers)
    assert added.indicia_printer_not_printed is True
    assert added.indicia_publisher == publisher
    assert added.indicia_pub_not_printed is True
    assert added.no_editing is False


@BOTH
@pytest.mark.parametrize('number, not_printed, text', (
  (2, True, "Printer's Test; Test & Sons [not printed on item]"),
  (2, False, "Printer's Test; Test & Sons"),
  (0, True, 'None'),
  (0, False, '')))
def test_the_printer_column_of_a_file(client, revision, printers, number,
                                      not_printed, text, file_format):
    """The exact text of the printers in the file."""
    issue = revision.issue
    issue.indicia_printer.set(printers[:number])
    Issue.objects.filter(id=issue.id).update(
      indicia_printer_not_printed=not_printed)

    content = _export(client, EXPORTS[file_format], issue.id)

    assert _rows(content, file_format)[0][15] == text


# the boxes that only the CSV and TSV files hold
BOXES = ('indicia_pub_not_printed', 'indicia_printer_not_printed',
         'page_count_uncertain', 'on_sale_date_uncertain')
# the fields which are empty if their no_-field is set
NO_FIELDS = ('indicia_frequency', 'isbn', 'barcode', 'title', 'rating',
             'editing')


def _json(client, revision):
    """Download the JSON file of the issue."""
    response = client.get(
      '/api/issue/%d/?format=json' % revision.issue_id)
    assert response.status_code == 200
    return response.content


@pytest.mark.parametrize('file_format', ('json', 'yaml'))
@pytest.mark.parametrize('ticked', (True, False))
def test_the_json_file_leaves_the_boxes_as_they_are(
  client, revision, printers, publisher, ticked, file_format):
    """What the JSON file does not hold stays as it is in the change."""
    issue = revision.issue
    issue.series.has_issue_title = True
    issue.series.save()
    issue.brand_emblem.clear()
    issue.indicia_printer.set(printers)
    values = dict.fromkeys(NO_FIELDS, '')
    values.update(page_count=36, on_sale_date='1946-11-23')
    boxes = dict.fromkeys(
      BOXES + tuple('no_' + name for name in NO_FIELDS + ('brand',)), ticked)
    Issue.objects.filter(id=issue.id).update(indicia_publisher=publisher,
                                             **values, **boxes)
    revision.brand_emblem.clear()
    for name, value in boxes.items():
        setattr(revision, name, value)
    revision.save()

    # JSON is also YAML
    imported = _import(client, revision, _json(client, revision),
                       file_format)

    assert {name: getattr(imported, name) for name in boxes} == boxes
    assert imported.indicia_publisher == publisher
    assert _names(imported) == sorted(p.name for p in printers)


@pytest.mark.parametrize('file_format', ('json', 'yaml'))
def test_a_value_in_a_structured_file_clears_its_no_box(
  client, revision, file_format):
    """A value and its no_-field are never set together."""
    revision.series.has_issue_title = True
    revision.series.save()
    brand = revision.issue.brand_emblem.get().name
    data = dict.fromkeys(NO_FIELDS, 'Test')
    data.update(number='7', volume='3', brand_emblem=brand)
    boxes = ['no_' + name for name in NO_FIELDS + ('brand', 'volume')]
    for name in boxes:
        setattr(revision, name, True)
    revision.save()

    imported = _import(client, revision, json.dumps(data).encode(),
                       file_format)

    assert not any(getattr(imported, name) for name in boxes)
    assert imported.brand_emblem.get().name == brand


@pytest.mark.parametrize('file_format', ('json', 'yaml'))
@pytest.mark.parametrize('data', (
  {}, {'page_count': None}, {'page_count': ''}, {'page_count': '0'}))
def test_a_structured_file_without_a_page_count_clears_uncertain(
  client, revision, data, file_format):
    """The edit form refuses "page count uncertain" without a page count."""
    revision.page_count = 36
    revision.page_count_uncertain = True
    revision.save()

    imported = _import(client, revision,
                       json.dumps({'number': '7', **data}).encode(),
                       file_format)

    assert not imported.page_count
    assert imported.page_count_uncertain is False


@pytest.mark.parametrize('file_format', ('json', 'yaml'))
def test_a_blank_in_a_structured_file_leaves_the_boxes(client, revision,
                                                       file_format):
    """A blank is no value, it clears no box and no on-sale date."""
    revision.series.has_issue_title = True
    revision.series.save()
    data = dict.fromkeys(NO_FIELDS + ('brand_emblem', 'on_sale_date'), ' ')
    boxes = ['no_' + name for name in NO_FIELDS + ('brand',)]
    boxes.append('on_sale_date_uncertain')
    for name in boxes:
        setattr(revision, name, True)
    revision.year_on_sale = 1946
    revision.save()

    imported = _import(client, revision,
                       json.dumps({'number': '7', **data}).encode(),
                       file_format)

    assert all(getattr(imported, name) for name in boxes)
    assert imported.year_on_sale == 1946


@pytest.mark.parametrize('file_format', ('json', 'yaml'))
def test_a_box_in_a_structured_file_is_read(client, revision, publisher,
                                            file_format):
    """None, the mark and a question mark set the boxes as in a CSV file."""
    data = {'number': '7', 'isbn': 'None', 'brand_emblem': 'None',
            'indicia_publisher': publisher.name + ' [not printed on item]',
            'indicia_printer': 'None', 'page_count': '36?',
            'on_sale_date': '1946-11-23?'}
    boxes = BOXES + ('no_isbn', 'no_brand')
    for name in boxes:
        setattr(revision, name, False)
    revision.save()

    imported = _import(client, revision, json.dumps(data).encode(),
                       file_format)

    assert all(getattr(imported, name) for name in boxes)
    assert imported.indicia_publisher == publisher


def test_a_credit_in_the_json_file_is_plain(client, revision, any_added_story):
    """Characters that a page has to escape are plain in the JSON file."""
    credit = "Test O'Person & Co. <studio>"
    Issue.objects.filter(id=revision.issue_id).update(
      editing=credit, no_editing=False)
    Story.objects.filter(id=any_added_story.id).update(script=credit,
                                                       no_script=False)

    imported = _import(client, revision, _json(client, revision), 'json')

    assert imported.editing == credit
    assert revision.changeset.storyrevisions.get().script == credit


@pytest.mark.parametrize('file_format', ('tsv', 'csv', 'json'))
@pytest.mark.parametrize('notes', (
  'Published by Serieförlaget', 'é', 'Sidetall på side 34, ærlig'))
def test_a_few_accented_letters_come_back(client, revision, notes,
                                          file_format):
    """The files of the site are read as UTF-8, not by a guess."""
    Issue.objects.filter(id=revision.issue_id).update(notes=notes)
    content = _json(client, revision) if file_format == 'json' else \
        _export(client, EXPORTS[file_format], revision.issue_id)

    assert _import(client, revision, content, file_format).notes == notes


@BOTH
@pytest.mark.parametrize('encoding, notes', (
  ('utf-8-sig', 'Serieförlaget'),
  ('cp1252', 'the “first” issue’s cover'),
  ('utf-16', 'Serieförlaget'),
  ('utf-16-le', 'plain text'),
  ('utf-16-le', '话 plain text'),
  ('iso2022_jp', '週刊少年ジャンプ創刊号。これは漫画です')))
def test_a_file_in_another_encoding_is_read(client, revision, encoding, notes,
                                            file_format):
    """Files saved by a spreadsheet or another program are read as before."""
    line = ['7'] + 10 * [''] + [notes]
    content = ('\t' if file_format == 'tsv' else ',').join(line)

    imported = _import(client, revision, content.encode(encoding), file_format)

    assert imported.number == '7'
    assert imported.notes == notes
