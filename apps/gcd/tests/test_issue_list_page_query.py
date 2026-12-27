# -*- coding: utf-8 -*-
"""
The queries of an issue list read only what the page needs: one join
of the stories, the sorted ids of the page before its rows, a count
by the ids on a list without the filter and the choices of the filter
without a sort. The lists still
show the same issues in the same order: under every sort, as list and
as grid, with a page past the end, a smaller page, a story type chosen
in the filter and in the download of the table, whose queries do not
grow with the issues; the query of the appearances gives each issue
once; a feature list still
leaves out an issue whose sequences are not of the core types. Each
sort ends with the id of the issue, so issues with the same sort values
come in the order of their ids. The twelve issue lists that read the
number of their issues with the choices of the filter (of a character,
a feature, a creator, a feature logo, a group, a creator name in the
text of the credits, and of a character with another character, a
group, a feature or a story arc) run no separate count, and show the
right number and choices with a country, a publisher or a story type
chosen; the filter counts each issue once also when the issues come
with their own sort. The issue lists of a character, also with its
relatives, an origin universe, a story universe or a story arc, read
the appearances in one query and then the issues by their ids, and
still show their issues. The issue lists of a feature, of the feature
text to migrate and of a creator, also in a country, a language or a
series and with a co-creator, read the sequences in one query and then
the issues by their ids; with these lists, those of another story type
still show their issues.
A creator list, also in a series or for a publisher, leaves out an
issue where the credit of the creator is deleted and another person has
an active credit. An issue list offers the Country and Publisher
choices only when it has issues, and the lists of a feature and of a
character run no separate query that asks if they have an issue. The
issue lists of a creator with a character, a group, a feature or a
story arc show their issues, from either side and with an origin
universe, and offer no choice without issues; so do the lists of one of
its names, also in a series or for a publisher. The credit and the
subject are in the same sequence, so each number of the tables of
creators, creator names and characters opens a list with this number of
issues, also for a house name, a joint name or a studio, whose own pages
count the issues of its members too. These lists read the sequences in
one query, and then the issues by their ids. The lists of a creator or
of one of its names name a character, a group or a feature by the ids of
its names and leave out the deleted credits as an exclusion, so MySQL
starts from the smaller side. The names that used a house or a joint
name are read apart from the names of the creator. A credit of the last
type before editing counts in each number and in its list. The lists of
a creator or of one of its names for a publisher first count the
sequences of the publisher, and show the same issues in the same order
whether the publisher has at most PUBLISHER_SEQUENCES_LIMIT sequences
or more. The issue
list of a feature name shows its issues, with no Language choice and no grid,
reads the sequences in one query, then the issues by their ids, and
two more issues add no query; it runs no separate count and sorts the
ids of its page before it reads their rows. The list of a name of a
letter column shows its letters pages with that story type chosen, and
the list of a name of a feature of type 1 says that it shows stories,
covers and cartoons. The list of a name of a letter column, an ad or an
in-house column shows the issues with the name and a sequence of the
chosen story types anywhere in the issue, as the list of the feature,
says that the text features are being migrated, reads the sequences in
one query, and two more issues add no query. The issue lists of a
creator, or of one of its names, on a feature of type 1 ask the story
types of the sequences with the credit, so a credit in an ad does not
count; the list of a creator on a letter column shows its letters pages
with that story type chosen. The issue lists of a creator, or of one of
its names, on a letter column, an ad or an in-house column show the
issues with such a credit, so each number of the Creator List and of the
Creator Name List of the feature opens a list with this number of
issues; the list of a creator asks a story type, of any sequence of the
issue, only when one is chosen, and its form shows the types it asks. No
query of their issues joins the sequences, and two more issues add no
query. A story type chosen in the filter adds no join of the sequences
to the queries of the issues. The lists of a creator, or of one of its
names, with a character, a group or a feature of two names show the
issues of both names. A list without the Publisher column also sorts
the ids of its page and reads the rows by these ids.
"""
import re

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CharacterNameDetail, CharacterRelation,
                             CharacterRelationType, CreditType,
                             GroupRelation, GroupRelationType, Issue,
                             IssueCredit, Publisher, Series, Story,
                             StoryArc, StoryCharacter, StoryCredit,
                             StoryGroup, StoryType, Universe)
from apps.gcd.models.character import Character, Group, GroupNameDetail
from apps.gcd.models.creator import (NAME_TYPES, Creator,
                                     CreatorNameDetail, CreatorRelation,
                                     NameType, RelationType)
from apps.gcd.models.feature import (Feature, FeatureLogo,
                                     FeatureNameDetail, FeatureType)
from apps.gcd.models.story import CORE_TYPES, STORY_TYPES
from apps.gcd.views import details
from apps.select.views import filter_issues, filter_series
from apps.stddata.models import Country, Date, Language, Script

DISPLAYS = ['list', 'grid']
# each issue: series, sort code, key date, on-sale date
ISSUES = {
    'first': ('Alpha', 0, '1960-01-00', '1964-01-01'),
    'second': ('Alpha', 1, '1950-01-00', '1962-01-01'),
    'third': ('Beta', 0, '1970-01-00', '1955-01-01'),
    'fourth': ('Gamma', 0, '1940-01-00', '1963-01-01'),
}
# the publisher of each series: the names sort in another order
PUBLISHERS = {'Alpha': 'Publisher C', 'Beta': 'Publisher A',
              'Gamma': 'Publisher B'}
# the order of the issues for each sort of the table, from the values
# above; no sort is the Publication Date of the table
ORDERS = {
    '': ['fourth', 'second', 'first', 'third'],
    'issue': ['first', 'second', 'third', 'fourth'],
    '-issue': ['fourth', 'third', 'second', 'first'],
    'publisher': ['third', 'fourth', 'first', 'second'],
    '-publisher': ['second', 'first', 'fourth', 'third'],
    'publication_date': ['fourth', 'second', 'first', 'third'],
    '-publication_date': ['third', 'first', 'second', 'fourth'],
    'on_sale_date': ['third', 'second', 'fourth', 'first'],
    '-on_sale_date': ['first', 'fourth', 'second', 'third'],
}
ISSUE_LINK = re.compile(r'href="/issue/(\d+)/"')
# a number of a table that opens an issue list
NUMBER_LINK = re.compile(r'<a href="(/[^"]+/issues/)">\s*(\d+)\s*</a>')
ID_LIST = re.compile(r'`gcd_issue`\.`id` IN \(([\d, ]+)\)')
# the sorts of the issue tables whose values can be the same for two
# issues; no sort is the Publication Date of the table
TIE_SORTS = ['', 'publisher', '-publisher', 'publication_date',
             '-publication_date', 'on_sale_date', '-on_sale_date']
# each issue of the counted lists: country and publisher, and the types
# of its sequences; each sequence has everything the counted lists look
# for: the character with the other character and in the group, the
# group, the feature and its logo, the story arc, and the creator in a
# credit and in the text of the script
COUNTED = {
    'first': ('one', ['comic story', 'comic story']),
    'second': ('one', ['comic story']),
    'third': ('two', ['comic story']),
    'fourth': ('two', ['ad']),
}
# the issue lists of the counted catalog, by URL name: the twelve
# views that show the number the filter reads; creator_issues is the
# view checklist_by_id, creator_migrate_checklist checklist_by_name
COUNTED_PAGES = ['character_issues', 'feature_issues', 'creator_issues',
                 'creator_migrate_checklist', 'feature_logo_issues',
                 'feature_logo_feature_issues', 'character_issues_character',
                 'character_issues_group', 'character_issues_per_feature',
                 'story_arc_character_issues', 'group_issues',
                 'group_issues_per_feature']
# the counted lists of the issues with a sequence of any type, the
# others list the issues with a comic sequence
ANY_TYPE_PAGES = ['creator_migrate_checklist']
# the counted lists whose filter has no story type
NO_STORY_TYPE_PAGES = ['creator_migrate_checklist', 'feature_logo_issues',
                       'feature_logo_feature_issues']
# the counted list that only signed-in users see
SIGNED_IN_PAGES = ['creator_migrate_checklist']


def _story(issue, story_type, character_name=None, feature_name=None,
           feature=''):
    """
    Create a sequence of the type in the issue, with the character, the
    feature name and the feature text when given.
    """
    story = Story.objects.create(
        issue=issue, sequence_number=issue.story_set.count(),
        type=StoryType.objects.get(id=STORY_TYPES[story_type]),
        title='Story of %s' % issue.number, feature=feature)
    if character_name:
        StoryCharacter.objects.create(story=story, character=character_name)
    if feature_name:
        story.feature_name.add(feature_name)
    return story


@pytest.fixture
def catalog(db):
    """
    Return a character, its issues by name and a series for more issues.

    The four issues are in three series of three publishers, with
    values that give another order for each sort of the table; each
    issue has two comic sequences with the character, so that a join of
    the sequences finds each issue twice.
    """
    language = Language.objects.create(code='qx', name='Language Query')
    country = Country.objects.create(code='qx', name='Country Query')
    character = Character.objects.create(
        name='Query Hero', sort_name='Query Hero', language=language)
    character_name = CharacterNameDetail.objects.create(
        name=character.name, sort_name=character.name, character=character)
    series = {}
    for name, publisher_name in PUBLISHERS.items():
        publisher = Publisher.objects.create(
            name=publisher_name, country=country, year_began=1950)
        series[name] = Series.objects.create(
            name='Series %s' % name, sort_name='Series %s' % name,
            year_began=1950, country=country, language=language,
            publisher=publisher, is_comics_publication=True,
            has_gallery=False, publication_dates='1950')
    issues = {}
    for number, (label, values) in enumerate(ISSUES.items()):
        name, sort_code, key_date, on_sale_date = values
        issue = Issue.objects.create(
            number=str(number + 1), series=series[name], sort_code=sort_code,
            key_date=key_date, publication_date=key_date[:4],
            on_sale_date=on_sale_date)
        for _ in range(2):
            _story(issue, 'comic story', character_name)
        issues[label] = issue
    return {'character': character, 'character_name': character_name,
            'issues': issues, 'series': series['Beta']}


def _character_url(catalog):
    """Return the address of the issue list of the character."""
    return reverse('character_issues',
                   kwargs={'character_id': catalog['character'].id})


def _shown_ids(content):
    """Return the ids of the issues the page links to, in page order."""
    shown = []
    for issue_id in ISSUE_LINK.findall(content):
        if int(issue_id) not in shown:
            shown.append(int(issue_id))
    return shown


def _ids(catalog, labels):
    """Return the ids of the issues of the catalog with these names."""
    return [catalog['issues'][label].id for label in labels]


def _page(client, url, params=None):
    """Return the text of the page and the SQL of its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, params or {})
    assert response.status_code == 200
    return response.content.decode(), [query['sql'] for query in queries]


def _ordered_page_query(sqls):
    """Return the one query that sorts the issues of the page."""
    ordered = [sql for sql in sqls if 'FROM `gcd_issue`' in sql
               and 'ORDER BY' in sql and 'LIMIT' in sql]
    assert len(ordered) == 1, ordered
    return ordered[0]


@pytest.mark.parametrize('display', DISPLAYS)
def test_issue_list_joins_the_stories_once(client, catalog, display):
    """
    No query of the issue list of a character joins the sequences a
    second time: the view already keeps the chosen story types on the
    sequence that has the character.
    """
    _, sqls = _page(client, _character_url(catalog), {'display': display})

    for sql in sqls:
        assert sql.count('JOIN `gcd_story` ') <= 1, sql


@pytest.mark.parametrize('display', DISPLAYS)
def test_issue_list_sorts_ids_and_reads_rows_by_id(client, catalog,
                                                   display):
    """
    The query that sorts the issues of the page does not read the notes
    of the issues; the shown issues are then read with all their columns
    (the notes too) once, by their ids, without a join of the sequences.
    The other queries of the list may also select the issues by their
    ids, but read only a few columns.
    """
    content, sqls = _page(client, _character_url(catalog),
                          {'display': display})

    assert '`gcd_issue`.`notes`' not in _ordered_page_query(sqls)
    shown = set(_shown_ids(content))
    assert shown == set(_ids(catalog, ISSUES))
    row_queries = []
    for sql in sqls:
        if 'FROM `gcd_issue`' not in sql or '`gcd_story`' in sql \
                or '`gcd_issue`.`notes`' not in sql:
            continue
        for id_list in ID_LIST.findall(sql):
            if shown <= {int(item) for item in id_list.split(',')}:
                row_queries.append(sql)
    assert len(row_queries) == 1, sqls


@pytest.mark.parametrize('display', DISPLAYS)
def test_issue_list_without_filter_counts_by_the_ids(client, counted,
                                                     display):
    """
    An issue list without the filter, the checklist of a creator name
    for a feature, counts its issues in one query by their ids, which
    neither joins the sequences nor de-duplicates the issues.
    """
    content, sqls = _page(client, counted['urls']['creator_name_checklist'],
                          {'display': display})

    assert set(_shown_ids(content)) \
        == {counted['issues'][label].id for label in _counted_left()}

    counts = [sql for sql in sqls if sql.startswith('SELECT COUNT(*)')
              and '`gcd_issue`' in sql]
    assert len(counts) == 1, counts
    assert ID_LIST.search(counts[0]), counts
    assert '`gcd_story`' not in counts[0], counts
    assert 'DISTINCT' not in counts[0], counts


def test_issue_list_filter_choices_are_not_sorted(client, catalog):
    """
    The query that reads the countries and publishers for the choices of
    the filter has no sort: the choices are collected in a set. Django
    ends a grouped query on MySQL with ORDER BY NULL, which asks for no
    sort.
    """
    _, sqls = _page(client, _character_url(catalog))

    choices = [sql for sql in sqls if 'FROM `gcd_issue`' in sql
               and '`gcd_series`.`country_id`' in sql
               and '`gcd_series`.`publisher_id`' in sql]
    assert choices, sqls
    for sql in choices:
        assert not re.search(r'ORDER BY (?!NULL$)', sql), sql


@pytest.mark.parametrize('display', DISPLAYS)
@pytest.mark.parametrize('sort', ORDERS)
def test_issue_list_order_under_every_sort(client, catalog, sort, display):
    """
    Each sort of the table, ascending and descending, and the default
    show each issue once in the order of its values, as list and as
    grid.
    """
    params = {'display': display}
    if sort:
        params['sort'] = sort
    content, _ = _page(client, _character_url(catalog), params)

    assert _shown_ids(content) == _ids(catalog, ORDERS[sort])
    for issue_id in _ids(catalog, ORDERS[sort]):
        assert content.count('href="/issue/%d/"' % issue_id) \
            == (2 if display == 'grid' else 1)


@pytest.mark.parametrize('display', DISPLAYS)
def test_issue_list_page_past_the_end_and_smaller_page(client, catalog,
                                                       display):
    """
    A page number past the end shows the last page, here the only one,
    and a smaller page in the address shows the first issues of the
    order.
    """
    url = _character_url(catalog)
    content, _ = _page(client, url, {'display': display, 'page': 99})
    assert _shown_ids(content) == _ids(catalog, ORDERS[''])

    content, _ = _page(client, url, {'display': display, 'per_page': 2})
    assert _shown_ids(content) == _ids(catalog, ORDERS[''][:2])


@pytest.mark.parametrize('display', DISPLAYS)
def test_issue_list_without_issues(client, db, display):
    """The issue list of a character without issues shows no issue."""
    language = Language.objects.create(code='qy', name='Language Empty')
    character = Character.objects.create(
        name='Empty Hero', sort_name='Empty Hero', language=language)

    content, _ = _page(client, reverse(
      'character_issues', kwargs={'character_id': character.id}),
      {'display': display})

    assert _shown_ids(content) == []


def test_issue_list_story_type_choice(client, catalog):
    """
    The issue list shows the issues with comic sequences of the
    character, and with the type ad chosen in the filter only the issue
    whose ad sequence has the character.
    """
    ad_issue = Issue.objects.create(
        number='9', series=catalog['series'], sort_code=9,
        key_date='1980-01-00', publication_date='1980')
    _story(ad_issue, 'ad', catalog['character_name'])
    url = _character_url(catalog)

    content, _ = _page(client, url)
    assert set(_shown_ids(content)) == set(_ids(catalog, ISSUES))

    content, _ = _page(client, url, {'story_type': STORY_TYPES['ad']})
    assert _shown_ids(content) == [ad_issue.id]


@pytest.mark.parametrize('feature_type, to_migrate', [
    (1, False), (2, False), (2, True)])
def test_feature_list_leaves_out_other_story_types(client, catalog,
                                                   feature_type,
                                                   to_migrate):
    """
    The issue list of a feature of type 1, of another type, and of the
    feature text still to migrate, shows an issue with a comic sequence
    of the feature and leaves out an issue whose only sequence of the
    feature is an ad.
    """
    language = Language.objects.get(code='qx')
    feature = Feature.objects.create(
        name='Query Feature', sort_name='Query Feature', genre='',
        language=language, notes='',
        feature_type=FeatureType.objects.get_or_create(
            id=feature_type, defaults={'name': 'type %d' % feature_type})[0])
    feature_name = FeatureNameDetail.objects.create(
        feature=feature, name=feature.name, sort_name=feature.name,
        is_official_name=True)
    comic, ad = [Issue.objects.create(
        number=number, series=catalog['series'], sort_code=sort_code,
        key_date='1980-01-00', publication_date='1980')
        for number, sort_code in [('20', 20), ('21', 21)]]
    for issue, story_type in [(comic, 'comic story'), (ad, 'ad')]:
        if to_migrate:
            _story(issue, story_type, feature=feature.name)
        else:
            _story(issue, story_type, feature_name=feature_name)
    name = 'feature_issues_to_migrate' if to_migrate else 'feature_issues'

    content, _ = _page(client, reverse(name,
                                       kwargs={'feature_id': feature.id}))

    assert _shown_ids(content) == [comic.id]


def test_issue_list_download_has_every_issue(client, django_user_model,
                                             catalog):
    """
    The download of the table of the issue list has each issue once, in
    the order of the page.
    """
    client.force_login(django_user_model.objects.create_user(
        'issue_list_download_user'))

    response = client.get(_character_url(catalog), {'_export': 'csv'})

    assert response.status_code == 200
    lines = response.content.decode().strip().splitlines()
    assert len(lines) == 1 + len(ISSUES)
    for line, label in zip(lines[1:], ORDERS['']):
        assert str(catalog['issues'][label]) in line


def test_issue_list_download_queries_do_not_grow_with_issues(
        client, django_user_model, catalog):
    """
    The download of the table of the issue list reads the series and
    the publisher of each issue in the query of the issues, not in
    queries of their own, and two more issues, each in a series of
    another publisher, add no query.
    """
    client.force_login(django_user_model.objects.create_user(
        'issue_list_download_queries_user'))
    url = _character_url(catalog)
    _, before = _page(client, url, {'_export': 'csv'})
    beta = catalog['series']
    for number in range(2):
        publisher = Publisher.objects.create(
            name='Publisher More %d' % number, country=beta.country,
            year_began=1950)
        series = Series.objects.create(
            name='Series More %d' % number,
            sort_name='Series More %d' % number, year_began=1950,
            country=beta.country, language=beta.language,
            publisher=publisher, is_comics_publication=True,
            has_gallery=False, publication_dates='1950')
        issue = Issue.objects.create(
            number='1', series=series, sort_code=0, key_date='1980-01-00',
            publication_date='1980', on_sale_date='1980-01-01')
        _story(issue, 'comic story', catalog['character_name'])

    content, after = _page(client, url, {'_export': 'csv'})

    assert len(content.strip().splitlines()) == 1 + len(ISSUES) + 2
    assert len(after) == len(before), after
    for sql in after:
        assert 'FROM `gcd_series`' not in sql, sql
        assert 'FROM `gcd_publisher`' not in sql, sql


@pytest.mark.parametrize('display', DISPLAYS)
def test_issue_list_reads_each_issue_id_once(client, catalog, display):
    """
    Each issue of the catalog has two sequences with the character; the
    one query of the appearances gives each issue id once, so its rows
    do not grow with the appearances of the character.
    """
    content, sqls = _page(client, _character_url(catalog),
                          {'display': display})

    assert set(_shown_ids(content)) == set(_ids(catalog, ISSUES))
    appearances = [sql for sql in sqls if '`gcd_story_character`' in sql]
    assert len(appearances) == 1, appearances
    with connection.cursor() as cursor:
        cursor.execute(appearances[0])
        rows = [row[0] for row in cursor.fetchall()]
    assert sorted(rows) == sorted(_ids(catalog, ISSUES))


@pytest.mark.parametrize('sort', TIE_SORTS)
def test_issue_list_sort_ends_with_the_issue_id(client, catalog, sort):
    """
    The query that sorts the issues of the page ends its order with the
    id of the issue, so that issues with the same sort values always
    come in the same order.
    """
    params = {'sort': sort} if sort else {}
    _, sqls = _page(client, _character_url(catalog), params)

    order = re.search(r' ORDER BY (.+) LIMIT ',
                      _ordered_page_query(sqls)).group(1)
    assert order.endswith('`gcd_issue`.`id` ASC'), order


@pytest.mark.parametrize('sort', TIE_SORTS)
def test_issue_list_issues_with_same_sort_values_in_id_order(client,
                                                             catalog,
                                                             sort):
    """
    Two issues with the same values for every sort, number 1 of two
    series with the same name and publisher, come in the order of their
    ids, also when the issue with the higher id has the first sequence.
    """
    beta = catalog['series']
    twins = []
    for _ in range(2):
        series = Series.objects.create(
            name='Series Twin', sort_name='Series Twin', year_began=1950,
            country=beta.country, language=beta.language,
            publisher=beta.publisher, is_comics_publication=True,
            has_gallery=False, publication_dates='1950')
        twins.append(Issue.objects.create(
            number='1', series=series, sort_code=0, key_date='1990-01-00',
            publication_date='1990', on_sale_date='1990-01-01'))
    for issue in reversed(twins):
        _story(issue, 'comic story', catalog['character_name'])
    twin_ids = sorted(issue.id for issue in twins)
    params = {'sort': sort} if sort else {}

    content, _ = _page(client, _character_url(catalog), params)

    shown = _shown_ids(content)
    assert [issue_id for issue_id in shown if issue_id in twin_ids] \
        == twin_ids


@pytest.fixture
def counted(db):
    """
    Return the issue lists of COUNTED_PAGES and of the creator name
    checklist, and the issues, countries and publishers of COUNTED.

    The issues are in two series of two publishers in two countries;
    each sequence of COUNTED has the character, with the other character
    and in the group, the group, the feature, its logo, the story arc, a
    script credit of the creator and the creator's name in the script
    text, so
    that the first issue is twice in a join of the sequences.
    """
    language = Language.objects.create(code='qz', name='Language Count')
    character = Character.objects.create(
        name='Count Hero', sort_name='Count Hero', language=language)
    character_name = CharacterNameDetail.objects.create(
        name=character.name, sort_name=character.name, character=character)
    feature = Feature.objects.create(
        name='Count Feature', sort_name='Count Feature', genre='',
        language=language, notes='',
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'type 1'})[0])
    feature_name = FeatureNameDetail.objects.create(
        feature=feature, name=feature.name, sort_name=feature.name,
        is_official_name=True)
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn',
                                      'number': Script.LATIN_PK,
                                      'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name='Count Creator', sort_name='Count Creator',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    creator_name = CreatorNameDetail.objects.create(
        name=creator.gcd_official_name, creator=creator, in_script=script,
        is_official_name=True)
    credit_type = CreditType.objects.get_or_create(
        id=1, defaults={'name': 'script', 'sort_code': 1})[0]
    pal = Character.objects.create(
        name='Count Pal', sort_name='Count Pal', language=language)
    pal_name = CharacterNameDetail.objects.create(
        name=pal.name, sort_name=pal.name, character=pal)
    group = Group.objects.create(name='Count Team', sort_name='Count Team',
                                 language=language)
    group_name = GroupNameDetail.objects.create(
        name=group.name, sort_name=group.name, group=group)
    logo = FeatureLogo.objects.create(
        name='Count Logo', sort_name='Count Logo', notes='')
    logo.feature.add(feature)
    logo.feature_name.add(feature_name)
    story_arc = StoryArc.objects.create(
        name='Count Arc', sort_name='Count Arc', language=language)
    countries, publishers, series = {}, {}, {}
    for key in ['one', 'two']:
        countries[key] = Country.objects.create(
            code='q%s' % key[:2], name='Country %s' % key)
        publishers[key] = Publisher.objects.create(
            name='Publisher %s' % key, country=countries[key],
            year_began=1950)
        series[key] = Series.objects.create(
            name='Series %s' % key, sort_name='Series %s' % key,
            year_began=1950, country=countries[key], language=language,
            publisher=publishers[key], is_comics_publication=True,
            has_gallery=False, publication_dates='1950')
    issues = {}
    for number, (label, (key, story_types)) in enumerate(COUNTED.items()):
        issue = Issue.objects.create(
            number=str(number + 1), series=series[key], sort_code=number,
            key_date='1960-01-00', publication_date='1960')
        for story_type in story_types:
            story = _story(issue, story_type, character_name, feature_name)
            StoryCredit.objects.create(creator=creator_name, story=story,
                                       credit_type=credit_type)
            story.script = creator.gcd_official_name
            story.save()
            story.appearing_characters.get().group_name.add(group_name)
            StoryCharacter.objects.create(story=story, character=pal_name)
            StoryGroup.objects.create(story=story, group_name=group_name)
            story.feature_logo.add(logo)
            story.story_arc.add(story_arc)
        issues[label] = issue
    urls = {
        'character_issues': reverse('character_issues', kwargs={
          'character_id': character.id}),
        'feature_issues': reverse('feature_issues', kwargs={
          'feature_id': feature.id}),
        'creator_issues': reverse('creator_issues', kwargs={
          'creator_id': creator.id}),
        'creator_name_checklist': reverse('creator_name_checklist', kwargs={
          'creator_name_id': creator_name.id, 'feature_id': feature.id}),
        'creator_migrate_checklist': reverse(
          'creator_migrate_checklist', kwargs={
            'creator': creator.gcd_official_name}),
        'feature_logo_issues': reverse('feature_logo_issues', kwargs={
          'feature_logo_id': logo.id}),
        'feature_logo_feature_issues': reverse(
          'feature_logo_feature_issues', kwargs={
            'feature_logo_id': logo.id, 'feature_id': feature.id}),
        'character_issues_character': reverse(
          'character_issues_character', kwargs={
            'character_id': character.id, 'character_with_id': pal.id}),
        'character_issues_group': reverse('character_issues_group', kwargs={
          'character_id': character.id, 'group_id': group.id}),
        'character_issues_per_feature': reverse(
          'character_issues_per_feature', kwargs={
            'character_id': character.id, 'feature_id': feature.id}),
        'story_arc_character_issues': reverse(
          'story_arc_character_issues', kwargs={
            'story_arc_id': story_arc.id, 'character_id': character.id}),
        'group_issues': reverse('group_issues', kwargs={
          'group_id': group.id}),
        'group_issues_per_feature': reverse(
          'group_issues_per_feature', kwargs={
            'group_id': group.id, 'feature_id': feature.id}),
    }
    return {'urls': urls, 'issues': issues, 'countries': countries,
            'publishers': publishers}


def _counted_page(client, counted, page, params=None):
    """
    Return the text, the SQL of the queries and the filter form of an
    issue list of the counted catalog, signed in for a list of
    SIGNED_IN_PAGES.
    """
    if page in SIGNED_IN_PAGES:
        client.force_login(get_user_model().objects.create_user(
            'counted_list_user'))
    with CaptureQueriesContext(connection) as queries:
        response = client.get(counted['urls'][page], params or {})
    assert response.status_code == 200
    return (response.content.decode(), [query['sql'] for query in queries],
            response.context['filter_form'])


def _counted_left(story_type='comic story', key=None):
    """
    Return the names of the issues of COUNTED with a sequence of the
    story type, or of any type for None, of the country and publisher
    key when given.
    """
    return [label for label, (issue_key, story_types) in COUNTED.items()
            if story_type in story_types + [None]
            and key in (None, issue_key)]


def _page_type(page):
    """
    Return the story type of the sequences an issue of the counted list
    needs to be listed: None for any type on ANY_TYPE_PAGES.
    """
    return None if page in ANY_TYPE_PAGES else 'comic story'


@pytest.mark.parametrize('page', COUNTED_PAGES)
def test_issue_list_runs_no_separate_count(client, counted, page):
    """
    The issue list runs no separate count query of its issues (the
    counts of the choices of the filter form are not about the issues),
    and it still shows the number of distinct issues, also with an issue
    that has two sequences of the list.
    """
    content, sqls, _ = _counted_page(client, counted, page)

    counts = [sql for sql in sqls if sql.startswith('SELECT COUNT(*)')
              and '`gcd_issue`' in sql]
    assert counts == []
    left = _counted_left(_page_type(page))
    assert set(_shown_ids(content)) \
        == {counted['issues'][label].id for label in left}
    assert ' of %d issues' % len(left) in content


@pytest.mark.parametrize('page, choice', [
    (page, choice) for choice in ['country', 'publisher', 'story_type']
    for page in COUNTED_PAGES
    if choice != 'story_type' or page not in NO_STORY_TYPE_PAGES])
def test_issue_list_count_and_choices_with_a_filter(client, counted, page,
                                                    choice):
    """
    With a country, a publisher or a story type chosen in the filter,
    the issue list shows the number of the issues left, and the filter
    offers the countries and publishers of these issues; the lists of
    NO_STORY_TYPE_PAGES, whose filter has no story type, are not asked
    for one.
    """
    if choice == 'story_type':
        params = {'story_type': STORY_TYPES['ad']}
        left = _counted_left('ad')
    else:
        chosen = {'country': counted['countries'],
                  'publisher': counted['publishers']}[choice]['two']
        params = {choice: chosen.id}
        left = _counted_left(_page_type(page), key='two')

    content, _, form = _counted_page(client, counted, page, params)

    assert set(_shown_ids(content)) \
        == {counted['issues'][label].id for label in left}
    assert ' of %d issue%s' % (len(left), '' if len(left) == 1 else 's') \
        in content
    keys = {COUNTED[label][0] for label in left}
    assert set(form.fields['country'].queryset) \
        == {counted['countries'][key] for key in keys}
    assert set(form.fields['publisher'].queryset) \
        == {counted['publishers'][key] for key in keys}


# the counted lists that read the ids of their issues from the sequences
# and then the issues by these ids; the other counted lists join the
# sequences in the query of their issues
BY_ID_PAGES = ['character_issues', 'feature_issues', 'creator_issues',
               'creator_migrate_checklist', 'story_arc_character_issues']


@pytest.mark.parametrize('page', [page for page in COUNTED_PAGES
                                  if page not in NO_STORY_TYPE_PAGES])
def test_story_type_choice_adds_no_join_of_the_sequences(client, counted,
                                                         page):
    """
    With a story type chosen in the filter, the issue list shows the
    issues with a sequence of that type, and the choice adds no join of
    the sequences to the queries of the issues: the lists of BY_ID_PAGES
    read the issues by their ids without the sequences, the others join
    the sequences once, where the view keeps the chosen types.
    """
    content, sqls, _ = _counted_page(client, counted, page,
                                     {'story_type': STORY_TYPES['ad']})

    assert set(_shown_ids(content)) \
        == {counted['issues'][label].id for label in _counted_left('ad')}
    joins = 0 if page in BY_ID_PAGES else 1
    issue_queries = [sql for sql in sqls if 'FROM `gcd_issue`' in sql]
    assert issue_queries, sqls
    for sql in issue_queries:
        assert sql.count('JOIN `gcd_story` ') <= joins, sql


@pytest.mark.parametrize('credited_list', [
    'creator_character_ad', 'creator_feature_ad', 'story_arc_creator_ad'])
def test_creator_subject_lists_with_a_story_type_read_issues_by_id(
        client, credited, credited_list):
    """
    The issue lists of a creator with a character, a feature or a story
    arc, with the type ad chosen in the filter, show the issue whose ad
    sequence has the subject and the credit, and no query of the issues
    joins the sequences: the view keeps the chosen type on the sequence
    with the credit, and the issues are read by their ids.
    """
    content, sqls, _, expected = _credited_page(client, credited,
                                                credited_list)

    assert set(_shown_ids(content)) == expected
    issue_queries = [sql for sql in sqls if 'FROM `gcd_issue`' in sql]
    assert issue_queries, sqls
    for sql in issue_queries:
        assert '`gcd_story`' not in sql, sql


def test_issue_filter_counts_a_sorted_list_once(rf, counted):
    """
    The filter of an issue list counts each issue once also when the
    issues come with their own sort, here by their sequences, which joins
    the first issue two times: the query of the choices drops that sort
    and has no sort of its own.
    """
    issues = Issue.objects.filter(
        id__in=[issue.id for issue in counted['issues'].values()])\
        .order_by('story__sequence_number')
    request = rf.get('/')
    request.user = AnonymousUser()

    with CaptureQueriesContext(connection) as queries:
        filter, _ = filter_issues(request, issues)

    assert filter.issue_count == len(COUNTED)
    choices = [query['sql'] for query in queries
               if '`gcd_series`.`publisher_id`' in query['sql']]
    assert choices, queries
    for sql in choices:
        assert not re.search(r'ORDER BY (?!NULL$)', sql), sql


def test_series_filter_choices_are_not_sorted(rf, catalog):
    """
    The filter of a series list offers the country, the language and the
    publishers of its series, and reads them without a sort also when
    the series come with their own sort, here by their name.
    """
    request = rf.get('/')

    with CaptureQueriesContext(connection) as queries:
        filter = filter_series(request, Series.objects.filter(
            country__code='qx').order_by('sort_name'))

    fields = filter.form.fields
    assert [country.code for country in fields['country'].queryset] \
        == ['qx']
    assert [language.code for language in fields['language'].queryset] \
        == ['qx']
    assert {publisher.name for publisher in fields['publisher'].queryset} \
        == set(PUBLISHERS.values())
    choices = [query['sql'] for query in queries
               if 'FROM `gcd_series`' in query['sql']]
    assert len(choices) == 1, choices
    assert 'ORDER BY' not in choices[0], choices


# the issues of the kin catalog: who appears in their sequence, and how
KIN_ISSUES = ['base', 'universe_one', 'story_universe_two', 'related',
              'stranger', 'deleted_appearance', 'deleted_story']
# the issue lists of a character in the kin catalog: the URL name, the
# arguments of the URL from the kin catalog, and the issues of the list
KIN_LISTS = {
    'character': (
        'character_issues', lambda kin: {'character_id': kin['hero'].id},
        ['base', 'universe_one', 'story_universe_two']),
    'layer_down': (
        'character_issues_down',
        lambda kin: {'character_id': kin['hero'].id},
        ['base', 'universe_one', 'story_universe_two', 'related']),
    'layer_up': (
        'character_issues_up',
        lambda kin: {'character_id': kin['relative'].id},
        ['base', 'universe_one', 'story_universe_two', 'related']),
    'origin_universe': (
        'character_origin_universe_issues',
        lambda kin: {'character_id': kin['hero'].id,
                     'universe_id': kin['universes'][0].id},
        ['universe_one']),
    'without_origin_universe': (
        'character_origin_universe_issues',
        lambda kin: {'character_id': kin['hero'].id, 'universe_id': -1},
        ['base', 'story_universe_two']),
    'story_universe': (
        'character_story_issues_per_universe',
        lambda kin: {'character_id': kin['hero'].id,
                     'story_universe_id': kin['universes'][1].id},
        ['story_universe_two']),
    'without_story_universe': (
        'character_story_issues_per_universe',
        lambda kin: {'character_id': kin['hero'].id,
                     'story_universe_id': -1},
        ['base', 'universe_one']),
    'origin_and_story_universe': (
        'character_origin_universe_story_issues_per_universe',
        lambda kin: {'character_id': kin['hero'].id,
                     'universe_id': kin['universes'][0].id,
                     'story_universe_id': -1},
        ['universe_one']),
    'story_arc': (
        'story_arc_character_issues',
        lambda kin: {'character_id': kin['hero'].id,
                     'story_arc_id': kin['story_arc'].id},
        ['base']),
}


@pytest.fixture
def kin(db):
    """
    Return a hero, its relative, two universes, a story arc and the
    issues of KIN_ISSUES by name, all in one series.

    The relative is a specification of the hero. The hero appears in a
    comic sequence of the issue base, which is in the story arc, with
    the first universe as origin in universe_one, in a sequence of the
    second universe in story_universe_two, by a deleted appearance in
    deleted_appearance and in a deleted sequence in deleted_story; the
    relative appears in related, another character in stranger.
    """
    language = Language.objects.create(code='qk', name='Language Kin')
    country = Country.objects.create(code='qk', name='Country Kin')
    publisher = Publisher.objects.create(name='Publisher Kin',
                                         country=country, year_began=1950)
    series = Series.objects.create(
        name='Series Kin', sort_name='Series Kin', year_began=1950,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    names = {}
    for key, name in [('hero', 'Kin Hero'), ('relative', 'Kin Relative'),
                      ('stranger', 'Kin Stranger')]:
        character = Character.objects.create(name=name, sort_name=name,
                                             language=language)
        names[key] = CharacterNameDetail.objects.create(
            name=name, sort_name=name, character=character)
    CharacterRelation.objects.create(
        from_character=names['hero'].character,
        to_character=names['relative'].character, notes='',
        relation_type=CharacterRelationType.objects.get_or_create(
            id=6, defaults={'type': 'specification',
                            'reverse_type': 'generalisation'})[0])
    universes = [Universe.objects.create(
        multiverse='', name='Universe %s' % name, designation='',
        description='', notes='') for name in ['One', 'Two']]
    story_arc = StoryArc.objects.create(name='Kin Arc', sort_name='Kin Arc',
                                        language=language)
    issues = {}
    for number, label in enumerate(KIN_ISSUES):
        issue = Issue.objects.create(
            number=str(number + 1), series=series, sort_code=number,
            key_date='1960-01-00', publication_date='1960')
        story = _story(issue, 'comic story')
        name = {'related': 'relative',
                'stranger': 'stranger'}.get(label, 'hero')
        StoryCharacter.objects.create(
            story=story, character=names[name],
            universe=universes[0] if label == 'universe_one' else None,
            deleted=label == 'deleted_appearance')
        if label == 'base':
            story.story_arc.add(story_arc)
        if label == 'story_universe_two':
            story.universe.add(universes[1])
        if label == 'deleted_story':
            story.deleted = True
            story.save()
        issues[label] = issue
    return {'hero': names['hero'].character,
            'relative': names['relative'].character,
            'universes': universes, 'story_arc': story_arc,
            'issues': issues}


def _kin_page(client, kin, kin_list):
    """
    Return the text and the SQL of the queries of the issue list of
    KIN_LISTS named kin_list, and the issues the list must show.
    """
    url_name, arguments, labels = KIN_LISTS[kin_list]
    content, sqls = _page(client, reverse(url_name, kwargs=arguments(kin)))
    return content, sqls, {kin['issues'][label].id for label in labels}


@pytest.mark.parametrize('kin_list', KIN_LISTS)
def test_character_issue_lists_show_their_issues(client, kin, kin_list):
    """
    Each issue list of a character shows its issues and their number:
    with the relative for the layers down and up, only the appearances
    with the origin universe or in the sequences of the story universe
    asked for, only the sequences of the story arc; never a deleted
    appearance, a deleted sequence or another character.
    """
    content, _, expected = _kin_page(client, kin, kin_list)

    assert set(_shown_ids(content)) == expected
    assert ' of %d issue%s' % (len(expected),
                               '' if len(expected) == 1 else 's') in content


@pytest.mark.parametrize('kin_list', KIN_LISTS)
def test_character_issue_lists_read_the_appearances_once(client, kin,
                                                         kin_list):
    """
    Each issue list of a character reads the appearances in one query,
    and no query of the issues joins the appearances or de-duplicates
    the rows of the issues: the issues are read by their ids.
    """
    content, sqls, expected = _kin_page(client, kin, kin_list)

    assert set(_shown_ids(content)) == expected
    appearances = [sql for sql in sqls if '`gcd_story_character`' in sql]
    assert len(appearances) == 1, appearances
    for sql in sqls:
        if 'FROM `gcd_issue`' in sql:
            assert '`gcd_story_character`' not in sql, sql
            assert not sql.startswith('SELECT DISTINCT'), sql


# the issues of the listed catalog: each sequence as its story type, what
# it has, and True when it is deleted; what it has is the strip (feature
# of type 1), the letters (feature of type 2), the letters as the whole
# feature text (text) or inside a longer feature text (text_inside), a
# credit of the creator by its official name or its second name with the
# credit type and True when the credit is deleted, or None
LISTED_ISSUES = {
    'strip_twice': [('comic story', 'strip', False),
                    ('comic story', 'strip', False)],
    'strip_in_ad': [('ad', 'strip', False)],
    'strip_in_ad_beside_comic': [('ad', 'strip', False),
                                 ('comic story', None, False)],
    'strip_deleted': [('comic story', 'strip', True)],
    'letters_in_ad_beside_comic': [('ad', 'letters', False),
                                   ('comic story', None, False)],
    'letters_deleted': [('comic story', 'letters', True)],
    'text': [('comic story', 'text', False)],
    'text_deleted_issue': [('comic story', 'text', False)],
    'second_name': [('comic story', ('second', 1, False), False)],
    'credit_type_six': [('comic story', ('official', 6, False), False)],
    'credit_deleted': [('comic story', ('official', 1, True), False)],
    'credits_split': [('comic story', ('official', 1, True), False)],
    'not_core': [('ad', ('official', 1, False), False)],
    'away': [('comic story', ('official', 1, False), False)],
    'text_inside': [('comic story', 'text_inside', False)],
    'text_in_ad_beside_comic': [('ad', 'text', False),
                                ('comic story', None, False)],
}
# the issue lists of the listed catalog: the URL name, the arguments of
# the URL from the catalog, the query and the issues of the list
LISTED_LISTS = {
    'feature': (
        'feature_issues', lambda listed: {'feature_id': listed['strip'].id},
        {}, ['strip_twice']),
    'feature_ad': (
        'feature_issues', lambda listed: {'feature_id': listed['strip'].id},
        {'story_type': STORY_TYPES['ad']},
        ['strip_in_ad', 'strip_in_ad_beside_comic']),
    'feature_other_type': (
        'feature_issues',
        lambda listed: {'feature_id': listed['letters'].id},
        {}, ['letters_in_ad_beside_comic']),
    'feature_to_migrate': (
        'feature_issues_to_migrate',
        lambda listed: {'feature_id': listed['letters'].id},
        {}, ['text', 'text_inside', 'text_in_ad_beside_comic']),
    'feature_to_migrate_ad': (
        'feature_issues_to_migrate',
        lambda listed: {'feature_id': listed['letters'].id},
        {'story_type': STORY_TYPES['ad']}, ['text_in_ad_beside_comic']),
    'creator': (
        'creator_issues',
        lambda listed: {'creator_id': listed['creator'].id},
        {}, ['second_name', 'away']),
    'creator_ad': (
        'creator_issues',
        lambda listed: {'creator_id': listed['creator'].id},
        {'story_type': STORY_TYPES['ad']}, ['not_core']),
    'creator_country': (
        'checklist_by_id',
        lambda listed: {'creator_id': listed['creator'].id,
                        'country': 'qh'},
        {}, ['second_name']),
    'creator_language': (
        'checklist_by_id',
        lambda listed: {'creator_id': listed['creator'].id,
                        'language': 'qv'},
        {}, ['away']),
    'co_creator': (
        'co_creator_creator_issues',
        lambda listed: {'creator_id': listed['creator'].id,
                        'co_creator_id': listed['co_creator'].id},
        {}, ['second_name']),
    'creator_series': (
        'creator_series_issues',
        lambda listed: {
          'creator_id': listed['creator'].id,
          'series_id': listed['issues']['second_name'].series_id},
        {}, ['second_name']),
    'creator_publisher': (
        'publisher_creator_issues',
        lambda listed: {
          'creator_id': listed['creator'].id,
          'publisher_id': listed['issues']['away'].series.publisher_id},
        {}, ['away']),
}


def _listed_creator(name, script):
    """Return a new creator with its official name."""
    creator = Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(name=name, creator=creator,
                                     in_script=script, is_official_name=True)
    return creator


@pytest.fixture
def listed(db):
    """
    Return the strip, the letters, the creator, its co-creator, a
    creator without credits and the issues of LISTED_ISSUES by name.

    The strip is a feature of type 1, the letters a feature of type 2,
    each with its name; the creator has its official name and a second
    name. The issue away is in a series of another country and language,
    the others in one series; the issue text_deleted_issue is deleted.
    In credits_split one more credit of the creator is active, but of
    credit type 6; the co-creator has a script credit in second_name.
    The feature text of text is the name of the letters; that of
    text_inside has the name inside a longer text.
    """
    series = {}
    for key, code in [('home', 'qh'), ('away', 'qv')]:
        language = Language.objects.create(code=code,
                                           name='Language %s' % key)
        country = Country.objects.create(code=code, name='Country %s' % key)
        publisher = Publisher.objects.create(
            name='Publisher %s' % key, country=country, year_began=1950)
        series[key] = Series.objects.create(
            name='Series %s' % key, sort_name='Series %s' % key,
            year_began=1950, country=country, language=language,
            publisher=publisher, is_comics_publication=True,
            has_gallery=False, publication_dates='1950')
    features, feature_names = {}, {}
    for key, name in [('strip', 'Listed Strip'),
                      ('letters', 'Listed Letters')]:
        feature_type = 1 if key == 'strip' else 2
        features[key] = Feature.objects.create(
            name=name, sort_name=name, genre='',
            language=series['home'].language, notes='',
            feature_type=FeatureType.objects.get_or_create(
                id=feature_type,
                defaults={'name': 'type %d' % feature_type})[0])
        feature_names[key] = FeatureNameDetail.objects.create(
            feature=features[key], name=name, sort_name=name,
            is_official_name=True)
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn',
                                      'number': Script.LATIN_PK,
                                      'name': 'Latin'})[0]
    creator = _listed_creator('Listed Creator', script)
    names = {'official': creator.creator_names.get(),
             'second': CreatorNameDetail.objects.create(
               name='Listed Second Name', creator=creator,
               in_script=script, is_official_name=False)}
    co_creator = _listed_creator('Listed Co-Creator', script)
    idle = _listed_creator('Listed Idle Creator', script)
    credit_types = {}
    for credit_type in [1, 6]:
        credit_types[credit_type] = CreditType.objects.get_or_create(
            id=credit_type, defaults={'name': 'type %d' % credit_type,
                                      'sort_code': credit_type})[0]
    letters = features['letters'].name
    texts = {'text': letters, 'text_inside': 'Back Page: %s, Page 2' % letters}
    issues = {}
    for number, (label, sequences) in enumerate(LISTED_ISSUES.items()):
        issue = Issue.objects.create(
            number=str(number + 1),
            series=series['away' if label == 'away' else 'home'],
            sort_code=number, key_date='1960-01-00', publication_date='1960',
            deleted=label == 'text_deleted_issue')
        for story_type, what, deleted in sequences:
            story = _story(
                issue, story_type, feature_name=feature_names.get(what),
                feature=texts.get(what, ''))
            if isinstance(what, tuple):
                name, credit_type, credit_deleted = what
                StoryCredit.objects.create(
                    creator=names[name], story=story,
                    credit_type=credit_types[credit_type],
                    deleted=credit_deleted)
            if label == 'credits_split':
                StoryCredit.objects.create(
                    creator=names['official'], story=story,
                    credit_type=credit_types[6])
            if label == 'second_name':
                StoryCredit.objects.create(
                    creator=co_creator.creator_names.get(), story=story,
                    credit_type=credit_types[1])
            if deleted:
                story.deleted = True
                story.save()
        issues[label] = issue
    return {'strip': features['strip'], 'letters': features['letters'],
            'creator': creator, 'co_creator': co_creator, 'idle': idle,
            'issues': issues}


def _listed_page(client, listed, listed_list):
    """
    Return the text, the SQL of the queries and the filter form of the
    issue list of LISTED_LISTS named listed_list, and the issues the
    list must show.
    """
    url_name, arguments, params, labels = LISTED_LISTS[listed_list]
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse(url_name, kwargs=arguments(listed)),
                              params)
    assert response.status_code == 200
    return (response.content.decode(), [query['sql'] for query in queries],
            response.context['filter_form'],
            {listed['issues'][label].id for label in labels})


@pytest.mark.parametrize('listed_list', LISTED_LISTS)
def test_feature_and_creator_issue_lists_show_their_issues(client, listed,
                                                           listed_list):
    """
    Each issue list of a feature or a creator shows its issues once and
    their number. A feature of type 1 lists an issue for a sequence of
    the feature of the chosen story types, by default the core types,
    and of no other type: a sequence of another type without the
    feature does not count; a feature of another type lists an issue
    with the feature in any sequence and a sequence of these types in
    the same issue. The list of the feature text to migrate has the
    issues whose feature text contains the name of the feature, also
    inside a longer text, and leaves out a deleted issue; the feature
    text may be in any sequence, with a sequence of the chosen types in
    the same issue: a text in an ad beside a comic story lists its
    issue with the core types and with the ads. A creator list
    has the issues of an active credit of the creator, by any of its
    names, of a credit type under 6, in a
    sequence of these types: a deleted credit and an active credit of
    type 6 of the same sequence give no issue together. The country and
    the language of the address keep only their issues, and so do the
    series and the publisher; the list of a creator with a co-creator
    shows the issue of their shared sequence.
    A deleted sequence never lists its issue.
    """
    content, _, _, expected = _listed_page(client, listed, listed_list)

    assert set(_shown_ids(content)) == expected
    assert len(_shown_ids(content)) == len(expected)
    assert ' of %d issue%s' % (len(expected),
                               '' if len(expected) == 1 else 's') in content


@pytest.mark.parametrize('listed_list', [
    'creator', 'creator_country', 'creator_language', 'creator_series',
    'creator_publisher'])
def test_creator_issue_lists_need_an_active_credit_of_the_creator(
        client, listed, listed_list):
    """
    A creator list counts a credit only when this credit is of the
    creator, active and of a credit type under 6. In one sequence of a
    new issue in each series, the creator has a deleted script credit
    and the co-creator an active script credit: the creator lists, also
    in a country, a language, a series or for a publisher, do not show
    these issues.
    """
    credit_type = CreditType.objects.get(id=1)
    official = listed['creator'].creator_names.get(is_official_name=True)
    for number, label in enumerate(['second_name', 'away']):
        issue = Issue.objects.create(
            number=str(90 + number),
            series=listed['issues'][label].series, sort_code=90 + number,
            key_date='1960-01-00', publication_date='1960')
        story = _story(issue, 'comic story')
        StoryCredit.objects.create(creator=official, story=story,
                                   credit_type=credit_type, deleted=True)
        StoryCredit.objects.create(
            creator=listed['co_creator'].creator_names.get(), story=story,
            credit_type=credit_type)

    content, _, _, expected = _listed_page(client, listed, listed_list)

    assert set(_shown_ids(content)) == expected


@pytest.mark.parametrize('creator, choices', [('creator', True),
                                              ('idle', False)])
def test_issue_list_choices_only_with_issues(client, listed, creator,
                                             choices):
    """
    The filter of the issue list of a creator offers the Country and
    Publisher choices when the list has issues, and leaves them out
    when it has none.
    """
    response = client.get(reverse('creator_issues', kwargs={
      'creator_id': listed[creator].id}))

    assert response.status_code == 200
    fields = response.context['filter_form'].fields
    assert ('country' in fields) is choices
    assert ('publisher' in fields) is choices
    assert bool(_shown_ids(response.content.decode())) is choices


# the two sides of the limit of the sequences of a publisher, as the
# value to add to the count of its sequences for PUBLISHER_SEQUENCES_LIMIT
LIMIT_SIDES = [('at_limit', 0), ('above_limit', -1)]


def _widest_id_list(sqls):
    """
    Return the ids of the widest list of issue ids that the queries of a
    page give, as a set: the issues that the query of the sequences gave
    to the queries of the issues.
    """
    return max(({int(issue_id) for issue_id in ids.split(',')}
                for sql in sqls for ids in ID_LIST.findall(sql)), key=len)


@pytest.mark.parametrize('side, offset', LIMIT_SIDES)
def test_creator_publisher_issue_list_on_both_sides_of_the_limit(
        client, listed, monkeypatch, side, offset):
    """
    The issue list of a creator for one publisher shows the same issues
    in the same order, and their number, when the publisher has at most
    PUBLISHER_SEQUENCES_LIMIT sequences and when it has more. A second
    issue of the series of the publisher and an issue of another
    publisher of the same country and language have a credit of the
    creator; the issue of the other publisher sorts between the two.
    The page counts the sequences of the publisher in one query without
    a sort, and reads the sequences of the creator in one more query.
    At the limit the sequences are only those of the publisher, so the
    queries of the issues get only its issues. Above it they are all the
    sequences of the creator, and the queries of the issues ask the
    publisher. No query of the issues joins the sequences or
    de-duplicates the rows of the issues.
    """
    away = listed['issues']['away']
    publisher = away.series.publisher
    later = Issue.objects.create(
        number='90', series=away.series, sort_code=90,
        key_date='1961-01-00', publication_date='1961')
    elsewhere = Issue.objects.create(
        number='91', sort_code=91, key_date='1960-06-00',
        publication_date='1960', series=Series.objects.create(
          name='Series Elsewhere', sort_name='Series Elsewhere',
          year_began=1950, country=away.series.country,
          language=away.series.language, is_comics_publication=True,
          has_gallery=False, publication_dates='1950',
          publisher=Publisher.objects.create(
            name='Publisher Elsewhere', country=publisher.country,
            year_began=1950)))
    official = listed['creator'].creator_names.get(is_official_name=True)
    for issue in [later, elsewhere]:
        StoryCredit.objects.create(creator=official,
                                   story=_story(issue, 'comic story'),
                                   credit_type=CreditType.objects.get(id=1))
    counted = Story.objects.filter(issue__series__publisher=publisher).count()
    monkeypatch.setattr(details, 'PUBLISHER_SEQUENCES_LIMIT',
                        counted + offset, raising=False)

    content, sqls, _, _ = _listed_page(client, listed, 'creator_publisher')

    assert _shown_ids(content) == [away.id, later.id]
    assert ' of 2 issues' in content
    sequences = [sql for sql in sqls if '`gcd_story`' in sql]
    assert len(sequences) == 2, sequences
    counts = [sql for sql in sequences if '`gcd_story_credit`' not in sql]
    assert len(counts) == 1, sequences
    assert 'ORDER BY' not in counts[0], counts[0]
    for sql in sqls:
        if 'FROM `gcd_issue`' in sql:
            assert '`gcd_story`' not in sql, sql
            assert not sql.startswith('SELECT DISTINCT'), sql
    if side == 'at_limit':
        assert _widest_id_list(sqls) == {away.id, later.id}
    else:
        creator_labels = LISTED_LISTS['creator'][3]
        assert _widest_id_list(sqls) == {
            listed['issues'][label].id for label in creator_labels} | {
            later.id, elsewhere.id}


@pytest.mark.parametrize('listed_list', [
    'feature', 'feature_other_type', 'feature_to_migrate', 'creator',
    'creator_country', 'creator_language', 'creator_series', 'co_creator'])
def test_feature_and_creator_issue_lists_read_the_sequences_once(
        client, listed, listed_list):
    """
    The issue lists of a feature, also of another type or of the feature
    text to migrate, and of a creator, also in a country, a language or
    a series and with a co-creator, read the sequences in one query; no
    query of the issues joins the sequences or de-duplicates the rows of
    the issues: the issues are read by their ids.
    """
    content, sqls, _, expected = _listed_page(client, listed, listed_list)

    assert set(_shown_ids(content)) == expected
    sequences = [sql for sql in sqls if '`gcd_story`' in sql]
    assert len(sequences) == 1, sequences
    for sql in sqls:
        if 'FROM `gcd_issue`' in sql:
            assert '`gcd_story`' not in sql, sql
            assert not sql.startswith('SELECT DISTINCT'), sql


@pytest.mark.parametrize('page', ['feature', 'character'])
def test_issue_list_asks_no_separate_exists(client, listed, kin, page):
    """
    The issue list of a feature and of a character run no query that
    only asks if the list has an issue: the count of the filter already
    says it.
    """
    if page == 'feature':
        content, sqls, _, expected = _listed_page(client, listed, 'feature')
    else:
        content, sqls, expected = _kin_page(client, kin, 'character')

    assert set(_shown_ids(content)) == expected
    for sql in sqls:
        assert not re.match(r'SELECT (DISTINCT )?1 AS ', sql), sql


# the issue lists of the names of the strip of the listed catalog: the
# name, the query and the issues of the list; again is the issue whose
# one comic sequence has only the other name of the strip
FEATURE_NAME_LISTS = {
    'official': ('official', {}, ['strip_twice']),
    'official_ad': ('official', {'story_type': STORY_TYPES['ad']},
                    ['strip_in_ad', 'strip_in_ad_beside_comic']),
    'other': ('other', {}, ['again']),
}


def _strip_names(listed):
    """
    Return the official name of the strip and a new other name of it;
    a new issue again in the series of the listed catalog has one comic
    sequence with only the other name, and joins the issues of listed.
    """
    other = FeatureNameDetail.objects.create(
        feature=listed['strip'], name='Listed Strip Again',
        sort_name='Listed Strip Again', is_official_name=False)
    issue = Issue.objects.create(
        number='80', series=listed['issues']['strip_twice'].series,
        sort_code=80, key_date='1960-01-00', publication_date='1960')
    _story(issue, 'comic story', feature_name=other)
    listed['issues']['again'] = issue
    return {'official': FeatureNameDetail.objects.get(
              feature=listed['strip'], is_official_name=True),
            'other': other}


def _feature_name_page(client, name, params=None):
    """
    Return the text, the SQL of the queries and the filter form of the
    issue list of the feature name.
    """
    with CaptureQueriesContext(connection) as queries:
        response = client.get(
          reverse('feature_name_issues',
                  kwargs={'feature_name_id': name.id}), params or {})
    assert response.status_code == 200
    return (response.content.decode(), [query['sql'] for query in queries],
            response.context['filter_form'])


@pytest.mark.parametrize('name_list', FEATURE_NAME_LISTS)
def test_feature_name_issue_list_shows_its_issues(client, listed,
                                                  name_list):
    """
    The issue list of a name of a feature of type 1 shows once each
    issue with the name in a sequence of the chosen story types, by
    default the core types, and their number: the name in two comic
    sequences lists its issue once; the name only in an ad lists its
    issue only with the ad story type, also beside a comic sequence
    without the name; the name only in a deleted sequence never lists
    its issue; an issue with only another name of the feature is on the
    list of that name, not on this one. The filter has no Language
    choice and the list has no switch to a grid of covers.
    """
    names = _strip_names(listed)
    name, params, labels = FEATURE_NAME_LISTS[name_list]
    expected = {listed['issues'][label].id for label in labels}

    content, _, filter_form = _feature_name_page(client, names[name],
                                                 params)

    assert set(_shown_ids(content)) == expected
    assert len(_shown_ids(content)) == len(expected)
    assert ' of %d issue%s' % (len(expected),
                               '' if len(expected) == 1 else 's') in content
    assert 'language' not in filter_form.fields
    assert 'Show as a grid' not in content


def test_feature_name_issue_list_reads_the_sequences_once(client, listed):
    """
    The issue list of a feature name reads the sequences in one query;
    no query of the issues joins the sequences or de-duplicates the rows
    of the issues: the issues are read by their ids, and what their rows
    show is read for all the rows of the page at once, so two more
    issues add no query.
    """
    official = _strip_names(listed)['official']

    content, sqls, _ = _feature_name_page(client, official)

    assert set(_shown_ids(content)) == {listed['issues']['strip_twice'].id}
    sequences = [sql for sql in sqls if '`gcd_story`' in sql]
    assert len(sequences) == 1, sequences
    for sql in sqls:
        if 'FROM `gcd_issue`' in sql:
            assert '`gcd_story`' not in sql, sql
            assert not sql.startswith('SELECT DISTINCT'), sql

    for number in [91, 92]:
        issue = Issue.objects.create(
            number=str(number),
            series=listed['issues']['strip_twice'].series,
            sort_code=number, key_date='1960-01-00', publication_date='1960')
        _story(issue, 'comic story', feature_name=official)
    more_content, more_sqls, _ = _feature_name_page(client, official)

    assert len(_shown_ids(more_content)) == 3
    assert len(more_sqls) == len(sqls)


def test_feature_name_issue_list_sorts_ids_and_counts_with_the_filter(
        client, listed):
    """
    The issue list of a feature name runs no separate count query of its
    issues, as the filter counts them for its choices; the query that
    sorts the issues of the page does not read the notes of the issues,
    and the shown issues are then read with all their columns once, by
    their ids.
    """
    official = _strip_names(listed)['official']
    for number in [91, 92]:
        issue = Issue.objects.create(
            number=str(number),
            series=listed['issues']['strip_twice'].series,
            sort_code=number, key_date='1960-01-00', publication_date='1960')
        _story(issue, 'comic story', feature_name=official)

    content, sqls, _ = _feature_name_page(client, official)

    shown = set(_shown_ids(content))
    assert len(shown) == 3
    assert ' of 3 issues' in content
    counts = [sql for sql in sqls if sql.startswith('SELECT COUNT(*)')
              and '`gcd_issue`' in sql]
    assert counts == []
    assert '`gcd_issue`.`notes`' not in _ordered_page_query(sqls)
    row_queries = []
    for sql in sqls:
        if 'FROM `gcd_issue`' not in sql or '`gcd_story`' in sql \
                or '`gcd_issue`.`notes`' not in sql:
            continue
        for id_list in ID_LIST.findall(sql):
            if shown <= {int(item) for item in id_list.split(',')}:
                row_queries.append(sql)
    assert len(row_queries) == 1, sqls


# the texts above the issue list of a feature name: the first under a
# feature of type 1, the second under a feature of another type
CORE_TYPES_TEXT = 'Results for stories, covers, and cartoons are shown.'
FEATURE_TEXT = 'Text features are currently being migrated to links.'
# the issues of a named feature: each sequence as its story type, or
# 'type' for the sequence type of the feature, the name of the feature
# it has (official, additional or None), and True when it is deleted
NAMED_ISSUES = {
    'beside_comic': [('comic story', None, False),
                     ('type', 'official', False)],
    'additional': [('comic story', None, False),
                   ('type', 'additional', False)],
    'only_type': [('type', 'official', False)],
    'deleted': [('comic story', None, False), ('type', 'official', True)],
}


def _named_feature(feature_type, story_type):
    """
    Return a feature of the feature type with its official and its
    additional name, and the issues of NAMED_ISSUES by name, all in one
    series; their sequences of 'type' are of the story type.
    """
    language = Language.objects.create(code='qn', name='Language Named')
    country = Country.objects.create(code='qn', name='Country Named')
    publisher = Publisher.objects.create(
        name='Publisher Named', country=country, year_began=1950)
    series = Series.objects.create(
        name='Series Named', sort_name='Series Named', year_began=1950,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    feature = Feature.objects.create(
        name='Named Feature', sort_name='Named Feature', genre='',
        language=language, notes='',
        feature_type=FeatureType.objects.get_or_create(
            id=feature_type, defaults={'name': 'type %d' % feature_type})[0])
    names = {}
    for key, name in [('official', 'Named Feature'),
                      ('additional', 'Named Feature Also')]:
        names[key] = FeatureNameDetail.objects.create(
            feature=feature, name=name, sort_name=name,
            is_official_name=key == 'official')
    issues = {}
    for number, (label, sequences) in enumerate(NAMED_ISSUES.items()):
        issue = Issue.objects.create(
            number=str(number + 1), series=series, sort_code=number,
            key_date='1970-01-00', publication_date='1970')
        for sequence_type, name, deleted in sequences:
            story = _story(
                issue, story_type if sequence_type == 'type'
                else sequence_type, feature_name=names.get(name))
            if deleted:
                story.deleted = True
                story.save()
        issues[label] = issue
    return {'feature': feature, 'names': names, 'issues': issues}


def test_feature_name_issue_list_of_letters_with_the_letters_page_type(
        client, db):
    """
    The issue list of a name of a letter column (feature type 2), with
    the letters page story type chosen, shows each issue with the name
    in a letters page that is not deleted.
    """
    named = _named_feature(2, 'letters_page')

    content, _, _ = _feature_name_page(
        client, named['names']['official'],
        {'story_type': STORY_TYPES['letters_page']})

    assert set(_shown_ids(content)) == {
        named['issues'][label].id for label in ['beside_comic', 'only_type']}


def test_feature_name_issue_list_of_a_strip_has_the_core_types_text(
        client, listed):
    """
    The issue list of a name of a feature of type 1 says that it shows
    the results for stories, covers and cartoons.
    """
    official = _strip_names(listed)['official']

    content, _, _ = _feature_name_page(client, official)

    assert CORE_TYPES_TEXT in content
    assert FEATURE_TEXT not in content


# the feature types other than 1 and, for each, a sequence type that the
# sequence form allows for it: letter column on a letters page, ad on an
# ad, in-house column on an in-house column
OTHER_FEATURE_TYPES = [(2, 'letters_page'), (3, 'ad'),
                       (4, 'in-house column')]


@pytest.mark.parametrize('feature_type, story_type', OTHER_FEATURE_TYPES)
def test_feature_name_list_of_other_feature_types_shows_its_issues(
        client, db, feature_type, story_type):
    """
    The issue list of a name of a letter column, an ad or an in-house
    column shows each issue with the name in a sequence that is not
    deleted, when the issue has a sequence of the chosen story types,
    by default the core types: as on the issue list of the feature, the
    story types are asked of any sequence of the issue, not of the
    sequence of the name. An issue with only the sequence of the name,
    or with the name only in a deleted sequence, is not listed; an issue
    with only the additional name is on the list of that name. The issue
    list of the feature shows the issues of both names.
    """
    named = _named_feature(feature_type, story_type)
    issues = named['issues']

    content, _, _ = _feature_name_page(client, named['names']['official'])

    assert _shown_ids(content) == [issues['beside_comic'].id]
    assert ' of 1 issue' in content

    content, _, _ = _feature_name_page(client, named['names']['additional'])

    assert _shown_ids(content) == [issues['additional'].id]

    content, _ = _page(client, reverse(
        'feature_issues', kwargs={'feature_id': named['feature'].id}))

    assert set(_shown_ids(content)) == {issues['beside_comic'].id,
                                        issues['additional'].id}


@pytest.mark.parametrize('feature_type, story_type', OTHER_FEATURE_TYPES)
def test_feature_name_list_of_other_feature_types_has_the_feature_disclaimer(
        client, db, feature_type, story_type):
    """
    The issue list of a name of a letter column, an ad or an in-house
    column does not say that it shows stories, covers and cartoons, as
    it lists the issues of letters pages, ads or in-house columns; as
    the issue list of the feature, it says that the text features are
    being migrated to links.
    """
    named = _named_feature(feature_type, story_type)

    content, _, _ = _feature_name_page(client, named['names']['official'])

    assert CORE_TYPES_TEXT not in content
    assert FEATURE_TEXT in content


@pytest.mark.parametrize('feature_type, story_type', OTHER_FEATURE_TYPES)
def test_feature_name_list_of_other_feature_types_reads_the_sequences_once(
        client, db, feature_type, story_type):
    """
    The issue list of a name of a letter column, an ad or an in-house
    column reads the sequences in one query; no query of the issues
    joins the sequences or de-duplicates the rows of the issues, and two
    more issues add no query.
    """
    named = _named_feature(feature_type, story_type)
    official = named['names']['official']

    content, sqls, _ = _feature_name_page(client, official)

    assert _shown_ids(content) == [named['issues']['beside_comic'].id]
    sequences = [sql for sql in sqls if '`gcd_story`' in sql]
    assert len(sequences) == 1, sequences
    for sql in sqls:
        if 'FROM `gcd_issue`' in sql:
            assert '`gcd_story`' not in sql, sql
            assert not sql.startswith('SELECT DISTINCT'), sql

    for number in [91, 92]:
        issue = Issue.objects.create(
            number=str(number),
            series=named['issues']['beside_comic'].series,
            sort_code=number, key_date='1970-01-00', publication_date='1970')
        _story(issue, 'comic story')
        _story(issue, story_type, feature_name=official)
    more_content, more_sqls, _ = _feature_name_page(client, official)

    assert len(_shown_ids(more_content)) == 3
    assert len(more_sqls) == len(sqls)


# the issues of the credited catalog: each sequence as its story type,
# the subjects it has (c the character, g the group, f the feature, a
# the story arc, u the universe as origin of the character and of the
# group), the credit of the creator in it (its official or second name,
# the credit type and True when the credit is deleted) or None, and what
# is deleted in it: the sequence, the appearances or nothing
CREDITED_ISSUES = {
    'twice': [('comic story', 'cgfa', ('official', 2, False), ''),
              ('comic story', 'cgfa', None, '')],
    'second_name': [('comic story', 'cgfa', ('second', 2, False), '')],
    'editor_only': [('comic story', 'cgfa', ('official', 6, False), '')],
    'editor_beside_pencils': [
        ('comic story', 'cgfa', ('official', 6, False), ''),
        ('comic story', '', ('official', 2, False), '')],
    'credit_deleted': [('comic story', 'cgfa', ('official', 2, True), '')],
    'deleted_beside_pencils': [
        ('comic story', 'cgfa', ('official', 2, True), ''),
        ('comic story', '', ('official', 2, False), '')],
    'credit_beside': [('comic story', 'cgfa', None, ''),
                      ('comic story', '', ('official', 2, False), '')],
    'appearance_deleted': [
        ('comic story', 'cg', ('official', 2, False), 'appearances')],
    'story_deleted': [('comic story', 'fa', ('official', 2, False),
                       'story')],
    'in_ad': [('ad', 'cgfa', ('official', 2, False), '')],
    'universe': [('comic story', 'cgu', ('official', 2, False), '')],
}
# the issues each subject lists for the creator by default
CREDITED_APPEARANCES = ['twice', 'second_name', 'universe']
CREDITED_SEQUENCES = ['twice', 'second_name']
# the issue lists of a creator with a subject: the URL name, the
# arguments of the URL from the catalog with the creator given, the
# query and the issues of the list
CREDITED_LISTS = {
    'creator_character': (
        'creator_character_issues',
        lambda credited, creator: {'creator_id': creator.id,
                                   'character_id': credited['character'].id},
        {}, CREDITED_APPEARANCES),
    'character_creator': (
        'character_creator_issues',
        lambda credited, creator: {'creator_id': creator.id,
                                   'character_id': credited['character'].id},
        {}, CREDITED_APPEARANCES),
    'creator_character_ad': (
        'creator_character_issues',
        lambda credited, creator: {'creator_id': creator.id,
                                   'character_id': credited['character'].id},
        {'story_type': STORY_TYPES['ad']}, ['in_ad']),
    'character_universe_creator': (
        'character_origin_universe_creator_issues',
        lambda credited, creator: {
          'creator_id': creator.id, 'character_id': credited['character'].id,
          'universe_id': str(credited['universe'].id)},
        {}, ['universe']),
    'creator_group': (
        'group_creator_issues',
        lambda credited, creator: {'creator_id': creator.id,
                                   'group_id': credited['group'].id},
        {}, CREDITED_APPEARANCES),
    'group_universe_creator': (
        'group_origin_universe_creator_issues',
        lambda credited, creator: {
          'creator_id': creator.id, 'group_id': credited['group'].id,
          'universe_id': str(credited['universe'].id)},
        {}, ['universe']),
    'creator_feature': (
        'creator_feature_issues',
        lambda credited, creator: {'creator_id': creator.id,
                                   'feature_id': credited['feature'].id},
        {}, CREDITED_SEQUENCES),
    'feature_creator': (
        'feature_creator_issues',
        lambda credited, creator: {'creator_id': creator.id,
                                   'feature_id': credited['feature'].id},
        {}, CREDITED_SEQUENCES),
    'creator_feature_ad': (
        'creator_feature_issues',
        lambda credited, creator: {'creator_id': creator.id,
                                   'feature_id': credited['feature'].id},
        {'story_type': STORY_TYPES['ad']}, ['in_ad']),
    'story_arc_creator': (
        'story_arc_creator_issues',
        lambda credited, creator: {
          'creator_id': creator.id,
          'story_arc_id': credited['story_arc'].id},
        {}, CREDITED_SEQUENCES),
    'story_arc_creator_ad': (
        'story_arc_creator_issues',
        lambda credited, creator: {
          'creator_id': creator.id,
          'story_arc_id': credited['story_arc'].id},
        {'story_type': STORY_TYPES['ad']}, ['in_ad']),
}


def _credited_sequence(issue, story_type, subjects, credit, deleted,
                       credited):
    """
    Create a sequence of the issue as an entry of CREDITED_ISSUES: of
    the story type, with the subjects, the credit and the deleted part
    given; credited is the catalog without its issues.
    """
    story = _story(issue, story_type)
    if 'c' in subjects:
        StoryCharacter.objects.create(
            story=story, character=credited['character_name'],
            universe=credited['universe'] if 'u' in subjects else None,
            deleted=deleted == 'appearances')
    if 'g' in subjects:
        StoryGroup.objects.create(
            story=story, group_name=credited['group_name'],
            universe=credited['universe'] if 'u' in subjects else None,
            deleted=deleted == 'appearances')
    if 'f' in subjects:
        story.feature_name.add(credited['feature_name'])
    if 'a' in subjects:
        story.story_arc.add(credited['story_arc'])
    if credit:
        name, credit_type, credit_deleted = credit
        StoryCredit.objects.create(
            creator=credited['names'][name], story=story,
            credit_type=credited['credit_types'][credit_type],
            deleted=credit_deleted)
    if deleted == 'story':
        story.deleted = True
        story.save()
    return story


def _credited_issue(credited, label, number, sequences):
    """
    Return a new issue of the series of the credited catalog with the
    sequences, entries of CREDITED_ISSUES, and add it under the label.
    """
    issue = Issue.objects.create(
        number=str(number), series=credited['series'], sort_code=number,
        key_date='1960-01-00', publication_date='1960')
    for sequence in sequences:
        _credited_sequence(issue, *sequence, credited)
    credited['issues'][label] = issue
    return issue


@pytest.fixture
def credited(db):
    """
    Return a creator with two names, a creator without credits, a
    character, a group, a feature of type 1, a story arc, a universe and
    the issues of CREDITED_ISSUES by name, all in one series.
    """
    language = Language.objects.create(code='qc', name='Language Credited')
    country = Country.objects.create(code='qc', name='Country Credited')
    publisher = Publisher.objects.create(name='Publisher Credited',
                                         country=country, year_began=1950)
    series = Series.objects.create(
        name='Series Credited', sort_name='Series Credited', year_began=1950,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    character = Character.objects.create(
        name='Credited Hero', sort_name='Credited Hero', language=language)
    group = Group.objects.create(name='Credited Team',
                                 sort_name='Credited Team', language=language)
    feature = Feature.objects.create(
        name='Credited Strip', sort_name='Credited Strip', genre='',
        language=language, notes='',
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'type 1'})[0])
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn',
                                      'number': Script.LATIN_PK,
                                      'name': 'Latin'})[0]
    creator = _listed_creator('Credited Creator', script)
    credited = {
        'series': series, 'character': character, 'group': group,
        'feature': feature, 'creator': creator,
        'idle': _listed_creator('Credited Idle Creator', script),
        'character_name': CharacterNameDetail.objects.create(
          name=character.name, sort_name=character.name,
          character=character),
        'group_name': GroupNameDetail.objects.create(
          name=group.name, sort_name=group.name, group=group),
        'feature_name': FeatureNameDetail.objects.create(
          feature=feature, name=feature.name, sort_name=feature.name,
          is_official_name=True),
        'story_arc': StoryArc.objects.create(
          name='Credited Arc', sort_name='Credited Arc', language=language),
        'universe': Universe.objects.create(
          multiverse='', name='Universe Credited', designation='',
          description='', notes=''),
        'names': {'official': creator.creator_names.get(),
                  'second': CreatorNameDetail.objects.create(
                    name='Credited Second Name', creator=creator,
                    in_script=script, is_official_name=False)},
        'credit_types': {
          credit_type: CreditType.objects.get_or_create(
            id=credit_type, defaults={'name': 'type %d' % credit_type,
                                      'sort_code': credit_type})[0]
          for credit_type in [2, 6]},
        'issues': {}}
    for number, (label, sequences) in enumerate(CREDITED_ISSUES.items()):
        _credited_issue(credited, label, number + 1, sequences)
    return credited


def _credited_page(client, credited, credited_list, creator='creator'):
    """
    Return the text, the SQL of the queries and the filter form of the
    issue list of CREDITED_LISTS named credited_list for the creator of
    the catalog named creator, and the issues the list must show.
    """
    url_name, arguments, params, labels = CREDITED_LISTS[credited_list]
    url = reverse(url_name, kwargs=arguments(credited, credited[creator]))
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, params)
    assert response.status_code == 200
    return (response.content.decode(), [query['sql'] for query in queries],
            response.context['filter_form'],
            {credited['issues'][label].id for label in labels})


@pytest.mark.parametrize('credited_list', CREDITED_LISTS)
def test_creator_subject_issue_lists_show_their_issues(client, credited,
                                                       credited_list):
    """
    Each issue list of a creator with a character, a group, a feature or
    a story arc, from either side and with an origin universe, shows its
    issues once and their number. The subject must be in an active
    sequence of the chosen story types, by default the core types, with
    an active credit of the creator, by any of its names, of a credit
    type under 6 in the same sequence; a deleted appearance does not
    count.
    """
    content, _, _, expected = _credited_page(client, credited, credited_list)

    assert set(_shown_ids(content)) == expected
    assert len(_shown_ids(content)) == len(expected)
    assert ' of %d issue%s' % (len(expected),
                               '' if len(expected) == 1 else 's') in content


@pytest.mark.parametrize('credited_list', [
    'creator_character', 'creator_group', 'creator_feature',
    'story_arc_creator'])
def test_creator_subject_issue_list_without_issues(client, credited,
                                                   credited_list):
    """
    The issue list of a creator without a credit for the character, the
    group, the feature or the story arc shows no issue and offers no
    Country or Publisher choice.
    """
    content, _, filter_form, _ = _credited_page(client, credited,
                                                credited_list, 'idle')

    assert _shown_ids(content) == []
    assert 'country' not in filter_form.fields
    assert 'publisher' not in filter_form.fields


@pytest.mark.parametrize('credited_list', [
    'creator_character', 'character_creator', 'creator_group',
    'creator_feature', 'feature_creator', 'story_arc_creator'])
def test_creator_subject_issue_lists_read_the_sequences_once(
        client, credited, credited_list):
    """
    The issue lists of a creator with a character, a group, a feature or
    a story arc read the sequences in one query. No query of the issues
    joins the sequences or de-duplicates the rows of the issues, and two
    more issues add no query.
    """
    content, sqls, _, expected = _credited_page(client, credited,
                                                credited_list)

    assert set(_shown_ids(content)) == expected
    sequences = [sql for sql in sqls if '`gcd_story`' in sql]
    assert len(sequences) == 1, sequences
    for sql in sqls:
        if 'FROM `gcd_issue`' in sql:
            assert '`gcd_story`' not in sql, sql
            assert not sql.startswith('SELECT DISTINCT'), sql

    for number in [91, 92]:
        _credited_issue(credited, 'more_%d' % number, number,
                        [('comic story', 'cgfa', ('official', 2, False), '')])
    more_content, more_sqls, _, _ = _credited_page(client, credited,
                                                   credited_list)

    assert len(_shown_ids(more_content)) == len(expected) + 2
    assert len(more_sqls) == len(sqls)


# the pages whose tables count the issues of a creator or of a name with
# something else, with the entries of the catalog in the address
NUMBER_PAGES = {
    'creator_characters': ['creator'],
    'creator_series': ['creator'],
    'character_creators': ['character'],
    'character_creator_names': ['character'],
    'character_origin_universe_creators': ['character', 'universe'],
    'character_origin_universe_creator_names': ['character', 'universe'],
    'group_creators': ['group'],
    'group_creator_names': ['group'],
    'group_origin_universe_creators': ['group', 'universe'],
    'group_origin_universe_creator_names': ['group', 'universe'],
    'feature_creators': ['feature'],
    'feature_creator_names': ['feature'],
    'story_arc_creators': ['story_arc'],
    'series_creators': ['series'],
    'series_creator_names': ['series'],
    'publisher_creators': ['publisher'],
    'publisher_creator_names': ['publisher'],
}


@pytest.mark.parametrize('url_name, arguments', [
    ('creator_character_issues', ['creator', 'character']),
    ('group_creator_issues', ['creator', 'group']),
    ('creator_feature_issues', ['creator', 'feature']),
    ('character_creator_name_issues', ['creator_name', 'character']),
    ('group_creator_name_issues', ['creator_name', 'group']),
    ('feature_creator_name_issues', ['creator_name', 'feature'])])
def test_creator_subject_lists_can_start_from_the_smaller_side(
        client, credited, url_name, arguments):
    """
    The query of the sequences of a creator, or of one of its names, with
    a character, a group or a feature gives the ids of the names of both
    sides and reads no table of names, so MySQL knows how many sequences
    each side has. It excludes the deleted credits and does not ask for
    deleted = 0, for which MySQL reads the index of nearly all credits.
    """
    credited['creator_name'] = credited['names']['official']

    _, sqls = _page(client, reverse(url_name, kwargs={
        '%s_id' % entry: credited[entry].id for entry in arguments}))

    sequences = [sql for sql in sqls if '`gcd_story_credit`' in sql
                 and '`gcd_story`' in sql]
    assert len(sequences) == 1, sequences
    assert '_name_detail`' not in sequences[0], sequences[0]
    credits = sequences[0].split('`gcd_story_credit`', 1)[1]
    assert re.search(r'NOT \(?U\d\.`deleted`', credits), sequences[0]


@pytest.mark.parametrize('url_name', NUMBER_PAGES)
def test_last_credit_type_before_editing_counts_in_number_and_list(
        client, credited, url_name):
    """
    A sequence whose only credit of the creator is of type 5, the last
    before editing, adds one issue to each number of the tables of
    creators, creator names, characters and series, and to the list the
    number opens.
    """
    credited['publisher'] = credited['series'].publisher
    credited['credit_types'][5] = CreditType.objects.get_or_create(
        id=5, defaults={'name': 'type 5', 'sort_code': 5})[0]
    address = reverse(url_name, kwargs={
        '%s_id' % entry: credited[entry].id
        for entry in NUMBER_PAGES[url_name]})
    before = dict(NUMBER_LINK.findall(_page(client, address)[0]))

    _credited_issue(credited, 'type_5', 95, [
        ('comic story', 'cgfau', ('official', 5, False), '')])

    after = dict(NUMBER_LINK.findall(_page(client, address)[0]))
    grown = [url for url in after if after[url] != before.get(url)]
    assert len(grown) == 1, (before, after)
    assert int(after[grown[0]]) == int(before[grown[0]]) + 1
    listed, _ = _page(client, grown[0])
    assert credited['issues']['type_5'].id in _shown_ids(listed)


# the issue lists of a name of a creator with something else: the entry
# of the catalog in the address besides the name, the issues of the
# official name and those of the second name
NAME_SERIES = ['twice', 'editor_beside_pencils', 'deleted_beside_pencils',
               'credit_beside', 'appearance_deleted', 'universe']
CREDITED_NAME_LISTS = {
    'character_creator_name_issues': (['character'], ['twice', 'universe'],
                                      ['second_name']),
    'character_origin_universe_creator_name_issues': (
        ['character', 'universe'], ['universe'], []),
    'group_creator_name_issues': (['group'], ['twice', 'universe'],
                                  ['second_name']),
    'group_origin_universe_creator_name_issues': (
        ['group', 'universe'], ['universe'], []),
    'feature_creator_name_issues': (['feature'], ['twice'], ['second_name']),
    'creator_name_issues': (['series'], NAME_SERIES, ['second_name']),
    'series_creator_name_issues': (['series'], NAME_SERIES, ['second_name']),
    'publisher_creator_name_issues': (['publisher'], NAME_SERIES,
                                      ['second_name']),
}


@pytest.mark.parametrize('url_name', CREDITED_NAME_LISTS)
def test_creator_name_issue_lists_show_their_issues(client, credited,
                                                    url_name):
    """
    Each issue list of a name of a creator with a character, a group or
    a feature, also with an origin universe, in a series or for a
    publisher, shows its issues once. The name needs an active credit of
    a credit type under 6 in an active sequence of a core type, and the
    character, the group or the feature must be in the same sequence. The
    list reads the sequences in one query, and no query of the issues
    joins the sequences or de-duplicates the rows of the issues. For a
    publisher one more query counts the sequences of the publisher.
    """
    entries, *names = CREDITED_NAME_LISTS[url_name]
    credited['publisher'] = credited['series'].publisher
    arguments = {'%s_id' % entry: credited[entry].id for entry in entries}

    for name, labels in zip(['official', 'second'], names):
        content, sqls = _page(client, reverse(url_name, kwargs={
            'creator_name_id': credited['names'][name].id, **arguments}))

        shown = _shown_ids(content)
        assert set(shown) == {credited['issues'][label].id
                              for label in labels}
        assert len(shown) == len(labels)
        sequences = [sql for sql in sqls if '`gcd_story`' in sql]
        assert len(sequences) == (2 if entries == ['publisher'] else 1), \
            sequences
        for sql in sqls:
            if 'FROM `gcd_issue`' in sql:
                assert '`gcd_story`' not in sql, sql
                assert 'DISTINCT' not in sql, sql


def _universe_version(credited, entry):
    """
    Return a new character or group, as entry says, that is the version
    in the universe of the credited catalog of the character or the
    group of that catalog: it has that universe and a generalisation
    relation from the character or the group of the catalog.
    """
    general = credited[entry]
    if entry == 'character':
        version = Character.objects.create(
            name=general.name, sort_name=general.name,
            language=general.language, universe=credited['universe'])
        CharacterRelation.objects.create(
            from_character=general, to_character=version, notes='',
            relation_type=CharacterRelationType.objects.get_or_create(
              id=6, defaults={'type': 'specification',
                              'reverse_type': 'generalisation'})[0])
    else:
        version = Group.objects.create(
            name=general.name, sort_name=general.name,
            language=general.language, universe=credited['universe'])
        GroupRelation.objects.create(
            from_group=general, to_group=version, notes='',
            relation_type=GroupRelationType.objects.get_or_create(
              id=5, defaults={'type': 'specification',
                              'reverse_type': 'generalisation'})[0])
    return version


# the issue lists of a creator (checklist_by_id) and of a name of a
# creator (creator_name_checklist) with a character or a group: the
# entry, the name of the URL and its key for the creator or the name
UNIVERSE_VERSION_LISTS = [
    ('character', 'creator_character_issues', 'creator_id'),
    ('character', 'character_creator_issues', 'creator_id'),
    ('group', 'group_creator_issues', 'creator_id'),
    ('character', 'character_creator_name_issues', 'creator_name_id'),
    ('group', 'group_creator_name_issues', 'creator_name_id'),
]


@pytest.mark.parametrize('entry, url_name, creator_key',
                         UNIVERSE_VERSION_LISTS)
def test_creator_lists_of_a_universe_version_read_its_generalisation(
        client, credited, entry, url_name, creator_key):
    """
    The issue list of a creator or of a name of a creator with the
    version of a character or a group in a universe holds the
    appearances of the character or the group it generalises with that
    universe as origin, as _resolve_character_universe and
    _resolve_group_universe give these lists: the issue universe of the
    catalog, not the issue twice, where they appear without an origin.
    The version has no appearance of its own.
    """
    version = _universe_version(credited, entry)
    creator = (credited['names']['official']
               if creator_key == 'creator_name_id' else credited['creator'])

    content, _ = _page(client, reverse(url_name, kwargs={
        creator_key: creator.id, '%s_id' % entry: version.id}))

    assert _shown_ids(content) == [credited['issues']['universe'].id]


@pytest.mark.parametrize('story_type', [
    'cover', 'cover reprint (on interior page)'])
@pytest.mark.parametrize('url_name', CREDITED_NAME_LISTS)
def test_creator_name_issue_lists_show_an_issue_with_only_a_cover(
        client, credited, url_name, story_type):
    """
    Each issue list of a name of a creator also shows an issue where the
    credit of the name is only on a cover or a cover reprint, as covers
    are core types like the comic story.
    """
    entries, _, _ = CREDITED_NAME_LISTS[url_name]
    credited['publisher'] = credited['series'].publisher
    subjects = 'cgu' if 'universe' in entries else 'cgfa'
    issue = _credited_issue(credited, story_type, 98, [
        (story_type, subjects, ('official', 2, False), '')])

    content, _ = _page(client, reverse(url_name, kwargs={
        'creator_name_id': credited['names']['official'].id,
        **{'%s_id' % entry: credited[entry].id for entry in entries}}))

    assert issue.id in _shown_ids(content)


def _credited_elsewhere(credited):
    """
    Return a new issue with a credit of the official name of the creator
    of the credited catalog, in a series of another publisher of the
    same country and language as the series of the catalog.
    """
    issue = _credited_issue(credited, 'elsewhere', 99, [
        ('comic story', 'cgfa', ('official', 2, False), '')])
    publisher = Publisher.objects.create(
        name='Publisher Elsewhere', year_began=1950,
        country=credited['series'].country)
    issue.series = Series.objects.create(
        name='Series Elsewhere', sort_name='Series Elsewhere',
        year_began=1950, country=credited['series'].country,
        language=credited['series'].language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    issue.save()
    return issue


@pytest.mark.parametrize('url_name', [
    'creator_name_issues', 'series_creator_name_issues',
    'publisher_creator_name_issues'])
def test_creator_name_issue_lists_leave_out_other_series_and_publishers(
        client, credited, url_name):
    """
    The issue list of a name of a creator in a series or for a publisher
    leaves out an issue with a credit of the name in another series, of
    another publisher.
    """
    [entry], labels, _ = CREDITED_NAME_LISTS[url_name]
    credited['publisher'] = credited['series'].publisher
    _credited_elsewhere(credited)

    content, _ = _page(client, reverse(url_name, kwargs={
        'creator_name_id': credited['names']['official'].id,
        '%s_id' % entry: credited[entry].id}))

    assert set(_shown_ids(content)) == {credited['issues'][label].id
                                        for label in labels}


@pytest.mark.parametrize('side, offset', LIMIT_SIDES)
def test_creator_name_publisher_issue_list_on_both_sides_of_the_limit(
        client, credited, monkeypatch, side, offset):
    """
    The issue list of a name of a creator for one publisher shows the
    same issues when the publisher has at most PUBLISHER_SEQUENCES_LIMIT
    sequences and when it has more, though the name also has a credit in
    an issue of another publisher of the same country and language. The
    page counts the sequences of the publisher in one query and reads the
    sequences of the name in one more. At the limit the queries of the
    issues get only the issues of the publisher; above it they get all
    the issues of the name, and ask the publisher.
    """
    publisher = credited['series'].publisher
    elsewhere = _credited_elsewhere(credited)
    counted = Story.objects.filter(issue__series__publisher=publisher).count()
    monkeypatch.setattr(details, 'PUBLISHER_SEQUENCES_LIMIT',
                        counted + offset, raising=False)

    url = reverse('publisher_creator_name_issues', kwargs={
        'creator_name_id': credited['names']['official'].id,
        'publisher_id': publisher.id})

    content, sqls = _page(client, url)

    listed = {credited['issues'][label].id for label in NAME_SERIES}
    assert set(_shown_ids(content)) == listed
    sequences = [sql for sql in sqls if '`gcd_story`' in sql]
    assert len(sequences) == 2, sequences
    if side == 'at_limit':
        assert _widest_id_list(sqls) == listed
    else:
        assert _widest_id_list(sqls) == listed | {elsewhere.id}


@pytest.mark.parametrize('url_name', NUMBER_PAGES)
def test_numbers_of_the_creator_tables_open_lists_of_their_number(
        client, credited, url_name):
    """
    Each number of issues of the tables of creators, creator names,
    characters and series opens an issue list with this number of
    issues, though the creator also has editing and deleted credits, and
    the character and the group deleted appearances. The credits of the
    deleted sequence are deleted too, as StoryRevision.toggle_deleted
    does.
    """
    StoryCredit.objects.filter(story__deleted=True).update(deleted=True)
    credited['publisher'] = credited['series'].publisher

    content, _ = _page(client, reverse(url_name, kwargs={
        '%s_id' % entry: credited[entry].id
        for entry in NUMBER_PAGES[url_name]}))

    links = NUMBER_LINK.findall(content)
    assert links
    for url, number in links:
        listed, _ = _page(client, url)
        assert len(_shown_ids(listed)) == int(number), url


# the issue lists of a creator, and of one name of a creator, on a
# feature: the URL names, from the side of either
CREATOR_FEATURE_LISTS = ['creator_feature_issues', 'feature_creator_issues']
CREATOR_NAME_FEATURE_LISTS = ['feature_creator_name_issues',
                              'creator_name_checklist']
# the issues of a letter column, an ad or an in-house column with the
# credits of the creator: each sequence as an entry of CREDITED_ISSUES,
# 'type' for the sequence type of the feature; in other_column the
# feature is another one of the same type; the credit of the deleted
# sequence is deleted too, as StoryRevision.toggle_deleted does
COLUMN_ISSUES = {
    'first_name': [('comic story', '', None, ''),
                   ('type', 'f', ('official', 1, False), '')],
    'second_name': [('comic story', '', None, ''),
                    ('type', 'f', ('second', 1, False), '')],
    'only_type': [('type', 'f', ('official', 1, False), '')],
    'deleted': [('comic story', '', None, ''),
                ('type', 'f', ('official', 1, True), 'story')],
    'editor_only': [('comic story', '', None, ''),
                    ('type', 'f', ('official', 6, False), '')],
    'credit_deleted': [('comic story', '', None, ''),
                       ('type', 'f', ('official', 1, True), '')],
    'credit_beside': [('comic story', '', ('official', 1, False), ''),
                      ('type', 'f', None, '')],
    'other_column': [('comic story', '', None, ''),
                     ('type', 'f', ('official', 1, False), '')],
}


def _credited_column(credited, feature_type, story_type):
    """
    Return the credited catalog with a new feature of the feature type
    in place of its strip, and the issues of COLUMN_ISSUES in place of
    its issues; their sequences of 'type' are of the story type. The
    feature of the issue other_column is another one of the feature type.
    """
    features, feature_names = {}, {}
    for name in ['Credited Column', 'Other Column']:
        features[name] = Feature.objects.create(
            name=name, sort_name=name, genre='',
            language=credited['feature'].language, notes='',
            feature_type=FeatureType.objects.get_or_create(
                id=feature_type,
                defaults={'name': 'type %d' % feature_type})[0])
        feature_names[name] = FeatureNameDetail.objects.create(
            feature=features[name], name=name, sort_name=name,
            is_official_name=True)
    script = CreditType.objects.get_or_create(
        id=1, defaults={'name': 'type 1', 'sort_code': 1})[0]
    column = dict(
        credited, feature=features['Credited Column'], issues={},
        credit_types={**credited['credit_types'], 1: script},
        feature_name=feature_names['Credited Column'])
    other = dict(column, feature_name=feature_names['Other Column'])
    for number, (label, sequences) in enumerate(COLUMN_ISSUES.items()):
        catalog = other if label == 'other_column' else column
        _credited_issue(catalog, label, number + 101, [
            (story_type if sequence[0] == 'type' else sequence[0],
             *sequence[1:]) for sequence in sequences])
    return column


def _creator_feature_page(client, column, url_name, params=None):
    """
    Return the text and the SQL of the queries of the issue list of the
    creator on the feature of the catalog.
    """
    return _page(client, reverse(url_name, kwargs={
        'creator_id': column['creator'].id,
        'feature_id': column['feature'].id}), params)


def _creator_name_feature_page(client, column, url_name, name):
    """
    Return the text and the SQL of the queries of the issue list of the
    official or the second name of the creator on the feature.
    """
    return _page(client, reverse(url_name, kwargs={
        'creator_name_id': column['names'][name].id,
        'feature_id': column['feature'].id}))


@pytest.mark.parametrize('url_name', CREATOR_FEATURE_LISTS)
def test_creator_feature_list_of_a_strip_leaves_out_an_ad(client, credited,
                                                          url_name):
    """
    The issue list of a creator on a feature of type 1 leaves out an
    issue where the feature is only in an ad with a credit of the
    creator, also beside a comic sequence with another credit of the
    creator: the story types, by default the core types, are asked of
    the sequence of the feature.
    """
    _credited_issue(credited, 'ad_beside_comic', 95,
                    [('comic story', '', ('official', 2, False), ''),
                     ('ad', 'f', ('official', 2, False), '')])

    content, _ = _creator_feature_page(client, credited, url_name)

    assert set(_shown_ids(content)) == {
        credited['issues'][label].id for label in CREDITED_SEQUENCES}
    assert ' of 2 issues' in content


@pytest.mark.parametrize('url_name', CREATOR_NAME_FEATURE_LISTS)
def test_creator_name_feature_list_of_a_strip_needs_a_core_credit(
        client, credited, url_name):
    """
    The issue list of a name of a creator on a feature of type 1 leaves
    out an issue where the feature is only in an ad with a credit of the
    name, beside a comic sequence without a credit or with another credit
    of the name: the name needs a credit in a sequence of the feature of
    a core type.
    """
    _credited_issue(credited, 'credit_only_in_ad', 96,
                    [('comic story', '', None, ''),
                     ('ad', 'f', ('official', 2, False), '')])
    _credited_issue(credited, 'ad_beside_comic', 97,
                    [('comic story', '', ('official', 2, False), ''),
                     ('ad', 'f', ('official', 2, False), '')])

    content, _ = _creator_name_feature_page(client, credited, url_name,
                                            'official')

    assert _shown_ids(content) == [credited['issues']['twice'].id]
    assert ' of 1 issue' in content


@pytest.mark.parametrize('url_name', CREATOR_FEATURE_LISTS)
def test_creator_feature_list_of_letters_with_the_letters_page_type(
        client, credited, url_name):
    """
    The issue list of a creator on a letter column (feature type 2),
    with the letters page story type chosen, shows each issue where a
    letters page of the column that is not deleted has an active credit,
    of a credit type under 6, of any name of the creator.
    """
    column = _credited_column(credited, 2, 'letters_page')

    content, _ = _creator_feature_page(
        client, column, url_name,
        {'story_type': STORY_TYPES['letters_page']})

    assert set(_shown_ids(content)) == {
        column['issues'][label].id
        for label in ['first_name', 'second_name', 'only_type']}
    assert ' of 3 issues' in content


@pytest.mark.parametrize('feature_type, story_type', OTHER_FEATURE_TYPES)
@pytest.mark.parametrize('url_name', CREATOR_FEATURE_LISTS)
def test_creator_feature_list_of_other_feature_types_shows_its_issues(
        client, credited, url_name, feature_type, story_type):
    """
    The issue list of a creator on a letter column, an ad or an in-house
    column shows each issue where a sequence of the feature that is not
    deleted has an active credit, of a credit type under 6, of any name
    of the creator, as the Creator List of the feature counts them: an
    issue with only the sequence of the feature too. With a story type
    chosen it shows only the issues that have a sequence of this type;
    that sequence needs no credit of the creator. An issue where the
    creator has such a credit only on another feature of the same type is
    never listed.
    """
    column = _credited_column(credited, feature_type, story_type)
    issues = column['issues']

    for chosen in [None, story_type]:
        content, _ = _creator_feature_page(
            client, column, url_name,
            {'story_type': STORY_TYPES[chosen]} if chosen else None)

        assert set(_shown_ids(content)) == {issues['first_name'].id,
                                            issues['second_name'].id,
                                            issues['only_type'].id}
        assert ' of 3 issues' in content

    content, _ = _creator_feature_page(
        client, column, url_name, {'story_type': STORY_TYPES['comic story']})

    assert set(_shown_ids(content)) == {issues['first_name'].id,
                                        issues['second_name'].id}
    assert ' of 2 issues' in content


@pytest.mark.parametrize('url_name', CREATOR_FEATURE_LISTS)
def test_creator_feature_list_shows_the_story_types_it_asks(
        client, credited, url_name):
    """
    The Story Type choice of the issue list of a creator on a feature
    shows what the list asks: on an ad (feature type 3) no type is
    chosen, as the list asks none, and with a type in the address that
    one; on a feature of type 1 the core types.
    """
    column = _credited_column(credited, 3, 'ad')
    comic = str(STORY_TYPES['comic story'])
    core = [str(story_type) for story_type in CORE_TYPES]

    for catalog, params, chosen in [(column, {}, []),
                                    (column, {'story_type': comic}, [comic]),
                                    (credited, {}, core)]:
        response = client.get(reverse(url_name, kwargs={
            'creator_id': catalog['creator'].id,
            'feature_id': catalog['feature'].id}), params)

        assert response.context['filter_form']['story_type'].value() \
            == chosen


@pytest.mark.parametrize('feature_type, story_type', OTHER_FEATURE_TYPES)
@pytest.mark.parametrize('url_name', CREATOR_NAME_FEATURE_LISTS)
def test_creator_name_feature_list_of_other_feature_types_shows_its_issues(
        client, credited, url_name, feature_type, story_type):
    """
    The issue list of a name of a creator on a letter column, an ad or
    an in-house column shows each issue where a sequence of the feature
    that is not deleted has an active credit, of a credit type under 6,
    of this name, as the Creator Name List of the feature counts them: an
    issue with only the sequence of the feature too. An issue with only a
    credit of the other name is on the list of that name, and one with a
    credit of the name only on another feature of the same type is on
    neither list.
    """
    column = _credited_column(credited, feature_type, story_type)

    for name, labels, number in [
            ('official', ['first_name', 'only_type'], '2 issues'),
            ('second', ['second_name'], '1 issue')]:
        content, _ = _creator_name_feature_page(client, column, url_name,
                                                name)

        assert set(_shown_ids(content)) == {column['issues'][label].id
                                            for label in labels}
        assert ' of %s' % number in content


@pytest.mark.parametrize('feature_type, story_type', OTHER_FEATURE_TYPES)
@pytest.mark.parametrize('url_name, numbers', [
    ('feature_creators', [3]), ('feature_creator_names', [1, 2])])
def test_creators_of_other_feature_types_open_lists_of_their_number(
        client, credited, url_name, numbers, feature_type, story_type):
    """
    Each number of the Creator List and of the Creator Name List of a
    letter column, an ad or an in-house column opens an issue list with
    this number of issues.
    """
    column = _credited_column(credited, feature_type, story_type)

    content, _ = _page(client, reverse(url_name, kwargs={
        'feature_id': column['feature'].id}))

    links = NUMBER_LINK.findall(content)
    assert sorted(int(number) for _, number in links) == numbers
    for url, number in links:
        listed, _ = _page(client, url)
        assert len(_shown_ids(listed)) == int(number)


@pytest.mark.parametrize('feature_type, story_type', OTHER_FEATURE_TYPES)
@pytest.mark.parametrize(
    'url_name', CREATOR_FEATURE_LISTS + CREATOR_NAME_FEATURE_LISTS)
def test_creator_lists_of_other_feature_types_read_the_sequences_once(
        client, credited, url_name, feature_type, story_type):
    """
    The issue lists of a creator, or of a name of a creator, on a letter
    column, an ad or an in-house column read the sequences in one query;
    no query of the issues joins the sequences or de-duplicates the rows
    of the issues, and two more issues add no query.
    """
    column = _credited_column(credited, feature_type, story_type)

    def page():
        """Return the shown issue ids and the queries of the list."""
        if url_name in CREATOR_FEATURE_LISTS:
            content, sqls = _creator_feature_page(client, column, url_name)
        else:
            content, sqls = _creator_name_feature_page(
                client, column, url_name, 'second')
        return set(_shown_ids(content)), sqls

    labels = ['second_name']
    if url_name in CREATOR_FEATURE_LISTS:
        labels += ['first_name', 'only_type']
    expected = {column['issues'][label].id for label in labels}
    shown, sqls = page()

    assert shown == expected
    sequences = [sql for sql in sqls if '`gcd_story`' in sql]
    assert len(sequences) == 1, sequences
    for sql in sqls:
        if 'FROM `gcd_issue`' in sql:
            assert '`gcd_story`' not in sql, sql
            assert not sql.startswith('SELECT DISTINCT'), sql

    for number in [191, 192]:
        expected.add(_credited_issue(
            column, 'more_%d' % number, number,
            [('comic story', '', None, ''),
             (story_type, 'f', ('second', 1, False), '')]).id)
    more_shown, more_sqls = page()

    assert more_shown == expected
    assert len(more_sqls) == len(sqls)


# the types of an official name whose creator has lists with names of
# other creators, each with the type of the relation that gives them
SHARED_NAME_TYPES = [('house', 4), ('joint', 4), ('studio', 2),
                     ('studio', 3)]
# the numbers of the tables of creators, characters and series that open
# an issue list of a creator with something else: the page with the
# number, the list it opens, both with the entries of the catalog their
# address names, and the issues. A page of the shared name counts its
# own issue and the one of the member, the page of anything else only
# the issue under the shared name itself
SHARED_NAME_NUMBERS = {
    'character of the shared name': (
        'creator_characters', {'creator_id': 'shared'},
        'creator_character_issues',
        {'creator_id': 'shared', 'character_id': 'character'},
        ['own', 'member']),
    'creator with the shared name': (
        'creator_creators', {'creator_id': 'shared'},
        'co_creator_creator_issues',
        {'creator_id': 'colleague', 'co_creator_id': 'shared'},
        ['own', 'member']),
    'series of the shared name': (
        'creator_series', {'creator_id': 'shared'},
        'creator_series_issues',
        {'creator_id': 'shared', 'series_id': 'series'},
        ['own', 'member']),
    'shared name with a creator': (
        'creator_creators', {'creator_id': 'colleague'},
        'co_creator_creator_issues',
        {'creator_id': 'shared', 'co_creator_id': 'colleague'},
        ['own']),
    'shared name of a character': (
        'character_creators', {'character_id': 'character'},
        'character_creator_issues',
        {'creator_id': 'shared', 'character_id': 'character'}, ['own']),
    'shared name of a group': (
        'group_creators', {'group_id': 'group'}, 'group_creator_issues',
        {'creator_id': 'shared', 'group_id': 'group'}, ['own']),
    'shared name of a feature': (
        'feature_creators', {'feature_id': 'feature'},
        'feature_creator_issues',
        {'creator_id': 'shared', 'feature_id': 'feature'}, ['own']),
    'shared name of a story arc': (
        'story_arc_creators', {'story_arc_id': 'story_arc'},
        'story_arc_creator_issues',
        {'creator_id': 'shared', 'story_arc_id': 'story_arc'}, ['own']),
    'shared name of a series': (
        'series_creators', {'series_id': 'series'}, 'series_creator_issues',
        {'creator_id': 'shared', 'series_id': 'series'}, ['own']),
    'shared name of a publisher': (
        'publisher_creators', {'publisher_id': 'publisher'},
        'publisher_creator_issues',
        {'creator_id': 'shared', 'publisher_id': 'publisher'}, ['own']),
}
# the lists of a shared name with the issues of its members that the
# test of the numbers does not open
SHARED_NAME_LISTS = {
    'creator_issues': {'creator_id': 'shared'},
    'creator_feature_issues': {'creator_id': 'shared',
                               'feature_id': 'feature'},
}


def _shared_name(credited, name_type, relation_type):
    """
    Return the credited catalog with a creator whose official name is of
    the name type (house, joint or studio), a member whose name a
    relation of the relation type gives to it, and a colleague; and two
    issues in place of its issues. Both have a comic sequence with the
    character, the group, the feature and the story arc and pencils of
    the colleague: with more pencils under the shared name in own, under
    the name of the member in member.
    """
    script = credited['names']['official'].in_script
    creators = {key: _listed_creator('Credited %s' % key, script)
                for key in ['shared', 'member', 'colleague']}
    names = {key: creator.creator_names.get()
             for key, creator in creators.items()}
    names['shared'].type = NameType.objects.get_or_create(
        id=NAME_TYPES[name_type], defaults={'type': name_type})[0]
    names['shared'].save()
    relation = CreatorRelation.objects.create(
        to_creator=creators['shared'], from_creator=creators['member'],
        relation_type=RelationType.objects.get_or_create(
            id=relation_type, defaults={
                'type': 'type %d' % relation_type,
                'reverse_type': 'reverse %d' % relation_type})[0])
    relation.creator_name.add(names['member'])
    shared = dict(credited, names=names, issues={},
                  publisher=credited['series'].publisher, **creators)
    for number, (label, key) in enumerate([('own', 'shared'),
                                           ('member', 'member')]):
        issue = _credited_issue(shared, label, number + 201, [
            ('comic story', 'cgfa', (key, 2, False), '')])
        StoryCredit.objects.create(
            creator=names['colleague'], story=issue.story_set.get(),
            credit_type=credited['credit_types'][2])
    return shared


def _shared_url(shared, url_name, arguments):
    """Return the address of url_name for these entries of the catalog."""
    return reverse(url_name, kwargs={
        argument: shared[key].id for argument, key in arguments.items()})


@pytest.mark.parametrize('name_type, relation_type', SHARED_NAME_TYPES)
@pytest.mark.parametrize('number', SHARED_NAME_NUMBERS)
def test_number_of_a_shared_name_opens_a_list_of_its_issues(
        client, credited, number, name_type, relation_type):
    """
    The number of issues of a table opens the list of the issues it
    counts, also for a house name, a joint name or a studio. The pages
    of such a creator count the issues under its own names and under the
    names its relations give, and so do the lists they open; the list a
    character, a group, a feature, a story arc, a series, a publisher or
    another creator opens for it has only the issues under its own names,
    as its number.
    """
    page, page_arguments, issue_list, arguments, labels = \
        SHARED_NAME_NUMBERS[number]
    shared = _shared_name(credited, name_type, relation_type)

    content, _ = _page(client, _shared_url(shared, page, page_arguments))
    url = _shared_url(shared, issue_list, arguments)

    assert dict(NUMBER_LINK.findall(content))[url] == str(len(labels))

    content, _ = _page(client, url)

    assert set(_shown_ids(content)) == {shared['issues'][label].id
                                        for label in labels}


@pytest.mark.parametrize('name_type, relation_type', SHARED_NAME_TYPES)
@pytest.mark.parametrize('url_name', SHARED_NAME_LISTS)
def test_list_of_a_shared_name_has_the_issues_of_its_members(
        client, credited, url_name, name_type, relation_type):
    """
    The issue list of a house name, a joint name or a studio, and its
    list on a feature, show the issues under its own names and under the
    names its relations give, as its Feature List counts them.
    """
    shared = _shared_name(credited, name_type, relation_type)

    content, _ = _page(client, _shared_url(shared, url_name,
                                           SHARED_NAME_LISTS[url_name]))

    assert set(_shown_ids(content)) == {issue.id for issue
                                        in shared['issues'].values()}


@pytest.mark.parametrize('name_type', ['house', 'joint'])
def test_names_that_used_a_shared_name_are_read_apart(client, credited,
                                                      name_type):
    """
    The issue list of a house name or a joint name reads its own names
    and the names that used it in two queries: no query of the names
    joins the two by an OR, for which MySQL reads all the names.
    """
    shared = _shared_name(credited, name_type, 4)

    content, sqls = _page(client, _shared_url(
        shared, 'creator_issues', {'creator_id': 'shared'}))

    assert len(_shown_ids(content)) == 2
    names = [sql for sql in sqls if 'FROM `gcd_creator_name_detail`' in sql]
    assert names, sqls
    for sql in names:
        assert ' OR ' not in sql, sql


@pytest.mark.parametrize('name_type', ['house', 'joint'])
def test_list_of_a_shared_name_leaves_out_other_relations(client, credited,
                                                          name_type):
    """
    The issue list of a house name or a joint name shows the issues of
    the creators that used the name, a relation of type 4. A creator
    with another relation to it, here of type 3, did not use the name:
    its issues are not in the list.
    """
    shared = _shared_name(credited, name_type, 3)

    content, _ = _page(client, _shared_url(
        shared, 'creator_issues', {'creator_id': 'shared'}))

    assert _shown_ids(content) == [shared['issues']['own'].id]


# the lists of a creator, or of its official name, with a character, a
# group or a feature: the URL name, the entry of the credited catalog in
# the address, True for the list of a name, and the issues the list
# shows before the subject gets a second name
SECOND_NAME_LISTS = [
    ('creator_character_issues', 'character', False, CREDITED_APPEARANCES),
    ('character_creator_issues', 'character', False, CREDITED_APPEARANCES),
    ('group_creator_issues', 'group', False, CREDITED_APPEARANCES),
    ('creator_feature_issues', 'feature', False, CREDITED_SEQUENCES),
    ('feature_creator_issues', 'feature', False, CREDITED_SEQUENCES),
    ('character_creator_name_issues', 'character', True,
     ['twice', 'universe']),
    ('group_creator_name_issues', 'group', True, ['twice', 'universe']),
    ('feature_creator_name_issues', 'feature', True, ['twice']),
]


def _second_subject_name(credited, entry):
    """
    Give the character, the group or the feature of the credited catalog
    a second name, which sorts before its first one, and return a new
    issue whose one sequence has only that second name and a pencils
    credit of the official name of the creator.
    """
    subject = credited[entry]
    if entry == 'character':
        name = CharacterNameDetail.objects.create(
            name='Credited Alias', sort_name='Credited Alias',
            character=subject)
    elif entry == 'group':
        name = GroupNameDetail.objects.create(
            name='Credited Alias', sort_name='Credited Alias', group=subject)
    else:
        name = FeatureNameDetail.objects.create(
            feature=subject, name='Credited Alias',
            sort_name='Credited Alias', is_official_name=False)
    issue = Issue.objects.create(
        number='97', series=credited['series'], sort_code=97,
        key_date='1960-01-00', publication_date='1960')
    story = _story(issue, 'comic story')
    if entry == 'character':
        StoryCharacter.objects.create(story=story, character=name)
    elif entry == 'group':
        StoryGroup.objects.create(story=story, group_name=name)
    else:
        story.feature_name.add(name)
    StoryCredit.objects.create(
        creator=credited['names']['official'], story=story,
        credit_type=credited['credit_types'][2])
    return issue


@pytest.mark.parametrize('url_name, entry, by_name, labels',
                         SECOND_NAME_LISTS)
def test_creator_subject_lists_find_every_name_of_the_subject(
        client, credited, url_name, entry, by_name, labels):
    """
    The issue list of a creator, or of its official name, with a
    character, a group or a feature with two names shows the issues of
    both names: those of its first name and the issue where only its
    second name appears with a credit of the creator, and their number.
    """
    issue = _second_subject_name(credited, entry)
    if by_name:
        creator = {'creator_name_id': credited['names']['official'].id}
    else:
        creator = {'creator_id': credited['creator'].id}

    content, _ = _page(client, reverse(url_name, kwargs={
        **creator, '%s_id' % entry: credited[entry].id}))

    expected = {credited['issues'][label].id for label in labels}
    expected.add(issue.id)
    shown = _shown_ids(content)
    assert set(shown) == expected
    assert len(shown) == len(expected)
    assert ' of %d issues' % len(expected) in content


def test_list_without_publisher_column_reads_rows_by_id(client, catalog):
    """
    An issue list without the Publisher column, here the issues of a
    series with text credits to migrate, shown as a list, sorts the ids
    of the page without reading the notes of the issues, and then reads
    the shown issues with all their columns (the notes too) once, by
    their ids.
    """
    series = catalog['series']
    third = catalog['issues']['third']
    story = third.story_set.first()
    story.script = 'Some Writer'
    story.save()
    other = Issue.objects.create(
        number='8', series=series, sort_code=8, key_date='1975-01-00',
        publication_date='1975')
    story = _story(other, 'comic story')
    story.pencils = 'Some Penciller'
    story.save()

    content, sqls = _page(client, reverse(
        'series_migrate', kwargs={'series_id': series.id}))

    shown = set(_shown_ids(content))
    assert shown == {third.id, other.id}
    assert '`gcd_issue`.`notes`' not in _ordered_page_query(sqls)
    row_queries = []
    for sql in sqls:
        if 'FROM `gcd_issue`' not in sql \
                or '`gcd_issue`.`notes`' not in sql:
            continue
        for id_list in ID_LIST.findall(sql):
            if shown <= {int(item) for item in id_list.split(',')}:
                row_queries.append(sql)
    assert len(row_queries) == 1, sqls


def test_grid_without_publisher_column_reads_rows_by_id(client, catalog):
    """
    The grid of an issue list without the Publisher column, here of the
    issues of a series with text credits to migrate, sorts the ids of
    the page without reading the notes of the issues.
    """
    third = catalog['issues']['third']
    story = third.story_set.first()
    story.script = 'Some Writer'
    story.save()

    content, sqls = _page(client, reverse(
        'series_migrate', kwargs={'series_id': catalog['series'].id}),
        {'display': 'grid'})

    assert _shown_ids(content) == [third.id]
    assert '`gcd_issue`.`notes`' not in _ordered_page_query(sqls)


@pytest.mark.parametrize('sort', ['', 'publication_date',
                                  '-publication_date', 'on_sale_date',
                                  '-on_sale_date'])
def test_issue_list_sorts_equal_dates_of_a_series_by_sort_code(
        client, catalog, sort):
    """
    Issues of one series with the same dates come by their sort code,
    from the lowest, and from the highest when the sort by date is
    descending. The three issues are made with the sort codes 7, 5 and
    6, so neither order is the order of their ids.
    """
    issues = {}
    for sort_code in [7, 5, 6]:
        issue = Issue.objects.create(
            number=str(sort_code), series=catalog['series'],
            sort_code=sort_code, key_date='1980-01-00',
            publication_date='1980', on_sale_date='1980-01-01')
        _story(issue, 'comic story', catalog['character_name'])
        issues[sort_code] = issue.id

    content, _ = _page(client, _character_url(catalog),
                       {'sort': sort} if sort else None)

    expected = [7, 6, 5] if sort.startswith('-') else [5, 6, 7]
    assert [issue_id for issue_id in _shown_ids(content)
            if issue_id in issues.values()] \
        == [issues[sort_code] for sort_code in expected]


@pytest.mark.parametrize('url_name, labels', [
    ('creator_issues', NAME_SERIES + ['second_name']),
    ('story_arc_creator_issues', CREDITED_SEQUENCES)])
def test_creator_lists_leave_out_the_credits_of_a_deleted_name(
        client, credited, url_name, labels):
    """
    The issue list of a creator, and that of a creator on a story arc,
    leave out an issue whose only active credit is of a deleted name of
    the creator, and keep the issues of its two other names.
    """
    credited['names']['deleted'] = CreatorNameDetail.objects.create(
        name='Credited Deleted Name', creator=credited['creator'],
        in_script=credited['names']['official'].in_script,
        is_official_name=False, deleted=True)
    _credited_issue(credited, 'deleted_name', 50, [
        ('comic story', 'cgfa', ('deleted', 2, False), '')])
    arguments = {'creator_id': credited['creator'].id}
    if url_name == 'story_arc_creator_issues':
        arguments['story_arc_id'] = credited['story_arc'].id

    content, _ = _page(client, reverse(url_name, kwargs=arguments))

    assert sorted(_shown_ids(content)) == sorted(
        credited['issues'][label].id for label in labels)


def test_edited_issues_need_an_active_issue_credit(client, credited):
    """
    The list of the issues edited by a creator shows an issue with two
    active issue credits of the creator once, leaves out an issue whose
    only issue credit is deleted, and counts one issue.
    """
    edited, not_edited = [
        Issue.objects.create(number=str(number), series=credited['series'],
                             sort_code=number, key_date='1960-01-00',
                             publication_date='1960')
        for number in [50, 51]]
    for issue, name, deleted in [(edited, 'official', False),
                                 (edited, 'second', False),
                                 (not_edited, 'official', True)]:
        IssueCredit.objects.create(
            creator=credited['names'][name], issue=issue,
            credit_type=credited['credit_types'][6], deleted=deleted)

    content, _ = _page(client, reverse('creator_edited_issues', kwargs={
        'creator_id': credited['creator'].id}))

    assert content.count('href="/issue/%d/"' % edited.id) == 1
    assert _shown_ids(content) == [edited.id]
    assert ' of 1 issue' in content
    assert ' of 1 issues' not in content
