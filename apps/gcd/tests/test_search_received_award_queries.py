# -*- coding: utf-8 -*-
"""Tests of the queries of the search for received awards by name.

A page of results loads the recipients of its awards, and what their names
show, with the search, so its number of queries does not grow with the
number of rows. This is true on the database and with Elasticsearch.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from haystack import connections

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
        # the end of the cell tells the series from its issue
        for name in ('Some Creator %d (b. 1950)',
                     'Test Series %d (1965 series)</td>',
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


class _Elasticsearch:
    """
    Answers the searches of haystack as Elasticsearch 7 does for an index
    that holds the given documents. Haystack's own code builds the requests
    and reads the answers.
    """

    def __init__(self):
        self.documents = []

    def search(self, body=None, index=None, **kwargs):
        """Return the hits from 'from' for 'size' (10 if not given)."""
        start = body.get('from', 0)
        size = body.get('size', 10)
        return {
          'hits': {
            'total': {'value': len(self.documents), 'relation': 'eq'},
            'hits': [{'_index': index, '_id': document['id'],
                      '_score': 1.0, '_source': document}
                     for document in self.documents[start:start + size]]},
        }


@pytest.fixture
def index_awards(settings, monkeypatch):
    """
    Return a function that puts the received awards in the index of a
    stand-in Elasticsearch, as the update of haystack does, and use it.
    """
    settings.USE_ELASTICSEARCH = True
    backend = connections['default'].get_backend()
    award_index = connections['default'].get_unified_index() \
                                        .get_index(ReceivedAward)
    server = _Elasticsearch()
    monkeypatch.setattr(backend, 'conn', server)
    monkeypatch.setattr(backend, 'setup_complete', True)

    def index():
        """Index all received awards, in the order of their names."""
        server.documents = [
          {key: backend._from_python(value)
           for key, value in award_index.full_prepare(award).items()}
          for award in ReceivedAward.objects.order_by('award_name', 'id')]

    return index


def test_queries_do_not_grow_with_the_rows_on_elasticsearch(
        client, add_awards, index_awards):
    """With Elasticsearch, the page with 8 awards runs the queries of 4."""
    add_awards(1)
    index_awards()
    # the first page also fills the caches of the site
    _queries(client, [1])
    four_rows = _queries(client, [1])
    add_awards(2)
    index_awards()

    eight_rows = _queries(client, [1, 2])

    assert eight_rows == four_rows


def test_a_deleted_award_still_in_the_index_is_not_listed(
        client, add_awards, index_awards):
    """An award deleted after the last update of the index has no row."""
    add_awards(1)
    index_awards()
    ReceivedAward.objects.filter(
        object_id=Series.objects.get(name='Test Series 1').id,
        content_type__model='series').update(deleted=True)

    response = client.get(reverse('received_award_by_name',
                                  kwargs={'received_award_name': NAME}))

    assert response.status_code == 200
    page = response.content.decode()
    assert 'Some Creator 1 (b. 1950)' in page
    assert 'Test Series 1 (1965 series)</td>' not in page
