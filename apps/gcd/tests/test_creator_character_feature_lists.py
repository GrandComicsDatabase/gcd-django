# -*- coding: utf-8 -*-
"""Tests of the lists of characters and features of a creator.

The pages creator/<id>/characters/ and creator/<id>/features/ list each
character or feature in the sequences the creator is credited on, with
its issue count, its first credit and the issues per role, and offer a
filter by the languages of the listed rows. The join of the credits
with the rows is the costly part of these pages: the page reads it once
for the language choices together with the number of rows, and once
for the rows of the page, without the long text fields of the rows.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Character, CharacterNameDetail, CreditType,
                             Feature, FeatureType, Issue, Publisher, Series,
                             Story, StoryCharacter, StoryCredit, StoryType)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.stddata.models import Country, Date, Language, Script

SCRIPT = 1
PENCILS = 2

# the join of the credits with the characters or the features
CREDIT_TABLE = '`gcd_story_credit`'


@pytest.fixture
def catalog(db):
    """
    A creator with one name, two languages and a series of three issues.

    Return a dict with the creator, its name, the two languages and the
    three issues, of 1961, 1962 and 1963.
    """
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name='Some Writer', sort_name='Writer, Some',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    name = CreatorNameDetail.objects.create(
        name='Some Writer', creator=creator, in_script=script,
        is_official_name=True)
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Q'})[0]
    first = Language.objects.get_or_create(
        code='zq1', defaults={'name': 'Testish One'})[0]
    second = Language.objects.get_or_create(
        code='zq2', defaults={'name': 'Testish Two'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1960)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1960,
        country=country, language=first, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1961')
    issues = [Issue.objects.create(number=str(year - 1960), series=series,
                                   sort_code=year, publication_date=str(year),
                                   key_date='%d-01-00' % year)
              for year in (1961, 1962, 1963)]
    return {'creator': creator, 'name': name, 'first': first,
            'second': second, 'issues': issues}


def _story(issue, credits, deleted=False):
    """
    Create a comic story in the issue with the credits of the creator.

    credits are pairs of a creator name and a credit type id; deleted
    marks the credits as deleted.
    """
    story = Story.objects.create(
        issue=issue, sequence_number=issue.story_set.count(),
        type=StoryType.objects.get(name='comic story'))
    for name, credit_type in credits:
        StoryCredit.objects.create(
            creator=name, story=story, deleted=deleted,
            credit_type=CreditType.objects.get_or_create(
                id=credit_type,
                defaults={'name': 'type %d' % credit_type,
                          'sort_code': credit_type})[0])
    return story


def _character(text, language, stories):
    """Create a character with one name that appears in the stories."""
    character = Character.objects.create(
        name=text, sort_name=text, language=language,
        description='Long description of %s' % text,
        notes='Long notes of %s' % text)
    name = CharacterNameDetail.objects.create(name=text, sort_name=text,
                                              character=character)
    for story in stories:
        StoryCharacter.objects.create(character=name, story=story)
    return character


def _feature(text, language, stories):
    """Create a feature that the stories have as their feature."""
    feature = Feature.objects.create(
        name=text, sort_name=text, genre='', language=language,
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'comic'})[0],
        year_first_published=1961,
        description='Long description of %s' % text,
        notes='Long notes of %s' % text)
    for story in stories:
        story.feature_object.add(feature)
    return feature


def _catalog_rows(catalog, make_row):
    """
    Add two rows made by make_row (_character or _feature) to the catalog.

    The first row, in the first language, is in the stories of 1961
    (script and pencils) and 1962 (script), and in a story of 1963 whose
    only credit of the creator is deleted: script 2 issues, pencils 1,
    2 issues, first credit 1961. The second row, in the second language,
    is in the story of 1962 only: script 1 issue, first credit 1962.
    """
    name = catalog['name']
    issues = catalog['issues']
    story_1961 = _story(issues[0], [(name, SCRIPT), (name, PENCILS)])
    story_1962 = _story(issues[1], [(name, SCRIPT)])
    story_1963 = _story(issues[2], [(name, SCRIPT)], deleted=True)
    make_row('Test Row Alpha', catalog['first'],
             [story_1961, story_1962, story_1963])
    make_row('Test Row Beta', catalog['second'], [story_1962])


def _more_rows(catalog, make_row, number):
    """Add number rows in the first language, each in its own story."""
    name = catalog['name']
    for row in range(number):
        story = _story(catalog['issues'][2], [(name, PENCILS)])
        make_row('Test Row Extra %d' % row, catalog['first'], [story])


def _get(client, address, params=None):
    """
    Get the page and return the response with the SQL of its queries
    that join the credits.
    """
    with CaptureQueriesContext(connection) as context:
        response = client.get(address, params or {})
    assert response.status_code == 200
    credit_queries = [query['sql'] for query in context.captured_queries
                      if CREDIT_TABLE in query['sql']]
    return response, credit_queries


PAGES = [('characters', _character, '`gcd_character`'),
         ('features', _feature, '`gcd_feature`')]
KINDS = [page[0] for page in PAGES]


@pytest.mark.parametrize('kind, make_row, table', PAGES, ids=KINDS)
@pytest.mark.parametrize('choose_language', [False, True])
def test_page_joins_the_credits_twice_whatever_the_rows(
        client, catalog, kind, make_row, table, choose_language):
    """
    The page joins the credits in two queries, with 2 rows as with 7: one
    for the language choices and the number of rows, one for the rows.
    """
    _catalog_rows(catalog, make_row)
    address = '/creator/%d/%s/' % (catalog['creator'].id, kind)
    params = {'language': catalog['first'].id} if choose_language else {}

    two_rows = len(_get(client, address, params)[1])
    _more_rows(catalog, make_row, 5)
    seven_rows = len(_get(client, address, params)[1])

    assert (two_rows, seven_rows) == (2, 2)


@pytest.mark.parametrize('kind, make_row, table', PAGES, ids=KINDS)
def test_page_does_not_read_the_long_texts_of_the_rows(
        client, catalog, kind, make_row, table):
    """
    The queries that join the credits read neither the description nor
    the notes of the listed characters or features: the table shows
    neither.
    """
    _catalog_rows(catalog, make_row)
    address = '/creator/%d/%s/' % (catalog['creator'].id, kind)

    response, credit_queries = _get(client, address)

    assert 'Test Row Alpha' in response.content.decode()
    for column in ('description', 'notes'):
        assert not [sql for sql in credit_queries
                    if '%s.`%s`' % (table, column) in sql]


@pytest.mark.parametrize('kind, make_row, table', PAGES, ids=KINDS)
def test_page_lists_rows_counts_and_language_choices(
        client, catalog, kind, make_row, table):
    """
    Without a chosen language the page lists both rows, says 2 of them,
    offers both languages, and gives each row its issues per role, its
    issue count and the year of its first credit; the deleted credit of
    1963 counts for nothing.
    """
    _catalog_rows(catalog, make_row)
    address = '/creator/%d/%s/' % (catalog['creator'].id, kind)

    response = _get(client, address)[0]

    page = response.content.decode()
    assert response.context['page'].paginator.count == 2
    choices = response.context['filter_form']['language'].field.queryset
    assert set(choices) == {catalog['first'], catalog['second']}
    rows = {row.record.name: row.record
            for row in response.context['table'].paginated_rows}
    assert set(rows) == {'Test Row Alpha', 'Test Row Beta'}
    alpha, beta = rows['Test Row Alpha'], rows['Test Row Beta']
    assert (alpha.issue_count, alpha.script, alpha.pencils) == (2, 2, 1)
    assert (beta.issue_count, beta.script, beta.pencils) == (1, 1, 0)
    assert (alpha.first_credit[:4], beta.first_credit[:4]) == ('1961',
                                                               '1962')
    assert 'script (2); pencils (1)' in page


@pytest.mark.parametrize('kind, make_row, table', PAGES, ids=KINDS)
@pytest.mark.parametrize('choose_language', [False, True])
def test_count_is_the_rows_not_the_languages(
        client, catalog, kind, make_row, table, choose_language):
    """
    With 7 rows in 2 languages the page says 7 rows, and 6 with the
    first language chosen: the count is the number of listed rows, not
    the number of languages, and each listed row is on the page.
    """
    _catalog_rows(catalog, make_row)
    _more_rows(catalog, make_row, 5)
    address = '/creator/%d/%s/' % (catalog['creator'].id, kind)
    params = {'language': catalog['first'].id} if choose_language else {}
    expected = {'Test Row Alpha'} | {'Test Row Extra %d' % row
                                     for row in range(5)}
    if not choose_language:
        expected.add('Test Row Beta')

    response = _get(client, address, params)[0]

    assert len(expected) == (6 if choose_language else 7)
    assert response.context['page'].paginator.count == len(expected)
    rows = [row.record.name
            for row in response.context['table'].paginated_rows]
    assert sorted(rows) == sorted(expected)


@pytest.mark.parametrize('kind, make_row, table', PAGES, ids=KINDS)
def test_chosen_language_narrows_rows_count_and_choices(
        client, catalog, kind, make_row, table):
    """
    With the second language chosen the page lists only the row in that
    language, says 1 row, and offers only that language, as the choices
    follow the listed rows.
    """
    _catalog_rows(catalog, make_row)
    address = '/creator/%d/%s/' % (catalog['creator'].id, kind)

    response = _get(client, address, {'language': catalog['second'].id})[0]

    assert response.context['page'].paginator.count == 1
    choices = response.context['filter_form']['language'].field.queryset
    assert list(choices) == [catalog['second']]
    rows = [row.record for row in response.context['table'].paginated_rows]
    assert [(row.name, row.issue_count, row.script) for row in rows] == [
        ('Test Row Beta', 1, 1)]


@pytest.mark.parametrize('kind, make_row, table', PAGES, ids=KINDS)
def test_creator_without_rows_shows_an_empty_list(
        client, catalog, kind, make_row, table):
    """A creator with no credited rows gets the page with no rows."""
    address = '/creator/%d/%s/' % (catalog['creator'].id, kind)

    response = _get(client, address)[0]

    assert response.context['page'].paginator.count == 0
    assert list(response.context['table'].paginated_rows) == []


@pytest.mark.parametrize('kind, make_row, table', PAGES, ids=KINDS)
def test_database_export_keeps_the_long_texts(
        client, catalog, django_user_model, kind, make_row, table):
    """
    The export of the list as database rows (db_json) still gives the
    description and the notes of each listed character or feature.
    """
    _catalog_rows(catalog, make_row)
    client.force_login(django_user_model.objects.create_user(
        username='test_exporter', password='test-password'))
    address = '/creator/%d/%s/' % (catalog['creator'].id, kind)

    response = _get(client, address, {'_export': 'db_json'})[0]

    rows = {row['name']: row for row in response.json()}
    assert rows['Test Row Alpha']['description'] == \
        'Long description of Test Row Alpha'
    assert rows['Test Row Beta']['notes'] == 'Long notes of Test Row Beta'
