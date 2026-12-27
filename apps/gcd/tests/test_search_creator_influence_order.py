# -*- coding: utf-8 -*-
"""Tests of the order of the search for the influences of creators.

An influence has a name of its own, or it is linked to a creator and the
row shows the official name of that creator. The search sorts by the name
that the row shows.
"""

import re

import pytest
from django.urls import reverse

from apps.gcd.models.creator import Creator, CreatorArtInfluence
from apps.stddata.models import Date

NAME = 'Influence Order'


def _creator(name, birth_year='1950'):
    """Return a new creator with a birth date, which the rows show."""
    return Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create(year=birth_year))


@pytest.fixture
def influences(db):
    """
    Add linked and named influences, not in the order of their names. The
    creator with the influences B and C is the older one.
    """
    older = _creator('Some Creator', '1920')
    younger = _creator('Some Creator')
    for creator, letter, linked in (
            (younger, 'D', True), (older, 'C', False), (younger, 'A', False),
            (older, 'B', True), (younger, 'E', False)):
        name = '%s %s' % (NAME, letter)
        if linked:
            CreatorArtInfluence.objects.create(creator=creator,
                                               influence_link=_creator(name))
        else:
            CreatorArtInfluence.objects.create(creator=creator,
                                               influence_name=name)


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'elasticsearch'))
@pytest.mark.parametrize(('sort', 'letters'), (('alpha', 'ABCDE'),
                                               ('chrono', 'BCADE')))
def test_the_rows_are_in_the_order_of_the_shown_names(
        client, settings, influences, engine, sort, letters):
    """
    The rows are sorted by the shown name, or by the birth year of the
    creator and then by the shown name.
    """
    settings.USE_ELASTICSEARCH = engine

    response = client.get(reverse(
        'creator_art_influence_by_name',
        kwargs={'creator_art_influence_name': NAME, 'sort': sort}))

    assert response.status_code == 200
    assert re.findall(r'> %s (\w)</a>' % NAME,
                      response.content.decode()) == list(letters)
