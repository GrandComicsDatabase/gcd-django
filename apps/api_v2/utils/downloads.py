# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Bounded, client-facing errors for the private download contract."""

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
