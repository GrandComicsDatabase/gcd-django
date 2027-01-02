import re

import pytest

from django.contrib.auth.models import User
from django.db import connection
from django.db.models.signals import post_init
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags
from django_tables2 import Table
from django_tables2.rows import BoundRow

from apps.gcd.models import Issue, Publisher, Reprint, Series, Story
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Language


def _series(name, issue_count):
    """A series of the given name with issues numbered from 1."""
    country = Country.objects.get(code='us')
    publisher = Publisher.objects.get_or_create(
      name='Some Publisher', defaults={'country': country})[0]
    series = Series.objects.create(
      name=name, sort_name=name, publisher=publisher, country=country,
      language=Language.objects.get(code='en'), year_began=2020)
    Issue.objects.bulk_create(Issue(series=series, number=str(number),
                                    sort_code=number)
                              for number in range(1, issue_count + 1))
    return series


def _issue(series, number):
    """The active issue of a series with the given number."""
    return series.active_issues().get(number=str(number))


def _story(issue, number):
    """A comic story of an issue, a side of a reprint link."""
    return Story.objects.create(issue=issue, sequence_number=number,
                                type_id=STORY_TYPES['comic story'])


def _reprints_url(series):
    """The address of the reprints page of a series."""
    return '/series/%d/reprints/' % series.id


def _reprints_page(client, series):
    """The reprints page of a series, as a visitor sees it."""
    return client.get(_reprints_url(series))


@pytest.mark.django_db
def test_reprints_list_the_reprinted_issues_by_series(client):
    """Each issue lists the issues it reprints from, by series (#34)."""
    origin, other = _series('Origin Series', 4), _series('Other Series', 1)
    target = _series('Target Series', 4)
    first, second = _issue(target, 1), _issue(target, 2)
    # three stories from two issues of the same series: one entry each
    for number, origin_number in enumerate((2, 1, 1)):
        Reprint.objects.create(
          origin=_story(_issue(origin, origin_number), number),
          target=_story(first, number))
    # a link at the level of the issue counts as well
    Reprint.objects.create(origin_issue=_issue(origin, 3),
                           target_issue=second)
    Reprint.objects.create(origin=_story(_issue(other, 1), 0),
                           target=_story(second, 0))
    # deleted issues are left out on both sides
    Reprint.objects.create(origin_issue=_issue(origin, 4),
                           target_issue=second)
    Reprint.objects.create(origin_issue=_issue(origin, 4),
                           target_issue=_issue(target, 3))
    Reprint.objects.create(origin_issue=_issue(origin, 1),
                           target_issue=_issue(target, 4))
    Issue.objects.filter(series=origin, number='4').update(deleted=True)
    Issue.objects.filter(series=target, number='4').update(deleted=True)

    response = _reprints_page(client, target)

    assert response.status_code == 200
    assert list(response.context['table'].as_values()) == [
      ['Issue', 'Reprints From'],
      ['#1', 'Origin Series (Some Publisher, 2020 series) #1, #2'],
      ['#2', 'Origin Series (Some Publisher, 2020 series) #3; '
            'Other Series (Some Publisher, 2020 series) #1']]
    content = response.content.decode()
    assert '<a href="%s">#1</a>, <a href="%s">#2</a>' % (
      _issue(origin, 1).get_absolute_url(),
      _issue(origin, 2).get_absolute_url()) in content
    assert ('<a href="%s">Origin Series (Some Publisher, 2020 series)</a> '
            '<a href="%s">#3</a><br>'
            '<a href="%s">Other Series (Some Publisher, 2020 series)</a> '
            '<a href="%s">#1</a>') % (
      origin.get_absolute_url(), _issue(origin, 3).get_absolute_url(),
      other.get_absolute_url(), _issue(other, 1).get_absolute_url()) \
        in content


@pytest.mark.django_db
def test_reprints_of_a_series_without_reprints(client):
    """A series that reprints nothing shows an empty list."""
    series = _series('Some Series', 2)

    response = _reprints_page(client, series)

    assert response.status_code == 200
    assert 'No issues found.' in response.content.decode()


@pytest.mark.django_db
def test_series_page_links_to_the_reprints(client):
    """The series page links to its reprints page."""
    series = _series('Some Series', 1)

    response = client.get(reverse('show_series',
                                  kwargs={'series_id': series.id}))

    assert "href='%s'>" % _reprints_url(series) \
        in response.content.decode()


@pytest.mark.django_db
def test_reprints_need_no_query_per_issue(client):
    """A series of 20 issues needs the queries of a series of 1."""
    origin, other = _series('Origin Series', 20), _series('Other Series', 20)
    small, large = _series('Small Series', 1), _series('Large Series', 20)
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(source, number),
              target_issue=_issue(target, number))
      for target in (small, large)
      for source in (origin, other)
      for number in range(1, target.active_issues().count() + 1))
    _reprints_page(client, small)

    with CaptureQueriesContext(connection) as small_queries:
        _reprints_page(client, small)
    with CaptureQueriesContext(connection) as large_queries:
        response = _reprints_page(client, large)

    assert response.status_code == 200
    assert len(response.context['table'].page.object_list) == 20
    assert len(large_queries) == len(small_queries)


@pytest.mark.django_db
def test_reprints_escape_series_names_and_issue_numbers(client):
    """A series name and an issue number with markup show as text."""
    origin = _series('Tom & Jerry <b>', 0)
    marked = Issue.objects.create(series=origin, number='1<i>', sort_code=1)
    target = _series('Target Series', 1)
    Reprint.objects.create(origin_issue=marked,
                           target_issue=_issue(target, 1))
    content = _reprints_page(client, target).content.decode()
    assert 'Tom &amp; Jerry &lt;b&gt;' in content
    assert '1&lt;i&gt;' in content
    assert 'Jerry <b>' not in content
    assert '1<i>' not in content


def _query_shapes(queries):
    """The SQL of the queries with every number written as N."""
    return [re.sub(r'\d+', 'N', query['sql'])
            for query in queries.captured_queries]


@pytest.mark.django_db
def test_reprints_queries_do_not_grow_with_the_reprinted_issues(client):
    """
    An issue that reprints from 30 issues needs the same queries as one
    that reprints from one issue, numbers aside: no query lists the
    reprinted issues, so the page of a series that reprints thousands of
    issues sends no statement thousands of ids long.
    """
    origin = _series('Origin Series', 30)
    one, many = _series('One Series', 1), _series('Many Series', 1)
    Reprint.objects.create(origin_issue=_issue(origin, 1),
                           target_issue=_issue(one, 1))
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(origin, number),
              target_issue=_issue(many, 1))
      for number in range(1, 31))
    _reprints_page(client, one)

    with CaptureQueriesContext(connection) as one_queries:
        _reprints_page(client, one)
    with CaptureQueriesContext(connection) as many_queries:
        response = _reprints_page(client, many)

    assert response.status_code == 200
    assert list(response.context['table'].as_values())[1][1].count('#') \
        == 30
    assert _query_shapes(many_queries) == _query_shapes(one_queries)


@pytest.mark.django_db
def test_reprints_follow_the_order_of_the_issues(client):
    """
    The issues of the page and the issues each one reprints follow the
    order of the issues in their series, 9 before 10.
    """
    origin, target = _series('Origin Series', 10), _series('Target Series', 10)
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(origin, number),
              target_issue=_issue(target, number))
      for number in range(1, 11))
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(origin, number),
              target_issue=_issue(target, 1))
      for number in (10, 9))

    values = list(_reprints_page(client, target).context['table'].as_values())

    assert [row[0] for row in values[1:]] == [
      '#%d' % number for number in range(1, 11)]
    assert values[1][1] == \
        'Origin Series (Some Publisher, 2020 series) #1, #9, #10'


@pytest.mark.django_db
def test_reprints_follow_the_sort_names_of_the_series(client):
    """
    The series of the reprinted issues follow their sort names, as in
    the other lists of series, not the order in which they were added.
    """
    zeta, alpha = _series('Zeta Series', 1), _series('Alpha Series', 1)
    target = _series('Target Series', 1)
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(origin, 1), target_issue=_issue(target, 1))
      for origin in (zeta, alpha))

    values = list(_reprints_page(client, target).context['table'].as_values())

    assert values[1][1] == 'Alpha Series (Some Publisher, 2020 series) #1; ' \
        'Zeta Series (Some Publisher, 2020 series) #1'


@pytest.mark.django_db
def test_reprints_name_the_issues_without_a_query_per_issue(client):
    """
    The reprinted issues show their volume, number and title as their
    series wants them, and reading those needs no query per issue or per
    series: one issue reprints from one series, the other from 30.
    """
    origins = []
    for number in range(1, 31):
        origin = _series('Origin Series %02d' % number, 0)
        Series.objects.filter(id=origin.id).update(has_issue_title=True)
        origins.append(Issue.objects.create(
          series=origin, number='[nn]', sort_code=1, title='Title',
          volume=str(number), volume_not_printed=True,
          display_volume_with_number=True))
    one, many = _series('One Series', 1), _series('Many Series', 1)
    Reprint.objects.create(origin_issue=origins[0],
                           target_issue=_issue(one, 1))
    Reprint.objects.bulk_create(
      Reprint(origin_issue=issue, target_issue=_issue(many, 1))
      for issue in origins)
    _reprints_page(client, one)

    with CaptureQueriesContext(connection) as one_queries:
        _reprints_page(client, one)
    with CaptureQueriesContext(connection) as many_queries:
        response = _reprints_page(client, many)

    assert list(response.context['table'].as_values())[1][1].startswith(
      'Origin Series 01 (Some Publisher, 2020 series) #[v1]#[nn] - Title; '
      'Origin Series 02 (Some Publisher, 2020 series) #[v2]#[nn] - Title; ')
    assert len(many_queries) == len(one_queries)


@pytest.mark.django_db
def test_reprints_name_the_variants_of_the_reprinted_issues(client):
    """
    A reprinted variant shows its variant name, as in the issue column,
    so that it is not shown as a second #1, and reading those names needs
    no query per variant.
    """
    origin = _series('Origin Series', 2)
    first = _issue(origin, 1)
    Issue.objects.bulk_create(
      Issue(series=origin, number='1', variant_of=first, sort_code=number,
            variant_name='' if number == 3 else 'Cover %d' % number)
      for number in range(3, 33))
    one, many = _series('One Series', 1), _series('Many Series', 1)
    Reprint.objects.create(origin_issue=first, target_issue=_issue(one, 1))
    Reprint.objects.bulk_create(
      Reprint(origin_issue=issue, target_issue=_issue(many, 1))
      for issue in origin.active_issues())
    _reprints_page(client, one)

    with CaptureQueriesContext(connection) as one_queries:
        _reprints_page(client, one)
    with CaptureQueriesContext(connection) as many_queries:
        response = _reprints_page(client, many)

    assert list(response.context['table'].as_values())[1][1].startswith(
      'Origin Series (Some Publisher, 2020 series) #1, #2, '
      '#1 [unnamed variant], #1 [Cover 4], #1 [Cover 5], ')
    assert len(many_queries) == len(one_queries)


@pytest.mark.django_db
def test_reprints_download_makes_no_object_per_reprinted_issue(client):
    """
    The download of the whole list makes as many model objects for an
    issue that reprints from 30 issues as for one that reprints from one
    issue: for a series that reprints thousands of issues, the work of
    the download does not grow with them.
    """
    client.force_login(User.objects.create_user('reprints_exporter'))
    origin = _series('Origin Series', 30)
    one, many = _series('One Series', 1), _series('Many Series', 1)
    Reprint.objects.create(origin_issue=_issue(origin, 1),
                           target_issue=_issue(one, 1))
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(origin, number),
              target_issue=_issue(many, 1))
      for number in range(1, 31))
    objects = []

    def count(sender, **kwargs):
        """Note each model object made."""
        objects.append(sender)

    post_init.connect(count)
    try:
        client.get(_reprints_url(one), {'_export': 'csv'})
        objects.clear()
        one_export = client.get(_reprints_url(one), {'_export': 'csv'})
        one_objects = len(objects)
        objects.clear()
        many_export = client.get(_reprints_url(many), {'_export': 'csv'})
        many_objects = len(objects)
    finally:
        post_init.disconnect(count)

    assert one_export.status_code == many_export.status_code == 200
    assert many_export.content.decode().splitlines()[1] == \
        '#1,"Origin Series (Some Publisher, 2020 series) %s"' \
        % ', '.join('#%d' % number for number in range(1, 31))
    assert many_objects == one_objects


@pytest.mark.django_db
def test_reprints_download_reads_the_links_once(client):
    """
    The download of the whole list of a series of 30 issues that reprint
    other issues sends the queries of a series of one such issue: the
    reprinted issues of all the rows are read together, not row by row,
    so the download of a series with thousands of such issues sends few
    queries.
    """
    client.force_login(User.objects.create_user('reprints_exporter'))
    origin = _series('Origin Series', 30)
    one, many = _series('One Series', 1), _series('Many Series', 30)
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(origin, number),
              target_issue=_issue(target, number))
      for target in (one, many)
      for number in range(1, target.active_issues().count() + 1))
    client.get(_reprints_url(one), {'_export': 'csv'})

    with CaptureQueriesContext(connection) as one_queries:
        one_export = client.get(_reprints_url(one), {'_export': 'csv'})
    with CaptureQueriesContext(connection) as many_queries:
        many_export = client.get(_reprints_url(many), {'_export': 'csv'})

    assert one_export.status_code == many_export.status_code == 200
    rows = many_export.content.decode().splitlines()
    assert len(rows) == 31
    assert rows[30] == \
        '#30,"Origin Series (Some Publisher, 2020 series) #30"'
    assert len(many_queries) == len(one_queries)


def _download_of_30_issues(client):
    """
    A logged-in user, a series of one issue and a series of 30 issues,
    each issue reprinting the issue of the same number of another series.
    """
    client.force_login(User.objects.create_user('reprints_exporter'))
    origin = _series('Origin Series', 30)
    one, many = _series('One Series', 1), _series('Many Series', 30)
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(origin, number),
              target_issue=_issue(target, number))
      for target in (one, many)
      for number in range(1, target.active_issues().count() + 1))
    return one, many


@pytest.mark.django_db
def test_reprints_download_makes_no_cell_per_row(client, monkeypatch):
    """
    The download of a series of 30 issues that reprint other issues asks
    django-tables2 for as many cells as that of a series of one such
    issue: its work for each cell would be most of the time of the
    download of a series with thousands of such issues.
    """
    one, many = _download_of_30_issues(client)
    cells = []
    cell_value = BoundRow.get_cell_value

    def counted(row, name):
        """Note each cell asked of django-tables2."""
        cells.append(name)
        return cell_value(row, name)

    monkeypatch.setattr(BoundRow, 'get_cell_value', counted)
    one_export = client.get(_reprints_url(one), {'_export': 'csv'})
    one_cells = len(cells)
    many_export = client.get(_reprints_url(many), {'_export': 'csv'})
    many_cells = len(cells) - one_cells

    assert one_export.status_code == many_export.status_code == 200
    rows = many_export.content.decode().splitlines()
    assert rows[0] == 'Issue,Reprints From'
    assert rows[30] == \
        '#30,"Origin Series (Some Publisher, 2020 series) #30"'
    assert many_cells == one_cells


@pytest.mark.django_db
def test_reprints_download_reads_only_the_shown_issue_fields(client):
    """
    The download reads of the issues of the list only what it shows, not
    their long texts such as the notes: for a series with thousands of
    issues that reprint other issues, reading whole issues would cost a
    good part of the time of the download.
    """
    one, many = _download_of_30_issues(client)
    notes = '%s.%s' % (connection.ops.quote_name('gcd_issue'),
                       connection.ops.quote_name('notes'))

    with CaptureQueriesContext(connection) as queries:
        export = client.get(_reprints_url(many), {'_export': 'csv'})

    assert export.status_code == 200
    assert len(export.content.decode().splitlines()) == 31
    assert [query['sql'] for query in queries.captured_queries
            if notes in query['sql']] == []


@pytest.mark.django_db
def test_reprints_download_rows_are_those_of_django_tables2(client):
    """
    The rows of the downloads are those that django-tables2 makes for the
    table, also when a column is left out of the download, by the view or
    by the column itself.
    """
    origin = _series('Origin Series', 2)
    target = _series('Target Series', 2)
    for number in (1, 2):
        Reprint.objects.create(origin_issue=_issue(origin, number),
                               target_issue=_issue(target, number))
    table = _reprints_page(client, target).context['table']

    for left_out in (None, ['reprints'], ['issue']):
        assert list(table.as_values(left_out)) == \
            list(Table.as_values(table, left_out))
    table.columns['issue'].column.exclude_from_export = True
    assert list(table.as_values()) == list(Table.as_values(table))
    assert list(table.as_values())[2] == \
        ['Origin Series (Some Publisher, 2020 series) #2']


@pytest.mark.django_db
@pytest.mark.parametrize('route', ['series_reprints', 'series_details',
                                   'series_index_status'])
def test_issue_numbers_of_the_series_show_as_text(client, route):
    """
    In the Issue column of the reprints page, and of the other series
    pages whose tables share that column, an issue number and a variant
    name with markup show as text. The reprints page writes the number
    with a #, as it writes the numbers of the reprinted issues.
    """
    target = _series('Target Series', 0)
    marked = Issue.objects.create(series=target, number='1<b>&',
                                  variant_name='A<i>', sort_code=1)
    Reprint.objects.create(origin_issue=_issue(_series('Origin', 1), 1),
                           target_issue=marked)
    content = client.get(reverse(route, args=[target.id])).content.decode()
    number = '#1' if route == 'series_reprints' else '1'
    assert '>%s&lt;b&gt;&amp; [A&lt;i&gt;]</a>' % number in content
    assert '1<b>' not in content
    assert 'A<i>' not in content


@pytest.mark.django_db
@pytest.mark.parametrize('route', ['series_reprints', 'series_index_status',
                                   'series_covers'])
def test_publisher_names_of_the_headings_show_as_text(client, route):
    """
    In the heading of the reprints page, and of the other series pages
    that link the series and its publisher, a publisher name with markup
    shows as text, and the links to the series and the publisher stay.
    """
    target = _series('Target Series', 1)
    target.publisher = Publisher.objects.create(
      name='Tom & <b>Jerry</b>', country=target.country)
    target.save()
    Reprint.objects.create(origin_issue=_issue(_series('Origin', 1), 1),
                           target_issue=_issue(target, 1))
    content = client.get(reverse(route, args=[target.id])).content.decode()
    heading = ('<a href="%s">Target Series</a> (<a href="%s">Tom &amp; '
               '&lt;b&gt;Jerry&lt;/b&gt;</a>, 2020 series)' % (
                 target.get_absolute_url(),
                 target.publisher.get_absolute_url()))
    assert heading in content
    assert '<b>Jerry' not in content


@pytest.mark.django_db
def test_reprints_name_each_issue_of_the_series(client):
    """
    Issues of the series with one number have each their own name in the
    Issue column, made as the names of the reprinted issues: with the
    volume, the title and the mark of an unnamed variant. Reading these
    needs no query per issue: 21 issues need the queries of one.
    """
    origin = _issue(_series('Origin Series', 1), 1)
    one, many = _series('One Series', 1), _series('Many Series', 0)
    many.has_issue_title = True
    many.save()
    first = Issue.objects.create(series=many, number='1', sort_code=1)
    Issue.objects.bulk_create(
      Issue(series=many, number='1', sort_code=number, volume=str(number),
            display_volume_with_number=True, title='Title',
            variant_of=first if number > 3 else None)
      for number in range(2, 22))
    Reprint.objects.bulk_create(
      Reprint(origin_issue=origin, target_issue=issue)
      for target in (one, many) for issue in target.active_issues())
    _reprints_page(client, one)

    with CaptureQueriesContext(connection) as one_queries:
        _reprints_page(client, one)
    with CaptureQueriesContext(connection) as many_queries:
        response = _reprints_page(client, many)

    names = [row[0] for row in response.context['table'].as_values()][1:]
    assert names[:4] == ['#1', '#v2#1 - Title', '#v3#1 - Title',
                         '#v4#1 - Title [unnamed variant]']
    assert len(set(names)) == 21
    assert len(many_queries) == len(one_queries)


@pytest.mark.django_db
@pytest.mark.parametrize('count, issues', [(1, '1 issue'),
                                           (2, '2 issues')])
def test_heading_reads_right_for_one_and_for_many(client, count, issues):
    """The heading is a right sentence for one issue and for many."""
    target = _series('Target Series', count)
    origin = _issue(_series('Origin Series', 1), 1)
    for issue in target.active_issues():
        Reprint.objects.create(origin_issue=origin, target_issue=issue)

    content = _reprints_page(client, target).content.decode()

    assert ('1 to %d of %s of Target Series (Some Publisher, 2020 series) '
            'with reprints from other issues' % (count, issues)) \
        in ' '.join(strip_tags(content).split())


@pytest.mark.django_db
def test_reprints_name_a_one_shot(client):
    """
    A one-shot without a number, whose name on its own page is only that
    of its series, shows its number here, as the link needs a text.
    """
    origin = _series('One-Shot', 0)
    origin.is_singleton = True
    origin.save()
    issue = Issue.objects.create(series=origin, number='[nn]', sort_code=1)
    target = _series('Target Series', 1)
    Reprint.objects.create(origin_issue=issue,
                           target_issue=_issue(target, 1))

    response = _reprints_page(client, target)

    assert list(response.context['table'].as_values())[1] == [
      '#1', 'One-Shot (Some Publisher, 2020 series) [nn]']
    assert '<a href="%s">[nn]</a>' % issue.get_absolute_url() \
        in response.content.decode()


@pytest.mark.django_db
def test_a_one_shot_that_reprints_shows_its_number(client):
    """
    The Issue column of a one-shot without a number shows its number, as
    the link needs a text.
    """
    target = _series('One-Shot', 0)
    target.is_singleton = True
    target.save()
    issue = Issue.objects.create(series=target, number='[nn]', sort_code=1)
    Reprint.objects.create(origin_issue=_issue(_series('Origin', 1), 1),
                           target_issue=issue)

    content = _reprints_page(client, target).content.decode()

    assert '<a href="%s">[nn]</a>' % issue.get_absolute_url() in content


@pytest.mark.django_db
def test_reprints_follow_the_years_of_series_with_one_name(client):
    """
    Series with the same name follow their first years, not the order in
    which they were added.
    """
    later, earlier = _series('Same Name', 1), _series('Same Name', 1)
    Series.objects.filter(id=earlier.id).update(year_began=1961)
    target = _series('Target Series', 1)
    Reprint.objects.bulk_create(
      Reprint(origin_issue=_issue(origin, 1), target_issue=_issue(target, 1))
      for origin in (later, earlier))

    values = list(_reprints_page(client, target).context['table'].as_values())

    assert values[1][1] == 'Same Name (Some Publisher, 1961 series) #1; ' \
        'Same Name (Some Publisher, 2020 series) #1'


@pytest.mark.django_db
def test_reprints_page_reads_its_rows_once(client, monkeypatch):
    """
    The page takes the records of its rows as many times for each row with
    20 rows as with 10: the rows are not listed again at each row.
    """
    origin = _issue(_series('Origin Series', 1), 1)
    small, large = _series('Small Series', 10), _series('Large Series', 20)
    Reprint.objects.bulk_create(
      Reprint(origin_issue=origin, target_issue=issue)
      for target in (small, large) for issue in target.active_issues())
    reads = []
    record = BoundRow.record.fget

    def counted(row):
        """Note each time the record of a row is taken."""
        reads.append(row)
        return record(row)

    monkeypatch.setattr(BoundRow, 'record', property(counted))
    _reprints_page(client, small)
    small_reads = len(reads)
    _reprints_page(client, large)

    assert small_reads > 0
    assert len(reads) - small_reads == 2 * small_reads
