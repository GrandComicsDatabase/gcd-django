# -*- coding: utf-8 -*-
"""
Tests of the queries of the lists of creators of an object (publisher,
series, feature, story arc, the co-creators of a creator): the queries of
a page stay the same whatever the number of rows, and the heavy count of
the list does not carry what the rows do not need.
"""

import io
import re

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from PIL import Image as pyImage

from apps.gcd.models import (CreditType, Feature, FeatureNameDetail,
                             FeatureType, Issue, Publisher, Series, Story,
                             StoryArc, StoryCredit, StoryType)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.image import Image, ImageType
from apps.stddata.models import Country, Date, Language, Script

SCRIPT = 1
PORTRAIT = 4
SAMPLE_SCAN = 5

# the lists of creators show the birth country of each creator, the
# lists of used names (creator_names) do not
CREATOR_LISTS = [
    '/publisher/%(publisher)d/creators/',
    '/publisher/%(publisher)d/creators/?display=grid',
    '/series/%(series)d/details/creators/',
    '/feature/%(feature)d/creators/',
    '/story_arc/%(story_arc)d/creators/',
    '/creator/%(co_creator)d/creators/',
    '/creator/%(co_creator)d/creators/?display=grid',
]
NAME_LISTS = [
    '/publisher/%(publisher)d/creator_names/',
    '/series/%(series)d/details/creator_names/',
    '/feature/%(feature)d/creator_names/',
]
# the lists whose creators come from the credits of the object itself,
# not from a list of sequences
OBJECT_LISTS = [address for address in CREATOR_LISTS + NAME_LISTS
                if 'co_creator' not in address]


def _catalog():
    """
    Create a publisher with one series, one issue and one sequence on a
    feature and a story arc, and a creator credited on that sequence;
    return the ids of the objects whose creator lists are tested and the
    sequence.
    """
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Q'})[0]
    language = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Q'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1950)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1950,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    feature = Feature.objects.create(
        name='Test Feature', sort_name='Test Feature', genre='',
        language=language,
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'type 1'})[0],
        year_first_published=1950, notes='')
    feature_name = FeatureNameDetail.objects.create(
        feature=feature, name='Test Feature', sort_name='Test Feature',
        is_official_name=True)
    story_arc = StoryArc.objects.create(
        name='Test Arc', sort_name='Test Arc', language=language,
        description='', notes='')
    issue = Issue.objects.create(number='1', series=series, sort_code=1,
                                 publication_date='1950',
                                 key_date='1950-01-00')
    story = Story.objects.create(
        issue=issue, sequence_number=0,
        type=StoryType.objects.get(name='comic story'))
    story.feature_name.add(feature_name)
    story.story_arc.add(story_arc)
    co_creator = _creator('Test Co-Creator', 0)
    _credit(co_creator, story)
    ids = {'publisher': publisher.id, 'series': series.id,
           'feature': feature.id, 'story_arc': story_arc.id,
           'co_creator': co_creator.creator_id}
    return ids, story


def _creator(text, number):
    """
    Create a creator born in a year and a country, with one name, and
    return the name.
    """
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    country = Country.objects.get_or_create(
        code='z%d' % number, defaults={'name': 'Birthland %d' % number})[0]
    creator = Creator.objects.create(
        gcd_official_name=text, sort_name=text,
        birth_date=Date.objects.create(year=str(1940 + number)),
        birth_country=country,
        death_date=Date.objects.create(), bio='', notes='')
    return CreatorNameDetail.objects.create(name=text, sort_name=text,
                                            creator=creator,
                                            is_official_name=True,
                                            in_script=script)


def _credit(name, story):
    """Credit the name for the script of the sequence."""
    StoryCredit.objects.create(
        creator=name, story=story,
        credit_type=CreditType.objects.get_or_create(
            id=SCRIPT, defaults={'name': 'script', 'sort_code': SCRIPT})[0])


def _image(creator, type_id, deleted=False):
    """Attach a small JPEG image of the type to the creator."""
    buffer = io.BytesIO()
    pyImage.new('RGB', (60, 80), (200, 180, 160)).save(buffer, 'JPEG')
    image = Image.objects.create(
        content_type=ContentType.objects.get_for_model(Creator),
        object_id=creator.id, deleted=deleted,
        type=ImageType.objects.get_or_create(
            id=type_id, defaults={'name': 'Test Type %d' % type_id,
                                  'description': 'Test'})[0])
    image.image_file.save('%d.jpg' % image.id,
                          SimpleUploadedFile('portrait.jpg',
                                             buffer.getvalue()))
    return image


def _add_creators(story, numbers):
    """
    Credit on the sequence a creator for each number; every creator has
    a portrait, so the grid reads one for each row.
    """
    names = []
    for number in numbers:
        name = _creator('Test Creator %d' % number, number)
        _credit(name, story)
        _image(name.creator, PORTRAIT)
        names.append(name)
    return names


def _queries(client, address):
    """Open the address and return the response and its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(address)
    return response, [query['sql'] for query in queries.captured_queries]


@pytest.fixture
def media(settings, tmp_path):
    """Keep the images of a test in its own folder."""
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


@pytest.mark.django_db
@pytest.mark.parametrize('address, shows_country',
                         [(address, True) for address in CREATOR_LISTS]
                         + [(address, False) for address in NAME_LISTS])
def test_queries_do_not_grow_with_the_rows(client, media, address,
                                           shows_country):
    """
    A page of a creator list with three creators runs the queries of the
    page with one creator: the birth year, the birth country and the
    portrait of the shown creators are read for the whole page, not once
    per row.
    """
    ids, story = _catalog()
    _add_creators(story, [1])
    response, one = _queries(client, address % ids)
    assert response.status_code == 200
    assert 'Test Creator 1 (b. 1941)' in response.content.decode()

    _add_creators(story, [2, 3])
    response, three = _queries(client, address % ids)

    assert response.status_code == 200
    page = response.content.decode()
    for number in (1, 2, 3):
        assert 'Test Creator %d (b. %d)' % (number, 1940 + number) in page
        assert ('title="Birthland %d"' % number in page) == shows_country
    assert len(three) == len(one), '\n'.join(three)


@pytest.mark.django_db
@pytest.mark.parametrize('address', [
    '/publisher/%(publisher)d/creators/?display=grid',
    '/creator/%(co_creator)d/creators/?display=grid'])
def test_the_grid_shows_the_portrait_of_each_creator(client, media,
                                                     address):
    """
    The grid shows the live portrait of a creator; a creator whose only
    portrait is deleted, or who has only an image of another type, shows
    the default avatar.
    """
    ids, story = _catalog()
    [with_portrait] = _add_creators(story, [1])
    without = []
    for number, type_id, deleted in ((2, PORTRAIT, True),
                                     (3, SAMPLE_SCAN, False)):
        name = _creator('Test Creator %d' % number, number)
        _credit(name, story)
        _image(name.creator, type_id, deleted=deleted)
        without.append(name.creator)

    response = client.get(address % ids)

    assert response.status_code == 200
    page = response.content.decode()
    portrait = Image.objects.get(object_id=with_portrait.creator_id,
                                 type_id=PORTRAIT)
    assert portrait.cropped_face_url in page
    for creator in without:
        shown = re.search(r"<a href='%s'><img [^>]*src='([^']*)'"
                          % creator.get_absolute_url(), page)
        assert shown.group(1).endswith('img/avatar.png'), creator


@pytest.mark.django_db
@pytest.mark.parametrize('address', OBJECT_LISTS)
def test_the_list_count_is_not_distinct(client, media, address):
    """
    The count and the page of a list already group the credits by
    creator, or by used name, so each row is unique; a DISTINCT on top
    makes the database compute the count over every column of the
    creator and every total of the row: no query of the page has one.
    """
    ids, story = _catalog()
    _add_creators(story, [1, 2])

    response, queries = _queries(client, address % ids)

    assert response.status_code == 200
    assert len(response.context['table'].rows) == 3
    for sql in queries:
        assert 'SELECT DISTINCT' not in sql, sql


@pytest.mark.django_db
@pytest.mark.parametrize('address', OBJECT_LISTS)
def test_the_list_does_not_read_biography_and_notes(client, media,
                                                    address):
    """
    The biography and the notes of a creator are long texts that no list
    shows; the list query groups all the credits of the object, so they
    are not read: no query of the page reads them.
    """
    ids, story = _catalog()
    _add_creators(story, [1, 2])

    response, queries = _queries(client, address % ids)

    assert response.status_code == 200
    for sql in queries:
        assert '`gcd_creator`.`bio`' not in sql, sql
        assert '`gcd_creator`.`notes`' not in sql, sql


@pytest.mark.django_db
@pytest.mark.parametrize('address', [
    '/publisher/%(publisher)d/creators/?display=grid',
    '/creator/%(co_creator)d/creators/?display=grid'])
def test_grid_queries_do_not_grow_with_creators_without_portrait(
        client, media, address):
    """
    A grid page with three creators without a portrait runs the queries
    of the page with one: a creator without a portrait shows the default
    avatar from the portraits read for the whole page, with no query of
    its own. The content type of Creator is read first, so the cache of
    content types does not add a query to the first page only.
    """
    ids, story = _catalog()
    ContentType.objects.get_for_model(Creator)
    _credit(_creator('Test Creator 1', 1), story)
    response, one = _queries(client, address % ids)
    assert response.status_code == 200

    for number in (2, 3):
        _credit(_creator('Test Creator %d' % number, number), story)
    response, three = _queries(client, address % ids)

    assert response.status_code == 200
    page = response.content.decode()
    for number in (1, 2, 3):
        assert 'Test Creator %d (b. %d)' % (number, 1940 + number) in page
    assert len(three) == len(one), '\n'.join(three)


@pytest.mark.django_db
@pytest.mark.parametrize('address', [
    '/feature/%(feature)d/creators/',
    '/feature/%(feature)d/creator_names/'])
def test_feature_not_of_type_1_list_does_not_read_biography_and_notes(
        client, media, address):
    """
    A feature whose type is not 1 lists the creators of all its
    sequences, not only of the comic sequences; that list does not read
    the biography and the notes of the creators either: no query of the
    page reads them.
    """
    ids, story = _catalog()
    feature = Feature.objects.get(id=ids['feature'])
    feature.feature_type = FeatureType.objects.get_or_create(
        id=2, defaults={'name': 'type 2'})[0]
    feature.save()
    _add_creators(story, [1, 2])

    response, queries = _queries(client, address % ids)

    assert response.status_code == 200
    assert len(response.context['table'].rows) == 3
    for sql in queries:
        assert '`gcd_creator`.`bio`' not in sql, sql
        assert '`gcd_creator`.`notes`' not in sql, sql
