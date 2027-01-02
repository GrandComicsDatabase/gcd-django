# -*- coding: utf-8 -*-
"""
The Elasticsearch requests of the name searches.

A name search (publisher, brand group, brand emblem, indicia publisher,
printer, creator, creator membership, character, group, feature, story arc,
award, series, series and issue) asks Elasticsearch for the ids of its
hits, and its table selects the rows of these ids from the database. The
rule of the site is that every request ends within 1 s, with few requests,
constant in the hits and never proportional to them. So the ids of all hits
are read with one request, whatever the number of hits. Read one by one,
haystack asks for 10 hits per request, so 10000 hits took 1000 requests
(10002 ms on a test stack); read in batches of 500, as the series search
did since #1093, they took 20 requests and haystack made a result object of
each whole hit (816 ms for the page).

The tests stand in for the Elasticsearch server, as the test stack of
bin/dev runs no Elasticsearch: the client of the haystack backend answers
with the hits of the test, the total capped at 10000 and no hit served
past the 10000th, and the fields of a hit as the request asks for them,
as Elasticsearch does. Haystack's own code builds the requests. Two hits
are rows of the database, the first and the last that Elasticsearch
serves; the others are ids of no row.

The rows of a page load with a number of queries that does not grow with
the rows, and a record deleted since the last update of the index has no
row. The order of awards and story arcs ends with the id, so that records
with the same name keep their places.
"""

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from elasticsearch.exceptions import RequestError
from haystack import connections

from apps.gcd.models import Award, Brand, BrandGroup, Character, \
                            Creator, CreatorMembership, Feature, \
                            FeatureType, Group, IndiciaPublisher, Issue, \
                            Printer, Publisher, Series, StoryArc
from apps.stddata.models import Country, Date, Language

# The hits Elasticsearch counts and serves (index.max_result_window).
WINDOW = 10000
# The ids of the hits that are no row of the database start here.
NO_ROW = 900000000
TERM = 'Batched Name'


class CountingElasticsearch:
    """
    Answers the searches of haystack as Elasticsearch 7 does for an index
    holding the given documents: the total is capped at WINDOW, and a
    request whose from + size reaches past WINDOW is refused. A hit holds
    its source, unless the request or its body says '_source' false, and
    the docvalue_fields the body names. Records the 'from' and 'size' of
    each request, and its body.
    """

    def __init__(self, documents):
        self.documents = documents
        self.requests = []
        self.bodies = []

    def search(self, body=None, index=None, **kwargs):
        """Returns the hits from 'from' for 'size' (10 if not given)."""
        start = body.get('from', 0)
        size = body.get('size', 10)
        self.requests.append((start, size))
        self.bodies.append(body)
        if start + size > WINDOW:
            raise RequestError(
              400, 'search_phase_execution_exception',
              {'error': 'Result window is too large, from + size must be '
                        'less than or equal to: [%d]' % WINDOW})
        total = len(self.documents)
        source = kwargs.get('_source', body.get('_source', True))
        docvalue_fields = body.get('docvalue_fields', [])
        hits = []
        for document in self.documents[start:start + size]:
            hit = {'_index': index, '_id': document['id'], '_score': 1.0}
            if source is not False:
                hit['_source'] = document
            if docvalue_fields:
                hit['fields'] = {field: [document[field]]
                                 for field in docvalue_fields}
            hits.append(hit)
        return {
          'hits': {
            'total': {'value': min(total, WINDOW),
                      'relation': 'gte' if total > WINDOW else 'eq'},
            'hits': hits},
        }


def index_records(monkeypatch, records):
    """
    Puts the records in the index of a stand-in Elasticsearch, as the
    update of haystack does, and returns the stand-in. It finds them all,
    in the given order.
    """
    backend = connections['default'].get_backend()
    unified_index = connections['default'].get_unified_index()
    server = CountingElasticsearch([
      {key: backend._from_python(value) for key, value in
       unified_index.get_index(type(record)).full_prepare(record).items()}
      for record in records])
    monkeypatch.setattr(backend, 'conn', server)
    monkeypatch.setattr(backend, 'setup_complete', True)
    return server


def _country():
    """Returns the test country, made once."""
    return Country.objects.get_or_create(
        id=919, defaults={'code': 'q9', 'name': 'Testland B'})[0]


def _language():
    """Returns the test language, made once."""
    return Language.objects.get_or_create(
        id=919, defaults={'code': 'q9', 'name': 'Testish B'})[0]


def _publisher(name):
    """Creates a publisher with this name."""
    return Publisher.objects.create(name=name, country=_country(),
                                    year_began=1965)


def _brand_group(name):
    """Creates a brand group with this name and a parent publisher."""
    return BrandGroup.objects.create(name=name, year_began=1965,
                                     parent=_publisher('Test Publisher'))


def _brand(name):
    """Creates a brand with this name."""
    return Brand.objects.create(name=name, year_began=1965)


def _indicia_publisher(name):
    """Creates an indicia publisher with this name and a parent publisher."""
    return IndiciaPublisher.objects.create(
        name=name, parent=_publisher('Test Publisher'), country=_country(),
        year_began=1965)


def _printer(name):
    """Creates a printer with this name."""
    return Printer.objects.create(name=name, country=_country(),
                                  year_began=1965)


def _creator(name):
    """Creates a creator with this name and empty birth and death dates."""
    return Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create(), death_date=Date.objects.create())


def _creator_membership(name):
    """Creates a membership of the organization with this name."""
    return CreatorMembership.objects.create(
        creator=_creator('Test Creator'), organization_name=name)


def _character(name):
    """Creates a character with this name."""
    return Character.objects.create(name=name, sort_name=name,
                                    language=_language())


def _group(name):
    """Creates a group with this name."""
    return Group.objects.create(name=name, sort_name=name,
                                language=_language())


def _feature(name):
    """Creates a feature with this name and the character feature type."""
    return Feature.objects.create(
        name=name, sort_name=name, genre='', language=_language(),
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'character'})[0])


def _story_arc(name):
    """Creates a story arc with this name."""
    return StoryArc.objects.create(name=name, sort_name=name,
                                   language=_language())


def _award(name):
    """Creates an award with this name."""
    return Award.objects.create(name=name)


def _series(name):
    """Creates a series with this name."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=1965, country=_country(),
        language=_language(), publisher=_publisher('Test Publisher'),
        is_comics_publication=True, has_gallery=False,
        publication_dates='1965')


def _issue(name):
    """Creates an issue number 1 of a new series with this name."""
    return Issue.objects.create(number='1', series=_series(name), sort_code=0,
                                publication_date='1965',
                                key_date='1965-01-00')


def _by_name(url_name, name_kwarg):
    """Returns a function that gets the by-name page of the search."""
    def get(client):
        return client.get(reverse(url_name, kwargs={name_kwarg: TERM,
                                                    'sort': 'alpha'}))
    return get


def _story_arc_search(client):
    """Posts the story arc search of the test term."""
    return client.post(reverse('story_arc_search_hx'), {'search': TERM})


def _series_and_issue(client):
    """Gets the series and issue search page of the test term."""
    return client.get(reverse('series_and_issue',
                              kwargs={'series_name': TERM, 'issue_nr': '1'}))


SEARCHES = {
  'publisher': (_publisher,
                _by_name('publisher_by_name', 'publisher_name')),
  'brand_group': (_brand_group,
                  _by_name('brand_group_by_name', 'brand_group_name')),
  'brand': (_brand, _by_name('brand_by_name', 'brand_name')),
  'indicia_publisher': (_indicia_publisher,
                        _by_name('indicia_publisher_by_name',
                                 'ind_pub_name')),
  'printer': (_printer, _by_name('printer_by_name', 'printer_name')),
  'creator': (_creator, _by_name('creator_by_name', 'creator_name')),
  'creator_membership': (_creator_membership,
                         _by_name('creator_membership_by_name',
                                  'creator_membership_name')),
  'character': (_character,
                _by_name('character_by_name', 'character_name')),
  'group': (_group, _by_name('group_by_name', 'group_name')),
  'feature': (_feature, _by_name('feature_by_name', 'feature_name')),
  'story_arc': (_story_arc, _story_arc_search),
  'award': (_award, _by_name('award_by_name', 'award_name')),
  'series': (_series, _by_name('series_by_name', 'series_name')),
  'series_and_issue': (_issue, _series_and_issue),
}


def _document(model, pk):
    """The fields haystack reads from a hit of the given model and id."""
    content_type = '%s.%s' % (model._meta.app_label, model._meta.model_name)
    return {'id': '%s.%d' % (content_type, pk), 'django_ct': content_type,
            'django_id': str(pk)}


@pytest.mark.django_db
@pytest.mark.parametrize('hits', [2, 1200, 10050],
                         ids=('2-hits', '1200-hits', 'capped-hits'))
@pytest.mark.parametrize('search', list(SEARCHES))
def test_name_search_reads_ids_in_one_request(settings, monkeypatch, search,
                                              hits):
    """
    The search reads the ids of all its hits with one request, the same
    for 2, 1200 or more than 10000 hits, and none past the 10000 hits
    Elasticsearch serves; its table shows the rows of the first and the
    last hit served.
    """
    settings.USE_ELASTICSEARCH = True
    create, get_page = SEARCHES[search]
    first = create('%s A' % TERM)
    last = create('%s B' % TERM)
    model = type(first)
    served = min(hits, WINDOW)
    documents = [_document(model, first.pk)]
    documents += [_document(model, NO_ROW + number)
                  for number in range(1, served - 1)]
    documents += [_document(model, last.pk)]
    documents += [_document(model, NO_ROW + number)
                  for number in range(served, hits)]
    server = CountingElasticsearch(documents)
    backend = connections['default'].get_backend()
    monkeypatch.setattr(backend, 'conn', server)
    monkeypatch.setattr(backend, 'setup_complete', True)

    response = get_page(Client(raise_request_exception=False))

    assert response.status_code == 200
    page = response.content.decode()
    for row in (first, last):
        assert 'href="%s"' % row.get_absolute_url() in page
    assert server.requests == [(0, WINDOW)]


def _queries(get_page, names):
    """Returns the number of queries of the page, which lists the names."""
    with CaptureQueriesContext(connection) as context:
        response = get_page(Client(raise_request_exception=False))
    assert response.status_code == 200
    page = response.content.decode()
    assert [name for name in names if name not in page] == []
    return len(context.captured_queries)


@pytest.mark.django_db
@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'elasticsearch'))
@pytest.mark.parametrize('search', ('award', 'story_arc'))
def test_queries_do_not_grow_with_the_rows(settings, monkeypatch, engine,
                                           search):
    """The page with 30 rows runs the queries of the page with 1."""
    settings.USE_ELASTICSEARCH = engine
    create, get_page = SEARCHES[search]
    names = ['%s %02d' % (TERM, number) for number in range(1, 31)]
    records = [create(names[0])]
    index_records(monkeypatch, records)
    # the first page also fills the caches of the site
    _queries(get_page, names[:1])
    one_row = _queries(get_page, names[:1])
    records += [create(name) for name in names[1:]]
    index_records(monkeypatch, records)

    thirty_rows = _queries(get_page, names)

    assert thirty_rows == one_row


@pytest.mark.django_db
@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'elasticsearch'))
@pytest.mark.parametrize('search', ('award', 'story_arc'))
def test_order_ends_with_the_id(settings, monkeypatch, engine, search):
    """The page sorts its records by name, and those of one name by id."""
    settings.USE_ELASTICSEARCH = engine
    create, get_page = SEARCHES[search]
    records = [create('%s %s' % (TERM, letter)) for letter in 'BAB']
    index_records(monkeypatch, records)

    response = get_page(Client(raise_request_exception=False))

    assert response.status_code == 200
    items = response.context['items']
    assert [item.id for item in items] == [records[1].id, records[0].id,
                                           records[2].id]
    assert items.query.order_by[-1] == 'id'


@pytest.mark.django_db
@pytest.mark.parametrize('search', SEARCHES)
def test_a_deleted_record_still_in_the_index_is_not_listed(
        settings, monkeypatch, search):
    """
    The page lists the other two records, and not the one that was deleted
    after the last update of the index.
    """
    settings.USE_ELASTICSEARCH = True
    create, get_page = SEARCHES[search]
    records = [create('%s %s' % (TERM, letter)) for letter in 'ABC']
    index_records(monkeypatch, records)
    type(records[1]).objects.filter(id=records[1].id).update(deleted=True)

    response = get_page(Client(raise_request_exception=False))

    assert response.status_code == 200
    page = response.content.decode()
    assert ['href="%s"' % record.get_absolute_url() in page
            for record in records] == [True, False, True]


@pytest.mark.django_db
def test_a_deleted_issue_does_not_count_as_a_match(settings, monkeypatch):
    """
    The search of a series and an issue number opens the one issue that
    is left, although the index still has the deleted one.
    """
    settings.USE_ELASTICSEARCH = True
    create, get_page = SEARCHES['series_and_issue']
    issues = [create('%s %s' % (TERM, letter)) for letter in 'AB']
    index_records(monkeypatch, issues)
    Issue.objects.filter(id=issues[0].id).update(deleted=True)

    response = get_page(Client(raise_request_exception=False))

    assert response.status_code == 302
    assert response.headers['Location'] == issues[1].get_absolute_url()
