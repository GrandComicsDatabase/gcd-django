# -*- coding: utf-8 -*-
"""
The grid of the issues of a publisher in a month and the grids of covers,
that is the cover calendars of a publisher, the gallery of a series and
the covers uploaded on a day, run as many queries for many rows as for
few, and each row still shows the name, the publisher code number and the
cover of its issue. Covers equal in all the columns of a sort come in the
order of their ids, and the Issue sort keeps the series in the order of
their ids in both directions.
"""
import re
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Cover, Issue, Publisher, Series, Story,
                             StoryType)
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (Changeset, ChangesetComment, CoverRevision,
                            CTYPES)
from apps.stddata.models import Country, Language

DAY = datetime(2020, 5, 4, 12, 0, tzinfo=timezone.utc)
MONTH = {'year': 2020, 'month': 3}
ISSUE_CALENDARS = ['publisher_monthly_issues_on_sale',
                   'publisher_monthly_issues_pub_date']
COVER_CALENDARS = ['publisher_monthly_covers_on_sale',
                   'publisher_monthly_covers_pub_date']
DAILY = ['covers_by_date', 'my_covers_by_date']
COVER_GRIDS = COVER_CALENDARS + ['series_covers'] + DAILY
# the grids that show the publisher code number of an issue
CODE_GRIDS = ISSUE_CALENDARS + COVER_CALENDARS + ['series_covers']
SORTS = ['issue', 'publisher', 'publication_date', 'on_sale_date']


def _publisher(name):
    """Create a publisher in a country of its own."""
    number = Country.objects.count()
    country = Country.objects.create(code='z%d' % number,
                                     name='Testland %s' % name)
    return Publisher.objects.create(name=name, country=country,
                                    year_began=1950)


def _series(name, publisher, country=None):
    """Create a series of the publisher."""
    language = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Q'})[0]
    return Series.objects.create(
        name=name, sort_name=name, year_began=2020,
        country=country or publisher.country, language=language,
        publisher=publisher, is_comics_publication=True, has_gallery=True,
        publication_dates='2020')


def _issue(series, number, sort_code, **values):
    """Create an issue of March 2020."""
    return Issue.objects.create(
        number=str(number), series=series, sort_code=sort_code,
        publication_date='March 2020', key_date='2020-03-00',
        on_sale_date='2020-03-04', **values)


def _code(issue, number, type_id=1, deleted=False):
    """Give the issue a publisher code number."""
    kind = CodeNumberType.objects.get_or_create(
        id=type_id, defaults={'name': 'Test Code %d' % type_id})[0]
    PublisherCodeNumber.objects.create(issue=issue, number=number,
                                       number_type=kind, deleted=deleted)


@pytest.fixture
def editor(db):
    """Return an editor with some IMPs, so that My Covers is offered."""
    user = User.objects.create_user('cover_editor')
    Indexer.objects.create(user=user, imps=10,
                           country=_publisher('Editor Home').country)
    return user


@pytest.fixture
def world(editor):
    """Return the editor, and the publisher and series of the grids."""
    publisher = _publisher('Test Publisher')
    return {'editor': editor, 'publisher': publisher,
            'series': _series('Test Series', publisher)}


def _cover(world, issue, **values):
    """
    Create a cover of the issue, uploaded on DAY in a change of the
    editor that was approved on that day.
    """
    cover = Cover.objects.create(issue=issue, last_upload=DAY, **values)
    changeset = Changeset.objects.create(
        state=states.APPROVED, indexer=world['editor'],
        change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=changeset, cover=cover,
                                 issue=issue)
    comment = ChangesetComment.objects.create(
        changeset=changeset, commenter=world['editor'], text='',
        old_state=states.REVIEWING, new_state=states.APPROVED)
    ChangesetComment.objects.filter(id=comment.id).update(created=DAY)
    return cover


def _add_rows(world, page, count):
    """
    Create count issues for the page, each with an unnamed variant, both
    with a cover and a publisher code number of their own, and return
    them as pairs. Each issue has its own series, publisher and country
    where the page can show more than one: a calendar shows one
    publisher, a gallery one series.
    """
    rows = []
    first = Issue.objects.count()
    for n in range(first, first + count):
        if page == 'series_covers':
            series = world['series']
        elif page in DAILY:
            series = _series('Series %d' % n, _publisher('Publisher %d' % n))
        else:
            series = _series('Series %d' % n, world['publisher'],
                             _publisher('Other %d' % n).country)
        issue = _issue(series, n, 2 * n)
        variant = _issue(series, n, 2 * n + 1, variant_of=issue,
                         variant_cover_status=3)
        for one, code in [(issue, 'A-%d' % n), (variant, 'V-%d' % n)]:
            _cover(world, one)
            _code(one, code)
        rows.append((issue, variant))
    return rows


def _get(client, world, page, params=None):
    """Return the response of the page and the queries it ran."""
    if page == 'series_covers':
        kwargs = {'series_id': world['series'].id}
    elif page in DAILY:
        kwargs = {'show_date': '2020-05-04'}
    else:
        kwargs = dict(MONTH, publisher_id=world['publisher'].id)
    params = params or {}
    if page in ISSUE_CALENDARS:
        params['display'] = 'grid'
    if page == 'my_covers_by_date':
        client.force_login(world['editor'])
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse(page, kwargs=kwargs), params)
    assert response.status_code == 200
    return response, [query['sql'] for query in queries]


def _ids(response):
    """Return the ids of the rows of the page, in their order."""
    return [row.record.id for row in response.context['table'].paginated_rows]


@pytest.mark.parametrize('page, shown', [
    *[(page, 1) for page in ISSUE_CALENDARS],
    *[(page, 2) for page in COVER_GRIDS]])
def test_queries_do_not_grow_with_the_rows(client, world, page, shown):
    """
    A grid runs as many queries for six issues as for three. The
    calendars of the issues show no variants, the grids of covers show
    the cover of each issue and of its variant.
    """
    _add_rows(world, page, 3)
    # the first request fills the caches of the process
    _get(client, world, page)
    response, few = _get(client, world, page)
    assert len(_ids(response)) == 3 * shown

    _add_rows(world, page, 3)
    response, many = _get(client, world, page)

    assert len(_ids(response)) == 6 * shown
    assert len(many) == len(few), '\n'.join(many)


@pytest.mark.parametrize('page', ISSUE_CALENDARS)
def test_issue_grid_names_each_issue(client, settings, world, page):
    """
    A row of the grid of the issues shows the series, the number, the
    code number, the publisher and the cover of the issue; a variant has
    no row and its cover is not shown.
    """
    settings.FAKE_IMAGES = False
    rows = _add_rows(world, page, 2)
    content = _get(client, world, page)[0].content.decode()

    assert content.count('title="Testland Test Publisher"') >= 2
    for issue, variant in rows:
        assert '<a href="%s">Series %s</a> (2020 series) ' \
               '<a href="%s">#%s (A-%s)</a>' % (
                 issue.series.get_absolute_url(), issue.number,
                 issue.get_absolute_url(), issue.number,
                 issue.number) in content
        assert '/%d.jpg' % issue.cover_set.get().id in content
        assert variant.get_absolute_url() not in content
        assert '/%d.jpg' % variant.cover_set.get().id not in content


@pytest.mark.parametrize('page', ISSUE_CALENDARS)
def test_issue_grid_shows_the_first_active_cover(client, settings, world,
                                                 page):
    """
    The grid of the issues shows the active cover with the lowest
    position, and none for an issue whose only cover is deleted.
    """
    settings.FAKE_IMAGES = False
    series = _series('Series', world['publisher'])
    issue, empty = _issue(series, 1, 1), _issue(series, 2, 2)
    later = _cover(world, issue, position=1)
    first = _cover(world, issue, position=0)
    gone = [_cover(world, issue, position=-1, deleted=True),
            _cover(world, empty, deleted=True)]
    content = _get(client, world, page)[0].content.decode()

    assert '/%d.jpg' % first.id in content
    for cover in [later] + gone:
        assert '/%d.jpg' % cover.id not in content
    assert empty.get_absolute_url() in content
    assert content.count('img/nocover_medium.png') == 1


@pytest.mark.parametrize('display', [{}, {'display': 'list'}])
@pytest.mark.parametrize('page', ISSUE_CALENDARS)
def test_issue_list_shows_the_longest_story(client, world, page, display):
    """
    The same page as a list shows the longest comic story of each issue,
    not a longer one that is deleted or a longer text story.
    """
    issue = _add_rows(world, page, 1)[0][0]
    for number, (pages, type_name, deleted) in enumerate([
            (8, 'comic story', False), (20, 'comic story', False),
            (12, 'comic story', False), (30, 'comic story', True),
            (40, 'text story', False)]):
        Story.objects.create(
            issue=issue, sequence_number=number, deleted=deleted,
            type=StoryType.objects.get(name=type_name),
            title='Story of %d pages' % pages, page_count=Decimal(pages))
    kwargs = dict(MONTH, publisher_id=world['publisher'].id)
    response = client.get(reverse(page, kwargs=kwargs), display)

    content = response.content.decode()
    assert 'Story of 20 pages' in content
    for pages in (8, 12, 30, 40):
        assert 'Story of %d pages' % pages not in content


@pytest.mark.parametrize('page', COVER_GRIDS)
def test_cover_grid_names_each_issue(client, settings, world, page):
    """
    A row of a grid of covers shows the cover and the name of its issue:
    in a calendar with the series, in a gallery without it, both with
    the code number and the mark of an unnamed variant; on the pages of
    a day with the series, its year and the publisher.
    """
    settings.FAKE_IMAGES = False
    rows = _add_rows(world, page, 2)
    content = _get(client, world, page)[0].content.decode()

    for issue, variant in rows:
        n = issue.number
        if page in DAILY:
            names = ['Series %s #%s (2020 series)' % (n, n)] * 2
            assert issue.series.publisher.get_absolute_url() in content
            assert 'title="Testland Publisher %s"' % n in content
        else:
            names = ['%s (A-%s)' % (n, n),
                     '%s [unnamed variant] (V-%s)' % (n, n)]
        if page in COVER_CALENDARS:
            names = ['Series %s (Test Publisher, 2020 series) #%s' % (n, name)
                     for name in names]
        for one, name in zip([issue, variant], names):
            assert '<a href="%s">%s</a>' % (one.get_absolute_url(),
                                            name) in content
            assert '/%d.jpg' % one.cover_set.get().id in content


@pytest.mark.parametrize('page', COVER_GRIDS)
def test_cover_grid_leaves_out_a_deleted_cover(client, world, page):
    """A deleted cover has no row in any grid of covers."""
    issue = _add_rows(world, page, 1)[0][0]
    _cover(world, issue, deleted=True)
    expected = Cover.objects.filter(deleted=False).values_list('id',
                                                               flat=True)

    assert sorted(_ids(_get(client, world, page)[0])) == sorted(expected)


@pytest.mark.parametrize('page', CODE_GRIDS)
def test_only_one_active_code_number_is_shown(client, world, page):
    """
    The name of an issue shows its publisher code number when it has just
    one that is active and of type 1: not one of two, not a deleted one
    and not one of another type, which do not hide the one to show.
    """
    issues = [_issue(world['series'], n, n) for n in range(1, 6)]
    for issue in issues:
        _cover(world, issue)
    shown, two, deleted, other, _ = issues
    _code(shown, 'CODE-one')
    _code(shown, 'CODE-one-deleted', deleted=True)
    _code(shown, 'CODE-one-other', type_id=2)
    _code(two, 'CODE-two-first')
    _code(two, 'CODE-two-second')
    _code(deleted, 'CODE-deleted', deleted=True)
    _code(other, 'CODE-other', type_id=2)
    response, _ = _get(client, world, page)

    assert len(_ids(response)) == 5
    codes = re.findall(r'CODE-[\w-]+', response.content.decode())
    assert set(codes) == {'CODE-one'}


@pytest.mark.parametrize('page, sort', [
    *[('covers_by_date', sort) for sort in SORTS],
    *[('covers_by_date', '-' + sort) for sort in SORTS],
    *[(page, '') for page in COVER_GRIDS]])
def test_cover_sort_ends_with_the_cover_id(client, world, page, sort):
    """
    The query that sorts the covers of a page ends its order with the id
    of the cover, ascending in both directions of the sort, so that
    covers with the same sort values always come in the same order.
    """
    _add_rows(world, page, 1)
    _, sqls = _get(client, world, page, {'sort': sort} if sort else None)

    [order] = [match.group(1) for match in
               (re.search(r' FROM `gcd_cover` .* ORDER BY (.+) LIMIT \d+$',
                          sql) for sql in sqls)
               if match]
    keys = order.split(', ')
    assert len(keys) > 1
    assert keys[-1] == '`gcd_cover`.`id` ASC', order
    assert order.count('`gcd_cover`.`id`') == 1


@pytest.mark.parametrize('sort, reverse_numbers', [
    ('issue', False), ('-issue', True), ('publisher', False),
    ('-publisher', True), ('publication_date', False),
    ('-publication_date', True), ('on_sale_date', False),
    ('-on_sale_date', True)])
def test_equal_covers_come_once_in_the_order_of_their_ids(
        client, world, sort, reverse_numbers):
    """
    Two series with the same name, whose covers were uploaded last series
    and last issue first, and an issue with two covers: the two pages of
    the day show each cover once, equal covers in the order of their ids.
    The Issue sort shows one series after the other, by their ids also
    when it is descending; the other sorts mix the issues of the two.
    """
    twins = [_series('Twin Series', world['publisher']) for _ in range(2)]
    issues = [_issue(series, n, n) for series in twins
              for n in range(1, 31)]
    covers = [_cover(world, issue) for issue in reversed(issues)]
    covers.append(_cover(world, issues[0]))
    sign = -1 if reverse_numbers else 1
    by_series = sort in ('issue', '-issue')
    expected = [cover.id for cover in sorted(
        covers, key=lambda cover: (cover.issue.series_id if by_series else 0,
                                   sign * cover.issue.sort_code, cover.id))]

    pages = [_ids(_get(client, world, 'covers_by_date',
                       {'sort': sort, 'page': number})[0])
             for number in (1, 2)]

    assert [len(ids) for ids in pages] == [50, 11]
    assert pages[0] + pages[1] == expected
