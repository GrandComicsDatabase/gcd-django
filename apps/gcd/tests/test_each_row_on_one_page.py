"""
The pages of a long list show each record once: on the Index Status page of
a series in the order of each column, and on the page of an award.
"""

import re

import pytest

from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
  Award, Creator, Issue, Publisher, ReceivedAward, Series)
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import AwardRevision, Changeset, CTYPES
from apps.stddata.models import Country, Date, Language


def _series(issues):
    """
    Add a series with issues that differ in number and sort code only,
    given as (number, sort code) in the order in which they are added.
    """
    country = Country.objects.get(code='us')
    publisher = Publisher.objects.create(name='Some Publisher',
                                         country=country)
    series = Series.objects.create(
      name='Some Series', publisher=publisher, country=country,
      language=Language.objects.get(code='en'), year_began=2020)
    Issue.objects.bulk_create(
      Issue(series=series, number=number, sort_code=sort_code)
      for number, sort_code in issues)
    return series


def _award(received_count):
    """
    Add an award that was received this many times in one year with one name.
    """
    creator = Creator.objects.create(
      gcd_official_name='Some Creator', sort_name='Creator, Some',
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    award = Award.objects.create(name='Some Award', notes='')
    for _ in range(received_count):
        ReceivedAward.objects.create(award=award, recipient=creator,
                                     award_name='Some Category',
                                     award_year=2020, notes='')
    return award


def _index_status(client, series, **parameters):
    """
    Open the Index Status page of the series with these parameters.
    """
    response = client.get(reverse('series_index_status',
                                  kwargs={'series_id': series.id}),
                          parameters)
    assert response.status_code == 200
    return response


def _rows(response):
    """
    Return the issues in the rows of the table, in the order shown.
    """
    return [row.record for row in response.context['table'].page]


def _numbers(response):
    """
    Return the issue numbers in the rows of the table, in the order shown.
    """
    return [issue.number for issue in _rows(response)]


@pytest.mark.django_db
@pytest.mark.parametrize('column', [
  'page_count', 'indexed_pages', 'comic_pages', 'ad_pages',
  'unknown_credits', 'cover_sequence', 'cover_scan', 'other_scans'])
def test_issues_that_tie_follow_the_order_of_the_series(client, column):
    """
    Issues with the same value in the sorted column come in the order of the
    series, turned round in a descending sort: not in the order of the
    text of the number nor in that in which they were added.
    """
    series = _series([('11', 3), ('9', 1), ('10', 2)])

    shown = [_numbers(_index_status(client, series, sort=sort))
             for sort in (column, '-' + column)]

    assert shown == [['9', '10', '11'], ['11', '10', '9']]


@pytest.mark.django_db
def test_index_status_pages_show_each_issue_once(client):
    """
    The four pages of 1,600 issues without a page count, sorted by Total
    Pages, show each issue once.
    """
    series = _series((str(number), number) for number in range(1, 1601))

    pages = [_rows(_index_status(client, series, sort='page_count',
                                 page=page)) for page in range(1, 5)]

    assert [len(page) for page in pages] == [500, 500, 500, 100]
    assert sorted(issue.id for page in pages for issue in page) == sorted(
      Issue.objects.filter(series=series).values_list('id', flat=True))


@pytest.mark.django_db
def test_issue_column_keeps_the_order_of_the_series(client):
    """
    Issue 9 comes before issue 10, on the first view of the page and when
    sorted by Issue: by the sort code, not by the text of the number.
    """
    series = _series([('11', 3), ('9', 1), ('10', 2)])

    assert _numbers(_index_status(client, series)) == ['9', '10', '11']
    assert _numbers(_index_status(client, series, sort='issue')) == [
      '9', '10', '11']


@pytest.mark.django_db
def test_award_list_has_a_unique_order(client):
    """
    The award page and the preview of a changed award list the received
    awards by year, name and, for those that tie, id.
    """
    award = _award(2)
    user = User.objects.create_user('indexer', password='indexer')
    Indexer.objects.create(user=user, country=Country.objects.get(code='us'))
    changeset = Changeset(state=states.OPEN, indexer=user,
                          change_type=CTYPES['award'])
    changeset.save()
    revision = AwardRevision.objects.create(
      changeset=changeset, award=award, name='Changed Award', notes='')
    client.force_login(user)

    page = client.get(reverse('show_award', kwargs={'award_id': award.id}))
    preview = client.get(reverse('preview_revision',
                                 kwargs={'model_name': 'award',
                                         'id': revision.id}))

    assert 'Some Award' in page.content.decode()
    assert 'Changed Award' in preview.content.decode()
    orders = [response.context['page'].paginator.object_list.query.order_by
              for response in (page, preview)]
    assert orders == [('award_year', 'award_name', 'id')] * 2


@pytest.mark.django_db
def test_award_pages_show_each_received_award_once(client):
    """
    The three pages of an award received 250 times in one year with one
    name link to each of the received awards once.
    """
    award = _award(250)
    url = reverse('show_award', kwargs={'award_id': award.id})

    pages = [re.findall(r'href="/received_award/(\d+)/"',
                        client.get(url, {'page': page}).content.decode())
             for page in range(1, 4)]

    assert [len(page) for page in pages] == [100, 100, 50]
    assert sorted(int(pk) for page in pages for pk in page) == sorted(
      award.receivedaward_set.values_list('id', flat=True))


@pytest.mark.django_db
def test_a_sorted_column_needs_no_query_more(client):
    """
    The page sorted by Total Pages takes as many queries as its first view.
    """
    series = _series([('1', 1), ('2', 2), ('3', 3)])
    # the first request also fills the caches
    _index_status(client, series)

    with CaptureQueriesContext(connection) as first_view:
        _index_status(client, series)
    with CaptureQueriesContext(connection) as sorted_view:
        _index_status(client, series, sort='page_count')

    assert len(sorted_view) == len(first_view)
