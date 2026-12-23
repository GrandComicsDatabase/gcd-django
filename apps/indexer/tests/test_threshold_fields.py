"""
The Variant threshold and Reprint threshold fields of the registration
form and of the profile form.  An empty field shows the form error of a
required field, not an error page; a typed number is stored; and the
registration form starts the two fields at the values that the issue page
uses for a member who never set them (6 for variants, 5 for reprints).
"""
import re

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django_recaptcha.fields import ReCaptchaField

from apps.indexer.models import Indexer
from apps.stddata.models import Country

pytestmark = pytest.mark.django_db

THRESHOLDS = ['variant_threshold', 'reprint_threshold']
EACH_THRESHOLD = pytest.mark.parametrize('field', THRESHOLDS)
REQUIRED = ['This field is required.']
# The values that the issue page takes for a member with no value of their
# own: templates/gcd/details/tw_issue.html (variant_threshold|default:6)
# and tw_single_story.html (reprint_threshold|default:5), the same as the
# model defaults.
ISSUE_PAGE_THRESHOLDS = {'variant_threshold': '6', 'reprint_threshold': '5'}


@pytest.fixture
def captcha_passes(monkeypatch):
    """The reCAPTCHA check of the registration form lets the test in."""
    monkeypatch.setattr(ReCaptchaField, 'validate', lambda field, value: None)


@pytest.fixture
def web():
    """A browser that gets an error page as the answer, not an exception."""
    return Client(raise_request_exception=False)


def _country():
    """The test country, for the forms and the members."""
    return Country.objects.get_or_create(code='XZZ', name='Test Country')[0]


def _registration(**changes):
    """A filled registration form, with the changes."""
    data = {'email': 'threshold@example.com', 'password': 'a password',
            'confirm_password': 'a password', 'first_name': 'New',
            'last_name': 'Member', 'country': _country().id,
            'seen_privacy_policy': 'on', 'issue_detail': '1',
            'captcha': 'passed', 'variant_threshold': '4',
            'reprint_threshold': '3'}
    data.update(changes)
    return data


def _member():
    """A logged-in member with the stored thresholds 7 and 8."""
    user = User.objects.create_user(
      'thresholds', email='thresholds@example.com',
      password='some password', first_name='Some', last_name='Member')
    Indexer.objects.create(user=user, country=_country(),
                           variant_threshold=7, reprint_threshold=8)
    return user


def _profile(user, **changes):
    """A filled profile form of the member, with the changes."""
    data = {'email': user.email, 'first_name': user.first_name,
            'last_name': user.last_name, 'country': _country().id,
            'seen_privacy_policy': 'on', 'issue_detail': '1',
            'cache_size': '3', 'variant_threshold': '7',
            'reprint_threshold': '8', 'items_per_page': '-1'}
    data.update(changes)
    return data


def _input_value(page, name):
    """The value of the input field with that name on the page."""
    field = re.search(r'<input[^>]*name="%s"[^>]*>' % name, page).group(0)
    return re.search(r'value="([^"]*)"', field).group(1)


@EACH_THRESHOLD
def test_register_empty_threshold_shows_the_form_error(web, captcha_passes,
                                                       field):
    """
    An empty threshold shows the registration form again with the error of
    a required field, and makes no account.
    """
    response = web.post(reverse('register'), _registration(**{field: ''}))

    assert response.status_code == 200
    assert response.context['form'].errors[field] == REQUIRED
    assert not User.objects.filter(email='threshold@example.com').exists()


@EACH_THRESHOLD
def test_profile_empty_threshold_shows_the_form_error(web, field):
    """
    An empty threshold shows the profile form again with the error of a
    required field, and keeps the stored values.
    """
    user = _member()
    web.force_login(user)

    response = web.post(
      reverse('view_profile', kwargs={'user_id': user.id}),
      _profile(user, **{field: ''}))

    assert response.status_code == 200
    assert response.context['form'].errors[field] == REQUIRED
    user.indexer.refresh_from_db()
    assert (user.indexer.variant_threshold,
            user.indexer.reprint_threshold) == (7, 8)


def test_register_saves_the_typed_thresholds(web, captcha_passes):
    """The thresholds typed on the registration form are stored."""
    response = web.post(reverse('register'),
                        _registration(variant_threshold='2',
                                      reprint_threshold='9'))

    assert response.status_code == 302
    assert response.url == reverse('confirm_instructions')
    indexer = Indexer.objects.get(user__email='threshold@example.com')
    assert (indexer.variant_threshold, indexer.reprint_threshold) == (2, 9)


def test_profile_saves_the_typed_thresholds(web):
    """The thresholds typed on the profile form are stored."""
    user = _member()
    web.force_login(user)

    response = web.post(
      reverse('view_profile', kwargs={'user_id': user.id}),
      _profile(user, variant_threshold='2', reprint_threshold='9'))

    assert response.status_code == 302
    assert response.url == reverse('view_profile',
                                   kwargs={'user_id': user.id})
    user.indexer.refresh_from_db()
    assert (user.indexer.variant_threshold,
            user.indexer.reprint_threshold) == (2, 9)


def test_register_page_starts_thresholds_as_the_issue_page(web):
    """
    The registration form starts each threshold at the value that the issue
    page uses for a member who never set it.
    """
    page = web.get(reverse('register')).content.decode()

    assert {name: _input_value(page, name)
            for name in THRESHOLDS} == ISSUE_PAGE_THRESHOLDS
