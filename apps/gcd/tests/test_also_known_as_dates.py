"""The database finds and sorts an "also known as" record by the dates it
shows, those of the issue it names.

Sources, #1179: "Its other fields stay empty: cover, sequences and issue
data are shown from the indexed issue" and "In the second series the
record sits at its place". Each check also reads ordinary issues in the
same list, so that they stay as they were.
"""

import re
from types import SimpleNamespace

import markdown
import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.db import connection
from django.template.loader import render_to_string
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.markdown_extension import GCDFieldExtension
from apps.gcd.models import Issue, Series, SeriesBond, SeriesBondType
from apps.gcd.search_indexes import IssueIndex
from apps.gcd.tests.test_also_known_as_one_issue import (  # noqa: F401
    ALSO_KNOWN_AS, CLASSIC, PREVIEW, VARIANT, _found, _search, _series,
    catalog)
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale

ISSUES = {'target': 'issue', 'pub_name': 'Test Publisher'}


def _names(catalog, ids):  # noqa: F811
    """Return the names in the fixture of the issues with these ids."""
    names = {getattr(catalog, name).id: name
             for name in ('base', 'twelve', 'thirteen', 'record')}
    return [names[number] for number in ids]


def _login(client, catalog):  # noqa: F811
    """Log in an editor who can approve."""
    user = User.objects.create(username='approver', is_superuser=True)
    Indexer.objects.create(user=user, country=catalog.publisher.country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(name='Scale'),
        default_language=catalog.second.language)
    client.force_login(user)


@pytest.mark.parametrize('view', (CLASSIC, PREVIEW))
@pytest.mark.parametrize('fields, expected', [
    ({'start_date': '1966-01-01', 'end_date': '1966-01-31'},
     {'base', 'record'}),
    ({'start_date': '1966-01-01'}, {'base', 'record'}),
    ({'end_date': '1965-12-31'}, {'twelve', 'thirteen'}),
    ({'start_date': '1965-12-01', 'end_date': '1965-12-31',
      'use_on_sale_date': 'on'}, {'base', 'record'}),
    ({'end_date': '1965-12-01', 'use_on_sale_date': 'on'},
     {'twelve', 'thirteen'}),
    ({'issue_date': 'gennaio'}, {'base', 'record'}),
    ({'issue_date': 'dicembre'}, {'thirteen'}),
    ({'issue_date': 'gennaio', 'issues': '12', 'logic': 'True'},
     {'base', 'record', 'twelve'}),
])
def test_search_by_date(client, catalog, view, fields, expected):  # noqa: F811
    """The record is found with its issue and only with it."""
    found = _found(_search(client, view, **dict(ISSUES, **fields)))
    assert set(_names(catalog, found)) == expected


def test_sequences_by_date(client, catalog):  # noqa: F811
    """A search for sequences by date reads the date of their own issue."""
    query = dict(ISSUES, target='sequence')
    found = _found(_search(client, start_date='1966-01-01',
                           end_date='1966-01-31', **query))
    assert found == set(catalog.base.story_set.values_list('id', flat=True))
    assert len(found) == 2
    assert not _found(_search(client, end_date='1965-12-31', **query))


def test_search_by_date_names_the_empty_date(client, catalog):  # noqa: F811
    """The ids of the records stand beside their empty date. On the whole
    catalog MySQL then reads the index of the date: 0.2 s for 1990-1995,
    4.7 s with the ids alone."""
    with CaptureQueriesContext(connection) as captured:
        _search(client, start_date='1966-01-01', **ISSUES)
    [ids] = {found for query in captured for found in re.findall(
        r"`id` IN \((\d+)\) AND `gcd_issue`.`key_date` = ''",
        query['sql'])}
    assert ids == str(catalog.record.id)


@pytest.mark.parametrize('extra', ({}, {'use_on_sale_date': 'on'}))
def test_search_order_by_date(client, catalog, extra):  # noqa: F811
    """Ordered by date the record stands beside its issue; an ordinary
    issue without a date stays first."""
    Issue.objects.filter(id=catalog.twelve.id).update(
        key_date='', on_sale_date='')
    Issue.objects.filter(id=catalog.thirteen.id).update(
        on_sale_date='1965-11-30')
    response = _search(client, order1='date', **dict(ISSUES, **extra))
    rows = [item.id for item in response.context['page'].object_list]
    names = _names(catalog, rows)
    assert names[:2] == ['twelve', 'thirteen']
    assert set(names[2:]) == {'base', 'record'}


def test_default_order_keeps_the_place(client, catalog):  # noqa: F811
    """The form's own order, Series then Date: in Second Series the
    record 34 stands after 12 and 13, not before them."""
    response = _search(client, order1='series', order2='date', **ISSUES)
    rows = [item.id for item in response.context['page'].object_list]
    assert _names(catalog, rows) == ['twelve', 'thirteen', 'record', 'base']


def test_api_year(client, catalog):  # noqa: F811
    """The API finds the record by the year it answers."""
    def found(year):
        url = '/api/series/name/Second Series/issue/34/year/%s/' % year
        return client.get(url, {'format': 'json'}).json()['results']

    assert [row['publication_date'] for row in found('1966')] == [
        'gennaio 1966']
    assert found('1965') == []


def test_search_index(catalog):  # noqa: F811
    """The index holds the record with the dates of its issue."""
    index = IssueIndex()
    record, base = [index.full_prepare(issue)
                    for issue in (catalog.record, catalog.base)]
    for name in ('year', 'date', 'key_date'):
        assert record[name] == base[name], name
    assert record['year'] == 1966
    assert 'gennaio 1966' in record['text']


def test_result_line_of_the_site_search(rf, catalog):  # noqa: F811
    """The line of the record and that of its issue end with the date."""
    request = rf.get('/searchNew/', {'q': 'x'})
    request.user = AnonymousUser()
    results = [SimpleNamespace(object=issue, model_name='issue')
               for issue in (catalog.record, catalog.base)]
    context = {'query': 'q=x', 'paginator': SimpleNamespace(count=2),
               'page': SimpleNamespace(object_list=results), 'facets': {},
               'filter_form': None, 'selected': [], 'sort': '',
               'facet_page': '', 'keeps_filters': False, 'kept_filters': []}
    page = render_to_string('search/tw_search.html', context,
                            request=request)
    for issue in (catalog.record, catalog.base):
        [line] = re.findall(
            '<a href="%s">(.*?)</td>' % issue.get_absolute_url(), page, re.S)
        assert '(gennaio 1966)' in line, issue


@pytest.mark.parametrize('export', ('csv', 'json'))
def test_download_query_count(client, catalog, export):  # noqa: F811
    """Six records in a download take the queries of two."""
    _login(client, catalog)

    def queries():
        _search(client, **dict(ISSUES, _export=export))
        with CaptureQueriesContext(connection) as captured:
            _search(client, **dict(ISSUES, _export=export))
        return len(captured)

    def records(first, last):
        for number in range(first, last):
            base = Issue.objects.create(
                series=catalog.base_series, number=str(number),
                sort_code=number, key_date='1970-01-00')
            Issue.objects.create(
                series=catalog.second, number='9%d' % number,
                sort_code=90 + number, variant_of=base,
                relation_type=ALSO_KNOWN_AS)

    records(2, 3)
    two = queries()
    records(3, 7)
    assert queries() == two


def test_index_count_of_a_series(catalog):  # noqa: F811
    """An indexed variant counts as before, a record does not count."""
    Issue.objects.filter(id=catalog.base.id).update(is_indexed=3)
    Issue.objects.create(series=catalog.base_series, number='1',
                         sort_code=2, variant_of=catalog.base,
                         variant_name='Cover B', is_indexed=3)
    Issue.objects.filter(id=catalog.record.id).update(is_indexed=3)
    assert catalog.base_series.stat_counts()['issue indexes'] == 2
    assert catalog.second.stat_counts()['issue indexes'] == 0


@pytest.mark.parametrize('variant, shown', ((False, False), (True, True)))
def test_reorder_button_of_a_singleton(client, catalog, variant,  # noqa: F811
                                       shown):
    """Nothing to reorder where the only other row is the record."""
    Series.objects.filter(id=catalog.base_series.id).update(
        is_singleton=True)
    if variant:
        Issue.objects.create(series=catalog.base_series, number='1',
                             sort_code=2, variant_of=catalog.base,
                             variant_name='Cover B')
    _login(client, catalog)
    response = client.get(catalog.base.get_absolute_url())
    url = reverse('reorder_series',
                  kwargs={'series_id': catalog.base_series.id})
    assert (url in response.content.decode()) is shown


def test_bonds_sort_by_the_dates_of_the_issue(catalog):  # noqa: F811
    """Two series that continue Test Series: the one that opens with a
    record of 1966 comes before the one of 1970."""
    kind = SeriesBondType.objects.first()
    later = _series(catalog.publisher, 'Later Series', 1950, 1970, 1)
    Issue.objects.create(series=later, number='1', sort_code=1,
                         key_date='1964-01-00')
    later.set_first_last_issues()
    opened = _series(catalog.publisher, 'Record Series', 1980, 1980, 1)
    Issue.objects.create(series=opened, number='1', sort_code=1,
                         variant_of=catalog.base,
                         relation_type=ALSO_KNOWN_AS)
    opened.set_first_last_issues()
    third = _series(catalog.publisher, 'Third Series', 1970, 1970, 1)
    Issue.objects.create(series=third, number='1', sort_code=1,
                         key_date='1970-01-00')
    third.set_first_last_issues()
    for target in (third, opened, later):
        SeriesBond.objects.create(origin=catalog.base_series, target=target,
                                  bond_type=kind)
    bonds = catalog.base_series.series_relative_bonds()
    with CaptureQueriesContext(connection) as captured:
        order = [bond.far_series.name for bond in sorted(bonds)]
    assert order == ['Later Series', 'Record Series', 'Third Series']
    assert len(captured) == 0


@pytest.mark.parametrize('named', (False, True))
@pytest.mark.parametrize('far, near', (('origin', 'target'),
                                       ('target', 'origin')))
def test_bond_compares_from_both_sides(catalog, far, near,  # noqa: F811
                                       named):
    """The record of 1966 stands between the issues of 1964 and of 1970
    on either side of the comparison: as the first or the last issue of
    its series, or named by the bond. The comparison reads nothing
    more."""
    kind = SeriesBondType.objects.first()
    for name, fields in (
            ('Record Series', {'variant_of': catalog.base,
                               'relation_type': ALSO_KNOWN_AS}),
            ('Early Series', {'key_date': '1964-01-00'}),
            ('Third Series', {'key_date': '1970-01-00'})):
        series = _series(catalog.publisher, name, 1980, 1980, 1)
        issue = Issue.objects.create(series=series, number='1', sort_code=1,
                                     **fields)
        if named:
            # the default issue of the series is then another one
            Issue.objects.create(series=series, number='0', sort_code=0,
                                 key_date='1975-01-00')
            Issue.objects.create(series=series, number='2', sort_code=2,
                                 key_date='1975-01-00')
        series.set_first_last_issues()
        SeriesBond.objects.create(
            bond_type=kind, **{far: series, near: catalog.base_series,
                               far + '_issue': issue if named else None})
    bonds = {bond.far_series.name: bond
             for bond in catalog.base_series.series_relative_bonds()}
    early, record, third = [
        bonds[name + ' Series'] for name in ('Early', 'Record', 'Third')]
    with CaptureQueriesContext(connection) as captured:
        assert early < record < third
        assert not record < early
        assert not third < record
    assert len(captured) == 0


def test_link_with_date(catalog):  # noqa: F811
    """[gcd_link_issue_with_date] of a record shows the date."""
    html = markdown.markdown(
        '[gcd_link_issue_with_date](%d)' % catalog.record.id,
        extensions=[GCDFieldExtension()])
    assert '(gennaio 1966)' in html


def test_calendars_list_the_comic_once(client, catalog):  # noqa: F811
    """The weekly on-sale list and its API show the issue, not the
    record: the same comic would stand there twice."""
    response = client.get('/api/issue/on_sale_weekly/1965/week/52/', headers={
        'accept': 'application/json'})
    rows = response.json()['results']
    assert len(rows) == 1 and rows[0]['series_name'].startswith('Test')
