# -*- coding: utf-8 -*-
"""Tests of the ISBN and Barcode tabs of the search as you type.

The page /search/name/ has tabs that search while the user types. The
ISBN and Barcode tabs send each keystroke to /isbn/search/ and
/barcode/search/, which put the table of the issues found into the page.
For speed they look only at the start of the ISBN or barcode, and only
from 8 characters (hyphens removed); a shorter text reads no issue.
"""

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Issue, Publisher, Series
from apps.stddata.models import Country, Language

# A valid ISBN-13, as a user types it, and as the issue stores it.
ISBN = '978-0-306-40615-7'
VALID_ISBN = '9780306406157'
BARCODE = '761941234567'
TABLE = 'gcd/bits/tw_render_table.html'
PAGE = 'gcd/search/tw_list_sortable.html'


@pytest.fixture
def series(db):
    """Return a series for the issues of the tests."""
    country, _ = Country.objects.get_or_create(
        code='xs', defaults={'name': 'Tab Test Country'})
    language, _ = Language.objects.get_or_create(
        code='zxs', defaults={'name': 'Tab Test Language'})
    publisher = Publisher.objects.create(
        country=country, name='Test Publisher', year_began=1991)
    return Series.objects.create(
        name='Tab Test Series', sort_name='Tab Test Series',
        year_began=1991, publisher=publisher, country=country,
        language=language)


def _issue(series, number, isbn='', barcode=''):
    """Add an issue of `series` with the ISBN and the barcode."""
    return Issue.objects.create(
        series=series, number=str(number), sort_code=number,
        isbn=isbn, valid_isbn=isbn.replace('-', ''), barcode=barcode)


def _post(path, text):
    """Send `text` to the tab as a keystroke does; return the response."""
    client = Client(raise_request_exception=False)
    return client.post(path, {'search': text})


def _templates(response):
    """Return the names of the templates of the response."""
    return [template.name for template in response.templates]


def test_isbn_tab_finds_the_issue_of_a_valid_isbn(series):
    """A valid ISBN lists its issue in the table of the tab."""
    issue = _issue(series, 1, isbn=ISBN)
    _issue(series, 2, isbn='978-1-86197-876-9')

    response = _post('/isbn/search/', ISBN)

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert '978-1-86197-876-9' not in body
    assert TABLE in _templates(response)
    # the tab shows the table only, not a whole page in the page
    assert PAGE not in _templates(response)


def test_isbn_tab_finds_the_issue_by_the_start_of_its_isbn(series):
    """The first 8 characters of an ISBN list its issue."""
    issue = _issue(series, 1, isbn=VALID_ISBN)

    response = _post('/isbn/search/', VALID_ISBN[:8])

    assert response.status_code == 200
    assert 'href="%s"' % issue.get_absolute_url() in \
        response.content.decode()
    assert TABLE in _templates(response)


def test_isbn_tab_does_not_look_inside_the_isbn(series):
    """8 characters from the middle of an ISBN do not list its issue."""
    issue = _issue(series, 1, isbn=VALID_ISBN)

    response = _post('/isbn/search/', VALID_ISBN[3:11])

    assert response.status_code == 200
    assert issue.get_absolute_url() not in response.content.decode()


def test_barcode_tab_finds_the_issue_by_the_start_of_its_barcode(series):
    """The first 8 characters of a barcode list its issue."""
    issue = _issue(series, 1, barcode=BARCODE)
    _issue(series, 2, barcode='123456789012')

    response = _post('/barcode/search/', BARCODE[:8])

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert '123456789012' not in body
    assert TABLE in _templates(response)
    assert PAGE not in _templates(response)


def test_barcode_tab_does_not_look_inside_the_barcode(series):
    """8 characters from the middle of a barcode do not list its issue."""
    issue = _issue(series, 1, barcode=BARCODE)

    response = _post('/barcode/search/', BARCODE[2:10])

    assert response.status_code == 200
    assert issue.get_absolute_url() not in response.content.decode()


@pytest.mark.parametrize(('path', 'text'), (
  ('/isbn/search/', VALID_ISBN[:7]),
  # 9 characters, 7 without the hyphens
  ('/isbn/search/', '978-0-306'),
  ('/barcode/search/', BARCODE[:7]),
), ids=('isbn', 'isbn_with_hyphens', 'barcode'))
def test_a_short_text_reads_no_issue(series, path, text):
    """Fewer than 8 characters give the empty table with no issue query."""
    issue = _issue(series, 1, isbn=VALID_ISBN, barcode=BARCODE)

    with CaptureQueriesContext(connection) as context:
        response = _post(path, text)

    assert response.status_code == 200
    assert issue.get_absolute_url() not in response.content.decode()
    assert TABLE in _templates(response)
    issue_queries = [query['sql'] for query in context.captured_queries
                     if 'gcd_issue' in query['sql']]
    assert issue_queries == []


def _queries(path, text, issues):
    """Return the number of queries of the tab that lists the issues."""
    with CaptureQueriesContext(connection) as context:
        response = _post(path, text)
    assert response.status_code == 200
    body = response.content.decode()
    for issue in issues:
        assert 'href="%s"' % issue.get_absolute_url() in body
    return len(context.captured_queries)


@pytest.mark.parametrize(('path', 'field'), (
  ('/isbn/search/', 'isbn'),
  ('/barcode/search/', 'barcode'),
), ids=('isbn', 'barcode'))
def test_queries_do_not_grow_with_the_issues(series, path, field):
    """A prefix of 30 issues runs the queries of a prefix of 1 issue."""
    one = [_issue(series, 1, **{field: '978111122220'})]
    thirty = [_issue(series, number, **{field: '97833334444%02d' % number})
              for number in range(2, 32)]

    assert _queries(path, '97811112', one) == \
        _queries(path, '97833334', thirty)
