# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Bind private synthetic downloads for tests only, never the site router."""

from types import ModuleType

from django.conf import settings
from django.urls import path

from apps.api_v2.views.downloads import DownloadMetadata, DownloadTransfer


def lab_urlconf(lab):
    """Make a URL configuration scoped to exactly one disposable catalog."""
    routes = ModuleType('test_download_urls')
    routes.urlpatterns = download_patterns(lab)
    return routes


def download_patterns(lab):
    """Mount the four proposed www routes only against the test backend."""
    if settings.MYCOMICS:
        return []
    return [
        path('api/v2/downloads/', DownloadMetadata.as_view(catalog=lab)),
        path(
            'api/v2/downloads/sqlite/',
            DownloadMetadata.as_view(catalog=lab, detail=True),
        ),
        path(
            'api/v2/downloads/sqlite/download/',
            DownloadTransfer.as_view(catalog=lab),
        ),
        path(
            'api/v2/downloads/sqlite/delta/',
            DownloadTransfer.as_view(catalog=lab, delta=True),
        ),
    ]
