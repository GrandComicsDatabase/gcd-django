"""Tests of the queries of the list of the issues of a printer.

The list /printer/N/issues/ shows for each issue its publisher with the
flag of its country, its series and its number, with the publisher code
number and, for an unnamed variant, the words of the issue it is a
variant of. It loads them with the page, so its number of queries does
not grow with the number of rows.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.gcd.models.publisher import IndiciaPrinter, Printer
from apps.stddata.models import Country, Language

FEW = 'Printer Few Rows'
MANY = 'Printer Many Rows'
MANY_ROWS = 4
# the sortings of the table: by date (the default), by publisher, by
# issue and by on-sale date
SORTS = [None, 'publisher', '-publisher', 'issue', 'on_sale_date']


def _printer_with_rows(name, rows):
    """
    Add a printer whose indicia printer prints `rows` unnamed variants,
    each of its own publisher, country and series, each with an active
    and a deleted publisher code number and an active code number of
    another type. Return the printer and the texts that the rows of its
    list show.
    """
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Test Code'})[0]
    # Issue._publisher_code_suffix() shows the type-1 code only
    other_type = CodeNumberType.objects.get_or_create(
        name='Other Test Code')[0]
    printer = Printer.objects.create(
        name=name, year_began=1950,
        country=Country.objects.create(code='zz-%s' % name[8],
                                       name='Country of ' + name))
    indicia_printer = IndiciaPrinter.objects.create(
        name=name, year_began=1950, parent=printer, country=printer.country)
    shown = []
    for row in range(rows):
        label = '%s %d' % (name, row)
        country = Country.objects.create(code='zz-%s%d' % (name[8], row),
                                         name='Country %s' % label)
        publisher = Publisher.objects.create(
            name='Publisher %s' % label, country=country, year_began=1950)
        series = Series.objects.create(
            name='Series %s' % label, sort_name='Series %s' % label,
            year_began=1950, country=country,
            language=Language.objects.get_or_create(
                code='zz', defaults={'name': 'Printish'})[0],
            publisher=publisher, is_comics_publication=True,
            has_gallery=False, issue_count=1)
        base_issue = Issue.objects.create(
            number=str(row + 1), series=series, sort_code=0,
            publication_date='1950', key_date='1950-01-00')
        # an unnamed variant: its name reads the issue it is a variant of
        issue = Issue.objects.create(
            number=str(row + 1), series=series, sort_code=1,
            variant_of=base_issue, publication_date='1950',
            key_date='1950-01-00')
        issue.indicia_printer.add(indicia_printer)
        Series.objects.filter(pk=series.pk).update(first_issue=base_issue,
                                                   last_issue=issue)
        # an active code number, shown after the issue number, and a
        # deleted one, which is not shown
        PublisherCodeNumber.objects.create(
            issue=issue, number_type=code_type, number='C-%s' % label)
        PublisherCodeNumber.objects.create(
            issue=issue, number_type=code_type, number='Old %s' % label,
            deleted=True)
        PublisherCodeNumber.objects.create(
            issue=issue, number_type=other_type, number='X-%s' % label)
        shown += [series.name, '[unnamed variant] (C-%s)' % label,
                  publisher.name, country.name]
    return printer, shown


@pytest.fixture
def printers(db):
    """A printer with one row in its list and a printer with several."""
    return (_printer_with_rows(FEW, 1), _printer_with_rows(MANY, MANY_ROWS))


def _get(client, printer, sort):
    """Return the text of the list of the printer and its queries."""
    data = {'sort': sort} if sort else {}
    with CaptureQueriesContext(connection) as queries:
        response = client.get(printer.get_absolute_url() + 'issues/', data)
    assert response.status_code == 200
    return response.content.decode(), len(queries)


@pytest.mark.parametrize('sort', SORTS)
def test_queries_do_not_grow_with_the_rows(client, printers, sort):
    """
    The list with several rows runs as many queries as the list with
    one row, and shows each row with its publisher, country, series and
    issue number, with the type-1 code number only.
    """
    (few, _), (many, shown) = printers
    # the first page also fills the caches of the site
    _get(client, few, sort)
    _, few_queries = _get(client, few, sort)

    page, many_queries = _get(client, many, sort)

    assert many_queries == few_queries
    for text in shown:
        assert text in page
    assert 'Old ' + MANY not in page
    assert 'X-' + MANY not in page


def test_the_list_counts_its_rows_without_their_texts(client, printers):
    """
    The pages of the list count the issues of the printer by their ids:
    the count does not read the texts of the issues, such as their notes,
    which only the rows of the page need.
    """
    (_, _), (many, _) = printers

    with CaptureQueriesContext(connection) as context:
        response = client.get(many.get_absolute_url() + 'issues/')

    assert response.status_code == 200
    text = ' '.join(response.content.decode().split())
    assert '1 to %d of %d issues' % (MANY_ROWS, MANY_ROWS) in text
    counts = [query['sql'] for query in context.captured_queries
              if query['sql'].startswith('SELECT COUNT(*)')]
    assert counts
    assert [sql for sql in counts if '`notes`' in sql] == []
