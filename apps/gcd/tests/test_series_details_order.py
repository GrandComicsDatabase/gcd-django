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
               'XLIV', '45', 'LV [55]', 'XC', '100', 'CD', '500',
               'CMXCIX', 'MCMLXXXIV', 'MMXXVI']
    no_number = ['IIII', 'VX', 'One', 'mix', 'A', '?', 'CCCC']
    _add(series, 'volume', no_number + volumes[::-1])

    assert _shown(client, series, 'volume', 'volume') == volumes + no_number
    assert _shown(client, series, 'volume', '-volume') == (
        volumes[::-1] + no_number[::-1])


def test_volumes_sort_by_the_right_number(client, series):
    """
    The number in brackets after a misprint is the volume, "24 [34]" is
    34. A digit of double width counts as a digit.
    """
    volumes = ['[3]', '13', '1\uff14', 'XV [15]', '17', '17 [18]',
               '28 [23]', '25 [Limited Edition]', '33', '24 [34]', '35',
               '28 [38]', '100', '9999999999', '10000000000',
               '99999999999999999999']
    _add(series, 'volume', ['', '?'] + volumes[::-1])

    assert _shown(client, series, 'volume', 'volume') == volumes + ['', '?']
    assert _shown(client, series, 'volume', '-volume') == (
        volumes[::-1] + ['?', ''])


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


def test_prices_sort_by_the_first_amount(client, series):
    """
    A price sorts by its first amount, whatever the currency. A free issue
    comes before every price, an issue without an amount is last.
    """
    _add(series, 'price', ('[none]', '13.99 USD', '', '9.99 USD; 12.99 CAD',
                           '3,50 EUR DE', '0.00 Free', '2.00 USD',
                           '[10.50 USD]'))

    assert _shown(client, series, 'price', 'price') == [
        '0.00 Free', '2.00 USD', '3,50 EUR DE', '9.99 USD; 12.99 CAD',
        '[10.50 USD]', '13.99 USD', '', '[none]']
    assert _shown(client, series, 'price', '-price') == [
        '13.99 USD', '[10.50 USD]', '9.99 USD; 12.99 CAD', '3,50 EUR DE',
        '2.00 USD', '0.00 Free', '[none]', '']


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
    # half pennies: the three in the middle are one amount, so by the text
    ('0.03 GBP', '[0.034 GBP]', '0.03 1/2 GBP', '0.03.5 GBP',
     '0.03\xbd GBP', '0.04 GBP'),
    ('4d [0-0-4 GBP]', '4 1/2d [0-0-4 1/2 GBP]', '4.5D [0-0-4-5 GBP]',
     '4\xbdd [0-0-4\xbd GBP]', '5D [0-0-5 GBP]', '6d [0-0-6 GBP]',
     '6\xbdd [0-0-6\xbd GBP]', '5p [0.05 GBP]'),
    # points or slashes between pounds, shillings and pence
    ('0.05 GBP', '1/- [0-1-0 GBP]', '1/6 [0.1.6 GBP]', '1/9 [0-1-9 GBP]',
     '2/- [0/2/0 GBP]', '2/6 0-2-6 GBP'),
    # the decimal mark can be a colon
    ('0,60 SEK', '0:85 SEK', '1,50 SEK', '1:65 SEK; 1:65 FIM', '1.75 SEK'),
    # a space as decimal mark, and no code of a currency
    ('0.00 FREE', '0.00 GRATIS', '0.99 US', '2 95 USD', '3.99 US',
     '3.99 USD'),
    ('300,00 ITL', '695 PTAS; 4.18 EUR', '2200', '2200 ITL', '3.500',
     '3500 ITL', '3.800', '4900 ITL', '9.900 ITL'),
    # two marks before the decimals, and an apostrophe
    ('1,35 NLG; 23 BEF', '1, 90 NLG; 40 BEF', '2.25 USD', "2'50 ESP"),
    # no 0 before the mark, and new pence before the pounds
    ('0.05 USD', '6p [0.06 GBP]', '.10 USD', '12p [0.12 GBP]',
     '0.25 USD', '0.40 USD'),
    # only the first price counts
    ('9d [0-0-9 GBP]', '0.10 USD; 9d [0-0-9 GBP]',
     '0.25 USD; 2/- [0-2-0 GBP]'),
    ("2'50 ESP", '2.95; 1.75 GBP; 3.50 CAD', 'DEM 3,20; 22 ATS; 3 CHF',
     '[10.00] See notes'),
    # three digits are decimals after a lone 0 and in some currencies
    ('0.125 USD', '2,210 NLG', '7.000 MXN', '9.990 BGN', '1,000 CR',
     '15,000 BRZ'),
))
def test_marks_in_the_amount(client, series, prices):
    """An amount counts whole, whatever the marks that it is written with."""
    _add(series, 'price', prices[1:] + prices[:1])

    assert _shown(client, series, 'price', 'price') == list(prices)
    assert _shown(client, series, 'price', '-price') == list(prices[::-1])


@pytest.mark.parametrize('prices', (
    # a point, a comma or a space can stand before the last three digits
    ('4900 ITL', '5,000.00 ITL', '6000 ITL', '9.900 ITL', '10 000 ITL',
     '[12000 ITL]', '17.000 ITL', '[20.000 ITL]'),
    ('[10000 LIT]', '28.000 LIT', '30.000 LIT'),
    ('800 LIR', '8.000 LIR', '15.000 LIR'),
    ('975 ESP', '1250 ESP', '[1.295 ESP]', '1,495 ESP; 8,99 EUR',
     '1650 ESP', '1.995 ESP; 11,99 EUR'),
    ('379 JPY', '594 JPY', '1.265 JPY', '1,500 JPY'),
    ('900 JPN', '1,900 JPN', '2,500 JPN'),
    ('900 ARA', '9,500 ARA', '12,500 ARA'),
    ('900 HRD', '10.000 HRD'),
    ('900 VND', '16.000 VND', '50.000 VND'),
    ('1500 YUM', '2200 YUM', '10000 YUM', '20 000 YUM', '35.000 YUM'),
    # more marks than one
    ('900 TRY', '500.000 TRY', '750.000 TRY', '9.000.000 TRY'),
    ('8,50 BRE', '3.550,00 BRE', '6000 BRE'),
    ('12.5 USD', '1,500.00 USD (1.50 USD)', '150,000.00 USD (1.50 USD)'),
))
def test_marks_for_thousands(client, series, prices):
    """
    A mark before three digits is no decimal mark, but for the exceptions
    of test_three_decimals_are_no_thousands.
    """
    _add(series, 'price', prices[1:] + prices[:1])

    assert _shown(client, series, 'price', 'price') == list(prices)
    assert _shown(client, series, 'price', '-price') == list(prices[::-1])


@pytest.mark.parametrize('prices', (
    ('0.125 USD', '1.00 USD', '12.5 USD'),
    ('7.000 MXN', '9.00 MXN; 1.25 USD', '9.000 MXN; 1.25 USD', '31.00 MXN'),
    ('9.990 BGN', '11.99 BGN'),
    ('5,000 DEM; 5,50 CHF; 35 ATS', '5,50 DEM'),
    ('19,750 DKK', '24,50 DKK'),
    ('5,50 NLG', '5,595 NLG; 123 BEF', '5,95 NLG; 123 BEF'),
    ('180,000 BRB', '1700 BRB'),
    ('7.000 BRC', '50,00 BRC; 65,00 BRC'),
    ('0.100 TRL', '0.350 TRL', '30 TRL'),
))
def test_three_decimals_are_no_thousands(client, series, prices):
    """
    Three digits after a mark are decimals after a lone 0, and in the
    currencies with prices of three decimals.
    """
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
