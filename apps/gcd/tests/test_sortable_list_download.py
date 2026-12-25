"""
The download of a sortable list holds all its rows and builds no page.

generic_sortable_list serves both the HTML page of a list and its
downloads (?_export=csv and the other table formats, db_csv). A download
holds every row of the list in the order of ?sort, so the count of the
rows and the slice of one page, which only the HTML page shows, are
queries the download must not run.
"""

import csv
import io
import re

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

# More rows than the 100 of a page of the publisher's issues.
ROWS = 102


@pytest.fixture
def issues(db):
    """102 issues of one series, in the order of their sort codes."""
    country = Country.objects.get_or_create(
      code='xd', defaults={'name': 'Some Country'})[0]
    language = Language.objects.get_or_create(
      code='zzd', defaults={'name': 'Some Language'})[0]
    publisher = Publisher.objects.create(
      name='Some Publisher', country=country, year_began=1990)
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, publisher=publisher)
    Issue.objects.bulk_create([
      Issue(series=series, number=str(code), sort_code=code)
      for code in range(1, ROWS + 1)])
    return list(Issue.objects.filter(series=series).order_by('sort_code'))


@pytest.fixture
def member(db, issues):
    """A signed-in user, who may download the list."""
    user = User.objects.create_user('some.downloader')
    Indexer.objects.create(user=user, country=issues[0].series.country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='Scale'),
      default_language=issues[0].series.language)
    return user


def _download(client, issues, params):
    """
    Return the response to a download of the publisher's issues and the
    SQL of the queries it ran.
    """
    url = '/publisher/%d/issues/' % issues[0].series.publisher_id
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, params)
    return response, [query['sql'] for query in queries.captured_queries]


def _page_queries(sql_list):
    """
    The queries that count the issues of the list or read a slice of
    them: the work of a page, which a download does not show.
    """
    from_issue = re.compile(r'\bFROM `gcd_issue`')
    return [sql for sql in sql_list if from_issue.search(sql)
            and ('COUNT(' in sql or re.search(r'\bLIMIT \d+', sql))]


def _numbers(response, column):
    """The issue numbers of the rows of a CSV download, in their order."""
    text = response.getvalue().decode('utf-8-sig')
    return [row[column] for row in csv.DictReader(io.StringIO(text))]


@pytest.mark.parametrize('export', ['csv', 'db_csv'])
def test_the_download_builds_no_page(client, member, issues, export):
    """
    A download of 102 issues, more than one page of 100, holds all of
    them and runs neither the count of the paginator nor a page slice.
    """
    client.force_login(member)

    response, sql_list = _download(client, issues, {'_export': export})

    assert response.status_code == 200
    assert _page_queries(sql_list) == []
    content = response.getvalue().decode('utf-8-sig')
    assert len(list(csv.reader(io.StringIO(content)))) == ROWS + 1


def test_the_download_follows_the_sort(client, member, issues):
    """
    ?sort=-issue puts the issues of the download in the reverse order of
    their sort codes, as on the page.
    """
    client.force_login(member)

    response, _ = _download(client, issues,
                            {'_export': 'csv', 'sort': '-issue'})

    assert response.status_code == 200
    shown = _numbers(response, 'Issue')
    assert len(shown) == ROWS
    assert shown == [str(issue) for issue in reversed(issues)]


@pytest.mark.parametrize('export', ['csv', 'db_csv'])
def test_a_visitor_is_refused(client, issues, export):
    """Without a login every download is refused, before any page."""
    response, sql_list = _download(client, issues, {'_export': export})

    assert response.status_code == 403
    assert b'Login required to download' in response.getvalue()
    assert _page_queries(sql_list) == []
