# -*- coding: utf-8 -*-
"""Tests of the queries of the search for received awards by name.

A page of results loads the recipients of its awards, and what their names
show, with the search, so its number of queries does not grow with the
number of rows.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Award, Creator, Issue, Publisher, \
                            ReceivedAward, Series, Story, StoryType
from apps.stddata.models import Country, Date, Language

NAME = 'Query Count Test'


@pytest.fixture
def add_awards(db):
    """Return a function that adds one award to each kind of recipient."""
    award = Award.objects.create(name='Test Award')
    country = Country.objects.get_or_create(
        code='q3', defaults={'name': 'Testland A'})[0]
    language = Language.objects.get_or_create(
        code='q4', defaults={'name': 'Testish A'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1965)
    story_type = StoryType.objects.get_or_create(
        name='received-award-sequence', defaults={'sort_code': 99020})[0]

    def add(number):
        """Add awards for a new creator, series, issue and story."""
        creator = Creator.objects.create(
            gcd_official_name='Some Creator %d' % number,
            sort_name='Some Creator %d' % number,
            birth_date=Date.objects.create(year='1950'))
        series = Series.objects.create(
            name='Test Series %d' % number,
            sort_name='Test Series %d' % number, year_began=1965,
            country=country, language=language, publisher=publisher,
            is_comics_publication=True, has_gallery=False,
            publication_dates='1965')
        issue = Issue.objects.create(
            number='1', series=series, sort_code=0,
            publication_date='1965', key_date='1965-01-00')
        story = Story.objects.create(
            issue=issue, type=story_type, sequence_number=0,
            title='Test Story %d' % number)
        for recipient in (creator, series, issue, story):
            ReceivedAward.objects.create(
                recipient=recipient, award=award,
                award_name='%s %d' % (NAME, number), award_year=2000)

    return add


def _queries(client, numbers):
    """Return the number of queries of the page, which lists the awards."""
    url = reverse('received_award_by_name',
                  kwargs={'received_award_name': NAME})
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    assert response.status_code == 200
    page = response.content.decode()
    for number in numbers:
        for name in ('Some Creator %d (b. 1950)',
                     'Test Series %d (1965 series)',
                     'Test Series %d (1965 series) #1', 'Test Story %d'):
            assert name % number in page
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_rows(client, settings, add_awards):
    """The page with 8 awards runs the queries of the page with 4."""
    settings.USE_ELASTICSEARCH = False
    add_awards(1)
    # the first page also fills the caches of the site
    _queries(client, [1])
    four_rows = _queries(client, [1])
    add_awards(2)

    eight_rows = _queries(client, [1, 2])

    assert eight_rows == four_rows
