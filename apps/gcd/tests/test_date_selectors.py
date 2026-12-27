# -*- coding: utf-8 -*-
"""
The date selectors of the daily, monthly and weekly lists.

Each list draws the selector above and below its rows. It opens on the date
of the page, and a new choice sent with Go leads to that date of the same
list. The tests read what a browser shows in the rendered page and send the
form as it is, with only the field changed that a reader changes.
"""

from datetime import date, timedelta
from html.parser import HTMLParser

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.stddata.models import Country, Language

DAILY = ['covers_by_date', 'my_covers_by_date',
         'changes_by_date', 'my_changes_by_date']
PUBLISHER_MONTHLY = ['publisher_monthly_covers_on_sale',
                     'publisher_monthly_covers_pub_date',
                     'publisher_monthly_issues_on_sale',
                     'publisher_monthly_issues_pub_date']
MONTHLY = ['on_sale_monthly'] + PUBLISHER_MONTHLY


class Bars(HTMLParser):
    """The date selectors of a page and the links beside them."""

    def __init__(self, response):
        """Read the page of the response, which must answer 200."""
        super().__init__()
        self.forms = []
        self.links = []
        self._form = self._select = self._link = None
        assert response.status_code == 200
        self.feed(response.content.decode())
        # The page has other forms: the filters and the page number.
        self.forms = [form for form in self.forms
                      if {'date', 'year'} & set(form['fields'])]

    def handle_starttag(self, tag, attrs):
        """Keep the forms, their fields and the text links."""
        attrs = dict(attrs)
        if tag == 'form':
            self._form = {'action': attrs.get('action'), 'fields': {},
                          'inputs': {}, 'options': {}, 'ids': []}
            self.forms.append(self._form)
        elif tag == 'a':
            self._link = [attrs.get('href'), '']
        if self._form is None:
            return
        if 'id' in attrs:
            self._form['ids'].append(attrs['id'])
        if tag == 'select':
            self._select = attrs['name']
            self._form['options'][self._select] = []
        elif tag == 'option' and self._select:
            options = self._form['options'][self._select]
            # A browser shows the first option when none is selected.
            if not options or 'selected' in attrs:
                self._form['fields'][self._select] = attrs.get('value')
            options.append(attrs.get('value'))
        elif tag == 'input' and attrs.get('name'):
            self._form['inputs'][attrs['name']] = attrs
            self._form['fields'][attrs['name']] = attrs.get('value', '')

    def handle_data(self, data):
        """Add the text to the link that is open."""
        if self._link:
            self._link[1] += data

    def handle_endtag(self, tag):
        """Close the form, the list or the link."""
        if tag == 'form':
            self._form = None
        elif tag == 'select':
            self._select = None
        elif tag == 'a' and self._link:
            self.links.append((self._link[0], self._link[1].strip()))
            self._link = None

    def shown(self):
        """Return what the fields of the two selectors show."""
        assert len(self.forms) == 2, 'one selector above, one below'
        return [form['fields'] for form in self.forms]

    def hrefs(self, words):
        """Return the addresses of the links whose text has these words."""
        return [href for href, text in self.links if words in text]


def send(client, form, **changed):
    """Return where Go leads after a change of these fields."""
    response = client.get(form['action'] or '', {**form['fields'], **changed})
    assert response.status_code == 302
    return response.url


@pytest.fixture
def indexer(client, db):
    """A logged-in indexer, for the lists of the own covers and changes."""
    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    country = Country.objects.get_or_create(
      code='XZY', defaults={'name': 'Test Country'})[0]
    user = User.objects.create_user('some_indexer')
    Indexer.objects.create(user=user, country=country, imps=1)
    client.force_login(user)
    return user


@pytest.fixture
def publisher(db):
    """A publisher that began in 1950, with an issue and its variant."""
    country = Country.objects.get_or_create(
      code='XZY', defaults={'name': 'Test Country'})[0]
    language = Language.objects.get_or_create(
      code='XZY', defaults={'name': 'Test Language'})[0]
    publisher = Publisher.objects.create(
      name='Test Publisher', country=country, year_began=1950)
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1950,
      country=country, language=language, is_comics_publication=True,
      publication_dates='1950', publisher=publisher)
    issue = Issue.objects.create(
      number='1', series=series, sort_code=1, publication_date='May 1965',
      key_date='1965-05-00', on_sale_date='1965-05-04')
    Issue.objects.create(
      number='1', series=series, sort_code=2, publication_date='May 1965',
      key_date='1965-05-00', on_sale_date='1965-05-04', variant_of=issue,
      variant_name='Some Variant')
    return publisher


def monthly_url(name, publisher, year, month):
    """Return the address of a monthly list."""
    kwargs = {'year': year, 'month': month}
    if name in PUBLISHER_MONTHLY:
        kwargs['publisher_id'] = publisher.id
    return reverse(name, kwargs=kwargs)


# Daily lists

@pytest.mark.parametrize('name', DAILY)
def test_daily_field_holds_the_day_of_the_page(client, indexer, name):
    """The one field of the selector holds the day of the address."""
    bars = Bars(client.get(reverse(name,
                                   kwargs={'show_date': '2020-05-04'})))

    assert bars.shown() == [{'date': '2020-05-04'}] * 2
    first_year = '2004' if 'covers' in name else '2010'
    for form in bars.forms:
        field = form['inputs']['date']
        assert field['type'] == 'date'
        assert 'required' in field
        assert field['min'] == first_year + '-01-01'
        assert field['max'] == date.today().isoformat()


@pytest.mark.parametrize('name', ['covers_today', 'my_covers_today',
                                  'changes_today', 'my_changes_today'])
def test_daily_field_without_a_day_in_the_address(client, indexer, name):
    """The lists of today hold today."""
    bars = Bars(client.get(reverse(name)))

    assert bars.shown() == [{'date': date.today().isoformat()}] * 2


def test_daily_field_after_a_day_with_more_text(client, indexer):
    """An address that is read as a day gives a valid value too."""
    bars = Bars(client.get('/daily_covers/2020-05-04x/'))

    assert bars.shown() == [{'date': '2020-05-04'}] * 2


@pytest.mark.parametrize('name', DAILY)
def test_daily_choice_opens_that_day_of_the_same_list(client, indexer, name):
    """A day sent with Go opens that day of the list."""
    url = reverse(name, kwargs={'show_date': '2020-05-04'})

    response = client.get(url, {'date': '2020-05-05'})

    assert response.status_code == 302
    assert response.url == reverse(name, kwargs={'show_date': '2020-05-05'})


@pytest.mark.parametrize('name', DAILY)
@pytest.mark.parametrize('value', ['', 'x'])
def test_daily_choice_that_is_no_day_opens_today(client, indexer, name,
                                                 value):
    """No day, or a text that is no day, opens today of the list."""
    url = reverse(name, kwargs={'show_date': '2020-05-04'})

    response = client.get(url, {'date': value})

    assert response.status_code == 302
    assert response.url == reverse(
      name, kwargs={'show_date': date.today().isoformat()})


@pytest.mark.parametrize('name', DAILY)
def test_daily_links_with_year_month_and_day(client, indexer, name):
    """A saved link with year, month and day still opens that day."""
    url = reverse(name, kwargs={'show_date': '2020-05-04'})

    response = client.get(url, {'year': 2020, 'month': 5, 'day': 5})

    assert response.status_code == 302
    assert response.url == reverse(name, kwargs={'show_date': '2020-05-05'})


# Monthly lists

@pytest.mark.parametrize('name', MONTHLY)
def test_monthly_lists_open_on_the_month_of_the_page(client, publisher,
                                                     name):
    """The year and the month of the address are selected."""
    bars = Bars(client.get(monthly_url(name, publisher, 1965, 5)))

    for fields in bars.shown():
        assert (fields['year'], fields['month']) == ('1965', '5')


@pytest.mark.parametrize('name', MONTHLY)
def test_monthly_choice_changes_only_the_field_that_was_changed(
  client, publisher, name):
    """On May 1965, June and Go open June 1965; 1966 and Go, May 1966."""
    bars = Bars(client.get(monthly_url(name, publisher, 1965, 5)))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert send(client, form, month='6') == \
            monthly_url(name, publisher, 1965, 6)
        assert send(client, form, year='1966') == \
            monthly_url(name, publisher, 1966, 5)


@pytest.mark.parametrize('name', PUBLISHER_MONTHLY[2:])
def test_monthly_choice_keeps_the_order_of_the_list(client, publisher, name):
    """A list sorted by a column stays so in the month that is chosen."""
    bars = Bars(client.get(monthly_url(name, publisher, 1965, 5),
                           {'sort': 'issue'}))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert send(client, form, month='6') == \
            monthly_url(name, publisher, 1965, 6) + '?sort=issue'


@pytest.mark.parametrize('name', MONTHLY)
def test_monthly_year_after_this_year(client, publisher, name):
    """January of next year, one click after December, is selected."""
    next_year = date.today().year + 1
    bars = Bars(client.get(monthly_url(name, publisher, next_year, 1)))

    for form, fields in zip(bars.forms, bars.shown()):
        assert (fields['year'], fields['month']) == (str(next_year), '1')
        assert form['options']['year'][:2] == [str(next_year),
                                               str(next_year - 1)]


@pytest.mark.parametrize('name', MONTHLY)
def test_monthly_year_before_the_first_year(client, publisher, name):
    """
    A year before the publisher began, or before the oldest on-sale date,
    is selected, and the list has every year from there to today.
    """
    bars = Bars(client.get(monthly_url(name, publisher, 1948, 3)))

    for form, fields in zip(bars.forms, bars.shown()):
        assert (fields['year'], fields['month']) == ('1948', '3')
        assert form['options']['year'] == [
          str(year) for year in range(date.today().year, 1947, -1)]


@pytest.mark.parametrize('name', PUBLISHER_MONTHLY)
def test_monthly_list_of_a_publisher_without_issues(client, publisher, name):
    """With nothing to list, this month is selected."""
    empty = Publisher.objects.create(
      name='Other Publisher', country=publisher.country, year_began=1950)
    today = date.today()

    bars = Bars(client.get(reverse(name, kwargs={'publisher_id': empty.id})))

    for fields in bars.shown():
        assert (fields['year'], fields['month']) == (str(today.year),
                                                     str(today.month))


def test_monthly_list_that_shows_the_whole_year(client, publisher):
    """
    A year with few issues of a publisher with many is listed as a whole:
    the lists stay on the month of the address.
    """
    Issue.objects.bulk_create(
      Issue(number=str(number), series=publisher.series_set.get(),
            sort_code=number, publication_date='May 1966',
            key_date='1966-05-00', on_sale_date='1966-05-04')
      for number in range(10, 61))

    bars = Bars(client.get(monthly_url('publisher_monthly_issues_on_sale',
                                       publisher, 1965, 5)))

    assert len(bars.hrefs('year before')) == 2
    for fields in bars.shown():
        assert (fields['year'], fields['month']) == ('1965', '5')


# Weekly list

@pytest.mark.parametrize('address, shown', [
  ((2020, 10), (2020, 10)),
  ((2020, 53), (2020, 53)),
  ((2021, 1), (2021, 1)),
  # 2021 has 52 weeks: week 53 is week 1 of 2022.
  ((2021, 53), (2022, 1)),
])
def test_weekly_fields_hold_the_week_of_the_page(client, db, address, shown):
    """The fields and the heading name the ISO year and week listed."""
    response = client.get(reverse('on_sale_weekly', kwargs={
      'year': address[0], 'week': address[1]}))
    bars = Bars(response)

    assert bars.shown() == [{'year': str(shown[0]),
                             'week': str(shown[1])}] * 2
    assert 'on-sale in week %d/%d from' % (shown[1], shown[0]) in \
        response.content.decode()
    for form in bars.forms:
        year, week = form['inputs']['year'], form['inputs']['week']
        assert (year['type'], week['type']) == ('number', 'number')
        assert 'required' in year and 'required' in week
        assert (week['min'], week['max']) == ('1', '53')


def test_weekly_fields_without_a_week_in_the_address(client, db):
    """The list of this week holds the ISO year and week of today."""
    year, week = date.today().isocalendar()[0:2]

    bars = Bars(client.get(reverse('on_sale_this_week')))

    assert bars.shown() == [{'year': str(year), 'week': str(week)}] * 2


def test_weekly_choice_changes_only_the_field_that_was_changed(client, db):
    """On week 10 of 2020, week 9 and Go open week 9 of 2020."""
    bars = Bars(client.get(reverse('on_sale_weekly',
                                   kwargs={'year': 2020, 'week': 10})))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert send(client, form, week='9') == reverse(
          'on_sale_weekly', kwargs={'year': 2020, 'week': 9})


# Every list

@pytest.mark.parametrize('url', [
  '/daily_covers/2020-05-04/', '/daily_changes/2020-05-04/',
  '/on_sale_monthly/1965/month/5/', '/on_sale_weekly/2020/week/10/',
])
def test_the_two_selectors_repeat_no_id(client, indexer, publisher, url):
    """An id names one element of a page: the two selectors share none."""
    bars = Bars(client.get(url))

    assert len(bars.forms) == 2
    ids = [name for form in bars.forms for name in form['ids']]
    assert len(ids) == len(set(ids))


# Lists without variants

def test_weekly_list_without_variants_stays_without(client, db):
    """The selector and the links lead to weeks without variants."""
    bars = Bars(client.get(reverse('on_sale_weekly_no_variant',
                                   kwargs={'year': 2020, 'week': 10})))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert form['action'] == reverse('on_sale_this_week_no_variant')
        assert send(client, form, week='9', year='2019') == reverse(
          'on_sale_weekly_no_variant', kwargs={'year': 2019, 'week': 9})
    assert bars.hrefs('week before') == [reverse(
      'on_sale_weekly_no_variant', kwargs={'year': 2020, 'week': 9})] * 2
    assert bars.hrefs('week after') == [reverse(
      'on_sale_weekly_no_variant', kwargs={'year': 2020, 'week': 11})] * 2


def test_this_week_without_variants_stays_without(client, db):
    """So do those of the list of this week, which has no week after."""
    last_week = date.today() - timedelta(weeks=1)

    bars = Bars(client.get(reverse('on_sale_this_week_no_variant')))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert form['action'] == reverse('on_sale_this_week_no_variant')
        assert send(client, form, week='9', year='2019') == reverse(
          'on_sale_weekly_no_variant', kwargs={'year': 2019, 'week': 9})
    year, week = last_week.isocalendar()[0:2]
    assert bars.hrefs('week before') == [reverse(
      'on_sale_weekly_no_variant', kwargs={'year': year, 'week': week})] * 2
    assert bars.hrefs('week after') == []


def test_monthly_list_without_variants_stays_without(client, publisher):
    """The selector and the links lead to months without variants."""
    name = 'on_sale_monthly_no_variant'
    bars = Bars(client.get(monthly_url(name, publisher, 1965, 5)))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert form['action'] == monthly_url(name, publisher, 1965, 5)
        assert send(client, form, month='6', year='1966') == \
            monthly_url(name, publisher, 1966, 6)
    assert bars.hrefs('month before') == [
      monthly_url(name, publisher, 1965, 4)] * 2
    assert bars.hrefs('month after') == [
      monthly_url(name, publisher, 1965, 6)] * 2


def test_this_month_without_variants_stays_without(client, publisher):
    """So do those of the list of this month."""
    name = 'on_sale_monthly_no_variant'
    first = date.today().replace(day=1)
    before, after = first - timedelta(days=1), first + timedelta(days=31)

    bars = Bars(client.get(reverse('on_sale_this_month_no_variant')))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert form['action'] == monthly_url(name, publisher, first.year,
                                             first.month)
        assert send(client, form, month='6', year='1966') == \
            monthly_url(name, publisher, 1966, 6)
    assert bars.hrefs('month before') == [
      monthly_url(name, publisher, before.year, before.month)] * 2
    assert bars.hrefs('month after') == [
      monthly_url(name, publisher, after.year, after.month)] * 2


def test_lists_with_variants_stay_with_variants(client, publisher):
    """The lists with variants lead to lists with variants, as before."""
    weekly = Bars(client.get(reverse('on_sale_weekly',
                                     kwargs={'year': 2020, 'week': 10})))
    monthly = Bars(client.get(monthly_url('on_sale_monthly', publisher,
                                          1965, 5)))

    assert [form['action'] for form in weekly.forms] == [
      reverse('on_sale_this_week')] * 2
    assert weekly.hrefs('week before') == [reverse(
      'on_sale_weekly', kwargs={'year': 2020, 'week': 9})] * 2
    assert [form['action'] for form in monthly.forms] == [
      monthly_url('on_sale_monthly', publisher, 1965, 5)] * 2
    assert monthly.hrefs('month after') == [
      monthly_url('on_sale_monthly', publisher, 1965, 6)] * 2
