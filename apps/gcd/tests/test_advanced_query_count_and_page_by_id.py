"""
Checks how an Advanced Query filters out deleted rows, counts its
results and reads the rows of a results page.

- The table that the search runs against is filtered once, by the
  exclude of its deleted rows; a table reached through a chain of
  required ForeignKeys (the series of an issue, the publisher of a
  series) is filtered with "not deleted"; every other joined table
  is filtered with "deleted < True", which there means "a not deleted
  row matches", as "deleted = False" did.
- The count reads only the id of each result.
- The series, issue and story pages read the ids of their rows first,
  then the rows by id, so the paginated query carries no long text
  column of the rows.
"""

import re

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Brand, BrandGroup, Cover, IndiciaPublisher,
                             Issue, Publisher, Series, Story, StoryType)
from apps.gcd.views import search, search_preview
from apps.stddata.models import Country, Language

TARGET_MODELS = {
    'publisher': Publisher, 'brand_group': BrandGroup,
    'brand_emblem': Brand, 'indicia_publisher': IndiciaPublisher,
    'series': Series, 'issue': Issue, 'cover': Cover,
    'issue_cover': Cover, 'sequence': Story,
}

# One form field for the table of each kind of search field.
FIELD_OF_TABLE = {
    'publisher': 'pub_name', 'brand_group': 'brand_group',
    'brand_emblem': 'brand_emblem',
    'indicia_publisher': 'indicia_publisher', 'series': 'series',
    'issue': 'price', 'sequence': 'title',
}

# The searched table, by target, that is reached through required
# ForeignKeys only: Series.publisher, Issue.series, Story.issue,
# Cover.issue, BrandGroup.parent, IndiciaPublisher.parent.
NOT_DELETED = {
    ('brand_group', 'publisher'), ('indicia_publisher', 'publisher'),
    ('series', 'publisher'),
    ('issue', 'publisher'), ('issue', 'series'),
    ('cover', 'publisher'), ('cover', 'series'), ('cover', 'issue'),
    ('issue_cover', 'publisher'), ('issue_cover', 'series'),
    ('issue_cover', 'issue'),
    ('sequence', 'publisher'), ('sequence', 'series'),
    ('sequence', 'issue'),
}


def _flat(sql):
    """Return the query in lower case without quotes around names."""
    return sql.lower().replace('`', '').replace('"', '')


def _request(**values):
    """Return an anonymous GET request of an Advanced Query."""
    request = RequestFactory().get(reverse('process_advanced_search'),
                                   dict(method='icontains', **values))
    request.user = AnonymousUser()
    return request


# The pairs that the form refuses: an indicia publisher has no brand
# and a brand no indicia publisher.
REFUSED = {
    ('brand_group', 'indicia_publisher'),
    ('brand_emblem', 'indicia_publisher'),
    ('indicia_publisher', 'brand_group'),
    ('indicia_publisher', 'brand_emblem'),
}


def _pairs():
    """Return every (target, searched table) pair that the form runs."""
    return [(target, table) for target in TARGET_MODELS
            for table in FIELD_OF_TABLE if (target, table) not in REFUSED]


@pytest.mark.django_db
@pytest.mark.parametrize(('target', 'table'), sorted(REFUSED))
def test_the_form_refuses_the_brand_and_indicia_pairs(target, table):
    """
    The pairs left out of the next test run no query: the form refuses
    them.
    """
    with pytest.raises(search.ViewTerminationError):
        search.do_advanced_search(
            _request(target=target, **{FIELD_OF_TABLE[table]: 'Fixture'}))


@pytest.mark.django_db
@pytest.mark.parametrize(('target', 'table'), _pairs())
def test_each_searched_table_filters_its_deleted_rows_once(target, table):
    """
    The SQL of an Advanced Query has no "deleted = False" on the table
    of its target, which the exclude of its deleted rows already filters
    ("NOT (deleted = True)"). A searched table reached through required
    ForeignKeys only is filtered with "NOT (deleted = True)", in the same
    query, with no subquery and no "IS NULL". Every other searched table
    is filtered with "deleted < True": no "deleted = False" is left.
    """
    own = TARGET_MODELS[target]._meta.db_table
    items, _ = search.do_advanced_search(
        _request(target=target, **{FIELD_OF_TABLE[table]: 'Fixture'}))
    sql = _flat(str(items.query))
    equal = re.findall(r'(\w+)\.deleted = false', sql)
    negated = re.findall(r'not \((\w+)\.deleted = true\)', sql)
    ranged = re.findall(r'(\w+)\.deleted < true', sql)

    assert own not in equal, sql
    assert sql.count('select ') == 1, sql
    assert 'deleted is null' not in sql, sql
    joined = TARGET_MODELS[table]._meta.db_table
    assert equal == [], sql
    if (target, table) in NOT_DELETED:
        assert sorted(negated) == sorted([own, joined]), sql
        assert ranged == [], sql
    elif search.compute_prefix(target, table) == '':
        assert negated == [own], sql
        assert ranged == [], sql
    else:
        assert negated == [own], sql
        assert ranged == [joined], sql


@pytest.fixture
def place(db):
    """A country and a language for the fixtures."""
    country = Country.objects.get_or_create(
        code='xq', defaults={'name': 'Testland Q'})[0]
    language = Language.objects.get_or_create(
        code='zzq', defaults={'name': 'Testish Q'})[0]
    return country, language


def _publisher(place, name):
    """Make a publisher."""
    return Publisher.objects.create(name=name, country=place[0],
                                    year_began=1950)


def _series(place, publisher, name, year=1960, **values):
    """Make a series of the publisher."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=year, publisher=publisher,
        country=place[0], language=place[1], **values)


def _page(client, **values):
    """Return the response and the captured SQL of a results page."""
    with CaptureQueriesContext(connection) as captured:
        response = client.get(reverse('process_advanced_search'),
                              dict(method='icontains', **values))
    assert response.status_code == 200
    return response, [_flat(query['sql']) for query in captured]


def _rows(response):
    """Return the records of the rows of the page."""
    return [row.record for row in response.context['table'].paginated_rows]


@pytest.mark.django_db
def test_an_issue_of_a_deleted_series_is_not_found(client, place):
    """
    Guard: an issue search by series name lists and counts only the
    issues of the series that is not deleted, not the live issue of a
    deleted series with a matching name.
    """
    publisher = _publisher(place, 'Deleted Series Publisher')
    kept = Issue.objects.create(
        series=_series(place, publisher, 'Kept Fixture Series'),
        number='1', sort_code=1)
    Issue.objects.create(
        series=_series(place, publisher, 'Gone Fixture Series',
                       deleted=True),
        number='1', sort_code=1)

    response, _ = _page(client, target='issue', series='Fixture Series')

    assert response.context['page'].paginator.count == 1
    assert [row.pk for row in _rows(response)] == [kept.pk]


@pytest.mark.django_db
def test_a_publisher_with_a_deleted_series_is_still_found(client, place):
    """
    Guard: a publisher search by series name finds a publisher by its
    series that is not deleted, also when another of its series with a
    matching name is deleted. A publisher whose only matching series is
    deleted is not found.
    """
    found = _publisher(place, 'Live And Deleted Series Publisher')
    _series(place, found, 'Shared Fixture Name')
    _series(place, found, 'Shared Fixture Name Old', deleted=True)
    other = _publisher(place, 'Only Deleted Series Publisher')
    _series(place, other, 'Shared Fixture Name', deleted=True)

    response, _ = _page(client, target='publisher',
                        series='Shared Fixture Name')

    assert response.context['page'].paginator.count == 1
    assert [row.pk for row in _rows(response)] == [found.pk]


@pytest.mark.django_db
def test_an_issue_of_a_deleted_indicia_publisher_is_not_found(client,
                                                              place):
    """
    Guard: an issue search by indicia publisher name lists the issue of
    the live indicia publisher, not the issue of a deleted one with the
    same name, nor an issue without indicia publisher.
    """
    publisher = _publisher(place, 'Imprint Fixture Publisher')
    series = _series(place, publisher, 'Imprint Fixture Series')
    live, gone = [
        IndiciaPublisher.objects.create(
            parent=publisher, country=place[0], name='Fixture Imprint',
            year_began=1950, deleted=deleted)
        for deleted in (False, True)]
    kept = Issue.objects.create(series=series, number='1', sort_code=1,
                                indicia_publisher=live)
    Issue.objects.create(series=series, number='2', sort_code=2,
                         indicia_publisher=gone)
    Issue.objects.create(series=series, number='3', sort_code=3)

    response, _ = _page(client, target='issue',
                        indicia_publisher='Fixture Imprint')

    assert response.context['page'].paginator.count == 1
    assert [row.pk for row in _rows(response)] == [kept.pk]


@pytest.mark.django_db
@pytest.mark.parametrize('target', ['issue', 'cover', 'issue_cover'])
def test_an_issue_whose_matching_story_is_deleted_is_not_found(
        client, place, target):
    """
    Guard: an issue or cover search by story title lists the issue (or
    its cover) with a live story of that title, not the issue whose only
    story of that title is deleted.
    """
    publisher = _publisher(place, 'Deleted Story Publisher')
    series = _series(place, publisher, 'Deleted Story Series')
    story_type = StoryType.objects.get(name='cover')
    kept, gone = [Issue.objects.create(series=series, number=str(number),
                                       sort_code=number)
                  for number in (1, 2)]
    for issue, deleted in ((kept, False), (gone, True)):
        Cover.objects.create(issue=issue)
        Story.objects.create(issue=issue, type=story_type,
                             sequence_number=0, deleted=deleted,
                             title='Fixture Matching Story')

    response, _ = _page(client, target=target,
                        title='Fixture Matching Story')

    rows = _rows(response)
    if target != 'issue':
        rows = [cover.issue for cover in rows]
    assert response.context['page'].paginator.count == 1
    assert [row.pk for row in rows] == [kept.pk]


@pytest.mark.django_db
def test_a_series_whose_matching_issue_is_deleted_is_not_found(client,
                                                               place):
    """
    Guard: a series search by issue notes lists the series with a live
    issue of those notes, not the series whose only issue of those notes
    is deleted (its other issue is live, without the notes).
    """
    publisher = _publisher(place, 'Deleted Issue Publisher')
    kept, gone = [_series(place, publisher, name)
                  for name in ('Kept Notes Series', 'Gone Notes Series')]
    Issue.objects.create(series=kept, number='1', sort_code=1,
                         notes='Fixture Matching Note')
    Issue.objects.create(series=gone, number='1', sort_code=1,
                         notes='Fixture Matching Note', deleted=True)
    Issue.objects.create(series=gone, number='2', sort_code=2)

    response, _ = _page(client, target='series',
                        issue_notes='Fixture Matching Note')

    assert response.context['page'].paginator.count == 1
    assert [row.pk for row in _rows(response)] == [kept.pk]


@pytest.fixture
def counted(place):
    """
    Two series with the same name of one publisher: three issues, four
    stories and three covers. Return the expected count of each target.
    """
    publisher = _publisher(place, 'Count By Id Publisher')
    story_type = StoryType.objects.get(name='cover')
    first, second = [_series(place, publisher, 'Count By Id Series')
                     for _ in range(2)]
    issues = [Issue.objects.create(series=series, number=str(number),
                                   sort_code=number)
              for series, number in ((first, 1), (first, 2), (second, 1))]
    for issue in issues:
        Cover.objects.create(issue=issue)
        Story.objects.create(issue=issue, type=story_type,
                             sequence_number=0)
    Story.objects.create(issue=issues[0], type=story_type,
                         sequence_number=1)
    return {'publisher': 1, 'series': 2, 'issue': 3, 'sequence': 4,
            'cover': 3, 'issue_cover': 3}


@pytest.mark.django_db
@pytest.mark.parametrize('target', ['publisher', 'series', 'issue',
                                    'sequence', 'cover', 'issue_cover'])
def test_the_count_reads_only_the_ids(client, counted, target):
    """
    The count of the results of an Advanced Query is one COUNT over the
    distinct ids of the target rows, not over all their columns. The
    issue target already counted this way: it is a guard. The story
    target counts the distinct ids that it reads once for the count
    and the page, at most one past the results limit (S1056), so it
    sends no COUNT.
    """
    table = TARGET_MODELS[target]._meta.db_table

    response, queries = _page(client, target=target,
                              series='Count By Id Series')

    assert response.context['page'].paginator.count == counted[target]
    counts = [sql for sql in queries
              if sql.startswith('select count(*) from (select distinct')]
    if target == 'sequence':
        assert not counts, counts
        limit = search_preview.ISSUE_RESULT_LIMIT + 1
        counts = [sql for sql in queries
                  if sql.startswith('select distinct')
                  and sql.endswith(f' limit {limit}')]
        assert len(counts) == 1, queries
        assert re.match(rf'select distinct {table}\.id'
                        r'(?:\s+as\s+\w+)?\s+from\b',
                        counts[0]), counts[0]
        return
    assert len(counts) == 1, queries
    assert re.match(r'select count\(\*\) from \(select distinct '
                    rf'{table}\.id(?:\s+as\s+\w+)?\s+from\b',
                    counts[0]), counts[0]


def _wide(model):
    """Return the text columns of the model."""
    return [field.column for field in model._meta.concrete_fields
            if field.get_internal_type() == 'TextField']


def _page_reads(queries, table):
    """
    Return the paginated query of the table (LIMIT 101) and the other
    queries that read rows of the table by their ids. The paginated
    query of the stories reads among the ids of the matching stories
    (S1056), so it can hold a list of ids too.
    """
    paginated = [sql for sql in queries
                 if re.match(rf'select .* from {table}\b', sql)
                 and 'limit 101' in sql]
    by_id = [sql for sql in queries
             if re.match(rf'select .* from {table}\b', sql)
             and f'{table}.id in (' in sql and sql not in paginated]
    return paginated, by_id


@pytest.fixture
def ordered_series(place):
    """
    Three series with different names, years, issue counts and
    publishers, each with an issue as its first and last issue, as the
    Published column shows them. Return them by letter. Each series
    ends in the year of its last issue, so the Published column needs
    no query of its own (Series.read_dated_ends) and the only query
    that reads series by id is the one of the page.
    """
    rows = {}
    for letter, year, issues, publisher in (('A', 1990, 5, 'Pub Z'),
                                            ('B', 1970, 1, 'Pub X'),
                                            ('C', 1980, 9, 'Pub Y')):
        series = _series(
            place, _publisher(place, f'Page Order {publisher}'),
            f'Page Order {letter}', year=year)
        issue = Issue.objects.create(series=series, number='1',
                                     sort_code=1,
                                     key_date=f'{year}-01-00')
        Series.objects.filter(pk=series.pk).update(
            issue_count=issues, first_issue=issue, last_issue=issue,
            year_ended=year)
        rows[letter] = series
    return rows


@pytest.mark.django_db
@pytest.mark.parametrize(('sort', 'order'), [
    (None, 'ABC'), ('issue_count', 'BAC'), ('-issue_count', 'CAB'),
    ('publisher', 'BCA'), ('year_began', 'BCA'),
])
def test_the_series_page_reads_its_rows_by_id(client, ordered_series,
                                              sort, order):
    """
    A series results page reads the ids of its rows in the paginated
    query, without the text columns of the series such as notes, then
    the rows by id in one query. The rows keep the order of the form
    (series name, then date) and of each sorted column.
    """
    values = dict(target='series', series='Page Order', order1='series',
                  order2='date')
    if sort:
        values['sort'] = sort

    response, queries = _page(client, **values)

    assert [row.pk for row in _rows(response)] == [
        ordered_series[letter].pk for letter in order]
    paginated, by_id = _page_reads(queries, 'gcd_series')
    assert len(paginated) == 1, queries
    select = paginated[0].split(' from ', 1)[0]
    for column in _wide(Series):
        assert f'gcd_series.{column}' not in select, select
    assert len(by_id) == 1, queries


def _all_pages(client, values):
    """Return the ids of the rows of pages 1 and 2 of a search."""
    ids = []
    for number in (1, 2):
        response, _ = _page(client, page=number, **values)
        ids.extend(row.pk for row in _rows(response))
    return ids


@pytest.mark.django_db
def test_two_series_pages_list_each_series_once(client, place):
    """
    Guard: 101 series with the same name and year run over two pages;
    the two pages list each series once.
    """
    publisher = _publisher(place, 'Paged Series Publisher')
    Series.objects.bulk_create([
        Series(name='Paged Series', sort_name='Paged Series',
               year_began=1960, publisher=publisher, country=place[0],
               language=place[1])
        for _ in range(101)])
    expected = set(Series.objects.filter(name='Paged Series')
                   .values_list('pk', flat=True))

    ids = _all_pages(client, dict(target='series', series='Paged Series',
                                  order1='series', order2='date'))

    assert len(ids) == len(expected) == 101
    assert set(ids) == expected


@pytest.mark.django_db
def test_the_story_pages_read_their_rows_by_id(client, place):
    """
    The story results pages read the ids of their rows in the paginated
    query, without the text columns of the stories such as synopsis,
    then the rows by id in one query, with their issue, series,
    publisher and type. 101 stories run over two pages, which list each
    story once.
    """
    series = _series(place, _publisher(place, 'Paged Story Publisher'),
                     'Paged Story Series')
    issue = Issue.objects.create(series=series, number='1', sort_code=1)
    story_type = StoryType.objects.get(name='cover')
    Story.objects.bulk_create([
        Story(issue=issue, type=story_type, sequence_number=number,
              title='Paged Fixture Story')
        for number in range(101)])
    expected = set(Story.objects.filter(title='Paged Fixture Story')
                   .values_list('pk', flat=True))
    values = dict(target='sequence', title='Paged Fixture Story',
                  order1='series', order2='date')

    response, queries = _page(client, **values)

    paginated, by_id = _page_reads(queries, 'gcd_story')
    assert len(paginated) == 1, queries
    select = paginated[0].split(' from ', 1)[0]
    for column in _wide(Story):
        assert f'gcd_story.{column}' not in select, select
    assert len(by_id) == 1, queries
    for joined in ('gcd_issue', 'gcd_series', 'gcd_publisher',
                   'gcd_story_type'):
        assert f'join {joined} ' in by_id[0], by_id[0]
    rows = _rows(response)
    assert rows[0].issue.series.publisher.name == 'Paged Story Publisher'
    ids = _all_pages(client, values)
    assert len(ids) == len(expected) == 101
    assert set(ids) == expected


@pytest.mark.django_db
def test_a_story_text_credit_search_with_linked_credits_runs(client, place):
    """
    Guard: a story search by a text credit alone, with linked and text
    credits, finds the story with that text credit. The story table then
    has no other search term, so the linked half of the search has no
    other condition.
    """
    series = _series(place, _publisher(place, 'Credit Fixture Publisher'),
                     'Credit Fixture Series')
    issue = Issue.objects.create(series=series, number='1', sort_code=1)
    story = Story.objects.create(
        issue=issue, type=StoryType.objects.get(name='cover'),
        sequence_number=0, script='Fixture Text Writer')

    response, _ = _page(client, target='sequence',
                        script='Fixture Text Writer', credit_is_linked='True')

    assert [row.pk for row in _rows(response)] == [story.pk]


@pytest.mark.django_db
def test_an_issue_editing_search_with_linked_credits_runs(client, place):
    """
    Guard: an issue search by issue editing alone, with linked and text
    credits, finds the issue with that text credit. The issue table then
    has no other search term, so the linked half of the search has no
    other condition.
    """
    series = _series(place, _publisher(place, 'Editing Fixture Publisher'),
                     'Editing Fixture Series')
    issue = Issue.objects.create(series=series, number='1', sort_code=1,
                                 editing='Fixture Text Editor')

    response, _ = _page(client, target='issue',
                        issue_editing='Fixture Text Editor',
                        credit_is_linked='True')

    assert [row.pk for row in _rows(response)] == [issue.pk]
