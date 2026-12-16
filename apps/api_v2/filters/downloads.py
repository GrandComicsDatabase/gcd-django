# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Validate the opaque identifiers on a file request."""

from apps.api_v2.utils.downloads import DownloadError


def download_ids(params, *, delta):
    """Require one value per advertised key and no other parameters."""
    keys = {'release_id', 'delta_id'} if delta else {'release_id'}
    if params.keys() - keys:
        raise DownloadError('invalid_parameters')

    def single(key):
        values = params.getlist(key)
        if len(values) != 1 or not values[0].strip():
            raise DownloadError(f'invalid_{key}')
        return values[0]

    return single('release_id'), single('delta_id') if delta else None
