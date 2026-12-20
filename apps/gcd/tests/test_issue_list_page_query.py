# -*- coding: utf-8 -*-
"""
The queries of an issue list read only what the page needs: one join
of the stories, the sorted ids of the page before its rows, a count of
the ids on a list without the filter and the choices of the filter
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
still show their issues.
"""
import re

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CharacterNameDetail, CharacterRelation,
                             CharacterRelationType, CreditType, Issue,
                             Publisher, Series, Story, StoryArc,
                             StoryCharacter, StoryCredit, StoryGroup,
                             StoryType, Universe)
from apps.gcd.models.character import Character, Group, GroupNameDetail
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.feature import (Feature, FeatureLogo,
                                     FeatureNameDetail, FeatureType)
from apps.gcd.models.story import STORY_TYPES
from apps.select.views import filter_issues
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
ID_LIST = re.compile(r'`gcd_issue`\.`id` IN \(([\d, ]+)\)')
COUNT_COLUMNS = re.compile(
    r'SELECT COUNT\(\*\)(?: AS `__count`)? FROM '
    r'\(SELECT DISTINCT (.+?) FROM ')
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
def test_issue_list_counts_only_ids(client, counted, display):
    """
    An issue list without the filter, the checklist of a creator name
    for a feature, counts its issues in a query that de-duplicates only
    the ids of the issues, not all their columns.
    """
    content, sqls = _page(client, counted['urls']['creator_name_checklist'],
                          {'display': display})

    assert set(_shown_ids(content)) \
        == {counted['issues'][label].id for label in _counted_left()}

    columns = [match for sql in sqls
               for match in COUNT_COLUMNS.findall(sql)]
    assert columns, [sql for sql in sqls if 'COUNT' in sql]
    for selected in columns:
        assert re.fullmatch(r'`gcd_issue`\.`id`( AS `\w+`)?', selected), \
            selected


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
