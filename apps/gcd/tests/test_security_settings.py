"""Security headers on every answer, secure cookies outside development."""

import runpy
import sys
import types
from unittest.mock import patch

import pytest
from django.urls import reverse

import settings as base_settings


def _read_settings(**local):
    """Run settings.py with the given settings_local values, or none."""
    if local:
        module = types.ModuleType('settings_local')
        module.__dict__.update(local)
    else:
        module = None
    with patch.dict(sys.modules, {'settings_local': module}):
        return runpy.run_path(base_settings.__file__)


@pytest.mark.django_db
@pytest.mark.parametrize('name', ['health', 'donate'])
def test_answers_carry_the_security_headers(client, name):
    """An answer says nosniff, its referrer rule and its opener rule,
    which lets the PayPal window of the donate page reach the page."""
    response = client.get(reverse(name))

    assert response.status_code == 200
    assert response.headers['X-Content-Type-Options'] == 'nosniff'
    assert response.headers['Referrer-Policy'] == 'same-origin'
    assert response.headers['Cross-Origin-Opener-Policy'] == (
        'same-origin-allow-popups')


def test_cookies_are_secure_when_debug_is_off():
    """With DEBUG off the session and CSRF cookies go only over https."""
    values = _read_settings(DEBUG=False)

    assert values['SESSION_COOKIE_SECURE'] is True
    assert values['CSRF_COOKIE_SECURE'] is True


def test_cookies_are_plain_when_debug_is_on():
    """Without settings_local DEBUG is on, so plain http keeps working."""
    values = _read_settings()

    assert values['DEBUG'] is True
    assert values['SESSION_COOKIE_SECURE'] is False
    assert values['CSRF_COOKIE_SECURE'] is False


def test_settings_local_value_wins():
    """A value set in settings_local is kept, whatever DEBUG is."""
    values = _read_settings(DEBUG=False, SESSION_COOKIE_SECURE=False,
                            CSRF_COOKIE_SECURE=False)

    assert values['SESSION_COOKIE_SECURE'] is False
    assert values['CSRF_COOKIE_SECURE'] is False


def test_development_site_keeps_plain_cookies(settings):
    """The development settings send both cookies over plain http."""
    assert settings.SESSION_COOKIE_SECURE is False
    assert settings.CSRF_COOKIE_SECURE is False
