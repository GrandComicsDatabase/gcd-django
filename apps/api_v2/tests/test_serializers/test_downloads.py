# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Only the client-facing allowlist may cross the release boundary."""

from urllib.parse import parse_qs, urlsplit

from apps.api_v2.serializers.downloads import SQLiteReleaseSerializer
from apps.api_v2.tests.download_lab import make_lab


def test_public_release(tmp_path):
    """Never disclose job data, local paths or earlier release internals."""
    lab = make_lab(tmp_path)
    raw = lab.current()
    raw['private_path'] = '/not-public'
    raw['deltas'][0]['unexpected'] = 'never'
    data = SQLiteReleaseSerializer(raw).data
    assert set(data) == {
        'format',
        'release_id',
        'contract_version',
        'snapshot_at',
        'published_at',
        'schema_sha256',
        'content_sha256',
        'fingerprint_version',
        'size_bytes',
        'sha256',
        'member',
        'terms',
        'download_url',
        'delta_version',
        'retention_weeks',
        'deltas',
    }
    assert data['format'] == 'sqlite'
    assert data['retention_weeks'] == 8
    assert data['member'] == raw['snapshot'] + '.db'
    assert data['snapshot_at'] == raw['snapshot_at']
    assert data['terms'] == {'version': lab.terms_version, 'url': '/download/'}
    (delta,) = data['deltas']
    assert set(delta) == {
        'delta_id',
        'from_release_id',
        'to_release_id',
        'base_content_sha256',
        'target_content_sha256',
        'published_at',
        'expires_at',
        'size_bytes',
        'sha256',
        'download_url',
    }
    assert 'never' not in str(data)


def test_current_release_in_delta_url(tmp_path):
    """Use the enclosing release rather than an intermediate target."""
    raw = make_lab(tmp_path).current()
    raw['release_id'] = 'new+release'
    raw['deltas'][0]['delta_id'] = 'a&b'
    data = SQLiteReleaseSerializer(raw).data
    url = urlsplit(data['deltas'][0]['download_url'])
    assert not url.netloc
    assert url.path == '/api/v2/downloads/sqlite/delta/'
    assert parse_qs(url.query) == {
        'release_id': ['new+release'],
        'delta_id': ['a&b'],
    }
