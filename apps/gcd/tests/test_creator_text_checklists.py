# -*- coding: utf-8 -*-
"""The two checklists of a creator found by the text of the credits."""

import pytest
from django.contrib.auth.models import User
from django.contrib.auth.views import redirect_to_login
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Creator, CreatorNameDetail, Issue, Publisher,
                             Series, Story, StoryType)
from apps.gcd.models.story import STORY_TYPES
from apps.indexer.models import Indexer
from apps.stddata.models import Country, Date, Language, Script

NAME = 'Text Credit Writer'

# The url names of the two checklists and the page title of each.
CHECKLISTS = (
  ('checklist_by_name', 'GCD :: for creator %s' % NAME),
  ('creator_migrate_checklist',
   'GCD :: to be migrated for creator %s' % NAME),
)
CHECKLIST_IDS = [checklist[0] for checklist in CHECKLISTS]


@pytest.fixture
def country(db):
    """A country for the publisher, the series and the user."""
    return Country.objects.get_or_create(
        id=930, defaults={'code': 'q3', 'name': 'Testland T'})[0]


@pytest.fixture
def member(country):
    """A signed-in user."""
    user = User.objects.create_user('text_checklist_member')
    Indexer.objects.create(user=user, country=country)
    return user


@pytest.fixture
def issue(country):
    """An issue with a story whose script credit is the text NAME."""
    language = Language.objects.get_or_create(
        id=930, defaults={'code': 'q4', 'name': 'Testish T'})[0]
    publisher = Publisher.objects.create(
        name='Text Checklist Publisher', country=country, year_began=1965)
    series = Series.objects.create(
        name='Text Checklist Series', sort_name='Text Checklist Series',
        year_began=1965, country=country, language=language,
        publisher=publisher, is_comics_publication=True, has_gallery=False,
        publication_dates='1965')
    issue = Issue.objects.create(
        number='1', series=series, sort_code=0, publication_date='1965',
        key_date='1965-01-00')
    story_type = StoryType.objects.get_or_create(
        id=STORY_TYPES['comic story'],
        defaults={'name': 'comic story', 'sort_code': 1})[0]
    Story.objects.create(issue=issue, type=story_type, sequence_number=0,
                         script=NAME)
    return issue


@pytest.fixture
def creator(db):
    """A creator whose official name is NAME."""
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name=NAME, sort_name=NAME,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        creator=creator, name=NAME, sort_name=NAME, is_official_name=True,
        in_script=script)
    return creator


def _checklist_url(url_name):
    """Return the url of the checklist `url_name` for NAME."""
    return reverse(url_name, kwargs={'creator': NAME})


def _creator_page(client, creator):
    """Return the text of the page of `creator`."""
    response = client.get(reverse('show_creator',
                                  kwargs={'creator_id': creator.id}))
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.parametrize('url_name', CHECKLIST_IDS)
def test_visitor_is_sent_to_the_login_page(client, issue, url_name):
    """A visitor goes to the login page, and no story is searched."""
    url = _checklist_url(url_name)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)

    assert response.status_code == 302
    assert response.url == redirect_to_login(url).url
    assert not any('gcd_story' in query['sql'] for query in queries)


@pytest.mark.parametrize('url_name, title', CHECKLISTS, ids=CHECKLIST_IDS)
def test_member_gets_the_checklist(client, member, issue, creator,
                                   url_name, title):
    """A signed-in user gets the issues with the credit text."""
    client.force_login(member)

    response = client.get(_checklist_url(url_name))

    assert response.status_code == 200
    content = response.content.decode()
    assert title in content
    assert issue.get_absolute_url() in content


def test_visitor_sees_no_link_to_the_checklists(client, creator):
    """The creator page of a visitor has no link to the two checklists."""
    content = _creator_page(client, creator)

    for url_name in CHECKLIST_IDS:
        assert _checklist_url(url_name) not in content
    assert 'Story Credits in the GCD' in content


def test_member_sees_the_links_to_the_checklists(client, member, creator):
    """The creator page of a signed-in user links the two checklists."""
    client.force_login(member)

    content = _creator_page(client, creator)

    for url_name in CHECKLIST_IDS:
        assert _checklist_url(url_name) in content
    assert 'Story Credits in the GCD' in content
