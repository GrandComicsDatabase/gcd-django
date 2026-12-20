"""
Checks that the results of an Advanced Query come in one fixed order:
the order chosen in the form (First, Second and Third By), then the id
of the row, as the maintainer asked for paginated lists in #873
("order_by('sequence_number', 'id') gives a unique order"). Rows equal
on the chosen terms, such as series with the same name and year, then
have the same place on every page and in every download of the search.
"""

import csv
import io
import re

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.db.models import QuerySet
from django.test import RequestFactory
from django.urls import reverse

from apps.gcd.models import (Brand, BrandGroup, Cover, IndiciaPublisher,
                             Issue, Publisher, Series, Story, StoryType)
from apps.gcd.views.search import do_advanced_search
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

# More tied series than the 100 rows of a page, so that they run over
# onto the second page.
TIED_ROWS = 120


@pytest.fixture
def country(db):
    """A country for the publisher, the series and the user."""
    return Country.objects.get_or_create(
        code='zx', defaults={'name': 'Testland X'})[0]


@pytest.fixture
def language(db):
    """A language for the series and the user."""
    return Language.objects.get_or_create(
        code='zx', defaults={'name': 'Testish X'})[0]


@pytest.fixture
def member(country, language):
    """A signed-in user with a collection, who may download the results."""
    user = User.objects.create_user('aq_unique_order_member')
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Test scale'), default_language=language)
    return user


def _series(publisher, language, sort_name, year):
    """Make a series of the publisher, found by the words 'Tied Order'."""
    return Series.objects.create(
        name='Tied Order Series', sort_name=sort_name, year_began=year,
        country=publisher.country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates=str(year))


@pytest.fixture
def ordered_ids(country, language):
    """
    Make series found by one Advanced Query and return their ids in the
    order the results must list them: the series sorted last by name is
    made first and the one sorted first is made last, so their ids run
    against the form order; between them TIED_ROWS series with the same
    sort name and year, which only their ids can order.
    """
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1950)
    last = _series(publisher, language, 'Tied Order Series Z', 1950)
    tied = [_series(publisher, language, 'Tied Order Series M', 1960).id
            for _ in range(TIED_ROWS)]
    first = _series(publisher, language, 'Tied Order Series A', 1970)
    return [first.id] + sorted(tied) + [last.id]


# The form order of the series results: series name, then date.
QUERY = {'target': 'series', 'method': 'icontains', 'logic': 'False',
         'series': 'Tied Order', 'order1': 'series', 'order2': 'date'}


def _page_ids(client, page):
    """Return the ids of the series that a page of the results lists."""
    response = client.get(reverse('process_advanced_search'),
                          dict(QUERY, page=page))
    assert response.status_code == 200
    ids = []
    for found in re.findall(r'href="/series/(\d+)/"',
                            response.content.decode()):
        if int(found) not in ids:
            ids.append(int(found))
    return ids


@pytest.mark.django_db
def test_the_pages_list_tied_series_by_id(client, ordered_ids):
    """
    The two pages of the results list the series in the form order and
    the series of the same name and year by their id: each series once,
    the first 100 on the first page, the rest on the second.
    """
    first_page = _page_ids(client, 1)
    second_page = _page_ids(client, 2)

    assert first_page == ordered_ids[:100]
    assert second_page == ordered_ids[100:]


@pytest.mark.django_db
def test_the_csv_download_lists_the_rows_as_the_pages(client, member,
                                                      ordered_ids):
    """
    The CSV download of the results lists the series in the order of
    the pages: the form order, then the id.
    """
    client.force_login(member)

    response = client.get(reverse('process_advanced_search_csv'), QUERY)

    assert response.status_code == 200
    lines = list(csv.reader(io.StringIO(
        response.getvalue().decode('utf-8-sig'))))
    assert [int(line[0]) for line in lines[1:]] == ordered_ids


# For each target, a search that is valid on an empty catalog and the
# order its results must have: the terms of the chosen form order, then
# the id.
ORDERS = [
    ({'target': 'publisher', 'pub_name': 'x', 'order1': 'publisher',
      'order2': 'date'}, ['name', 'year_began', 'id']),
    ({'target': 'series', 'series': 'x', 'order1': 'series',
      'order2': 'date'}, ['sort_name', 'year_began', 'id']),
    ({'target': 'series', 'series': 'x'}, ['id']),
    ({'target': 'issue', 'series': 'x', 'order1': 'date'},
     ['key_date', 'sort_code', 'id']),
    ({'target': 'issue', 'series': 'x', 'order1': 'series',
      'order2': 'date'},
     ['series', 'sort_code', 'key_date', 'sort_code', 'id']),
    ({'target': 'sequence', 'title': 'x', 'order1': 'series',
      'order2': 'date'}, ['issue__series', 'issue__key_date', 'id']),
    ({'target': 'cover', 'series': 'x', 'order1': 'series',
      'order2': 'date'}, ['issue__series', 'issue__key_date', 'id']),
]


@pytest.mark.django_db
@pytest.mark.parametrize(('fields', 'expected'), ORDERS,
                         ids=['publisher', 'series', 'series-no-order',
                              'issue-date', 'issue-series', 'sequence',
                              'cover'])
def test_every_target_orders_its_results_by_id_last(fields, expected):
    """
    The results of each target follow the order chosen in the form and
    then the id, also when no order is chosen, so that no two rows tie.
    """
    request = RequestFactory().get(
        '/search/advanced/process/',
        dict({'method': 'icontains', 'logic': 'False'}, **fields))
    request.user = AnonymousUser()

    items, _target = do_advanced_search(request)

    assert list(items.query.order_by) == expected


# Publishers found by one Advanced Query, in the form order Publisher,
# then Date.
PUBLISHER_QUERY = {'target': 'publisher', 'method': 'icontains',
                   'logic': 'False', 'pub_name': 'Arrow Test',
                   'order1': 'publisher', 'order2': 'date'}


@pytest.fixture
def tied_publishers(country):
    """
    Make publishers found by PUBLISHER_QUERY and return their ids in the
    order the results must list them: the publisher sorted first by
    name is made last, and three publishers with the same name and year
    between them, which only their ids can order.
    """
    tied = [Publisher.objects.create(
        name='Arrow Test Publisher', sort_name='Arrow Test Publisher',
        country=country, year_began=1960).id for _ in range(3)]
    first = Publisher.objects.create(
        name='Arrow Test Aardvark', sort_name='Arrow Test Aardvark',
        country=country, year_began=1990)
    return [first.id] + sorted(tied)


def _headers(html):
    """
    Return, for each column header of the results table, its label, the
    sort link of its header and the number of up and down arrows in it.
    """
    headers = {}
    for cell in re.findall(r'<th[^>]*>(.*?)</th>', html, re.S):
        link = re.search(r'href="([^"]*)"', cell)
        label = re.sub(r'<[^>]*>|&#x25B[2C];', '', cell)
        label = re.sub(r'\s+', ' ', label).strip()
        headers[label] = (link.group(1) if link else '',
                          cell.count('&#x25B2;'), cell.count('&#x25BC;'))
    return headers


def _rows_and_order(response):
    """Return the ids of the rows on the page and the order of the rows."""
    table = response.context['table']
    return ([row.record.pk for row in table.paginated_rows],
            list(table.data.data.query.order_by))


@pytest.mark.django_db
def test_the_columns_of_the_form_order_carry_their_sort_arrows(
        client, tied_publishers):
    """
    The results ordered by Publisher, then Date show the up arrow on the
    Publisher and the Began headers, as the page did before the id came
    last in the order; a click on the Publisher header sorts it down.
    """
    response = client.get(reverse('process_advanced_search'),
                          PUBLISHER_QUERY)

    assert response.status_code == 200
    headers = _headers(response.content.decode())
    assert headers['Publisher'][1:] == (1, 0)
    assert headers['Began'][1:] == (1, 0)
    assert 'sort=-name' in headers['Publisher'][0]
    assert 'sort=-year_began' in headers['Began'][0]


@pytest.mark.django_db
def test_publishers_of_one_name_and_year_follow_their_id(
        client, tied_publishers):
    """
    Publishers with the same name and year come in the order of their
    id after the table sorts them by its Publisher and Began columns.
    """
    response = client.get(reverse('process_advanced_search'),
                          PUBLISHER_QUERY)

    rows, order = _rows_and_order(response)
    assert rows == tied_publishers
    assert order[-1] == 'id'


@pytest.mark.django_db
def test_a_header_click_keeps_the_id_last(client, tied_publishers):
    """
    A click on the Publisher header sorts the results by that column and
    then by the id, so that publishers of one name and year keep their
    place on every page.
    """
    response = client.get(reverse('process_advanced_search'),
                          dict(PUBLISHER_QUERY, sort='name'))

    rows, order = _rows_and_order(response)
    assert rows == tied_publishers
    assert order[-1] == 'id'


# Issues of one series found by an Advanced Query with no order chosen.
NO_ORDER_QUERY = {'target': 'issue', 'method': 'iexact', 'logic': 'False',
                  'series': 'No Order Test Series'}


@pytest.fixture
def unordered_issues(country, language):
    """
    Make three issues of one series, numbered against the order of their
    ids, and return them in id order.
    """
    publisher = Publisher.objects.create(name='No Order Test Publisher',
                                         country=country, year_began=1980)
    series = Series.objects.create(
        name='No Order Test Series', sort_name='No Order Test Series',
        year_began=1980, country=country, language=language,
        publisher=publisher, is_comics_publication=True,
        has_gallery=False, publication_dates='1980')
    return [Issue.objects.create(series=series, number=number,
                                 sort_code=sort_code)
            for number, sort_code in (('3', 3), ('1', 1), ('2', 2))]


@pytest.mark.django_db
def test_an_issue_search_with_no_order_lists_the_issues_by_id(
        client, member, unordered_issues, monkeypatch):
    """
    With no order chosen in the form the issues come in id order: the
    page reads their ids, then fetches those issues in one go, and the
    table download of the same search lists them in the same order.
    """
    fetched = []
    in_bulk = QuerySet.in_bulk

    def spy(queryset, id_list=None, **kwargs):
        """Note the ids of each bulk fetch, then fetch them."""
        fetched.append(list(id_list))
        return in_bulk(queryset, id_list, **kwargs)

    monkeypatch.setattr(QuerySet, 'in_bulk', spy)
    ids = [issue.id for issue in unordered_issues]

    response = client.get(reverse('process_advanced_search'),
                          NO_ORDER_QUERY)

    assert response.status_code == 200
    rows, _order = _rows_and_order(response)
    assert rows == ids
    assert fetched == [ids]

    client.force_login(member)
    response = client.get(reverse('process_advanced_search'),
                          dict(NO_ORDER_QUERY, _export='csv'))

    assert response.status_code == 200
    lines = list(csv.reader(io.StringIO(
        b''.join(response.streaming_content).decode('utf-8-sig')
        if response.streaming else response.content.decode('utf-8-sig'))))
    column = lines[0].index('Issue')
    assert [line[column] for line in lines[1:]] == [
        str(issue) for issue in unordered_issues]


@pytest.mark.django_db
def test_covers_of_one_series_and_date_follow_their_id(client, country,
                                                       language):
    """
    Covers of issues of one series with one date tie on the form order
    Series, then Date; the page lists them in the order of their id,
    which runs against the order of their issues here. A click on the
    Issue header sorts them by their issues, and then by the id.
    """
    publisher = Publisher.objects.create(name='Cover Order Publisher',
                                         country=country, year_began=1980)
    series = Series.objects.create(
        name='Cover Order Series', sort_name='Cover Order Series',
        year_began=1980, country=country, language=language,
        publisher=publisher, is_comics_publication=True,
        has_gallery=True, publication_dates='1980')
    issues = [Issue.objects.create(series=series, number=str(number),
                                   sort_code=number, key_date='1980-01-00')
              for number in (1, 2, 3)]
    covers = [Cover.objects.create(issue=issue)
              for issue in (issues[2], issues[0], issues[1])]

    query = {'target': 'cover', 'method': 'iexact', 'logic': 'False',
             'series': 'Cover Order Series', 'order1': 'series',
             'order2': 'date'}

    response = client.get(reverse('process_advanced_search'), query)

    assert response.status_code == 200
    rows, order = _rows_and_order(response)
    assert rows == [cover.id for cover in covers]
    assert order[-1] == 'id'

    response = client.get(reverse('process_advanced_search'),
                          dict(query, sort='issue'))

    assert response.status_code == 200
    rows, order = _rows_and_order(response)
    assert rows == [covers[1].id, covers[2].id, covers[0].id]
    assert order[-1] == 'id'


# The other tables of the results: for each target, the search field of
# the words 'Tie Test'.
TIE_NAME = 'Tie Test'


def _tie_publisher(country):
    """Return a publisher that the 'Tie Test' searches do not find."""
    return Publisher.objects.create(name='Parent Of Ties', country=country,
                                    year_began=1950)


def _tied_series(country, language):
    """Make three series of one name and year; return them in id order."""
    publisher = _tie_publisher(country)
    return [Series.objects.create(
        name='Tie Test Series', sort_name='Tie Test Series',
        year_began=1960, country=country, language=language,
        publisher=publisher, is_comics_publication=True,
        has_gallery=False, publication_dates='1960').id
        for _ in range(3)]


def _tied_indicia_publishers(country, language):
    """Make three indicia publishers of one name and year, in id order."""
    publisher = _tie_publisher(country)
    return [IndiciaPublisher.objects.create(
        name='Tie Test Indicia', parent=publisher, country=country,
        year_began=1960).id for _ in range(3)]


def _tied_brand_groups(country, language):
    """Make three brand groups of one name and year, in id order."""
    publisher = _tie_publisher(country)
    return [BrandGroup.objects.create(
        name='Tie Test Group', parent=publisher, year_began=1960).id
        for _ in range(3)]


def _tied_brand_emblems(country, language):
    """Make three brand emblems of one name and year, in id order."""
    group = BrandGroup.objects.create(
        name='Group Of Ties', parent=_tie_publisher(country),
        year_began=1960)
    emblems = []
    for _ in range(3):
        emblem = Brand.objects.create(name='Tie Test Emblem',
                                      year_began=1960)
        emblem.group.add(group)
        emblems.append(emblem.id)
    return emblems


def _tied_sequences(country, language):
    """
    Make three sequences of one issue, found by their title; return them
    in id order. Their sequence numbers run against their ids, so only
    the id can order them on the Publisher column.
    """
    publisher = _tie_publisher(country)
    series = Series.objects.create(
        name='Series Of Ties', sort_name='Series Of Ties', year_began=1960,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1960')
    issue = Issue.objects.create(series=series, number='1', sort_code=1)
    story_type = StoryType.objects.get_or_create(
        name='Tie Test Story Type', defaults={'sort_code': 99012})[0]
    return [Story.objects.create(issue=issue, type=story_type,
                                 title='Tie Test Story',
                                 sequence_number=number).id
            for number in (2, 1, 0)]


# For the targets whose table has a column of the form order Date: the
# search field, the function that makes three tied rows, and the header
# of the Date column.
ARROW_TARGETS = [
    ('series', 'series', _tied_series, 'Year'),
    ('indicia_publisher', 'indicia_publisher', _tied_indicia_publishers,
     'Began'),
    ('brand_group', 'brand_group', _tied_brand_groups, 'Began'),
    ('brand_emblem', 'brand_emblem', _tied_brand_emblems, 'Began'),
]


@pytest.mark.django_db
@pytest.mark.parametrize(('target', 'field', 'make', 'header'),
                         ARROW_TARGETS,
                         ids=[case[0] for case in ARROW_TARGETS])
def test_the_date_column_of_each_table_carries_its_sort_arrow(
        client, country, language, target, field, make, header):
    """
    Results ordered by Date show the up arrow on the Date column of
    their table, and a click on that header sorts it down, as the page
    did before the id came last in the order. The rows of one name and
    year follow their id.
    """
    ids = make(country, language)

    response = client.get(reverse('process_advanced_search'),
                          {'target': target, 'method': 'icontains',
                           'logic': 'False', field: TIE_NAME,
                           'order1': 'date'})

    assert response.status_code == 200
    headers = _headers(response.content.decode())
    assert headers[header][1:] == (1, 0)
    assert 'sort=-year_began' in headers[header][0]
    rows, order = _rows_and_order(response)
    assert rows == ids
    assert order[-1] == 'id'


# For each target: the search field, the function that makes three tied
# rows, and a column header whose click ties them.
CLICK_TARGETS = [
    ('indicia_publisher', 'indicia_publisher', _tied_indicia_publishers,
     'name'),
    ('brand_group', 'brand_group', _tied_brand_groups, 'name'),
    ('brand_emblem', 'brand_emblem', _tied_brand_emblems, 'name'),
    ('sequence', 'title', _tied_sequences, 'publisher'),
]


@pytest.mark.django_db
@pytest.mark.parametrize(('target', 'field', 'make', 'sort'),
                         CLICK_TARGETS,
                         ids=[case[0] for case in CLICK_TARGETS])
def test_a_header_click_on_each_table_keeps_the_id_last(
        client, country, language, target, field, make, sort):
    """
    A click on a column header sorts the results by that column and then
    by the id, so that rows equal on the column keep their place on
    every page.
    """
    ids = make(country, language)

    response = client.get(reverse('process_advanced_search'),
                          {'target': target, 'method': 'icontains',
                           'logic': 'False', field: TIE_NAME,
                           'order1': 'date', 'sort': sort})

    assert response.status_code == 200
    rows, order = _rows_and_order(response)
    assert rows == ids
    assert order[-1] == 'id'
