# -*- coding: utf-8 -*-
import csv
import html
import io
import json
import re
from collections import Counter
from decimal import Decimal
from html.parser import HTMLParser

import chardet
import pytest
import yaml

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.http import Http404
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    Brand, Character, CharacterNameDetail, CreditType, Creator,
    CreatorNameDetail, CreatorSignature, Group, GroupNameDetail, Issue,
    IssueCredit, Series, Story, StoryCharacter, StoryCredit)
from apps.gcd.models import BrandUse, IndiciaPublisher, Publisher
from apps.indexer.models import Error
from apps.stddata.models import Language, Script
from apps.oi import import_export, states
from apps.oi.forms.story import StoryCreditRevisionForm
from apps.oi.interchange import (
    FLAGS, AppearanceRow, GroupRow, Ref, Resolver, characters_text,
    issue_record, read_characters, render_characters)
from apps.oi.models import (
    Changeset, IssueCreditRevision, IssueRevision, StoryRevision, CTYPES)

FORMATS = ['csv', 'tsv', 'json', 'yaml']
# the name of the button of each format on the import forms
BUTTONS = {'csv': 'csv', 'tsv': 'tab', 'json': 'json', 'yaml': 'yaml'}


def _request(user, method='get', data=None):
    """A request of the method with the data, by the user."""
    request = getattr(RequestFactory(), method)('/', data=data or {})
    request.user = user
    request.session = {}
    request._messages = FallbackStorage(request)
    return request


@pytest.fixture
def importer(any_indexer):
    """The indexer of the fixtures, allowed to reserve."""
    any_indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    return type(any_indexer).objects.get(id=any_indexer.id)


@pytest.fixture
def credited_story(story_with_characters):
    """
    The story with characters, two credits of one creator with a generic
    and a specific signature, and notes with control characters.
    """
    story = story_with_characters
    script = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})[0]
    creator = Creator.objects.create(gcd_official_name='Jane Doe',
                                     sort_name='Doe, Jane', bio='',
                                     disambiguation='(writer)')
    creator_name = CreatorNameDetail.objects.create(
      name='Jane Doe', creator=creator, in_script=script)
    # a generic and a specific signature of the same name
    signatures = [CreatorSignature.objects.create(
                    name='J. D. (1)', creator=creator, notes='',
                    generic=generic) for generic in (True, False)]
    for name, signature in zip(('script', 'pencils'), signatures):
        credit_type = CreditType.objects.get_or_create(
          name=name, defaults={'sort_code': len(name)})[0]
        StoryCredit.objects.create(
          story=story, creator=creator_name, credit_type=credit_type,
          is_signed=True, signature=signature, signed_as='J.D., Jr. "kid"',
          is_credited=True, credited_as='as: me',
          credit_name='plot; dialogue')
    # control characters and escapes in text fields
    story.notes = 'line one\r\nline\ttwo ^n'
    story.save()
    return Story.objects.get(id=story.id)


@pytest.fixture
def namesakes(story_with_characters, any_language):
    """
    A namesake of the same language for the characters, groups and creator
    of the story, so that their disambiguations are needed.
    """
    for name in CharacterNameDetail.objects.filter(
          storycharacter__story=story_with_characters).distinct():
        CharacterNameDetail.objects.create(
          name=name.name, sort_name=name.name, is_official_name=True,
          character=Character.objects.create(
            name=name.name, sort_name=name.name, disambiguation='namesake',
            language=any_language, description='', notes=''))
    group = Group.objects.create(
      name='The (Team)', sort_name='Team', disambiguation='namesake',
      language=any_language, description='', notes='')
    for name in ('The (Team)', 'Team; [B]'):
        GroupNameDetail.objects.create(name=name, group=group,
                                       is_official_name=name == group.name)
    script = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})[0]
    CreatorNameDetail.objects.create(
      name='Jane Doe', in_script=script, creator=Creator.objects.create(
        gcd_official_name='Jane Doe', sort_name='Doe, Jane', bio='',
        disambiguation='namesake'))


def _export(user, issue_id, file_format, revision=False):
    """The file of the issue, or of the revision, in the format."""
    return import_export.export_issue_record(
      _request(user), issue_id, file_format, revision=revision).content


def _load(content, file_format):
    """The rows of a CSV or TSV file, the data of a JSON or YAML file."""
    text = content.decode('utf-8')
    if file_format == 'csv':
        return list(csv.reader(io.StringIO(text, newline='')))
    if file_format == 'tsv':
        return [line.split('\t') for line in text.split('\r\n')]
    if file_format == 'yaml':
        return yaml.safe_load(text)
    return json.loads(text)


def _import_into_new_changeset(user, issue, content, file_format):
    """
    Imports the file into a new change of the issue, returns the response
    and the issue revision.
    """
    changeset = Changeset.objects.create(indexer=user, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    issue_revision = IssueRevision.clone(issue, changeset)
    response = import_export.import_issue_from_file(
      _request(user, 'post', {
        'flatfile': SimpleUploadedFile('issue.' + file_format, content),
        BUTTONS[file_format]: '1'}),
      issue.id, changeset.id)
    return response, issue_revision


def _error_text(response):
    """The text of the error page which the response leads to."""
    assert 'error' in response['Location'], 'the upload did not stop'
    return Error.objects.get(
      error_key=response['Location'].split('=')[-1]).error_text


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_issue_round_trip(importer, credited_story, namesakes, file_format):
    """An exported issue imports back and exports as the same file."""
    issue = credited_story.issue
    exported = _export(importer, issue.id, file_format)
    assert b'{#' not in exported

    response, issue_revision = _import_into_new_changeset(
      importer, issue, exported, file_format)

    assert 'error' not in response['Location']
    story_revision = issue_revision.changeset.storyrevisions.get()
    assert story_revision.notes == credited_story.notes
    assert story_revision.story_credit_revisions.count() == 2
    assert story_revision.story_character_revisions.count() == 5
    assert story_revision.story_group_revisions.count() == 2
    reexported = _export(importer, issue_revision.id, file_format,
                         revision=True)
    assert _load(reexported, file_format) == _load(exported, file_format)


# a file of format 1.0: the issue, a sequence and a cover, in the columns
# of GCD before this record
LEGACY_ISSUE = ['7', '', '', 'None', 'May 2020', '2020-05.00', '',
                '3.99 USD', '36?', 'None', '', 'legacy notes', '',
                '2020-03-11?', '', '', '', '', '']
LEGACY_STORIES = [
  ['[Opening]', 'Comic Story', 'Legacy Feature', '12?', 'Jane Doe', 'None',
   '', '', '', '', '', 'Ben Parker; Somebody', '', '', '', 'first sequence',
   '', ''],
  ['', 'cover', '', '1', '', 'John Doe', '', '', '', '']]


def _legacy_file(file_format):
    """The file of format 1.0 of LEGACY_ISSUE in the format."""
    from apps.oi.interchange import LEGACY_ISSUE_FIELDS, LEGACY_STORY_FIELDS
    if file_format in ('json', 'yaml'):
        data = dict(zip(LEGACY_ISSUE_FIELDS, LEGACY_ISSUE))
        data['story_set'] = [dict(zip(LEGACY_STORY_FIELDS, story))
                             for story in LEGACY_STORIES]
        if file_format == 'yaml':
            return yaml.safe_dump(data).encode()
        return json.dumps(data).encode()
    rows = [LEGACY_ISSUE] + LEGACY_STORIES
    if file_format == 'csv':
        text = io.StringIO()
        csv.writer(text).writerows(rows)
        return text.getvalue().encode()
    return ''.join('\t'.join(row) + '\r\n' for row in rows).encode()


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_import_reads_format_1_0_as_before(importer, credited_story,
                                           file_format):
    """Format 1.0 is read as before, its credits and characters as text."""
    issue = credited_story.issue
    response, issue_revision = _import_into_new_changeset(
      importer, issue, _legacy_file(file_format), file_format)

    assert 'error' not in response['Location']
    issue_revision.refresh_from_db()
    assert (issue_revision.number, issue_revision.no_volume,
            issue_revision.no_brand, issue_revision.key_date,
            issue_revision.page_count, issue_revision.page_count_uncertain,
            issue_revision.no_editing, issue_revision.notes) == (
      '7', True, True, '2020-05-00', Decimal(36), True, True, 'legacy notes')
    assert (issue_revision.year_on_sale, issue_revision.month_on_sale,
            issue_revision.day_on_sale,
            issue_revision.on_sale_date_uncertain) == (2020, 3, 11, True)
    first, cover = issue_revision.changeset.storyrevisions.order_by(
      'sequence_number')
    # credits, feature and characters are text, as before
    assert (first.title, first.title_inferred, first.feature,
            first.page_count, first.page_count_uncertain, first.script,
            first.no_pencils, first.no_editing, first.characters,
            first.notes) == (
      'Opening', True, 'Legacy Feature', Decimal(12), True, 'Jane Doe', True,
      True, 'Ben Parker; Somebody', 'first sequence')
    assert not first.story_credit_revisions.exists()
    assert not first.story_character_revisions.exists()
    assert (cover.pencils, cover.no_script, cover.no_letters,
            cover.no_editing) == ('John Doe', True, True, True)


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_format_1_0_skips_fields_not_used_by_the_series(
      importer, credited_story, file_format):
    """Format 1.0 leaves the fields which the series does not use alone."""
    # GCD read them unseen, the empty volume of the file set no_volume
    issue = credited_story.issue
    Series.objects.filter(id=issue.series_id).update(has_volume=False)
    Issue.objects.filter(id=issue.id).update(volume='3', no_volume=False)
    issue = Issue.objects.get(id=issue.id)

    response, issue_revision = _import_into_new_changeset(
      importer, issue, _legacy_file(file_format), file_format)

    assert 'error' not in response['Location']
    issue_revision.refresh_from_db()
    assert (issue_revision.number, issue_revision.volume,
            issue_revision.no_volume) == ('7', '3', False)


@pytest.mark.django_db
def test_import_reads_the_json_of_the_issue_page(importer,
                                                 story_with_characters,
                                                 client):
    """The JSON of the API which the issue page offers is imported."""
    # the issue page offers the JSON of the API for download; GCD did not
    # find names with a trailing space, as the brand of the fixture, either
    issue = story_with_characters.issue
    for brand in issue.brand_emblem.all():
        Brand.objects.filter(id=brand.id).update(name=brand.name.strip())
    content = client.get('/api/issue/%d/?format=json' % issue.id).content
    assert b'"api_url"' in content

    response, issue_revision = _import_into_new_changeset(
      importer, issue, content, 'json')

    location = response['Location']
    assert 'error' not in location, _error_text(response)
    story_revision = issue_revision.changeset.storyrevisions.get()
    # the characters are text, as before
    assert story_revision.characters
    assert not story_revision.story_character_revisions.exists()


class _DownloadParser(HTMLParser):
    """
    Reads the Download controls of a page: each element whose own text is
    the label Download, with the text and the address of each link inside
    it.
    """
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'source', 'track', 'wbr'}

    def __init__(self):
        """Starts outside any element, with no control found."""
        super().__init__()
        self.depth = 0
        self.controls = []
        self.open_controls = []
        self.link = None

    def handle_starttag(self, tag, attrs):
        """A link inside a control is added to the innermost control."""
        if tag in self.VOID:
            return
        self.depth += 1
        if tag == 'a' and self.open_controls:
            self.link = {'href': dict(attrs).get('href'), 'text': ''}
            self.open_controls[-1]['links'].append(self.link)

    def handle_endtag(self, tag):
        """The end of an element closes the controls it held."""
        if tag in self.VOID:
            return
        self.depth -= 1
        if tag == 'a':
            self.link = None
        while self.open_controls and \
              self.open_controls[-1]['depth'] > self.depth:
            self.open_controls.pop()

    def handle_data(self, data):
        """Text of a link, or the label that opens a control."""
        if self.link is not None:
            self.link['text'] += data
        elif data.strip() in ('Download', 'Download:'):
            control = {'depth': self.depth, 'links': []}
            self.controls.append(control)
            self.open_controls.append(control)


def _download_links(client, address):
    """
    The text and the address of each link of the one Download control of
    the page at the address.
    """
    response = client.get(address)
    assert response.status_code == 200
    parser = _DownloadParser()
    parser.feed(response.content.decode())
    assert len(parser.controls) == 1
    return [(' '.join(link['text'].split()), link['href'])
            for link in parser.controls[0]['links']]


# the labels of the links to the flat file of today, described in Indexing
# Offline, and to the four files of format 2.0
TODAY_LABELS = ['(CSV)', '(TSV)']
RECORD_LABELS = ['(CSV 2.0)', '(TSV 2.0)', '(JSON 2.0)', '(YAML 2.0)']


def _file_links(labels, view_names, object_id):
    """The link of each label to the issue file of its view, in order."""
    assert len(labels) == len(view_names)
    return [(label, reverse(view_name, args=[object_id]))
            for label, view_name in zip(labels, view_names)]


@pytest.mark.django_db
@pytest.mark.parametrize('logged_in', [False, True])
def test_issue_page_downloads_are_one_control(importer,
                                              story_with_characters,
                                              client, logged_in):
    """
    The files of today, (CSV) and (TSV), then the four files of format
    2.0 and, for everyone, the JSON of the API that the page offered before
    are the links of one Download control.
    """
    issue = story_with_characters.issue
    api_link = ('(JSON)', '/api%s?format=json' % reverse(
      'show_issue', kwargs={'issue_id': issue.id}))
    links = [api_link]
    if logged_in:
        client.force_login(importer)
        links = _file_links(
          TODAY_LABELS + RECORD_LABELS,
          ['export_issue_csv', 'export_issue'] +
          ['export_issue_record_' + file_format for file_format in FORMATS],
          issue.id) + links

    assert _download_links(client, issue.get_absolute_url()) == links
    assert b'"api_url"' in client.get(api_link[1]).content


@pytest.mark.django_db
def test_preview_downloads_are_one_control(importer, story_with_characters,
                                           client):
    """
    The API has only approved data: the Download control of a preview
    holds the files of the revision only, those of today and those of
    format 2.0.
    """
    changeset = Changeset.objects.create(indexer=importer, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    issue_revision = IssueRevision.clone(story_with_characters.issue,
                                         changeset)
    client.force_login(importer)

    assert _download_links(client, reverse('preview_revision', kwargs={
      'model_name': 'issue', 'id': issue_revision.id})) == _file_links(
        TODAY_LABELS + RECORD_LABELS,
        ['export_issue_revision_csv', 'export_issue_revision'] +
        ['export_issue_revision_record_' + file_format
         for file_format in FORMATS],
        issue_revision.id)


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('revision', [False, True])
def test_the_format_2_0_downloads_start_with_the_record_column(
      importer, story_with_characters, client, file_format, revision):
    """
    Each address of format 2.0 gives a file of format 2.0, the column or
    key record first and the issue as a record, named with '_2.0' before
    the extension, so that it is told apart from the file of today.
    """
    issue = story_with_characters.issue
    view_name, object_id = 'export_issue_record_', issue.id
    if revision:
        changeset = Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
        view_name = 'export_issue_revision_record_'
        object_id = IssueRevision.clone(issue, changeset).id
    client.force_login(importer)

    response = client.get(reverse(view_name + file_format,
                                  args=[object_id]))

    assert response.status_code == 200
    assert response['Content-Disposition'].endswith(
      '_2.0.%s"' % file_format)
    data = _load(response.content, file_format)
    if file_format in ('csv', 'tsv'):
        assert data[0][0] == 'record'
        assert data[1][0] == 'issue'
    else:
        assert list(data)[0] == 'record'
        assert data['record'] == 'issue'


class _ImportButtonParser(HTMLParser):
    """Reads the label and the classes of each Import Issues button."""

    def __init__(self):
        """Starts with no button found."""
        super().__init__()
        self.buttons = []

    def handle_starttag(self, tag, attrs):
        """A submit input labelled Import Issues is one button."""
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('type') == 'submit' and \
           attrs.get('value', '').startswith('Import Issues ('):
            self.buttons.append((attrs['value'], attrs.get('class', '')))


@pytest.mark.django_db
def test_add_issues_import_buttons_share_one_width(importer,
                                                    story_with_characters,
                                                    client):
    """
    The Import Issues buttons of the one form of the Add Issues page,
    one per format, have one fixed width: the same classes, a width among
    them.
    """
    client.force_login(importer)
    response = client.get(reverse('add_issues', kwargs={
      'series_id': story_with_characters.issue.series_id}))
    assert response.status_code == 200
    parser = _ImportButtonParser()
    parser.feed(response.content.decode())

    assert [label for label, _ in parser.buttons] == [
      'Import Issues (%s)' % name for name in ('TSV', 'CSV', 'JSON', 'YAML')]
    class_lists = {class_list for _, class_list in parser.buttons}
    assert len(class_lists) == 1
    assert any(name.startswith('w-') for name in class_lists.pop().split())


@pytest.mark.django_db
def test_series_import_reads_format_1_0_variants(importer, credited_story):
    """A series import reads a variant of format 1.0 with its cover."""
    issue = credited_story.issue
    variant = [issue.number] + LEGACY_ISSUE[1:] + ['Sketch Cover',
                                                   'artwork difference']
    text = io.StringIO()
    csv.writer(text).writerows([LEGACY_ISSUE, variant, LEGACY_STORIES[1]])

    response = import_export.import_issues_to_series(
      _request(importer, 'post', {
        'file': SimpleUploadedFile('issues.csv', text.getvalue().encode()),
        'csv': '1'}),
      issue.series.id)

    assert 'error' not in response['Location']
    added, sketch = [changeset.issuerevisions.get() for changeset in
                     Changeset.objects.filter(
                       change_type=CTYPES['issue_add'], indexer=importer)
                     .order_by('id')]
    assert (added.number, added.variant_of) == ('7', None)
    assert (sketch.variant_of, sketch.variant_name,
            sketch.variant_cover_status) == (issue, 'Sketch Cover', 3)
    # the cover after a variant is its sequence
    assert sketch.changeset.storyrevisions.get().type.name == 'cover'


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', ['json', 'tsv'])
def test_export_is_not_read_as_format_1_0(importer, credited_story,
                                          file_format):
    """An export is not read as format 1.0: its characters are linked."""
    exported = _export(importer, credited_story.issue.id, file_format)
    if file_format == 'json':
        assert json.loads(exported)['record'] == 'issue'
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, exported, file_format)
    assert 'error' not in response['Location']
    assert issue_revision.changeset.storyrevisions.get() \
        .story_character_revisions.count() == 5


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_series_import_adds_issues_without_sequences(importer, credited_story,
                                                     file_format):
    """A series import adds the issue without its sequences."""
    issue = credited_story.issue
    response = import_export.import_issues_to_series(
      _request(importer, 'post', {
        'file': SimpleUploadedFile('issue.' + file_format,
                                   _export(importer, issue.id, file_format)),
        BUTTONS[file_format]: '1'}),
      issue.series.id)

    assert 'error' not in response['Location']
    changeset = Changeset.objects.filter(
      change_type=CTYPES['issue_add'], indexer=importer).get()
    issue_revision = changeset.issuerevisions.get()
    assert issue_revision.number == issue.number
    assert list(issue_revision.brand_emblem.all()) == \
        list(issue.brand_emblem.all())
    # the sequences are added in a second step, from the issue
    assert not changeset.storyrevisions.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('status, message', [
    ('NO_DIFFERENCE', 'but a sequence exists for variant'),
    ('ARTWORK_DIFFERENCE', 'is not of type cover')])
def test_series_import_checks_the_cover_of_a_variant(importer, credited_story,
                                                     status, message):
    """A variant brings only a cover sequence, of an artwork difference."""
    issue = credited_story.issue
    data = json.loads(_export(importer, issue.id, 'json'))
    data.update({'variant_of': issue.number, 'variant_name': 'Sketch Cover',
                 'variant_cover_status': status})

    response = import_export.import_issues_to_series(
      _request(importer, 'post', {
        'file': SimpleUploadedFile('issue.json', json.dumps(data).encode()),
        'json': '1'}),
      issue.series.id)

    assert message in _error_text(response)
    assert not Changeset.objects.filter(
      change_type=CTYPES['issue_add'], indexer=importer).exists()


def _flat_with(user, story, column, value):
    """
    The TSV file of the issue of the story, with the value in the column
    of the first sequence and the notes of the issue changed.
    """
    rows = _load(_export(user, story.issue.id, 'tsv'), 'tsv')
    rows[2][rows[0].index(column)] = value
    rows[1][rows[0].index('notes')] = 'changed by the import'
    return '\r\n'.join('\t'.join(row) for row in rows).encode('utf-8')


@pytest.mark.django_db
@pytest.mark.parametrize('column, value, message', [
    ('characters', 'Nobody', 'line 3, column characters, position 1: '
                             'character name detail &quot;Nobody&quot; '
                             'does not exist.'),
    ('characters', 'Ben Parker (Flashback; Cameo)',
     'line 3, column characters, position 22: unescaped reserved character'),
    ('characters', '#1 Fan {other}', 'candidates: #1 Fan {#hash} (XZZ, #'),
    ('characters', '#1 Fan (cameo) (x) (y)', 'repeated qualifier'),
    ('characters', 'Jane [&Team]', 'only characters inside a character'),
    ('credits', 'Jane Doe (inks)', 'missing credit type'),
    ('credits', 'Jane Doe {(writer)} (script)',
     'line 3, column credits, position 11: unescaped reserved character'),
    ('credits', 'John Doe (script)',
     'creator name detail &quot;John Doe&quot; does not exist.'),
    ('type', 'comic', 'story type &quot;comic&quot; does not exist.'),
    ('genre', 'war; humour', 'line 3, column genre: genre '
                             '&quot;humour&quot; does not exist, '
                             'candidates: adventure | drama | humor | '),
    ('notes', 'dangling ^', 'line 3, column notes'),
    ('title_inferred', 'maybe', 'expected &quot;yes&quot;')])
def test_import_is_all_or_nothing(importer, credited_story, column, value,
                                  message):
    """A wrong value fails the import with its message, nothing changes."""
    issue = credited_story.issue
    response, issue_revision = _import_into_new_changeset(
      importer, issue, _flat_with(importer, credited_story, column, value),
      'tsv')

    assert message in _error_text(response)
    assert not issue_revision.changeset.storyrevisions.exists()
    issue_revision.refresh_from_db()
    assert issue_revision.notes != 'changed by the import'


@pytest.mark.django_db
def test_credits_text(credited_story, namesakes):
    """The credits are written with their flags, keys and signatures."""
    story, = [story for story in issue_record(credited_story.issue)[
               'story_set'] if 'credits' in story]
    assert story['credits'] == (
      'Jane Doe {^(writer^)} (script) (credited, signed) (as: as: me) '
      '(signed as: J.D., Jr. "kid") (generic signature: J. D. ^(1^)) '
      '(plot^; dialogue); '
      'Jane Doe {^(writer^)} (pencils) (credited, signed) (as: as: me) '
      '(signed as: J.D., Jr. "kid") (signature: J. D. ^(1^)) '
      '(plot^; dialogue)')


@pytest.mark.django_db
def test_disambiguation_only_for_namesakes(any_language):
    """A name gets its disambiguation for a namesake of its language."""
    other_language = Language.objects.get_or_create(
      code='XZY', name='Other Language')[0]

    def character(name, disambiguation, language=any_language):
        """The official name of a new character of the language."""
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, is_official_name=True,
          character=Character.objects.create(
            name=name, sort_name=name, disambiguation=disambiguation,
            language=language, description='', notes=''))

    bloch = character('Bloch', 'Dylan Dog')
    groucho = character('Groucho', 'Dylan Dog')
    character('Groucho', 'uit Dylan Dog', other_language)
    xabaras = character('Xabaras', 'Dylan Dog')
    character('Xabaras', 'Martin Mystère')
    resolver = Resolver(language=any_language)

    assert [resolver.reference(CharacterNameDetail, name)
            for name in (bloch, groucho, xabaras)] == [
      'Bloch', 'Groucho', 'Xabaras {Dylan Dog}']


@pytest.mark.django_db
def test_fields_not_used_by_the_series(importer, credited_story):
    """A field which the series does not use is not exported nor imported."""
    issue = credited_story.issue
    Series.objects.filter(id=issue.series_id).update(has_isbn=False)
    Issue.objects.filter(id=issue.id).update(isbn='123', no_isbn=True)
    issue = Issue.objects.get(id=issue.id)
    # GCD neither shows nor saves them
    record = issue_record(issue)
    assert 'isbn' not in record and 'no_isbn' not in record

    response, issue_revision = _import_into_new_changeset(
      importer, issue, b'record\tnumber\tisbn\r\nissue\t1\t123\r\n', 'tsv')

    assert 'isbn: the series does not use this field' in \
        _error_text(response)


@pytest.mark.django_db
def test_rows_without_header_are_format_1_0(importer, credited_story):
    """Rows without header row are read, and checked, as format 1.0."""
    rows = _load(_export(importer, credited_story.issue.id, 'tsv'), 'tsv')
    content = '\r\n'.join('\t'.join(row) for row in rows[1:])

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content.encode('utf-8'), 'tsv')

    error_text = _error_text(response)
    assert 'at line 1: issue line [' in error_text
    assert 'fields, it must have at least 10 and not more than 19.' in \
        error_text


@pytest.mark.django_db
def test_a_short_sequence_row_of_format_1_0_is_quoted(importer,
                                                      credited_story):
    """
    A sequence row of format 1.0 with too few cells is quoted with the
    numbers of cells a sequence row has, as GCD said before.
    """
    rows = [LEGACY_ISSUE[:10], LEGACY_STORIES[1][:5]]
    content = ''.join('\t'.join(row) + '\r\n' for row in rows)

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content.encode('utf-8'), 'tsv')

    error_text = _error_text(response)
    assert 'at line 2: sequence line [' in error_text
    assert 'has 5 fields, it must have at least 10 and not more than 18.' \
        in error_text
    assert not issue_revision.changeset.storyrevisions.exists()


def _import_rows_to_series(user, series, rows):
    """Imports the rows as CSV file into the series, returns the response."""
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    return import_export.import_issues_to_series(
      _request(user, 'post', {
        'file': SimpleUploadedFile('issues.csv', text.getvalue().encode()),
        'csv': '1'}),
      series.id)


def _variant_row(issue):
    """A variant row of format 1.0 of the issue, with an own cover."""
    return [issue.number] + LEGACY_ISSUE[1:] + ['Sketch Cover',
                                               'artwork difference']


@pytest.mark.django_db
def test_a_series_row_of_20_cells_asks_for_a_variant(importer,
                                                     credited_story):
    """
    A row of 20 cells in a series import is told that a variant row has
    21 cells, as GCD said before.
    """
    issue = credited_story.issue
    response = _import_rows_to_series(importer, issue.series,
                                      [LEGACY_ISSUE + ['Sketch Cover']])

    error_text = _error_text(response)
    assert 'issue line [' in error_text
    assert 'has 20 fields, but for variants it must have 21 fields.' in \
        error_text
    assert not Changeset.objects.filter(
      change_type=CTYPES['issue_add'], indexer=importer).exists()


@pytest.mark.django_db
def test_a_short_cover_row_in_a_series_is_quoted_as_an_issue_line(
      importer, credited_story):
    """
    In a series import every row is counted as an issue row, the cover of
    a variant too, as GCD did before.
    """
    issue = credited_story.issue
    response = _import_rows_to_series(importer, issue.series,
                                      [_variant_row(issue),
                                       LEGACY_STORIES[1][:5]])

    error_text = _error_text(response)
    assert 'at line 2: issue line [' in error_text
    assert 'has 5 fields, it must have at least 10 and not more than 19.' \
        in error_text
    assert not Changeset.objects.filter(
      change_type=CTYPES['issue_add'], indexer=importer).exists()


@pytest.mark.django_db
def test_a_cover_row_of_19_cells_in_a_series_is_read_as_today(
      importer, credited_story):
    """
    A cover row of 19 cells after a variant is read as before: the cover
    of the variant, the cells after the 18 of a sequence are not read.
    """
    issue = credited_story.issue
    cover = LEGACY_STORIES[1] + [''] * 8 + ['not read']
    assert len(cover) == 19

    response = _import_rows_to_series(importer, issue.series,
                                      [_variant_row(issue), cover])

    assert 'error' not in response['Location'], _error_text(response)
    sketch = Changeset.objects.get(change_type=CTYPES['issue_add'],
                                   indexer=importer).issuerevisions.get()
    assert (sketch.variant_of, sketch.variant_name) == (issue, 'Sketch Cover')
    story_revision = sketch.changeset.storyrevisions.get()
    assert (story_revision.type.name, story_revision.pencils) == (
      'cover', 'John Doe')


@pytest.mark.django_db
def test_the_download_of_today_is_read_as_format_1_0(importer,
                                                     story_with_characters,
                                                     client):
    """
    The (TSV) download of today, the flat file of Indexing Offline, is read
    back as format 1.0: its characters are text, none of them linked.
    """
    # GCD does not find names with a trailing space, as the brand of the
    # fixture
    issue = story_with_characters.issue
    for brand in issue.brand_emblem.all():
        Brand.objects.filter(id=brand.id).update(name=brand.name.strip())
    issue = Issue.objects.get(id=issue.id)
    client.force_login(importer)
    response = client.get(reverse('export_issue', args=[issue.id]))
    assert response.status_code == 200

    response, issue_revision = _import_into_new_changeset(
      importer, issue, response.content, 'tsv')

    assert 'error' not in response['Location'], _error_text(response)
    story_revision = issue_revision.changeset.storyrevisions.get()
    assert story_revision.characters
    assert not story_revision.story_character_revisions.exists()


@pytest.mark.django_db
def test_import_by_names_with_some_columns(importer, credited_story):
    """A file of some columns links names written without anchors."""
    # names without disambiguation, which are unique
    content = 'record\tnumber\ttitle\ttype\tcharacters\tcredits\r\n' \
              'issue\t1\t\t\t\t\r\n' \
              'sequence\t\tMy Title\tcomic story\t' \
              '#1 Fan (cameo) ;; Ben Parker\t' \
              'Jane Doe (script) (credited)\r\n'

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content.encode('utf-8'), 'tsv')

    assert 'error' not in response['Location']
    story_revision = issue_revision.changeset.storyrevisions.get()
    appearance = story_revision.active_characters.get()
    assert appearance.character.name == '#1 Fan'
    assert appearance.role.name == 'cameo'
    assert story_revision.characters == 'Ben Parker'
    credit = story_revision.story_credit_revisions.get()
    assert (credit.creator.name, credit.is_credited) == ('Jane Doe', True)


@pytest.fixture
def duplicate_jane(story_with_characters, any_language):
    """
    A second character with the same name and disambiguation.
    """
    jane = CharacterNameDetail.objects.get(name='Doe; Jane')
    duplicate = Character.objects.create(
      name=jane.name, sort_name=jane.name, disambiguation='711',
      language=any_language, description='', notes='')
    CharacterNameDetail.objects.create(name=jane.name, sort_name=jane.name,
                                       character=duplicate)
    return jane


@pytest.mark.django_db
def test_ambiguous_names_list_the_candidates(importer, credited_story,
                                             duplicate_jane):
    """An ambiguous name fails the import and lists its candidates."""
    # the duplicate is used in the series as well
    StoryCharacter.objects.create(
      story=credited_story, character=CharacterNameDetail.objects.exclude(
        id=duplicate_jane.id).get(name=duplicate_jane.name), notes='')

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _export(importer, credited_story.issue.id, 'json'), 'json')

    error = _error_text(response)
    assert 'ambiguous character name detail &quot;Doe; Jane&quot;' in error
    assert error.count('Doe; Jane {711}') >= 2


@pytest.mark.django_db
def test_names_used_in_the_series_are_preferred(importer, credited_story,
                                                duplicate_jane):
    """Of two names alike, the one used in the series is taken."""
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _export(importer, credited_story.issue.id, 'json'), 'json')

    assert 'error' not in response['Location']
    story_revision = issue_revision.changeset.storyrevisions.get()
    assert duplicate_jane.id in story_revision.active_characters.values_list(
      'character', flat=True)


@pytest.mark.django_db
@pytest.mark.parametrize('deleted', [False, True])
def test_an_id_in_a_file_names_one_of_two_alike(importer, credited_story,
                                                duplicate_jane, deleted):
    """
    The id written after a name links that object, also when the series uses
    another one of the name. With the id of a deleted object the name counts.
    """
    other_jane = CharacterNameDetail.objects.exclude(
      id=duplicate_jane.id).get(name=duplicate_jane.name)
    other_jane.deleted = deleted
    other_jane.save()
    content = 'record\ttype\tcharacters\r\n' \
              'issue\t\t\r\n' \
              'sequence\tcomic story\tDoe^; Jane {#%d}\r\n' % other_jane.id

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content.encode('utf-8'), 'tsv')

    assert 'error' not in response['Location']
    story_revision = issue_revision.changeset.storyrevisions.get()
    assert story_revision.active_characters.get().character == (
      duplicate_jane if deleted else other_jane)


GROUP_FIELDS = ('group_name', 'universe', 'notes')
APPEARANCE_FIELDS = ('character', 'universe', 'group_universe', 'role',
                     'is_flashback', 'is_origin', 'is_death', 'notes',
                     'group', 'group_name')


def _state(groups, appearances, free_text):
    """
    The characters as multisets, the database stores no order.
    """
    def ids(objects):
        """The sorted ids of the objects, of a manager too."""
        if hasattr(objects, 'all'):
            objects = objects.all()
        return tuple(sorted(related.id for related in objects))

    def value(values, name):
        """The id of the value of the name, None for none."""
        return values[name].id if values[name] else None

    return (
      Counter((value(g, 'group_name'), value(g, 'universe'), g['notes'])
              for g in groups),
      Counter((value(a, 'character'), value(a, 'universe'),
               value(a, 'group_universe'), value(a, 'role'),
               a['is_flashback'], a['is_origin'], a['is_death'], a['notes'],
               ids(a['group']), ids(a['group_name']))
              for a in appearances),
      free_text)


def _story_state(story):
    """The characters of the story as _state gives them."""
    return _state(
      [{name: getattr(group, name) for name in GROUP_FIELDS}
       for group in story.active_groups],
      [{name: getattr(appearance, name) for name in APPEARANCE_FIELDS}
       for appearance in story.active_characters],
      story.characters)


def _rows(groups, appearances):
    """The resolved groups and appearances as the rows of a sequence."""
    def by_id(objects):
        """The objects in the order of their ids."""
        return sorted(objects, key=lambda related: related.id)

    return (
      [GroupRow(values['group_name'], values['universe'], values['notes'])
       for values in groups],
      [AppearanceRow(values['character'], values['universe'],
                     by_id(values['group']), by_id(values['group_name']),
                     values['group_universe'], values['role'],
                     [flag for flag in FLAGS if values['is_' + flag]],
                     values['notes'])
       for values in appearances])


def _series_resolver(story):
    """A resolver of the language and the series of the story."""
    # as the import into the series of the story reads
    return Resolver(story.issue.series.language, story.issue.series)


def _resolved_state(story, characters):
    """The characters as the resolver of the series resolves them."""
    groups, appearances = _series_resolver(story).resolve(characters)
    return _state(groups, appearances, characters.free_text)


# the characters of story_with_characters as text
CHARACTERS = (
  '^&Ben ^{x^} ^^ {Parker ^(Earth^)} (&The ^(Team^) {^#1}) '
  '(&&Team^; ^[B^] {^#1}) (&@Test: Earth-2^; ^[alt^] - ^(b^)) (!x^; ^(y^)); '
  'Doe^; Jane {711} (death) (^flashback); '
  '@DC: mainstream [&Team^; ^[B^] {^#1} (^@home)]; '
  '@Marvel: mainstream [&The ^(Team^) {^#1} (&) (as ^[guests^]) '
  '[^&Ben ^{x^} ^^ {Parker ^(Earth^)} (@DC: mainstream) (origin); '
  'Doe^; Jane {711} (flashback) (cameo) (^cameo)]]; '
  '@Test: Earth-2^; ^[alt^] - ^(b^) '
  '[#1 Fan {^#hash} (&@DC: mainstream) (=no role)] '
  ';; Ben Parker (Flashback; Cameo)')


@pytest.mark.django_db
def test_characters_round_trip(story_with_characters, namesakes):
    """The characters are written as CHARACTERS and read back the same."""
    story = Story.objects.get(id=story_with_characters.id)
    text = characters_text(story)
    assert text == CHARACTERS

    resolver = _series_resolver(story)
    characters = read_characters(text, resolver)
    groups, appearances = resolver.resolve(characters)
    assert _state(groups, appearances, characters.free_text) == \
        _story_state(story)
    assert render_characters(resolver, *_rows(groups, appearances),
                             characters.free_text) == text


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_characters_typed_as_text_stay_text(importer, story_with_characters,
                                            file_format):
    """
    A name typed as text is not linked by a download and upload, even if it
    is the name of a character.
    """
    story = story_with_characters
    story.characters = '#1 Fan (cameo)'
    story.save()
    story = Story.objects.get(id=story.id)
    assert characters_text(story).endswith(' ;; #1 Fan (cameo)')

    response, issue_revision = _import_into_new_changeset(
      importer, story.issue, _export(importer, story.issue.id, file_format),
      file_format)

    assert 'error' not in response['Location'], _error_text(response)
    story_revision = issue_revision.changeset.storyrevisions.get()
    assert story_revision.characters == '#1 Fan (cameo)'
    assert story_revision.story_character_revisions.count() == \
        story.active_characters.count()


@pytest.mark.django_db
def test_characters_by_name_and_in_order(story_with_characters):
    """
    The tree written by a person: members inherit universe and group,
    names without disambiguation are unique, flags and roles in any case.
    """
    story = Story.objects.get(id=story_with_characters.id)
    resolver = Resolver(story.issue.series.language)
    characters = read_characters(
      '@Marvel: mainstream [&The ^(Team^) [#1 Fan (Cameo) (Origin,Death)]]',
      resolver)
    (group,), (fan,) = resolver.resolve(characters)
    assert (group['group_name'].name, group['universe'].designation) == (
      'The (Team)', 'mainstream')
    assert fan['universe'] == fan['group_universe'] == group['universe']
    assert fan['group_name'] == [group['group_name']]
    assert fan['group'] == []
    assert (fan['role'].name, fan['is_origin'], fan['is_death']) == (
      'cameo', True, True)


@pytest.fixture
def legacy_story(any_added_story, any_language):
    """
    A story with structured characters as GCD shows them as text: a group
    with members, civilian identities, a universe other than the one of
    the story, and names which are ambiguous without the context.
    """
    from apps.gcd.models import (
        CharacterRelation, CharacterRelationType, CharacterRole, Group,
        GroupMembership, GroupMembershipType, GroupNameDetail,
        StoryCharacter, StoryGroup, Universe)

    def universe(name):
        """A new universe of the multiverse DC with the name."""
        return Universe.objects.create(multiverse='DC', name=name,
                                       designation='', description='',
                                       notes='')

    def name(model, text):
        """The official name of a new group or character of the text."""
        related = model.objects.create(
          name=text, sort_name=text, language=any_language,
          description='', notes='')
        detail = GroupNameDetail if model is Group else CharacterNameDetail
        return detail.objects.create(name=text, sort_name=text,
                                     is_official_name=True,
                                     **{model.__name__.lower(): related})

    earth_1, earth_2 = universe('Earth-1'), universe('Earth-2')
    alias_of = CharacterRelationType.objects.get_or_create(
      id=2, defaults={'type': 'alias of',
                      'reverse_type': 'secret identity of'})[0]
    member = GroupMembershipType.objects.create(type='member',
                                                reverse_type='has member')
    guest = CharacterRole.objects.get_or_create(
      name='guest', defaults={'sort_code': 9998})[0]
    league = name(Group, 'Justice League')
    batman, bruce = name(Character, 'Batman'), name(Character, 'Bruce Wayne')
    flash = name(Character, 'Flash')
    name(Character, 'Flash')
    superman, clark = name(Character, 'Superman'), name(Character, 'Clark')
    name(Character, 'Robin')
    name(Group, 'Robin')
    for hero, civilian in ((batman, bruce), (superman, clark)):
        CharacterRelation.objects.create(
          from_character=hero.character, to_character=civilian.character,
          relation_type=alias_of, notes='')
    for hero in (batman, flash):
        GroupMembership.objects.create(
          character=hero.character, group=league.group,
          membership_type=member, notes='')

    story = any_added_story
    story.universe.set([earth_1])
    StoryGroup.objects.create(story=story, group_name=league,
                              universe=earth_1, notes='first team')

    def appearance(character, universe, group=None, **values):
        """An appearance in the universe, a member of the group if given."""
        story_character = StoryCharacter.objects.create(
          story=story, character=character, universe=universe,
          group_universe=universe if group else None,
          **{'notes': '', **values})
        if group:
            story_character.group_name.set([group])

    appearance(batman, earth_1, league, role=guest)
    appearance(bruce, earth_1)
    appearance(flash, earth_1, league, is_flashback=True, is_death=True)
    appearance(superman, earth_2, is_origin=True, notes='as Kal-El, once')
    appearance(clark, earth_2)
    story.characters = ''
    # the upload takes only a genre of the official list
    story.genre = 'humor'
    story.save()
    return story


@pytest.mark.django_db
def test_export_writes_civilian_identities_as_gcd(legacy_story):
    """Civilian identities follow in square brackets, as GCD shows them."""
    story = Story.objects.get(id=legacy_story.id)

    text = characters_text(story)

    # inside a group and outside, as GCD shows them
    assert 'Batman [Bruce Wayne] (guest)' in text
    assert 'Superman [Clark] (origin)' in text
    characters = read_characters(text, _series_resolver(story))
    assert _resolved_state(story, characters) == _story_state(story)


@pytest.mark.django_db
def test_note_of_keywords_stays_a_note(legacy_story):
    """A note made of keywords gets an escape and is read as a note."""
    story = Story.objects.get(id=legacy_story.id)
    StoryCharacter.objects.filter(story=story, character__name='Clark') \
        .update(notes='guest, death')
    resolver = Resolver(story.issue.series.language)

    text = characters_text(story, resolver)

    assert 'Clark (^guest, death)' in text
    clark, = [appearance for appearance in
              resolver.resolve(read_characters(text, resolver))[1]
              if appearance['character'].name == 'Clark']
    assert (clark['notes'], clark['role'], clark['is_death']) == (
      'guest, death', None, False)


@pytest.mark.django_db
def test_names_alike_get_the_official_name(story_with_characters,
                                           any_language):
    """A name alike of another character gets its owner as anchor."""
    # another character with a name of the same name and disambiguation
    jane = CharacterNameDetail.objects.get(name='Doe; Jane')
    other = Character.objects.create(
      name='Jane Roe', sort_name='Roe, Jane', disambiguation='711',
      language=any_language, description='', notes='')
    alias = CharacterNameDetail.objects.create(
      name=jane.name, sort_name=jane.name, character=other)
    StoryCharacter.objects.create(story=story_with_characters,
                                  character=alias, notes='alias')
    story = Story.objects.get(id=story_with_characters.id)

    text = characters_text(story)

    # the name of Jane Doe herself needs no second anchor
    assert 'Doe^; Jane {711} (death)' in text
    assert 'Doe^; Jane {711} {Jane Roe} (alias)' in text
    resolver = _series_resolver(story)
    characters = read_characters(text, resolver)
    groups, appearances = resolver.resolve(characters)
    assert _state(groups, appearances, characters.free_text) == \
        _story_state(story)


@pytest.mark.django_db
def test_the_language_of_the_series_before_the_official_name(
      story_with_characters, any_language):
    """The language of the series counts before the official name."""
    other_language = Language.objects.get_or_create(
      code='XZY', name='Other Language')[0]
    # Twitch, also named Twitch Williams, and a character of another
    # language named Twitch Williams
    twitch = Character.objects.create(
      name='Twitch', sort_name='Twitch', disambiguation='Spawn',
      language=any_language, description='', notes='')
    alias = CharacterNameDetail.objects.create(
      name='Twitch Williams', sort_name='Williams, Twitch', character=twitch)
    other = Character.objects.create(
      name='Twitch Williams', sort_name='Williams, Twitch',
      disambiguation='Spawn', language=other_language, description='',
      notes='')
    CharacterNameDetail.objects.create(
      name='Twitch Williams', sort_name='Williams, Twitch', character=other,
      is_official_name=True)
    StoryCharacter.objects.create(story=story_with_characters,
                                  character=alias)
    story = Story.objects.get(id=story_with_characters.id)

    text = characters_text(story)

    # the namesake is of another language
    assert 'Twitch Williams;' in text
    characters = read_characters(text, _series_resolver(story))
    assert _resolved_state(story, characters) == _story_state(story)


@pytest.mark.django_db
def test_ghost_names_of_creators(credited_story):
    """A creator name of another creator gets its owner as anchor."""
    # Tony Isabella wrote as Len Wein
    script = Script.objects.get(id=Script.LATIN_PK)
    wein = Creator.objects.create(gcd_official_name='Len Wein',
                                  sort_name='Wein, Len', bio='')
    isabella = Creator.objects.create(gcd_official_name='Tony Isabella',
                                      sort_name='Isabella, Tony', bio='')
    names = [CreatorNameDetail.objects.create(
               name='Len Wein', creator=creator, in_script=script)
             for creator in (wein, isabella)]
    editing = CreditType.objects.get_or_create(
      name='editing', defaults={'sort_code': 100})[0]
    for name in names:
        StoryCredit.objects.create(story=credited_story, creator=name,
                                   credit_type=editing)
    story, = [story for story in issue_record(credited_story.issue)[
               'story_set'] if 'credits' in story]
    assert story['credits'].endswith(
      'Len Wein (editing); Len Wein {} {Tony Isabella} (editing)')
    # the name of Len Wein himself is preferred without second anchor
    resolver = Resolver()
    assert resolver.resolve_ref(CreatorNameDetail,
                                Ref('Len Wein')) == names[0]
    assert resolver.resolve_ref(CreatorNameDetail, Ref(
      'Len Wein', disambiguation='', owner='Tony Isabella')) == names[1]


HAND_WRITTEN = '''
number: 99
page_count: 36
page_count_uncertain: true
story_set:
- type: comic story
  title: Written by hand
  page_count: 8.5
  credits: Jane Doe (script) (credited)
  characters: '@Marvel: mainstream [&The ^(Team^) {^#1} [#1 Fan (Cameo)]]
    ;; Ben Parker'
'''


@pytest.mark.django_db
def test_hand_written_yaml_is_imported(importer, credited_story):
    """A YAML file written by hand, names without anchors, is imported."""
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, HAND_WRITTEN.encode(), 'yaml')

    assert 'error' not in response['Location'], _error_text(response)
    issue_revision.refresh_from_db()
    assert (issue_revision.number, issue_revision.page_count,
            issue_revision.page_count_uncertain) == ('99', 36, True)
    story_revision = issue_revision.changeset.storyrevisions.get()
    assert (story_revision.title, story_revision.page_count) == (
      'Written by hand', Decimal('8.5'))
    assert story_revision.characters == 'Ben Parker'
    group, = story_revision.active_groups
    fan, = story_revision.active_characters
    assert (group.group_name.name, group.universe.designation) == (
      'The (Team)', 'mainstream')
    assert (fan.character.name, fan.role.name, fan.universe) == (
      '#1 Fan', 'cameo', group.universe)
    assert list(fan.group_name.all()) == [group.group_name]
    credit, = story_revision.story_credit_revisions.all()
    assert (credit.creator.name, credit.credit_type.name,
            credit.is_credited) == ('Jane Doe', 'script', True)


@pytest.mark.django_db
@pytest.mark.parametrize('view', [import_export.import_issue_from_file,
                                  import_export.import_sequences_from_file])
def test_import_for_an_issue_not_in_the_change(importer, any_added_issue,
                                               view):
    """An import for an issue without a revision in the change finds
    nothing."""
    changeset = Changeset.objects.create(indexer=importer, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    request = _request(importer, 'post', {
      'flatfile': SimpleUploadedFile('issue.csv', b''), 'csv': '1'})

    with pytest.raises(Http404):
        view(request, any_added_issue.id, changeset.id)


def _page_text(response):
    """The text of the error page as the indexer reads it, unescaped."""
    return html.unescape(_error_text(response))


@pytest.mark.django_db
def test_two_errors_of_one_upload_are_one_sentence_each(importer,
                                                        credited_story):
    """
    Two wrong values of one upload are two sentences on the error page, in
    the order of the file, one space between them, never '.;' or '.,'.
    """
    # the form of the sentence is the one of beta, 'does not exist.'
    rows = _load(_export(importer, credited_story.issue.id, 'tsv'), 'tsv')
    header, issue_row, sequence = rows[0], rows[1], rows[2]
    other = list(sequence)
    sequence[header.index('type')] = 'no such type'
    other[header.index('type')] = 'no other type'
    issue_row[header.index('notes')] = 'changed by the import'
    content = '\r\n'.join('\t'.join(row) for row in
                          [header, issue_row, sequence, other]) + '\r\n'

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content.encode('utf-8'), 'tsv')

    text = _page_text(response)
    first = 'story type "no such type" does not exist.'
    second = 'story type "no other type" does not exist.'
    assert first in text and second in text
    end = text.index(first) + len(first)
    assert end < text.index(second)
    assert text[end] == ' ' and text[end + 1] != ' '
    assert '.;' not in text and '.,' not in text
    assert not issue_revision.changeset.storyrevisions.exists()
    issue_revision.refresh_from_db()
    assert issue_revision.notes != 'changed by the import'


# the fields of an issue and of a sequence of format 1.0, as GCD read
# them from JSON and YAML files before format 2.0
ISSUE_KEYS_1_0 = ['number', 'volume', 'indicia_publisher', 'brand_emblem',
                  'publication_date', 'key_date', 'indicia_frequency',
                  'price', 'page_count', 'editing', 'isbn', 'notes',
                  'barcode', 'on_sale_date', 'title', 'indicia_printer',
                  'rating', 'reprint_notes', 'keywords']
SEQUENCE_KEYS_1_0 = ['title', 'type', 'feature', 'page_count', 'script',
                     'pencils', 'inks', 'colors', 'letters', 'editing',
                     'genre', 'characters', 'job_number', 'reprint_notes',
                     'synopsis', 'notes', 'keywords', 'first_line']


@pytest.mark.django_db
def test_a_variant_with_two_sequences_is_refused(importer, credited_story):
    """
    A variant of a YAML file of format 1.0 with two cover sequences is
    refused, as GCD said before, and no issue is added.
    """
    issue = credited_story.issue
    variant = dict(zip(ISSUE_KEYS_1_0, [issue.number] + LEGACY_ISSUE[1:]))
    variant.update({'variant_name': 'Sketch Cover',
                    'variant_cover_status': 'artwork difference'})
    cover = dict(zip(SEQUENCE_KEYS_1_0, LEGACY_STORIES[1] + [''] * 8))
    variant['story_set'] = [cover, dict(cover)]
    content = yaml.safe_dump({'issue_set': [variant]}).encode()

    response = import_export.import_issues_to_series(
      _request(importer, 'post', {
        'file': SimpleUploadedFile('issues.yaml', content), 'yaml': '1'}),
      issue.series.id)

    assert 'error' in response['Location']
    assert 'has more than one story.' in _page_text(response)
    assert not Changeset.objects.filter(
      change_type=CTYPES['issue_add'], indexer=importer).exists()


@pytest.mark.django_db
def test_an_invalid_on_sale_date_is_quoted_as_today(importer,
                                                    credited_story):
    """
    An on-sale date which does not exist, field 14 of an issue line of
    Indexing Offline, is quoted as GCD did before; the issue is unchanged.
    """
    issue_line = list(LEGACY_ISSUE)
    issue_line[13] = '2020-13-45'
    content = ''.join('\t'.join(row) + '\r\n'
                      for row in [issue_line] + LEGACY_STORIES)

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content.encode('utf-8'), 'tsv')

    assert 'error' in response['Location']
    assert "on-sale_date '2020-13-45' is invalid." in _page_text(response)
    assert not issue_revision.changeset.storyrevisions.exists()
    issue_revision.refresh_from_db()
    issue = credited_story.issue
    assert (issue_revision.number, issue_revision.notes) == (issue.number,
                                                             issue.notes)
    assert (issue_revision.month_on_sale,
            issue_revision.day_on_sale) != (13, 45)


@pytest.mark.django_db
def test_an_invalid_variant_cover_status_is_quoted_as_today(importer,
                                                            credited_story):
    """
    A variant row of 21 cells with a cover status which does not exist is
    quoted as GCD did before, the status in capitals with underscores; no
    issue is added.
    """
    issue = credited_story.issue
    variant = [issue.number] + LEGACY_ISSUE[1:] + ['Sketch Cover',
                                                   'sometimes different']
    assert len(variant) == 21

    response = _import_rows_to_series(importer, issue.series, [variant])

    assert 'error' in response['Location']
    # the wording of beta, upstream/beta apps/oi/import_export.py 527-531:
    # the sentence ends at 'is invalid.', no candidates are listed
    assert "variant_cover_status 'SOMETIMES_DIFFERENT' is invalid." in \
        _page_text(response)
    assert 'candidates' not in _page_text(response)
    assert not Changeset.objects.filter(
      change_type=CTYPES['issue_add'], indexer=importer).exists()


@pytest.mark.django_db
def test_a_variant_cover_typed_with_capitals_is_read_as_today(
      importer, credited_story):
    """
    The cover row after a variant is read whatever the case of its type,
    as GCD did before: 'Cover' is the cover of the variant.
    """
    issue = credited_story.issue
    variant = [issue.number] + LEGACY_ISSUE[1:] + ['Sketch Cover',
                                                   'artwork difference']
    cover = list(LEGACY_STORIES[1])
    cover[1] = 'Cover'

    response = _import_rows_to_series(importer, issue.series,
                                      [variant, cover])

    assert 'error' not in response['Location'], _page_text(response)
    sketch = Changeset.objects.get(change_type=CTYPES['issue_add'],
                                   indexer=importer).issuerevisions.get()
    assert sketch.variant_name == 'Sketch Cover'
    story_revision, = sketch.changeset.storyrevisions.all()
    assert story_revision.type.name == 'cover'


@pytest.mark.django_db
def test_the_download_of_today_has_the_fields_of_indexing_offline(
      importer, story_with_characters, client):
    """
    The (TSV) download of today has the 19 fields of an issue line of
    Indexing Offline, the age guidelines the 17th, and the 18 fields of a
    sequence line, the first line the last.
    """
    issue = story_with_characters.issue
    assert issue.series.has_rating
    Issue.objects.filter(id=issue.id).update(rating='All Ages',
                                             no_rating=False)
    Story.objects.filter(id=story_with_characters.id).update(
      first_line='It was a dark night.')
    client.force_login(importer)

    response = client.get(reverse('export_issue', args=[issue.id]))

    assert response.status_code == 200
    lines = response.content.decode('utf-8').split('\r\n')
    issue_line = lines[0].split('\t')
    sequence_line = lines[1].split('\t')
    assert len(issue_line) == 19
    assert issue_line[16] == 'All Ages'
    assert len(sequence_line) == 18
    assert sequence_line[17] == 'It was a dark night.'


# the media types of the four formats: RFC 4180, the IANA registration of
# text/tab-separated-values, RFC 8259 and RFC 9512
MEDIA_TYPES = {'csv': 'text/csv', 'tsv': 'text/tab-separated-values',
               'json': 'application/json', 'yaml': 'application/yaml'}


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('revision', [False, True])
def test_the_format_2_0_files_keep_accents_and_their_type(
      importer, credited_story, client, file_format, revision):
    """
    The files of format 2.0, of the issue and of its preview, keep an
    accented title as written, in UTF-8 and without escapes, and are sent
    with the media type of their format and the charset utf-8.
    """
    title = "Citt\u00e0 d'estate, n\u00b0 1 \u00e8 l\u00ec"
    issue = credited_story.issue
    assert issue.series.has_issue_title
    Issue.objects.filter(id=issue.id).update(title=title, no_title=False)
    issue = Issue.objects.get(id=issue.id)
    view_name, object_id = 'export_issue_record_', issue.id
    if revision:
        changeset = Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
        view_name = 'export_issue_revision_record_'
        object_id = IssueRevision.clone(issue, changeset).id
    client.force_login(importer)

    response = client.get(reverse(view_name + file_format,
                                  args=[object_id]))

    assert response.status_code == 200
    assert response['Content-Type'].replace(' ', '').lower() == \
        MEDIA_TYPES[file_format] + ';charset=utf-8'
    text = response.content.decode('utf-8')
    assert title in text
    assert '\\u' not in text and '\\x' not in text


def _names_of_sequence(number, language, other_language):
    """
    The names of sequence <number>, each with a namesake, so that no name
    of another sequence or from a cache stands for them: Creator <n> with
    a signature, Feature <n> with its official name and a logo, a story
    arc, Group <n> with its member Character <n>, whose civilian identity
    is Civilian <n>.
    """
    from apps.gcd.models import (
        CharacterRelation, CharacterRelationType, Feature, FeatureLogo,
        FeatureNameDetail, FeatureType, GroupMembership,
        GroupMembershipType, StoryArc)
    script = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})[0]
    # Creator <n> and a namesake with another disambiguation
    creators = [Creator.objects.create(
                  gcd_official_name='Creator %d' % number,
                  sort_name='Creator %d' % number, bio='',
                  disambiguation='%s %d' % (role, number))
                for role in ('writer', 'artist')]
    creator_names = [CreatorNameDetail.objects.create(
                       name='Creator %d' % number, creator=creator,
                       in_script=script) for creator in creators]
    # Feature <n> and a namesake in another language
    feature_type = FeatureType.objects.get_or_create(name='Test Type')[0]
    features = [Feature.objects.create(
                  name='Feature %d' % number,
                  sort_name='Feature %d' % number, genre='',
                  language=feature_language, feature_type=feature_type,
                  description='', notes='')
                for feature_language in (language, other_language)]
    feature_names = [FeatureNameDetail.objects.create(
                       name=feature.name, sort_name=feature.name,
                       feature=feature, is_official_name=True)
                     for feature in features]
    logo = FeatureLogo.objects.create(name='Logo %d' % number,
                                      sort_name='Logo %d' % number,
                                      notes='')
    logo.feature.set([features[0]])

    def character(name, disambiguation=''):
        """The official name of a new character of the language."""
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, is_official_name=True,
          character=Character.objects.create(
            name=name, sort_name=name, disambiguation=disambiguation,
            language=language, description='', notes=''))

    group = Group.objects.create(
      name='Group %d' % number, sort_name='Group %d' % number,
      language=language, description='', notes='')
    member, civilian = (character('Character %d' % number),
                        character('Civilian %d' % number))
    character('Character %d' % number, 'namesake %d' % number)
    CharacterRelation.objects.create(
      from_character=member.character, to_character=civilian.character,
      notes='', relation_type=CharacterRelationType.objects.get_or_create(
        id=2, defaults={'type': 'alias of',
                        'reverse_type': 'secret identity of'})[0])
    GroupMembership.objects.create(
      character=member.character, group=group, notes='',
      membership_type=GroupMembershipType.objects.get_or_create(
        type='member', defaults={'reverse_type': 'has member'})[0])
    return {
      'creator': creator_names[0],
      'signature': CreatorSignature.objects.create(
        name='C. %d' % number, creator=creators[0], notes=''),
      'credit_type': CreditType.objects.get_or_create(
        name='script', defaults={'sort_code': 1})[0],
      'feature': features[0], 'feature_name': feature_names[0],
      'logo': logo,
      'story_arc': StoryArc.objects.create(
        name='Arc %d' % number, sort_name='Arc %d' % number,
        language=language, description='', notes=''),
      'group_name': GroupNameDetail.objects.create(
        name=group.name, group=group, is_official_name=True),
      'member': member, 'civilian': civilian}


def _add_sequence(issue, changeset, number, language, other_language):
    """
    Sequence <number> of the issue with its names, or, with a changeset,
    the same sequence added in the change as revisions; its keywords
    'beta <n>' and 'Alpha <n>', in the revision as GCD keeps them; the
    official name of its feature as its feature name, a field the file of
    format 2.0 writes.
    """
    from apps.gcd.models import StoryGroup, StoryType
    from apps.oi.models import (StoryCharacterRevision, StoryCreditRevision,
                                StoryGroupRevision)
    names = _names_of_sequence(number, language, other_language)
    values = {'issue': issue, 'sequence_number': number,
              'type': StoryType.objects.get(name='comic story'),
              'title': 'Story %d' % number, 'page_count': Decimal(8)}
    if changeset:
        story = StoryRevision.objects.create(
          changeset=changeset, keywords='Alpha %d; beta %d' % (number, number),
          **values)
        link = {'story_revision': story, 'changeset': changeset}
        credit, group, appearance = (StoryCreditRevision, StoryGroupRevision,
                                     StoryCharacterRevision)
    else:
        story = Story.objects.create(**values)
        story.keywords.add('beta %d' % number, 'Alpha %d' % number)
        link = {'story': story}
        credit, group, appearance = StoryCredit, StoryGroup, StoryCharacter
    story.feature_object.set([names['feature']])
    story.feature_name.set([names['feature_name']])
    story.feature_logo.set([names['logo']])
    story.story_arc.set([names['story_arc']])
    credit.objects.create(creator=names['creator'], is_signed=True,
                          signature=names['signature'],
                          credit_type=names['credit_type'], **link)
    group.objects.create(group_name=names['group_name'], notes='', **link)
    for name in (names['member'], names['civilian']):
        character = appearance.objects.create(character=name, notes='',
                                              **link)
        if name == names['member']:
            character.group_name.set([names['group_name']])


def _download(client, view_name, object_id):
    """The text of the file of the view, and the queries it ran."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse(view_name, args=[object_id]))
    assert response.status_code == 200
    return response.content.decode('utf-8'), len(queries)


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', ['tsv', 'json'])
@pytest.mark.parametrize('revision', [False, True])
def test_the_format_2_0_download_reads_as_much_for_20_sequences_as_for_1(
      importer, any_added_issue, any_language, client, file_format,
      revision):
    """
    The file of format 2.0 of an issue, or of its preview, with 20
    sequences runs as many queries as with 1, each sequence with names of
    its own, and still names the creator with the disambiguation which
    the namesake asks for and lists the keywords in the order GCD shows.
    """
    other_language = Language.objects.get_or_create(
      code='XZY', name='Other Language')[0]
    issue = Issue.objects.get(id=any_added_issue.id)
    IssueCredit.objects.create(
      issue=issue, creator=CreatorNameDetail.objects.create(
        name='Some Editor', in_script=Script.objects.get_or_create(
          id=Script.LATIN_PK, defaults={'code': 'Latn',
                                        'number': Script.LATIN_PK,
                                        'name': 'Latin'})[0],
        creator=Creator.objects.create(gcd_official_name='Some Editor',
                                       sort_name='Editor, Some', bio='')),
      credit_type=CreditType.objects.get_or_create(
        name='editing', defaults={'sort_code': 100})[0],
      credited_as='', credit_name='', sourced_by='')
    view_name, object_id = 'export_issue_record_' + file_format, issue.id
    changeset = None
    if revision:
        changeset = Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
        view_name = 'export_issue_revision_record_' + file_format
        object_id = IssueRevision.clone(issue, changeset).id
    _add_sequence(issue, changeset, 1, any_language, other_language)
    client.force_login(importer)
    # the first request fills the caches of the process
    _download(client, view_name, object_id)
    text, few = _download(client, view_name, object_id)
    assert 'Creator 1 {writer 1}' in text

    for number in range(2, 21):
        _add_sequence(issue, changeset, number, any_language,
                      other_language)
    text, many = _download(client, view_name, object_id)

    assert 'Creator 20 {writer 20}' in text
    assert 'Alpha 20; beta 20' in text
    assert many == few


@pytest.mark.django_db
def test_an_invalid_variant_cover_status_of_format_2_0_lists_the_names(
      importer, credited_story):
    """
    A file of format 2.0 with a cover status which does not exist is
    refused with the three names GCD has (apps/gcd/models/issue.py,
    VCS_Codes), unlike a row of format 1.0, whose sentence ends at
    'is invalid.' as on beta; the issue is unchanged.
    """
    data = _load(_export(importer, credited_story.issue.id, 'json'),
                 'json')
    data['variant_cover_status'] = 'SOMETIMES_DIFFERENT'
    data['notes'] = 'changed by the import'

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, json.dumps(data).encode('utf-8'),
      'json')

    text = _page_text(response)
    assert "variant_cover_status 'SOMETIMES_DIFFERENT' is invalid" in text
    assert 'candidates: NO_DIFFERENCE | ONLY_SCAN_DIFFERENCE | ' \
        'ARTWORK_DIFFERENCE.' in text
    issue_revision.refresh_from_db()
    assert issue_revision.notes != 'changed by the import'


def _file_of(user, issue, file_format, revision):
    """
    The file of format 2.0 of the issue, or of a preview of it in a new
    change of the user, as text.
    """
    object_id = issue.id
    if revision:
        changeset = Changeset.objects.create(
          indexer=user, state=states.OPEN, change_type=CTYPES['issue'])
        object_id = IssueRevision.clone(issue, changeset).id
    return _export(user, object_id, file_format,
                   revision=revision).decode('utf-8')


@pytest.mark.django_db
def test_the_keywords_of_a_sequence_are_in_the_order_gcd_shows(
      importer, credited_story):
    """
    The keywords of a sequence are in the order of get_keywords of beta
    (apps/oi/models.py, order_by('name') in the database, which ignores
    case): 'beta' before 'Zeta', though 'Z' comes before 'b' as a
    character code.
    """
    credited_story.keywords.set(['beta', 'Zeta'])

    text = _file_of(importer, credited_story.issue, 'json', False)

    assert '"keywords": "beta; Zeta"' in text


@pytest.mark.django_db
@pytest.mark.parametrize('revision', [False, True])
def test_the_keywords_of_the_issue_are_in_the_file(importer, credited_story,
                                                   revision):
    """
    The keywords of the issue, field 19 of an issue line of Indexing
    Offline, are in the file of format 2.0 of the issue and of its
    preview, in the order GCD shows them.
    """
    issue = credited_story.issue
    issue.keywords.set(['beta word', 'Zeta word'])

    text = _file_of(importer, issue, 'json', revision)

    assert '"keywords": "beta word; Zeta word"' in text


@pytest.mark.django_db
def test_the_keywords_of_the_sequences_are_read_without_a_manager_each(
      importer, any_added_issue, any_language, monkeypatch):
    """
    The keywords of the sequences of the file of format 2.0 are read for
    all the sequences together, without a taggit manager for each
    sequence, so that the managers stay as many for 20 sequences as for 1
    (speed rule: the work of a request constant in the items; 0.165 s of
    1.35 s for the keywords of the 1262 sequences of issue 2215941). Each
    sequence keeps its keywords in the order GCD shows them, 'Alpha <n>'
    before 'beta <n>', and a sequence without keywords has none.
    """
    from taggit.managers import _TaggableManager
    other_language = Language.objects.get_or_create(
      code='XZY', name='Other Language')[0]
    issue = Issue.objects.get(id=any_added_issue.id)
    managers = []
    create = _TaggableManager.__init__

    def counted(self, *args, **kwargs):
        """_TaggableManager.__init__, each manager created counted."""
        managers.append(kwargs.get('instance'))
        create(self, *args, **kwargs)

    monkeypatch.setattr(_TaggableManager, '__init__', counted)
    _add_sequence(issue, None, 1, any_language, other_language)
    managers.clear()
    rows = _load(_export(importer, issue.id, 'tsv'), 'tsv')
    few = len(managers)
    assert [row[rows[0].index('keywords')] for row in rows
            if row[0] == 'sequence'] == ['Alpha 1; beta 1']

    for number in range(2, 21):
        _add_sequence(issue, None, number, any_language, other_language)
    Story.objects.get(issue=issue, sequence_number=2).keywords.clear()
    managers.clear()
    rows = _load(_export(importer, issue.id, 'tsv'), 'tsv')

    assert [row[rows[0].index('keywords')] for row in rows
            if row[0] == 'sequence'] == [
              '' if number == 2 else 'Alpha %d; beta %d' % (number, number)
              for number in range(1, 21)]
    assert few > 0
    assert len(managers) == few, managers


@pytest.mark.django_db
def test_a_sequence_has_only_its_own_keywords(importer, any_added_issue):
    """
    The keywords field of a sequence holds only the keywords of that
    sequence, not those of an issue, a series or another tagged record
    whose id is the id of the sequence: the tagged items of all the
    records share one table, told apart by their type (on GCD the ids of
    the issues and of the sequences overlap). The issue keeps its own
    keywords in its own field.
    """
    from apps.gcd.models import StoryType
    issue = Issue.objects.get(id=any_added_issue.id)
    # a sequence with the id of its issue
    story = Story.objects.create(
      id=issue.id, issue=issue, sequence_number=1, title='Story 1',
      type=StoryType.objects.get(name='comic story'),
      page_count=Decimal(8))
    story.keywords.set(['Story word'])
    issue.keywords.set(['Issue word'])

    rows = _load(_export(importer, issue.id, 'tsv'), 'tsv')

    column = rows[0].index('keywords')
    assert [row[column] for row in rows if row[0] == 'sequence'] == [
      'Story word']
    assert [row[column] for row in rows if row[0] == 'issue'] == [
      'Issue word']


# the relations whose rows a download of format 2.0 reads with the
# sequences: the groups and appearances of a sequence or of its revision,
# and the groups and group names of an appearance
SEQUENCE_RELATIONS = {
  ('Story', 'appearing_groups'), ('Story', 'appearing_characters'),
  ('StoryRevision', 'story_group_revisions'),
  ('StoryRevision', 'story_character_revisions'),
  ('StoryCharacter', 'group'), ('StoryCharacter', 'group_name'),
  ('StoryCharacterRevision', 'group'),
  ('StoryCharacterRevision', 'group_name')}


@pytest.mark.django_db
@pytest.mark.parametrize('revision', [False, True])
def test_the_groups_and_appearances_are_read_without_a_manager_each(
      importer, any_added_issue, any_language, monkeypatch, revision):
    """
    The groups and appearances of the sequences in the file of format 2.0
    of an issue, or of its preview, and the groups and group names of
    each appearance, are read as lists with the sequences, without a
    related manager for each sequence or appearance, so that these
    managers stay as many for 20 sequences as for 1 (speed rule: the work
    of a request constant in the items; 13698 managers for the 445
    sequences and 2978 appearances of issue 2386191). Each sequence keeps
    its group, its member linked to the group by its name, and the
    civilian identity of the member.
    """
    from django.db.models.fields.related_descriptors import (
        ReverseManyToOneDescriptor)
    other_language = Language.objects.get_or_create(
      code='XZY', name='Other Language')[0]
    issue = Issue.objects.get(id=any_added_issue.id)
    object_id, changeset = issue.id, None
    if revision:
        changeset = Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
        object_id = IssueRevision.clone(issue, changeset).id
    managers = []
    get = ReverseManyToOneDescriptor.__get__

    def counted(self, instance, cls=None):
        """
        ReverseManyToOneDescriptor.__get__ (also of the many-to-many
        relations), each manager of SEQUENCE_RELATIONS counted.
        """
        if instance is not None:
            name = self.field.name if getattr(self, 'reverse', True) is \
                False else self.rel.get_accessor_name()
            if (type(instance).__name__, name) in SEQUENCE_RELATIONS:
                managers.append((type(instance).__name__, name))
        return get(self, instance, cls)

    monkeypatch.setattr(ReverseManyToOneDescriptor, '__get__', counted)
    _add_sequence(issue, changeset, 1, any_language, other_language)
    # the first request fills the caches of the process
    _export(importer, object_id, 'tsv', revision=revision)
    managers.clear()
    _export(importer, object_id, 'tsv', revision=revision)
    few = list(managers)

    for number in range(2, 21):
        _add_sequence(issue, changeset, number, any_language,
                      other_language)
    managers.clear()
    rows = _load(_export(importer, object_id, 'tsv', revision=revision),
                 'tsv')
    many = list(managers)

    column = rows[0].index('characters')
    assert [row[column] for row in rows if row[0] == 'sequence'] == [
      '&Group %d [Character %d [Civilian %d]]' % (number, number, number)
      for number in range(1, 21)]
    # the count sees a manager of these relations when one is made
    appearance = (StoryCharacter if not revision else
                  StoryCharacter._meta.apps.get_model(
                    'oi', 'StoryCharacterRevision')).objects.first()
    appearance.group_name.all()
    assert managers[-1][1] == 'group_name'
    assert len(many) == len(few), Counter(many)


@pytest.mark.django_db
@pytest.mark.parametrize('revision', [False, True])
def test_deleted_rows_stay_out_of_the_format_2_0_file(
      importer, any_added_issue, any_language, revision):
    """
    A credit, a group and an appearance marked deleted are not in the file
    of format 2.0 of the issue or of its preview, as the issue page leaves
    them out; the appearance which is not deleted is still there.
    """
    other_language = Language.objects.get_or_create(
      code='XZY', name='Other Language')[0]
    issue = Issue.objects.get(id=any_added_issue.id)
    changeset = None
    if revision:
        changeset = Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
        IssueRevision.clone(issue, changeset)
    _add_sequence(issue, changeset, 1, any_language, other_language)
    if revision:
        story = changeset.storyrevisions.get()
        rows = [story.story_credit_revisions.all(),
                story.story_group_revisions.all(),
                story.story_character_revisions.filter(
                  character__name='Civilian 1')]
    else:
        story = issue.active_stories().get()
        rows = [story.credits.all(), story.appearing_groups.all(),
                story.appearing_characters.filter(
                  character__name='Civilian 1')]
    for queryset in rows:
        assert queryset.update(deleted=True) == 1

    object_id = changeset.issuerevisions.get().id if revision else issue.id

    text = _export(importer, object_id, 'tsv',
                   revision=revision).decode('utf-8')

    sequence = [line for line in text.split('\r\n')
                if 'Story 1' in line]
    assert len(sequence) == 1
    assert 'Character 1' in sequence[0]
    assert 'Creator 1' not in sequence[0]
    assert 'Civilian 1' not in sequence[0]
    # '&&Group 1' after Character 1 is the group of the appearance, which
    # is not deleted; '&Group 1' on its own is the deleted group row
    assert not re.search('(?<!&)&Group 1', sequence[0])


@pytest.mark.django_db
@pytest.mark.parametrize('revision', [False, True])
def test_a_deleted_credit_of_the_issue_stays_out_of_the_format_2_0_file(
      importer, any_added_issue, revision):
    """
    A credit of the issue itself marked deleted, on the issue or as a
    credit removed in the change of the preview, is not in the file of
    format 2.0, as the issue page leaves it out (Issue.active_credits);
    the credit which is not deleted is still there.
    """
    issue = Issue.objects.get(id=any_added_issue.id)
    script = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})[0]
    editing = CreditType.objects.get_or_create(
      name='editing', defaults={'sort_code': 100})[0]
    for name in ('Kept Editor', 'Gone Editor'):
        IssueCredit.objects.create(
          issue=issue, credit_type=editing, credited_as='', credit_name='',
          sourced_by='', creator=CreatorNameDetail.objects.create(
            name=name, in_script=script, creator=Creator.objects.create(
              gcd_official_name=name, sort_name=name, bio='')))
    object_id = issue.id
    if revision:
        changeset = Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
        issue_revision = IssueRevision.clone(issue, changeset)
        object_id = issue_revision.id
        # the credits of the issue in the change, as the edit of the issue
        # clones them (IssueRevision._do_create_dependent_revisions)
        for credit in issue.active_credits:
            IssueCreditRevision.objects.create(
              changeset=changeset, issue_revision=issue_revision,
              issue_credit=credit, creator=credit.creator,
              credit_type=credit.credit_type, credited_as='', credit_name='',
              sourced_by='')
        credits = issue_revision.issue_credit_revisions
    else:
        credits = issue.credits
    assert credits.filter(creator__name='Gone Editor').update(
      deleted=True) == 1

    text = _export(importer, object_id, 'tsv',
                   revision=revision).decode('utf-8')

    assert 'Kept Editor' in text
    assert 'Gone Editor' not in text


@pytest.mark.django_db
@pytest.mark.parametrize('revision', [False, True])
def test_the_format_2_0_file_reads_only_the_credits_of_its_sequences(
      importer, any_added_issue, any_language, monkeypatch, revision):
    """
    The file of format 2.0 of an issue, or of its preview, reads the
    credits of its own sequences only, not those of a sequence of another
    issue: the catalog has tens of millions of credits, and a request
    reads few rows for few items (speed rule: the work of a request
    constant in the items; RecordWriter._read reads the credits of all
    the sequences of the issue in one query). The file alone cannot show
    it, since each credit goes to its own sequence, so the credits given
    to RecordWriter._set_credit_objects, which sets their creators, are
    recorded on their way to it.
    """
    from apps.oi.interchange import RecordWriter
    other_language = Language.objects.get_or_create(
      code='XZY', name='Other Language')[0]
    issue = Issue.objects.get(id=any_added_issue.id)
    # another issue of the series, a copy of the fields of this one
    other_issue = Issue.objects.get(id=issue.id)
    other_issue.pk = other_issue.id = None
    other_issue.number = '43'
    other_issue.sort_code = issue.sort_code + 1
    other_issue.save()
    object_id, changeset, other_changeset = issue.id, None, None
    if revision:
        changeset, other_changeset = [Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
          for change in range(2)]
        object_id = IssueRevision.clone(issue, changeset).id
    _add_sequence(issue, changeset, 1, any_language, other_language)
    _add_sequence(other_issue, other_changeset, 2, any_language,
                  other_language)
    link = 'story_revision_id' if revision else 'story_id'
    own = set((changeset.storyrevisions if revision
               else issue.active_stories()).values_list('id', flat=True))
    given = []
    set_credit_objects = RecordWriter._set_credit_objects

    def record(credits):
        """Records the credits given, then sets their objects."""
        given.extend(credits)
        return set_credit_objects(credits)

    monkeypatch.setattr(RecordWriter, '_set_credit_objects',
                        staticmethod(record))

    text = _export(importer, object_id, 'tsv',
                   revision=revision).decode('utf-8')

    assert 'Creator 1' in text
    assert {getattr(credit, link) for credit in given
            if hasattr(credit, link)} == own


@pytest.mark.django_db
def test_an_on_sale_date_without_year_comes_back(importer, credited_story):
    """
    An on-sale date of which only month and day are known, as the wiki
    page On-sale_date allows, is written '????-02-29' as beta writes it
    and imports back as the same date: a day which exists in some year.
    """
    issue = credited_story.issue
    # the issue keeps the date as text, the year unknown as '????'
    Issue.objects.filter(id=issue.id).update(on_sale_date='????-02-29')
    issue = Issue.objects.get(id=issue.id)

    content = _export(importer, issue.id, 'tsv')
    assert '????-02-29' in content.decode('utf-8')
    response, issue_revision = _import_into_new_changeset(
      importer, issue, content, 'tsv')

    assert 'error' not in response['Location']
    issue_revision.refresh_from_db()
    assert (issue_revision.year_on_sale, issue_revision.month_on_sale,
            issue_revision.day_on_sale) == (None, 2, 29)


@pytest.mark.django_db
def test_civilian_identities_tell_namesakes_apart_in_one_file(
      importer, any_added_issue, any_language):
    """
    Two heroes whose civilian identities have the same name are written
    with the short name of each identity, as the issue page shows
    'Batman [Bruce Wayne]'; the identity alone in a sequence keeps its
    disambiguation, as the name alone is not unique; the file imports
    back to the same characters.
    """
    from apps.gcd.models import (CharacterRelation, CharacterRelationType,
                                 StoryType)
    from apps.oi.models import StoryCharacterRevision
    issue = Issue.objects.get(id=any_added_issue.id)

    def character(name, disambiguation=''):
        """The official name of a new character of the language."""
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, is_official_name=True,
          character=Character.objects.create(
            name=name, sort_name=name, disambiguation=disambiguation,
            language=any_language, description='', notes=''))

    heroes = [character('Hero A'), character('Hero B')]
    civilians = [character('Civilian', 'first'),
                 character('Civilian', 'second')]
    relation_type = CharacterRelationType.objects.get_or_create(
      id=2, defaults={'type': 'alias of',
                      'reverse_type': 'secret identity of'})[0]
    for hero, civilian in zip(heroes, civilians):
        CharacterRelation.objects.create(
          from_character=hero.character, to_character=civilian.character,
          notes='', relation_type=relation_type)
    appearances = [[heroes[0], civilians[0]], [heroes[1], civilians[1]],
                   [civilians[0]]]
    for number, names in enumerate(appearances, start=1):
        story = Story.objects.create(
          issue=issue, sequence_number=number, title='Story %d' % number,
          type=StoryType.objects.get(name='comic story'),
          page_count=Decimal(8))
        for name in names:
            StoryCharacter.objects.create(story=story, character=name,
                                          notes='')

    content = _export(importer, issue.id, 'tsv')

    rows = _load(content, 'tsv')
    column = rows[0].index('characters')
    sequences = [row for row in rows[1:]
                 if len(row) > column and row[0] == 'sequence']
    assert [row[column] for row in sequences] == [
      'Hero A [Civilian]', 'Hero B [Civilian]', 'Civilian {first}']
    changeset = Changeset.objects.create(indexer=importer, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    IssueRevision.clone(issue, changeset)
    response = import_export.import_sequences_from_file(
      _request(importer, 'post', {
        'flatfile': SimpleUploadedFile('issue.tsv', content), 'tab': '1'}),
      issue.id, changeset.id)
    assert 'error' not in response['Location']
    imported = [set(StoryCharacterRevision.objects.filter(
                      story_revision=story).values_list('character_id',
                                                        flat=True))
                for story in changeset.storyrevisions.order_by(
                  'sequence_number')]
    assert imported == [{name.id for name in names}
                        for names in appearances]


@pytest.mark.django_db
def test_a_name_of_many_sequences_is_worked_out_as_often_as_for_one(
      importer, any_added_issue, monkeypatch):
    """
    The name of a creator credited in 20 sequences is worked out as often
    as when credited in 1: the work of a download does not grow with the
    sequences for one name (speed rule: the work of a request constant in
    the items). The creator has a disambiguation and no namesake, so
    every sequence names it without the braces, which only a namesake
    asks for (text of #784, "Files").
    """
    from apps.gcd.models import StoryType
    issue = Issue.objects.get(id=any_added_issue.id)
    creator = CreatorNameDetail.objects.create(
      name='Solo Creator', in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn',
                                      'number': Script.LATIN_PK,
                                      'name': 'Latin'})[0],
      creator=Creator.objects.create(gcd_official_name='Solo Creator',
                                     sort_name='Creator, Solo', bio='',
                                     disambiguation='solo'))
    credit_type = CreditType.objects.get_or_create(
      name='script', defaults={'sort_code': 1})[0]

    def add_sequence(number):
        """Sequence <number>, credited to Solo Creator for the script."""
        story = Story.objects.create(
          issue=issue, sequence_number=number, title='Story %d' % number,
          type=StoryType.objects.get(name='comic story'),
          page_count=Decimal(8))
        StoryCredit.objects.create(
          story=story, creator=creator, credit_type=credit_type,
          credited_as='', signed_as='', sourced_by='', credit_name='')

    calls = []
    resolve_ref = Resolver.resolve_ref

    def counted(self, *args, **kwargs):
        """Resolver.resolve_ref, each call counted."""
        calls.append(args)
        return resolve_ref(self, *args, **kwargs)

    monkeypatch.setattr(Resolver, 'resolve_ref', counted)
    add_sequence(1)
    # the first request fills the caches of the process
    _export(importer, issue.id, 'tsv')
    calls.clear()
    _export(importer, issue.id, 'tsv')
    few = len(calls)
    for number in range(2, 21):
        add_sequence(number)
    calls.clear()
    content = _export(importer, issue.id, 'tsv')
    many = len(calls)

    rows = _load(content, 'tsv')
    sequences = [row for row in rows if row[0] == 'sequence']
    assert len(sequences) == 20
    for row in sequences:
        assert 'Solo Creator (script)' in row
        assert not any('Solo Creator {solo}' in cell for cell in row)
    assert many == few


@pytest.mark.django_db
def test_a_sequence_is_not_written_again_for_the_lookups_of_another(
      importer, any_added_issue, any_language, monkeypatch):
    """
    The sequences whose names are all read are not written again while a
    sequence with a civilian identity, whose names take more rounds of
    lookups, is still written: the work of a download grows with the
    sequences, not with the sequences times the rounds (speed rule: the
    work of a request constant in the items). The identity is still
    written as the issue page shows it, 'Hero [Civilian]' (text of #784,
    "Files").
    """
    from apps.gcd.models import (CharacterRelation, CharacterRelationType,
                                 StoryType)
    from apps.oi.interchange import RecordWriter
    issue = Issue.objects.get(id=any_added_issue.id)
    story_type = StoryType.objects.get(name='comic story')

    def character(name, disambiguation=''):
        """The official name of a new character of the language."""
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, is_official_name=True,
          character=Character.objects.create(
            name=name, sort_name=name, disambiguation=disambiguation,
            language=any_language, description='', notes=''))

    for number in range(1, 21):
        Story.objects.create(issue=issue, sequence_number=number,
                             title='Plain %d' % number, type=story_type,
                             page_count=Decimal(8))
    calls = []
    record = RecordWriter._record

    def counted(self, data_object, *args, **kwargs):
        """RecordWriter._record, each record of a plain sequence counted."""
        if getattr(data_object, 'title', '').startswith('Plain'):
            calls.append(data_object.title)
        return record(self, data_object, *args, **kwargs)

    monkeypatch.setattr(RecordWriter, '_record', counted)
    _export(importer, issue.id, 'tsv')
    plain = len(calls)

    hero, civilian = character('Hero'), character('Civilian')
    character('Civilian', 'other')
    CharacterRelation.objects.create(
      from_character=hero.character, to_character=civilian.character,
      notes='', relation_type=CharacterRelationType.objects.get_or_create(
        id=2, defaults={'type': 'alias of',
                        'reverse_type': 'secret identity of'})[0])
    story = Story.objects.create(issue=issue, sequence_number=21,
                                 title='Story 21', type=story_type,
                                 page_count=Decimal(8))
    for name in (hero, civilian):
        StoryCharacter.objects.create(story=story, character=name, notes='')
    calls.clear()
    content = _export(importer, issue.id, 'tsv')

    rows = _load(content, 'tsv')
    column = rows[0].index('characters')
    assert [row[column] for row in rows
            if row[0] == 'sequence' and 'Story 21' in row] == [
      'Hero [Civilian]']
    assert len(calls) == plain


@pytest.mark.django_db
def test_each_record_is_written_at_most_twice(importer, any_added_issue,
                                              any_language, monkeypatch):
    """
    The names and the civilian identities which the rows of an issue
    give are read before the first round of lookups, so that a record is
    written at most twice: once while it notes the lookups which depend
    on them, such as the identities of a civilian identity, and once
    final; a record whose names need no further lookup is written once
    (speed rule: every record written again is work of the whole
    download, 1263 records in the largest issue). The names read before
    include the groups of a sequence, the characters, groups and group
    names of its appearances. The file is unchanged: the identity is
    written as the issue page shows it, 'Hero [Civilian]' (text of #784,
    "Files"), the credit by the name of its creator, the member in its
    group and the groups of another character as its qualifiers.
    """
    from apps.gcd.models import (CharacterRelation, CharacterRelationType,
                                 StoryGroup, StoryType)
    from apps.oi.interchange import RecordWriter
    issue = Issue.objects.get(id=any_added_issue.id)
    story_type = StoryType.objects.get(name='comic story')

    def character(name):
        """The official name of a new character of the language."""
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, is_official_name=True,
          character=Character.objects.create(
            name=name, sort_name=name, language=any_language,
            description='', notes=''))

    hero, civilian = character('Hero'), character('Civilian')
    CharacterRelation.objects.create(
      from_character=hero.character, to_character=civilian.character,
      notes='', relation_type=CharacterRelationType.objects.get_or_create(
        id=2, defaults={'type': 'alias of',
                        'reverse_type': 'secret identity of'})[0])
    credited, with_identity, with_groups = [
      Story.objects.create(issue=issue, sequence_number=number,
                           title='Story %d' % number, type=story_type,
                           page_count=Decimal(8)) for number in (1, 2, 3)]
    StoryCredit.objects.create(
      story=credited, credit_type=CreditType.objects.get_or_create(
        name='script', defaults={'sort_code': 1})[0],
      creator=CreatorNameDetail.objects.create(
        name='Solo Writer', in_script=Script.objects.get_or_create(
          id=Script.LATIN_PK, defaults={'code': 'Latn',
                                        'number': Script.LATIN_PK,
                                        'name': 'Latin'})[0],
        creator=Creator.objects.create(gcd_official_name='Solo Writer',
                                       sort_name='Writer, Solo', bio='')),
      credited_as='', signed_as='', sourced_by='', credit_name='')
    for name in (hero, civilian):
        StoryCharacter.objects.create(story=with_identity, character=name,
                                      notes='')

    def group(name):
        """The official name of a new group of the language."""
        return GroupNameDetail.objects.create(
          name=name, is_official_name=True, group=Group.objects.create(
            name=name, sort_name=name, language=any_language,
            description='', notes=''))

    # a group of the sequence with its member, linked by the group, and a
    # character in a group and a group name the sequence does not list
    in_sequence, of_loner, named = (group('Group A'), group('Group B'),
                                    group('Group C'))
    StoryGroup.objects.create(story=with_groups, group_name=in_sequence,
                              notes='')
    member, loner = [
      StoryCharacter.objects.create(story=with_groups,
                                    character=character(name), notes='')
      for name in ('Member', 'Loner')]
    member.group.set([in_sequence.group])
    loner.group.set([of_loner.group])
    loner.group_name.set([named])
    calls = Counter()
    record = RecordWriter._record

    def counted(self, data_object, *args, **kwargs):
        """RecordWriter._record, each call counted for its record."""
        calls[type(data_object).__name__, data_object.id] += 1
        return record(self, data_object, *args, **kwargs)

    monkeypatch.setattr(RecordWriter, '_record', counted)
    rows = _load(_export(importer, issue.id, 'tsv'), 'tsv')

    sequences = [row for row in rows if row[0] == 'sequence']
    assert [row[rows[0].index('characters')] for row in sequences] == [
      '', 'Hero [Civilian]',
      '&Group A (&) [Member]; Loner (&Group B) (&&Group C)']
    assert [row[rows[0].index('credits')] for row in sequences] == [
      'Solo Writer (script)', '', '']
    assert max(calls.values()) <= 2, calls
    assert calls == {('Issue', issue.id): 1, ('Story', credited.id): 1,
                     ('Story', with_identity.id): 2,
                     ('Story', with_groups.id): 1}


@pytest.mark.django_db
def test_the_scopes_of_a_round_are_read_in_one_branch_for_each_scope(
      importer, any_added_issue, any_language, monkeypatch):
    """
    The scopes which the file of format 2.0 asks of the names of a round
    are read in one branch of the query for each model and scope, with
    the names of every sequence, so that the branches stay as many for 20
    sequences as for 1 (speed rule: the queries of a request constant in
    the items; 800 branches for the 2 scopes of an issue of 400
    sequences). Each sequence has a feature with a namesake of another
    language, which the scope of the features of a comic story
    (feature_types) leaves to the language to tell apart; the file still
    names each feature alone.
    """
    other_language = Language.objects.get_or_create(
      code='XZY', name='Other Language')[0]
    issue = Issue.objects.get(id=any_added_issue.id)
    branches = []
    read_scopes = Resolver._read_scopes

    def counted(self, requests):
        """Resolver._read_scopes, the branches of its queries counted."""
        with CaptureQueriesContext(connection) as queries:
            read_scopes(self, requests)
        branches.append(sum(query['sql'].count('UNION ALL') + 1
                            for query in queries))

    monkeypatch.setattr(Resolver, '_read_scopes', counted)
    _add_sequence(issue, None, 1, any_language, other_language)
    rows = _load(_export(importer, issue.id, 'tsv'), 'tsv')
    few = sum(branches)
    assert [row[rows[0].index('feature_object')] for row in rows
            if row[0] == 'sequence'] == ['Feature 1']

    for number in range(2, 21):
        _add_sequence(issue, None, number, any_language, other_language)
    branches.clear()
    rows = _load(_export(importer, issue.id, 'tsv'), 'tsv')

    assert [row[rows[0].index('feature_object')] for row in rows
            if row[0] == 'sequence'] == ['Feature %d' % number
                                         for number in range(1, 21)]
    assert few > 0
    assert sum(branches) == few, branches


@pytest.mark.django_db
def test_features_apart_only_in_accent_or_case_keep_their_names(
      importer, any_added_issue, any_language):
    """
    Features whose names differ only in accent or case, 'Zoe', 'Zoe' with
    an accent and 'ZOE', which the database comparison takes for one name,
    each with a namesake of the type of a letters page, in three sequences
    of one issue: their scope, the features of a comic story
    (feature_types), is read for all of them at once, and each sequence
    still names its own feature alone and reads back to it.
    """
    from apps.gcd.models import Feature, FeatureType, StoryType
    issue = Issue.objects.get(id=any_added_issue.id)
    story_type = StoryType.objects.get(name='comic story')
    types = [FeatureType.objects.get_or_create(
               id=number, defaults={'name': name})[0]
             for number, name in ((1, 'Comic Story'), (2, 'Letters Page'))]
    names = ['Zoe', 'Zoé', 'ZOE']
    features = {}
    for name in names:
        for feature_type in types:
            features[name, feature_type.id] = Feature.objects.create(
              name=name, sort_name=name, genre='', language=any_language,
              feature_type=feature_type, description='', notes='')
    for number, name in enumerate(names, start=1):
        Story.objects.create(
          issue=issue, sequence_number=number, title='Story %d' % number,
          type=story_type, page_count=Decimal(8)).feature_object.set(
            [features[name, 1]])
    exported = _export(importer, issue.id, 'tsv')
    rows = _load(exported, 'tsv')

    assert [row[rows[0].index('feature_object')] for row in rows
            if row[0] == 'sequence'] == names
    response, issue_revision = _import_into_new_changeset(
      importer, issue, exported, 'tsv')
    assert 'error' not in response['Location']
    assert [list(story.feature_object.all()) for story in
            issue_revision.changeset.storyrevisions.order_by(
              'sequence_number')] == [[features[name, 1]] for name in names]


@pytest.mark.django_db
def test_a_name_worked_out_in_a_later_round_reaches_every_sequence(
      importer, any_added_issue):
    """
    Two creators have the name Twin and no disambiguation; only the one
    credited in the issue is used in the series, so the name alone tells
    it apart (text of #784, "Files": the shortest name which reads back).
    The series is read in a later round of lookups than the name: every
    sequence credited to that creator has the name alone, not a longer
    name worked out before the series was read.
    """
    from apps.gcd.models import StoryType
    issue = Issue.objects.get(id=any_added_issue.id)
    script = Script.objects.get_or_create(
      id=Script.LATIN_PK, defaults={'code': 'Latn',
                                    'number': Script.LATIN_PK,
                                    'name': 'Latin'})[0]
    credited, unused = [CreatorNameDetail.objects.create(
                          name='Twin', in_script=script,
                          creator=Creator.objects.create(
                            gcd_official_name=official, sort_name=official,
                            bio=''))
                        for official in ('Alpha Twin', 'Beta Twin')]
    credit_type = CreditType.objects.get_or_create(
      name='script', defaults={'sort_code': 1})[0]
    for number in range(1, 4):
        story = Story.objects.create(
          issue=issue, sequence_number=number, title='Story %d' % number,
          type=StoryType.objects.get(name='comic story'),
          page_count=Decimal(8))
        StoryCredit.objects.create(
          story=story, creator=credited, credit_type=credit_type,
          credited_as='', signed_as='', sourced_by='', credit_name='')

    rows = _load(_export(importer, issue.id, 'tsv'), 'tsv')

    column = rows[0].index('credits')
    assert [row[column] for row in rows if row[0] == 'sequence'] == [
      'Twin (script)'] * 3


@pytest.mark.django_db
@pytest.mark.parametrize('revision', [False, True])
def test_the_creator_of_many_credits_is_read_as_often_as_of_one(
      importer, any_added_issue, monkeypatch, revision):
    """
    The creator and the credit type of a credit in 20 sequences of an
    issue, or of its preview, are read from the database as often as of
    a credit in 1: the work of a download does not grow with the credits
    of one creator, 12412 credits of 323 creators in the largest issue
    of GCD (speed rule: the work of a request constant in the items).
    Every sequence still names the creator.
    """
    from apps.gcd.models import StoryType
    from apps.oi.models import StoryCreditRevision
    issue = Issue.objects.get(id=any_added_issue.id)
    object_id, changeset = issue.id, None
    if revision:
        changeset = Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
        object_id = IssueRevision.clone(issue, changeset).id
    creator = CreatorNameDetail.objects.create(
      name='Shared Creator', in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn',
                                      'number': Script.LATIN_PK,
                                      'name': 'Latin'})[0],
      creator=Creator.objects.create(gcd_official_name='Shared Creator',
                                     sort_name='Creator, Shared', bio=''))
    credit_type = CreditType.objects.get_or_create(
      name='script', defaults={'sort_code': 1})[0]

    def add_sequence(number):
        """Sequence <number>, credited to Shared Creator for the script."""
        values = {'issue': issue, 'sequence_number': number,
                  'title': 'Story %d' % number,
                  'type': StoryType.objects.get(name='comic story'),
                  'page_count': Decimal(8)}
        credit = {'creator': creator, 'credit_type': credit_type,
                  'credited_as': '', 'signed_as': '', 'sourced_by': '',
                  'credit_name': ''}
        if revision:
            story = StoryRevision.objects.create(changeset=changeset,
                                                 **values)
            StoryCreditRevision.objects.create(
              story_revision=story, changeset=changeset, **credit)
        else:
            StoryCredit.objects.create(story=Story.objects.create(**values),
                                       **credit)

    built = Counter()

    def counting(model):
        """The from_db of the model, each object built counted."""
        from_db = model.from_db.__func__

        def counted(cls, *args, **kwargs):
            """Model.from_db, counted for the model."""
            built[cls.__name__] += 1
            return from_db(cls, *args, **kwargs)
        return classmethod(counted)

    for model in (CreatorNameDetail, Creator, CreditType):
        monkeypatch.setattr(model, 'from_db', counting(model))
    add_sequence(1)
    # the first request fills the caches of the process
    _export(importer, object_id, 'tsv', revision=revision)
    built.clear()
    _export(importer, object_id, 'tsv', revision=revision)
    few = dict(built)
    for number in range(2, 21):
        add_sequence(number)
    built.clear()
    content = _export(importer, object_id, 'tsv', revision=revision)
    many = dict(built)

    rows = _load(content, 'tsv')
    column = rows[0].index('credits')
    assert [row[column] for row in rows if row[0] == 'sequence'] == [
      'Shared Creator (script)'] * 20
    assert many == few


@pytest.mark.django_db
@pytest.mark.parametrize('revision', [False, True])
def test_the_credits_of_a_sequence_build_no_object_each(
      importer, any_added_issue, monkeypatch, revision):
    """
    A sequence with 20 credits of one creator builds as many database
    objects in a download of its issue, or of its preview, as with 1: a
    credit is read as values, not as an object of its own, for the 12412
    credits of the largest issue of GCD (speed rule: the work of a
    request constant in the items). Every credit is still in the file
    with its own value.
    """
    from django.db.models import Model
    from apps.gcd.models import StoryType
    from apps.oi.models import StoryCreditRevision
    issue = Issue.objects.get(id=any_added_issue.id)
    object_id, changeset = issue.id, None
    values = {'issue': issue, 'sequence_number': 1, 'title': 'Story 1',
              'type': StoryType.objects.get(name='comic story'),
              'page_count': Decimal(8)}
    if revision:
        changeset = Changeset.objects.create(
          indexer=importer, state=states.OPEN, change_type=CTYPES['issue'])
        object_id = IssueRevision.clone(issue, changeset).id
        link = {'story_revision': StoryRevision.objects.create(
                  changeset=changeset, **values), 'changeset': changeset}
        model = StoryCreditRevision
    else:
        link = {'story': Story.objects.create(**values)}
        model = StoryCredit
    creator = CreatorNameDetail.objects.create(
      name='Busy Creator', in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn',
                                      'number': Script.LATIN_PK,
                                      'name': 'Latin'})[0],
      creator=Creator.objects.create(gcd_official_name='Busy Creator',
                                     sort_name='Creator, Busy', bio=''))
    credit_type = CreditType.objects.get_or_create(
      name='script', defaults={'sort_code': 1})[0]

    def add_credit(number):
        """A script credit of Busy Creator, credited as Pen <number>."""
        model.objects.create(creator=creator, credit_type=credit_type,
                             credited_as='Pen %02d' % number, signed_as='',
                             sourced_by='', credit_name='', **link)

    built = Counter()
    from_db = Model.from_db.__func__

    def counted(cls, *args, **kwargs):
        """Model.from_db, each object built counted by its model."""
        built[cls.__name__] += 1
        return from_db(cls, *args, **kwargs)

    monkeypatch.setattr(Model, 'from_db', classmethod(counted))
    add_credit(1)
    # the first request fills the caches of the process
    _export(importer, object_id, 'tsv', revision=revision)
    built.clear()
    _export(importer, object_id, 'tsv', revision=revision)
    few = dict(built)
    for number in range(2, 21):
        add_credit(number)
    built.clear()
    content = _export(importer, object_id, 'tsv', revision=revision)
    many = dict(built)

    rows = _load(content, 'tsv')
    column = rows[0].index('credits')
    assert [row[column] for row in rows if row[0] == 'sequence'] == [
      '; '.join('Busy Creator (script) (as: Pen %02d)' % number
                for number in range(1, 21))]
    assert many == few


@pytest.mark.django_db
def test_each_name_is_cached_only_for_the_labels_equal_to_it(any_language):
    """
    The objects read for the labels of a model are cached only under the
    labels equal to their names, as the docstring of
    Resolver._read_candidates says ("each object given to the labels
    equal to its name in lower case"), never under every label of the
    query: the work of the cache grows with the names, not with their
    square.
    """
    for name in ('Alpha', 'Beta', 'Gamma'):
        CharacterNameDetail.objects.create(
          name=name, sort_name=name, is_official_name=True,
          character=Character.objects.create(
            name=name, sort_name=name, language=any_language,
            description='', notes=''))
    resolver = Resolver()
    resolver.start_rounds()
    for name in ('Alpha', 'Beta', 'Gamma'):
        resolver._candidates(CharacterNameDetail, name)
    assert resolver.read_pending()
    cached = resolver._by_label[CharacterNameDetail]
    assert {label: [related.name for related in found]
            for label, found in cached.items()} == {
      'Alpha': ['Alpha'], 'Beta': ['Beta'], 'Gamma': ['Gamma']}


@pytest.mark.django_db
def test_a_text_worked_out_from_cached_lookups_is_not_worked_out_again(
      importer, any_added_issue, any_language, monkeypatch):
    """
    A creator credited in two sequences is worked out once, as the
    docstring of Resolver.reference says ("worked out once for each
    object, scope and reserved characters"; "a text worked out from them
    alone is final"): the second sequence, which also has a character
    and its alias, is written in two rounds, and the text of its creator,
    worked out from cached lookups in the first round, is not worked out
    again in the second. The download names the creator in each sequence.
    """
    from apps.gcd.models import (
        CharacterRelation, CharacterRelationType, StoryType)
    from apps.oi.interchange import RecordWriter
    issue = Issue.objects.get(id=any_added_issue.id)
    story_type = StoryType.objects.get(name='comic story')

    def character(name):
        """A character of the name, with its official name."""
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, is_official_name=True,
          character=Character.objects.create(
            name=name, sort_name=name, language=any_language,
            description='', notes=''))

    hero, civilian = character('Hero'), character('Civilian')
    CharacterRelation.objects.create(
      from_character=hero.character, to_character=civilian.character,
      notes='', relation_type=CharacterRelationType.objects.get_or_create(
        id=2, defaults={'type': 'alias of',
                        'reverse_type': 'secret identity of'})[0])
    stories = [Story.objects.create(issue=issue, sequence_number=number,
                                    title='Story %d' % number,
                                    type=story_type, page_count=Decimal(8))
               for number in (1, 2)]
    writer = CreatorNameDetail.objects.create(
      name='Solo Writer', in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn',
                                      'number': Script.LATIN_PK,
                                      'name': 'Latin'})[0],
      creator=Creator.objects.create(gcd_official_name='Solo Writer',
                                     sort_name='Writer, Solo', bio=''))
    for story in stories:
        StoryCredit.objects.create(
          story=story, credit_type=CreditType.objects.get_or_create(
            name='script', defaults={'sort_code': 1})[0], creator=writer,
          credited_as='', signed_as='', sourced_by='', credit_name='')
    for name in (hero, civilian):
        StoryCharacter.objects.create(story=stories[1], character=name,
                                      notes='')
    calls = Counter()
    records = Counter()
    reference = Resolver._reference
    record = RecordWriter._record

    def counted(self, model, related, scope, reserved):
        """Resolver._reference, counted for each object."""
        calls[model.__name__, related.id] += 1
        return reference(self, model, related, scope, reserved)

    def counted_record(self, data_object, *args, **kwargs):
        """RecordWriter._record, counted for each object."""
        records[type(data_object).__name__, data_object.id] += 1
        return record(self, data_object, *args, **kwargs)

    monkeypatch.setattr(Resolver, '_reference', counted)
    monkeypatch.setattr(RecordWriter, '_record', counted_record)
    rows = _load(_export(importer, issue.id, 'tsv'), 'tsv')
    column = rows[0].index('credits')
    assert [row[column] for row in rows if row[0] == 'sequence'] == [
      'Solo Writer (script)', 'Solo Writer (script)']
    # the second sequence is written twice, the first and the issue once
    assert records[('Story', stories[1].id)] == 2, records
    assert calls[('CreatorNameDetail', writer.id)] == 1, calls


@pytest.mark.django_db
def test_a_long_note_of_the_yaml_file_folds_without_backslashes(
      importer, credited_story):
    """
    A sequence note longer than a line, with Windows line breaks, two
    spaces before a break and an accented word, is written in the YAML
    file of format 2.0 over several lines that an indexer can edit by
    hand: no line of the note ends with a backslash. The file loads back
    to the same note and imports back into a change unchanged; the file
    is for editing by hand and uploading again (text of #784, "Files").
    """
    note = ('Published in two volumes in 2002 and in 2004, then reprinted '
            'in one volume with a new cover.  \r\n\r\nCitt\u00e0 edition '
            'with the original cover art and the first printing of the '
            'back cover.')
    Story.objects.filter(id=credited_story.id).update(notes=note)
    issue = credited_story.issue

    text = _file_of(importer, issue, 'yaml', False)

    lines = text.splitlines()
    start = [index for index, line in enumerate(lines)
             if 'notes: "Published' in line][0]
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = start
    while end + 1 < len(lines) and (
          len(lines[end + 1]) - len(lines[end + 1].lstrip()) > indent):
        end += 1
    note_lines = lines[start:end + 1]
    assert len(note_lines) > 1
    assert not [line for line in note_lines if line.endswith('\\')]
    sequence = [row for row in yaml.safe_load(text)['story_set']
                if row.get('notes', '').startswith('Published')]
    assert [row['notes'] for row in sequence] == [note]
    response, issue_revision = _import_into_new_changeset(
      importer, issue, text.encode('utf-8'), 'yaml')
    assert 'error' not in response['Location']
    assert [story.notes for story
            in issue_revision.changeset.storyrevisions.all()] == [note]


def _other_publisher(issue):
    """
    A publisher other than the publisher of the series of the issue, for
    the brands and indicia publishers of another publisher, the case
    where the issue's own record comes first.
    """
    return Publisher.objects.create(
      name='Other Publisher', country=issue.series.publisher.country,
      year_began=1940)


def _brands_of_two_publishers(issue, name):
    """
    Two brands of the name, the first used only by another publisher, the
    second by the publisher of the series of the issue: brands 2526 and
    273 "Marvel Comics UK" of the catalog, the case where the issue's own
    record comes first.
    """
    brands = []
    for publisher in (_other_publisher(issue), issue.series.publisher):
        brand = Brand.objects.create(name=name)
        BrandUse.objects.create(publisher=publisher, emblem=brand)
        brands.append(brand)
    return brands


def _legacy_file_with_brand(file_format, brand_name):
    """
    The file of format 1.0 of LEGACY_ISSUE with the brand name, for the
    check that a file of format 1.0 reads a brand name as GCD did before
    the record of format 2.0.
    """
    from apps.oi.interchange import LEGACY_ISSUE_FIELDS
    loaded = _load(_legacy_file(file_format), file_format)
    if file_format in ('json', 'yaml'):
        loaded['brand_emblem'] = brand_name
        if file_format == 'yaml':
            return yaml.safe_dump(loaded).encode()
        return json.dumps(loaded).encode()
    # the TSV file ends with a line break
    rows = [row for row in loaded if row != ['']]
    rows[0][LEGACY_ISSUE_FIELDS.index('brand_emblem')] = brand_name
    if file_format == 'csv':
        text = io.StringIO()
        csv.writer(text).writerows(rows)
        return text.getvalue().encode()
    return ''.join('\t'.join(row) + '\r\n' for row in rows).encode()


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_round_trip_keeps_a_brand_the_publisher_does_not_use(
      importer, any_added_issue, file_format):
    """
    A file of format 2.0 uploaded into an issue keeps the brand the issue
    has, though the publisher of the series does not use it and uses a
    namesake: the issue's own record comes first (issues 259401 and
    259411 carry brand 2526).
    """
    issue = any_added_issue
    own, namesake = _brands_of_two_publishers(issue, 'Marvel Comics UK')
    issue.brand_emblem.set([own])
    exported = _export(importer, issue.id, file_format)

    response, issue_revision = _import_into_new_changeset(
      importer, issue, exported, file_format)

    assert 'error' not in response['Location'], _error_text(response)
    assert [brand.id for brand in issue_revision.brand_emblem.all()] == [
      own.id], 'own %d, namesake %d' % (own.id, namesake.id)


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_round_trip_keeps_an_indicia_publisher_of_another_publisher(
      importer, any_added_issue, file_format):
    """
    A file of format 2.0 uploaded into an issue keeps the indicia
    publisher the issue has, though its parent is another publisher and
    the publisher of the series has a namesake: the issue's own record
    comes first, as the issue form keeps it in its list (issues 43715
    and 43945 carry indicia publisher 491).
    """
    issue = any_added_issue
    own = IndiciaPublisher.objects.create(
      name='Eternity Comics Inc.', parent=_other_publisher(issue),
      country=issue.series.publisher.country, year_began=1940)
    namesake = IndiciaPublisher.objects.create(
      name='Eternity Comics Inc.', parent=issue.series.publisher,
      country=issue.series.publisher.country, year_began=1940)
    Issue.objects.filter(id=issue.id).update(indicia_publisher=own)
    issue = Issue.objects.get(id=issue.id)
    exported = _export(importer, issue.id, file_format)

    response, issue_revision = _import_into_new_changeset(
      importer, issue, exported, file_format)

    assert 'error' not in response['Location'], _error_text(response)
    # the clone holds the indicia publisher it was made with (F2)
    issue_revision.refresh_from_db()
    assert issue_revision.indicia_publisher_id == own.id, \
        'own %d, namesake %d' % (own.id, namesake.id)


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_round_trip_keeps_one_of_two_brands_the_publisher_uses(
      importer, any_added_issue, file_format):
    """
    A file of format 2.0 uploaded into an issue keeps the brand the issue
    has, though the publisher of the series uses two brands of its name
    and both are in the series: the issue's own record comes first, no
    stop on the name (issue 968434 carries brand 45 "Marvel Comics",
    publisher 78 also uses 10457).
    """
    issue = any_added_issue
    own, other = [Brand.objects.create(name='Marvel Comics')
                  for _ in range(2)]
    for brand in (own, other):
        BrandUse.objects.create(publisher=issue.series.publisher,
                                emblem=brand)
    issue.brand_emblem.set([own])
    second = Issue.objects.create(series=issue.series, number='43',
                                  sort_code=issue.sort_code + 1,
                                  key_date='1947-02-00')
    second.brand_emblem.set([other])
    exported = _export(importer, issue.id, file_format)

    response, issue_revision = _import_into_new_changeset(
      importer, issue, exported, file_format)

    assert 'error' not in response['Location'], _error_text(response)
    assert list(issue_revision.brand_emblem.all()) == [own]


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_format_1_0_reads_a_shared_brand_name_by_the_publisher(
      importer, any_added_issue, file_format):
    """
    A file of format 1.0 uploaded into an issue reads a brand name as GCD
    did, among the brands the publisher of the series uses, even when the
    issue has a namesake of another publisher: the issue's own record
    comes first only for format 2.0.
    """
    issue = any_added_issue
    own, namesake = _brands_of_two_publishers(issue, 'Marvel Comics UK')
    issue.brand_emblem.set([own])

    response, issue_revision = _import_into_new_changeset(
      importer, issue, _legacy_file_with_brand(file_format,
                                               'Marvel Comics UK'),
      file_format)

    assert 'error' not in response['Location'], _error_text(response)
    assert list(issue_revision.brand_emblem.all()) == [namesake]


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_series_import_reads_a_shared_brand_name_by_the_publisher(
      importer, any_added_issue, file_format):
    """
    A file imported into a series as a new issue reads a brand name among
    the brands the publisher of the series uses: a new issue has no
    record of its own to come first.
    """
    issue = any_added_issue
    own, namesake = _brands_of_two_publishers(issue, 'Marvel Comics UK')
    issue.brand_emblem.set([own])

    response = import_export.import_issues_to_series(
      _request(importer, 'post', {
        'file': SimpleUploadedFile('issue.' + file_format,
                                   _export(importer, issue.id, file_format)),
        BUTTONS[file_format]: '1'}),
      issue.series.id)

    assert 'error' not in response['Location'], _error_text(response)
    issue_revision = Changeset.objects.filter(
      change_type=CTYPES['issue_add'], indexer=importer).get() \
        .issuerevisions.get()
    assert list(issue_revision.brand_emblem.all()) == [namesake]


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_upload_reads_a_brand_the_issue_lacks_by_the_publisher(
      importer, any_added_issue, file_format):
    """
    A file of format 2.0 uploaded into an issue names a brand the issue
    does not have, of which another publisher and the publisher of the
    series each use one: it is read as the brand of the publisher of the
    series, without a stop.
    """
    issue = any_added_issue
    own, namesake = _brands_of_two_publishers(issue, 'Marvel Comics UK')
    issue.brand_emblem.set([Brand.objects.create(name='Third Emblem')])
    exported = _export(importer, issue.id, file_format)
    assert exported.count(b'Third Emblem') == 1

    response, issue_revision = _import_into_new_changeset(
      importer, issue, exported.replace(b'Third Emblem', b'Marvel Comics UK'),
      file_format)

    assert 'error' not in response['Location'], _error_text(response)
    assert list(issue_revision.brand_emblem.all()) == [namesake]


def _file_with_genre(user, story, file_format, legacy, genre):
    """
    A file in the format with the genre in its first sequence: the file of
    format 1.0 of LEGACY_STORIES if legacy, else the download of format 2.0
    of the issue of the story. For the checks of the genre in an upload.
    """
    loaded = _load(_legacy_file(file_format) if legacy else
                   _export(user, story.issue.id, file_format), file_format)
    if file_format in ('json', 'yaml'):
        loaded['story_set'][0]['genre'] = genre
        if file_format == 'yaml':
            return yaml.safe_dump(loaded).encode()
        return json.dumps(loaded).encode()
    # the TSV file ends with a line break
    rows = [row for row in loaded if row != ['']]
    if legacy:
        rows[1][SEQUENCE_KEYS_1_0.index('genre')] = genre
    else:
        rows[2][rows[0].index('genre')] = genre
    if file_format == 'csv':
        text = io.StringIO()
        csv.writer(text).writerows(rows)
        return text.getvalue().encode()
    return ''.join('\t'.join(row) + '\r\n' for row in rows).encode()


def _import_sequences_into_new_changeset(user, issue, content, file_format):
    """
    Uploads the file with Import Sequences into a new change of the issue,
    returns the response and the change.
    """
    changeset = Changeset.objects.create(indexer=user, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    IssueRevision.clone(issue, changeset)
    response = import_export.import_sequences_from_file(
      _request(user, 'post', {
        'flatfile': SimpleUploadedFile('issue.' + file_format, content),
        BUTTONS[file_format]: '1'}),
      issue.id, changeset.id)
    return response, changeset


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('legacy', [True, False])
@pytest.mark.parametrize('genre, saved', [
    ('Superhero; War', 'superhero; war'),
    ('; superhero', 'superhero'),
    ('fantasy-supernatural; Humor', 'fantasy; humor')])
def test_upload_saves_the_genres_as_the_sequence_form_does(
      importer, credited_story, file_format, legacy, genre, saved):
    """
    The genres of an upload are saved in lower case without empty parts, as
    the sequence form saves them, in both formats (17,120 sequences of the
    catalog have a genre in capitals, 4 an empty part); the name which the
    form shows for fantasy is read as fantasy.
    """
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _file_with_genre(importer, credited_story, file_format, legacy, genre),
      file_format)

    assert 'error' not in response['Location'], _error_text(response)
    assert issue_revision.changeset.storyrevisions.order_by(
      'sequence_number').first().genre == saved


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_a_genre_of_line_breaks_is_no_genre(importer, credited_story,
                                            file_format):
    """
    A genre of only line breaks, as sequence 473130 of the catalog has, is
    uploaded as no genre.
    """
    genre = '\r\n\r\n' if file_format in ('json', 'yaml') else '^r^n^r^n'
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _file_with_genre(importer, credited_story, file_format, False, genre),
      file_format)

    assert 'error' not in response['Location'], _error_text(response)
    assert issue_revision.changeset.storyrevisions.get().genre == ''


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('legacy', [True, False])
def test_an_unlisted_genre_stops_the_upload(importer, credited_story,
                                            file_format, legacy):
    """
    A genre outside the official list stops the upload in both formats:
    the page gives its place, the word and the genres of the list, no
    sequence is added and the issue is unchanged.
    """
    # 125 sequences of issue 888556 have this genre
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _file_with_genre(importer, credited_story, file_format, legacy,
                       'satire-parody; humour'), file_format)

    text = _page_text(response)
    place = 'issue.story_set[0].genre' if file_format in ('json', 'yaml') \
        else 'line %d, column genre' % (2 if legacy else 3)
    assert 'at %s: genre "humour" does not exist, candidates: ' \
        'adventure | drama | humor | ' % place in text
    assert ' | war | western-frontier. ' in text
    assert not issue_revision.changeset.storyrevisions.exists()
    issue_revision.refresh_from_db()
    issue = credited_story.issue
    assert (issue_revision.number, issue_revision.notes) == (issue.number,
                                                             issue.notes)


@pytest.mark.django_db
@pytest.mark.parametrize('legacy', [True, False])
@pytest.mark.parametrize('genre', ['Superhero', 'humour'])
def test_import_sequences_checks_the_genre(importer, credited_story, legacy,
                                           genre):
    """Import Sequences saves and refuses a genre as Import Issue does."""
    content = _file_with_genre(importer, credited_story, 'csv', legacy,
                               genre)
    if legacy:
        # Import Sequences reads each row of format 1.0 as a sequence
        content = content.split(b'\r\n', 1)[1]

    response, changeset = _import_sequences_into_new_changeset(
      importer, credited_story.issue, content, 'csv')

    if genre == 'humour':
        assert 'column genre: genre "humour" does not exist, candidates: ' \
            in _page_text(response)
        assert not changeset.storyrevisions.exists()
    else:
        assert 'error' not in response['Location'], _error_text(response)
        assert changeset.storyrevisions.order_by(
          'sequence_number').first().genre == 'superhero'


@pytest.mark.django_db
def test_the_cover_of_a_variant_has_its_genre_checked(importer,
                                                      credited_story):
    """
    The cover which comes with a variant on the Add Issues page has its
    genre saved in lower case or refused, then no issue is added.
    """
    issue = credited_story.issue
    added = Changeset.objects.filter(change_type=CTYPES['issue_add'],
                                     indexer=importer)

    response = _import_rows_to_series(importer, issue.series, [
      _variant_row(issue), LEGACY_STORIES[1] + ['humour']])
    assert 'at line 2, column genre: genre "humour" does not exist, ' in \
        _page_text(response)
    assert not added.exists()

    response = _import_rows_to_series(importer, issue.series, [
      _variant_row(issue), LEGACY_STORIES[1] + ['Superhero']])
    assert 'error' not in response['Location'], _error_text(response)
    assert added.get().storyrevisions.get().genre == 'superhero'


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_a_genre_in_capitals_downloads_twice_the_same(
      importer, credited_story, file_format):
    """
    The first download of format 2.0 writes a genre in capitals as the
    upload saves it, so that the second download is the same file.
    """
    Story.objects.filter(id=credited_story.id).update(
      genre='Science Fiction; War')
    exported = _export(importer, credited_story.issue.id, file_format)
    assert b'science fiction; war' in exported

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, exported, file_format)

    assert 'error' not in response['Location'], _error_text(response)
    reexported = _export(importer, issue_revision.id, file_format,
                         revision=True)
    assert _load(reexported, file_format) == _load(exported, file_format)


@pytest.mark.django_db
def test_the_downloads_keep_an_unlisted_genre(importer, credited_story,
                                              client):
    """
    A download keeps a genre outside the official list: format 2.0 writes
    it in lower case, the (TSV) download of today as it is stored.
    """
    Story.objects.filter(id=credited_story.id).update(
      genre='; Humour; Satire-Parody')
    issue = credited_story.issue

    story, = issue_record(issue)['story_set']
    assert story['genre'] == 'humour; satire-parody'

    client.force_login(importer)
    response = client.get(reverse('export_issue', args=[issue.id]))
    rows = _load(response.content, 'tsv')
    assert rows[1][SEQUENCE_KEYS_1_0.index('genre')] == \
        '; Humour; Satire-Parody'


@pytest.fixture
def all_credit_types():
    """
    The credit types of the sequence form, and two of the combined ones of
    the catalog, which the form splits when it is saved.
    """
    # the shared fixtures give their types a sort code below 100
    for number, name in enumerate([
          'script', 'pencils', 'inks', 'colors', 'letters', 'editing',
          'pencils and inks', 'painting'], start=100):
        CreditType.objects.get_or_create(name=name,
                                         defaults={'sort_code': number})


def _file_with_issue_credits(file_format, credits):
    """A file of format 2.0 of an issue with only a number and credits."""
    if file_format == 'json':
        return json.dumps({'record': 'issue', 'number': '1',
                           'credits': credits}).encode()
    return ('record\tnumber\tcredits\r\nissue\t1\t%s\r\n' %
            credits).encode()


@pytest.mark.django_db
@pytest.mark.parametrize('credits, message', [
    ('Jane Doe (script)', 'position 11: not for this credit "script", '
                          'candidates: editing.'),
    ('Jane Doe (editing); Jane Doe (Letters)',
     'position 31: not for this credit "Letters", candidates: editing.'),
    ('Jane Doe', 'position 1: missing credit type "Jane Doe", '
                 'candidates: editing.')])
@pytest.mark.parametrize('file_format', ['tsv', 'json'])
def test_a_credit_of_an_issue_is_editing(importer, credited_story,
                                         all_credit_types, credits, message,
                                         file_format):
    """
    A credit of an issue has the credit type editing, the only one which
    the issue form offers; another type stops the upload at its place.
    """
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _file_with_issue_credits(file_format, credits), file_format)

    place = 'issue.credits' if file_format == 'json' \
        else 'line 2, column credits'
    assert 'at %s, %s' % (place, message) in _page_text(response)
    assert not issue_revision.issue_credit_revisions.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', ['tsv', 'json'])
def test_an_editing_credit_of_an_issue_is_saved(importer, credited_story,
                                                all_credit_types,
                                                file_format):
    """The credit type editing of a credit of an issue is still taken."""
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _file_with_issue_credits(file_format, 'Jane Doe (Editing) (credited)'),
      file_format)

    assert 'error' not in response['Location'], _error_text(response)
    credit = issue_revision.issue_credit_revisions.get()
    assert (credit.creator.name, credit.credit_type.name,
            credit.is_credited) == ('Jane Doe', 'editing', True)


@pytest.mark.django_db
def test_a_combined_credit_type_is_refused(importer, credited_story,
                                           all_credit_types):
    """
    A credit of a sequence has one of the six types of the sequence form; a
    combined type stops the upload, which lists the six.
    """
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _flat_with(importer, credited_story, 'credits',
                 'Jane Doe (pencils and inks)'), 'tsv')

    assert 'at line 3, column credits, position 1: missing credit type ' \
        '"Jane Doe", candidates: colors | editing | inks | letters | ' \
        'pencils | script.' in _page_text(response)
    assert not issue_revision.changeset.storyrevisions.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('escaped', [False, True])
def test_painting_is_a_credit_name(importer, credited_story,
                                   all_credit_types, file_format, escaped):
    """
    'painting' after a credit type is a credit name, as in 265,371 credits
    of the catalog: written without an escape and read back the same; a
    file which escapes it is read the same.
    """
    StoryCredit.objects.filter(
      story=credited_story, credit_type__name='script').delete()
    StoryCredit.objects.filter(story=credited_story).update(
      is_credited=False, credited_as='', is_signed=False, signature=None,
      signed_as='', credit_name='painting')
    exported = _export(importer, credited_story.issue.id, file_format)
    assert b'Jane Doe (pencils) (painting)' in exported

    content = exported
    if escaped:
        content = exported.replace(b'(painting)', b'(^painting)')

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content, file_format)

    assert 'error' not in response['Location'], _error_text(response)
    credit = issue_revision.changeset.storyrevisions.get() \
        .story_credit_revisions.get()
    assert (credit.credit_type.name, credit.credit_name) == (
      'pencils', 'painting')
    reexported = _export(importer, issue_revision.id, file_format,
                         revision=True)
    assert _load(reexported, file_format) == _load(exported, file_format)


PLAIN_YAML = '''%s
number: 1.10
key_date: 1947-01-00
on_sale_date: 1947-01-15
price: %s
story_set:
- type: comic story
  title: No
  page_count: 8
'''


@pytest.mark.django_db
@pytest.mark.parametrize('record', ['record: issue', ''])
@pytest.mark.parametrize('missing', ['', '~', 'null'])
def test_plain_yaml_values_are_the_text_typed(importer, credited_story,
                                              record, missing):
    """
    A value typed in a YAML file without quotes is the text typed, not the
    date, number or boolean which YAML makes of it, in both formats: a key
    date without day (1947-01-00), the number 1.10 and the title No. An
    empty value or null is no value.
    """
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      (PLAIN_YAML % (record, missing)).encode(), 'yaml')

    assert 'error' not in response['Location'], _error_text(response)
    issue_revision.refresh_from_db()
    assert (issue_revision.key_date, issue_revision.number,
            issue_revision.price) == ('1947-01-00', '1.10', '')
    assert (issue_revision.year_on_sale, issue_revision.month_on_sale,
            issue_revision.day_on_sale) == (1947, 1, 15)
    assert issue_revision.changeset.storyrevisions.get().title == 'No'


@pytest.mark.django_db
@pytest.mark.parametrize('word, uncertain', [
    ('true', True), ('True', True), ('yes', True), ('Yes', True),
    ('on', True), ('false', False), ('no', False), ('NO', False),
    ('Off', False), ('', False)])
def test_yes_and_no_of_a_yaml_file_in_any_case(importer, credited_story,
                                               word, uncertain):
    """The words of YAML for yes and no, without quotes, set a flag."""
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      ('record: issue\nnumber: 5\npage_count: 36\n'
       'page_count_uncertain: %s\n' % word).encode(), 'yaml')

    assert 'error' not in response['Location'], _error_text(response)
    issue_revision.refresh_from_db()
    assert issue_revision.page_count_uncertain is uncertain


@pytest.mark.django_db
@pytest.mark.parametrize('key', ['no', '1947-01-01', '12', 'null'])
def test_an_unknown_yaml_key_is_quoted_as_typed(importer, credited_story,
                                                key):
    """
    An unknown key which YAML reads as a boolean, a date, a number or no
    value stops the upload with its place.
    """
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      ('record: issue\nnumber: 5\n%s: x\n' % key).encode(), 'yaml')

    text = _page_text(response)
    assert 'at issue: unknown key' in text
    assert key == 'null' or '"%s"' % key in text


# the position of the page count in an issue row of format 1.0
LEGACY_PAGE_COUNT = 8


def _with_page_count(file_format, legacy, page_count):
    """An issue of the format with the page count, as typed by hand."""
    if file_format == 'json':
        return '{%s"number": "5", "page_count": %s}' % (
          '' if legacy else '"record": "issue", ', page_count)
    if file_format == 'yaml':
        return '%snumber: 5\npage_count: %s\n' % (
          '' if legacy else 'record: issue\n', page_count)
    separator = ',' if file_format == 'csv' else '\t'
    if legacy:
        row = list(LEGACY_ISSUE)
        row[LEGACY_PAGE_COUNT] = page_count
        return separator.join('"%s"' % cell if file_format == 'csv' else cell
                              for cell in row)
    return '\n'.join(separator.join(row) for row in [
      ('record', 'number', 'page_count'), ('issue', '5', page_count)])


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('legacy', [True, False])
@pytest.mark.parametrize('page_count', ['NaN', 'Infinity', '12345678',
                                        '8.3333'])
def test_a_page_count_the_field_cannot_hold_is_refused(
      importer, credited_story, file_format, legacy, page_count):
    """
    A page count which the field cannot hold stops the upload with its
    place, as the issue form refuses it: no number, more than 7 digits
    before the point or more than 3 after it.
    """
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _with_page_count(file_format, legacy, page_count).encode(),
      file_format)

    assert re.search(
      'at (issue.page_count|line [12], column page_count): ',
      _page_text(response))
    before = issue_revision.page_count
    issue_revision.refresh_from_db()
    assert issue_revision.page_count == before


@pytest.mark.django_db
@pytest.mark.parametrize('digits', ['\u00b2', '1\u00b2'])
def test_a_superscript_is_no_id(importer, credited_story, digits):
    """An id of superscript digits stops the upload with its place."""
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      ('record: issue\nnumber: 5\n'
       'indicia_publisher: "A {#%s}"\n' % digits).encode(), 'yaml')

    assert 'at issue.indicia_publisher, position 4: invalid id' in \
        _page_text(response)


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('name, value', [
    ('genre', 'humour'), ('credits', 'Jane Doe (pencils and inks)'),
    ('page_count', 'eight')])
def test_add_issues_does_not_check_the_sequences_it_leaves_out(
      importer, credited_story, file_format, name, value):
    """
    Add Issues adds an issue without its sequences, so a value of such a
    sequence which an upload refuses does not stop it.
    """
    issue = credited_story.issue
    exported = _load(_export(importer, issue.id, file_format), file_format)
    if file_format in ('json', 'yaml'):
        exported['story_set'][0][name] = value
        content = json.dumps(exported)
    else:
        rows = [row for row in exported if row != ['']]
        assert rows[2][0] == 'sequence'
        rows[2][rows[0].index(name)] = value
        text = io.StringIO()
        csv.writer(text, delimiter='\t' if file_format == 'tsv' else ',',
                   quoting=csv.QUOTE_NONE if file_format == 'tsv' else
                   csv.QUOTE_MINIMAL, quotechar=None if file_format == 'tsv'
                   else '"').writerows(rows)
        content = text.getvalue()

    response = import_export.import_issues_to_series(
      _request(importer, 'post', {
        'file': SimpleUploadedFile('issue.' + file_format, content.encode()),
        BUTTONS[file_format]: '1'}),
      issue.series.id)

    assert 'error' not in response['Location'], _error_text(response)
    changeset = Changeset.objects.get(change_type=CTYPES['issue_add'],
                                      indexer=importer)
    assert changeset.issuerevisions.get().number == issue.number
    assert not changeset.storyrevisions.exists()


@pytest.fixture
def signatures(credited_story):
    """
    The signatures by owner and name: 'Doe' of the writer of the story, and
    'Doe' and 'J. Art' of the artist, another creator of the name Jane Doe
    who also has the name J. Artist.
    """
    writer = CreatorNameDetail.objects.get(name='Jane Doe')
    artist = Creator.objects.create(
      gcd_official_name='Jane Doe', sort_name='Doe, Jane', bio='',
      disambiguation='artist')
    for name in ('Jane Doe', 'J. Artist'):
        CreatorNameDetail.objects.create(
          name=name, creator=artist, in_script=writer.in_script,
          is_official_name=name == 'Jane Doe')
    return {(owner, name): CreatorSignature.objects.create(
              name=name, creator=creator, notes='', generic=False)
            for owner, creator, name in [
              ('artist', artist, 'Doe'), ('artist', artist, 'J. Art'),
              ('writer', writer.creator, 'Doe')]}


def _file_with_credits(file_format, credits):
    """A file of format 2.0 of an issue and a sequence with the credits."""
    if file_format in ('json', 'yaml'):
        return json.dumps({
          'record': 'issue', 'number': '1',
          'story_set': [{'type': 'comic story',
                         'credits': credits}]}).encode()
    rows = [['record', 'number', 'type', 'credits'],
            ['issue', '1', '', ''],
            ['sequence', '', 'comic story', credits]]
    separator = ',' if file_format == 'csv' else '\t'
    return ''.join(separator.join(row) + '\r\n' for row in rows).encode()


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_the_signature_of_another_creator_is_refused(
      importer, credited_story, signatures, file_format):
    """
    A credit linked to the signature of another creator stops the upload,
    as the sequence form refuses it (StoryCreditRevisionForm.clean), with
    the place of the signature, its name, its creator and the credited one.
    """
    start = 'Jane Doe {^(writer^)} (script) (signed) (signature: '
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _file_with_credits(file_format, start + 'J. Art)'), file_format)

    place = 'issue.story_set[0].credits' \
        if file_format in ('json', 'yaml') else 'line 3, column credits'
    assert 'at %s, position %d: signature "J. Art" belongs to the creator ' \
        'Jane Doe {artist}, not to Jane Doe {(writer)}.' % (
          place, len(start) + 1) in _page_text(response)
    assert not issue_revision.changeset.storyrevisions.exists()


@pytest.mark.django_db
def test_import_sequences_refuses_the_signature_of_another_creator(
      importer, credited_story, signatures):
    """Import Sequences refuses such a signature as Import Issue does."""
    content = _file_with_credits(
      'csv', 'Jane Doe {^(writer^)} (script) (signed) (signature: J. Art)')
    response, changeset = _import_sequences_into_new_changeset(
      importer, credited_story.issue, content, 'csv')

    assert 'signature "J. Art" belongs to the creator Jane Doe {artist}, ' \
        'not to Jane Doe {(writer)}.' in _page_text(response)
    assert not changeset.storyrevisions.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('credited, owner, name', [
    ('Jane Doe {^(writer^)}', 'writer', 'Doe'),
    ('Jane Doe {artist}', 'artist', 'Doe'),
    # another name of the creator who owns the signature
    ('J. Artist', 'artist', 'J. Art')])
def test_the_signature_of_the_credited_creator_is_taken(
      importer, credited_story, signatures, credited, owner, name):
    """
    Of the signatures of one name the one of the credited creator is taken,
    whichever name of the creator the credit gives.
    """
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, _file_with_credits(
        'json', '%s (script) (signed) (signature: %s)' % (credited, name)),
      'json')

    assert 'error' not in response['Location'], _error_text(response)
    credit = issue_revision.changeset.storyrevisions.get() \
        .story_credit_revisions.get()
    assert credit.signature == signatures[owner, name]


@pytest.mark.django_db
@pytest.mark.parametrize('credit, unknown', [
    ('Nobody (script) (signed) (signature: J. Art)', '"Nobody"'),
    ('J. Artist (script) (signed) (signature: No Name)',
     'signature "No Name"')])
def test_a_credit_with_an_unknown_name_gives_one_error(
      importer, credited_story, signatures, credit, unknown):
    """
    A creator or a signature which does not exist is the only error of the
    credit, whose signature then has no owner to compare.
    """
    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, _file_with_credits('json', credit),
      'json')

    text = _page_text(response)
    assert text.lower().count(' does not exist') == 1
    assert unknown.lower() + ' does not exist' in text.lower()
    assert 'belongs to' not in text


@pytest.mark.django_db
@pytest.mark.parametrize('owner, errors', [
    ('writer', []),
    ('artist', ['Creator of selected signature differs from selected '
                'creator.'])])
def test_the_form_refuses_the_signature_of_another_creator(
      credited_story, signatures, owner, errors):
    """The sequence form takes only a signature of the credited creator."""
    form = StoryCreditRevisionForm({
      'creator': CreatorNameDetail.objects.get(
        creator=signatures['writer', 'Doe'].creator).id,
      'credit_type': CreditType.objects.get(name='script').id,
      'is_signed': 'on', 'signature': signatures[owner, 'Doe'].id})

    form.is_valid()
    assert form.non_field_errors() == errors


def _post_upload(client, user, view_name, issue, content, file_format):
    """
    The response of the server for the file, posted by the user to the
    view of an upload form, an error 500 as a response; for Import Issue
    and Import Sequences into a new change of the issue.
    """
    client.force_login(user)
    client.raise_request_exception = False
    name, args = 'file', [issue.series_id]
    if view_name != 'import_issues_to_series':
        changeset = Changeset.objects.create(
          indexer=user, state=states.OPEN, change_type=CTYPES['issue'])
        IssueRevision.clone(issue, changeset)
        name, args = 'flatfile', [issue.id, changeset.id]
    return client.post(reverse(view_name, args=args), {
      name: SimpleUploadedFile('issue.' + file_format, content),
      BUTTONS[file_format]: '1'})


UPLOADS = ['import_issues_to_series', 'import_issue', 'import_stories']
NO_TEXT_FILE = 'The file cannot be read as text. Choose a CSV, TSV, JSON ' \
    'or YAML file; save a spreadsheet, such as an .xlsx or .ods file, as ' \
    'CSV first.'
# bytes of a file which is not UTF-8, with the encoding chardet names
NO_ENCODING = b'PK\x03\x04\xf2\xc6\xda\xca\xe3D'
NO_TEXT_FILES = [
  (NO_ENCODING, None),
  # an encoding which cannot read it
  (b'n\x81mero caf\xe9 \x8d', 'Windows-1254'),
  # an encoding which Python does not have
  (b'\xfe\xff\x00\x00abcd', 'X-ISO-10646-UCS-4-3412'),
  # the start of an .xlsx file, taken for a text with NUL characters
  (b'PK\x03\x04\x14\x00\x06\x00\x08\x00\x00\x00!\x00\xb5\x91',
   'Windows-1252')]


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('view_name', UPLOADS)
def test_a_file_of_no_known_encoding_is_refused(
      importer, credited_story, client, view_name, file_format):
    """
    A file whose encoding is not known, such as an .xlsx file chosen by
    mistake, is refused by each button of each upload form with the error
    page, which says what file to choose.
    """
    response = _post_upload(client, importer, view_name,
                            credited_story.issue, NO_ENCODING, file_format)

    assert response.status_code == 302
    assert NO_TEXT_FILE + ' Back to the <a href=' in _page_text(response)


@pytest.mark.django_db
@pytest.mark.parametrize('content, encoding', NO_TEXT_FILES)
def test_a_file_which_is_no_text_is_refused(
      importer, credited_story, client, content, encoding):
    """
    A file which is no text gets the same error page, whatever encoding is
    detected for it.
    """
    assert chardet.detect(content)['encoding'] == encoding

    response = _post_upload(client, importer, 'import_issue',
                            credited_story.issue, content, 'csv')

    assert response.status_code == 302
    assert NO_TEXT_FILE in _page_text(response)


@pytest.mark.django_db
def test_a_cell_too_long_for_a_csv_file_is_refused(
      importer, credited_story, client):
    """
    A CSV file with a cell longer than Python reads, as after a quote
    which is never closed, is refused with the error page.
    """
    content = b'record,number,notes\r\nissue,5,"' + \
        b'x' * (csv.field_size_limit() + 1)

    response = _post_upload(client, importer, 'import_issue',
                            credited_story.issue, content, 'csv')

    assert response.status_code == 302
    assert 'Invalid CSV format: field larger than field limit' in \
        _page_text(response)


@pytest.mark.django_db
@pytest.mark.parametrize('view_name', UPLOADS)
def test_an_upload_needs_the_permission_to_reserve(
      any_indexer, credited_story, client, view_name):
    """
    Each upload form is only for a user who may reserve: another one is
    asked to log in, and nothing is added.
    """
    issue = credited_story.issue
    content = _file_with_credits('json', '')
    revisions = IssueRevision.objects.count(), StoryRevision.objects.count()

    response = _post_upload(client, any_indexer, view_name, issue, content,
                            'json')

    assert response.status_code == 302
    assert response['Location'].startswith(settings.LOGIN_URL)
    # the issue of the change made for Import Issue and Import Sequences
    own = 0 if view_name == 'import_issues_to_series' else 1
    assert (IssueRevision.objects.count() - own,
            StoryRevision.objects.count()) == revisions


@pytest.mark.django_db
@pytest.mark.parametrize('view_name', ['export_issue_csv',
                                       'export_issue_record_csv'])
def test_a_download_needs_the_permission_to_reserve(
      any_indexer, any_added_issue, client, view_name):
    """The files of both formats are only for a user who may reserve."""
    client.force_login(any_indexer)

    response = client.get(reverse(view_name, args=[any_added_issue.id]))

    assert response.status_code == 302
    assert response['Location'].startswith(settings.LOGIN_URL)


@pytest.mark.django_db
@pytest.mark.parametrize('view, message', [
    (import_export.import_issue_from_file,
     'Only the reservation holder may import issue data.'),
    (import_export.import_sequences_from_file,
     'Only the reservation holder may import stories.')])
def test_only_the_reservation_holder_may_upload(importer, credited_story,
                                                view, message):
    """
    A file uploaded into the change of another indexer is refused, the
    change stays as it is.
    """
    issue = credited_story.issue
    changeset = Changeset.objects.create(indexer=importer, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    issue_revision = IssueRevision.clone(issue, changeset)
    other = User.objects.create_user('other')
    other.user_permissions.add(Permission.objects.get(codename='can_reserve'))
    content = json.dumps({
      'record': 'issue', 'number': '1', 'notes': 'changed by the import',
      'story_set': [{'type': 'comic story'}]}).encode()

    response = view(
      _request(other, 'post', {
        'flatfile': SimpleUploadedFile('issue.json', content), 'json': '1'}),
      issue.id, changeset.id)

    assert message in _page_text(response)
    issue_revision.refresh_from_db()
    assert issue_revision.notes != 'changed by the import'
    assert not changeset.storyrevisions.exists()


@pytest.mark.django_db
def test_import_issue_is_refused_with_sequences_present(importer,
                                                        credited_story):
    """
    A second Import Issue into a change, which then has the sequences of
    the first one, is refused and adds none.
    """
    issue = credited_story.issue
    content = _export(importer, issue.id, 'json')
    response, issue_revision = _import_into_new_changeset(
      importer, issue, content, 'json')
    assert 'error' not in response['Location'], _error_text(response)
    changeset = issue_revision.changeset
    assert changeset.storyrevisions.count() == 1

    response = import_export.import_issue_from_file(
      _request(importer, 'post', {
        'flatfile': SimpleUploadedFile('issue.json', content), 'json': '1'}),
      issue.id, changeset.id)

    assert 'There are already sequences present for' in _page_text(response)
    assert changeset.storyrevisions.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize('view_name', UPLOADS)
def test_a_button_without_a_file_goes_back(importer, any_added_issue, client,
                                           view_name):
    """
    A button of an upload form pressed without a file chosen goes back, to
    the series or to the change, and adds nothing.
    """
    issue = any_added_issue
    changeset = Changeset.objects.create(indexer=importer, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    IssueRevision.clone(issue, changeset)
    if view_name == 'import_issues_to_series':
        args = [issue.series_id]
        back = reverse('show_series', args=args)
    else:
        args, back = [issue.id, changeset.id], reverse('edit',
                                                       args=[changeset.id])
    changes = Changeset.objects.count()
    client.force_login(importer)
    client.raise_request_exception = False

    response = client.post(reverse(view_name, args=args), {'csv': '1'})

    assert (response.status_code, response.get('Location')) == (302, back)
    assert Changeset.objects.count() == changes
    assert not changeset.storyrevisions.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_import_issue_takes_one_issue(importer, credited_story, file_format):
    """Import Issue refuses a file with two issues, the issue is unchanged."""
    issues = [{'record': 'issue', 'number': number,
               'notes': 'changed by the import'} for number in ('1', '2')]
    if file_format in ('json', 'yaml'):
        content = json.dumps({'issue_set': issues})
    else:
        content = ''.join(
          (',' if file_format == 'csv' else '\t').join(row) + '\r\n'
          for row in [issues[0].keys()] + [row.values() for row in issues])

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content.encode(), file_format)

    assert 'The file must contain exactly one issue.' in _page_text(response)
    issue_revision.refresh_from_db()
    assert issue_revision.notes != 'changed by the import'


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('encoding, notes', [
    # UTF-8 with a BOM, as a spreadsheet program saves it
    ('utf-8-sig', 'caf\u00e9'),
    ('utf-16', 'caf\u00e9'),
    ('windows-1252', 'caf\u00e9'),
    ('windows-1251', '\u043f\u0440\u0438\u043a\u043b\u044e\u0447'
                     '\u0435\u043d\u0438\u044f \u0433\u0435\u0440'
                     '\u043e\u044f \u0432 \u0433\u043e\u0440\u043e'
                     '\u0434\u0435')])
def test_a_text_file_of_another_encoding_is_read(
      importer, credited_story, file_format, encoding, notes):
    """
    A text file which is not plain UTF-8 is read in its own encoding, its
    accents and letters are kept.
    """
    text = {
      'csv': 'record,number,notes\r\nissue,5,%s\r\n',
      'tsv': 'record\tnumber\tnotes\r\nissue\t5\t%s\r\n',
      'json': '{"record": "issue", "number": "5", "notes": "%s"}',
      'yaml': 'record: issue\nnumber: 5\nnotes: %s\n'}[file_format] % notes

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, text.encode(encoding), file_format)

    assert 'error' not in response['Location'], _error_text(response)
    issue_revision.refresh_from_db()
    assert (issue_revision.number, issue_revision.notes) == ('5', notes)


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
def test_an_upload_keeps_every_linked_object_of_a_sequence(
      importer, any_added_issue, any_language, file_format):
    """
    The features, feature names, feature logos and story arcs of a sequence
    come back from its file, each one when there are two.
    """
    from apps.gcd.models import FeatureLogo, StoryArc
    issue = Issue.objects.get(id=any_added_issue.id)
    _add_sequence(issue, None, 1, any_language,
                  Language.objects.get_or_create(
                    code='XZY', name='Other Language')[0])
    story = Story.objects.get(issue=issue)
    story.story_arc.add(StoryArc.objects.create(
      name='Another Arc', sort_name='Another Arc', language=any_language,
      description='', notes=''))
    logo = FeatureLogo.objects.create(name='Another Logo',
                                      sort_name='Another Logo', notes='')
    logo.feature.set(story.feature_object.all())
    story.feature_logo.add(logo)

    response, issue_revision = _import_into_new_changeset(
      importer, issue, _export(importer, issue.id, file_format), file_format)

    assert 'error' not in response['Location'], _error_text(response)
    imported = issue_revision.changeset.storyrevisions.get()
    for name, count in (('feature_object', 1), ('feature_name', 1),
                        ('feature_logo', 2), ('story_arc', 2)):
        expected = set(getattr(story, name).all())
        assert len(expected) == count
        assert set(getattr(imported, name).all()) == expected, name


@pytest.mark.django_db
@pytest.mark.parametrize('name, message', [
    ('No Arc', 'story arc "No Arc" does not exist'),
    ('{No Arc}', 'missing name'),
    ('First Arc {} {}', 'empty anchor')])
def test_a_wrong_name_in_a_list_is_quoted_with_its_place(
      importer, credited_story, name, message):
    """
    The place of a wrong name is the one in its list: a name which does not
    exist, a disambiguation without a name or an empty official name.
    """
    from apps.gcd.models import StoryArc
    StoryArc.objects.create(
      name='First Arc', sort_name='First Arc', description='', notes='',
      language=credited_story.issue.series.language)
    content = _flat_with(importer, credited_story, 'notes', '')
    rows = _load(content, 'tsv')
    rows[0].append('story_arc')
    rows[1].append('')
    rows[2].append('First Arc; ' + name)

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      '\r\n'.join('\t'.join(row) for row in rows[:3]).encode(), 'tsv')

    assert 'at line 3, column story_arc, position 12: ' + message in \
        _page_text(response)


@pytest.mark.django_db
def test_a_certain_page_count_of_format_1_0_stays_certain(importer,
                                                          credited_story):
    """A page count of format 1.0 is uncertain only with a question mark."""
    row = list(LEGACY_ISSUE)
    row[LEGACY_PAGE_COUNT] = '36'

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, '\t'.join(row).encode(), 'tsv')

    assert 'error' not in response['Location'], _error_text(response)
    issue_revision.refresh_from_db()
    assert (issue_revision.page_count,
            issue_revision.page_count_uncertain) == (Decimal(36), False)


@pytest.mark.django_db
@pytest.mark.parametrize('file_format, separator', [('csv', ','),
                                                    ('tsv', '\t')])
def test_a_repeated_column_is_refused(importer, credited_story, file_format,
                                      separator):
    """A column given twice is refused, it would hide the first value."""
    content = '\r\n'.join(separator.join(row) for row in [
      ('record', 'number', 'number'), ('issue', '5', '6')])

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue, content.encode(), file_format)

    assert 'at line 1: unknown or repeated column' in _page_text(response)
    before = issue_revision.number
    issue_revision.refresh_from_db()
    assert issue_revision.number == before


@pytest.mark.django_db
@pytest.mark.parametrize('name', ['Night Star', 'NIGHT STAR'])
def test_format_1_0_prefers_the_name_as_written(importer, any_added_issue,
                                                name):
    """
    Of two brands apart only in case, format 1.0, which finds a name in any
    case, takes the one written as in the file.
    """
    brands = {}
    for brand_name in ('Night Star', 'NIGHT STAR'):
        brands[brand_name] = Brand.objects.create(name=brand_name)
        BrandUse.objects.create(publisher=any_added_issue.series.publisher,
                                emblem=brands[brand_name])

    response, issue_revision = _import_into_new_changeset(
      importer, any_added_issue, _legacy_file_with_brand('tsv', name), 'tsv')

    assert 'error' not in response['Location'], _error_text(response)
    assert list(issue_revision.brand_emblem.all()) == [brands[name]]


@pytest.mark.django_db
@pytest.mark.parametrize('names', [('Marvel', 'DC'), ('DC', 'Marvel')])
def test_appearances_are_ordered_by_universe(any_added_story, any_language,
                                             names):
    """
    Two appearances of a character apart only in the universe of its group
    are written in the order of the universes, whichever was added first.
    """
    from apps.gcd.models import Universe
    character = CharacterNameDetail.objects.create(
      name='Twice', sort_name='Twice', is_official_name=True,
      character=Character.objects.create(
        name='Twice', sort_name='Twice', disambiguation='',
        language=any_language, description='', notes=''))
    for name in names:
        StoryCharacter.objects.create(
          story=any_added_story, character=character, notes='',
          group_universe=Universe.objects.create(
            multiverse=name, name='', designation='mainstream',
            description='', notes=''))

    issue = Issue.objects.get(id=any_added_story.issue_id)
    story, = [story for story in issue_record(issue)[
               'story_set'] if 'characters' in story]
    text = story['characters']

    assert text.count('Twice') == 2
    assert text.index('DC') < text.index('Marvel')


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('credit_name', ['signed', 'Credited, signed',
                                         'inks', 'as: me'])
def test_a_credit_name_which_reads_as_a_keyword_comes_back(
      importer, credited_story, all_credit_types, file_format, credit_name):
    """
    A credit name which is also a flag, a credit type or a keyed value of a
    credit is escaped in the file and comes back as the credit name.
    """
    StoryCredit.objects.filter(
      story=credited_story, credit_type__name='script').delete()
    StoryCredit.objects.filter(story=credited_story).update(
      is_credited=False, credited_as='', is_signed=False, signature=None,
      signed_as='', credit_name=credit_name)

    response, issue_revision = _import_into_new_changeset(
      importer, credited_story.issue,
      _export(importer, credited_story.issue.id, file_format), file_format)

    assert 'error' not in response['Location'], _error_text(response)
    credit = issue_revision.changeset.storyrevisions.get() \
        .story_credit_revisions.get()
    assert (credit.credit_name, credit.credit_type.name, credit.is_credited,
            credit.is_signed, credit.credited_as) == (
      credit_name, 'pencils', False, False, '')


@pytest.mark.django_db
def test_a_cover_row_follows_only_a_variant_in_a_series(importer,
                                                        any_added_issue):
    """
    In a series import of format 1.0 a row with 'cover' in its second cell
    after an issue which is no variant is an issue, 'cover' its volume, as
    GCD read it before.
    """
    row = ['8', 'cover'] + LEGACY_ISSUE[2:]

    response = _import_rows_to_series(importer, any_added_issue.series,
                                      [LEGACY_ISSUE, row])

    assert 'error' not in response['Location'], _error_text(response)
    added = [changeset.issuerevisions.get() for changeset in
             Changeset.objects.filter(
               change_type=CTYPES['issue_add'], indexer=importer)
             .order_by('id')]
    assert [revision.number for revision in added] == ['7', '8']
    assert added[1].volume == 'cover'


@pytest.mark.django_db
def test_a_deleted_issue_is_not_the_base_of_a_variant(importer,
                                                      any_added_issue):
    """
    A variant is added to the issue of its number, though the series also
    has a deleted issue of that number.
    """
    issue = Issue.objects.get(id=any_added_issue.id)
    Issue.objects.create(series=issue.series, number=issue.number,
                         sort_code=issue.sort_code + 1, deleted=True)

    response = _import_rows_to_series(importer, issue.series,
                                      [_variant_row(issue)])

    assert 'error' not in response['Location'], _error_text(response)
    added = Changeset.objects.get(
      change_type=CTYPES['issue_add'], indexer=importer).issuerevisions.get()
    assert added.variant_of == issue
