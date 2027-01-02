"""
The pages of the way into an account (log in, registration, confirmation,
welcome), the contact page, the account messages and the notices of the
middleware show their texts in the language of the page when the message
file translates them, and in English otherwise.  Six languages with
different plural rules stand for all of them.
"""
import html
from datetime import date, timedelta

import polib
import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.db import IntegrityError, OperationalError
from django_recaptcha.fields import ReCaptchaField
from django.urls import path, reverse
from django.utils import translation

from apps.indexer import forms
from apps.gcd.models import Publisher, Series
from apps.indexer.models import Indexer
from apps.legacy.models import IndexCredit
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
  'Once you register, you will not be able to log in until you confirm '
  'your email address.  You will receive an automatic email telling you '
  'how to do that within a few hours (typically only a few minutes) of '
  'submitting this form.',
  'If you have other setups to prevent unsolicited email please make sure '
  'that our automatic email gets through, you may have to temporarily turn '
  'these off. Some email setups allow a white list, where you could put our '
  'domain comics.org.',
  'If you <span class="font-bold">did not receive</span> an email please '
  'change some of the mentioned email setups. Afterwards, just register '
  'again with your email-address and you will get another confirmation '
  'email. In such a case of re-registering it is enough for you to fill in '
  'only the required fields since the other information is already stored '
  'in the database.',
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
# The paragraph of both pages about the confirmation mail.
CONFIRM_BY_MAIL, = _texts(
  'Before you can start using your account, we need confirmation of your '
  'email address.  We have sent an automatic email to the address you '
  'supplied with a URL that will activate your account.  Please visit that '
  'URL within the number of days specified in the email.  As soon as you do '
  'that, you can start using your account!')
CONFIRMATION = _texts(
  'Thank you for creating a GCD Account!',
  'You might need to check your spam folder.',
  'If you have other setups to prevent unsolicited email please make sure '
  'that our automatic email is not stuck there.') + (CONFIRM_BY_MAIL,)
RESENT = _texts(
  'Thank you for interest in a GCD Account!',
  'You already registered an account with this email address, but did not '
  'confirm it so far.') + (CONFIRM_BY_MAIL,)
WELCOME = _texts(
  'You may also ask questions in the Comments sections of any submissions '
  'you make.',
  'You can also edit your profile from that page.',
  'You are now registered as a new Indexer! You may now make changes to our '
  'information and submit them for approval, a process we call indexing.',
  'To help you make your first submission, please read the '
  '<a class="font-bold" href="https://docs.comics.org/wiki/Indexing">'
  'Introduction To Indexing</a> or the <a class="font-bold" '
  'href="https://docs.comics.org/wiki/OI_Tutorial">Tutorial</a>.',
  'If you wish to submit cover scans, please read <a class="font-bold" '
  'href="https://docs.comics.org/wiki/Covers_FAQ">covers FAQ</a>.',
  'As a new user, during the indexing process an Editor will be assigned as '
  'your mentor <span class="font-bold">after</span> your first submission.',
  'This mentoring Editor will then contact you regarding your submission '
  'with any questions and suggestions to help you to ensure our data '
  'quality standards are maintained.',
  'As a new user, while you may upload as many covers as you like, you are '
  'initially limited to making data changes to <span class="font-bold">one '
  'issue</span> and must wait for this one to be approved before you can do '
  'more.',
  'This is to allow an <a class="font-bold" '
  'href="https://docs.comics.org/wiki/List_of_editors">Editor</a> to help '
  'you and answer any questions with your first few data contributions.',
  'The number of data changes you can make at a time will automatically '
  'increase starting with your first approval, after which you can also '
  'reserve all new issues in a series as well as making changes one issue '
  'at a time.',
  'Please consider signing up for our main <a class="font-bold" '
  'href="http://groups.google.com/group/gcd-main">mailing list</a> or one '
  'of the <a class="font-bold" href="https://docs.comics.org/wiki/'
  'Email_Lists_FAQ#International_mailing_lists"> international ones</a>.',
  'There is more mailing list information given at our '
  '<a class="font-bold" href="https://docs.comics.org/wiki/'
  'Email_Lists_FAQ">Email Lists FAQ</a>.',
  'We appreciate your interest in the GCD and look forward to working with '
  'you on your contributions to the project!')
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
  'press submit.',
  'We do NOT buy, sell, or trade comics. We are a database of information '
  'ABOUT comics only. We suggest you find either a local comic shop or an '
  'online retailer.',
  'We do NOT publish any type of blog and therefore have no need for '
  'articles. If you are inquiring about posting blog articles, we will not '
  'reply to you.',
  'Our data is available for anyone to use, even commercially, at no cost, '
  'providing the user links back and attributes the data to the GCD from '
  'any end use.',
  'To have technical exchange with other users, please join the tech e-mail '
  'list at <a href="https://groups.google.com/g/gcd-tech">'
  'https://groups.google.com/g/gcd-tech</a>.',
  'Unfortunately, we are often hit with a large amount of bot traffic, '
  'which impacts our legitimate users. To prevent this, we are using '
  'Cloudflare, an intermediary that helps to stabilize our web servers.',
  'Recommendations one can find for people who have issues with Cloudflare '
  'can be found in our <a href="https://github.com/GrandComicsDatabase/'
  'gcd-django/wiki/FAQ">extended FAQ</a>.')
CONTACT_RECEIVED, = _texts(
  'We received your message and will get back to you.')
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
# The messages that hold a link: the page must show the link as a link.
EXPIRED_ACCOUNT, NO_USERNAME, INACTIVE, KEY_EXPIRED = _texts(
  'The account with the email "%(email)s" was never confirmed and has '
  'expired.  You may <a href="%(url)s">re-register</a>.  ',
  'Could not create unique internal account name.  This is a very unlikely '
  'error, and it will probably go away if you try to register again.  We '
  'apologize for the inconvenience.  If it does not go away, please email '
  '<a href="mailto:%(contact)s">%(contact)s</a>.',
  'Your account has already been confirmed, but it is marked as inactive.  '
  'Please <a href="mailto:%(contact)s">contact us</a> if you would like to '
  're-activate it.',
  'Your confirmation key has expired. You may '
  '<a href="%(url)s">re-register</a>.  ')
ACTIVE_ACCOUNT, DEACTIVATED = _texts(
  'You already have an active account with this email address.  If you have '
  'forgotten your password, you may <a href="%(url)s">reset it</a>.  If you '
  'feel you need a second account with this email, please '
  '<a href="mailto:%(contact)s">contact us</a>.',
  'An account with this email address already exists, but is deactivated.  '
  'Please <a href="mailto:%(contact)s">contact us</a> if you would like to '
  'reactivate it.')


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


def _html(client, address, lang, data=None):
    """
    The HTML of the page at the address, on one line: asked in that
    language with a GET, or with a POST of the data, after its redirects.
    The tags in it stay as the server sent them, so a link that the page
    escapes shows here as text and not as a link.
    """
    address += '?lang=' + lang
    if data is None:
        response = client.get(address, follow=True)
    else:
        response = client.post(address, data, follow=True)
    return ' '.join(response.content.decode().split())


def _page(client, address, lang, data=None):
    """The page at the address as a reader reads it, on one line."""
    return html.unescape(_html(client, address, lang, data))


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


def _registration_data(**changes):
    """A filled registration form, with the changes."""
    data = {'email': 'new@example.com', 'password': 'a password',
            'confirm_password': 'a password', 'first_name': 'New',
            'last_name': 'Member', 'country': Country.objects.get_or_create(
              code='XZZ', name='Test Country')[0].id,
            'seen_privacy_policy': 'on', 'issue_detail': '1',
            'variant_threshold': '6', 'reprint_threshold': '5'}
    data.update(changes)
    return data


def _registration_errors(lang, **changes):
    """
    The messages of the registration form sent with the changes, each on
    one line, as a page in that language shows them.
    """
    with translation.override(lang):
        form = forms.RegistrationForm(_registration_data(**changes))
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
    The messages of the account views, kept for the error page that the
    view sends to. The texts of the error page itself are in the shared
    frame PR.
    """
    logout = _page(client, reverse('logout'), lang)
    confirm = _page(client, reverse('confirm', args=['abc123']), lang)
    _member('confirmed', registration_key='def456')
    confirmed = _page(client, reverse('confirm', args=['def456']), lang)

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


@EACH_LANGUAGE
def test_links_in_the_messages_of_the_log_in(client, settings, lang):
    """
    The messages of a log in to an account that was never confirmed show
    their links as links.
    """
    waiting = _member('waiting',
                      registration_expires=date.today() + timedelta(2))
    expired = _member('expired',
                      registration_expires=date.today() - timedelta(2))

    not_confirmed = _html(client, reverse('login'), lang,
                          {'username': waiting.email,
                           'password': 'some password'})
    too_late = _html(client, reverse('login'), lang,
                     {'username': expired.email, 'password': 'some password'})

    assert not _missing(not_confirmed, lang, [NOT_CONFIRMED],
                        email=waiting.email, contact=settings.EMAIL_CONTACT)
    assert not _missing(too_late, lang, [EXPIRED_ACCOUNT],
                        email=expired.email, url=reverse('register'))


@EACH_LANGUAGE
def test_links_in_the_messages_of_the_confirmation(client, settings, lang):
    """
    The messages of a confirmation link of an inactive account and of an
    expired one show their links as links.
    """
    inactive = _member('inactive', registration_key='abc789')
    inactive.is_active = False
    inactive.save()
    _member('late', registration_key='def012',
            registration_expires=date.today() - timedelta(1))

    marked = _html(client, reverse('confirm', args=['abc789']), lang)
    expired = _html(client, reverse('confirm', args=['def012']), lang)

    assert not _missing(marked, lang, [INACTIVE],
                        contact=settings.EMAIL_CONTACT)
    assert not _missing(expired, lang, [KEY_EXPIRED], url=reverse('register'))


@pytest.fixture
def captcha_passes(monkeypatch):
    """
    The captcha of the registration form accepts the form without a call
    to the captcha service, which a test cannot reach.
    """
    monkeypatch.setattr(ReCaptchaField, 'validate', lambda field, value: None)


@EACH_LANGUAGE
def test_links_in_the_messages_of_the_registration(client, settings,
                                                   member, captcha_passes,
                                                   lang):
    """
    The messages of a registration with the email address of an active or
    a deactivated account show their links as links.
    """
    sleeping = _member('sleeping')
    sleeping.is_active = False
    sleeping.save()

    active = _html(client, reverse('register'), lang,
                   _registration_data(email=member.email))
    deactivated = _html(client, reverse('register'), lang,
                        _registration_data(email=sleeping.email))

    assert not _missing(active, lang, [ACTIVE_ACCOUNT],
                        url=reverse('forgot_password'),
                        contact=settings.EMAIL_CONTACT)
    assert not _missing(deactivated, lang, [DEACTIVATED],
                        contact=settings.EMAIL_CONTACT)


@EACH_LANGUAGE
def test_link_in_the_message_for_no_free_account_name(
      client, settings, monkeypatch, captcha_passes, lang):
    """
    The message for a registration that finds no free internal account
    name shows its link as a link.
    """
    def name_taken(*args, **kwargs):
        """Refuses the account as the database does for a name in use."""
        raise IntegrityError(1062, 'Duplicate entry from the test')

    monkeypatch.setattr(User.objects, 'create_user', name_taken)

    page = _html(client, reverse('register'), lang, _registration_data())

    assert not _missing(page, lang, [NO_USERNAME],
                        contact=settings.EMAIL_CONTACT)


def _confirmation_mails(client, lang):
    """
    The mails that the link of a confirmation mail sends, opened in that
    language: the one to the staff lists, then the welcome mail to the
    new member.
    """
    _member('newcomer', registration_key='fed345',
            registration_expires=date.today() + timedelta(1),
            interests='Golden Age westerns', from_where='a friend')
    _page(client, reverse('confirm', args=['fed345']), lang)
    staff, welcome = mail.outbox
    return staff, welcome


def test_site_name_in_the_welcome_mail(client, settings):
    """
    The welcome mail names the site on its first line and on its last
    line; with no site name these lines read "Welcome to the !" and
    "the  team".
    """
    welcome = _confirmation_mails(client, 'en')[1]
    lines = welcome.body.strip().splitlines()

    assert lines[0] == 'Welcome to the %s!' % settings.SITE_NAME
    assert lines[-1] == 'the %s team' % settings.SITE_NAME


# The mails to the new member, as the site sends them in English: the
# texts of upstream/beta, with the site name of settings.py.
CONFIRMATION_MAIL = """
Hello from the Grand Comics Database!

  We've received a request for an account using this email
address.  If you did indeed register an account with us,
please confirm your account by going to:

https://www.comics.org/accounts/confirm/%(key)s/

within the next 2 days.

  If you did not register for an account, then someone else is trying to
use your email address.  In that case, simply do not confirm the account.

thanks,
-the Grand Comics Database team
https://www.comics.org/
"""
RESEND_MAIL = """
Hello from the Grand Comics Database!

  We've received a request for resending the confirmation information
for an account using this email address.  If you did indeed register
an account with us, please confirm your account by going to:

https://www.comics.org/accounts/confirm/%(key)s/

within the next 2 days.

  If you did not register for an account, then someone else is trying to
use your email address.  In that case, simply do not confirm the account.

thanks,
-the Grand Comics Database team
https://www.comics.org/
"""
WELCOME_MAIL = (
  'Welcome to the Grand Comics Database!\n'
  '\n'
  'You are now registered as a new Indexer! You may now make changes to '
  'our information and submit them for approval, a process we call '
  'indexing.\n'
  '\n'
  'To help you make your first submission, please read the Introduction '
  'To Indexing at https://docs.comics.org/wiki/Indexing or the Tutorial '
  'at https://docs.comics.org/wiki/OI_Tutorial.\n'
  'If you wish to submit cover scans, please read covers FAQ at '
  'https://docs.comics.org/wiki/Covers_FAQ.\n'
  '\n'
  'As a new user, during the indexing process an Editor will be assigned '
  'as your mentor after your first submission. This mentoring Editor will '
  'then contact you regarding your submission with any questions and '
  'suggestions to help you to ensure our data quality standards are '
  'maintained. You may also ask questions in the Comments sections of any '
  'submissions you make.\n'
  '\n'
  'As a new user, while you may upload as many covers as you like, you '
  'are initially limited to making data changes to one issue and must '
  'wait for this one to be approved before you can do more. This is to '
  'allow an Editor to help you and answer any questions with your first '
  'few data contributions.\n'
  '\n'
  'The number of data changes you can make at a time will automatically '
  'increase starting with your first approval, after which you can also '
  'reserve all new issues in a series as well as making changes one issue '
  'at a time. You can see your current maximum allowed changes on your '
  'profile page, from where you can also edit your profile.\n'
  '\n'
  'Please consider signing up for our main mailing list '
  'http://groups.google.com/group/gcd-main. There is more mailing list '
  'information given at our Email Lists FAQ, where you also find at list '
  'of our international mailing lists.\n'
  '\n'
  'We appreciate your interest in the GCD and look forward to working '
  'with you on your contributions to the project!\n'
  '\n'
  'Best regards, \n'
  'the Grand Comics Database team\n'
  '\n')
# The mail to the staff lists stays in English in every language of the
# page: the editors and the PR team read it, not the new member.
STAFF_MAIL = """
We have a new Indexer!

Name: Some Newcomer
Country: Test Country
Languages: Test Language
Interests:
   Golden Age westerns

Where heard about us: a friend
Mentor this indexer: https://testserver/accounts/mentor/%(id)d/
        """
CONFIRMATION_SUBJECT, WELCOME_SUBJECT, RESEND_SUBJECT = _texts(
  'GCD new account confirmation', 'GCD successful registration',
  'GCD new account confirmation - resend')
# The parts of the confirmation mail and of the resend mail.
HELLO, NOT_YOU, THANKS = _texts(
  'Hello from the %(site)s!',
  'If you did not register for an account, then someone else is trying '
  'to\nuse your email address.  In that case, simply do not confirm the '
  'account.',
  'thanks,\n-the %(site)s team\n%(site_url)s')
CONFIRM_LINK = _counted(
  "We've received a request for an account using this email\naddress.  "
  "If you did indeed register an account with us,\nplease confirm your "
  "account by going to:\n\n%(url)s\n\nwithin the next %(days)d day.",
  "We've received a request for an account using this email\naddress.  "
  "If you did indeed register an account with us,\nplease confirm your "
  "account by going to:\n\n%(url)s\n\nwithin the next %(days)d days.")
RESEND_LINK = _counted(
  "We've received a request for resending the confirmation information\n"
  "for an account using this email address.  If you did indeed "
  "register\nan account with us, please confirm your account by going "
  "to:\n\n%(url)s\n\nwithin the next %(days)d day.",
  "We've received a request for resending the confirmation information\n"
  "for an account using this email address.  If you did indeed "
  "register\nan account with us, please confirm your account by going "
  "to:\n\n%(url)s\n\nwithin the next %(days)d days.")
# The lines of the welcome mail; two of them are texts of the welcome
# page too (WELCOME_TO and the WELCOME texts).
WELCOME_MAIL_LINES = _texts(
  'Welcome to the %(site_name)s!',
  'You are now registered as a new Indexer! You may now make changes to '
  'our information and submit them for approval, a process we call '
  'indexing.',
  'To help you make your first submission, please read the Introduction '
  'To Indexing at https://docs.comics.org/wiki/Indexing or the Tutorial '
  'at https://docs.comics.org/wiki/OI_Tutorial.',
  'If you wish to submit cover scans, please read covers FAQ at '
  'https://docs.comics.org/wiki/Covers_FAQ.',
  'As a new user, during the indexing process an Editor will be assigned '
  'as your mentor after your first submission. This mentoring Editor will '
  'then contact you regarding your submission with any questions and '
  'suggestions to help you to ensure our data quality standards are '
  'maintained. You may also ask questions in the Comments sections of any '
  'submissions you make.',
  'As a new user, while you may upload as many covers as you like, you '
  'are initially limited to making data changes to one issue and must '
  'wait for this one to be approved before you can do more. This is to '
  'allow an Editor to help you and answer any questions with your first '
  'few data contributions.',
  'The number of data changes you can make at a time will automatically '
  'increase starting with your first approval, after which you can also '
  'reserve all new issues in a series as well as making changes one issue '
  'at a time. You can see your current maximum allowed changes on your '
  'profile page, from where you can also edit your profile.',
  'Please consider signing up for our main mailing list '
  'http://groups.google.com/group/gcd-main. There is more mailing list '
  'information given at our Email Lists FAQ, where you also find at list '
  'of our international mailing lists.',
  'We appreciate your interest in the GCD and look forward to working '
  'with you on your contributions to the project!',
  'Best regards,',
  'the %(site_name)s team')
# The plural form that each test language takes for the 2 days of SITE.
FORM_OF_TWO = {'it': 1, 'de': 1, 'es': 1, 'fr': 1, 'sr': 1, 'ja': 0}
SITE = {'SITE_NAME': 'Grand Comics Database',
        'SITE_URL': 'https://www.comics.org/',
        'REGISTRATION_EXPIRATION_DELTA': 2}


def _registration_mail(client, lang):
    """
    The confirmation mail that a registration of a new member, sent from
    a page in that language, sends to the address of the form; and the
    key of its link.  The thresholds and the items per page hold the
    values that the form shows, as the page sends them.
    """
    _html(client, reverse('register'), lang, _registration_data(
      variant_threshold='5', reprint_threshold='6', items_per_page='-1'))
    sent, = mail.outbox
    assert sent.to == ['new@example.com']
    return sent, Indexer.objects.get(user__email='new@example.com') \
        .registration_key


def _resend_mail(client, lang):
    """
    The mail that a registration again with the address of an account not
    yet confirmed, sent from a page in that language, sends to it; and the
    key of its link.
    """
    waiting = _member('waiting', registration_key='bead78',
                      registration_expires=date.today() + timedelta(1))
    waiting.is_active = False
    waiting.save()
    _html(client, reverse('register'), lang,
          _registration_data(email=waiting.email))
    sent, = mail.outbox
    assert sent.to == [waiting.email]
    return sent, 'bead78'


def _link_parts(lang, link_texts, form, key, settings):
    """
    The parts of a confirmation or resend mail as that language writes
    them, with the link of the key and the number of days of the form.
    """
    site = {'site': settings.SITE_NAME, 'site_url': settings.SITE_URL}
    url = settings.SITE_URL.rstrip('/') + reverse('confirm', args=[key])
    days = settings.REGISTRATION_EXPIRATION_DELTA
    if lang == 'en':
        link = link_texts[1 if form else 0]
        parts = [HELLO % site, NOT_YOU, THANKS % site]
    else:
        link = _translated(link_texts[1], lang, form)
        parts = [_translated(HELLO, lang) % site, _translated(NOT_YOU, lang),
                 _translated(THANKS, lang) % site]
    return [link % {'url': url, 'days': days}] + parts


@pytest.mark.parametrize('lang', PLURALS)
def test_confirmation_mail_in_the_language_of_the_page(
      client, settings, captcha_passes, lang):
    """
    A registration from a page in a language sends the confirmation mail
    in that language: its subject and each of its paragraphs, with the
    link of the new account and the number of days in it.
    """
    for name, value in SITE.items():
        setattr(settings, name, value)

    sent, key = _registration_mail(client, lang)

    assert sent.subject == _translated(CONFIRMATION_SUBJECT, lang)
    for part in _link_parts(lang, CONFIRM_LINK, FORM_OF_TWO[lang],
                            key, settings):
        assert part in sent.body


@pytest.mark.parametrize('lang', PLURALS)
def test_resend_mail_in_the_language_of_the_page(
      client, settings, captcha_passes, lang):
    """
    A registration again from a page in a language, with the address of
    an account not yet confirmed, sends the mail with the link again in
    that language: its subject and each of its paragraphs.
    """
    for name, value in SITE.items():
        setattr(settings, name, value)

    sent, key = _resend_mail(client, lang)

    assert sent.subject == _translated(RESEND_SUBJECT, lang)
    for part in _link_parts(lang, RESEND_LINK, FORM_OF_TWO[lang],
                            key, settings):
        assert part in sent.body


@pytest.mark.parametrize('lang', PLURALS)
def test_welcome_mail_in_the_language_of_the_page(client, settings, lang):
    """
    The link of a confirmation mail, opened in a language, sends the
    welcome mail in that language: its subject and each of its lines.
    The space that the closing line "Best regards," keeps after it, as in
    English, is no part of the text.
    """
    welcome = _confirmation_mails(client, lang)[1]
    lines = [line.rstrip(' ')
             for line in welcome.body.replace('\r\n', '\n').split('\n')]

    assert welcome.subject == _translated(WELCOME_SUBJECT, lang)
    for text in WELCOME_MAIL_LINES:
        line = _translated(text, lang) % {'site_name': settings.SITE_NAME}
        assert line in lines


def test_mails_in_english_as_before(client, settings, captcha_passes):
    """
    In English the three mails to the new member keep the subjects and
    the texts that the site sends today, line for line.  The resend mail
    loses only the spaces after its last line.
    """
    for name, value in SITE.items():
        setattr(settings, name, value)

    confirmation, key = _registration_mail(client, 'en')
    mail.outbox.clear()
    resend, resend_key = _resend_mail(client, 'en')
    mail.outbox.clear()
    welcome = _confirmation_mails(client, 'en')[1]

    assert confirmation.subject == 'GCD new account confirmation'
    assert confirmation.body == CONFIRMATION_MAIL % {'key': key}
    assert resend.subject == 'GCD new account confirmation - resend'
    assert resend.body.rstrip(' ') == RESEND_MAIL % {'key': resend_key}
    assert welcome.subject == 'GCD successful registration'
    assert welcome.body.replace('\r\n', '\n') == WELCOME_MAIL


@pytest.mark.parametrize('beta, subject', [
  (False, 'New Indexer: Some Newcomer'),
  (True, 'New BETA Indexer: Some Newcomer')])
def test_staff_mail_stays_in_english(client, settings, beta, subject):
    """
    The link of a confirmation mail, opened from a page in Italian, sends
    the mail about the new member to the staff lists in English, as
    today.
    """
    settings.BETA = beta

    staff = _confirmation_mails(client, 'it')[0]

    assert staff.to == [settings.EMAIL_EDITORS, settings.EMAIL_PRTEAM]
    assert staff.subject == subject
    assert staff.body == STAFF_MAIL % {
      'id': User.objects.get(username='newcomer').id}


@EACH_NUMBER
def test_days_in_the_confirmation_mail(client, settings, captcha_passes,
                                       lang, number, form):
    """
    The confirmation mail gives the number of days of its link in the
    singular or plural form that the language takes for that number.
    """
    settings.REGISTRATION_EXPIRATION_DELTA = number

    sent, key = _registration_mail(client, lang)

    assert _link_parts(lang, CONFIRM_LINK, form, key, settings)[0] in (
      sent.body)


@EACH_NUMBER
def test_days_in_the_resend_mail(client, settings, captcha_passes, lang,
                                 number, form):
    """
    The resend mail gives the number of days of its link in the singular
    or plural form that the language takes for that number.
    """
    settings.REGISTRATION_EXPIRATION_DELTA = number

    sent, key = _resend_mail(client, lang)

    assert _link_parts(lang, RESEND_LINK, form, key, settings)[0] in (
      sent.body)


# Texts of the registration form and of the account views that each have
# a test of their own below.
NAME_HELP, ITEMS_PER_PAGE, EXPIRED_WITH_DATA = _texts(
  'You must provide at least one name (first, last or both). We prefer '
  'real names, but you do not have to use them. While you can choose any '
  'user name, the name of people entering data into the GCD is displayed '
  "publicly and should be consistent with the GCD's objective of reputable "
  'research about comics.  We recommend using your real name or a name '
  'similar to your real name. Please do not choose a name which is likely '
  'to be considered offensive, copies the name of a comics character, or '
  'impersonates another person.',
  'Items per page must be -1 (for default) or a positive integer.',
  'A registration with email %(email)s was never confirmed, has expired, '
  'but has data attached. Please contact %(contact)s if this is your '
  'email.')
USE_LOGOUT_BUTTON, MULTIPLE_ACCOUNTS = _texts(
  'Please use the logout button to log out.',
  'You already have multiple accounts with this email address.  Please '
  'contact an editor to get your personal and/or shared accounts sorted '
  'out before adding a new one.')


@EACH_LANGUAGE
def test_help_text_of_the_first_name(client, lang):
    """The registration form tells under the first name what name to use."""
    page = _page(client, reverse('register'), lang)

    assert not _missing(page, lang, [NAME_HELP])


@EACH_LANGUAGE
def test_error_for_zero_items_per_page(lang):
    """The registration form refuses 0 items per page."""
    assert _shown(ITEMS_PER_PAGE, lang) in _registration_errors(
      lang, items_per_page='0')


@EACH_LANGUAGE
def test_error_for_an_expired_registration_with_data(settings, lang):
    """
    A registration with the address of an account that was never
    confirmed, whose key has expired and that has index credits, is
    refused, since the site does not delete such an account.  The
    address is the login name of the account.
    """
    old = _member('old', registration_key='aaa111',
                  registration_expires=date.today() - timedelta(3))
    old.username = old.email
    old.save()
    country = Country.objects.get(code='XZZ')
    language = Language.objects.get(code='xzz')
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1950,
      country=country, language=language, is_comics_publication=True,
      publication_dates='1950',
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1950))
    IndexCredit.objects.create(indexer=old.indexer, series=series)

    assert _shown(EXPIRED_WITH_DATA, lang, email=old.email,
                  contact=settings.EMAIL_CONTACT) in _registration_errors(
      lang, email=old.email)


@EACH_LANGUAGE
def test_log_out_page_of_a_member(client, member, lang):
    """A logged-in member who opens the log out address gets a message."""
    client.force_login(member)

    page = _page(client, reverse('logout'), lang)

    assert not _missing(page, lang, [USE_LOGOUT_BUTTON])


@EACH_LANGUAGE
def test_registration_with_the_address_of_two_accounts(client,
                                                       captcha_passes,
                                                       lang):
    """
    A registration with an email address that two accounts already use is
    sent to an editor.
    """
    for name in ('first', 'second'):
        user = _member(name)
        user.email = 'shared@example.com'
        user.save()

    page = _page(client, reverse('register'), lang,
                 _registration_data(email='shared@example.com'))

    assert not _missing(page, lang, [MULTIPLE_ACCOUNTS])
