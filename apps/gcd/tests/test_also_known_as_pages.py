"""The pages of an issue known under a second series name and number.

Sources: issue #1179 ("Proposal"), ballot 179 ("the issue display would
note that the issue is known under two names"), Variant Issues point 9
("Place this type of variant in the other series; a clickable connection
to the base issue (and base series) is automatically added there by the
variant links") and #197 (a relation_type field on the variant link).

An "also known as" record is a row of gcd_issue in the second series,
linked to the indexed (base) issue by variant_of, with relation_type 2
(1 is a variant). It holds only its series, number and place; the rest
is read from the base issue. These tests build the records directly and
look at the public pages: the header of the base issue, the redirect of
the record, the second series and its Details by Issue, the statistics,
and the number of queries of each page.
"""

import html
import re
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest
from django.db import connection, reset_queries
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.oi.models import IssueRevision
from apps.stddata.models import Country, Language

# The values of relation_type, from #1179: "1 variant (every existing
# variant), 2 also known as".
VARIANT = 1
ALSO_KNOWN_AS = 2

SECOND_NAME = 'Second Series (Test Publisher, 1995 series)'
BASE_NAME = 'Test Series (Test Publisher, 2026 series)'
# the texts of the navigation links, with the arrows of the site
PREVIOUS = chr(0x1438) + ' Previous Issue'
NEXT = 'Next Issue ' + chr(0x1433)


def _series(publisher, name, year, issue_count):
    """Return a new comics series of `publisher`."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=year, publisher=publisher,
        country=publisher.country, language=Language.objects.get(id=9179),
        is_comics_publication=True, has_gallery=False,
        publication_dates=str(year), issue_count=issue_count)


@pytest.fixture
def catalog(db):
    """Two series of one publisher and an issue known in both.

    Test Series #1 is the indexed issue, with data of its own. Second
    Series holds 12, 13, the record "34" of Test Series #1, then 35: the
    record sits after 13, as an indexer places it.
    """
    country = Country.objects.get_or_create(
        id=9179, defaults={'code': 'zq', 'name': 'Testland AKA'})[0]
    Language.objects.get_or_create(
        id=9179, defaults={'code': 'zq', 'name': 'Testish AKA'})
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1990)
    base_series = _series(publisher, 'Test Series', 2026, 2)
    # Second Series counts the record among its issues, as the series
    # count of a variant whose base is in another series does today.
    second = _series(publisher, 'Second Series', 1995, 4)
    base = Issue.objects.create(
        series=base_series, number='1', sort_code=1,
        publication_date='May 2026', key_date='2026-05-00',
        price='5.00 EUR', page_count=100)
    following = Issue.objects.create(series=base_series, number='2',
                                     sort_code=2)
    twelve = Issue.objects.create(series=second, number='12', sort_code=12)
    thirteen = Issue.objects.create(series=second, number='13',
                                    sort_code=13)
    record = Issue.objects.create(
        series=second, number='34', sort_code=14, variant_of=base,
        relation_type=ALSO_KNOWN_AS)
    thirty_five = Issue.objects.create(series=second, number='35',
                                       sort_code=15)
    for series in (base_series, second):
        series.set_first_last_issues()
    return SimpleNamespace(
        publisher=publisher, base_series=base_series, second=second,
        base=base, following=following, twelve=twelve, thirteen=thirteen,
        record=record, thirty_five=thirty_five)


class _Page(HTMLParser):
    """Collect the text, the links, the menus and the tables of a page."""

    def __init__(self):
        """Start with no text, links, menus or tables."""
        super().__init__(convert_charrefs=True)
        self.chunks = []
        self.links = []
        self.selects = []
        self.tables = []
        self._link = None
        self._option = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        """Open a link, a menu, an option, a table, a row or a cell."""
        attrs = dict(attrs)
        if tag == 'a':
            self._link = [attrs.get('href') or '', []]
        elif tag == 'select':
            self.selects.append({'name': attrs.get('name'), 'options': []})
        elif tag == 'option' and self.selects:
            self._option = [attrs.get('value'), 'selected' in attrs, []]
        elif tag == 'table':
            self.tables.append([])
        elif tag == 'tr' and self.tables:
            self.tables[-1].append([])
        elif tag in ('td', 'th') and self.tables and self.tables[-1]:
            self._cell = []

    def handle_endtag(self, tag):
        """Keep the text of a link, an option or a cell when it closes."""
        if tag == 'a' and self._link is not None:
            self.links.append((self._link[0], _squeeze(self._link[1])))
            self._link = None
        elif tag == 'option' and self._option is not None:
            value, selected, text = self._option
            self.selects[-1]['options'].append(
                (value, selected, _squeeze(text)))
            self._option = None
        elif tag in ('td', 'th') and self._cell is not None:
            self.tables[-1][-1].append(_squeeze(self._cell))
            self._cell = None

    def handle_data(self, data):
        """Add the text to the page and to the open link, cell or option."""
        self.chunks.append(data)
        for part in (self._link, self._cell):
            if part is not None:
                (part[1] if part is self._link else part).append(data)
        if self._option is not None:
            self._option[2].append(data)

    @property
    def text(self):
        """Return the text of the page with its spaces collapsed."""
        return _squeeze(self.chunks)


def _squeeze(chunks):
    """Join text chunks as a browser shows them: one space between words."""
    text = ' '.join(html.unescape(''.join(chunks)).split())
    return re.sub(r'\(\s+', '(', re.sub(r'\s+([),])', r'\1', text))


def _read(response):
    """Return the parsed page of a 200 response."""
    assert response.status_code == 200
    page = _Page()
    page.feed(response.content.decode(response.charset))
    return page


def _path(href):
    """Return the path of a link, without its query string."""
    return href.split('?', 1)[0]


def _issue_page(client, issue):
    """Return the parsed issue page of an issue."""
    return _read(client.get(reverse('show_issue',
                                    kwargs={'issue_id': issue.id})))


# The base issue page


def test_base_issue_page_names_the_second_series_and_number(client,
                                                            catalog):
    """The header of the indexed issue says under which name it is known.

    #1179: "The issue page header gets a third line [...]: 'Also known
    as <series> #<number>'"; ballot 179: "the issue display would note
    that the issue is known under two names".
    """
    page = _issue_page(client, catalog.base)

    assert 'Also known as %s #34' % SECOND_NAME in page.text


def test_third_line_moves_through_the_second_series(client, catalog):
    """The third header line has the navigation of the second series.

    #1179: "with the Previous Issue, issue menu and Next Issue of that
    series".
    """
    page = _issue_page(client, catalog.base)

    second_menu = [(str(catalog.twelve.id), False),
                   (str(catalog.thirteen.id), False),
                   (str(catalog.record.id), True),
                   (str(catalog.thirty_five.id), False)]
    menus = [[(value, selected) for value, selected, _ in s['options']]
             for s in page.selects]
    assert second_menu in menus
    links = {(_path(href), text) for href, text in page.links}
    assert (catalog.thirteen.get_absolute_url(),
            PREVIOUS) in links
    assert (catalog.thirty_five.get_absolute_url(),
            NEXT) in links
    # the line of the base series stays: its next issue is #2
    assert (catalog.following.get_absolute_url(),
            NEXT) in links


def test_record_page_leads_to_the_base_issue(client, catalog):
    """/issue/<record>/ redirects to the page of the indexed issue.

    #1179: "the page of the record leads to the page of the indexed
    issue"; ballot 179: "the issue display would note that the issue
    is known under two names".
    """
    response = client.get(reverse('show_issue',
                                  kwargs={'issue_id': catalog.record.id}))

    assert response.status_code in (301, 302)
    assert _path(response['Location']) == catalog.base.get_absolute_url()


def test_record_is_not_a_variant_of_the_base_issue(client, catalog):
    """The base page counts and lists only its real variants.

    #1179: "These records are not variant issues: no '[unnamed
    variant]', no 'This issue has 1 variant'". A real variant of the
    same issue is still listed and counted.
    """
    variant = Issue.objects.create(
        series=catalog.base_series, number='1', sort_code=3,
        variant_of=catalog.base, variant_name='Cover B',
        relation_type=VARIANT)

    page = _issue_page(client, catalog.base)

    assert 'This issue has 1 variant' in page.text
    assert 'This issue has 2 variants' not in page.text
    assert '[unnamed variant]' not in page.text
    assert (variant.get_absolute_url(), '#1 [Cover B]') in {
        (_path(href), text) for href, text in page.links}


def test_record_has_no_unnamed_variant_label(catalog):
    """The record is named by its number alone, never as a variant.

    #1179: "no '[unnamed variant]'".
    """
    assert catalog.record.full_descriptor == '34'
    assert catalog.record.display_full_descriptor == '#34'
    assert catalog.record.full_name() == '%s #34' % SECOND_NAME


# The second series


def _status_cells(page_html, start, end):
    """Return (href, label, colour class) of each cell of a status grid."""
    part = page_html.split(start, 1)[1].split(end, 1)[0]
    cells = []
    for match in re.finditer(
            r'<div class="border([^"]*)"[^>]*>\s*<a [^>]*href="([^"]*)"'
            r'[^>]*>(.*?)</a>', part, re.S):
        colours = [name for name in match.group(1).split()
                   if name.startswith('bg-')]
        cells.append((match.group(2), _squeeze([match.group(3)]),
                      colours[0] if colours else None))
    return cells


def test_second_series_page_lists_the_record_at_its_place(client, catalog):
    """Index Status and Cover Status show the record after #13.

    #1179: "In the second series the record sits at its place: issue
    menu, Index Status, Cover Scan Status [...]"; "cover [...] shown
    from the indexed issue"; "no '[unnamed variant]'".
    """
    Cover.objects.create(issue=catalog.base)
    response = client.get(reverse('show_series',
                                  kwargs={'series_id': catalog.second.id}))
    page = _read(response)
    body = response.content.decode(response.charset)

    index_status = _status_cells(body, '<a name="index_status"></a>',
                                 '<a name="cover_status"></a>')
    assert [label for _, label, _ in index_status] == [
        '12', '13', '34', '35']
    cover_status = _status_cells(body, '<a name="cover_status"></a>',
                                 '<a name="image_resources_status"></a>')
    assert [label for _, label, _ in cover_status] == [
        '12', '13', '34', '35']
    href, _, colour = cover_status[2]
    # the cover of the record is the cover of the base issue: it has a
    # scan, and no cover is uploaded to the record itself
    assert colour == 'bg-green-600'
    assert href != reverse('upload_cover',
                           kwargs={'issue_id': catalog.record.id})
    assert '[unnamed variant]' not in page.text


def test_index_status_page_lists_the_record_at_its_place(client, catalog):
    """The Index Status page lists the record after #13, as an issue.

    #1179: "In the second series the record sits at its place: [...]
    Index Status"; "These records are not variant issues". The page
    lists variants only on request; the record is listed without it.
    """
    response = client.get(reverse('series_index_status',
                                  kwargs={'series_id': catalog.second.id}))

    assert response.status_code == 200
    rows = list(response.context['table'].as_values())
    assert [row[0] for row in rows[1:]] == ['12', '13', '34', '35']


def _details_rows(client, series):
    """Return the rows of Details by Issue as {header: cell} dicts."""
    page = _read(client.get(reverse('series_details',
                                    kwargs={'series_id': series.id})))
    for table in page.tables:
        rows = [row for row in table if row]
        if rows and 'Issue' in rows[0]:
            return [dict(zip(rows[0], row)) for row in rows[1:]]
    raise AssertionError('Details by Issue has no table of issues')


def test_details_by_issue_names_the_base_issue(client, catalog):
    """Details by Issue gets an "Also Known As" column, hidden when empty.

    #1179: "Details by Issue, which gets an 'Also Known As' column,
    hidden when empty", as "19 | ... | Tim Holt (Magazine Enterprises,
    1948 series) #3 [A-1 #19]". A series with
    only an ordinary variant of an issue of another series has no such
    column.
    """
    rows = _details_rows(client, catalog.second)

    by_number = {row['Issue']: row for row in rows}
    assert by_number['34'].get('Also Known As') == '%s #1' % BASE_NAME
    for number in ('12', '13', '35'):
        assert BASE_NAME not in by_number[number].get('Also Known As', '')

    third = _series(catalog.publisher, 'Third Series', 2001, 1)
    Issue.objects.create(series=third, number='7', sort_code=1,
                         variant_of=catalog.base, variant_name='Cover C',
                         relation_type=VARIANT)
    third.set_first_last_issues()
    third_rows = _details_rows(client, third)
    assert [row['Issue'] for row in third_rows] == ['7 [Cover C]']
    assert 'Also Known As' not in third_rows[0]


# Statistics


def test_statistics_do_not_count_the_record_as_a_variant(catalog):
    """The record is not one of the "variant issues" of the statistics.

    #1179: "not counted among the variant issues". An ordinary variant
    still counts.
    """
    variant = Issue.objects.create(
        series=catalog.second, number='12', sort_code=16,
        variant_of=catalog.twelve, variant_name='Cover B',
        relation_type=VARIANT)

    assert catalog.record.stat_counts().get('variant issues', 0) == 0
    assert variant.stat_counts().get('variant issues', 0) == 1
    assert catalog.second.stat_counts()['variant issues'] == 1


def test_existing_variants_are_of_type_variant(catalog):
    """A variant made without a type is a variant, type 1.

    #1179: "A new field relation_type on the issue and its revision: 1
    variant (every existing variant), 2 also known as".
    """
    variant = Issue.objects.create(
        series=catalog.base_series, number='1', sort_code=4,
        variant_of=catalog.base, variant_name='Cover D')
    variant.refresh_from_db()

    assert getattr(variant, 'relation_type', None) == VARIANT
    revision = IssueRevision(number='1', variant_of=catalog.base)
    assert getattr(revision, 'relation_type', None) == VARIANT


# Speed: every request within 1 s on production, no query near 1 s, the
# queries of a request few and constant in the items.


def _add_records(catalog, count):
    """Give Second Series `count` more records, each of its own base."""
    for number in range(count):
        base = Issue.objects.create(
            series=catalog.base_series, number=str(3 + number),
            sort_code=3 + number, page_count=10)
        Issue.objects.create(
            series=catalog.second, number=str(40 + number),
            sort_code=20 + number, variant_of=base,
            relation_type=ALSO_KNOWN_AS)
    catalog.second.set_first_last_issues()


def _counted(client, url):
    """Return the number of queries of the page and the parsed page."""
    # the log holds a limited number of queries: start it empty
    reset_queries()
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    return len(context.captured_queries), _read(response)


def test_issue_page_queries_do_not_grow_with_the_records(client, catalog):
    """The base issue page runs as many queries with 5 records as with 1.

    The third line lists the issues of the second series; its records
    are read together, not one by one.
    """
    url = catalog.base.get_absolute_url()
    # the first page also fills the caches of the site
    _counted(client, url)
    one, page = _counted(client, url)
    assert 'Also known as %s #34' % SECOND_NAME in page.text
    _add_records(catalog, 4)

    five, page = _counted(client, url)

    assert 'Also known as %s #34' % SECOND_NAME in page.text
    assert five == one


def _series_shows_records(url_name, page, numbers):
    """Check that the page of the second series shows each record."""
    if url_name == 'series_details':
        tables = [t for t in page.tables if t and 'Also Known As' in t[0]]
        assert tables, 'no Also Known As column'
        header, *rows = [row for row in tables[0] if row]
        cells = {row[header.index('Issue')]:
                 row[header.index('Also Known As')] for row in rows}
        for number in numbers:
            assert cells[number].startswith(BASE_NAME + ' #')
    else:
        for number in numbers:
            assert (' %s ' % number) in (' %s ' % page.text)
        assert '[unnamed variant]' not in page.text


@pytest.mark.parametrize('url_name', ('show_series', 'series_details',
                                      'series_index_status'))
def test_series_pages_queries_do_not_grow_with_the_records(
        client, catalog, url_name):
    """A page of the second series runs as many queries with 5 records
    as with 1: series page (Index Status, Cover Status), Details by
    Issue, Index Status."""
    url = reverse(url_name, kwargs={'series_id': catalog.second.id})
    _counted(client, url)
    one, page = _counted(client, url)
    _series_shows_records(url_name, page, ['34'])
    _add_records(catalog, 4)

    five, page = _counted(client, url)

    _series_shows_records(url_name, page,
                          ['34'] + [str(40 + n) for n in range(4)])
    assert five == one


def test_record_redirect_keeps_the_display_options(client, catalog):
    """Next Issue from Second Series #13, shown as a grid, opens the
    indexed issue as a grid too.

    The navigation links keep the options of the page ("display",
    "show_sources") in their query string, and an ordinary issue reached
    by them keeps them. The record has no page of its own (#1179: "the
    page of the record leads to the page of the indexed issue"), so its
    redirect gives the same options to that page.
    """
    page = _read(client.get(catalog.thirteen.get_absolute_url(),
                            {'display': 'grid'}))
    next_links = [href for href, text in page.links if text == NEXT]
    assert len(next_links) == 1
    assert _path(next_links[0]) == catalog.record.get_absolute_url()

    response = client.get(next_links[0])

    assert response.status_code in (301, 302)
    assert response['Location'] == \
        catalog.base.get_absolute_url() + '?display=grid'
