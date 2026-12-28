# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Pagination classes for the v2 API."""

import hashlib

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import EmptyResultSet
from django.core.paginator import Paginator as DjangoPaginator
from django.db.models import Max, Min, QuerySet
from django.utils.functional import cached_property
from rest_framework import status
from rest_framework.exceptions import APIException, NotFound
from rest_framework.pagination import CursorPagination, PageNumberPagination
from rest_framework.response import Response
from rest_framework.utils.urls import remove_query_param, replace_query_param

# Page numbers make the database step over all earlier rows, so deep pages
# get slower and slower. Beyond this many rows, clients walk with a cursor.
MAX_PAGE_OFFSET = getattr(settings, 'API_V2_MAX_PAGE_OFFSET', 10000)

# Exact counts of large result sets are cached for a while, as counting
# millions of rows on every page request is expensive.
COUNT_CACHE_SECONDS = getattr(settings, 'API_V2_COUNT_CACHE_SECONDS', 300)
COUNT_CACHE_MINIMUM = getattr(settings, 'API_V2_COUNT_CACHE_MINIMUM', 10000)

# How many ids after (or before) a cursor are read before the bounds of the
# whole walk are looked up.
CURSOR_NEAR_IDS = 50000


class PageTooDeep(APIException):
    """A page number beyond ``MAX_PAGE_OFFSET`` rows."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_code = 'page_too_deep'


class CachedCountPaginator(DjangoPaginator):
    """Django paginator that caches large counts, per SQL query."""

    @cached_property
    def count(self):
        """Return the row count, cached per SQL query when it is large."""
        if not isinstance(self.object_list, QuerySet):
            return super().count
        try:
            sql, params = self.object_list.query.get_compiler(
                using=self.object_list.db
            ).as_sql()
        except EmptyResultSet:  # e.g. filter(id__in=[])
            return super().count
        key = (
            'api-v2-count-'
            + hashlib.sha256(
                repr((self.object_list.db, sql, params)).encode('utf-8')
            ).hexdigest()
        )
        count = cache.get(key)
        if count is None:
            count = super().count
            if count >= COUNT_CACHE_MINIMUM:
                cache.set(key, count, COUNT_CACHE_SECONDS)
        return count


class V2CursorPagination(CursorPagination):
    """Cursor pagination over ``id``, for walking a whole list.

    Each page continues after the last ``id`` of the previous one, so a
    page deep into the list is as fast as the first.
    """

    ordering = ('id',)
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 200

    def get_paginated_response(self, data):
        """Return the usual v2 envelope, without a count."""
        return Response(
            {
                'count': None,
                'next': self.get_next_link(),
                'previous': self.get_previous_link(),
                'results': data,
            }
        )


class V2PageNumberPagination(PageNumberPagination):
    """Page-number pagination with v2 defaults.

    50 results per page out of the box. Clients may request a smaller
    or larger page via ``?page_size=`` up to a hard cap of 200.

    Page numbers reach up to ``MAX_PAGE_OFFSET`` rows. To walk a whole
    list, clients pass ``?cursor=`` (empty for the first page) and then
    follow the ``next`` links: the results are then ordered by ``id``.
    """

    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 200
    django_paginator_class = CachedCountPaginator
    cursor_query_param = 'cursor'

    def paginate_queryset(self, queryset, request, view=None):
        """Paginate by cursor if asked to, else by page number."""
        cursor_page = self._paginate_by_cursor(queryset, request, view)
        if cursor_page is not None:
            return cursor_page
        return super().paginate_queryset(queryset, request, view=view)

    def get_paginated_response(self, data):
        """Return the cursor envelope after a cursor walk, else the usual."""
        if self._cursor_paginator is not None:
            return self._cursor_paginator.get_paginated_response(data)
        return super().get_paginated_response(data)

    def get_page_number(self, request, paginator):
        """Return the requested page number, refused if it is too deep."""
        page_number = super().get_page_number(request, paginator)
        self._check_depth(page_number, paginator.per_page)
        return page_number

    def get_schema_operation_parameters(self, view):
        """Add the cursor parameter to the page parameters of the schema."""
        parameters = super().get_schema_operation_parameters(view)
        parameters.append(
            {
                'name': self.cursor_query_param,
                'required': False,
                'in': 'query',
                'description': (
                    'Walk the whole list: pass an empty cursor for the first '
                    'page, then follow the next links. Results are ordered by '
                    'id and the count is null. Page numbers only reach '
                    f'{MAX_PAGE_OFFSET} results.'
                ),
                'schema': {'type': 'string'},
            }
        )
        return parameters

    _cursor_paginator = None

    def _paginate_by_cursor(self, queryset, request, view):
        self._cursor_paginator = None
        if self.cursor_query_param not in request.query_params:
            return None
        self._cursor_paginator = V2CursorPagination()
        return self._cursor_paginator.paginate_queryset(
            queryset, request, view=view
        )

    def _check_depth(self, page_number, page_size):
        """Refuse page numbers beyond ``MAX_PAGE_OFFSET`` rows."""
        try:
            offset = (int(page_number) - 1) * int(page_size)
        except (TypeError, ValueError):
            return  # left to the usual 'Invalid page.' handling
        if offset >= MAX_PAGE_OFFSET:
            raise PageTooDeep(
                f'Page numbers only reach the first {MAX_PAGE_OFFSET} results.'
                ' To walk the whole list, use ?cursor= and follow the next '
                'links, or narrow the request with filters.'
            )


class V2DeltaPageNumberPagination(V2PageNumberPagination):
    """Pagination with an optional no-count delta mode.

    Broad delta sync requests can match hundreds of thousands of rows. For
    those requests the exact ``COUNT(*)`` dominates latency, so a view can opt
    into a page-number mode that fetches one extra row to determine ``next``
    and returns ``count: null`` instead of paying for the full count query.
    """

    def paginate_queryset(self, queryset, request, view=None):
        """Paginate, optionally skipping the exact count query."""
        self._delta_mode = False
        self.request = request
        cursor_page = self._paginate_by_cursor(queryset, request, view)
        if cursor_page is not None:
            return cursor_page
        page_size = self.get_page_size(request)
        if not page_size:
            return None

        if not self._should_skip_exact_count(request, view):
            # The ids of the page come from an index alone, without the joins
            # that can lead MySQL to sort the whole table; then only the
            # rows of the page are read.
            ids = super().paginate_queryset(
                queryset.values_list('pk', flat=True), request, view=view
            )
            return list(queryset.filter(pk__in=ids))

        page_number = request.query_params.get(self.page_query_param, 1)
        if page_number in self.last_page_strings:
            return super().paginate_queryset(queryset, request, view=view)

        try:
            page_number = int(page_number)
        except (TypeError, ValueError) as exc:
            raise NotFound('Invalid page.') from exc
        if page_number < 1:
            raise NotFound('Invalid page.')
        self._check_depth(page_number, page_size)

        offset = (page_number - 1) * page_size
        window = list(queryset[offset : offset + page_size + 1])
        if page_number > 1 and not window:
            raise NotFound('Invalid page.')

        self._delta_mode = True
        self._delta_page_number = page_number
        self._delta_page_size = page_size
        self._delta_has_next = len(window) > page_size
        return window[:page_size]

    def _paginate_by_cursor(self, queryset, request, view):
        """Walk rows filtered by ``created`` without reading all the others.

        They can start or end millions of ids away from the cursor, and
        MySQL would read each row in between. When the ids near the cursor
        do not fill the page, the walk stays between the first and the
        last id created in the dates asked for.
        """
        created = {
            name: value
            for name, value in request.query_params.items()
            if name.startswith('created__') and value
        }
        if self.cursor_query_param not in request.query_params or not created:
            return super()._paginate_by_cursor(queryset, request, view)

        cursor = V2CursorPagination().decode_cursor(request)
        reverse = cursor is not None and cursor.reverse
        start = int(cursor.position or 0) if cursor else 0
        end = start - CURSOR_NEAR_IDS if reverse else start + CURSOR_NEAR_IDS
        near = queryset.filter(pk__range=sorted((start, end)))
        page = super()._paginate_by_cursor(near, request, view)
        pages = self._cursor_paginator
        if pages.has_previous if reverse else pages.has_next:
            return page

        ids = view.filterset_class(
            created, queryset=view.get_queryset()
        ).qs.aggregate(first=Min('pk'), last=Max('pk'))
        return super()._paginate_by_cursor(
            queryset.filter(pk__range=(ids['first'] or 0, ids['last'] or 0)),
            request,
            view,
        )

    def get_paginated_response(self, data):
        """Return the standard envelope, with nullable count in delta mode."""
        if not getattr(self, '_delta_mode', False):
            return super().get_paginated_response(data)

        return Response(
            {
                'count': None,
                'next': self.get_next_link(),
                'previous': self.get_previous_link(),
                'results': data,
            }
        )

    def get_next_link(self):
        """Return the next page link for delta mode without total counts."""
        if not getattr(self, '_delta_mode', False):
            return super().get_next_link()
        if not self._delta_has_next:
            return None

        url = self.request.build_absolute_uri()
        return replace_query_param(
            url,
            self.page_query_param,
            self._delta_page_number + 1,
        )

    def get_previous_link(self):
        """Return the previous page link for delta mode."""
        if not getattr(self, '_delta_mode', False):
            return super().get_previous_link()
        if self._delta_page_number <= 1:
            return None

        url = self.request.build_absolute_uri()
        previous_page = self._delta_page_number - 1
        if previous_page == 1:
            return remove_query_param(url, self.page_query_param)
        return replace_query_param(url, self.page_query_param, previous_page)

    def get_paginated_response_schema(self, schema):
        """Document that delta pages may omit an exact count."""
        paginated = super().get_paginated_response_schema(schema)
        paginated['properties']['count'] = {
            'type': 'integer',
            'nullable': True,
            'example': 123,
            'description': (
                'Exact total result count. Delta-style sync responses may '
                'return null to avoid an expensive count.'
            ),
        }
        return paginated

    def _should_skip_exact_count(self, request, view):
        """Return whether the owning view requested no-count pagination."""
        if view is None or not hasattr(view, 'should_skip_exact_count'):
            return False
        return bool(view.should_skip_exact_count(request))


class V2IssuePageNumberPagination(V2DeltaPageNumberPagination):
    """Issue pagination with an optional no-count delta mode."""
