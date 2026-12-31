"""Details by Issue of the series of an issue known in a second series.

Sources: ballot 179 ("The same story sequences would be shown in two
places, the issue display would note that the issue is known under two
names") and issue #1179 ("Details by Issue, which gets an 'Also Known
As' column, hidden when empty"; "Tim Holt #1 [A-1 #14] shows 'Also
known as A-1 (Magazine Enterprises, 1945 series) #14'").

The column is shown where the record is, naming the indexed issue. Here
it is also shown in the series of the indexed issue: when one of its
issues has an "also known as" record, the cell of that issue names the
record's series and number, with a link to that series; an issue
without a record has an empty cell; a series with no record anywhere
has no column.
"""

from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.gcd.models import Issue, Publisher
from apps.gcd.tests.test_also_known_as_pages import (
    _Page, _counted, _path, _series, _squeeze)
from apps.stddata.models import Country, Language

# The values of relation_type, from #1179: "1 variant (every existing
# variant), 2 also known as".
VARIANT = 1
ALSO_KNOWN_AS = 2
COLUMN = 'Also Known As'
SECOND_NAME = 'Second Series (Test Publisher, 1995 series)'


@pytest.fixture
def catalog(db):
    """Test Series #1 and #2; #1 is known as Second Series #34.

    Second Series holds 12, 13, the record "34" of Test Series #1, then
    35. Test Series #2 has no record.
    """
    country = Country.objects.get_or_create(
        id=9179, defaults={'code': 'zq', 'name': 'Testland AKA'})[0]
    Language.objects.get_or_create(
        id=9179, defaults={'code': 'zq', 'name': 'Testish AKA'})
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1990)
    base_series = _series(publisher, 'Test Series', 2026, 2)
    second = _series(publisher, 'Second Series', 1995, 4)
    base = Issue.objects.create(series=base_series, number='1',
                                sort_code=1, key_date='2026-05-00')
    following = Issue.objects.create(series=base_series, number='2',
                                     sort_code=2, key_date='2026-06-00')
    for sort_code, number in ((12, '12'), (13, '13'), (15, '35')):
        Issue.objects.create(series=second, number=number,
                             sort_code=sort_code)
    record = Issue.objects.create(
        series=second, number='34', sort_code=14, variant_of=base,
        relation_type=ALSO_KNOWN_AS)
    for series in (base_series, second):
        series.set_first_last_issues()
    return SimpleNamespace(publisher=publisher, base_series=base_series,
                           second=second, base=base, following=following,
                           record=record)


class _Cells(_Page):
    """A parsed page that also keeps the links of each table cell."""

    def __init__(self):
        """Start with no cell links and no open cell."""
        super().__init__()
        self.cell_links = []
        self._hrefs = None

    def handle_starttag(self, tag, attrs):
        """Open the link list of a cell and keep the href of its links."""
        super().handle_starttag(tag, attrs)
        if tag in ('td', 'th') and self._cell is not None:
            self._hrefs = []
        elif tag == 'a' and self._hrefs is not None:
            self._hrefs.append(dict(attrs).get('href') or '')

    def handle_endtag(self, tag):
        """Keep the link list of a cell with its table, row and column."""
        if tag in ('td', 'th') and self._hrefs is not None:
            row = self.tables[-1][-1]
            self.cell_links.append((len(self.tables) - 1,
                                    len(self.tables[-1]) - 1,
                                    len(row), self._hrefs))
            self._hrefs = None
        super().handle_endtag(tag)


def _details(response):
    """Return the rows of Details by Issue as {header: (text, links)}.

    Return None for the header row when the page has no table of issues.
    """
    assert response.status_code == 200
    page = _Cells()
    page.feed(response.content.decode(response.charset))
    links = {(t, r, c): hrefs for t, r, c, hrefs in page.cell_links}
    for t, table in enumerate(page.tables):
        rows = [(r, row) for r, row in enumerate(table) if row]
        if rows and 'Issue' in rows[0][1]:
            header = rows[0][1]
            return [{name: (_squeeze([text]),
                            links.get((t, r, c), []))
                     for c, (name, text) in enumerate(zip(header, row))}
                    for r, row in rows[1:]]
    raise AssertionError('Details by Issue has no table of issues')


def _details_of(client, series):
    """Return the parsed Details by Issue page of a series."""
    return _details(client.get(reverse('series_details',
                                       kwargs={'series_id': series.id})))


def test_base_series_has_the_column(client, catalog):
    """Details by Issue of Test Series names Second Series #34 for #1.

    Ballot 179: "the issue display would note that the issue is known
    under two names"; #1179: "Details by Issue, which gets an 'Also
    Known As' column, hidden when empty", and the name of the record is
    "<series> #<number>", as "A-1 (Magazine Enterprises, 1945 series)
    #14".
    """
    rows = _details_of(client, catalog.base_series)

    by_number = {row['Issue'][0]: row for row in rows}
    assert COLUMN in by_number['1']
    text, _ = by_number['1'][COLUMN]
    assert text == '%s #34' % SECOND_NAME


def test_base_series_cell_links_to_the_second_series(client, catalog):
    """The cell of #1 leads to the series where the record is.

    Ballot 179: "The same story sequences would be shown in two places";
    the cell names the record's series with a link to that series.
    """
    rows = _details_of(client, catalog.base_series)

    by_number = {row['Issue'][0]: row for row in rows}
    assert COLUMN in by_number['1']
    _, hrefs = by_number['1'][COLUMN]
    assert catalog.second.get_absolute_url() in [_path(h) for h in hrefs]


def test_issue_without_a_record_has_an_empty_cell(client, catalog):
    """#2 of Test Series has no record: its cell names no series.

    #1179: "'Also Known As' column, hidden when empty": the column is
    there for #1, and the cell of #2 is empty of any name and link.
    """
    rows = _details_of(client, catalog.base_series)

    by_number = {row['Issue'][0]: row for row in rows}
    assert COLUMN in by_number['2']
    text, hrefs = by_number['2'][COLUMN]
    assert SECOND_NAME not in text and '#34' not in text
    assert catalog.second.get_absolute_url() not in [
        _path(h) for h in hrefs]


def test_series_with_no_record_has_no_column(client, catalog):
    """A series none of whose issues has a record shows no column.

    #1179: "hidden when empty". Third Series #7 has an ordinary variant
    in another series: a variant is not a record ("These records are
    not variant issues").
    """
    third = _series(catalog.publisher, 'Third Series', 2001, 1)
    seven = Issue.objects.create(series=third, number='7', sort_code=1)
    Issue.objects.create(series=catalog.second, number='7', sort_code=16,
                         variant_of=seven, variant_name='Cover C',
                         relation_type=VARIANT)
    third.set_first_last_issues()

    rows = _details_of(client, third)

    assert [row['Issue'][0] for row in rows] == ['7']
    assert COLUMN not in rows[0]


# Speed: every request within 1 s on production, no query near 1 s, the
# queries of a request few and constant in the items.


def _add_known_issues(catalog, count):
    """Give Test Series `count` more issues, each with its own record."""
    for number in range(count):
        base = Issue.objects.create(
            series=catalog.base_series, number=str(3 + number),
            sort_code=3 + number, key_date='2026-07-00')
        Issue.objects.create(
            series=catalog.second, number=str(40 + number),
            sort_code=20 + number, variant_of=base,
            relation_type=ALSO_KNOWN_AS)
    catalog.base_series.set_first_last_issues()


def test_base_series_queries_do_not_grow_with_the_records(client,
                                                          catalog):
    """Details by Issue of Test Series runs as many queries with 5
    issues that have records as with 1, and names each record."""
    url = reverse('series_details',
                  kwargs={'series_id': catalog.base_series.id})
    _counted(client, url)
    one, _ = _counted(client, url)
    _add_known_issues(catalog, 4)

    five, _ = _counted(client, url)

    rows = _details_of(client, catalog.base_series)
    cells = {row['Issue'][0]: row.get(COLUMN, ('', []))[0] for row in rows}
    expected = {'1': '%s #34' % SECOND_NAME}
    expected.update({str(3 + n): '%s #%d' % (SECOND_NAME, 40 + n)
                     for n in range(4)})
    assert {number: cells.get(number) for number in expected} == expected
    assert five == one


def test_ordinary_variant_is_not_named_in_the_column(client, catalog):
    """An ordinary variant elsewhere leaves its issue's cell empty.

    #1179: "These records are not variant issues" and "not counted among
    the variant issues". Test Series shows the column for #1, which has
    a record; #2 has only an ordinary variant in Third Series, so its
    cell names neither that series nor the variant's number.
    """
    third = _series(catalog.publisher, 'Third Series', 2001, 1)
    Issue.objects.create(series=third, number='9', sort_code=1,
                         variant_of=catalog.following,
                         variant_name='Cover C', relation_type=VARIANT)
    third.set_first_last_issues()

    rows = _details_of(client, catalog.base_series)

    by_number = {row['Issue'][0]: row for row in rows}
    assert by_number['1'][COLUMN][0] == '%s #34' % SECOND_NAME
    text, hrefs = by_number['2'][COLUMN]
    assert 'Third Series' not in text and '#9' not in text
    assert third.get_absolute_url() not in [_path(h) for h in hrefs]


def test_queries_do_not_grow_with_the_variants_in_the_column(client,
                                                             catalog):
    """Details by Issue of Test Series, which shows the column for the
    record of #1, runs as many queries with 3 variants of #2 in the
    series as with 1: the cell of a variant reads no issue of its own."""
    url = reverse('series_details',
                  kwargs={'series_id': catalog.base_series.id})
    for count in range(3):
        Issue.objects.create(
            series=catalog.base_series, number='2', sort_code=3 + count,
            variant_of=catalog.following, variant_name='Cover %d' % count,
            relation_type=VARIANT)
        if not count:
            _counted(client, url)
            one, _ = _counted(client, url)

    three, _ = _counted(client, url)

    rows = _details_of(client, catalog.base_series)
    # #2 and its variants: the default of the table, with no link
    cells = [row[COLUMN] for row in rows if row['Issue'][0] != '1']
    assert len(cells) == 4 and len(set(text for text, _ in cells)) == 1
    assert [hrefs for _, hrefs in cells] == [[]] * 4
    assert three == one
