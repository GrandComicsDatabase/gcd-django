"""The list of the indicia publishers of a publisher.

The page reads the countries that its rows show with the list, so its
number of queries does not grow with the number of rows.
"""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import IndiciaPublisher, Publisher
from apps.stddata.models import Country

# The rows of a page of the list.
PAGE = 100
# The country and the name of one row, as the table writes them.
ROW = re.compile(r'flags/(\w+)\.png"[^>]*>\s*<a [^>]*>(Test Press [^<]*)<')


def _country(number):
    """Return a country of its own for each number."""
    return Country.objects.get_or_create(
        code='q%d' % number, defaults={'name': 'Testland %d' % number})[0]


@pytest.fixture
def publisher(db):
    """A publisher with no indicia publisher."""
    return Publisher.objects.create(name='Test Publisher',
                                    country=_country(0), year_began=1960)


def _add(publisher, name, country, **values):
    """Add an indicia publisher to the publisher."""
    return IndiciaPublisher.objects.create(
        name='Test Press %s' % name, parent=publisher,
        country=_country(country), **values)


def _page(client, publisher, query=''):
    """Return the (country, name) of each row and the queries of the page."""
    url = publisher.get_absolute_url() + 'indicia_publishers/'
    with CaptureQueriesContext(connection) as context:
        response = client.get(url + query)
    assert response.status_code == 200
    rows = [(code, name.replace('Test Press ', ''))
            for code, name in ROW.findall(response.content.decode())]
    return rows, len(context.captured_queries)


def test_queries_do_not_grow_with_the_rows(client, publisher):
    """The page with 5 rows of 5 countries runs the queries of 1 row."""
    _add(publisher, 'A', 1)
    # the first page also fills the caches of the site
    _page(client, publisher)
    rows, one_row = _page(client, publisher)
    assert len(rows) == 1
    for number, name in enumerate('BCDE', 2):
        _add(publisher, name, number)

    rows, five_rows = _page(client, publisher)

    assert len(rows) == 5
    assert five_rows == one_row


@pytest.mark.parametrize(('query', 'names'), (
    ('', 'AMZ'),
    ('?sort=name', 'AMZ'),
    ('?sort=-name', 'ZMA'),
    ('?sort=chrono', 'ZAM'),
    ('?sort=-issue_count', 'MZA'),
    ('?sort=issue_count', 'AZM'),
))
def test_each_row_shows_its_own_country(client, publisher, query, names):
    """
    Each sort puts the rows in its order, each with its own country and
    not that of the publisher; a deleted one is not listed.
    """
    _add(publisher, 'M', 1, year_began=1980, issue_count=9)
    _add(publisher, 'A', 2, year_began=1970, issue_count=1)
    _add(publisher, 'Z', 3, year_began=1965, issue_count=5)
    _add(publisher, 'D', 4, year_began=1960, issue_count=7, deleted=True)
    countries = {'M': 'q1', 'A': 'q2', 'Z': 'q3'}

    rows, _ = _page(client, publisher, query)

    assert rows == [(countries[name], name) for name in names]


def test_the_second_page_shows_the_rest(client, publisher):
    """The page after the first shows the rows left, with the country."""
    for number in range(PAGE + 3):
        _add(publisher, '%03d' % number, 1 + number % 5)

    first, _ = _page(client, publisher)
    rows, _ = _page(client, publisher, '?page=2')

    assert len(first) == PAGE
    assert rows == [('q%d' % (1 + number % 5), '%03d' % number)
                    for number in range(PAGE, PAGE + 3)]
