"""Publisher codes and membership of the public Series status grids."""

from html.parser import HTMLParser

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.gcd.views.details import show_series
from apps.stddata.models import Country, Language


class _StatusLinks(HTMLParser):
    """Collect the ordered issue links under each named status anchor."""

    def __init__(self):
        super().__init__()
        self.grids = {name: [] for name in (
            'index_status', 'cover_status', 'image_resources_status')}
        self.grid = None
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        attrs = dict(attrs)
        if attrs.get('name') in self.grids:
            self.grid = self.grids[attrs['name']]
        if (self.grid is not None and 'block' in attrs.get('class', '').split()
                and 'link-with-text-color' in attrs.get('class', '').split()):
            self.href = attrs['href']
            self.label = []

    def handle_data(self, data):
        if self.href is not None:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.href is not None:
            self.grid.append((self.href, ''.join(self.label).strip()))
            self.href = None


@pytest.fixture
def coded_series(db):
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Series code country'})
    language, _ = Language.objects.get_or_create(
        code='zzy', defaults={'name': 'Series code language'})
    publisher = Publisher.objects.create(
        name='Series code publisher', country=country, year_began=1991)
    series, other_series = [Series.objects.create(
        name=name, sort_name=name, publisher=publisher, country=country,
        language=language, year_began=1991, is_comics_publication=True,
        has_gallery=True, has_issue_title=True)
        for name in ('Series code catalog', 'Separate code catalog')]
    publisher_code, _ = CodeNumberType.objects.get_or_create(
        pk=1, defaults={'name': 'Publisher code'})
    other_code = CodeNumberType.objects.create(name='Another code type')
    foreign_base = Issue.objects.create(
        series=other_series, number='99', sort_code=1)

    def make_issue(number, codes=(), **fields):
        issue = Issue.objects.create(
            series=series, number=str(number), sort_code=number, **fields)
        for code, number_type, deleted in codes:
            PublisherCodeNumber.objects.create(
                issue=issue, number_type=number_type, number=code,
                deleted=deleted)
        return issue

    single = make_issue(1, [('Live code', publisher_code, False),
                            ('Deleted duplicate', publisher_code, True),
                            ('Different type', other_code, False)],
                        title='With a title')
    multiple = make_issue(2, [('First of two', publisher_code, False),
                              ('Second of two', publisher_code, False)])
    deleted_only = make_issue(3, [('Deleted only', publisher_code, True)])
    other_only = make_issue(4, [('Other only', other_code, False)])
    blank = make_issue(5, [('', publisher_code, False)])
    internal_variant = make_issue(
        6, [('Internal code', publisher_code, False)], variant_of=single,
        variant_name='Cover B')
    external_variant = make_issue(
        7, [('External code', publisher_code, False)], variant_of=foreign_base)
    make_issue(8, [('Deleted issue code', publisher_code, False)],
               deleted=True)

    series.issue_count = 6
    series.first_issue = single
    series.last_issue = external_variant
    series.save(update_fields=['issue_count', 'first_issue', 'last_issue'])
    covers = {issue.pk: Cover.objects.create(issue=issue)
              for issue in (single, internal_variant)}
    return (series, single, multiple, deleted_only, other_only, blank,
            internal_variant, external_variant, covers)


def test_series_status_grids_share_one_code_read(client, coded_series):
    (series, single, multiple, deleted_only, other_only, blank,
     internal_variant, external_variant, covers) = coded_series

    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_series', args=[series.pk]))

    assert response.status_code == 200
    links = _StatusLinks()
    links.feed(response.content.decode(response.charset))
    shared = [(single, '1 - With a title (Live code)'), (multiple, '2'),
              (deleted_only, '3'), (other_only, '4'), (blank, '5 ()')]
    assert links.grids['index_status'] == [
        (issue.get_absolute_url(), label)
        for issue, label in [*shared, (external_variant, '7 (External code)')]]
    assert links.grids['image_resources_status'] == [
        (issue.get_absolute_url() + 'image/', label) for issue, label in shared
    ]

    def cover_link(issue):
        if issue.pk in covers:
            return covers[issue.pk].get_status_url()
        return reverse('upload_cover', args=[issue.pk])

    assert links.grids['cover_status'] == [
        (cover_link(issue), label) for issue, label in [
            *shared, (internal_variant, '6 [Cover B] (Internal code)'),
            (external_variant, '7 [unnamed variant] (External code)')]]

    code_table = PublisherCodeNumber._meta.db_table
    code_queries = [query['sql'] for query in queries
                    if code_table in query['sql']]
    assert len(code_queries) == 1, code_queries


def test_series_code_batch_does_not_require_a_cover_grid(client, coded_series):
    series = coded_series[0]
    series.is_comics_publication = False
    series.save(update_fields=['is_comics_publication'])

    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_series', args=[series.pk]))

    assert response.status_code == 200
    links = _StatusLinks()
    links.feed(response.content.decode(response.charset))
    assert not links.grids['cover_status']
    assert links.grids['index_status'][0][1] == '1 - With a title (Live code)'
    assert links.grids['image_resources_status'][0][1] == (
        '1 - With a title (Live code)')
    assert sum(PublisherCodeNumber._meta.db_table in q['sql']
               for q in queries) == 1


def test_series_preview_uses_existing_descriptor_path(coded_series):
    series = coded_series[0]
    request = RequestFactory().get(reverse('show_series', args=[series.pk]))
    request.user = AnonymousUser()

    with CaptureQueriesContext(connection) as queries:
        response = show_series(request, series, preview=True)

    assert response.status_code == 200
    links = _StatusLinks()
    links.feed(response.content.decode(response.charset))
    for grid in links.grids.values():
        assert grid[0][1] == '1 - With a title (Live code)'
    publisher_queries = [q['sql'] for q in queries
                         if PublisherCodeNumber._meta.db_table in q['sql']]
    assert publisher_queries
    assert not any(' IN (' in sql for sql in publisher_queries)
