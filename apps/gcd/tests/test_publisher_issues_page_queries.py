# -*- coding: utf-8 -*-
"""
The issue list of a publisher (/publisher/<id>/issues/), as a list and
as a grid of covers, runs as many queries for many issues as for few,
and still shows each issue with its publisher code number, its unnamed
variant name and its cover, as before.
"""
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Brand, Cover, IndiciaPublisher, Issue, \
                            Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.gcd.tests.test_brand_pages_queries import ID_LIST, \
                                                   _ordered_page_query
from apps.stddata.models import Country, Language

ISSUE_LINK = re.compile(r'href="/issue/(\d+)/"')

FEW_ROWS = 1
MANY_ROWS = 4
DISPLAYS = ['list', 'cover']
SORTS = ['issue', '-issue', 'publication_date', 'on_sale_date',
         'brand_emblem', 'indicia_publisher']


def _publisher(name, rows):
    """
    Make a publisher with `rows` series. Each series has its own brand
    emblem and indicia publisher, and three issues:
    - a base issue with one active type-1 code number, one deleted and
      one active of type 2, so its name shows the active type-1 code
      number; and with two covers: the one at position 1 is shown, the
      one at position 2, read first by id, has limit_display and would
      show no image;
    - an unnamed variant of it with the same cover (variant cover status
      1), so its name and its cover come from the base issue;
    - an issue with two active type-1 code numbers and only a deleted
      cover, so its name shows no code number and it has no cover.
    Return the publisher and the code numbers its page must show.
    """
    country = Country.objects.get_or_create(
        code='xq', defaults={'name': 'Some Country'})[0]
    language = Language.objects.get_or_create(
        code='zzq', defaults={'name': 'Some Language'})[0]
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Test Code'})[0]
    other_code_type = CodeNumberType.objects.get_or_create(
        id=2, defaults={'name': 'Other Test Code'})[0]
    publisher = Publisher.objects.create(name=name, country=country,
                                         year_began=1950)
    shown_codes = []
    for row in range(rows):
        label = '%s %d' % (name, row)
        series = Series.objects.create(
            name='Series %s' % label, sort_name='Series %s' % label,
            year_began=1950, country=country, language=language,
            publisher=publisher, is_comics_publication=True)
        emblem = Brand.objects.create(name='Emblem %s' % label,
                                      year_began=1950)
        indicia_publisher = IndiciaPublisher.objects.create(
            name='Indicia %s' % label, parent=publisher, country=country,
            year_began=1950)
        base = Issue.objects.create(
            number='1', series=series, sort_code=0, key_date='1950-01-00',
            indicia_publisher=indicia_publisher)
        variant = Issue.objects.create(
            number='1', series=series, sort_code=1, key_date='1950-01-00',
            variant_of=base, variant_cover_status=1,
            indicia_publisher=indicia_publisher)
        two_codes = Issue.objects.create(
            number='2', series=series, sort_code=2, key_date='1950-02-00',
            indicia_publisher=indicia_publisher)
        for issue in [base, variant, two_codes]:
            issue.brand_emblem.add(emblem)
        Cover.objects.create(issue=base, position=2, limit_display=True)
        Cover.objects.create(issue=base, position=1)
        Cover.objects.create(issue=two_codes, deleted=True)
        PublisherCodeNumber.objects.create(
            issue=base, number_type=code_type, number='C-%s' % label)
        PublisherCodeNumber.objects.create(
            issue=base, number_type=code_type, number='Old-%s' % label,
            deleted=True)
        PublisherCodeNumber.objects.create(
            issue=base, number_type=other_code_type,
            number='Type2-%s' % label)
        for letter in 'AB':
            PublisherCodeNumber.objects.create(
                issue=two_codes, number_type=code_type,
                number='Two-%s-%s' % (letter, label))
        shown_codes.append('(C-%s)' % label)
    return publisher, shown_codes


@pytest.fixture
def publishers(db):
    """A publisher with few issues and one with many."""
    return (_publisher('Test Publisher Few', FEW_ROWS),
            _publisher('Test Publisher Many', MANY_ROWS))


def _get(client, publisher, display, sort='issue'):
    """Return the text of the issue list of the publisher and its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get('/publisher/%d/issues/' % publisher.id,
                              {'display': display, 'sort': sort})
    assert response.status_code == 200
    return response.content.decode(), len(queries)


@pytest.mark.parametrize('sort', SORTS)
@pytest.mark.parametrize('display', DISPLAYS)
def test_publisher_issues_queries_do_not_grow_with_rows(client, publishers,
                                                        display, sort):
    """
    The list or grid of the publisher with many issues runs as many
    queries as that of the publisher with few, in every sort order.
    """
    (few, _), (many, _) = publishers
    # the first page of the run also fills the caches of Django
    _get(client, few, display, sort)
    _, few_queries = _get(client, few, display, sort)
    _, many_queries = _get(client, many, display, sort)

    assert many_queries == few_queries


@pytest.mark.parametrize('display', DISPLAYS)
def test_publisher_issues_show_codes_and_variants(client, publishers,
                                                  display):
    """
    An issue with one active type-1 code number shows it after its
    number; an issue with two shows none, and a deleted code number or
    one of another type is never shown. An unnamed variant is named as
    such.
    """
    _, (many, shown_codes) = publishers

    content, _ = _get(client, many, display)

    for code in shown_codes:
        assert code in content
    assert 'Two-' not in content
    assert 'Old-' not in content
    assert 'Type2-' not in content
    # in the grid the alt text of the cover names the variant too
    names_per_variant = 2 if display == 'cover' else 1
    assert content.count('[unnamed variant]') \
        == names_per_variant * MANY_ROWS


def test_publisher_issues_grid_shows_covers(client, publishers):
    """
    In the grid a base issue shows its first cover by position, its
    unnamed variant shows the same cover, and an issue with only a
    deleted cover shows none.
    """
    _, (many, _) = publishers

    content, _ = _get(client, many, 'cover')

    # the dev settings show a placeholder in place of a cover image
    assert content.count('img/placeholder_') == 2 * MANY_ROWS
    assert content.count('img/nocover_') == MANY_ROWS


@pytest.mark.parametrize('sort', SORTS)
@pytest.mark.parametrize('display', DISPLAYS)
def test_publisher_issues_sort_ids_and_read_rows_by_id(client, publishers,
                                                       display, sort):
    """
    The query that sorts the issues of the publisher does not read the
    notes of the issues, in every sort order; the shown issues are then
    read with all their columns once, by their ids, as on the brand
    pages. Sorting all the columns of all the issues of a publisher
    carries them through a temporary table.
    """
    _, (many, _) = publishers
    with CaptureQueriesContext(connection) as queries:
        response = client.get('/publisher/%d/issues/' % many.id,
                              {'display': display, 'sort': sort})
    assert response.status_code == 200
    sqls = [query['sql'] for query in queries]

    assert '`gcd_issue`.`notes`' not in _ordered_page_query(sqls)
    shown = {int(issue_id) for issue_id
             in ISSUE_LINK.findall(response.content.decode())}
    assert len(shown) == 3 * MANY_ROWS
    row_queries = []
    for sql in sqls:
        if 'FROM `gcd_issue`' not in sql or '`gcd_issue`.`notes`' not in sql:
            continue
        for id_list in ID_LIST.findall(sql):
            if shown <= {int(item) for item in id_list.split(',')}:
                row_queries.append(sql)
    assert len(row_queries) == 1, sqls
