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
from django.http import FileResponse

from apps.api_v2.utils.catalog import current_release, select_file
from apps.api_v2.utils.downloads import DownloadError
from apps.stats.tests.test_catalog_weekly import WeeklyFixture
from scripts.catalog_export.recovery import pin, select_week


class DownloadLab:
    """In-process consent and accounting for private test bundles only."""

    def __init__(self, root: Path, *, now: datetime):
        """Control the lab clock without overriding stored timestamps."""
        self.root = root
        self.now = now
        self.terms_version = 'lab-v1'
        self.terms_changed_at = now
        self.accepted = {}
        self.starts = []
        self._lock = Lock()

    def current(self):
        """Use the same metadata as the opt-in delivery service."""
        return current_release(
            self.root, self.now, self.terms_version, self.terms_changed_at
        )

    def transfer(self, user, release_id, delta_id):
        """Serve fixture bytes in-process in place of the internal server."""
        stream, filename = self.start(user, release_id, delta_id)
        return FileResponse(
            stream,
            as_attachment=True,
            filename=filename,
            content_type='application/zip',
        )

    def start(self, user, release_id, delta_id=None):
        """Authorize, check the exact file and record one start under lock."""
        with self._lock:
            record = self.current()
            if self.accepted.get(user.pk) != self.terms_version:
                raise DownloadError('terms_required')
            name, attachment = select_file(record, release_id, delta_id)
            day = record['snapshot']
            artifact = record
            if delta_id is not None:
                artifact = next(
                    link
                    for link in record['deltas']
                    if link['delta_id'] == delta_id
                )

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


def make_lab(tmp_path, *, weeks=1):
    """Build a baseline and the requested number of weekly updates."""
    fixture = WeeklyFixture()
    fixture.root = tmp_path
    previous = None
    with patch('scripts.catalog_export.package.extract_sqlite', fixture.build):
        for number in range(weeks + 1):
            folder = fixture.week(number, previous)
            select_week(tmp_path, pin(folder), expected=number, now=fixture.at)
            previous = folder
    return DownloadLab(tmp_path, now=fixture.at)
