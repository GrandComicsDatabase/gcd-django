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
    CodeNumberType, Creator, CreatorNameDetail, CreditType, Feature,
    FeatureNameDetail, FeatureType, Issue, IssueCredit, NameType, Publisher,
    PublisherCodeNumber, Series, Story, StoryCredit, StoryType,
)
from apps.gcd.models.creator import NAME_TYPES
from apps.gcd.models.story import CREDIT_TYPES, HaystackMatchedStoryTable, HaystackStoryTable
from apps.gcd.templatetags.credits import show_credit
from apps.stddata.models import Country, Language, Script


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


def assert_in_scope(query, column, ids):
    sql = query['sql'].replace('`', '').replace('"', '')
    scope = re.search(rf'\b{re.escape(column)}\s+IN\s*\(([\d, ]+)\)', sql, re.I)
    assert scope and sorted(map(int, scope[1].split(','))) == sorted(ids)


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

    visible_ids = {int(hit.pk) for hit in visible}
    issue_ids = {hit.object.issue_id for hit in visible}
    scopes = [
        ('gcd_story.id', visible_ids),
        ('gcd_story_feature_name.story_id', visible_ids),
        ('gcd_issue_code_number.issue_id', issue_ids),
    ]
    if table_options:
        scopes.append(('gcd_story_credit.story_id', visible_ids))
    assert len(queries) == len(scopes)
    for query, (column, ids) in zip(queries, scopes):
        assert_in_scope(query, column, ids)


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


def make_search_credit_name(name, type_id=1):
    script, _ = Script.objects.get_or_create(
        pk=Script.LATIN_PK,
        defaults={'code': 'Latn', 'name': 'Latin', 'number': Script.LATIN_PK},
    )
    name_type, _ = NameType.objects.get_or_create(pk=type_id, defaults={'type': name})
    creator = Creator.objects.create(gcd_official_name=name, sort_name=name)
    return CreatorNameDetail.objects.create(
        name=name, creator=creator, is_official_name=True,
        type=name_type, in_script=script,
    )


def search_credit_type(role):
    role_id = CREDIT_TYPES[role]
    return CreditType.objects.get_or_create(
        pk=role_id, defaults={'name': role, 'sort_code': role_id},
    )[0]


def matched_credit_table(story_hits, target):
    hits = [SearchResult('gcd', 'story', hit.pk, score=1) for hit in story_hits]
    table = HaystackMatchedStoryTable(hits, target=target)
    table.paginate(paginator_class=LazyPaginator, per_page=2, page=1)
    return table


def test_visible_writer_credits_preserve_display_without_per_row_queries(story_hits):
    first, second, lookahead, *_ = story_hits
    script = search_credit_type('script')
    for name, role, deleted in (
        ('Zeta & Writer', script, False),
        ('Wrong role', search_credit_type('inks'), False),
        ('Removed writer', script, True),
        ('Alpha Writer', script, False),
    ):
        StoryCredit.objects.create(story=first.object, credit_type=role,
                                   creator=make_search_credit_name(name), deleted=deleted)
    StoryCredit.objects.create(story=lookahead.object, credit_type=script,
                               creator=make_search_credit_name('Off-page writer'))
    Story.objects.filter(pk=first.pk).update(script='Legacy <writer>')

    legacy_table = matched_credit_table(story_hits, 'script')
    legacy = [legacy_table.render_matched_search(row.record)
              for row in legacy_table.paginated_rows]
    assert [row.record.pk for row in legacy_table.paginated_rows] == [first.pk, second.pk]
    assert legacy[0].index('Zeta &amp; Writer') < legacy[0].index('Alpha Writer')
    assert 'Legacy &lt;writer&gt;' in legacy[0]
    assert 'Wrong role' not in legacy[0] and 'Removed writer' not in legacy[0]
    assert legacy[1] == ''

    table = matched_credit_table(story_hits, 'script')
    table.before_render(RequestFactory().get('/'))
    with CaptureQueriesContext(connection) as queries:
        actual = [table.render_matched_search(row.record) for row in table.paginated_rows]
    assert actual == legacy
    assert len(queries) == 0


@pytest.mark.parametrize('target', ['editing_search:Legacy Editor', 'any:Legacy Editor'],
                         ids=['editor', 'any-credit'])
def test_shared_issue_credit_formats_each_row_like_a_fresh_credit(story_hits, target):
    first, second = story_hits[:2]
    issue = first.object.issue
    assert second.object.issue_id == issue.pk
    Issue.objects.filter(pk=issue.pk).update(editing='Legacy Editor')
    Story.objects.filter(pk=first.pk).update(editing='Legacy Editor on story')
    editing = search_credit_type('editing')
    IssueCredit.objects.create(
        issue=issue, credit_type=editing, credit_name='Editor role',
        creator=make_search_credit_name('House Editor', NAME_TYPES['house']),
    )
    StoryCredit.objects.create(
        story=first.object, credit_type=editing,
        creator=make_search_credit_name('Story Editor'),
    )

    legacy_table = matched_credit_table(story_hits, target)
    legacy = [legacy_table.render_matched_search(row.record)
              for row in legacy_table.paginated_rows]
    assert 'Story Editor' in legacy[0] and 'Story Editor' not in legacy[1]
    assert all('Issue Editing' in html and '(Editor role, house name)' in html
               for html in legacy)

    table = matched_credit_table(story_hits, target)
    table.before_render(RequestFactory().get('/'))
    with CaptureQueriesContext(connection) as queries:
        actual = [table.render_matched_search(row.record) for row in table.paginated_rows]
    assert actual == legacy
    assert len(queries) == 0


def issue_editor_story(story_hits, **story_fields):
    """A story of the hits whose issue has the editor 'Legacy Editor'.

    The search index puts the editors of the issue in the 'editing' field
    of each story of that issue, so a credit search on that name matches
    the story also when the story itself has no editor.
    """
    story = story_hits[0].object
    Issue.objects.filter(pk=story.issue_id).update(editing='Legacy Editor')
    Story.objects.filter(pk=story.pk).update(**story_fields)
    return Story.objects.get(pk=story.pk)


def test_matched_editing_of_the_issue_shows_the_issue_editor(story_hits):
    """Matched Search shows the issue editor for a story with no editor."""
    story = issue_editor_story(story_hits)
    story.matched_credits = ['editing']

    html = show_credit(story, 'any:Legacy Editor', tailwind=True)

    assert 'Issue Editing:</span>Legacy Editor' in html
    assert not html.strip().startswith('<br>')
    assert not html.endswith('<br>')


def test_issue_editor_follows_the_other_matched_credits(story_hits):
    """The issue editor shows also when the script matched too."""
    story = issue_editor_story(story_hits, script='Some Writer')
    story.matched_credits = ['script', 'editing']

    html = show_credit(story, 'any:Legacy Editor', tailwind=True)

    assert 'Script:</span>Some Writer' in html
    assert 'Issue Editing:</span>Legacy Editor' in html
    assert html.count('<br>') == 1
    assert html.index('Some Writer') < html.index('<br>') < html.index(
        'Issue Editing')


def test_issue_editor_follows_other_credits_without_tailwind(story_hits):
    """The credit list without tailwind also shows the issue editor."""
    story = issue_editor_story(story_hits, script='Some Writer')
    story.matched_credits = ['script', 'editing']

    html = show_credit(story, 'any:Legacy Editor')

    assert 'Some Writer' in html
    assert 'Issue Editing' in html and 'Legacy Editor' in html


def test_matched_credit_with_no_value_adds_no_break(story_hits):
    """A matched credit with no value adds no empty row to the cell.

    The index can still hold an editor that the issue no longer has.
    """
    story = issue_editor_story(story_hits, script='Some Writer')
    Issue.objects.filter(pk=story.issue_id).update(editing='')
    story = Story.objects.get(pk=story.pk)
    story.matched_credits = ['script', 'editing']

    html = show_credit(story, 'any:Legacy Editor', tailwind=True)

    assert html == ' <span class="field-name-label">Script:</span>Some Writer'


def test_only_the_editing_credit_falls_back_to_the_issue(story_hits):
    """An empty matched script shows nothing, and no issue credit.

    The index can still hold a script that the story no longer has. An
    issue has only editors, so only the editing credit reads the issue.
    """
    story = issue_editor_story(story_hits)
    story.matched_credits = ['script']

    html = show_credit(story, 'any:Legacy Editor', tailwind=True)

    assert html == ''


def test_story_editor_shows_in_place_of_the_issue_editor(story_hits):
    """A story with its own editor shows only that editor."""
    story = issue_editor_story(story_hits, editing='Story Editor')
    story.matched_credits = ['editing']

    html = show_credit(story, 'any:Legacy Editor', tailwind=True)

    assert 'Story Editor' in html
    assert 'Issue Editing' not in html and 'Legacy Editor' not in html


def test_search_hit_with_an_issue_editor_shows_it_in_its_row(story_hits):
    """A hit of the search index with the issue editor shows that editor.

    The index row of the story holds the issue editor in 'editing'; the
    table finds the matched credits from it, as on the search page.
    """
    story = issue_editor_story(story_hits)
    hit = SearchResult('gcd', 'story', str(story.pk), score=1,
                       editing=['Legacy Editor'])
    table = HaystackMatchedStoryTable([hit], target='any:Legacy Editor')

    html = table.render_matched_search(hit)

    assert hit.object.matched_credits == ['editing']
    assert 'Issue Editing:</span>Legacy Editor' in html
    assert not html.strip().startswith('<br>')
    assert not html.endswith('<br>')


def test_issue_editor_of_the_visible_hits_needs_no_query_per_row(
        story_hits):
    """The issue editors of a page of hits come from the batch load.

    Each story of the page has no editor; the cell of each row shows the
    issue editor with no query of its own after the batch load.
    """
    story = issue_editor_story(story_hits)
    editing = search_credit_type('editing')
    IssueCredit.objects.create(
        issue_id=story.issue_id, credit_type=editing,
        creator=make_search_credit_name('House Editor'),
    )
    hits = [SearchResult('gcd', 'story', hit.pk, score=1,
                         editing=['House Editor'])
            for hit in story_hits]
    table = HaystackMatchedStoryTable(hits, target='any:House Editor')
    table.paginate(paginator_class=LazyPaginator, per_page=2, page=1)
    table.before_render(RequestFactory().get('/'))

    with CaptureQueriesContext(connection) as queries:
        cells = [table.render_matched_search(row.record)
                 for row in table.paginated_rows]

    assert len(cells) == 2
    assert all('Issue Editing:</span>' in cell and 'House Editor' in cell
               for cell in cells)
    assert len(queries) == 0


@pytest.mark.parametrize('target', ['feature', 'characters:Batman'])
def test_non_credit_targets_do_not_prefetch_creator_credits(story_hits, target):
    table = matched_credit_table(story_hits, target)

    with CaptureQueriesContext(connection) as queries:
        table.before_render(RequestFactory().get('/'))

    assert len(queries) == 3
    assert all('_credit' not in q['sql'] for q in queries)


def test_normal_issue_code_lookup_excludes_deleted_numbers(story_hits):
    mixed = story_hits[0].object.issue
    deleted_only = Issue.objects.create(series=mixed.series, number='2', sort_code=2)
    publisher_code, _ = CodeNumberType.objects.get_or_create(
        pk=1, defaults={'name': 'Story search publisher code'},
    )
    for issue, code, deleted in (
        (mixed, 'Live code', False),
        (mixed, 'Deleted duplicate', True),
        (deleted_only, 'Deleted only', True),
    ):
        PublisherCodeNumber.objects.create(issue=issue, number_type=publisher_code,
                                           number=code, deleted=deleted)

    assert list(mixed.active_code_numbers().values_list('number', flat=True)) == ['Live code']
    assert not deleted_only.active_code_numbers().exists()
    assert mixed.issue_descriptor_series_status == '1 (Live code)'
    assert deleted_only.issue_descriptor_series_status == '2'
    assert deleted_only.code_number.filter(deleted=True).exists()


def test_publisher_code_batch_preserves_visible_issue_links(story_hits):
    example = story_hits[0].object
    base = example.issue
    publisher_code, _ = CodeNumberType.objects.get_or_create(
        pk=1, defaults={'name': 'Story search publisher code'},
    )
    other_code = CodeNumberType.objects.create(name='Story search other code')
    PublisherCodeNumber.objects.create(issue=base, number_type=publisher_code,
                                       number='Base issue code')

    def labeled_issue(number, label, codes=(), **fields):
        sort_code = fields.pop('sort_code', int(number))
        issue = Issue.objects.create(series=base.series, number=number,
                                     sort_code=sort_code, **fields)
        for code, deleted in codes:
            PublisherCodeNumber.objects.create(issue=issue, number_type=publisher_code,
                                               number=code, deleted=deleted)
        return issue, label

    no_publisher = labeled_issue('2', '#2')
    single = labeled_issue('3', '#3 (A-03)', [('A-03', False)])
    for issue, _ in (no_publisher, single):
        PublisherCodeNumber.objects.create(issue=issue, number_type=other_code,
                                           number='Different code type')

    visible = [
        no_publisher,
        single,
        labeled_issue('4', '#4', [('First code', False), ('Second code', False)]),
        labeled_issue('5', '#5 (Live code)', [('Live code', False), ('Deleted duplicate', True)]),
        labeled_issue('6', '#6', [('Deleted only', True)]),
        labeled_issue('7', '#7 ()', [('', False)]),
        labeled_issue('1', '#1 [Cover B] (Variant code)', [('Variant code', False)],
                      sort_code=8, variant_of=base, variant_name='Cover B'),
        labeled_issue('1', '#1 [unnamed variant]', sort_code=9, variant_of=base),
        single,
    ]
    offpage = labeled_issue('99', '#99 (Off page)', [('Off page', False)])
    hits = []
    for sequence, (issue, _) in enumerate([*visible, offpage]):
        story = Story.objects.create(issue=issue, type=example.type,
                                     sequence_number=sequence)
        hits.append(SearchResult('gcd', 'story', str(story.pk), score=1))
    table = HaystackStoryTable(hits)
    table.paginate(paginator_class=LazyPaginator, per_page=len(visible), page=1)

    with CaptureQueriesContext(connection) as hydration_queries:
        table.before_render(RequestFactory().get('/'))
    with CaptureQueriesContext(connection) as render_queries:
        visible_issues = [row.record.object.issue for row in table.paginated_rows]
        assert [issue.display_full_descriptor for issue in visible_issues] == [
            label for _, label in visible]
        rendered_links = [issue.show_series_and_issue_link() for issue in visible_issues]
        assert all('(' not in issue.issue_page_descriptor for issue in visible_issues)

    legacy_links = []
    for issue, label in visible:
        fresh = Issue.objects.get(pk=issue.pk)
        assert fresh.display_full_descriptor == label
        legacy_links.append(fresh.show_series_and_issue_link())
    assert rendered_links == legacy_links

    code_reads = [q for q in hydration_queries if 'gcd_issue_code_number' in q['sql']]
    assert len(code_reads) == 1
    assert_in_scope(code_reads[0], 'gcd_issue_code_number.issue_id',
                    {issue.pk for issue, _ in visible})
    assert all('gcd_issue_code_number' not in q['sql'] for q in render_queries)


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
