"""Reservation colors and query bounds on the public Series index grid."""

from html.parser import HTMLParser

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.issue import INDEXED
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision, RevisionLock
from apps.stddata.models import Country, Language


class _IndexStatusCells(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cells = []
        self.in_cell = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'div':
            classes = attrs.get('class', '').split()
            self.in_cell = 'hover:bg-blue-400' in classes
            self.color = next((name for name in classes
                               if name.startswith('bg-')), None)
        elif tag == 'a' and self.in_cell:
            self.cells.append((attrs['href'], self.color))


@pytest.fixture
def index_catalog(db):
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Index status country'})
    language, _ = Language.objects.get_or_create(
        code='zzy', defaults={'name': 'Index status language'})
    publisher = Publisher.objects.create(
        name='Index status publisher', country=country, year_began=1991)
    series, other_series = [Series.objects.create(
        name=name, sort_name=name, publisher=publisher, country=country,
        language=language, year_began=1991, is_comics_publication=False)
        for name in ('Index status series', 'Outside index status series')]
    owner = get_user_model().objects.create(username='index-status-owner')

    def make_issue(number, indexed, **fields):
        return Issue.objects.create(
            series=series, number=str(number), sort_code=number,
            is_indexed=INDEXED[indexed], **fields)

    def make_change(state):
        return Changeset.objects.create(
            state=state, indexer=owner, change_type=CTYPES['issue'])

    def add_revision(issue, state, **fields):
        change = make_change(state)
        IssueRevision.objects.create(
            changeset=change, issue=issue, series=series, number=issue.number,
            **fields)
        return change

    return series, other_series, make_issue, make_change, add_revision


def _render_index_status(client, series):
    with CaptureQueriesContext(connection) as queries:
        result = client.get(reverse('show_series', args=[series.pk]))
    assert result.status_code == 200
    body = result.content.decode(result.charset)
    html = body.split('<a name="index_status"></a>', 1)[1]
    html = html.split('<a name="image_resources_status"></a>', 1)[0]
    grid = _IndexStatusCells()
    grid.feed(html)
    return grid.cells, [query['sql'] for query in queries]


def _assert_issue_and_series_lock_lookups(sql):
    table = RevisionLock._meta.db_table
    lookups = [query for query in sql if table in query]
    assert len(lookups) == 2, lookups
    # One bulk Issue query and the existing single Series banner probe.
    assert sum(' IN ' in query.upper() for query in lookups) == 1
    assert sum('LIMIT 1' in query.upper() for query in lookups) == 1


def test_index_status_batches_issue_locks_and_uses_active_revision_state(
        client, index_catalog):
    series, other_series, issue, change, revision = index_catalog
    full = issue(1, 'full')
    partial = issue(2, 'partial')
    ten_percent = issue(3, 'ten_percent')
    some = issue(4, 'some_data')
    skeleton = issue(5, 'skeleton')
    opened = issue(6, 'full')
    pending = issue(7, 'full')
    discussed = issue(8, 'full')
    seen = issue(9, 'full')
    internal = issue(10, 'full', variant_of=full)
    outside_base = Issue.objects.create(
        series=other_series, number='11', sort_code=11)
    external = issue(11, 'full', variant_of=outside_base)

    # Legacy colors follow the IssueRevision even if a lock is inconsistent.
    revision(opened, states.OPEN)
    RevisionLock.objects.create(locked_object=opened,
                                changeset=change(states.REVIEWING))
    for obj, state in ((pending, states.PENDING),
                       (discussed, states.DISCUSSED), (seen, states.REVIEWING),
                       (internal, states.OPEN)):
        RevisionLock.objects.create(locked_object=obj,
                                    changeset=revision(obj, state))
    revision(pending, states.APPROVED)
    external_change = revision(external, states.OPEN, deleted=True)
    RevisionLock.objects.create(locked_object=external,
                                changeset=external_change)

    # An active revision alone, even with a Cover lock at the same ID, is
    # not an Issue lock. The normal indexing color must win.
    revision(partial, states.OPEN)
    cover = Cover.objects.create(pk=partial.pk, issue=partial)
    RevisionLock.objects.create(locked_object=cover,
                                changeset=change(states.OPEN))

    cells, sql = _render_index_status(client, series)
    assert cells == [(obj.get_absolute_url(), color) for obj, color in [
        (full, 'bg-green-600'), (partial, 'bg-green-400'),
        (ten_percent, 'bg-green-400'), (some, 'bg-green-200'),
        (skeleton, None),
        (opened, 'bg-red-400'), (pending, 'bg-yellow-400'),
        (discussed, 'bg-yellow-400'), (seen, 'bg-yellow-400'),
        (external, 'bg-red-400'),
    ]]
    _assert_issue_and_series_lock_lookups(sql)
    revision_table = IssueRevision._meta.db_table
    revision_reads = [query for query in sql if revision_table in query]
    assert len(revision_reads) == 1, revision_reads


def test_unlocked_index_status_skips_active_revision_query(
        client, index_catalog):
    series, _, issue, _, revision = index_catalog
    full = issue(1, 'full')
    some = issue(2, 'some_data')
    revision(full, states.OPEN)

    cells, sql = _render_index_status(client, series)

    assert cells == [(full.get_absolute_url(), 'bg-green-600'),
                     (some.get_absolute_url(), 'bg-green-200')]
    _assert_issue_and_series_lock_lookups(sql)
    assert not any(IssueRevision._meta.db_table in query for query in sql)


@pytest.mark.parametrize('revision_count, expected_error', [
    (0, IssueRevision.DoesNotExist), (2, IssueRevision.MultipleObjectsReturned),
])
def test_inconsistent_issue_lock_keeps_legacy_lookup(
        client, index_catalog, revision_count, expected_error):
    series, _, issue, _, revision = index_catalog
    locked = issue(1, 'full')
    RevisionLock.objects.create(locked_object=locked)
    for _ in range(revision_count):
        revision(locked, states.OPEN)

    with pytest.raises(expected_error):
        client.get(reverse('show_series', args=[series.pk]))
