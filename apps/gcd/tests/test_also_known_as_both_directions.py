"""Two series that name each other's issues: records in both directions.

Sources: issue #1179 ("Proposal"), ballot 179 ("There are situations
where a comic can be identified by two pairs of series names and issue
numbers. These can be in either the indicia or the cover.") and the
A-1 notes in GCD: Tim Holt #1, "Indicia reads: A-1 No. 14 (TIM HOLT
Western Adventures No. 1).", and Tim Holt #3, "Indicia reads: TIM HOLT
Vol. 1, No. 3 (A-1 19).", name the two series in either order. So an
issue may be indexed in either series of its pair, and two series can
hold records in both directions at once.

First Series holds X (#1, indexed), the record "2" of Y, then 3. Second
Series holds 10, Y (#11, indexed), the record "12" of X, then 13. Each
series shows its own record and keeps its own indexed issue as it is.
"""

from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.tests.test_also_known_as_pages import (
    NEXT, PREVIOUS, _counted, _path, _read, _status_cells)
from apps.stddata.models import Country, Language

ALSO_KNOWN_AS = 2

FIRST_NAME = 'First Series (Test Publisher, 2000 series)'
SECOND_NAME = 'Second Series (Test Publisher, 1995 series)'


def _series(publisher, name, year, issue_count):
    """Return a new comics series of `publisher`."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=year, publisher=publisher,
        country=publisher.country, language=Language.objects.get(code='zq'),
        is_comics_publication=True, has_gallery=False,
        publication_dates=str(year), issue_count=issue_count)


@pytest.fixture
def pair(db):
    """Two series, each holding the record of an issue of the other."""
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Pair'})[0]
    Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Pair'})
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1990)
    first = _series(publisher, 'First Series', 2000, 3)
    second = _series(publisher, 'Second Series', 1995, 4)

    def issue(series, number, sort_code, **fields):
        """Make an issue with this number and sort code in a series."""
        return Issue.objects.create(series=series, number=number,
                                    sort_code=sort_code, **fields)

    x = issue(first, '1', 1, page_count=40)
    ten = issue(second, '10', 10)
    y = issue(second, '11', 11, page_count=50)
    record_y = issue(first, '2', 2, variant_of=y,
                     relation_type=ALSO_KNOWN_AS)
    three = issue(first, '3', 3)
    record_x = issue(second, '12', 12, variant_of=x,
                     relation_type=ALSO_KNOWN_AS)
    thirteen = issue(second, '13', 13)
    for series in (first, second):
        series.set_first_last_issues()
    return SimpleNamespace(
        publisher=publisher, first=first, second=second, x=x, y=y,
        ten=ten, three=three, thirteen=thirteen, record_x=record_x,
        record_y=record_y)


def _issue_page(client, issue):
    """Return the parsed issue page of an issue."""
    return _read(client.get(reverse('show_issue',
                                    kwargs={'issue_id': issue.id})))


def _menu(*entries):
    """Return the options of a menu: (id, selected) of each issue."""
    return [(str(issue.id), selected) for issue, selected in entries]


def _menus(page):
    """Return the (value, selected) pairs of each menu of a page."""
    return [[(value, selected) for value, selected, _ in select['options']]
            for select in page.selects]


def _links(page):
    """Return the (path, text) pairs of the links of a page."""
    return {(_path(href), text) for href, text in page.links}


def test_each_issue_names_its_own_second_name(client, pair):
    """X is also known in Second Series, Y in First Series; not the
    other way round.

    #1179: "Also known as <series> #<number>"; ballot 179: "the issue
    display would note that the issue is known under two names".
    """
    x_page = _issue_page(client, pair.x)
    y_page = _issue_page(client, pair.y)

    assert 'Also known as %s #12' % SECOND_NAME in x_page.text
    assert 'Also known as %s' % FIRST_NAME not in x_page.text
    assert 'Also known as %s #2' % FIRST_NAME in y_page.text
    assert 'Also known as %s' % SECOND_NAME not in y_page.text
    for page in (x_page, y_page):
        assert '[unnamed variant]' not in page.text
        assert 'This issue has' not in page.text


def test_each_page_moves_through_both_series(client, pair):
    """Each indexed issue has the navigation of its own series and,
    on the third line, of the series of its record.

    #1179: "with the Previous Issue, issue menu and Next Issue of that
    series"; the issue menu lists each record at its place.
    """
    x_page = _issue_page(client, pair.x)
    y_page = _issue_page(client, pair.y)

    first_menu = [pair.x, pair.record_y, pair.three]
    second_menu = [pair.ten, pair.y, pair.record_x, pair.thirteen]
    # X: its own line, then the line of its record in Second Series
    assert _menu(*((i, i == pair.x) for i in first_menu)) in _menus(x_page)
    assert _menu(*((i, i == pair.record_x) for i in second_menu)) \
        in _menus(x_page)
    assert (pair.y.get_absolute_url(), PREVIOUS) in _links(x_page)
    assert (pair.thirteen.get_absolute_url(), NEXT) in _links(x_page)
    # Y: its own line, then the line of its record in First Series
    assert _menu(*((i, i == pair.y) for i in second_menu)) in _menus(y_page)
    assert _menu(*((i, i == pair.record_y) for i in first_menu)) \
        in _menus(y_page)
    assert (pair.x.get_absolute_url(), PREVIOUS) in _links(y_page)
    assert (pair.three.get_absolute_url(), NEXT) in _links(y_page)


def test_each_record_leads_to_its_indexed_issue(client, pair):
    """The page of each record redirects to its own indexed issue.

    #1179: "the page of the record leads to the page of the indexed
    issue".
    """
    for record, base in ((pair.record_x, pair.x), (pair.record_y, pair.y)):
        response = client.get(reverse('show_issue',
                                      kwargs={'issue_id': record.id}))
        assert response.status_code in (301, 302)
        assert _path(response['Location']) == base.get_absolute_url()


def test_records_count_in_their_series_not_as_variants(pair):
    """Each record counts once in the issues of its own series and
    never among the variant issues.

    #1179: "In the second series the record sits at its place: [...]
    issue count"; "not counted among the variant issues".
    """
    for record in (pair.record_x, pair.record_y):
        counts = record.stat_counts()
        assert counts.get('series issues') == 1
        assert counts.get('variant issues', 0) == 0
    for series in (pair.first, pair.second):
        assert series.stat_counts()['variant issues'] == 0


@pytest.mark.parametrize('name, numbers', (
    ('first', ['1', '2', '3']), ('second', ['10', '11', '12', '13'])))
def test_status_grids_of_both_series(client, pair, name, numbers):
    """Index Status, Cover Status and the Index Status page of each
    series list its indexed issue and the record it holds in order.

    #1179: "Index Status, Cover Scan Status"; "no '[unnamed
    variant]'".
    """
    series = getattr(pair, name)
    response = client.get(reverse('show_series',
                                  kwargs={'series_id': series.id}))
    page = _read(response)
    body = response.content.decode(response.charset)

    for start, end in (('<a name="index_status"></a>',
                        '<a name="cover_status"></a>'),
                       ('<a name="cover_status"></a>',
                        '<a name="image_resources_status"></a>')):
        cells = _status_cells(body, start, end)
        assert [label for _, label, _ in cells] == numbers
    assert '[unnamed variant]' not in page.text
    status = client.get(reverse('series_index_status',
                                kwargs={'series_id': series.id}))
    assert status.status_code == 200
    rows = list(status.context['table'].as_values())
    assert [row[0] for row in rows[1:]] == numbers


def _details(client, series):
    """Return {Issue: Also Known As cell} of Details by Issue."""
    page = _read(client.get(reverse('series_details',
                                    kwargs={'series_id': series.id})))
    tables = [t for t in page.tables if t and 'Also Known As' in t[0]]
    assert tables, 'no Also Known As column'
    header, *rows = [row for row in tables[0] if row]
    return {row[header.index('Issue')]: row[header.index('Also Known As')]
            for row in rows}


def test_details_of_each_series_name_only_its_record(client, pair):
    """Each row names only its own second name: the row of a record
    names its indexed issue, the row of an indexed issue names its
    record, and a row with neither names nothing of the other series.

    #1179: "Details by Issue, which gets an 'Also Known As' column";
    Details by Issue: the row of the record names the indexed issue, as
    "19 | ... | Tim Holt (Magazine Enterprises, 1948 series) #3 [A-1
    #19]". Ballot 179: "the issue display would note that the issue is
    known under two names".
    """
    first = _details(client, pair.first)
    second = _details(client, pair.second)

    assert first['2'] == '%s #11' % SECOND_NAME
    assert first['1'] == '%s #12' % SECOND_NAME
    assert SECOND_NAME not in first['3']
    assert second['12'] == '%s #1' % FIRST_NAME
    assert second['11'] == '%s #2' % FIRST_NAME
    assert FIRST_NAME not in second['10'] + second['13']


def _add_pairs(pair, count):
    """Add `count` more records in each direction between the series."""
    for number in range(count):
        for home, other, start in ((pair.first, pair.second, 100),
                                   (pair.second, pair.first, 200)):
            base = Issue.objects.create(
                series=home, number=str(start + number),
                sort_code=start + number, page_count=10)
            Issue.objects.create(
                series=other, number=str(start + 50 + number),
                sort_code=start + 50 + number, variant_of=base,
                relation_type=ALSO_KNOWN_AS)
    for series in (pair.first, pair.second):
        series.set_first_last_issues()


def _shows(url_name, page, pair):
    """Check that the page shows the records of both directions."""
    if url_name == 'show_issue':
        assert 'Also known as %s #12' % SECOND_NAME in page.text
    elif url_name == 'series_details':
        tables = [t for t in page.tables if t and 'Also Known As' in t[0]]
        assert tables, 'no Also Known As column'
        assert '%s #11' % SECOND_NAME in sum(tables[0], [])
    else:
        assert ' 2 ' in ' %s ' % page.text
        assert '[unnamed variant]' not in page.text


@pytest.mark.parametrize('url_name', ('show_issue', 'show_series',
                                      'series_details',
                                      'series_index_status'))
def test_queries_do_not_grow_with_records_in_both_directions(
        client, pair, url_name):
    """The pages of X and of First Series run as many queries with 5
    records in each direction as with 1.

    Speed: every request within 1 s on production, the queries of a
    request few and constant in the items.
    """
    if url_name == 'show_issue':
        url = pair.x.get_absolute_url()
    else:
        url = reverse(url_name, kwargs={'series_id': pair.first.id})
    # the first page also fills the caches of the site
    _counted(client, url)
    one, page = _counted(client, url)
    _shows(url_name, page, pair)
    _add_pairs(pair, 4)

    five, page = _counted(client, url)

    _shows(url_name, page, pair)
    assert five == one
