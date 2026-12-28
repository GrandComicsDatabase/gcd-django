# -*- coding: utf-8 -*-
"""
Tests of the queries of the page of a story arc.

The page lists the stories of the arc, and in its Reprints section the
stories of the arc that reprint a story of the language of the arc. It
shows each story with its feature and its type. It loads them with the
lists, so its number of queries does not grow with the stories.
"""

from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Issue, Publisher, Reprint, Series, Story,
                             StoryArc, StoryType)
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Language

SIZES = (1, 5, 50)
REPRINTS = '<h2>Reprints:</h2>'


@pytest.fixture
def place(db):
    """
    The series of the issues of the stories, and the story types and the
    feature type the stories use.
    """
    country = Country.objects.get_or_create(
        id=928, defaults={'code': 'q8', 'name': 'Testland Arc'})[0]
    language = Language.objects.get_or_create(
        id=928, defaults={'code': 'q9', 'name': 'Testish Arc'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1970)
    series = Series.objects.create(
        name='Arc Page Series', sort_name='Arc Page Series',
        year_began=1970, country=country, language=language,
        publisher=publisher, is_comics_publication=True, has_gallery=False,
        publication_dates='1970')
    return SimpleNamespace(
      language=language, series=series, issues=[0],
      types=[StoryType.objects.get(id=STORY_TYPES['comic story']),
             StoryType.objects.get(id=STORY_TYPES['cover'])],
      feature_type=FeatureType.objects.create(name='Arc Page Feature Type'))


def _story(place, title, number):
    """
    Return a new story called `title` in a new issue of the series. An
    even `number` gives it a comic story type and a feature name, an odd
    one a cover type and no feature. Return also the text of the page
    for the story: its title, feature, type and page count.
    """
    place.issues[0] += 1
    issue = Issue.objects.create(
        number=str(place.issues[0]), series=place.series,
        sort_code=place.issues[0], publication_date='1970',
        key_date='1970-01-%02d' % (place.issues[0] % 28 + 1))
    story_type = place.types[number % 2]
    story = Story.objects.create(issue=issue, type=story_type,
                                 sequence_number=1, title=title,
                                 page_count=8)
    if number % 2:
        feature = 'no feature'
    else:
        feature = 'Feature %s' % title
        story.feature_name.add(FeatureNameDetail.objects.create(
            feature=Feature.objects.create(
                name=feature, sort_name=feature, genre='', notes='',
                language=place.language, feature_type=place.feature_type),
            name=feature, sort_name=feature, is_official_name=True))
    return story, '%s (%s) %s, 8p</a>' % (title, feature, story_type.name)


def _arc(place, size):
    """
    Return a new story arc with `size` stories and `size` stories that
    reprint a story of the language of the arc, and the texts of the
    page for each of the two lists.
    """
    arc = StoryArc.objects.create(name='Arc Of %d' % size,
                                  sort_name='Arc Of %d' % size,
                                  language=place.language)
    shown = SimpleNamespace(stories=[], reprints=[])
    for number in range(size):
        story, text = _story(place, 'Arc %d Story %d' % (size, number),
                             number)
        story.story_arc.add(arc)
        shown.stories.append(text)

        reprint, text = _story(place, 'Arc %d Reprint %d' % (size, number),
                               number)
        reprint.story_arc.add(arc)
        origin = _story(place, 'Arc %d Origin %d' % (size, number),
                        number)[0]
        Reprint.objects.create(origin=origin, target=reprint)
        shown.reprints.append(text)
    return arc, shown


def _queries(client, arc, shown):
    """
    Return the number of queries of the page of `arc`, after checking
    that it shows the texts of `shown`, each in its own list.
    """
    with CaptureQueriesContext(connection) as context:
        response = client.get(arc.get_absolute_url())
    assert response.status_code == 200
    page = response.content.decode()
    assert page.count(REPRINTS) == 1
    stories, reprints = page.split(REPRINTS)
    for text in shown.stories:
        assert text in stories
        assert text not in reprints
    for text in shown.reprints:
        assert text in reprints
        assert text not in stories
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_stories_of_the_arc(client, place):
    """
    The page of an arc with 5 or 50 stories in each list runs the queries
    of the page of an arc with 1 story in each list.
    """
    arcs = {size: _arc(place, size) for size in SIZES}
    # the first page also fills the caches of the site
    _queries(client, *arcs[1])

    counts = {size: _queries(client, *arcs[size]) for size in SIZES}

    assert counts[5] == counts[1], counts
    assert counts[50] == counts[1], counts
