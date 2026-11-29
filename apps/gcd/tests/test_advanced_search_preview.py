"""Preview searches hand the same filters to the Classic search engine."""

from collections import Counter
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.http import QueryDict
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series, Story, StoryType
from apps.gcd.views import search_preview
from apps.indexer.models import Indexer
from apps.mycomics.models import CollectionItem, Collector, ConditionGradeScale
from apps.stddata.models import Country, Language


PREVIEW = 'gcd/search/advanced_preview.html'
PREVIEW_RESULTS = 'gcd/search/advanced_preview_results.html'
CLASSIC = 'gcd/search/advanced.html'
CLASSIC_RESULTS = 'gcd/search/tw_generic_list_sortable.html'
SERIES = 'Preview Test Series'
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
    assert reverse('advanced_search_preview') == '/search/advanced/preview/'
    assert reverse('process_advanced_search_preview') == (
        '/search/advanced/preview/results/')

    preview = client.get(reverse('advanced_search_preview'))
    classic = client.get(reverse('advanced_search'))

    assert preview.status_code == classic.status_code == 200
    assert PREVIEW in [item.name for item in preview.templates]
    assert CLASSIC in [item.name for item in classic.templates]
    assert PREVIEW not in [item.name for item in classic.templates]


def assert_all_classic_fields_shown(response, target):
    form = response.context['form']
    shown = ['target', *(field.name for field in response.context['essentials'])]
    shown += [field.name for group in response.context['groups'] for field in group['fields']]
    excluded = {'alt_country', 'alt_language'}
    if target == 'sequence':
        shown.append('credit_is_linked')
        excluded.add('cover_needed')
    assert Counter(shown) == Counter(set(form.fields) - excluded)


@pytest.mark.parametrize('target', ['issue', 'sequence'])
def test_preview_shows_every_applicable_classic_field_once(client, target):
    response = client.get(reverse('advanced_search_preview'), {'target': target})
    assert response.status_code == 200
    assert_all_classic_fields_shown(response, target)


@pytest.mark.parametrize('name', [
    'country', 'language', 'type', 'genre', 'indexer',
    'publication_type', 'image_resources', 'in_collection',
])
def test_all_classic_multiselects_restore_every_value(name):
    params = QueryDict(f'target=issue&{name}=1&{name}=2')
    assert search_preview._initial(params)[name] == ['1', '2']


def test_issue_preview_matches_classic_and_preserves_edit_state(client, series):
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
        issue=issue, type=story_type, sequence_number=2, pencils='Someone else')
    search = {
        'target': 'sequence', 'series': SERIES, 'method': 'iexact',
        'credit_is_linked': 'False', 'order1': 'series',
    }

    submitted = client.get(
        reverse('process_advanced_search_preview'),
        dict(search, credit_name=credit_name, credit_role='pencils'))

    assert submitted.status_code == 302
    canonical = query_url(submitted['Location'], 'process_advanced_search_preview')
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
    assert query_url(submitted['Location'], 'process_advanced_search_preview') == {
        key: [value] for key, value in dict(search, **roles).items()
    }
    preview = client.get(submitted['Location'])
    classic = client.get(reverse('process_advanced_search'), dict(search, **roles))
    assert result_ids(preview, PREVIEW_RESULTS, 1) == [match.pk]
    assert result_ids(classic, CLASSIC_RESULTS, 1) == [match.pk]

    edit = client.get(preview.context['preview_edit_url'])
    assert edit.status_code == 200
    assert PREVIEW in [item.name for item in edit.templates]
    primary_role = edit.context['credit_form']['credit_role'].value()
    assert primary_role in roles
    assert edit.context['credit_form']['credit_name'].value() == roles[primary_role]
    other_role = next(role for role in roles if role != primary_role)
    more_fields = {field.name: field for group in edit.context['groups']
                   for field in group['fields']}
    assert {other_role, 'notes'} <= more_fields.keys()
    assert more_fields[other_role].value() == roles[other_role]
    assert not more_fields[primary_role].value()
    assert edit.context['form']['notes'].value() == notes


def test_preview_rejects_conflicting_names_for_same_credit_role(client, series):
    response = client.get(reverse('process_advanced_search_preview'), {
        'target': 'sequence', 'series': SERIES, 'method': 'iexact',
        'credit_role': 'pencils', 'credit_name': 'Essentials Penciller',
        'pencils': 'More Filters Penciller',
    })

    assert response.status_code == 200
    assert PREVIEW in [item.name for item in response.templates]
    assert response.context['error_text'] or response.context['credit_form'].errors
    assert (
        response.context['credit_form']['credit_name'].value()
        == 'Essentials Penciller'
    )
    assert 'table' not in response.context


def test_issue_more_filters_match_notes_keywords_and_repeated_languages(client, series):
    second_language, _ = Language.objects.get_or_create(
        code='ypv', defaults={'name': 'Second Preview Language'})
    second_series = Series.objects.create(
        name=SERIES, sort_name=SERIES, year_began=2002, publisher=series.publisher,
        country=series.country, language=second_language)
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
def test_signed_in_issue_preview_uses_classic_collection_filter(client, series, include):
    user = get_user_model().objects.create_user('preview-collector')
    Indexer.objects.create(user=user, country=series.country)
    Collector.objects.create_collector(
        user,
        grade_system=ConditionGradeScale.objects.create(name='Preview Grade Scale'),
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
    assert query_url(preview.context['preview_classic_url'],
                     'process_advanced_search') == {k: [v] for k, v in search.items()}
    edit = client.get(preview.context['preview_edit_url'])
    assert_all_classic_fields_shown(edit, 'issue')
    assert str(collection.pk) in [str(value) for value in
                                  edit.context['form']['in_collection'].value()]
    assert edit.context['form']['in_selected_collection'].value() is include


@pytest.mark.parametrize('collection_values', [['1', '2'], ['1', '']])
def test_collection_filter_requires_sign_in_without_dropping_it(client, collection_values):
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


def test_issue_preview_cover_filter_keeps_classic_replacement_matching(client, series):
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
    removed = query_url(cover_filter['remove_url'], 'process_advanced_search_preview')
    assert removed['series'] == [SERIES]
    assert 'cover_needed' not in removed


def test_preview_keeps_date_validation_and_editable_input(client, series):
    response = client.get(reverse('process_advanced_search_preview'), {
        'target': 'issue', 'series': SERIES, 'method': 'iexact', 'start_date': '2001',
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
    assert response.context['credit_form']['credit_name'].value() == 'Preview Creator'


def test_explicit_false_checkboxes_stay_unchecked_when_editing(client):
    response = client.get(reverse('advanced_search_preview'), {
        'target': 'issue', 'series': SERIES, 'method': 'iexact',
        'cover_needed': 'False', 'use_on_sale_date': 'false',
    })

    assert response.status_code == 200
    assert response.context['form']['cover_needed'].value() is False
    assert response.context['form']['use_on_sale_date'].value() is False


def test_story_credit_is_translated_even_on_classic_fallback(client):
    response = client.get(reverse('process_advanced_search_preview'), {
        'target': 'sequence', 'method': 'iexact', 'unknown_filter': 'Outside preview',
        'credit_name': 'Preview Creator', 'credit_role': 'pencils',
        'credit_is_linked': 'False', 'language': ['en', 'fr'],
    })

    assert response.status_code == 302
    assert query_url(response['Location'], 'process_advanced_search') == {
        'target': ['sequence'], 'method': ['iexact'],
        'unknown_filter': ['Outside preview'],
        'pencils': ['Preview Creator'], 'credit_is_linked': ['False'],
        'language': ['en', 'fr'],
    }


@pytest.mark.parametrize('search', [
    {'target': 'publisher', 'method': 'iexact', 'pub_name': 'Another Publisher'},
    {'target': 'issue', 'method': 'iexact', 'unknown_filter': 'Outside preview',
     'language': ['en', 'fr']},
])
def test_unsupported_preview_search_redirects_to_classic_without_dropping_filters(
    client, search,
):
    response = client.get(reverse('process_advanced_search_preview'), search)

    assert response.status_code == 302
    assert query_url(response['Location'], 'process_advanced_search') == {
        key: value if isinstance(value, list) else [value]
        for key, value in search.items()
    }
