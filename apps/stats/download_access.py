# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Serialize SQLite download starts and recurring consent per account."""

import json
from contextlib import contextmanager
from datetime import timedelta
from math import ceil

from django.conf import settings
from django.contrib.auth.models import User
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.api_v2.utils.downloads import DownloadError
from apps.stats.models import Download

CONSENT = 'api-v2:sqlite:consent:'
START = 'api-v2:sqlite:start:'


@contextmanager
def _account(user):
    # A member may have no download records yet. Lock the existing user
    # row first, including for grant changes, then read the latest state.
    try:
        with transaction.atomic():
            if not User.objects.select_for_update().filter(
                pk=user.pk, is_active=True
            ).exists():
                raise DownloadError('terms_required')
            yield
    except DatabaseError:
        raise DownloadError('unavailable') from None


def _consent(terms_version, action):
    return CONSENT + json.dumps({
        'terms_version': terms_version, 'action': action,
    })


def has_grant(user, terms_version):
    """Check the latest decision, never a previous browser download."""
    latest = Download.objects.filter(
        user=user, description__startswith=CONSENT,
    ).order_by('-pk').values_list('description', flat=True).first()
    return latest == _consent(terms_version, 'grant')


def record_consent(user, terms_version, action):
    """Record an explicit recurring grant or revocation, not a start."""
    with _account(user):
        Download.objects.create(
            user=user, description=_consent(terms_version, action),
        )


def _check_interval(user):
    # The browser records repr(dict) with 'file' first. Never match a
    # filename mentioned in another format's optional usage text.
    browser = "{'file': %r," % settings.SQLITE_DUMP
    now = timezone.now()
    interval = timedelta(minutes=settings.DOWNLOAD_DELTA)
    started = Download.objects.filter(
        Q(description__startswith=browser) | Q(description__startswith=START),
        user=user, timestamp__gt=now - interval,
    ).order_by('-timestamp').values_list('timestamp', flat=True).first()
    if started is not None:
        raise DownloadError(
            'download_cooldown',
            retry_after=ceil((started + interval - now).total_seconds()),
        )


def authorize_transfer(user, terms_version, prepare):
    """Verify consent and record the API handoff before returning it."""
    with _account(user):
        if not has_grant(user, terms_version):
            raise DownloadError('terms_required')
        _check_interval(user)
        response, audit = prepare()
        event = {
            'file': settings.SQLITE_DUMP,
            'terms_version': terms_version,
            'release_id': audit['release_id'],
            'kind': audit['kind'],
            'delta_id': audit.get('delta_id'),
        }
        Download.objects.create(
            user=user, description=START + json.dumps(event),
        )
    return response


def browser_transfer(user, description, prepare):
    """Apply the same interval but retain the web form's own consent."""
    response = None
    try:
        with _account(user):
            _check_interval(user)
            response = prepare()
            Download.objects.create(user=user, description=repr(description))
        return response
    except Exception:
        if response is not None:
            response.close()
        raise
