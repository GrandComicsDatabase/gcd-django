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
def test_notice_links_to_the_real_site_on_the_plain_page(client, settings):
    """
    The link leaves the BETA site for the address that the banner at the
    top of each BETA page names.  The plain front page has no language:
    the link has no ?lang=.
    """
    settings.BETA = True

    response = client.get('/')

    assert response.status_code == 200
    assert '<a href="https://www.comics.org/">GCD site</a>' in \
        response.content.decode()
    assert real_site_href(response) == 'https://www.comics.org/'


@pytest.mark.django_db
@pytest.mark.parametrize('code', ('en', 'de', 'it', 'nl', 'pt', 'sv'))
def test_notice_links_to_the_real_site_in_the_language_of_the_page(
        code, client, settings):
    """The front page of a language keeps that language in the link."""
    settings.BETA = True

    response = client.get('/', {'lang': code})

    assert response.status_code == 200
    assert real_site_href(response) == \
        'https://www.comics.org/?lang=' + code


@pytest.mark.django_db
def test_notice_links_to_the_plain_real_site_for_an_unknown_language(
        client, settings):
    """
    A ?lang= code that is no language of the GCD gives a front page
    without a language: the link is the plain address of the real site
    and never repeats the value of the request.
    """
    settings.BETA = True

    response = client.get('/', {'lang': 'xx'})

    assert response.status_code == 200
    assert real_site_href(response) == 'https://www.comics.org/'


@pytest.mark.django_db
def test_front_page_of_the_real_site_has_no_notice(client, settings):
    """Only the BETA site shows the notice."""
    settings.BETA = False

    response = client.get('/')

    assert response.status_code == 200
    assert 'This is the BETA site.' not in response.content.decode()
