"""Presentation, URLs, and Issue matching for the optional preview."""

from copy import deepcopy

from django import forms
from django.db.models import Q, QuerySet
from django.http import HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse

from apps.gcd.forms.search import AdvancedSearch
from apps.gcd.models import CREDIT_TYPES, CreatorNameDetail, StoryCredit


TARGETS = {'issue': 'Issues', 'sequence': 'Stories'}
CREDIT_ROLES = (
    ('script', 'Script'), ('pencils', 'Pencils'), ('inks', 'Inks'),
    ('colors', 'Colors'), ('letters', 'Letters'),
    ('story_editing', 'Story editing'),
)
CREDIT_LABELS = dict(CREDIT_ROLES)
CREDIT_INPUTS = {'credit_name', 'credit_role'}
DATES = ('start_date', 'end_date', 'use_on_sale_date')
PUBLICATION = ('country', 'language')
MATCHING = ('method', 'logic', 'order1', 'order2', 'order3')
COLLECTION_FIELDS = ('in_collection', 'in_selected_collection')
EXTRA_MULTI_VALUES = {'country', 'language', 'in_collection'}
CLASSIC_EDIT_MULTI_VALUES = {'country', 'language', 'type', 'genre', 'indexer'}
PUBLISHERS = ('pub_notes', 'brand_group', 'brand_emblem', 'brand_notes',
              'indicia_publisher', 'ind_pub_notes', 'is_surrogate')
SERIES = ('series_year_began', 'is_current', 'not_reserved', 'issue_count',
          'is_comics', 'publication_type', 'publishing_format', 'series_notes',
          'tracking_notes', 'color', 'dimensions', 'paper_stock', 'binding')
VARIANTS = ('is_variant', 'variant_name', 'has_variant_name', 'has_variants')
ISSUE_DETAILS = ('issue_title', 'volume', 'issue_date', 'indicia_frequency',
                 'price', 'issue_pages', 'issue_pages_uncertain',
                 'issue_editing', 'rating', 'issue_notes', 'issue_reprinted')
STORY_DETAILS = ('type', 'feature', 'feature_is_linked', 'job_number', 'pages',
                 'pages_uncertain', 'genre', 'characters', 'first_line',
                 'synopsis', 'reprint_notes', 'reprint_link_notes',
                 'story_reprinted', 'notes')
CATALOG_FILTERS = ('is_indexed', 'image_resources', 'indexer',
                   'keywords', 'updated_since')
ESSENTIALS = {
    'issue': ('series', 'issues', 'pub_name', *DATES),
    'sequence': ('title', 'series', 'pub_name'),
}
MORE = {
    'issue': (
        ('Cover scans', ('cover_needed',)),
        ('Publication', PUBLICATION),
        ('Publisher, brand and indicia', PUBLISHERS),
        ('Series details', SERIES),
        ('Editions and variants', VARIANTS),
        ('Issue details', ISSUE_DETAILS),
        ('Identifiers', ('isbn', 'barcode')),
        ('Related story details', ('title', *STORY_DETAILS)),
        ('Related story credits', ('credit_is_linked', *CREDIT_LABELS)),
        ('Indexing, images and keywords', CATALOG_FILTERS),
    ),
    'sequence': (
        ('Publication', (*DATES, *PUBLICATION)),
        ('Additional credits', tuple(CREDIT_LABELS)),
        ('Story details', STORY_DETAILS),
        ('Publisher, brand and indicia', PUBLISHERS),
        ('Series details', SERIES),
        ('Related issue details', ('issues', *ISSUE_DETAILS)),
        ('Editions and variants', VARIANTS),
        ('Issue identifiers', ('isbn', 'barcode')),
        ('Indexing, images and keywords', CATALOG_FILTERS),
    ),
}
FILTER_LABELS = {
    'series': 'Series', 'issues': 'Issue number', 'pub_name': 'Publisher',
    'start_date': 'Start date', 'end_date': 'End date',
    'use_on_sale_date': 'On-sale dates',
    'cover_needed': 'Cover status', 'country': 'Publisher country',
    'language': 'Language',
    'issue_title': 'Issue title', 'is_variant': 'Variant',
    'variant_name': 'Variant name',
    'isbn': 'ISBN', 'barcode': 'Barcode', 'title': 'Story title',
    'type': 'Story type',
    'feature': 'Feature', 'feature_is_linked': 'Feature source',
    'notes': 'Story notes', 'pub_notes': 'Publisher notes',
    'brand_notes': 'Brand notes', 'ind_pub_notes': 'Indicia publisher notes',
    'indexer': 'Indexer', **CREDIT_LABELS,
}


class PreviewCreditForm(forms.Form):
    credit_name = forms.CharField(label='Creator name', required=False)
    credit_role = forms.ChoiceField(label='Role', choices=CREDIT_ROLES,
                                    initial='script')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for role, label in CREDIT_ROLES:
            self.fields[role] = deepcopy(AdvancedSearch.base_fields[role])
            self.fields[role].label = label


def search_url(name, params):
    query = params.urlencode()
    url = reverse(name)
    return f'{url}?{query}' if query else url


def edit_params(params):
    values = params.copy()
    values.pop('page', None)
    for key in CREDIT_INPUTS:
        values.pop(key, None)
    return values


def _story_credit_params(params, credits):
    """Translate validated credits without replacing an existing role."""
    values = params.copy()
    for key in CREDIT_INPUTS:
        values.pop(key, None)
    name, role = credits['credit_name'], credits['credit_role']
    if name and not credits[role]:
        values[role] = name
    return values


def _classic_credit_params(params):
    """Translate valid preview Story credits for Classic."""
    if (params.get('target') == 'sequence'
            and CREDIT_INPUTS.intersection(params)):
        form = PreviewCreditForm(params)
        if form.is_valid():
            return _story_credit_params(params, form.cleaned_data)
    return params


def _groups(target, user):
    collections = (
        (('My Comics collections', COLLECTION_FIELDS),)
        if user.is_authenticated else ()
    )
    return (*MORE[target], *collections, ('Match and sort', MATCHING))


def supports_preview(params, user):
    target = params.get('target', 'issue')
    if target not in TARGETS:
        return False
    allowed = {
        'target', 'page', 'per_page', 'sort', *ESSENTIALS[target], *MATCHING,
    }
    for _, fields in _groups(target, user):
        allowed.update(fields)
    if target == 'sequence':
        allowed.update(('credit_is_linked', *CREDIT_LABELS, *CREDIT_INPUTS))
    # Never let opening an edit form silently drop a Classic-only criterion.
    return params.keys() <= allowed


def _initial(params):
    initial = params.dict()
    for name in params:
        if _supports_multiple_values(name):
            initial[name] = params.getlist(name)
        elif _is_checkbox(name):
            initial[name] = _checked(params, name)
        elif _is_tristate(name):
            initial[name] = _tristate(params, name)
    # In Classic a selected collection with the inclusion box unchecked
    # searches outside that collection. Do not restore the new form's True
    # default when editing such a query.
    if params.get('in_collection'):
        initial['in_selected_collection'] = _checked(
            params, 'in_selected_collection')
    if 'logic' in params:
        initial['logic'] = forms.BooleanField(required=False).to_python(
            params['logic'])
    if set(params) - {'target'}:
        # Editing a query that omitted an ordering must not add a default sort.
        for name in ('order1', 'order2'):
            initial.setdefault(name, '')
    return initial


def _supports_multiple_values(name):
    field = AdvancedSearch.base_fields.get(name)
    return name in EXTRA_MULTI_VALUES or (
        field is not None
        and getattr(field.widget, 'allow_multiple_selected', False))


def _is_checkbox(name):
    field = AdvancedSearch.base_fields.get(name)
    return name == 'in_selected_collection' or (
        field is not None and isinstance(field.widget, forms.CheckboxInput))


def _is_tristate(name):
    return isinstance(AdvancedSearch.base_fields.get(name),
                      forms.NullBooleanField)


def _checked(params, name):
    return forms.CheckboxInput().value_from_datadict(params, {}, name)


def _tristate(params, name):
    return forms.NullBooleanField().to_python(params.get(name))


def _has_value(params, name):
    if _is_checkbox(name):
        return _checked(params, name)
    if _is_tristate(name):
        return _tristate(params, name) is not None
    return params.get(name) not in (None, '', 'None')


def _classic_link(params):
    # The Classic form does not restore every multi-select input, nor the
    # omitted collection checkbox that means exclude. Use its results URL
    # for those queries so the exact filters stay active on handoff.
    params = edit_params(_classic_credit_params(params))
    unsupported_edit = any(
        params.get(name) and _supports_multiple_values(name)
        and name not in CLASSIC_EDIT_MULTI_VALUES for name in params)
    route = ('process_advanced_search' if unsupported_edit
             else 'advanced_search')
    return search_url(route, params)


def _collection_login_required(request):
    return (not request.user.is_authenticated
            and any(value for name in COLLECTION_FIELDS
                    for value in request.GET.getlist(name)))


def render_form(request, form=None, *, error_text=None, credit_form=None):
    params = request.GET
    target = params.get('target', 'issue')
    original = edit_params(params)
    if form is None:
        form = AdvancedSearch(user=request.user, initial=_initial(original))
    labels = {
        'series': 'Series name', 'issues': 'Issue number',
        'cover_needed': 'Needs a scan or replacement',
        'credit_is_linked': 'Credit source', 'is_variant': 'Is a variant',
        'use_on_sale_date': 'Use on-sale dates instead of cover dates',
        'notes': 'Story notes', 'pub_notes': 'Publisher notes',
        'brand_notes': 'Brand notes',
        'ind_pub_notes': 'Indicia publisher notes',
        'indexer': 'Indexer', 'in_collection': 'Collections',
    }
    for name, label in labels.items():
        if name in form.fields:
            form[name].label = label
    form['method'].help_text = (
        'Only options labeled case sensitive distinguish '
        'uppercase from lowercase.')
    form['logic'].help_text = (
        'Use AND all fields to combine conditions. '
        'See the guide below for how OR works.')

    if target == 'sequence' and credit_form is None:
        other_credits = {key: params.get(key, '') for key in CREDIT_LABELS}
        role = next(
            (key for key, name in other_credits.items() if name.strip()),
            'script')
        if not CREDIT_INPUTS.intersection(params):
            # Move the first active role into Essentials. The others are
            # still editable as their original role-specific Classic fields.
            primary_name = other_credits.pop(role)
        else:
            primary_name = params.get('credit_name', '')
        credit_form = PreviewCreditForm(initial={
            **other_credits, 'credit_name': primary_name,
            'credit_role': params.get('credit_role', role),
        })
    groups = []
    for label, fields in _groups(target, request.user):
        bound_fields = [
            (credit_form if target == 'sequence' and name in CREDIT_LABELS
             else form)[name] for name in fields
        ]
        groups.append({
            'label': label,
            'fields': bound_fields,
            'open': any(field.errors or (
                bool(field.value()) if label == 'Additional credits'
                else _has_value(params, field.name))
                        for field in bound_fields),
        })
    context = {
        'form': form,
        'credit_form': credit_form,
        'target_key': target,
        'target_label': TARGETS[target],
        'essentials': [form[name] for name in ESSENTIALS[target]],
        'groups': groups,
        'classic_url': _classic_link(params),
        'sort_values': params.getlist('sort'),
        'per_page': params.get('per_page'),
        'error_text': error_text,
    }
    return render(request, 'gcd/search/advanced_preview.html', context)


def advanced_search_preview(request):
    if _collection_login_required(request):
        return HttpResponseBadRequest('Sign in to search your collections.')
    if not supports_preview(request.GET, request.user):
        return HttpResponseRedirect(search_url(
            'advanced_search', _classic_credit_params(request.GET)))
    return render_form(request)


def submission_response(request):
    """Route unsupported searches to Classic and translate Story credits."""
    params = request.GET
    if _collection_login_required(request):
        return HttpResponseBadRequest('Sign in to search your collections.')
    if not CREDIT_INPUTS.intersection(params):
        if not supports_preview(params, request.user):
            return HttpResponseRedirect(search_url(
                'process_advanced_search', params))
        return None

    if params.get('target') != 'sequence':
        return HttpResponseBadRequest(
            'Choose Stories to use the preview credit fields.')
    credit_form = PreviewCreditForm(params)
    if not credit_form.is_valid():
        return render_form(request, credit_form=credit_form)
    name = credit_form.cleaned_data['credit_name']
    if name:
        role = credit_form.cleaned_data['credit_role']
        other_name = credit_form.cleaned_data[role]
        if other_name and other_name != name:
            credit_form.add_error(
                role, 'Use one input per role. '
                'This role is already set in Essentials.')
            return render_form(request, credit_form=credit_form)
    values = _story_credit_params(params, credit_form.cleaned_data)
    # Even a search that needs Classic must keep the translated credit.
    route = ('process_advanced_search_preview'
             if supports_preview(values, request.user)
             else 'process_advanced_search')
    return HttpResponseRedirect(search_url(route, values))


def results_context(request, used_search_terms):
    params = edit_params(request.GET)
    target = params['target']
    visible = set(ESSENTIALS[target])
    for label, fields in _groups(target, request.user):
        if label != 'Match and sort':
            visible.update(fields)
    active_filters = []
    for key, value in used_search_terms:
        if (key not in visible
                or key in ('credit_is_linked', 'in_selected_collection')):
            continue
        if not _has_value(params, key):
            continue
        remaining = params.copy()
        remaining.pop(key, None)
        field = AdvancedSearch.base_fields.get(key)
        label = (FILTER_LABELS.get(key)
                 or (field.label if field is not None else None))
        label = label or key.replace('_', ' ').capitalize()
        if key == 'cover_needed':
            value = 'Needs a scan or replacement'
        elif key == 'is_variant':
            value = ('Variants only' if _tristate(params, key)
                     else 'Non-variants only')
        elif key == 'feature_is_linked':
            if not params.get('feature'):
                continue
            value = ('Linked features only' if _tristate(params, key)
                     else 'Text features only')
        elif key == 'use_on_sale_date':
            if not (params.get('start_date') or params.get('end_date')):
                continue
            value = 'Yes'
        elif key == 'is_indexed':
            value = ('Fully indexed (non-variants)' if _tristate(params, key)
                     else 'Not fully indexed (non-variants)')
        elif _is_tristate(key):
            value = 'Yes' if _tristate(params, key) else 'No'
        elif _is_checkbox(key):
            value = 'Yes'
        elif key == 'image_resources':
            choices = dict(field.choices)
            value = ', '.join(
                str(choices[item]) for item in params.getlist(key))
        elif key in ('story_reprinted', 'issue_reprinted'):
            value = dict(field.choices).get(value, value)
        elif key == 'in_collection':
            label = ('In collections'
                     if _checked(params, 'in_selected_collection')
                     else 'Outside collections')
            names = request.user.collector.collections.filter(
                pk__in=params.getlist(key)).values_list('name', flat=True)
            value = ', '.join(names)
            remaining.pop('in_selected_collection', None)
        active_filters.append({
            'label': label, 'value': value,
            'remove_url': search_url(
                'process_advanced_search_preview', remaining),
        })
    has_story_credits = any(params.get(role, '').strip()
                            for role in CREDIT_LABELS)
    credit_source = None
    if has_story_credits or params.get('issue_editing'):
        credit_source = {
            None: 'linked credits only', False: 'text credits only',
            True: 'both linked and text credits',
        }[_tristate(params, 'credit_is_linked')]
    return {
        'preview_target': TARGETS[target],
        'logic': ('OR credits, AND other fields'
                  if forms.BooleanField(required=False).to_python(
                      params.get('logic'))
                  else 'AND all fields'),
        'preview_edit_url': search_url('advanced_search_preview', params),
        'preview_classic_url': _classic_link(request.GET),
        'preview_active_filters': active_filters,
        'preview_credit_source': credit_source,
        'preview_same_story': target == 'issue' and has_story_credits,
    }


# Bounded Story-ID matching for broad Issue preview queries.
ISSUE_CREDIT_CANDIDATE_LIMIT = 50_000
ISSUE_RESULT_LIMIT = 50_000
REFINE_SEARCH = ('This search is too broad to complete. '
                 'Add a series, publisher, or date range and try again.')

_ROUTING_FIELDS = {'target', 'method', 'logic', 'script', 'pencils',
                   'credit_is_linked'}
_NON_FILTER_FIELDS = _ROUTING_FIELDS | {
    'order1', 'order2', 'order3', 'in_selected_collection',
}
_TRISTATES = {key for key, field in AdvancedSearch.base_fields.items()
              if isinstance(field, forms.NullBooleanField)}


class CandidateLimitExceeded(Exception):
    """At least one seed lookup exceeded its safe materialization limit."""


def _active_filter(key, value):
    if isinstance(value, QuerySet):
        # An unselected ModelMultipleChoiceField returns QuerySet.none().
        return not value.query.is_empty()
    if isinstance(value, bool):
        return value or key in _TRISTATES  # False is active for tri-states.
    return value not in (None, '', [], (), {})


def use_story_ids(request, data, op):
    """Select the measured broad shape from validated preview form data."""
    if (data['target'] != 'issue' or op != 'iexact'
            or data['logic'] is not False):
        return False
    if data['credit_is_linked'] is False:
        return False
    if any(not data[role] or ';' in data[role]
           for role in ('script', 'pencils')):
        return False
    if any(len(request.GET.getlist(key)) > 1 for key in _ROUTING_FIELDS):
        return False
    return not any(_active_filter(key, value) for key, value in data.items()
                   if key not in _NON_FILTER_FIELDS)


def _bounded_ids(query):
    limit = ISSUE_CREDIT_CANDIDATE_LIMIT
    ids = list(query[:limit + 1])
    if len(ids) > limit:
        raise CandidateLimitExceeded
    return ids


def linked_story_id_predicate(value, field, op):
    """Find every linked Story ID for one name and role, or fail closed."""
    creators = _bounded_ids(CreatorNameDetail.objects.filter(
        Q(**{f'name__{op}': value}) |
        Q(**{f'creator__gcd_official_name__{op}': value}),
    ).order_by().values_list('pk', flat=True))
    stories = _bounded_ids(StoryCredit.objects.filter(
        creator_id__in=creators, credit_type_id=CREDIT_TYPES[field],
        deleted=False,
    ).order_by().values_list('story_id', flat=True).distinct())
    return Q(pk__in=stories)


def project_issues(eligible_issues, matching_stories):
    """Return the ordered Issue queryset and known count for the preview."""
    ids = list(matching_stories.filter(
        issue_id__in=eligible_issues.order_by().values('pk'),
    ).order_by().values_list(
        'issue_id', flat=True).distinct()[:ISSUE_RESULT_LIMIT + 1])
    if len(ids) > ISSUE_RESULT_LIMIT:
        # This count is only a lower bound. The view shows its existing
        # over-limit message without rendering a table or displaying it.
        return eligible_issues.none(), len(ids)
    return eligible_issues.filter(pk__in=ids), len(ids)
