"""
The forms that add and edit characters, groups, universes, features,
feature logos and story arcs, and their relations and memberships, show
their labels, help texts and messages in the language of the page when
the message file of that language translates them. The tests use their own
message files for six languages; Italian is one example among them. No
text of these forms changes with a number, so there is no plural form to
check.
"""
from html.parser import HTMLParser
from io import BytesIO

import polib
import pytest
from django import forms
from django.apps import apps
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import translation
from PIL import Image

from apps.gcd.models import (Character, CharacterNameDetail,
                             CharacterRelation, CharacterRelationType,
                             Feature, FeatureLogo, FeatureNameDetail,
                             FeatureRelation, FeatureRelationType,
                             FeatureType, Group, GroupMembership,
                             GroupMembershipType, GroupNameDetail,
                             GroupRelation, GroupRelationType, StoryArc,
                             StoryArcRelation, StoryArcRelationType,
                             StoryCharacter, StoryGroup, Universe)
from apps.oi import states
from apps.oi.forms import ExternalLinkRevisionForm
from apps.oi.forms.support import BaseForm, CharacterBaseForm, KeywordBaseForm
from apps.oi.models import CTYPES, Changeset
from apps.stddata.models import Language

# The languages of the test message files.
LANGUAGES = ('it', 'de', 'fr', 'es', 'sr', 'ja')
# Fields whose texts are not written for these forms: the comments shared
# by all forms and the box that removes a name. The fields of the shared
# forms below, such as the notes and the external links, are left out too.
SHARED_FIELDS = ('comments', 'DELETE')
SHARED_FORMS = (BaseForm, KeywordBaseForm, CharacterBaseForm)
NAMES = ('Name', 'Sort name', 'Is official name')
SORT_NAME = "In the Western culture usually  'family name, given name'."
FIRST = ('Year first published', 'Year first published uncertain')
IF_NEEDED = 'if needed add a short phrase for disambiguation'
ALL = 'All languages'
RELATION = ('Relation type', 'Notes', ALL, 'Language of B')
MEMBERSHIP = (
    'Character', 'Group', 'Membership type', 'Year joined',
    'Year joined uncertain', 'Year left', 'Year left uncertain', 'Notes')
MEMBERSHIP_LANGUAGES = (
    'Character language', 'Group language', ALL,
    'Character lists only the characters of this language.',
    'Group lists only the groups of this language.')
# The page that adds each kind of record, the object it starts from, and
# texts that its English page shows, as their msgids.
PAGES = {
    'add_character': (None, NAMES + FIRST + (
        'Disambiguation', IF_NEEDED, 'Language', SORT_NAME,
        'Several names for the character can be entered (for example a '
        'common name vs. a formal full name, or a maiden vs. a married '
        'name). One name is marked as the official name.')),
    'add_group': (None, NAMES + FIRST + (
        'Disambiguation', IF_NEEDED, 'Language', SORT_NAME,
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
        'If needed a short phrase for the disambiguation of features with '
        'a similar or identical name.',
        'Language', 'Feature type', 'Genre', 'Selected Genre:',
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
        'If needed a short phrase for the disambiguation of story arcs '
        'with a similar or identical name.',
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
    'add_group_membership': ('character', MEMBERSHIP + MEMBERSHIP_LANGUAGES),
    'add_group_member': ('group', MEMBERSHIP + MEMBERSHIP_LANGUAGES),
}
# The state of a record that is edited, the page that adds a record of its
# kind, the texts of that page that the edit page does not show, and the
# texts that only the edit page shows.
EDITS = {
    'character with credits and a universe': ('add_character', (), (
        'Character names with existing credits cannot be removed.',
        'Universe',
        'This field is deprecated. The universe should be set per '
        'appearance in sequences. Please remove this value if this is the '
        'only version of this character. If a specialization with no '
        'universe exists for this character, then transfer notes to that '
        'and remove this character.')),
    'group with credits and a universe': ('add_group', (), (
        'Group names with existing credits cannot be removed.', 'Universe',
        'This field is deprecated. The universe should be set per '
        'appearance in sequences. Please remove this value if this is the '
        'only version of this group. If a specialization with no universe '
        'exists for this group, then transfer notes to that and remove '
        'this group.')),
    'universe': ('add_universe', (), ()),
    'feature with credits': ('add_feature', (), (
        'Feature names with existing credits cannot be removed.',)),
    'feature logo': ('add_feature_logo', (), ()),
    'story arc': ('add_story_arc', (), ()),
    'feature relation': ('add_feature_relation', (), ()),
    'story arc relation': ('add_story_arc_relation', (), ()),
    'character relation': ('add_character_relation', (), ()),
    'group relation': ('add_group_relation', (), ()),
    'membership': ('add_group_membership', (), ()),
    'membership with appearances': (
        'add_group_membership', MEMBERSHIP_LANGUAGES, (
            'The above cannot be changed, character appearances with this '
            'group exist.',)),
}
REPLACE_IMAGE = 'Select a file if you want to replace the existing image.'
IMAGE_EXISTS = ('Feature logo image exists, cannot mark the feature logo as '
                'generic.')
LEADING_ARTICLE = ('The name is only one word, you cannot specify a '
                   'leading article in this case.')
NAME_OR_DESIGNATION = 'Either a name or a designation needs to be entered'
# The page that each form is sent to, what is wrong in the data sent (a
# key of the fixture wrong_data) and the message that the page then
# shows, as its msgid.
MESSAGES = (
    ('add_group_membership', 'identical membership',
     'An identical membership of this character in this group already '
     'exists.'),
    ('add_character_relation', 'same character',
     'Character A and Character B cannot be the same character.'),
    ('add_character_relation', 'characters of two languages',
     'Characters have a different language.'),
    ('add_character_relation', 'characters of one language',
     'Characters have the same language.'),
    ('add_group_relation', 'same group',
     'Group A and Group B cannot be the same group.'),
    ('add_group_relation', 'groups of two languages',
     'Groups have a different language.'),
    ('add_group_relation', 'groups of one language',
     'Groups have the same language.'),
    ('add_feature_logo', 'generic logo with an image',
     'Either mark the feature logo as generic or upload an image, not '
     'both.'),
    ('add_feature_logo', 'two names of one language',
     'Only one feature can be assigned per language.'),
    ('add_feature_relation', 'same feature',
     'Feature A and Feature B cannot be the same feature.'),
    ('add_story_arc_relation', 'same story arc',
     'Story Arc A and Story Arc B cannot be the same story arc.'),
    ('add_story_arc', 'one-word name', LEADING_ARTICLE),
    ('add_universe', 'no name', NAME_OR_DESIGNATION),
)


def _in(language, text):
    """Return the test translation of a text in a language."""
    return '[%s] %s' % (language, text)


@pytest.fixture
def languages(settings, tmp_path):
    """
    The message file of each language of the test holds a test
    translation of each text of the pages and of the messages. Return
    the texts by the words that a page shows of them first.
    """
    texts = {text for _, page_texts in PAGES.values() for text in page_texts}
    texts |= {message for _, _, message in MESSAGES}
    texts |= {text for _, _, more in EDITS.values() for text in more}
    texts |= {REPLACE_IMAGE, IMAGE_EXISTS}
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
    return {_first_piece(text): text for text in texts}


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


def _pair(kind, first, second, relation_type):
    """Return the data of a relation between two records of a kind."""
    return {'from_%s' % kind: first.id, 'to_%s' % kind: second.id,
            'relation_type': relation_type.id, 'language_code': 'en'}


@pytest.fixture
def wrong_data(records):
    """
    The data that each form refuses, by what is wrong in it. In the
    relations of characters and of groups, the type with id 1 joins two
    languages, and the other types stay in one.
    """
    german, _ = Language.objects.get_or_create(
      code='de', defaults={'name': 'German'})
    data = {}
    for kind, model, types in (
            ('character', Character, CharacterRelationType),
            ('group', Group, GroupRelationType)):
        translated, _ = types.objects.get_or_create(
          id=1, defaults={'type': 'translated', 'reverse_type': 'original'})
        related, _ = types.objects.get_or_create(
          id=2, defaults={'type': 'related', 'reverse_type': 'related'})
        first = records[kind]
        texts = {'name': 'Second', 'sort_name': 'Second',
                 'description': '', 'notes': ''}
        second = model.objects.create(language=first.language, **texts)
        foreign = model.objects.create(language=german, **texts)
        data['same %s' % kind] = _pair(kind, first, first, related)
        data['%ss of two languages' % kind] = _pair(kind, first, foreign,
                                                    related)
        data['%ss of one language' % kind] = _pair(kind, first, second,
                                                   translated)
    for kind, types in (('feature', FeatureRelationType),
                        ('story_arc', StoryArcRelationType)):
        relation_type, _ = types.objects.get_or_create(
          name='test', defaults={'description': 'related to',
                                 'reverse_description': 'related from'})
        data['same %s' % kind.replace('_', ' ')] = _pair(
          kind, records[kind], records[kind], relation_type)

    membership_type, _ = GroupMembershipType.objects.get_or_create(
      type='member', defaults={'reverse_type': 'members'})
    GroupMembership.objects.create(
      character=records['character'], group=records['group'],
      membership_type=membership_type, notes='')
    data['identical membership'] = {
      'character': records['character'].id, 'group': records['group'].id,
      'membership_type': membership_type.id, 'language_code': 'en'}

    names = [FeatureNameDetail.objects.create(
               feature=records['feature'], name=name, sort_name=name).id
             for name in ('First Name', 'Second Name')]
    image = BytesIO()
    Image.new('RGB', (10, 10)).save(image, 'PNG')
    data['generic logo with an image'] = {
      'name': 'Logo', 'feature_name': names[:1], 'generic': 'on',
      'feature_logo_image': image.getvalue()}
    data['two names of one language'] = {
      'name': 'Logo', 'feature_name': names, 'generic': 'on'}
    data['one-word name'] = {
      'name': 'Crisis', 'leading_article': 'on',
      'language': records['story_arc'].language.id}
    data['no name'] = {'name': '', 'designation': ''}
    return data


def _add_approved_change(record, changeset):
    """Give a record the approved change that each edit starts from."""
    revision_class = apps.get_model('oi', type(record).__name__ + 'Revision')
    revision = revision_class(changeset=changeset, **{
      field: getattr(record, field)
      for field in revision_class._get_single_value_fields()})
    revision.source = record
    revision.save()


@pytest.fixture
def edited(records, wrong_data, any_added_story, any_indexer):
    """The record of each state of EDITS, with the name of its model."""
    language = records['character'].language
    universe = Universe.objects.create(
      multiverse='Test', name='Test', designation='Test 1', description='',
      notes='')
    texts = {'language': language, 'description': '', 'notes': '',
             'universe': universe}
    hero = Character.objects.create(name='Hero', sort_name='Hero', **texts)
    team = Group.objects.create(name='Team', sort_name='Team', **texts)
    names = {'is_official_name': True}
    hero_name = CharacterNameDetail.objects.create(
      character=hero, name='Hero', sort_name='Hero', **names)
    team_name = GroupNameDetail.objects.create(
      group=team, name='Team', sort_name='Team', **names)
    StoryCharacter.objects.create(
      character=hero_name, story=any_added_story, notes='').group_name.add(
        team_name)
    StoryGroup.objects.create(group_name=team_name, story=any_added_story,
                              notes='')
    any_added_story.feature_name.add(
      FeatureNameDetail.objects.filter(feature=records['feature'])[0])

    logo = FeatureLogo.objects.create(name='Logo', sort_name='Logo', notes='')
    logo.feature_name.add(
      FeatureNameDetail.objects.filter(feature=records['feature'])[0])
    edited_records = {
      'character with credits and a universe': ('character', hero),
      'group with credits and a universe': ('group', team),
      'universe': ('universe', universe),
      'feature with credits': ('feature', records['feature']),
      'feature logo': ('feature_logo', logo),
      'story arc': ('story_arc', records['story_arc']),
      'membership': ('group_membership', GroupMembership.objects.get()),
      'membership with appearances': (
        'group_membership', GroupMembership.objects.create(
          character=hero, group=team, notes='',
          membership_type=GroupMembershipType.objects.get(type='member')))}
    for kind, model, types in (
            ('character', CharacterRelation, CharacterRelationType),
            ('group', GroupRelation, GroupRelationType),
            ('feature', FeatureRelation, FeatureRelationType),
            ('story_arc', StoryArcRelation, StoryArcRelationType)):
        record = records[kind]
        edited_records['%s relation' % kind.replace('_', ' ')] = (
          '%s_relation' % kind, model.objects.create(**{
            'from_' + kind: record, 'to_' + kind: record,
            'relation_type': types.objects.first(), 'notes': ''}))

    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.APPROVED,
      change_type=CTYPES['character'])
    for record in [record for _, record in edited_records.values()] + [
            hero_name, team_name, *FeatureNameDetail.objects.all()]:
        _add_approved_change(record, changeset)
    return edited_records


def _url(records, name, language=None):
    """Return the address of a page that adds a record, in a language."""
    start, _ = PAGES[name]
    kwargs = {}
    if start:
        kwargs['%s_id' % start] = records[start].id
    url = reverse(name, kwargs=kwargs)
    return '%s?lang=%s' % (url, language) if language else url


def _get(client, records, name, language=None):
    """Return the page that adds a record of the given kind."""
    response = client.get(_url(records, name, language))
    assert response.status_code == 200
    return response


def _post(client, records, name, data, language=None):
    """Return the page that shows again a form that is refused."""
    data = dict(data)
    if 'feature_logo_image' in data:
        data['feature_logo_image'] = SimpleUploadedFile(
          'logo.png', data['feature_logo_image'], 'image/png')
    response = client.post(_url(records, name, language), data)
    assert response.status_code == 200
    return response


class _Reader(HTMLParser):
    """Collects the texts between the tags of a page, scripts left out."""

    def __init__(self):
        """Start with no text."""
        super().__init__()
        self.script = False
        self.pieces = []

    def handle_starttag(self, tag, attrs):
        """Leave out what a script holds."""
        self.script = tag == 'script'

    def handle_endtag(self, tag):
        """After a script the texts count again."""
        self.script = False

    def handle_data(self, data):
        """Keep a text without the colon that ends a label."""
        text = ' '.join(data.split()).rstrip(' :')
        if text and not self.script:
            self.pieces.append(text)


def _pieces(markup):
    """Return the texts between the tags of a piece of HTML, in order."""
    reader = _Reader()
    reader.feed(markup)
    reader.close()
    return reader.pieces


def _first_piece(text):
    """Return what a page shows of a text up to its first tag."""
    return _pieces(text)[0]


def _shown(response):
    """Return the texts between the tags of the form of a page."""
    page = response.content.decode()
    start = page.index('<table class="editing">')
    return _pieces(page[start:page.index('</form>', start)])


def _forms(response):
    """Return the forms of a page, the forms of its formsets included."""
    found = []
    for key in sorted(response.context.keys()):
        value = response.context[key]
        if isinstance(value, forms.BaseForm):
            found.append(value)
        elif isinstance(value, forms.BaseFormSet):
            found.extend(value.forms)
    return found


def _shared(form, name):
    """Tell whether a field of a form comes from a shared form."""
    return (name in SHARED_FIELDS or
            isinstance(form, ExternalLinkRevisionForm) or
            any(name in shared.base_fields and
                type(form).base_fields.get(name) is shared.base_fields[name]
                for shared in SHARED_FORMS))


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
            if field.is_hidden or _shared(form, name):
                continue
            if field.label:
                texts[number, name, 'label'] = str(field.label)
            if field.help_text:
                texts[number, name, 'help text'] = str(field.help_text)
            empty = getattr(field.field, 'empty_label', None)
            if empty and empty != '---------':
                texts[number, name, 'empty choice'] = str(empty)
    return texts


def _left_in_english(response, texts):
    """
    Return the marked texts that the form of a page shows in English. The
    label of a shared field, such as "Notes", is not a text of these forms.
    """
    shared = {str(form[name].label) for form in _forms(response)
              for name in form.fields if _shared(form, name)}
    return (set(_shown(response)) & set(texts)) - shared


def _wrong_texts(response, language, expected, english, texts):
    """
    Return what is wrong in the texts of a page in a language: the fields
    without the translation of their English text, the expected texts that
    the page does not show and the marked texts that it shows in English.
    """
    fields = _field_texts(response)
    shown = _shown(response)
    return {
      'fields': [key for key in english.keys() | fields.keys()
                 if fields.get(key) != _in(language, english.get(key))],
      'missing': [text for text in expected
                  if _first_piece(_in(language, text)) not in shown],
      'English': _left_in_english(response, texts)}


NOTHING_WRONG = {'fields': [], 'missing': [], 'English': set()}


@pytest.mark.django_db
@pytest.mark.parametrize('name', PAGES)
def test_add_page_in_each_language(indexer_client, records, languages, name):
    """
    Each language shows its own label, help text and empty choice for
    every field of the form, and no marked text is left in English.
    """
    english = _field_texts(_get(indexer_client, records, name))
    assert english

    for language in LANGUAGES:
        response = _get(indexer_client, records, name, language)
        assert (language, _wrong_texts(
          response, language, PAGES[name][1], english, languages)) == (
            language, NOTHING_WRONG)


@pytest.mark.django_db
@pytest.mark.parametrize('name', PAGES)
def test_add_page_in_english(indexer_client, records, languages, name):
    """In English the form shows the same texts as before."""
    shown = _shown(_get(indexer_client, records, name))

    assert [text for text in PAGES[name][1]
            if _first_piece(text) not in shown] == []
    assert [text for text in shown for language in LANGUAGES
            if text.startswith(_in(language, ''))] == []


@pytest.mark.django_db
@pytest.mark.parametrize('state', EDITS)
def test_edit_page_in_each_language(indexer_client, edited, languages, state):
    """
    The page that edits a record shows the texts of the add page and
    those that only this state of the record has, in English or in the
    language of the page, and no marked text is left in English.
    """
    add_page, not_shown, more = EDITS[state]
    expected = [text for text in PAGES[add_page][1] + more
                if text not in not_shown]
    model_name, record = edited[state]
    response = indexer_client.post(reverse('reserve_revision', kwargs={
      'model_name': model_name, 'id': record.id}), {'edit': 'Edit'})
    assert response.status_code == 302
    url = reverse('edit', kwargs={'id': Changeset.objects.latest('id').id})

    response = indexer_client.get(url)
    english = _field_texts(response)
    shown = _shown(response)
    assert [text for text in expected
            if _first_piece(text) not in shown] == []

    for language in LANGUAGES:
        response = indexer_client.get('%s?lang=%s' % (url, language))
        assert (language, _wrong_texts(
          response, language, expected, english, languages)) == (
            language, NOTHING_WRONG)


@pytest.mark.django_db
def test_feature_logo_with_an_image_in_each_language(
      indexer_client, any_indexer, records, languages, wrong_data, settings,
      tmp_path):
    """
    An added feature logo with an image, taken back for more changes, says
    how to replace the image, and refuses to become generic. A new image
    first belongs to the change with id 1, which the site has.
    """
    Changeset.objects.get_or_create(id=1, defaults={
      'indexer': any_indexer, 'state': states.APPROVED,
      'change_type': CTYPES['feature_logo']})
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    data = dict(wrong_data['generic logo with an image'], comments='')
    del data['generic']
    data['feature_logo_image'] = SimpleUploadedFile(
      'logo.png', data['feature_logo_image'], 'image/png')
    assert indexer_client.post(_url(records, 'add_feature_logo'),
                               data).status_code == 302
    changeset = Changeset.objects.latest('id')
    process = reverse('process', kwargs={'id': changeset.id})
    indexer_client.post(process, {'retract': 'x', 'comments': ''})
    url = reverse('edit', kwargs={'id': changeset.id})
    generic = {'name': 'Logo', 'feature_name': data['feature_name'],
               'generic': 'on', 'comments': '', 'submit': 'x'}

    assert REPLACE_IMAGE in _shown(indexer_client.get(url))
    assert IMAGE_EXISTS in _shown(indexer_client.post(process, generic))
    for language in LANGUAGES:
        lang = '?lang=%s' % language
        for text, response in (
                (REPLACE_IMAGE, indexer_client.get(url + lang)),
                (IMAGE_EXISTS, indexer_client.post(process + lang, generic))):
            assert _in(language, text) in _shown(response)
            assert _left_in_english(response, languages) == set()


@pytest.mark.django_db
@pytest.mark.parametrize(('name', 'wrong', 'message'), MESSAGES)
def test_message_on_the_page_in_each_language(
      indexer_client, records, languages, wrong_data, name, wrong, message):
    """
    A form sent with wrong data comes back with its message, in English
    or in the language of the page, and no marked text is left in English.
    """
    assert message in _shown(_post(indexer_client, records, name,
                                   wrong_data[wrong]))

    for language in LANGUAGES:
        response = _post(indexer_client, records, name, wrong_data[wrong],
                         language)
        assert _in(language, message) in _shown(response)
        assert _left_in_english(response, languages) == set()
