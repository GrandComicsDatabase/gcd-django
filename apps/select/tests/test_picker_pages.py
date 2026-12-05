"""Each entry of a picker is on one of its pages, and on one only.

A picker lists ten entries and reads the next ten when its list is
scrolled to the end.  Each ten are a query of their own, with LIMIT and
OFFSET, so the order of the list must leave no two entries tied: the
database may return tied entries in another order on each query, and
then one of them is listed twice and another never.
"""
import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Character, Feature, FeatureType, Publisher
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
