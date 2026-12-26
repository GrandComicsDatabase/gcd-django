"""Tests of the awards of a series that has only one issue.

The address of a singleton series leads to the page of its issue. That
page shows the data of the series under "Series Data", and there the
awards of the series too, since no other page of the comic has them.
"""

import re

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.models.award import Award, ReceivedAward
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db

LABEL = '<div class="field-name-label">Awards:</div>'


def _series(is_singleton):
    """A series with one issue, a singleton series or not."""
    country = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Test Country'})[0]
    language = Language.objects.get_or_create(
        code='sa-qa', defaults={'name': 'Test Language'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1980)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', publisher=publisher,
        country=country, language=language, year_began=1987,
        is_comics_publication=True, is_singleton=is_singleton, issue_count=1)
    issue = Issue.objects.create(series=series, number='[nn]', sort_code=1,
                                 key_date='1987-01-00')
    series.set_first_last_issues()
    return series, issue


@pytest.fixture
def singleton():
    """A singleton series and its issue."""
    return _series(is_singleton=True)


def _give(recipient, name, year=1988, **fields):
    """Give an award of its own to a series or to an issue."""
    award = Award.objects.create(name='Prize for %s' % name)
    return ReceivedAward.objects.create(
        recipient=recipient, award=award, award_name=name, award_year=year,
        **fields)


def _entry(received, text):
    """The entry of a list of awards, with its two links."""
    return ('<li><a href="/award/%d/">%s</a> - '
            '<a href="/received_award/%d/">%s</a></li>'
            % (received.award_id, received.award.name, received.id, text))


def _page(client, url):
    """The HTML of a page."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _sections(page):
    """The HTML below each heading of an issue page, by heading."""
    return {heading.strip(): html for heading, html in re.findall(
        r'<h3[^>]*>([^<]*)</h3>(.*?)(?=<h3|\Z)', page, re.S)}


def _queries(client, url, awards):
    """The number of queries of a page that shows so many awards."""
    with CaptureQueriesContext(connection) as context:
        page = _page(client, url)
    assert page.count('href="/received_award/') == awards
    return len(context.captured_queries)


def test_award_of_a_singleton_series_is_in_its_series_data(client,
                                                           singleton):
    """The award has its year and both links below "Series Data"."""
    series, issue = singleton
    received = _give(series, 'Best Test Album')

    page = _page(client, issue.get_absolute_url())

    series_data = _sections(page)['Series Data']
    assert series_data.count(LABEL) == 1
    assert _entry(received, 'Best Test Album (1988)') in series_data
    assert page.count('Best Test Album (1988)') == 1


def test_awards_of_issue_and_series_stay_apart(client, singleton):
    """Each award is there once, with the data of its own record."""
    series, issue = singleton
    of_series = _give(series, 'Best Test Album')
    of_issue = _give(issue, 'Best Test Reprint', 1999)

    page = _page(client, issue.get_absolute_url())

    sections = _sections(page)
    for heading, received, text in (
            ('Issue Data', of_issue, 'Best Test Reprint (1999)'),
            ('Series Data', of_series, 'Best Test Album (1988)')):
        assert sections[heading].count(LABEL) == 1
        assert _entry(received, text) in sections[heading]
        assert page.count(text) == 1


def test_variant_of_a_singleton_series_shows_the_award(client, singleton):
    """A variant has "Series Data", so it has the award as well."""
    series, issue = singleton
    variant = Issue.objects.create(
        series=series, number='[nn]', sort_code=2, key_date='1987-01-00',
        variant_of=issue, variant_name='Test Variant')
    received = _give(series, 'Best Test Album')

    page = _page(client, variant.get_absolute_url())

    assert (_entry(received, 'Best Test Album (1988)')
            in _sections(page)['Series Data'])


def test_award_without_a_name(client, singleton):
    """An award without a name or a year says so, as on other pages."""
    series, issue = singleton
    received = _give(series, '', None, no_award_name=True)

    page = _page(client, issue.get_absolute_url())

    assert _entry(received, '[no name] (?)') in _sections(page)['Series Data']


def test_award_without_its_organisation(client, singleton):
    """The form for a change lets an editor empty the field Award."""
    series, issue = singleton
    received = ReceivedAward.objects.create(
        recipient=series, award_name='Best Test Album', award_year=1988)

    page = _page(client, issue.get_absolute_url())

    assert ('<li><a href="/received_award/%d/">Best Test Album (1988)</a></li>'
            % received.id in _sections(page)['Series Data'])


def test_deleted_award_is_not_shown(client, singleton):
    """With a deleted award only, there is no label for awards."""
    series, issue = singleton
    _give(series, 'Withdrawn Test Award', deleted=True)

    page = _page(client, issue.get_absolute_url())

    assert 'Series Data' in _sections(page)
    assert 'Withdrawn Test Award' not in page
    assert LABEL not in page


def test_series_with_one_issue_keeps_its_own_page(client):
    """No singleton series: the award is on the page of the series."""
    series, issue = _series(is_singleton=False)
    received = _give(series, 'Best Test Album')

    assert 'Best Test Album' not in _page(client, issue.get_absolute_url())
    assert (_entry(received, 'Best Test Album (1988)')
            in _page(client, series.get_absolute_url()))


def test_address_of_a_singleton_series_leads_to_its_award(client, singleton):
    """A reader who opens the series arrives at a page with the award."""
    series, issue = singleton
    received = _give(series, 'Best Test Album')

    response = client.get(series.get_absolute_url(), follow=True)

    assert response.redirect_chain == [(issue.get_absolute_url(), 302)]
    assert (_entry(received, 'Best Test Album (1988)')
            in response.content.decode())


@pytest.mark.parametrize('is_singleton', [True, False])
def test_queries_do_not_grow_with_the_awards(client, is_singleton):
    """The issue page and the series page read all awards in one query."""
    series, issue = _series(is_singleton)
    url = (issue if is_singleton else series).get_absolute_url()
    _give(series, 'Test Award 1')
    _page(client, url)  # fills the caches of the site

    one = _queries(client, url, 1)
    for number in range(2, 6):
        _give(series, 'Test Award %d' % number)

    assert _queries(client, url, 5) == one


@pytest.mark.parametrize('is_singleton', [True, False])
def test_awards_come_by_year_then_in_the_order_added(client, is_singleton):
    """The awards of one year keep the order in which they were added."""
    series, issue = _series(is_singleton)
    late = _give(series, 'Late Test Award', 2001)
    first = _give(series, 'Same Year Test Award A', 1993)
    second = _give(series, 'Same Year Test Award B', 1993)
    early = _give(series, 'Early Test Award', 1988)

    page = _page(client, (issue if is_singleton else series)
                 .get_absolute_url())

    shown = re.findall(r'href="/received_award/(\d+)/"', page)
    assert shown == [str(received.id)
                     for received in (early, first, second, late)]


def test_preview_of_a_change_shows_the_award(client, singleton):
    """The Preview of a change to the issue has the same list."""
    series, issue = singleton
    received = _give(series, 'Best Test Album')
    editor = get_user_model().objects.create_user('test-award-editor')
    Indexer.objects.create(user=editor, country=series.country,
                           seen_privacy_policy=True)
    change = Changeset.objects.create(
        state=states.OPEN, indexer=editor, change_type=CTYPES['issue'])
    revision = IssueRevision.objects.create(
        changeset=change, issue=issue, series=series, number=issue.number,
        key_date=issue.key_date)
    client.force_login(editor)

    page = _page(client, reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': revision.id}))

    assert (_entry(received, 'Best Test Album (1988)')
            in _sections(page)['Series Data'])
