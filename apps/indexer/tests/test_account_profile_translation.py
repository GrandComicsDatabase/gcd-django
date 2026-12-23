"""
The profile pages (the own profile, the profile of another member, the
profile form), the mentoring page and the form for a message to a member
show their texts in the language of the page when the message file
translates them, and in English otherwise.  Six languages with different
plural rules stand for all of them.
"""
import html

import polib
import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.humanize.templatetags.humanize import ordinal
from django.core import mail
from django.urls import reverse
from django.utils import translation

from apps.gcd.models import Publisher, Series
from apps.indexer.models import Indexer
from apps.oi.models import OngoingReservation
from apps.indexer.views import ranking
from apps.stddata.models import Country, Language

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
BUTTON = 'value="%s"'
TITLE = '<title> GCD :: %s </title>'
LEGEND = '<legend>%s</legend>'
BOLD = '<span class="font-bold"> %s </span>'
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


OWN_PROFILE = _texts(
  'Maximum individual changes (a.k.a. reservations) you can make at once:',
  'Maximum ongoing series reservations you can hold at once:',
  'Changes awaiting approval count towards your maximums?', 'Mentor:',
  'Index Measurement Points (IMPs):', 'National Rank:', 'Worldwide Rank:',
  'First Name:', 'Last Name:', 'Email:', 'Opt in for emails:',
  'Issue details:', 'Receive approval emails:',
  'Collapse compare view by default:',
  'Show links to the wiki documentation:',
  'Use tabbed view while editing stories:', 'Size of data cache:',
  'Summary view of variants for more than:',
  'Summary view of reprints for more than:', 'Items per page:',
  'Country:', 'Languages:', 'Groups:')
YES, NO, NONE, ALL_CONTENT, DEFAULT = _texts(
  'Yes', 'No', 'None', 'all content', 'Default')
CORE_VIEW, EDITORIAL_CONTENT = _texts('core view', 'editorial content')
RANK, NEXT_PLACE, PLACE_BEHIND, POINTS, NO_NUMBER = _texts(
  '<span class="font-bold">%(rank)s</span> place',
  '(IMPs to next place: <span class="font-bold">%(imps)s</span>)',
  '(IMPs ahead of following place: <span class="font-bold">%(imps)s</span>)',
  'Index Measurement Points, or IMPs, are granted for contributions to the '
  'database, most often indexing comics or otherwise adding or correcting '
  'data.',
  'Once you have accrued IMPs, you may vote in GCD elections.')
VOTING = _counted(
  'Once you have accrued %(imps)s IMP, you may vote in GCD elections.',
  'Once you have accrued %(imps)s IMPs, you may vote in GCD elections.')
EDIT_PROFILE, MAIL_ICON, SEND_MAIL, ONGOING = _texts(
  'Edit Profile', 'email', 'Send E-Mail', 'Ongoing Reservations')
RELEASES = _texts('Understands Indexing - Release as Full Indexer',
                  'Indexer Inactive - Return to Unmentored Status')
LEGENDS = _texts('Personal Information', 'Change Password')
PROFILE_LABELS = _texts(
  'Old password', 'New password', 'Confirm new password',
  'No show sequences', 'Cover letterer display', 'Wiki Links in OI',
  'Use Tabs in Editing', 'Cache size')
PROFILE_HELP = _texts(
  'Select sequence types that initially should not be shown in the list '
  'of sequences on the issue page. These still show in the Table of '
  'Contents and can be accessed by click on their entry there.',
  'If checked, only cover letterer credits indicating a creator will be '
  'shown.',
  'If checked, the links to the documentation show in the OI',
  'If checked, the editing of stories uses tabs on the page, otherwise a '
  'single page view.',
  'Maximum remembered objects per category. Changing this value keeps '
  'your current cache. A smaller limit applies the next time you remember '
  'an object, removing the oldest entries in that category.')
SAVE, KEEP_PASSWORD = _texts(
  'Save', 'Leave all three fields blank to leave your password unchanged.')
NO_OLD_PASSWORD, WRONG_PASSWORD, NO_MATCH = _texts(
  'You must supply your old password in order to change it.',
  'Old password incorrect, please try again.',
  'New password and confirm new password do not match.')
MENTOR_TITLE, MENTOR_THIS, MENTORING, MENTORED_BY, NO_MENTOR_NEEDED = _texts(
  'Mentor an Indexer', 'Mentor this Indexer',
  'You are mentoring this Indexer',
  'This Indexer is being mentored by %(mentor)s',
  'This Indexer does not require a Mentor')
MESSAGE_TO, REPLY_TO, SUBMIT, MESSAGE_SENT = _texts(
  'To send an e-mail to %(name)s, please enter the message and press '
  'submit.',
  'An eventual reply will go to your e-mail registered with us: '
  '%(email)s.',
  'Submit', 'Your message was sent.')
NOT_OWN_PROFILE, NOT_OWN_UPDATE = _texts(
  "You may not edit other users' profiles.",
  'You may only edit your own profile.')
NO_MENTORING, NO_MENTOR, NOT_THE_MENTOR, ONLY_BY_FORM, NOT_YOUR_STATE = (
  _texts(
    'You are not allowed to mentor new Indexers',
    'This indexer does not have a mentor.',
    "You are not this indexer's mentor, so you may not un-mentor them.",
    'Please access this page through the proper form.',
    'You are not allowed to change the state of this new Indexer'))
# The word of the profile title has its own entry, as a page title.
TITLE_CONTEXT, PROFILE = 'page title', 'Profile'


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
        catalog.append(polib.POEntry(msgctxt=TITLE_CONTEXT, msgid=PROFILE,
                                     msgstr=_translated(PROFILE, lang)))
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
def mentor():
    """An editor who may mentor, with more points than the others."""
    user = _member('editor', imps=500)
    user.user_permissions.add(Permission.objects.get(codename='can_mentor'))
    return user


@pytest.fixture
def mentee(mentor):
    """A new member with a mentor, between two members by points."""
    _member('newcomer', is_new=True, imps=5)
    return _member('indexer', is_new=True, mentor=mentor, imps=20,
                   issue_detail=2)


def _reserve_series(user):
    """The user holds the ongoing reservation of a test series."""
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    language = Language.objects.get_or_create(code='xzz',
                                              name='Test Language')[0]
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1950,
      country=country, language=language, is_comics_publication=True,
      publication_dates='1950',
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1950))
    OngoingReservation.objects.create(indexer=user, series=series)


def _profile_data(user, **changes):
    """The fields of the profile form of the user, with the changes."""
    data = {'email': user.email, 'first_name': user.first_name,
            'last_name': user.last_name, 'country': user.indexer.country.id,
            'seen_privacy_policy': 'on', 'issue_detail': '1',
            'cache_size': '3',
            'variant_threshold': user.indexer.variant_threshold,
            'reprint_threshold': user.indexer.reprint_threshold}
    data.update(changes)
    return data


@EACH_LANGUAGE
def test_own_profile(client, mentee, lang):
    """
    The limits, the ranks, the settings and the ongoing reservations of
    the member.
    """
    _reserve_series(mentee)
    client.force_login(mentee)
    ranks = ranking(mentee.indexer)
    with translation.override(lang):
        place = str(ordinal(ranks['national']))

    page = _page(client, reverse('view_profile', args=[mentee.id]), lang)

    assert not _missing(page, lang, [PROFILE],
                        TITLE % ('%s :: %%s' % mentee.indexer))
    assert not _missing(page, lang, OWN_PROFILE)
    assert not _missing(page, lang, [YES], BOLD)
    assert not _missing(page, lang, [ALL_CONTENT], 'details: %s <li>')
    assert not _missing(page, lang, [DEFAULT], 'page: %s</li>')
    assert not _missing(page, lang, [RANK], rank=place)
    assert not _missing(page, lang, [NEXT_PLACE],
                        imps=ranks['national_levelup'])
    assert not _missing(page, lang, [PLACE_BEHIND],
                        imps=ranks['national_leveldown'])
    assert not _missing(page, lang, [POINTS])
    assert not _missing(page, lang, [EDIT_PROFILE], BUTTON)
    assert not _missing(page, lang, [ONGOING], '<h3> %s </h3>')


@EACH_LANGUAGE
@pytest.mark.parametrize('detail, shown', [(0, CORE_VIEW),
                                           (1, EDITORIAL_CONTENT)])
def test_issue_details_of_the_own_profile(client, lang, detail, shown):
    """
    The own profile names the content that the issue pages show to the
    member: the core view or the editorial content.
    """
    member = _member('reader', issue_detail=detail)
    client.force_login(member)

    page = _page(client, reverse('view_profile', args=[member.id]), lang)

    assert not _missing(page, lang, [shown], 'details: %s <li>')


@EACH_LANGUAGE
def test_profile_pages_of_a_mentor(client, mentor, mentee, lang):
    """
    On the page of the mentee the mentor finds the mail link and the two
    buttons that end the mentoring; the own page tells of no mentor.
    """
    client.force_login(mentor)

    page = _page(client, reverse('view_profile', args=[mentee.id]), lang)
    own = _page(client, reverse('view_profile', args=[mentor.id]), lang)

    assert not _missing(page, lang, [MAIL_ICON], 'alt="%s"')
    assert not _missing(page, lang, [SEND_MAIL], '> %s</a>')
    assert not _missing(page, lang, RELEASES, BUTTON)
    assert not _missing(own, lang, [NONE], '<span class="font-bold">%s</span>')
    assert not _missing(own, lang, [NO], BOLD)


@EACH_LANGUAGE
def test_profile_form(client, mentee, lang):
    """The headings, the field names, the help texts and the button."""
    client.force_login(mentee)

    page = _page(client, reverse('edit_profile', args=[mentee.id]), lang)

    assert not _missing(page, lang, LEGENDS, LEGEND)
    assert not _missing(page, lang, PROFILE_LABELS, _label(lang))
    assert not _missing(page, lang, PROFILE_HELP)
    assert not _missing(page, lang, [KEEP_PASSWORD])
    assert not _missing(page, lang, [SAVE], BUTTON)


@EACH_LANGUAGE
def test_password_errors_of_the_profile_form(client, mentee, lang):
    """The messages of the view for a refused change of the password."""
    client.force_login(mentee)
    address = reverse('view_profile', args=[mentee.id])

    def errors(**changes):
        """The page that answers the form sent with the changes."""
        return _page(client, address, lang, _profile_data(mentee, **changes))

    assert not _missing(errors(new_password='new password'), lang,
                        [NO_OLD_PASSWORD])
    assert not _missing(errors(old_password='wrong one',
                               new_password='new password'), lang,
                        [WRONG_PASSWORD])
    assert not _missing(errors(old_password='some password',
                               new_password='new password',
                               confirm_new_password='another one'), lang,
                        [NO_MATCH])


@EACH_LANGUAGE
def test_mentor_page(client, mentor, mentee, lang):
    """
    The page of a new member, of an own mentee, of the mentee of another
    editor, and the own page of an editor, which has no number of points
    for a vote.
    """
    newcomer = User.objects.get(username='newcomer')
    other = _member('other editor', imps=400)
    other.user_permissions.add(Permission.objects.get(codename='can_mentor'))

    def page(user, reader=mentor):
        """The mentoring page of the user, as the reader sees it."""
        client.force_login(reader)
        return _page(client, reverse('mentor', args=[user.id]), lang)

    assert not _missing(page(newcomer), lang, [MENTOR_TITLE], TITLE)
    assert not _missing(page(newcomer), lang, [MENTOR_THIS], BUTTON)
    assert not _missing(page(mentee), lang, [MENTORING])
    assert not _missing(page(mentee, other), lang, [MENTORED_BY],
                        mentor=mentor.indexer)
    assert not _missing(page(mentor), lang, [NO_MENTOR_NEEDED, NO_NUMBER])


@EACH_LANGUAGE
def test_message_to_a_member(client, mentor, mentee, lang):
    """The form for a message to a member, and the page after it."""
    client.force_login(mentee)

    page = _page(client, reverse('django_contact_form', args=[mentor.id]),
                 lang)
    sent = _page(client, reverse('django_contact_form_sent'), lang)

    assert not _missing(page, lang, [MESSAGE_TO],
                        name=mentor.get_full_name())
    assert not _missing(page, lang, [REPLY_TO], email=mentee.email)
    assert not _missing(page, lang, [SUBMIT], BUTTON)
    assert not _missing(sent, lang, [MESSAGE_SENT])


@EACH_LANGUAGE
def test_error_pages(client, mentor, mentee, lang):
    """
    The messages of the profile and mentoring views for a request that a
    member may not make.
    """
    newcomer = User.objects.get(username='newcomer')

    def page(reader, name, user, data=None):
        """The page of the view for the user, as the reader gets it."""
        client.force_login(reader)
        return _page(client, reverse(name, args=[user.id]), lang, data)

    pages = {
      NOT_OWN_PROFILE: page(mentee, 'edit_profile', mentor),
      NOT_OWN_UPDATE: page(mentee, 'view_profile', mentor,
                           _profile_data(mentor)),
      NO_MENTORING: page(mentee, 'mentor', mentee),
      NO_MENTOR: page(mentor, 'unmentor', newcomer),
      NOT_THE_MENTOR: page(newcomer, 'unmentor', mentee),
      ONLY_BY_FORM: page(mentor, 'unmentor', mentee),
      NOT_YOUR_STATE: page(mentor, 'mentor_not_new', newcomer),
    }

    for text, shown in pages.items():
        assert not _missing(shown, lang, [text]), text


@EACH_NUMBER
def test_points_for_a_vote(client, settings, mentee, lang, number, form):
    """The sentence of the own profile about the points for a vote."""
    settings.MEMBERSHIP_IMPS = number
    client.force_login(mentee)

    page = _page(client, reverse('view_profile', args=[mentee.id]), lang)

    assert _shown_for(VOTING, lang, form, imps=number) in page


@EACH_LANGUAGE
def test_release_by_a_member_who_may_not_mentor(client, mentee, lang):
    """
    A member who may not mentor and sends the form that releases a new
    member as a full indexer gets a message.
    """
    newcomer = User.objects.get(username='newcomer')
    client.force_login(mentee)

    page = _page(client, reverse('mentor_not_new', args=[newcomer.id]),
                 lang, {'mentor_not_new': 'on'})

    assert not _missing(page, lang, [NO_MENTORING])


# The mail of a message to a member: its subject and its lines.
MESSAGE_SUBJECT, MESSAGE_HELLO, MESSAGE_FROM, MESSAGE_REPLY = _texts(
  'Message from %(name)s via the GCD',
  'Hello from the Grand Comics Database.',
  '%(name)s <%(email)s> sends you the following message via your profile '
  'at the GCD',
  'This message was sent via your profile page '
  'www.comics.org/accounts/profile/. When replying, please make sure that '
  'the Reply-To set to %(email)s was observed and that the email therefore '
  'does not have do-not-reply@comics.org as the recipient.')
# The mail of a message to a member, as the site sends it in English: the
# text of upstream/beta.
MESSAGE_MAIL = (
  'Hello from the Grand Comics Database.\n'
  '\n'
  'Some Indexer <indexer@example.com> sends you the following message via '
  'your profile at the GCD\n'
  '\n'
  '+++++\n'
  '\n'
  'Some words for you.\n'
  '\n'
  '+++++\n'
  '\n'
  'This message was sent via your profile page '
  'www.comics.org/accounts/profile/. When replying, please make sure that '
  'the Reply-To set to indexer@example.com was observed and that the email '
  'therefore does not have do-not-reply@comics.org as the recipient.\n'
  '\n')


def _message_mail(client, sender, receiver, lang):
    """
    The mail that the sender sends to the receiver with the form for a
    message to a member, sent from a page in that language.
    """
    client.force_login(sender)
    _page(client, reverse('django_contact_form', args=[receiver.id]), lang,
          {'user_id': receiver.id, 'body': 'Some words for you.'})
    sent, = mail.outbox
    return sent


@EACH_LANGUAGE
def test_message_mail_in_the_language_of_the_page(client, mentor, mentee,
                                                  lang):
    """
    The form for a message to a member, sent from a page in a language,
    sends the mail in that language: its subject and each of its lines.
    """
    sent = _message_mail(client, mentee, mentor, lang)
    lines = sent.body.replace('\r\n', '\n').split('\n')
    values = {'name': mentee.get_full_name(), 'email': mentee.email}

    assert sent.subject == _shown(MESSAGE_SUBJECT, lang, **values)
    assert sent.to == [mentor.email]
    for text in (MESSAGE_HELLO, MESSAGE_FROM, MESSAGE_REPLY):
        assert _shown(text, lang, **values) in lines, text


def test_message_mail_in_english_as_before(client, mentor, mentee):
    """
    In English the mail of a message to a member keeps the subject and
    the text that the site sends today, line for line.
    """
    sent = _message_mail(client, mentee, mentor, 'en')

    assert sent.subject == 'Message from Some Indexer via the GCD'
    assert sent.reply_to == ['indexer@example.com']
    assert sent.body.replace('\r\n', '\n') == MESSAGE_MAIL
