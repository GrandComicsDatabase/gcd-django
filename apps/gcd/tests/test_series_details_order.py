# -*- coding: utf-8 -*-
"""Tests of the order of the issues in the details of a series.

The columns Volume and Price of Series Details by Issue hold free text.
A click on their headers sorts the issues by the numbers in this text,
not by its characters. The values are of the kinds that the wiki page
Cover Price describes and that the catalog holds. Issues alike in the
sorted column keep a fixed order, so that no page repeats an issue.
"""

import pytest
from django.db import connection, reset_queries
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.stddata.models import Country, Language


@pytest.fixture
def series(db):
    """Return a new series with no issue."""
    country = Country.objects.get_or_create(
        id=913, defaults={'code': 'r3', 'name': 'Testland O'})[0]
    language = Language.objects.get_or_create(
        id=913, defaults={'code': 'r3', 'name': 'Testish O'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1965)
    return Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1965,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1965')


def _add(series, field, values):
    """Add one issue for each value of `field`, in the order of `values`."""
    for sort_code, value in enumerate(values, start=1):
        Issue.objects.create(number=str(sort_code), series=series,
                             sort_code=sort_code, **{field: value})


def _shown(client, series, field, sort):
    """Return the values of `field` in the order of the sorted page."""
    response = client.get(
        reverse('series_details', kwargs={'series_id': series.id}),
        {'sort': sort})
    assert response.status_code == 200
    return [getattr(row.record, field)
            for row in response.context['table'].page.object_list]


def test_volumes_sort_as_numbers(client, series):
    """A volume sorts by its first number, an empty one is last."""
    _add(series, 'volume', ('XVII', '10', '', '2', 'Anno 4', '1', '[3]'))

    assert _shown(client, series, 'volume', 'volume') == [
        '1', '2', '[3]', 'Anno 4', '10', 'XVII', '']
    assert _shown(client, series, 'volume', '-volume') == [
        'XVII', '10', 'Anno 4', '[3]', '2', '1', '']


def test_roman_volumes_sort_by_their_value(client, series):
    """
    A volume without digits sorts by its Roman numeral in capitals. A
    volume with neither is last in both directions.
    """
    volumes = ['I', 'II', 'C 3', 'Anno IV', 'V', 'VIII', 'A\xf1o IX',
               '10', 'Vol. XIV', 'XV [15]', 'XVII', 'v. XIX', 'XL',
               'XLIV', '45', 'LV [55]', 'XC', 'CD', 'CMXCIX',
               'MCMLXXXIV', 'MMXXVI']
    no_number = ['IIII', 'VX', 'One', 'mix', 'A', '?']
    _add(series, 'volume', no_number + volumes[::-1])

    assert _shown(client, series, 'volume', 'volume') == volumes + no_number
    assert _shown(client, series, 'volume', '-volume') == (
        volumes[::-1] + no_number[::-1])


@pytest.mark.parametrize('sort, numbers', (
    ('volume', ['b', 'c', 'a']), ('-volume', ['a', 'c', 'b'])))
def test_issues_of_a_volume_keep_the_series_order(client, series, sort,
                                                  numbers):
    """The issues of one volume follow the sort code in both directions."""
    for number, sort_code, volume in (('c', 3, '9'), ('a', 1, '10'),
                                      ('b', 2, '9')):
        Issue.objects.create(number=number, series=series,
                             sort_code=sort_code, volume=volume)

    assert _shown(client, series, 'number', sort) == numbers


def test_prices_sort_as_amounts_of_a_currency(client, series):
    """
    A price sorts by currency and amount. A free issue comes before every
    price, an issue without an amount is last.
    """
    _add(series, 'price', ('[none]', '13.99 USD', '', '9.99 USD; 12.99 CAD',
                           '3,50 EUR DE', '0.00 Free', '2.00 USD',
                           '[10.50 USD]'))

    assert _shown(client, series, 'price', 'price') == [
        '0.00 Free', '3,50 EUR DE', '2.00 USD', '9.99 USD; 12.99 CAD',
        '[10.50 USD]', '13.99 USD', '', '[none]']
    assert _shown(client, series, 'price', '-price') == [
        '13.99 USD', '[10.50 USD]', '9.99 USD; 12.99 CAD', '2.00 USD',
        '3,50 EUR DE', '0.00 Free', '[none]', '']


def test_pounds_shillings_and_pence_sort_with_the_decimal_pounds(client,
                                                                 series):
    """12 pence are a shilling and 20 shillings are a pound."""
    _add(series, 'price', ('0.15 GBP', '2/6 [0-2-6 GBP]', '1/- [0-1-0 GBP]',
                           '1/1/- [1-1-0 GBP]', '0.05 GBP',
                           '10d [0-0-10 GBP]'))

    # 0.05 pounds are one shilling: the same amount, so by the text
    assert _shown(client, series, 'price', 'price') == [
        '10d [0-0-10 GBP]', '0.05 GBP', '1/- [0-1-0 GBP]',
        '2/6 [0-2-6 GBP]', '0.15 GBP', '1/1/- [1-1-0 GBP]']


@pytest.mark.parametrize('prices', (
    # a third decimal still counts
    ('0.03 GBP', '[0.034 GBP]', '0.035 GBP', '0.04 GBP'),
    # the decimal mark can be a comma
    ('0,075 NLG', '2,20 NLG', '2,210 NLG; 40 BEF', '[2,25 NLG]'),
    # two spaces before the currency
    ('9.99  USD', '10.99 USD', '12.99  USD; 14.99 CAD'),
))
def test_marks_in_the_amount(client, series, prices):
    """The decimals of an amount count, after a point or a comma."""
    _add(series, 'price', prices[1:] + prices[:1])

    assert _shown(client, series, 'price', 'price') == list(prices)
    assert _shown(client, series, 'price', '-price') == list(prices[::-1])


@pytest.mark.parametrize('field, value', (
    ('title', 'Special'), ('page_count', 36),
    ('indicia_frequency', 'monthly'), ('isbn', '9780306406157'),
    ('barcode', '977112345600301'), ('rating', 'All Ages'),
    ('volume', '9'), ('volume', '?'), ('price', '1.00 USD'),
    ('price', '[none]'), ('key_date', '1990-05-00'), ('key_date', '')))
def test_issues_alike_in_a_column_have_a_fixed_order(client, series, field,
                                                     value):
    """The issues with one value follow the sort code in both directions."""
    for number, sort_code in (('c', 3), ('a', 1), ('b', 2)):
        Issue.objects.create(number=number, series=series,
                             sort_code=sort_code, **{field: value})

    assert _shown(client, series, 'number', field) == ['a', 'b', 'c']
    assert _shown(client, series, 'number', '-' + field) == ['c', 'b', 'a']


@pytest.mark.parametrize('sort', ('volume', '-volume', 'price', '-price'))
def test_a_sort_runs_no_query_more(client, series, sort):
    """The sorted page runs the queries of the page in its first order."""
    _add(series, 'volume', ('10', '2'))
    url = reverse('series_details', kwargs={'series_id': series.id})
    # the first page also fills the caches of the site
    client.get(url)
    counts = []
    for data in ({}, {'sort': sort}):
        # the log holds a limited number of queries: start it empty
        reset_queries()
        with CaptureQueriesContext(connection) as context:
            assert client.get(url, data).status_code == 200
        counts.append(len(context.captured_queries))

    assert counts[0] == counts[1]


@pytest.mark.parametrize('sort, value', (
    ('volume', '9'), ('price', '1.00 USD'), ('page_count', 36)))
def test_the_pages_of_a_sort_show_each_issue_once(client, series, sort,
                                                  value):
    """A sort of a series with four pages repeats no issue, nor omits one."""
    Issue.objects.bulk_create(
        Issue(number=str(sort_code), series=series, sort_code=sort_code,
              **{sort: value}) for sort_code in range(1, 1601))

    numbers = []
    for page in range(1, 5):
        response = client.get(
            reverse('series_details', kwargs={'series_id': series.id}),
            {'sort': sort, 'page': page})
        assert response.status_code == 200
        numbers += [int(row.record.number)
                    for row in response.context['table'].page.object_list]

    assert sorted(numbers) == list(range(1, 1601))
