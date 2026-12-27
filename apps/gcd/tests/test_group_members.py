# -*- coding: utf-8 -*-
"""Tests of the table of the members of a group.

The page /group/<id>/members/ lists the memberships of a group in a
table that can be sorted and downloaded. The page of the group links to
it, and shows the numbered list of its members up to 25 memberships. The
expected rows, words and orders are written out here by hand; where the
order matters, the notes of a membership name its row.
"""

import csv
import io
import json
import re
from html.parser import HTMLParser

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Character, Group, GroupMembership, \
                            GroupNameDetail
from apps.gcd.models.character import GroupMembershipType, Universe
from apps.indexer.models import Indexer
from apps.stddata.models import Country, Language

HEADING = 'Group Members:'

# Memberships in the order of their creation: the key of the character
# in _characters, the year joined and the notes, which name the row.
NAME_ROWS = (
  ('zulu', 1950, 'zulu'),
  ('west', 1951, 'west'),
  ('east', 1990, 'east'),
  ('double 2', 1960, 'double 2'),
  ('double 1', 1980, 'double 1'),
  ('able', 1990, 'able 1990'),
  ('able', None, 'able unknown'),
  ('able', 1975, 'able 1975'),
  ('able', 0, 'able zero'),
  ('able', 1975, 'able 1975 again'),
)
# The first order: sort name, disambiguation, id of the character, year
# joined with the unknown ones last, id of the membership.
NAME_ORDER = ['able 1975', 'able 1975 again', 'able 1990', 'able unknown',
              'able zero', 'double 1', 'double 2', 'east', 'west', 'zulu']
# Only the sort name and the disambiguation are reversed.
NAME_ORDER_DESCENDING = [
  'zulu', 'west', 'east', 'double 1', 'double 2', 'able 1975',
  'able 1975 again', 'able 1990', 'able unknown', 'able zero']

ALL_SORTS = ('', '?sort=name', '?sort=-name', '?sort=year_joined',
             '?sort=-year_joined', '?sort=year_left', '?sort=-year_left',
             '?sort=membership_type', '?sort=-membership_type')


class _Element:
    """An element of a page: its attributes, its text and its parents."""

    def __init__(self, tag, attributes, parents):
        self.tag = tag
        self.attributes = attributes
        self.parents = parents
        self.raw_text = ''

    @property
    def text(self):
        """The text a reader sees, with every run of spaces as one."""
        return ' '.join(self.raw_text.split())

    @property
    def link(self):
        """The address and the text of a link."""
        return self.attributes.get('href'), self.text


class _Page(HTMLParser):
    """Reads the elements of a page that the tests look at, in order."""

    TAGS = ('title', 'nav', 'h3', 'ul', 'ol', 'li', 'tbody', 'tr', 'th',
            'td', 'a')

    def __init__(self, content):
        super().__init__()
        self.elements = []
        self.open_elements = []
        self.feed(content)
        self.close()

    def handle_starttag(self, tag, attrs):
        """Open an element inside the ones that are open."""
        if tag in self.TAGS:
            element = _Element(tag, dict(attrs), list(self.open_elements))
            self.elements.append(element)
            self.open_elements.append(element)

    def handle_endtag(self, tag):
        """Close the last open element of the tag."""
        for element in reversed(self.open_elements):
            if element.tag == tag:
                self.open_elements.remove(element)
                break

    def handle_data(self, data):
        """Add the text to every open element."""
        for element in self.open_elements:
            element.raw_text += data

    def find(self, tag, inside=None, css_class=None):
        """The elements of the tag, in an element or with a class."""
        return [element for element in self.elements
                if element.tag == tag
                and (inside is None or inside in element.parents)
                and (css_class is None or css_class in
                     (element.attributes.get('class') or '').split())]

    def rows(self):
        """The rows of the sortable table, each the list of its cells."""
        bodies = self.find('tbody', css_class='sortable_listing')
        return [self.find('td', inside=row)
                for body in bodies for row in self.find('tr', inside=body)]

    def texts(self):
        """The text of each cell of the sortable table."""
        return [[cell.text for cell in row] for row in self.rows()]

    def top_links(self):
        """The links of the list of links at the top of the group page."""
        top_list, = self.find('ul', css_class='object-page-link-list')
        return [link.link for link in self.find('a', inside=top_list)]

    def after_heading(self):
        """The elements that follow the heading of the members, if any."""
        headings = [heading for heading in self.find('h3')
                    if heading.text == HEADING]
        if not headings:
            return []
        heading, = headings
        return self.elements[self.elements.index(heading) + 1:]

    def listed(self):
        """The entries of the numbered list of the members."""
        lists = [element for element in self.after_heading()
                 if element.tag == 'ol']
        return self.find('li', inside=lists[0]) if lists else []


@pytest.fixture
def language(db):
    """The language of the group and of most of its members."""
    return Language.objects.get_or_create(
        code='q6', defaults={'name': 'Testish'})[0]


@pytest.fixture
def other_language(db):
    """A language that is not the one of the group."""
    return Language.objects.get_or_create(
        code='q7', defaults={'name': 'Otherish'})[0]


@pytest.fixture
def group(language):
    """A group with no members yet."""
    return _group(language)


@pytest.fixture
def formal(db):
    """A membership type, created before the one that sorts first."""
    return GroupMembershipType.objects.create(
        type='test formal', reverse_type='test formal')


@pytest.fixture
def associated(formal):
    """A membership type that sorts before the one created first."""
    return GroupMembershipType.objects.create(
        type='test associated', reverse_type='test associated')


@pytest.fixture
def universe(db):
    """A universe for a character or a group."""
    return Universe.objects.create(multiverse='Test Multiverse',
                                   name='Test Earth', designation='T-9')


@pytest.fixture
def indexer(db):
    """A user who may download the list."""
    country = Country.objects.get_or_create(
        code='q6', defaults={'name': 'Testland'})[0]
    user = User.objects.create_user('group_members_indexer')
    Indexer.objects.create(user=user, country=country)
    return user


def _group(language, name='Test Group', **values):
    """Create a group with its official name, which its page needs."""
    group = Group.objects.create(name=name, sort_name=name,
                                 language=language, **values)
    GroupNameDetail.objects.create(group=group, name=name, sort_name=name,
                                   is_official_name=True)
    return group


def _character(language, name='Test Hero', sort_name=None, **values):
    """Create a character, sorted by its name unless told otherwise."""
    return Character.objects.create(
        name=name, sort_name=sort_name or name, language=language, **values)


def _characters(language):
    """
    Create the characters of the order tests, by key.

    Their order by sort name and disambiguation is able, double 1,
    double 2, east, west, zulu. The names, the ids and the years of
    publication say otherwise; double 1 and double 2 differ in the id
    and in the year of publication only.
    """
    return {
      'zulu': _character(language, 'Alpha Test', 'Zulu Test'),
      'west': _character(language, 'Test Twin', disambiguation='West',
                         year_first_published=1950),
      'east': _character(language, 'Test Twin', disambiguation='East',
                         year_first_published=1990),
      'double 1': _character(language, 'Test Double',
                             year_first_published=1980),
      'double 2': _character(language, 'Test Double',
                             year_first_published=1960),
      'able': _character(language, 'Zoe Test', 'Able Test'),
    }


def _membership(group, character, membership_type, **values):
    """Make the character a member of the group."""
    return GroupMembership.objects.create(
        group=group, character=character, membership_type=membership_type,
        **values)


def _name_rows(group, language, membership_type):
    """Create the memberships of NAME_ROWS."""
    characters = _characters(language)
    for key, year_joined, notes in NAME_ROWS:
        _membership(group, characters[key], membership_type,
                    year_joined=year_joined, notes=notes)


def _many(group, language, membership_type, number):
    """Give the group a number of memberships, all of one character."""
    character = _character(language, 'Test Regular')
    GroupMembership.objects.bulk_create([
        GroupMembership(group=group, character=character,
                        membership_type=membership_type,
                        year_joined=1700 + year)
        for year in range(number)])


def _address(group):
    """The address of the table of the members of the group."""
    return '/group/%d/members/' % group.id


def _open(client, address):
    """Open the page at the address, which must be there."""
    response = client.get(address)
    assert response.status_code == 200, address
    return _Page(response.content.decode())


def _table(client, group, query=''):
    """Open the table of the members of the group."""
    return _open(client, _address(group) + query)


def _group_page(client, group):
    """Open the page of the group."""
    return _open(client, '/group/%d/' % group.id)


def _order(page):
    """The notes of the rows of the table, in the order shown."""
    return [cells[-1] for cells in page.texts()]


def _listed_order(page):
    """The notes of the entries of the numbered list, in order."""
    return [entry.text.split('Notes: ')[1] for entry in page.listed()]


def _bars(page):
    """The bars above and below the table, which hold the heading."""
    return [bar for bar in page.find('nav')
            if ' in the group ' in bar.text]


def _check_heading(page, text, group, group_text):
    """
    Both bars start with the text and the name of the group, and the
    first link of each is that name, linked to the group.
    """
    bars = _bars(page)
    assert len(bars) == 2
    for bar in bars:
        assert bar.text.startswith('%s in the group %s'
                                   % (text, group_text))
        assert page.find('a', inside=bar)[0].link == (
            '/group/%d/' % group.id, group_text)


def _queries(client, address):
    """
    The SQL of the queries of the page at the address, without the two
    savepoints that every request of a test sets and releases.
    """
    with CaptureQueriesContext(connection) as context:
        response = client.get(address)
    assert response.status_code == 200, address
    return [query['sql'] for query in context.captured_queries
            if 'SAVEPOINT' not in query['sql']]


def _member_queries(queries):
    """The queries that read the memberships."""
    return [sql for sql in queries if 'FROM `gcd_group_membership`' in sql]


def _varied_members(group, languages, types, universe, numbers):
    """
    Add a member for each number: languages and types take turns, and
    every third member has a universe.
    """
    for number in numbers:
        character = _character(
            languages[number % 2], 'Test Member %02d' % number,
            universe=None if number % 3 else universe)
        _membership(group, character, types[number // 2 % 2],
                    year_joined=1950 + number)


# The table: columns, cells and heading.

def test_the_columns_of_the_table(client, group, language, formal):
    """Four columns are links that sort, the notes are not."""
    _membership(group, _character(language), formal)

    page = _table(client, group)

    headers = page.find('th')
    assert [header.text.rstrip(' \u25b2') for header in headers] == [
        'Character', 'Year Joined', 'Year Left', 'Membership Type', 'Notes']
    links = [[link.link[0] for link in page.find('a', inside=header)]
             for header in headers]
    assert links == [['?sort=-name'], ['?sort=year_joined'],
                     ['?sort=year_left'], ['?sort=membership_type'], []]


def test_the_cells_and_links_of_a_row(client, group, language, formal):
    """The name links to the character, the type to the membership."""
    hero = _character(language, disambiguation='Test Place',
                      year_first_published=1975)
    membership = _membership(group, hero, formal, year_joined=1976,
                             year_left=1988, notes='A test note.')

    page = _table(client, group)

    assert page.texts() == [['Test Hero [Test Place] (p. 1975) (Testish)',
                             '1976', '1988', 'test formal', 'A test note.']]
    row, = page.rows()
    assert [[link.link for link in page.find('a', inside=cell)]
            for cell in row] == [
        [('/character/%d/' % hero.id,
          'Test Hero [Test Place] (p. 1975) (Testish)')],
        [], [],
        [('/group_membership/%d/' % membership.id, 'test formal')],
        []]


def test_an_empty_note_shows_the_dash_of_the_tables(client, group, language,
                                                    formal):
    """A membership without notes shows the default of the tables."""
    _membership(group, _character(language), formal)

    page = _table(client, group)

    assert page.texts() == [
        ['Test Hero (Testish)', '?', 'present', 'test formal', '\u2014']]


@pytest.mark.parametrize(('number', 'text'), (
    (1, '1 to 1 of 1 membership'), (3, '1 to 3 of 3 memberships')))
def test_title_and_heading(client, language, formal, number, text):
    """The title names the group, the heading also links to it."""
    group = _group(language, disambiguation='Test City',
                   year_first_published=1970)
    _many(group, language, formal, number)

    page = _table(client, group)

    group_text = 'Test Group [Test City] (p. 1970) (Testish)'
    assert page.find('title')[0].text == (
        'GCD :: Group Members :: ' + group_text)
    _check_heading(page, text, group, group_text)


def test_a_group_and_a_character_with_a_universe(client, language, formal,
                                                 universe):
    """The universe stands in the name, the heading and the title."""
    group = _group(language, year_first_published=1970, universe=universe)
    hero = _character(language, year_first_published=1975,
                      universe=universe)
    _membership(group, hero, formal)

    page = _table(client, group)

    group_text = 'Test Group (p. 1970) - Test Earth - T-9 (Testish)'
    assert [cells[0] for cells in page.texts()] == [
        'Test Hero (p. 1975) - Test Earth - T-9 (Testish)']
    assert page.find('title')[0].text == (
        'GCD :: Group Members :: ' + group_text)
    _check_heading(page, '1 to 1 of 1 membership', group, group_text)


def test_a_member_of_another_language(client, group, other_language,
                                      formal):
    """The name shows the language of the character, not of the group."""
    _membership(group, _character(other_language), formal)

    page = _table(client, group)

    assert [cells[0] for cells in page.texts()] == ['Test Hero (Otherish)']


def test_markup_in_the_table_is_shown_as_text(client, language, formal):
    """Names, disambiguations and notes with <b> are escaped."""
    group = _group(language, 'Test <b>Group</b>',
                   disambiguation='<b>City</b>')
    hero = _character(language, 'Test <b>Hero</b>',
                      disambiguation='<b>Place</b>')
    _membership(group, hero, formal, notes='A <b>test</b> note.')

    page = _table(client, group)

    row, = page.texts()
    assert row[0] == 'Test <b>Hero</b> [<b>Place</b>] (Testish)'
    assert row[-1] == 'A <b>test</b> note.'
    group_text = 'Test <b>Group</b> [<b>City</b>] (Testish)'
    assert page.find('title')[0].text == (
        'GCD :: Group Members :: ' + group_text)
    _check_heading(page, '1 to 1 of 1 membership', group, group_text)


@pytest.mark.parametrize(
    ('joined', 'joined_uncertain', 'left', 'left_uncertain', 'words'), (
        (1986, False, 1988, False, ('1986', '1988')),
        (1986, True, 1988, True, ('1986?', '1988?')),
        (None, False, None, False, ('?', 'present')),
        (None, True, None, True, ('?', '?')),
        (0, False, 0, False, ('?', 'present')),
        (0, True, 0, True, ('?', '?')),
        (1986, True, None, False, ('1986?', 'present')),
        (None, False, 1988, True, ('?', '1988?'))))
def test_the_words_of_the_years(client, group, language, formal, joined,
                                joined_uncertain, left, left_uncertain,
                                words):
    """The two years are the two halves of display_years()."""
    membership = _membership(
        group, _character(language), formal, year_joined=joined,
        year_joined_uncertain=joined_uncertain, year_left=left,
        year_left_uncertain=left_uncertain)

    page = _table(client, group)

    row, = page.texts()
    assert tuple(row[1:3]) == words
    assert '%s - %s' % (row[1], row[2]) == membership.display_years()


def test_a_large_group_stays_on_one_page(client, group, language, formal):
    """All 234 memberships, as many as the largest group has, are shown."""
    _many(group, language, formal, 234)

    page = _table(client, group)

    assert len(page.rows()) == 234
    _check_heading(page, '1 to 234 of 234 memberships', group,
                   'Test Group (Testish)')


# The table: orders.

@pytest.mark.parametrize(('query', 'expected'), (
    ('', NAME_ORDER),
    ('?sort=name', NAME_ORDER),
    ('?sort=-name', NAME_ORDER_DESCENDING),
    ('?sort=notes', NAME_ORDER),
    ('?sort=-notes', NAME_ORDER)),
    ids=('first', 'name', 'name descending', 'notes', 'notes descending'))
def test_order_by_name(client, group, language, formal, query, expected):
    """The sort name orders, not the name shown; notes do not sort."""
    _name_rows(group, language, formal)

    page = _table(client, group, query)

    assert _order(page) == expected


@pytest.mark.parametrize(('query', 'expected'), (
    ('?sort=year_joined', [
        'double 1 1975', 'double 2 1975', 'east 1975?', 'west 1975',
        'able 1980', 'able 1980 again', 'zulu 1980',
        'able ?', 'west zero', 'zulu ?']),
    ('?sort=-year_joined', [
        'able 1980', 'able 1980 again', 'zulu 1980',
        'double 1 1975', 'double 2 1975', 'east 1975?', 'west 1975',
        'able ?', 'west zero', 'zulu ?'])),
    ids=('ascending', 'descending'))
def test_order_by_year_joined(client, group, language, formal, query,
                              expected):
    """Unknown years, 0 too, are last; equal years keep the name order."""
    characters = _characters(language)
    for key, year, uncertain, notes in (
            ('zulu', 1980, False, 'zulu 1980'),
            ('west', 1975, False, 'west 1975'),
            ('east', 1975, True, 'east 1975?'),
            ('zulu', None, False, 'zulu ?'),
            ('double 2', 1975, False, 'double 2 1975'),
            ('double 1', 1975, False, 'double 1 1975'),
            ('west', 0, False, 'west zero'),
            ('able', None, True, 'able ?'),
            ('able', 1980, False, 'able 1980'),
            ('able', 1980, False, 'able 1980 again')):
        _membership(group, characters[key], formal, year_joined=year,
                    year_joined_uncertain=uncertain, notes=notes)

    page = _table(client, group, query)

    assert _order(page) == expected


LEFT_1980 = ['double 1 1980', 'double 2 1980', 'east 1980', 'west 1980']
LEFT_1988 = ['west 1988?', 'able 1988 from 1975',
             'able 1988 from 1975 again', 'able 1988 from 1985',
             'able 1988 from ?', 'zulu 1988']
LEFT_UNKNOWN = ['west ? zero', 'zulu ?', 'able present',
                'zulu present zero']


@pytest.mark.parametrize(('query', 'expected'), (
    ('?sort=year_left', LEFT_1980 + LEFT_1988 + LEFT_UNKNOWN),
    ('?sort=-year_left', LEFT_1988 + LEFT_1980 + LEFT_UNKNOWN)),
    ids=('ascending', 'descending'))
def test_order_by_year_left(client, group, language, formal, query,
                            expected):
    """
    The rows without a year, or with 0, are last, every ? before every
    present; equal years put the uncertain first, then the name order.
    """
    characters = _characters(language)
    for key, joined, left, uncertain, notes in (
            ('zulu', 1970, 1988, False, 'zulu 1988'),
            ('able', None, 1988, False, 'able 1988 from ?'),
            ('able', 1985, 1988, False, 'able 1988 from 1985'),
            ('able', 1975, 1988, False, 'able 1988 from 1975'),
            ('able', 1975, 1988, False, 'able 1988 from 1975 again'),
            ('west', 1970, 1988, True, 'west 1988?'),
            ('double 2', 1960, 1980, False, 'double 2 1980'),
            ('double 1', 1970, 1980, False, 'double 1 1980'),
            ('west', 1950, 1980, False, 'west 1980'),
            ('east', 1970, 1980, False, 'east 1980'),
            ('zulu', 1990, 0, False, 'zulu present zero'),
            ('able', 1990, None, False, 'able present'),
            ('zulu', 1991, None, True, 'zulu ?'),
            ('west', 1991, 0, True, 'west ? zero')):
        _membership(group, characters[key], formal, year_joined=joined,
                    year_left=left, year_left_uncertain=uncertain,
                    notes=notes)

    page = _table(client, group, query)

    assert _order(page) == expected


TYPE_ASSOCIATED = ['double 1', 'double 2', 'east', 'west']
TYPE_FORMAL = ['able 1980', 'able 1980 again', 'able 1990', 'able ?',
               'zulu']


@pytest.mark.parametrize(('query', 'expected'), (
    ('?sort=membership_type', TYPE_ASSOCIATED + TYPE_FORMAL),
    ('?sort=-membership_type', TYPE_FORMAL + TYPE_ASSOCIATED)),
    ids=('ascending', 'descending'))
def test_order_by_membership_type(client, group, language, formal,
                                  associated, query, expected):
    """The word of the type orders; equal types keep the name order."""
    characters = _characters(language)
    for key, joined, membership_type, notes in (
            ('zulu', 1970, formal, 'zulu'),
            ('west', 1950, associated, 'west'),
            ('able', None, formal, 'able ?'),
            ('able', 1990, formal, 'able 1990'),
            ('able', 1980, formal, 'able 1980'),
            ('able', 1980, formal, 'able 1980 again'),
            ('east', 1960, associated, 'east'),
            ('double 2', 1950, associated, 'double 2'),
            ('double 1', 1970, associated, 'double 1')):
        _membership(group, characters[key], membership_type,
                    year_joined=joined, notes=notes)

    page = _table(client, group, query)

    assert _order(page) == expected


@pytest.mark.parametrize('query', ALL_SORTS)
def test_every_order_is_unique(client, group, language, formal, query):
    """
    The query of the rows orders by the id of the membership at the end.
    Rows that tie on all else often come by id also without it, so the
    rows alone do not prove it.
    """
    _membership(group, _character(language), formal)

    ordered = [sql for sql in _queries(client, _address(group) + query)
               if 'FROM `gcd_group_membership`' in sql
               and 'ORDER BY' in sql]

    assert len(ordered) == 1
    assert re.search(r'`gcd_group_membership`\.`id` ASC( LIMIT \d+)?$',
                     ordered[0]), ordered[0]


# The page of the group.

def test_the_link_of_the_group_page_opens_the_table(client, group, language,
                                                    formal):
    """The last link of the top list opens the table of the members."""
    _name_rows(group, language, formal)

    page = _group_page(client, group)

    links = page.top_links()
    assert [text for _, text in links[-2:]] == ['Sequences List',
                                                'Group Members']
    assert len(page.listed()) == 10
    assert len(_open(client, links[-1][0]).rows()) == 10


def test_a_group_of_25_memberships_shows_the_list(client, group, language,
                                                  formal):
    """Up to 25 memberships the page shows the numbered list."""
    _many(group, language, formal, 25)

    page = _group_page(client, group)

    assert len(page.listed()) == 25
    assert 'in a sortable table' not in ' '.join(
        link.text for link in page.find('a'))
    assert page.top_links()[-1] == (_address(group), 'Group Members')


def test_a_group_of_26_memberships_shows_the_count(client, group, language,
                                                   formal):
    """Over 25 memberships one link with the count replaces the list."""
    _many(group, language, formal, 26)

    page = _group_page(client, group)

    assert page.listed() == []
    links = [link.link for link in page.after_heading() if link.tag == 'a']
    assert [link for link in links if link[0] == _address(group)] == [
        (_address(group), '26 memberships in a sortable table')]
    assert not [link for link in page.find('a')
                if '/group_membership/' in link.attributes.get('href', '')]
    assert page.top_links()[-1] == (_address(group), 'Group Members')
    assert len(_table(client, group).rows()) == 26


def test_a_group_without_members_shows_no_link(client, group):
    """Without members the page has no heading, no list and no link."""
    page = _group_page(client, group)

    assert HEADING not in [heading.text for heading in page.find('h3')]
    assert page.top_links()[-1][1] == 'Sequences List'
    assert _address(group) not in [link.link[0] for link in page.find('a')]


def test_the_numbered_list_has_the_order_of_the_table(client, group,
                                                      language, formal):
    """The list has the first order of the table."""
    _name_rows(group, language, formal)

    page = _group_page(client, group)

    assert _listed_order(page) == NAME_ORDER


def test_an_entry_of_the_numbered_list(client, group, language, formal):
    """An entry keeps its name, years, type, notes and links, escaped."""
    hero = _character(language, 'Test <b>Hero</b>',
                      disambiguation='<b>Place</b>')
    membership = _membership(group, hero, formal, year_joined=1976,
                             year_joined_uncertain=True,
                             notes='A <b>test</b> note.')

    page = _group_page(client, group)

    entry, = page.listed()
    assert entry.text == (
        'Test <b>Hero</b> [<b>Place</b>] (Testish) '
        '1976? - present (test formal) Notes: A <b>test</b> note.')
    assert [link.link[0] for link in page.find('a', inside=entry)] == [
        '/character/%d/' % hero.id, '/group_membership/%d/' % membership.id]


# Queries.

def test_the_queries_of_the_table_do_not_grow(client, group, language,
                                              other_language, formal,
                                              associated, universe):
    """
    The table runs the same queries for 2 and for 60 members, at most 4:
    the group, its language, the count and the rows.
    """
    varied = (group, (language, other_language), (formal, associated),
              universe)
    _varied_members(*varied, range(2))
    # the first page also fills the caches of the site
    _queries(client, _address(group))
    two = _queries(client, _address(group))
    _varied_members(*varied, range(2, 60))

    sixty = _queries(client, _address(group))

    assert len(_table(client, group).rows()) == 60
    assert len(sixty) == len(two), sixty
    assert len(sixty) <= 4, sixty


def test_the_queries_of_the_group_page_do_not_grow(client, group, language,
                                                   other_language, formal,
                                                   associated, universe):
    """
    The page of the group runs the same queries for 2 and for 20
    members, and reads the memberships twice: the count and the list.
    """
    varied = (group, (language, other_language), (formal, associated),
              universe)
    address = '/group/%d/' % group.id
    _varied_members(*varied, range(2))
    # the first page also fills the caches of the site
    _queries(client, address)
    two = _queries(client, address)
    _varied_members(*varied, range(2, 20))

    twenty = _queries(client, address)

    assert len(_group_page(client, group).listed()) == 20
    assert len(twenty) == len(two), twenty
    assert len(_member_queries(twenty)) == 2


def test_a_large_group_page_only_counts_its_members(client, group, language,
                                                    formal):
    """Over 25 memberships the page of the group reads only the count."""
    _many(group, language, formal, 26)

    queries = _queries(client, '/group/%d/' % group.id)

    assert len(_member_queries(queries)) == 1


# Downloads.

@pytest.fixture
def downloaded(group, language, formal):
    """A group with a filled and an almost empty membership."""
    hero = _character(language, 'Test Hero & <b>Friend</b>',
                      disambiguation='Test Place',
                      year_first_published=1975)
    first = _membership(group, hero, formal, year_joined=1976,
                        year_joined_uncertain=True, year_left=1988,
                        notes='This & <b>that</b>')
    second = _membership(group, _character(language, 'Test Sidekick'),
                         formal)
    return group, [first.id, second.id]


def test_the_csv_of_the_shown_data(client, indexer, downloaded):
    """The CSV file holds the cells as plain text."""
    client.force_login(indexer)

    response = client.get(_address(downloaded[0]) + '?_export=csv')

    assert response.status_code == 200
    assert list(csv.reader(io.StringIO(
        response.content.decode('utf-8-sig')))) == [
        ['Character', 'Year Joined', 'Year Left', 'Membership Type',
         'Notes'],
        ['Test Hero & <b>Friend</b> [Test Place] (p. 1975) (Testish)',
         '1976?', '1988', 'test formal', 'This & <b>that</b>'],
        ['Test Sidekick (Testish)', '?', 'present', 'test formal', '']]


def test_the_json_of_the_shown_data(client, indexer, downloaded):
    """The JSON file holds the cells as plain text."""
    client.force_login(indexer)

    response = client.get(_address(downloaded[0]) + '?_export=json')

    assert response.status_code == 200
    first, second = json.loads(response.content)
    assert first == {
        'Character':
            'Test Hero & <b>Friend</b> [Test Place] (p. 1975) (Testish)',
        'Year Joined': '1976?', 'Year Left': '1988',
        'Membership Type': 'test formal', 'Notes': 'This & <b>that</b>'}
    # an empty note may be null or an empty text, never the word None
    assert second.pop('Notes') in (None, '')
    assert second == {
        'Character': 'Test Sidekick (Testish)', 'Year Joined': '?',
        'Year Left': 'present', 'Membership Type': 'test formal'}


def test_the_raw_downloads(client, indexer, downloaded):
    """The raw CSV and JSON files hold the two memberships."""
    client.force_login(indexer)
    group, ids = downloaded

    raw_csv = client.get(_address(group) + '?_export=db_csv')
    raw_json = client.get(_address(group) + '?_export=db_json')

    assert (raw_csv.status_code, raw_json.status_code) == (200, 200)
    lines = list(csv.reader(io.StringIO(
        raw_csv.getvalue().decode('utf-8-sig'))))
    assert [line[0] for line in lines[1:]] == [str(pk) for pk in ids]
    assert [row['id'] for row in json.loads(raw_json.content)] == ids


@pytest.mark.parametrize('export', ('csv', 'json', 'db_csv', 'db_json'))
def test_a_visitor_may_not_download(client, downloaded, export):
    """Without a login every download is refused."""
    response = client.get(
        _address(downloaded[0]) + '?_export=' + export)

    assert response.status_code == 403


# Deleted, empty and unknown records.

def test_a_deleted_character_is_not_a_member(client, group, language,
                                             formal):
    """It is not in the table, the list or the count of either page."""
    _many(group, language, formal, 25)
    _membership(group, _character(language, 'Test Ghost', deleted=True),
                formal)

    table = _table(client, group)
    page = _group_page(client, group)

    assert len(table.rows()) == 25
    assert 'Test Ghost (Testish)' not in [
        cells[0] for cells in table.texts()]
    _check_heading(table, '1 to 25 of 25 memberships', group,
                   'Test Group (Testish)')
    assert len(page.listed()) == 25
    assert 'Test Ghost' not in ' '.join(
        entry.text for entry in page.listed())


def test_a_deleted_character_blocks_the_deletion_of_its_group(
        client, group, language, formal):
    """Its membership still counts as a dependent of the group."""
    _membership(group, _character(language, 'Test Ghost', deleted=True),
                formal)

    assert group.has_dependents() is True


def test_a_group_with_only_a_deleted_character_shows_no_members(
        client, group, language, formal):
    """Its page has no heading and no link, as without members."""
    _membership(group, _character(language, 'Test Ghost', deleted=True),
                formal)

    page = _group_page(client, group)

    assert HEADING not in [heading.text for heading in page.find('h3')]
    assert page.top_links()[-1][1] == 'Sequences List'


def test_the_table_of_a_group_without_members(client, group):
    """The table of a group without members says so."""
    response = client.get(_address(group))

    assert response.status_code == 200
    content = response.content.decode()
    assert 'No memberships found.' in content
    assert _Page(content).rows() == []


def test_the_table_of_a_deleted_group(client, language):
    """A deleted group sends to its change history."""
    group = _group(language, deleted=True)

    response = client.get(_address(group))

    assert response.status_code == 302
    assert response['Location'] == reverse(
        'change_history', kwargs={'model_name': 'group', 'id': group.id})


def test_the_table_of_an_unknown_group(client, group):
    """An id that no group has is not found, one that a group has is."""
    assert client.get(_address(group)).status_code == 200

    response = client.get('/group/%d/members/' % (group.id + 1000))

    assert response.status_code == 404
