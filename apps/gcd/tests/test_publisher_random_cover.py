"""The random cover of a publisher page is drawn from one of its series
with a gallery, so it never reads the covers of the whole publisher."""
import pytest
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.views.details import _get_random_cover_image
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


def test_the_random_cover_is_one_of_the_publisher(publisher, client):
    """
    The cover shown is always one of the publisher's own series, also
    when another publisher has more covers.
    """
    own = add_series(publisher, 'Own Gallery', [['active']])
    other = Publisher.objects.create(
        name='Other Publisher', year_began=1980, country=publisher.country)
    add_series(other, 'Other Gallery', [['active']] * 9)
    for _ in range(20):
        response = client.get('/publisher/%d/' % publisher.id)
        assert response.context['image_issue'] == own[0]


def test_the_random_cover_follows_the_issues_of_the_series(publisher):
    """
    A series is drawn as often as its share of the issues of the
    publisher, so that with one cover per issue each cover keeps the
    chance it had when it was drawn among all the covers of the
    publisher: 9 draws in 10 come from the series with 9 issues. Out of
    200 draws the larger series gives between 150 and 199 (a right draw
    falls outside with a chance under one in a billion); a draw uniform
    over the series gives about 100, a draw of one fixed series 0 or 200.
    """
    add_series(publisher, 'Small Gallery', [['active']])
    large = add_series(publisher, 'Large Gallery', [['active']] * 9)
    request = RequestFactory().get('/publisher/%d/' % publisher.id)

    drawn = [_get_random_cover_image(request, publisher,
                                     'series__publisher', 'Publisher',
                                     series=publisher.active_series())[1]
             for _ in range(200)]

    assert None not in drawn
    assert 150 <= sum(issue in large for issue in drawn) <= 199


def test_the_random_cover_is_drawn_among_the_covers_of_one_series(
        publisher):
    """
    The cover is drawn among the covers of the series drawn, not among
    the covers of all the gallery series of the publisher, which a large
    publisher cannot read in time: a series of 1 issue with 9 covers,
    beside a series of 9 issues with one cover each, gives about 20 of
    200 draws, its 1 issue of 10, not about 100, its 9 covers of 18. Out
    of 200 draws it gives between 1 and 50 (a right draw falls outside,
    and a draw among all the covers falls inside, with a chance under
    one in a billion).
    """
    many_covers = add_series(publisher, 'Many Covers', [['active'] * 9])
    add_series(publisher, 'Many Issues', [['active']] * 9)
    request = RequestFactory().get('/publisher/%d/' % publisher.id)

    drawn = [_get_random_cover_image(request, publisher,
                                     'series__publisher', 'Publisher',
                                     series=publisher.active_series())[1]
             for _ in range(200)]

    assert None not in drawn
    assert 1 <= sum(issue in many_covers for issue in drawn) <= 50


def test_a_gallery_series_counted_without_issues_shows_no_cover(
        publisher, client):
    """
    A series can be marked as having a gallery while its issue count is
    0, with no cover, as some series of the catalog are. When the
    publisher has only such series, the page shows no random cover and
    does not fail.
    """
    add_series(publisher, 'Stale Gallery', [[]])
    Series.objects.filter(publisher=publisher).update(issue_count=0)
    response = client.get('/publisher/%d/' % publisher.id)
    assert response.status_code == 200
    assert response.context['image_tag'] == ''
    assert response.context['image_issue'] is None
