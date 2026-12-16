# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Test authenticated downloads in an isolated URL configuration only."""

import base64
from datetime import timedelta
from hashlib import sha256
from unittest.mock import patch

import pytest
from django.urls import Resolver404, resolve

from apps.api_v2.tests.download_lab import make_lab
from apps.api_v2.tests.download_urls import lab_urlconf
from apps.api_v2.throttling import V2TokenUserRateThrottle

INDEX = '/api/v2/downloads/'
META = INDEX + 'sqlite/'
FULL = META + 'download/'
PATCH = META + 'delta/'


@pytest.fixture
def lab(settings, tmp_path):
    """Mount only for the duration of this test, never in site URLs."""
    catalog = make_lab(tmp_path)
    settings.MYCOMICS = False
    settings.ROOT_URLCONF = lab_urlconf(catalog)
    return catalog


@pytest.mark.parametrize('url', [INDEX, META, FULL, PATCH])
def test_unmounted(url):
    """The actual www and MyComics surfaces do not expose this lab."""
    for module in ('apps.api_v2.urls_www', 'apps.api_v2.urls_my'):
        with pytest.raises(Resolver404):
            resolve(url.removeprefix('/api/v2'), urlconf=module)


@pytest.mark.parametrize('url', [INDEX, META, FULL, PATCH])
def test_access_first(lab, api_client, url):
    """Anonymous requests never read metadata, transfer or return 304."""
    with (
        patch.object(lab, 'current') as lookup,
        patch.object(lab, 'start') as start,
    ):
        for call in (api_client.get, api_client.head):
            response = call(url, HTTP_IF_NONE_MATCH='*')
            assert response.status_code == 401
            assert response['WWW-Authenticate'].startswith('Token')
        lookup.assert_not_called()
        start.assert_not_called()


def test_ordinary_accounts(
    lab, authenticated_client, authenticated_user, api_client
):
    """Token, Basic and session access work without a staff account."""
    assert not authenticated_user.is_staff
    response = authenticated_client.get(INDEX)
    assert response.status_code == 200
    assert response.json() == {
        'count': 1,
        'next': None,
        'previous': None,
        'results': [{'format': 'sqlite', 'metadata_url': META}],
    }
    auth = base64.b64encode(b'v2_test_user:v2_test_pass').decode()
    assert (
        api_client.get(META, HTTP_AUTHORIZATION='Basic ' + auth).status_code
        == 200
    )
    api_client.force_login(authenticated_user)
    assert api_client.get(META).status_code == 200
    assert not lab.starts


def test_conditional_metadata(lab, authenticated_client):
    """Changes to terms and expiration invalidate cached representations."""
    get = authenticated_client.get
    response = get(META)
    assert len(response.json()['deltas']) == 1
    assert response['Cache-Control'] == 'private, no-cache'
    assert {'Authorization', 'Cookie', 'Accept'} <= set(
        response['Vary'].split(', ')
    )
    head = authenticated_client.head(META)
    assert head['ETag'] == response['ETag']
    assert not head.content
    assert get(META, HTTP_IF_NONE_MATCH=response['ETag']).status_code == 304
    assert (
        get(META, HTTP_IF_MODIFIED_SINCE=response['Last-Modified']).status_code
        == 304
    )
    lab.now += timedelta(minutes=10)
    lab.terms_version = 'new'
    lab.terms_changed_at = lab.now
    revised = get(
        META,
        HTTP_IF_NONE_MATCH=response['ETag'],
        HTTP_IF_MODIFIED_SINCE='Thu, 31 Dec 2099 00:00:00 GMT',
    )
    assert revised.status_code == 200
    assert revised['ETag'] != response['ETag']
    assert revised['Last-Modified'] != response['Last-Modified']
    lab.now += timedelta(days=56)
    expired = get(META, HTTP_IF_MODIFIED_SINCE=revised['Last-Modified'])
    assert expired.status_code == 200
    assert expired['ETag'] != revised['ETag']
    assert expired.json()['deltas'] == []
    assert not lab.starts


@pytest.mark.parametrize('delta', [False, True])
def test_handoff(lab, authenticated_client, authenticated_user, delta):
    """Require explicit opt-in and count only a verified GET."""
    client = authenticated_client
    data = client.get(META).json()
    item = data['deltas'][0] if delta else data
    url = item['download_url']
    assert client.get(url).json()['code'] == 'terms_required'
    lab.accepted[authenticated_user.pk] = lab.terms_version
    assert not lab.starts
    result = client.get(
        url, HTTP_ACCEPT='application/zip', HTTP_RANGE='bytes=5-9'
    )
    assert result.status_code == 200
    assert result['Content-Type'] == 'application/zip'
    assert result['Cache-Control'] == 'private, no-store'
    assert result['Content-Disposition'].startswith('attachment;')
    assert int(result['Content-Length']) == item['size_bytes']
    assert len(lab.starts) == 1
    assert (
        sha256(b''.join(result.streaming_content)).hexdigest()
        == item['sha256']
    )
    other = data if delta else data['deltas'][0]
    limited = client.get(other['download_url'])
    assert limited.status_code == 429
    assert limited.json()['code'] == 'download_cooldown'
    assert int(limited['Retry-After']) > 0
    assert len(lab.starts) == 1


def test_retained_delta_attachments(
    tmp_path, settings, authenticated_client, authenticated_user
):
    """Let a client save all eight retained ZIPs without overwriting one."""
    lab = make_lab(tmp_path, weeks=8)
    settings.MYCOMICS = False
    settings.ROOT_URLCONF = lab_urlconf(lab)
    settings.DOWNLOAD_DELTA = 5
    lab.accepted[authenticated_user.pk] = lab.terms_version
    get = authenticated_client.get
    links = get(META).json()['deltas']
    assert len(links) == 8
    names = set()
    for i, link in enumerate(links):
        url = link['download_url']
        if i:
            limited = get(url)
            assert limited.status_code == 429
            assert limited.json()['code'] == 'download_cooldown'
            lab.now += timedelta(seconds=int(limited['Retry-After']))
        response = get(url)
        assert response.status_code == 200
        names.add(response['Content-Disposition'])
        body = b''.join(response.streaming_content)
        assert sha256(body).hexdigest() == link['sha256']
    assert len(lab.starts) == len(links)
    assert len(names) == len(links)


@pytest.mark.parametrize('url', [FULL, PATCH])
@pytest.mark.parametrize('method', ['head', 'post'])
def test_transfer_is_get_only(lab, authenticated_client, url, method):
    """Reject before parameter validation or handing off bytes."""
    with patch.object(lab, 'start') as start:
        assert getattr(authenticated_client, method)(url).status_code == 405
        start.assert_not_called()


def test_never_install_on_mycomics(settings):
    """Even the test URLconf must exclude private collection instances."""
    settings.MYCOMICS = True
    assert lab_urlconf(None).urlpatterns == []


def test_stale_or_ambiguous_link(
    lab, authenticated_client, authenticated_user
):
    """Reject changes to an advertised URL before accounting."""
    get = authenticated_client.get
    lab.accepted[authenticated_user.pk] = lab.terms_version
    data = get(META).json()
    full = data['download_url']
    stale = get(FULL + '?release_id=previous')
    assert stale.status_code == 409
    assert stale.json()['code'] == 'release_changed'
    assert get(full + '&format=json').status_code == 400
    assert get(full + '&release_id=other').status_code == 400
    lab.now += timedelta(days=56)
    expired = get(data['deltas'][0]['download_url'])
    assert expired.status_code == 409
    assert expired.json()['code'] == 'delta_unavailable'
    assert not lab.starts


def test_unavailable(lab, authenticated_client):
    """A failed storage read is not an empty list or a stale 304."""
    with patch.object(lab, 'current', side_effect=OSError('/private/path')):
        response = authenticated_client.get(INDEX, HTTP_IF_NONE_MATCH='*')
    assert response.status_code == 503
    assert response.json()['code'] == 'unavailable'
    assert b'/private/' not in response.content
    assert 'no-store' in response['Cache-Control']


def test_accounting_failure(lab, authenticated_client, authenticated_user):
    """No stream or internal exception text when recording a start fails."""
    url = authenticated_client.get(META).json()['download_url']
    lab.accepted[authenticated_user.pk] = lab.terms_version

    class BrokenLog(list):
        """Simulate a failed accounting write."""

        def append(self, item):
            """Reject a start instead of recording it."""
            raise OSError('log detail')

    lab.starts = BrokenLog()
    result = authenticated_client.get(url, HTTP_ACCEPT='application/zip')
    assert result.status_code == 503
    assert not result.streaming
    assert b'log detail' not in result.content
    assert not lab.starts


def test_request_throttle(lab, authenticated_client):
    """Normal v2 limits are independent of the download interval."""
    with (
        patch.object(
            V2TokenUserRateThrottle, 'allow_request', return_value=False
        ),
        patch.object(V2TokenUserRateThrottle, 'wait', return_value=7),
        patch.object(lab, 'current') as lookup,
    ):
        limited = authenticated_client.get(META)
        lookup.assert_not_called()
    assert limited.status_code == 429
    assert limited.json()['code'] == 'throttled'
    assert limited['Retry-After'] == '7'
    assert not lab.starts
