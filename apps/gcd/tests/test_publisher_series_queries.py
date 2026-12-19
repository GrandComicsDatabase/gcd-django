"""The series list of a publisher page reads its counts in a few queries,
the same number for a page of 2 or 20 series, whatever its sort."""
import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django_tables2 import RequestConfig

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.issue import INDEXED
from apps.gcd.models.series import SeriesPublicationType
from apps.gcd.models.series import SeriesTable
from apps.stddata.models import Country, Language


@pytest.fixture
def publisher(db):
    """A publisher with the country its series need."""
    return Publisher.objects.create(
        name='Query Count Publisher', year_began=1980,
        country=Country.objects.get_or_create(
            id=906, defaults={'code': 'q7', 'name': 'Testland Q'})[0])


def add_series(publisher, number):
    """
    Save a series that uses every count of its row in the list: a
    publication type, two issues, one indexed with a cover, one without
    a cover, so its Covers cell links to the gallery and the scans
    needed.
    """
    series = Series.objects.create(
        name='Count Series %02d' % number,
        sort_name='Count Series %02d' % number,
        year_began=1980, publisher=publisher, country=publisher.country,
        language=Language.objects.get_or_create(
            id=906, defaults={'code': 'q8', 'name': 'Testish Q'})[0],
        publication_type=SeriesPublicationType.objects.get_or_create(
            name='Count Type')[0],
        is_comics_publication=True, has_gallery=True)
    first = Issue.objects.create(
        series=series, number='1', sort_code=1, key_date='1980-01-00',
        publication_date='January 1980', is_indexed=INDEXED['full'])
    last = Issue.objects.create(
        series=series, number='2', sort_code=2, key_date='1980-02-00',
        publication_date='February 1980')
    Cover.objects.create(issue=first)
    series.first_issue, series.last_issue = first, last
    series.issue_count = 2
    series.save()
    return series


@pytest.mark.parametrize('sort', ['-covers', 'name'])
def test_publisher_page_queries_do_not_grow_with_the_series(
        publisher, client, sort):
    """
    The publisher page costs as many queries with 20 series in its list
    as with 2, and each row shows its own counts.
    """
    counts = []
    for size in (2, 20):
        while Series.objects.filter(publisher=publisher).count() < size:
            add_series(publisher, Series.objects.filter(
              publisher=publisher).count())
        # The first request of a process also reads a content type into
        # Django's cache; both counts start without it.
        ContentType.objects.clear_cache()
        with CaptureQueriesContext(connection) as queries:
            response = client.get('/publisher/%d/' % publisher.id,
                                  {'sort': sort})
        assert response.status_code == 200
        assert len(response.context['table'].paginated_rows) == size
        page = response.content.decode()
        assert page.count('>Have 1</a>') == size
        assert page.count('>Need 1</a>') == size
        assert page.count('2 issues (1 indexed)') == size
        assert page.count('[C]') == size
        counts.append(len(queries))
    assert counts[0] == counts[1]


def test_a_series_table_without_the_count_columns_reads_no_counts(
        publisher):
    """
    A list of series without the Issues and Covers columns, as the
    series of a character or a creator, reads none of their counts.
    """
    add_series(publisher, 0)
    table = SeriesTable(Series.objects.filter(publisher=publisher),
                        exclude=('covers', 'issue_count'))
    RequestConfig(RequestFactory().get('/'),
                  paginate={'per_page': 100}).configure(table)
    with CaptureQueriesContext(connection) as queries:
        table.before_render(RequestFactory().get('/'))
    assert len(queries) == 0


def test_the_covers_sort_joins_no_issue_to_the_series_it_sorts(
        publisher, client):
    """
    The query that sorts the series by covers reads the series columns
    only: their first and last issues and publication types are read
    for the rows of the page alone, not joined to every series sorted.
    """
    for number in range(3):
        add_series(publisher, number)
    with CaptureQueriesContext(connection) as queries:
        response = client.get('/publisher/%d/' % publisher.id,
                              {'sort': '-covers'})
    assert response.status_code == 200
    sorted_series = [query['sql'] for query in queries
                     if query['sql'].startswith('SELECT `gcd_series`.')
                     and 'AS `covers`' in query['sql']]
    assert len(sorted_series) == 1
    assert 'OUTER JOIN' not in sorted_series[0]
    page = response.content.decode()
    assert page.count('2 issues (1 indexed)') == 3
    assert page.count('[C]') == 3
