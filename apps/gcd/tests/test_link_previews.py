# -*- coding: utf-8 -*-
"""Tests of the title and the description for link previews."""

import pytest
from django.urls import reverse

from apps.gcd.models import (
    Character, CharacterNameDetail, Creator, CreatorNameDetail, Feature,
    FeatureNameDetail, FeatureType, Group, GroupNameDetail, Publisher,
    Series)
from apps.stddata.models import Country, Date, Language, Script


def _series(name='Test Series', **fields):
    """Return a series of Test Publisher, not saved unless asked."""
    country = Country(code='lp', name='Testland')
    data = dict(name=name, sort_name=name, year_began=1999,
                country=country, language=Language(code='lp', name='Testish'),
                publisher=Publisher(name='Test Publisher', country=country),
                is_comics_publication=True, issue_count=293)
    data.update(fields)
    return Series(**data)


@pytest.mark.parametrize(('fields', 'sentence'), (
  ({'is_current': True},
   'Comic series published in Testish (Testland) since 1999; 293 issues.'),
  ({'year_ended': 2005, 'year_ended_uncertain': True, 'issue_count': 1},
   'Comic series published in Testish (Testland) from 1999 to 2005 ?;'
   ' 1 issue.'),
  ({'is_comics_publication': False, 'year_began_uncertain': True},
   'Series published in Testish (Testland) from 1999 ?; 293 issues.'),
), ids=('current', 'ended', 'not-comics'))
def test_series_sentence(fields, sentence):
    """The sentence states language, country, years and issues."""
    assert _series(**fields).meta_description() == sentence


@pytest.mark.parametrize(('years', 'sentence'), (
  ({'year_began': 1985}, 'Publisher (Testland) from 1985.'),
  ({'year_began': 1985, 'year_ended': 2005, 'year_ended_uncertain': True},
   'Publisher (Testland) from 1985 until 2005 ?.'),
  ({}, 'Publisher (Testland).'),
), ids=('ongoing', 'ended', 'no-years'))
def test_publisher_sentence(years, sentence):
    """
    The sentence states the country and the known years. It does not say
    "comics": a publisher has no comics flag, only its series have one.
    """
    publisher = Publisher(name='Test Publisher',
                          country=Country(code='lp', name='Testland'),
                          **years)

    assert publisher.meta_description() == sentence


@pytest.fixture
def series(db):
    """A saved series whose names need escaping in an attribute."""
    country = Country.objects.create(code='lp964', name='Testland')
    language = Language.objects.create(code='lp964', name='Testish')
    publisher = Publisher.objects.create(name='Smith & "Sons"',
                                         country=country, year_began=1985)
    return Series.objects.create(
        name='Cats & "Dogs"', sort_name='Cats', year_began=1999,
        is_current=True, country=country, language=language,
        publisher=publisher, is_comics_publication=True,
        publication_dates='1999')


def _page(client, url_name, keyword, item):
    """Return the html of the detail page of `item`."""
    response = client.get(reverse(url_name, kwargs={keyword: item.id}))
    assert response.status_code == 200
    return response.content.decode()


def test_series_page_has_title_and_description(client, series):
    """The series page states both lines, with its names escaped."""
    page = _page(client, 'show_series', 'series_id', series)

    assert ('<meta property="og:title" content="Cats &amp; &quot;Dogs&quot;'
            ' (Smith &amp; &quot;Sons&quot;, 1999 series)">') in page
    assert ('<meta name="description" property="og:description"\n'
            '        content="Comic series published in Testish (Testland)'
            ' since 1999; 0 issues.">') in page
    assert '"Dogs"' not in page.split('</head>')[0]


def test_publisher_page_has_title_and_description(client, series):
    """The publisher page states both lines, with its name escaped."""
    page = _page(client, 'show_publisher', 'publisher_id', series.publisher)

    assert ('<meta property="og:title"'
            ' content="Smith &amp; &quot;Sons&quot;">') in page
    assert ('<meta name="description" property="og:description"\n'
            '        content="Publisher (Testland) from 1985.">'
            ) in page
    assert '"Sons"' not in page.split('</head>')[0]


@pytest.mark.parametrize(('fields', 'sentence'), (
  ({'birth_date': Date(year='1950'),
    'birth_country': Country(code='lp', name='Testland')},
   'Creator (Testland), born 1950.'),
  ({'birth_date': Date(year='1950', year_uncertain=True),
    'death_date': Date(year='2010'),
    'birth_country': Country(code='lp', name='Testland'),
    'birth_country_uncertain': True},
   'Creator (Testland?), born 1950?, died 2010.'),
  ({'birth_date': Date(year='19??', year_uncertain=True)},
   'Creator, born 19??.'),
  ({'birth_date': Date(), 'death_date': Date()}, 'Creator.'),
), ids=('born', 'died', 'partial-year', 'nothing-known'))
def test_creator_sentence(fields, sentence):
    """
    The sentence states the country of birth and the known years.
    It does not say comics: the record has no comics flag, only a
    series has one.
    """
    creator = Creator(gcd_official_name='Some Creator', **fields)

    assert creator.meta_description() == sentence


@pytest.mark.parametrize(('model', 'fields', 'sentence'), (
  (Character, {'year_first_published': 1939},
   'Character in Testish, first published in 1939.'),
  (Character, {'year_first_published': 1939,
               'year_first_published_uncertain': True},
   'Character in Testish, first published in 1939?.'),
  (Group, {}, 'Group of characters in Testish.'),
), ids=('character', 'uncertain-year', 'group-no-year'))
def test_character_and_group_sentence(model, fields, sentence):
    """
    The sentence states the kind, the language and the first year.
    It does not say comics: the record has no comics flag, only a
    series has one.
    """
    record = model(name='Test Name', language=Language(code='lp',
                                                       name='Testish'),
                   **fields)

    assert record.meta_description() == sentence


@pytest.mark.parametrize(('fields', 'sentence'), (
  ({'feature_type': FeatureType(id=1, name='story'),
    'year_first_published': 1950},
   'Feature in Testish, first published in 1950.'),
  ({'feature_type': FeatureType(id=2, name='letter column')},
   'Feature (letter column) in Testish.'),
), ids=('story', 'letter-column'))
def test_feature_sentence(fields, sentence):
    """
    The sentence states the type other than story, language and year.
    It does not say comics: the record has no comics flag, only a
    series has one.
    """
    feature = Feature(name='Test Feature',
                      language=Language(code='lp', name='Testish'), **fields)

    assert feature.meta_description() == sentence


@pytest.fixture
def records(db):
    """A saved creator, character, group and feature, named for escaping."""
    name = 'Cats & "Dogs"'
    country = Country.objects.create(code='lp964', name='Testland')
    language = Language.objects.create(code='lp964', name='Testish')
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn', 'name': 'Latin',
                                      'number': Script.LATIN_PK})[0]
    creator = Creator.objects.create(
        gcd_official_name=name, sort_name='Cats', birth_country=country,
        birth_date=Date.objects.create(year='1950'),
        death_date=Date.objects.create())
    CreatorNameDetail.objects.create(name=name, creator=creator,
                                     is_official_name=True, in_script=script)
    character = Character.objects.create(
        name=name, sort_name='Cats', disambiguation='Test',
        year_first_published=1999, language=language)
    CharacterNameDetail.objects.create(character=character, name=name,
                                       is_official_name=True)
    group = Group.objects.create(name=name, sort_name='Cats',
                                 language=language)
    GroupNameDetail.objects.create(group=group, name=name,
                                   is_official_name=True)
    feature = Feature.objects.create(
        name=name, sort_name='Cats', genre='', language=language,
        feature_type=FeatureType.objects.get_or_create(
          id=1, defaults={'name': 'story'})[0])
    FeatureNameDetail.objects.create(feature=feature, name=name,
                                     sort_name='Cats', is_official_name=True)
    return {'creator': creator, 'character': character, 'group': group,
            'feature': feature}


@pytest.mark.parametrize(('kind', 'title', 'sentence'), (
  ('creator', 'Cats &amp; &quot;Dogs&quot; (b. 1950)',
   'Creator (Testland), born 1950.'),
  ('character', 'Cats &amp; &quot;Dogs&quot; [Test] (Testish)',
   'Character in Testish, first published in 1999.'),
  ('group', 'Cats &amp; &quot;Dogs&quot; (Testish)',
   'Group of characters in Testish.'),
  ('feature', 'Cats &amp; &quot;Dogs&quot; (Testish)',
   'Feature in Testish.'),
), ids=('creator', 'character', 'group', 'feature'))
def test_page_has_title_and_description(client, records, kind, title,
                                        sentence):
    """
    The detail page states both lines, with its names escaped.
    It does not say comics: the record has no comics flag, only a
    series has one.
    """
    page = _page(client, 'show_%s' % kind, '%s_id' % kind, records[kind])
    head = ' '.join(page.split('</head>')[0].split())

    assert '<meta property="og:title" content="%s">' % title in head
    assert ('<meta name="description" property="og:description"'
            ' content="%s">' % sentence) in head
    assert '"Dogs"' not in head
