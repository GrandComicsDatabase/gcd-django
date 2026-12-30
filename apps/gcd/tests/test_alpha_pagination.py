"""The letter links of a list (AlphaPaginator) read only the first sort
key of its items, with the same pages as when it read whole objects."""
from unittest import mock

import pytest
from django.contrib.auth.models import User

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.views.alpha_pagination import AlphaPaginator
from apps.indexer.models import Indexer
from apps.mycomics.models import CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.stddata.models import Country, Language

NAMES = ['alpha', 'Beta', '3 Musketeers', 'Élan', 'Zorro']


@pytest.fixture
def publisher(db):
    """A publisher with a series for each of NAMES."""
    country = Country.objects.get_or_create(
      id=908, defaults={'code': 'r2', 'name': 'Testland L'})[0]
    language = Language.objects.get_or_create(
      id=908, defaults={'code': 'r3', 'name': 'Testish L'})[0]
    publisher = Publisher.objects.create(
      name='Letter Publisher', country=country, year_began=1990)
    for name in NAMES:
        Series.objects.create(
          name=name, sort_name=name, year_began=1990, country=country,
          language=language, publisher=publisher,
          is_comics_publication=True, publication_dates='1990')
    return publisher


def test_the_letter_links_build_no_series_object(publisher):
    """
    The letter links of a publisher's series read their sort names, not
    a Series object for each series of the publisher.
    """
    with mock.patch.object(Series, 'from_db',
                           wraps=Series.from_db) as from_db:
        AlphaPaginator(publisher.active_series(), per_page=100)
    assert from_db.call_count == 0


def test_letter_pages_follow_the_first_letter_of_the_sort_name(publisher):
    """
    The first letter is put in upper case; a first character that is not
    a letter from A to Z (a digit, an accented letter) counts before the
    pages, in number_offset. A page closes when the next letter would
    take it further from per_page than it is.
    """
    paginator = AlphaPaginator(publisher.active_series(), per_page=1)

    assert paginator.count == 5
    assert paginator.number_offset == 2
    assert [repr(page) for page in paginator.page_range] == ['A', 'B-Y', 'Z']
    assert [page.count for page in paginator.page_range] == [1, 1, 1]
    assert [page.number for page in paginator.page_range] == [1, 2, 3]

    paginator = AlphaPaginator(publisher.active_series(), per_page=100)

    assert [repr(page) for page in paginator.page_range] == ['A-Z']
    assert paginator.page_range[0].count == 3


def test_a_distinct_list_counts_each_item_once(publisher):
    """
    Collection items found through two collections, in a distinct list
    as the filters of My Comics give, count once each, also when two of
    them have the same sort name.
    """
    user = User.objects.create_user('some.collector')
    language = Language.objects.get(id=908)
    Indexer.objects.create(user=user, country=publisher.country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='Scale'),
      default_language=language)
    collections = [user.collector.default_have_collection,
                   user.collector.default_want_collection]
    series = Series.objects.get(name='Beta')
    for number in (1, 2):
        item = CollectionItem.objects.create(issue=Issue.objects.create(
          number=str(number), series=series, sort_code=number,
          publication_date='1990', key_date='1990-01-00'))
        item.collections.add(*collections)
    items = CollectionItem.objects.filter(
      collections__in=collections).distinct()

    paginator = AlphaPaginator(items, per_page=100)

    assert paginator.count == 2
    assert [page.count for page in paginator.page_range] == [2]
