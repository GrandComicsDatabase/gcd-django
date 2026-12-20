"""The my.comics.org box of the series and issue pages on www."""
import re

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

BOX = re.compile(r'<details[^>]*>(?=\s*<summary class="list-none">\s*'
                 r'<div class="bg-my-comics)')


@pytest.fixture
def issue(db):
    """The one issue of a series."""
    country = Country.objects.get_or_create(
      id=951, defaults={'code': 'w8', 'name': 'Testland J'})[0]
    language = Language.objects.get_or_create(
      id=951, defaults={'code': 'w8', 'name': 'Testish J'})[0]
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990),
      publication_dates='1990')
    return Issue.objects.create(
      number='1', series=series, sort_code=1, publication_date='1990',
      key_date='1990-01-00')


@pytest.fixture
def collection(client, issue):
    """A collection of the logged-in user."""
    user = User.objects.create_user('collector')
    Indexer.objects.create(user=user, country=issue.series.country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(
        name='Some Scale'),
      default_language=issue.series.language)
    client.force_login(user)
    return user.collector.default_have_collection


def _box(response):
    """The opening tag of the my.comics.org box of the page."""
    assert response.status_code == 200
    match = BOX.search(response.content.decode())
    assert match
    return match.group(0)


def test_series_page_opens_the_box_with_a_message(client, issue, collection):
    """After Add All Issues the box with its message is open."""
    response = client.post(
      reverse('my_series_issues', kwargs={'series_id': issue.series.id}),
      {'confirm_selection': 'Add All Issues',
       'collection_id': collection.id}, follow=True)

    assert 'All issues added to your' in response.content.decode()
    assert ' open=""' in _box(response)


def test_issue_page_opens_the_box_with_a_message(client, issue, collection):
    """After Add This Issue To Collection the box with its message is open."""
    response = client.post(
      reverse('my_issue', kwargs={'issue_id': issue.id}),
      {'confirm_selection': 'Add This Issue To Collection',
       'collection_id': collection.id}, follow=True)

    assert 'was added to your' in response.content.decode()
    assert ' open=""' in _box(response)


@pytest.mark.parametrize('page', ['show_series', 'show_issue'])
def test_box_without_a_message_stays_closed(client, issue, collection,
                                            page):
    """Without a message the box stays closed on www, as before."""
    if page == 'show_series':
        kwargs = {'series_id': issue.series.id}
    else:
        kwargs = {'issue_id': issue.id}

    response = client.get(reverse(page, kwargs=kwargs))

    assert ' open=""' not in _box(response)
