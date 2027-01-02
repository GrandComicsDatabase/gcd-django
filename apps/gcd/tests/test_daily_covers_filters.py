# -*- coding: utf-8 -*-
"""
The filters of the covers uploaded on a day (/daily_covers/<date>/), and
the list of the covers that the user uploaded (/my_daily_covers/<date>/).

The Country, Language and Publisher filters offer only values of the
covers of the day: a day, or a filter, with no covers offers no value
taken from the rest of the database. The list of the user holds each
cover once, however many of its changes were approved on the day.
"""

import re
from datetime import datetime, timezone

import pytest
from django.contrib.auth.models import User

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, ChangesetComment, CoverRevision)
from apps.stddata.models import Country, Language

DAY = '/daily_covers/2020-05-04/'
EMPTY_DAY = '/daily_covers/2020-05-05/'
MY_DAY = '/my_daily_covers/2020-05-04/'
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


def _user(name, country):
    """An indexer `name` of `country`."""
    user = User.objects.create_user(name)
    Indexer.objects.create(user=user, country=country)
    return user


def _approve(user, cover, approved):
    """A change of `cover` by `user`, approved at the time `approved`."""
    changeset = Changeset.objects.create(
        indexer=user, state=states.APPROVED, change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=changeset, cover=cover,
                                 issue=cover.issue)
    comment = ChangesetComment.objects.create(
        commenter=user, text='', changeset=changeset,
        old_state=states.REVIEWING, new_state=states.APPROVED)
    # the time of a comment is set when it is saved
    ChangesetComment.objects.filter(id=comment.id).update(created=approved)


def _uploader(client, covers, places):
    """
    Log in a user with two changes of Alpha and one of Beta approved on
    2020-05-04 (Alpha was uploaded and then replaced on that day), and
    return the user.
    """
    user = _user('some_indexer', places['1']['country'])
    for cover, hour in (('alpha', 9), ('alpha', 12), ('beta', 12)):
        _approve(user, covers[cover],
                 datetime(2020, 5, 4, hour, 0, tzinfo=timezone.utc))
    client.force_login(user)
    return user


def _exported(client, params=None):
    """The ids of the covers in the JSON download of the user's day."""
    response = client.get(MY_DAY, {'_export': 'db_json', **(params or {})})
    assert response.status_code == 200
    return [row['id'] for row in response.json()]


def test_my_cover_changed_twice_is_listed_once(client, covers, places):
    """
    A cover with two changes approved on the day has one entry on the
    page of the user, and the bar above the list counts it once.
    """
    _uploader(client, covers, places)
    page = _get(client, MY_DAY)
    for name in ('alpha', 'beta'):
        link = 'href="%s"' % covers[name].issue.get_absolute_url()
        assert page.count(link) == 1, name
    assert re.search(r'\b2 covers uploaded on', page)


def test_my_cover_changed_twice_is_downloaded_once(client, covers, places):
    """The download holds that cover once too, also with a filter."""
    _uploader(client, covers, places)
    assert _exported(client) == [covers['alpha'].id, covers['beta'].id]
    assert _exported(client, {'country': places['1']['country'].id}) == [
        covers['alpha'].id]


def test_my_covers_are_those_of_the_user_and_the_day(client, covers, places):
    """
    The page of the user leaves out a cover of the day that another user
    changed, and one whose change by the user was approved another day.
    """
    uploader = _uploader(client, covers, places)
    day = datetime(2020, 5, 4, 12, 0, tzinfo=timezone.utc)
    other = _cover(places['3'], 'Delta', day)
    _approve(_user('other_indexer', places['3']['country']), other, day)
    earlier = _cover(places['3'], 'Epsilon', day)
    _approve(uploader, earlier,
             datetime(2020, 5, 2, 12, 0, tzinfo=timezone.utc))
    page = _get(client, MY_DAY)
    assert _listed(page, covers['alpha'])
    assert _listed(page, covers['beta'])
    assert not _listed(page, other)
    assert not _listed(page, earlier)
    everyone = _get(client, DAY)
    assert _listed(everyone, other)
    assert _listed(everyone, earlier)
