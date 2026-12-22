"""
The parts that all editing forms share show their texts in the language
of the page when the message file of that language translates them: the
help texts, labels and messages of the module support, the award forms,
the frames that add a record, change a record, change issues in bulk and
confirm a deletion, the rows of a formset and the scans above a form. The
tests use their own message files for six languages; Italian is one
example among them. The texts that change with a number have their plural
forms, which differ in French, Serbian and Japanese.
"""
import html
import io
import re
from datetime import date
from types import SimpleNamespace

import polib
import pytest
from django import forms
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist
from django.core.files.base import ContentFile
from django.test import override_settings
from django.urls import reverse
from django.utils import translation
from django.utils.html import escape, escapejs
from PIL import Image as pyImage

from apps.gcd.models import (Award, ExternalSite, Image, ImageType, Issue,
                             Series)
from apps.indexer.models import Indexer
from apps.gcd.templatetags.display import absolute_url, show_story_short
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.forms import (DateRevisionForm, ExternalLinkRevisionForm,
                           ForeignKeyField, OngoingReservationForm)
from apps.oi.forms import support
from apps.oi.models import (CTYPES, AwardRevision, Changeset,
                            ChangesetComment, IssueRevision,
                            ReceivedAwardRevision, RevisionLock)
from apps.oi.templatetags.editing import header_link, link_other_reprint

# The languages of the test message files.
LANGUAGES = ('it', 'de', 'fr', 'es', 'sr', 'ja')
# The plural forms of each language, as the message file gives them.
PLURAL_FORMS = {
    'it': 'nplurals=2; plural=(n != 1);',
    'de': 'nplurals=2; plural=(n != 1);',
    'fr': 'nplurals=2; plural=(n > 1);',
    'es': 'nplurals=2; plural=(n != 1);',
    'sr': 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && '
          'n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);',
    'ja': 'nplurals=1; plural=0;',
}
# The module texts of support that a form shows as they are: plain texts
# and the values of dictionaries of help texts and labels.
MODULE_TEXTS = (
    'CREATOR_CREDIT_HELP', 'NO_CREATOR_CREDIT_HELP', 'KEYWORDS_HELP',
    'NOTES_HELP', 'GENERIC_ERROR_MESSAGE', 'OFFICIAL_NAME_MESSAGE',
    'CREATOR_HELP_TEXTS', 'CREATOR_MEMBERSHIP_HELP_TEXTS',
    'CREATOR_ARTINFLUENCE_HELP_TEXTS', 'CREATOR_NONCOMICWORK_HELP_TEXTS',
    'CREATOR_RELATION_HELP_TEXTS', 'CREATOR_SIGNATURE_HELP_TEXTS',
    'PUBLISHER_HELP_TEXTS', 'PRINTER_HELP_TEXTS', 'SERIES_HELP_TEXTS',
    'ISSUE_LABELS', 'ISSUE_HELP_TEXTS', 'VARIANT_NAME_HELP_TEXT',
    'VARIANT_COVER_STATUS_HELP_TEXT', 'BIBLIOGRAPHIC_ENTRY_HELP_TEXT')
# The texts of the buttons put in a label, and of the warning of a title.
TITLE = 'Title'
TITLE_CASE = 'To Title Case'
TITLE_CASE_TIP = ('Capitalizes the words by the English rules of the wiki '
                  'page Title Capitalization. Check the result.')
TITLE_WARNING = ('The title was in capitals only: check the abbreviations '
                 'and names such as USA or iTunes, which lost their '
                 'capitals.')
CREDIT_DESCRIPTION = 'Credit description'
LOWER_CASE = 'To Lower Case'
# The labels and help texts of the fields of the shared forms.
NAME, NOTES, COMMENTS, KEYWORDS, DESCRIPTION = (
    'Name', 'Notes', 'Comments', 'Keywords', 'Description')
COMMENTS_HELP = ('Information about the changes submitted. Will not be '
                 'displayed, but is stored in the change history.')
DESCRIPTION_HELP = (
    'A concise description, including background and premise. For visual '
    'structure, one can use the <a href="https://commonmark.org/help/">'
    'markdown syntax</a>. See below after notes for more information.')
SOURCE = ('source description', 'source type')
BIRTH_SOURCE = ('Birth date source description', 'Birth date source type')
# The messages of the checks of the module support.
YEAR_RANGE = '%(field)s must be between 1700 and %(year)d.'
YEAR_BEGAN, YEAR_ENDED = 'Year began', 'Year ended'
YEAR_ORDER = 'Year ended cannot be before year began.'
YEAR_OVERALL_ORDER = 'Year overall ended cannot be before year overall began.'
KEYWORD_CHARACTERS = ('The following characters are not allowed in a '
                      'keyword: < > { } : / \\ | @ , ’ Also a linebreak is '
                      'not allowed.')
KEYWORD_LENGTH = 'A keyword cannot be longer than 100 characters.'
EXTRA_SEMICOLON = 'An extra ";" needs to be removed.'
NO_VALID_ID = '%(id)d is not the ID of a valid %(target)s'
MULTIPLE_IDS = '%(id)d matched multiple instances of %(target)s'
KEYWORDS_FIELD = 'The following characters are not allowed in a keyword: '
MATCHING = 'Matching phrase "%(phrase)s" from "%(site)s" is not in "%(link)s".'
SITE, LINK = 'Site', 'Link'
# The messages of the form of a received award.
BOTH_NAMES = 'Award name and no award name checkbox cannot both be filled in.'
NO_NAME = 'Either enter the award name or check no award name.'
SOURCE_BOTH = 'Source description and source type must both be set.'
# The texts of the form that reserves the new issues of a series and of
# the form of a date of a record.
ONGOING_TARGET = 'Available Series'
ONGOING_HELP = ('The numeric database ID of a series that does not already '
                'have an ongoing reservation')
DATE_HELP = ('Enter date as YYYY-MM-DD or parts thereof. A ? can be used in '
             'each part to indicate uncertainty.')
AWARD_FIELDS = ('Award', 'Award name', 'No award name', 'Award year',
                'Award year uncertain', NOTES)
# The texts of the frames.
CANCEL = 'Cancel'
ADD_ANOTHER, REMOVE_ABOVE = 'Add Another', 'Remove Above'
ADDING_AWARD, SUBMIT_AWARD = 'Adding Award', 'Submit New Award'
ADDING_RECEIVED = 'Adding the Award: %(award)s for %(kind)s: %(recipient)s'
SUBMIT_RECEIVED = 'Submit new received award'
ISSUE = 'Issue'
ADDING_PUBLISHER, SUBMIT_PUBLISHER = 'Adding Publisher', 'Submit New Publisher'
ADDING_ISSUE = 'Adding Issue to %(series)s'
ADDING_ISSUE_TITLE = 'Adding Issue'
SUBMIT_ISSUE = 'Submit New Issue'
COPY_ISSUE = 'Submit New Issue And Copy From Predecessor'
ADDING_CREATOR, SUBMIT_CREATOR = 'Adding Creator', 'Submit New Creator'
COMPARE = 'Compare Changes'
DISCUSS = 'Discuss'
DISCARD = 'Discard All Changes'
INDICIA_SCAN = 'Indicia Scan'
NEW_WINDOW = 'Open in a new window'
REVISION_BUTTONS = ('Save And Continue Editing',
                    'Save And Return To Changeset',
                    'Return To Changeset Without Saving')
MIGRATE = 'Save And Migrate Credits'
DELETION_TITLE = 'Confirm deletion of %(object)s'
DELETION_QUESTION = 'Are you sure you want to delete %(object)s?'
DELETION_REASON = 'Please explain the reason for deletion (required):'
CONFIRM_DELETION = 'Confirm Deletion'
CHANGING_ISSUES = 'Changing Issues'
BULK_NOTE = ('Note that only fields which are currently the same for all '
             'issues can be changed.')
BULK_SUBMIT = 'Submit bulk change Issues'
EMBLEM_AT = '%(emblem)s at %(publisher)s (%(year)s)'
TWO_ISSUES = '%(first)s and %(second)s'
REPRINT_OF = '%(story)s <br> of %(issue)s'
# The texts that change with a number, as (singular, plural).
MATCH = ('%(count)s issue matches the search criteria.',
         '%(count)s issues match the search criteria.')
UNRESERVED = ('Only %(count)s of these issues is currently unreserved and '
              'will be part of this bulk change.',
              'Only %(count)s of these issues are currently unreserved and '
              'will be part of this bulk change.')
RESERVED = ('The following %(count)s issue is currently reserved by other '
            'indexers and will not be part of the change:',
            'The following %(count)s issues are currently reserved by other '
            'indexers and will not be part of the change:')
PLURALS = (MATCH, UNRESERVED, RESERVED)
# The message above a form that its checks refuse, as the module support
# writes it (the module text is lazy: read later, it gives the language
# of the last page asked).
GENERIC_ERROR = ('Please correct the field errors.  Scroll down to see '
                 'the specific error message(s) next to each field.')


# The labels of the fields of the issue forms that Django made from the
# field names, by field name; the credit sense of "Editing" has its own
# context in the message files.
ISSUE_FIELD_LABELS = {
    'reservation_requested': 'Reservation requested',
    'number': 'Number',
    'variant_name': 'Variant name',
    'variant_cover_status': 'Variant cover status',
    'title': 'Title',
    'no_title': 'No title',
    'volume': 'Volume',
    'no_volume': 'No volume',
    'volume_not_printed': 'Volume not printed',
    'display_volume_with_number': 'Display volume with number',
    'publication_date': 'Publication date',
    'year_on_sale': 'Year on sale',
    'month_on_sale': 'Month on sale',
    'day_on_sale': 'Day on sale',
    'on_sale_date_uncertain': 'On sale date uncertain',
    'indicia_frequency': 'Indicia frequency',
    'no_indicia_frequency': 'No indicia frequency',
    'price': 'Price',
    'page_count': 'Page count',
    'page_count_uncertain': 'Page count uncertain',
    'editing': 'Editing',
    'no_editing': 'No editing',
    'indicia_printer_not_printed': 'Indicia printer not printed',
    'indicia_printer_sourced_by': 'Indicia printer sourced by',
    'barcode': 'Barcode',
    'no_barcode': 'No barcode',
}
VARIANT_KEYS = ('variant_name', 'variant_cover_status')
# Those that the bulk change of issues shows: the others belong to one
# issue.
BULK_KEYS = ('no_title', 'volume', 'no_volume', 'volume_not_printed',
             'display_volume_with_number', 'publication_date',
             'indicia_frequency', 'no_indicia_frequency', 'price',
             'page_count', 'page_count_uncertain', 'editing', 'no_editing',
             'indicia_printer_not_printed', 'indicia_printer_sourced_by',
             'no_barcode')
TEXTS = (
    TITLE, TITLE_CASE, TITLE_CASE_TIP, TITLE_WARNING, CREDIT_DESCRIPTION,
    LOWER_CASE, NAME, NOTES, COMMENTS, KEYWORDS, DESCRIPTION, COMMENTS_HELP,
    DESCRIPTION_HELP, YEAR_RANGE, YEAR_BEGAN, YEAR_ENDED, YEAR_ORDER,
    YEAR_OVERALL_ORDER, KEYWORD_CHARACTERS, KEYWORD_LENGTH, EXTRA_SEMICOLON,
    NO_VALID_ID, MULTIPLE_IDS, KEYWORDS_FIELD, MATCHING, SITE, LINK,
    BOTH_NAMES, NO_NAME, SOURCE_BOTH, ONGOING_TARGET, ONGOING_HELP,
    DATE_HELP, CANCEL, ADD_ANOTHER, REMOVE_ABOVE,
    ADDING_AWARD, SUBMIT_AWARD, ADDING_RECEIVED, SUBMIT_RECEIVED, ISSUE,
    ADDING_PUBLISHER, SUBMIT_PUBLISHER, ADDING_ISSUE, SUBMIT_ISSUE,
    ADDING_ISSUE_TITLE, COPY_ISSUE, ADDING_CREATOR, SUBMIT_CREATOR,
    COMPARE, DISCUSS, DISCARD,
    INDICIA_SCAN, NEW_WINDOW, MIGRATE, DELETION_TITLE, DELETION_QUESTION,
    DELETION_REASON, CONFIRM_DELETION, CHANGING_ISSUES, BULK_NOTE,
    BULK_SUBMIT, EMBLEM_AT, TWO_ISSUES, REPRINT_OF) + SOURCE + \
    BIRTH_SOURCE + AWARD_FIELDS + REVISION_BUTTONS


def _in(language, text):
    """Return the test translation of a text in a language."""
    return '[%s] %s' % (language, text)


def _plural(language, texts, form):
    """Return the test translation of one plural form of a text."""
    return '[%s %d] %s' % (language, form, texts[min(form, 1)])


def _form_of(language, count):
    """Return the number of the plural form of a count in a language."""
    if language == 'ja':
        return 0
    if language == 'fr':
        return int(count > 1)
    if language == 'sr':
        if count % 10 == 1 and count % 100 != 11:
            return 0
        if 2 <= count % 10 <= 4 and not 10 <= count % 100 < 20:
            return 1
        return 2
    return int(count != 1)


def _module_texts(keys=None):
    """
    Return the module texts of support that a form shows, in the active
    language, by their name and their key in a dictionary (None for a
    plain text). With keys, only the texts of those keys.
    """
    texts = {}
    for name in MODULE_TEXTS:
        value = getattr(support, name)
        if isinstance(value, dict):
            for key, text in value.items():
                texts[name, key] = str(text)
        else:
            texts[name, None] = str(value)
    if keys is not None:
        texts = {key: text for key, text in texts.items() if key in keys}
    return texts


# The keys of the texts that the module support writes, read when the
# tests are collected: the issue forms add to its dictionaries, in place,
# keys of their own ('after', 'reservation_requested') each time they
# build the form that adds an issue, which are not texts of support.
SUPPORT_KEYS = frozenset(_module_texts())


@pytest.fixture
def languages(settings, tmp_path):
    """
    The message file of each language of the test holds a test
    translation of each text of the module support, of the pages and of
    the messages, and each plural form of the texts with a number.
    """
    texts = set(TEXTS) | {
      text for key, text in _module_texts(SUPPORT_KEYS).items()
      if key != ('ISSUE_LABELS', 'editing')} | {
      text for key, text in ISSUE_FIELD_LABELS.items() if key != 'editing'}
    for language in LANGUAGES:
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                            'Plural-Forms': PLURAL_FORMS[language]}
        for text in sorted(texts):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
        catalog.append(polib.POEntry(
          msgctxt='credit', msgid=ISSUE_FIELD_LABELS['editing'],
          msgstr=_in(language, ISSUE_FIELD_LABELS['editing'])))
        forms_count = int(PLURAL_FORMS[language].split(';')[0][-1])
        for singular, plural in PLURALS:
            catalog.append(polib.POEntry(
              msgid=singular, msgid_plural=plural,
              msgstr_plural={form: _plural(language, (singular, plural),
                                           form)
                             for form in range(forms_count)}))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


@pytest.fixture(autouse=True)
def back_to_english():
    """The language of the last page asked does not stay on."""
    yield
    translation.deactivate()


@pytest.fixture
def media_root(tmp_path):
    """Store the scans of the test in a folder of its own."""
    with override_settings(MEDIA_ROOT=f'{tmp_path}/media/'):
        yield tmp_path


@pytest.fixture
def indexer_client(client, any_indexer, any_language):
    """
    A client logged in as an indexer who may add and edit, with the
    collector that a confirmed account gets, which the search needs.
    """
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    Collector.objects.create_collector(
      any_indexer,
      grade_system=ConditionGradeScale.objects.create(name='Test scale'),
      default_language=any_language)
    client.force_login(any_indexer)
    return client


@pytest.fixture
def award(any_adding_changeset):
    """
    An award added by an approved change, with nothing that blocks its
    change or deletion.
    """
    revision = AwardRevision.objects.create(
      changeset=any_adding_changeset, name='Test Award', notes='')
    revision.commit_to_display()
    any_adding_changeset.state = states.APPROVED
    any_adding_changeset.save()
    return revision.award


def _content(response):
    """Return the page as a browser reads its texts, spaces made one."""
    return ' '.join(html.unescape(response.content.decode()).split())


def _get(client, url, language=None):
    """Return a page, in a language."""
    response = client.get(url + ('?lang=%s' % language if language else ''))
    assert response.status_code == 200
    return response


def _post(client, url, data, language=None):
    """Return the page that shows again a form that is refused."""
    response = client.post(
      url + ('?lang=%s' % language if language else ''), data)
    assert response.status_code == 200
    return response


def _model_help_text(form, name):
    """Return the help text of the model field of a form field."""
    try:
        return form._meta.model._meta.get_field(name).help_text
    except FieldDoesNotExist:
        return None


def _field_texts(form):
    """
    Return the labels and help texts that the visible fields of a form
    show, by field name and kind of text. The help texts written in the
    models are left out: they are not texts of these forms.
    """
    texts = {}
    for name in form.fields:
        field = form[name]
        if field.is_hidden:
            continue
        texts[name, 'label'] = str(field.label)
        if field.help_text and \
           field.help_text != _model_help_text(form, name):
            texts[name, 'help text'] = str(field.help_text)
    return texts


def _not_on_page(page, texts):
    """
    Return the texts that the page does not show. A text found is taken
    out of the page, longest first, so that a label is not found inside
    a help text that starts with it.
    """
    missing = []
    for text in sorted(texts, key=len, reverse=True):
        text = ' '.join(text.split())
        if text in page:
            page = page.replace(text, '')
        else:
            missing.append(text)
    return missing


def _received_award_url(award, issue):
    """Return the page that adds a received award of an issue."""
    return reverse('add_received_award', kwargs={
      'award_id': award.id, 'model_name': 'issue', 'id': issue.id})


@pytest.mark.django_db
@pytest.mark.parametrize('language', LANGUAGES)
def test_module_texts_in_each_language(languages, language):
    """Each help text and label of the module support is translated."""
    english = _module_texts(SUPPORT_KEYS)

    with translation.override(language):
        translated = _module_texts(SUPPORT_KEYS)

    assert [(key, text) for key, text in translated.items()
            if text != _in(language, english[key])] == []


@pytest.mark.parametrize('language', LANGUAGES)
def test_button_labels_in_each_language(languages, language):
    """
    The labels with a button, of a title and of a credit description,
    and the warning of the title, show the texts of the language.
    """
    with translation.override(language):
        title = str(support.TITLE_CASE_LABEL)
        warning = str(support.TITLE_CASE_WARNING)
        credit = str(support.CREDIT_NAME_LABEL)

    assert title.startswith(escape(_in(language, TITLE)) + ':')
    assert '>%s</button>' % escape(_in(language, TITLE_CASE)) in title
    assert 'title="%s"' % escape(_in(language, TITLE_CASE_TIP)) in title
    assert escape(_in(language, TITLE_WARNING)) in warning
    assert credit.startswith(escape(_in(language, CREDIT_DESCRIPTION)) + ':')
    assert '>%s</button>' % escape(_in(language, LOWER_CASE)) in credit


def test_button_labels_in_english():
    """In English the labels with a button are the same as before."""
    assert str(support.TITLE_CASE_LABEL) == (
      'Title: <br class="max-sm:hidden">'
      '<button type="button" class="mx-0 btn-blue-editing inline" '
      'title="Capitalizes the words by the English rules of the wiki page '
      'Title Capitalization. Check the result." '
      'onclick="titleCaseField(this.parentElement.control)">To Title Case'
      '</button>')
    assert str(support.TITLE_CASE_WARNING) == (
      '<p data-title-case="warning" class="hidden font-medium text-red-700">'
      'The title was in capitals only: check the abbreviations and names '
      'such as USA or iTunes, which lost their capitals.</p>')
    assert str(support.CREDIT_NAME_LABEL) == (
      'Credit description: '
      '<button type="button" class="mx-0 btn-blue-editing inline" '
      'onclick="const field = this.parentElement.control; '
      'field.value = field.value.toLowerCase()">To Lower Case</button> ')


def _shared_fields():
    """
    Return the label and help text of each field of the shared forms
    and of the source fields, by form and field name.
    """
    fields = {}
    for form in (support.BaseForm, support.KeywordBaseForm,
                 support.CharacterBaseForm):
        for name, field in form.base_fields.items():
            fields[form.__name__, name] = (
              str(field.label), str(field.help_text or ''))
    for sourced in ('', 'birth_date'):
        form = SimpleNamespace(fields={})
        support.add_data_source_fields(form, sourced)
        for name, field in form.fields.items():
            fields['source', name] = (str(field.label), '')
    return fields


@pytest.mark.parametrize('language', LANGUAGES)
def test_shared_fields_in_each_language(languages, language):
    """
    The notes, comments, keywords and description of the shared forms and
    the source fields have a label and a help text of the language.
    """
    with translation.override(language):
        fields = _shared_fields()

    notes = (_in(language, NOTES), _in(language, support.NOTES_HELP))
    comments = (_in(language, COMMENTS), _in(language, COMMENTS_HELP))
    keywords = (_in(language, KEYWORDS), '')
    assert fields == {
      ('BaseForm', 'notes'): notes,
      ('BaseForm', 'comments'): comments,
      ('KeywordBaseForm', 'notes'): notes,
      ('KeywordBaseForm', 'comments'): comments,
      ('KeywordBaseForm', 'keywords'): keywords,
      ('CharacterBaseForm', 'notes'): notes,
      ('CharacterBaseForm', 'comments'): comments,
      ('CharacterBaseForm', 'keywords'): keywords,
      ('CharacterBaseForm', 'description'): (
        _in(language, DESCRIPTION), _in(language, DESCRIPTION_HELP)),
      ('source', '_source_description'): (_in(language, SOURCE[0]), ''),
      ('source', '_source_type'): (_in(language, SOURCE[1]), ''),
      ('source', 'birth_date_source_description'): (
        _in(language, BIRTH_SOURCE[0]), ''),
      ('source', 'birth_date_source_type'): (
        _in(language, BIRTH_SOURCE[1]), ''),
    }


def _year_form(**years):
    """Return what the year checks read of a form with changed years."""
    return SimpleNamespace(cleaned_data=years, changed_data=list(years))


def _messages(check, *args):
    """Return the messages of the ValidationError that a check raises."""
    with pytest.raises(forms.ValidationError) as error:
        check(*args)
    return error.value.messages


@pytest.mark.django_db
@pytest.mark.parametrize('language', LANGUAGES)
def test_check_messages_in_each_language(languages, language, award):
    """The messages of the checks of the module support are translated."""
    last_year = date.today().year + 1
    with translation.override(language):
        ranges = [_messages(support._check_year_range,
                            _year_form(**{field: 3000}))
                  for field in ('year_began', 'year_ended')]
        order = _messages(support._check_year_order,
                          {'year_began': 2000, 'year_ended': 1990})
        overall = _messages(support._check_year_order,
                            {'year_overall_began': 2000,
                             'year_overall_ended': 1990})
        keywords = [_messages(support._clean_keywords, {'keywords': text})
                    for text in ('a<b', 'a' * 100, 'a;;b')]
        not_valid = _messages(
          support.ForeignKeyField(Award.objects.all(), 'award').clean,
          award.id + 1)
        for name in ('First Prize', 'Second Prize'):
            award.receivedaward_set.create(award_name=name, notes='')
        # the award comes once for each of its received awards
        multiple = _messages(
          support.ForeignKeyField(Award.objects.filter(
            receivedaward__notes=''), 'award').clean, award.id)
        field = _messages(support.KeywordsField().clean, 'a<b')

    assert ranges == [
      [_in(language, YEAR_RANGE) % {'field': _in(language, YEAR_BEGAN),
                                    'year': last_year}],
      [_in(language, YEAR_RANGE) % {'field': _in(language, YEAR_ENDED),
                                    'year': last_year}]]
    assert order == [_in(language, YEAR_ORDER)]
    assert overall == [_in(language, YEAR_OVERALL_ORDER)]
    assert keywords == [[_in(language, KEYWORD_CHARACTERS)],
                        [_in(language, KEYWORD_LENGTH)],
                        [_in(language, EXTRA_SEMICOLON)]]
    assert not_valid == [_in(language, NO_VALID_ID) % {
      'id': award.id + 1, 'target': 'award'}]
    assert multiple == [_in(language, MULTIPLE_IDS) % {
      'id': award.id, 'target': 'award'}]
    assert field == [_in(language, KEYWORDS_FIELD)
                     + ' '.join(support.KeywordsField._NOT_ALLOWED)]


@pytest.mark.django_db
def test_check_messages_in_english(award):
    """In English the messages of the checks are the same as before."""
    last_year = date.today().year + 1

    assert _messages(support._check_year_range,
                     _year_form(year_ended=3000)) == [
      'Year ended must be between 1700 and %d.' % last_year]
    assert _messages(support._check_year_order,
                     {'year_overall_began': 2000,
                      'year_overall_ended': 1990}) == [YEAR_OVERALL_ORDER]
    assert _messages(support._clean_keywords,
                     {'keywords': 'a;;b'}) == [EXTRA_SEMICOLON]
    assert _messages(
      support.ForeignKeyField(Award.objects.all(), 'award').clean,
      award.id + 1) == ['%d is not the ID of a valid award' % (award.id + 1)]


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_external_link_texts(languages, language):
    """
    The site and the link of an external link have labels of the
    language, and the message about a link of another site too.
    """
    site = ExternalSite.objects.create(site='Wikipedia',
                                       matching='wikipedia.org')
    link = 'https://example.com/'
    show = (lambda text: _in(language, text)) if language else str
    with translation.override(language or 'en'):
        form = ExternalLinkRevisionForm(data={'site': site.id,
                                              'link': link})
        labels = [str(form[name].label) for name in ('site', 'link')]
        assert not form.is_valid()
        errors = form.non_field_errors()

    assert labels == [show(SITE), show(LINK)]
    assert errors == [show(MATCHING) % {
      'phrase': 'wikipedia.org', 'site': 'Wikipedia', 'link': link}]


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_reservation_and_date_texts(languages, award, language):
    """
    The form that reserves the new issues of a series and the form of a
    date of a record show their help texts and messages in the language,
    and the database ID that finds no record or more than one record too.
    """
    show = (lambda text: _in(language, text)) if language else str
    with translation.override(language or 'en'):
        not_valid = _messages(
          ForeignKeyField(Award.objects.all(), 'award').clean, award.id + 1)
        for name in ('First Prize', 'Second Prize'):
            award.receivedaward_set.create(award_name=name, notes='')
        # the award comes once for each of its received awards
        multiple = _messages(
          ForeignKeyField(Award.objects.filter(receivedaward__notes=''),
                          'award').clean, award.id)
        reservation = OngoingReservationForm(data={'series': 0})
        reservation_help = str(reservation['series'].help_text)
        reservation_errors = [str(error)
                              for error in reservation.errors['series']]
        date_form = DateRevisionForm(
          data={'birth_date-date': '2000',
                'birth_date-birth_date_source_description': 'A book'},
          prefix='birth_date')
        date_help = str(date_form['date'].help_text)
        # a lazy message is read here, in the language of the form
        date_errors = [str(error) for error in
                       date_form.errors['birth_date_source_description']]

    assert not_valid == [show(NO_VALID_ID) % {'id': award.id + 1,
                                              'target': 'award'}]
    assert multiple == [show(MULTIPLE_IDS) % {'id': award.id,
                                              'target': 'award'}]
    assert reservation_help == show(ONGOING_HELP)
    assert reservation_errors == [show(NO_VALID_ID) % {
      'id': 0, 'target': show(ONGOING_TARGET)}]
    assert date_help == show(DATE_HELP)
    assert date_errors == [show(SOURCE_BOTH)]


@pytest.mark.django_db
@pytest.mark.parametrize('language', LANGUAGES)
def test_award_pages_in_each_language(indexer_client, languages, award,
                                      any_added_issue, language):
    """
    The pages that add an award and a received award show each label and
    help text of their forms and the texts of the frame in the language.
    """
    received_url = _received_award_url(award, any_added_issue)
    for url, texts in (
            (reverse('add_award'), (ADDING_AWARD, SUBMIT_AWARD, CANCEL)),
            (received_url, (SUBMIT_RECEIVED, CANCEL))):
        english = _field_texts(_get(indexer_client, url).context['form'])
        assert english
        response = _get(indexer_client, url, language)
        translated = _field_texts(response.context['form'])
        assert translated.keys() == english.keys()
        assert [(key, text) for key, text in translated.items()
                if text != _in(language, english[key])] == []
        assert _not_on_page(_content(response), [
          _in(language, text) for text in texts]) == []

    page = _content(_get(indexer_client, received_url, language))
    assert _in(language, ADDING_RECEIVED) % {
      'award': award, 'kind': _in(language, ISSUE),
      'recipient': any_added_issue} in page


@pytest.mark.django_db
def test_award_pages_in_english(indexer_client, languages, award,
                                any_added_issue):
    """In English the award pages show the same texts as before."""
    page = _content(_get(indexer_client, reverse('add_award')))
    assert _not_on_page(page, (ADDING_AWARD, SUBMIT_AWARD, CANCEL, NAME,
                               NOTES, COMMENTS, COMMENTS_HELP)) == []

    page = _content(_get(indexer_client,
                         _received_award_url(award, any_added_issue)))
    assert _not_on_page(page, (
      'Adding the Award: %s for Issue: %s' % (award, any_added_issue),
      SUBMIT_RECEIVED, CANCEL, COMMENTS, COMMENTS_HELP)
      + AWARD_FIELDS[1:] + SOURCE) == []
    assert '[it]' not in page


# The data of a received award that its form refuses, and the messages
# that the page then shows.
REFUSED_AWARDS = (
    ({'award_name': 'Prize', 'no_award_name': 'on'}, (BOTH_NAMES,)),
    ({'award_name': ''}, (NO_NAME,)),
    ({'award_name': 'Prize', 'award_year': 'abc'},
     (GENERIC_ERROR,)),
)


@pytest.mark.django_db
@pytest.mark.parametrize(('data', 'messages'), REFUSED_AWARDS)
def test_refused_received_award(indexer_client, languages, award,
                                any_added_issue, data, messages):
    """
    A received award sent with wrong data comes back with its message, in
    English or in the language of the page.
    """
    url = _received_award_url(award, any_added_issue)
    page = _content(_post(indexer_client, url, data))
    assert _not_on_page(page, messages) == []

    for language in LANGUAGES:
        page = _content(_post(indexer_client, url, data, language))
        assert _not_on_page(page, [_in(language, message)
                                   for message in messages]) == []


def _publisher_data(any_country, **values):
    """Return the data of a new publisher, with the values given."""
    data = {'name': 'Test Publisher', 'country': any_country.id,
            'year_began': '', 'notes': '', 'keywords': '', 'url': '',
            'comments': '', 'external_link-TOTAL_FORMS': '0',
            'external_link-INITIAL_FORMS': '0'}
    data.update(values)
    return data


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_publisher_page(indexer_client, languages, any_country, language):
    """
    The page that adds a publisher shows the help texts of the module
    support, the frame and the messages of the checks of a year and of
    keywords in the language of the page.
    """
    show = (lambda text: _in(language, text)) if language else str
    url = reverse('add_publisher')
    help_texts = support.PUBLISHER_HELP_TEXTS
    with translation.override('en'):
        english = {key: str(text) for key, text in help_texts.items()}
    response = _get(indexer_client, url, language)
    page = _content(response)

    assert _not_on_page(page, [show(text) for text in (
      ADDING_PUBLISHER, SUBMIT_PUBLISHER, CANCEL, english['year_began'],
      english['url'], COMMENTS_HELP)]) == []

    page = _content(_post(indexer_client, url, _publisher_data(
      any_country, year_began='3000'), language))
    assert show(YEAR_RANGE) % {'field': show(YEAR_BEGAN),
                               'year': date.today().year + 1} in page
    page = _content(_post(indexer_client, url, _publisher_data(
      any_country, keywords='a;;b'), language))
    assert _not_on_page(page, [show(EXTRA_SEMICOLON),
                               show(GENERIC_ERROR)]) == []


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_add_issue_page(indexer_client, languages, any_added_series,
                        language):
    """
    The page that adds an issue names the series in a sentence of the
    language, has its title in the language, and shows the buttons and
    the title label in it.
    """
    show = (lambda text: _in(language, text)) if language else str
    url = reverse('add_issue', kwargs={'series_id': any_added_series.id})
    page = _content(_get(indexer_client, url, language))

    assert show(ADDING_ISSUE) % {'series': any_added_series} in page
    title = page.split('<title>', 1)[1].split('</title>', 1)[0]
    assert title.strip() == show(ADDING_ISSUE_TITLE)
    assert _not_on_page(page, [show(text) for text in (
      SUBMIT_ISSUE, COPY_ISSUE, CANCEL)]) == []


def _labels(page, keys):
    """
    Return the label of each field of a page, by field name, without the
    link to its wiki page and the colon.
    """
    labels = {}
    for key in keys:
        match = re.search(r'<label for="id_%s"[^>]*>(.*?)(?:<a |:|</label>)'
                          % key, page, re.S)
        labels[key] = match.group(1).strip() if match else None
    return labels


def _labels_in(language, keys):
    """Return the labels of the fields in a language, by field name."""
    if not language:
        return {key: ISSUE_FIELD_LABELS[key] for key in keys}
    return {key: _in(language, ISSUE_FIELD_LABELS[key]) for key in keys}


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_issue_field_labels(indexer_client, languages, any_added_issue,
                            language):
    """
    The pages that add an issue, add a variant and change issues in bulk
    show the labels of the issue fields in the language, and in English
    the same labels as before.
    """
    issue = any_added_issue
    # the fields of the printer show only for a series that has them
    Series.objects.filter(id=issue.series.id).update(
      has_indicia_printer=True)
    adding = [key for key in ISSUE_FIELD_LABELS if key not in VARIANT_KEYS]
    page = _content(_get(indexer_client, reverse(
      'add_issue', kwargs={'series_id': issue.series.id}), language))
    assert _labels(page, adding) == _labels_in(language, adding)

    page = _content(_get(indexer_client, reverse(
      'add_variant_issue', kwargs={'issue_id': issue.id}), language))
    assert _labels(page, VARIANT_KEYS) == _labels_in(language, VARIANT_KEYS)

    page = _bulk_page(indexer_client, issue.series, language)
    assert _labels(page, BULK_KEYS) == _labels_in(language, BULK_KEYS)


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_add_creator_page(indexer_client, languages, language):
    """
    The page that adds a creator shows its frame and the rows of external
    links in the language.
    """
    show = (lambda text: _in(language, text)) if language else str
    page = _content(_get(indexer_client, reverse('add_creator'), language))

    assert _not_on_page(page, [show(text) for text in (
      ADDING_CREATOR, SUBMIT_CREATOR, CANCEL, SITE, LINK)]) == []
    assert "addText: '%s'" % escapejs(show(ADD_ANOTHER)) in page
    assert "deleteText: '%s'" % escapejs(show(REMOVE_ABOVE)) in page


def _award_change(indexer, award):
    """
    Return a change of the award by the indexer, sent back once by an
    approver, so that its page shows every button and link.
    """
    changeset = Changeset.objects.create(
      indexer=indexer, state=states.OPEN, change_type=CTYPES['award'],
      approver=indexer)
    AwardRevision.clone(data_object=award, changeset=changeset)
    for state in (states.PENDING, states.OPEN):
        ChangesetComment.objects.create(
          commenter=indexer, text='checked', changeset=changeset,
          old_state=states.OPEN, new_state=state)
    return changeset


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_change_page_buttons(indexer_client, languages, any_indexer, award,
                             language):
    """The page of a change shows its link and buttons in the language."""
    show = (lambda text: _in(language, text)) if language else str
    changeset = _award_change(any_indexer, award)
    page = _content(_get(indexer_client,
                         reverse('edit', kwargs={'id': changeset.id}),
                         language))

    assert _not_on_page(page, [show(text) for text in (
      COMPARE, DISCUSS, DISCARD)]) == []


@pytest.mark.django_db
@pytest.mark.parametrize('language', LANGUAGES)
def test_received_award_change_in_each_language(
      indexer_client, languages, any_indexer, award, any_added_issue,
      language):
    """
    The change of a received award shows each label and help text of its
    form in the language, the award among them.
    """
    adding = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN,
      change_type=CTYPES['received_award'])
    added = ReceivedAwardRevision.objects.create(
      changeset=adding, award=award, recipient=any_added_issue,
      award_name='Prize', notes='')
    added.commit_to_display()
    adding.state = states.APPROVED
    adding.save()
    received = added.received_award
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN,
      change_type=CTYPES['received_award'])
    ReceivedAwardRevision.clone(data_object=received, changeset=changeset)
    url = reverse('edit', kwargs={'id': changeset.id})
    english = _field_texts(_get(indexer_client, url).context['form'])
    assert ('award', 'label') in english

    translated = _field_texts(
      _get(indexer_client, url, language).context['form'])

    assert translated.keys() == english.keys()
    assert [(key, text) for key, text in translated.items()
            if text != _in(language, english[key])] == []


def _add_scan(issue):
    """Give the issue an indicia scan."""
    image = Image.objects.create(
      content_type=ContentType.objects.get_for_model(issue),
      object_id=issue.id, type=ImageType.objects.get(name='IndiciaScan'))
    data = io.BytesIO()
    pyImage.new('RGB', (60, 90), 'white').save(data, 'PNG')
    image.image_file.save('scan.png', ContentFile(data.getvalue()))
    return image


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_revision_page(indexer_client, languages, any_editing_changeset,
                       any_edit_story_rev, media_root, language):
    """
    The page that changes an issue shows the label of its scan, the link
    to the scan and the buttons in the language; the page of a sequence
    with old credits shows the button that migrates them.
    """
    show = (lambda text: _in(language, text)) if language else str
    _add_scan(any_edit_story_rev.story.issue)
    any_editing_changeset.change_type = CTYPES['issue']
    any_editing_changeset.save()
    revision = IssueRevision.objects.get(changeset=any_editing_changeset)
    page = _content(_get(indexer_client, reverse('edit_revision', kwargs={
      'model_name': 'issue', 'id': revision.id}), language))

    assert '<summary>%s</summary>' % show(INDICIA_SCAN) in page
    assert 'alt="%s"' % show(INDICIA_SCAN) in page
    assert _not_on_page(page, [show(text) for text in (
      (NEW_WINDOW,) + REVISION_BUTTONS)]) == []

    any_edit_story_rev.script = 'Some Writer'
    any_edit_story_rev.save()
    page = _content(_get(indexer_client, reverse('edit_revision', kwargs={
      'model_name': 'story', 'id': any_edit_story_rev.id}), language))
    assert show(MIGRATE) in page


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_deletion_page(indexer_client, languages, award, language):
    """
    The page that asks the reason of a deletion shows its texts in the
    language, also when it comes back without a reason.
    """
    show = (lambda text: _in(language, text)) if language else str
    url = reverse('delete_revision', kwargs={'model_name': 'award',
                                             'id': award.id})
    for response in (_get(indexer_client, url, language),
                     _post(indexer_client, url, {'comments': ' '},
                           language)):
        page = _content(response)
        assert show(DELETION_TITLE) % {'object': award} in page
        assert show(DELETION_QUESTION) % {'object': award} in page
        assert _not_on_page(page, [show(text) for text in (
          DELETION_REASON, CONFIRM_DELETION, CANCEL)]) == []


def _bulk_page(client, series, language=None):
    """Return the page that changes in bulk the issues of a series."""
    query = {'target': 'issue', 'method': 'icontains', 'logic': 'False',
             'series': series.name, 'order1': 'series'}
    if language:
        query['lang'] = language
    response = client.get(reverse('edit_issues_in_bulk'), query)
    assert response.status_code == 200
    return _content(response)


def _more_issues(issue, count):
    """Add issues to the series of the issue, up to count issues."""
    for number in range(2, count + 1):
        Issue.objects.create(number=str(number), series=issue.series,
                             sort_code=issue.sort_code + number)


def _reserve(issue, country):
    """Reserve the issue for a change of another indexer."""
    other = User.objects.create_user('other', password='other')
    Indexer.objects.create(user=other, country=country)
    changeset = Changeset.objects.create(
      indexer=other, state=states.OPEN, change_type=CTYPES['issue'])
    RevisionLock.objects.create(
      content_type=ContentType.objects.get_for_model(issue),
      object_id=issue.id, changeset=changeset)


@pytest.mark.django_db
@pytest.mark.parametrize('count', (1, 2, 5, 21))
def test_bulk_page_in_each_language(indexer_client, languages,
                                    any_added_issue, any_country, count):
    """
    The page that changes issues in bulk counts the issues, the
    unreserved issues and the reserved issues with the plural form of
    each language, and shows its other texts in the language.
    """
    _more_issues(any_added_issue, count + 1)
    _reserve(any_added_issue, any_country)
    for language in LANGUAGES:
        page = _bulk_page(indexer_client, any_added_issue.series, language)
        found = {}
        for texts, number in ((MATCH, count + 1), (UNRESERVED, count),
                              (RESERVED, 1)):
            found[texts[0]] = _plural(
              language, texts, _form_of(language, number)) % {
                'count': number} in page
        assert found == {texts[0]: True for texts in PLURALS}
        assert _not_on_page(page, [_in(language, text) for text in (
          CHANGING_ISSUES, BULK_NOTE, BULK_SUBMIT, CANCEL)]) == []


@pytest.mark.django_db
@pytest.mark.parametrize(('count', 'match'), (
    (1, '1 issue matches the search criteria.'),
    (3, '3 issues match the search criteria.')))
def test_bulk_page_in_english(indexer_client, languages, any_added_issue,
                              any_country, count, match):
    """
    In English the page that changes issues in bulk shows the same texts
    as before, with the singular for one issue.
    """
    _more_issues(any_added_issue, count)
    page = _bulk_page(indexer_client, any_added_issue.series)
    assert _not_on_page(page, (match, CHANGING_ISSUES, BULK_NOTE,
                               BULK_SUBMIT, CANCEL)) == []

    if count > 1:
        # With its only issue reserved, the series has no issue to change
        # and the page sends the user to the error page, as before.
        _reserve(any_added_issue, any_country)
        page = _bulk_page(indexer_client, any_added_issue.series)
        unreserved = count - 1
        assert UNRESERVED[unreserved != 1] % {'count': unreserved} in page


def _issue_part(issue):
    """Return the series, publisher and number of an issue as linked."""
    return '%s (%s) <a href="%s">%s</a>' % (
      absolute_url(issue.series), absolute_url(issue.series.publisher),
      issue.get_absolute_url(), issue.display_number)


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_header_links(languages, any_added_brand_use_rev, any_added_issue,
                      any_editing_changeset, any_added_story, language):
    """
    The heading of the change of a brand emblem at a publisher, and of the
    change of two issues, and the link to the story of a reprint, join
    their parts with a sentence of the language.
    """
    show = (lambda text: _in(language, text)) if language else str
    brand_use = any_added_brand_use_rev
    brand_use.changeset.change_type = CTYPES['brand_use']
    brand_use.changeset.save()
    other = Issue.objects.create(number='2', series=any_added_issue.series,
                                 sort_code=any_added_issue.sort_code + 1)
    any_editing_changeset.change_type = CTYPES['two_issues']
    any_editing_changeset.save()
    for issue in (any_added_issue, other):
        IssueRevision.objects.create(
          changeset=any_editing_changeset, issue=issue, series=issue.series,
          number=issue.number)
    reprint = SimpleNamespace(target=any_added_story, target_issue=None)

    with translation.override(language or 'en'):
        emblem = header_link(brand_use.changeset)
        two = header_link(any_editing_changeset)
        story = link_other_reprint(reprint, True)
        story_link = '<a href="%s">%s</a>' % (
          any_added_story.get_absolute_url(),
          show_story_short(any_added_story))

    assert emblem == show(EMBLEM_AT) % {
      'emblem': absolute_url(brand_use.emblem),
      'publisher': absolute_url(brand_use.publisher),
      'year': brand_use.year_began}
    first, second = [revision.issue for revision
                     in any_editing_changeset.issuerevisions.all()]
    assert two == show(TWO_ISSUES) % {'first': _issue_part(first),
                                      'second': _issue_part(second)}
    assert story == show(REPRINT_OF) % {
      'story': story_link, 'issue': any_added_story.issue.full_name()}
