"""
The forms that add characters, groups, universes, features, feature logos
and story arcs, and their relations and memberships, show their labels,
help texts and messages in the language of the page when the message
file of that language translates them. The tests use their own message
files for six languages; Italian is one example among them. No text of
these forms changes with a number, so there is no plural form to check.
"""
import html

import polib
import pytest
from django import forms
from django.contrib.auth.models import Permission
from django.core.exceptions import FieldDoesNotExist
from django.urls import reverse
from django.utils import translation

from apps.gcd.models import Character, Feature, FeatureType, Group, StoryArc
from apps.oi.forms.character import get_universe_revision_form
from apps.oi.forms.story import get_story_arc_revision_form
from apps.oi.forms.support import BaseForm, CharacterBaseForm, KeywordBaseForm
from apps.stddata.models import Language

# The languages of the test message files.
LANGUAGES = ('it', 'de', 'fr', 'es', 'sr', 'ja')
# Fields whose texts are not written in the modules of these forms: the
# comments shared by all forms, the genre of a feature, the universe of a
# character, and the box that removes a name. The notes, keywords and
# description of the shared forms of the module support are left out too
# (SHARED_FORMS), and so are the help texts written in the models.
SHARED_FIELDS = ('comments', 'genre', 'universe', 'DELETE')
SHARED_FORMS = (BaseForm, KeywordBaseForm, CharacterBaseForm)
NAMES = ('Name', 'Sort name', 'Is official name')
SORT_NAME = "In the Western culture usually  'family name, given name'."
FIRST = ('Year first published', 'Year first published uncertain')
ALL = 'All languages'
RELATION = ('Relation type', 'Notes', ALL, 'Language of B')
# The page that adds each kind of record, the object it starts from, and
# texts that its English page shows, as their msgids.
PAGES = {
    'add_character': (None, NAMES + FIRST + (
        'Disambiguation', 'Language', SORT_NAME,
        'Several names for the character can be entered (for example a '
        'common name vs. a formal full name, or a maiden vs. a married '
        'name). One name is marked as the official name.')),
    'add_group': (None, NAMES + FIRST + (
        'Disambiguation', 'Language', SORT_NAME,
        'Several names for the group can be entered (for example a common '
        'name vs. a formal name, or different translations). One name is '
        'marked as the official name.')),
    'add_universe': (None, FIRST + (
        'Multiverse', 'Verse', 'Name', 'Designation',
        'The name of the multiverse the universe belongs to, e.g. DC or '
        'Marvel.',
        'A description or common name for the universe, e.g. mainstream, '
        'Ultimate, Absolute, MC2',
        'The designation of the universe, e.g. Earth-1610, Earth 1, '
        'Earth-982')),
    'add_feature': (None, FIRST + (
        'Name', 'Leading article', 'Is official name', 'Disambiguation',
        'Language', 'Feature type', 'Selected Genre:',
        'Multiple significantly distinct names for the feature can be '
        'entered, where the feature fundamentally remains unchanged under '
        'the different names. One name is marked as the official name.')),
    'add_feature_logo': ('feature', (
        'Name', 'Leading article', 'Feature name', 'Generic', 'Year began',
        'Year began uncertain', 'Year ended', 'Year ended uncertain',
        'Feature logo image', 'Notes',
        'A generic feature logo is used to record the printed name of a '
        'feature as presented on the story, without recording a specific '
        'visual appearance of the name.')),
    'add_feature_relation': ('feature', (
        'From feature', 'Relation type', 'Feature language', ALL,
        'To feature lists only the features of this language.',
        'To feature', 'Notes')),
    'add_story_arc': (None, FIRST + (
        'Name', 'Leading article', 'Disambiguation', 'Language',
        'Description',
        'A concise description. For visual structure, one can use the '
        '<a href="https://commonmark.org/help/">markdown syntax</a>. See '
        'below after notes for more information.')),
    'add_story_arc_relation': ('story_arc', (
        'From story arc', 'Relation type', 'To story arc', 'Notes')),
    'add_character_relation': ('character', RELATION + (
        'Character A', 'Character B',
        'Character B lists only the characters of this language.')),
    'add_group_relation': ('group', RELATION + (
        'Group A', 'Group B',
        'Group B lists only the groups of this language.')),
    'add_group_membership': ('character', (
        'Character language', ALL,
        'Character lists only the characters of this language.',
        'Character', 'Group language',
        'Group lists only the groups of this language.', 'Group',
        'Membership type', 'Year joined', 'Year joined uncertain',
        'Year left', 'Year left uncertain', 'Notes')),
}
LEADING_ARTICLE = ('The name is only one word, you cannot specify a '
                   'leading article in this case.')
NAME_OR_DESIGNATION = 'Either a name or a designation needs to be entered'


def _in(language, text):
    """Return the test translation of a text in a language."""
    return '[%s] %s' % (language, text)


@pytest.fixture
def languages(settings, tmp_path):
    """
    The message file of each language of the test holds a test
    translation of each text of the pages and of the messages.
    """
    texts = {text for _, page_texts in PAGES.values() for text in page_texts}
    texts |= {LEADING_ARTICLE, NAME_OR_DESIGNATION}
    for language in LANGUAGES:
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
        for text in sorted(texts):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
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
def indexer_client(client, any_indexer):
    """A client logged in as an indexer who may add."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    return client


@pytest.fixture
def records(db):
    """A feature, a story arc, a character and a group to start from."""
    english, _ = Language.objects.get_or_create(
      code='en', defaults={'name': 'English'})
    feature_type, _ = FeatureType.objects.get_or_create(name='story')
    common = {'language': english, 'description': '', 'notes': ''}
    return {
      'feature': Feature.objects.create(
        name='Test Feature', sort_name='Test Feature', genre='',
        feature_type=feature_type, **common),
      'story_arc': StoryArc.objects.create(
        name='Test Arc', sort_name='Test Arc', **common),
      'character': Character.objects.create(
        name='Test Hero', sort_name='Test Hero', **common),
      'group': Group.objects.create(
        name='Test Team', sort_name='Test Team', **common),
    }


def _get(client, records, name, language=None):
    """Return the page that adds a record of the given kind."""
    start, _ = PAGES[name]
    kwargs = {}
    if start:
        kwargs['%s_id' % start] = records[start].id
    response = client.get(reverse(name, kwargs=kwargs),
                          {'lang': language} if language else {})
    assert response.status_code == 200
    return response


def _content(response):
    """Return the page as a browser reads its texts."""
    return html.unescape(response.content.decode())


def _forms(response):
    """Return the forms of a page, the forms of its formsets included."""
    found = []
    for name in ('form', 'formset'):
        value = response.context.get(name)
        if isinstance(value, forms.BaseForm):
            found.append(value)
        elif isinstance(value, forms.BaseFormSet):
            found.extend(value.forms)
    return found


def _shared(form, name):
    """Tell whether a field of a form comes from a shared form."""
    return any(type(form).base_fields[name] is
               shared.base_fields.get(name) for shared in SHARED_FORMS)


def _model_help_text(form, name):
    """Return the help text of the model field of a form field."""
    try:
        return form._meta.model._meta.get_field(name).help_text
    except FieldDoesNotExist:
        return None


def _field_texts(response):
    """
    Return the labels, help texts and empty choices that the visible
    fields of a page show, by form, field name and kind of text. The
    empty choice of Django, '---------', is the same in every language.
    """
    texts = {}
    for number, form in enumerate(_forms(response)):
        for name in form.fields:
            field = form[name]
            if field.is_hidden or name in SHARED_FIELDS or \
               _shared(form, name):
                continue
            if field.label:
                texts[number, name, 'label'] = str(field.label)
            if field.help_text and \
               field.help_text != _model_help_text(form, name):
                texts[number, name, 'help text'] = str(field.help_text)
            empty = getattr(field.field, 'empty_label', None)
            if empty and empty != '---------':
                texts[number, name, 'empty choice'] = str(empty)
    return texts


def _not_on_page(page, texts):
    """
    Return the texts that the page does not show. A text found is taken
    out of the page, longest first, so that a label is not found inside
    a help text that starts with it.
    """
    missing = []
    for text in sorted(texts, key=len, reverse=True):
        if text in page:
            page = page.replace(text, '')
        else:
            missing.append(text)
    return missing


@pytest.mark.django_db
@pytest.mark.parametrize('name', PAGES)
def test_form_texts_in_each_language(indexer_client, records, languages,
                                     name):
    """
    Each language shows its own label, help text and empty choice for
    every field of the form, and the texts of the page in that language.
    """
    english = _field_texts(_get(indexer_client, records, name))
    assert english

    for language in LANGUAGES:
        response = _get(indexer_client, records, name, language)
        texts = _field_texts(response)
        assert texts.keys() == english.keys()
        assert [(key, text) for key, text in texts.items()
                if text != _in(language, english[key])] == []
        page = _content(response)
        assert _not_on_page(page, [_in(language, text)
                                   for text in PAGES[name][1]]) == []


@pytest.mark.django_db
@pytest.mark.parametrize('name', PAGES)
def test_form_texts_in_english(indexer_client, records, languages, name):
    """In English the form shows the same texts as before."""
    page = _content(_get(indexer_client, records, name))

    assert _not_on_page(page, PAGES[name][1]) == []
    assert '[' + LANGUAGES[0] + ']' not in page


@pytest.mark.django_db
@pytest.mark.parametrize('language', LANGUAGES)
def test_leading_article_message_in_each_language(languages, language):
    """The message about a one-word story arc name is in the language."""
    form = get_story_arc_revision_form()(data={
      'name': 'Crisis', 'leading_article': 'on'})

    with translation.override(language):
        assert not form.is_valid()
        assert form.non_field_errors() == [_in(language, LEADING_ARTICLE)]


@pytest.mark.django_db
@pytest.mark.parametrize('language', LANGUAGES)
def test_universe_message_in_each_language(languages, language):
    """The message that asks a name or a designation is in the language."""
    form = get_universe_revision_form()(data={'name': '', 'designation': ''})

    with translation.override(language):
        assert not form.is_valid()
        assert form.non_field_errors() == [
          _in(language, NAME_OR_DESIGNATION)]
