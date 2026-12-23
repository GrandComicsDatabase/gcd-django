# -*- coding: utf-8 -*-
"""
The series lists of a creator (/creator/<id>/series/) and of a
character (/character/<id>/series/) read what their rows show in a
fixed number of queries.

Each row shows the publication type of its series in the Series column
and the publisher with the flag of its country in the Publisher column.
On the catalog the list of the series of creator 15220 read each of
them with one more query per row: 164 queries for 52 rows, 53 reads of
a country, 53 of a publisher and 44 of a publication type.

The tests compare a list of 2 series with a list of 3: the number of
queries must be the same, and each row shows its own values, which
come from the fixture data.
"""

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    Creator, CreatorNameDetail, CreditType, Issue, Publisher, Series, Story,
    StoryCredit, StoryType,
)
from apps.gcd.models.character import Character, CharacterNameDetail
from apps.gcd.models.series import SeriesPublicationType
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES, StoryCharacter
from apps.stddata.models import Country, Date, Language, Script

NAME = 'Series List Writer'
CHARACTER = 'Series List Hero'
# The first letters of the publication types of the series, one each.
TYPE_LETTERS = 'XYZ'


@pytest.fixture
def world(db):
    """
    A creator and a character with no series yet, and the language,
    story type and credit type of the series that add_series makes.
    """
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    language = Language.objects.get_or_create(
        code='zsl', defaults={'name': 'Testish SL'})[0]
    creator = Creator.objects.create(
        gcd_official_name=NAME, sort_name=NAME,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    name = CreatorNameDetail.objects.create(
        creator=creator, name=NAME, sort_name=NAME, is_official_name=True,
        in_script=script)
    character = Character.objects.create(
        name=CHARACTER, sort_name=CHARACTER, language=language)
    character_name = CharacterNameDetail.objects.create(
        character=character, name=CHARACTER, sort_name=CHARACTER,
        is_official_name=True)
    return {
        'creator': creator,
        'name': name,
        'character': character,
        'character_name': character_name,
        'language': language,
        'story_type': StoryType.objects.get_or_create(
            id=STORY_TYPES['comic story'],
            defaults={'name': 'comic story', 'sort_code': 1})[0],
        'credit_type': CreditType.objects.get_or_create(
            id=CREDIT_TYPES['script'],
            defaults={'name': 'script', 'sort_code': 1})[0],
    }


def add_series(world, number):
    """
    Save a series with its own publisher, publisher country and
    publication type, and an issue with a comic story that the creator
    wrote and in which the character appears. Return the texts that its
    row shows.
    """
    tag = 'q%d' % (number + 4)
    country = Country.objects.create(code=tag,
                                     name='Series List Land %d' % number)
    publisher = Publisher.objects.create(
        name='Series List Publisher %d' % number, country=country,
        year_began=1970)
    series = Series.objects.create(
        name='Series List %d' % number, sort_name='Series List %d' % number,
        year_began=1970 + number, country=country,
        language=world['language'], publisher=publisher,
        publication_type=SeriesPublicationType.objects.create(
            name='%s Series List Type' % TYPE_LETTERS[number]),
        is_comics_publication=True, has_gallery=False,
        publication_dates='1970')
    issue = Issue.objects.create(series=series, number='1', sort_code=0,
                                 key_date='1970-01-00')
    story = Story.objects.create(issue=issue, type=world['story_type'],
                                 sequence_number=0)
    StoryCredit.objects.create(creator=world['name'],
                               credit_type=world['credit_type'], story=story)
    StoryCharacter.objects.create(story=story,
                                  character=world['character_name'])
    # The Series column shows the first letter of the publication type.
    return ['Series List Publisher %d' % number,
            'Series List %d</a> [%s]' % (number, TYPE_LETTERS[number]),
            '/flags/%s.png' % tag]


def _list_url(world, kind):
    """Return the url of the series list of the creator or character."""
    if kind == 'creator':
        return reverse('creator_series',
                       kwargs={'creator_id': world['creator'].id})
    return reverse('character_series',
                   kwargs={'character_id': world['character'].id})


@pytest.mark.parametrize('kind', ['creator', 'character'])
def test_the_series_list_queries_do_not_grow_with_the_series(client, world,
                                                             kind):
    """
    The series list of a creator or a character sends as many queries
    for 3 series as for 2, and each row shows its publisher, the flag
    of the country of its publisher and its publication type.
    """
    shown = [add_series(world, number) for number in range(2)]
    counts = []
    for size in (2, 3):
        if size == 3:
            shown.append(add_series(world, 2))
        # The first request of a process also reads a content type into
        # Django's cache; both counts start without it.
        ContentType.objects.clear_cache()
        with CaptureQueriesContext(connection) as queries:
            response = client.get(_list_url(world, kind))
        assert response.status_code == 200
        assert len(response.context['table'].paginated_rows) == size
        page = response.content.decode()
        for texts in shown:
            for text in texts:
                assert text in page, text
        counts.append(len(queries))
    assert counts[0] == counts[1], counts
