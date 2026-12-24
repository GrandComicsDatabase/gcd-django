# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Viewsets for v2 issue endpoints."""

from django.db.models import Max, OuterRef, Prefetch, Q, Subquery
from django.db.models.lookups import IsNull
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    extend_schema,
)
from rest_framework.decorators import action

from apps.api_v2.filters.issues import IssueFilterSet
from apps.api_v2.pagination import V2IssuePageNumberPagination
from apps.api_v2.serializers.issues import (
    IssueCoverUploadsSerializer,
    IssueDetailSerializer,
    IssueListSerializer,
    RecentCoverUploadParams,
)
from apps.api_v2.utils.conditional import (
    condition,
    make_etag,
    make_last_modified,
)
from apps.api_v2.views import GCDBaseViewSet
from apps.gcd.models import (
    Cover,
    Issue,
    IssueCredit,
    PublisherCodeNumber,
    Series,
    Story,
    StoryCredit,
)
from apps.oi import states
from apps.oi.models import CTYPES, CoverRevision


def _issue_filter_queryset(request, *, pk=None, **kwargs):
    """Return the issue queryset scoped by request query params."""
    del pk, kwargs
    return IssueFilterSet(
        request.GET,
        queryset=Issue.objects.all(),
    ).qs


issue_last_modified = make_last_modified(
    Issue,
    queryset_getter=_issue_filter_queryset,
)
issue_etag = make_etag(
    Issue,
    queryset_getter=_issue_filter_queryset,
)

ACTIVE_ISSUE_CREDIT_PREFETCH = Prefetch(
    'credits',
    queryset=IssueCredit.objects.filter(deleted=False).select_related(
        'creator',
        'credit_type',
    ),
    to_attr='active_credit_list',
)
ACTIVE_COVER_PREFETCH = Prefetch(
    'cover_set',
    queryset=Cover.objects.filter(deleted=False).order_by('position', 'id'),
    to_attr='active_cover_list',
)
ACTIVE_PUBLISHER_CODE_NUMBER_PREFETCH = Prefetch(
    'code_number',
    queryset=PublisherCodeNumber.objects.filter(
        deleted=False,
        number_type_id=1,
    )
    .only('id', 'issue_id', 'number', 'number_type_id')
    .order_by('id'),
    to_attr='active_publisher_code_number_list',
)
ACTIVE_VARIANT_COVER_PREFETCH = Prefetch(
    'variant_of__cover_set',
    queryset=Cover.objects.filter(deleted=False).order_by('position', 'id'),
    to_attr='active_cover_list',
)
ACTIVE_STORY_CREDIT_PREFETCH = Prefetch(
    'credits',
    queryset=StoryCredit.objects.filter(deleted=False).select_related(
        'creator',
        'credit_type',
    ),
    to_attr='active_credit_list',
)
ACTIVE_STORY_PREFETCH = Prefetch(
    'story_set',
    queryset=Story.objects.filter(deleted=False)
    .select_related('type')
    .prefetch_related(
        'keywords',
        ACTIVE_STORY_CREDIT_PREFETCH,
    )
    .order_by('sequence_number', 'id'),
    to_attr='active_story_list',
)

ISSUE_BROWSE_ORDERING = (
    'series_id',
    'sort_code',
    'id',
)
ISSUE_MODIFIED_DELTA_ORDERING = (
    'modified',
    'id',
)
ISSUE_VARIANT_ORDERING = (
    'variant_of_id',
    'sort_code',
    'id',
)
ISSUE_MODIFIED_QUERY_PARAMS = frozenset(
    {
        'modified__gt',
        'modified__gte',
        'modified__lt',
        'modified__lte',
    }
)

ISSUE_ON_SALE_SCHEMA_PARAMETERS = [
    OpenApiParameter(
        name='on_sale_date__gte',
        type=OpenApiTypes.DATE,
        location=OpenApiParameter.QUERY,
        description=(
            'Filter issues with on_sale_date on or after this date. '
            'Use with on_sale_date__lte for a Monday-Sunday range.'
        ),
        examples=[
            OpenApiExample(
                'rangeStart',
                value='2025-03-17',
            ),
        ],
    ),
    OpenApiParameter(
        name='on_sale_date__lte',
        type=OpenApiTypes.DATE,
        location=OpenApiParameter.QUERY,
        description=(
            'Filter issues with on_sale_date on or before this date. '
            'Use with on_sale_date__gte for a Monday-Sunday range.'
        ),
        examples=[
            OpenApiExample(
                'rangeEnd',
                value='2025-03-23',
            ),
        ],
    ),
    OpenApiParameter(
        name='on_sale_iso_week',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.QUERY,
        description=(
            'Convenience ISO-week filter in YYYY-Www format. '
            'Equivalent to the Monday-Sunday on_sale_date range for '
            'that week.'
        ),
        examples=[
            OpenApiExample(
                'isoWeek',
                value='2025-W12',
            ),
        ],
    ),
]


def _cover_upload_filter(bounds, now, prefix=''):
    """Match the same current scans when querying covers or their issues."""
    # Change History uses Changeset.modified as "Date Approved".
    # Approval saves the changeset. Later comments leave it untouched.
    # Cover.last_upload can predate approval by more than the window.
    revision = dict(
        changeset__state=states.APPROVED,
        changeset__change_type=CTYPES['cover'],
        committed=True,
        deleted=False,
    )
    lower = {'changeset__modified__range': (bounds['approved__gte'], now)}
    if 'approved__gt' in bounds:
        lower['changeset__modified__gt'] = bounds['approved__gt']
    upper = {}
    if 'approved__lt' in bounds:
        upper['changeset__modified__lt'] = bounds['approved__lt']
    if 'approved__lte' in bounds:
        upper['changeset__modified__lte'] = bounds['approved__lte']

    criteria = {'deleted': False, 'limit_display': False}
    for key, value in (revision | lower | upper).items():
        criteria[f'revisions__{key}'] = value
    match = Q(**{prefix + key: value for key, value in criteria.items()})
    if upper:
        # Keep both checks in one filter so they share the same cover join.
        # The public URL serves only the current scan. Exclude a cover
        # if a later approval superseded it beyond the requested end.
        later = CoverRevision.objects.filter(
            cover_id=OuterRef(prefix + 'pk'),
            **revision,
        ).exclude(**upper)
        # MySQL can materialize NOT EXISTS by scanning all changesets
        # for narrow approval windows. A scalar subquery avoided that
        # plan in our cursor pagination benchmarks.
        match &= IsNull(Subquery(later.order_by().values('pk')[:1]), True)
    return match


class IssueViewSet(GCDBaseViewSet):
    """Read-only issue endpoints for the public v2 API surface."""

    queryset = (
        Issue.objects.select_related(
            'series',
            'indicia_publisher',
            'variant_of',
        )
        .prefetch_related(
            'brand_emblem',
            'keywords',
            ACTIVE_ISSUE_CREDIT_PREFETCH,
            ACTIVE_COVER_PREFETCH,
            ACTIVE_PUBLISHER_CODE_NUMBER_PREFETCH,
            ACTIVE_VARIANT_COVER_PREFETCH,
        )
        .order_by(*ISSUE_BROWSE_ORDERING)
    )
    filter_backends = (DjangoFilterBackend,)
    filterset_class = IssueFilterSet
    pagination_class = V2IssuePageNumberPagination

    def get_queryset(self):
        """Add the nested story prefetch for detail requests only."""
        queryset = super().get_queryset()
        if self.action == 'retrieve':
            queryset = queryset.prefetch_related(ACTIVE_STORY_PREFETCH)
        if self.action == 'list' and any(
            self.request.query_params.get(param)
            for param in ISSUE_MODIFIED_QUERY_PARAMS
        ):
            queryset = queryset.order_by(*ISSUE_MODIFIED_DELTA_ORDERING)
        elif self.action == 'list' and (
            self.request.query_params.get('variant_of', '').lower() == 'true'
        ):
            queryset = queryset.order_by(*ISSUE_VARIANT_ORDERING)
        return queryset

    def should_skip_exact_count(self, request):
        """Skip exact counts for modified issues and recent cover uploads."""
        if getattr(self, 'action', None) == 'recent_cover_uploads':
            return True
        return any(
            request.query_params.get(param)
            for param in ISSUE_MODIFIED_QUERY_PARAMS
        )

    def get_serializer_class(self):
        """Select the response shape for the requested action."""
        if self.action == 'recent_cover_uploads':
            return IssueCoverUploadsSerializer
        if self.action == 'retrieve':
            return IssueDetailSerializer
        return IssueListSerializer

    @condition(
        etag_func=issue_etag,
        last_modified_func=issue_last_modified,
    )
    @extend_schema(parameters=ISSUE_ON_SALE_SCHEMA_PARAMETERS)
    def list(self, request, *args, **kwargs):
        """Return a filtered, paginated issue collection."""
        return super().list(request, *args, **kwargs)

    @condition(
        etag_func=issue_etag,
        last_modified_func=issue_last_modified,
    )
    def retrieve(self, request, *args, **kwargs):
        """Return a single issue detail record."""
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(
        parameters=[RecentCoverUploadParams],
        responses=IssueCoverUploadsSerializer(many=True),
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='recent-cover-uploads',
        filter_backends=(),
        queryset=Issue.objects.only('id', 'number', 'series_id'),
    )
    def recent_cover_uploads(self, request):
        """List issues with recently added or replaced scans.

        Bounds apply to the latest approved upload per visible cover.
        A replaced scan is omitted even if it matched the requested dates.
        The approved timestamp follows Date Approved in Change History.
        By default, issues are ordered by their latest matching approval,
        newest first, then by descending issue ID. Use ?cursor= to walk
        by ascending issue ID. Scans within each issue are always newest
        first. Each request checks the rolling window again.
        """
        now = timezone.now()
        params = RecentCoverUploadParams(
            data=request.query_params.dict(), context={'now': now}
        )
        params.is_valid(raise_exception=True)
        bounds = params.validated_data
        # Without an explicit end, defer the replacement check to this page.
        # A replacement approved after now shares the same public URL.
        scan_bounds = {'approved__lte': now, **bounds}
        scans = (
            Cover.objects.filter(_cover_upload_filter(scan_bounds, now))
            .only('id', 'issue_id')
            .annotate(approved=Max('revisions__changeset__modified'))
        )
        # Page by issue so that multiple matching scans stay together.
        if self.paginator.cursor_query_param in request.query_params:
            # A new approval must not move an issue past the cursor.
            uploads = Cover.objects.filter(
                _cover_upload_filter(bounds, now)
            ).order_by()
            issues = (
                self.get_queryset()
                .filter(pk__in=uploads.values('issue_id'))
                .order_by('id')
            )
        else:
            issues = (
                self.get_queryset()
                .filter(_cover_upload_filter(bounds, now, prefix='cover__'))
                .annotate(
                    latest_approved=Max(
                        'cover__revisions__changeset__modified'
                    )
                )
                .order_by('-latest_approved', '-id')
            )
        issues = issues.prefetch_related(
            # Only look up series for the current page of issues.
            Prefetch('series', queryset=Series.objects.only('id', 'name')),
            Prefetch(
                'cover_set',
                queryset=scans.order_by('-approved', 'id'),
                to_attr='cover_uploads',
            ),
        )
        page = self.paginate_queryset(issues)
        serializer = self.get_serializer(
            [issue for issue in page if issue.cover_uploads], many=True
        )
        return self.get_paginated_response(serializer.data)
