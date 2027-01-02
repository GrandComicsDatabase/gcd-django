# -*- coding: utf-8 -*-
"""Tests of the heading of the name searches of the data of creators."""

import pytest
from django.urls import reverse

from apps.gcd.models.creator import Creator, CreatorArtInfluence, \
                                    CreatorMembership, CreatorNonComicWork, \
                                    MembershipType, NonComicWorkRole, \
                                    NonComicWorkType
from apps.gcd.tests.test_name_search_id_batches import index_records
from apps.stddata.models import Date

NAME = 'Heading Test'


def _creator():
    """Return a new creator with a birth date, which the rows show."""
    return Creator.objects.create(
        gcd_official_name='Some Creator', sort_name='Some Creator',
        birth_date=Date.objects.create(year='1950'))


def _memberships(creator):
    """Return two new memberships of the creator that match."""
    membership_type = MembershipType.objects.create(type='Test Type')
    return [
      CreatorMembership.objects.create(
          creator=creator, organization_name='%s %d' % (NAME, number),
          membership_type=membership_type)
      for number in (1, 2)]


def _art_influences(creator):
    """Return two new influences of the creator that match."""
    return [
      CreatorArtInfluence.objects.create(
          creator=creator, influence_name='%s %d' % (NAME, number))
      for number in (1, 2)]


def _non_comic_works(creator):
    """Return two new works of the creator that match."""
    work_type = NonComicWorkType.objects.create(type='Test Type')
    work_role = NonComicWorkRole.objects.create(role_name='Test Role')
    return [
      CreatorNonComicWork.objects.create(
          creator=creator, publication_title='%s %d' % (NAME, number),
          work_type=work_type, work_role=work_role)
      for number in (1, 2)]


# For each search: the name of its url, the keyword of the searched text in
# the url, the function that returns two new matching records, the name of the
# records in the heading and the name of their class.
SEARCHES = (
  ('creator_membership_by_name', 'creator_membership_name', _memberships,
   'creator memberships', 'CreatorMembership'),
  ('creator_art_influence_by_name', 'creator_art_influence_name',
   _art_influences, 'creator art influences', 'CreatorArtInfluence'),
  ('creator_non_comic_work_by_name', 'creator_non_comic_work_name',
   _non_comic_works, 'creator non comic works', 'CreatorNonComicWork'),
)


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'elasticsearch'))
@pytest.mark.parametrize(('url_name', 'keyword', 'add', 'items',
                          'class_name'), SEARCHES,
                         ids=('membership', 'art_influence',
                              'non_comic_work'))
def test_heading_names_the_records_once(client, settings, monkeypatch, db,
                                        url_name, keyword, add, items,
                                        class_name, engine):
    """The heading names the records once, then the searched text."""
    settings.USE_ELASTICSEARCH = engine
    index_records(monkeypatch, add(_creator()))

    response = client.get(reverse(url_name, kwargs={keyword: NAME}))

    assert response.status_code == 200
    text = ' '.join(response.content.decode().split())
    assert ('2 %s matching your query for &#x27;%s&#x27;'
            % (items, NAME)) in text
    assert class_name not in text
