# -*- coding: utf-8 -*-
"""
Tests that the error mail to the admins hides the passwords of a form.
"""

from datetime import date, timedelta
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.test import Client
from django.urls import reverse

from apps.indexer.forms import ProfileForm, RegistrationForm
from apps.indexer.models import Indexer
from apps.stddata.models import Country

pytestmark = pytest.mark.django_db

PASSWORD = 'Some-Secret-Word-1'
# What Django's error report shows in place of a hidden value.
STARS = '*' * 20


@pytest.fixture
def site_client(settings):
    """
    A client that gets the error page, as a visitor does, and admins to
    whom Django mails the error report.
    """
    settings.ADMINS = [('Some Admin', 'admin@example.com')]
    return Client(raise_request_exception=False)


@pytest.fixture
def member():
    """
    A user with an indexer profile and an account not yet confirmed.
    """
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    user = User.objects.create_user('a_member', email='member@example.com',
                                    password=PASSWORD)
    Indexer.objects.create(user=user, country=country,
                           registration_expires=date.today() + timedelta(1))
    return user


def assert_hidden(response, *fields):
    """
    The request failed, and its error report hides the given fields.
    """
    assert response.status_code == 500
    assert len(mail.outbox) == 1
    report = mail.outbox[0].body
    assert PASSWORD not in report
    for field in fields:
        assert "%s = '%s'" % (field, STARS) in report


def test_register_error_hides_the_passwords(site_client):
    """
    A failed sign-up mails the admins no password.
    """
    with mock.patch.object(RegistrationForm, 'is_valid',
                           side_effect=RuntimeError('forced error')):
        response = site_client.post(reverse('register'), {
          'email': 'new@example.com',
          'password': PASSWORD,
          'confirm_password': PASSWORD})

    assert_hidden(response, 'password', 'confirm_password')


def test_profile_error_hides_the_passwords(site_client, member):
    """
    A failed profile edit mails the admins no password.
    """
    site_client.force_login(member)
    with mock.patch.object(ProfileForm, 'is_valid',
                           side_effect=RuntimeError('forced error')):
        response = site_client.post(
          reverse('view_profile', kwargs={'user_id': member.id}), {
            'old_password': PASSWORD,
            'new_password': PASSWORD,
            'confirm_new_password': PASSWORD})

    assert_hidden(response, 'old_password', 'new_password',
                  'confirm_new_password')


def test_login_check_error_hides_the_password(site_client, member):
    """
    A failure in the checks before Django's own login view, here in
    the message for an account not yet confirmed, mails the admins no
    password.
    """
    with mock.patch('apps.indexer.views.render_error',
                    side_effect=RuntimeError('forced error')):
        response = site_client.post(reverse('login'), {
          'username': member.email,
          'password': PASSWORD})

    assert_hidden(response, 'password')
