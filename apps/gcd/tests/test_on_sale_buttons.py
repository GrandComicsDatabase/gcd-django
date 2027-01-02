"""
The buttons above the weekly and the monthly on-sale lists: "Switch to
Weekly", "Switch to Monthly" and "Show With / Without Variants".
"""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit

import polib
import pytest
from django.contrib.auth.models import User

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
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
            self.link = dict(attrs).get('href')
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


def _issues(client, address):
    """Return the numbers of the test series that a list shows."""
    response = client.get(address)
    assert response.status_code == 200
    ids = re.findall(r'href="/issue/(\d+)/', response.content.decode())
    return set(Issue.objects.filter(id__in=ids)
                            .values_list('number', flat=True))


@pytest.mark.parametrize('variants', ['', 'no_variant/'])
@pytest.mark.parametrize('with_day', [True, False])
@pytest.mark.parametrize('month, week', [((2023, 1), (2023, 1)),
                                         ((2023, 6), (2023, 23)),
                                         ((2023, 12), (2023, 49))])
def test_dates_without_a_day_or_a_month(client, series, month, week,
                                        with_day, variants):
    """
    The monthly list shows the issues without a day in their date, the
    weekly list does not, and none shows a date without a month. The
    buttons go from the month to its week and back, also when that week
    has no issues.
    """
    dates = {'year': '%d' % month[0], 'no month': '%d-??-08' % month[0],
             'no day': '%d-%02d' % month}
    if with_day:
        dates['day'] = '%d-%02d-08' % month
    for sort_code, (number, on_sale) in enumerate(dates.items(), 2):
        issue = Issue.objects.create(
            series=series, number=number, sort_code=sort_code * 2,
            on_sale_date=on_sale)
        Issue.objects.create(
            series=series, number=number + ' variant', variant_of=issue,
            sort_code=sort_code * 2 + 1, on_sale_date=on_sale)
    of_week = {'day'} if with_day else set()
    of_month = of_week | {'no day'}
    if not variants:
        of_week = of_week | {number + ' variant' for number in of_week}
        of_month = of_month | {number + ' variant' for number in of_month}
    monthly = '/on_sale_monthly/%d/month/%d/' % month
    weekly = '/on_sale_weekly/%d/week/%d/' % week
    show = 'Show With Variants' if variants else 'Show Without Variants'
    other = '' if variants else 'no_variant/'

    assert _issues(client, monthly + variants) == of_month
    assert _issues(client, weekly + variants) == of_week
    assert _button(client, monthly + variants,
                   'Switch to Weekly') == weekly + variants
    assert _button(client, weekly + variants,
                   'Switch to Monthly') == monthly + variants
    assert _button(client, monthly + variants, show) == monthly + other
    assert _button(client, weekly + variants, show) == weekly + other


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


def _query(address):
    """Return the pairs of name and value in the query of an address."""
    return parse_qsl(urlsplit(address).query, keep_blank_values=True)


@pytest.mark.parametrize('variants', ['', 'no_variant/'])
@pytest.mark.parametrize('address, text', LISTS)
def test_buttons_keep_the_filters_and_the_order(client, series, address,
                                                text, variants):
    """
    Each button carries the filters, a filter of two values too, and the
    order. The page number stays behind: the other list has other pages.
    """
    other = Country.objects.get_or_create(
        code='zy', defaults={'name': 'Other Country'})[0]
    query = [('country', str(series.country_id)), ('country', str(other.id)),
             ('publisher', str(series.publisher_id)), ('sort', '-issue')]
    page = '%s%s?%s' % (address, variants,
                        urlencode(query[:2] + [('page', '2')] + query[2:]))
    show = 'Show With Variants' if variants else 'Show Without Variants'

    assert sorted(_query(_button(client, page, text))) == sorted(query)
    assert sorted(_query(_button(client, page, show))) == sorted(query)


@pytest.mark.parametrize('address, text', LISTS)
def test_the_box_of_the_other_site_names_the_list(client, series, address,
                                                  text):
    """The box beside the buttons names the list that it opens."""
    shown, other = 'Weekly', 'Monthly'
    if 'monthly' in address:
        shown, other = other, shown
    page = client.get(address).content.decode()

    assert '%s on-sale list at my.comics.org' % shown in page
    assert '%s on-sale list at' % other not in page


# The texts of a list as their msgids, with test translations. In the last
# two the name of the site stands first, as a language can need.
GERMAN = {
    'Show Without Variants': 'Ohne Varianten zeigen',
    'Show With Variants': 'Mit Varianten zeigen',
    'Switch to Weekly': 'Zur Woche wechseln',
    'Switch to Monthly': 'Zum Monat wechseln',
    'Weekly on-sale list at %(site)s': 'Auf %(site)s: Liste der Woche',
    'Monthly on-sale list at %(site)s': 'Auf %(site)s: Liste des Monats'}


@pytest.mark.parametrize('address, switch, box', [
    ('/on_sale_weekly/2026/week/45/', 'Zum Monat wechseln',
     'Auf my.comics.org: Liste der Woche'),
    ('/on_sale_monthly/2026/month/11/', 'Zur Woche wechseln',
     'Auf my.comics.org: Liste des Monats')])
@pytest.mark.parametrize('variants, show', [
    ('', 'Ohne Varianten zeigen'), ('no_variant/', 'Mit Varianten zeigen')])
def test_buttons_and_box_are_in_the_language_of_the_page(
        client, series, settings, tmp_path, address, switch, box, variants,
        show):
    """
    Each button and the box of the other site is one whole text: a
    translation replaces all of it and can move the name of the site.
    """
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    for msgid, msgstr in GERMAN.items():
        catalog.append(polib.POEntry(msgid=msgid, msgstr=msgstr))
    folder = tmp_path / 'de' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]

    page = client.get(address + variants + '?lang=de').content.decode()

    buttons = _Buttons(page).found
    assert show in buttons and switch in buttons
    assert not set(GERMAN) & set(buttons)
    assert '>%s</a>' % box in page
    assert 'on-sale list at' not in page


# A hand-written address can name a date that its own list does not read.
# The other list reads it: "week" without "year" is an error there, "month"
# without "year" opens the month of today, and a full date opens that date.
UNREAD_DATES = [
    ('/on_sale_weekly/', 'Switch to Monthly', 'year=2022&month=6'),
    ('/on_sale_weekly/2026/week/45/', 'Switch to Monthly',
     'year=2022&month=6'),
    ('/on_sale_weekly/2026/week/45/', 'Switch to Monthly', 'month=6'),
    ('/on_sale_monthly/', 'Switch to Weekly', 'week=5'),
    ('/on_sale_monthly/2026/month/11/', 'Switch to Weekly', 'week=5'),
    ('/on_sale_monthly/2026/month/11/', 'Switch to Weekly',
     'year=2022&week=5')]


@pytest.mark.parametrize('variants', ['', 'no_variant/'])
@pytest.mark.parametrize('address, text, unread', UNREAD_DATES)
def test_buttons_leave_a_date_in_the_query_behind(client, series, address,
                                                  text, unread, variants):
    """
    The path of a button names the list to open: the button carries the
    filters and the order, and no date, and it opens that list.
    """
    query = [('country', str(series.country_id)), ('sort', '-issue')]
    page = '%s%s?%s&%s' % (address, variants, unread, urlencode(query))
    show = 'Show With Variants' if variants else 'Show Without Variants'

    for name in (text, show):
        button = _button(client, page, name)
        assert _query(button) == query
        assert client.get(button).status_code == 200


@pytest.mark.parametrize('address, text', LISTS)
def test_a_value_with_special_characters_stays_in_the_address(
        client, series, address, text):
    """
    A value with an ampersand, quotes and angle brackets comes back the
    same from the address of each button.
    """
    query = [('display', 'a&sort=b"\'><i>')]
    page = '%s?%s' % (address, urlencode(query))

    assert _query(_button(client, page, text)) == query
    assert _query(_button(client, page, 'Show Without Variants')) == query


@pytest.mark.parametrize('address, text', LISTS)
def test_buttons_keep_the_collection_on_my_comics(client, series, settings,
                                                  address, text):
    """
    On my.comics.org a collector sees the issues of one collection in the
    lists: the buttons carry that choice too.
    """
    # The addresses of my.comics.org, which that test puts together.
    settings.ROOT_URLCONF = 'apps.mycomics.tests.test_on_sale_select'
    settings.MYCOMICS = True
    user = User.objects.create_user('some_collector')
    Indexer.objects.create(user=user, country=series.country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(name='A Scale'),
        default_language=series.language)
    client.force_login(user)
    query = [('collection', str(user.collector.collections.first().id))]
    page = '%s?%s' % (address, urlencode(query))

    assert _query(_button(client, page, text)) == query
    assert _query(_button(client, page, 'Show Without Variants')) == query
