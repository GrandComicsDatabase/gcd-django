"""Story-ID query path for a narrow set of Issue preview searches."""

from django import forms
from django.db.models import Q, QuerySet

from apps.gcd.forms.search import AdvancedSearch
from apps.gcd.models import CREDIT_TYPES, CreatorNameDetail, StoryCredit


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
    if data['target'] != 'issue' or op != 'iexact' or data['logic'] is not False:
        return False
    if data['credit_is_linked'] is False:
        return False
    if any(not data[role] or ';' in data[role] for role in ('script', 'pencils')):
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
    ).order_by().values_list('issue_id', flat=True).distinct()[:ISSUE_RESULT_LIMIT + 1])
    if len(ids) > ISSUE_RESULT_LIMIT:
        # This count is only a lower bound. The view shows its existing
        # over-limit message without rendering a table or displaying it.
        return eligible_issues.none(), len(ids)
    return eligible_issues.filter(pk__in=ids), len(ids)
