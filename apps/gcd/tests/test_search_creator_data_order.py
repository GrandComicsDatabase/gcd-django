# -*- coding: utf-8 -*-
"""Tests of the order of the name searches of the data of creators.

The searches by name of creator memberships, received awards, art
influences and non-comic works sort their records by name or by year.
Many records have the same name and year, e.g. one award for many
recipients. The order ends with the id of the record, so that it is
unique and a record does not move from one page of the list to the next.
Sorted by year, the records without a year come after the others.
"""

import re

import pytest
from django.db.models import QuerySet
from django.urls import reverse
from haystack import connections

from apps.gcd.models import Award, ReceivedAward
from apps.gcd.models.creator import Creator, CreatorArtInfluence, \
                                    CreatorMembership, CreatorNonComicWork, \
                                    MembershipType, NonComicWorkRole, \
                                    NonComicWorkType
from apps.gcd.tests.test_name_search_id_batches import index_records
from apps.stddata.models import Date

NAME = 'Order Test'


def _creator():
    """Return a new creator with a birth date, which the rows show."""
    return Creator.objects.create(
        gcd_official_name='Some Creator', sort_name='Some Creator',
        birth_date=Date.objects.create(year='1950'))


def _membership():
    """Return a new membership that matches."""
    return CreatorMembership.objects.create(
        creator=_creator(), organization_name=NAME,
        membership_type=MembershipType.objects.create(type='Test Type'))


def _received_award():
    """Return a new received award that matches."""
    return ReceivedAward.objects.create(
        recipient=_creator(), award=Award.objects.create(name='Test Award'),
        award_name=NAME, award_year=2000)


def _art_influence():
    """Return a new influence that matches."""
    return CreatorArtInfluence.objects.create(creator=_creator(),
                                              influence_name=NAME)


def _non_comic_work():
    """Return a new work that matches."""
    return CreatorNonComicWork.objects.create(
        creator=_creator(), publication_title=NAME,
        work_type=NonComicWorkType.objects.create(type='Test Type'),
        work_role=NonComicWorkRole.objects.create(role_name='Test Role'))


# For each search: the name of its url, the keyword of the searched text in
# the url and the function that returns a new matching record.
SEARCHES = (
  ('received_award_by_name', 'received_award_name', _received_award),
  ('creator_membership_by_name', 'creator_membership_name', _membership),
  ('creator_art_influence_by_name', 'creator_art_influence_name',
   _art_influence),
  ('creator_non_comic_work_by_name', 'creator_non_comic_work_name',
   _non_comic_work),
)
SEARCH_IDS = ('received_award', 'membership', 'art_influence',
              'non_comic_work')
# With Elasticsearch, the first search sorts in the index, and the others
# in the database.
INDEX_ORDER = SEARCHES[:1]
DATABASE_ORDER = SEARCHES[1:]


def _rows(response):
    """Return the HTML of the rows of the page, without the heading."""
    return ''.join(re.findall(r'<tr class="listing_.*?</tr>',
                              response.content.decode(), re.DOTALL))


class _Elasticsearch:
    """
    Answers the searches of haystack as Elasticsearch 7 does for an empty
    index, and keeps the requests. Haystack's own code builds the requests.
    """

    def __init__(self):
        self.requests = []

    def search(self, body=None, index=None, **kwargs):
        """Keep the request and return no hits."""
        self.requests.append(body)
        return {'hits': {'total': {'value': 0, 'relation': 'eq'},
                         'hits': []}}


@pytest.mark.parametrize('sort', ('alpha', 'chrono'))
@pytest.mark.parametrize(('url_name', 'keyword', 'add'), SEARCHES,
                         ids=SEARCH_IDS)
def test_database_order_ends_with_the_id(client, settings, db, url_name,
                                         keyword, add, sort):
    """Without Elasticsearch, the id is the last key of the order."""
    settings.USE_ELASTICSEARCH = False
    add()
    url = reverse(url_name, kwargs={keyword: NAME, 'sort': sort})

    response = client.get(url)

    assert response.status_code == 200
    assert NAME in response.content.decode()
    assert response.context['items'].query.order_by[-1] == 'id'


@pytest.mark.parametrize('sort', ('alpha', 'chrono'))
@pytest.mark.parametrize(('url_name', 'keyword', 'add'), DATABASE_ORDER,
                         ids=SEARCH_IDS[1:])
def test_database_order_with_elasticsearch_ends_with_the_id(
        client, settings, monkeypatch, db, url_name, keyword, add, sort):
    """With Elasticsearch too, the id is the last key of the order."""
    settings.USE_ELASTICSEARCH = True
    index_records(monkeypatch, [add()])
    url = reverse(url_name, kwargs={keyword: NAME, 'sort': sort})

    response = client.get(url)

    assert response.status_code == 200
    assert NAME in _rows(response)
    items = response.context['items']
    assert isinstance(items, QuerySet)
    assert items.query.order_by[-1] == 'id'


@pytest.mark.parametrize('sort', ('alpha', 'chrono'))
@pytest.mark.parametrize(('url_name', 'keyword', 'add'), INDEX_ORDER,
                         ids=SEARCH_IDS[:1])
def test_elasticsearch_order_ends_with_the_id(client, settings, monkeypatch,
                                              db, url_name, keyword, add,
                                              sort):
    """
    With Elasticsearch, the id is the last key of the order. The first key
    is a field that Elasticsearch can sort: sort_name, or the year of the
    received awards. It refuses to sort name, a text field, and the search
    then finds nothing.
    """
    settings.USE_ELASTICSEARCH = True
    backend = connections['default'].get_backend()
    server = _Elasticsearch()
    monkeypatch.setattr(backend, 'conn', server)
    monkeypatch.setattr(backend, 'setup_complete', True)
    url = reverse(url_name, kwargs={keyword: NAME, 'sort': sort})

    response = client.get(url)

    assert response.status_code == 200
    assert server.requests
    by_year = sort == 'chrono' and url_name == 'received_award_by_name'
    keys = ['year', 'sort_name'] if by_year else ['sort_name']
    for request in server.requests:
        assert [key for field in request['sort'][:len(keys)]
                for key in field] == keys
        assert request['sort'][-1] == {'django_id': {'order': 'asc'}}


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'elasticsearch'))
@pytest.mark.parametrize(('sort', 'letters'), (('alpha', 'ABC'),
                                               ('chrono', 'BCA')))
def test_memberships_by_name_and_by_year(client, settings, monkeypatch, db,
                                         engine, sort, letters):
    """
    The memberships are sorted by the name of the organization, or by the
    birth year of the creator.
    """
    settings.USE_ELASTICSEARCH = engine
    memberships = []
    for letter, year in (('C', '1935'), ('A', '1950'), ('B', '1920')):
        membership = _membership()
        membership.organization_name = '%s %s' % (NAME, letter)
        membership.save()
        Date.objects.filter(id=membership.creator.birth_date_id).update(
            year=year)
        memberships.append(membership)
    index_records(monkeypatch, memberships)

    response = client.get(reverse(
        'creator_membership_by_name',
        kwargs={'creator_membership_name': NAME, 'sort': sort}))

    assert response.status_code == 200
    assert re.findall(r'> %s (\w)</a>' % NAME,
                      _rows(response)) == list(letters)


@pytest.mark.parametrize(('url_name', 'keyword', 'add'), SEARCHES,
                         ids=SEARCH_IDS)
def test_records_without_a_year_are_last_by_year(client, settings, db,
                                                 url_name, keyword, add):
    """
    The year is that of the received award, and for the other records the
    birth year of the creator, an empty text when it is not known.
    """
    settings.USE_ELASTICSEARCH = False
    records = [add() for number in range(4)]
    received = url_name == 'received_award_by_name'
    for record, year in zip(records, ('', '1960', '', '1950')):
        if received:
            record.award_year = int(year) if year else None
            record.save()
        else:
            Date.objects.filter(id=record.creator.birth_date_id).update(
                year=year)

    response = client.get(reverse(url_name, kwargs={keyword: NAME,
                                                    'sort': 'chrono'}))

    assert response.status_code == 200
    assert [item.id for item in response.context['items']] == [
      records[number].id for number in (3, 1, 0, 2)]
