# -*- coding: utf-8 -*-
"""Tests of the order of the lists of series by their covers."""

import pytest

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.series import SeriesTable
from apps.stddata.models import Country, Language


@pytest.fixture
def publisher(db):
    """A publisher for the series of the tests."""
    country = Country.objects.get_or_create(
        id=911, defaults={'code': 'q5', 'name': 'Testland E'})[0]
    return Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990)


def _series(publisher, name, *issues):
    """
    A series with one issue per entry of `issues`.

    Each entry is the price of the issue and the states of its covers,
    'active' or 'deleted'.
    """
    language = Language.objects.get_or_create(
        id=911, defaults={'code': 'q6', 'name': 'Testish E'})[0]
    series = Series.objects.create(
        name=name, sort_name=name, year_began=1990,
        country=publisher.country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=True, is_current=True,
        issue_count=len(issues), publication_dates='1990')
    created = []
    for number, (price, covers) in enumerate(issues, 1):
        issue = Issue.objects.create(
            number=str(number), series=series, sort_code=number,
            price=price, publication_date='1990', key_date='1990-01-00')
        for state in covers:
            Cover.objects.create(issue=issue, deleted=state == 'deleted')
        created.append(issue)
    Series.objects.filter(pk=series.pk).update(first_issue=created[0],
                                               last_issue=created[-1])
    return series


def _order(client, url, params):
    """Return the series of the list at `url`, in the order shown."""
    response = client.get(url, params)
    assert response.status_code == 200
    table = response.context['table']
    return [row.record for row in table.paginated_rows]


@pytest.mark.parametrize('url', ['/publisher/%d/',
                                 '/publisher/%d/current_series/'])
def test_series_are_ordered_by_their_covers(client, publisher, url):
    """Deleted covers do not count; equal counts follow the name."""
    one = _series(publisher, 'One Cover',
                  ('', ['active']), ('', ['deleted', 'deleted']))
    none = _series(publisher, 'No Cover', ('', ['deleted']))
    three = _series(publisher, 'Three Covers',
                    ('', ['active', 'active']), ('', ['active']))
    also_one = _series(publisher, 'Also One Cover', ('', ['active']))
    url = url % publisher.id

    assert _order(client, url, {'sort': '-covers'}) == [
      three, also_one, one, none]
    assert _order(client, url, {'sort': 'covers'}) == [
      none, also_one, one, three]


@pytest.mark.parametrize('sort', ['-covers', 'covers'])
def test_series_tied_on_covers_name_and_year_follow_their_id(
        client, publisher, sort):
    """
    Series with equal covers, name and year come in the order of their
    id, so that each one is shown on one page of the list, always the
    same (the maintainer's rule: orders are unique, #873). The page has
    100 rows, so 104 series fill two pages.
    """
    tied = [_series(publisher, 'Same Series', ('', ['active'])).id
            for _ in range(104)]
    url = '/publisher/%d/' % publisher.id

    pages = [[series.id for series in _order(
                client, url, {'sort': sort, 'page': page})]
             for page in (1, 2)]

    assert pages == [tied[:100], tied[100:]]


def test_the_covers_order_has_no_group_by(publisher):
    """The cover count of the order does not group the series rows."""
    _series(publisher, 'One Cover', ('', ['active']))
    series = Series.objects.filter(publisher=publisher)

    ordered, done = SeriesTable(series).order_covers(series, True)

    assert done is True
    assert ordered.query.group_by is None


def test_search_with_issue_terms_orders_by_all_covers(client, publisher):
    """
    The order follows the Covers column, which counts all the covers
    of a series, also those of the issues the search did not find.
    """
    found_one = _series(publisher, 'Found One Of Three',
                        ('1.00 USD', ['active']),
                        ('2.00 USD', ['active', 'active']))
    found_two = _series(publisher, 'Found Two Of Two',
                        ('1.00 USD', ['active', 'active']),
                        ('2.00 USD', ['deleted', 'deleted']))
    _series(publisher, 'Not Found', ('2.00 USD', ['active'] * 4))

    shown = _order(client, '/search/advanced/process/', {
      'target': 'series', 'method': 'icontains', 'price': '1.00',
      'sort': '-covers'})

    assert shown == [found_one, found_two]
    assert [series.scan_count for series in shown] == [3, 2]


@pytest.mark.parametrize('sort', ['name', '-name', 'year_began',
                                  '-year_began', 'issue_count',
                                  '-issue_count'])
def test_series_tied_on_the_other_sorts_follow_their_id(
        client, publisher, sort):
    """
    The sorts by name, year and issues of the same list end on the id
    too, so that series equal on every key of the sort keep one place in
    the list (the maintainer's rule: orders are unique, #873).
    """
    tied = [_series(publisher, 'Same Series', ('', ['active'])).id
            for _ in range(104)]
    url = '/publisher/%d/' % publisher.id

    pages = [[series.id for series in _order(
                client, url, {'sort': sort, 'page': page})]
             for page in (1, 2)]

    assert pages == [tied[:100], tied[100:]]


@pytest.mark.parametrize('sort, shown', [
  ('name', ['Alpha 1990', 'Alpha 1995', 'Zeta 1990']),
  ('-name', ['Zeta 1990', 'Alpha 1990', 'Alpha 1995']),
  ('year_began', ['Alpha 1990', 'Zeta 1990', 'Alpha 1995']),
  ('-year_began', ['Alpha 1995', 'Alpha 1990', 'Zeta 1990']),
  ('issue_count', ['Alpha 1990', 'Alpha 1995', 'Zeta 1990']),
  ('-issue_count', ['Alpha 1990', 'Alpha 1995', 'Zeta 1990']),
  ('covers', ['Alpha 1990', 'Alpha 1995', 'Zeta 1990']),
  ('-covers', ['Alpha 1990', 'Alpha 1995', 'Zeta 1990'])])
def test_series_tied_on_the_sort_follow_the_name_then_the_year(
        client, publisher, sort, shown):
    """
    Series equal on the key of the sort come in the order of the name,
    then of the year; the id comes only after them. The series are saved
    so that their ids run against that order: Zeta 1990, then Alpha
    1995, then Alpha 1990, all with one issue and one cover.
    """
    for name, year in (('Zeta', 1990), ('Alpha', 1995), ('Alpha', 1990)):
        series = _series(publisher, name, ('', ['active']))
        Series.objects.filter(pk=series.pk).update(year_began=year)

    order = _order(client, '/publisher/%d/' % publisher.id, {'sort': sort})

    assert ['%s %d' % (series.name, series.year_began)
            for series in order] == shown
