# -*- coding: utf-8 -*-
"""Tests of the login and the session of an account, by the way it logs in."""

import pytest
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core.cache import cache
from django.urls import reverse
from rest_framework.authtoken.models import Token

from apps.indexer.models import Indexer
from apps.stddata.models import Country

pytestmark = pytest.mark.django_db

# The login with the e-mail address, then the one with the username.
BACKENDS = ['apps.indexer.backends.EmailBackend',
            'django.contrib.auth.backends.ModelBackend']
LOGIN_NAMES = ['member@example.com', 'a_member']
PASSWORD = 'member password'


@pytest.fixture
def member():
    """
    A user with an indexer profile.
    """
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    user = User.objects.create_user('a_member', email='member@example.com',
                                    password=PASSWORD)
    Indexer.objects.create(user=user, country=country)
    return user


def _profile(client, user):
    """
    Open the profile page of the user, which asks for a login.
    """
    return client.get(reverse('view_profile', kwargs={'user_id': user.id}))


@pytest.mark.parametrize('backend', BACKENDS)
def test_active_member_stays_logged_in(client, member, backend):
    client.force_login(member, backend=backend)

    response = _profile(client, member)

    assert response.status_code == 200


@pytest.mark.parametrize('backend', BACKENDS)
def test_deactivated_member_is_logged_out(client, member, backend):
    client.force_login(member, backend=backend)
    member.is_active = False
    member.save()

    response = _profile(client, member)

    assert response.status_code == 302
    assert response.url == reverse('login')


def _deactivate(user):
    """
    Untick "Active" on the user, as an administrator does in the admin.
    """
    user.is_active = False
    user.save()


def _token(client, login_name):
    """
    Ask the API for a token with the login name and the password.
    """
    # The throttle of the API counts in the cache: start from zero.
    cache.clear()
    return client.post(reverse('api-v2-auth-token'),
                       {'username': login_name, 'password': PASSWORD})


@pytest.mark.parametrize('login_name', LOGIN_NAMES)
def test_active_member_can_log_in(member, login_name):
    """An active account logs in with either login name."""
    assert authenticate(None, username=login_name,
                        password=PASSWORD) == member


@pytest.mark.parametrize('login_name', LOGIN_NAMES)
def test_deactivated_member_cannot_log_in(member, login_name):
    """A deactivated account gets no user from either login name."""
    _deactivate(member)

    assert authenticate(None, username=login_name,
                        password=PASSWORD) is None


@pytest.mark.parametrize('login_name', LOGIN_NAMES)
def test_login_page_refuses_deactivated_member(client, member, login_name):
    """The login page refuses a deactivated account."""
    _deactivate(member)

    response = client.post(reverse('login'),
                           {'username': login_name, 'password': PASSWORD})

    assert response.status_code == 200
    assert '_auth_user_id' not in client.session
    assert b"Your username and password didn't match." in response.content


@pytest.mark.parametrize('login_name', LOGIN_NAMES)
def test_admin_login_refuses_deactivated_staff(client, member, login_name):
    """The admin login answers as for a wrong password."""
    member.is_staff = True
    _deactivate(member)

    response = client.post(reverse('admin:login'),
                           {'username': login_name, 'password': PASSWORD})

    assert '_auth_user_id' not in client.session
    assert b'This account is inactive.' not in response.content
    assert b'Please enter the correct username and password for a staff' \
        b' account.' in response.content


@pytest.mark.parametrize('login_name', LOGIN_NAMES)
def test_active_member_gets_token(client, member, login_name):
    """An active account gets a token from the API."""
    response = _token(client, login_name)

    assert response.status_code == 200
    assert response.json()['token'] == Token.objects.get(user=member).key


@pytest.mark.parametrize('login_name', LOGIN_NAMES)
def test_deactivated_member_gets_no_token(client, member, login_name):
    """A deactivated account gets no token from the API."""
    _deactivate(member)

    response = _token(client, login_name)

    assert response.status_code == 400
    assert not Token.objects.filter(user=member).exists()
