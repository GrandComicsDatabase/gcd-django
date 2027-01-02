"""The lists of issues on the compare page of an issue add: their rows and
the number of queries that they need."""
import re
from datetime import datetime, timezone

import pytest

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision, RevisionLock


def _issue(series, number, **fields):
    """An issue of the series, sorted by its number."""
    return Issue.objects.create(series=series, number=str(number),
                                sort_code=number, **fields)


def _change(indexer, state, change_type='issue'):
    """A changeset of the indexer in this state."""
    return Changeset.objects.create(indexer=indexer, state=state,
                                    change_type=CTYPES[change_type])


def _lock(indexer, issue, state):
    """Reserve the issue in a change of its own, which is in this state."""
    changeset = _change(indexer, state)
    IssueRevision.objects.create(changeset=changeset, issue=issue,
                                 series=issue.series, number=issue.number)
    RevisionLock.objects.create(locked_object=issue, changeset=changeset)
    return changeset


def _code(issue, *numbers):
    """Give the issue these publisher codes."""
    code_type, _ = CodeNumberType.objects.get_or_create(
      pk=1, defaults={'name': 'Publisher code'})
    for number in numbers:
        PublisherCodeNumber.objects.create(issue=issue, number=number,
                                           number_type=code_type)


def _add_issues(indexer, series, numbers, state=states.OPEN, **fields):
    """A change that adds issues with these numbers, in this order."""
    changeset = _change(indexer, state, 'issue_add')
    for sort_code, number in enumerate(numbers):
        IssueRevision.objects.create(
          changeset=changeset, series=series, number=str(number),
          revision_sort_code=sort_code, **fields)
    return changeset


def _approve(changeset):
    """Turn the added issues into issues of the series, as approval does."""
    for revision in changeset.issuerevisions.order_by('id'):
        revision.issue = Issue.objects.create(
          series=revision.series, number=revision.number,
          title=revision.title, sort_code=100 + revision.id)
        revision.committed = True
        revision.save()
    changeset.state = states.APPROVED
    changeset.save()


def _next_change(indexer, revision, day):
    """An approved change that follows the revision, made on this day."""
    changeset = _change(indexer, states.APPROVED)
    modified = datetime(2020, 1, day, 12, tzinfo=timezone.utc)
    later = IssueRevision.objects.create(
      changeset=changeset, issue=revision.issue, series=revision.series,
      number=revision.number, previous_revision=revision, committed=True)
    IssueRevision.objects.filter(id=later.id).update(modified=modified)
    Changeset.objects.filter(id=changeset.id).update(modified=modified)
    return changeset


def _compare(client, changeset):
    """The compare page of the changeset and the number of its queries."""
    client.force_login(changeset.indexer)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('compare', kwargs={'id': changeset.id}))
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def _grid(content):
    """The cells of Current issues: (link, color of the cell, text)."""
    content = content.split('<h3>Current issues</h3>', 1)[1]
    cells = re.findall(r'<div class="border ([^"]*)">\s*<a [^>]*'
                       r'href="([^"]*)">([^<]*)</a>', content)
    return [(href, next((name for name in classes.split()
                         if name.startswith('bg-')), ''), text)
            for classes, href, text in cells]


def _rows(content, heading):
    """The cells of each row of the table with this column heading, with
    the text of a link after its address."""
    table = re.search(r'<table[^>]*>((?:(?!</table>).)*<th> %s </th>.*?)'
                      r'</table>' % heading, content, re.S).group(1)
    rows = []
    for row in re.split(r'<tr[^>]*>', table)[2:]:
        cells = []
        for cell in re.split(r'<td[^>]*>', row)[1:]:
            cell = re.sub(r'<a [^>]*?href="([^"]*)"[^>]*>', r'\1 ', cell)
            cells.append(' '.join(re.sub(r'<[^>]*>', '', cell).split()))
        rows.append(cells)
    return rows


def _compare_url(changeset):
    """The link to the compare page of a next change."""
    return reverse('compare', kwargs={'id': changeset.id}) + '?collapse=1'


def _preview_url(revision):
    """The link to the preview of an issue revision."""
    return reverse('preview_revision', kwargs={'model_name': 'issue',
                                               'id': revision.id})


@pytest.mark.django_db
@pytest.mark.parametrize('numbers', [[50], [50, 51]])
def test_current_issues_need_the_same_queries_for_any_series_length(
        client, any_indexer, any_added_series, numbers):
    for number in (1, 2):
        _issue(any_added_series, number)
    changeset = _add_issues(any_indexer, any_added_series, numbers)
    _compare(client, changeset)
    content, short = _compare(client, changeset)
    assert len(_grid(content)) == 2

    _lock(any_indexer, _issue(any_added_series, 3), states.OPEN)
    _code(_issue(any_added_series, 4), 'K-1')
    _code(_issue(any_added_series, 5), 'K-2', 'K-3')
    _issue(any_added_series, 6)
    content, longer = _compare(client, changeset)

    assert len(_grid(content)) == 6
    assert longer == short


@pytest.mark.django_db
def test_added_issues_need_the_same_queries_for_any_number_of_them(
        client, any_indexer, any_added_series):
    two = _add_issues(any_indexer, any_added_series, [1, 2], title='Shared')
    five = _add_issues(any_indexer, any_added_series, [3, 4, 5, 6, 7],
                       title='Shared')
    for changeset in (two, five):
        _approve(changeset)
        for revision in changeset.issuerevisions.all():
            _next_change(any_indexer, revision, 1)
    _compare(client, two)

    content, few = _compare(client, two)
    assert len(_rows(content, 'Next Change')) == 2
    content, more = _compare(client, five)

    assert len(_rows(content, 'Next Change')) == 5
    assert more == few


@pytest.mark.django_db
def test_current_issues_show_reservations_and_publisher_codes(
        client, any_indexer, any_added_series, any_added_issue):
    series = any_added_series
    # made from last to first: the page has to sort them by sort code
    variant = _issue(series, 9, variant_of=any_added_issue,
                     variant_name='Newsstand')
    unusual = _issue(series, 8)
    both = _issue(series, 7)
    two_codes = _issue(series, 6)
    one_code = _issue(series, 5, title='A title')
    pending = _issue(series, 4)
    reserved = _issue(series, 3)
    plain = _issue(series, 2)
    _issue(series, 1, deleted=True)
    _issue(series, 10, variant_of=plain, variant_name='Cover B')
    _lock(any_indexer, reserved, states.OPEN)
    _lock(any_indexer, pending, states.PENDING)
    _code(one_code, 'K-5')
    _code(two_codes, 'K-6', 'K-66')
    _lock(any_indexer, both, states.REVIEWING)
    _code(both, 'K-7')
    # neither a code of another type nor a deleted one is shown
    other_type = CodeNumberType.objects.create(name='Another code')
    PublisherCodeNumber.objects.create(issue=plain, number='D-2',
                                       number_type=other_type)
    PublisherCodeNumber.objects.create(
      issue=reserved, number='K-3', deleted=True,
      number_type=CodeNumberType.objects.get(pk=1))
    # the lock names another change than the one that edits the issue
    IssueRevision.objects.create(
      changeset=_change(any_indexer, states.OPEN), issue=unusual,
      series=series, number=unusual.number)
    RevisionLock.objects.create(
      locked_object=unusual, changeset=_change(any_indexer, states.PENDING))

    content, _ = _compare(client, _add_issues(any_indexer, series, [50, 51]))

    assert _grid(content) == [
      (issue.get_absolute_url(), color, text) for issue, color, text in [
        (plain, '', '2'),
        (reserved, 'bg-red-400', '3'),
        (pending, 'bg-yellow-400', '4'),
        (one_code, '', '5 - A title (K-5)'),
        (two_codes, '', '6'),
        (both, 'bg-yellow-400', '7 (K-7)'),
        (unusual, 'bg-red-400', '8'),
        (variant, '', '9')]]


@pytest.mark.django_db
def test_added_issues_link_their_next_change(
        client, any_indexer, any_added_series):
    changeset = _add_issues(any_indexer, any_added_series, [7, 8, 9],
                            volume='2', title='Shared')
    first, second, third = changeset.issuerevisions.order_by('id')
    # the table follows the sort code, not the order of creation
    IssueRevision.objects.filter(id=first.id).update(revision_sort_code=5)
    _approve(changeset)
    changes = {}
    for revision, day in ((first, 3), (third, 4)):
        changes[revision.id] = _next_change(
          any_indexer, IssueRevision.objects.get(id=revision.id), day)

    content, _ = _compare(client, changeset)

    assert _rows(content, 'Next Change') == [
      ['2', '8', '#8 - Shared', _preview_url(second) + ' Preview', ''],
      ['2', '9', '#9 - Shared', _preview_url(third) + ' Preview',
       _compare_url(changes[third.id]) + ' Next Change (2020-01-04)'],
      ['2', '7', '#7 - Shared', _preview_url(first) + ' Preview',
       _compare_url(changes[first.id]) + ' Next Change (2020-01-03)']]


@pytest.mark.django_db
@pytest.mark.parametrize('state', [states.OPEN, states.PENDING,
                                   states.DISCARDED])
def test_added_issues_not_approved_have_no_next_change_column(
        client, any_indexer, any_added_series, state):
    Series.objects.filter(id=any_added_series.id).update(is_singleton=True)
    changeset = _add_issues(any_indexer, any_added_series, ['[nn]', '2'],
                            state=state)
    unnumbered, second = changeset.issuerevisions.order_by('id')

    content, _ = _compare(client, changeset)

    assert 'Next Change' not in content
    assert _rows(content, 'Preview') == [
      ['', '[nn]', '', _preview_url(unnumbered) + ' Preview'],
      ['', '2', '#2', _preview_url(second) + ' Preview']]


@pytest.mark.django_db
def test_bulk_change_links_the_next_change_of_its_issues(
        client, any_indexer, any_added_series):
    changeset = _change(any_indexer, states.APPROVED, 'issue_bulk')
    revisions = [
      IssueRevision.objects.create(
        changeset=changeset, issue=_issue(any_added_series, number),
        series=any_added_series, number=str(number), committed=True,
        revision_sort_code=sort_code)
      for number, sort_code in ((1, 3), (2, 1), (3, 2))]
    first, second, third = revisions
    changes = {revision.id: _next_change(any_indexer, revision, day)
               for revision, day in ((first, 5), (second, 6))}

    content, _ = _compare(client, changeset)

    def name(revision):
        """The Issue cell of the revision: its link and its name."""
        return '%s %s' % (revision.issue.get_absolute_url(), revision.issue)

    assert [(row[0], row[2]) for row in _rows(content, 'Next Change')] == [
      (name(second),
       _compare_url(changes[second.id]) + ' Next Change (2020-01-06)'),
      (name(third), ''),
      (name(first),
       _compare_url(changes[first.id]) + ' Next Change (2020-01-05)')]
