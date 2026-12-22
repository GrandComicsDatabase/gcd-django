# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Read the operator's selected SQLite release, never build one on demand."""

from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, HttpResponse
from django.utils.http import content_disposition_header

from apps.api_v2.utils.downloads import DownloadError, download_config
from scripts.catalog_export.recovery import _read, _state, file_identity
from scripts.catalog_export.weekly import (
    _digest,
    _time,
    _utc,
    eligible_deltas,
)
from scripts.sqlite_package import ARCHIVE


def now():
    """Read the current UTC time for selection and expiry checks."""
    return datetime.now(UTC)


def current_release(root, instant, terms_version, terms_changed_at):
    """Read one pinned selection, including any expiry transition."""
    try:
        instant = _utc(instant)
        state = _state(root)
        if not state or root.is_symlink():
            raise ValueError
        _, record = _read(root, state['current'])
        changed = max(_time(state['selected_at']), _utc(terms_changed_at))
        if (
            changed > instant
            or not terms_version
            or not record['release_id']
            or not record['contract_version']
            or record['size_bytes'] <= 0
            or record['delta_version'] != 1
            or record['fingerprint_version'] != 1
        ):
            raise ValueError
        _digest(record['schema_sha256'])
        if state['rollback']:
            record['deltas'] = []
        eligible = eligible_deltas(record, now=instant)
        for link in record['deltas']:
            expires = _time(link['expires_at'])
            if expires <= instant:
                changed = max(changed, expires)
        return {
            **record,
            'deltas': eligible,
            'changed_at': changed,
            'terms_version': terms_version,
            'files': state['files'],
        }
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        raise OSError('Unavailable catalog') from None


def select_file(record, release_id, delta_id):
    """Derive a filename from the verified release, not the request."""
    if release_id != record['release_id']:
        raise DownloadError('release_changed')
    if delta_id is None:
        return ARCHIVE, f'gcd-sqlite-{record["snapshot"]}.zip'
    for link in record['deltas']:
        if link['delta_id'] == delta_id:
            name = f'delta-{link["delta_id"]}.zip'
            return name, f'gcd-sqlite-{name}'
    raise DownloadError('delta_unavailable')


class PrivateCatalog:
    """Hand off pinned ZIPs to a protected, same-origin internal location."""

    def __init__(self, config):
        """Bind the website and API to one deployment configuration."""
        self.config = config
        self.root = Path(config['root'])

    def current(self):
        """Refuse public roots, stale configuration and linked directories."""
        if (
            download_config() != self.config
            or self.root.resolve() != self.root
        ):
            raise OSError('Invalid private storage')
        for public in (settings.MEDIA_ROOT, settings.STATIC_ROOT):
            if public and self.root.is_relative_to(Path(public).resolve()):
                raise OSError('Public download storage')
        return current_release(
            self.root,
            now(),
            self.config['terms_version'],
            _time(self.config['terms_changed_at']),
        )

    def transfer(self, user, release_id, delta_id):
        """Check the selection under the same lock as the website start."""
        from apps.stats.download_access import authorize_transfer

        def prepare():
            record = self.current()
            name, attachment = select_file(record, release_id, delta_id)
            day = record['snapshot']
            path = self.root / day / name
            try:
                identity = record['files'][name]
                if file_identity(path) != identity:
                    raise ValueError
                if self.config.get('delivery') == 'wsgi':
                    stream = files.enter_context(path.open('rb'))
                    if file_identity(path, stream) != identity:
                        raise ValueError
                    response = FileResponse(
                        stream,
                        as_attachment=True,
                        filename=attachment,
                        content_type='application/zip',
                    )
                else:
                    response = HttpResponse(content_type='application/zip')
                    response['Content-Disposition'] = (
                        content_disposition_header(True, attachment)
                    )
                    response['X-Accel-Redirect'] = (
                        f'{self.config["internal_url"]}{day}/{name}'
                    )
            except (TypeError, KeyError, ValueError):
                raise DownloadError('unavailable') from None
            return response, {
                'release_id': release_id,
                'kind': 'delta' if delta_id else 'full',
                'delta_id': delta_id,
            }

        with ExitStack() as files:
            response = authorize_transfer(
                user, self.config['terms_version'], prepare
            )
            # Transfer ownership only once the start was recorded.
            files.pop_all()
            return response
