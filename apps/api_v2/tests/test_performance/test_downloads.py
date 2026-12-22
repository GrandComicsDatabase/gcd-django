# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Guard against querying live catalog rows or rebuilding on demand."""

from unittest.mock import patch

from apps.api_v2.tests.download_lab import make_lab
from apps.api_v2.tests.download_urls import lab_urlconf


def test_token_only_queries(
    tmp_path,
    settings,
    authenticated_client,
    authenticated_user,
    django_assert_num_queries,
):
    """Limit every call to the token and user lookup, including 304s."""
    lab = make_lab(tmp_path)
    lab.accepted[authenticated_user.pk] = lab.terms_version
    settings.MYCOMICS = False
    settings.ROOT_URLCONF = lab_urlconf(lab)
    get = authenticated_client.get
    with patch('scripts.catalog_export.weekly.stage_week') as stage:
        with django_assert_num_queries(1):
            info = get('/api/v2/downloads/')
        url = info.json()['results'][0]['metadata_url']
        with django_assert_num_queries(1):
            response = get(url)
        with django_assert_num_queries(1):
            assert (
                get(url, HTTP_IF_NONE_MATCH=response['ETag']).status_code
                == 304
            )
        with django_assert_num_queries(1):
            archive = get(response.json()['download_url'])
            assert archive.status_code == 200
            archive.close()
        stage.assert_not_called()
