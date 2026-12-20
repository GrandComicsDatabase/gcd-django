# -*- coding: utf-8 -*-
"""
The creator lists (creators and creator names of a publisher, series,
feature, character, group, creator and story arc, and the creator search)
have a stable order: their paginator gets an ordered list, so Django gives
no UnorderedObjectListWarning, in every sorting the creators that are
equal in all the sort columns are listed by id, so each creator shows on
exactly one page, each sorting follows its direction, and the lists
open sorted by creator name and show this sorting in the header.
"""
import re
import warnings

import pytest
from django.core.paginator import UnorderedObjectListWarning
from django.urls import reverse

from apps.gcd.models import (CreditType, Feature, FeatureNameDetail,
                             FeatureType, Issue, Publisher, Series, Story,
                             StoryArc, StoryCredit, StoryType)
from apps.gcd.models.character import (Character, CharacterNameDetail,
                                       Group, GroupNameDetail)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.story import StoryCharacter, StoryGroup
from apps.stddata.models import Country, Date, Language, Script

# more equal creators than the 100 rows of a page, so each list has two
TWINS = 101
SCRIPT = 1
CREATOR_SORTS = ['', 'creator', '-creator', 'first_credit',
                 '-first_credit', 'issue_count', '-issue_count']
NAME_SORTS = CREATOR_SORTS + ['detail_name', '-detail_name']
SEARCH_SORTS = ['', 'creator', '-creator', 'date_of_birth',
                '-date_of_birth', 'issue_count', '-issue_count']
# the lists whose table the view gave the default order 'name'
NAME_DEFAULT_VIEWS = ['publisher_creator_names', 'feature_creator_names',
                      'character_creator_names', 'group_creator_names',
                      'group_creators']
# every creator list, by its URL name, for the paginator warning
ALL_VIEWS = ['publisher_creators', 'publisher_creator_names',
             'series_creators', 'series_creator_names',
             'feature_creators', 'feature_creator_names',
             'character_creators', 'character_creator_names',
             'group_creators', 'group_creator_names',
             'creator_creators', 'story_arc_creators', 'creator_by_name']


def _creator(name, stories):
    """
    Create a creator with one official name, born on 1 January 1950, and
    give the name a script credit on each of the stories. Return the
    creator and its name.
    """
    creator = Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create(year='1950', month='01', day='01'),
        death_date=Date.objects.create())
    creator_name = CreatorNameDetail.objects.create(
        name=name, sort_name=name, creator=creator, is_official_name=True,
        in_script=Script.objects.get(id=Script.LATIN_PK))
    credit_type = CreditType.objects.get_or_create(
        id=SCRIPT, defaults={'name': 'script', 'sort_code': SCRIPT})[0]
    for story in stories:
        StoryCredit.objects.create(creator=creator_name, story=story,
                                   credit_type=credit_type)
    return creator, creator_name


@pytest.fixture
def creator_list(db):
    """
    One comic story, with a feature, a character, a group and a story arc,
    credited to TWINS creators equal in name, birth date, first credit and
    issue count, to a creator whose name sorts after them, created first,
    and to one whose name sorts before them, created last, so that the id
    order differs from the name order. All of them also share a story of
    another series with a host creator, whose co-creators they are.
    Return the objects of the lists,
    the ids of the equal creators and of their names, and the first and
    last creator and name by name.
    """
    Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})
    language = Language.objects.get_or_create(
        code='en', defaults={'name': 'English'})[0]
    country = Country.objects.create(code='cco', name='Country Order')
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
    feature = Feature.objects.create(
        name='Feature Order', sort_name='Feature Order', genre='',
        notes='', language=language,
        feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'Feature'})[0])
    story.feature_name.add(FeatureNameDetail.objects.create(
        feature=feature, name=feature.name, sort_name=feature.name,
        is_official_name=True))
    character = Character.objects.create(
        name='Character Order', sort_name='Character Order',
        language=language)
    StoryCharacter.objects.create(
        story=story, character=CharacterNameDetail.objects.create(
            name=character.name, sort_name=character.name,
            character=character, is_official_name=True))
    group = Group.objects.create(name='Group Order', sort_name='Group Order',
                                 language=language)
    StoryGroup.objects.create(
        story=story, notes='', group_name=GroupNameDetail.objects.create(
            name=group.name, sort_name=group.name, group=group,
            is_official_name=True))
    story_arc = StoryArc.objects.create(
        name='Arc Order', sort_name='Arc Order', language=language,
        description='', notes='')
    story.story_arc.add(story_arc)
    # the co-creators of this creator, in another series of another
    # publisher, are the creators of the lists
    host_series = Series.objects.create(
        name='Host Series', sort_name='Host Series', year_began=1950,
        country=country, language=language,
        publisher=Publisher.objects.create(name='Host Publisher',
                                           country=country,
                                           year_began=1950),
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    host_story = Story.objects.create(
        issue=Issue.objects.create(number='1', series=host_series,
                                   sort_code=0, publication_date='1950',
                                   key_date='1950-01-00'),
        sequence_number=0, title='Host Story',
        type=StoryType.objects.get(name='comic story'))
    host = _creator('Host Order', [host_story])[0]
    last, last_name = _creator('Ordertest Zebra', [story, host_story])
    twins = [_creator('Ordertest Twin', [story, host_story])
             for _ in range(TWINS)]
    first, first_name = _creator('Ordertest Aardvark', [story, host_story])
    return {
        'kwargs': {
            'publisher': {'publisher_id': publisher.id},
            'series': {'series_id': series.id},
            'feature': {'feature_id': feature.id},
            'character': {'character_id': character.id},
            'group': {'group_id': group.id},
            'creator': {'creator_id': host.id},
            'story_arc': {'story_arc_id': story_arc.id},
        },
        'creators': {'twins': [t[0].id for t in twins], 'first': first.id,
                     'last': last.id},
        'names': {'twins': [t[1].id for t in twins], 'first': first_name.id,
                  'last': last_name.id},
    }


def _url(creator_list, view):
    """Return the address of the creator list of the view."""
    if view == 'creator_by_name':
        return reverse(view, kwargs={'creator_name': 'Ordertest'})
    kind = view.split('_creator')[0]
    return reverse(view, kwargs=creator_list['kwargs'][kind])


def _page(client, url, sort, page):
    """
    Return the response of a page of the creator list at url in the given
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
    """Return the ids of the rows of the shown page, in order."""
    return [row.record.id for row in response.context['table'].paginated_rows]


def _both_pages(client, url, sort):
    """Return the ids of the rows of the first two pages, in order."""
    return (_rows(_page(client, url, sort, 1)[0])
            + _rows(_page(client, url, sort, 2)[0]))


def _expected(creator_list, view):
    """Return the creators or the creator names the list shows."""
    if 'creator_names' in view:
        return creator_list['names']
    return creator_list['creators']


def _assert_each_row_once(rows, expected):
    """
    The rows hold each expected row once and the equal rows follow each
    other by id.
    """
    twins = expected['twins']
    assert sorted(rows) == sorted(twins + [expected['first'],
                                           expected['last']])
    assert [row for row in rows if row in twins] == twins


@pytest.mark.parametrize('view', ALL_VIEWS)
def test_creator_list_gives_no_unordered_warning(client, creator_list,
                                                 view):
    """
    The paginator of each creator list gets an ordered list: Django gives
    no UnorderedObjectListWarning.
    """
    _, caught = _page(client, _url(creator_list, view), '', 1)

    assert not [w for w in caught
                if issubclass(w.category, UnorderedObjectListWarning)]


@pytest.mark.parametrize('sort', CREATOR_SORTS)
def test_series_creators_pages_do_not_overlap(client, creator_list, sort):
    """
    In each sorting the two pages of the creators of a series list each
    creator once, and the equal creators follow each other by id.
    """
    rows = _both_pages(client, _url(creator_list, 'series_creators'), sort)

    _assert_each_row_once(rows, creator_list['creators'])


@pytest.mark.parametrize('sort', NAME_SORTS)
def test_series_creator_names_pages_do_not_overlap(client, creator_list,
                                                   sort):
    """
    In each sorting the two pages of the creator names of a series list
    each name once, and the equal names follow each other by id.
    """
    rows = _both_pages(client, _url(creator_list, 'series_creator_names'),
                       sort)

    _assert_each_row_once(rows, creator_list['names'])


@pytest.mark.parametrize('sort', SEARCH_SORTS)
def test_creator_search_pages_do_not_overlap(client, creator_list, sort):
    """
    In each sorting the two pages of a creator name search list each
    creator once, and the equal creators follow each other by id.
    """
    rows = _both_pages(client, _url(creator_list, 'creator_by_name'), sort)

    _assert_each_row_once(rows, creator_list['creators'])


@pytest.mark.parametrize('view', NAME_DEFAULT_VIEWS)
def test_creator_list_opens_sorted_by_name(client, creator_list, view):
    """
    Opened without a sorting, the list is sorted by creator name: the
    creator whose name sorts first opens the first page, the one whose
    name sorts last closes the second page, and each row shows once.
    """
    url = _url(creator_list, view)
    expected = _expected(creator_list, view)
    first_page = _rows(_page(client, url, '', 1)[0])
    second_page = _rows(_page(client, url, '', 2)[0])

    assert first_page[0] == expected['first']
    assert second_page[-1] == expected['last']
    _assert_each_row_once(first_page + second_page, expected)


@pytest.mark.parametrize('sort', ['issue_count', '-issue_count'])
@pytest.mark.parametrize('view', ['series_creators', 'series_creator_names',
                                  'creator_by_name'])
def test_equal_issue_counts_follow_the_name(client, creator_list, view,
                                            sort):
    """
    Sorted by the Issues column, in either direction, the rows with the
    same issue count follow by name and then by id: here all rows have
    one count, so the creator whose name sorts first opens the first page
    and the one whose name sorts last closes the second page.
    """
    url = _url(creator_list, view)
    expected = _expected(creator_list, view)
    first_page = _rows(_page(client, url, sort, 1)[0])
    second_page = _rows(_page(client, url, sort, 2)[0])

    assert first_page[0] == expected['first']
    assert second_page[-1] == expected['last']
    _assert_each_row_once(first_page + second_page, expected)


@pytest.fixture
def ranked_list(creator_list):
    """
    The lists of creator_list, with a second issue of the series. Its
    story has the same feature, character, group and story arc, and two
    script credits of the creator whose name sorts last: one with the
    official name, one with a second name that sorts before all others.
    Thus this creator has more issues than all others, and its second
    name sorts first by used name but last by creator name.
    Return creator_list with the id of the second name.
    """
    story = Story.objects.get(title='Story Order')
    second_story = Story.objects.create(
        issue=Issue.objects.create(number='2', series=story.issue.series,
                                   sort_code=1, publication_date='1950',
                                   key_date='1950-02-00'),
        sequence_number=0, title='Story Order Two', type=story.type)
    second_story.feature_name.add(story.feature_name.get())
    second_story.story_arc.add(story.story_arc.get())
    StoryCharacter.objects.create(
        story=second_story,
        character=story.appearing_characters.get().character)
    StoryGroup.objects.create(
        story=second_story, notes='',
        group_name=story.appearing_groups.get().group_name)
    last_name = CreatorNameDetail.objects.get(
        id=creator_list['names']['last'])
    second_name = CreatorNameDetail.objects.create(
        name='Ordertest Aaa', sort_name='Ordertest Aaa',
        creator=last_name.creator, is_official_name=False,
        in_script=last_name.in_script)
    credit_type = CreditType.objects.get(id=SCRIPT)
    for name in [last_name, second_name]:
        StoryCredit.objects.create(creator=name, story=second_story,
                                   credit_type=credit_type)
    creator_list['names']['second'] = second_name.id
    return creator_list


def _ranked(ranked_list, view, sort):
    """
    Return the rows, in full order, that the list of the view in ranked_list
    shows in the sorting by creator name or by the Issues column. The
    equal creators follow by id in both directions.
    """
    expected = _expected(ranked_list, view)
    twins, first, last = (expected['twins'], expected['first'],
                          expected['last'])
    if 'creator_names' not in view:
        return {'creator': [first] + twins + [last],
                '-creator': [last] + twins + [first],
                'issue_count': [first] + twins + [last],
                '-issue_count': [last, first] + twins}[sort]
    second = expected['second']
    return {'creator': [first] + twins + [last, second],
            '-creator': [last, second] + twins + [first],
            'issue_count': [second, first] + twins + [last],
            '-issue_count': [last, second, first] + twins}[sort]


@pytest.mark.parametrize('sort', ['creator', '-creator', 'issue_count',
                                  '-issue_count'])
@pytest.mark.parametrize('view', ['series_creators', 'series_creator_names',
                                  'creator_by_name'])
def test_sort_follows_the_direction(client, ranked_list, view, sort):
    """
    Sorted by creator name or by the Issues column, the list follows the
    direction of the sorting: the creator with the most issues comes
    first in the descending Issues sort and last in the ascending one,
    and the descending name sort is the ascending one reversed, the
    equal creators by id.
    """
    rows = _both_pages(client, _url(ranked_list, view), sort)

    assert rows == _ranked(ranked_list, view, sort)


@pytest.mark.parametrize('view', NAME_DEFAULT_VIEWS[:4])
def test_creator_names_open_sorted_by_creator_name(client, ranked_list,
                                                   view):
    """
    Opened without a sorting, a list of the names that the creators used
    is sorted by creator name, not by used name: the second name of the
    creator whose name sorts last comes after the official name of that
    creator, at the end of the list.
    """
    rows = _both_pages(client, _url(ranked_list, view), '')

    assert rows == _ranked(ranked_list, view, 'creator')


def _header(response, verbose_name):
    """Return the HTML of the header cell of the column verbose_name."""
    cells = re.findall(r'<th\b.*?</th>', response.content.decode(), re.S)
    return [cell for cell in cells if verbose_name in cell][0]


@pytest.mark.parametrize('view', NAME_DEFAULT_VIEWS)
def test_creator_list_marks_the_creator_name_sort(client, ranked_list,
                                                  view):
    """
    Opened without a sorting, the list shows its sorting by creator name
    as the series creator lists do: the Creator Name header has the up
    arrow, and its link sorts by creator name in descending order.
    """
    response = _page(client, _url(ranked_list, view), '', 1)[0]
    header = _header(response, 'Creator Name')

    assert '&#x25B2;' in header
    assert 'sort=-creator' in header
