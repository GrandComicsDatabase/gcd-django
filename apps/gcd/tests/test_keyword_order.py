# -*- coding: utf-8 -*-
"""
The list of the keywords and the page of one keyword show equal rows in
a fixed and readable order, on the page and in the downloads.
"""
import csv

import pytest
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils.html import strip_tags
from taggit.models import Tag, TaggedItem

from apps.gcd.models import Publisher
from apps.stddata.models import Country

LABEL = 'Order Test'
ONCE = ['%s %s' % (LABEL, letter) for letter in 'ABC']
TWICE = '%s Z' % LABEL
PAGE_KEYWORD = 'Order Test Page'


@pytest.fixture
def publishers(db):
    """Four publishers without keywords."""
    country = Country.objects.get_or_create(
        code='q7', defaults={'name': 'Testland C'})[0]
    return [Publisher.objects.create(
        name='Test Publisher %d' % number, country=country,
        year_began=1965) for number in range(4)]


@pytest.fixture
def keywords(publishers):
    """
    Three keywords with one use, created as C, A, B, and one with two
    uses, the last one by name.
    """
    for name in (ONCE[2], ONCE[0], ONCE[1], TWICE):
        publishers[0].keywords.add(name)
    publishers[1].keywords.add(TWICE)


@pytest.fixture
def editor(client, db):
    """A client that is logged in, as the downloads ask."""
    client.force_login(User.objects.create_user('keyword_order_editor'))
    return client


def _get(client, url_name, keyword, data=None):
    """Return the answer of the list or of the page for the keyword."""
    response = client.get(reverse(url_name, kwargs={'keyword': keyword}),
                          data)
    assert response.status_code == 200
    return response


def _names(client, data=None):
    """Return the names on the list of the keywords, in its order."""
    table = _get(client, 'keyword_by_name', LABEL, data).context['table']
    return [row.record.name for row in table.rows]


def _downloaded(response, column):
    """Return a column of a CSV download, in the order of its rows."""
    content = response.getvalue().decode('utf-8-sig')
    return [row[column] for row in csv.DictReader(content.splitlines())]


@pytest.mark.parametrize('data, expected', [
    ({}, [TWICE] + ONCE),
    ({'sort': '-objects_count'}, [TWICE] + ONCE),
    ({'sort': 'objects_count'}, ONCE + [TWICE]),
    ({'sort': 'no_such_column'}, [TWICE] + ONCE),
    ({'sort': 'keyword'}, ONCE + [TWICE]),
    ({'sort': '-keyword'}, [TWICE] + ONCE[::-1])])
def test_keywords_with_the_same_usages_are_sorted_by_name(
        client, keywords, data, expected):
    """
    The number of uses comes first, up or down; the keywords with the
    same number go from A to C in both directions.
    """
    assert _names(client, data) == expected


def test_first_click_on_usages_shows_the_least_used_first(client,
                                                          keywords):
    """
    The list opens with the most used keywords first and marks the
    header as sorted; the link of the header gives the other direction.
    """
    table = _get(client, 'keyword_by_name', LABEL).context['table']
    order = table.columns['objects_count'].order_by_alias

    assert order == '-objects_count'
    assert order.next == 'objects_count'


@pytest.mark.parametrize('sort, step', [('keyword', 1), ('-keyword', -1)])
def test_keywords_that_differ_in_case_are_sorted_by_id(
        client, publishers, sort, step):
    """Two keywords with the same letters keep one order, by their id."""
    tags = [Tag.objects.create(name=name, slug=slug) for name, slug in (
        (LABEL.upper(), 'order-test-1'), (LABEL, 'order-test-2'))]
    for tag in tags:
        TaggedItem.objects.create(tag=tag, content_object=publishers[0])

    table = _get(client, 'keyword_by_name', LABEL,
                 {'sort': sort}).context['table']

    assert [row.record for row in table.rows] == tags[::step]
    assert table.data.data.query.order_by[-1].lstrip('-') == 'id'


def test_downloaded_keywords_have_the_order_of_the_list(editor, keywords):
    """The table as a file gives equal keywords from A to C, as links."""
    response = _get(editor, 'keyword_by_name', LABEL, {'_export': 'csv'})

    assert [strip_tags(name) for name in _downloaded(response, 'Name')] \
        == [TWICE] + ONCE


def test_raw_download_of_keywords_has_the_order_of_the_list(editor,
                                                            keywords):
    """The raw database fields give equal keywords from A to C."""
    response = _get(editor, 'keyword_by_name', LABEL,
                    {'_export': 'db_csv'})

    assert _downloaded(response, 'name') == [TWICE] + ONCE


@pytest.mark.parametrize('sort', ['', 'objects_count', '-objects_count'])
def test_order_of_the_keyword_list_ends_with_the_id(client, keywords,
                                                    sort):
    """
    The database is asked for an order without equal rows: a name can
    occur twice, in another case, the id cannot.
    """
    table = _get(client, 'keyword_by_name', LABEL,
                 {'sort': sort} if sort else None).context['table']

    assert table.data.data.query.order_by[-1] == 'id'


@pytest.fixture
def items(publishers):
    """
    The uses of two keywords that differ only in case, made in turns:
    those of the first keyword, then those of the second.
    """
    tags = [Tag.objects.create(name=name, slug=slug) for name, slug in (
        (PAGE_KEYWORD, 'order-test-page-1'),
        (PAGE_KEYWORD.lower(), 'order-test-page-2'))]
    made = [TaggedItem.objects.create(tag=tags[number % 2],
                                      content_object=publisher)
            for number, publisher in enumerate(publishers)]
    return made[::2] + made[1::2]


@pytest.mark.parametrize('by_kind', [False, True])
def test_keyword_page_shows_the_uses_of_one_keyword_together(
        client, items, by_kind):
    """
    The page shows the uses of the first keyword, then those of the
    second, by their id, also with a kind of object chosen in the
    filter, and asks the database for that order.
    """
    data = {'content_type': ContentType.objects.get_for_model(
        Publisher).id} if by_kind else None
    table = _get(client, 'show_keyword', PAGE_KEYWORD,
                 data).context['table']

    assert [row.record for row in table.rows] == items
    assert table.data.data.query.order_by == ('tag_id', 'id')


def test_downloaded_uses_have_the_order_of_the_keyword_page(editor,
                                                            items):
    """The table as a file gives the uses in the order of the page."""
    response = _get(editor, 'show_keyword', PAGE_KEYWORD,
                    {'_export': 'csv'})

    assert [strip_tags(name) for name
            in _downloaded(response, 'Tagged Objects')] \
        == [str(item.content_object) for item in items]
