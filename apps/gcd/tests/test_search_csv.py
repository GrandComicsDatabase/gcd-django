# -*- coding: utf-8 -*-
"""
Tests of the CSV download of the advanced search results, and of the
raw database downloads (db_csv, db_json) of its result page, which the
CSV download shares.
"""

import csv
import io
import json

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import (Brand, IndiciaPrinter, Issue, Printer,
                             Publisher, Series)
from apps.gcd.views import search
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

QUERY = {'target': 'series', 'method': 'icontains', 'logic': 'False',
         'series': 'CSV Test Series'}


@pytest.fixture
def country(db):
    """A country for the publisher, the series and the user."""
    return Country.objects.get_or_create(
        code='zx', defaults={'name': 'Testland X'})[0]


@pytest.fixture
def language(db):
    """A language for the series and the user."""
    return Language.objects.get_or_create(
        code='zx', defaults={'name': 'Testish X'})[0]


@pytest.fixture
def member(country, language):
    """A signed-in user, who may download the results."""
    user = User.objects.create_user('csv_search_member')
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Test scale'), default_language=language)
    return user


@pytest.fixture
def found_series(country, language):
    """The one series the query finds."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1950)
    return Series.objects.create(
        name='CSV Test Series', sort_name='CSV Test Series',
        year_began=1950, country=country, language=language,
        publisher=publisher, is_comics_publication=True, has_gallery=False,
        publication_dates='1950')


@pytest.fixture
def many_results(monkeypatch):
    """Make the advanced search count more than 50,000 results."""
    def counted(items):
        """Report a count over the limit for the real search."""
        return 50001

    monkeypatch.setattr(search, '_advanced_result_count', counted)


def _csv(client):
    """Return the response to the CSV download of the query."""
    return client.get(reverse('process_advanced_search_csv'), QUERY)


def test_a_visitor_is_refused(client, found_series):
    """Without a login the download is refused, as the others are."""
    response = _csv(client)

    assert response.status_code == 403
    assert b'Login required to download' in response.getvalue()


def test_more_results_than_the_limit_are_refused(client, member,
                                                 found_series, many_results):
    """Over 50,000 results the error page comes, not a file."""
    client.force_login(member)

    response = _csv(client)

    assert response['Content-Type'].startswith('text/html')
    assert b'More than 50,000 results' in response.getvalue()


def test_a_member_gets_the_file(client, member, found_series):
    """A signed-in user gets the rows of the results as a CSV file."""
    client.force_login(member)

    response = _csv(client)

    assert response.status_code == 200
    assert response['Content-Type'] == 'text/csv'
    assert response['Content-Disposition'].startswith(
        'attachment; filename=series_export_')
    lines = response.getvalue().decode('utf-8').splitlines()
    assert lines[0].startswith('\ufeffID,name,sort name,')
    assert len(lines) == 2
    assert lines[1].startswith('%d,CSV Test Series,CSV Test Series,'
                               % found_series.id)



# The three raw downloads of an Advanced Query: the links "as .csv or
# .json" under the result table (?_export=db_csv, db_json) and the
# CSV route.
RAW_DOWNLOADS = ['db_csv', 'db_json', 'csv_route']


def _raw(client, download, query):
    """
    Return the header (CSV) or the keys of the first row (JSON) and the
    rows of a raw download of the query, each row a dict by column.
    """
    if download == 'csv_route':
        response = client.get(reverse('process_advanced_search_csv'), query)
    else:
        response = client.get(reverse('process_advanced_search'),
                              dict(query, _export=download))
    assert response.status_code == 200
    text = response.getvalue().decode('utf-8-sig')
    if download == 'db_json':
        rows = json.loads(text)
        return list(rows[0]) if rows else [], rows
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    return reader.fieldnames, rows


def _ids(rows):
    """Return the ids of the rows; the CSV header names the id "ID"."""
    return [int(row['ID'] if 'ID' in row else row['id']) for row in rows]


@pytest.fixture
def linked_issues(country, language):
    """
    Three issues of one series: one with two brand emblems, one with two
    indicia printers, one with neither.
    """
    publisher = Publisher.objects.create(name='Raw Test Publisher',
                                         country=country, year_began=1950)
    series = Series.objects.create(
        name='Raw Test Series', sort_name='Raw Test Series',
        year_began=1950, country=country, language=language,
        publisher=publisher)
    printer = Printer.objects.create(name='Raw Test Printer',
                                     country=country)
    emblems, issue, printers = [
        [Brand.objects.create(name='Raw Test Emblem %d' % number)
         for number in (1, 2)],
        [Issue.objects.create(series=series, number=str(number),
                              sort_code=number) for number in (1, 2, 3)],
        [IndiciaPrinter.objects.create(
            name='Raw Test Indicia Printer %d' % number, parent=printer,
            country=country) for number in (1, 2)]]
    issue[0].brand_emblem.set(emblems)
    issue[1].indicia_printer.set(printers)
    return issue


@pytest.mark.parametrize('download', RAW_DOWNLOADS)
def test_each_issue_comes_once_in_a_raw_download(client, member,
                                                 linked_issues, download):
    """
    The page note promises a raw download that "contains no
    many-to-many relationships": an issue with two brand emblems or two
    indicia printers is one row, as on the result page.
    """
    client.force_login(member)
    query = {'target': 'issue', 'method': 'icontains', 'logic': 'False',
             'series': 'Raw Test Series'}

    _, rows = _raw(client, download, query)

    assert sorted(_ids(rows)) == sorted(
        issue.id for issue in linked_issues)


@pytest.mark.parametrize('download', RAW_DOWNLOADS)
def test_issues_by_series_follow_the_series_names(client, member, country,
                                                  language, download):
    """
    An issue search ordered First By Series lists the issues in the
    order of the names of their series, as the result pages do, not in
    the order of the series ids. The series are made in the reverse
    order of their names, and so are their issues.
    """
    publisher = Publisher.objects.create(name='Raw Order Publisher',
                                         country=country, year_began=1950)
    names = ['Raw Order Series B', 'Raw Order Series A']
    series = [Series.objects.create(
        name=name, sort_name=name, year_began=1950, country=country,
        language=language, publisher=publisher) for name in names]
    issue_of = {one.name: Issue.objects.create(series=one, number='1',
                                               sort_code=1)
                for one in series}
    client.force_login(member)
    query = {'target': 'issue', 'method': 'icontains', 'logic': 'False',
             'series': 'Raw Order Series', 'order1': 'series'}

    _, rows = _raw(client, download, query)

    assert _ids(rows) == [
        issue_of[name].id for name in sorted(names)]


@pytest.mark.parametrize('download', RAW_DOWNLOADS)
def test_series_by_publisher_follow_the_publisher_names(
        client, member, country, language, download):
    """
    A series search ordered First By Publisher lists the series in the
    order of the names of their publishers, as the result pages do, not
    in the order of the publisher ids. The publishers are made in the
    reverse order of their names, and so are their series.
    """
    names = ['Raw Order Publisher B', 'Raw Order Publisher A']
    series_of = {}
    for name in names:
        publisher = Publisher.objects.create(
            name=name, sort_name=name, country=country, year_began=1950)
        series_of[name] = Series.objects.create(
            name='Raw Publisher Order Series',
            sort_name='Raw Publisher Order Series', year_began=1950,
            country=country, language=language, publisher=publisher)
    client.force_login(member)
    query = {'target': 'series', 'method': 'icontains', 'logic': 'False',
             'series': 'Raw Publisher Order Series', 'order1': 'publisher'}

    _, rows = _raw(client, download, query)

    assert _ids(rows) == [
        series_of[name].id for name in sorted(names)]


@pytest.mark.parametrize('download', RAW_DOWNLOADS)
def test_a_raw_download_names_a_relation_by_its_field(client, member,
                                                      linked_issues,
                                                      download):
    """
    Guard: the column of the series of an issue is named "series" and
    holds the id of the series, as the downloads did; there is no
    "series_id" column, and no column of brand emblems or indicia
    printers, which are many-to-many relations.
    """
    client.force_login(member)
    query = {'target': 'issue', 'method': 'icontains', 'logic': 'False',
             'series': 'Raw Test Series'}

    header, rows = _raw(client, download, query)

    assert 'series' in header
    assert 'series_id' not in header
    assert {int(row['series']) for row in rows} == {
        linked_issues[0].series_id}
    assert not {'brand_emblem', 'brand emblem', 'indicia_printer',
                'indicia printer'} & set(header)
