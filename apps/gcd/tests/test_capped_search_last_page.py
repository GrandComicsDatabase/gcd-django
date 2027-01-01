# -*- coding: utf-8 -*-
"""
The last page of a story search whose hits Elasticsearch caps (#1248).

Elasticsearch counts at most 10000 hits and answers no request that reaches
past its 10000th hit (index.max_result_window): it refuses the request and
haystack returns no hit for it. The page bar of the list offers the pages
of the capped count, so its last page must ask only for hits within that
window.

The tests stand in for the Elasticsearch server, as the test stack of
bin/dev runs no Elasticsearch: the client of the haystack backend answers
from the stories of the test with the same two rules, at 200 hits instead
of 10000, so that the list has two pages of 100 and the table of its last
page reads one row past the window, as page 100 does on the site.
Haystack's own code builds the requests and reads the answers.
"""

import pytest
from django.test import Client
from django.urls import reverse
from elasticsearch.exceptions import RequestError
from haystack import connections

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.stddata.models import Country, Language, Script

# The hits Elasticsearch counts and serves; 10000 on the site.
WINDOW = 200
# The stories that match, more than the window as for 'jack kirby'.
MATCHES = 210
WRITER = 'Capped Writer'


class CappedElasticsearch:
    """
    Answers the searches of haystack as Elasticsearch 7 does for an index
    holding the given documents, with its two limits at WINDOW hits: the
    total is capped at WINDOW, and a request whose from + size reaches past
    WINDOW is refused with the error Elasticsearch gives.
    """

    def __init__(self, documents):
        self.documents = documents
        self.requests = []

    def search(self, body=None, index=None, **kwargs):
        """Returns the hits from 'from' for 'size' (10 if not given)."""
        start = body.get('from', 0)
        size = body.get('size', 10)
        self.requests.append((start, size))
        if start + size > WINDOW:
            raise RequestError(
              400, 'search_phase_execution_exception',
              {'error': 'Result window is too large, from + size must be '
                        'less than or equal to: [%d]' % WINDOW})
        total = len(self.documents)
        return {
          'hits': {
            'total': {'value': min(total, WINDOW),
                      'relation': 'gte' if total > WINDOW else 'eq'},
            'hits': [{'_index': index, '_id': document['id'],
                      '_score': 1.0, '_source': document}
                     for document in self.documents[start:start + size]]},
          'aggregations': {
            name: {'meta': aggregation.get('meta', {'_type': 'terms'}),
                   'buckets': []}
            for name, aggregation in body.get('aggs', {}).items()},
        }


@pytest.fixture
def stories(db):
    """MATCHES stories written by WRITER, titled 'Capped Hit 001' on."""
    Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})
    country = Country.objects.get_or_create(
        id=909, defaults={'code': 'q7', 'name': 'Testland C'})[0]
    language = Language.objects.get_or_create(
        id=909, defaults={'code': 'q8', 'name': 'Testish C'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1965)
    series = Series.objects.create(
        name='Capped Series', sort_name='Capped Series', year_began=1965,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1965')
    issue = Issue.objects.create(
        number='1', series=series, sort_code=0,
        publication_date='1965', key_date='1965-01-00')
    story_type = StoryType.objects.get_or_create(
        name='capped-search-sequence', defaults={'sort_code': 99030})[0]
    Story.objects.bulk_create(
        Story(issue=issue, type=story_type, sequence_number=number,
              title='Capped Hit %03d' % (number + 1), script=WRITER)
        for number in range(MATCHES))
    return list(Story.objects.filter(issue=issue).order_by('sequence_number'))


@pytest.fixture
def capped_elasticsearch(stories, settings, monkeypatch):
    """
    The haystack backend of the site, talking to a CappedElasticsearch that
    holds the stories as haystack's update would have indexed them, and
    knowing its window as it knows the 10000 of the site.
    """
    settings.USE_ELASTICSEARCH = True
    backend = connections['default'].get_backend()
    story_index = connections['default'].get_unified_index().get_index(Story)
    server = CappedElasticsearch([
      {key: backend._from_python(value)
       for key, value in story_index.full_prepare(story).items()}
      for story in stories])
    monkeypatch.setattr(backend, 'conn', server)
    monkeypatch.setattr(backend, 'setup_complete', True)
    monkeypatch.setattr(backend, 'MAX_RESULT_WINDOW', WINDOW, raising=False)
    return server


def _credit_page(page):
    """Returns the response of page `page` of the any-credit search."""
    url = reverse('story_by_credit',
                  kwargs={'name': WRITER, 'sort': 'alpha'})
    return Client(raise_request_exception=False).get(url, {'page': page})


def test_last_page_of_capped_hits_shows_its_rows(capped_elasticsearch,
                                                 stories):
    """
    Page 2 of the capped count shows hits 101 to 200, instead of an error
    because a look-ahead row would reach past the window.
    """
    response = _credit_page(2)

    assert response.status_code == 200
    page = response.content.decode()
    assert '101 to 200 of 200' in page
    for story in stories[100:WINDOW]:
        assert story.title in page
    for story in stories[:100] + stories[WINDOW:]:
        assert story.title not in page


@pytest.mark.parametrize(('page', 'requests'), [
  (1, [(0, 10), (0, 1), (0, 100), (0, 101)]),
  (2, [(0, 10), (0, 1), (100, 100), (100, 100)]),
], ids=('first-page', 'last-page'))
def test_page_asks_only_for_hits_within_the_window(capped_elasticsearch,
                                                   page, requests):
    """
    A page sends a fixed set of searches, each within the window: the
    filter choices, the count of the page bar, the rows of the page bar's
    page and the rows of the table. The table of the first page reads one
    row past its page to know that a next page exists; on the last page
    it gets the 100 hits left in the window, not the one past it.
    """
    response = _credit_page(page)

    assert response.status_code == 200
    assert capped_elasticsearch.requests == requests
