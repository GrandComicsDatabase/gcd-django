"""
Checks that the results of an Advanced Query come in one fixed order:
the order chosen in the form (First, Second and Third By), then the id
of the row, as the maintainer asked for paginated lists in #873
("order_by('sequence_number', 'id') gives a unique order"). Rows equal
on the chosen terms, such as series with the same name and year, then
have the same place on every page and in every download of the search.
"""

import csv
import io
import re

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory
from django.urls import reverse

from apps.gcd.models import Publisher, Series
from apps.gcd.views.search import do_advanced_search
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

# More tied series than the 100 rows of a page, so that they run over
# onto the second page.
TIED_ROWS = 120


@pytest.fixture
def country(db):
    """A country for the publisher, the series and the user."""
    return Country.objects.get_or_create(
        code='zx', defaults={'name': 'Testland X'})[0]


@pytest.fixture
def language(db):
    """A language for the series and the user."""
    return Language.objects.get_or_create(
        code='zx', defaults={'name': 'Testish X'})[0]


@pytest.fixture
def member(country, language):
    """A signed-in user with a collection, who may download the results."""
    user = User.objects.create_user('aq_unique_order_member')
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Test scale'), default_language=language)
    return user


def _series(publisher, language, sort_name, year):
    """Make a series of the publisher, found by the words 'Tied Order'."""
    return Series.objects.create(
        name='Tied Order Series', sort_name=sort_name, year_began=year,
        country=publisher.country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates=str(year))


@pytest.fixture
def ordered_ids(country, language):
    """
    Make series found by one Advanced Query and return their ids in the
    order the results must list them: the series sorted last by name is
    made first and the one sorted first is made last, so their ids run
    against the form order; between them TIED_ROWS series with the same
    sort name and year, which only their ids can order.
    """
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1950)
    last = _series(publisher, language, 'Tied Order Series Z', 1950)
    tied = [_series(publisher, language, 'Tied Order Series M', 1960).id
            for _ in range(TIED_ROWS)]
    first = _series(publisher, language, 'Tied Order Series A', 1970)
    return [first.id] + sorted(tied) + [last.id]


# The form order of the series results: series name, then date.
QUERY = {'target': 'series', 'method': 'icontains', 'logic': 'False',
         'series': 'Tied Order', 'order1': 'series', 'order2': 'date'}


def _page_ids(client, page):
    """Return the ids of the series that a page of the results lists."""
    response = client.get(reverse('process_advanced_search'),
                          dict(QUERY, page=page))
    assert response.status_code == 200
    ids = []
    for found in re.findall(r'href="/series/(\d+)/"',
                            response.content.decode()):
        if int(found) not in ids:
            ids.append(int(found))
    return ids


@pytest.mark.django_db
def test_the_pages_list_tied_series_by_id(client, ordered_ids):
    """
    The two pages of the results list the series in the form order and
    the series of the same name and year by their id: each series once,
    the first 100 on the first page, the rest on the second.
    """
    first_page = _page_ids(client, 1)
    second_page = _page_ids(client, 2)

    assert first_page == ordered_ids[:100]
    assert second_page == ordered_ids[100:]


@pytest.mark.django_db
def test_the_csv_download_lists_the_rows_as_the_pages(client, member,
                                                      ordered_ids):
    """
    The CSV download of the results lists the series in the order of
    the pages: the form order, then the id.
    """
    client.force_login(member)

    response = client.get(reverse('process_advanced_search_csv'), QUERY)

    assert response.status_code == 200
    lines = list(csv.reader(io.StringIO(
        response.getvalue().decode('utf-8-sig'))))
    assert [int(line[0]) for line in lines[1:]] == ordered_ids


# For each target, a search that is valid on an empty catalog and the
# order its results must have: the terms of the chosen form order, then
# the id.
ORDERS = [
    ({'target': 'publisher', 'pub_name': 'x', 'order1': 'publisher',
      'order2': 'date'}, ['name', 'year_began', 'id']),
    ({'target': 'series', 'series': 'x', 'order1': 'series',
      'order2': 'date'}, ['sort_name', 'year_began', 'id']),
    ({'target': 'series', 'series': 'x'}, ['id']),
    ({'target': 'issue', 'series': 'x', 'order1': 'date'},
     ['key_date', 'sort_code', 'id']),
    ({'target': 'issue', 'series': 'x', 'order1': 'series',
      'order2': 'date'},
     ['series', 'sort_code', 'key_date', 'sort_code', 'id']),
    ({'target': 'sequence', 'title': 'x', 'order1': 'series',
      'order2': 'date'}, ['issue__series', 'issue__key_date', 'id']),
    ({'target': 'cover', 'series': 'x', 'order1': 'series',
      'order2': 'date'}, ['issue__series', 'issue__key_date', 'id']),
]


@pytest.mark.django_db
@pytest.mark.parametrize(('fields', 'expected'), ORDERS,
                         ids=['publisher', 'series', 'series-no-order',
                              'issue-date', 'issue-series', 'sequence',
                              'cover'])
def test_every_target_orders_its_results_by_id_last(fields, expected):
    """
    The results of each target follow the order chosen in the form and
    then the id, also when no order is chosen, so that no two rows tie.
    """
    request = RequestFactory().get(
        '/search/advanced/process/',
        dict({'method': 'icontains', 'logic': 'False'}, **fields))
    request.user = AnonymousUser()

    items, _target = do_advanced_search(request)

    assert list(items.query.order_by) == expected
