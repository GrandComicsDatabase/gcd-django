# -*- coding: utf-8 -*-
"""Tests of the queries of the name searches of publishers and printers.

A page of results loads the countries and the parent publishers that its
rows show with the search, so its number of queries does not grow with
the number of rows, and only the rows of the page take these joins. The
search of brand emblems loads the images and the brand groups the same
way.
"""

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Brand, BrandGroup, IndiciaPublisher, Publisher
from apps.gcd.models.image import Image, ImageType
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


class _SearchEngine:
    """Stand in for the search engine, which finds the matching records."""

    def filter(self, **kwargs):
        """Keep the search, which only looks for the name of the tests."""
        return self

    def models(self, model):
        """Search the records of `model`."""
        self.model = model
        return self

    @property
    def query(self):
        """The query of the search, which reads the ids of the matches."""
        return self

    def run_ids(self):
        """Return the ids of the matching records, as the engine does."""
        return list(self.model.objects.filter(name__startswith=NAME)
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


def _brand_emblem(number):
    """Add a brand emblem that matches, with an image and a brand group."""
    emblem = Brand.objects.create(name='%s %d' % (NAME, number),
                                  year_began=1965)
    emblem.group.add(BrandGroup.objects.create(
        name='Some Group %d' % number, parent=_parent(number),
        year_began=1965))
    Image.objects.create(
        content_type=ContentType.objects.get_for_model(Brand),
        object_id=emblem.id,
        type=ImageType.objects.get_or_create(
            id=3, defaults={'name': 'Test Emblem',
                            'description': 'Test'})[0])
    return emblem


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'search_engine'))
def test_queries_do_not_grow_with_the_brand_emblems(client, settings,
                                                    monkeypatch, db, engine):
    """
    The page with 5 emblems runs the queries of the page with 1, and its
    rows show the brand groups and their publishers.
    """
    settings.USE_ELASTICSEARCH = engine
    monkeypatch.setattr('apps.gcd.views.search.SearchQuerySet',
                        _SearchEngine)
    _brand_emblem(1)
    search = ('brand_by_name', 'brand_name')
    # the first page also fills the caches of the site
    _queries(client, *search, 1)
    one_row = _queries(client, *search, 1)
    for number in range(2, 6):
        _brand_emblem(number)

    five_rows = _queries(client, *search, 5)

    assert five_rows == one_row
    page = client.get(reverse('brand_by_name',
                              kwargs={'brand_name': NAME})).content.decode()
    for number in range(1, 6):
        assert '>Some Group %d</a>' % number in page
        assert 'Some Publisher %d' % number in page
