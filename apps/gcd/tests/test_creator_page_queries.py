# -*- coding: utf-8 -*-
"""Tests of the queries of the page of a creator.

The page lists the non-comic works of the creator, each with its type,
role and years. It loads them with the list, so its number of queries
does not grow with the number of works.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models.creator import Creator, CreatorNameDetail, \
                                    CreatorNonComicWork, NonComicWorkRole, \
                                    NonComicWorkType, NonComicWorkYear
from apps.stddata.models import Date, Script

NAME = 'Query Count Person'


@pytest.fixture
def creator(db):
    """A creator with its official name, and no non-comic works yet."""
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name=NAME, sort_name=NAME,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(name=NAME, creator=creator,
                                     in_script=script, is_official_name=True)
    return creator


def _non_comic_work(creator, number):
    """Add a work of the creator, with its own type, role and two years."""
    work = CreatorNonComicWork.objects.create(
        creator=creator,
        publication_title='Test Publication %d' % number,
        work_type=NonComicWorkType.objects.create(
            type='Test Type %d' % number),
        work_role=NonComicWorkRole.objects.create(
            role_name='Test Role %d' % number))
    NonComicWorkYear.objects.create(non_comic_work=work,
                                    work_year=1960 + number)
    NonComicWorkYear.objects.create(non_comic_work=work,
                                    work_year=1980 + number,
                                    work_year_uncertain=True)
    return work


def _queries(client, creator, works):
    """Return the number of queries of the page, which lists the works."""
    with CaptureQueriesContext(connection) as context:
        response = client.get('/creator/%d/' % creator.id)
    assert response.status_code == 200
    page = response.content.decode()
    for number in range(1, works + 1):
        assert 'Test Publication %d' % number in page
        assert '(Test Type %d)' % number in page
        assert 'Test Role %d' % number in page
        assert 'Years:</strong> %d; %d?' % (1960 + number,
                                            1980 + number) in page
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_non_comic_works(client, creator):
    """The page with 5 non-comic works runs the queries of the page with 1."""
    _non_comic_work(creator, 1)
    # the first page also fills the caches of the site
    _queries(client, creator, 1)
    one_work = _queries(client, creator, 1)
    for number in range(2, 6):
        _non_comic_work(creator, number)

    five_works = _queries(client, creator, 5)

    assert five_works == one_work


def test_years_of_a_non_comic_work_are_listed_in_year_order(client, creator):
    """Years entered latest first are still listed from the earliest."""
    work = CreatorNonComicWork.objects.create(
        creator=creator, publication_title='Test Publication Order',
        work_type=NonComicWorkType.objects.create(type='Test Type'))
    for year in (1990, 1970, 1971, 1972):
        NonComicWorkYear.objects.create(non_comic_work=work, work_year=year)

    response = client.get('/creator/%d/' % creator.id)

    assert response.status_code == 200
    assert 'Years:</strong> 1970 - 1972; 1990' in response.content.decode()
