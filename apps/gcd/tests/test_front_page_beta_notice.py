"""The link to the real site in the notice of the BETA site."""

import pytest

REAL_SITE_LINK = '>real site.</a>'


def real_site_href(response):
    """Return the address of the link to the real site in the notice."""
    html = response.content.decode()
    assert 'This is the BETA site.' in html
    end = html.index(REAL_SITE_LINK)
    start = html.rindex('href="', 0, end) + len('href="')
    return html[start:html.index('"', start)]


@pytest.mark.django_db
def test_notice_links_home_without_a_language_on_the_plain_page(
        client, settings):
    """The plain front page has no language: the link has no ?lang=."""
    settings.BETA = True

    response = client.get('/')

    assert response.status_code == 200
    assert real_site_href(response) == '/'


@pytest.mark.django_db
def test_notice_links_home_with_the_language_of_the_page(client, settings):
    """The front page of a language keeps that language in the link."""
    settings.BETA = True

    response = client.get('/', {'lang': 'de'})

    assert response.status_code == 200
    assert real_site_href(response) == '/?lang=de'
