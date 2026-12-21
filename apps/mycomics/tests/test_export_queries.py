"""The export of a My Comics collection reads the same number of queries
for any number of items, and writes the names of grade, locations and
tags, not the ids of their rows or HTML links."""
import csv
import re
from decimal import Decimal
from io import StringIO
from runpy import run_path

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.db.models.signals import post_init
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import include, path, reverse
from taggit.models import Tag

from apps.gcd.models import Issue, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem, Collector, \
                                 ConditionGrade, Location, PurchaseLocation
from apps.stddata.models import Currency, Date

# apps.mycomics.urls has the export view only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]


@pytest.fixture
def collection(client, db, settings):
    """A collection of the seeded owner with every optional field used."""
    settings.ROOT_URLCONF = __name__
    call_command('seed_development_data', verbosity=0)
    owner = Collection.objects.get(pk=1).collector
    client.force_login(owner.user)
    return Collection.objects.create(
        collector=owner, name='Test Export', condition_used=True,
        acquisition_date_used=True, sell_date_used=True,
        location_used=True, purchase_location_used=True, own_used=True,
        was_read_used=True, for_sale_used=True, signed_used=True,
        price_paid_used=True, market_value_used=True,
        sell_price_used=True, digital_used=True, rating_used=True)


def _add_items(collection, first, count):
    """Add count items, each with its own issue, publisher code, dates and
    keywords, so that every per-item column of the export has a value."""
    base = Issue.objects.filter(variant_of__isnull=True).first()
    code_type, _ = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Publisher Code'})
    currency = Currency.objects.first()
    for i in range(first, first + count):
        issue = Issue.objects.create(series=base.series, number=str(i),
                                     sort_code=100 + i, variant_of=base,
                                     title='Some Title %d' % i)
        PublisherCodeNumber.objects.create(issue=issue,
                                           number_type=code_type,
                                           number='C-%d' % i)
        item = CollectionItem.objects.create(
            issue=issue, own=True,
            acquisition_date=Date.objects.create(year='2020', month='03'),
            sell_date=Date.objects.create(year='2024'),
            price_paid=Decimal('3.99'), price_paid_currency=currency,
            market_value=Decimal('5.00'), market_value_currency=currency,
            sell_price=Decimal('6.00'), sell_price_currency=currency,
            is_digital=bool(i % 2), rating=i % 5 + 1)
        item.collections.add(collection)
        item.keywords.add('Some Tag', 'other tag %d' % i)


def _export(client, collection):
    """The rows of the CSV export of the collection and its query count."""
    url = reverse('export_collection',
                  kwargs={'collection_id': collection.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
        body = b''.join(response.streaming_content).decode('utf-8-sig')
    return list(csv.reader(StringIO(body))), len(queries.captured_queries)


def test_query_count_does_not_grow_with_the_items(client, collection):
    """1, 5 and 50 items cost the same queries: few and constant in the
    items (the speed rule of the site), not some per item."""
    counts = {}
    for size, added in [(1, 1), (5, 4), (50, 45)]:
        _add_items(collection, size - added + 1, added)
        rows, counts[size] = _export(client, collection)
        assert len(rows) == size + 1
    assert counts[5] == counts[1], counts
    assert counts[50] == counts[1], counts


def test_row_values_of_the_per_item_columns(client, collection):
    """Issue and dates are written as the export wrote them; the tags as
    plain names, sorted by name as the database sorts them (lower case
    'other' before 'Some')."""
    base = Issue.objects.filter(variant_of__isnull=True).first()
    Series.objects.filter(id=base.series_id).update(has_issue_title=True)
    _add_items(collection, 7, 1)
    issue = Issue.objects.get(number='7', variant_of=base)
    PublisherCodeNumber.objects.create(
        issue=issue, number_type_id=1, number='C-7-old', deleted=True)
    rows, _ = _export(client, collection)
    row = dict(zip(rows[0], rows[1]))
    assert row['issue'] == '7 - Some Title 7 [unnamed variant] (C-7)'
    assert row['acquisition date'] == '2020-03'
    assert row['sell date'] == '2024'
    assert row['tags'] == 'other tag 7, Some Tag'


def test_tags_with_names_equal_in_the_database_keep_one_order(client,
                                                              collection):
    """'b tag' and 'B tag', 'ete' with and without accents compare equal in
    the collation of the database (the catalogue has 5175 groups of tag
    names that differ only so): every row writes them as beta's export
    did, by name and then the older tag first, whatever order the tags
    were added to the item in. Source: rule D4 of the maintainer, orders
    are unique, order_by(..., 'id') (#873 r4733182384)."""
    low = Tag.objects.create(name='b tag', slug='b-tag-1')
    high = Tag.objects.create(name='B tag', slug='b-tag-2')
    accent = Tag.objects.create(name='\u00e9t\u00e9', slug='ete-1')
    plain = Tag.objects.create(name='ete', slug='ete-2')
    issue = Issue.objects.filter(variant_of__isnull=True).first()
    for i in range(50):
        item = CollectionItem.objects.create(issue=issue)
        item.collections.add(collection)
        added = [high, low, plain, accent] if i % 2 else \
            [low, high, accent, plain]
        for tag in added:
            item.keywords.add(tag)
    rows, _ = _export(client, collection)
    tags = [dict(zip(rows[0], row))['tags'] for row in rows[1:]]
    assert tags == 50 * ['b tag, B tag, \u00e9t\u00e9, ete']


def test_issue_without_a_single_code_or_title(client, collection):
    """Two active publisher codes give no code; no series title flag gives
    no title; a singleton [nn] issue writes an empty issue column, and an
    item without keywords an empty tags column."""
    _add_items(collection, 8, 1)
    issue = Issue.objects.get(number='8')
    PublisherCodeNumber.objects.create(
        issue=issue, number_type_id=1, number='C-8-second')
    single = Series.objects.create(
        name='Test Singleton', sort_name='Test Singleton',
        publisher=issue.series.publisher, country=issue.series.country,
        language=issue.series.language, year_began=2020,
        is_singleton=True, is_comics_publication=True)
    alone = Issue.objects.create(series=single, number='[nn]', sort_code=1)
    CollectionItem.objects.create(issue=alone).collections.add(collection)
    rows, _ = _export(client, collection)
    issues = {(r[0], r[3]): dict(zip(rows[0], r)) for r in rows[1:]}
    assert (issue.series.name, '8 [unnamed variant]') in issues
    assert issues[('Test Singleton', '')]['tags'] == ''


def test_code_of_another_type_is_not_a_publisher_code(client, collection):
    """A code of another type than Publisher Code (id 1) does not count:
    the issue column keeps the one publisher code, as the issue page and
    the issue search results show it (Issue._publisher_code_suffix)."""
    _add_items(collection, 7, 1)
    other_type, _ = CodeNumberType.objects.get_or_create(
        id=2, defaults={'name': 'Other Code'})
    PublisherCodeNumber.objects.create(
        issue=Issue.objects.get(title='Some Title 7'),
        number_type=other_type, number='X-7')
    rows, _ = _export(client, collection)
    assert dict(zip(rows[0], rows[1]))['issue'].endswith(' (C-7)')


def test_only_the_issues_of_the_items_are_read(client, collection):
    """The export builds the issues of its items and the issues they are
    variants of, never the other issues of the catalogue: the work grows
    with the collection, not with the database (the speed rule of the
    site)."""
    _add_items(collection, 1, 3)
    base = Issue.objects.filter(variant_of__isnull=True).first()
    for i in range(30):
        Issue.objects.create(series=base.series, number='other %d' % i,
                             sort_code=1000 + i)
    wanted = set(collection.items.values_list('issue_id', flat=True))
    wanted.add(base.id)
    built = set()

    def count_issue(sender, instance, **kwargs):
        """Note the id of every Issue built while the export runs."""
        built.add(instance.id)

    post_init.connect(count_issue, sender=Issue)
    try:
        rows, _ = _export(client, collection)
    finally:
        post_init.disconnect(count_issue, sender=Issue)
    assert len(rows) == 4
    assert built and built <= wanted, built - wanted


def test_dates_not_used_are_not_read(client, collection):
    """A collection that uses neither date field writes no date column and
    reads no date: no query of the export touches stddata_date (the speed
    rule of the site: no query the file does not need)."""
    _add_items(collection, 1, 3)
    Collection.objects.filter(id=collection.id).update(
        acquisition_date_used=False, sell_date_used=False)
    url = reverse('export_collection',
                  kwargs={'collection_id': collection.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
        body = b''.join(response.streaming_content).decode('utf-8-sig')
    header = next(csv.reader(StringIO(body)))
    assert 'acquisition date' not in header and 'sell date' not in header
    assert not [q['sql'] for q in queries.captured_queries
                if 'stddata_date' in q['sql']]


def test_grade_and_locations_are_written_by_name(client, collection):
    """Grade, location and purchase location are written as the item page
    shows them (templates/mycomics/collection_item.html: code - name of
    the grade, names of the locations) and as the first export wrote them
    (66a4d6dea: unicode(item.grade), unicode(item.location)), not as the
    ids of their rows."""
    owner = collection.collector
    grade = ConditionGrade.objects.create(scale=owner.grade_system,
                                          code='VF', name='Very Fine',
                                          value=8.0)
    item = CollectionItem.objects.create(
        issue=Issue.objects.filter(variant_of__isnull=True).first(),
        grade=grade,
        location=Location.objects.create(user=owner, name='Shelf A'),
        purchase_location=PurchaseLocation.objects.create(
            user=owner, name='Comic Shop & Co'))
    item.collections.add(collection)
    rows, _ = _export(client, collection)
    row = dict(zip(rows[0], rows[1]))
    assert row['grade'] == 'VF - Very Fine'
    assert row['location'] == 'Shelf A'
    assert row['purchase location'] == 'Comic Shop & Co'


def test_empty_grade_and_locations_stay_empty(client, collection):
    """An item without grade, location and purchase location writes three
    empty cells, as the export always did, not 'None' or '-'."""
    item = CollectionItem.objects.create(
        issue=Issue.objects.filter(variant_of__isnull=True).first())
    item.collections.add(collection)
    rows, _ = _export(client, collection)
    row = dict(zip(rows[0], rows[1]))
    assert (row['grade'], row['location'], row['purchase location']) == \
        ('', '', '')


@pytest.mark.parametrize('field, column, name', [
    ('location_used', 'location', 'Shelf A'),
    ('purchase_location_used', 'purchase location', 'Comic Shop')])
def test_one_of_the_two_locations_is_written_by_name(client, collection,
                                                     field, column, name):
    """A collection that uses only one of the two locations writes the
    name of this one, and no column of the other."""
    owner = collection.collector
    item = CollectionItem.objects.create(
        issue=Issue.objects.filter(variant_of__isnull=True).first(),
        location=Location.objects.create(user=owner, name='Shelf A'),
        purchase_location=PurchaseLocation.objects.create(
            user=owner, name='Comic Shop'))
    item.collections.add(collection)
    Collection.objects.filter(id=collection.id).update(
        location_used=False, purchase_location_used=False)
    Collection.objects.filter(id=collection.id).update(**{field: True})
    rows, _ = _export(client, collection)
    row = dict(zip(rows[0], rows[1]))
    assert {key: row[key] for key in ('location', 'purchase location')
            if key in row} == {column: name}


def test_item_of_an_issue_deleted_from_the_gcd_is_written(client,
                                                          collection):
    """The collection page keeps an item whose issue was deleted from the
    GCD ('This issue was deleted from the GCD.'), and so does the file:
    its row has the same values as before the deletion."""
    _add_items(collection, 1, 2)
    before, _ = _export(client, collection)
    Issue.objects.filter(number='1', title='Some Title 1').update(
        deleted=True)
    assert collection.items.filter(issue__deleted=True).count() == 1
    rows, _ = _export(client, collection)
    assert len(rows) == 3
    assert rows == before


def test_tags_are_plain_names(client, collection):
    """The tags cell is the names of the tags joined by ', ', sorted by
    name, as the tags were written when they were added to the export
    (6bd0a4aaf): no links of the item page. No HTML escaping either: a
    CSV cell is text, not HTML ('Tom & Jerry' stays as it is)."""
    item = CollectionItem.objects.create(
        issue=Issue.objects.filter(variant_of__isnull=True).first())
    item.collections.add(collection)
    item.keywords.add('Some Tag', 'Tom & Jerry', 'a <b>')
    rows, _ = _export(client, collection)
    assert dict(zip(rows[0], rows[1]))['tags'] == \
        'a <b>, Some Tag, Tom & Jerry'


def test_query_count_with_grades_and_locations_does_not_grow(client,
                                                             collection):
    """Items that each have their own grade, location and purchase
    location cost the same queries for 1 and for 20 items: their names
    are read for all the items together, not per item (the speed rule of
    the site)."""
    owner = collection.collector
    issue = Issue.objects.filter(variant_of__isnull=True).first()
    counts = {}
    for size, added in [(1, 1), (20, 19)]:
        for i in range(size - added, size):
            item = CollectionItem.objects.create(
                issue=issue,
                grade=ConditionGrade.objects.create(
                    scale=owner.grade_system, code='G%d' % i,
                    name='Grade %d' % i, value=float(i)),
                location=Location.objects.create(
                    user=owner, name='Shelf %d' % i),
                purchase_location=PurchaseLocation.objects.create(
                    user=owner, name='Shop %d' % i))
            item.collections.add(collection)
        rows, counts[size] = _export(client, collection)
        assert len(rows) == size + 1
        assert dict(zip(rows[0], rows[-1]))['location'].startswith('Shelf')
    assert counts[20] == counts[1], counts


def test_tag_of_another_object_with_the_same_id_is_not_written(client,
                                                               collection):
    """Collections have tags too, in the same table as the items' tags,
    told apart by their content type: the tag of the collection whose id
    is the id of an exported item is not one of the item's tags, and the
    tags column writes only the item's own (as the item page shows them,
    templates/mycomics/collection_item.html: item.keywords)."""
    item = CollectionItem.objects.create(
        issue=Issue.objects.filter(variant_of__isnull=True).first())
    item.collections.add(collection)
    item.keywords.add('Item Tag')
    namesake = Collection.objects.filter(id=item.id).first() or \
        Collection.objects.create(id=item.id, collector=collection.collector,
                                  name='Test Same Id')
    namesake.keywords.add('Collection Tag')
    rows, _ = _export(client, collection)
    assert dict(zip(rows[0], rows[1]))['tags'] == 'Item Tag'


def _rows_read(client, collection):
    """The CSV rows of the export and the number of database rows that
    all its queries returned."""
    read = []

    def count_rows(execute, sql, params, many, context):
        """Run the query and note how many rows it returned."""
        result = execute(sql, params, many, context)
        read.append(max(context['cursor'].rowcount, 0))
        return result

    with connection.execute_wrapper(count_rows):
        rows, _ = _export(client, collection)
    return rows, sum(read)


def test_tags_of_other_collections_are_not_read(client, collection):
    """The rows the export reads do not grow when items of another
    collection get tags: the tags are read for the exported items only,
    so the work grows with the collection, not with the database (the
    speed rule of the site)."""
    _add_items(collection, 1, 3)
    rows, before = _rows_read(client, collection)
    other = Collection.objects.create(collector=collection.collector,
                                      name='Test Other')
    issue = Issue.objects.filter(variant_of__isnull=True).first()
    for i in range(30):
        item = CollectionItem.objects.create(issue=issue)
        item.collections.add(other)
        item.keywords.add('Some Tag', 'other tag %d' % i, 'more %d' % i)
    again, after = _rows_read(client, collection)
    assert again == rows
    assert after == before, (before, after)


def test_grade_and_locations_not_used_are_not_read(client, collection):
    """A collection that uses neither grade, location nor purchase
    location writes none of their columns and reads none of their names,
    even when its items still have them from before: no query of the
    export touches their tables (the view reads them 'only when the
    collection uses the field'; the speed rule of the site: no query the
    file does not need)."""
    owner = collection.collector
    item = CollectionItem.objects.create(
        issue=Issue.objects.filter(variant_of__isnull=True).first(),
        grade=ConditionGrade.objects.create(scale=owner.grade_system,
                                            code='VF', name='Very Fine',
                                            value=8.0),
        location=Location.objects.create(user=owner, name='Shelf A'),
        purchase_location=PurchaseLocation.objects.create(
            user=owner, name='Comic Shop'))
    item.collections.add(collection)
    Collection.objects.filter(id=collection.id).update(
        condition_used=False, location_used=False,
        purchase_location_used=False)
    url = reverse('export_collection',
                  kwargs={'collection_id': collection.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
        body = b''.join(response.streaming_content).decode('utf-8-sig')
    header = next(csv.reader(StringIO(body)))
    assert not {'grade', 'location', 'purchase location'} & set(header)
    tables = ['`%s`' % model._meta.db_table
              for model in (ConditionGrade, Location, PurchaseLocation)]
    assert not [q['sql'] for q in queries.captured_queries
                if any(table in q['sql'] for table in tables)]


def _columns_read(queries, table):
    """The columns of the table that the captured queries name."""
    return set(re.findall(r'`%s`\.`(\w+)`' % table,
                          ' '.join(q['sql'] for q in queries)))


def _queries_from(queries, table):
    """The captured queries whose main table (the first FROM) is the
    table, so that each read of the export is checked on its own."""
    return [q for q in queries
            if q['sql'].split(' FROM ', 1)[-1].startswith('`%s`' % table)]


def test_issues_and_series_read_only_the_columns_written(client,
                                                         collection):
    """Each read of the export takes from the issue and series rows only
    the columns that it needs. The read of the issues for the issue
    column takes number, title, volume, the volume flags, variant name
    and variant link, and the series flags is_singleton and
    has_issue_title. The read of the rows of the file takes series name,
    year and publisher, isbn and barcode, and the sort columns that
    order the rows (CollectionItem.Meta.ordering). No read takes the
    long texts of the rows (issue notes and editing, series notes and
    tracking notes) or a column of the other read: the speed rule of
    the site, no column the file does not need (the triage of the
    queries of the open PRs, S968)."""
    _add_items(collection, 1, 3)
    url = reverse('export_collection',
                  kwargs={'collection_id': collection.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
        b''.join(response.streaming_content)
    captured = queries.captured_queries
    issue_reads = _queries_from(captured, 'gcd_issue')
    item_rows = _queries_from(captured, 'mycomics_collection_item')
    others = [q for q in captured
              if q not in issue_reads and q not in item_rows]
    assert issue_reads and item_rows
    assert _columns_read(issue_reads, 'gcd_issue') <= {
        'id', 'number', 'title', 'volume', 'volume_not_printed',
        'display_volume_with_number', 'variant_name', 'variant_of_id',
        'series_id'}
    assert _columns_read(issue_reads, 'gcd_series') <= {
        'id', 'is_singleton', 'has_issue_title'}
    assert _columns_read(item_rows, 'gcd_issue') <= {
        'id', 'series_id', 'isbn', 'barcode', 'sort_code'}
    assert _columns_read(item_rows, 'gcd_series') <= {
        'id', 'name', 'year_began', 'publisher_id', 'sort_name'}
    assert not _columns_read(others, 'gcd_issue') | \
        _columns_read(others, 'gcd_series')


def test_issue_column_of_variants_volumes_and_dual_numbers(client,
                                                           collection):
    """The issue column is written as the export wrote it before: the
    volume with the number when the flag is set (v2#52; in brackets when
    the volume is not printed, as for numbers not printed in the wiki
    page Issue_Numbers), dual indicia numbers as entered ('69 / 9'), the
    variant name or '[unnamed variant]', the one publisher code. The
    added issues cost no added query: a column left out of the issues
    read would cost one query per item."""
    _add_items(collection, 1, 1)
    _, plain_count = _export(client, collection)
    base = Issue.objects.filter(variant_of__isnull=True).first()
    for sort_code, fields in enumerate([
      dict(number='52', volume='2', display_volume_with_number=True),
      dict(number='53', volume='2', display_volume_with_number=True,
           volume_not_printed=True),
      dict(number='69 / 9'),
      dict(number='70', variant_of=base, variant_name='Newsstand')],
      start=500):
        issue = Issue.objects.create(series=base.series,
                                     sort_code=sort_code, **fields)
        CollectionItem.objects.create(issue=issue).collections.add(
            collection)
    rows, count = _export(client, collection)
    written = sorted(dict(zip(rows[0], row))['issue'] for row in rows[1:])
    assert written == ['1 [unnamed variant] (C-1)', '69 / 9',
                       '70 [Newsstand]', '[v2]#53', 'v2#52']
    assert count == plain_count, (plain_count, count)


# The columns of the file of each optional field of a collection; the
# currency of a price has a column with no name.
OPTIONAL_COLUMNS = {
    'condition_used': ['grade'], 'own_used': ['ownership'],
    'acquisition_date_used': ['acquisition date'],
    'sell_date_used': ['sell date'], 'location_used': ['location'],
    'purchase_location_used': ['purchase location'],
    'was_read_used': ['was read'], 'for_sale_used': ['for sale'],
    'signed_used': ['signed'], 'price_paid_used': ['price paid', ''],
    'market_value_used': ['market value', ''],
    'sell_price_used': ['sell price', ''],
    'digital_used': ['is digital'], 'rating_used': ['rating']}


def test_every_optional_field_of_the_collection_has_a_column(client,
                                                             collection):
    """The file has a column for each optional field that the owner turns
    on in the form of the collection ('show ...', 'track digital
    versions', 'rate comics'), as the item page has a line for it
    (templates/mycomics/collection_item.html). A new optional field of
    the model fails here until the export writes it."""
    fields = {field.name for field in Collection._meta.get_fields()
              if field.name.endswith('_used')}
    assert set(OPTIONAL_COLUMNS) == fields
    _add_items(collection, 1, 1)
    full = _export(client, collection)[0][0]
    for name, columns in OPTIONAL_COLUMNS.items():
        Collection.objects.filter(id=collection.id).update(**{name: False})
        header = _export(client, collection)[0][0]
        Collection.objects.filter(id=collection.id).update(**{name: True})
        start = full.index(columns[0])
        assert full[start:start + len(columns)] == columns
        assert header == full[:start] + full[start + len(columns):], name


@pytest.mark.parametrize('rating, digital, written', [
    (None, False, ['False', '']),
    (1, True, ['True', '1 - Poor']),
    (4, False, ['False', '4 - Very Good']),
    (5, True, ['True', '5 - Excellent'])])
def test_digital_and_rating_are_written(client, collection, rating, digital,
                                        written):
    """The digital flag is written like the other flags of an item (read,
    for sale, signed), the rating as the item page and the form of the
    item show it ('4 - Very Good'), an item without rating as an empty
    cell. The two columns are the last ones: the columns that the file
    already had keep their places."""
    item = CollectionItem.objects.create(
        issue=Issue.objects.filter(variant_of__isnull=True).first(),
        rating=rating, is_digital=digital)
    item.collections.add(collection)
    rows, _ = _export(client, collection)
    assert rows[0][-4:] == ['isbn', 'barcode', 'is digital', 'rating']
    assert rows[1][-2:] == written


def test_digital_and_rating_not_used_have_no_column(client, collection):
    """A collection that uses neither field writes neither column, also
    when its items still have the values from before."""
    _add_items(collection, 1, 1)
    Collection.objects.filter(id=collection.id).update(
        digital_used=False, rating_used=False)
    rows, _ = _export(client, collection)
    assert rows[0][-1] == 'barcode'
    assert not {'is digital', 'rating'} & set(rows[0])


@pytest.mark.parametrize('field, column', [('digital_used', 'is digital'),
                                           ('rating_used', 'rating')])
def test_one_of_digital_and_rating_has_its_own_column(client, collection,
                                                      field, column):
    """A collection that uses only one of the two fields writes the column
    of this field, not of the other."""
    Collection.objects.filter(id=collection.id).update(
        digital_used=False, rating_used=False)
    Collection.objects.filter(id=collection.id).update(**{field: True})
    rows, _ = _export(client, collection)
    assert rows[0][-2:] == ['barcode', column]


def test_collection_without_items_has_only_the_header(client, collection):
    """A collection with no item gives the columns and no row."""
    rows, _ = _export(client, collection)
    assert len(rows) == 1
    assert rows[0][:4] == ['series', 'publisher', 'series year', 'issue']


def test_collection_of_another_user_has_no_file(client, collection):
    """Only the owner gets the file of a collection."""
    other = User.objects.create_user('other_collector')
    Collector.objects.create_collector(other)
    client.force_login(other)
    response = client.get(reverse('export_collection',
                                  kwargs={'collection_id': collection.id}))
    assert response.status_code == 404
