# -*- coding: utf-8 -*-
"""
Import and export of issues with their sequences in four formats, CSV, TSV,
JSON and YAML. All formats carry the same record, see apps.oi.interchange.
An import is checked and resolved completely before any revision is created,
so that it either succeeds as a whole or fails without changes.
"""
import csv
import io
import json
import re

import chardet
import yaml

import django.urls as urlresolvers
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.utils.html import conditional_escape as esc
from django.contrib.auth.decorators import permission_required
from django.shortcuts import get_object_or_404

from apps.indexer.views import render_error
from apps.gcd.models import (
    Issue, Series, VARIANT_COVER_STATUS, VCS_Codes)
from apps.oi.models import (
    Changeset, StoryRevision, IssueRevision, CTYPES, IssueCreditRevision,
    StoryCreditRevision)
from apps.oi import states
from apps.oi.interchange import (
    CREDIT_FIELDS, DEFAULT_VARIANT_COVER_STATUS, ISSUE_CREDIT_FIELDS,
    ISSUE_FIELDS, LEGACY_ISSUE_VALUES, RECORD, STORY_FIELDS, NotationError,
    RecordDecoder, RecordImporter, create_credits, create_revisions, flat_rows,
    is_legacy, is_legacy_rows, issue_record, legacy_values,
    read_flat_records, set_multi, unused_fields)

# positions of the columns in the flat file of format 1.0 that the wiki
# page Indexing Offline describes, an issue line and a sequence line
NUMBER = 0
VOLUME = 1
INDICIA_PUBLISHER = 2
BRAND = 3
PUBLICATION_DATE = 4
KEY_DATE = 5
INDICIA_FREQUENCY = 6
PRICE = 7
ISSUE_PAGE_COUNT = 8
ISSUE_EDITING = 9
ISBN = 10
ISSUE_NOTES = 11
BARCODE = 12
ON_SALE_DATE = 13
ISSUE_TITLE = 14
INDICIA_PRINTER = 15
AGE_GUIDELINES = 16
ISSUE_KEYWORDS = 18
VARIANT_NAME = 19
VARIANT_STATUS = 20

TITLE = 0
TYPE = 1
FEATURE = 2
STORY_PAGE_COUNT = 3
SCRIPT = 4
PENCILS = 5
INKS = 6
COLORS = 7
LETTERS = 8
STORY_EDITING = 9
GENRE = 10
CHARACTERS = 11
JOB_NUMBER = 12
REPRINT_NOTES = 13
SYNOPSIS = 14
STORY_NOTES = 15
STORY_KEYWORDS = 16
FIRST_LINE = 17


class ImportFailure(Exception):
    """
    An import which cannot be done, with the message for the user.
    """


def _handle_import_error(request, return_url, error_text):
    """
    The error page of a failed import: the text escaped, a link back to
    return_url.
    """
    # error_text can quote the uploaded file, only the link is markup
    return render_error(
        request,
        '%s Back to the <a href="%s">editing page</a>.' %
        (esc(error_text), return_url),
        is_safe=True)


def _file_format(request, default='tsv'):
    """
    The format of the button that sent the file. Without a button, the
    format that the page read before format 2.0: TSV for an issue and its
    sequences, CSV for the issues of a series.
    """
    for file_format in ('csv', 'json', 'yaml'):
        if file_format in request.POST:
            return file_format
    if 'tab' in request.POST:
        return 'tsv'
    return default


def _read_upload(request_file):
    """
    The text of the uploaded file: UTF-8, with or without BOM, else in the
    encoding which chardet detects.
    """
    content = b''.join(request_file.chunks())
    try:
        return content.decode('utf-8-sig')
    except UnicodeDecodeError:
        return content.decode(chardet.detect(content)['encoding'])


def _read_flat(text, file_format, sequences_only, series):
    """
    The decoded records of a CSV or TSV text, as _read_records returns
    them.
    """
    # control characters in cells are escaped, any line break ends a row
    if file_format == 'csv':
        rows = list(csv.reader(io.StringIO(text, newline='')))
    else:
        # only line breaks end a row, the other separators of
        # str.splitlines are text
        rows = [line.split('\t') for line in re.split('\r\n|\n|\r', text)]
    legacy = is_legacy_rows(rows)
    decoder = RecordDecoder(flat=True)
    return [
      (decoder.decode(issue, ISSUE_FIELDS, ISSUE_CREDIT_FIELDS,
                      'line %d' % line) if issue else None,
       [decoder.decode(sequence, STORY_FIELDS, CREDIT_FIELDS,
                       'line %d' % sequence_line)
        for sequence, sequence_line in sequences],
       legacy)
      for issue, line, sequences in read_flat_records(rows, sequences_only,
                                                      series)]


def _issues_with_paths(data):
    """
    The issues of a JSON or YAML file: one issue, or several in issue_set.
    """
    if isinstance(data, dict) and 'issue_set' in data:
        issues = data['issue_set']
        paths = ['issue_set[%d]' % number for number in range(
                 len(issues) if isinstance(issues, list) else 0)]
    else:
        issues, paths = [data], ['issue']
    if not isinstance(issues, list) or not issues:
        raise ImportFailure('The file contains no issue.')
    return zip(issues, paths)


def _read_structured(text, file_format, sequences_only):
    """
    The decoded records of a JSON or YAML text, as _read_records returns
    them; an issue of format 1.0 is read as GCD read it.
    """
    try:
        data = yaml.safe_load(text) if file_format == 'yaml' \
               else json.loads(text)
    except (yaml.YAMLError, json.JSONDecodeError) as error:
        raise ImportFailure('Invalid %s format: %s' % (
          file_format.upper(), error))
    decoder = RecordDecoder(flat=False)
    records = []
    for issue, path in _issues_with_paths(data):
        if not isinstance(issue, dict):
            raise ImportFailure('%s is not an issue.' % path)
        stories = issue.get('story_set') or []
        if not isinstance(stories, list):
            raise ImportFailure('%s.story_set is not a list.' % path)
        legacy = is_legacy(issue, stories)
        if legacy:
            issue = legacy_values(issue, 'issue', flat=False)
            stories = [legacy_values(story, 'sequence', flat=False)
                       for story in stories]
        elif issue.get(RECORD, 'issue') != 'issue':
            raise ImportFailure('%s.%s is not "issue".' % (path, RECORD))
        issue = {name: value for name, value in issue.items()
                 if name != RECORD}
        values = None if sequences_only else decoder.decode(
          issue, ISSUE_FIELDS, ISSUE_CREDIT_FIELDS, path)
        records.append((values, [
          decoder.decode(story, STORY_FIELDS, CREDIT_FIELDS,
                         '%s.story_set[%d]' % (path, number))
          for number, story in enumerate(stories)], legacy))
    return records


def _read_records(request_file, file_format, sequences_only=False,
                  series=False):
    """
    Returns the decoded records of the file as a list of the issue values,
    the list of sequence values and whether the issue is of format 1.0.
    """
    text = _read_upload(request_file)
    try:
        if file_format in ('csv', 'tsv'):
            return _read_flat(text, file_format, sequences_only, series)
        return _read_structured(text, file_format, sequences_only)
    except NotationError as error:
        raise ImportFailure(str(error))


def _resolve(importer, records):
    """
    Resolves all records before anything is created.
    """
    resolved = []
    for issue, stories, legacy in records:
        resolved.append((importer.issue(issue, legacy) if issue else None,
                         [importer.story(story, legacy) for story in stories],
                         legacy))
    try:
        importer.check()
    except NotationError as error:
        raise ImportFailure(str(error))
    return resolved


def _create_stories(changeset, issue, stories, running_number):
    """
    Creates the revisions of the resolved sequences in the changeset,
    numbered from running_number, with their linked objects, credits and
    characters.
    """
    for values, multi, credits, characters in stories:
        story_revision = StoryRevision(
          changeset=changeset, issue=issue, sequence_number=running_number,
          **values)
        story_revision.save()
        set_multi(story_revision, multi)
        create_credits(StoryCreditRevision, credits, changeset=changeset,
                       story_revision=story_revision)
        create_revisions(story_revision, *characters)
        running_number += 1


def _set_issue_values(issue_revision, values, multi, credits, legacy=False):
    """
    An issue of format 1.0 sets only its values, as GCD did, and leaves the
    credits and the fields which the series does not use alone.
    """
    if legacy:
        unused = unused_fields(issue_revision.series)
        names = set(LEGACY_ISSUE_VALUES) - unused
        if values.get('year_on_sale') is None:
            names -= {'year_on_sale', 'month_on_sale', 'day_on_sale',
                      'on_sale_date_uncertain'}
        values = {name: value for name, value in values.items()
                  if name in names}
        multi = {name: objects for name, objects in multi.items()
                 if name not in unused}
    for name, value in values.items():
        setattr(issue_revision, name, value)
    issue_revision.save()
    set_multi(issue_revision, multi)
    if legacy:
        return
    for credit in issue_revision.issue_credit_revisions.filter(deleted=False):
        if credit.source:
            credit.deleted = True
            credit.save()
        else:
            credit.delete()
    create_credits(IssueCreditRevision, credits,
                   changeset=issue_revision.changeset,
                   issue_revision=issue_revision)


def _check_variant_cover(base, issue, stories):
    """
    An ImportFailure unless the decoded variant of the base issue comes
    with at most one sequence, of type cover and only for the cover status
    of an artwork difference. Checked before any name is resolved, so a
    cover without type or of an unknown type gets this message; a status
    which does not exist is left to the error of the importer.
    """
    variant = '%s [%s]' % (base, issue['variant_name'])
    if len(stories) > 1:
        raise ImportFailure('Variant %s has more than one story.' % variant)
    status = issue['variant_cover_status'] or DEFAULT_VARIANT_COVER_STATUS
    if stories and status in VCS_Codes.__members__ and \
       VCS_Codes[status] != VCS_Codes['ARTWORK_DIFFERENCE']:
        raise ImportFailure(
          'Variant is of cover status %s, but a sequence exists for variant '
          '%s.' % (VARIANT_COVER_STATUS[VCS_Codes[status]], variant))
    if stories and stories[0]['type'].label.strip().lower() != 'cover':
        raise ImportFailure('Sequence for variant %s is not of type cover.' %
                            variant)


def _base_issue(series, values):
    """
    The issue of the series which the variant is a variant of, by its
    number; an ImportFailure unless there is exactly one.
    """
    base = Issue.objects.filter(series=series, number=values['variant_of'],
                                variant_of=None, deleted=False)
    if base.count() != 1:
        raise ImportFailure('Could not find base issue %s for variant %s.' % (
          values['variant_of'], values['variant_name']))
    return base.get()


@permission_required('indexer.can_reserve')
def import_issues_to_series(request, series_id):
    """
    Adds the issues of the uploaded file to the series, each in a change
    of its own, a variant with its cover sequence if it has one; if one
    fails, none is added.
    """
    series = get_object_or_404(Series, id=series_id)
    series_url = urlresolvers.reverse('add_issues',
                                      kwargs={'series_id': series.id})
    if request.method != 'POST' or 'file' not in request.FILES:
        return HttpResponseRedirect(
          urlresolvers.reverse('show_series', kwargs={'series_id': series.id}))
    try:
        records = _read_records(request.FILES['file'],
                                _file_format(request, default='csv'),
                                series=True)
        # issues are added without their sequences, only a variant can come
        # with its cover
        records = [(issue, stories if issue['variant_of'] else [], legacy)
                   for issue, stories, legacy in records]
        bases = [_base_issue(series, issue) if issue['variant_of'] else None
                 for issue, stories, legacy in records]
        for base, (issue, stories, legacy) in zip(bases, records):
            if base:
                _check_variant_cover(base, issue, stories)
        resolved = _resolve(RecordImporter(series), records)
        with transaction.atomic():
            for base, (issue, stories, legacy) in zip(bases, resolved):
                values, multi, credits = issue
                if base:
                    variants = base.variant_set.order_by('-sort_code')
                    after = variants[0] if variants else base
                else:
                    after = series.last_issue
                changeset = Changeset(indexer=request.user, state=states.OPEN,
                                      change_type=CTYPES['issue_add'])
                changeset.save()
                issue_revision = IssueRevision(changeset=changeset,
                                               series=series, after=after,
                                               variant_of=base)
                _set_issue_values(issue_revision, values, multi, credits)
                if base:
                    # the cover of a variant added with it has no issue
                    _create_stories(changeset, None, stories, 0)
    except ImportFailure as error:
        return _handle_import_error(request, series_url, str(error))
    return HttpResponseRedirect(urlresolvers.reverse('editing'))


@permission_required('indexer.can_reserve')
def import_issue_from_file(request, issue_id, changeset_id, use_csv=False):
    """
    Sets the values of the issue of the change and adds its sequences from
    the uploaded file, if the change has no sequences yet.
    """
    changeset = get_object_or_404(Changeset, id=changeset_id)
    if request.user != changeset.indexer:
        return render_error(request,
                            'Only the reservation holder may import issue '
                            'data.')
    changeset_url = urlresolvers.reverse('edit', kwargs={'id': changeset.id})
    if request.method != 'POST' or 'flatfile' not in request.FILES:
        return HttpResponseRedirect(changeset_url)
    issue_revision = get_object_or_404(changeset.issuerevisions,
                                       issue=issue_id)
    if StoryRevision.objects.filter(changeset=changeset).count():
        return render_error(
          request,
          'There are already sequences present for %s in this'
          ' changeset. Back to the <a href="%s">editing page</a>.'
          % (esc(issue_revision), changeset_url),
          is_safe=True)
    try:
        records = _read_records(request.FILES['flatfile'],
                                _file_format(request))
        if len(records) != 1:
            raise ImportFailure('The file must contain exactly one issue.')
        (issue, stories, legacy), = _resolve(
          RecordImporter(issue_revision.series), records)
        with transaction.atomic():
            _set_issue_values(issue_revision, *issue, legacy=legacy)
            _create_stories(changeset, issue_revision.issue, stories, 0)
    except ImportFailure as error:
        return _handle_import_error(request, changeset_url, str(error))
    return HttpResponseRedirect(changeset_url)


@permission_required('indexer.can_reserve')
def import_sequences_from_file(request, issue_id, changeset_id, use_csv=False):
    """
    Adds the sequences of the uploaded file to the issue of the change,
    after the sequences it has.
    """
    changeset = get_object_or_404(Changeset, id=changeset_id)
    if request.user != changeset.indexer:
        return render_error(request,
                            'Only the reservation holder may import stories.')
    changeset_url = urlresolvers.reverse('edit', kwargs={'id': changeset.id})
    if request.method != 'POST' or 'flatfile' not in request.FILES:
        return HttpResponseRedirect(changeset_url)
    issue_revision = get_object_or_404(changeset.issuerevisions,
                                       issue=issue_id)
    try:
        records = _read_records(request.FILES['flatfile'],
                                _file_format(request), sequences_only=True)
        stories = [story for issue, stories, legacy in _resolve(
                     RecordImporter(issue_revision.series), records)
                   for story in stories]
        with transaction.atomic():
            _create_stories(changeset, issue_revision.issue, stories,
                            issue_revision.next_sequence_number())
    except ImportFailure as error:
        return _handle_import_error(request, changeset_url, str(error))
    return HttpResponseRedirect(changeset_url)


def _export_object(issue_id, revision):
    """
    The issue of the id, or the issue revision if revision is set.
    """
    if revision:
        return get_object_or_404(IssueRevision, id=issue_id)
    return get_object_or_404(Issue, id=issue_id)


def _attachment(issue, content, content_type, extension, name_end=''):
    """
    A response which downloads the content as a file named after the
    issue, with name_end before the extension.
    """
    response = HttpResponse(content,
                            content_type=content_type + '; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="%s%s.%s"' % (
      str(issue).replace(' ', '_'), name_end, extension)
    return response


def _record_file(issue_id, file_format, revision, name_end):
    """
    The response of export_issue_record, the file named with name_end.
    """
    issue = _export_object(issue_id, revision)
    data = issue_record(issue, revision=revision)
    if file_format == 'json':
        return _attachment(issue, json.dumps(data, ensure_ascii=False,
                                             indent=2),
                           'application/json', 'json', name_end)
    if file_format == 'yaml':
        return _attachment(
          issue, yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
          'application/yaml', 'yaml', name_end)
    rows = flat_rows(data)
    if file_format == 'csv':
        text = io.StringIO()
        csv.writer(text).writerows(rows)
        return _attachment(issue, text.getvalue(), 'text/csv', 'csv',
                           name_end)
    return _attachment(issue, ''.join('\t'.join(row) + '\r\n'
                                      for row in rows),
                       'text/tab-separated-values', 'tsv', name_end)


@permission_required('indexer.can_reserve')
def export_issue_record(request, issue_id, file_format, revision=False):
    """
    The issue, or the issue revision, as a file of format 2.0 in
    file_format, csv, tsv, json or yaml; the links of the Download control
    of the issue page and of its preview.
    """
    return _record_file(issue_id, file_format, revision, '_2.0')


@permission_required('indexer.can_reserve')
def export_issue_to_file(request, issue_id, use_csv=False, revision=False):
    """
    The issue, or the issue revision, as a TSV file, or CSV with use_csv,
    for the (CSV) and (TSV) links; the file of export_issue_record, under
    the name of the issue without '_2.0'.
    """
    return _record_file(issue_id, 'csv' if use_csv else 'tsv', revision, '')
