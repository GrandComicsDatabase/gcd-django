"""Tests of the queries of the list of the brand uses of a publisher.

The list /publisher/N/brand_uses/ shows for each use its emblem, the
image of the emblem, its brand groups and the publishers of these groups.
It loads them with the uses, so its number of queries does not grow with
the number of rows.
"""

from html import unescape

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Brand, BrandGroup, BrandUse, Publisher
from apps.stddata.models import Country

NAME = 'Brand Use Query Test'


def _country():
    """Return the country of the records of the tests."""
    return Country.objects.get_or_create(
        code='zz-buq', defaults={'name': 'Testland B'})[0]


@pytest.fixture
def publisher(db):
    """The publisher of the list."""
    return Publisher.objects.create(name=NAME, country=_country(),
                                    year_began=1965)


def _use(publisher, number):
    """
    Add a use of a new emblem at `publisher`; the emblem is in a group of
    `publisher` and in a group of another publisher.
    """
    other = Publisher.objects.create(name='Other Publisher %d' % number,
                                     country=_country(), year_began=1965)
    emblem = Brand.objects.create(name='%s Emblem %d' % (NAME, number),
                                  year_began=1965)
    for letter, parent in (('A', publisher), ('B', other)):
        emblem.group.add(BrandGroup.objects.create(
            name='Group %s %d' % (letter, number), parent=parent,
            year_began=1965))
    BrandUse.objects.create(publisher=publisher, emblem=emblem,
                            year_began=1965)


def _queries(client, publisher, rows):
    """Return the number of queries of the list, which shows the rows."""
    with CaptureQueriesContext(connection) as context:
        response = client.get(publisher.get_absolute_url() + 'brand_uses/')
    assert response.status_code == 200
    page = response.content.decode()
    places = [page.find('%s Emblem %d' % (NAME, number))
              for number in range(1, rows + 1)]
    assert -1 not in places
    # the rows are in the order of the names of their emblems
    assert places == sorted(places)
    # the group of the other publisher names it after the group
    assert page.count('>Other Publisher ') == rows
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_rows(client, publisher):
    """The list with 5 rows runs the queries of the list with 1."""
    _use(publisher, 1)
    # the first page also fills the caches of the site
    _queries(client, publisher, 1)
    one_row = _queries(client, publisher, 1)
    for number in range(2, 6):
        _use(publisher, number)

    five_rows = _queries(client, publisher, 5)

    assert five_rows == one_row


def test_the_list_counts_its_rows_without_their_issues(client, publisher):
    """
    The pages of the list count the uses of the publisher alone: the count
    does not join the issues of their emblems, which only the numbers of
    issues of the rows need.
    """
    for number in (1, 2):
        _use(publisher, number)

    with CaptureQueriesContext(connection) as context:
        response = client.get(publisher.get_absolute_url() + 'brand_uses/')

    assert response.status_code == 200
    text = ' '.join(unescape(response.content.decode()).split())
    assert "1 to 2 of 2 publisher's brand emblems" in text
    counts = [query['sql'] for query in context.captured_queries
              if query['sql'].startswith('SELECT COUNT(*)')]
    assert counts
    assert [sql for sql in counts if 'gcd_issue' in sql] == []
