# -*- coding: utf-8 -*-
"""Tests of the search of the sequences by job number."""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.stddata.models import Country, Language


def _issue(code):
    """
    Create an issue whose series and publisher have a new country and a
    new language with the given code, and return it.
    """
    country = Country.objects.create(code=code, name='Testland %s' % code)
    language = Language.objects.create(code=code, name='Testish %s' % code)
    publisher = Publisher.objects.create(
        name='Test Publisher %s' % code, country=country, year_began=1950)
    series = Series.objects.create(
        name='Test Series %s' % code, sort_name='Test Series %s' % code,
        year_began=1950, country=country, language=language,
        publisher=publisher, is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    return Issue.objects.create(number='1', series=series, sort_code=1,
                                publication_date='1950',
                                key_date='1950-01-00')


@pytest.fixture
def issue(db):
    """Return an issue without sequences."""
    return _issue('zz-one')


def _sequence(issue, title, job_number, type_name='comic story',
              deleted=False):
    """Add a sequence with the title and the job number to the issue."""
    return Story.objects.create(
        issue=issue, title='Sequence %s' % title, job_number=job_number,
        type=StoryType.objects.get(name=type_name), deleted=deleted,
        sequence_number=issue.story_set.count())


def _page(client, number, **filters):
    """Return the text of the page of the search for the job number."""
    response = client.get(
        reverse('story_by_job_number', kwargs={'number': number}), filters)
    assert response.status_code == 200
    return response.content.decode()


def _listed(client, number, **filters):
    """
    Return the titles that the page of the search lists, sorted, after a
    check that the page counts as many sequences as it lists.
    """
    page = _page(client, number, **filters)
    titles = sorted(set(re.findall(r'Sequence (\w+)', page)))
    count = re.search(r'\d+ to \d+ of (\d+) stor', page)
    assert int(count.group(1)) == len(titles)
    return titles


def test_the_text_is_searched_once(client, issue):
    """
    One statement of the request looks for the text in the job numbers:
    the filter, the count and the rows use what it found.
    """
    for title in ('one', 'two', 'three'):
        _sequence(issue, title, 'QX-77 %s' % title)

    with CaptureQueriesContext(connection) as queries:
        listed = _listed(client, 'QX-77')

    assert listed == ['one', 'three', 'two']
    searches = [query['sql'] for query in queries
                if re.search(r'job_number\W+LIKE\W+QX-77', query['sql'])]
    assert len(searches) == 1


def test_the_search_for_the_text_needs_no_order(client, issue):
    """
    The statement that looks for the text sorts nothing: an order by a
    column outside the index reads the row of each sequence found.
    """
    _sequence(issue, 'one', 'QX-77')
    _sequence(issue, 'two', 'QX-77')

    with CaptureQueriesContext(connection) as queries:
        assert _listed(client, 'QX-77') == ['one', 'two']

    searches = [query['sql'] for query in queries
                if re.search(r'job_number\W+LIKE\W+QX-77', query['sql'])]
    assert searches
    assert not [sql for sql in searches if 'ORDER BY' in sql]


def test_the_text_is_found_anywhere_in_the_number(client, issue):
    """
    The start, the middle and the end of a job number are found, in upper
    and in lower case, also in a field that holds several numbers.
    """
    _sequence(issue, 'start', '7qx-10')
    _sequence(issue, 'middle', 'A-7QX-B')
    _sequence(issue, 'end', '(7qX')
    _sequence(issue, 'several', 'B-12; 7QX-3')
    _sequence(issue, 'other', '7-QX')

    expected = ['end', 'middle', 'several', 'start']
    assert _listed(client, '7QX') == expected
    assert _listed(client, '7qx') == expected


@pytest.mark.parametrize('sign', ['%', '_'])
def test_a_wildcard_of_the_database_is_a_plain_sign(client, issue, sign):
    """A percent sign or an underscore finds only the numbers with it."""
    _sequence(issue, 'with', 'QX%s77' % sign)
    _sequence(issue, 'without', 'QX-77')

    assert _listed(client, sign) == ['with']
    assert _listed(client, 'X%s7' % sign) == ['with']


def test_deleted_and_unnumbered_sequences_are_left_out(client, issue):
    """The page neither lists nor counts them."""
    _sequence(issue, 'numbered', 'QX-77')
    _sequence(issue, 'unnumbered', '')
    _sequence(issue, 'deleted', 'QX-77', deleted=True)

    assert _listed(client, 'QX-77') == ['numbered']


def test_the_filters_keep_their_sequences(client, issue):
    """
    The filters offer the countries of the found sequences alone; a filter
    by country or by type lists the sequences with that value.
    """
    other_issue = _issue('zz-two')
    _sequence(issue, 'one', 'QX-77')
    _sequence(issue, 'cover', 'QX-77', type_name='cover')
    _sequence(other_issue, 'two', 'QX-77')
    _sequence(_issue('zz-three'), 'three', 'B-12')

    page = _page(client, 'QX-77')
    # the names of the countries and languages stand only in the filters
    for name in ('Testland', 'Testish'):
        assert '%s zz-one' % name in page
        assert '%s zz-two' % name in page
        assert '%s zz-three' % name not in page

    country = other_issue.series.country_id
    assert _listed(client, 'QX-77', country=country) == ['two']
    cover = StoryType.objects.get(name='cover').id
    assert _listed(client, 'QX-77', story_type=cover) == ['cover']


def test_a_search_without_a_result(client, issue):
    """The page says so and offers no country, language or publisher."""
    _sequence(issue, 'one', 'QX-77')

    page = _page(client, 'QX-78')

    assert 'No stories found.' in page
    assert 'Sequence one' not in page
    for field in ('country', 'language', 'publisher'):
        assert 'name="%s"' % field not in page
