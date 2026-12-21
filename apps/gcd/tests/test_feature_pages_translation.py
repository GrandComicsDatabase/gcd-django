"""
The pages of a feature, of its logos and relations, of a universe and of a
story arc with its relations, and the tables that list features, show
their texts in the language of the page when the message file translates
them.
"""
import importlib
import io
from html.parser import HTMLParser

import polib
import pytest
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.test import override_settings
from django.urls import clear_url_caches, reverse
from django.utils import translation
from PIL import Image as pyImage

from apps.gcd.models import (
    Character, CharacterNameDetail, Cover, CreditType, Feature, FeatureLogo,
    FeatureNameDetail, FeatureRelation, FeatureRelationType, FeatureType,
    Image, ImageType, Issue, Multiverse, Publisher, Reprint, Series, Story,
    StoryArc, StoryArcRelation, StoryArcRelationType, StoryCharacter,
    StoryCredit, StoryType, Universe)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.feature import CreatorFeatureTable
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.oi.models import RevisionLock
from apps.stddata.models import Country, Date, Language, Script

# The texts as their msgids in the message files.
FEATURE = (
    'Disambiguation:', 'Genre:', 'First Published in:', 'Keywords:',
    'Creator List', 'Creator Name List', 'Issue List', 'Issue Overview',
    'Cover List', 'Character List', 'Sequences List',
    'Reprints in a Language', 'Name:',
    'Additional Names:', 'Add Feature Logo', 'Add Feature Relation',
    'Description:', 'Notes:', 'Feature Logos', 'Feature Relations')
LOGO = ('Feature:', 'Years:', 'Feature Logo:', 'generic', 'Notes:',
        'Issue Checklist (via linked story records)',
        'Sequences List (via linked story records)')
FEATURE_RELATION = ('Feature:', 'Relation:', 'Notes:')
UNIVERSE = ('Multiverse:', 'First Published In:', 'Description:', 'Notes:',
            'Characters from this universe', 'Groups from this universe',
            'Issues in this universe', 'Sequences in this universe')
STORY_ARC = ('Disambiguation:', 'First Published in:', 'Creator List',
             'Description:', 'Notes:', 'Add Story Arc Relation', 'Sub Arc:',
             'Main Arc:', '(story arc relation)', 'Translations:', 'Reprints:',
             'Story Arc at my.comics.org')
# The image texts of the random cover of a story arc and of a feature.
COVER_ALTS = ('Random Cover from Story Arc', 'Random Cover from Feature')
STORY_ARC_RELATION = ('Story Arc:', 'Relation:', 'Notes:')
LOGO_COLUMNS = ('Logo', 'Name', 'Year began', 'Year ended', 'Issues')
# In the order of CharacterFeatureTable.Meta.fields.
FEATURE_COLUMNS = ('Feature', 'First Published', 'First Appearance',
                   'Issues')
# Texts with the names of the page in them, single words and a button.
SENTENCES = (
    'Issues to be Migrated (text search for "%(name)s")', '%(type)s Logos',
    'other %(language)s translation:', 'Type:', 'present', 'Feature Logo',
    'Feature Relation', 'Universe', 'Story Arc', 'Story Arc Relation',
    'Add Story Arc To Reading List', 'First Credit', 'Role',
    'Story Arc at www.comics.org', 'Logo Changes Pending')
TEXTS = set(FEATURE + LOGO + FEATURE_RELATION + UNIVERSE + STORY_ARC +
            STORY_ARC_RELATION + LOGO_COLUMNS + FEATURE_COLUMNS + SENTENCES +
            COVER_ALTS)


# The languages of the test message files.
LANGUAGES = ('it', 'de', 'fr', 'es', 'sr', 'ja')


def _translated(code):
    """The function that gives the test translation of a text."""
    def shown(text):
        """The text as the message file of the language translates it."""
        return '[%s] %s' % (code, text)
    return shown


def _same(text):
    """The text as it is in English."""
    return text


class _PageParser(HTMLParser):
    """
    Reads the title, the texts, the column names, the button labels and
    the image texts of a page, each with its runs of whitespace as one
    space.
    """

    def __init__(self):
        """Starts with nothing read."""
        super().__init__()
        self.title = ''
        self.texts = []
        self.headers = []
        self.buttons = []
        self.alts = []
        self.open = []

    def handle_starttag(self, tag, attrs):
        """Keeps the label of a button and the tag as open."""
        attributes = dict(attrs)
        if tag == 'input' and attributes.get('type') == 'submit':
            self.buttons.append(attributes.get('value'))
        if tag == 'img':
            self.alts.append(attributes.get('alt'))
        if tag not in ('br', 'hr', 'img', 'input', 'link', 'meta'):
            self.open.append(tag)

    def handle_endtag(self, tag):
        """Closes the tag and the tags left open inside it."""
        if tag in self.open:
            while self.open.pop() != tag:
                pass

    def handle_data(self, data):
        """Keeps a text where a reader finds it."""
        text = ' '.join(data.split())
        if not text or 'script' in self.open or 'svg' in self.open:
            return
        if 'title' in self.open:
            self.title = text
        elif 'th' in self.open:
            # The arrow of the sorted column is in a span of its own.
            if 'span' not in self.open:
                self.headers.append(text)
        else:
            self.texts.append(text)


def _read(client, name, lang='', **keywords):
    """The page of the url with the given name, as a reader gets it."""
    response = client.get(reverse(name, kwargs=keywords) + lang)
    assert response.status_code == 200
    page = _PageParser()
    page.feed(response.content.decode())
    return page


def _missing(page, texts, shown):
    """
    The texts that the page does not show as `shown` gives them, and on a
    page in another language the texts that it still shows in English: a
    text the page shows in two places counts in each place.
    """
    missing = {shown(text) for text in texts} - set(page.texts)
    english = {text for text in texts
               if shown(text) != text and text in page.texts}
    return missing | english


def _cover_alts(page):
    """The image texts of the random covers of the page."""
    return [alt for alt in page.alts if 'Random Cover from' in alt]


def _feature(name, language, feature_type, **values):
    """A new feature with its official name."""
    feature = Feature.objects.create(name=name, sort_name=name,
                                     language=language,
                                     feature_type=feature_type, **values)
    FeatureNameDetail.objects.create(name=name, sort_name=name,
                                     feature=feature, is_official_name=True)
    return feature


def _logo(name, feature, **values):
    """A new logo of the feature, with no image."""
    logo = FeatureLogo.objects.create(name=name, sort_name=name, **values)
    logo.feature_name.add(feature.official_name())
    return logo


def _arc(name, language, **values):
    """A new story arc."""
    return StoryArc.objects.create(name=name, sort_name=name,
                                   language=language, **values)


def _stories(country, language):
    """Two new comic stories, each in the one issue of a new series."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1960)
    stories = []
    for name in ('Some Series', 'Some Other Series'):
        series = Series.objects.create(
          name=name, sort_name=name, year_began=1960, country=country,
          language=language, publisher=publisher,
          is_comics_publication=True, has_gallery=False,
          publication_dates='1960')
        issue = Issue.objects.create(number='1', series=series, sort_code=0,
                                     publication_date='1960',
                                     key_date='1960-01-00')
        stories.append(Story.objects.create(
          issue=issue, sequence_number=1, title='Some Story',
          type=StoryType.objects.get(name='comic story')))
    return stories


def _features(language, other_language):
    """
    A feature with every field filled, a logo, a second name, a keyword
    and two translations, and a feature of another type with a logo.
    """
    kind = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'story'})[0]
    other_kind = FeatureType.objects.create(name='some other type')
    feature = _feature('Some Feature', language, kind, genre='adventure',
                       disambiguation='the first',
                       year_first_published=1960,
                       description='A description.', notes='A note.')
    FeatureNameDetail.objects.create(name='Some Other Name',
                                     sort_name='Some Other Name',
                                     feature=feature)
    feature.keywords.add('some keyword')
    logo = _logo('Some Logo', feature, generic=True, year_began=1960,
                 notes='A logo note.')
    translation_type = FeatureRelationType.objects.get_or_create(
      id=1, defaults={'name': 'translation', 'description': 'translated as',
                      'reverse_description': 'translation of'})[0]
    translated = [_feature(name, other_language, kind)
                  for name in ('Some Translation', 'Some Other Translation')]
    relations = [FeatureRelation.objects.create(
      from_feature=feature, to_feature=translation,
      relation_type=translation_type, notes='A relation note.')
                 for translation in translated]
    other = _feature('Some Other Feature', language, other_kind)
    _logo('Some Other Logo', other, year_began=1961)
    return {'feature': feature, 'logo': logo, 'translated': translated[0],
            'feature_relation': relations[0], 'other_feature': other}


def _arcs(language, other_language, stories):
    """
    A story arc with every field filled, a main arc, a sub arc and a
    translation, with a story and a reprint of it.
    """
    arc = _arc('Some Arc', language, disambiguation='the first',
               year_first_published=1960, description='A description.',
               notes='A note.')
    part_type = StoryArcRelationType.objects.get_or_create(
      id=1, defaults={'name': 'sub arc', 'description': 'is main arc of',
                      'reverse_description': 'is sub arc of'})[0]
    translation_type = StoryArcRelationType.objects.get_or_create(
      id=2, defaults={'name': 'translation',
                      'description': 'is translated as',
                      'reverse_description': 'is translation of'})[0]
    relation = StoryArcRelation.objects.create(
      from_story_arc=arc, to_story_arc=_arc('Some Sub Arc', language),
      relation_type=part_type, notes='A relation note.')
    StoryArcRelation.objects.create(
      from_story_arc=_arc('Some Main Arc', language), to_story_arc=arc,
      relation_type=part_type, notes='A relation note.')
    StoryArcRelation.objects.create(
      from_story_arc=arc, relation_type=translation_type,
      to_story_arc=_arc('Some Translated Arc', other_language),
      notes='A translation note.')
    story, reprint = stories
    Reprint.objects.create(origin=story, origin_issue=story.issue,
                           target=reprint, target_issue=reprint.issue)
    for arc_story in stories:
        arc_story.story_arc.add(arc)
    return {'arc': arc, 'arc_relation': relation}


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    The message file of each language holds a test translation of each
    text; a page asked with ?lang=<code> uses the file of that language.
    """
    for code in LANGUAGES:
        shown = _translated(code)
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
        for text in sorted(TEXTS):
            catalog.append(polib.POEntry(msgid=text, msgstr=shown(text)))
        folder = tmp_path / code / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    yield
    translation.deactivate()


def _world(country, language, other_language):
    """
    A feature, a universe and a story arc that fill every part of their
    pages, and a character in a story of the feature.
    """
    stories = _stories(country, language)
    made = _features(language, other_language)
    made.update(_arcs(language, other_language, stories))
    universe = Universe.objects.create(
      name='Some Universe', designation='Earth-T1',
      year_first_published=1960, description='A description.',
      notes='A note.')
    universe.verse = Multiverse.objects.create(name='Some Multiverse',
                                               mainstream=universe)
    universe.save()
    hero = Character.objects.create(name='Some Hero', sort_name='Some Hero',
                                    language=language)
    stories[0].feature_object.add(made['feature'])
    StoryCharacter.objects.create(
      story=stories[0], character=CharacterNameDetail.objects.create(
        name='Some Hero', sort_name='Some Hero', character=hero,
        is_official_name=True))
    return dict(made, universe=universe, hero=hero)


@pytest.fixture
def world(db, client, catalogs):
    """The features and arcs of the pages; the reader is logged in."""
    country = Country.objects.get_or_create(
      id=953, defaults={'code': 'q3', 'name': 'Testland E'})[0]
    language = Language.objects.get_or_create(
      id=953, defaults={'code': 'q3', 'name': 'Testish E'})[0]
    other_language = Language.objects.get_or_create(
      id=954, defaults={'code': 'q4', 'name': 'Testish F'})[0]
    user = User.objects.create_user('some.reader')
    Indexer.objects.create(user=user, country=country)
    client.force_login(user)
    return _world(country, language, other_language)


@pytest.fixture
def covers(world):
    """
    The issue of the first story of the story arc has the one cover of the
    test data and a cover sequence of the feature with a credit, so that
    the story arc page and the feature page both pick that cover.
    """
    issue = Story.objects.filter(story_arc=world['arc']).first().issue
    Cover.objects.create(issue=issue)
    cover_story = Story.objects.create(
      issue=issue, sequence_number=0, title='Some Cover',
      type=StoryType.objects.get(id=6))
    cover_story.feature_name.add(world['feature'].official_name())
    script = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                'name': 'Latin'})[0]
    creator = Creator.objects.create(
      gcd_official_name='Some Artist', sort_name='Some Artist',
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    StoryCredit.objects.create(
      story=cover_story, creator=CreatorNameDetail.objects.create(
        name='Some Artist', creator=creator, in_script=script),
      credit_type=CreditType.objects.get_or_create(
        id=2, defaults={'name': 'pencils', 'sort_code': 2})[0])


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(django_settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def mycomics_site():
    """The pages are served as on my.comics.org."""
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield
    _reload_urls()


CASES = ([('?lang=' + code, _translated(code)) for code in LANGUAGES] +
         [('', _same)])
CASE_IDS = LANGUAGES + ('english',)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_feature_page(client, world, lang, shown):
    """The page of a feature shows its title, texts and logo columns."""
    page = _read(client, 'show_feature', lang,
                 feature_id=world['feature'].id)

    assert page.title == 'GCD :: %s :: Some Feature' % shown('Feature')
    assert not _missing(page, FEATURE, shown)
    assert shown('Issues to be Migrated (text search for "%(name)s")') % {
      'name': 'Some Feature'} in page.texts
    assert page.headers == [shown(text) for text in LOGO_COLUMNS]
    assert shown('Feature') + ' at my.comics.org' in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_random_cover_of_a_feature(client, world, covers, lang, shown):
    """The image text of the random cover of a feature."""
    page = _read(client, 'show_feature', lang,
                 feature_id=world['feature'].id)

    assert _cover_alts(page) == [shown('Random Cover from Feature')]


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_page_of_a_feature_of_another_type(client, world, lang, shown):
    """A feature of another type shows the type and names its logos."""
    page = _read(client, 'show_feature', lang,
                 feature_id=world['other_feature'].id)

    assert shown('Type:') in page.texts
    assert shown('%(type)s Logos') % {
      'type': 'Some Other Type'} in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_page_of_a_translated_feature(client, world, lang, shown):
    """A translated feature names the other translation of its source."""
    page = _read(client, 'show_feature', lang,
                 feature_id=world['translated'].id)

    assert shown('other %(language)s translation:') % {
      'language': 'Testish F'} in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_feature_logo_page(client, world, lang, shown):
    """The page of a logo of a feature shows its title and every text."""
    page = _read(client, 'show_feature_logo', lang,
                 feature_logo_id=world['logo'].id)

    assert page.title == 'GCD :: %s :: Some Logo' % shown('Feature Logo')
    assert not _missing(page, LOGO, shown)
    assert '1960 - ' + shown('present') in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_logo_with_pending_changes(client, world, settings, tmp_path, lang,
                                   shown):
    """
    The page of a logo whose scan is in a change says that the change is
    pending.
    """
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    logo = world['logo']
    kind = ImageType.objects.get_or_create(
      id=6, defaults={'name': 'FeatureLogo',
                      'description': 'Feature Logo'})[0]
    image = Image.objects.create(
      content_type=ContentType.objects.get_for_model(logo),
      object_id=logo.id, type=kind)
    data = io.BytesIO()
    pyImage.new('RGB', (60, 30), 'white').save(data, 'PNG')
    image.image_file.save('logo.png', ContentFile(data.getvalue()))
    RevisionLock.objects.create(
      content_type=ContentType.objects.get_for_model(image),
      object_id=image.id)

    page = _read(client, 'show_feature_logo', lang,
                 feature_logo_id=logo.id)

    assert shown('Logo Changes Pending') in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_feature_relation_page(client, world, lang, shown):
    """The page of a relation of two features shows every text."""
    page = _read(client, 'show_feature_relation', lang,
                 feature_relation_id=world['feature_relation'].id)

    assert page.title == 'GCD :: %s :: -' % shown('Feature Relation')
    assert not _missing(page, FEATURE_RELATION, shown)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_universe_page(client, world, lang, shown):
    """The page of a universe shows its title and every text."""
    page = _read(client, 'show_universe', lang,
                 universe_id=world['universe'].id)

    assert page.title == 'GCD :: %s :: Some Universe' % shown('Universe')
    assert not _missing(page, UNIVERSE, shown)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_story_arc_page(client, world, lang, shown):
    """The page of a story arc shows its title, texts and button."""
    page = _read(client, 'show_story_arc', lang,
                 story_arc_id=world['arc'].id)

    assert page.title == 'GCD :: %s :: Some Arc' % shown('Story Arc')
    assert not _missing(page, STORY_ARC, shown)
    assert shown('Add Story Arc To Reading List') in page.buttons


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_random_cover_of_a_story_arc(client, world, covers, lang, shown):
    """The image text of the random cover of a story arc."""
    page = _read(client, 'show_story_arc', lang,
                 story_arc_id=world['arc'].id)

    assert _cover_alts(page) == [shown('Random Cover from Story Arc')]


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_story_arc_page_on_my_comics(client, world, mycomics_site, lang,
                                     shown):
    """On my.comics.org the page of a story arc links to www.comics.org."""
    page = _read(client, 'show_story_arc', lang,
                 story_arc_id=world['arc'].id)

    assert shown('Story Arc at www.comics.org') in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_story_arc_relation_page(client, world, lang, shown):
    """The page of a relation of two story arcs shows every text."""
    page = _read(client, 'show_story_arc_relation', lang,
                 story_arc_relation_id=world['arc_relation'].id)

    assert page.title == 'GCD :: %s :: -' % shown('Story Arc Relation')
    assert not _missing(page, STORY_ARC_RELATION, shown)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_columns_of_the_features_of_a_character(client, world, lang, shown):
    """The list of the features of a character names its columns."""
    page = _read(client, 'character_features', lang,
                 character_id=world['hero'].id)

    assert page.headers == [shown(text) for text in FEATURE_COLUMNS]


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_columns_of_the_features_of_a_creator(db, catalogs, lang, shown):
    """The list of the features of a creator names its own columns."""
    table = CreatorFeatureTable(Feature.objects.none(), creator=None)

    with translation.override(lang[len('?lang='):] or 'en'):
        names = [str(table.columns[name].header)
                 for name in ('first_credit', 'role')]

    assert names == [shown('First Credit'), shown('Role')]
