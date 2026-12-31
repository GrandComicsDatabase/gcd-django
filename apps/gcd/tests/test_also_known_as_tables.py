"""The lists of issues and the cover page of an "also known as" record.

Source: #1179: "The record holds only the second series, the number
printed for it and its place in that series. Its other fields stay empty:
cover, sequences and issue data are shown from the indexed issue."

Second Series holds 13 (April 2026), the record "34" of Test Series #1
(May 2026) and 35 (June 2026). A list shows the record with the dates and
the cover of #1 and sorts it by these dates.
"""

import csv
import io

import pytest
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    Cover, Feature, FeatureNameDetail, FeatureType, Image, ImageType, Issue,
    Publisher, Story, StoryType)
from apps.gcd.tests.test_also_known_as_pages import (
    ALSO_KNOWN_AS, NEXT, PREVIOUS, VARIANT, _details_rows, _path, _read,
    _series, catalog)
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi.tests.test_also_known_as_chosen_issue import _scan, media_root

# the fixtures of the shared files, which pytest finds by their name
__all__ = ['catalog', 'media_root']

SORTS = ('publication_date', 'on_sale_date')


@pytest.fixture
def dated(catalog):
    """The catalog with the dates of 13, of the indexed issue and of 35 in
    this order; #1 is the only issue of the record's date."""
    for issue, month, name in ((catalog.thirteen, 4, 'April'),
                               (catalog.base, 5, 'May'),
                               (catalog.thirty_five, 6, 'June')):
        Issue.objects.filter(id=issue.id).update(
            publication_date='%s 2026' % name, key_date='2026-0%d-00' % month,
            on_sale_date='2026-0%d-15' % month)
    return catalog


def _search(client, **query):
    """Return the advanced search for the issues of Second Series."""
    return client.get(reverse('process_advanced_search'), dict(
        {'target': 'issue', 'method': 'icontains',
         'series': 'Second Series'}, **query))


def _publisher_issues(client, catalog, **query):
    """Return the list of the issues of Test Publisher."""
    return client.get('/publisher/%d/issues/' % catalog.publisher.id, query)


def _order(response):
    """Return the issues of the table of a page, in its order."""
    assert response.status_code == 200
    return [row.record for row in response.context['table'].rows]


def _cells(response, record):
    """Return the cells of the table of a page for one of its issues."""
    [row] = [row for row in response.context['table'].rows
             if row.record == record]
    return {column.name: cell for column, cell in row.items()}


def _more_records(catalog, first, count):
    """Add `count` records to Second Series, numbered from `first`, of
    issues of another publisher, each with dates and a cover."""
    country = catalog.publisher.country
    series = _series(Publisher.objects.create(
        name='Other Publisher', country=country, year_began=1990),
        'Third Series', 2026, count)
    for place in range(first, first + count):
        issue = Issue.objects.create(
            series=series, number=str(place), sort_code=place,
            publication_date='July 2026', key_date='2026-07-00',
            on_sale_date='2026-07-15')
        Cover.objects.create(issue=issue)
        Issue.objects.create(
            series=catalog.second, number=str(place), sort_code=place,
            variant_of=issue, relation_type=ALSO_KNOWN_AS)


def _make_ordinary():
    """Turn every record into an ordinary issue that holds the covers of
    the issue it named."""
    for record in Issue.objects.filter(relation_type=ALSO_KNOWN_AS):
        record.variant_of.cover_set.update(issue=record)
        Issue.objects.filter(id=record.id).update(
            variant_of=None, relation_type=VARIANT)


def _queries(call):
    """Return how many queries a request takes, once the caches of the
    site hold what every page reads."""
    call()
    with CaptureQueriesContext(connection) as queries:
        assert call().status_code == 200
    return len(queries)


# Sorted lists


@pytest.mark.parametrize('sort', SORTS)
def test_search_sorts_the_record_by_the_dates_of_its_issue(client, dated,
                                                           sort):
    """Advanced search of issues: 13, 34, 35, and the other way round; an
    issue without a date is last."""
    expected = [dated.thirteen, dated.record, dated.thirty_five]

    rising = _search(client, sort=sort)
    falling = _search(client, sort='-' + sort)

    assert _order(rising) == expected + [dated.twelve]
    assert _order(falling) == expected[::-1] + [dated.twelve]
    cells = _cells(rising, dated.record)
    assert (cells['publication_date'], cells['on_sale_date']) == (
        'May 2026', '2026-05-15')
    assert 'May 2026' in _read(rising).text


def test_search_download_has_the_dates_of_the_issue(client, dated):
    """The download of the search holds the dates of #1 for the record."""
    user = User.objects.create(username='search_exporter')
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(name='Scale'),
        default_language=dated.second.language)
    client.force_login(user)

    response = _search(client, _export='csv')

    assert response.status_code == 200
    header, *rows = csv.reader(io.StringIO(response.content.decode()))
    [record] = [dict(zip(header, row)) for row in rows
                if any(cell.endswith('#34') for cell in row)]
    assert (record['Publication Date'], record['On-sale']) == (
        'May 2026', '2026-05-15')


def test_publisher_list_shows_the_data_of_the_issue(client, dated):
    """The issues of a publisher: the record has the dates of #1, sits
    beside it, and no "?" stands for an indicia publisher that is not
    missing; an issue without one keeps the "?"."""
    response = _publisher_issues(client, dated, sort='publication_date')

    assert _order(response)[:4] == [dated.thirteen, dated.record, dated.base,
                                    dated.thirty_five]
    cells = _cells(response, dated.record)
    assert (cells['publication_date'], cells['on_sale_date'],
            cells['indicia_publisher']) == ('May 2026', '2026-05-15', '—')
    assert '?' in _cells(response, dated.base)['indicia_publisher']


def test_publisher_covers_show_the_cover_of_the_issue(client, dated,
                                                      settings):
    """The same issues as covers: the record shows the cover and the dates
    of #1; without a cover it shows none, as #1."""
    settings.FAKE_IMAGES = False
    cover = Cover.objects.create(issue=dated.base)

    response = _publisher_issues(client, dated, display='cover',
                                 sort='publication_date')

    assert _order(response)[:4] == [dated.thirteen, dated.record, dated.base,
                                    dated.thirty_five]
    cells = _cells(response, dated.record)
    assert '/%d.jpg' % cover.id in cells['cover']
    assert cells['cover'] == _cells(response, dated.base)['cover']
    assert (cells['publication_date'], cells['indicia_publisher']) == (
        'May 2026', '—')

    cover.delete()
    without = _publisher_issues(client, dated, display='cover')
    cell = _cells(without, dated.record)['cover']
    assert 'No image yet' in cell
    assert cell == _cells(without, dated.base)['cover']


@pytest.mark.parametrize('sort', SORTS)
def test_details_by_issue_sorts_the_record_with_empty_dates(client, dated,
                                                            sort):
    """Details by Issue sorted by a date: the record sits between 13 and
    35, and its own dates stay empty, as its other cells."""
    response = client.get(reverse(
        'series_details', kwargs={'series_id': dated.second.id}),
        {'sort': sort})

    assert _order(response) == [dated.thirteen, dated.record,
                                dated.thirty_five, dated.twelve]
    [row] = [row for row in _details_rows(client, dated.second)
             if row['Issue'].endswith('34')]
    assert 'May 2026' not in row.values()
    assert '2026-05-15' not in row.values()
    assert _cells(response, dated.thirteen)['publication_date'] == \
        'April 2026'


# Queries


@pytest.mark.parametrize('list_of', [
    lambda client, catalog: _search(client, sort='publication_date'),
    lambda client, catalog: _publisher_issues(
        client, catalog, sort='publication_date')
], ids=['search', 'publisher'])
def test_a_list_reads_its_records_at_once(client, dated, list_of):
    """Seven records on a page take one query more than the same rows as
    ordinary issues: the one for the issues they name."""
    _more_records(dated, 100, 6)
    rows = _order(list_of(client, dated))
    assert sum(row.is_also_known_as for row in rows) == 7

    records = _queries(lambda: list_of(client, dated))
    _make_ordinary()

    assert records <= _queries(lambda: list_of(client, dated)) + 1


def test_a_cover_of_a_record_costs_what_a_cover_costs(client, dated):
    """A grid of covers reads them row by row. The records add the one
    query for the issues they name."""
    _more_records(dated, 100, 6)

    def grid():
        """Open the issues of the publisher as covers."""
        return _publisher_issues(client, dated, display='cover')

    records = _queries(grid)
    _make_ordinary()

    assert records <= _queries(grid) + 1


# Lists without a record


@pytest.fixture
def featured(dated):
    """The issues 13, 35 and 12, in the order of their dates, with a
    sequence of Test Feature each."""
    feature = Feature.objects.create(
        name='Test Feature', sort_name='Test Feature',
        language=dated.second.language,
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'by character'})[0])
    name = FeatureNameDetail.objects.create(
        feature=feature, name='Test Feature', sort_name='Test Feature')
    issues = [dated.thirteen, dated.thirty_five, dated.twelve]
    for issue in issues:
        Story.objects.create(
            issue=issue, title='Story', sequence_number=0, page_count=10,
            type=StoryType.objects.get(name='comic story')
        ).feature_name.add(name)
    return feature, issues


@pytest.mark.parametrize('display', ('list', 'cover'))
@pytest.mark.parametrize('sort', SORTS)
def test_a_list_without_records_keeps_its_order(client, featured, sort,
                                                display):
    """The issues of a feature, which are listed by their sequences, hold
    no record: each keeps its dates and its place."""
    feature, issues = featured
    url = reverse('feature_issues', kwargs={'feature_id': feature.id})

    rising = client.get(url, {'sort': sort, 'display': display})
    falling = client.get(url, {'sort': '-' + sort, 'display': display})

    assert _order(rising) == issues
    assert _order(falling) == [issues[1], issues[0], issues[2]]
    assert [_cells(rising, issue)['publication_date'] for issue in issues] \
        == ['April 2026', 'June 2026', '\u2014']


# The cover page and the scans page


def test_cover_page_shows_the_cover_of_the_issue(client, dated):
    """/issue/<record>/cover/4/ shows the cover and the date of #1; the
    links to the issues before and after stay those of the record."""
    cover = Cover.objects.create(issue=dated.base)

    response = client.get(reverse('issue_cover_view', kwargs={
        'issue_id': dated.record.id, 'size': 4}))

    page = _read(response)
    assert [tag[0] for tag in response.context['cover_tag']] == [cover]
    assert 'May 2026' in page.text
    links = {text: _path(href) for href, text in page.links}
    assert links[PREVIOUS] == dated.thirteen.get_absolute_url() + 'cover/4/'
    assert links[NEXT] == dated.thirty_five.get_absolute_url() + 'cover/4/'


def test_cover_page_shows_the_covers_of_the_variants(client, dated):
    """The page of the record shows the covers of #1 and of its variant,
    as the page of #1."""
    variant = Issue.objects.create(
        series=dated.base_series, number='1', sort_code=3,
        variant_of=dated.base, variant_name='Cover B',
        relation_type=VARIANT)
    covers = [Cover.objects.create(issue=issue)
              for issue in (dated.base, variant)]

    shown = [[tag[0] for tag in client.get(reverse(
        'issue_cover_view', kwargs={'issue_id': issue.id, 'size': 4})
    ).context['cover_tag']] for issue in (dated.record, dated.base)]

    assert sorted(cover.id for cover in shown[0]) == [
        cover.id for cover in covers]
    assert shown[0] == shown[1]


def test_cover_page_without_a_cover_opens(client, dated):
    """If #1 has no cover, the page of the record has none and opens."""
    response = client.get(reverse('issue_cover_view', kwargs={
        'issue_id': dated.record.id, 'size': 4}))

    assert response.context['cover_tag'] == []
    assert 'May 2026' in _read(response).text


def test_scans_page_shows_the_scans_of_the_issue(client, dated, media_root):
    """/issue/<record>/image/ shows the indicia and the statement of
    ownership of #1, under the date of #1."""
    scans = [Image.objects.create(
        content_type=ContentType.objects.get_for_model(Issue),
        object_id=dated.base.id,
        type=ImageType.objects.get_or_create(
            id=type_id, defaults={'name': name, 'description': name})[0])
        for type_id, name in ((1, 'IndiciaScan'), (2, 'SoOScan'))]
    for scan in scans:
        scan.image_file.save('scan.jpg', _scan())

    response = client.get(reverse('issue_images', kwargs={
        'issue_id': dated.record.id}))

    assert [response.context['indicia_image'],
            response.context['soo_image']] == scans
    assert 'May 2026' in _read(response).text
    assert response.context['issue'] == dated.record
