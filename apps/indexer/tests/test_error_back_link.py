"""The error page has a button back to the page the user came from."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.urls import reverse

from apps.indexer.models import Error

GO_BACK = '>Go Back</a>'


def _error_page(client, **headers):
    """The error page as render_error leaves it, after its redirect."""
    Error.objects.create(error_key='somekey', error_text='Some error.',
                         is_safe=False)
    return client.get(reverse('error') + '?error_key=somekey',
                      **headers).content.decode()


def _back_link(content):
    """The address of the Go Back button of the page."""
    assert GO_BACK in content
    end = content.index(GO_BACK)
    start = content.rindex('href="', 0, end) + len('href="')
    return content[start:content.index('"', start)]


@pytest.mark.django_db
def test_error_page_goes_back_to_the_page_before(client):
    """A redirect keeps the referrer: the page that led to the error."""
    content = _error_page(client, HTTP_REFERER='http://testserver/issue/1/')

    assert 'Some error.' in content
    assert _back_link(content) == 'http://testserver/issue/1/'


@pytest.mark.django_db
@pytest.mark.parametrize('referer', [
    'https://elsewhere.example/issue/1/', '//elsewhere.example/issue/1/',
    'javascript:alert(1)'])
def test_error_page_never_goes_back_to_another_site(client, referer):
    """A referrer of another site or scheme gives the home page."""
    content = _error_page(client, HTTP_REFERER=referer)

    assert _back_link(content) == reverse('home')
    assert 'elsewhere.example' not in content


@pytest.mark.django_db
def test_error_page_without_referer_goes_home(client):
    """Without a referrer and without a back_url: the home page."""
    content = _error_page(client)

    assert _back_link(content) == reverse('home')


@pytest.mark.django_db
def test_error_page_never_goes_to_another_site_from_the_view(rf):
    """
    A back_url of another site from the view gives the home page too.

    The view's back_url is checked like the referrer, so the button never
    opens a page of another site.
    """
    request = rf.get(reverse('error'))
    request.user = AnonymousUser()
    content = render_to_string(
      'indexer/error.html',
      {'error_text': 'Some error.',
       'back_url': 'https://elsewhere.example/x/'}, request=request)

    assert _back_link(content) == reverse('home')
    assert 'elsewhere.example' not in content
