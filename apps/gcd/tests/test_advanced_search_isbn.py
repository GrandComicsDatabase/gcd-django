# -*- coding: utf-8 -*-
"""Tests of the ISBN and Barcode fields of the Advanced Query.

The search method of the form applies to both fields: "Contains" finds
the text at any place in the number, "Starts With" at its start, "Matches
Exactly" only the whole number. A whole valid ISBN is found in its ISBN-10
and in its ISBN-13 form, whatever the method (wiki ISBN: either form can
be the printed one).
"""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from stdnum import isbn as stdisbn

from apps.gcd.models import Brand, BrandGroup, Cover, IndiciaPublisher, \
                            Issue, Publisher, Series, Story, StoryType
from apps.gcd.views import search
from apps.gcd.views.search import do_advanced_search
from apps.stddata.models import Country, Language

CONTAINS = ('icontains', 'contains')
STARTS_WITH = ('istartswith', 'startswith')
EXACT = ('iexact', 'exact')
# 978-0-7851-9 is by chance a valid SBN, 978-0-7851-32 a valid ISBN-10
# and 0-7851-090-2, the start of an ISBN-10, a valid SBN.
VALID_STARTS = (
  ('978-0-7851-9000-4', '978-0-7851-9'),
  ('978-0-7851-3200-4', '978-0-7851-32'),
  ('0-7851-0902-1', '0-7851-090-2'),
)
# without an estimate of the rows in MySQL
SLOW = CONTAINS + ('startswith',)
# The two fields: name in the form, column, number of an issue, its start.
FIELDS = (
  ('isbn', 'valid_isbn', '978-0-7851-9000-4', '978-0-7851-90'),
  ('barcode', 'barcode', '70985397871800211', '709853978718'),
)


@pytest.fixture
def series(db):
    """Return a series, with ISBNs, for the issues of the tests."""
    country = Country.objects.get_or_create(
        code='xi', defaults={'name': 'Testland I'})[0]
    language = Language.objects.get_or_create(
        code='zxi', defaults={'name': 'Testish I'})[0]
    publisher = Publisher.objects.create(
        country=country, name='Test Publisher', year_began=1991)
    return Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1991,
        publisher=publisher, country=country, language=language,
        has_isbn=True)


def _issue(series, number, isbn, **kwargs):
    """Add an issue of `series` with the ISBN."""
    return Issue.objects.create(
        series=series, number=str(number), sort_code=number, isbn=isbn,
        valid_isbn=stdisbn.compact(isbn), **kwargs)


@pytest.fixture
def barcodes(series):
    """Return the series of the tests, now with barcodes too."""
    series.has_barcode = True
    series.save()
    return series


def _issue_with(series, number, field, text):
    """Add an issue of `series` with the text in the ISBN or barcode."""
    if field == 'isbn':
        return _issue(series, number, text)
    return _issue(series, number, '', barcode=text)


def _found(method, target='issue', **fields):
    """Return the ids that the Advanced Query finds, and its queries."""
    request = RequestFactory().get('/search/advanced/process/', {
        'target': target, 'method': method, **fields})
    request.user = AnonymousUser()
    with CaptureQueriesContext(connection) as queries:
        items, _ = do_advanced_search(request)
        ids = sorted(items.values_list('id', flat=True))
    return ids, [query['sql'] for query in queries.captured_queries]


def _search(method, isbn, target='issue'):
    """Return the ids that the Advanced Query finds for the ISBN."""
    request = RequestFactory().get('/search/advanced/process/', {
        'target': target, 'method': method, 'isbn': isbn})
    request.user = AnonymousUser()
    items, _ = do_advanced_search(request)
    return sorted(items.values_list('id', flat=True))


@pytest.mark.parametrize('method', CONTAINS + STARTS_WITH)
@pytest.mark.parametrize(('isbn', 'text'), VALID_STARTS,
                         ids=('sbn', 'isbn10', 'sbn_in_isbn10'))
def test_a_start_that_is_a_valid_shorter_number(series, method, isbn, text):
    """The start of an ISBN finds its issue when it is itself valid.

    The text can also be a whole number, so that issue stays found.
    """
    issue = _issue(series, 1, isbn)
    whole = _issue(series, 2, text)
    _issue(series, 3, '978-0-306-40615-7')

    assert _search(method, text) == [issue.id, whole.id]


def test_a_valid_part_inside_an_isbn_needs_contains(series):
    """"Contains" looks inside the ISBN, "Starts With" does not."""
    issue = _issue(series, 1, '978-978-078-519-2')

    for method in CONTAINS:
        assert _search(method, '978-0-7851-9') == [issue.id]
    for method in STARTS_WITH:
        assert _search(method, '978-0-7851-9') == []


@pytest.mark.parametrize('method', EXACT)
@pytest.mark.parametrize(('isbn', 'text'), VALID_STARTS,
                         ids=('sbn', 'isbn10', 'sbn_in_isbn10'))
def test_an_exact_search_finds_only_the_whole_number(series, method, isbn,
                                                     text):
    """"Matches Exactly" does not find an ISBN by its start."""
    _issue(series, 1, isbn)
    whole = _issue(series, 2, text)

    assert _search(method, text) == [whole.id]


@pytest.mark.parametrize('method', CONTAINS + STARTS_WITH + EXACT)
@pytest.mark.parametrize('text', ('0-306-40615-2', '978-0-306-40615-7'))
def test_a_whole_isbn_finds_both_forms(series, method, text):
    """A whole ISBN finds the issue with the ISBN-10 and the ISBN-13."""
    ten = _issue(series, 1, '0-306-40615-2')
    thirteen = _issue(series, 2, '978-0-306-40615-7')
    _issue(series, 3, '978-0-7851-9000-4')

    assert _search(method, text) == [ten.id, thirteen.id]


@pytest.mark.parametrize('text', ('978 0 7851 9', '978 0 7851 90'),
                         ids=('valid_sbn', 'not_valid'))
def test_spaces_in_the_start_of_an_isbn(series, text):
    """A start with spaces, as some books print it, finds the issue."""
    issue = _issue(series, 1, '978-0-7851-9000-4')

    assert _search('icontains', text) == [issue.id]


def test_a_series_without_isbns_is_not_searched(series):
    """An ISBN left on an issue of a series without ISBNs is not found."""
    _issue(series, 1, '978-0-7851-9000-4')
    series.has_isbn = False
    series.save()

    assert _search('icontains', '978-0-7851-9') == []


def test_a_series_without_barcodes_is_not_searched(barcodes):
    """A barcode left on an issue of a series without barcodes is not found."""
    issue = _issue_with(barcodes, 1, 'barcode', '70985397871800211')
    assert _found('icontains', barcode='709853978718')[0] == [issue.id]

    barcodes.has_barcode = False
    barcodes.save()

    assert _found('icontains', barcode='709853978718')[0] == []


@pytest.fixture
def records(barcodes):
    """Return each "Search For" of the form with its record of one issue."""
    series = barcodes
    parent = series.publisher
    group = BrandGroup.objects.create(name='Test Group', parent=parent,
                                      year_began=1991)
    emblem = Brand.objects.create(name='Test Emblem', year_began=1991)
    emblem.group.add(group)
    indicia_publisher = IndiciaPublisher.objects.create(
        name='Test Indicia Publisher', parent=parent,
        country=parent.country, year_began=1991)
    issue = _issue(series, 1, '978-0-7851-9000-4',
                   barcode='70985397871800211',
                   indicia_publisher=indicia_publisher)
    issue.brand_emblem.add(emblem)
    story = Story.objects.create(
        issue=issue, sequence_number=0,
        type=StoryType.objects.get(name='cover'))
    cover = Cover.objects.create(issue=issue)
    return {'issue': issue, 'sequence': story, 'cover': cover,
            'issue_cover': cover, 'series': series, 'publisher': parent,
            'brand_group': group, 'brand_emblem': emblem,
            'indicia_publisher': indicia_publisher}


def test_each_search_target_finds_its_record(records):
    """Every "Search For" of the form finds the record of the issue."""
    # the second text is not a valid number
    for text in ('978-0-7851-9', '978-0-7851-90'):
        for target, record in records.items():
            assert _search('icontains', text, target) == \
                [record.id], (target, text)


def test_each_search_target_finds_its_barcode(records):
    """Every "Search For" finds the record by a part of the barcode."""
    for target, record in records.items():
        found, _ = _found('icontains', target, barcode='709853978718')
        assert found == [record.id], target


def test_the_isbn_is_searched_with_its_index(series):
    """One query reads the ISBNs, the last one only the ids it found.

    In the query of the results, as a condition or as a subquery, a text
    at any place in the ISBN can make the database read every issue.
    """
    _issue(series, 1, '978-0-7851-9000-4')
    request = RequestFactory().get('/search/advanced/process/', {
        'target': 'issue', 'method': 'icontains', 'isbn': '978-0-7851-9'})
    request.user = AnonymousUser()

    with CaptureQueriesContext(connection) as queries:
        list(do_advanced_search(request)[0].values_list('id', flat=True))

    *before, results = [query['sql'] for query in queries.captured_queries]
    reads = [sql for sql in before if 'LIKE' in sql]
    assert len(reads) == 1
    assert "`valid_isbn` > ''" in reads[0]
    assert 'LIKE' not in results
    assert "`valid_isbn` " not in results.split(' WHERE ', 1)[1]


def test_starts_with_a_short_text_reads_no_ids_first(series):
    """"Starts With", case ignored, stays in the query of the results.

    978 is not a whole number and starts most ISBNs: a query for their
    ids would read them all, also when the other field leaves only a few
    issues.
    """
    issue = _issue(series, 1, '978-0-7851-9000-4')
    _issue(series, 2, '978-0-306-40615-7')
    request = RequestFactory().get('/search/advanced/process/', {
        'target': 'issue', 'method': 'istartswith', 'isbn': '978',
        'issues': '1'})
    request.user = AnonymousUser()

    with CaptureQueriesContext(connection) as queries:
        found = list(do_advanced_search(request)[0].values_list(
            'id', flat=True))

    assert found == [issue.id]
    reads = [query['sql'] for query in queries.captured_queries
             if 'LIKE' in query['sql']]
    assert reads == [queries.captured_queries[-1]['sql']]


@pytest.mark.parametrize('method', SLOW)
@pytest.mark.parametrize(('field', 'column', 'number', 'text'), FIELDS,
                         ids=('isbn', 'barcode'))
def test_a_part_of_a_number_is_searched_with_its_index(
        barcodes, method, field, column, number, text):
    """One query reads the numbers, the last one only the ids it found.

    MySQL has no estimate of the rows for these methods: a LIKE in the
    query of the results makes it read every issue.
    """
    issue = _issue_with(barcodes, 1, field, number)

    found, (*before, results) = _found(method, **{field: text})

    assert found == [issue.id]
    reads = [sql for sql in before if 'LIKE' in sql]
    assert len(reads) == 1
    assert "`%s` > ''" % column in reads[0]
    assert 'ORDER BY' not in reads[0]
    assert 'LIKE' not in results


@pytest.mark.parametrize(('field', 'column', 'number', 'text'), FIELDS,
                         ids=('isbn', 'barcode'))
def test_more_numbers_than_the_limit_are_all_found(
        barcodes, monkeypatch, field, column, number, text):
    """A text in more numbers than the limit finds all of them."""
    monkeypatch.setattr(search, 'ISSUE_NUMBER_LIMIT', 1)
    old = barcodes.publisher
    other = Publisher.objects.create(
        country=old.country, name='Other Publisher', year_began=1991)
    second = Series.objects.create(
        name='Other Series', sort_name='Other Series', year_began=1991,
        publisher=other, country=old.country, language=barcodes.language,
        has_isbn=True, has_barcode=True)
    issues = [_issue_with(one, 1, field, number)
              for one in (barcodes, second)]

    assert _found('icontains', **{field: text})[0] == \
        [issue.id for issue in issues]
    assert _found('icontains', 'publisher', **{field: text})[0] == \
        [old.id, other.id]


@pytest.mark.parametrize(('field', 'column', 'number', 'text'), FIELDS,
                         ids=('isbn', 'barcode'))
def test_as_many_numbers_as_the_limit_use_the_ids(
        barcodes, monkeypatch, field, column, number, text):
    """The limit itself still keeps the LIKE out of the results."""
    monkeypatch.setattr(search, 'ISSUE_NUMBER_LIMIT', 2)
    issues = [_issue_with(barcodes, i, field, number) for i in (1, 2)]

    found, queries = _found('icontains', **{field: text})

    assert found == [issue.id for issue in issues]
    assert 'LIKE' not in queries[-1]


def test_an_isbn_of_hyphens_alone_is_no_condition(series):
    """Hyphens alone are an empty text, which every issue contains."""
    issues = [_issue(series, 1, ''), _issue(series, 2, '978-0-7851-9000-4')]

    assert _search('icontains', '-') == [issue.id for issue in issues]


@pytest.mark.parametrize('limit', (10_000, 0))
def test_a_barcode_with_the_text_inside_does_not_start_with_it(
        barcodes, monkeypatch, limit):
    """"Starts With" looks only at the start, below and above the limit."""
    monkeypatch.setattr(search, 'ISSUE_NUMBER_LIMIT', limit)
    issue = _issue_with(barcodes, 1, 'barcode', '70985397871800211')
    _issue_with(barcodes, 2, 'barcode', '00709853978718')

    found, _ = _found('startswith', barcode='709853978718')

    assert found == [issue.id]
