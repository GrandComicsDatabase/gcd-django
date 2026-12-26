"""Cover Status row parity and a bound on fetching direct variant parents."""

import re
from html.parser import HTMLParser

import pytest
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.cover import ZOOM_LARGE
from apps.gcd.models.issue import VCS_Codes
from apps.stddata.models import Country, Language


class _CoverStatusCells(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.in_cell = False
        self.href = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'div':
            classes = attrs.get('class', '').split()
            self.in_cell = 'hover:bg-blue-400' in classes
            self.color = next((name for name in classes
                               if name.startswith('bg-')), None)
        elif tag == 'a' and self.in_cell:
            self.href = attrs['href']
            self.label = []

    def handle_data(self, data):
        if self.href is not None:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.href is not None:
            label = ''.join(self.label).strip()
            self.rows.append((self.href, label, self.color))
            self.href = None


@pytest.fixture
def scan_catalog(db):
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Scan table country'})
    language, _ = Language.objects.get_or_create(
        code='zzy', defaults={'name': 'Scan table language'})
    publisher = Publisher.objects.create(
        name='Scan table publisher', country=country, year_began=1991)
    local, outside = [Series.objects.create(
        name=name, sort_name=name, publisher=publisher, country=country,
        language=language, year_began=1991, is_comics_publication=True)
        for name in ('Local scan table series', 'Outside scan table series')]

    def make_issue(number, *, series=local, **fields):
        return Issue.objects.create(
            series=series, number=str(number), sort_code=number, **fields)

    return local, outside, make_issue


def _issue_reads_by_pk(queries):
    # Exclude the grid's series-scoped Issue SELECTs and Cover inheritance
    # reads. Both MySQL and SQLite quote names in captured SQL.
    pattern = re.compile(
        r'\bFROM gcd_issue\b.*?\bWHERE\s+\(?gcd_issue\.id\)?\s*'
        r'(?:=|IN\s*\()', re.IGNORECASE)
    normalized = [
        ' '.join(row['sql'].replace('`', '').replace('"', '').split())
        for row in queries
    ]
    return [sql for sql in normalized if pattern.search(sql)]


def _cover_status_rows(response):
    assert response.status_code == 200
    body = response.content.decode(response.charset)
    grid = _CoverStatusCells()
    grid.feed(body.split('<a name="cover_status"></a>', 1)[1]
              .split('<a name="image_resources_status"></a>', 1)[0])
    return grid.rows


def test_cover_status_batches_variant_parent_reads(client, scan_catalog):
    series, outside, issue = scan_catalog
    marked = issue(1)
    marked_cover = Cover.objects.create(issue=marked, marked=True)
    Cover.objects.create(issue=marked, deleted=True)
    multiple = issue(2)
    several_covers = [Cover.objects.create(issue=multiple) for _ in range(2)]
    missing = issue(3)

    outside_scanned = issue(1, series=outside, deleted=True)
    Cover.objects.create(issue=outside_scanned)
    outside_missing = issue(2, series=outside)
    Cover.objects.create(issue=outside_missing, deleted=True)
    shared = VCS_Codes.NO_DIFFERENCE
    issue(4, variant_of=marked, variant_cover_status=shared,
          variant_name='Shared')
    issue(5, variant_of=outside_scanned, variant_cover_status=shared)
    issue(6, variant_of=outside_missing, variant_cover_status=shared,
          variant_name='Missing base scan')

    deleted_scan = issue(7, variant_of=marked)
    Cover.objects.create(issue=deleted_scan, marked=True, deleted=True)
    covered_unnamed = issue(8, variant_of=outside_scanned)
    own_cover = Cover.objects.create(issue=covered_unnamed, marked=True)
    covered_named = issue(9, variant_of=marked, variant_name='Cover B')
    named_cover = Cover.objects.create(issue=covered_named)
    issue(10, variant_of=marked, deleted=True)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_series', args=[series.pk]))

    def upload_link(obj):
        return reverse('upload_cover', args=[obj.pk])

    # Shared-cover cells historically have an empty href. Only the color is
    # inherited from the parent's first active cover.
    assert _cover_status_rows(response) == [
        (marked_cover.get_status_url(), '1', 'bg-green-300'),
        *((cover.get_status_url(), '2', 'bg-green-600')
          for cover in several_covers),
        (upload_link(missing), '3', None),
        ('', '4 [Shared]', 'bg-green-300'),
        ('', '5 [unnamed variant]', 'bg-green-600'),
        ('', '6 [Missing base scan]', None),
        (upload_link(deleted_scan), '7 [unnamed variant]', None),
        (own_cover.get_status_url(), '8 [unnamed variant]', 'bg-green-300'),
        (named_cover.get_status_url(), '9 [Cover B]', 'bg-green-600'),
    ]

    parent_reads = _issue_reads_by_pk(queries)
    assert len(parent_reads) == 1, [
        row['sql'].split(' WHERE ', 1)[-1]
        for row in queries if 'FROM `gcd_issue`' in row['sql']
    ]
    assert re.search(r'\bgcd_issue\.id\)?\s+IN\s*\(', parent_reads[0], re.I)


def test_named_covered_variant_does_not_need_parent_read(client, scan_catalog):
    series, outside, issue = scan_catalog
    parent = issue(1, series=outside)
    variant = issue(2, variant_of=parent, variant_name='Cover B')
    cover = Cover.objects.create(issue=variant)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_series', args=[series.pk]))

    assert _cover_status_rows(response) == [
        (cover.get_status_url(), '2 [Cover B]', 'bg-green-600'),
    ]
    assert not _issue_reads_by_pk(queries)


def test_cover_status_preserves_inherited_scan_chain(client, scan_catalog):
    series, outside, issue = scan_catalog
    root = issue(1, series=outside)
    Cover.objects.create(issue=root, marked=True)
    parent = issue(2, series=outside, variant_of=root,
                   variant_cover_status=VCS_Codes.NO_DIFFERENCE)
    issue(3, variant_of=parent, variant_cover_status=VCS_Codes.NO_DIFFERENCE)

    response = client.get(reverse('show_series', args=[series.pk]))

    assert _cover_status_rows(response) == [
        ('', '3 [unnamed variant]', 'bg-green-300'),
    ]


def test_cover_status_on_my_comics_links_to_the_site(client, scan_catalog):
    """
    On my.comics.org the Cover Status cells lead to www.comics.org.

    My.comics.org takes no uploads, so the cell of an issue with no scan
    links to the upload page of www.comics.org, and a cover marked for
    replacement links to its cover page, not to the replacement form.
    """
    series, outside, issue = scan_catalog
    marked = issue(1)
    Cover.objects.create(issue=marked, marked=True)
    missing = issue(2)

    with override_settings(MYCOMICS=True):
        response = client.get(reverse('show_series', args=[series.pk]))

    assert _cover_status_rows(response) == [
        (reverse('issue_cover_view', kwargs={'issue_id': marked.pk,
                                             'size': ZOOM_LARGE}),
         '1', 'bg-green-300'),
        ('https://www.comics.org/'
         + reverse('upload_cover', args=[missing.pk]),
         '2', None),
    ]


def test_cover_status_keeps_the_cover_of_a_deleted_issue(client,
                                                         scan_catalog):
    """
    Cover Status lists every active cover of the series in issue order.

    A deleted issue whose cover is still active keeps its cell between
    the issues around it, as before the page read the issues once.
    """
    series, outside, issue = scan_catalog
    first = issue(1)
    deleted = issue(2, deleted=True)
    Cover.objects.create(issue=deleted)
    last = issue(3, variant_of=deleted)

    response = client.get(reverse('show_series', args=[series.pk]))

    assert _cover_status_rows(response) == [
        (reverse('upload_cover', args=[first.pk]), '1', None),
        (reverse('issue_cover_view', kwargs={'issue_id': deleted.pk,
                                             'size': ZOOM_LARGE}),
         '2', 'bg-green-600'),
        (reverse('upload_cover', args=[last.pk]), '3 [unnamed variant]',
         None),
    ]


def test_cover_status_queries_do_not_grow_with_deleted_issues(client,
                                                              scan_catalog):
    """
    The active covers of deleted issues add no query per cover.

    Cover Status shows such a cover in its cell; its issue is not among
    the active issues the page reads, so one query reads all of them.
    """
    series, outside, issue = scan_catalog
    path = reverse('show_series', args=[series.pk])

    def page_queries(count):
        """Add `count` deleted issues with a cover, count the queries."""
        start = Issue.objects.filter(series=series).count() + 1
        for number in range(start, start + count):
            Cover.objects.create(issue=issue(number, deleted=True))
        client.get(path)
        with CaptureQueriesContext(connection) as queries:
            response = client.get(path)
        assert response.status_code == 200
        return len(queries)

    issue(1)
    few = page_queries(1)
    many = page_queries(4)

    assert many == few


def test_cover_status_queries_do_not_grow_with_titled_deleted_issues(
        client, scan_catalog):
    """
    The active covers of titled deleted issues add no query per cover.

    In a series with issue titles, Cover Status labels each cell with the
    issue title, which issue_descriptor() reads with the series of the
    issue. The series of a deleted issue with an active cover is the
    series of the page, so its label reads no row of gcd_series and
    still shows the issue title.
    """
    series, outside, issue = scan_catalog
    series.has_issue_title = True
    series.save()
    path = reverse('show_series', args=[series.pk])

    def page_queries(count):
        """Add `count` titled deleted issues with a cover, count queries."""
        start = Issue.objects.filter(series=series).count() + 1
        for number in range(start, start + count):
            Cover.objects.create(issue=issue(
                number, deleted=True, title=f'Deleted title {number}'))
        client.get(path)
        with CaptureQueriesContext(connection) as queries:
            response = client.get(path)
        assert response.status_code == 200
        return len(queries)

    issue(1, title='Active title')
    few = page_queries(1)
    many = page_queries(4)

    assert many == few
    # The fewer queries keep the labels: each deleted issue's cell shows
    # its number and title, as the series of the page has issue titles.
    labels = [label for _, label, _ in _cover_status_rows(client.get(path))]
    assert labels == ['1 - Active title', *(
        f'{number} - Deleted title {number}' for number in range(2, 7))]
