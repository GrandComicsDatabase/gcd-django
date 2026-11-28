"""Only the visible HTML page of Story search hits is batch-loaded."""

import re

import pytest
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils.html import escape
from django_tables2.paginators import LazyPaginator
from haystack.models import SearchResult

from apps.gcd.models import (
    Feature, FeatureNameDetail, FeatureType, Issue, Publisher, Series, Story,
    StoryType,
)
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

    assert len(queries) == 2
    visible_ids = {int(hit.pk) for hit in visible}
    columns = ('gcd_story.id', 'gcd_story_feature_name.story_id')
    for query, column in zip(queries, columns):
        sql = query['sql'].replace('`', '').replace('"', '')
        scope = re.search(rf'\b{re.escape(column)}\s+IN\s*\(([\d, ]+)\)', sql, re.I)
        assert scope and set(map(int, scope[1].split(','))) == visible_ids


def test_visible_feature_batch_preserves_rendering_without_per_row_queries(story_hits):
    mixed, linked, plain, empty, lookahead = story_hits
    language = mixed.object.issue.series.language
    feature_type = FeatureType.objects.create(name='Story search fixture feature type')

    def make_linked_name(name, sort_name, year):
        feature = Feature.objects.create(name=name, sort_name=sort_name,
                                         language=language, feature_type=feature_type,
                                         year_first_published=year)
        return FeatureNameDetail.objects.create(feature=feature, name=name,
                                                sort_name=sort_name)

    late = make_linked_name('Late feature', 'alpha', 1990)
    last = make_linked_name('Last feature', 'zulu', 1940)
    early = make_linked_name('Early & <feature>', 'alpha', 1950)
    mixed.object.feature_name.add(late, last, early)
    linked.object.feature_name.add(late)
    lookahead.object.feature_name.add(last)
    Story.objects.filter(pk=mixed.pk).update(feature='Extra <feature>')
    Story.objects.filter(pk=plain.pk).update(feature='Plain & simple')

    def rendered_feature(story):
        return story.show_feature() if story.has_feature() else ''

    def rendered_link(item):
        return f'<a href="{item.get_absolute_url()}">{escape(item.name)}</a>'

    legacy = [rendered_feature(Story.objects.get(pk=hit.pk))
              for hit in (mixed, linked, plain, empty)]
    assert legacy == [
        '; '.join([rendered_link(item) for item in (early, late, last)]
                  + ['Extra &lt;feature&gt;']),
        rendered_link(late),
        'Plain &amp; simple',
        '',
    ]

    # Fresh search hits, as if these rows had not yet been rendered.
    hits = [SearchResult('gcd', 'story', hit.pk, score=1) for hit in story_hits]
    table = HaystackStoryTable(hits)
    table.paginate(paginator_class=LazyPaginator, per_page=4, page=1)
    table.before_render(RequestFactory().get('/'))

    with CaptureQueriesContext(connection) as queries:
        actual = [rendered_feature(row.record.object) for row in table.paginated_rows]
    assert actual == legacy
    assert len(queries) == 0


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
