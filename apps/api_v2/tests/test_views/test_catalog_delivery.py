# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Exercise the opt-in www routes and their private server handoff."""

from hashlib import sha256
from types import ModuleType
from unittest.mock import patch

import pytest
from django.urls import include, path
from drf_spectacular.generators import SchemaGenerator

from apps.api_v2.tests.download_lab import make_lab
from apps.stats.download_access import record_consent
from apps.stats.models import Download

META = '/api/v2/downloads/sqlite/'
PREFIX = '/_gcd_catalog/'


@pytest.fixture
def site(request, settings, tmp_path):
    """Mount a disposable private release with the real website grant."""
    from apps.api_v2.urls_www import download_patterns

    settings.MYCOMICS = False
    settings.NO_OI = False
    settings.CATALOG_DOWNLOADS = {
        'root': str(tmp_path),
        'terms_version': 'v1',
        'terms_changed_at': '2026-01-01T00:00:00Z',
        **getattr(request, 'param', {'internal_url': PREFIX}),
    }
    lab = make_lab(tmp_path)
    routes = ModuleType('catalog_test')
    routes.urlpatterns = [
        path('api/v2/', include(download_patterns())),
        path('', include('urls')),
    ]
    settings.ROOT_URLCONF = routes
    with patch('apps.api_v2.utils.catalog.now', return_value=lab.now):
        yield lab


def test_disabled(settings):
    """Require explicit www configuration, not just a path on disk."""
    from apps.api_v2.urls_www import download_patterns

    settings.CATALOG_DOWNLOADS = None
    assert download_patterns() == []


@pytest.mark.parametrize('site', [{'delivery': 'wsgi'}], indirect=True)
def test_explicit_wsgi(site):
    """Require a specific delivery choice even without a reverse proxy."""
    from apps.api_v2.urls_www import download_patterns

    assert len(download_patterns()) == 4


@pytest.mark.parametrize(
    'flag', ['READ_ONLY', 'NO_OI', 'SITE_DOWN', 'MYCOMICS']
)
def test_unavailable_site(site, settings, flag):
    """Never mount transfers or offer grants on a restricted site."""
    from apps.api_v2.urls_www import download_patterns

    setattr(settings, flag, True)
    assert download_patterns() == []


@pytest.mark.parametrize(
    'prefix', ['/', '//files/', 'https://other/', '/a/../b/']
)
def test_invalid_config(site, settings, prefix):
    """Reject ambiguous or external delivery destinations."""
    from apps.api_v2.utils.downloads import download_config

    settings.CATALOG_DOWNLOADS['internal_url'] = prefix
    assert download_config() is None


def test_routes(site, settings):
    """Advertise downloads only on configured www instances."""
    from apps.api_v2.urls_www import download_patterns

    schema = SchemaGenerator(patterns=download_patterns()).get_schema(
        public=True
    )
    paths = schema['paths']
    assert len(paths) == 4
    request = paths['/downloads/sqlite/delta/']['get']
    assert 'application/zip' in request['responses']['200']['content']
    assert {p['name'] for p in request['parameters']} == {
        'release_id',
        'delta_id',
    }
    settings.MYCOMICS = True
    assert download_patterns() == []


def test_metadata_queries(
    site, authenticated_client, django_assert_num_queries
):
    """Limit real catalog discovery and polling to token authentication."""
    get = authenticated_client.get
    with django_assert_num_queries(1):
        index = get('/api/v2/downloads/')
    url = index.json()['results'][0]['metadata_url']
    with django_assert_num_queries(1):
        response = get(url)
    assert response.status_code == 200
    with django_assert_num_queries(1):
        assert get(url, HTTP_IF_NONE_MATCH=response['ETag']).status_code == 304


@pytest.mark.parametrize('delta', [False, True])
def test_transfer_queries(
    site,
    authenticated_client,
    authenticated_user,
    django_assert_num_queries,
    delta,
):
    """Budget for the real consent, cooldown and accounting path."""
    get = authenticated_client.get
    data = get(META).json()
    record_consent(authenticated_user, data['terms']['version'], 'grant')
    item = data['deltas'][0] if delta else data
    # Token, savepoint, account lock, grant, cooldown, start and release.
    with django_assert_num_queries(7):
        response = get(item['download_url'])
    assert response.status_code == 200
    assert response['X-Accel-Redirect'].startswith(PREFIX)


@pytest.mark.parametrize('delta', [False, True])
@pytest.mark.parametrize(
    'site', [{'internal_url': PREFIX}, {'delivery': 'wsgi'}], indirect=True
)
def test_protected_file(
    site, authenticated_client, authenticated_user, settings, delta
):
    """Require a real web grant and hand off only the validated filename."""
    client = authenticated_client
    data = client.get(META).json()
    assert data['snapshot_at'] == '2026-12-08T04:00:00Z'
    item = data['deltas'][0] if delta else data
    url = item['download_url']
    assert client.get(url).json()['code'] == 'terms_required'
    client.force_login(authenticated_user)
    assert (
        client.post(
            '/download/',
            {
                'automation': 'grant',
                'accept_automation': 'on',
                'terms_version': 'v1',
            },
        ).status_code
        == 302
    )
    name = f'delta-{item["delta_id"]}.zip' if delta else 'current_sqlite.zip'
    artifact = site.root / '2026-12-08' / name
    with patch('scripts.catalog_export.recovery.verify_patch') as verify:
        response = client.get(url)
    verify.assert_not_called()
    assert response.status_code == 200
    if 'internal_url' in settings.CATALOG_DOWNLOADS:
        assert response['X-Accel-Redirect'] == PREFIX + '2026-12-08/' + name
        assert not response.content
    else:
        assert 'X-Accel-Redirect' not in response
        assert int(response['Content-Length']) == item['size_bytes']
        body = b''.join(response.streaming_content)
        assert sha256(body).hexdigest() == item['sha256']
    assert response['Content-Type'] == 'application/zip'
    assert response['Cache-Control'] == 'private, no-store'
    assert str(site.root) not in str(response.headers)
    assert client.get(url).status_code == 429
    assert (
        client.post(
            '/download/', {'automation': 'revoke', 'terms_version': 'v1'}
        ).status_code
        == 302
    )
    assert client.get(url).json()['code'] == 'terms_required'
    settings.DOWNLOAD_DELTA = 0
    client.post(
        '/download/',
        {
            'automation': 'grant',
            'accept_automation': 'on',
            'terms_version': 'v1',
        },
    )
    artifact.write_bytes(b'x' * item['size_bytes'])
    events = Download.objects.count()
    assert client.get(url).status_code == 503
    assert Download.objects.count() == events


def test_invalid_storage(site, authenticated_client):
    """Never return a stale 304 for an invalid selection."""
    (site.root / '.sqlite-selection.json').write_text('{}')
    response = authenticated_client.get(META, HTTP_IF_NONE_MATCH='*')
    assert response.status_code == 503
    assert str(site.root) not in str(response.json())
