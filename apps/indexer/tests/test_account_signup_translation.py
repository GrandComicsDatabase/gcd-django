"""
The pages of the way into an account (log in, registration, confirmation,
welcome), the contact page, the error page and the notices of the
middleware show their texts in the language of the page when the message
file translates them, and in English otherwise.  Six languages with
different plural rules stand for all of them.
"""
import html
from datetime import date, timedelta

import polib
import pytest
from django.contrib.auth.models import User
from django.db import OperationalError
from django.urls import path, reverse
from django.utils import translation

from apps.indexer import forms
from apps.indexer.models import Indexer
from apps.stddata.models import Country, Language
from urls import urlpatterns as site_patterns

pytestmark = pytest.mark.django_db

# The languages of the test message files, each with the number of its
# plural forms and its rule: French counts 0 as one, Serbian has three
# forms, Japanese has one.
PLURALS = {
  'it': (2, '(n != 1)'),
  'de': (2, '(n != 1)'),
  'es': (2, '(n != 1)'),
  'fr': (2, '(n > 1)'),
  'sr': (3, '(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && '
            '(n%100<10 || n%100>=20) ? 1 : 2)'),
  'ja': (1, '0'),
}
# Every test reads its pages in each of these languages and in English.
EACH_LANGUAGE = pytest.mark.parametrize('lang', [*PLURALS, 'en'])
# A number with the plural form that its language takes for it; in
# English 0 stands for the singular text and 1 for the plural one.
EACH_NUMBER = pytest.mark.parametrize('lang, number, form', [
  ('en', 1, 0), ('en', 2, 1), ('it', 1, 0), ('it', 0, 1), ('de', 1, 0),
  ('de', 5, 1), ('es', 1, 0), ('es', 2, 1), ('fr', 0, 0), ('fr', 1, 0),
  ('fr', 2, 1), ('sr', 1, 0), ('sr', 2, 1), ('sr', 4, 1), ('sr', 5, 2),
  ('sr', 21, 0), ('ja', 1, 0), ('ja', 5, 0)])
# What stands around a text on the page, by the kind of the text.
LINK = '>%s</a>'
BUTTON = 'value="%s"'
OPTION = '>%s</option>'
TITLE = '<title> GCD :: %s </title>'
MSGIDS = set()
COUNTED = set()


def _texts(*msgids):
    """Keeps the msgids for the test message files and gives them back."""
    MSGIDS.update(msgids)
    return msgids


def _counted(singular, plural):
    """Keeps a text with its plural for the test message files."""
    COUNTED.add((singular, plural))
    return singular, plural


LOGIN_LINKS = _texts('Forgot Password?', 'Sign Up for a New Account')
USERNAME, LOG_IN, LOGIN_FAILED = _texts(
  'Username or email address', 'Log In',
  "Your username and password didn't match. Please try again.")
NOT_CONFIRMED, = _texts(
  'The account with email "%(email)s" has not yet been confirmed. You '
  'should receive an email that gives you a URL to visit to confirm your '
  'account.  After you have visited that URL you will be able to log in '
  'and use your account.  Please <a href="mailto:%(contact)s">contact '
  'us</a> if you do not receive the email within a few hours.')
REGISTRATION = _texts(
  'Please note that all of our content and search features are available '
  'without logging in.',
  'Signing up for one of our '
  '<a href="https://docs.comics.org/wiki/Email_Lists_FAQ">mailing '
  'lists</a> does not require an account either.',
  'You only need an account if you want to edit or add information, or if '
  'you want to manage your collection with my.comics.org.',
  'You might need to also check your spam folder.',
  'Number up to which reprints are shown unfolded on the issue page.')
REGISTRATION_LABELS = _texts(
  'Email', 'Password', 'Confirm password', 'First name', 'Last name',
  'Country', 'Languages', 'Interests', 'Privacy policy',
  'Opt in for emails', 'Displayed content for issues',
  'Where did you hear about us', 'All approval emails',
  'Collapse issue compare view', 'Variant threshold', 'Reprint threshold',
  'Items per page')
REGISTRATION_OPTIONS = _texts(
  '--- Please Select a Country ---', 'core view', 'editorial content',
  'all content (including ads)')
REGISTRATION_TITLE, REGISTER, EMAIL_HELP, PRIVACY_HELP = _texts(
  'Registration', 'Register',
  'Your email address is your login name.  It will not be publicly '
  'displayed on the site.  Please see our '
  '<a target="_blank" href="%(url)s">Privacy Policy</a> for more '
  'information.',
  'Please confirm that you have seen and agree with our '
  '<a target="_blank" href="%(url)s">Privacy Policy</a>.')
PLEASE, LOG_OUT, BEFORE_REGISTERING = _texts(
  'Please', 'Log Out', 'before registering a new account.')
NO_NAME, IN_USE, DISPOSABLE, NO_MATCH = _texts(
  'Please fill in either family name or given name, or both. You may use '
  'an alias if you do not wish your real name to appear on the site.',
  'An account with email address "%(email)s" as its login name is already '
  'in use.',
  'You may not use a disposable email address service. E-mail addresses '
  'are strictly confidential and are only used to contact you when '
  'questions arise about your submissions to the database. Please contact '
  '%(contact)s if you believe this message is in error.',
  'Password and confirm password do not match.')
CONFIRMATION_TITLE, = _texts('New Account Confirmation')
CONFIRMATION = _texts(
  'Thank you for creating a GCD Account!',
  'You might need to check your spam folder.',
  'If you have other setups to prevent unsolicited email please make sure '
  'that our automatic email is not stuck there.')
RESENT = _texts(
  'Thank you for interest in a GCD Account!',
  'You already registered an account with this email address, but did not '
  'confirm it so far.')
WELCOME = _texts(
  'You may also ask questions in the Comments sections of any submissions '
  'you make.',
  'You can also edit your profile from that page.')
WELCOME_TO, REGARDS, PROFILE_LINK = _texts(
  'Welcome to the %(site_name)s!',
  'Best regards, <br>the %(site_name)s team',
  'You can see your current maximum allowed changes on your '
  '<a class="font-bold" href="%(profile_url)s">profile page</a>.')
PASSWORD_LENGTH = _counted(
  'New password must be between %(min)d and %(max)d character long.',
  'New password must be between %(min)d and %(max)d characters long.')
SUBMIT, = _texts('Submit')
CONTACT = _texts(
  'Frequently Asked Questions', 'Comic buying and selling:',
  'Advertising on the Grand Comics Database TM website:',
  'Due to policies with the United States Internal Revenue Service, we are '
  'NO LONGER accepting any advertising on our website.',
  'Posting blog articles on the Grand Comics Database TM website:',
  'Data use policies and technical questions:',
  'More information can be found in our <a href="https://github.com/'
  'GrandComicsDatabase/gcd-django/wiki/FAQ">extended FAQ</a>.',
  'Cloudfare messages when visiting our site:',
  'To send an e-mail to us, please enter your name, email, and message and '
  'press submit.')
CONTACT_RECEIVED, = _texts(
  'We received your message and will get back to you.')
ERROR_TITLE, ERROR_HEADING, UNKNOWN_ERROR, GO_BACK = _texts(
  'Error', 'Sorry, an error occurred.', 'Unknown error.', 'Go Back')
NOT_LOGGED_IN, INVALID_URL, CONFIRMED_BEFORE = _texts(
  'Cannot logout because you are not logged in.',
  'Invalid confirmation URL.  Please make certain that you copied the URL '
  'from the email correctly.',
  'You have already successfully confirmed your account.  Please use the '
  'login button in the bar at the top of the screen to log in to your '
  'account.')
EXPIRED_KEY = _counted(
  'If it has been more than %(days)d day, the confirmation code has '
  'expired and the account may have been deleted due to lack of '
  'confirmation.',
  'If it has been more than %(days)d days, the confirmation code has '
  'expired and the account may have been deleted due to lack of '
  'confirmation.')
LOCK_CONFLICT, READ_ONLY = _texts(
  'An error occurred when processing the request. Please check and try '
  'again.',
  'Online editing is currently turned off, no user can login. We are '
  "working on the site. More information on the <a href='/'>main page</a>.")


def _failing_view(request):
    """Fails as a view does when the database gives up on a lock wait."""
    raise OperationalError(1205, 'from the test')


urlpatterns = [path('failing/', _failing_view)] + site_patterns


def _translated(text, lang, form=None):
    """
    The test translation of a text in the message file of the language,
    or the one of a plural form of a text with a number.
    """
    if form is None:
        return '[%s] %s' % (lang, text)
    return '[%s %d] %s' % (lang, form, text)


def _shown(text, lang, **values):
    """The text as a page in that language shows it, on one line."""
    if lang != 'en':
        text = _translated(text, lang)
    if values:
        text = text % values
    return ' '.join(text.split())


def _shown_for(texts, lang, form, **values):
    """A text with a number in that form of the language, on one line."""
    singular, plural = texts
    if lang == 'en':
        text = plural if form else singular
    else:
        text = _translated(plural, lang, form)
    return ' '.join((text % values).split())


def _label(lang):
    """What stands around a field name: Django's own colon follows it."""
    with translation.override(lang):
        return '>%s' + translation.gettext(':') + '</label>'


def _page(client, address, lang, data=None):
    """
    The page at the address as a reader gets it, on one line: asked in that
    language with a GET, or with a POST of the data, after its redirects.
    """
    address += '?lang=' + lang
    if data is None:
        response = client.get(address, follow=True)
    else:
        response = client.post(address, data, follow=True)
    return ' '.join(html.unescape(response.content.decode()).split())


def _missing(page, lang, texts, around='%s', **values):
    """The texts that the page does not show in that language."""
    return [text for text in texts if ' '.join(
              (around % _shown(text, lang, **values)).split()) not in page]


@pytest.fixture(autouse=True)
def message_files(settings, tmp_path):
    """
    The message file of each language holds a test translation of each
    text, one per plural form for a text with a number; a page asked with
    ?lang=<language> uses it.
    """
    for lang, (forms_count, rule) in PLURALS.items():
        catalog = polib.POFile()
        catalog.metadata = {
          'Content-Type': 'text/plain; charset=UTF-8',
          'Plural-Forms': 'nplurals=%d; plural=%s;' % (forms_count, rule)}
        for text in sorted(MSGIDS):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_translated(text, lang)))
        for singular, plural in sorted(COUNTED):
            catalog.append(polib.POEntry(
              msgid=singular, msgid_plural=plural,
              msgstr_plural={form: _translated(plural, lang, form)
                             for form in range(forms_count)}))
        folder = tmp_path / lang / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


def _member(username, **profile):
    """A member of the test country who reads the test language."""
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    language = Language.objects.get_or_create(code='xzz',
                                              name='Test Language')[0]
    user = User.objects.create_user(
      username, email=username + '@example.com', password='some password',
      first_name='Some', last_name=username.capitalize())
    Indexer.objects.create(user=user, country=country, **profile)
    user.indexer.languages.add(language)
    return user


@pytest.fixture
def member():
    """A confirmed member."""
    return _member('indexer', imps=20)


def _registration_errors(lang, **changes):
    """
    The messages of the registration form sent with the changes, each on
    one line, as a page in that language shows them.
    """
    data = {'email': 'new@example.com', 'password': 'a password',
            'confirm_password': 'a password', 'first_name': 'New',
            'last_name': 'Member', 'country': Country.objects.get_or_create(
              code='XZZ', name='Test Country')[0].id,
            'seen_privacy_policy': 'on', 'issue_detail': '1'}
    data.update(changes)
    with translation.override(lang):
        form = forms.RegistrationForm(data)
        form.is_valid()
        return [' '.join(str(error).split())
                for errors in form.errors.values() for error in errors]


@EACH_LANGUAGE
def test_login_page(client, lang):
    """The links, the field name and the button; a failed login."""
    page = _page(client, reverse('login'), lang)
    failed = _page(client, reverse('login'), lang,
                   {'username': 'nobody', 'password': 'wrong'})

    assert not _missing(page, lang, LOGIN_LINKS, LINK)
    assert not _missing(page, lang, [USERNAME], _label(lang))
    assert not _missing(page, lang, [LOG_IN], BUTTON)
    assert not _missing(failed, lang, [LOGIN_FAILED])


@EACH_LANGUAGE
def test_login_of_an_account_not_confirmed(client, settings, lang):
    """The message for a log in before the confirmation of the account."""
    user = _member('waiting',
                   registration_expires=date.today() + timedelta(2))

    page = _page(client, reverse('login'), lang,
                 {'username': user.email, 'password': 'some password'})

    assert not _missing(page, lang, [NOT_CONFIRMED], email=user.email,
                        contact=settings.EMAIL_CONTACT)


@EACH_LANGUAGE
def test_registration_page(client, lang):
    """The texts, field names, choices and help texts of the form."""
    page = _page(client, reverse('register'), lang)

    assert not _missing(page, lang, [REGISTRATION_TITLE], TITLE)
    assert not _missing(page, lang, REGISTRATION)
    assert not _missing(page, lang, REGISTRATION_LABELS, _label(lang))
    assert not _missing(page, lang, REGISTRATION_OPTIONS, OPTION)
    assert not _missing(page, lang, [EMAIL_HELP, PRIVACY_HELP],
                        url=reverse('privacy'))
    assert not _missing(page, lang, [REGISTER], BUTTON)


@EACH_LANGUAGE
def test_registration_page_of_a_member(client, member, lang):
    """A logged-in member is asked to log out first."""
    client.force_login(member)

    page = _page(client, reverse('register'), lang)

    assert not _missing(page, lang, [PLEASE], '<p> %s <form')
    assert not _missing(page, lang, [LOG_OUT], BUTTON)
    assert not _missing(page, lang, [BEFORE_REGISTERING], '</form> %s </p>')


@EACH_LANGUAGE
def test_registration_form_errors(settings, lang):
    """The messages of the registration form for a refused account."""
    _member('taken@example.com')

    assert _shown(NO_NAME, lang) in _registration_errors(
      lang, first_name='', last_name='')
    assert _shown(IN_USE, lang, email='taken@example.com') in (
      _registration_errors(lang, email='taken@example.com'))
    assert _shown(DISPOSABLE, lang, contact=settings.EMAIL_CONTACT) in (
      _registration_errors(lang, email='some@mailinator.com'))
    assert _shown(NO_MATCH, lang) in _registration_errors(
      lang, confirm_password='another one')


@EACH_LANGUAGE
def test_pages_after_the_registration(client, settings, lang):
    """The two pages about the confirmation mail, and the welcome page."""
    confirmation = _page(client, reverse('confirm_instructions'), lang)
    resent = _page(client, reverse('resend_instructions'), lang)
    welcome = _page(client, reverse('welcome'), lang)

    for page, texts in ((confirmation, CONFIRMATION), (resent, RESENT)):
        assert not _missing(page, lang, [CONFIRMATION_TITLE], TITLE)
        assert not _missing(page, lang, texts)
    assert not _missing(welcome, lang, WELCOME)
    assert not _missing(welcome, lang, [WELCOME_TO, REGARDS],
                        site_name=settings.SITE_NAME)
    assert not _missing(welcome, lang, [PROFILE_LINK],
                        profile_url=reverse('default_profile'))


@EACH_LANGUAGE
def test_contact_page(client, lang):
    """The questions and answers, the form, and the page after it."""
    page = _page(client, reverse('contact_form'), lang)
    sent = _page(client, reverse('contact_form_sent'), lang)

    assert not _missing(page, lang, CONTACT)
    assert not _missing(page, lang, [SUBMIT], BUTTON)
    assert not _missing(sent, lang, [CONTACT_RECEIVED])


@EACH_LANGUAGE
def test_error_pages(client, lang):
    """
    The error page, and the messages of the account views, kept for the
    page that the view sends to.
    """
    unknown = _page(client, reverse('error'), lang)
    logout = _page(client, reverse('logout'), lang)
    confirm = _page(client, reverse('confirm', args=['abc123']), lang)
    _member('confirmed', registration_key='def456')
    confirmed = _page(client, reverse('confirm', args=['def456']), lang)

    assert not _missing(unknown, lang, [ERROR_TITLE], TITLE)
    assert not _missing(unknown, lang, [ERROR_HEADING, UNKNOWN_ERROR])
    assert not _missing(unknown, lang, [GO_BACK], LINK)
    assert not _missing(logout, lang, [NOT_LOGGED_IN])
    assert not _missing(confirm, lang, [INVALID_URL])
    assert not _missing(confirmed, lang, [CONFIRMED_BEFORE])


@EACH_LANGUAGE
@pytest.mark.urls(__name__)
def test_lock_conflict_page(client, lang):
    """The page for a request that the database could not serve."""
    assert not _missing(_page(client, '/failing/', lang), lang,
                        [LOCK_CONFLICT])


@EACH_LANGUAGE
def test_read_only_page(client, settings, member, lang):
    """The page that a logged-in member gets while editing is off."""
    settings.MIDDLEWARE += ('apps.middleware.read_only.ReadOnlyMiddleware',)
    client.force_login(member)

    page = _page(client, reverse('donate'), lang)

    assert not _missing(page, lang, [READ_ONLY])


@EACH_NUMBER
def test_days_of_a_confirmation_link(client, settings, lang, number, form):
    """The message for a confirmation link that is not known."""
    settings.REGISTRATION_EXPIRATION_DELTA = number - 1

    page = _page(client, reverse('confirm', args=['abc123']), lang)

    assert _shown_for(EXPIRED_KEY, lang, form, days=number) in page


@EACH_NUMBER
def test_length_of_a_new_password(monkeypatch, member, lang, number, form):
    """The message of the password reset form for a short password."""
    monkeypatch.setattr(forms, 'MAX_PASSWORD_LENGTH', number)
    reset = forms.PasswordResetForm(member, {'new_password1': 'short',
                                             'new_password2': 'short'})

    with translation.override(lang):
        reset.is_valid()
        shown = [' '.join(str(error).split())
                 for error in reset.errors['new_password1']]

    assert shown == [_shown_for(PASSWORD_LENGTH, lang, form, min=6,
                                max=number)]
