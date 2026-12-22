# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Test the isolated download backend without site data or credentials."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest

from apps.api_v2.tests.download_lab import make_lab
from apps.api_v2.utils.downloads import DownloadError
from apps.stats.tests.test_catalog_weekly import START, WEEK
from scripts.catalog_export.recovery import pin, select_week


def test_expiry_and_rollback(tmp_path):
    """Track representation changes without mutating the selected release."""
    lab = make_lab(tmp_path)
    record = lab.current()
    assert record['snapshot_at'] == '2026-12-08T04:00:00Z'
    assert record['changed_at'] == START + WEEK
    assert len(record['deltas']) == 1
    record['deltas'].clear()
    assert len(lab.current()['deltas']) == 1
    lab.now += 8 * WEEK
    assert lab.current()['deltas'] == []
    assert lab.current()['changed_at'] == lab.now
    lab.now += WEEK
    select_week(
        lab.root,
        pin(lab.root / '2026-12-01'),
        expected=2,
        now=lab.now,
        rollback=True,
    )
    assert lab.current()['changed_at'] == lab.now
    assert lab.current()['snapshot_at'] == '2026-12-01T04:00:00Z'


def test_recheck_consent_and_eligibility(tmp_path):
    """Only current terms and unexpired links authorize a transfer."""
    lab = make_lab(tmp_path)
    user = SimpleNamespace(pk=1)
    lab.accepted[user.pk] = lab.terms_version
    record = lab.current()
    key = record['release_id']
    link = record['deltas'][0]['delta_id']
    lab.terms_version += '-new'
    lab.now += WEEK
    lab.terms_changed_at = lab.now
    assert lab.current()['changed_at'] == lab.now
    with pytest.raises(DownloadError) as denied:
        lab.start(user, key)
    assert denied.value.code == 'terms_required'
    lab.accepted[user.pk] = lab.terms_version
    lab.now += 7 * WEEK
    with pytest.raises(DownloadError) as expired:
        lab.start(user, key, link)
    assert expired.value.code == 'delta_unavailable'
    with pytest.raises(DownloadError) as stale:
        lab.start(user, 'old')
    assert stale.value.code == 'release_changed'
    assert not lab.starts


def test_shared_cooldown(tmp_path, settings):
    """Only one competing full or delta transfer may start for an account."""
    settings.DOWNLOAD_DELTA = 2
    lab = make_lab(tmp_path)
    user = SimpleNamespace(pk=1)
    lab.accepted[user.pk] = lab.terms_version
    record = lab.current()
    link = record['deltas'][0]

    def download(artifact):
        try:
            stream, _ = lab.start(
                user, record['release_id'], artifact.get('delta_id')
            )
        except DownloadError as error:
            assert error.code == 'download_cooldown'
            return error.retry_after
        with stream:
            assert sha256(stream.read()).hexdigest() == artifact['sha256']
        return 0

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(download, [record, link])) == [0, 120]
    assert len(lab.starts) == 1
    lab.now += timedelta(seconds=119, milliseconds=900)
    assert download(record) == 1
    lab.now += timedelta(milliseconds=100)
    assert download(link) == 0
    assert len(lab.starts) == 2


def test_reject_changed_or_linked_zip(tmp_path):
    """Reject both a same-length substitution and an identical symlink."""
    lab = make_lab(tmp_path)
    user = SimpleNamespace(pk=1)
    lab.accepted[user.pk] = lab.terms_version
    record = lab.current()
    full = lab.root / record['snapshot'] / 'current_sqlite.zip'
    original = full.rename(full.with_suffix('.saved'))
    full.write_bytes(b'x' * record['size_bytes'])
    with pytest.raises(OSError):
        lab.start(user, record['release_id'])
    full.rename(full.with_suffix('.bad'))
    full.symlink_to(original)
    with pytest.raises(OSError):
        lab.start(user, record['release_id'])
    assert not lab.starts


def test_malformed_selection(tmp_path):
    """An unreadable release cannot be treated as an empty catalog."""
    lab = make_lab(tmp_path)
    (lab.root / '.sqlite-selection.json').write_text('null')
    with pytest.raises(OSError):
        lab.current()
