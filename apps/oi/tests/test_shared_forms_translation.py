"""
The parts that all editing forms share show their texts in the language
of the page when the message file of that language translates them: the
help texts, labels and messages of the module support, the award forms,
the form that reserves the new issues of a series, the form of a date,
the labels and the help text of an external link, the labels of the issue
fields and the help texts of the boxes "No script", "No pencils",
"No inks", "No colors" and "No letters" of a sequence. The tests use
their own message files for six languages; Italian is one example among
them.
"""
import html
import re
from datetime import date
from types import SimpleNamespace

import polib
import pytest
from django import forms
from django.contrib.auth.models import Permission
from django.core.exceptions import FieldDoesNotExist
from django.urls import reverse
from django.utils import translation
from django.utils.html import escape

from apps.gcd.models import Award, ExternalSite, Series
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.forms import (DateRevisionForm, ExternalLinkRevisionForm,
                           ForeignKeyField, OngoingReservationForm)
from apps.oi.forms import support
from apps.oi.models import (CTYPES, AwardRevision, Changeset,
                            ReceivedAwardRevision)

# The languages of the test message files.
LANGUAGES = ('it', 'de', 'fr', 'es', 'sr', 'ja')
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
# The labels of the source fields of each sourced field of a creator.
SOURCED = {
  'birth_date': ('Birth date source description', 'Birth date source type'),
  'death_date': ('Death date source description', 'Death date source type'),
  'birth_place': ('Birth place source description',
                  'Birth place source type'),
  'death_place': ('Death place source description',
                  'Death place source type'),
}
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
# The help text under the site of an external link.
SITE_HELP = ('External site, links to its pages that are directly related '
             'to this record can be added.')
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
# The help texts of the boxes that say that a credit does not apply to a
# sequence, by field name, with the space at their end.
NO_CREDIT_HELP = {
    'no_script': (
        'Check this box if script or plot does not apply to this sequence, '
        'e.g. for a cover or single-page illustration, and leave the script '
        'field blank. '),
    'no_pencils': (
        'Check this box if pencils does not apply to this sequence, e.g. '
        'for an unillustrated text article, and leave the pencils field '
        'blank. '),
    'no_inks': (
        'Check this box if inks does not apply to this sequence, e.g. for a '
        'story colored straight from pencils, and leave the inks field '
        'blank. '),
    'no_colors': (
        'Check this box if colors does not apply to this sequence, e.g. for '
        'a black-and-white comic, and leave the colors field blank. '),
    'no_letters': (
        'Check this box if letters does not apply to this sequence and '
        'leave the letters field blank. '),
}
AWARD_FIELDS = ('Award', 'Award name', 'No award name', 'Award year',
                'Award year uncertain', NOTES)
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
    SITE_HELP, BOTH_NAMES, NO_NAME, SOURCE_BOTH, ONGOING_TARGET,
    ONGOING_HELP, DATE_HELP) + SOURCE + sum(SOURCED.values(), ()) + \
    AWARD_FIELDS + tuple(NO_CREDIT_HELP.values())


def _in(language, text):
    """Return the test translation of a text in a language."""
    return '[%s] %s' % (language, text)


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
    translation of each text of the module support, of the forms and of
    the messages.
    """
    texts = set(TEXTS) | {
      text for key, text in _module_texts(SUPPORT_KEYS).items()
      if key != ('ISSUE_LABELS', 'editing')} | {
      text for key, text in ISSUE_FIELD_LABELS.items() if key != 'editing'}
    for language in LANGUAGES:
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
        for text in sorted(texts):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
        catalog.append(polib.POEntry(
          msgctxt='credit', msgid=ISSUE_FIELD_LABELS['editing'],
          msgstr=_in(language, ISSUE_FIELD_LABELS['editing'])))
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
    for sourced in ('',) + tuple(SOURCED):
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
    } | {
      ('source', '%s_source_%s' % (sourced, part)): (_in(language, text), '')
      for sourced, labels in SOURCED.items()
      for part, text in zip(('description', 'type'), labels)}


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
def test_external_link_help_text(languages, language):
    """
    The help text under the site of an external link, which every page
    that adds or changes a record with external links shows, is in the
    language of the page.
    """
    show = (lambda text: _in(language, text)) if language else str
    with translation.override(language or 'en'):
        help_text = str(ExternalLinkRevisionForm()['site'].help_text)

    assert help_text == show(SITE_HELP)


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_external_link_help_text_on_page(indexer_client, languages,
                                         language):
    """
    The page that adds a character shows the help text of the site of
    its external links in the language of the page.
    """
    show = (lambda text: _in(language, text)) if language else str
    page = _content(_get(indexer_client, reverse('add_character'),
                         language))

    assert _not_on_page(page, [show(SITE_HELP)]) == []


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
    help text of their forms in the language.
    """
    for url in (reverse('add_award'),
                _received_award_url(award, any_added_issue)):
        english = _field_texts(_get(indexer_client, url).context['form'])
        assert english
        response = _get(indexer_client, url, language)
        translated = _field_texts(response.context['form'])
        assert translated.keys() == english.keys()
        assert [(key, text) for key, text in translated.items()
                if text != _in(language, english[key])] == []


@pytest.mark.django_db
def test_award_pages_in_english(indexer_client, languages, award,
                                any_added_issue):
    """In English the award forms show the same texts as before."""
    page = _content(_get(indexer_client, reverse('add_award')))
    assert _not_on_page(page, (NAME, NOTES, COMMENTS,
                               COMMENTS_HELP)) == []

    page = _content(_get(indexer_client,
                         _received_award_url(award, any_added_issue)))
    assert _not_on_page(page, (COMMENTS, COMMENTS_HELP) + AWARD_FIELDS[1:]
                        + SOURCE) == []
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


@pytest.mark.django_db
def test_no_credit_help_texts_of_each_request(
      indexer_client, languages, any_editing_changeset, any_edit_story_rev):
    """
    The page that changes a sequence shows the help texts of the boxes
    that say that a credit does not apply in the language of each request,
    also when an earlier request to the same process was in another one,
    and in English the same texts as before.
    """
    any_editing_changeset.change_type = CTYPES['issue']
    any_editing_changeset.save()
    url = reverse('edit_revision', kwargs={'model_name': 'story',
                                           'id': any_edit_story_rev.id})

    for language in (None,) + LANGUAGES + (None,):
        response = _get(indexer_client, url, language or 'en')
        form = response.context['form']
        # read as the page writes them, in the language of the request
        with translation.override(language or 'en'):
            found = {name: str(form[name].help_text)
                     for name in NO_CREDIT_HELP}
        expected = {name: _in(language, text) if language else text
                    for name, text in NO_CREDIT_HELP.items()}
        assert found == expected
        assert _not_on_page(_content(response), expected.values()) == []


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
    support and the messages of the checks of a year and of keywords in
    the language of the page.
    """
    show = (lambda text: _in(language, text)) if language else str
    url = reverse('add_publisher')
    help_texts = support.PUBLISHER_HELP_TEXTS
    with translation.override('en'):
        english = {key: str(text) for key, text in help_texts.items()}
    response = _get(indexer_client, url, language)
    page = _content(response)

    assert _not_on_page(page, [show(text) for text in (
      english['year_began'], english['url'], COMMENTS_HELP)]) == []

    page = _content(_post(indexer_client, url, _publisher_data(
      any_country, year_began='3000'), language))
    assert show(YEAR_RANGE) % {'field': show(YEAR_BEGAN),
                               'year': date.today().year + 1} in page
    page = _content(_post(indexer_client, url, _publisher_data(
      any_country, keywords='a;;b'), language))
    assert _not_on_page(page, [show(EXTRA_SEMICOLON),
                               show(GENERIC_ERROR)]) == []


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


def _bulk_page(client, series, language=None):
    """Return the page that changes in bulk the issues of a series."""
    query = {'target': 'issue', 'method': 'icontains', 'logic': 'False',
             'series': series.name, 'order1': 'series'}
    if language:
        query['lang'] = language
    response = client.get(reverse('edit_issues_in_bulk'), query)
    assert response.status_code == 200
    return _content(response)
