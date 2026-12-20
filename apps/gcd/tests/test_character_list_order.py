# -*- coding: utf-8 -*-
"""
The Character Lists and Group Lists not covered by
test_feature_character_order.py have a stable order too: in every
sorting the rows that are equal in all the sort columns are listed by
id, so each row shows on exactly one page, and the views give their
paginator an ordered list, so Django gives no UnorderedObjectListWarning
and their database downloads list the equal rows by id.

The lists are those of a keyword (characters and groups), the Character
List of a creator, the Group List of a universe and of a character, and
for the warning the Character and Group Lists of a series, universe,
character, group and creator.
"""
import csv
import io
import json
import warnings

import pytest
from django.core.paginator import UnorderedObjectListWarning
from django.urls import reverse

from apps.gcd.models import CreditType, Issue, Publisher, Series, Story, \
                            StoryCredit, StoryType
from apps.gcd.models.character import Character, CharacterNameDetail, \
                                      Group, GroupNameDetail, Universe
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.story import StoryCharacter, StoryGroup
from apps.stddata.models import Country, Date, Language, Script

# more equal rows than the 100 rows of a page, so each list has two
TWINS = 101
SCRIPT = 1
# the keyword of the characters and groups equal in name, and the keyword
# of the characters equal in year that differ only in disambiguation
NAME_KEYWORD = 'Order Name'
YEAR_KEYWORD = 'Order Year'
NAME_SORTS = ['', 'name', '-name']
YEAR_SORTS = ['year_first_published', '-year_first_published']
FIRST_APPEARANCE_SORTS = ['first_appearance', '-first_appearance']

# the views that give generic_sortable_list a list for its paginator:
# URL name, URL argument and the key of the record in the fixture
WARNING_PAGES = [('series_characters', 'series_id', 'series'),
                 ('universe_characters', 'universe_id', 'universe'),
                 ('universe_groups', 'universe_id', 'universe'),
                 ('character_characters', 'character_id', 'hero'),
                 ('character_groups', 'character_id', 'hero'),
                 ('group_characters', 'group_id', 'team'),
                 ('creator_characters', 'creator_id', 'creator')]


def _character(name, language, year=1950, disambiguation=''):
    """Create a character with its official name, return both."""
    character = Character.objects.create(
        name=name, sort_name=name, language=language,
        year_first_published=year, disambiguation=disambiguation)
    name_detail = CharacterNameDetail.objects.create(
        name=name, sort_name=name, character=character,
        is_official_name=True)
    return character, name_detail


def _group(name, language):
    """Create a group with its official name, return both."""
    group = Group.objects.create(name=name, sort_name=name,
                                 language=language, year_first_published=1950)
    name_detail = GroupNameDetail.objects.create(
        name=name, sort_name=name, group=group, is_official_name=True)
    return group, name_detail


def _ordered_set(make):
    """
    Call make(name) for a row whose name sorts before the others, TWINS
    rows with the same name and a row whose name sorts after them. Return
    the first record, the ids of the equal records and the last record.
    """
    first = make('Aardvark')
    twins = [make('Twin').id for _ in range(TWINS)]
    last = make('Zebra')
    return {'first': first, 'twins': twins, 'last': last}


@pytest.fixture
def lists(db):
    """
    One comic story, credited to a creator, in a series. The characters
    of a name set (one that sorts first, TWINS equal in all the columns,
    one that sorts last) appear in it, in a universe, as members of a
    team. The groups of a name set appear in it as groups of the
    universe. The hero appears in a second story of the issue, as a
    member of each of these groups. The characters and groups of the
    name sets have the keyword NAME_KEYWORD. A year set of characters,
    not in the story, has the keyword YEAR_KEYWORD: TWINS of the same
    year, name and language that differ only in disambiguation, between
    one earlier and one later character.
    """
    language = Language.objects.get_or_create(
        code='en', defaults={'name': 'English'})[0]
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    credit_type = CreditType.objects.get_or_create(
        id=SCRIPT, defaults={'name': 'script', 'sort_code': SCRIPT})[0]
    country = Country.objects.create(code='qor', name='Country Order')
    publisher = Publisher.objects.create(name='Publisher Order',
                                         country=country, year_began=1950)
    series = Series.objects.create(
        name='Series Order', sort_name='Series Order', year_began=1950,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    issue = Issue.objects.create(number='1', series=series, sort_code=0,
                                 publication_date='1950',
                                 key_date='1950-01-00')
    story = Story.objects.create(
        issue=issue, sequence_number=0, title='Story Order',
        type=StoryType.objects.get(name='comic story'))
    creator = Creator.objects.create(
        gcd_official_name='Creator Order', sort_name='Creator Order',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    StoryCredit.objects.create(
        creator=CreatorNameDetail.objects.create(
            name=creator.gcd_official_name, creator=creator,
            in_script=script, is_official_name=True),
        story=story, credit_type=credit_type)
    universe = Universe.objects.create(name='Universe Order')
    hero, hero_name = _character('Hero Order', language)
    team, team_name = _group('Team Order', language)
    # the hero appears in a story of its own, without the credit, so it
    # is not a row of the Character List of the creator
    hero_story = Story.objects.create(
        issue=issue, sequence_number=1, title='Story Hero',
        type=story.type)
    hero_appearance = StoryCharacter.objects.create(
        character=hero_name, story=hero_story, universe=universe)

    def make_character(name):
        """A character of the story, member of the team, with keyword."""
        character, name_detail = _character('Character %s' % name,
                                            language)
        appearance = StoryCharacter.objects.create(
            character=name_detail, story=story, universe=universe)
        appearance.group_name.add(team_name)
        character.keywords.add(NAME_KEYWORD)
        return character

    def make_group(name):
        """A group of the story, with the hero as member, with keyword."""
        group, name_detail = _group('Group %s' % name, language)
        StoryGroup.objects.create(group_name=name_detail, story=story,
                                  universe=universe)
        hero_appearance.group_name.add(name_detail)
        group.keywords.add(NAME_KEYWORD)
        return group

    disambiguations = iter(range(TWINS + 2, 0, -1))

    def make_year_character(name):
        """
        A character with keyword YEAR_KEYWORD: the first one of 1940, the
        last one of 1960, the equal ones of 1950 with a disambiguation
        that sorts in the reverse order of their ids.
        """
        year = {'Aardvark': 1940, 'Zebra': 1960}.get(name, 1950)
        character, _ = _character(
            'Character Year', language, year=year,
            disambiguation='D %03d' % next(disambiguations))
        character.keywords.add(YEAR_KEYWORD)
        return character

    return {'series': series, 'creator': creator, 'universe': universe,
            'hero': hero, 'team': team,
            'characters': _ordered_set(make_character),
            'groups': _ordered_set(make_group),
            'year_characters': _ordered_set(make_year_character)}


def _get(client, url, sort, page):
    """
    Return the response of a page of the list at url in the given
    sorting, and the warnings it gave.
    """
    data = {'page': page}
    if sort:
        data['sort'] = sort
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        response = client.get(url, data)
    assert response.status_code == 200
    return response, caught


def _rows(response):
    """Return the ids of the records of the shown page, in order."""
    return [row.record.id for row in response.context['table'].paginated_rows]


def _assert_two_pages(client, url, sort, ordered_set):
    """
    The two pages of the list at url in the given sorting list each
    record of the set once, and the equal records follow each other by
    id.
    """
    rows = (_rows(_get(client, url, sort, 1)[0])
            + _rows(_get(client, url, sort, 2)[0]))
    twins = ordered_set['twins']

    assert sorted(rows) == sorted(twins + [ordered_set['first'].id,
                                           ordered_set['last'].id])
    assert [row for row in rows if row in twins] == twins


def _keyword_url(keyword, model_name):
    """Return the URL of the list of the keyword for the model."""
    return reverse('show_keyword', kwargs={'keyword': keyword,
                                           'model_name': model_name})


@pytest.mark.parametrize('sort', NAME_SORTS)
def test_keyword_characters_by_name_do_not_overlap(client, lists, sort):
    """The Character List of a keyword sorted by name."""
    _assert_two_pages(client, _keyword_url(NAME_KEYWORD, 'character'), sort,
                      lists['characters'])


@pytest.mark.parametrize('sort', YEAR_SORTS)
def test_keyword_characters_by_year_do_not_overlap(client, lists, sort):
    """
    The Character List of a keyword sorted by year: characters of the
    same year, name and language follow each other by id, whatever their
    disambiguation, which is not a column of this sorting.
    """
    _assert_two_pages(client, _keyword_url(YEAR_KEYWORD, 'character'), sort,
                      lists['year_characters'])


@pytest.mark.parametrize('sort', NAME_SORTS + YEAR_SORTS)
def test_keyword_groups_do_not_overlap(client, lists, sort):
    """The Group List of a keyword, sorted by name and by year."""
    _assert_two_pages(client, _keyword_url(NAME_KEYWORD, 'group'), sort,
                      lists['groups'])


@pytest.mark.parametrize('sort', ['first_credit', '-first_credit'])
def test_creator_characters_by_first_credit_do_not_overlap(client, lists,
                                                           sort):
    """The Character List of a creator sorted by first credit."""
    url = reverse('creator_characters',
                  kwargs={'creator_id': lists['creator'].id})
    _assert_two_pages(client, url, sort, lists['characters'])


@pytest.mark.parametrize('sort', FIRST_APPEARANCE_SORTS)
def test_universe_groups_by_first_appearance_do_not_overlap(client, lists,
                                                            sort):
    """The Group List of a universe sorted by first appearance."""
    url = reverse('universe_groups',
                  kwargs={'universe_id': lists['universe'].id})
    _assert_two_pages(client, url, sort, lists['groups'])


@pytest.mark.parametrize('sort', FIRST_APPEARANCE_SORTS)
def test_character_groups_by_first_appearance_do_not_overlap(client, lists,
                                                             sort):
    """The Group List of a character sorted by first appearance."""
    url = reverse('character_groups',
                  kwargs={'character_id': lists['hero'].id})
    _assert_two_pages(client, url, sort, lists['groups'])


@pytest.mark.parametrize(('url_name', 'argument', 'key'), WARNING_PAGES)
def test_list_gives_no_unordered_warning(client, lists, url_name, argument,
                                         key):
    """
    The paginator of the page gets an ordered list: Django gives no
    UnorderedObjectListWarning.
    """
    url = reverse(url_name, kwargs={argument: lists[key].id})
    _, caught = _get(client, url, '', 1)

    assert not [w for w in caught
                if issubclass(w.category, UnorderedObjectListWarning)]


# the same views, with the record whose list holds the equal rows of a
# name set: URL name, URL argument, record in the fixture, name set
DOWNLOAD_PAGES = [
    ('series_characters', 'series_id', ('series',), 'characters'),
    ('universe_characters', 'universe_id', ('universe',), 'characters'),
    ('universe_groups', 'universe_id', ('universe',), 'groups'),
    ('character_characters', 'character_id', ('characters', 'first'),
     'characters'),
    ('character_groups', 'character_id', ('hero',), 'groups'),
    ('group_characters', 'group_id', ('team',), 'characters'),
    ('creator_characters', 'creator_id', ('creator',), 'characters')]


@pytest.mark.parametrize('export', ['db_csv', 'db_json'])
@pytest.mark.parametrize(('url_name', 'argument', 'path', 'key'),
                         DOWNLOAD_PAGES)
def test_download_lists_equal_rows_by_id(client, lists, django_user_model,
                                         url_name, argument, path, key,
                                         export):
    """
    The database download of the list (db_csv, db_json) follows the
    order that the view gives its paginator: it holds each equal row of
    the name set, and the equal rows follow each other by id.
    """
    record = lists
    for step in path:
        record = record[step]
    client.force_login(django_user_model.objects.create_user(
        username='test_downloader', password='test-password'))
    url = reverse(url_name, kwargs={argument: record.id})
    response = client.get(url, {'_export': export})
    assert response.status_code == 200
    content = b''.join(response.streaming_content) \
        if response.streaming else response.content
    if export == 'db_json':
        ids = [row['id'] for row in json.loads(content)]
    else:
        # the file starts with a byte order mark, and its header holds
        # the verbose names of the fields ('ID' for the id)
        lines = csv.reader(io.StringIO(content.decode('utf-8-sig')))
        column = [name.lower() for name in next(lines)].index('id')
        ids = [int(line[column]) for line in lines]
    twins = lists[key]['twins']

    assert sorted(set(ids) & set(twins)) == twins
    assert [row for row in ids if row in twins] == twins
