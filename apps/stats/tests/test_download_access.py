# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Check opt-in and SQLite accounting shared by the website and API."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import Mock, patch

import pytest
from django.db import DatabaseError, connections
from django.http import HttpResponse
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.api_v2.utils.downloads import DownloadError
from apps.indexer.models import Indexer
from apps.stats.download_access import authorize_transfer
from apps.stats.models import Download
from apps.stddata.models import Country

pytestmark = pytest.mark.django_db

GRANT = {'automation': 'grant', 'terms_version': 'v1',
         'accept_automation': 'on'}
MANUAL = {'accept_license': 'on', 'sqlite': 'Download'}


@pytest.fixture
def member(client, settings, tmp_path, django_user_model):
    """Provide a signed-in member and separate browser and API storage."""
    user = django_user_model.objects.create_user('downloads')
    country = Country.objects.get_or_create(
        code='XZY', defaults={'name': 'Test Country'})[0]
    Indexer.objects.create(user=user, country=country)
    client.force_login(user)
    settings.MYCOMICS = False
    settings.NO_OI = False
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    directory = tmp_path / 'media' / settings.DUMP_DIR
    directory.mkdir(parents=True)
    (directory / settings.SQLITE_DUMP).write_bytes(b'sqlite')
    (directory / settings.MYSQL_DUMP).write_bytes(b'mysql')
    root = tmp_path / 'private'
    root.mkdir()
    settings.CATALOG_DOWNLOADS = {
        'root': str(root),
        'terms_version': 'v1',
        'terms_changed_at': '2026-01-01T00:00:00Z',
        'internal_url': '/_gcd_catalog/',
    }
    return user


def prepare():
    """Stand in for an authorized delta handoff."""
    return HttpResponse(), {
        'kind': 'delta', 'release_id': 'week2', 'delta_id': 'update',
    }


def test_http_grant(client, member, settings):
    """Require current, explicit browser consent independently of downloads."""
    url = reverse('stats:download')
    assert b'name="accept_automation"' in client.get(url).content
    assert not Download.objects.exists()
    for post in (
        {**GRANT, 'terms_version': 'old'},
        {**GRANT, 'accept_automation': ''},
        {**GRANT, 'automation': 'other', **MANUAL},
        {**GRANT, 'terms_version': ['v1', 'v1']},
    ):
        assert client.post(url, post).status_code == 400
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(member)
    assert strict.post(url, GRANT).status_code == 403
    assert not Download.objects.exists()
    assert client.post(url, GRANT).url == url
    assert b'value="revoke"' in client.get(url).content
    settings.CATALOG_DOWNLOADS = None
    assert b'name="accept_automation"' not in client.get(url).content
    assert client.post(url, GRANT).status_code == 400
    assert Download.objects.count() == 1


def test_revoke_and_renew(client, member, settings):
    """Invalidate the grant on revocation and changed terms."""
    url = reverse('stats:download')
    handoff = Mock()
    client.post(url, GRANT)
    client.post(url, {'automation': 'revoke', 'terms_version': 'v1'})
    with pytest.raises(DownloadError) as denied:
        authorize_transfer(member, 'v1', handoff)
    assert denied.value.code == 'terms_required'
    client.post(url, GRANT)
    settings.CATALOG_DOWNLOADS['terms_version'] = 'v2'
    with pytest.raises(DownloadError) as denied:
        authorize_transfer(member, 'v2', handoff)
    assert denied.value.code == 'terms_required'
    handoff.assert_not_called()
    client.post(url, {**GRANT, 'terms_version': 'v2'})
    assert authorize_transfer(member, 'v2', prepare).status_code == 200


def test_manual_start(client, member, settings):
    """Check browser starts without treating them as recurring consent."""
    url = reverse('stats:download')
    response = client.post(url, MANUAL)
    assert b''.join(response.streaming_content) == b'sqlite'
    with pytest.raises(DownloadError) as denied:
        authorize_transfer(member, 'v1', prepare)
    assert denied.value.code == 'terms_required'
    client.post(url, GRANT)
    with pytest.raises(DownloadError) as error:
        authorize_transfer(member, 'v1', prepare)
    assert error.value.code == 'download_cooldown'
    assert 0 < error.value.retry_after <= settings.DOWNLOAD_DELTA * 60
    Download.objects.filter(description__contains=settings.SQLITE_DUMP).update(
        timestamp=timezone.now() - timedelta(minutes=settings.DOWNLOAD_DELTA))
    assert authorize_transfer(member, 'v1', prepare).status_code == 200


def test_api_start(client, member, settings):
    """Ignore free text; prevent repeats across entry points."""
    url = reverse('stats:download')
    response = client.post(url, {
        'accept_license': 'on', 'mysqldump': 'Download',
        'usage': settings.SQLITE_DUMP,
    })
    assert b''.join(response.streaming_content) == b'mysql'
    client.post(url, GRANT)
    assert authorize_transfer(member, 'v1', prepare).status_code == 200
    record = Download.objects.latest('pk')
    assert 'week2' in record.description and 'update' in record.description
    limited = client.post(url, MANUAL)
    assert limited.status_code == 429
    assert int(limited['Retry-After']) > 0
    assert Download.objects.count() == 3


def test_failed_accounting(client, member):
    """Withhold delivery when a start cannot be written."""
    client.post(reverse('stats:download'), GRANT)
    with patch.object(Download, 'save', side_effect=DatabaseError):
        with pytest.raises(DownloadError) as failure:
            authorize_transfer(member, 'v1', prepare)
    assert failure.value.code == 'unavailable'
    assert Download.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_starts(client, member):
    """Admit one simultaneous request per account across API and web."""
    url = reverse('stats:download')
    client.post(url, GRANT)
    barrier = Barrier(2, timeout=10)

    def start(browser):
        try:
            barrier.wait()
            if browser:
                response = client.post(url, MANUAL)
                response.close()
                return response.streaming
            try:
                authorize_transfer(member, 'v1', prepare)
            except DownloadError as exc:
                assert exc.code == 'download_cooldown'
                return False
            return True
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(start, [False, True])) == [False, True]
    assert Download.objects.count() == 2
