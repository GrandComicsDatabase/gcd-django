# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Bounded, client-facing errors for the private download contract."""

import re
from datetime import datetime
from pathlib import Path

from django.conf import settings

ERRORS = {
    'invalid_parameters': (400, 'Use only the advertised parameters.'),
    'invalid_release_id': (400, 'Supply release_id exactly once.'),
    'invalid_delta_id': (400, 'Supply delta_id exactly once.'),
    'terms_required': (403, 'Review and accept the current download terms.'),
    'unknown_format': (404, 'This format is not available.'),
    'release_changed': (409, 'Refresh metadata for the current release.'),
    'delta_unavailable': (409, 'Refresh metadata for available updates.'),
    'download_cooldown': (429, 'Wait before starting another download.'),
    'unavailable': (503, 'The download catalog is temporarily unavailable.'),
}


class DownloadError(Exception):
    """Report an expected refusal without disclosing backend details."""

    def __init__(self, code, *, retry_after=None):
        """Use a fixed status and message, never the raw request values."""
        self.code = code
        self.status, self.detail = ERRORS[code]
        self.retry_after = retry_after
        super().__init__(self.detail)


def download_config():
    """Require a private root, explicit delivery mode and dated www terms."""
    config = getattr(settings, 'CATALOG_DOWNLOADS', None)
    if (
        not isinstance(config, dict)
        or settings.MYCOMICS
        or settings.NO_OI
        or settings.READ_ONLY
        or settings.SITE_DOWN
    ):
        return None
    try:
        root = Path(config['root'])
        if 'internal_url' in config:
            if 'delivery' in config or not re.fullmatch(
                r'/[a-zA-Z0-9_-]+/', config['internal_url']
            ):
                return None
        elif config.get('delivery') != 'wsgi':
            return None
        version = config['terms_version']
        changed = datetime.fromisoformat(config['terms_changed_at'])
        if (
            root.is_absolute()
            and root.parent != root
            and '..' not in root.parts
            and re.fullmatch(r'[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,63}', version)
            and changed.utcoffset() is not None
        ):
            return config
    except (KeyError, TypeError, ValueError):
        pass
    return None
