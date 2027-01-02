"""
The Index Status page of a long series works out the values of the issues
that it shows only: with the same rows, order and downloads as a list of the
whole series. What each column shows is tested in
test_series_index_status.py.
"""

import csv
import io
import re

import pytest

from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Story
from apps.gcd.models.story import STORY_TYPES
from apps.gcd.tests.test_series_index_status import _series

COLUMNS = ['issue', 'page_count', 'indexed_pages', 'comic_pages', 'ad_pages',
           'unknown_credits', 'cover_sequence', 'cover_scan', 'other_scans']


def _indexed_series(issue_count):
    """
    Add a series where each issue has other page counts than the others, in
    no column in the order of the issues, and two of three a "?" credit. A
    preview is an ad page; a credit with "?" at its end is no "?" credit.
    """
    series = _series(issue_count)
    issues = list(series.active_issues().order_by('sort_code'))
    stories = []
    for number, issue in enumerate(issues, 1):
        # 1009 is a prime number: no two issues get the same product
        issue.page_count = number * 5 % 1009
        for sequence, (type_name, pages) in enumerate([
          ('comic story', number * 7 % 1009), ('preview', number * 11 % 1009),
          ('letters_page', number * 13 % 1009 * 5000)]):
            stories.append(Story(
              issue=issue, sequence_number=sequence, page_count=pages,
              type_id=STORY_TYPES[type_name],
              script='?' if sequence < number % 3 else 'Some Writer (?)'))
    Issue.objects.bulk_update(issues, ['page_count'])
    Story.objects.bulk_create(stories)
    return series


def _index_status(client, series, **parameters):
    """
    Open the Index Status page of the series with these parameters.
    """
    response = client.get(reverse('series_index_status',
                                  kwargs={'series_id': series.id}),
                          parameters)
    assert response.status_code == 200
    return response


def _records(response):
    """
    Return the issues in the rows of the table, in the order shown.
    """
    return [row.record for row in response.context['table'].page]


@pytest.mark.django_db
@pytest.mark.parametrize('sort', ['issue', '-page_count'])
def test_a_page_reads_the_sequences_of_its_issues_only(client, sort):
    """
    A page with one issue reads the sequences with one query, for this issue
    and the one after it, which tells that there is a next page. Neither
    the count of the issues nor their order reads a sequence.
    """
    series = _indexed_series(5)

    with CaptureQueriesContext(connection) as queries:
        response = _index_status(client, series, sort=sort, per_page=1)

    ordered = list(series.active_issues().order_by(sort.replace(
      'issue', 'sort_code')).values_list('id', flat=True))
    assert [issue.id for issue in _records(response)] == ordered[:1]
    assert response.context['table'].rows[0].record.id == ordered[0]
    reading = [query['sql'] for query in queries
               if 'gcd_story' in query['sql']]
    assert len(reading) == 1
    chosen = re.search(r'`gcd_issue`\.`id` IN \(([\d, ]+)\)', reading[0])
    assert chosen, reading[0]
    assert {int(issue_id) for issue_id in chosen.group(1).split(',')} == set(
      ordered[:2])


@pytest.mark.django_db
def test_a_long_series_needs_no_more_queries_than_a_short_one(client):
    """
    The second page of 502 issues, sorted by a computed column, needs as
    many queries as the only page of one issue.
    """
    short, long = _indexed_series(1), _indexed_series(502)
    _index_status(client, short)

    with CaptureQueriesContext(connection) as short_queries:
        _index_status(client, short, sort='-unknown_credits')
    with CaptureQueriesContext(connection) as long_queries:
        response = _index_status(client, long, sort='-unknown_credits',
                                 page=2)

    assert len(_records(response)) == 2
    assert len(long_queries) == len(short_queries)


@pytest.mark.django_db
def test_the_pages_follow_the_order_of_each_column(client):
    """
    The two pages of 502 issues, one after the other, give the order of the
    whole series in each column and direction, and each row shows its own
    values. test_each_row_on_one_page.py has the order of equal values.
    """
    series = _indexed_series(502)
    values = {issue.id: {
      'issue': number, 'page_count': number * 5 % 1009,
      'indexed_pages': (number * 7 % 1009 + number * 11 % 1009
                        + number * 13 % 1009 * 5000),
      'comic_pages': number * 7 % 1009, 'ad_pages': number * 11 % 1009,
      'unknown_credits': number % 3, 'cover_sequence': False,
      'cover_scan': False, 'other_scans': None}
      for number, issue in enumerate(
        series.active_issues().order_by('sort_code'), 1)}

    for column in COLUMNS:
        for sort in (column, '-' + column):
            pages = [_records(_index_status(client, series, sort=sort,
                                            page=page)) for page in (1, 2)]

            assert [len(page) for page in pages] == [500, 2], sort
            shown = [issue for page in pages for issue in page]
            # each row shows its own values, whatever the order
            for issue in shown:
                expected = values[issue.id]
                assert issue.sort_code == expected['issue'], sort
                for name in COLUMNS[1:]:
                    assert getattr(issue, name) == expected[name], sort
            assert [values[issue.id][column] for issue in shown] == sorted(
              (value[column] for value in values.values()),
              key=lambda value: value or 0,
              reverse=sort.startswith('-')), sort


@pytest.mark.django_db
def test_the_download_holds_the_whole_series(client):
    """
    The download of the table has each issue of a series with more than one
    page, in the order of the sorted column, and needs as many queries as
    the download of a series with one issue.
    """
    short, long = _indexed_series(1), _indexed_series(502)
    client.force_login(User.objects.create_user('indexer'))
    _index_status(client, short, _export='csv')

    with CaptureQueriesContext(connection) as short_queries:
        _index_status(client, short, _export='csv')
    with CaptureQueriesContext(connection) as long_queries:
        response = _index_status(client, long, sort='-comic_pages',
                                 _export='csv')

    rows = list(csv.DictReader(io.StringIO(response.content.decode())))
    assert [int(row['Comic Pages']) for row in rows] == sorted(
      (number * 7 % 1009 for number in range(1, 503)), reverse=True)
    assert [int(row['Issue']) * 7 % 1009 for row in rows] == [
      int(row['Comic Pages']) for row in rows]
    assert len(long_queries) == len(short_queries)


@pytest.mark.django_db
def test_an_issue_deleted_while_the_page_is_read_breaks_nothing(client):
    """
    An issue deleted right after the database chose the issues of the page
    does not keep the others from being shown.
    """
    series = _indexed_series(3)
    last = series.active_issues().get(number='3')
    chosen = []

    def delete_after_the_choice(execute, sql, params, many, context):
        """Run the query; after the first one of a page delete an issue."""
        result = execute(sql, params, many, context)
        if 'LIMIT 501' in sql and not chosen:
            chosen.append(sql)
            Issue.objects.filter(id=last.id).update(deleted=True)
        return result

    with connection.execute_wrapper(delete_after_the_choice):
        response = _index_status(client, series)

    assert chosen
    assert [issue.number for issue in _records(response)][:2] == ['1', '2']


@pytest.mark.django_db
@pytest.mark.parametrize('deleted', [1, 2])
def test_issues_deleted_while_a_long_list_is_read_leave_no_gap(client,
                                                               deleted):
    """
    When issues of the first page of 503 are deleted right after the database
    chose them, the page shows 500 issues of the series one after the other,
    with the deleted ones or without them, and links to the next page.
    """
    series = _indexed_series(503)
    ordered = list(series.active_issues().order_by('sort_code')
                   .values_list('id', flat=True))
    lost, left = ordered[2:2 + deleted], ordered[:2] + ordered[2 + deleted:]
    chosen = []

    def delete_after_the_choice(execute, sql, params, many, context):
        """Run the query; after the first one of a page delete issues."""
        result = execute(sql, params, many, context)
        if 'LIMIT 501' in sql and not chosen:
            chosen.append(sql)
            Issue.objects.filter(id__in=lost).update(deleted=True)
        return result

    with connection.execute_wrapper(delete_after_the_choice):
        response = _index_status(client, series)

    assert chosen
    assert [issue.id for issue in _records(response)] in (
      ordered[:500], left[:500])
    assert 'page=2">&#5171;' in response.content.decode()
