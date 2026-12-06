"""Verify the preview filters, results and compatibility with Classic."""

import re
from collections import Counter
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.http import QueryDict
from django.urls import reverse

from apps.gcd.models import (
    Cover, CreditType, Issue, IssueCredit, Publisher, Series,
    SeriesPublicationType, Story, StoryCredit, StoryType,
)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.story import CREDIT_TYPES
from apps.gcd.views import search_preview
from apps.indexer.models import Indexer
from apps.mycomics.models import CollectionItem, Collector, ConditionGradeScale
from apps.stddata.models import Country, Language, Script


PREVIEW = 'gcd/search/advanced_preview.html'
PREVIEW_RESULTS = 'gcd/search/advanced_preview_results.html'
CLASSIC = 'gcd/search/advanced.html'
CLASSIC_RESULTS = 'gcd/search/tw_generic_list_sortable.html'
SERIES = 'Preview Test Series'
STORY_ROLES = {'script': 'Preview Writer', 'pencils': 'Preview Penciller'}
MATCHING_TITLE = 'Preview Matching Title'
pytestmark = pytest.mark.django_db


@pytest.fixture
def series(db):
    country, _ = Country.objects.get_or_create(
        code='xp', defaults={'name': 'Preview Test Country'})
    language, _ = Language.objects.get_or_create(
        code='xpv', defaults={'name': 'Preview Test Language'})
    publisher = Publisher.objects.create(
        name='Preview Test Publisher', country=country, year_began=2001)
    return Series.objects.create(
        name=SERIES, sort_name=SERIES, year_began=2001,
        publisher=publisher, country=country, language=language)


def make_issue(series, number, **fields):
    return Issue.objects.create(
        series=series, number=str(number), sort_code=number, **fields)


def result_ids(response, template, count):
    assert response.status_code == 200
    assert template in [item.name for item in response.templates]
    assert response.context['page'].paginator.count == count
    return [row.record.pk for row in response.context['table'].paginated_rows]


def query_url(url, route):
    parts = urlsplit(url)
    assert parts.path == reverse(route)
    return parse_qs(parts.query, keep_blank_values=True)


def test_classic_and_preview_forms_have_distinct_routes(client):
    assert reverse('advanced_search') == '/search/advanced/'
    assert reverse('advanced_search_preview') == '/search/advanced/preview/'
    assert reverse('process_advanced_search_preview') == (
        '/search/advanced/preview/results/')

    preview = client.get(reverse('advanced_search_preview'))
    classic = client.get(reverse('advanced_search'))

    assert preview.status_code == classic.status_code == 200
    assert PREVIEW in [item.name for item in preview.templates]
    assert CLASSIC in [item.name for item in classic.templates]
    assert PREVIEW not in [item.name for item in classic.templates]


@pytest.mark.parametrize('target', ['issue', 'sequence'])
def test_query_preview_exact_match_respects_case_and_accents(
    client, series, target,
):
    other_series = [
        Series.objects.create(
            name=name, sort_name=name, year_began=series.year_began,
            publisher=series.publisher, country=series.country,
            language=series.language,
        )
        for name in (SERIES.lower(), SERIES.replace('Series', 'Séries'))
    ]
    story_type, _ = StoryType.objects.get_or_create(
        name='Preview Test Story', defaults={'sort_code': 99009})
    expected = []
    for item in (series, *other_series):
        issue = make_issue(item, 1)
        story = Story.objects.create(
            issue=issue, type=story_type, sequence_number=0,
        )
        expected.append(issue.pk if target == 'issue' else story.pk)

    form = client.get(reverse('advanced_search_preview'), {'target': target})
    assert b'Matches Exactly (case sensitive)' in form.content

    params = {'target': target, 'series': SERIES, 'method': 'exact'}
    url = reverse('process_advanced_search_preview')
    exact = client.get(url, params)
    assert result_ids(exact, PREVIEW_RESULTS, 1) == expected[:1]

    params['method'] = 'iexact'
    assert set(result_ids(client.get(url, params), PREVIEW_RESULTS, 3)) == set(
        expected
    )


def test_classic_preview_link_starts_a_fresh_search(client):
    classic = client.get(reverse('advanced_search'), {
        'target': 'sequence', 'series': SERIES, 'title': MATCHING_TITLE,
        'script': STORY_ROLES['script'], 'page': '2', 'sort': '-issue',
    })
    assert classic.status_code == 200
    assert classic.context['form']['series'].value() == SERIES
    html = classic.content.decode(classic.charset)
    assert 'Advanced Query' in html.split('</title>', 1)[0]
    assert 'It currently supports Issues and Stories.' in html
    link = re.search(
        r'<a\b[^>]*\bhref="([^"]+)"[^>]*>\s*'
        r'Try Query Preview\s*</a>', html)
    assert link
    assert link[1] == reverse('advanced_search_preview')

    preview = client.get(link[1])
    assert preview.status_code == 200
    assert PREVIEW in [item.name for item in preview.templates]
    assert preview.context['target_key'] == 'issue'
    assert all(not preview.context['form'][key].value()
               for key in ('series', 'title', 'script'))
    assert not preview.context['sort_values']
    assert 'table' not in preview.context


@pytest.mark.parametrize('target', ['issue', 'sequence'])
def test_preview_links_to_matching_and_limitations_guide(client, target):
    response = client.get(
        reverse('advanced_search_preview'), {'target': target})
    assert response.status_code == 200
    assert b'Query Preview</title>' in response.content
    assert b'Query Preview</h1>' in response.content
    assert b'Open Advanced Query</a>' in response.content
    assert b'href="#preview-search-help"' in response.content
    assert b'id="preview-search-help"' in response.content
    assert b'Creator credits and same-story matching' in response.content
    assert b'Bulk changes are available only in Classic.' in response.content
    assert b'More than 50,000 matches are not displayed' in response.content
    assert (
        b'Only options labeled case sensitive distinguish uppercase'
        in response.content
    )
    assert b'All methods case-insensitive.' not in response.content


def test_preview_associates_checkbox_group_with_validation_error(client):
    response = client.get(reverse('process_advanced_search_preview'), {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'language': 'unavailable-language',
    })
    assert response.status_code == 200
    assert PREVIEW in [template.name for template in response.templates]
    assert response.context['form']['language'].errors
    html = response.content.decode(response.charset)
    fieldset = re.search(
        r'<fieldset\b[^>]*\baria-describedby="([^"]+)"[^>]*>\s*'
        r'<legend[^>]*>Language:</legend>', html)
    assert fieldset
    assert 'id_language_error' in fieldset[1].split()
    assert 'id="id_language_error"' in html


def assert_all_classic_fields_shown(response, target):
    form = response.context['form']
    shown = [
        'target', *(field.name for field in response.context['essentials']),
    ]
    shown += [
        field.name
        for group in response.context['groups']
        for field in group['fields']
    ]
    excluded = {'alt_country', 'alt_language'}
    if target == 'sequence':
        shown.append('credit_is_linked')
        excluded.add('cover_needed')
    assert Counter(shown) == Counter(set(form.fields) - excluded)


@pytest.mark.parametrize('target', ['issue', 'sequence'])
def test_preview_shows_every_applicable_classic_field_once(client, target):
    response = client.get(
        reverse('advanced_search_preview'), {'target': target})
    assert response.status_code == 200
    assert_all_classic_fields_shown(response, target)


@pytest.mark.parametrize('name', [
    'country', 'language', 'type', 'genre', 'indexer',
    'publication_type', 'image_resources', 'in_collection',
])
def test_all_classic_multiselects_restore_every_value(name):
    params = QueryDict(f'target=issue&{name}=1&{name}=2')
    assert search_preview._initial(params)[name] == ['1', '2']


def test_issue_preview_matches_classic_and_preserves_edit_state(
    client, series,
):
    first = make_issue(series, 1)
    second = make_issue(series, 2)
    make_issue(series, 3, deleted=True)
    search = {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'order1': 'series', 'sort': '-issue', 'page': '1',
    }

    preview = client.get(reverse('process_advanced_search_preview'), search)
    classic = client.get(reverse('process_advanced_search'),
                         dict(search, target='issue'))

    expected = [second.pk, first.pk]
    assert result_ids(preview, PREVIEW_RESULTS, 2) == expected
    assert b'Query Preview results (Issues)</title>' in preview.content
    assert b'Open in Advanced Query</a>' in preview.content
    assert result_ids(classic, CLASSIC_RESULTS, 2) == expected
    assert PREVIEW_RESULTS not in [item.name for item in classic.templates]
    edit_url = preview.context['preview_edit_url']
    edit = query_url(edit_url, 'advanced_search_preview')
    assert edit['series'] == [SERIES]
    assert edit['method'] == ['iexact']
    assert 'page' not in edit
    assert PREVIEW in [item.name for item in client.get(edit_url).templates]
    classic_query = query_url(
        preview.context['preview_classic_url'], 'advanced_search')
    assert classic_query['target'] == ['issue']
    assert classic_query['series'] == [SERIES]
    assert 'page' not in classic_query


def test_story_preview_translates_the_selected_credit_role(client, series):
    issue = make_issue(series, 1)
    story_type, _ = StoryType.objects.get_or_create(
        name='Preview Test Story', defaults={'sort_code': 99009})
    credit_name = 'Preview Creator & Co.'
    pencilled = Story.objects.create(
        issue=issue, type=story_type, sequence_number=0, pencils=credit_name)
    Story.objects.create(
        issue=issue, type=story_type, sequence_number=1, script=credit_name)
    Story.objects.create(
        issue=issue, type=story_type, sequence_number=2,
        pencils='Someone else')
    search = {
        'target': 'sequence', 'series': SERIES, 'method': 'iexact',
        'credit_is_linked': 'False', 'order1': 'series',
    }

    submitted = client.get(
        reverse('process_advanced_search_preview'),
        dict(search, credit_name=credit_name, credit_role='pencils'))

    assert submitted.status_code == 302
    canonical = query_url(
        submitted['Location'], 'process_advanced_search_preview')
    assert canonical == dict({k: [v] for k, v in search.items()},
                             pencils=[credit_name])
    preview = client.get(submitted['Location'])
    classic = client.get(reverse('process_advanced_search'),
                         dict(search, pencils=credit_name))
    assert result_ids(preview, PREVIEW_RESULTS, 1) == [pencilled.pk]
    assert result_ids(classic, CLASSIC_RESULTS, 1) == [pencilled.pk]
    assert preview.context['preview_credit_source'] == 'text credits only'
    edit = client.get(preview.context['preview_edit_url'])
    assert edit.context['credit_form']['credit_name'].value() == credit_name
    assert edit.context['credit_form']['credit_role'].value() == 'pencils'
    assert edit.context['form']['credit_is_linked'].value() is False
    assert b'Credit source' in edit.content


def test_story_preview_combines_credit_roles_and_round_trips_more_filters(
    client, series,
):
    issue = make_issue(series, 1)
    story_type, _ = StoryType.objects.get_or_create(
        name='Preview Test Story', defaults={'sort_code': 99009})
    roles = {'pencils': 'Preview Penciller', 'script': 'Preview Writer'}
    notes = 'Preview story notes'
    match = Story.objects.create(
        issue=issue, type=story_type, sequence_number=0, notes=notes, **roles)
    Story.objects.create(
        issue=issue, type=story_type, sequence_number=1, notes=notes,
        pencils=roles['pencils'], script='Different Writer')
    Story.objects.create(
        issue=issue, type=story_type, sequence_number=2, **roles)
    search = {
        'target': 'sequence', 'series': SERIES, 'method': 'iexact',
        'credit_is_linked': 'False', 'logic': 'False', 'notes': notes,
        'order1': 'series',
    }

    submitted = client.get(reverse('process_advanced_search_preview'), dict(
        search, script=roles['script'], credit_role='pencils',
        credit_name=roles['pencils']))

    assert submitted.status_code == 302
    assert query_url(
        submitted['Location'], 'process_advanced_search_preview',
    ) == {
        key: [value] for key, value in dict(search, **roles).items()
    }
    preview = client.get(submitted['Location'])
    classic = client.get(
        reverse('process_advanced_search'), dict(search, **roles))
    assert result_ids(preview, PREVIEW_RESULTS, 1) == [match.pk]
    assert result_ids(classic, CLASSIC_RESULTS, 1) == [match.pk]

    edit = client.get(preview.context['preview_edit_url'])
    assert edit.status_code == 200
    assert PREVIEW in [item.name for item in edit.templates]
    primary_role = edit.context['credit_form']['credit_role'].value()
    assert primary_role in roles
    assert (
        edit.context['credit_form']['credit_name'].value()
        == roles[primary_role]
    )
    other_role = next(role for role in roles if role != primary_role)
    more_fields = {field.name: field for group in edit.context['groups']
                   for field in group['fields']}
    assert {other_role, 'notes'} <= more_fields.keys()
    assert more_fields[other_role].value() == roles[other_role]
    assert not more_fields[primary_role].value()
    assert edit.context['form']['notes'].value() == notes


@pytest.fixture
def story_matching_catalog(series):
    story_type, _ = StoryType.objects.get_or_create(
        name='Preview Test Story', defaults={'sort_code': 99009})
    latin, _ = Script.objects.get_or_create(
        pk=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    credits = {}
    for role, name in STORY_ROLES.items():
        creator = Creator.objects.create(
            gcd_official_name=name, sort_name=name)
        credited_name = CreatorNameDetail.objects.create(
            name=name, creator=creator, in_script=latin)
        credit_type, _ = CreditType.objects.get_or_create(
            pk=CREDIT_TYPES[role],
            defaults={'name': role, 'sort_code': CREDIT_TYPES[role]})
        credits[role] = {'creator': credited_name, 'credit_type': credit_type}

    issues, stories = {}, {}

    def issue(label):
        number = len(issues) + 1
        issues[label] = make_issue(
            series, number, key_date=f'2001-01-{number:02}')
        return issues[label]

    def story(
        label, parent, *, seq=0, text=(), linked=(), deleted_link=(), **fields,
    ):
        item = Story.objects.create(
            issue=parent, type=story_type, sequence_number=seq,
            job_number=str(seq), **fields,
            **{role: STORY_ROLES[role] for role in text})
        for role in linked:
            StoryCredit.objects.create(story=item, **credits[role])
        for role in deleted_link:
            StoryCredit.objects.create(
                story=item, deleted=True, **credits[role])
        stories[label] = item

    story('text_same', issue('text_same'), text=STORY_ROLES,
          title=MATCHING_TITLE)
    text_split = issue('text_split')
    story('text_writer', text_split, text=['script'])
    story('text_penciller', text_split, seq=1, text=['pencils'],
          title=MATCHING_TITLE)

    linked_same = issue('linked_same')
    story('linked_same', linked_same, linked=STORY_ROLES, title=MATCHING_TITLE)
    story('linked_same_second', linked_same, seq=1, linked=STORY_ROLES)
    linked_split = issue('linked_split')
    story('linked_writer', linked_split, linked=['script'])
    story('linked_penciller', linked_split, seq=1, linked=['pencils'],
          title=MATCHING_TITLE)

    story('mixed_same', issue('mixed_same'), linked=['script'],
          text=['pencils'],
          title=MATCHING_TITLE)
    story('mixed_reversed', issue('mixed_reversed'), text=['script'],
          linked=['pencils'])
    mixed_split = issue('mixed_split')
    story('mixed_writer', mixed_split, linked=['script'])
    story('mixed_penciller', mixed_split, seq=1, text=['pencils'])
    title_split = issue('title_split')
    story('title_split_writer', title_split, linked=['script'])
    story('title_split_title', title_split, seq=1, title=MATCHING_TITLE)

    deleted_story = issue('deleted_story')
    story('deleted_story', deleted_story, linked=STORY_ROLES, deleted=True,
          title=MATCHING_TITLE)
    story('unrelated_sibling', deleted_story, seq=1)
    story('deleted_credit', issue('deleted_credit'), linked=['pencils'],
          deleted_link=['script'])
    return issues, stories


def assert_credit_search(client, records, target, preview, classic, **filters):
    query = dict(target=target, series=SERIES, method='iexact', order1='date',
                 **filters)
    if target == 'sequence':
        query['order2'] = 'job_number'
    for route, template, expected in (
        ('process_advanced_search_preview', PREVIEW_RESULTS, preview),
        ('process_advanced_search', CLASSIC_RESULTS, classic),
    ):
        response = client.get(reverse(route), query)
        assert result_ids(response, template, len(expected)) == [
            records[label].pk for label in expected]
        if template == PREVIEW_RESULTS:
            assert (
                response.context['preview_same_story'] == (target == 'issue')
            )


@pytest.mark.parametrize('source,preview,classic', [
    ('False', ['text_same'], ['text_same']),
    ('', ['linked_same'], ['linked_same', 'linked_split', 'deleted_story']),
    ('True', ['text_same', 'linked_same', 'mixed_same', 'mixed_reversed'],
     ['text_same', 'linked_same', 'linked_split', 'deleted_story']),
], ids=['transcribed', 'linked', 'either'])
def test_issue_preview_matches_both_roles_on_one_active_story(
    client, story_matching_catalog, source, preview, classic,
):
    issues, _ = story_matching_catalog
    assert_credit_search(client, issues, 'issue', preview, classic,
                         credit_is_linked=source, logic='False', **STORY_ROLES)


def test_issue_preview_matches_title_and_linked_credit_on_one_story(
    client, story_matching_catalog,
):
    issues, _ = story_matching_catalog
    assert_credit_search(
        client, issues, 'issue', ['linked_same', 'mixed_same'],
        ['linked_same', 'linked_split', 'mixed_same', 'title_split'],
        credit_is_linked='', logic='False', title=MATCHING_TITLE,
        script=STORY_ROLES['script'])


def test_issue_preview_or_needs_at_least_one_role_on_the_story_with_the_title(
    client, story_matching_catalog,
):
    issues, _ = story_matching_catalog
    expected = [
        'text_same', 'text_split', 'linked_same', 'linked_split', 'mixed_same',
    ]
    assert_credit_search(
        client, issues, 'issue', expected, expected,
        credit_is_linked='True', logic='True', title=MATCHING_TITLE,
        **STORY_ROLES)


def test_story_preview_keeps_classic_credit_matching(
    client, story_matching_catalog,
):
    _, stories = story_matching_catalog
    expected = ['text_same', 'linked_same', 'linked_same_second']
    assert_credit_search(client, stories, 'sequence', expected, expected,
                         credit_is_linked='True', logic='False', **STORY_ROLES)


def test_issue_preview_does_not_discard_unmatched_linked_names(
    client, story_matching_catalog,
):
    issues, _ = story_matching_catalog
    assert_credit_search(
        client, issues, 'issue', [], [], credit_is_linked='', logic='False',
        script=STORY_ROLES['script'] + '; Other Writer')


def test_issue_preview_keeps_issue_editor_separate_from_story_credits(
    client, series, story_matching_catalog,
):
    issues, _ = story_matching_catalog
    editor = 'Preview Issue Editor'
    edited_issue = issues['linked_same']
    Issue.objects.filter(pk=edited_issue.pk).update(editing=editor)
    edited_without_story = make_issue(series, 20, key_date='2001-01-20',
                                      editing=editor)
    expected = [edited_issue.pk, edited_without_story.pk]
    search = {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'order1': 'date', 'credit_is_linked': 'True', 'issue_editing': editor,
    }

    preview = client.get(reverse('process_advanced_search_preview'), search)
    classic = client.get(reverse('process_advanced_search'), search)
    assert result_ids(preview, PREVIEW_RESULTS, 2) == expected
    assert result_ids(classic, CLASSIC_RESULTS, 2) == expected

    # The editor is on the Issue, while the writer is linked to a Story.
    with_writer = client.get(reverse('process_advanced_search_preview'),
                             dict(search, script=STORY_ROLES['script']))
    assert result_ids(with_writer, PREVIEW_RESULTS, 1) == [edited_issue.pk]

    latin = Script.objects.get(pk=Script.LATIN_PK)
    creator = Creator.objects.create(
        gcd_official_name=editor, sort_name=editor)
    alias = CreatorNameDetail.objects.create(
        creator=creator, name='Credited Alias', in_script=latin)
    editing_type, _ = CreditType.objects.get_or_create(
        pk=CREDIT_TYPES['editing'],
        defaults={'name': 'editing', 'sort_code': CREDIT_TYPES['editing']})
    IssueCredit.objects.create(issue=edited_issue, creator=alias,
                               credit_type=editing_type)
    for name in (editor, alias.name):
        linked = client.get(reverse('process_advanced_search_preview'), dict(
            search, credit_is_linked='', issue_editing=name,
            script=STORY_ROLES['script']))
        assert result_ids(linked, PREVIEW_RESULTS, 1) == [edited_issue.pk]


def test_preview_rejects_conflicting_names_for_same_credit_role(
    client, series,
):
    response = client.get(reverse('process_advanced_search_preview'), {
        'target': 'sequence', 'series': SERIES, 'method': 'iexact',
        'credit_role': 'pencils', 'credit_name': 'Essentials Penciller',
        'pencils': 'More Filters Penciller',
    })

    assert response.status_code == 200
    assert PREVIEW in [item.name for item in response.templates]
    assert (
        response.context['error_text']
        or response.context['credit_form'].errors
    )
    assert query_url(response.context['classic_url'], 'advanced_search') == {
        'target': ['sequence'], 'series': [SERIES], 'method': ['iexact'],
        'pencils': ['More Filters Penciller'],
    }
    assert (
        response.context['credit_form']['credit_name'].value()
        == 'Essentials Penciller'
    )
    assert 'table' not in response.context


def test_issue_more_filters_match_notes_keywords_and_repeated_languages(
    client, series,
):
    second_language, _ = Language.objects.get_or_create(
        code='ypv', defaults={'name': 'Second Preview Language'})
    second_series = Series.objects.create(
        name=SERIES, sort_name=SERIES, year_began=2002,
        publisher=series.publisher, country=series.country,
        language=second_language)
    notes = 'Preview indicia note'
    keyword = 'Preview catalog tag'
    first = make_issue(series, 1, notes=notes)
    second = make_issue(second_series, 1, notes=notes)
    first.keywords.add(keyword)
    second.keywords.add(keyword)
    make_issue(series, 2, notes=notes)
    make_issue(series, 3, notes='Different notes').keywords.add(keyword)
    search = {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'issue_notes': notes, 'keywords': keyword, 'order1': 'series',
        'language': [series.language.code, second_language.code],
    }

    preview = client.get(reverse('process_advanced_search_preview'), search)
    classic = client.get(reverse('process_advanced_search'), search)

    assert result_ids(preview, PREVIEW_RESULTS, 2) == [first.pk, second.pk]
    assert result_ids(classic, CLASSIC_RESULTS, 2) == [first.pk, second.pk]
    edit_url = preview.context['preview_edit_url']
    edit = client.get(edit_url)
    assert query_url(edit_url, 'advanced_search_preview')['language'] == (
        search['language'])
    assert edit.context['form']['language'].value() == search['language']
    assert edit.context['form']['issue_notes'].value() == notes
    assert edit.context['form']['keywords'].value() == keyword


@pytest.mark.parametrize('include', [True, False])
def test_signed_in_issue_preview_uses_classic_collection_filter(
    client, series, include,
):
    user = get_user_model().objects.create_user('preview-collector')
    Indexer.objects.create(user=user, country=series.country)
    Collector.objects.create_collector(
        user,
        grade_system=ConditionGradeScale.objects.create(
            name='Preview Grade Scale'),
        default_language=series.language)
    collection = user.collector.default_have_collection
    first = make_issue(series, 1)
    second = make_issue(series, 2)
    CollectionItem.objects.create(issue=first).collections.add(collection)
    client.force_login(user)
    search = {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'in_collection': str(collection.pk), 'order1': 'series',
    }
    if include:
        search['in_selected_collection'] = 'on'

    preview = client.get(reverse('process_advanced_search_preview'), search)
    classic = client.get(reverse('process_advanced_search'), search)

    expected = [first.pk if include else second.pk]
    assert result_ids(preview, PREVIEW_RESULTS, 1) == expected
    assert result_ids(classic, CLASSIC_RESULTS, 1) == expected
    assert query_url(
        preview.context['preview_classic_url'], 'process_advanced_search',
    ) == {k: [v] for k, v in search.items()}
    edit = client.get(preview.context['preview_edit_url'])
    assert_all_classic_fields_shown(edit, 'issue')
    assert str(collection.pk) in [
        str(value) for value in edit.context['form']['in_collection'].value()
    ]
    assert edit.context['form']['in_selected_collection'].value() is include


@pytest.mark.parametrize('collection_values', [['1', '2'], ['1', '']])
def test_collection_filter_requires_sign_in_without_dropping_it(
    client, collection_values,
):
    search = {'target': 'issue', 'method': 'iexact', 'series': SERIES,
              'in_collection': collection_values}
    for name in ('advanced_search_preview', 'process_advanced_search_preview'):
        response = client.get(reverse(name), search)
        assert response.status_code == 400
        assert b'Sign in to search your collections' in response.content


def test_edit_preview_preserves_repeated_sort_params(client):
    response = client.get(reverse('advanced_search_preview'), {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'sort': ['-issue', 'publisher'],
    })

    assert response.status_code == 200
    assert response.context['sort_values'] == ['-issue', 'publisher']
    assert b'name="sort" value="-issue"' in response.content
    assert b'name="sort" value="publisher"' in response.content


def test_issue_preview_cover_filter_keeps_classic_replacement_matching(
    client, series,
):
    no_cover = make_issue(series, 1)
    replacement = make_issue(series, 2)
    active_cover = make_issue(series, 3)
    deleted_cover = make_issue(series, 4)
    Cover.objects.create(issue=replacement, marked=True)
    Cover.objects.create(issue=active_cover)
    Cover.objects.create(issue=deleted_cover, deleted=True)
    search = {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'cover_needed': 'on', 'order1': 'series',
    }

    preview = client.get(reverse('process_advanced_search_preview'), search)
    classic = client.get(reverse('process_advanced_search'), search)

    expected = [no_cover.pk, replacement.pk, deleted_cover.pk]
    assert result_ids(preview, PREVIEW_RESULTS, 3) == expected
    assert result_ids(classic, CLASSIC_RESULTS, 3) == expected
    cover_filter = next(f for f in preview.context['preview_active_filters']
                        if f['label'] == 'Cover status')
    assert cover_filter['value'] == 'Needs a scan or replacement'
    removed = query_url(
        cover_filter['remove_url'], 'process_advanced_search_preview')
    assert removed['series'] == [SERIES]
    assert 'cover_needed' not in removed


def test_preview_keeps_date_validation_and_editable_input(client, series):
    response = client.get(reverse('process_advanced_search_preview'), {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'start_date': '2001',
    })

    assert response.status_code == 200
    assert PREVIEW in [item.name for item in response.templates]
    assert response.context['form']['start_date'].value() == '2001'
    assert 'full dates' in str(response.context['form'].non_field_errors())


def test_invalid_role_does_not_run_a_broader_search(client, series):
    response = client.get(reverse('process_advanced_search_preview'), {
        'target': 'sequence', 'series': SERIES, 'method': 'iexact',
        'credit_name': 'Preview Creator', 'credit_role': 'unknown',
    })

    assert response.status_code == 200
    assert PREVIEW in [item.name for item in response.templates]
    assert response.context['credit_form']['credit_role'].errors
    assert (
        response.context['credit_form']['credit_name'].value()
        == 'Preview Creator'
    )


@pytest.mark.parametrize('credits,expected', [
    ({'credit_name': ' Preview Creator & Co. ', 'credit_role': 'pencils'},
     {'pencils': ['Preview Creator & Co.']}),
    ({'credit_name': 'Essentials Penciller', 'credit_role': 'pencils',
      'pencils': 'More Filters Penciller'},
     {'pencils': ['More Filters Penciller']}),
    ({'credit_name': 'Preview Creator', 'credit_role': 'unknown'}, {}),
    ({'pencils': 'Canonical Penciller'}, {'pencils': ['Canonical Penciller']}),
], ids=['raw_credit', 'keep_existing', 'invalid_role', 'canonical'])
def test_story_preview_form_classic_link_preserves_credit_filters(
    client, credits, expected,
):
    response = client.get(reverse('advanced_search_preview'), {
        'target': 'sequence', 'method': 'iexact', 'series': SERIES,
        'language': ['en', 'fr'], 'page': '2', **credits,
    })
    assert response.status_code == 200
    assert PREVIEW in [item.name for item in response.templates]
    assert query_url(response.context['classic_url'], 'advanced_search') == {
        'target': ['sequence'], 'method': ['iexact'], 'series': [SERIES],
        'language': ['en', 'fr'], **expected,
    }


def test_explicit_false_checkboxes_stay_unchecked_when_editing(client):
    response = client.get(reverse('advanced_search_preview'), {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'cover_needed': 'False', 'use_on_sale_date': 'false',
    })

    assert response.status_code == 200
    assert response.context['form']['cover_needed'].value() is False
    assert response.context['form']['use_on_sale_date'].value() is False


@pytest.mark.parametrize('preview_route,classic_route', [
    ('advanced_search_preview', 'advanced_search'),
    ('process_advanced_search_preview', 'process_advanced_search'),
])
def test_story_credit_is_translated_even_on_classic_fallback(
    client, preview_route, classic_route,
):
    response = client.get(reverse(preview_route), {
        'target': 'sequence', 'method': 'iexact',
        'unknown_filter': 'Outside preview',
        'credit_name': 'Preview Creator', 'credit_role': 'pencils',
        'credit_is_linked': 'False', 'language': ['en', 'fr'],
    })

    assert response.status_code == 302
    assert query_url(response['Location'], classic_route) == {
        'target': ['sequence'], 'method': ['iexact'],
        'unknown_filter': ['Outside preview'],
        'pencils': ['Preview Creator'], 'credit_is_linked': ['False'],
        'language': ['en', 'fr'],
    }


@pytest.mark.parametrize('search', [
    {
        'target': 'publisher', 'method': 'iexact',
        'pub_name': 'Another Publisher',
    },
    {
        'target': 'issue', 'method': 'iexact',
        'unknown_filter': 'Outside preview', 'language': ['en', 'fr'],
    },
])
def test_unsupported_preview_search_preserves_filters_on_classic_redirect(
    client, search,
):
    response = client.get(reverse('process_advanced_search_preview'), search)

    assert response.status_code == 302
    assert query_url(response['Location'], 'process_advanced_search') == {
        key: value if isinstance(value, list) else [value]
        for key, value in search.items()
    }


def test_preview_form_fallback_keeps_both_publication_types(client, series):
    publication_types = [
        SeriesPublicationType.objects.create(name=name)
        for name in ('Preview Magazine', 'Preview Album')
    ]
    matching_ids = {
        Series.objects.create(
            name=kind.name, sort_name=kind.name, year_began=2001,
            publisher=series.publisher, country=series.country,
            language=series.language, publication_type=kind,
        ).pk
        for kind in publication_types
    }
    type_ids = [str(kind.pk) for kind in publication_types]
    response = client.get(reverse('advanced_search_preview'), {
        'target': 'series', 'method': 'iexact', 'publication_type': type_ids,
    })

    assert response.status_code == 302
    assert query_url(response['Location'], 'process_advanced_search') == {
        'target': ['series'], 'method': ['iexact'],
        'publication_type': type_ids,
    }
    results = client.get(response['Location'])
    assert set(result_ids(results, CLASSIC_RESULTS, 2)) == matching_ids
