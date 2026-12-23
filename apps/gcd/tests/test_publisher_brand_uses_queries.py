"""Tests of the queries of the list of the brand uses of a publisher.

The list /publisher/N/brand_uses/ shows for each use its emblem, the
image of the emblem, its brand groups and the publishers of these groups.
It loads them with the uses, so its number of queries does not grow with
the number of rows. Its order is unique: rows with the same values in
the sort columns come in the order of their ids, so a row is on the same
page at each request.
"""

from html import unescape
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Brand, BrandGroup, BrandUse, Issue,
                             Publisher, Series)
from apps.stddata.models import Country, Language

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


@pytest.mark.parametrize('sort', ['chrono', 'year_began', '-year_began',
                                  'name', '-name', 'issue_count',
                                  '-issue_count'])
def test_rows_with_the_same_values_come_in_the_order_of_their_ids(
        client, publisher, sort):
    """
    130 uses of one emblem in one year have the same values in all the
    sort columns. In each order of the list, its two pages of 100 rows
    show each use once, in the order of their ids.
    """
    emblem = Brand.objects.create(name=NAME + ' Emblem', year_began=1965)
    BrandUse.objects.bulk_create(
        [BrandUse(publisher=publisher, emblem=emblem, year_began=1970,
                  notes='Same values use %d;' % number)
         for number in range(1, 131)])
    in_id_order = list(BrandUse.objects.filter(publisher=publisher)
                       .order_by('id').values_list('notes', flat=True))

    shown = []
    for page in (1, 2):
        response = client.get(publisher.get_absolute_url() +
                              'brand_uses/?sort=%s&page=%d' % (sort, page))
        assert response.status_code == 200
        shown += re.findall(r'Same values use \d+;',
                            response.content.decode())

    assert shown == in_id_order


# the sorts of the list: no sort (by name), the link of the publisher
# page (chrono) and the column titles
SORTS = [None, 'chrono', 'name', '-name', 'year_began', '-year_began',
         'issue_count', '-issue_count']


def _rows(client, publisher, sort):
    """Return the response of the list in the sort and its rows."""
    address = publisher.get_absolute_url() + 'brand_uses/'
    if sort:
        address += '?sort=' + sort
    response = client.get(address)
    assert response.status_code == 200
    return response, response.context['table'].paginated_rows


@pytest.mark.parametrize('sort, expected', [
    (None, 'AMZ'), ('name', 'AMZ'), ('-name', 'ZMA'),
    ('chrono', 'MZA'), ('year_began', 'MZA'), ('-year_began', 'AZM'),
    ('issue_count', 'MAZ'), ('-issue_count', 'ZAM')])
def test_each_sort_puts_the_rows_in_its_order(client, publisher, sort,
                                              expected):
    """
    Three uses differ in the name of their emblem, the year they began
    and the number of their issues at the publisher. Each sort puts them
    in the order of its column, up or down.
    """
    series = Series.objects.create(
        name=NAME + ' Series', sort_name=NAME + ' Series', year_began=1970,
        country=_country(), publisher=publisher,
        language=Language.objects.get_or_create(
            code='zz', defaults={'name': 'Usish'})[0],
        is_comics_publication=True, has_gallery=False, issue_count=3)
    uses = {}
    # letter of the emblem name, year began, issues inside the years
    for letter, year, issues in (('M', 1970, 0), ('A', 1990, 1),
                                 ('Z', 1980, 2)):
        emblem = Brand.objects.create(name='%s Ordered Emblem' % letter,
                                      year_began=year)
        uses[letter] = BrandUse.objects.create(
            publisher=publisher, emblem=emblem, year_began=year)
        for number in range(issues):
            issue = Issue.objects.create(
                number='%s%d' % (letter, number), series=series,
                sort_code=Issue.objects.count(),
                key_date='%d-01-00' % (year + 1))
            issue.brand_emblem.add(emblem)

    response, rows = _rows(client, publisher, sort)

    by_id = {use.pk: letter for letter, use in uses.items()}
    assert ''.join(by_id[row.record.pk] for row in rows) == expected
    page = response.content.decode()
    for letter, number in (('M', 0), ('A', 1), ('Z', 2)):
        assert 'href="%s">%d</a>' % (uses[letter].get_absolute_url(),
                                     number) in page


@pytest.mark.parametrize('sort', SORTS)
def test_the_values_of_the_order_tell_every_two_rows_apart(
        client, publisher, sort):
    """
    The values by which the list orders its rows differ for every two
    rows, also for 130 uses of one emblem that began in one year
    (maintainer rule D4: orders are unique), so the database cannot put
    rows with the same values in one order at a request and in another
    at the next.
    """
    emblem = Brand.objects.create(name=NAME + ' Emblem', year_began=1965)
    BrandUse.objects.bulk_create(
        [BrandUse(publisher=publisher, emblem=emblem, year_began=1970)
         for number in range(130)])

    response, _ = _rows(client, publisher, sort)

    ordered = response.context['table'].data.data
    fields = [field.lstrip('-') for field in ordered.query.order_by]
    values = list(ordered.values_list(*fields))
    assert len(values) == 130
    assert len(set(values)) == len(values), fields
