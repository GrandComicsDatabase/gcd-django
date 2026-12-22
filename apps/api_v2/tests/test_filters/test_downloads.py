# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Reject ambiguous or unexpected download parameters before file lookup."""

import pytest
from django.http import QueryDict

from apps.api_v2.filters.downloads import download_ids
from apps.api_v2.utils.downloads import DownloadError


@pytest.mark.parametrize(
    ('query', 'delta', 'code'),
    [
        ('', False, 'invalid_release_id'),
        ('release_id=', False, 'invalid_release_id'),
        ('release_id=x&release_id=x', False, 'invalid_release_id'),
        ('release_id=x&delta_id=y', False, 'invalid_parameters'),
        ('release_id=x&format=json', False, 'invalid_parameters'),
        ('release_id=x&accepted=1', False, 'invalid_parameters'),
        ('release_id=x', True, 'invalid_delta_id'),
        ('release_id=x&delta_id=%20', True, 'invalid_delta_id'),
        ('release_id=x&delta_id=y&delta_id=z', True, 'invalid_delta_id'),
    ],
)
def test_invalid_parameters(query, delta, code):
    """Never let a second value override the first."""
    with pytest.raises(DownloadError) as caught:
        download_ids(QueryDict(query), delta=delta)
    assert caught.value.code == code


def test_opaque_ids():
    """Treat identifiers as unmodified values, never filesystem paths."""
    assert download_ids(QueryDict('release_id=r1'), delta=False) == (
        'r1',
        None,
    )
    assert download_ids(
        QueryDict('delta_id=b%26c&release_id=a%2Bb'), delta=True
    ) == ('a+b', 'b&c')
