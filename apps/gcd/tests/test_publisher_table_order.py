# -*- coding: utf-8 -*-
"""Tests of the order of the tables of publishers, brands and printers.

The heading of a column sorts the whole list, of which a page shows 100
rows. Many records have the same value, e.g. no year of the end. The
order of each column ends with the id, so that it is unique and each
record is on one page only.
"""

import pytest
from django.db.models import Count

from apps.gcd.models import Brand, BrandGroup, IndiciaPublisher, Publisher
from apps.gcd.models.publisher import BrandEmblemGroupTable, \
                                      BrandEmblemPublisherTable, \
                                      BrandEmblemSearchTable, \
                                      BrandGroupEmblemTable, \
                                      BrandGroupPublisherTable, \
                                      BrandGroupSearchTable, BrandUse, \
                                      IndiciaPublisherPublisherTable, \
                                      IndiciaPublisherSearchTable, \
                                      Printer, PrinterSearchTable, \
                                      PublisherSearchTable
from apps.stddata.models import Country

# For each table: the records that its page gives to it.
TABLES = (
  (PublisherSearchTable, lambda: Publisher.objects.all()),
  (IndiciaPublisherSearchTable, lambda: IndiciaPublisher.objects.all()),
  (IndiciaPublisherPublisherTable, lambda: IndiciaPublisher.objects.all()),
  (BrandGroupSearchTable, lambda: BrandGroup.objects.all()),
  (BrandGroupEmblemTable, lambda: BrandGroup.objects.all()),
  (BrandGroupPublisherTable, lambda: BrandGroup.objects.annotate(
      brand_emblem_count=Count('brand'))),
  (BrandEmblemSearchTable, lambda: Brand.objects.all()),
  (BrandEmblemGroupTable, lambda: Brand.objects.all()),
  (BrandEmblemPublisherTable, lambda: BrandUse.objects.annotate(
      issue_count=Count('emblem__issue'))),
  (PrinterSearchTable, lambda: Printer.objects.all()),
)


@pytest.mark.parametrize('direction', ('', '-'),
                         ids=('ascending', 'descending'))
@pytest.mark.parametrize(('table_class', 'get_records'), TABLES,
                         ids=[table.__name__ for table, _ in TABLES])
def test_the_order_of_each_column_ends_with_the_id(db, table_class,
                                                   get_records, direction):
    """No column of the table has an order that leaves equal rows free."""
    columns = [column.name for column in table_class(get_records()).columns
               if column.orderable]
    assert {'name', 'year_began', 'year_ended'} <= set(columns)

    last_keys = {}
    for column in columns:
        table = table_class(get_records(), order_by=direction + column)
        assert list(table.rows) == []
        last_keys[column] = table.data.data.query.order_by[-1:]

    assert last_keys == {column: ('id',) for column in columns}


def _publishers(**values):
    """Return a new publisher for each value of the field in `values`."""
    [(field, values)] = values.items()
    country = Country.objects.get_or_create(
        id=911, defaults={'code': 'r1', 'name': 'Testland R'})[0]
    return [Publisher.objects.create(name='Test Publisher', country=country,
                                     **{field: value}) for value in values]


def _numbers(publishers, order_by):
    """Return the places in `publishers` of the rows of the table."""
    table = PublisherSearchTable(Publisher.objects.all(), order_by=order_by)
    return [publishers.index(row.record) for row in table.rows]


@pytest.mark.parametrize(('order_by', 'numbers'), (
    ('year_began', [3, 1, 4, 0, 2]), ('-year_began', [1, 4, 3, 0, 2])))
def test_records_without_a_first_year_are_last(db, order_by, numbers):
    """In both directions, no year of the beginning comes last."""
    publishers = _publishers(year_began=(None, 1960, None, 1950, 1960))

    assert _numbers(publishers, order_by) == numbers


@pytest.mark.parametrize('field', ('year_ended', 'issue_count',
                                   'series_count', 'brand_count',
                                   'indicia_publisher_count'))
def test_equal_values_are_sorted_by_the_id(db, field):
    """Each column sorts by its value, and equal values by the id."""
    publishers = _publishers(**{field: (5, 7, 5, 3)})

    assert _numbers(publishers, field) == [3, 0, 2, 1]
    assert _numbers(publishers, '-' + field) == [1, 0, 2, 3]
