# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Local synthetic downloads only. No site files, accounts or live grants."""

from contextlib import ExitStack
from datetime import datetime, timedelta
from hashlib import file_digest
from math import ceil
from os import fstat
from pathlib import Path
from threading import Lock
from unittest.mock import patch

from django.conf import settings

from apps.api_v2.utils.downloads import DownloadError
from apps.stats.tests.test_catalog_weekly import START, WEEK, WeeklyFixture
from scripts.catalog_export.recovery import _read, _state, pin, select_week
from scripts.catalog_export.weekly import (
    _digest,
    _stamp,
    _time,
    _utc,
    eligible_deltas,
)
from scripts.sqlite_package import ARCHIVE


class DownloadLab:
    """In-process consent and accounting for private test bundles only."""

    def __init__(
        self, root: Path, *, now: datetime, observations: dict[str, datetime]
    ):
        """Keep source observations separate from simulated release times."""
        self.root = root
        self.now = now
        self.observations = observations
        self.terms_version = 'lab-v1'
        self.terms_changed_at = now
        self.accepted = {}
        self.starts = []
        self._lock = Lock()

    def current(self):
        """Read a single pinned selection, including any expiry transition."""
        try:
            now = _utc(self.now)
            state = _state(self.root)
            if not state or self.root.is_symlink():
                raise ValueError
            # Read the unfiltered chain for the last expiry time. Using
            # selected() and then re-reading state could mix two revisions.
            _, release = _read(self.root, state['current'])
            changed = max(
                _time(state['selected_at']), _utc(self.terms_changed_at)
            )
            observed = _utc(self.observations[release['snapshot']])
            if (
                changed > now
                or observed.date().isoformat() != release['snapshot']
                or observed > _time(release['published_at'])
                or not self.terms_version
                or not release['release_id']
                or not release['contract_version']
                or release['size_bytes'] <= 0
                or release['delta_version'] != 1
                or release['fingerprint_version'] != 1
            ):
                raise ValueError
            _digest(release['schema_sha256'])
            if state['rollback']:
                release['deltas'] = []
            eligible = eligible_deltas(release, now=now)
            for link in release['deltas']:
                expires = _time(link['expires_at'])
                if expires <= now:
                    changed = max(changed, expires)
            return {
                **release,
                'deltas': eligible,
                'changed_at': changed,
                'snapshot_at': _stamp(observed),
                'terms_version': self.terms_version,
            }
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            raise OSError('Unavailable lab catalog') from None

    def start(self, user, release_id, delta_id=None):
        """Authorize, check the exact file and record one start under lock."""
        with self._lock:
            record = self.current()
            if self.accepted.get(user.pk) != self.terms_version:
                raise DownloadError('terms_required')
            if release_id != record['release_id']:
                raise DownloadError('release_changed')

            day = record['snapshot']
            artifact = record
            name = ARCHIVE
            attachment = f'gcd-sqlite-{day}.zip'
            if delta_id is not None:
                for link in record['deltas']:
                    if link['delta_id'] == delta_id:
                        artifact = link
                        break
                else:
                    raise DownloadError('delta_unavailable')
                # eligible_deltas validated this storage ID, not the query.
                name = f'delta-{artifact["delta_id"]}.zip'
                attachment = f'gcd-sqlite-delta-{day}.zip'

            interval = timedelta(minutes=settings.DOWNLOAD_DELTA)
            for event in reversed(self.starts):
                if event['user_id'] == user.pk:
                    wait = event['timestamp'] + interval - self.now
                    if wait > timedelta():
                        raise DownloadError(
                            'download_cooldown',
                            retry_after=ceil(wait.total_seconds()),
                        )
                    break

            path = self.root / day / name
            with ExitStack() as stack:
                if path.is_symlink() or not path.is_file():
                    raise OSError('Unavailable lab file')
                stream = stack.enter_context(path.open('rb'))
                if (
                    fstat(stream.fileno()).st_size != artifact['size_bytes']
                    or file_digest(stream, 'sha256').hexdigest()
                    != artifact['sha256']
                ):
                    raise OSError('Incorrect lab file')
                stream.seek(0)
                self.starts.append(
                    {
                        'user_id': user.pk,
                        'format': 'sqlite',
                        'kind': 'full' if delta_id is None else 'delta',
                        'release_id': release_id,
                        'delta_id': delta_id,
                        'timestamp': self.now,
                        'terms_version': self.terms_version,
                    }
                )
                stack.pop_all()
                return stream, attachment


def make_lab(tmp_path):
    """Use the weekly fixture's SQLite writer, ZIPs, delta and selector."""
    fixture = WeeklyFixture()
    fixture.root = tmp_path
    observations = {}
    previous = None
    with patch('scripts.catalog_export.package.extract_sqlite', fixture.build):
        for number in range(2):
            folder = fixture.week(number, previous)
            observations[folder.name] = fixture.at
            select_week(tmp_path, pin(folder), expected=number, now=fixture.at)
            previous = folder
    return DownloadLab(tmp_path, now=START + WEEK, observations=observations)
