# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""django-filter configuration for v2 issue endpoints."""

from datetime import date

import django_filters
from django.core.exceptions import ValidationError

from apps.api_v2.filters.common import (
    TIMESTAMP_FILTER_FIELDS,
    IntegerFilter,
    StrictBooleanFilter,
    TimestampFilterSet,
)
from apps.gcd.models import Issue, IssueRelationType
from apps.gcd.models.issue import issues_for_iso_week, non_variants


def validate_iso_week(value):
    """Validate an ISO week string in ``YYYY-Www`` form."""
    try:
        year_text, week_text = value.split('-W')
    except ValueError as exc:
        raise ValidationError(
            'Enter a valid ISO week in YYYY-Www format.',
        ) from exc
    if (
        len(year_text) != 4
        or len(week_text) != 2
        or not year_text.isdigit()
        or not week_text.isdigit()
    ):
        raise ValidationError('Enter a valid ISO week in YYYY-Www format.')
    try:
        date.fromisocalendar(int(year_text), int(week_text), 1)
    except ValueError as exc:
        raise ValidationError(
            'Enter a valid ISO week in YYYY-Www format.',
        ) from exc


class IssueFilterSet(TimestampFilterSet):
    """Filters for issue list endpoints."""

    series = IntegerFilter(field_name='series_id')
    variant_of = StrictBooleanFilter(method='filter_variant_of')
    key_date__gt = django_filters.CharFilter(
        field_name='key_date',
        lookup_expr='gt',
    )
    key_date__gte = django_filters.CharFilter(
        field_name='key_date',
        lookup_expr='gte',
    )
    key_date__lt = django_filters.CharFilter(
        field_name='key_date',
        lookup_expr='lt',
    )
    key_date__lte = django_filters.CharFilter(
        field_name='key_date',
        lookup_expr='lte',
    )
    on_sale_date__gt = django_filters.CharFilter(
        field_name='on_sale_date',
        lookup_expr='gt',
    )
    on_sale_date__gte = django_filters.CharFilter(
        field_name='on_sale_date',
        lookup_expr='gte',
    )
    on_sale_date__lt = django_filters.CharFilter(
        field_name='on_sale_date',
        lookup_expr='lt',
    )
    on_sale_date__lte = django_filters.CharFilter(
        field_name='on_sale_date',
        lookup_expr='lte',
    )
    on_sale_iso_week = django_filters.CharFilter(
        method='filter_on_sale_iso_week',
        validators=[validate_iso_week],
        label='On sale ISO week',
    )

    class Meta:
        """FilterSet metadata for issue filtering."""

        model = Issue
        fields = (
            'series',
            'number',
            'key_date__gt',
            'key_date__gte',
            'key_date__lt',
            'key_date__lte',
            'on_sale_date__gt',
            'on_sale_date__gte',
            'on_sale_date__lt',
            'on_sale_date__lte',
            'on_sale_iso_week',
            'isbn',
            'barcode',
            'variant_of',
        ) + TIMESTAMP_FILTER_FIELDS

    def filter_variant_of(self, queryset, name, value):
        """Filter by whether an issue is a variant.

        An also known as record has the issue it names in variant_of, but
        is no variant of it, so it is with the other issues.
        """
        del name
        if value:
            return queryset.filter(
                variant_of__isnull=False,
                relation_type=IssueRelationType.VARIANT,
            )
        return queryset.filter(non_variants())

    def filter_on_sale_iso_week(self, queryset, name, value):
        """Filter issues to the Monday-Sunday window for an ISO week."""
        del name
        year_text, week_text = value.split('-W')
        week_qs, _monday, _sunday = issues_for_iso_week(
            int(year_text),
            int(week_text),
        )
        return queryset & week_qs
