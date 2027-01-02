# -*- coding: utf-8 -*-
"""Tests of the lists of creators and characters found by name.

Without a text the lists hold all creators or characters. A page reads
the credits or appearances of its own rows only; the rows, their order
and their numbers are the ones of the whole list.
"""

import csv
import html
import io
import re

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.db.models import Q
from django.test.utils import CaptureQueriesContext
from django.utils.html import strip_tags

from apps.gcd.models import (Character, CharacterNameDetail, Creator,
                             CreatorNameDetail, CreditType, Feature,
                             FeatureType, Group, Issue, Publisher, Series,
                             Story, StoryCharacter, StoryCredit, StoryType)
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Date, Language, Script

CREATORS = '/creator/name/'
CHARACTERS = '/character/name/'

TOO_LONG = 'This list has too many '
CREATORS_TOO_LONG = (
    TOO_LONG + 'credits to sort by issues or first credit. A more exact '
    'name gives a shorter list.')
CHARACTERS_TOO_LONG = (
    TOO_LONG + 'appearances to sort by issues. A more exact name or a '
    'chosen language gives a shorter list.')


def _country():
    """Return the country of the records of the tests."""
    return Country.objects.get_or_create(
        code='zn', defaults={'name': 'Testland N'})[0]


def _language(code='zn'):
    """Return a language of the records of the tests."""
    return Language.objects.get_or_create(
        code=code, defaults={'name': 'Testish %s' % code})[0]


def _story(key_date='1950-01-00'):
    """Return the one sequence of a new issue with this key date."""
    publisher = Publisher.objects.get_or_create(
        name='Test Publisher', defaults={'country': _country(),
                                         'year_began': 1930})[0]
    series = Series.objects.get_or_create(
        name='Test Series', defaults={
            'sort_name': 'Test Series', 'year_began': 1930,
            'country': _country(), 'language': _language(),
            'publisher': publisher, 'is_comics_publication': True,
            'has_gallery': False})[0]
    number = Issue.objects.filter(series=series).count() + 1
    issue = Issue.objects.create(number=str(number), series=series,
                                 sort_code=number, key_date=key_date)
    return Story.objects.create(issue=issue, sequence_number=0,
                                type=StoryType.objects.get(
                                    name='comic story'))


def _creator(official_name, year='', **values):
    """Return the official name of a new creator, born in this year."""
    creator = Creator.objects.create(
        gcd_official_name=official_name, sort_name=official_name,
        birth_date=Date.objects.create(year=year),
        death_date=Date.objects.create(), **values)
    return _name(creator, official_name, is_official_name=True)


def _name(creator, name, **values):
    """Add a name to the creator."""
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    return CreatorNameDetail.objects.create(
        creator=creator, name=name, sort_name=name, in_script=script,
        **values)


def _credit(name, *stories):
    """Credit the name of a creator on the sequences."""
    credit_type = CreditType.objects.get_or_create(
        id=1, defaults={'name': 'script', 'sort_code': 1})[0]
    for story in stories:
        StoryCredit.objects.create(creator=name, story=story,
                                   credit_type=credit_type)


def _character(name, issues=0, year=None, language='zn'):
    """Return a new character that appears in this number of issues."""
    character = Character.objects.create(
        name=name, sort_name=name, year_first_published=year,
        language=_language(language))
    detail = CharacterNameDetail.objects.create(
        character=character, name=name, sort_name=name,
        is_official_name=True)
    for _ in range(issues):
        StoryCharacter.objects.create(character=detail, story=_story())
    return character


def _characters(name, number):
    """Add this number of equal characters and return their ids."""
    language = _language()
    Character.objects.bulk_create(
        Character(name=name, sort_name=name, year_first_published=1950,
                  language=language) for _ in range(number))
    return list(Character.objects.filter(name=name).order_by('id')
                                 .values_list('id', flat=True))


def _cells(client, address, **query):
    """Return the texts of the cells of each row, and its first link."""
    response = client.get(address, query)
    assert response.status_code == 200
    return _read_cells(response)


def _read_cells(response):
    """Return the cells of each row of the table of the response."""
    rows = re.findall(r'<tr.*?</tr>', response.content.decode(), re.S)
    rows = [re.findall(r'<td.*?</td>', row, re.S) for row in rows]
    return [[strip_tags(cell).strip() for cell in row] + [
             int(re.search(r'/(\d+)/', row[0])[1])]
            for row in rows if row]


def _creators(client, address=CREATORS, **query):
    """Return name, first credit and issues of the listed creators."""
    return [(row[0], row[3], row[4])
            for row in _cells(client, address, **query)]


def _ids(client, address, **query):
    """Return the ids of the listed records, in the order of the page."""
    return [row[-1] for row in _cells(client, address, **query)]


def _file(client, address, kind, **query):
    """Return the lines of a downloaded list, by the names of its columns."""
    response = client.get(address, {'_export': kind, **query})
    assert response.status_code == 200
    text = response.getvalue().decode('utf-8-sig')
    return list(csv.DictReader(io.StringIO(text, newline='')))


def _queries(client, address, **query):
    """Return the statements that the page sends to the database."""
    with CaptureQueriesContext(connection) as context:
        assert client.get(address, query).status_code == 200
    return [entry['sql'] for entry in context.captured_queries]


def _read_stories(queries):
    """
    Return the statements that read sequences, to know their issues.

    The one that looks for the limit of the sorts reads no sequence.
    """
    return [sql for sql in queries if '`gcd_story`' in sql]


def _read_creators(sql):
    """Return the ids of the creators whose credits the statement reads."""
    return re.search(r'`creator_id` IN \((.*?)\)', sql)[1].split(', ')


def _headings(client, address, **query):
    """Return the headings of the list, and the address of each link."""
    response = client.get(address, query)
    assert response.status_code == 200
    heading = re.search(r'<thead.*?</thead>', response.content.decode(),
                        re.S)[0]
    found = {}
    for cell in re.findall(r'<th[ >].*?</th>', heading, re.S):
        link = re.search(r'href="(.*?)"', cell)
        name = html.unescape(strip_tags(cell)).strip()
        found[name] = link and html.unescape(link[1])
    return found


def _arrow(client, address, **query):
    """Return the heading with the arrow of the sort."""
    heading, = (name for name in _headings(client, address, **query)
                if name.endswith(('\u25b2', '\u25bc')))
    return heading


def _links(client, address, **query):
    """Return the headings of the list that sort it, without the arrow."""
    return [name.split('\n')[0]
            for name, link in _headings(client, address, **query).items()
            if link]


class _SearchEngine:
    """
    Stand in for the search engine, which gives ids only.

    It finds the records with every word of the text in the searched
    field, in any order.
    """

    def filter(self, **kwargs):
        """Keep the searched field and the text."""
        (self.field, text), = kwargs.items()
        self.words = text.query_string.split()
        return self

    def models(self, model):
        """Search the records of `model`."""
        self.model = model
        return self

    def values_list(self, *fields, **kwargs):
        """Return the ids of the records that match."""
        found = Q()
        for word in self.words:
            found &= Q(**{self.field + '__icontains': word})
        return list(self.model.objects.filter(found)
                                      .values_list('pk', flat=True))


@pytest.fixture(params=(False, True), ids=('database', 'search_engine'))
def engine(request, settings, monkeypatch):
    """Search with the database, then with the search engine."""
    settings.USE_ELASTICSEARCH = request.param
    monkeypatch.setattr('apps.gcd.views.search.SearchQuerySet',
                        _SearchEngine)
    return request.param


@pytest.fixture
def member(client, db):
    """Sign in a user, who may download the lists."""
    user = User.objects.create_user('full_list_member')
    Indexer.objects.create(user=user, country=_country())
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Test scale'), default_language=_language())
    client.force_login(user)
    return user


@pytest.fixture
def two_names(db):
    """
    Add a creator with an official name and an alias, and a second one.

    The database finds the first by the text "editor some" in the alias
    only, the search engine by the words of the official name.
    """
    official = _creator('Some Editor')
    _credit(official, _story('1940-01-00'), _story('1955-01-00'))
    _credit(_name(official.creator, 'Editor Some'), _story('1960-01-00'))
    second = _creator('The Editor Some')
    _credit(second, _story('1950-01-00'), _story('1951-01-00'))
    return official.creator


@pytest.mark.django_db
@pytest.mark.parametrize('sort', ('creator', 'date_of_birth'))
def test_a_page_reads_the_credits_of_its_creators_only(client, sort):
    """
    One query reads credits, and none of the last creator of page 2.

    The first creator of page 2 is read: it tells that there is a page 2.
    """
    last = 98765432
    for name, year, values in (('A Creator', '1901', {}),
                               ('B Creator', '1902', {}),
                               ('C Creator', '1903', {}),
                               ('D Creator', '1904', {'id': last})):
        _credit(_creator(name, year, **values), _story())

    queries = _read_stories(_queries(client, CREATORS, sort=sort,
                                     per_page=2))

    assert len(queries) == 1
    # the ids of the creators are in the query, not only a subquery
    read = _read_creators(queries[0])
    assert str(Creator.objects.get(sort_name='A Creator').id) in read
    assert str(last) not in read


@pytest.mark.django_db
@pytest.mark.parametrize('sort', ('name', '-name', 'year_first_published',
                                  '-year_first_published', 'issue_count',
                                  '-issue_count'))
def test_one_query_reads_the_appearances(client, sort):
    """The count of the rows and the languages need no appearance."""
    for name in ('A Character', 'B Character', 'C Character'):
        _character(name, issues=1)

    queries = _read_stories(_queries(client, CHARACTERS, sort=sort,
                                     per_page=2))

    assert len(queries) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('sort', ('first_credit', 'issue_count'))
def test_the_creators_are_counted_without_their_credits(client, sort):
    """The number of rows needs no credit, whatever sorts the rows."""
    for name in ('A Creator', 'B Creator', 'C Creator'):
        _credit(_creator(name), _story())

    counts = [sql for sql in _queries(client, CREATORS, sort=sort)
              if sql.startswith('SELECT COUNT(*)') and 'gcd_creator' in sql]

    assert counts
    assert not [sql for sql in counts if 'gcd_story' in sql]


@pytest.fixture
def credits_of_all_kinds(db):
    """Add creators without credit, without a date and with equal values."""
    _creator('No Credit')
    _credit(_creator('No Date'), _story(''), _story(''), _story(''))
    _credit(_creator('Early Z'), _story('1940-01-00'), _story('1941-01-00'),
            _story(''))
    _credit(_creator('Late'), _story('1970-01-00'))
    _credit(_creator('Early B'), _story('1940-01-00'))


@pytest.mark.parametrize(('sort', 'names'), (
    ('first_credit',
     ['No Credit', 'Early B', 'Early Z', 'Late', 'No Date']),
    ('-first_credit',
     ['No Date', 'Late', 'Early B', 'Early Z', 'No Credit'])))
def test_creators_by_first_credit(client, credits_of_all_kinds, sort, names):
    """No credit is lowest, no date highest, equal dates stand by name."""
    assert [row[0] for row in _creators(client, sort=sort)] == names


@pytest.mark.parametrize(('sort', 'names'), (
    ('issue_count',
     ['No Credit', 'Early B', 'Late', 'Early Z', 'No Date']),
    ('-issue_count',
     ['Early Z', 'No Date', 'Early B', 'Late', 'No Credit'])))
def test_creators_by_issues(client, credits_of_all_kinds, sort, names):
    """Creators with equal numbers of issues stand by name."""
    assert [row[0] for row in _creators(client, sort=sort)] == names


@pytest.mark.django_db
@pytest.mark.parametrize(('sort', 'names'), (
    ('creator', ['A Creator', 'B Creator', 'C Creator', 'D Creator']),
    ('-creator', ['D Creator', 'C Creator', 'B Creator', 'A Creator']),
    ('date_of_birth',
     ['C Creator', 'B Creator', 'D Creator', 'A Creator']),
    ('-date_of_birth',
     ['A Creator', 'B Creator', 'D Creator', 'C Creator'])))
def test_creators_by_name_and_date_of_birth(client, sort, names):
    """Both ways of each sort; equal dates of birth stand by name."""
    for name, year in (('D Creator', '1902'), ('C Creator', '1901'),
                       ('B Creator', '1902'), ('A Creator', '1903')):
        _creator(name, year)

    # the year of birth stands after the name: A Creator (b. 1903)
    assert [row[0].split(' (')[0]
            for row in _creators(client, sort=sort)] == names


@pytest.mark.django_db
@pytest.mark.parametrize(('sort', 'names'), (
    ('year_first_published',
     ['C Character', 'B Character', 'D Character', 'A Character']),
    ('-year_first_published',
     ['B Character', 'D Character', 'C Character', 'A Character'])))
def test_characters_by_year(client, sort, names):
    """Both ways of the sort; no year is last, equal years stand by name."""
    for name, year in (('D Character', 1902), ('C Character', 1901),
                       ('B Character', 1902), ('A Character', None)):
        _character(name, year=year)

    assert [row[0].split(' (')[0]
            for row in _cells(client, CHARACTERS, sort=sort)] == names


def test_a_creator_without_credits_has_no_issues(client,
                                                 credits_of_all_kinds):
    """The number of issues of a creator without credits is 0."""
    issues = {name: number for name, _, number in _creators(client)}

    assert issues['No Credit'] == '0'


@pytest.mark.django_db
@pytest.mark.parametrize('sort', ('name', 'issue_count'))
def test_two_sequences_of_an_issue_are_one_issue(client, sort):
    """A character in two sequences of an issue appears in one issue."""
    character = _character('A Character', issues=1)
    first = StoryCharacter.objects.get(character__character=character)
    second = Story.objects.create(issue=first.story.issue,
                                  sequence_number=1, type=first.story.type)
    StoryCharacter.objects.create(character=first.character, story=second)

    row, = _cells(client, CHARACTERS, sort=sort)

    assert row[-2] == '1'


@pytest.mark.django_db
@pytest.mark.parametrize(('sort', 'others'), (
    ('name', 'A Character'), ('-name', 'Z Character'),
    ('year_first_published', 'A Character'),
    ('-year_first_published', 'A Character')))
def test_equal_characters_with_most_issues_first(client, sort, others):
    """Equal names and years stand by issues, also over two pages."""
    _characters(others, 99)
    one = _character('Same Name', issues=1, year=1950)
    three = _character('Same Name', issues=3, year=1950)
    two = _character('Same Name', issues=3, year=1950)
    # an appearance that was deleted is no appearance
    deleted = StoryCharacter.objects.filter(character__character=two).first()
    StoryCharacter.objects.filter(id=deleted.id).update(deleted=True)

    first, second = ([(row[-1], row[-2]) for row in
                      _cells(client, CHARACTERS, sort=sort, page=page)]
                     for page in (1, 2))

    assert len(first) == 100
    assert first[-1] == (three.id, '3')
    assert second == [(two.id, '2'), (one.id, '1')]


@pytest.mark.django_db
@pytest.mark.parametrize('sort', ('name', '-name', 'year_first_published',
                                  '-year_first_published', 'issue_count',
                                  '-issue_count'))
def test_equal_characters_stand_on_one_page(client, sort):
    """Characters equal in every column stand by id over the pages."""
    ids = _characters('Same Name', 250)

    pages = [_ids(client, CHARACTERS, sort=sort, page=page)
             for page in (1, 2, 3)]

    assert pages == [ids[:100], ids[100:200], ids[200:]]


@pytest.mark.django_db
@pytest.mark.parametrize('sort', ('creator', '-creator', 'date_of_birth',
                                  '-date_of_birth', 'first_credit',
                                  '-first_credit', 'issue_count',
                                  '-issue_count'))
def test_equal_creators_stand_on_one_page(client, sort):
    """Creators equal in every column stand by id over the pages."""
    born = Date.objects.create(year='1950')
    Creator.objects.bulk_create(
        Creator(gcd_official_name='Same Name', sort_name='Same Name',
                birth_date=born, death_date=born) for _ in range(250))
    ids = list(Creator.objects.order_by('id').values_list('id', flat=True))

    pages = [_ids(client, CREATORS, sort=sort, page=page)
             for page in (1, 2, 3)]

    assert pages == [ids[:100], ids[100:200], ids[200:]]


@pytest.mark.django_db
def test_characters_by_issues(client):
    """The number of issues of every character sorts the list."""
    # a page of characters without issues, first by name
    others = _characters('A Character', 100)
    few = _character('B Character', issues=1)
    many = _character('C Character', issues=3)
    same = _character('D Character', issues=1)

    assert _ids(client, CHARACTERS, sort='issue_count') == others
    assert _ids(client, CHARACTERS, sort='issue_count', page=2) == [
        few.id, same.id, many.id]
    assert _ids(client, CHARACTERS, sort='-issue_count') == [
        many.id, few.id, same.id] + others[:97]


@pytest.mark.django_db
def test_a_chosen_language_keeps_its_characters(client):
    """The list of one language has its characters and their issues."""
    _character('A Character', issues=1)
    other = _character('B Character', issues=2, language='zo')

    rows = _cells(client, CHARACTERS, language=other.language_id)

    assert [(row[-1], row[-2]) for row in rows] == [(other.id, '2')]


def test_the_names_whose_credits_count(client, two_names, engine):
    """
    Found by its alias, a creator shows the credits under the alias.

    The search engine gives no names, so there the credits of all count.
    """
    shown = {False: ('Some Editor', '1960-01-00', '1'),
             True: ('Some Editor', '1940-01-00', '3')}[engine]

    assert _creators(client, CREATORS + 'editor some/') == [
        shown, ('The Editor Some', '1950-01-00', '2')]


def test_the_official_name_counts_every_name(client, two_names, engine):
    """Found by its official name, a creator shows all of its credits."""
    assert _creators(client, CREATORS + 'some editor/')[0] == (
        'Some Editor', '1940-01-00', '3')


def test_a_part_of_the_official_name_counts_every_name(client, two_names,
                                                       engine):
    """The text need not be the whole official name."""
    assert _creators(client, CREATORS + 'some edit/')[0] == (
        'Some Editor', '1940-01-00', '3')


def test_an_empty_text_counts_every_name(client, two_names, engine):
    """The list of all creators shows the credits under every name."""
    assert _creators(client) == [
        ('Some Editor', '1940-01-00', '3'),
        ('The Editor Some', '1950-01-00', '2')]


def test_two_matching_names_are_one_creator(client, db, engine):
    """The creator is listed once, an issue under both names counts once."""
    official = _creator('Test Artist')
    both = _story('1940-01-00')
    _credit(official, both)
    _credit(_name(official.creator, 'Test Artist Junior'), both,
            _story('1941-01-00'))

    assert _creators(client, CREATORS + 'test artist/') == [
        ('Test Artist', '1940-01-00', '2')]


@pytest.mark.parametrize(('sort', 'database', 'search_engine'), (
    ('first_credit', ['The Editor Some', 'Some Editor'],
     ['Some Editor', 'The Editor Some']),
    ('issue_count', ['Some Editor', 'The Editor Some'],
     ['The Editor Some', 'Some Editor'])))
def test_the_order_follows_the_shown_numbers(client, two_names, engine, sort,
                                             database, search_engine):
    """The alias has one issue, less than the second creator, all three."""
    names = search_engine if engine else database
    address = CREATORS + 'editor some/'

    assert [row[0] for row in
            _creators(client, address, sort=sort)] == names
    assert [row[0] for row in
            _creators(client, address, sort='-' + sort)] == names[::-1]


def test_the_file_and_the_search_as_you_type(client, member, two_names,
                                             engine):
    """Both show the first credit and the issues of the page."""
    rows = [{False: ('Some Editor', '1960-01-00', '1'),
             True: ('Some Editor', '1940-01-00', '3')}[engine],
            ('The Editor Some', '1950-01-00', '2')]

    typed = _read_cells(client.post('/creator/search/',
                                    {'search': 'editor some'}))
    lines = _file(client, CREATORS + 'editor some/', 'csv')

    assert [(row[0], row[3], row[4]) for row in typed] == rows
    assert [(strip_tags(row['Creator Name']), row['First Credit'],
             row['Issues']) for row in lines] == rows


def test_the_file_of_the_characters(client, member):
    """The file has the issues of every character, most issues first."""
    _character('A Character')
    _character('Same Name', issues=1)
    _character('Same Name', issues=2)

    lines = _file(client, CHARACTERS, 'csv')

    assert [(row['Character'], row['Issues']) for row in lines] == [
        ('A Character', '0'), ('Same Name', '2'), ('Same Name', '1')]


def test_the_file_of_the_characters_counts_all_at_once(client, member):
    """Only the page, read before the file, looks for its own names."""
    _character('A Character', issues=1)

    counts = _read_stories(_queries(client, CHARACTERS, _export='csv'))

    assert len(counts) == 2
    assert [' IN (\'A Character\')' in sql for sql in counts] == [
        True, False]


def _reads_whole_tables(queries):
    """
    Tell if the last statement asks for whole tables and gets them.

    Without the hint MySQL is free to choose, and small tables can be read
    whole anyway; with it no row is looked up by its id. A subquery would
    bring such a lookup back on the full database.
    """
    if 'NO_INDEX(' not in queries[-1] or queries[-1].count('SELECT') > 1:
        return False
    with connection.cursor() as cursor:
        cursor.execute('EXPLAIN FORMAT=TREE ' + queries[-1])
        plan, = cursor.fetchone()
    return not re.search(
        r'lookup on gcd_story_|'
        r'gcd_(story|issue|\w+_name_detail) using PRIMARY', plan)


@pytest.fixture(params=(2, 1), ids=('at_the_limit', 'over_the_limit'))
def file_limit(request, monkeypatch):
    """Read the tables whole for a file with more rows than this."""
    monkeypatch.setattr('apps.gcd.models.support_tables.MAX_ROWS_BY_ID',
                        request.param, raising=False)
    return request.param


@pytest.mark.parametrize('text', ('', 'editor some/'))
def test_the_file_of_many_creators(client, member, two_names, engine,
                                   file_limit, text):
    """
    Over the limit the tables are read whole; the rows are equal.

    Found by its alias without the search engine, the first creator has
    one issue; else the credits under all its names count.
    """
    first = ('1960-01-00', '1') if text and not engine else (
        '1940-01-00', '3')
    address = CREATORS + text

    lines = _file(client, address, 'csv')
    reads = _read_stories(_queries(client, address, _export='csv'))

    assert [(strip_tags(row['Creator Name']), row['First Credit'],
             row['Issues']) for row in lines] == [
        ('Some Editor', *first), ('The Editor Some', '1950-01-00', '2')]
    assert _reads_whole_tables(reads) is (file_limit == 1)


@pytest.mark.parametrize(('sort', 'order'), (
    ('name', ['3', '1']), ('-year_first_published', ['3', '1'])))
def test_the_file_of_many_characters(client, member, file_limit, sort,
                                     order):
    """
    Over the limit the tables are read whole; the rows are equal.

    Equal names follow their issues; a deleted appearance, a second one in
    the issue and one under another name count as on the page.
    """
    _character('Same Name', issues=1, year=1950)
    many = _character('Same Name', issues=2, year=1950)
    name = many.character_names.get()
    other = CharacterNameDetail.objects.create(
        character=many, name='Other', sort_name='Other')
    StoryCharacter.objects.create(character=other, story=_story())
    StoryCharacter.objects.create(
        character=other,
        story=StoryCharacter.objects.filter(character=name).first().story)
    StoryCharacter.objects.create(character=name, story=_story(),
                                  deleted=True)

    lines = _file(client, CHARACTERS, 'csv', sort=sort)
    reads = _read_stories(_queries(client, CHARACTERS, sort=sort,
                                   _export='csv'))

    assert [row['Issues'] for row in lines] == order
    assert _reads_whole_tables(reads) is (file_limit == 1)


@pytest.mark.parametrize('sort', ('name', '-year_first_published'))
def test_a_page_of_many_characters(client, db, file_limit, sort):
    """
    A page with more rows than the limit reads the tables whole too.

    The number of rows comes from the address; the rows are equal.
    """
    one = _character('Same Name', issues=1, year=1950)
    two = _character('Same Name', issues=2, year=1950)
    query = {'sort': sort, 'per_page': 50}

    rows = _cells(client, CHARACTERS, **query)
    reads = _read_stories(_queries(client, CHARACTERS, **query))

    assert [(row[-1], row[-2]) for row in rows] == [
        (two.id, '2'), (one.id, '1')]
    assert _reads_whole_tables(reads) is (file_limit == 1)


@pytest.mark.parametrize(('number', 'page', 'per_page', 'whole'), (
    (150, 1, 60, True), (150, 2, 60, True),
    # the last page has 41 rows
    (101, 2, 60, False),
    (101, 2, 40, False)))
def test_the_rows_of_the_page_count_for_the_limit(
        client, db, monkeypatch, number, page, per_page, whole):
    """
    The limit is 50 rows, those of the page and the one that follows it.

    Only the paginator asks for the number of rows of a short page.
    """
    monkeypatch.setattr('apps.gcd.models.support_tables.MAX_ROWS_BY_ID', 50)
    ids = _characters('Same Name', number)
    query = {'sort': 'name', 'page': page, 'per_page': per_page}

    rows = _ids(client, CHARACTERS, **query)
    queries = _queries(client, CHARACTERS, **query)
    counts = [sql for sql in queries if sql.startswith('SELECT COUNT(*)') and
              'FROM `gcd_character`' in sql]

    assert rows == ids[(page - 1) * per_page:page * per_page]
    assert _reads_whole_tables(_read_stories(queries)) is whole
    assert len(counts) == (1 if per_page < 50 else 2)


def test_the_names_of_many_creators_are_not_sorted(client, member, two_names,
                                                   monkeypatch):
    """Their ids say which credits count, in any order."""
    monkeypatch.setattr('apps.gcd.models.support_tables.MAX_ROWS_BY_ID', 1)

    names = [sql for sql in _queries(client, CREATORS + 'editor some/',
                                     _export='csv')
             if sql.startswith('SELECT `gcd_creator_name_detail`.`id`')]

    assert names
    assert not [sql for sql in names if 'ORDER BY' in sql]


def test_the_files_of_the_records_follow_the_id(client, member):
    """The raw records of each list stand by id, not by name."""
    language = _language()
    creators = [_creator(name).creator for name in ('B Name', 'A Name')]
    characters = [_character(name) for name in ('B Name', 'A Name')]
    groups = [Group.objects.create(name=name, sort_name=name,
                                   language=language)
              for name in ('B Name', 'A Name')]
    feature_type = FeatureType.objects.get_or_create(
        id=1, defaults={'name': 'Test Type'})[0]
    features = [Feature.objects.create(name=name, sort_name=name, genre='',
                                       language=language,
                                       feature_type=feature_type)
                for name in ('B Name', 'A Name')]

    for kind, records in (('creator', creators), ('character', characters),
                          ('group', groups), ('feature', features)):
        lines = _file(client, '/%s/name/' % kind, 'db_csv')
        assert [int(line['ID']) for line in lines] == [
            record.id for record in records], kind


@pytest.mark.parametrize('sort', ('creator', 'date_of_birth', 'first_credit',
                                  'issue_count'))
def test_creator_queries_do_not_grow(client, db, engine, sort):
    """Five creators of three names need the queries of one of one name."""
    _credit(_creator('Test Artist 0'), _story())
    address = CREATORS + 'test artist/'
    # the first page also fills the caches of the site
    _queries(client, address, sort=sort)
    one = len(_queries(client, address, sort=sort))
    for number in range(1, 5):
        official = _creator('Test Artist %d' % number)
        _credit(official, _story())
        for alias in ('Test Artist', 'Some Name'):
            _credit(_name(official.creator, alias), _story(), _story())

    assert len(_creators(client, address)) == 5
    assert len(_queries(client, address, sort=sort)) == one


@pytest.mark.parametrize('sort', ('name', 'year_first_published',
                                  'issue_count'))
def test_character_queries_do_not_grow(client, db, engine, sort):
    """Five characters need the queries of one."""
    _character('Test Hero 0', issues=1)
    address = CHARACTERS + 'test hero/'
    # the first page also fills the caches of the site
    _queries(client, address, sort=sort)
    one = len(_queries(client, address, sort=sort))
    for number in range(1, 5):
        _character('Test Hero %d' % number, issues=2)

    assert len(_ids(client, address)) == 5
    assert len(_queries(client, address, sort=sort)) == one


@pytest.fixture
def limit_of_three(monkeypatch):
    """Offer a sort that reads at most three credits or appearances."""
    monkeypatch.setattr('apps.gcd.models.support_tables.MAX_READ_TO_SORT', 3,
                        raising=False)


@pytest.fixture
def four_creators(db):
    """Add creators whose order by name differs from the other sorts."""
    for name, year, dates in (
          ('A Creator', '1904', ('1960-01-00',)),
          ('B Creator', '1903', ('1950-01-00', '1951-01-00')),
          ('C Creator', '1902', ()),
          ('D Creator', '1901', ('1940-01-00',))):
        _credit(_creator(name, year), *(_story(date) for date in dates))


@pytest.fixture
def four_characters(db):
    """Add characters whose order by name differs from the other sorts."""
    for name, issues, year in (('A Character', 1, 1904),
                               ('B Character', 2, 1903),
                               ('C Character', 0, 1902),
                               ('D Character', 1, 1901)):
        _character(name, issues, year)


def test_a_long_list_of_creators(client, four_creators, limit_of_three):
    """Four credits: no sort by them, and a sentence that tells it."""
    assert _links(client, CREATORS) == ['Creator Name', 'Date of Birth']
    assert list(_headings(client, CREATORS))[1:] == [
        'Date of Birth', 'Place of Birth', 'First Credit', 'Issues']
    assert CREATORS_TOO_LONG in client.get(CREATORS).content.decode()


def test_a_long_list_of_characters(client, four_characters, limit_of_three):
    """Four appearances: no sort by them, and a sentence that tells it."""
    links = _links(client, CHARACTERS)

    assert 'Character' in links and 'First Published' in links
    assert 'Issues' not in links
    assert 'Issues' in _headings(client, CHARACTERS)
    assert CHARACTERS_TOO_LONG in client.get(CHARACTERS).content.decode()


@pytest.mark.parametrize('address', (CREATORS, CREATORS + 'a/'))
def test_creators_at_the_limit(client, db, limit_of_three, address):
    """Three credits still sort; names without a credit do not count."""
    names = [_creator('A Creator'), _creator('B Creator')]
    _name(names[0].creator, 'An Alias')
    _credit(names[0], _story(), _story())
    _credit(names[1], _story())

    assert _links(client, address) == [
        'Creator Name', 'Date of Birth', 'First Credit', 'Issues']
    assert TOO_LONG not in client.get(address).content.decode()

    _credit(names[1], _story())
    assert _links(client, address) == ['Creator Name', 'Date of Birth']


def test_characters_at_the_limit(client, db, limit_of_three):
    """Three appearances still sort; other characters do not count."""
    _character('A Character', issues=3)
    last = _character('B Character')

    assert 'Issues' in _links(client, CHARACTERS)
    assert TOO_LONG not in client.get(CHARACTERS).content.decode()

    StoryCharacter.objects.create(
        character=CharacterNameDetail.objects.get(character=last),
        story=_story())
    assert 'Issues' not in _links(client, CHARACTERS)


@pytest.mark.parametrize('sort', ('first_credit', '-first_credit',
                                  'issue_count', '-issue_count'))
def test_an_old_link_to_a_long_list_of_creators(client, member, sort,
                                                four_creators,
                                                limit_of_three):
    """The rows, their heading and the file are the ones by name."""
    names = ['A Creator', 'B Creator', 'C Creator', 'D Creator']
    rows = _cells(client, CREATORS, sort=sort)
    lines = _file(client, CREATORS, 'csv', sort=sort)

    assert rows == _cells(client, CREATORS)
    assert [row[0].split(' (')[0] for row in rows] == names
    assert [strip_tags(row['Creator Name']).split(' (')[0]
            for row in lines] == names
    # the arrow and the link of a list by name
    assert _headings(client, CREATORS, sort=sort)[
        _arrow(client, CREATORS)] == '?sort=-creator'


@pytest.mark.parametrize('sort', ('issue_count', '-issue_count'))
def test_an_old_link_to_a_long_list_of_characters(client, member, sort,
                                                  four_characters,
                                                  limit_of_three):
    """The rows, their heading and the file are the ones by name."""
    names = ['A Character', 'B Character', 'C Character', 'D Character']
    rows = _cells(client, CHARACTERS, sort=sort)
    lines = _file(client, CHARACTERS, 'csv', sort=sort)

    assert rows == _cells(client, CHARACTERS)
    assert [row[0].split(' (')[0] for row in rows] == names
    assert [row['Character'] for row in lines] == names
    assert _headings(client, CHARACTERS, sort=sort)[
        _arrow(client, CHARACTERS)] == '?sort=-name'


def test_page_2_of_an_old_link(client, four_characters, limit_of_three):
    """It holds the rows that follow the ones of page 1 by name."""
    by_name = list(Character.objects.order_by('sort_name')
                                    .values_list('id', flat=True))
    others = _characters('0 Character', 100)

    assert [_ids(client, CHARACTERS, sort='-issue_count', page=page)
            for page in (1, 2)] == [others, by_name]


@pytest.mark.parametrize('sort', ('first_credit', 'issue_count'))
def test_an_old_link_reads_the_credits_of_its_page(client, sort,
                                                   four_creators,
                                                   limit_of_three):
    """One query reads credits, and none of the last creator."""
    first, last = (str(Creator.objects.get(sort_name=name).id)
                   for name in ('A Creator', 'D Creator'))

    queries = _read_stories(_queries(client, CREATORS, sort=sort,
                                     per_page=2))

    assert len(queries) == 1
    read = _read_creators(queries[0])
    assert first in read
    assert last not in read


def test_an_old_link_reads_the_appearances_of_its_page(client,
                                                       four_characters,
                                                       limit_of_three):
    """One query reads appearances, for the names of the page only."""
    queries = _read_stories(_queries(client, CHARACTERS, sort='issue_count',
                                     per_page=2))

    assert len(queries) == 1
    assert "'A Character'" in queries[0]
    assert "'D Character'" not in queries[0]


@pytest.mark.parametrize('sort', (['first_credit', 'date_of_birth'],
                                  ['date_of_birth', 'issue_count']))
def test_the_other_sort_of_a_link_stays(client, sort, four_creators,
                                        limit_of_three):
    """Of two asked sorts, the one that is not left out sorts the rows."""
    assert [row[0].split(' (')[0]
            for row in _creators(client, sort=sort)] == [
        'D Creator', 'C Creator', 'B Creator', 'A Creator']


def test_the_credits_that_count_for_the_limit(client, two_names, engine,
                                              limit_of_three):
    """
    Only the credits that the sort reads count.

    These are the three under the names that match, but all five with the
    search engine, which gives no names.
    """
    address = CREATORS + 'editor some/'

    assert ('Issues' in _links(client, address)) is not engine
    assert (CREATORS_TOO_LONG in
            client.get(address).content.decode()) is engine


def test_the_limit_of_a_chosen_language(client, db, limit_of_three):
    """Only the appearances of the characters of the language count."""
    _character('A Character', issues=3)
    other = _character('B Character', issues=1, language='zo')

    query = {'language': other.language_id}

    assert 'Issues' not in _links(client, CHARACTERS)
    assert 'Issues' in _links(client, CHARACTERS, **query)

    # three more appearances of the same character are four of the list
    name = CharacterNameDetail.objects.get(character=other)
    for _ in range(3):
        StoryCharacter.objects.create(character=name, story=_story())
    assert 'Issues' not in _links(client, CHARACTERS, **query)


@pytest.mark.parametrize('sort', ('first_credit', '-first_credit',
                                  'issue_count', '-issue_count'))
def test_a_sort_by_credits_reads_them_once(client, credits_of_all_kinds,
                                           sort):
    """The query that sorts the creators also fills the rows."""
    assert len(_read_stories(_queries(client, CREATORS, sort=sort))) == 1


@pytest.mark.parametrize('sort', (['issue_count'] * 3,
                                  ['first_credit', 'issue_count'],
                                  ['-issue_count', 'creator']))
def test_only_the_last_sort_of_a_link_reads(client, credits_of_all_kinds,
                                            sort):
    """Each sort of a link replaces the one before it, which reads nothing."""
    assert _creators(client, sort=sort) == _creators(client, sort=sort[-1])
    assert len(_queries(client, CREATORS, sort=sort)) == len(
        _queries(client, CREATORS, sort=sort[-1]))


def test_the_file_of_a_sort_by_credits_reads_them_once(
        client, member, credits_of_all_kinds):
    """The page, read before the file, gives its credits to the file."""
    assert len(_read_stories(_queries(client, CREATORS, sort='issue_count',
                                      _export='csv'))) == 1


@pytest.mark.parametrize(('address', 'typed'), (
    (CREATORS, '/creator/search/'), (CHARACTERS, '/character/search/')))
def test_the_search_as_you_type_offers_no_sort(client, four_creators,
                                               four_characters,
                                               limit_of_three, address,
                                               typed):
    """It does not ask if the list is too long for the sorts."""
    with CaptureQueriesContext(connection) as context:
        response = client.post(typed, {'search': ''})

    def asks(queries):
        return [sql for sql in queries if ' OFFSET 3' in sql]

    assert asks(_queries(client, address))
    assert not asks(entry['sql'] for entry in context.captured_queries)
    assert [row[-1] for row in _read_cells(response)] == _ids(client,
                                                              address)
    assert 'sort=' not in response.content.decode()


@pytest.mark.parametrize('address', (CREATORS, CHARACTERS))
def test_a_short_list_after_a_long_one(client, four_creators,
                                       four_characters, limit_of_three,
                                       address):
    """A long list does not take the sorts from the next list."""
    assert 'Issues' not in _links(client, address)
    assert 'Issues' in _links(client, address + 'b c/')


@pytest.mark.parametrize(('address', 'sort'), (
    (CREATORS, 'creator'), (CREATORS, 'date_of_birth'),
    (CHARACTERS, 'name'), (CHARACTERS, 'year_first_published')))
def test_a_page_reads_few_ids(client, four_creators, four_characters,
                              address, sort):
    """A query that sorts has a limit, or the ids of the page."""
    sorts = [sql for sql in _queries(client, address, sort=sort, per_page=2)
             if re.search(r'ORDER BY .*`sort_name`', sql)]

    assert [sql for sql in sorts if ' LIMIT ' in sql]
    assert not [sql for sql in sorts
                if ' LIMIT ' not in sql and '`.`id` IN (' not in sql]
