# -*- coding: utf-8 -*-
"""Tests of the queries of the name searches of publishers and printers.

A page of results loads the countries and the parent publishers that its
rows show with the search, so its number of queries does not grow with
the number of rows, and only the rows of the page take these joins.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import BrandGroup, IndiciaPublisher, Publisher
from apps.gcd.models.publisher import Printer
from apps.stddata.models import Country

NAME = 'Query Count Test'
# The rows of a page of results.
PAGE = 100


def _country():
    """Return the country of the records of the tests."""
    return Country.objects.get_or_create(
        id=911, defaults={'code': 'r1', 'name': 'Testland R'})[0]


def _parent(number):
    """Return a new publisher that does not match, a parent of a match."""
    return Publisher.objects.create(name='Some Publisher %d' % number,
                                    country=_country(), year_began=1965)


def _publisher(number):
    """Add a publisher that matches."""
    return Publisher.objects.create(name='%s %d' % (NAME, number),
                                    country=_country(), year_began=1965)


def _indicia_publisher(number):
    """Add an indicia publisher, with its own parent, that matches."""
    return IndiciaPublisher.objects.create(
        name='%s %d' % (NAME, number), parent=_parent(number),
        country=_country(), year_began=1965)


def _brand_group(number):
    """Add a brand group, with its own parent, that matches."""
    return BrandGroup.objects.create(
        name='%s %d' % (NAME, number), parent=_parent(number),
        year_began=1965)


def _printer(number):
    """Add a printer that matches."""
    return Printer.objects.create(name='%s %d' % (NAME, number),
                                  country=_country(), year_began=1965)


# For each search: the name of its url, the keyword of the searched text in
# the url and the function that adds a matching record.
SEARCHES = (
  ('publisher_by_name', 'publisher_name', _publisher),
  ('indicia_publisher_by_name', 'ind_pub_name', _indicia_publisher),
  ('brand_group_by_name', 'brand_group_name', _brand_group),
  ('printer_by_name', 'printer_name', _printer),
)


class _Hits(list):
    """The ids of the matching records, with their count as the
    engine gives it."""

    def count(self):
        """Return the number of matching records."""
        return len(self)


class _SearchEngine:
    """Stand in for the search engine, which finds the matching records."""

    def filter(self, **kwargs):
        """Keep the search, which only looks for the name of the tests."""
        return self

    def models(self, model):
        """Search the records of `model`."""
        self.model = model
        return self

    def values_list(self, *fields, **kwargs):
        """Return the ids of the matching records, as the engine does."""
        return _Hits(self.model.objects.filter(name__startswith=NAME)
                                       .values_list('pk', flat=True))


def _queries(client, url_name, keyword, rows):
    """Return the number of queries of the page, which lists the rows."""
    url = reverse(url_name, kwargs={keyword: NAME})
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    assert response.status_code == 200
    page = response.content.decode()
    places = [page.find('%s %d' % (NAME, number))
              for number in range(1, rows + 1)]
    assert -1 not in places
    # the rows are in the order of their names
    assert places == sorted(places)
    return len(context.captured_queries)


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'search_engine'))
@pytest.mark.parametrize(('url_name', 'keyword', 'add'), SEARCHES,
                         ids=('publisher', 'indicia_publisher',
                              'brand_group', 'printer'))
def test_queries_do_not_grow_with_the_rows(client, settings, monkeypatch, db,
                                           engine, url_name, keyword, add):
    """The page with 5 rows runs the queries of the page with 1."""
    settings.USE_ELASTICSEARCH = engine
    monkeypatch.setattr('apps.gcd.views.search.SearchQuerySet',
                        _SearchEngine)
    add(1)
    # the first page also fills the caches of the site
    _queries(client, url_name, keyword, 1)
    one_row = _queries(client, url_name, keyword, 1)
    for number in range(2, 6):
        add(number)

    five_rows = _queries(client, url_name, keyword, 5)

    assert five_rows == one_row


class _RowsRead:
    """Record each query of the database with the rows it reads."""

    def __init__(self):
        """Start with no query."""
        self.queries = []

    def __call__(self, execute, sql, params, many, context):
        """Run the query and keep its text and its number of rows."""
        result = execute(sql, params, many, context)
        self.queries.append((sql, context['cursor'].rowcount))
        return result


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'search_engine'))
@pytest.mark.parametrize(('url_name', 'keyword', 'add'), SEARCHES,
                         ids=('publisher', 'indicia_publisher',
                              'brand_group', 'printer'))
def test_only_the_rows_of_the_page_are_joined(client, settings, monkeypatch,
                                              db, engine, url_name, keyword,
                                              add):
    """A search with more matches than its page joins only the page."""
    settings.USE_ELASTICSEARCH = engine
    monkeypatch.setattr('apps.gcd.views.search.SearchQuerySet',
                        _SearchEngine)
    for number in range(1, PAGE + 11):
        add(number)
    rows_read = _RowsRead()

    with connection.execute_wrapper(rows_read):
        response = client.get(reverse(url_name, kwargs={keyword: NAME}))

    assert response.status_code == 200
    joins = [(rows, sql) for sql, rows in rows_read.queries
             if ' JOIN ' in sql]
    assert joins
    # the table reads one row more, to know whether a next page follows
    assert [join for join in joins if join[0] > PAGE + 1] == []
