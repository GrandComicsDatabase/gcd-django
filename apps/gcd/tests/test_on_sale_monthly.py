# -*- coding: utf-8 -*-
"""The years to choose from on the page of the issues on-sale in a month."""

from datetime import date

import pytest
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.stddata.models import Country, Language


@pytest.fixture
def series(db):
    """A test series for the issues."""
    country = Country.objects.get_or_create(
      id=947, defaults={'code': 'n9', 'name': 'Testland S'})[0]
    language = Language.objects.get_or_create(
      id=947, defaults={'code': 'n9', 'name': 'Testish S'})[0]
    return Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1950,
      country=country, language=language, is_comics_publication=True,
      publication_dates='1950',
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1950))


# An on-sale date as stored for an unknown year with a known month and day,
# and for a year known only in part.
@pytest.mark.parametrize('partial_date', ['????-05-01', '195?-05'])
def test_years_start_after_dates_without_a_full_year(client, series,
                                                     partial_date):
    """
    A date without a full year, which sorts before the full dates, leaves
    the years to choose from to the oldest date with a full year; they run
    down from next year to its year, that year included.
    """
    Issue.objects.create(number='1', series=series, sort_code=1,
                         publication_date='1950', key_date='1950-05-00',
                         on_sale_date=partial_date)
    Issue.objects.create(number='2', series=series, sort_code=2,
                         publication_date='1950', key_date='1950-05-00',
                         on_sale_date='1950-05-01')

    response = client.get(reverse('on_sale_monthly',
                                  kwargs={'year': 1950, 'month': 5}))

    assert response.status_code == 200
    assert response.context['years'] == range(
      date.today().year + 1, 1949, -1)
