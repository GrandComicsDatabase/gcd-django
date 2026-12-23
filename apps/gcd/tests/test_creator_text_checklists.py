# -*- coding: utf-8 -*-
"""
The two checklists of a creator found by the text of the credits.

The checklists read the text credits of the sequences in one query of
the sequences alone, and check in Python that a sequence is not deleted
and, outside the route of the sequences to be migrated, of a core type.
They list the same issues as before.
"""

import re

import pytest
from django.contrib.auth.models import User
from django.contrib.auth.views import redirect_to_login
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Creator, CreatorNameDetail, CreditType, Issue,
                             Publisher, Series, Story, StoryCredit,
                             StoryType)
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


# The three states of the view: a creator has the name as official name,
# no creator has the name, and the route of the sequences to be migrated.
STATES = ['creator', 'no_creator', 'migrate']
TEXT_FIELDS = ['script', 'pencils', 'inks', 'colors', 'letters', 'editing']
ISSUE_LINK = re.compile(r'href="/issue/(\d+)/"')
SHOWN_COUNT = re.compile(r' of (\d+) issues?\b')
TEXT_READ = re.compile(r'`gcd_story`\.`(%s)` LIKE' % '|'.join(TEXT_FIELDS))
TABLE = re.compile(r'`(gcd_\w+)`\.')


def _set_up_state(request, state):
    """
    Give `state` its data: in 'creator' and 'migrate' a creator has NAME
    as official name; in 'no_creator' no creator has it.
    """
    if state != 'no_creator':
        request.getfixturevalue('creator')


def _story_type(type_name):
    """Return the story type `type_name` of STORY_TYPES."""
    type_id = STORY_TYPES[type_name]
    return StoryType.objects.get_or_create(
        id=type_id, defaults={'name': type_name, 'sort_code': type_id})[0]


def _text_story(issue, sequence_number, text=NAME, field='script',
                type_name='comic story', deleted=False):
    """Return a new sequence of `issue` with `text` in its `field`."""
    return Story.objects.create(
        issue=issue, type=_story_type(type_name),
        sequence_number=sequence_number, deleted=deleted, **{field: text})


def _text_issue(series, number, **story):
    """Return a new issue of `series` with one sequence of _text_story."""
    issue = Issue.objects.create(
        number=str(number), series=series, sort_code=number,
        publication_date='1965', key_date='1965-01-00')
    _text_story(issue, 0, **story)
    return issue


def _state_page(client, member, state, name=NAME, **path):
    """
    Return the issue ids the checklist of `name` in `state` links to, in
    page order, the issue counts it shows and the SQL of its queries.
    """
    client.force_login(member)
    url_name = ('creator_migrate_checklist' if state == 'migrate'
                else 'checklist_by_name')
    url = reverse(url_name, kwargs=dict(path, creator=name))
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    content = response.content.decode()
    shown = []
    for issue_id in ISSUE_LINK.findall(content):
        if int(issue_id) not in shown:
            shown.append(int(issue_id))
    counts = {int(count) for count in SHOWN_COUNT.findall(content)}
    return shown, counts, [query['sql'] for query in queries]


def _text_reads(sqls):
    """Return the queries that read a text credit of the sequences."""
    return [sql for sql in sqls if TEXT_READ.search(sql)]


@pytest.mark.parametrize('state', STATES)
def test_checklist_reads_the_text_credits_once(client, member, issue,
                                               state, request):
    """
    In each state of the view the page reads the text credits of the
    sequences in one query.
    """
    _set_up_state(request, state)
    shown, counts, sqls = _state_page(client, member, state)

    assert len(_text_reads(sqls)) == 1, _text_reads(sqls)
    assert shown == [issue.id]
    assert counts == {1}


@pytest.mark.parametrize('state', STATES)
def test_text_credit_query_reads_only_the_sequences(client, member, issue,
                                                    state, request):
    """
    The query of the text credits names only the table of the sequences,
    and its condition asks only the text of the six credits.

    On the whole catalog a condition on `deleted`, an indexed flag, makes
    MySQL read the 4.6 million sequences one by one through that index;
    without it MySQL reads the table in sequence, about five times
    faster. So the view checks the deleted flag and the type of the few
    sequences it finds.
    """
    _set_up_state(request, state)
    reads = _text_reads(_state_page(client, member, state)[2])

    assert reads
    read = reads[0]
    where = read.split(' WHERE ', 1)[1]
    assert set(TABLE.findall(read)) == {'gcd_story'}, read
    assert 'JOIN' not in read, read
    assert '`deleted`' not in where, where
    assert '`type_id`' not in where, where


@pytest.mark.parametrize('state', STATES)
def test_checklist_queries_do_not_grow_with_the_sequences(client, member,
                                                          issue, state,
                                                          request):
    """The page runs as many queries for 1 sequence found as for 30."""
    _set_up_state(request, state)
    one = len(_state_page(client, member, state)[2])
    for number in range(2, 31):
        _text_issue(issue.series, number)

    shown, counts, sqls = _state_page(client, member, state)

    assert counts == {30}
    assert len(sqls) == one


@pytest.mark.parametrize('state', STATES)
def test_deleted_sequence_lists_no_issue(client, member, issue, state,
                                         request):
    """The issue of a deleted sequence with the name is not listed."""
    _set_up_state(request, state)
    _text_issue(issue.series, 2, deleted=True)

    shown, counts, sqls = _state_page(client, member, state)

    assert shown == [issue.id]
    assert counts == {1}


@pytest.mark.parametrize('state', STATES)
def test_sequence_of_other_type_is_listed_only_to_migrate(client, member,
                                                          issue, state,
                                                          request):
    """
    A sequence that is not of a core type, here a letters page, lists its
    issue only on the route of the sequences to be migrated.
    """
    _set_up_state(request, state)
    letters = _text_issue(issue.series, 2, type_name='letters_page')

    shown = set(_state_page(client, member, state)[0])

    if state == 'migrate':
        assert shown == {issue.id, letters.id}
    else:
        assert shown == {issue.id}


@pytest.mark.parametrize('state', STATES)
def test_issue_with_two_sequences_counts_once(client, member, issue,
                                              state, request):
    """
    An issue with the name in two sequences is one row: the count shown
    is the number of issues.
    """
    _set_up_state(request, state)
    _text_story(issue, 1, field='pencils')
    second = _text_issue(issue.series, 2)

    shown, counts, sqls = _state_page(client, member, state)

    assert set(shown) == {issue.id, second.id}
    assert counts == {2}


@pytest.mark.parametrize('field', TEXT_FIELDS)
@pytest.mark.parametrize('state', STATES)
def test_name_is_found_in_each_credit_in_any_case(client, member, issue,
                                                  state, field, request):
    """
    The name is found inside the text of each of the six credits, in any
    letter case of the address and of the text.
    """
    _set_up_state(request, state)
    found = _text_issue(issue.series, 2, field=field,
                        text='Other Writer; %s (signed)' % NAME.swapcase())

    shown = set(_state_page(client, member, state, name=NAME.lower())[0])

    assert shown == {issue.id, found.id}


@pytest.mark.parametrize('state', ['no_creator', 'migrate'])
def test_percent_and_underscore_match_only_themselves(client, member, issue,
                                                      state, request):
    """
    A % or a _ in the name matches only that sign, never any text or any
    letter: the issue of NAME is not listed for Text_Credit%Writer.
    """
    _set_up_state(request, state)
    name = 'Text_Credit%Writer'
    signs = _text_issue(issue.series, 2, text=name)
    _text_issue(issue.series, 3, text='TextXCreditXXWriter')

    shown = set(_state_page(client, member, state, name=name)[0])

    assert shown == {signs.id}


def test_text_and_linked_credit_show_the_issue_once(client, member, issue,
                                                    creator):
    """
    On the checklist of a creator an issue with the name as text and as
    a linked credit is one row, next to an issue with a linked credit
    only.
    """
    credit_type = CreditType.objects.get_or_create(
        id=1, defaults={'name': 'script', 'sort_code': 1})[0]
    name = CreatorNameDetail.objects.get(creator=creator)
    only_linked = _text_issue(issue.series, 2, text='')
    for story in (_text_story(issue, 1, text=''),
                  Story.objects.get(issue=only_linked)):
        StoryCredit.objects.create(creator=name, story=story,
                                   credit_type=credit_type)

    shown, counts, sqls = _state_page(client, member, 'creator')

    assert set(shown) == {issue.id, only_linked.id}
    assert counts == {2}


@pytest.mark.parametrize('path', [{'country': 'q3'}, {'language': 'q4'}],
                         ids=['country', 'language'])
@pytest.mark.parametrize('state', ['creator', 'no_creator'])
def test_country_and_language_keep_their_issues(client, member, issue,
                                                state, path, request):
    """
    The address of a country or of a language lists only the issues of
    its series: the issue of a series of another country and language
    is listed only without them.
    """
    _set_up_state(request, state)
    away = Country.objects.get_or_create(
        id=931, defaults={'code': 'q5', 'name': 'Testland U'})[0]
    language = Language.objects.get_or_create(
        id=931, defaults={'code': 'q6', 'name': 'Testish U'})[0]
    series = Series.objects.create(
        name='Text Checklist Away', sort_name='Text Checklist Away',
        year_began=1965, country=away, language=language,
        publisher=issue.series.publisher, is_comics_publication=True,
        has_gallery=False, publication_dates='1965')
    away_issue = _text_issue(series, 1)

    everywhere = set(_state_page(client, member, state)[0])
    shown, counts, sqls = _state_page(client, member, state, **path)

    assert everywhere == {issue.id, away_issue.id}
    assert shown == [issue.id]
    assert counts == {1}


ID_ONLY = re.compile(r'^SELECT (DISTINCT )?`gcd_issue`\.`id` ')


def _id_lists(sqls):
    """
    Return the query that reads the issue ids of the linked credits (the
    one that names the credits of the sequences) and the query that
    reads the ids of the issues of the text credits; neither pages.
    """
    linked = [sql for sql in sqls if '`gcd_story_credit`' in sql
              and ' LIMIT ' not in sql]
    text = [sql for sql in sqls if ID_ONLY.search(sql)
            and '`gcd_story_credit`' not in sql
            and '`gcd_issue`.`id` IN (' in sql and ' LIMIT ' not in sql
            and not sql.startswith('SELECT COUNT')]
    assert len(linked) == 1, sqls
    assert len(text) == 1, sqls
    return linked[0], text[0]


@pytest.mark.parametrize('path', [{}, {'country': 'q3'},
                                  {'language': 'q4'}],
                         ids=['all', 'country', 'language'])
def test_id_lists_of_a_creator_are_not_sorted(client, member, issue,
                                              creator, path):
    """
    On the checklist of a creator of the name, the two lists of issue
    ids, of the linked credits and of the text credits, are read without
    an order: the ids go into a set and into an IN filter, so their
    order is never used. The default order of an issue joins its series
    and sorts every issue of the creator. Without a country or a
    language the list of the linked credits does not name the series.
    """
    credit_type = CreditType.objects.get_or_create(
        id=1, defaults={'name': 'script', 'sort_code': 1})[0]
    StoryCredit.objects.create(
        creator=CreatorNameDetail.objects.get(creator=creator),
        story=_text_story(issue, 1, text=''), credit_type=credit_type)

    shown, counts, sqls = _state_page(client, member, 'creator', **path)

    linked, text = _id_lists(sqls)
    assert ' ORDER BY ' not in linked, linked
    assert ' ORDER BY ' not in text, text
    if not path:
        assert '`gcd_series`' not in linked, linked
    assert shown == [issue.id]
    assert counts == {1}
