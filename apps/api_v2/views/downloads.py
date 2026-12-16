# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Authenticated SQLite downloads for the synthetic test URLconf."""

from hashlib import sha256

from django.db import transaction
from django.http import FileResponse, HttpResponse
from django.utils.cache import get_conditional_response
from django.utils.decorators import method_decorator
from django.utils.http import http_date
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api_v2.filters.downloads import download_ids
from apps.api_v2.serializers.downloads import (
    SQLITE_URL,
    SQLiteReleaseSerializer,
)
from apps.api_v2.utils.downloads import DownloadError
from apps.api_v2.views import GCDBaseViewSet


@method_decorator(transaction.non_atomic_requests, name='dispatch')
class DownloadView(APIView):
    """Use v2 authentication and throttling, but require a signed-in user."""

    authentication_classes = GCDBaseViewSet.authentication_classes
    permission_classes = (IsAuthenticated,)
    throttle_classes = GCDBaseViewSet.throttle_classes
    renderer_classes = (JSONRenderer,)
    catalog = None

    def perform_content_negotiation(self, request, force=False):
        """Render metadata and errors as JSON even for ZIP clients."""
        return JSONRenderer(), 'application/json'

    def handle_exception(self, exc):
        """Preserve authentication challenges and v2 throttle headers."""
        if isinstance(exc, OSError):
            exc = DownloadError('unavailable')
        if isinstance(exc, DownloadError):
            response = Response(
                {'code': exc.code, 'detail': exc.detail}, status=exc.status
            )
            if exc.retry_after:
                response['Retry-After'] = str(exc.retry_after)
        else:
            response = super().handle_exception(exc)
            code = {
                401: 'not_authenticated',
                405: 'method_not_allowed',
                429: 'throttled',
            }.get(response.status_code, 'request_denied')
            response.data['code'] = code
        response['Cache-Control'] = 'private, no-store'
        return response


class DownloadMetadata(DownloadView):
    """Expose format discovery and pollable metadata without a file start."""

    http_method_names = ['get', 'head']
    detail = False

    def get(self, request):
        """Check the current representation after auth and expiry filtering."""
        if self.catalog is None:
            raise DownloadError('unavailable')
        current = self.catalog.current()
        if self.detail:
            data = SQLiteReleaseSerializer(current).data
        else:
            data = {
                'count': 1,
                'next': None,
                'previous': None,
                'results': [{'format': 'sqlite', 'metadata_url': SQLITE_URL}],
            }
        body = JSONRenderer().render(data)
        changed = int(current['changed_at'].timestamp())
        etag = f'"{sha256(body).hexdigest()}"'
        response = HttpResponse(body, content_type='application/json')
        response['Cache-Control'] = 'private, no-cache'
        response['Vary'] = 'Authorization, Cookie, Accept'
        response['ETag'] = etag
        response['Last-Modified'] = http_date(changed)
        return get_conditional_response(
            request, etag=etag, last_modified=changed, response=response
        )


class DownloadTransfer(DownloadView):
    """Hand off only the authorized stream; no implicit HEAD or redirect."""

    http_method_names = ['get']
    delta = False

    def get(self, request):
        """Bind the request to the current release and exact artifact."""
        release, delta = download_ids(request.query_params, delta=self.delta)
        if self.catalog is None:
            raise DownloadError('unavailable')
        stream, filename = self.catalog.start(request.user, release, delta)
        response = FileResponse(
            stream,
            as_attachment=True,
            filename=filename,
            content_type='application/zip',
        )
        response['Cache-Control'] = 'private, no-store'
        return response
