# -*- coding: utf-8 -*-
"""Tests of the searches by name that Elasticsearch cannot answer.

The index has no field "name" for the influences and the non-comic works
of creators, so a search for a name in it finds nothing. Both searches
read the database, also when the site uses Elasticsearch.
"""

import pytest
from django.urls import reverse
from haystack import connections

from apps.gcd.models.creator import Creator, CreatorArtInfluence, \
                                    CreatorNonComicWork, NonComicWorkType
from apps.gcd.tests.test_name_search_id_batches import index_records
from apps.stddata.models import Date

NAME = 'Not In Index Test'


def _creator(name):
    """Return a new creator with a birth date, which the rows show."""
    return Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create(year='1950'))


def _named_influence():
    """Return an influence with a name of its own that matches."""
    return CreatorArtInfluence.objects.create(
        creator=_creator('Some Creator'), influence_name=NAME)


def _linked_influence():
    """Return an influence that is linked to a creator that matches."""
    return CreatorArtInfluence.objects.create(
        creator=_creator('Some Creator'), influence_link=_creator(NAME))


def _non_comic_work():
    """Return a work that matches."""
    return CreatorNonComicWork.objects.create(
        creator=_creator('Some Creator'), publication_title=NAME,
        work_type=NonComicWorkType.objects.create(type='Test Type'))


@pytest.mark.parametrize('model', (CreatorArtInfluence, CreatorNonComicWork))
def test_the_index_has_no_name(model):
    """The index has no field that the search for a name can ask for."""
    index = connections['default'].get_unified_index().get_index(model)

    assert 'name' not in index.fields


@pytest.mark.parametrize('sort', ('alpha', 'chrono'))
@pytest.mark.parametrize(
    ('add', 'url_name', 'keyword'),
    ((_named_influence, 'creator_art_influence_by_name',
      'creator_art_influence_name'),
     (_linked_influence, 'creator_art_influence_by_name',
      'creator_art_influence_name'),
     (_non_comic_work, 'creator_non_comic_work_by_name',
      'creator_non_comic_work_name')),
    ids=('named_influence', 'linked_influence', 'non_comic_work'))
def test_the_search_reads_the_database(client, settings, monkeypatch, db,
                                       add, url_name, keyword, sort):
    """
    With Elasticsearch, which finds nothing, the page lists the record and
    sends no request to Elasticsearch.
    """
    settings.USE_ELASTICSEARCH = True
    server = index_records(monkeypatch, [])
    record = add()

    response = client.get(reverse(url_name,
                                  kwargs={keyword: NAME, 'sort': sort}))

    assert response.status_code == 200
    page = response.content.decode()
    assert '<a href="%s"> %s</a>' % (record.get_absolute_url(), NAME) in page
    assert server.requests == []
