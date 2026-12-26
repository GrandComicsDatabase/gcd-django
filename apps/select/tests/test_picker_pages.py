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

from apps.gcd.models import (Character, Creator, Feature, FeatureType,
                             NameType, Publisher)
from apps.stddata.models import Country, Date, Language, Script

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


def _name_page(client, model='character', **params):
    """Fetch a name picker's results without counting all matches."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse(f'{model}_name_autocomplete'), params)
    assert response.status_code == 200
    statements = [q['sql'].upper() for q in queries
                  if f'gcd_{model}_name_detail' in q['sql']]
    assert not any('COUNT(' in sql for sql in statements)
    # Avoid replacing the count with a read of the entire result set.
    assert any('LIMIT 11' in sql for sql in statements)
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


@pytest.mark.parametrize('page', [0, -1, 2, 'invalid', 10**30])
def test_invalid_character_name_page(picker_client, page):
    """An invalid page or a page beyond the results is still a 404."""
    response = picker_client.get(reverse('character_name_autocomplete'),
                                 {'q': NAME, 'page': page})
    assert response.status_code == 404


@pytest.fixture
def artist():
    """A creator whose names can be used in credits."""
    Script.objects.get_or_create(
      id=Script.LATIN_PK, defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                                    'name': 'Latin'})
    return Creator.objects.create(gcd_official_name='Test Artist',
                                  birth_date=Date.objects.create(year='1940'))


@pytest.mark.parametrize('size', [0, 10, 11, 20, 21])
def test_creator_name_pages(picker_client, artist, size):
    """Keep tied aliases in order and offer another page only if needed."""
    names = [artist.creator_names.create(name=f'Alias {i}', sort_name='Alias')
             for i in range(size)]
    for start in range(0, max(1, size), 10):
        data = _name_page(picker_client, 'creator', q='Ali',
                          page=start // 10 + 1)
        assert data['pagination']['more'] == (size > start + 10)
        assert data['results'] == [
          {'id': str(n.pk), 'text': str(n), 'selected_text': str(n)}
          for n in names[start:start + 10]]


def test_creator_name_open_and_last_page(picker_client, artist):
    """Opening a Story credit honors year, deleted and excluded names."""
    for type_id in (3, 4):
        name_type, _ = NameType.objects.get_or_create(
          pk=type_id, defaults={'type': f'Excluded {type_id}'})
        artist.creator_names.create(name='Excluded', type=name_type)
    artist.creator_names.create(name='Deleted', deleted=True)
    later = Creator.objects.create(gcd_official_name='Later',
                                   birth_date=Date.objects.create(year='1941'))
    later.creator_names.create(name='Later')
    unknown = Creator.objects.create(gcd_official_name='Unknown',
                                     birth_date=Date.objects.create(year='?'))
    alias = unknown.creator_names.create(name='Unknown', sort_name='Unknown')
    names = [artist.creator_names.create(name=f'Alias {i}', sort_name='Alias')
             for i in range(10)]
    params = {'forward': json.dumps({'year': '1940'})}
    first = _name_page(picker_client, 'creator', **params)
    assert first['pagination']['more']
    assert [r['id'] for r in first['results']] == [str(n.pk) for n in names]
    last = _name_page(picker_client, 'creator', page=2, **params)
    assert not last['pagination']['more']
    assert [r['id'] for r in last['results']] == [str(alias.pk)]
    assert picker_client.get(reverse('creator_name_autocomplete'),
                             dict(params, page='last')).json() == last


def test_creator_name_exact_and_partial_matches(picker_client, artist):
    """An exact match also includes longer names, without duplicates."""
    exact = artist.creator_names.create(name='Test Artist',
                                        is_official_name=True)
    alias = artist.creator_names.create(name='Test Artist Jr.')
    data = _name_page(picker_client, 'creator', q='Test Artist')
    assert sorted(int(r['id']) for r in data['results']) == [
      exact.pk, alias.pk]
    assert not data['pagination']['more']


@pytest.mark.parametrize('page', [0, -1, 2, 'invalid', 10**30])
def test_invalid_creator_name_page(picker_client, page):
    """Reject invalid page numbers and pages beyond the last match."""
    response = picker_client.get(reverse('creator_name_autocomplete'),
                                 {'q': 'No Such Artist', 'page': page})
    assert response.status_code == 404
