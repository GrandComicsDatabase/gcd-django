# -*- coding: utf-8 -*-
"""Tests of the CSV download of the advanced search results."""

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Publisher, Series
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
    real_search = search.do_advanced_search

    def counted_search(request):
        """Run the real search, then report a count over the limit."""
        items, target = real_search(request)
        items.count = lambda: 50001
        return items, target

    monkeypatch.setattr(search, 'do_advanced_search', counted_search)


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

