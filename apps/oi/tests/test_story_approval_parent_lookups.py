"""Exercise parent loading, status, and counts during Story approval."""

import re
from unittest.mock import patch

import pytest

from django.db import connection
from django.db.models import F
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import INDEXED, Issue, Series
from apps.oi import states
from apps.oi.models import StoryRevision
from apps.oi.tests.test_story_arc_approval_batching import (
    _approve, _prepare, _verify, arc_setup,
)
from apps.stats.models import CountStats, RecentIndexedIssue
from apps.stddata.models import Country, Language


PARENTS = (Issue, Series, Country, Language)


def _select_from(queries, model):
    table = model._meta.db_table.lower()
    statements = [query['sql'].lower().replace('`', '').replace('"', '')
                  for query in queries]
    return [sql for sql in statements if sql.lstrip().startswith('select')
            and re.search(r'\bfrom\s+' + re.escape(table) + r'\b', sql)]


def _counts(country=None, language=None):
    return tuple(CountStats.objects.get(name=name, country=country,
                                        language=language).count
                 for name in ('stories', 'issue indexes'))


def _recent_languages(issue):
    return list(RecentIndexedIssue.objects.filter(issue=issue).order_by('id')
                .values_list('language_id', flat=True))


@pytest.mark.django_db
def test_same_issue_approval_loads_one_fresh_parent_graph_per_story(arc_setup):
    if (connection.vendor != 'mysql' or
            connection.isolation_level != 'read committed'):
        pytest.skip('Requires MySQL READ COMMITTED')
    issue = arc_setup[0]
    change, pairs = _prepare(arc_setup, [((), ())] * 6)
    compares = []
    original = StoryRevision._get_major_changes

    def compare(revision, *args, **kwargs):
        with CaptureQueriesContext(connection) as queries:
            result = original(revision, *args, **kwargs)
        compares.append([len(_select_from(queries, model))
                         for model in PARENTS])
        return result

    with CaptureQueriesContext(connection) as queries, patch.object(
            StoryRevision, '_get_major_changes', compare):
        _approve(change)

    assert compares == [[0, 0, 0, 0]] * len(pairs)
    related_tables = [model._meta.db_table.lower() for model in PARENTS[1:]]
    joined = [sql for sql in _select_from(queries, Issue)
              if all(re.search(r'\bjoin\s+' + re.escape(table) + r'\b', sql)
                     for table in related_tables)]
    assert len(joined) == len(pairs)
    _verify(change, pairs, [set()] * len(pairs))
    issue.refresh_from_db()
    assert issue.is_indexed == INDEXED['partial']


@pytest.mark.django_db
@pytest.mark.parametrize('initial_status', ('partial', 'skeleton'))
def test_each_story_sees_the_current_index_status(arc_setup, initial_status):
    issue = arc_setup[0]
    change, pairs = _prepare(arc_setup, [((), ())] * 3)
    issue.refresh_from_db()
    assert issue.is_indexed == INDEXED['partial']
    first = change.storyrevisions.first()
    first.page_count = 32
    first.save(update_fields=['page_count'])
    observed = []
    original = Issue.set_indexed_status
    scopes = [(None, None), (issue.series.country, None),
              (None, issue.series.language)]
    starting = INDEXED[initial_status]
    delta = int(not starting)
    if delta:
        # Model a stale skeleton status after existing sequences were added.
        # The first Story must repair it and add one to each stat bucket.
        Issue.objects.filter(pk=issue.pk).update(is_indexed=starting)
        for country, language in scopes:
            CountStats.objects.filter(
                name='issue indexes', country=country, language=language,
            ).update(count=F('count') - 1)
        RecentIndexedIssue.objects.filter(issue=issue).delete()
    counts = [_counts(country, language) for country, language in scopes]
    recent_ids = list(RecentIndexedIssue.objects.filter(issue=issue)
                      .values_list('pk', flat=True))

    def record_status(parent):
        before = parent.is_indexed
        delta = original(parent)
        observed.append((parent.pk, before, parent.is_indexed, delta))
        return delta

    with patch.object(Issue, 'set_indexed_status', record_status):
        _approve(change)

    full = INDEXED['full']
    assert observed == [(issue.pk, starting, full, delta)] + [
        (issue.pk, full, full, 0)] * 2
    issue.refresh_from_db()
    assert issue.is_indexed == full
    assert [_counts(country, language) for country, language in scopes] == [
        (story_count, index_count + delta)
        for story_count, index_count in counts]
    assert _recent_languages(issue) == [None, issue.series.language_id]
    if not delta:
        assert list(RecentIndexedIssue.objects.filter(issue=issue)
                    .values_list('pk', flat=True)) == recent_ids
    _verify(change, pairs, [set()] * len(pairs))


@pytest.mark.django_db
def test_moving_story_keeps_index_status_and_both_stat_scopes(arc_setup):
    source = arc_setup[0]
    change, pairs = _prepare(arc_setup, [((), ())])
    story, revision = pairs[0]
    country = Country.objects.create(code='XZY', name='Destination Country')
    language = Language.objects.create(code='XZY', name='Destination Language')
    series = Series.objects.create(
        name='Destination Series', country=country, language=language,
        publisher=source.series.publisher, year_began=1950,
        is_comics_publication=True,
    )
    destination = Issue.objects.create(number='43', series=series,
                                       sort_code=0, page_count=2)
    revision.issue = destination
    revision.save(update_fields=['issue'])
    old_country, old_language = source.series.country, source.series.language
    for scope in ({'country': old_country}, {'language': old_language},
                  {'country': country}, {'language': language}):
        CountStats.objects.init_stats(**scope)
    scopes = [(None, None), (old_country, None), (None, old_language),
              (country, None), (None, language)]
    before = [_counts(country, language) for country, language in scopes]

    _approve(change)

    source.refresh_from_db()
    destination.refresh_from_db()
    assert source.is_indexed == INDEXED['skeleton']
    assert destination.is_indexed == INDEXED['full']
    assert _recent_languages(destination) == [None, language.pk]
    after = [_counts(country, language) for country, language in scopes]
    assert after == [tuple(value + delta for value in values)
                     for values, delta in zip(before, (0, -1, -1, 1, 1))]
    _verify(change, pairs, [set()])
    assert story.issue_id == revision.issue_id == destination.pk


@pytest.mark.django_db
@pytest.mark.parametrize('operation', ('add', 'delete'))
def test_story_add_delete_keep_index_status_and_counts(arc_setup, operation):
    issue, _, _, comic, _ = arc_setup
    adding = operation == 'add'
    change, pairs = _prepare(arc_setup, [] if adding else [((), ())])
    if adding:
        revision = StoryRevision.objects.create(
            changeset=change, issue=issue, type=comic, sequence_number=0,
            page_count=32,
        )
    else:
        revision = pairs[0][1]
        revision.deleted = True
        revision.save(update_fields=['deleted'])
    issue.refresh_from_db()
    assert issue.is_indexed == INDEXED['skeleton' if adding else 'partial']
    scopes = [(None, None), (issue.series.country, None),
              (None, issue.series.language)]
    before = [_counts(country, language) for country, language in scopes]
    prior_recents = _recent_languages(issue)

    _approve(change)

    issue.refresh_from_db()
    revision.refresh_from_db()
    change.refresh_from_db()
    assert issue.is_indexed == INDEXED['full' if adding else 'skeleton']
    assert revision.story.deleted is (not adding)
    assert revision.committed is True
    assert change.state == states.APPROVED
    assert not change.revision_locks.exists()
    delta = 1 if adding else -1
    assert [_counts(country, language) for country, language in scopes] == [
        tuple(value + delta for value in values) for values in before]
    assert _recent_languages(issue) == (
        [None, issue.series.language_id] if adding else prior_recents)
