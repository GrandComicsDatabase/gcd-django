"""The lookups of the edit forms find a record by its disambiguation too.

A lookup lists what it always listed: the records whose name holds the
whole text.  When the text has two or more different words it adds the
records where every word starts a word of the name or of the
disambiguation, and at least one word starts a word of the name.  The
added records come last.  "Alex Nathan" finds "Alex Arnold [Nathan
Never]", while "Nathan Never" does not list every character of that
series.
"""
import json

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail, Creator,
                             CreatorNameDetail, CreatorSignature, Feature,
                             FeatureLogo, FeatureNameDetail, FeatureType,
                             Group, GroupMembership, GroupMembershipType,
                             GroupNameDetail, Issue, NameType, Publisher,
                             School, Series, StoryArc, StoryType)
from apps.gcd.models.story import STORY_TYPES
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, StoryRevision
from apps.stddata.models import Country, Date, Language, Script

# Each lookup: the model that has the disambiguation and, for a lookup of
# names, the model of the names and its field for the first one.
LOOKUPS = {
  'creator_autocomplete': (Creator, None, None),
  'creator_name_autocomplete': (Creator, CreatorNameDetail, 'creator'),
  'creator_name_4_relation_autocomplete': (Creator, CreatorNameDetail,
                                           'creator'),
  'character_autocomplete': (Character, None, None),
  'character_name_autocomplete': (Character, CharacterNameDetail,
                                  'character'),
  'group_autocomplete': (Group, None, None),
  'group_name_autocomplete': (Group, GroupNameDetail, 'group'),
  'feature_autocomplete': (Feature, None, None),
  'feature_name_autocomplete': (Feature, FeatureNameDetail, 'feature'),
  'story_arc_autocomplete': (StoryArc, None, None),
}
LETTERS_PAGE_FEATURE = 2  # the type of the features of letters pages

pytestmark = pytest.mark.django_db

every_lookup = pytest.mark.parametrize('picker', LOOKUPS)
# How a text is read is the same for all: one lookup that has the
# disambiguation itself and one that reads it from the parent record.
own_and_parent = pytest.mark.parametrize(
  'picker', ['character_autocomplete', 'character_name_autocomplete'])


@pytest.fixture
def picker_client(client):
    """Return a client signed in as a user: the lookups ask for a login."""
    client.force_login(User.objects.create_user('picker_user'))
    return client


def _language(code):
    """Return the test language of a code."""
    return Language.objects.get_or_create(
      code=code, defaults={'name': f'Test language {code}'})[0]


def _record(picker, name, disambiguation='', sort_name='', deleted=False,
            language='zz', feature_type=1, birth_year='1900'):
    """Create a record that the lookup can list, and return it.

    For a lookup of names this is the name, with its parent record.
    """
    model, name_model, parent_field = LOOKUPS[picker]
    sort_name = sort_name or name
    fields = {'sort_name': sort_name, 'disambiguation': disambiguation,
              'notes': ''}
    if model is Creator:
        fields.update(gcd_official_name=name, bio='',
                      birth_date=Date.objects.create(year=birth_year),
                      death_date=Date.objects.create())
    else:
        fields.update(name=name, description='', year_first_published=2000,
                      language=_language(language))
    if model is Feature:
        fields.update(genre='', feature_type=FeatureType.objects.get_or_create(
          id=feature_type, defaults={'name': f'type {feature_type}'})[0])
    if name_model is None:
        return model.objects.create(deleted=deleted, **fields)
    names = {parent_field: model.objects.create(**fields)}
    if model is Creator:
        Script.objects.get_or_create(
          id=Script.LATIN_PK, defaults={
            'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
        # a type of name that both lookups of creator names list
        names['type'] = NameType.objects.get_or_create(
          id=5, defaults={'type': 'Test type'})[0]
    return name_model.objects.create(name=name, sort_name=sort_name,
                                     deleted=deleted, **names)


def _listed(client, picker, text, **forward):
    """Return the ids a lookup lists for a text, in order, on all pages.

    ``forward`` holds the values of the other fields of the form.
    """
    listed, page, more = [], 1, True
    while more:
        response = client.get(reverse(picker), {
          'q': text, 'page': page, 'forward': json.dumps(forward)})
        assert response.status_code == 200
        data = response.json()
        listed += [int(result['id']) for result in data['results']]
        more = data['pagination']['more']
        page += 1
    return listed


def _ids(*records):
    """Return the ids of the records."""
    return [record.id for record in records]


@every_lookup
def test_words_of_name_and_disambiguation_find_the_record(picker_client,
                                                          picker):
    """New: each word may be in the name or in the disambiguation.

    The order of the words and their number (six here) do not matter.
    One word that is in neither leaves the record out, and a deleted
    record is never listed.
    """
    alex = _record(picker, 'Alex Arnold', 'Nathan Never')
    _record(picker, 'Alex Arnold', 'Nathan Never', deleted=True)
    _record(picker, 'Alex Brown', 'Zagor')
    _record(picker, 'Branko', 'Nathan Never')
    six = _record(picker, 'Alpha Bravo Charlie', 'Delta Echo Foxtrot')
    _record(picker, 'Alpha Bravo Charlie', 'Delta Echo')
    expected = {
      'Alex Nathan': _ids(alex),
      'never  arnold': _ids(alex),
      'Foxtrot alpha echo bravo delta charlie': _ids(six),
    }

    listed = {text: _listed(picker_client, picker, text)
              for text in expected}

    assert listed == expected


@every_lookup
def test_words_of_the_disambiguation_only_add_nothing(picker_client, picker):
    """New: one word at least is in the name, or the record stays out.

    "Nathan Never" adds "Ann Never [Nathan Never]" after the record whose
    name holds the text, and does not add "Branko [Nathan Never]".
    """
    ann = _record(picker, 'Ann Never', 'Nathan Never')
    _record(picker, 'Branko', 'Nathan Never')
    story = _record(picker, 'The Nathan Never Story')
    expected = {'Nathan Never': _ids(story, ann),
                'Never Nathan': _ids(story, ann)}

    listed = {text: _listed(picker_client, picker, text)
              for text in expected}

    assert listed == expected


@every_lookup
def test_text_of_one_word_or_none_lists_what_it_did(picker_client, picker):
    """As today: without two different words the disambiguation is not read.

    A word typed twice counts once, signs alone are no word, a text
    wholly in quotes is one phrase, and a number is a word like others.
    """
    storm = _record(picker, 'Storm', '99616000')
    logan = _record(picker, 'Logan', 'Marvel')
    boy = _record(picker, 'Marvel Boy', 'Marvel')
    captain = _record(picker, 'Captain Marvel')
    earth = _record(picker, 'Earth 99616000')
    made = _ids(storm, logan, boy, captain, earth)
    expected = {
      '': _ids(captain, earth, logan, boy, storm),
      'marvel': _ids(captain, boy),
      '99616000': _ids(earth),
      'Marvel marvel': [],
      'marvel m\u00e1rvel': [],
      'marvel ?': [],
      'marvel /': [],
      '"Logan Marvel"': [],
      '[?]': [],
      '   ': [],
    }

    listed = {text: [pk for pk in _listed(picker_client, picker, text)
                     if pk in made]
              for text in expected}

    assert listed == expected


@own_and_parent
@pytest.mark.parametrize('text, found, missed', [
  ('art king', ('Art Lane', 'King Features'), ('Martha', 'King Features')),
  ('art king', ('Art Lane', 'King Features'), ('Art Wood', 'Viking Press')),
  ('man marvel', ('Spider-Man', 'Marvel'), ('Superhuman', 'Marvel')),
  ('king hero', ('King Arthur', 'Hero Tales'), ('Viking', 'King Hero')),
  ('spider-man marvel', ('Spider-Man', 'Marvel'), ('Man Spider', 'Marvel')),
  ('rozsomak pecs', ('Rozsom\u00e1k', 'P\u00e9cs Press'),
   ('Rozsom\u00e1k', 'Paris Press')),
  ('ROZSOM\u00c1K P\u00c9CS', ('Rozsomak', 'Pecs Press'),
   ('Rozsomak', 'Paris Press')),
  ('% blue', ('Test % Hero', 'Blue Group'), ('Test Hero', 'Blue Group')),
  ('_ blue', ('Test _ Hero', 'Blue Group'), ('Test Hero', 'Blue Group')),
  ('logan/marvel', ('Logan', 'Marvel'), ('Logan', 'Zagor')),
  ('"Logan": {Marvel};', ('Logan', 'Marvel'), ('Logan', 'Zagor')),
  ("[Logan]? ('Marvel')!,", ('Logan', 'Marvel'), ('Logan', 'Zagor')),
], ids=['inside a word of the name', 'inside a word of the disambiguation',
        'after a hyphen', 'one word starts a word of the name',
        'hyphen kept in the word', 'accents in the record',
        'accents in the text', 'percent sign', 'underscore', 'slash',
        'signs dropped', 'more signs dropped'])
def test_how_a_text_is_read(picker_client, picker, text, found, missed):
    """New: a word counts where a word starts, and signs are no wildcard.

    Accents and capitals do not count, words are split at spaces and at
    slashes, and signs at the ends of a word are dropped.
    """
    _record(picker, *missed)
    record = _record(picker, *found)

    assert _listed(picker_client, picker, text) == _ids(record)


@own_and_parent
@pytest.mark.parametrize('sign', [
  ' ', '-', "'", '.', '[', '/', '(', '"', ':', ',', '!', '\u2013', '\u2014',
  '\u2015', '\u2018', '\u2019', '\u201c', '\u3001', '\u30fb'])
def test_a_word_starts_after_each_sign(picker_client, picker, sign):
    """New: a word starts after each of the signs, in both fields.

    The codes are the dashes, the curved quotes and the Japanese comma
    and dot: "Greg O\u2019Driscoll", "Re:Aincrad" and "!mpact" are real.
    A word that holds the text further inside does not count, also in a
    name that has the sign.
    """
    in_name = _record(picker, f'Old{sign}Hero', 'Version One', 'A')
    in_disambiguation = _record(picker, 'Hero', f'Earth{sign}Version', 'B')
    _record(picker, f'Old{sign}Superhero', 'Version One', 'C')
    _record(picker, 'Hero', f'Earth{sign}Conversion', 'D')

    assert _listed(picker_client, picker, 'hero version') == _ids(
      in_name, in_disambiguation)


@every_lookup
def test_order_over_two_pages(picker_client, picker):
    """New: the added rows come last, and each row is listed once.

    First the names equal to the text, then those that hold it, those
    with all its words apart, and the others.  In each part the order of
    the list as before, by sort name, then the older record.  The sort
    names here run against the parts, so they cannot give this order.
    """
    parts = [('Hero', 'Test', 'B'), ('Test', 'Hero Zone', 'A'),
             ('Hero of Test', '', 'C'), ('My Test Hero', '', 'D'),
             ('Test Hero', '', 'E')]
    made = {sort_name: _ids(*[_record(picker, name, disambiguation,
                                      sort_name) for _ in range(3)])
            for name, disambiguation, sort_name in parts}

    assert _listed(picker_client, picker, 'Test Hero') == (
      made['E'] + made['D'] + made['C'] + made['A'] + made['B'])


@every_lookup
def test_number_that_is_an_id_and_in_names(picker_client, picker):
    """New order, rows as today: the id, the equal name, the other names.

    A record with the number only in its disambiguation is not listed.
    """
    chosen = _record(picker, 'Hero', '', 'Z')
    number = str(chosen.id)
    zone = _record(picker, f'Zone {number}', '', 'X')
    area = _record(picker, f'Area {number}', '', 'W')
    equal = _record(picker, number, '', 'Y')
    _record(picker, 'Storm', number, 'V')

    assert _listed(picker_client, picker, number) == _ids(
      chosen, equal, area, zone)


@every_lookup
def test_bracket_asks_for_the_start_of_the_disambiguation(picker_client,
                                                          picker):
    """As today in five lookups, new in the other five.

    New in the lookups of creators, characters, groups, group names and
    creator names for relations.  After "<space>[" the text is the start
    of the disambiguation; the rule of the separate words adds nothing.
    """
    alex = _record(picker, 'Alex', 'The Walking Dead')
    old = _record(picker, 'Old Alex', 'The Walking Dead')
    branko = _record(picker, 'Branko', 'The Walking Dead')
    _record(picker, 'Alex Stone', 'Not The Walking Dead')
    expected = {'Alex [The Walking Dead]': _ids(alex, old),
                'Alex [The': _ids(alex, old),
                ' [The Walk': _ids(alex, branko, old)}

    listed = {text: _listed(picker_client, picker, text)
              for text in expected}

    assert listed == expected


@every_lookup
def test_bracket_closed_before_the_disambiguation(picker_client, picker):
    """New: only a "]" after the "<space>[" ends the asked disambiguation.

    With the "]" of the name as the end, nothing was asked and each
    "Foo] Bar" was listed.  Nothing after the "<space>[" lists them all.
    Without a "]" the whole rest is asked: "Baz" does not find "Bat".
    """
    bat = _record(picker, 'Foo] Bar', 'Bat')
    baz = _record(picker, 'Foo] Bar', 'Baz Zone')
    zagor = _record(picker, 'Foo] Bar', 'Zagor')
    expected = {'Foo] Bar [Baz': _ids(baz),
                'Foo] Bar [Baz]': _ids(baz),
                'Foo] Bar [Baz] [Zagor]': _ids(baz),
                'Foo] Bar [': _ids(bat, baz, zagor),
                'Foo] Bar []': _ids(bat, baz, zagor)}

    listed = {text: _listed(picker_client, picker, text)
              for text in expected}

    assert listed == expected


@pytest.mark.parametrize('picker, forward, outside', [
  ('character_autocomplete', {'language': 'zz'}, {'language': 'zy'}),
  ('group_autocomplete', {'language': 'zz'}, {'language': 'zy'}),
  ('feature_autocomplete', {'language': 'zz'}, {'language': 'zy'}),
  ('character_name_autocomplete', {'language_code': 'zz'},
   {'language': 'zy'}),
  ('group_name_autocomplete', {'language_code': 'zz'}, {'language': 'zy'}),
  ('feature_name_autocomplete', {'language_code': 'zz'}, {'language': 'zy'}),
  ('story_arc_autocomplete', {'language_code': 'zz'}, {'language': 'zy'}),
  ('feature_autocomplete', {'type': STORY_TYPES['comic story']},
   {'feature_type': LETTERS_PAGE_FEATURE}),
  ('feature_name_autocomplete', {'type': STORY_TYPES['comic story']},
   {'feature_type': LETTERS_PAGE_FEATURE}),
  ('creator_name_autocomplete', {'year': '1950'}, {'birth_year': '1960'}),
])
def test_added_rows_respect_the_form(picker_client, picker, forward,
                                     outside):
    """New: an added row passes the language, type and year of the form."""
    _record(picker, 'Alex Arnold', 'Nathan Never', **outside)
    inside = _record(picker, 'Alex Arnold', 'Nathan Never')

    assert _listed(picker_client, picker, 'Alex Nathan',
                   **forward) == _ids(inside)


@pytest.mark.parametrize('picker, field', [
  ('character_name_autocomplete', 'current_character_id'),
  ('creator_name_4_relation_autocomplete', 'from_creator'),
])
def test_added_rows_are_of_the_chosen_record(picker_client, picker, field):
    """New: with a chosen character or creator only its names are added."""
    _record(picker, 'Alex Arnold', 'Nathan Never')
    chosen = _record(picker, 'Alex Arnold', 'Nathan Never')

    assert _listed(picker_client, picker, 'Alex Nathan',
                   **{field: chosen.id}) == _ids(chosen)


def _join(character_name, group_name):
    """Make the character of a name a member of the group of a name."""
    GroupMembership.objects.create(
      character=character_name.character, group=group_name.group, notes='',
      membership_type=GroupMembershipType.objects.get_or_create(
        id=1, defaults={'type': 'member', 'reverse_type': 'has member'})[0])


def test_character_of_two_chosen_groups_is_added_once(picker_client):
    """New: a character in both chosen groups is one row, others are none."""
    picker = 'character_name_autocomplete'
    _record(picker, 'Alex Arnold', 'Nathan Never')
    member = _record(picker, 'Alex Arnold', 'Nathan Never')
    groups = [_record('group_name_autocomplete', name)
              for name in ('Test Group', 'Test Team')]
    for group in groups:
        _join(member, group)

    assert _listed(picker_client, picker, 'Alex Nathan',
                   group_name=_ids(*groups)) == _ids(member)


@pytest.mark.parametrize('picker, listed_id', [
  ('group_autocomplete', 'group_id'), ('group_name_autocomplete', 'id')])
def test_group_of_the_chosen_character_is_added_once(picker_client, picker,
                                                     listed_id):
    """New: a group that the character joined twice is one row."""
    character = _record('character_name_autocomplete', 'Test Hero')
    _record('group_name_autocomplete', 'Alpha Team', 'Nathan Never')
    joined = _record('group_name_autocomplete', 'Alpha Team', 'Nathan Never')
    _join(character, joined)
    _join(character, joined)

    assert _listed(picker_client, picker, 'Alpha Nathan',
                   character_name=character.id) == [
      getattr(joined, listed_id)]


def _school(name):
    """Create a school."""
    return School.objects.create(school_name=name)


def _publisher(name):
    """Create a publisher."""
    country = Country.objects.get_or_create(
      code='zz', defaults={'name': 'Test country'})[0]
    return Publisher.objects.create(name=name, sort_name=name,
                                    year_began=2000, country=country)


def _signature(name):
    """Create a signature of a creator with a disambiguation."""
    return CreatorSignature.objects.create(
      name=name, notes='',
      creator=_record('creator_autocomplete', name, 'Nathan Never'))


def _logo(name):
    """Create a logo of a feature with a disambiguation."""
    logo = FeatureLogo.objects.create(name=name, sort_name=name, notes='')
    logo.feature_name.add(
      _record('feature_name_autocomplete', name, 'Nathan Never'))
    return logo


@pytest.mark.parametrize('picker, make', [
  ('school_autocomplete', _school),
  ('publisher_autocomplete', _publisher),
  ('creator_signature_autocomplete', _signature),
  ('feature_logo_autocomplete', _logo),
])
def test_lookups_without_a_disambiguation_are_unchanged(picker_client,
                                                        picker, make):
    """As today: the whole text is in the name, or it is the id.

    Signatures and logos have no disambiguation of their own, and that
    of their creator or feature is not read.
    """
    hero = make('Test Hero')
    mine = make('My Test Hero')
    make('Hero of Test')
    expected = {'Test Her': _ids(mine, hero), 'Hero Test': [],
                'Hero Nathan': [], str(hero.id): _ids(hero)}

    listed = {text: _listed(picker_client, picker, text)
              for text in expected}

    assert listed == expected
    # the name equal to the text comes before the names that contain it
    assert _listed(picker_client, picker, 'Test Hero') == _ids(hero, mine)


def test_moving_text_features_to_links_is_unchanged():
    """As today: the automatic move links no feature by the new rule.

    Nobody chooses there: "Joker Batman" and the number of a record stay
    as text, while the name alone still becomes a link.
    """
    joker = _record('feature_name_autocomplete', 'Joker', 'Batman')
    publisher = _publisher('Test publisher')
    series = Series.objects.create(
      name='Test series', sort_name='Test series', publisher=publisher,
      country=publisher.country, language=_language('zz'), year_began=2000)
    story_type = StoryType.objects.get_or_create(
      name='comic story', defaults={'id': STORY_TYPES['comic story'],
                                    'sort_code': 99070})[0]
    revision = StoryRevision.objects.create(
      changeset=Changeset.objects.create(
        indexer=User.objects.create_user('test_indexer'),
        state=states.OPEN, change_type=CTYPES['issue']),
      issue=Issue.objects.create(series=series, number='1', sort_code=1),
      type=story_type, sequence_number=0,
      feature=f'Joker Batman; {joker.id}; Joker')

    revision.migrate_feature()

    assert revision.feature == f'Joker Batman; {joker.id}'
    assert _ids(*revision.feature_name.all()) == _ids(joker)


@every_lookup
def test_number_of_queries_does_not_grow_with_the_rows(picker_client,
                                                       picker):
    """New rows, constant queries: 50 rows are searched as 5 are.

    Counted are the queries that search the text; the labels of the at
    most ten rows of a page read their own records, as before.
    """
    shown, searches = [], []
    for more_rows in (5, 45):
        for _ in range(more_rows):
            _record(picker, 'Hero', 'Test')
        with CaptureQueriesContext(connection) as queries:
            data = picker_client.get(reverse(picker),
                                     {'q': 'Test Hero'}).json()
        shown.append(len(data['results']))
        searches.append(sum(' LIKE ' in query['sql'] for query in queries))

    assert shown == [5, 10]
    assert searches[0] == searches[1] > 0
