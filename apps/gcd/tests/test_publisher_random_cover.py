"""The random cover of a publisher page is drawn from one of its series
with a gallery, so it never reads the covers of the whole publisher."""
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.stddata.models import Country, Language


@pytest.fixture
def publisher(db):
    """A publisher with the country its series need."""
    return Publisher.objects.create(
        name='Random Cover Publisher', year_began=1980,
        country=Country.objects.get_or_create(
            id=907, defaults={'code': 'q9', 'name': 'Testland R'})[0])


def add_series(publisher, name, covers, has_gallery=True):
    """
    Save a series with one issue per entry of `covers`, each entry the
    states of the covers of that issue, 'active' or 'deleted'. Return
    the issues.
    """
    series = Series.objects.create(
        name=name, sort_name=name, year_began=1980, publisher=publisher,
        country=publisher.country,
        language=Language.objects.get_or_create(
            id=907, defaults={'code': 'r1', 'name': 'Testish R'})[0],
        is_comics_publication=True, has_gallery=has_gallery,
        issue_count=len(covers))
    issues = []
    for number, states in enumerate(covers, 1):
        issue = Issue.objects.create(
            series=series, number=str(number), sort_code=number,
            key_date='1980-01-00', publication_date='January 1980')
        for state in states:
            Cover.objects.create(issue=issue, deleted=state == 'deleted')
        issues.append(issue)
    series.first_issue, series.last_issue = issues[0], issues[-1]
    series.save()
    return issues


def test_the_random_cover_reads_no_covers_of_the_whole_publisher(
        publisher, client):
    """
    No query of the page reads covers by the publisher of their series:
    the cover is drawn from the covers of one series.
    """
    add_series(publisher, 'Gallery One', [['active'], ['active']])
    add_series(publisher, 'Gallery Two', [['active']])
    with CaptureQueriesContext(connection) as queries:
        response = client.get('/publisher/%d/' % publisher.id)
    assert response.status_code == 200
    assert response.context['image_issue'] is not None
    by_publisher = [query['sql'] for query in queries
                    if '`gcd_cover`' in query['sql'] and
                    '`publisher_id`' in query['sql']]
    assert by_publisher == []


def test_the_random_cover_is_an_active_cover_of_a_gallery_series(
        publisher, client):
    """
    The cover shown is never a deleted one, nor one of a series that
    is not marked as having a gallery.
    """
    shown, only_deleted = add_series(publisher, 'Gallery',
                                     [['active', 'deleted'], ['deleted']])
    add_series(publisher, 'No Gallery', [['active']], has_gallery=False)
    for _ in range(20):
        response = client.get('/publisher/%d/' % publisher.id)
        assert response.context['image_issue'] == shown


def test_a_publisher_without_covers_shows_no_random_cover(
        publisher, client):
    """A publisher whose series have no cover shows none."""
    add_series(publisher, 'No Covers', [[]], has_gallery=False)
    response = client.get('/publisher/%d/' % publisher.id)
    assert response.status_code == 200
    assert response.context['image_tag'] == ''
    assert response.context['image_issue'] is None


def test_the_second_page_shows_no_random_cover(publisher, client):
    """Only the first page of the series list shows a random cover."""
    add_series(publisher, 'Gallery', [['active']])
    response = client.get('/publisher/%d/' % publisher.id, {'page': 2})
    assert response.status_code == 200
    assert response.context['image_tag'] == ''
    assert response.context['image_issue'] is None
