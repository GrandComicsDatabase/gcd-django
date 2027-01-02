# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for v2 detail URLs and cursors whose id is not a number."""

from base64 import b64encode
from urllib.parse import urlencode

import pytest
from django.urls import reverse

from apps.api_v2.urls_www import router
from apps.gcd.models import Award, StoryArc

pytestmark = pytest.mark.django_db

DETAIL_ROUTES = (
    'api-v2-award-detail',
    'api-v2-brand-group-detail',
    'api-v2-brand-detail',
    'api-v2-character-detail',
    'api-v2-creator-detail',
    'api-v2-feature-detail',
    'api-v2-group-detail',
    'api-v2-indicia-printer-detail',
    'api-v2-indicia-publisher-detail',
    'api-v2-issue-detail',
    'api-v2-publisher-detail',
    'api-v2-reprint-detail',
    'api-v2-series-bond-detail',
    'api-v2-series-detail',
    'api-v2-story-arc-detail',
    'api-v2-story-detail',
    'api-v2-universe-detail',
)


@pytest.mark.parametrize('route', DETAIL_ROUTES)
def test_detail_with_an_unparsable_id_is_not_found(api_client, route):
    """A detail URL whose id is not a number answers 404, not an error."""
    response = api_client.get(reverse(route, kwargs={'pk': 'abc'}))

    assert response.status_code == 404
    assert 'detail' in response.data


def test_award_recipients_without_an_award_id_are_not_found(api_client):
    """``/awards/recipients/`` is read as an Award id and answers 404."""
    url = reverse('api-v2-award-detail', kwargs={'pk': 'recipients'})

    response = api_client.get(url)

    assert url == '/api/v2/awards/recipients/'
    assert response.status_code == 404
    assert 'detail' in response.data


def test_award_recipients_of_an_unparsable_id_are_not_found(api_client):
    """The recipient action answers 404 for an Award id that is no number."""
    response = api_client.get(
        reverse('api-v2-award-recipients', kwargs={'pk': 'abc'}),
    )

    assert response.status_code == 404
    assert 'detail' in response.data


def _cursor(**tokens):
    """Return the text of a cursor with these tokens."""
    return b64encode(urlencode(tokens).encode('ascii')).decode('ascii')


def _assert_invalid_cursor(api_client, url, **tokens):
    """Check that a cursor with these tokens is refused with a 404."""
    api_client.raise_request_exception = False  # an error answers 500
    response = api_client.get(url, {'cursor': _cursor(**tokens)})

    assert response.status_code == 404
    assert response.data == {'detail': 'Invalid cursor'}


@pytest.mark.parametrize(
    'basename', [basename for _, _, basename in router.registry]
)
def test_every_list_refuses_a_cursor_without_an_id(api_client, basename):
    """Answer 404 on each list route when the position is not a number."""
    url = reverse(f'{basename}-list')

    _assert_invalid_cursor(api_client, url, p='abc')


def test_award_recipients_refuse_a_cursor_without_an_id(api_client):
    """Answer 404 on the recipients of an Award too."""
    award = Award.objects.create(name='Test Award')
    url = reverse('api-v2-award-recipients', kwargs={'pk': award.pk})

    _assert_invalid_cursor(api_client, url, p='abc')


def test_story_arc_issues_refuse_a_cursor_without_an_id(api_client, language):
    """Answer 404 on the issues of a story arc too."""
    arc = StoryArc.objects.create(
        name='Test Arc', sort_name='Test Arc', language=language
    )
    url = reverse('api-v2-story-arc-issues', kwargs={'pk': arc.pk})

    _assert_invalid_cursor(api_client, url, p='abc')


@pytest.mark.parametrize(
    'tokens',
    [
        {'p': '2026-01-01'},
        {'p': '1.5'},
        {'p': ''},
        {'p': '9' * 5000},  # more digits than Python reads as a number
        {'p': 'abc', 'r': '1'},  # a previous link
    ],
    ids=['date', 'decimal', 'empty', 'too-many-digits', 'reverse'],
)
def test_a_cursor_position_that_is_no_id(api_client, tokens):
    """Answer 404 for each kind of position that is not an id."""
    _assert_invalid_cursor(api_client, '/api/v2/issues/', **tokens)


def test_a_cursor_after_the_last_id(api_client, issue):
    """Serve an empty page for a number that no issue has reached."""
    response = api_client.get(
        '/api/v2/issues/', {'cursor': _cursor(p='9' * 30)}
    )

    assert response.status_code == 200
    assert response.data['results'] == []
