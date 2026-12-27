# -*- coding: utf-8 -*-
"""Tests of the empty cells of the name searches of the data of creators.

The type of a membership and the role of a non-comic work are optional.
The row of a record without them has an empty cell.
"""

import re

import pytest
from django.urls import reverse

from apps.gcd.models.creator import Creator, CreatorMembership, \
                                    CreatorNonComicWork, NonComicWorkType
from apps.gcd.tests.test_name_search_id_batches import index_records
from apps.stddata.models import Date

NAME = 'Empty Cell Test'


def _creator():
    """Return a new creator with a birth date, which the rows show."""
    return Creator.objects.create(
        gcd_official_name='Some Creator', sort_name='Some Creator',
        birth_date=Date.objects.create(year='1950'))


def _membership():
    """Return a membership without a type that matches."""
    return CreatorMembership.objects.create(creator=_creator(),
                                            organization_name=NAME)


def _non_comic_work():
    """Return a work without a role that matches."""
    return CreatorNonComicWork.objects.create(
        creator=_creator(), publication_title=NAME,
        work_type=NonComicWorkType.objects.create(type='Test Type'))


def _cells(client, url_name, keyword):
    """Return the texts of the cells of the only row, by their heading."""
    response = client.get(reverse(url_name, kwargs={keyword: NAME}))
    assert response.status_code == 200
    page = response.content.decode()
    row, = re.findall(r'<tr class="listing_.*?</tr>', page, re.DOTALL)
    texts = [' '.join(re.sub(r'<[^>]*>', '', cell).split())
             for cell in re.findall(r'<td>(.*?)</td>', row, re.DOTALL)]
    headings = re.findall(r'<th>(.*?)</th>', page)
    assert len(headings) == len(texts)
    return dict(zip(headings, texts))


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'elasticsearch'))
def test_a_membership_without_a_type(client, settings, monkeypatch, db,
                                     engine):
    """The row shows no type."""
    settings.USE_ELASTICSEARCH = engine
    index_records(monkeypatch, [_membership()])

    cells = _cells(client, 'creator_membership_by_name',
                   'creator_membership_name')

    assert cells['Organization Name'] == NAME
    assert cells['Membership Type'] == ''


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'elasticsearch'))
def test_a_work_without_a_role(client, settings, db, engine):
    """The row shows no role."""
    settings.USE_ELASTICSEARCH = engine
    _non_comic_work()

    cells = _cells(client, 'creator_non_comic_work_by_name',
                   'creator_non_comic_work_name')

    assert cells['Publication Title'] == NAME
    assert cells['Work Role'] == ''
