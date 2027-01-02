# -*- coding: utf-8 -*-
"""Tests of the queries of the search of universes by name.

A page of results loads the multiverse that each row shows with the
search, so its number of queries does not grow with the number of rows.
Many universes have the same name and year: the order ends with the id,
so that a universe does not move from one page to the next.
"""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models.character import Multiverse, Universe
from apps.gcd.tests.test_name_search_id_batches import index_records

NAME = 'Query Count Test'


def _universe(number):
    """Add a universe that matches, in a multiverse of its own."""
    mainstream = Universe.objects.create(name='Some Mainstream %d' % number)
    verse = Multiverse.objects.create(name='Some Multiverse %d' % number,
                                      mainstream=mainstream)
    return Universe.objects.create(name='%s %d' % (NAME, number),
                                   verse=verse)


def _queries(client, rows):
    """Return the number of queries of the page, which lists the rows."""
    url = reverse('universe_by_name', kwargs={'universe_name': NAME})
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    assert response.status_code == 200
    page = response.content.decode()
    for number in range(1, rows + 1):
        assert 'Some Multiverse %d : %s %d' % (number, NAME, number) in page
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_rows(client, settings, db):
    """The page with 5 rows runs the queries of the page with 1."""
    settings.USE_ELASTICSEARCH = False
    _universe(1)
    # the first page also fills the caches of the site
    _queries(client, 1)
    one_row = _queries(client, 1)
    for number in range(2, 6):
        _universe(number)

    five_rows = _queries(client, 5)

    assert five_rows == one_row


def _listed(response):
    """Return the ids of the universes in the list, in its order."""
    return [int(pk) for pk in re.findall(r'href="/universe/(\d+)/"',
                                         response.content.decode())]


def test_queries_with_elasticsearch_do_not_grow_with_the_rows(
        client, settings, monkeypatch, db):
    """With Elasticsearch, the page with 30 rows runs the queries of 1."""
    settings.USE_ELASTICSEARCH = True
    universes = [_universe(1)]
    index_records(monkeypatch, universes)
    # the first page also fills the caches of the site
    _queries(client, 1)
    one_row = _queries(client, 1)
    universes += [_universe(number) for number in range(2, 31)]
    index_records(monkeypatch, universes)

    thirty_rows = _queries(client, 30)

    assert thirty_rows == one_row


def test_a_deleted_universe_still_in_the_index_is_not_listed(
        client, settings, monkeypatch, db):
    """
    The page lists the other two universes, and not the one that was
    deleted after the last update of the index.
    """
    settings.USE_ELASTICSEARCH = True
    universes = [_universe(number) for number in (1, 2, 3)]
    index_records(monkeypatch, universes)
    Universe.objects.filter(id=universes[1].id).update(deleted=True)

    response = client.get(reverse('universe_by_name',
                                  kwargs={'universe_name': NAME}))

    assert response.status_code == 200
    assert _listed(response) == [universes[0].id, universes[2].id]


@pytest.mark.parametrize(('sort', 'keys'), (
    ('alpha', ['sort_name', 'year', 'django_id']),
    ('chrono', ['year', 'sort_name', 'django_id'])))
def test_elasticsearch_order_ends_with_the_id(client, settings, monkeypatch,
                                              db, sort, keys):
    """With Elasticsearch, the id is the last key of the order."""
    settings.USE_ELASTICSEARCH = True
    server = index_records(monkeypatch, [_universe(1)])

    response = client.get(reverse(
        'universe_by_name', kwargs={'universe_name': NAME, 'sort': sort}))

    assert response.status_code == 200
    assert server.bodies
    for body in server.bodies:
        assert body['sort'] == [{key: {'order': 'asc'}} for key in keys]


@pytest.mark.parametrize('sort', ('alpha', 'chrono'))
def test_database_order_ends_with_the_id(client, settings, db, sort):
    """
    Without Elasticsearch, universes with one name and year are listed by
    their ids.
    """
    settings.USE_ELASTICSEARCH = False
    universes = [Universe.objects.create(name=NAME,
                                         year_first_published=1950)
                 for number in range(3)]

    response = client.get(reverse(
        'universe_by_name', kwargs={'universe_name': NAME, 'sort': sort}))

    assert response.status_code == 200
    assert _listed(response) == [universe.id for universe in universes]
    assert response.context['items'].query.order_by[-1] == 'id'


def test_universes_without_a_year_are_last_by_year(client, settings, db):
    """Sorted by year, the universes without a year come after the others."""
    settings.USE_ELASTICSEARCH = False
    universes = [Universe.objects.create(name='%s %d' % (NAME, number),
                                         year_first_published=year)
                 for number, year in enumerate((None, 1960, None, 1950))]

    response = client.get(reverse(
        'universe_by_name', kwargs={'universe_name': NAME,
                                    'sort': 'chrono'}))

    assert response.status_code == 200
    assert _listed(response) == [universes[number].id
                                 for number in (3, 1, 0, 2)]
