"""Each entry of a picker is on one of its pages, and on one only.

A picker lists ten entries and reads the next ten when its list is
scrolled to the end.  Each ten are a query of their own, with LIMIT and
OFFSET, so the order of the list must leave no two entries tied: the
database may return tied entries in another order on each query, and
then one of them is listed twice and another never.
"""
import json

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, Feature, FeatureType, Publisher,
                             Universe)
from apps.stddata.models import Country, Language

NAME = 'Test Hero'
LONGER_NAME = 'Test Hero Squad'
COUNT = 45  # entries of one year, five pages of the list

pytestmark = pytest.mark.django_db


@pytest.fixture
def picker_client(client):
    """Return a client signed in as a user: the pickers ask for a login."""
    client.force_login(User.objects.create_user('picker_user'))
    return client


@pytest.fixture
def language():
    """Return the language of the test entries."""
    return Language.objects.get_or_create(
      code='zz', defaults={'name': 'Test language'})[0]


def _names():
    """Return the names of the entries: most are NAME, some hold it."""
    return [LONGER_NAME if number % 9 == 0 else NAME
            for number in range(COUNT)]


def _character(language, name=NAME, disambiguation=''):
    """Create a character with the fields that order the picker's list."""
    return Character.objects.create(
      name=name, sort_name=name, disambiguation=disambiguation,
      description='', notes='', year_first_published=2000,
      language=language)


def _characters(language):
    """Create the characters of the names and return their ids."""
    return [_character(language, name).id for name in _names()]


def _features(language):
    """Create the features of the names and return their ids."""
    feature_type = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'feature'})[0]
    return [Feature.objects.create(
              name=name, sort_name=name, genre='', description='', notes='',
              year_first_published=2000, language=language,
              feature_type=feature_type).id
            for name in _names()]


def _publishers(language):
    """Create the publishers of the names and return their ids."""
    country = Country.objects.get_or_create(
      code='zz', defaults={'name': 'Test country'})[0]
    return [Publisher.objects.create(name=name, year_began=2000,
                                     country=country).id
            for name in _names()]


def _listed(client, picker, text):
    """Return the ids that a picker lists for a text, over all its pages."""
    listed, page, more = [], 1, True
    while more:
        data = client.get(reverse(picker), {'q': text, 'page': page}).json()
        listed += [int(result['id']) for result in data['results']]
        more = data['pagination']['more']
        page += 1
    return listed


@pytest.mark.parametrize('picker, text, make', [
  ('character_autocomplete', NAME, _characters),
  ('feature_autocomplete', 'Test Her', _features),
  ('publisher_autocomplete', '', _publishers),
], ids=['whole name', 'part of a name', 'no text'])
def test_picker_lists_each_entry_once(picker_client, language, picker,
                                      text, make):
    """Five pages of entries that tie in the order lose none of them."""
    made = make(language)

    listed = [pk for pk in _listed(picker_client, picker, text)
              if pk in made]

    assert sorted(listed) == sorted(made)


def test_characters_of_a_name_and_year_follow_their_disambiguation(
        picker_client, language):
    """Characters that tie in name and year come by disambiguation, then id.

    Two of them tie in the disambiguation too, as the same character in
    two languages does: the older record comes first.
    """
    last = _character(language, disambiguation='Version C')
    first = _character(language, disambiguation='Version A')
    second = _character(language, disambiguation='Version A')
    middle = _character(language, disambiguation='Version B')

    listed = _listed(picker_client, 'character_autocomplete', NAME)

    assert listed == [first.id, second.id, middle.id, last.id]


@pytest.mark.parametrize('text, page, forward, expected, more', [
  (NAME, 1, {}, range(10), True),
  (NAME, 2, {}, [10, 11], False),
  ('Test Her', 1, {'language': 'zz'}, range(0, 12, 2), False),
  (NAME, 1, {'language_code': 'zz', 'relation_type': '1'},
   range(1, 12, 2), False),
  ('Unknown hero', 1, {}, [], False),
])
def test_character_picker_labels(picker_client, language, text, page, forward,
                                 expected, more):
    """Only the visible characters need their languages and universes."""
    other = Language.objects.get_or_create(
      code='it', defaults={'name': 'Italian'})[0]
    worlds = [Universe.objects.create(name='Earth', designation='One'),
              Universe.objects.create(name='Earth', designation='Two'), None]
    heroes = [Character.objects.create(
      name=NAME, sort_name=NAME, year_first_published=1960 + i,
      disambiguation=f'Version {i}', language=other if i % 2 else language,
      universe=worlds[i % 3] if i < 10 else None) for i in range(12)]

    with CaptureQueriesContext(connection) as queries:
        response = picker_client.get(reverse('character_autocomplete'), {
          'q': text, 'page': page, 'forward': json.dumps(forward)})

    listed = [heroes[i] for i in expected]
    data = response.json()
    assert data['results'] == [
      {'id': str(c.pk), 'text': str(c), 'selected_text': str(c)}
      for c in listed]
    assert data['pagination']['more'] == more
    for model, needed in [(Language, bool(listed)),
                          (Universe, any(c.universe_id for c in listed))]:
        table = connection.ops.quote_name(model._meta.db_table)
        reads = [q for q in queries if f'FROM {table}' in q['sql']]
        assert len(reads) == int(needed)


@pytest.mark.parametrize('text', ['', 'Test Her', NAME])
@pytest.mark.parametrize('size', [0, 10, 11, 20, 21])
def test_character_pages(picker_client, language, size, text):
    """Look one character ahead without counting or skipping tied names."""
    heroes = [_character(language, NAME if i < 10 else LONGER_NAME)
              for i in range(size)]
    url = reverse('character_autocomplete')
    params = {'q': text, 'forward': json.dumps({'language': language.code})}
    table = connection.ops.quote_name(Character._meta.db_table)

    for start in range(0, max(1, size), 10):
        page = start // 10 + 1
        with CaptureQueriesContext(connection) as queries:
            data = picker_client.get(url, dict(params, page=page)).json()
        statements = [q['sql'] for q in queries if f'FROM {table}' in q['sql']]
        assert not any('COUNT(' in sql.upper() for sql in statements)
        # The exact-name probe precedes the page query for typed searches.
        limit = connection.ops.limit_offset_sql(start, start + 11)
        assert statements[-1].endswith(limit)
        assert data['pagination']['more'] == (size > start + 10)
        assert [r['id'] for r in data['results']] == [
          str(c.pk) for c in heroes[start:start + 10]]

    assert picker_client.get(url, dict(params, page='last')).json() == data


def _name_page(client, **params):
    """Fetch the Story picker's results without counting all matches."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('character_name_autocomplete'), params)
    assert response.status_code == 200
    assert not [q['sql'] for q in queries
                if 'gcd_character_name_detail' in q['sql']
                and 'COUNT(' in q['sql'].upper()]
    return response.json()


@pytest.mark.parametrize('text', [NAME, 'Test Her'])
@pytest.mark.parametrize('size', [0, 10, 11, 20, 21])
def test_character_name_pages(picker_client, language, size, text):
    """Keep the extra match for the next page, including tied names."""
    names = []
    for i in range(size):
        name = NAME if i < 10 else LONGER_NAME
        names.append(_character(language).character_names.create(
          name=name, sort_name=name))

    for start in range(0, max(1, size), 10):
        data = _name_page(picker_client, q=text, page=start // 10 + 1)
        assert data['pagination']['more'] == (size > start + 10)
        assert data['results'] == [
          {'id': str(n.pk), 'text': str(n), 'selected_text': str(n)}
          for n in names[start:start + 10]]


def test_character_name_open_and_last_page(picker_client, language):
    """Opening the picker respects the current character and its aliases."""
    hero = _character(language)
    names = [hero.character_names.create(name=f'Alias {i:02}',
                                         sort_name=f'Alias {i:02}')
             for i in range(11)]
    _character(language).character_names.create(name=NAME, sort_name=NAME)
    params = {'forward': json.dumps({'current_character_id': names[0].pk})}

    first = _name_page(picker_client, **params)
    assert first['pagination']['more']
    assert [r['id'] for r in first['results']] == [
      str(n.pk) for n in names[:10]]
    last = _name_page(picker_client, page=2, **params)
    assert not last['pagination']['more']
    assert [r['id'] for r in last['results']] == [str(names[-1].pk)]
    assert picker_client.get(reverse('character_name_autocomplete'),
                             dict(params, page='last')).json() == last


@pytest.mark.parametrize('picker', ['character_name_autocomplete',
                                    'character_autocomplete'])
@pytest.mark.parametrize('page', [0, -1, 2, 'invalid', 10**30])
def test_invalid_name_page(picker_client, picker, page):
    """An invalid page or a page beyond the results is still a 404."""
    response = picker_client.get(reverse(picker), {'q': NAME, 'page': page})
    assert response.status_code == 404
