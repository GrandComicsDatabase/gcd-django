# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""The error report of the v2 token route hides the password."""

from unittest import mock

import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse

PASSWORD = 'Some-Secret-Word-1'
# What Django's error report shows in place of a hidden value.
STARS = '*' * 20


@pytest.mark.django_db
def test_token_error_report_hides_the_password(settings):
    """A failed token request mails the admins no password."""
    settings.ADMINS = [('Some Admin', 'admin@example.com')]
    client = Client(raise_request_exception=False)

    with mock.patch(
        'rest_framework.authtoken.serializers.authenticate',
        side_effect=RuntimeError('forced error'),
    ):
        response = client.post(
            reverse('api-v2-auth-token'),
            {'username': 'some_user', 'password': PASSWORD},
        )

    assert response.status_code == 500
    assert len(mail.outbox) == 1
    report = mail.outbox[0].body
    assert PASSWORD not in report
    assert f"password = '{STARS}'" in report
