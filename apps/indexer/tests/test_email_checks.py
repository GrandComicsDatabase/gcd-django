"""Disposable email addresses: the local lists, and the UserCheck API."""

from unittest import mock

import pytest
import requests

from django.core.cache import cache
from django.core.exceptions import ValidationError

from apps.indexer import email_checks
from apps.indexer.forms import is_disposable, validate_not_disposable
from apps.indexer.forms import AccountForm


@pytest.fixture(autouse=True)
def local_settings(settings):
    settings.CACHES = {'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'test-email-checks'}}
    settings.BLOCKED_DOMAINS = ('gcd-blocked.example',)
    settings.ALLOWED_EMAIL_DOMAINS = ()
    settings.USERCHECK_API_KEY = ''
    settings.EMAIL_CONTACT = 'contact@comics.org'
    cache.clear()
    yield settings
    cache.clear()


@pytest.fixture
def api(local_settings):
    """The UserCheck API, with a key set. Answers 'not disposable' unless
    a test sets another response."""
    local_settings.USERCHECK_API_KEY = 'test-key'
    with mock.patch.object(email_checks.requests, 'get') as get:
        get.return_value = _response(200, {'disposable': False})
        yield get


def _response(status, body=None):
    response = mock.Mock(status_code=status, text=str(body))
    response.json.return_value = body
    return response


@pytest.mark.parametrize('email', [
    'someone@mailinator.com',          # from the package
    'someone@Mailinator.COM',
    'someone@inbox.mailinator.com',    # subdomain
    'someone@gcd-blocked.example',     # from BLOCKED_DOMAINS
])
def test_local_lists(email):
    assert is_disposable(email)


@pytest.mark.parametrize('email', [
    'someone@gmail.com',
    'someone@mailinator.com.example',  # only contains a blocked name
])
def test_ordinary_addresses(email):
    assert not is_disposable(email)


def test_allowed_domains_win(local_settings):
    local_settings.ALLOWED_EMAIL_DOMAINS = ('mailinator.com',)

    assert not is_disposable('someone@mailinator.com')


def test_without_an_api_key_usercheck_is_not_asked():
    with mock.patch.object(email_checks.requests, 'get') as get:
        assert not is_disposable('someone@new-throwaway.example')

    get.assert_not_called()


def test_usercheck_is_asked_about_the_domain_only(api):
    api.return_value = _response(200, {'disposable': True})

    assert is_disposable('Someone@New-Throwaway.example')

    api.assert_called_once()
    url = api.call_args.args[0]
    assert url == 'https://api.usercheck.com/domain/new-throwaway.example'
    assert 'someone' not in str(api.call_args).lower()
    assert api.call_args.kwargs['headers'] == {
        'Authorization': 'Bearer test-key'}


def test_usercheck_is_not_asked_about_listed_domains(api):
    assert is_disposable('someone@mailinator.com')

    api.assert_not_called()


def test_usercheck_answers_are_cached_per_domain(api):
    api.return_value = _response(200, {'disposable': True})

    assert is_disposable('one@new-throwaway.example')
    assert is_disposable('two@new-throwaway.example')
    api.return_value = _response(200, {'disposable': False})
    assert not is_disposable('three@another.example')
    assert not is_disposable('four@another.example')

    assert api.call_count == 2


@pytest.mark.parametrize('outcome', [
    _response(429, {'error': 'Too many requests'}),
    _response(400, {'error': 'The domain is invalid.'}),
    _response(200, {'unexpected': True}),
    requests.Timeout('timed out'),
    requests.ConnectionError('refused'),
])
def test_without_an_answer_the_address_is_accepted_and_not_cached(
        api, caplog, outcome):
    if isinstance(outcome, Exception):
        api.side_effect = outcome
    else:
        api.return_value = outcome

    assert not is_disposable('one@new-throwaway.example')
    assert not is_disposable('two@new-throwaway.example')

    assert api.call_count == 2
    assert 'UserCheck' in caplog.text


def test_the_validator_explains_the_refusal():
    with pytest.raises(ValidationError) as refusal:
        validate_not_disposable('someone@mailinator.com')

    assert refusal.value.code == 'disposable_email'
    assert 'contact@comics.org' in refusal.value.messages[0]


def test_the_account_forms_use_the_validator():
    assert (validate_not_disposable
            in AccountForm.base_fields['email'].validators)
