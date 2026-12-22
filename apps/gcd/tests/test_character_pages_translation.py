"""
The pages of a character and of a group, of their relations and of a group
membership, and the tables that list characters and groups, show their
texts in the language of the page when the message file translates them.
"""
from html.parser import HTMLParser

import polib
import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import translation

from apps.gcd.models import (
    Character, CharacterNameDetail, CharacterRelation, CharacterRelationType,
    Cover, Group, GroupMembership, GroupMembershipType, GroupNameDetail,
    GroupRelation, GroupRelationType, Issue, Publisher, Series, Story,
    StoryCharacter, StoryGroup, StoryType, Universe)
from apps.gcd.models.character import CreatorCharacterTable
from apps.indexer.models import Indexer
from apps.stddata.models import Country, Language

# The texts as their msgids in the message files.
LINKS = ('Creator List', 'Creator Name List', 'Issue List', 'Cover List',
         'Series List', 'Feature List', 'Sequences List')
FIELDS = ('Disambiguation:', 'First Published in:', 'Keywords:', 'Name:',
          'Additional Names:', 'Description:', 'Notes:')
SECTIONS = ('without a universe', 'Appearances With a Story Universe:',
            'Relations:', 'Translations:')
CHARACTER = LINKS + FIELDS + SECTIONS + (
    'Issue List, including specifications',
    'Issue List, including generalisations', 'Characters Appeared With',
    'Group List', 'Add Character Relation', 'Add Group Membership',
    'Overviews of Character Origin Universe:', 'Group Memberships:')
VERSION = ('Universe:', '(deprecated)', 'Alternate Universe Version:')
GROUP = LINKS + FIELDS + SECTIONS + (
    'Universe:', '(deprecated)', 'Character List', 'Add Group Relation',
    'Add Group Member', 'Overviews of Group Origin Universe:',
    'Group Members:')
CHARACTER_UNIVERSE = LINKS + (
    'Disambiguation:', 'Characters Appeared With', 'Name:',
    'Additional Names:', 'Appearances With a Story Universe:',
    'without a universe')
GROUP_UNIVERSE = LINKS + (
    'Disambiguation:', 'Name:', 'Additional Names:',
    'Appearances With a Story Universe:', 'without a universe')
CHARACTER_RELATION = ('Character:', 'Relation:', 'Notes:')
GROUP_RELATION = ('Group:', 'Relation:', 'Notes:')
MEMBERSHIP = ('Character:', 'Relation:', 'Group:', 'Years:', 'Notes:',
              'Issue List')
COLUMNS = ('First Published', 'First Appearance', 'Issues')
# The image texts of the random cover of a page.
COVERS = ('Random Cover from Character',
          'Random Cover from Character with origin Universe',
          'Random Cover from Group',
          'Random Cover from Group with origin Universe')
# Texts with the names of the page in them, and single words.
SENTENCES = (
    'GCD :: Character Universe :: %(name)s - %(universe)s',
    'GCD :: Group Universe :: %(name)s - %(universe)s',
    '%(name)s with origin %(universe)s',
    'GCD :: Group Membership :: %(character)s in %(group)s',
    '%(character)s in %(group)s', 'present', 'Character', 'Group',
    'Character Relation', 'Group Relation', 'First Credit', 'Role')
# Values of the database that the pages show; the message files of the
# tests translate them too, so a value marked by mistake shows translated.
CHARACTER_DATA = ('Some Hero', 'the first', 'Some Universe - Earth-T1',
                  'A description.', 'A note.', 'A relation note.',
                  'A translation note.', 'A membership note.')
GROUP_DATA = ('Some Team', 'the first', 'Some Universe - Earth-T1',
              'A description.', 'A note.', 'A relation note.',
              'A translation note.', 'A membership note.')
DATA = CHARACTER_DATA + GROUP_DATA + ('member',)
TEXTS = set(CHARACTER + VERSION + GROUP + CHARACTER_RELATION +
            GROUP_RELATION + MEMBERSHIP + COLUMNS + COVERS + SENTENCES +
            DATA)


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
    Reads the title, the main heading and the texts of a page, each with
    its runs of whitespace as one space, and the image texts of the page.
    """

    def __init__(self):
        """Starts with nothing read."""
        super().__init__()
        self.title = ''
        self.heading = ''
        self.texts = []
        self.headers = []
        self.alts = []
        self.open = []

    def handle_starttag(self, tag, attrs):
        """
        Keeps the tag as open, unless it never has an end, and the image
        text of an image.
        """
        if tag == 'img':
            self.alts.append(dict(attrs).get('alt'))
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
        elif 'h1' in self.open:
            self.heading = (self.heading + ' ' + text).strip()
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
    """The texts that the page does not show, each as `shown` gives it."""
    return {shown(text) for text in texts} - set(page.texts)


def _character(name, language, **values):
    """A new character with its official name."""
    character = Character.objects.create(name=name, sort_name=name,
                                         language=language, **values)
    CharacterNameDetail.objects.create(name=name, sort_name=name,
                                       character=character,
                                       is_official_name=True)
    return character


def _group(name, language, **values):
    """A new group with its official name."""
    group = Group.objects.create(name=name, sort_name=name,
                                 language=language, **values)
    GroupNameDetail.objects.create(name=name, sort_name=name, group=group,
                                   is_official_name=True)
    return group


def _story(country, language):
    """A new comic story in the one issue of a new series."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1960)
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1960,
      country=country, language=language, publisher=publisher,
      is_comics_publication=True, has_gallery=False,
      publication_dates='1960')
    issue = Issue.objects.create(number='1', series=series, sort_code=0,
                                 publication_date='1960',
                                 key_date='1960-01-00')
    return Story.objects.create(
      issue=issue, sequence_number=1, title='Some Story',
      type=StoryType.objects.get(name='comic story'))


def _cover(story, character, group, universe):
    """
    The one cover of the issue of the story, with a cover sequence in
    which the character and the group appear in the universe.
    """
    sequence = Story.objects.create(
      issue=story.issue, sequence_number=0, title='Some Cover',
      type=StoryType.objects.get(name='cover'))
    StoryCharacter.objects.create(character=character.official_name(),
                                  story=sequence, universe=universe)
    StoryGroup.objects.create(group_name=group.official_name(),
                              story=sequence, universe=universe)
    return Cover.objects.create(issue=story.issue)


def _characters(language, other_language, universe, other_universe):
    """
    A character with every field filled, that has a general version, two
    versions in a universe, a translation, a second name and a keyword.
    """
    hero = _character('Some Hero', language, disambiguation='the first',
                      year_first_published=1960,
                      description='A description.', notes='A note.')
    CharacterNameDetail.objects.create(name='Some Other Name',
                                       sort_name='Some Other Name',
                                       character=hero)
    hero.keywords.add('some keyword')
    translation_type = CharacterRelationType.objects.get_or_create(
      id=1, defaults={'type': 'translation', 'reverse_type': 'translation'})
    version_type = CharacterRelationType.objects.get_or_create(
      id=6, defaults={'type': 'specification',
                      'reverse_type': 'generalization'})
    relation = CharacterRelation.objects.create(
      from_character=_character('Some General Hero', language),
      to_character=hero, relation_type=version_type[0],
      notes='A relation note.')
    version = _character('Some Hero', language, universe=universe,
                         year_first_published=1961)
    for specific in (version, _character('Some Hero', language,
                                         universe=other_universe)):
        CharacterRelation.objects.create(
          from_character=hero, to_character=specific,
          relation_type=version_type[0], notes='A version note.')
    CharacterRelation.objects.create(
      from_character=hero, relation_type=translation_type[0],
      to_character=_character('Some Translated Hero', other_language),
      notes='A translation note.')
    return hero, version, relation


def _groups(language, other_language, universe):
    """
    A group with every field filled, that has a version, a translation,
    a second name and a keyword.
    """
    team = _group('Some Team', language, disambiguation='the first',
                  universe=universe, year_first_published=1962,
                  description='A description.', notes='A note.')
    GroupNameDetail.objects.create(name='Some Other Team Name',
                                   sort_name='Some Other Team Name',
                                   group=team)
    team.keywords.add('some keyword')
    translation_type = GroupRelationType.objects.get_or_create(
      id=1, defaults={'type': 'translation', 'reverse_type': 'translation'})
    version_type = GroupRelationType.objects.get_or_create(
      id=5, defaults={'type': 'specification',
                      'reverse_type': 'generalization'})
    relation = GroupRelation.objects.create(
      from_group=team, to_group=_group('Some Specific Team', language),
      relation_type=version_type[0], notes='A relation note.')
    GroupRelation.objects.create(
      from_group=team, relation_type=translation_type[0],
      to_group=_group('Some Translated Team', other_language),
      notes='A translation note.')
    return team, relation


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
    A character and a group that fill every part of their pages, in a
    story together with a second character, and on the one cover of its
    issue.
    """
    universe = Universe.objects.create(name='Some Universe',
                                       designation='Earth-T1')
    other_universe = Universe.objects.create(name='Other Universe',
                                             designation='Earth-T2')
    hero, version, character_relation = _characters(
      language, other_language, universe, other_universe)
    team, group_relation = _groups(language, other_language, universe)
    membership = GroupMembership.objects.create(
      character=hero, group=team, year_joined=1962,
      membership_type=GroupMembershipType.objects.create(
        type='member', reverse_type='includes'),
      notes='A membership note.')
    story = _story(country, language)
    story.universe.add(other_universe)
    team_name = team.official_name()
    appearance = StoryCharacter.objects.create(
      character=hero.official_name(), story=story, universe=universe)
    appearance.group_name.add(team_name)
    StoryCharacter.objects.create(
      character=_character('Some Friend', language).official_name(),
      story=story)
    StoryGroup.objects.create(group_name=team_name, story=story,
                              universe=universe)
    _cover(story, hero, team, universe)
    return {'hero': hero, 'version': version, 'team': team,
            'universe': universe, 'character_relation': character_relation,
            'group_relation': group_relation, 'membership': membership}


@pytest.fixture
def world(db, client, catalogs):
    """The characters and groups of the pages; the reader is logged in."""
    country = Country.objects.get_or_create(
      id=951, defaults={'code': 'q1', 'name': 'Testland C'})[0]
    language = Language.objects.get_or_create(
      id=951, defaults={'code': 'q1', 'name': 'Testish C'})[0]
    other_language = Language.objects.get_or_create(
      id=952, defaults={'code': 'q2', 'name': 'Testish D'})[0]
    user = User.objects.create_user('some.reader')
    Indexer.objects.create(user=user, country=country)
    client.force_login(user)
    return _world(country, language, other_language)


CASES = [('?lang=' + code, _translated(code)) for code in LANGUAGES] + [
    ('', _same)]
CASE_IDS = LANGUAGES + ('english',)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_character_page(client, world, lang, shown):
    """
    The page of a character shows its title and every text; the values of
    the database stay as stored in every language.
    """
    page = _read(client, 'show_character', lang,
                 character_id=world['hero'].id)

    assert page.title == 'GCD :: %s :: Some Hero' % shown('Character')
    assert not _missing(page, CHARACTER, shown)
    assert '1962 - %s (member' % shown('present') in page.texts
    assert shown('Character') + ' at my.comics.org' in page.texts
    assert not _missing(page, CHARACTER_DATA, _same)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_page_of_a_character_of_a_universe(client, world, lang, shown):
    """A character of a universe shows the universe and its versions."""
    page = _read(client, 'show_character', lang,
                 character_id=world['version'].id)

    assert not _missing(page, VERSION, shown)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_group_page(client, world, lang, shown):
    """
    The page of a group shows its title and every text; the values of the
    database stay as stored in every language.
    """
    page = _read(client, 'show_group', lang, group_id=world['team'].id)

    assert page.title == 'GCD :: %s :: Some Team' % shown('Group')
    assert not _missing(page, GROUP, shown)
    assert '1962 - %s (member' % shown('present') in page.texts
    assert shown('Group') + ' at my.comics.org' in page.texts
    assert not _missing(page, GROUP_DATA, _same)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_character_origin_universe_page(client, world, lang, shown):
    """The page of a character with an origin shows every text."""
    page = _read(client, 'character_origin_universe', lang,
                 character_id=world['hero'].id,
                 universe_id=world['universe'].id)
    names = {'name': 'Some Hero', 'universe': 'Some Universe - Earth-T1'}

    assert page.title == shown(
      'GCD :: Character Universe :: %(name)s - %(universe)s') % names
    assert page.heading == shown(
      '%(name)s with origin %(universe)s') % names
    assert not _missing(page, CHARACTER_UNIVERSE, shown)
    assert shown('Character') + ' at my.comics.org' in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_group_origin_universe_page(client, world, lang, shown):
    """The page of a group with an origin shows every text."""
    page = _read(client, 'group_origin_universe', lang,
                 group_id=world['team'].id,
                 universe_id=world['universe'].id)
    names = {'name': 'Some Team', 'universe': 'Some Universe - Earth-T1'}

    assert page.title == shown(
      'GCD :: Group Universe :: %(name)s - %(universe)s') % names
    assert page.heading == shown(
      '%(name)s with origin %(universe)s') % names
    assert not _missing(page, GROUP_UNIVERSE, shown)
    assert shown('Group') + ' at my.comics.org' in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
@pytest.mark.parametrize(('name', 'keys', 'alt'), (
  ('show_character', {'character_id': 'hero'}, COVERS[0]),
  ('character_origin_universe',
   {'character_id': 'hero', 'universe_id': 'universe'}, COVERS[1]),
  ('show_group', {'group_id': 'team'}, COVERS[2]),
  ('group_origin_universe', {'group_id': 'team', 'universe_id': 'universe'},
   COVERS[3])),
  ids=('character', 'character_origin_universe', 'group',
       'group_origin_universe'))
def test_image_text_of_the_random_cover(client, world, lang, shown, name,
                                        keys, alt):
    """
    The random cover of the page of a character or a group, and of its
    page of an origin universe, has its image text in the language of the
    page; in English the text is as before.
    """
    page = _read(client, name, lang,
                 **{key: world[value].id for key, value in keys.items()})

    assert shown(alt) in page.alts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_character_relation_page(client, world, lang, shown):
    """The page of a relation of two characters shows every text."""
    relation = world['character_relation']
    page = _read(client, 'show_character_relation', lang,
                 character_relation_id=relation.id)

    assert page.title == 'GCD :: %s :: %s - %s' % (
      shown('Character Relation'), relation.from_character,
      relation.to_character)
    assert not _missing(page, CHARACTER_RELATION, shown)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_group_relation_page(client, world, lang, shown):
    """The page of a relation of two groups shows every text."""
    relation = world['group_relation']
    page = _read(client, 'show_group_relation', lang,
                 group_relation_id=relation.id)

    assert page.title == 'GCD :: %s :: %s - %s' % (
      shown('Group Relation'), relation.from_group, relation.to_group)
    assert not _missing(page, GROUP_RELATION, shown)


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_group_membership_page(client, world, lang, shown):
    """The page of a membership shows its title, heading and texts."""
    membership = world['membership']
    page = _read(client, 'show_group_membership', lang,
                 group_membership_id=membership.id)

    assert page.title == shown(
      'GCD :: Group Membership :: %(character)s in %(group)s') % {
        'character': membership.character, 'group': membership.group}
    assert page.heading == shown('%(character)s in %(group)s') % {
      'character': 'Some Hero', 'group': 'Some Team'}
    assert not _missing(page, MEMBERSHIP, shown)
    assert '1962 - ' + shown('present') in page.texts


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
@pytest.mark.parametrize(('name', 'key', 'argument', 'columns'), (
  ('character_characters', 'hero', 'character_id', ('Character',) + COLUMNS),
  ('character_groups', 'hero', 'character_id',
   ('Group', 'First Published', 'Issues', 'First Appearance')),
  ('universe_groups', 'universe', 'universe_id', ('Group',) + COLUMNS)),
  ids=('character_characters', 'character_groups', 'universe_groups'))
def test_columns_of_a_list(client, world, lang, shown, name, key, argument,
                           columns):
    """
    The lists of characters and of groups name their columns; the first
    column of a list of groups, the Group List of a character too, is
    headed Group.
    """
    page = _read(client, name, lang, **{argument: world[key].id})

    assert page.headers == [shown(text) for text in columns]


@pytest.mark.parametrize(('lang', 'shown'), CASES, ids=CASE_IDS)
def test_columns_of_the_characters_of_a_creator(db, catalogs, lang, shown):
    """The list of the characters of a creator names its own columns."""
    table = CreatorCharacterTable(Character.objects.none(), creator=None)

    with translation.override(lang[len('?lang='):] or 'en'):
        names = [str(table.columns[name].header)
                 for name in ('first_credit', 'role')]

    assert names == [shown('First Credit'), shown('Role')]
