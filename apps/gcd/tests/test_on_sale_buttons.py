"""
The buttons above the weekly and the monthly on-sale lists: "Switch to
Weekly", "Switch to Monthly" and "Show With / Without Variants".
"""

from html.parser import HTMLParser

import pytest

from apps.gcd.models import Issue, Publisher, Series
from apps.stddata.models import Country, Language


@pytest.fixture
def series(db):
    """
    A series with one issue: the monthly list reads the years to choose
    from in the oldest on-sale date.
    """
    country = Country.objects.get_or_create(
        code='zz', defaults={'name': 'Test Country'})[0]
    language = Language.objects.get_or_create(
        code='zz', defaults={'name': 'Test Language'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=2020)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', publisher=publisher,
        country=country, language=language, year_began=2020)
    Issue.objects.create(series=series, number='1', sort_code=1,
                         on_sale_date='2020-01-15')
    return series


class _Buttons(HTMLParser):
    """Collect the address of each button that is inside a link."""

    def __init__(self, page):
        """Read the page; found is {text of the button: address}."""
        super().__init__()
        self.found, self.link, self.in_button = {}, None, False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        """Remember the link, and whether a button is open."""
        if tag == 'a':
            self.link = dict(attrs)['href']
        elif tag == 'button':
            self.in_button = True

    def handle_endtag(self, tag):
        """Forget the link or the button that ends."""
        if tag == 'a':
            self.link = None
        elif tag == 'button':
            self.in_button = False

    def handle_data(self, data):
        """Keep the address of the button with this text."""
        if self.link and self.in_button and data.strip():
            self.found[data.strip()] = self.link


def _button(client, address, text):
    """Return the address that a button opens on the page of a list."""
    response = client.get(address)
    assert response.status_code == 200
    return _Buttons(response.content.decode()).found[text]


# The year has its first ISO week from Monday 4 January 2021, 3 January
# 2022, 2 January 2023, 4 January 2027 and 3 January 2028. December 2026
# begins on a Tuesday and June 2026 on a Monday.
MONTHS = [((2021, 1), (2021, 1)),
          ((2022, 1), (2022, 1)),
          ((2023, 1), (2023, 1)),
          ((2027, 1), (2027, 1)),
          ((2028, 1), (2028, 1)),
          ((2026, 12), (2026, 50)),
          ((2026, 6), (2026, 24))]


@pytest.mark.parametrize('month, week', MONTHS)
def test_switch_to_weekly_opens_a_week_of_the_month(client, series, month,
                                                    week):
    """
    The week has the year of its own date: the first days of January can
    be in the last week of the ISO year before.
    """
    assert _button(client, '/on_sale_monthly/%d/month/%d/' % month,
                   'Switch to Weekly') == '/on_sale_weekly/%d/week/%d/' % week


@pytest.mark.parametrize('month', [month for month, _ in MONTHS])
def test_weekly_and_then_monthly_lead_back_to_the_month(client, series,
                                                        month):
    """The two switch buttons, one after the other, open the same month."""
    address = '/on_sale_monthly/%d/month/%d/' % month
    weekly = _button(client, address, 'Switch to Weekly')
    assert _button(client, weekly, 'Switch to Monthly') == address


@pytest.mark.parametrize('week, month', [((2026, 1), (2025, 12)),
                                         ((2026, 53), (2026, 12)),
                                         ((2027, 1), (2027, 1))])
def test_switch_to_monthly_opens_the_month_of_the_monday(client, series, week,
                                                         month):
    """
    A week goes to the month and the year of its Monday, 29 December 2025
    for the first week of 2026.
    """
    assert _button(
        client, '/on_sale_weekly/%d/week/%d/' % week,
        'Switch to Monthly') == '/on_sale_monthly/%d/month/%d/' % month


# The address of a list with and without the date in it, and the button
# that opens the other list.
LISTS = [('/on_sale_weekly/', 'Switch to Monthly'),
         ('/on_sale_weekly/2026/week/45/', 'Switch to Monthly'),
         ('/on_sale_monthly/', 'Switch to Weekly'),
         ('/on_sale_monthly/2026/month/11/', 'Switch to Weekly')]


@pytest.mark.parametrize('address, text', LISTS)
def test_switch_keeps_the_choice_of_variants(client, series, address, text):
    """
    From a list without variants the other list opens without them, from
    a list with variants with them.
    """
    assert not _button(client, address, text).endswith('/no_variant/')
    assert _button(client, address + 'no_variant/',
                   text).endswith('/no_variant/')
