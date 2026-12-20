# -*- coding: utf-8 -*-
"""
The Character List of a feature (/feature/<id>/characters/) has a stable
order: its paginator gets an ordered list, so Django gives no
UnorderedObjectListWarning, and in every sorting the characters that are
equal in all the sort columns are listed by id, so each character shows
on exactly one page.
"""
import warnings

import pytest
from django.core.paginator import UnorderedObjectListWarning
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.gcd.models.character import Character, CharacterNameDetail
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
from apps.gcd.models.story import StoryCharacter
from apps.stddata.models import Country, Language

# more equal characters than the 100 rows of a page, so the list has two
TWINS = 101
SORTS = ['', 'name', '-name', 'year_first_published',
         '-year_first_published', 'first_appearance', '-first_appearance',
         'issue_count', '-issue_count']


def _character(name, language, story):
    """Create a character with its official name appearing in story."""
    character = Character.objects.create(name=name, sort_name=name,
                                         language=language)
    name_detail = CharacterNameDetail.objects.create(
        name=name, sort_name=name, character=character,
        is_official_name=True)
    StoryCharacter.objects.create(character=name_detail, story=story)
    return character


@pytest.fixture
def feature_list(db):
    """
    A feature with one comic story, in which appear TWINS characters
    equal in name, language and year, a character whose name sorts before
    them and one whose name sorts after them. Return the feature, the ids
    of the equal characters, and the first and last character by name.
    """
    language = Language.objects.get_or_create(
        code='en', defaults={'name': 'English'})[0]
    country = Country.objects.create(code='fco', name='Country Order')
    publisher = Publisher.objects.create(name='Publisher Order',
                                         country=country, year_began=1950)
    series = Series.objects.create(
        name='Series Order', sort_name='Series Order', year_began=1950,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    issue = Issue.objects.create(number='1', series=series, sort_code=0,
                                 publication_date='1950',
                                 key_date='1950-01-00')
    story = Story.objects.create(
        issue=issue, sequence_number=0, title='Story Order',
        type=StoryType.objects.get(name='comic story'))
    feature = Feature.objects.create(
        name='Feature Order', sort_name='Feature Order', genre='',
        notes='', language=language,
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'Feature'})[0])
    story.feature_name.add(FeatureNameDetail.objects.create(
        feature=feature, name=feature.name, sort_name=feature.name,
        is_official_name=True))
    first = _character('Character Aardvark', language, story)
    twins = [_character('Character Twin', language, story).id
             for _ in range(TWINS)]
    last = _character('Character Zebra', language, story)
    return {'feature': feature, 'twins': twins, 'first': first,
            'last': last}


def _page(client, feature, sort, page):
    """
    Return the response of a page of the Character List of the feature
    in the given sorting, and the warnings it gave.
    """
    data = {'page': page}
    if sort:
        data['sort'] = sort
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        response = client.get(reverse('feature_characters',
                                      kwargs={'feature_id': feature.id}),
                              data)
    assert response.status_code == 200
    return response, caught


def _rows(response):
    """Return the ids of the characters of the shown page, in order."""
    return [row.record.id for row in response.context['table'].paginated_rows]


def test_feature_characters_gives_no_unordered_warning(client,
                                                       feature_list):
    """
    The paginator of the page gets an ordered list: Django gives no
    UnorderedObjectListWarning.
    """
    _, caught = _page(client, feature_list['feature'], '', 1)

    assert not [w for w in caught
                if issubclass(w.category, UnorderedObjectListWarning)]


@pytest.mark.parametrize('sort', SORTS)
def test_feature_characters_pages_do_not_overlap(client, feature_list,
                                                 sort):
    """
    In each sorting the two pages together list each character once, and
    the equal characters follow each other by id.
    """
    feature = feature_list['feature']
    rows = (_rows(_page(client, feature, sort, 1)[0])
            + _rows(_page(client, feature, sort, 2)[0]))
    twins = feature_list['twins']

    assert sorted(rows) == sorted(twins + [feature_list['first'].id,
                                           feature_list['last'].id])
    assert [row for row in rows if row in twins] == twins


@pytest.mark.parametrize('sort', ['', 'name'])
def test_feature_characters_keep_the_name_order(client, feature_list,
                                                sort):
    """
    Sorted by name, the character whose name sorts first opens the first
    page and the one whose name sorts last closes the second page.
    """
    feature = feature_list['feature']

    assert _rows(_page(client, feature, sort, 1)[0])[0] == \
        feature_list['first'].id
    assert _rows(_page(client, feature, sort, 2)[0])[-1] == \
        feature_list['last'].id
