# -*- coding: utf-8 -*-
"""
The filters of the covers uploaded on a day (/daily_covers/<date>/).

The Country, Language and Publisher filters offer only values of the
covers of the day: a day, or a filter, with no covers offers no value
taken from the rest of the database.
"""

import re
from datetime import datetime, timezone

import pytest

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.stddata.models import Country, Language

DAY = '/daily_covers/2020-05-04/'
EMPTY_DAY = '/daily_covers/2020-05-05/'
FIELDS = ('country', 'language', 'publisher')


def _place(tag):
    """A country, a language and a publisher of that country for `tag`."""
    country = Country.objects.create(code='q%s' % tag,
                                     name='Testland %s' % tag)
    language = Language.objects.create(code='q%s' % tag,
                                       name='Testish %s' % tag)
    publisher = Publisher.objects.create(
        name='Test Publisher %s' % tag, country=country, year_began=1990)
    return {'country': country, 'language': language,
            'publisher': publisher}


def _cover(place, name, uploaded):
    """A series `name` of `place` with one issue and its cover."""
    series = Series.objects.create(
        name=name, sort_name=name, year_began=1990,
        country=place['country'], language=place['language'],
        publisher=place['publisher'], is_comics_publication=True,
        has_gallery=True, publication_dates='1990')
    issue = Issue.objects.create(number='1', series=series, sort_code=1,
                                 publication_date='1990',
                                 key_date='1990-01-00')
    return Cover.objects.create(issue=issue, last_upload=uploaded)


@pytest.fixture
def places(db):
    """Three places; the third one has a cover of another day."""
    return {tag: _place(tag) for tag in ('1', '2', '3')}


@pytest.fixture
def covers(places):
    """
    Covers uploaded on 2020-05-04: Alpha of place 1 and Beta of place 2;
    Gamma of place 3 uploaded on 2020-05-03.
    """
    day = datetime(2020, 5, 4, 12, 0, tzinfo=timezone.utc)
    before = datetime(2020, 5, 3, 12, 0, tzinfo=timezone.utc)
    return {
        'alpha': _cover(places['1'], 'Alpha', day),
        'beta': _cover(places['2'], 'Beta', day),
        'gamma': _cover(places['3'], 'Gamma', before),
    }


def _get(client, path, params=None):
    """The collapsed text of the response to `path` with `params`."""
    response = client.get(path, params or {})
    assert response.status_code == 200
    return ' '.join(response.content.decode().split())


def _listed(page, cover):
    """Whether the link of the issue of `cover` is on the page."""
    return 'href="%s"' % cover.issue.get_absolute_url() in page


def _choice(field, value):
    """The checkbox of the filter `field` for the object `value`."""
    return 'name="%s" value="%d"' % (field, value.id)


def test_choices_only_from_the_day(client, covers, places):
    """A day with covers offers the values of its covers, no others."""
    page = _get(client, DAY)
    assert _listed(page, covers['alpha'])
    for field in FIELDS:
        assert _choice(field, places['1'][field]) in page
        assert _choice(field, places['2'][field]) in page
        assert _choice(field, places['3'][field]) not in page


def test_no_choices_on_a_day_without_covers(client, covers, places):
    """
    A day with no uploaded cover offers no checkbox: it has no cover to
    take a value from, and the places have values on other days.
    """
    page = _get(client, EMPTY_DAY)
    assert not _listed(page, covers['alpha'])
    assert not re.search(r'name="(%s)" value="\d+"' % '|'.join(FIELDS),
                         page)


def test_no_choices_outside_the_day_with_a_filter(client, covers, places):
    """
    A filter that matches no cover of the day offers no value outside the
    covers of the day: place 3 has no cover on that day.
    """
    page = _get(client, DAY, {'country': places['1']['country'].id,
                              'publisher': places['2']['publisher'].id})
    assert not _listed(page, covers['alpha'])
    assert not _listed(page, covers['beta'])
    for field in FIELDS:
        assert _choice(field, places['3'][field]) not in page, field
