"""Public pages of a series that holds an "also known as" record.

Sources: #1179: "These records are not variant issues" and "In the
second series the record sits at its place: issue menu, Index Status,
Cover Scan Status, issue count, and Details by Issue". On the base
issue page every id attribute is unique and the menu of the third
line still leads to its issue. In Details by Issue the record's empty
cells are the table default, and the record sorts by the key date of
the issue it names. The guards at the end check, each on a rendered
page, that a record is told from an ordinary variant.
"""

from html.parser import HTMLParser
from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.tests.test_also_known_as_pages import _counted, _path, _read
from apps.stddata.models import Country, Language

VARIANT = 1
ALSO_KNOWN_AS = 2
SECOND_NAME = 'Second Series (Test Publisher, 1995 series)'
BASE_NAME = 'Test Series (Test Publisher, 2026 series)'


def _series(publisher, name, year, issue_count):
    """Return a new comics series of `publisher`."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=year, publisher=publisher,
        country=publisher.country, language=Language.objects.get(code='zq'),
        is_comics_publication=True, has_gallery=False,
        publication_dates=str(year), issue_count=issue_count)


@pytest.fixture
def catalog(db):
    """Second Series: 12 (January), 13 (March), the record 34 of Test
    Series #1 (February), 35 (April)."""
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Review'})[0]
    Language.objects.get_or_create(code='zq',
                                   defaults={'name': 'Testish Review'})
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1990)
    base_series = _series(publisher, 'Test Series', 2026, 2)
    second = _series(publisher, 'Second Series', 1995, 4)
    third = _series(publisher, 'Third Series', 2001, 1)
    base = Issue.objects.create(series=base_series, number='1', sort_code=1,
                                key_date='1995-02-00')
    following = Issue.objects.create(series=base_series, number='2',
                                     sort_code=2)

    def dated(number, sort_code, month):
        """Make an issue of the second series with a key date in 1995."""
        return Issue.objects.create(series=second, number=number,
                                    sort_code=sort_code,
                                    key_date='1995-%02d-00' % month)

    twelve, thirteen = dated('12', 12, 1), dated('13', 13, 3)
    record = Issue.objects.create(series=second, number='34', sort_code=14,
                                  variant_of=base,
                                  relation_type=ALSO_KNOWN_AS)
    thirty_five = dated('35', 15, 4)
    for series in (base_series, second):
        series.set_first_last_issues()
    return SimpleNamespace(
        publisher=publisher, base_series=base_series, second=second,
        third=third, base=base, following=following, twelve=twelve,
        thirteen=thirteen, record=record, thirty_five=thirty_five)


class _Ids(HTMLParser):
    """Collect the id attributes and the GET forms of a page."""

    def __init__(self):
        """Start with no id values and no forms."""
        super().__init__()
        self.ids = []
        self.forms = []

    def handle_starttag(self, tag, attrs):
        """Keep the id of a tag and the fields and options of each form."""
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.append(attrs['id'])
        if tag == 'form':
            self.forms.append({'action': attrs.get('action'), 'fields': {},
                               'select': None})
        elif self.forms and tag == 'input' and attrs.get('name') and \
                attrs.get('type') != 'submit':
            self.forms[-1]['fields'][attrs['name']] = attrs.get('value', '')
        elif self.forms and tag == 'select':
            self.forms[-1]['select'] = attrs.get('name')
            self.forms[-1]['options'] = []
        elif self.forms and tag == 'option':
            self.forms[-1]['options'].append(attrs.get('value'))


def _issue_page(client, issue):
    """Return the response of the issue page of an issue."""
    return client.get(issue.get_absolute_url())


def test_base_issue_page_has_unique_ids(client, catalog):
    """Every id on the base issue page is unique, and the line-3 menu
    still leads to the issue chosen in it.

    Every id attribute on the page is unique; the line-3 form (choose
    an issue, Go) still leads to that issue.
    """
    response = _issue_page(client, catalog.base)
    page = _Ids()
    page.feed(response.content.decode(response.charset))

    assert len(page.ids) == len(set(page.ids)), sorted(
        name for name in set(page.ids) if page.ids.count(name) > 1)
    line_three = [form for form in page.forms
                  if str(catalog.record.id) in form.get('options', [])]
    assert len(line_three) == 1
    form = line_three[0]
    data = dict(form['fields'], **{form['select']: catalog.thirteen.id})
    answer = client.get(form['action'], data)
    assert answer.status_code in (301, 302)
    assert _path(answer['Location']) == catalog.thirteen.get_absolute_url()


def _details(client, series, sort=None):
    """Return the rows of Details by Issue as {header: cell} dicts."""
    params = {'sort': sort} if sort else {}
    page = _read(client.get(reverse('series_details',
                                    kwargs={'series_id': series.id}),
                            params))
    for table in page.tables:
        rows = [row for row in table if row]
        if rows and 'Issue' in rows[0]:
            return [dict(zip(rows[0], row)) for row in rows[1:]]
    raise AssertionError('Details by Issue has no table of issues')


def test_details_sorts_the_record_by_its_issues_date(client, catalog):
    """The record sits between the issues dated before and after its
    indexed issue, in both directions of the Key Date order.

    #1179: "the record sits at its place: [...] Details by Issue". The
    rows are ordered by the key date, or for the record by the key date
    of its indexed issue, then by sort code.
    """
    ascending = [row['Issue'] for row in _details(client, catalog.second)]
    descending = [row['Issue']
                  for row in _details(client, catalog.second, '-key_date')]

    assert ascending == ['12', '34', '13', '35']
    assert descending == ['35', '13', '34', '12']


def test_details_record_cells_are_the_table_default(client, catalog):
    """The record's Indicia Publisher cell is the default of an empty
    cell, not "?".

    #1179: "In the second series the record sits at its place: [...]
    Details by Issue". The Indicia Publisher cell of the record is the
    table default, not "?".
    """
    row = next(row for row in _details(client, catalog.second)
               if row['Issue'] == '34')

    assert row['Indicia Publisher'] != '?'
    assert row['Indicia Publisher'] == row['Publication Date']
    assert row['Also Known As'] == '%s #1' % BASE_NAME


def test_details_queries_do_not_grow_with_the_records(client, catalog):
    """Details by Issue, sorted by key date through the indexed issues,
    runs as many queries with 3 records as with 1."""
    url = reverse('series_details', kwargs={'series_id': catalog.second.id})
    _counted(client, url)
    one, page = _counted(client, url)
    for number in range(2):
        base = Issue.objects.create(series=catalog.base_series,
                                    number=str(3 + number),
                                    sort_code=3 + number,
                                    key_date='1995-0%d-00' % (5 + number))
        Issue.objects.create(series=catalog.second, number=str(40 + number),
                             sort_code=20 + number, variant_of=base,
                             relation_type=ALSO_KNOWN_AS)

    three, page = _counted(client, url)

    assert '%s #4' % BASE_NAME in page.text
    assert three == one


def _timeline_numbers(page):
    """Return the numbers of the timeline's table of dated issues, in
    order, leaving out the rows of months with no issue."""
    for table in page.tables:
        rows = [row for row in table if row]
        if rows and 'Key Date' in rows[0] and 'Number' in rows[0]:
            return [cells['Number'] for cells in
                    (dict(zip(rows[0], row)) for row in rows[1:])
                    if cells.get('Number')]
    raise AssertionError('the timeline has no table of dated issues')


def test_timeline_places_the_record_at_its_issues_date(client, catalog):
    """The monthly timeline puts the record in the month of the key date
    of its indexed issue, as Details by Issue does, and not among the
    issues that cannot be placed.

    #1179: "Its other fields stay empty: cover, sequences and issue data
    are shown from the indexed issue" and "the record sits at its
    place". The record's issue, Test Series #1, is dated February 1995:
    between 12 (January) and 13 (March).
    """
    page = _read(client.get(reverse('series_timeline',
                                    kwargs={'series_id': catalog.second.id})))

    assert _timeline_numbers(page) == ['12', '34', '13', '35']
    assert 'cannot be placed in a timeline' not in page.text


def test_timeline_queries_do_not_grow_with_the_records(client, catalog):
    """The monthly timeline runs as many queries with 3 records, each
    dated through its indexed issue, as with 1."""
    url = reverse('series_timeline', kwargs={'series_id': catalog.second.id})
    _counted(client, url)
    one, page = _counted(client, url)
    for number in range(2):
        base = Issue.objects.create(series=catalog.base_series,
                                    number=str(3 + number),
                                    sort_code=3 + number,
                                    key_date='1995-0%d-00' % (5 + number))
        Issue.objects.create(series=catalog.second, number=str(40 + number),
                             sort_code=20 + number, variant_of=base,
                             relation_type=ALSO_KNOWN_AS)

    three, page = _counted(client, url)

    # the last record is on the page, in whichever table holds it
    assert any('41' in row for table in page.tables for row in table)
    assert three == one


def test_record_of_an_undated_issue_sorts_with_the_undated(client, catalog):
    """A record whose indexed issue has no key date has no date to sit
    at: Details by Issue puts it after the dated issues, in both
    directions of the Key Date order, as an issue without key date.

    #1179: "issue data are shown from the indexed issue"; beta's Key
    Date order puts the issues without key date last.
    """
    undated = Issue.objects.create(series=catalog.base_series, number='3',
                                   sort_code=3, key_date='')
    Issue.objects.create(series=catalog.second, number='36', sort_code=16,
                         variant_of=undated, relation_type=ALSO_KNOWN_AS)

    ascending = [row['Issue'] for row in _details(client, catalog.second)]
    descending = [row['Issue']
                  for row in _details(client, catalog.second, '-key_date')]

    assert ascending == ['12', '34', '13', '35', '36']
    assert descending == ['35', '13', '34', '12', '36']


def test_timeline_leaves_an_undated_variant_unplaced(client, catalog):
    """An ordinary variant without key date does not take the date of
    its base issue: the timeline lists it among the issues that cannot
    be placed, as on beta.

    #1179: "These records are not variant issues"; only a record takes
    the key date of the issue it names.
    """
    Issue.objects.create(series=catalog.second, number='12', sort_code=20,
                         variant_of=catalog.twelve, variant_name='Variant',
                         relation_type=VARIANT, key_date='')

    page = _read(client.get(reverse('series_timeline',
                                    kwargs={'series_id': catalog.second.id})))

    assert _timeline_numbers(page) == ['12', '34', '13', '35']
    assert 'cannot be placed in a timeline' in page.text


# Guards: a record told from an ordinary variant


def test_only_a_record_gives_the_third_line(client, catalog):
    """An ordinary variant in another series gives no "Also
    known as" line; with a variant and a record the line names the
    record's series."""
    plain = catalog.following
    Issue.objects.create(series=catalog.third, number='9', sort_code=1,
                         variant_of=plain, variant_name='Cover C',
                         relation_type=VARIANT)
    Issue.objects.create(series=catalog.third, number='10', sort_code=2,
                         variant_of=catalog.base, variant_name='Cover D',
                         relation_type=VARIANT)

    plain_text = _read(_issue_page(client, plain)).text
    base_text = _read(_issue_page(client, catalog.base)).text

    assert 'Also known as' not in plain_text
    assert 'Also known as %s #34' % SECOND_NAME in base_text
    assert 'Also known as Third Series' not in base_text


def _base_menu_label(client, catalog):
    """Return the label of the base in the menu of its own series."""
    page = _read(_issue_page(client, catalog.base))
    for select in page.selects:
        for value, selected, label in select['options']:
            if value == str(catalog.base.id) and selected:
                return label
    raise AssertionError('no menu of the base series')


def test_menu_counts_variants_not_records(client, catalog):
    """The base series menu marks the base "*2" for one variant, and
    nothing for a record alone."""
    assert '*' not in _base_menu_label(client, catalog)
    Issue.objects.create(series=catalog.base_series, number='1',
                         sort_code=3, variant_of=catalog.base,
                         variant_name='Cover B', relation_type=VARIANT)

    label = _base_menu_label(client, catalog)

    assert label.endswith('*2')


def test_details_names_no_base_for_an_ordinary_variant(client, catalog):
    """In a series holding a record and an ordinary variant
    of an issue of another series, only the record's Also Known As cell
    names an issue."""
    Issue.objects.create(series=catalog.second, number='2', sort_code=16,
                         variant_of=catalog.following,
                         variant_name='Cover X', relation_type=VARIANT)

    rows = {row['Issue']: row for row in _details(client, catalog.second)}

    assert rows['34']['Also Known As'] == '%s #1' % BASE_NAME
    variant = rows['2 [Cover X]']
    assert variant['Also Known As'] == variant['Publication Date']
    assert 'Test Series' not in variant['Also Known As']


def test_index_status_leaves_the_records_own_values_empty(client, catalog):
    """In Indexing State by Issue with variants, the
    record's cover sequence, cover scan and "?" credits are empty, while
    a variant with its own artwork shows its own values."""
    Issue.objects.create(series=catalog.second, number='12', sort_code=16,
                         variant_of=catalog.twelve, variant_name='Cover B',
                         variant_cover_status=3, relation_type=VARIANT)

    response = client.get(reverse('series_index_status',
                                  kwargs={'series_id': catalog.second.id}),
                          {'variants': '1'})

    assert response.status_code == 200
    header, *rows = list(response.context['table'].as_values())
    assert [row[0] for row in rows] == [
        '12', '13', '34', '35', '12 [Cover B]']
    columns = [header.index(name) for name in
               ('"?" Credits', 'Cover Sequence', 'Cover Scan')]
    record, variant = rows[2], rows[4]
    assert [record[i] for i in columns] == [None, None, None] or \
        [record[i] for i in columns] == ['', '', '']
    assert [variant[i] for i in columns] == [0, 'False', 'False']
