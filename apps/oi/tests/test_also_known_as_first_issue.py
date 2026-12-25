"""An "also known as" record added as the first issue of a series.

Source: issue #1179, Proposal: "In the second series the record sits at
its place: issue menu, Index Status, Cover Scan Status, issue count, and
Details by Issue, which gets an 'Also Known As' column, hidden when
empty"; "The issue page header gets a third line [...]: 'Also known as
<series> #<number>', with the Previous Issue, issue menu and Next Issue
of that series"; "The form asks for 'Add this issue after' (an issue of
that series) and the number; the change goes through the editing queue
like any issue change".

The second series here has no issues yet. The indexer reserves the
indexed issue, clicks Add Also Known As Issue In Series With ID, keeps
the "[add as first issue]" choice of the place and posts the number;
the change is submitted and an editor approves it. The record is then
the one issue of that series, and every page of the series shows it.
"""

from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.tests.test_also_known_as_pages import (
    NEXT, PREVIOUS, _path, _read, _status_cells)
from apps.oi.models import IssueRevision
from apps.oi.tests.test_also_known_as_editing import (
    _approve, _data, _open_add_form, _published, _record_form, _reserve,
    _series)

# The value of relation_type, from #1179: "2 also known as".
ALSO_KNOWN_AS = 2
FIRST_ISSUE = '[add as first issue]'
EMPTY_NAME = 'Empty Series (Test Publisher, 1995 series)'
BASE_NAME = 'Test Series (Test Publisher, 2026 series)'


@pytest.fixture
def indexer(client, any_indexer):
    """Log in an indexer who may reserve and approve its own changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture
def catalog(any_indexer, any_country, any_language):
    """Test Series #1, the indexed issue, and Empty Series, no issues.

    Test Series #1 is added through an approved change, so it can be
    reserved. Empty Series counts 0 issues.
    """
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    empty = _series(publisher, any_language, 'Empty Series', 1995, 0)
    base = _published(any_indexer, base_series, number='1',
                      title='Base Title', key_date='2026-05-00',
                      page_count=100)
    return SimpleNamespace(base_series=base_series, empty=empty, base=base)


def _post_first_issue(client, form, number):
    """Post the record form as rendered, keeping "[add as first issue]".

    The empty value of "Add this issue after" is that choice.
    """
    assert form['method'] == 'post'
    assert '' in form['selects']['after']['options']
    submit = next(s for s in form['submits']
                  if not (s[0] or '').startswith('cancel'))
    return client.post(form['action'],
                       _data(form, submit=submit, after='', number=number))


@pytest.fixture
def added(client, indexer, catalog):
    """Add the record "34" to Empty Series as its first issue, approved.

    Every step is a click or a form posted as the page renders it; the
    change is submitted and approved in the queue.
    """
    changeset = _reserve(client, catalog.base)
    response = _open_add_form(client, changeset, catalog.empty)
    page = response.content.decode(response.charset)
    assert FIRST_ISSUE in page
    form = _record_form(response)
    assert form is not None, 'no form with "after" and "number"'
    assert form['selects']['after']['chosen'] == ['']

    response = _post_first_issue(client, form, '34')

    assert response.status_code == 302
    assert IssueRevision.objects.filter(
        changeset=changeset, relation_type=ALSO_KNOWN_AS,
        series=catalog.empty, number='34').exists()
    _approve(changeset, indexer)
    record = Issue.objects.get(series=catalog.empty, number='34')
    return SimpleNamespace(record=record, **vars(catalog))


@pytest.mark.django_db
def test_record_is_the_one_issue_of_the_series(added):
    """The approved record is the issue of Empty Series and is counted.

    #1179: "In the second series the record sits at its place: [...]
    issue count".
    """
    record = added.record
    assert (record.relation_type, record.variant_of) == (ALSO_KNOWN_AS,
                                                         added.base)
    assert list(added.empty.active_issues().values_list(
        'number', flat=True)) == ['34']
    assert Series.objects.get(id=added.empty.id).issue_count == 1
    assert Series.objects.get(id=added.base_series.id).issue_count == 1


@pytest.mark.django_db
def test_series_page_shows_the_record(client, added):
    """The page of Empty Series has the record in both status grids.

    #1179: "In the second series the record sits at its place: [...]
    Index Status, Cover Scan Status"; "no '[unnamed variant]'".
    """
    response = client.get(reverse('show_series',
                                  kwargs={'series_id': added.empty.id}))
    page = _read(response)
    body = response.content.decode(response.charset)

    index_status = _status_cells(body, '<a name="index_status"></a>',
                                 '<a name="cover_status"></a>')
    assert [label for _, label, _ in index_status] == ['34']
    cover_status = _status_cells(body, '<a name="cover_status"></a>',
                                 '<a name="image_resources_status"></a>')
    assert [label for _, label, _ in cover_status] == ['34']
    assert '[unnamed variant]' not in page.text


@pytest.mark.django_db
def test_index_status_page_lists_the_record(client, added):
    """The Index Status page of Empty Series lists the record.

    #1179: "In the second series the record sits at its place: [...]
    Index Status"; "These records are not variant issues".
    """
    response = client.get(reverse('series_index_status',
                                  kwargs={'series_id': added.empty.id}))

    assert response.status_code == 200
    rows = list(response.context['table'].as_values())
    assert [row[0] for row in rows[1:]] == ['34']


@pytest.mark.django_db
def test_details_by_issue_names_the_indexed_issue(client, added):
    """Details by Issue of Empty Series names the indexed issue.

    #1179: "Details by Issue, which gets an 'Also Known As' column,
    hidden when empty"; for the record it shows the indexed issue, as
    "Bonelli Pocket (Sergio Bonelli Editore, 2026 series) #[1] (34)".
    """
    page = _read(client.get(reverse('series_details',
                                    kwargs={'series_id': added.empty.id})))

    tables = [[row for row in table if row] for table in page.tables]
    tables = [t for t in tables if t and 'Issue' in t[0]]
    assert tables, 'Details by Issue has no table of issues'
    header, *rows = tables[0]
    assert [dict(zip(header, row)).get('Issue') for row in rows] == ['34']
    assert dict(zip(header, rows[0])).get('Also Known As') == \
        '%s #1' % BASE_NAME


@pytest.mark.django_db
def test_indexed_issue_header_names_the_series(client, added):
    """The header of the indexed issue names Empty Series #34.

    #1179: "The issue page header gets a third line, with the classes of
    the two lines above it: 'Also known as <series> #<number>', with the
    Previous Issue, issue menu and Next Issue of that series". The
    record is the only issue of its series: no Previous Issue or Next
    Issue leads anywhere, and, as on the line of a series with one
    issue, the line has no menu to choose from.
    """
    page = _read(client.get(reverse('show_issue',
                                    kwargs={'issue_id': added.base.id})))

    assert 'Also known as %s #34' % EMPTY_NAME in page.text
    issue_links = {_path(href) for href, text in page.links
                   if PREVIOUS in text or NEXT in text}
    assert issue_links == set()


@pytest.mark.django_db
def test_issue_menu_has_the_record_first(client, added):
    """Once the series gets a next issue, the menu starts with the record.

    #1179: "In the second series the record sits at its place: issue
    menu"; the third line has "the Previous Issue, issue menu and Next
    Issue of that series". The record was added as the first issue, so
    an issue that follows it comes after it in the menu and is its
    Next Issue.
    """
    following = Issue.objects.create(series=added.empty, number='35',
                                     sort_code=added.record.sort_code + 1)
    # an issue added through the queue raises the count of its series
    Series.objects.filter(id=added.empty.id).update(issue_count=2)
    Series.objects.get(id=added.empty.id).set_first_last_issues()

    page = _read(client.get(reverse('show_issue',
                                    kwargs={'issue_id': added.base.id})))

    assert 'Also known as %s #34' % EMPTY_NAME in page.text
    menus = [[(value, selected) for value, selected, _ in s['options']]
             for s in page.selects]
    assert [(str(added.record.id), True),
            (str(following.id), False)] in menus
    assert (following.get_absolute_url(), NEXT) in {
        (_path(href), text) for href, text in page.links if NEXT in text}
