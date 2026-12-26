# -*- coding: utf-8 -*-
"""Tests of the order of the name searches of the data of creators.

The searches by name of creator memberships, received awards, art
influences and non-comic works sort their records by name or by year.
Many records have the same name and year, e.g. one award for many
recipients. The order ends with the id of the record, so that it is
unique and a record does not move from one page of the list to the next.
"""

import pytest
from django.urls import reverse
from haystack import connections

from apps.gcd.models import Award, ReceivedAward
from apps.gcd.models.creator import Creator, CreatorArtInfluence, \
                                    CreatorMembership, CreatorNonComicWork, \
                                    MembershipType, NonComicWorkRole, \
                                    NonComicWorkType
from apps.stddata.models import Date

NAME = 'Order Test'


def _creator():
    """Return a new creator with a birth date, which the rows show."""
    return Creator.objects.create(
        gcd_official_name='Some Creator', sort_name='Some Creator',
        birth_date=Date.objects.create(year='1950'))


def _membership():
    """Add a membership that matches."""
    CreatorMembership.objects.create(
        creator=_creator(), organization_name=NAME,
        membership_type=MembershipType.objects.create(type='Test Type'))


def _received_award():
    """Add a received award that matches."""
    ReceivedAward.objects.create(
        recipient=_creator(), award=Award.objects.create(name='Test Award'),
        award_name=NAME, award_year=2000)


def _art_influence():
    """Add an influence that matches."""
    CreatorArtInfluence.objects.create(creator=_creator(),
                                       influence_name=NAME)


def _non_comic_work():
    """Add a work that matches."""
    CreatorNonComicWork.objects.create(
        creator=_creator(), publication_title=NAME,
        work_type=NonComicWorkType.objects.create(type='Test Type'),
        work_role=NonComicWorkRole.objects.create(role_name='Test Role'))


# For each search: the name of its url, the keyword of the searched text in
# the url and the function that adds a matching record.
SEARCHES = (
  ('creator_membership_by_name', 'creator_membership_name', _membership),
  ('received_award_by_name', 'received_award_name', _received_award),
  ('creator_art_influence_by_name', 'creator_art_influence_name',
   _art_influence),
  ('creator_non_comic_work_by_name', 'creator_non_comic_work_name',
   _non_comic_work),
)
SEARCH_IDS = ('membership', 'received_award', 'art_influence',
              'non_comic_work')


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
@pytest.mark.parametrize(('url_name', 'keyword', 'add'), SEARCHES,
                         ids=SEARCH_IDS)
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
