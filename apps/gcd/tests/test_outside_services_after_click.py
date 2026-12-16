"""
The donate and calendar pages load PayPal and Google only after a click.

Issue #991: "PayPal on the donate page and the calendar load after that
choice." Each page first shows a link to itself with a parameter, and a
line saying that loading sends the visitor's IP address to PayPal or
Google; only with that parameter does the page load the outside
service, as it did before.
"""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.tests.test_static_pages_tailwind import CALENDAR

# The PayPal script that the donate page loads after the click.
PAYPAL_SDK = ('https://www.paypal.com/sdk/js?client-id=BAAIyvg6_JYPcTgvDi5Oc'
              '-GJKWU6b-ZJWo7kwzKCoa8-xKQAXZAdeETMKhQYM4fYUxSFgkY8PNfhE4DSmY'
              '&components=hosted-buttons&enable-funding=venmo&currency=USD')

# The two PayPal buttons of the donate page, by their hosted button id.
PAYPAL_BUTTONS = ('ZMVHGBSBKARA6', 'CM3LR4VW7GPN8')

# The link text on each page, before the click.
PAYPAL_LINK_TEXT = 'Show the PayPal Buttons'
CALENDAR_LINK_TEXT = 'Show the Calendar'


def _html(client, url):
    """The raw HTML of the page at url, which must answer 200."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _sources(html):
    """The src values of the tags of the raw HTML, as written."""
    return re.findall(r'\bsrc="([^"]*)"', html)


def _link(html, value, text):
    """
    The <a> tags of the HTML that link to ?show=value with the given
    text, whatever the order of their attributes and their white space.
    """
    pattern = (r'<a\b[^>]*\bhref="\?show=%s"[^>]*>\s*%s\s*</a>'
               % (re.escape(value), re.escape(text)))
    return re.findall(pattern, html)


def _assert_no_paypal(html):
    """Nothing in the HTML loads PayPal or draws its buttons."""
    assert not [src for src in _sources(html) if 'paypal.com' in src]
    assert 'paypal.HostedButtons' not in html


def _assert_no_google(html):
    """Nothing in the HTML loads the Google Calendar."""
    assert '<iframe' not in html
    assert not [src for src in _sources(html) if 'google.com' in src]


@pytest.mark.django_db
def test_donate_page_loads_nothing_from_paypal_before_the_click(client):
    """
    A visitor opening the donate page loads nothing from PayPal: no
    PayPal script and no PayPal buttons.
    """
    _assert_no_paypal(_html(client, '/donate/'))


@pytest.mark.django_db
def test_donate_page_offers_the_button_before_the_click(client):
    """
    A visitor opening the donate page sees the link "Show the PayPal
    Buttons" and a line telling that loading them sends the IP address.
    """
    html = _html(client, '/donate/')
    assert len(_link(html, 'paypal', PAYPAL_LINK_TEXT)) == 1
    assert 'IP address' in html


@pytest.mark.django_db
def test_calendar_page_loads_nothing_from_google_before_the_click(client):
    """
    A visitor opening the calendar page loads nothing from Google: no
    calendar frame.
    """
    _assert_no_google(_html(client, '/calendar/'))


@pytest.mark.django_db
def test_calendar_page_offers_the_button_before_the_click(client):
    """
    A visitor opening the calendar page sees the link "Show the
    Calendar" and a line telling that loading it sends the IP address.
    """
    html = _html(client, '/calendar/')
    assert len(_link(html, 'calendar', CALENDAR_LINK_TEXT)) == 1
    assert 'IP address' in html


@pytest.mark.django_db
def test_other_value_loads_nothing(client):
    """
    A visitor with the other page's value in the address loads nothing
    from outside: neither PayPal nor Google.
    """
    for url in ('/donate/?show=calendar', '/calendar/?show=paypal'):
        html = _html(client, url)
        _assert_no_paypal(html)
        _assert_no_google(html)


@pytest.mark.django_db
def test_donate_page_loads_paypal_after_the_click(client):
    """
    After the click the visitor sees the donate page as before: the
    PayPal script and its two buttons, and no longer the link.
    """
    html = _html(client, '/donate/?show=paypal')
    assert PAYPAL_SDK in _sources(html)
    for button in PAYPAL_BUTTONS:
        assert 'hostedButtonId: "%s"' % button in html
        assert 'render("#paypal-container-%s")' % button in html
    assert PAYPAL_LINK_TEXT not in html


@pytest.mark.django_db
def test_calendar_page_loads_the_calendar_after_the_click(client):
    """
    After the click the visitor sees the calendar page as before: the
    GCD's Google Calendar, and no longer the link.
    """
    html = _html(client, '/calendar/?show=calendar')
    assert CALENDAR in ' '.join(html.split())
    assert CALENDAR_LINK_TEXT not in html


@pytest.mark.django_db
@pytest.mark.parametrize('url, value', [('/donate/', 'paypal'),
                                        ('/calendar/', 'calendar')])
def test_the_click_adds_no_query(client, url, value):
    """
    The page after the click costs the database the same queries as the
    page before it: the click only changes what the page shows.
    """
    _html(client, url)
    with CaptureQueriesContext(connection) as before:
        _html(client, url)
    with CaptureQueriesContext(connection) as after:
        _html(client, '%s?show=%s' % (url, value))
    assert len(after.captured_queries) == len(before.captured_queries)
