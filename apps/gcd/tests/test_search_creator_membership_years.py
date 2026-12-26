# -*- coding: utf-8 -*-
"""Tests of the years in the search for creator memberships by name.

The page /creator_membership/name/<name>/ has one column for the year the
membership began and one for the year it ended. They show the years as the
page of the membership does: an uncertain year has a question mark, and a
year that is not known is left out.
"""

import re

import pytest
from django.urls import reverse
from haystack import connections

from apps.gcd.models.creator import Creator, CreatorMembership, \
                                    MembershipType
from apps.gcd.tests.test_search_received_award_queries import \
    _Elasticsearch
from apps.stddata.models import Date

NAME = 'Year Test'

# For each membership: the year began and its uncertain flag, the year ended
# and its uncertain flag, and the texts of the two cells.
MEMBERSHIPS = (
  (1980, False, 1986, False, '1980', '1986'),
  (1937, True, 1944, True, '1937 ?', '1944 ?'),
  (None, False, None, False, '', ''),
  (None, True, None, True, '?', '?'),
  # the flags of the two years differ
  (1950, False, None, True, '1950', '?'),
  (None, True, 1985, False, '?', '1985'),
)


@pytest.fixture
def memberships(db):
    """Add the memberships of MEMBERSHIPS, numbered from 1, for a creator."""
    creator = Creator.objects.create(
        gcd_official_name='Some Creator', sort_name='Some Creator',
        birth_date=Date.objects.create(year='1950'))
    membership_type = MembershipType.objects.create(type='Test Type')
    return [
      CreatorMembership.objects.create(
          creator=creator, membership_type=membership_type,
          organization_name='%s %d' % (NAME, number),
          membership_year_began=began,
          membership_year_began_uncertain=began_uncertain,
          membership_year_ended=ended,
          membership_year_ended_uncertain=ended_uncertain)
      for number, (began, began_uncertain, ended, ended_uncertain, *cells)
      in enumerate(MEMBERSHIPS, 1)]


@pytest.fixture
def index_memberships(settings, monkeypatch, memberships):
    """
    Put the memberships in the index of a stand-in Elasticsearch, as the
    update of haystack does, and search there.
    """
    settings.USE_ELASTICSEARCH = True
    backend = connections['default'].get_backend()
    index = connections['default'].get_unified_index() \
                                  .get_index(CreatorMembership)
    server = _Elasticsearch()
    server.documents = [
      {key: backend._from_python(value)
       for key, value in index.full_prepare(membership).items()}
      for membership in memberships]
    monkeypatch.setattr(backend, 'conn', server)
    monkeypatch.setattr(backend, 'setup_complete', True)


def _rows(client):
    """Return the texts of the cells of each row of the search page."""
    response = client.get(reverse('creator_membership_by_name',
                                  kwargs={'creator_membership_name': NAME}))
    assert response.status_code == 200
    rows = [re.findall(r'<td>(.*?)</td>', row, re.DOTALL) for row in
            re.findall(r'<tr class="listing_.*?</tr>',
                       response.content.decode(), re.DOTALL)]
    return [[' '.join(re.sub(r'<[^>]*>', '', cell).split())
             for cell in row] for row in rows]


def _expected_rows():
    """Return the cells of the rows of all memberships, in their order."""
    return [['Some Creator (b. 1950)', '%s %d' % (NAME, number),
             'Test Type', *membership[4:]]
            for number, membership in enumerate(MEMBERSHIPS, 1)]


def test_the_rows_show_the_years(client, settings, memberships):
    """Each row shows the two years, and a question mark if uncertain."""
    settings.USE_ELASTICSEARCH = False

    assert _rows(client) == _expected_rows()


def test_the_rows_show_the_years_with_elasticsearch(client,
                                                    index_memberships):
    """With Elasticsearch, the rows show the same years."""
    assert _rows(client) == _expected_rows()


def test_a_deleted_membership_still_in_the_index(client, memberships,
                                                 index_memberships):
    """
    A membership deleted after the last update of the index has an empty
    row, and the page shows the other memberships.
    """
    CreatorMembership.objects.filter(id=memberships[0].id).update(
        deleted=True)

    rows = _rows(client)

    assert rows[0] == ['', '', '', '', '']
    assert [row[1] for row in rows[1:]] == [
      row[1] for row in _expected_rows()[1:]]
