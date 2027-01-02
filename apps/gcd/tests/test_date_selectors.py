# -*- coding: utf-8 -*-
"""
The date selectors of the daily, monthly and weekly lists.

Each list draws the selector above and below its rows. It opens on the date
of the page, and a new choice sent with Go leads to that date of the same
list. The tests read what a browser shows in the rendered page and send the
form as it is, with only the field changed that a reader changes.
"""

import re
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from apps.gcd.models import (Cover, Issue, Publisher, Series, Story,
                             StoryType)
from apps.indexer.models import Indexer
from apps.mycomics.models import (Collection, CollectionItem, Collector,
                                  ConditionGradeScale)
from apps.stddata.models import Country, Language

DAILY = ['covers_by_date', 'my_covers_by_date',
         'changes_by_date', 'my_changes_by_date']
PUBLISHER_MONTHLY = ['publisher_monthly_covers_on_sale',
                     'publisher_monthly_covers_pub_date',
                     'publisher_monthly_issues_on_sale',
                     'publisher_monthly_issues_pub_date']
MONTHLY = ['on_sale_monthly'] + PUBLISHER_MONTHLY


class Bars(HTMLParser):
    """
    The date selectors of a page, the links beside them and the checkboxes
    of the filters, by id, with True for the checked ones.
    """

    def __init__(self, response):
        """Read the page of the response, which must answer 200."""
        super().__init__()
        self.forms = []
        self.links = []
        self.boxes = {}
        self._path = response.request['PATH_INFO']
        self._form = self._select = self._link = self._label = None
        self._closed = self._script = None
        assert response.status_code == 200
        self.feed(response.content.decode())
        # The page has other forms: the filters and the page number.
        self.forms = [form for form in self.forms if 'year' in form['fields']]

    def handle_starttag(self, tag, attrs):
        """Keep the forms, their fields and the text links."""
        attrs = dict(attrs)
        if self._closed and tag == 'script':
            self._script = self._closed
        self._closed = None
        if tag == 'form':
            self._form = {'action': attrs.get('action'), 'fields': {},
                          'types': [], 'names': {}, 'options': {}, 'ids': [],
                          'page': self._path, 'pairs': [],
                          'autocomplete': attrs.get('autocomplete'),
                          'script': ''}
            self.forms.append(self._form)
        elif tag == 'a':
            self._link = [attrs.get('href'), '']
        elif tag == 'input' and attrs.get('type') == 'checkbox':
            self.boxes[attrs.get('id')] = 'checked' in attrs
        if self._form is None:
            return
        if 'id' in attrs:
            self._form['ids'].append(attrs['id'])
        if tag == 'label':
            self._label = ''
        elif tag == 'select':
            self._select = attrs['name']
            # The words that a screen reader says for the list.
            self._form['names'][self._select] = (
              attrs.get('aria-label') or (self._label or '').strip())
            self._form['options'][self._select] = []
            self._form['pairs'].append([self._select, None])
        elif tag == 'option' and self._select:
            options = self._form['options'][self._select]
            # A browser shows the first option when none is selected.
            if not options or 'selected' in attrs:
                self._form['fields'][self._select] = attrs.get('value')
                self._form['pairs'][-1][1] = attrs.get('value')
            options.append(attrs.get('value'))
        elif tag == 'input' and attrs.get('name'):
            self._form['types'].append(attrs.get('type'))
            self._form['fields'][attrs['name']] = attrs.get('value', '')
            self._form['pairs'].append([attrs['name'],
                                        attrs.get('value', '')])

    def handle_data(self, data):
        """
        Add the text to the link or the label that is open, or to the form
        that the script comes right after.
        """
        if self._script:
            self._script['script'] += data
        if self._link:
            self._link[1] += data
        if self._label is not None and not self._select:
            self._label += data

    def handle_endtag(self, tag):
        """Close the form, the list, the label or the link."""
        if tag == 'form':
            self._closed, self._form = self._form, None
        elif tag == 'script':
            self._script = None
        elif tag == 'select':
            self._select = None
        elif tag == 'label':
            self._label = None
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
    """
    Return where Go leads after a change of these fields. Every field is
    sent, also those of one name; the last one is the one a reader sees.
    """
    pairs = [list(pair) for pair in form['pairs']]
    for name, value in changed.items():
        [pair for pair in pairs if pair[0] == name][-1][1] = value
    response = client.get((form['action'] or form['page']) + '?' +
                          urlencode([tuple(pair) for pair in pairs]))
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


def day_fields(day):
    """Return what the three lists show on this day."""
    return {'year': str(day.year), 'month': str(day.month),
            'day': str(day.day)}


def numbers(first, last):
    """Return the entries of a list from first to last, up or down."""
    step = 1 if first <= last else -1
    return [str(number) for number in range(first, last + step, step)]


def last_week(year):
    """
    Return the last ISO week of a year: 53 if the year begins or ends on a
    Thursday, else 52.
    """
    thursday = 3
    days = date(year, 1, 1).weekday(), date(year, 12, 31).weekday()
    return 53 if thursday in days else 52


def monthly_url(name, publisher, year, month):
    """Return the address of a monthly list."""
    kwargs = {'year': year, 'month': month}
    if name in PUBLISHER_MONTHLY:
        kwargs['publisher_id'] = publisher.id
    return reverse(name, kwargs=kwargs)


# Daily lists

@pytest.mark.parametrize('name', DAILY)
def test_daily_field_holds_the_day_of_the_page(client, indexer, name):
    """The three lists open on the day of the address."""
    bars = Bars(client.get(reverse(name,
                                   kwargs={'show_date': '2020-05-04'})))

    assert bars.shown() == [day_fields(date(2020, 5, 4))] * 2
    first_year = 2004 if 'covers' in name else 2010
    for form in bars.forms:
        assert form['options'] == {
          'year': numbers(date.today().year, first_year),
          'month': numbers(1, 12), 'day': numbers(1, 31)}


@pytest.mark.parametrize('name', DAILY)
def test_daily_year_before_the_first_year(client, indexer, name):
    """The list of years goes down to the year of the address."""
    bars = Bars(client.get(reverse(name,
                                   kwargs={'show_date': '1999-05-04'})))

    assert bars.shown() == [day_fields(date(1999, 5, 4))] * 2
    for form in bars.forms:
        assert form['options']['year'] == numbers(date.today().year, 1999)


@pytest.mark.parametrize('name', ['covers_today', 'my_covers_today',
                                  'changes_today', 'my_changes_today'])
def test_daily_field_without_a_day_in_the_address(client, indexer, name):
    """The lists of today hold today."""
    bars = Bars(client.get(reverse(name)))

    assert bars.shown() == [day_fields(date.today())] * 2


def test_daily_field_after_a_day_with_more_text(client, indexer):
    """An address that is read as a day shows that day too."""
    bars = Bars(client.get('/daily_covers/2020-05-04x/'))

    assert bars.shown() == [day_fields(date(2020, 5, 4))] * 2


@pytest.mark.parametrize('name', DAILY)
def test_daily_choice_opens_that_day_of_the_same_list(client, indexer, name):
    """A day, a month or a year changed alone leaves the other two."""
    bars = Bars(client.get(reverse(name,
                                   kwargs={'show_date': '2020-05-04'})))

    assert len(bars.forms) == 2
    for form in bars.forms:
        for changed, day in (({'day': '5'}, '2020-05-05'),
                             ({'month': '12'}, '2020-12-04'),
                             ({'year': '2019'}, '2019-05-04')):
            assert send(client, form, **changed) == reverse(
              name, kwargs={'show_date': day})


@pytest.mark.parametrize('name', DAILY)
@pytest.mark.parametrize('chosen_day, opened', [
  ((2020, 6, 31), '2020-06-30'),
  ((2020, 2, 31), '2020-02-29'),
  ((2020, 2, 29), '2020-02-29'),
  ((2021, 2, 29), '2021-02-28'),
  ((2020, 12, 31), '2020-12-31'),
])
def test_a_day_after_the_end_of_the_month_opens_the_last_one(
  client, indexer, name, chosen_day, opened):
    """The list of days has 31 of them, also for June and February."""
    bars = Bars(client.get(reverse(name,
                                   kwargs={'show_date': '2019-01-15'})))

    assert len(bars.forms) == 2
    for form in bars.forms:
        url = send(client, form, **dict(zip(('year', 'month', 'day'),
                                            map(str, chosen_day))))
        assert url == reverse(name, kwargs={'show_date': opened})


@pytest.mark.parametrize('name', DAILY)
@pytest.mark.parametrize('changed', [
  {'day': ''}, {'day': 'x'}, {'day': '0'}, {'month': '13'}, {'year': 'x'}])
def test_daily_choice_that_is_no_day_opens_today(client, indexer, name,
                                                 changed):
    """An address with a text or a number that is no date opens today."""
    url = reverse(name, kwargs={'show_date': '2020-05-04'})

    response = client.get(url, {**day_fields(date(2020, 5, 4)), **changed})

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


@pytest.mark.parametrize('month', range(1, 13))
def test_each_month_of_the_page_is_selected(client, publisher, month):
    """Each of the twelve months is the one selected on its own page."""
    bars = Bars(client.get(monthly_url('on_sale_monthly', publisher, 1965,
                                       month)))

    for form, fields in zip(bars.forms, bars.shown()):
        assert fields['month'] == str(month)
        assert form['options']['month'] == [str(n) for n in range(1, 13)]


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
    """
    January of next year, one click after December, is selected, and the
    list has one year more.
    """
    next_year = date.today().year + 1
    bars = Bars(client.get(monthly_url(name, publisher, next_year, 1)))

    for form, fields in zip(bars.forms, bars.shown()):
        assert (fields['year'], fields['month']) == (str(next_year), '1')
        assert form['options']['year'][:3] == numbers(next_year + 1,
                                                      next_year - 1)


@pytest.mark.parametrize('name', MONTHLY + ['on_sale_monthly_no_variant'])
def test_january_of_next_year_is_chosen_from_this_month(client, publisher,
                                                        name):
    """Issues of next year are already in the lists: Go opens them."""
    today = date.today()
    bars = Bars(client.get(monthly_url(name, publisher, today.year,
                                       today.month)))

    assert len(bars.forms) == 2
    for form in bars.forms:
        next_year = str(today.year + 1)
        assert form['options']['year'][0] == next_year
        url = send(client, form, year=next_year, month='1')
        assert url == monthly_url(name, publisher, next_year, 1)
        assert client.get(url).status_code == 200


@pytest.mark.parametrize('name', PUBLISHER_MONTHLY)
def test_monthly_years_of_a_publisher_without_a_first_year(client, publisher,
                                                           name):
    """With no year in which the publisher began, the list ends with 1900."""
    publisher.year_began = None
    publisher.save()

    bars = Bars(client.get(monthly_url(name, publisher, 1965, 5)))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert form['options']['year'] == numbers(date.today().year + 1, 1900)


@pytest.mark.parametrize('name', MONTHLY)
def test_monthly_year_before_the_first_year(client, publisher, name):
    """
    A year before the publisher began, or before the oldest on-sale date,
    is selected, and the list has every year from there to next year.
    """
    bars = Bars(client.get(monthly_url(name, publisher, 1948, 3)))

    for form, fields in zip(bars.forms, bars.shown()):
        assert (fields['year'], fields['month']) == ('1948', '3')
        assert form['options']['year'] == [
          str(year) for year in range(date.today().year + 1, 1947, -1)]


@pytest.mark.parametrize('stored, first_year', [
  ('1950-05-04', 1950),
  ('1950-05', 1950),
  ('1950', 1950),
  # A year that is not known in full gives no year to begin with: the
  # oldest one is then that of the issue of 1965.
  ('195?-05', 1965),
  ('????-05-04', 1965),
  # Many issues have no on-sale date.
  ('', 1965),
])
def test_monthly_years_begin_with_the_oldest_on_sale_date(
  client, publisher, stored, first_year):
    """
    The years go from next year to the oldest on-sale date, also if that has
    no day or no month, and not only to the year of the page.
    """
    Issue.objects.create(
      number='2', series=publisher.series_set.get(), sort_code=3,
      publication_date='1950', key_date='1950-05-00', on_sale_date=stored)

    bars = Bars(client.get(monthly_url('on_sale_monthly', publisher, 2020,
                                       5)))

    for form, fields in zip(bars.forms, bars.shown()):
        assert (fields['year'], fields['month']) == ('2020', '5')
        assert form['options']['year'] == [
          str(year)
          for year in range(date.today().year + 1, first_year - 1, -1)]


def test_monthly_years_do_not_begin_with_a_deleted_issue(client, publisher):
    """The oldest on-sale date is that of an issue that a list can show."""
    Issue.objects.create(
      number='2', series=publisher.series_set.get(), sort_code=3,
      publication_date='1950', key_date='1950-05-00',
      on_sale_date='1950-05-04', deleted=True)

    bars = Bars(client.get(monthly_url('on_sale_monthly', publisher, 2020,
                                       5)))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert form['options']['year'] == numbers(date.today().year + 1, 1965)


@pytest.mark.parametrize('name, stored, month', [
  ('on_sale', '2020', 1),
  ('on_sale', '2020-03', 3),
  ('pub_date', '2020-00-00', 1),
  ('pub_date', '2020-03-00', 3),
  ('pub_date', '2020-13-00', 12),
])
@pytest.mark.parametrize('kind', ['issues', 'covers'])
def test_publisher_opens_on_a_latest_date_without_a_month_or_day(
  client, publisher, kind, name, stored, month):
    """
    The list of a publisher opens on its latest date. Without a month that
    is January, and the 13th month of a cover date is December. An on-sale
    date with a '?' is not taken for the latest.
    """
    series = publisher.series_set.get()
    dates = {'key_date': '1965-05-00', 'on_sale_date': '1965-05-04'}
    field = 'on_sale_date' if name == 'on_sale' else 'key_date'
    latest = [{**dates, field: stored}]
    if name == 'on_sale':
        latest += [{**dates, field: '2021-??-11'}, {**dates, field: '????-10'}]
    Issue.objects.bulk_create(
      Issue(number=str(number), series=series, sort_code=number, **values)
      for number, values in enumerate([dates] * 50 + latest, 10))
    Cover.objects.bulk_create(
      Cover(issue=issue) for issue in series.issue_set.all())
    url_name = 'publisher_monthly_%s_%s' % (kind, name)

    response = client.get(
      reverse(url_name, kwargs={'publisher_id': publisher.id}), follow=True)

    assert len(response.redirect_chain) == 1
    assert response.context['page'].paginator.count == 1
    for fields in Bars(response).shown():
        assert (fields['year'], fields['month']) == ('2020', str(month))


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
  # Week 1 of 2020 begins on Monday 30 December 2019.
  ((2020, 1), (2020, 1)),
  # 2021 has 52 weeks: week 53 is week 1 of 2022.
  ((2021, 53), (2022, 1)),
])
def test_weekly_fields_hold_the_week_of_the_page(client, db, address, shown):
    """The lists and the heading name the ISO year and week listed."""
    response = client.get(reverse('on_sale_weekly', kwargs={
      'year': address[0], 'week': address[1]}))
    bars = Bars(response)

    assert bars.shown() == [{'year': str(shown[0]),
                             'week': str(shown[1])}] * 2
    assert 'on-sale in week %d/%d from' % (shown[1], shown[0]) in \
        response.content.decode()
    for form in bars.forms:
        assert form['options']['week'] == numbers(1, 53)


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


@pytest.mark.parametrize('name', ['on_sale_weekly',
                                  'on_sale_weekly_no_variant'])
def test_weekly_year_that_the_field_takes_has_a_page(client, publisher,
                                                     name):
    """
    The years go from next year to the oldest on-sale date. The first and
    the last week of the first and the last year open a page.
    """
    response = client.get(reverse(name, kwargs={'year': 2020, 'week': 10}))
    bars = Bars(response)

    assert len(bars.forms) == 2
    for form in bars.forms:
        next_year = date.today().year + 1
        assert form['options']['year'] == numbers(next_year, 1965)
        for year, week, opened in ((next_year, 1, 1),
                                   (next_year, 53, last_week(next_year)),
                                   (1965, 1, 1), (1965, 53, 52)):
            url = send(client, form, year=str(year), week=str(week))
            assert url == reverse(name, kwargs={'year': year, 'week': opened})
            assert client.get(url).status_code == 200


@pytest.mark.parametrize('name', ['on_sale_this_week',
                                  'on_sale_this_week_no_variant'])
def test_week_1_of_next_year_is_chosen_from_this_week(client, publisher,
                                                      name):
    """No link leads from this week to the next one: the lists do."""
    bars = Bars(client.get(reverse(name)))

    assert len(bars.forms) == 2
    for form in bars.forms:
        next_year = str(date.today().year + 1)
        assert next_year in form['options']['year']
        url = send(client, form, year=next_year, week='1')
        assert url == reverse(name.replace('this_week', 'weekly'),
                              kwargs={'year': next_year, 'week': 1})
        assert client.get(url).status_code == 200


@pytest.mark.parametrize('name', ['on_sale_weekly',
                                  'on_sale_weekly_no_variant'])
@pytest.mark.parametrize('year, opened', [(2025, 52), (2020, 53)])
def test_a_week_after_the_end_of_the_year_opens_the_last_one(
  client, db, name, year, opened):
    """2025 has 52 weeks and 2020 has 53; the list has 53 for each year."""
    bars = Bars(client.get(reverse(name, kwargs={'year': year, 'week': 10}),
                           {'sort': 'issue'}))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert send(client, form, week='53') == reverse(
          name, kwargs={'year': year, 'week': opened}) + '?sort=issue'


@pytest.mark.parametrize('year', [1948, date.today().year + 1])
def test_weekly_year_outside_the_list(client, publisher, year):
    """
    A year before the first one, or after this one, is in the list, which
    begins with the year after it or after this one.
    """
    bars = Bars(client.get(reverse('on_sale_weekly',
                                   kwargs={'year': year, 'week': 10})))

    assert bars.shown() == [{'year': str(year), 'week': '10'}] * 2
    for form in bars.forms:
        assert form['options']['year'] == numbers(
          max(year, date.today().year) + 1, min(year, 1965))


@pytest.mark.parametrize('name', ['on_sale_this_week', 'on_sale_this_month'])
def test_on_sale_lists_without_an_issue(client, db, name):
    """With no on-sale date to begin with, the years are this and the next."""
    bars = Bars(client.get(reverse(name)))

    year = date.today().isocalendar()[0]
    if 'month' in name:
        year = date.today().year
    assert len(bars.forms) == 2
    for form, fields in zip(bars.forms, bars.shown()):
        assert fields['year'] == str(year)
        assert form['options']['year'] == numbers(
          max(year, date.today().year) + 1, min(year, date.today().year))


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


@pytest.mark.parametrize('url, names', [
  ('/daily_covers/2020-05-04/',
   {'year': 'Year', 'month': 'Month', 'day': 'Day'}),
  ('/daily_changes/2020-05-04/',
   {'year': 'Year', 'month': 'Month', 'day': 'Day'}),
  ('/on_sale_monthly/1965/month/5/', {'year': 'Year', 'month': 'Month'}),
  ('/on_sale_weekly/2020/week/10/', {'year': 'year:', 'week': 'week:'}),
])
def test_the_date_is_chosen_from_lists_that_have_a_name(
  client, indexer, publisher, url, names):
    """
    No field is drawn by the browser: its calendar cannot be used in
    Firefox. A screen reader says what each list holds.
    """
    bars = Bars(client.get(url, {'sort': 'issue'}))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert form['names'] == names
        # The order of the list, and nothing else, is not a list.
        assert form['types'] == ['hidden']


@pytest.mark.parametrize('url', [
  '/daily_covers/2020-05-04/', '/daily_changes/2020-05-04/',
  '/on_sale_monthly/1965/month/5/', '/on_sale_weekly/2020/week/10/',
  '/publisher/{}/monthly_issues_on_sale/year/1965/month/5/',
])
def test_the_browser_does_not_put_an_old_choice_back(client, indexer,
                                                     publisher, url):
    """
    After Back the lists show the date of the page: the form asks the
    browser to forget the choice, and the script right after the form
    resets it on a page that the browser had kept, and on no other.
    """
    bars = Bars(client.get(url.format(publisher.id)))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert form['autocomplete'] == 'off'
        assert ('const form = document.currentScript.previousElementSibling'
                in form['script'])
        assert 'pageshow' in form['script']
        assert 'if (event.persisted) form.reset()' in form['script']


def test_go_does_not_send_an_old_submit_again(client, publisher):
    """The name of a button in an old address is no filter."""
    bars = Bars(client.get('/on_sale_weekly/2020/week/10/',
                           {'submit': 'Go', 'sort': 'issue'}))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert 'submit' not in form['fields']
        assert form['fields']['sort'] == 'issue'


def test_the_months_are_in_the_language_of_the_reader(client, publisher):
    """The names of the months are translated."""
    # The language of the address stays on after the request.
    with translation.override(translation.get_language()):
        page = client.get('/on_sale_monthly/1965/month/5/',
                          {'lang': 'de'}).content.decode()

    for month in ('Januar', 'Mai', 'Dezember'):
        assert re.search(r'>\s*%s\s*</option>' % month, page)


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


# The first and the last year of the selectors: an address has four digits
# for the year, and a page links to the date before it and the one after.
ENDS = 1001, 9998
WEEKLY = ['on_sale_weekly', 'on_sale_weekly_no_variant']


def end_url(name, publisher, year, second=False):
    """Return the first or the second date of a year in this list."""
    if name in DAILY:
        return reverse(name, kwargs={
          'show_date': '%04d-01-%02d' % (year, 1 + second)})
    if name in WEEKLY:
        return reverse(name, kwargs={'year': year, 'week': 1 + second})
    return monthly_url(name, publisher, year, 1 + second)


@pytest.mark.parametrize('year', [1000, 1001, 9998, 9999])
@pytest.mark.parametrize('name', DAILY + MONTHLY + WEEKLY +
                         ['on_sale_monthly_no_variant'])
def test_go_opens_a_page_at_both_ends_of_the_years(client, indexer,
                                                   publisher, name, year):
    """
    The list of years stops where a year has no page. The first and the
    last date that Go can send open one, also in the last year of all.
    """
    bars = Bars(client.get(end_url(name, publisher, year, second=True)))

    assert len(bars.forms) == 2
    for form in bars.forms:
        years = form['options'].pop('year')
        if year < 1950:
            assert years[-1] == str(ENDS[0])
            chosen_year = years[-1]
        else:
            assert years[0] == str(ENDS[1])
            chosen_year = years[0]
        for end in 0, -1:
            others = {field: values[end]
                      for field, values in form['options'].items()}
            url = send(client, form, year=chosen_year, **others)
            assert chosen_year in url
            assert client.get(url).status_code == 200


@pytest.mark.parametrize('year', ['0', '1', '1000', '9999', '10000'])
@pytest.mark.parametrize('name', DAILY + MONTHLY + WEEKLY +
                         ['on_sale_monthly_no_variant'])
def test_a_year_typed_after_the_ends_opens_today(client, indexer, publisher,
                                                 name, year):
    """As a year that is no number does: today, this week or this month."""
    today = date.today()
    fields = {'week': '1'} if name in WEEKLY else {'month': '1', 'day': '1'}

    response = client.get(end_url(name, publisher, 2020),
                          {'year': year, **fields})

    if name in WEEKLY:
        shown = today.isocalendar()
        assert Bars(response).shown() == [
          {'year': str(shown.year), 'week': str(shown.week)}] * 2
    else:
        assert response.status_code == 302
        assert response.url == (
          reverse(name, kwargs={'show_date': today.isoformat()})
          if name in DAILY else
          monthly_url(name, publisher, today.year, today.month))


# The filters and the order of the list

# A list with two dates that follow each other, the one before them, and
# what a reader changes in the selector to go from the first to the second.
WEEK_10 = ({'year': 2020, 'week': 10}, {'year': 2020, 'week': 11},
           {'year': 2020, 'week': 9}, {'week': '11'})
MARCH = ({'year': 2020, 'month': 3}, {'year': 2020, 'month': 4},
         {'year': 2020, 'month': 2}, {'month': '4'})
MAY_4 = ({'show_date': '2020-05-04'}, {'show_date': '2020-05-05'},
         {'show_date': '2020-05-03'}, {'day': '5'})
FILTERED = [('covers_by_date', MAY_4),
            ('on_sale_weekly', WEEK_10),
            ('on_sale_weekly_no_variant', WEEK_10),
            ('on_sale_monthly', MARCH),
            ('on_sale_monthly_no_variant', MARCH)]
SORTED = [('my_covers_by_date', MAY_4),
          ('changes_by_date', MAY_4),
          ('my_changes_by_date', MAY_4),
          ('publisher_monthly_issues_on_sale', MARCH),
          ('publisher_monthly_issues_pub_date', MARCH)]


def make_issue(tag, publisher=None):
    """
    Return an issue of a new country and language, with a cover, on sale
    on 2020-03-04, in week 10; its cover was uploaded on 2020-05-04.
    """
    country = Country.objects.create(code='x%s' % tag,
                                     name='Testland %s' % tag)
    language = Language.objects.create(code='x%s' % tag,
                                       name='Testish %s' % tag)
    if publisher is None:
        publisher = Publisher.objects.create(
          name='Test Publisher %s' % tag, country=country, year_began=1950)
    series = Series.objects.create(
      name='Series %s' % tag, sort_name='Series %s' % tag, year_began=1950,
      country=country, language=language, is_comics_publication=True,
      has_gallery=True, publication_dates='1950', publisher=publisher)
    issue = Issue.objects.create(
      number='1', series=series, sort_code=1, publication_date='March 2020',
      key_date='2020-03-00', on_sale_date='2020-03-04')
    Cover.objects.create(
      issue=issue,
      last_upload=datetime(2020, 5, 4, 12, 0, tzinfo=timezone.utc))
    return issue


@pytest.fixture
def issues(db):
    """
    Three issues of one date, each of its own country and language: the
    first two of one publisher, the third of another one.
    """
    first = make_issue('1')
    return [first, make_issue('2', first.series.publisher), make_issue('3')]


@pytest.fixture
def chosen(issues):
    """The order, two countries and one publisher, as an address has them."""
    return [('sort', 'publisher'),
            ('country', str(issues[0].series.country_id)),
            ('country', str(issues[1].series.country_id)),
            ('publisher', str(issues[0].series.publisher_id))]


def list_url(name, date_shown, issues):
    """Return the address of a list, of the first publisher if of one."""
    if name in PUBLISHER_MONTHLY:
        date_shown = {**date_shown,
                      'publisher_id': issues[0].series.publisher_id}
    return reverse(name, kwargs=date_shown)


def split(url):
    """Return the path of an address and the names and values after it."""
    parts = urlsplit(url)
    return parts.path, parse_qsl(parts.query, keep_blank_values=True)


def query_of(name, chosen):
    """Return the names and values that the list of this name can have."""
    if name in PUBLISHER_MONTHLY:
        return [('sort', 'issue'), ('display', 'grid')]
    return [('sort', 'name')] if 'changes' in name else chosen


@pytest.mark.parametrize('name, dates', FILTERED + SORTED)
def test_go_keeps_the_filters_and_the_order(client, indexer, issues, chosen,
                                            name, dates):
    """Go opens the new date with every value of the address, once."""
    shown, after, _, changed = dates
    query = query_of(name, chosen)
    bars = Bars(client.get(list_url(name, shown, issues), query_params=query))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert split(send(client, form, **changed)) == (
          list_url(name, after, issues), query)


@pytest.mark.parametrize('name, dates', FILTERED + SORTED)
def test_links_keep_the_filters_and_the_order(client, indexer, issues,
                                              chosen, name, dates):
    """So do the links to the date before and to the date after."""
    shown, after, before, _ = dates
    query = query_of(name, chosen)
    bars = Bars(client.get(list_url(name, shown, issues), query_params=query))

    assert [split(url) for url in bars.hrefs(' before')] == [
      (list_url(name, before, issues), query)] * 2
    assert [split(url) for url in bars.hrefs(' after')] == [
      (list_url(name, after, issues), query)] * 2


@pytest.mark.parametrize('query', [{'page': '2'},
                                   {'page': '2', 'year': '2020'}])
@pytest.mark.parametrize('url, before, after', [
  ('/on_sale_weekly/2020/week/10/', '/on_sale_weekly/2020/week/9/',
   '/on_sale_weekly/2020/week/11/'),
  ('/on_sale_monthly/1965/month/5/', '/on_sale_monthly/1965/month/4/',
   '/on_sale_monthly/1965/month/6/'),
])
def test_links_without_a_query_end_with_the_path(client, publisher, url,
                                                 before, after, query):
    """When no part of the query is kept, the links have no lone "?"."""
    bars = Bars(client.get(url, query))

    assert bars.hrefs(' before') == [before] * 2
    assert bars.hrefs(' after') == [after] * 2


@pytest.mark.parametrize('name, dates', FILTERED + SORTED)
def test_the_page_number_stays_behind(client, indexer, issues, chosen, name,
                                      dates):
    """Page 2 is of the old list: the new date opens on its first page."""
    shown, after, _, changed = dates
    query = query_of(name, chosen)
    bars = Bars(client.get(list_url(name, shown, issues),
                           query_params=query + [('page', '2')]))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert 'page' not in form['fields']
        assert split(send(client, form, **changed))[1] == query
    links = bars.hrefs(' before') + bars.hrefs(' after')
    assert [split(url)[1] for url in links] == [query] * 4
    # A link typed with a page and a date gives the date only.
    response = client.get(list_url(name, shown, issues), query_params={
      **dict(query), 'page': '2', 'year': '2020', 'month': '4', 'day': '5',
      **changed, **({'week': '11'} if 'week' in changed else {})})
    assert response.status_code == 302
    assert 'page' not in dict(split(response.url)[1])


@pytest.mark.parametrize('name, dates', FILTERED + SORTED)
def test_names_of_a_date_stay_behind(client, indexer, issues, chosen, name,
                                     dates):
    """
    The date is in the path. A name of a date that the list does not read,
    or cannot read, does not go to the next date, where it could be read.
    """
    shown, after, before, changed = dates
    query = query_of(name, chosen)
    if 'weekly' in name:
        # A week that cannot be read opens this week.
        stray = [('year', '2020'), ('week', 'abc'), ('month', '7'),
                 ('day', '9')]
        before = dict(zip(('year', 'week'), (
          date.today() - timedelta(weeks=1)).isocalendar()))
        after = {'year': 2020, 'week': 11}
        changed = {'year': '2020', 'week': '11'}
    elif 'day' in changed:
        stray = [('month', '7'), ('week', '8'), ('day', '9')]
    else:
        stray = [('year', '1999'), ('week', '8'), ('day', '9')]
    bars = Bars(client.get(list_url(name, shown, issues),
                           query_params=query + stray))

    assert [split(url) for url in bars.hrefs(' before')] == [
      (list_url(name, before, issues), query)] * 2
    assert len(bars.forms) == 2
    for form in bars.forms:
        assert split(send(client, form, **changed)) == (
          list_url(name, after, issues), query)


@pytest.mark.parametrize('name, dates', FILTERED + SORTED)
def test_a_value_comes_back_as_it_was(client, indexer, issues, name, dates):
    """The signs that an address or a page writes in another way too."""
    shown, after, before, changed = dates
    query = [('sort', 'a&b "c"')]
    bars = Bars(client.get(list_url(name, shown, issues), query_params=query))

    assert len(bars.forms) == 2
    for form in bars.forms:
        assert split(send(client, form, **changed)) == (
          list_url(name, after, issues), query)
    assert [split(url) for url in bars.hrefs(' before')] == [
      (list_url(name, before, issues), query)] * 2


@pytest.mark.parametrize('name, typed', [
  ('covers_by_date', {'year': '2020', 'month': '5', 'day': ''}),
  ('covers_by_date', {'year': '2020', 'month': 'x', 'day': '1'}),
  ('on_sale_monthly', {'year': 'x', 'month': '5'}),
  ('on_sale_monthly_no_variant', {'year': 'x', 'month': '5'}),
] + [(name, {'year': 'x', 'month': '5'}) for name in PUBLISHER_MONTHLY])
def test_a_date_that_cannot_be_read_keeps_the_filters(client, issues, chosen,
                                                      name, typed):
    """It opens today, or this month, with the filters and the order."""
    today = date.today()
    shown, current = (MAY_4[0], {'show_date': today.isoformat()})
    if 'monthly' in name:
        shown, current = MARCH[0], {'year': today.year, 'month': today.month}

    response = client.get(list_url(name, shown, issues),
                          query_params=chosen + list(typed.items()))

    assert response.status_code == 302
    assert split(response.url) == (list_url(name, current, issues), chosen)


def test_a_link_with_year_month_and_day_keeps_the_filters(client, issues,
                                                          chosen):
    """A saved link of the old selector does too."""
    response = client.get(
      reverse('covers_by_date', kwargs=MAY_4[0]),
      query_params=chosen + [('year', '2020'), ('month', '5'), ('day', '5')])

    assert response.status_code == 302
    assert split(response.url) == (
      reverse('covers_by_date', kwargs=MAY_4[1]), chosen)


@pytest.mark.parametrize('name', PUBLISHER_MONTHLY)
def test_the_latest_month_of_a_publisher_keeps_the_order(client, issues,
                                                         name):
    """
    A publisher with more than 50 issues, none of them of this year, opens
    on its latest month, in the order of the address.
    """
    publisher = issues[0].series.publisher
    Issue.objects.bulk_create(
      Issue(number=str(number), series=issues[0].series, sort_code=number,
            key_date='2020-02-00', on_sale_date='2020-02-04')
      for number in range(2, 52))
    Cover.objects.bulk_create(
      Cover(issue=issue) for issue in Issue.objects.filter(
        series=issues[0].series, cover=None))

    response = client.get(
      reverse(name, kwargs={'publisher_id': publisher.id}),
      {'sort': 'issue'})

    assert response.status_code == 302
    assert split(response.url) == (
      list_url(name, {'year': 2020, 'month': '03'}, issues),
      [('sort', 'issue')])


@pytest.mark.parametrize('name, dates', FILTERED)
def test_an_empty_list_shows_the_filters_that_are_on(client, issues, chosen,
                                                     name, dates):
    """
    With nothing on the new date, the box holds the values that the reader
    has chosen, checked, and no others.
    """
    response = client.get(reverse(name, kwargs=dates[1]),
                          query_params=chosen)

    assert response.context['page'].paginator.count == 0
    assert Bars(response).boxes == {
      '%s_%s' % pair: True for pair in chosen if pair[0] != 'sort'}


@pytest.mark.parametrize('name, dates', FILTERED)
def test_an_empty_list_shows_the_chosen_language(client, issues, name,
                                                 dates):
    """A language that the reader has chosen comes back checked too."""
    language = issues[0].series.language_id

    response = client.get(reverse(name, kwargs=dates[1]),
                          {'language': language})

    assert response.context['page'].paginator.count == 0
    assert Bars(response).boxes == {'language_%d' % language: True}


@pytest.mark.parametrize('field, model', [('country', Country),
                                          ('language', Language)])
@pytest.mark.parametrize('name, dates', FILTERED)
def test_a_list_with_issues_shows_a_chosen_value_without_rows(
  client, issues, name, dates, field, model):
    """
    With issues on the date, the box offers the values of the rows and each
    value that the reader has chosen, checked, and no other: all the
    filters of the address of the next date can be seen and taken off.
    """
    with_rows = getattr(issues[0].series, field).id
    without_rows = model.objects.create(code='xno',
                                        name='Test of no issue').id
    model.objects.create(code='xnc', name='Test not chosen')
    query = [(field, str(with_rows)), (field, str(without_rows))]

    response = client.get(reverse(name, kwargs=dates[0]), query_params=query)

    assert response.context['page'].paginator.count == 1
    bars = Bars(response)
    assert {key: value for key, value in bars.boxes.items()
            if key and key.startswith(field + '_')} == {
      '%s_%d' % (field, with_rows): True,
      '%s_%d' % (field, without_rows): True}
    assert [split(url) for url in bars.hrefs(' after')] == [
      (reverse(name, kwargs=dates[1]), query)] * 2


@pytest.mark.parametrize('name, dates', FILTERED)
def test_an_empty_list_without_a_filter_offers_none(client, issues, name,
                                                    dates):
    """
    An empty date offers no value that the reader has not chosen, and no
    name of a filter with nothing beside it.
    """
    response = client.get(reverse(name, kwargs=dates[1]))

    assert Bars(response).boxes == {}
    for label in ('Country', 'Language', 'Publisher'):
        assert '>%s</label>' % label not in response.content.decode()


@pytest.mark.parametrize('name, dates', FILTERED)
def test_a_country_that_does_not_exist_filters_nothing(client, issues, name,
                                                       dates):
    """The whole list is shown, with all its values to choose from."""
    response = client.get(reverse(name, kwargs=dates[0]),
                          {'country': '999999999'})

    assert response.context['page'].paginator.count == 3
    boxes = Bars(response).boxes
    assert not any(boxes.values())
    assert {'country_%d' % issue.series.country_id
            for issue in issues} <= set(boxes)


@pytest.mark.parametrize('name, dates', FILTERED)
@pytest.mark.parametrize('place', [0, 1])
def test_two_countries_take_as_many_queries_as_one(client, issues, name,
                                                   dates, place):
    """
    A second value costs no query, on a date with one issue of the first
    country and none of the second, and on a date without issues.
    """
    url = reverse(name, kwargs=dates[place])
    countries = [issues[0].series.country_id, Country.objects.create(
      code='xno', name='Testland of no issue').id]
    client.get(url, {'country': countries})

    counts = []
    for country in (countries[:1], countries):
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, {'country': country})
        assert response.context['page'].paginator.count == 1 - place
        counts.append(len(queries))

    assert counts[0] == counts[1]


@pytest.fixture
def my_site(settings):
    """The pages as my.comics.org serves them."""
    settings.ROOT_URLCONF = 'apps.mycomics.tests.test_on_sale_select'
    settings.MYCOMICS = True


def make_collection(username, issue, name):
    """Return a new collection of a new collector, with the issue in it."""
    user = User.objects.create_user(username)
    Indexer.objects.create(user=user, country=issue.series.country)
    Collector.objects.create_collector(
      user,
      grade_system=ConditionGradeScale.objects.get_or_create(
        name='Test Scale')[0],
      default_language=issue.series.language)
    collection = Collection.objects.create(
      collector=user.collector, name=name, public=False)
    CollectionItem.objects.create(issue=issue).collections.add(collection)
    return collection


@pytest.mark.parametrize('name, dates', FILTERED[1:])
def test_my_list_keeps_the_filter_of_the_reader(client, my_site, issues,
                                                name, dates):
    """
    On my.comics.org the date selector keeps this filter too, and the box
    offers the filters of the reader on both dates, this one checked.
    """
    shown, after, before, changed = dates
    collection = make_collection('some_reader', issues[0], 'Some Name')
    client.force_login(collection.collector.user)
    query = [('collection', str(collection.id))]
    own = {'collection_%d' % own.id: own == collection
           for own in collection.collector.collections.all()}
    assert len(own) > 1

    bars = Bars(client.get(reverse(name, kwargs=shown), query_params=query))

    assert {key: value for key, value in bars.boxes.items()
            if key and key.startswith('collection_')} == own
    assert [split(url) for url in bars.hrefs(' before')] == [
      (reverse(name, kwargs=before), query)] * 2
    assert len(bars.forms) == 2
    for form in bars.forms:
        url = send(client, form, **changed)
        assert split(url) == (reverse(name, kwargs=after), query)
        assert Bars(client.get(url)).boxes == own


@pytest.mark.parametrize('reader', ['visitor', 'visitor on my.comics.org',
                                    'other reader on my.comics.org'])
@pytest.mark.parametrize('name, dates', [FILTERED[1], FILTERED[3]])
def test_box_offers_only_the_filters_of_the_reader(
  client, request, issues, name, dates, reader):
    """On an empty date too, the box offers the filters of the reader."""
    if 'my.comics.org' in reader:
        request.getfixturevalue('my_site')
    collection = make_collection('some_reader', issues[0],
                                 'Unique Zyxwv Name')
    if reader.startswith('other'):
        client.force_login(make_collection(
          'other_reader', issues[1], 'Other Name').collector.user)
    kind = StoryType.objects.get(name='comic story')
    Story.objects.create(issue=issues[0], type=kind, sequence_number=1)
    country = issues[0].series.country_id
    query = {'collection': collection.id, 'country': country,
             'story_type': kind.id}

    for shown, count in zip(dates, (1, 0)):
        response = client.get(reverse(name, kwargs=shown), query)
        assert response.context['page'].paginator.count == count
        assert 'Zyxwv' not in response.content.decode()
        boxes = Bars(response).boxes
        assert 'collection_%d' % collection.id not in boxes
        assert 'story_type_%d' % kind.id not in boxes
        assert boxes.get('country_%d' % country) is True
