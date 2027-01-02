"""The count of collections in the my.comics.org box of the issue page."""
import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.mycomics.models import (Collection, CollectionItem, Collector,
                                  ConditionGradeScale)
from apps.stddata.models import Country, Language


@pytest.fixture
def issue(db):
    """The one issue of a series."""
    country = Country.objects.get_or_create(
      id=952, defaults={'code': 'w9', 'name': 'Testland K'})[0]
    language = Language.objects.get_or_create(
      id=952, defaults={'code': 'w9', 'name': 'Testish K'})[0]
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990),
      publication_dates='1990')
    return Issue.objects.create(
      number='1', series=series, sort_code=1, publication_date='1990',
      key_date='1990-01-00')


def _collector(name, issue):
    """A user with the two default collections."""
    user = User.objects.create_user(name)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(
        name='Some Scale'),
      default_language=issue.series.language)
    return user.collector


def _add(issue, *collections):
    """One copy of the issue, put in the given collections."""
    item = CollectionItem.objects.create(issue=issue)
    item.collections.add(*collections)
    return item


def _tracked(client, issue):
    """The text of the count line on the issue page."""
    response = client.get(reverse('show_issue',
                                  kwargs={'issue_id': issue.id}))
    assert response.status_code == 200
    content = response.content.decode()
    start = content.index('Tracked in')
    return content[start:content.index('.', start) + 1]


def test_two_copies_in_one_collection_count_once(client, issue):
    """Two copies of the issue in one collection are one collection."""
    have = _collector('collector', issue).default_have_collection
    _add(issue, have)
    _add(issue, have)

    assert _tracked(client, issue) == 'Tracked in 1 collection.'


def test_count_line_is_singular_only_for_one(client, issue):
    """The line says "collection" for one and "collections" otherwise."""
    collector = _collector('collector', issue)
    assert _tracked(client, issue) == 'Tracked in 0 collections.'

    _add(issue, collector.default_have_collection)
    assert _tracked(client, issue) == 'Tracked in 1 collection.'

    _add(issue, collector.default_want_collection)
    assert _tracked(client, issue) == 'Tracked in 2 collections.'


def test_one_copy_in_two_collections_counts_both(client, issue):
    """One copy of the issue in two collections is two collections."""
    collector = _collector('collector', issue)
    other = Collection.objects.create(collector=collector, name='Other')
    _add(issue, collector.default_have_collection, other)

    assert _tracked(client, issue) == 'Tracked in 2 collections.'


def test_collections_of_all_users_are_counted(client, issue):
    """The count covers the collections of every user."""
    _add(issue, _collector('one', issue).default_have_collection)
    _add(issue, _collector('two', issue).default_want_collection)

    assert _tracked(client, issue) == 'Tracked in 2 collections.'


def test_count_is_one_query_whatever_the_number_of_copies(client, issue):
    """The page runs as many queries for one copy as for five."""
    collector = _collector('collector', issue)
    _add(issue, collector.default_have_collection)

    def page_queries():
        with CaptureQueriesContext(connection) as queries:
            _tracked(client, issue)
        return len(queries)

    one = page_queries()
    for _ in range(4):
        _add(issue, collector.default_have_collection,
             Collection.objects.create(collector=collector, name='More'))
    assert page_queries() == one
    assert _tracked(client, issue) == 'Tracked in 5 collections.'
