"""Only the visible HTML page of Story search hits is batch-loaded."""

import re

import pytest
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django_tables2.paginators import LazyPaginator
from haystack.models import SearchResult

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.gcd.models.story import HaystackMatchedStoryTable, HaystackStoryTable
from apps.stddata.models import Country, Language


@pytest.fixture
def story_hits(db):
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Story search test country'})
    language, _ = Language.objects.get_or_create(
        code='zzy', defaults={'name': 'Story search test language'})
    publisher = Publisher.objects.create(name='Story Search Publisher',
                                         country=country, year_began=1991)
    series = Series.objects.create(name='Story Search Series',
                                   sort_name='Story Search Series',
                                   publisher=publisher, country=country,
                                   language=language, year_began=1991)
    issue = Issue.objects.create(series=series, number='1', sort_code=1)
    story_type = StoryType.objects.create(name='Story search test type',
                                         sort_code=999)
    stories = [Story.objects.create(issue=issue, type=story_type,
                                    title=f'Story {i}', sequence_number=i)
               for i in range(5)]
    # Use an ordering different from the model default and include a lookahead.
    return [SearchResult('gcd', 'story', str(story.pk), score=1)
            for story in reversed(stories)]


@pytest.mark.parametrize('table_options', [{}, {'target': 'script'}],
                         ids=['title', 'matched-credit'])
def test_batches_only_visible_hits_and_their_display_relations(story_hits,
                                                             table_options):
    table_type = HaystackMatchedStoryTable if table_options else HaystackStoryTable
    table = table_type(story_hits, **table_options)
    table.paginate(paginator_class=LazyPaginator, per_page=2, page=2)
    visible = story_hits[2:4]

    with CaptureQueriesContext(connection) as queries:
        table.before_render(RequestFactory().get('/'))
        assert [row.record for row in table.paginated_rows] == visible
        for result in visible:
            story = result.object
            assert str(story.pk) == result.pk
            assert story.type.name == 'Story search test type'
            assert story.issue.number == '1'
            assert story.issue.series.name == 'Story Search Series'
            assert story.issue.series.publisher.name == 'Story Search Publisher'
            assert story.issue.series.publisher.country.code == 'xy'

    assert len(queries) == 1
    sql = queries[0]['sql'].replace('`', '').replace('"', '')
    scope = re.search(r'\bgcd_story\.id\s+IN\s*\(([\d, ]+)\)', sql, re.I)
    assert scope and set(map(int, scope[1].split(','))) == {
        int(hit.pk) for hit in visible
    }


def test_missing_hits_are_not_removed_or_reordered(story_hits):
    missing = SearchResult('gcd', 'story', str(max(int(hit.pk) for hit in story_hits) + 1),
                           score=1)
    present = story_hits[0]
    table = HaystackStoryTable([missing, present, *story_hits[1:]])
    table.paginate(paginator_class=LazyPaginator, per_page=2, page=1)

    table.before_render(RequestFactory().get('/'))

    assert [row.record for row in table.paginated_rows] == [missing, present]
    with CaptureQueriesContext(connection) as queries:
        # Preserve Haystack's existing lazy lookup for stale hits.
        assert missing.object is None
    assert len(queries) == 1


def test_render_without_pagination_leaves_hits_lazy(story_hits):
    table = HaystackStoryTable(story_hits)
    with CaptureQueriesContext(connection) as queries:
        table.before_render(RequestFactory().get('/'))
        assert len(queries) == 0

    with CaptureQueriesContext(connection) as queries:
        assert str(story_hits[0].object.pk) == story_hits[0].pk
    assert len(queries) == 1
