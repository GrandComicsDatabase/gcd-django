"""Series-and-issue search with issue numbers that contain a slash."""

from urllib.parse import unquote

import pytest

from django.urls import resolve, reverse

from apps.gcd.views import search


@pytest.mark.parametrize('kwargs', [
    {'series_name': 'Nathan Never', 'issue_nr': '1'},
    {'series_name': 'Nathan Never', 'issue_nr': '1', 'sort': 'alpha'},
    {'series_name': 'BUFFY THE VAMPIRE SLAYER: angel', 'issue_nr': '#1/2'},
    {'series_name': 'BUFFY THE VAMPIRE SLAYER: angel', 'issue_nr': '#1/2',
     'sort': 'alpha'},
    {'series_name': 'Fables / Fábulas', 'issue_nr': '3/4', 'sort': 'chrono'},
])
def test_series_and_issue_url_round_trip(kwargs):
    url = reverse('series_and_issue', kwargs=kwargs)

    match = resolve(unquote(url))
    assert match.func is search.series_and_issue
    assert match.kwargs == kwargs


def test_search_redirects_for_issue_number_with_slash(db, client):
    response = client.get('/search/', {
        'search_type': 'series_and_issue',
        'query': 'BUFFY THE VAMPIRE SLAYER: angel #1/2',
        'sort': 'alpha'})

    assert response.status_code == 302
    match = resolve(unquote(response['Location']))
    assert match.func is search.series_and_issue
    assert match.kwargs == {'series_name': 'BUFFY THE VAMPIRE SLAYER: angel',
                            'issue_nr': '1/2', 'sort': 'alpha'}
