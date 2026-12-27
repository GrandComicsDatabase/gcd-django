# -*- coding: utf-8 -*-
"""
The pages of a brand emblem, a brand group, a brand use and an indicia
publisher read their lists in a number of queries that does not grow
with the items: the emblems of a brand group with their images, the
uses of an emblem with their publishers, issue counts and reservations,
the brand groups of an emblem with their parents, and the issues. The
issue lists sort the ids of the issues and read the rows of the page by
these ids. The pages show the same numbers, rows and reservations as
before; the number of issues of a brand use counts also the issues
without a cover. The issue lists keep their List and Grid buttons, their
table or grid, their default order by the Issue column, and a .csv
download whose queries do not grow with the issues.
"""
import csv
import json
import re

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Brand, BrandGroup, BrandUse, Cover, \
                            IndiciaPublisher, Issue, Publisher, Series
from apps.gcd.models.image import Image, ImageType
from apps.gcd.tests.test_brand_indicia_issue_lists_queries import _world
from apps.gcd.views import details
from apps.oi.models import RevisionLock
from apps.stddata.models import Country, Language

DISPLAYS = ['list', 'cover']
PAGES = ['brand', 'brand_group', 'brand_use', 'indicia_publisher']
# the sorts of each page whose values can be the same for two issues and
# that end with the id of the issue only after this change
TIE_SORTS = {
    'brand': ['indicia_publisher', '-indicia_publisher'],
    'brand_group': ['brand_emblem', '-brand_emblem', 'indicia_publisher',
                    '-indicia_publisher'],
    'brand_use': ['indicia_publisher', '-indicia_publisher'],
    'indicia_publisher': ['brand_emblem', '-brand_emblem'],
}
PAGE_TIE_SORTS = [(page, sort) for page, sorts in TIE_SORTS.items()
                  for sort in sorts]
EMBLEM_IMAGE_TYPE = 3
ISSUE_LINK = re.compile(r'href="/issue/(\d+)/"')
ID_LIST = re.compile(r'`gcd_issue`\.`id` IN \(([\d, ]+)\)')
COUNT_COLUMNS = re.compile(
    r'SELECT COUNT\(\*\)(?: AS `__count`)? FROM '
    r'\(SELECT DISTINCT (.+?) FROM ')
# the query of the random cover issue of a brand use reads one id
ONE_ROW = re.compile(r'LIMIT 1( OFFSET \d+)?$')


def _place():
    """Return the country and the language of the test series."""
    country = Country.objects.get_or_create(
        code='xq', defaults={'name': 'Some Country'})[0]
    language = Language.objects.get_or_create(
        code='zzq', defaults={'name': 'Some Language'})[0]
    return country, language


def _publisher(name):
    """Return a new publisher of the test country."""
    return Publisher.objects.create(name='Test Publisher %s' % name,
                                    country=_place()[0], year_began=1950)


def _series(publisher, name):
    """Return a new series of the publisher."""
    country, language = _place()
    return Series.objects.create(
        name='Series %s' % name, sort_name='Series %s' % name,
        year_began=1950, country=country, language=language,
        publisher=publisher, is_comics_publication=True)


def _issue(series, key_date, emblem, **fields):
    """
    Return a new issue of the series with the emblem, number 1 and sort
    code 0 for the first issue of the series, then the next numbers.
    """
    sort_code = series.issue_set.count()
    issue = Issue.objects.create(number=str(sort_code + 1), series=series,
                                 sort_code=sort_code, key_date=key_date,
                                 **fields)
    if emblem:
        issue.brand_emblem.add(emblem)
    return issue


def _emblem_image(emblem, **fields):
    """Add an image to the emblem, by default its emblem image."""
    if 'type' not in fields:
        fields['type'] = ImageType.objects.get_or_create(
            id=EMBLEM_IMAGE_TYPE,
            defaults={'name': 'BrandScan', 'description': 'Test'})[0]
    return Image.objects.create(
        content_type=ContentType.objects.get_for_model(Brand),
        object_id=emblem.id, **fields)


def _brand_world(name, count):
    """
    Make a brand emblem with an emblem image and `count` of each of:
    brand groups, each with its own parent publisher; uses from 1990 to
    1999, each at its own publisher; issues, one in a series of the
    publisher of each use, with a cover. The first brand group has the
    emblem and `count` - 1 other emblems, each with an emblem image and
    an issue of its own.
    Return the emblem, the first brand group and the first use.
    """
    emblem = Brand.objects.create(name='Emblem %s' % name, year_began=1990)
    _emblem_image(emblem)
    groups = []
    uses = []
    for number in range(count):
        label = '%s %d' % (name, number)
        group = BrandGroup.objects.create(
            name='Group %s' % label, year_began=1990,
            parent=_publisher('Group Parent %s' % label))
        emblem.group.add(group)
        groups.append(group)
        publisher = _publisher('Use %s' % label)
        uses.append(BrandUse.objects.create(publisher=publisher,
                                            emblem=emblem, year_began=1990,
                                            year_ended=1999))
        issue = _issue(_series(publisher, label), '1995-01-00', emblem)
        Cover.objects.create(issue=issue)
    for number in range(1, count):
        label = '%s %d' % (name, number)
        other = Brand.objects.create(name='Other Emblem %s' % label,
                                     year_began=1990)
        other.group.add(groups[0])
        _emblem_image(other)
        _issue(_series(groups[0].parent, 'Other %s' % label), '1995-02-00',
               other)
    return {'brand': emblem, 'brand_group': groups[0], 'brand_use': uses[0]}


@pytest.fixture
def brand_worlds(db):
    """A brand world with one of each item and one with three."""
    return _brand_world('Few', 1), _brand_world('Many', 3)


@pytest.fixture
def shape_world(db):
    """The brand world of the issue lists, with six series."""
    return _world('Shape', 6)


def _page(client, url, params=None):
    """Return the text of the page, its SQL and its context."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, params or {})
    assert response.status_code == 200
    return (response.content.decode(), [query['sql'] for query in queries],
            response.context)


def _query_count(client, world, page):
    """Return the number of queries of a page of the world."""
    return len(_page(client, world[page].get_absolute_url())[1])


def _login(client):
    """Sign a new user in."""
    client.force_login(get_user_model().objects.create_user(
        'brand_page_user'))


def _shown_ids(content):
    """Return the ids of the issues the page links to, in page order."""
    shown = []
    for issue_id in ISSUE_LINK.findall(content):
        if int(issue_id) not in shown:
            shown.append(int(issue_id))
    return shown


def _ordered_page_query(sqls):
    """Return the one query that sorts the issues of the page."""
    ordered = [sql for sql in sqls if 'FROM `gcd_issue`' in sql
               and 'ORDER BY' in sql and ' LIMIT ' in sql
               and not ONE_ROW.search(sql)]
    assert len(ordered) == 1, ordered
    return ordered[0]


def test_brand_group_emblems_queries_do_not_grow(client, brand_worlds):
    """
    The brand group page with three emblems, each with an emblem image,
    runs as many queries as the page with one.
    """
    few, many = brand_worlds
    # the first page of the run also fills the caches of Django
    _query_count(client, few, 'brand_group')

    assert _query_count(client, many, 'brand_group') \
        == _query_count(client, few, 'brand_group')


@pytest.mark.parametrize('signed_in', [False, True])
def test_brand_page_queries_do_not_grow(client, brand_worlds, signed_in):
    """
    The brand emblem page with three uses, three brand groups, each with
    a parent publisher of a country, and three issues runs as many
    queries as the page with one of each, for a visitor and for a
    signed-in user, who also sees whether each use is reserved.
    """
    few, many = brand_worlds
    if signed_in:
        _login(client)
    _query_count(client, few, 'brand')

    assert _query_count(client, many, 'brand') \
        == _query_count(client, few, 'brand')


@pytest.mark.parametrize('covered', [True, False])
def test_brand_use_page_runs_no_issue_query_twice(client, brand_worlds,
                                                  covered):
    """
    The brand use page runs each query on the issues once, with issues
    that have a cover and with issues that have none: the number of its
    issues and the number of its issues with a cover are counted once.
    """
    _, many = brand_worlds
    use = many['brand_use']
    if not covered:
        Cover.objects.filter(issue__brand_emblem=use.emblem).delete()

    _, sqls, _ = _page(client, use.get_absolute_url())

    issue_sqls = [sql for sql in sqls if '`gcd_issue`' in sql]
    repeated = [sql for sql in set(issue_sqls) if issue_sqls.count(sql) > 1]
    assert not repeated, repeated


def test_brand_use_page_reads_the_cover_issue_with_its_series(
        client, brand_worlds):
    """
    The brand use page reads the issue of its random cover together with
    the series that its name shows: no query reads one series alone.
    """
    _, many = brand_worlds

    content, sqls, _ = _page(client, many['brand_use'].get_absolute_url())

    assert '/cover/4/"' in content
    assert not [sql for sql in sqls if 'FROM `gcd_series`' in sql], sqls


@pytest.mark.parametrize('page', PAGES)
@pytest.mark.parametrize('display', DISPLAYS)
def test_brand_issue_lists_sort_ids_and_read_rows_by_id(client, shape_world,
                                                        page, display):
    """
    The query that sorts the issues of the page does not read the notes
    of the issues; the shown issues are then read with all their columns
    once, by their ids. A count of the issues that removes duplicates
    does so on the ids alone.
    """
    content, sqls, _ = _page(client, shape_world[page].get_absolute_url(),
                             {'display': display})

    assert '`gcd_issue`.`notes`' not in _ordered_page_query(sqls)
    shown = set(_shown_ids(content))
    assert shown
    row_queries = []
    for sql in sqls:
        if 'FROM `gcd_issue`' not in sql or '`gcd_issue`.`notes`' not in sql:
            continue
        for id_list in ID_LIST.findall(sql):
            if shown <= {int(item) for item in id_list.split(',')}:
                row_queries.append(sql)
    assert len(row_queries) == 1, sqls
    for sql in sqls:
        for selected in COUNT_COLUMNS.findall(sql):
            assert re.fullmatch(r'`gcd_issue`\.`id`( AS `\w+`)?',
                                selected), selected


@pytest.mark.parametrize('display', DISPLAYS)
def test_brand_page_runs_no_issue_count(client, shape_world, display):
    """
    The brand emblem page counts its issues in the query that also
    counts the issues of each use, not in a query of its own.
    """
    _, sqls, _ = _page(client, shape_world['brand'].get_absolute_url(),
                       {'display': display})

    counts = [sql for sql in sqls if sql.startswith('SELECT COUNT(*)')
              and '`gcd_issue`' in sql]
    assert not counts, counts


@pytest.mark.parametrize('display', DISPLAYS)
def test_brand_group_issue_list_has_no_distinct(client, shape_world,
                                                display):
    """
    No query of the issues of the brand group page removes duplicates:
    an issue with two emblems of the group is selected once by a
    subquery of the emblems, not once per emblem.
    """
    _, sqls, _ = _page(client,
                       shape_world['brand_group'].get_absolute_url(),
                       {'display': display})

    distinct = [sql for sql in sqls if 'FROM `gcd_issue`' in sql
                and 'DISTINCT' in sql]
    assert not distinct, distinct


@pytest.mark.parametrize('page,sort', PAGE_TIE_SORTS)
def test_brand_issue_lists_sort_ends_with_the_issue_id(client, shape_world,
                                                       page, sort):
    """
    The query that sorts the issues of the page by brand emblem or by
    indicia publisher ends its order with the id of the issue, so that
    issues with the same sort values always come in the same order.
    """
    _, sqls, _ = _page(client, shape_world[page].get_absolute_url(),
                       {'sort': sort})

    order = re.search(r' ORDER BY (.+) LIMIT ',
                      _ordered_page_query(sqls)).group(1)
    assert order.endswith('`gcd_issue`.`id` ASC'), order


@pytest.fixture
def tie_world(db):
    """
    Make a publisher with a brand emblem in its brand group, in use at
    it with no years, and an indicia publisher; three series with the
    same name, each with an issue number 1 of the same date with the
    indicia publisher, so that every sort of the pages gives the three
    issues the same values. The emblem is added to the issue with the
    highest id first. Return the four objects and the ids of the
    issues.
    """
    publisher = _publisher('Ties')
    group = BrandGroup.objects.create(name='Group Ties', parent=publisher,
                                      year_began=1950)
    emblem = Brand.objects.create(name='Emblem Ties', year_began=1950)
    emblem.group.add(group)
    use = BrandUse.objects.create(publisher=publisher, emblem=emblem)
    indicia_publisher = IndiciaPublisher.objects.create(
        name='Indicia Ties', parent=publisher, country=_place()[0],
        year_began=1950)
    issues = [_issue(_series(publisher, 'Twin'), '1990-01-00', None,
                     indicia_publisher=indicia_publisher)
              for _ in range(3)]
    for issue in reversed(issues):
        issue.brand_emblem.add(emblem)
    return {'brand': emblem, 'brand_group': group, 'brand_use': use,
            'indicia_publisher': indicia_publisher,
            'ids': sorted(issue.id for issue in issues)}


@pytest.mark.parametrize('page,sort', PAGE_TIE_SORTS)
def test_brand_issue_lists_ties_in_id_order(client, tie_world, page, sort):
    """
    Three issues with the same values for the sort come in the order of
    their ids, in every sort of the page whose values can be the same,
    ascending and descending, and the page counts three issues.
    """
    content, _, context = _page(client, tie_world[page].get_absolute_url(),
                                {'sort': sort})

    assert context['page'].paginator.count == 3
    assert [issue_id for issue_id in _shown_ids(content)
            if issue_id in tie_world['ids']] == tie_world['ids']


@pytest.fixture
def use_counts(db):
    """
    Make a brand emblem in use at two publishers, and issues with dates
    on and around the years of the uses. Return the uses with the
    number of issues each use must show, counted by hand: an issue of
    the emblem, not deleted, of a series of the publisher of the use,
    with a key date whose year is within the years of the use, where a
    use without a first year starts at year 0 and one without a last
    year ends at year 9999, and an empty key date is year 0.
    """
    emblem = Brand.objects.create(name='Emblem Counted', year_began=1950)
    other_emblem = Brand.objects.create(name='Emblem Other', year_began=1950)
    first = _publisher('Counted First')
    second = _publisher('Counted Second')
    uses = {
        'years': (BrandUse.objects.create(publisher=first, emblem=emblem,
                                          year_began=1990, year_ended=1995),
                  3),
        'no_start': (BrandUse.objects.create(publisher=first, emblem=emblem,
                                             year_ended=1985), 2),
        'no_end': (BrandUse.objects.create(publisher=second, emblem=emblem,
                                           year_began=1992), 1),
        'year_zero': (BrandUse.objects.create(publisher=first,
                                              emblem=emblem, year_began=0,
                                              year_ended=0), 1),
        'no_issues': (BrandUse.objects.create(publisher=second,
                                              emblem=emblem, year_began=2050,
                                              year_ended=2060), 0),
    }
    first_series = _series(first, 'Counted First')
    second_series = _series(second, 'Counted Second')
    # on the first and the last year of 'years', and a year with a
    # comma after the month
    for key_date in ['1990-01-00', '1995-12-00', '1992-03,08']:
        _issue(first_series, key_date, emblem)
    # year 0: 'no_start' and 'year_zero'; 1985: 'no_start'
    for key_date in ['', '1985-05-00']:
        _issue(first_series, key_date, emblem)
    # one year below and one above 'years', above 'no_start'
    for key_date in ['1989-12-00', '1996-01-00']:
        _issue(first_series, key_date, emblem)
    _issue(first_series, '1992-00-00', emblem, deleted=True)
    _issue(first_series, '1992-00-00', other_emblem)
    # 'no_end' starts in 1992
    for key_date in ['1993-00-00', '1991-00-00']:
        _issue(second_series, key_date, emblem)
    return emblem, uses


def test_brand_page_counts_the_issues_of_each_use(client, use_counts):
    """
    Each use of the brand emblem page shows the number of issues of the
    emblem of its publisher within its years, also for a use without a
    first or a last year, a use of year 0 and a use without issues.
    """
    emblem, uses = use_counts

    content, _, _ = _page(client, emblem.get_absolute_url())

    for use, issues in uses.values():
        assert re.findall(r'href="%s">(\d+)</a>' % use.get_absolute_url(),
                          content) == [str(issues)]


def test_brand_page_opens_the_last_page_of_all_its_issues(client, db):
    """
    The issue list of the brand emblem page, of 100 issues a page, goes
    on to a second page when the issues of all its publishers together
    are 101, also if no publisher has more than 60: the second page
    shows the last issue.
    """
    emblem = Brand.objects.create(name='Emblem Pages', year_began=1950)
    issues = []
    for name, count in [('Pages First', 60), ('Pages Second', 41)]:
        series = _series(_publisher(name), name)
        issues += [_issue(series, '1990-01-00', emblem)
                   for _ in range(count)]

    content, _, _ = _page(client, emblem.get_absolute_url(), {'page': 2})

    assert _shown_ids(content) == [issues[-1].id]


def test_brand_group_shows_each_emblem_image(client, db):
    """
    The emblems of the brand group page have their emblem image, and no
    image when it is deleted or of another type.
    """
    group = BrandGroup.objects.create(name='Group Images', year_began=1950,
                                      parent=_publisher('Images'))
    images = {}
    for name, fields in [('With Image', {}),
                         ('Deleted Image', {'deleted': True}),
                         ('Other Image', {'type': ImageType.objects.create(
                             name='Test Other Image', description='Test')})]:
        emblem = Brand.objects.create(name='Emblem %s' % name,
                                      year_began=1950)
        emblem.group.add(group)
        image = _emblem_image(emblem, **fields)
        images[emblem.name] = image if not fields else None

    _, _, context = _page(client, group.get_absolute_url())

    table = context['brand_emblems_table']
    assert {row.record.name: row.record.emblem for row in table.rows} \
        == images


def test_brand_page_shows_which_uses_are_reserved(client, db):
    """
    For a signed-in user, the uses of the brand emblem page show a
    reserved use as reserved, without its Edit and Delete buttons, and
    a use that is not reserved with them.
    """
    emblem = Brand.objects.create(name='Emblem Reserved', year_began=1950)
    reserved, free = [BrandUse.objects.create(publisher=_publisher(name),
                                              emblem=emblem)
                      for name in ['Reserved', 'Free']]
    RevisionLock.objects.create(
        content_type=ContentType.objects.get_for_model(BrandUse),
        object_id=reserved.id)
    _login(client)

    content, _, _ = _page(client, emblem.get_absolute_url())

    assert content.count('is reserved') == 1
    for action in ['reserve_revision', 'delete_revision']:
        assert reverse(action, kwargs={'model_name': 'brand_use',
                                       'id': free.id}) in content
        assert reverse(action, kwargs={'model_name': 'brand_use',
                                       'id': reserved.id}) not in content


def test_brand_use_page_count_and_random_cover(client, db):
    """
    The brand use page shows the number of its issues and, as its
    random cover, one of its issues with a cover.
    """
    publisher = _publisher('Random Cover')
    emblem = Brand.objects.create(name='Emblem Random', year_began=1950)
    use = BrandUse.objects.create(publisher=publisher, emblem=emblem,
                                  year_began=1990, year_ended=1999)
    series = _series(publisher, 'Random Cover')
    covered = []
    for number in range(2):
        issue = _issue(series, '199%d-01-00' % number, emblem)
        Cover.objects.create(issue=issue)
        covered.append(issue.id)
    Cover.objects.create(issue_id=covered[0], position=2)
    _issue(series, '1995-01-00', emblem)
    Cover.objects.create(issue=_issue(series, '2005-01-00', emblem))

    for _ in range(5):
        content, _, _ = _page(client, use.get_absolute_url())

        assert re.search(r'Number of Issues:</span>\s*3\s*</li>', content)
        random_issue = re.search(r'href="/issue/(\d+)/cover/4/"', content)
        assert int(random_issue.group(1)) in covered


@pytest.mark.parametrize('covers', [0, 1])
def test_brand_use_page_counts_the_issues_without_a_cover(client, db,
                                                          covers):
    """
    The number of issues of the brand use page counts its issues with a
    cover and those without one: of three issues, one with a cover or
    none, the page shows 3, and its random cover is the covered issue,
    or there is none.
    """
    publisher = _publisher('Few Covers')
    emblem = Brand.objects.create(name='Emblem Few Covers', year_began=1950)
    use = BrandUse.objects.create(publisher=publisher, emblem=emblem,
                                  year_began=1990, year_ended=1999)
    series = _series(publisher, 'Few Covers')
    issues = [_issue(series, '199%d-01-00' % number, emblem)
              for number in range(3)]
    for issue in issues[:covers]:
        Cover.objects.create(issue=issue)

    content, _, _ = _page(client, use.get_absolute_url())

    assert re.search(r'Number of Issues:</span>\s*3\s*</li>', content)
    random_issues = re.findall(r'href="/issue/(\d+)/cover/4/"', content)
    assert [int(issue_id) for issue_id in random_issues] \
        == [issue.id for issue in issues[:covers]]


@pytest.mark.parametrize('sort', ['brand_emblem', '-brand_emblem'])
def test_brand_group_sorts_by_the_emblems_of_the_group(client, db, sort):
    """
    The brand group page sorts by the names of the emblems of the group
    on each issue, not by an emblem of the issue outside the group: an
    issue with the group emblem "Emblem M" and the other emblem "Emblem
    A" comes after an issue with the group emblem "Emblem B".
    """
    publisher = _publisher('Group Sort')
    group = BrandGroup.objects.create(name='Group Sort', parent=publisher,
                                      year_began=1950)
    emblems = {}
    for letter in 'ABM':
        emblems[letter] = Brand.objects.create(name='Emblem %s' % letter,
                                               year_began=1950)
    emblems['B'].group.add(group)
    emblems['M'].group.add(group)
    series = _series(publisher, 'Group Sort')
    two_emblems = _issue(series, '1990-01-00', emblems['M'])
    two_emblems.brand_emblem.add(emblems['A'])
    group_emblem = _issue(series, '1990-02-00', emblems['B'])

    content, _, _ = _page(client, group.get_absolute_url(), {'sort': sort})

    expected = [group_emblem.id, two_emblems.id]
    if sort.startswith('-'):
        expected.reverse()
    assert _shown_ids(content) == expected


@pytest.mark.parametrize('sort', [None, 'brand_emblem', '-brand_emblem'])
def test_brand_group_lists_active_issues_of_active_emblems(client, db, sort):
    """
    The brand group page lists and counts only the issues that are not
    deleted and that have an emblem of the group that is not deleted: of
    an active issue with the active emblem, a deleted issue with the
    active emblem and an active issue with only the deleted emblem, the
    page shows and counts the first issue only. The same holds for the
    sorts by emblem, which read the issues from their own query of the
    emblems of the group.
    """
    publisher = _publisher('Group Deleted')
    group = BrandGroup.objects.create(name='Group Deleted', parent=publisher,
                                      year_began=1950)
    active = Brand.objects.create(name='Emblem Active', year_began=1950)
    deleted = Brand.objects.create(name='Emblem Deleted', year_began=1950,
                                   deleted=True)
    active.group.add(group)
    deleted.group.add(group)
    series = _series(publisher, 'Group Deleted')
    shown = _issue(series, '1990-01-00', active)
    _issue(series, '1990-02-00', active, deleted=True)
    _issue(series, '1990-03-00', deleted)

    params = {'sort': sort} if sort else None
    content, _, context = _page(client, group.get_absolute_url(), params)

    assert context['page'].paginator.count == 1
    assert _shown_ids(content) == [shown.id]


def test_brand_page_orders_the_uses_by_publisher_and_year(client, db):
    """
    The uses of the brand emblem page come in the order of the name of
    their publisher, then of their first year: the uses of publisher "A"
    from 1980 and from 2000, then the use of publisher "B" from 1990. The
    uses are made in another order, so that the order of their ids is
    not the order of the page.
    """
    emblem = Brand.objects.create(name='Emblem Use Order', year_began=1950)
    publisher_a = _publisher('A')
    publisher_b = _publisher('B')
    uses = {}
    for label, publisher, year in [('B 1990', publisher_b, 1990),
                                   ('A 2000', publisher_a, 2000),
                                   ('A 1980', publisher_a, 1980)]:
        uses[label] = BrandUse.objects.create(publisher=publisher,
                                              emblem=emblem,
                                              year_began=year)

    content, _, _ = _page(client, emblem.get_absolute_url())

    urls = [uses[label].get_absolute_url()
            for label in ['A 1980', 'A 2000', 'B 1990']]
    positions = [content.find('href="%s"' % url) for url in urls]
    assert -1 not in positions
    assert positions == sorted(positions)


@pytest.mark.parametrize('page', PAGES)
@pytest.mark.parametrize('display', [None, 'list', 'grid'])
def test_brand_issue_lists_show_list_and_grid_buttons(client, shape_world,
                                                      page, display):
    """
    The page of each of the four objects shows the List and Grid buttons
    above its issues, with no display in the address, as a list and as
    a grid: the buttons that the issue lists of creators and characters
    show too (list_grid of the context).
    """
    params = {'display': display} if display else {}

    content, _, _ = _page(client, shape_world[page].get_absolute_url(),
                          params)

    assert 'aria-label="Show as a list"' in content
    assert 'aria-label="Show as a grid"' in content


@pytest.mark.parametrize('page', PAGES)
@pytest.mark.parametrize('display', [None, 'list', 'grid'])
def test_brand_issue_lists_show_a_list_or_a_grid(client, shape_world, page,
                                                 display):
    """
    The issues of each of the four pages show in the sortable table with
    no display in the address and with display=list, and in the grid of
    covers with display=grid, the address of the Grid button. The
    brand emblem page shows the table of its brand groups in the table
    template too, so a list is told by the grid template not being used.
    """
    params = {'display': display} if display else {}

    response = client.get(shape_world[page].get_absolute_url(), params)

    assert response.status_code == 200
    names = {template.name for template in response.templates}
    if display == 'grid':
        assert 'gcd/bits/tw_sortable_grid.html' in names
    else:
        assert 'gcd/bits/tw_sortable_grid.html' not in names
        assert 'gcd/bits/tw_sortable_table.html' in names


@pytest.fixture
def order_world(db):
    """
    Make a publisher with a brand emblem in its brand group, in use at
    it with no years, and an indicia publisher; three series of the
    publisher, each with one issue with the emblem and the indicia
    publisher, made in this order:
    - "Same" from 1990, its issue with sort code 0;
    - "Same" from 1980, its issue with sort code 5;
    - "Alpha" from 2000, its issue with sort code 9;
    - another "Same" from 1980, its issue with sort code 2.
    By the Issue column (series name, first year of the series, id of
    the series, sort code) the issues come as Alpha, Same 1980 (5), Same
    1980 (2), Same 1990; by series name and sort code, the order of the
    queries of the brand pages, as Alpha, Same 1990, Same 1980 (2), Same
    1980 (5); by series name, first year and sort code, the default
    order of the issues of an indicia publisher, as Alpha, Same 1980
    (2), Same 1980 (5), Same 1990.
    Return the four objects and the ids of the issues in the order of
    the Issue column.
    """
    publisher = _publisher('Order')
    group = BrandGroup.objects.create(name='Group Order', parent=publisher,
                                      year_began=1950)
    emblem = Brand.objects.create(name='Emblem Order', year_began=1950)
    emblem.group.add(group)
    use = BrandUse.objects.create(publisher=publisher, emblem=emblem)
    country, language = _place()
    indicia_publisher = IndiciaPublisher.objects.create(
        name='Indicia Order', parent=publisher, country=country,
        year_began=1950)
    issues = {}
    for sort_name, year, sort_code in [('Same', 1990, 0),
                                       ('Same', 1980, 5),
                                       ('Alpha', 2000, 9),
                                       ('Same', 1980, 2)]:
        series = Series.objects.create(
            name=sort_name, sort_name=sort_name, year_began=year,
            country=country, language=language, publisher=publisher,
            is_comics_publication=True)
        issue = Issue.objects.create(
            number='1', series=series, sort_code=sort_code,
            key_date='%d-01-00' % year,
            indicia_publisher=indicia_publisher)
        issue.brand_emblem.add(emblem)
        issues[sort_code] = issue.id
    return {'brand': emblem, 'brand_group': group, 'brand_use': use,
            'indicia_publisher': indicia_publisher,
            'ids': [issues[9], issues[5], issues[2], issues[0]]}


@pytest.mark.parametrize('page', PAGES)
@pytest.mark.parametrize('display', [None, 'grid'])
def test_brand_issue_lists_default_to_the_issue_order(client, order_world,
                                                      page, display):
    """
    With no sort in the address, the issues of each of the four pages
    come in the order of the Issue column, as a list and as a grid:
    series name, first year of the series, id of the series, sort code;
    not in the order of the query of the page.
    """
    params = {'display': display} if display else {}

    content, _, _ = _page(client, order_world[page].get_absolute_url(),
                          params)

    assert [issue_id for issue_id in _shown_ids(content)
            if issue_id in order_world['ids']] == order_world['ids']


@pytest.fixture
def export_worlds(db):
    """The brand world of the issue lists with two series and with six."""
    return _world('Export Few', 2), _world('Export Many', 6)


def _export(client, world, page, sort=None):
    """
    Return the lines of the CSV download of the issues of a page of the
    world, in the sort of the address if one is given, for a signed-in
    user, and the number of its queries.
    """
    params = {'_export': 'csv'}
    if sort:
        params['sort'] = sort
    with CaptureQueriesContext(connection) as queries:
        response = client.get(world[page].get_absolute_url(), params)
    assert response.status_code == 200
    return response.content.decode().splitlines(), len(queries)


@pytest.mark.parametrize('page', PAGES)
def test_brand_issue_lists_download_queries_do_not_grow(client,
                                                        export_worlds,
                                                        page):
    """
    The download of the shown data as .csv, offered to a signed-in user
    under the issue list of each of the four pages, has a line for each
    issue and its own column (the emblems of the issue or its indicia
    publisher), and runs as many queries for six series as for two:
    what the columns read comes for all the rows at once.
    """
    few, many = export_worlds
    _login(client)
    # the first download of the run also fills the caches of Django
    _export(client, few, page)
    few_lines, few_queries = _export(client, few, page)
    many_lines, many_queries = _export(client, many, page)

    shown = 'own' if page == 'brand_use' else 'all'
    assert len(many_lines) == 1 + 3 * len(many['codes'][shown])
    column = 'Indicia Publisher' if page in ('brand', 'brand_use') \
        else "Publisher's Brand Emblem"
    assert column in many_lines[0]
    assert many_queries == few_queries


@pytest.mark.parametrize('sort', ['brand_emblem', '-brand_emblem'])
@pytest.mark.parametrize('display', DISPLAYS)
def test_brand_group_emblem_sort_reads_the_emblems_once(client, shape_world,
                                                        display, sort):
    """
    Sorted by the emblems of the group, the query that sorts the issues
    of the brand group reads the emblems of the issues once, in the join
    whose names it concatenates, not again in a subquery of the emblems
    of the group: each issue the join keeps has an emblem of the group.
    """
    _, sqls, _ = _page(client,
                       shape_world['brand_group'].get_absolute_url(),
                       {'display': display, 'sort': sort})

    ordered = _ordered_page_query(sqls)
    assert 'IN (SELECT' not in ordered, ordered


@pytest.mark.parametrize('sort', ['brand_emblem', '-brand_emblem'])
def test_brand_group_emblem_sort_download_queries_do_not_grow(
        client, export_worlds, sort):
    """
    The .csv download of the brand group sorted by its emblems has a
    line for each issue and runs as many queries for six series as for
    two: what the columns read comes for all the rows at once in this
    sort too.
    """
    few, many = export_worlds
    _login(client)
    # the first download of the run also fills the caches of Django
    _export(client, few, 'brand_group', sort)
    _, few_queries = _export(client, few, 'brand_group', sort)
    many_lines, many_queries = _export(client, many, 'brand_group', sort)

    assert len(many_lines) == 1 + 3 * len(many['codes']['all'])
    assert many_queries == few_queries


def test_brand_group_shows_an_issue_of_two_emblems_once(client, db):
    """
    The brand group page, in its default order, lists the issues of each
    emblem of the group, and an issue with two of them once: of a group
    with two emblems, an issue of the first, one of the second and one of
    both, the page shows and counts three issues.
    """
    publisher = _publisher('Group Both')
    group = BrandGroup.objects.create(name='Group Both', parent=publisher,
                                      year_began=1950)
    first, second = [Brand.objects.create(name='Emblem Both %s' % name,
                                          year_began=1950)
                     for name in ['First', 'Second']]
    first.group.add(group)
    second.group.add(group)
    series = _series(publisher, 'Group Both')
    issues = [_issue(series, '1990-0%d-01' % (number + 1), emblem)
              for number, emblem in enumerate([first, second, first])]
    issues[2].brand_emblem.add(second)

    content, _, context = _page(client, group.get_absolute_url())

    assert context['page'].paginator.count == 3
    for issue in issues:
        assert content.count('href="/issue/%d/"' % issue.id) == 1
    assert _shown_ids(content) == [issue.id for issue in issues]


@pytest.mark.parametrize('page', ['brand', 'brand_group', 'brand_use'])
@pytest.mark.parametrize('export', ['db_csv', 'db_json'])
def test_brand_raw_downloads_come_by_series_name_and_sort_code(
        client, order_world, page, export):
    """
    The raw downloads of the issues of a brand emblem, a brand group and
    a brand use, for a signed-in user, have the issues by series name,
    then by sort code: the issue of "Alpha", then those of the three
    series "Same" by their sort codes, 0, 2 and 5.
    """
    _login(client)

    response = client.get(order_world[page].get_absolute_url(),
                          {'_export': export})

    assert response.status_code == 200
    text = response.getvalue().decode('utf-8-sig')
    if export == 'db_json':
        sort_codes = [row['sort_code'] for row in json.loads(text)]
    else:
        sort_codes = [int(row['sort code'])
                      for row in csv.DictReader(text.splitlines())]
    assert sort_codes == [9, 0, 2, 5]


@pytest.mark.parametrize('page,sort', PAGE_TIE_SORTS)
def test_brand_issue_lists_sort_the_issues_of_a_series_by_sort_code(
        client, tie_world, page, sort):
    """
    Sorted by brand emblem or by indicia publisher, the issues of one
    series with the same emblem and the same indicia publisher come by
    their sort code, from the lowest, and from the highest when the sort
    is descending. The three issues are made with the sort codes 7, 5
    and 6, so neither order is the order of their ids.
    """
    series = _series(tie_world['brand_use'].publisher, 'Sort Codes')
    issues = {}
    for sort_code in [7, 5, 6]:
        issue = Issue.objects.create(
            number=str(sort_code), series=series, sort_code=sort_code,
            key_date='1990-01-00',
            indicia_publisher=tie_world['indicia_publisher'])
        issue.brand_emblem.add(tie_world['brand'])
        issues[sort_code] = issue.id

    content, _, _ = _page(client, tie_world[page].get_absolute_url(),
                          {'sort': sort})

    expected = [7, 6, 5] if sort.startswith('-') else [5, 6, 7]
    assert [issue_id for issue_id in _shown_ids(content)
            if issue_id in issues.values()] \
        == [issues[sort_code] for sort_code in expected]


def test_brand_page_order_of_the_uses_ends_with_the_use_id(client, db):
    """
    The query of the uses of the brand emblem page ends its order with
    the id of the use, so that two uses of the same publisher from the
    same year always come in the same order.
    """
    emblem = Brand.objects.create(name='Emblem Equal Uses', year_began=1950)
    publisher = _publisher('Equal Uses')
    uses = [BrandUse.objects.create(publisher=publisher, emblem=emblem,
                                    year_began=1990) for _ in range(2)]

    content, sqls, _ = _page(client, emblem.get_absolute_url())

    for use in uses:
        assert 'href="%s"' % use.get_absolute_url() in content
    [order] = [match.group(1) for match in
               (re.search(r' FROM `gcd_brand_use` .* ORDER BY (.+)$', sql)
                for sql in sqls) if match]
    assert order.endswith('`gcd_brand_use`.`id` ASC'), order


def test_brand_use_page_random_cover_can_be_the_last(client, db,
                                                     monkeypatch):
    """
    The random cover of the brand use page can be that of the last of its
    issues with a cover: with a draw that always gives its highest
    number, the page shows the cover of the third of three issues with a
    cover, not of an issue without one that comes after it.
    """
    publisher = _publisher('Last Cover')
    emblem = Brand.objects.create(name='Emblem Last Cover', year_began=1950)
    use = BrandUse.objects.create(publisher=publisher, emblem=emblem,
                                  year_began=1990, year_ended=1999)
    series = _series(publisher, 'Last Cover')
    covered = [_issue(series, '1990-01-00', emblem) for _ in range(3)]
    for issue in covered:
        Cover.objects.create(issue=issue)
    _issue(series, '1990-01-00', emblem)
    monkeypatch.setattr(details, 'randint', lambda low, high: high)

    content, _, _ = _page(client, use.get_absolute_url())

    assert re.findall(r'href="/issue/(\d+)/cover/4/"', content) \
        == [str(covered[-1].id)]
