"""
The my.comics.org box of the issue page states how many copies of the
issue are recorded as for sale.
"""
import re

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics.models import CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.mycomics.templatetags.collecting import for_sale
from apps.stddata.models import Country, Language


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


def _collector(name, issue, copies, offered=True):
    """
    A new user whose have collection holds copies of the issue, recorded
    as for sale or not.
    """
    user = User.objects.create_user(name)
    Indexer.objects.create(user=user, country=issue.series.country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(
        name='Some Scale'),
      default_language=issue.series.language)
    for number in range(copies):
        item = CollectionItem.objects.create(issue=issue, own=True,
                                             for_sale=offered)
        item.collections.add(user.collector.default_have_collection)
    return user


def _for_sale_text(client, issue, user):
    """The for sale text of the box of the issue page, as the user sees it."""
    client.force_login(user)
    response = client.get(reverse('show_issue',
                                  kwargs={'issue_id': issue.id}))
    assert response.status_code == 200
    found = re.findall(r'\d+ cop(?:y|ies) recorded as for sale\.',
                       response.content.decode())
    assert len(found) == 1
    return found[0]


def test_one_copy_is_one_copy(client, issue):
    """One copy for sale is stated in the singular."""
    seller = _collector('seller-a', issue, 1)

    text = _for_sale_text(client, issue, seller)

    assert text == '1 copy recorded as for sale.'


def test_one_collector_with_two_copies_is_two_copies(client, issue):
    """A collector who offers two copies offers two copies."""
    seller = _collector('seller-a', issue, 2)

    text = _for_sale_text(client, issue, seller)

    assert text == '2 copies recorded as for sale.'


def test_copies_not_for_sale_are_not_counted(client, issue):
    """
    The copies of two collectors are all counted; a copy that is not for
    sale is not.
    """
    seller = _collector('seller-a', issue, 2)
    _collector('seller-b', issue, 1)
    _collector('keeper', issue, 1, offered=False)

    text = _for_sale_text(client, issue, seller)

    assert text == '3 copies recorded as for sale.'


def test_count_is_one_query(issue, django_assert_num_queries):
    """The count is one query, whatever the number of users and copies."""
    for name, copies in (('seller-a', 3), ('seller-b', 2), ('seller-c', 1)):
        _collector(name, issue, copies)

    with django_assert_num_queries(1):
        for_sale(issue)
