"""Regression checks for the Issue preview's bounded broad-search path."""

import re
from html import unescape

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db.models import QuerySet
from django.test import RequestFactory
from django.urls import reverse

from apps.gcd.forms.search import AdvancedSearch
from apps.gcd.models import CreditType, Story, StoryCredit, StoryType
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.story import CREDIT_TYPES
from apps.gcd.tests.test_advanced_search_preview import (
    CLASSIC_RESULTS, PREVIEW, PREVIEW_RESULTS, SERIES, STORY_ROLES,
    make_issue, query_url, result_ids, series, story_matching_catalog,
)
from apps.gcd.views import search, search_preview
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Script


PREVIEW_ROUTE = 'process_advanced_search_preview'
CLASSIC_ROUTE = 'process_advanced_search'
EXACT_PAIR = dict(target='issue', method='iexact', logic='False',
                  credit_is_linked='', order1='date', **STORY_ROLES)
pytestmark = pytest.mark.django_db


def uses_story_ids(fields, user=None):
    request = RequestFactory().get(reverse(PREVIEW_ROUTE), EXACT_PAIR | fields)
    form = AdvancedSearch(request.GET, user=user or AnonymousUser())
    assert form.is_valid(), form.errors
    data = form.cleaned_data
    return search_preview.use_story_ids(request, data, data['method'])


@pytest.mark.parametrize(('fields', 'expected'), [
    ({}, True),
    ({'credit_is_linked': 'True'}, True),
    ({'series': '', 'title': '', 'is_variant': 'None', 'page': '2',
      'sort': '-issue'}, True),
    ({'target': 'sequence'}, False),
    ({'method': 'exact'}, False),
    ({'method': 'icontains'}, False),
    ({'logic': 'True'}, False),
    ({'credit_is_linked': 'False'}, False),
    ({'script': ['Another writer', STORY_ROLES['script']]}, False),
    ({'pencils': [STORY_ROLES['pencils'], STORY_ROLES['pencils']]}, False),
    ({'script': 'Writer A; Writer B'}, False),
    ({'pencils': '   '}, False),
    ({'inks': 'Another contributor'}, False),
    ({'series': 'Preview Test Series'}, False),
    ({'pub_name': 'Preview Test Publisher'}, False),
    ({'title': 'A Story Title'}, False),
    ({'start_date': '2000-01-01', 'end_date': '2001-12-31'}, False),
    ({'is_variant': 'False'}, False),
    ({'pages_uncertain': 'False'}, False),
    ({'cover_needed': 'on'}, False),
    ({'updated_since': '2001-01-01'}, False),
    ({'keywords': 'keyword'}, False),
])
def test_story_id_gate_requires_an_exact_broad_issue_pair(fields, expected):
    assert uses_story_ids(fields) is expected


def test_collection_selection_is_an_active_filter_even_for_exclusion(series):
    user = get_user_model().objects.create_user('hybrid-collector')
    Indexer.objects.create(user=user, country=series.country)
    Collector.objects.create_collector(
        user,
        grade_system=ConditionGradeScale.objects.create(name='Hybrid Grade'),
        default_language=series.language)
    collection = user.collector.default_have_collection

    assert uses_story_ids({'in_selected_collection': 'on'}, user) is True
    for include in ('on', ''):
        assert uses_story_ids({
            'in_collection': str(collection.pk),
            'in_selected_collection': include,
        }, user) is False


@pytest.mark.parametrize(('source', 'labels'), [
    ('', ['linked_same']),
    ('True', ['text_same', 'linked_same', 'mixed_same', 'mixed_reversed']),
])
def test_broad_preview_preserves_same_story_matching_and_sorting(
    client, story_matching_catalog, source, labels,
):
    issues, _ = story_matching_catalog
    query = EXACT_PAIR | {'credit_is_linked': source}
    expected = [issues[label].pk for label in labels]

    broad = client.get(reverse(PREVIEW_ROUTE), query)
    scoped = client.get(reverse(PREVIEW_ROUTE), query | {'series': SERIES})
    assert result_ids(broad, PREVIEW_RESULTS, len(expected)) == expected
    assert result_ids(scoped, PREVIEW_RESULTS, len(expected)) == expected
    sorted_page = client.get(
        reverse(PREVIEW_ROUTE), query | {'sort': '-issue'})
    assert (
        result_ids(sorted_page, PREVIEW_RESULTS, len(expected))
        == expected[::-1]
    )


def test_scoped_issue_story_preview_and_classic_ignore_the_hybrid_limit(
    client, story_matching_catalog, monkeypatch,
):
    issues, stories = story_matching_catalog
    monkeypatch.setattr(search_preview, 'ISSUE_CREDIT_CANDIDATE_LIMIT', 1)

    # These inputs have too many candidate stories for the broad path. The
    # neighboring routes must still use their existing matching behavior.
    scoped = client.get(
        reverse(PREVIEW_ROUTE), EXACT_PAIR | {'series': SERIES})
    assert result_ids(scoped, PREVIEW_RESULTS, 1) == [issues['linked_same'].pk]

    story = client.get(reverse(PREVIEW_ROUTE), EXACT_PAIR | {
        'target': 'sequence', 'order2': 'job_number',
    })
    assert result_ids(story, PREVIEW_RESULTS, 2) == [
        stories[label].pk for label in ('linked_same', 'linked_same_second')]

    classic = client.get(reverse(CLASSIC_ROUTE), EXACT_PAIR)
    assert result_ids(classic, CLASSIC_RESULTS, 3) == [
        issues[label].pk
        for label in ('linked_same', 'linked_split', 'deleted_story')
    ]


@pytest.fixture
def single_hybrid_match(series):
    latin, _ = Script.objects.get_or_create(
        pk=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    story_type, _ = StoryType.objects.get_or_create(
        name='Hybrid Test Story', defaults={'sort_code': 99010})
    issue = make_issue(series, 1)
    story = Story.objects.create(
        issue=issue, type=story_type, sequence_number=0)
    credits = {}
    for role, value in STORY_ROLES.items():
        creator = Creator.objects.create(
            gcd_official_name=value, sort_name=value)
        name = CreatorNameDetail.objects.create(
            name=value, creator=creator, in_script=latin)
        credit_type, _ = CreditType.objects.get_or_create(
            pk=CREDIT_TYPES[role],
            defaults={'name': role, 'sort_code': CREDIT_TYPES[role]})
        credits[role] = StoryCredit.objects.create(
            story=story, creator=name, credit_type=credit_type)
    return issue, story, credits


def test_exact_candidate_limit_accepts_distinct_story_ids(
    client, single_hybrid_match, monkeypatch,
):
    issue, story, credits = single_hybrid_match
    monkeypatch.setattr(search_preview, 'ISSUE_CREDIT_CANDIDATE_LIMIT', 1)
    writer = credits['script']
    # Duplicate credit rows are not two candidates: the bound is on Story IDs.
    StoryCredit.objects.create(story=story, creator=writer.creator,
                               credit_type=writer.credit_type)

    response = client.get(reverse(PREVIEW_ROUTE), EXACT_PAIR)
    assert result_ids(response, PREVIEW_RESULTS, 1) == [issue.pk]


@pytest.mark.parametrize(
    'has_match', [True, False], ids=['matches', 'no_matches'])
def test_hybrid_uses_projected_count_without_recounting(
    client, single_hybrid_match, monkeypatch, has_match,
):
    issue, _, _ = single_hybrid_match
    original_project = search_preview.project_issues
    original_count = QuerySet.count
    projected = []

    def project(*args, **kwargs):
        queryset, count = original_project(*args, **kwargs)
        projected.append(queryset)
        return queryset, count

    def check_count(queryset):
        assert not any(queryset is item for item in projected)
        return original_count(queryset)

    monkeypatch.setattr(search_preview, 'project_issues', project)
    monkeypatch.setattr(QuerySet, 'count', check_count)
    fields = (
        EXACT_PAIR if has_match
        else EXACT_PAIR | {'pencils': 'No recurring artist'}
    )
    response = client.get(reverse(PREVIEW_ROUTE), fields)
    expected = [issue.pk] if has_match else []
    assert result_ids(response, PREVIEW_RESULTS, len(expected)) == expected
    assert len(projected) == 1


@pytest.mark.parametrize('stage', ['creators', 'stories'])
@pytest.mark.parametrize('role', ['script', 'pencils'])
@pytest.mark.parametrize('source', ['', 'True'], ids=['linked', 'both'])
def test_candidate_overflow_refines_without_count_or_partial_results(
    client, single_hybrid_match, monkeypatch, stage, role, source,
):
    issue, story, credits = single_hybrid_match
    credit = credits[role]
    monkeypatch.setattr(search_preview, 'ISSUE_CREDIT_CANDIDATE_LIMIT', 1)
    if stage == 'creators':
        # The official name still matches both CreatorNameDetail records.
        CreatorNameDetail.objects.create(name='Another credited name',
                                        creator=credit.creator.creator,
                                        in_script=credit.creator.in_script)
    else:
        other = Story.objects.create(
            issue=issue, type=story.type, sequence_number=1)
        StoryCredit.objects.create(story=other, creator=credit.creator,
                                   credit_type=credit.credit_type)

    # In both-source mode, the text branch would return a valid match on its
    # own. The incomplete linked branch still makes the whole request unsafe.
    if source == 'True':
        for field, value in STORY_ROLES.items():
            setattr(story, field, value)
        story.save(update_fields=list(STORY_ROLES))

    def unexpected_table(*args, **kwargs):
        pytest.fail(
            'Candidate overflow must not attempt to render a result table')

    monkeypatch.setattr(search, 'generic_sortable_list', unexpected_table)
    monkeypatch.setattr(search_preview, 'project_issues', unexpected_table)
    response = client.get(reverse(PREVIEW_ROUTE), EXACT_PAIR | {
        'credit_is_linked': source, 'page': '2',
    })
    assert response.status_code == 200
    assert PREVIEW in [item.name for item in response.templates]
    assert 'too broad' in response.context['error_text'].lower()
    assert '50,000 results' not in response.content.decode()
    assert 'table' not in response.context and 'page' not in response.context
    form = response.context['form']
    assert all(
        form[role].value() == value for role, value in STORY_ROLES.items())
    assert form['credit_is_linked'].value() == source
    assert form.cleaned_data['credit_is_linked'] is (True if source else None)


@pytest.mark.parametrize('limit', [2, 1], ids=['at_limit', 'overflow'])
def test_issue_display_limit_is_separate_from_credit_probe_limit(
    client, single_hybrid_match, monkeypatch, limit,
):
    first, story, credits = single_hybrid_match
    second, deleted = (make_issue(first.series, 2),
                       make_issue(first.series, 3, deleted=True))
    # Duplication within one Issue and a matching story of a deleted Issue
    # must not count toward the distinct eligible-Issue display limit.
    for issue, sequence in ((first, 1), (second, 0), (deleted, 0)):
        matching = Story.objects.create(issue=issue, type=story.type,
                                        sequence_number=sequence)
        for credit in credits.values():
            StoryCredit.objects.create(story=matching, creator=credit.creator,
                                       credit_type=credit.credit_type)
    monkeypatch.setattr(search_preview, 'ISSUE_RESULT_LIMIT', limit)

    if limit == 1:
        def unexpected_table(*args, **kwargs):
            pytest.fail('The Issue display limit should stop before paging')

        monkeypatch.setattr(search, 'generic_sortable_list', unexpected_table)

    filters = EXACT_PAIR | {'order1': 'series', 'sort': 'issue'}
    response = client.get(reverse(PREVIEW_ROUTE), filters)

    if limit == 2:
        assert result_ids(response, PREVIEW_RESULTS, 2) == [
            first.pk, second.pk,
        ]
    else:
        classic = client.get(reverse(CLASSIC_ROUTE), filters | {'page': '2'})
        for result, label, route in (
            (response, 'Query Preview', 'advanced_search_preview'),
            (classic, 'Advanced Query', 'advanced_search'),
        ):
            assert result.status_code == 200
            assert 'table' not in result.context
            assert 'page' not in result.context
            html = result.content.decode(result.charset)
            assert 'limit the search range' in html
            link = re.search(rf'href="([^"]+)">Return to {label}</a>', html)
            assert link
            assert query_url(unescape(link[1]), route) == {
                key: [value] for key, value in filters.items() if value
            }
