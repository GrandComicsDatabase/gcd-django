"""
The voting pages (the list of ballots, an agenda, a ballot with its tally)
and the messages of a refused vote show their texts in the language of the
page when the message file of that language translates them. Six languages
stand for all, with their different plural rules: Italian, German,
Spanish, French, Serbian and Japanese.
"""
import datetime
import re
from html.parser import HTMLParser

import polib
import pytest

from django.contrib.auth.models import Permission, User
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation

from apps.indexer.models import Indexer
from apps.stddata.models import Country
from apps.voting.models import Agenda, AgendaItem, ExpectedVoter, Receipt, \
                               Topic, Vote, VoteType, TYPE_PASS_FAIL


def _serbian(number):
    """The plural form of Serbian for a number: 1, 2 to 4, 5 and more."""
    if number % 10 == 1 and number % 100 != 11:
        return 0
    if 2 <= number % 10 <= 4 and not 10 <= number % 100 < 20:
        return 1
    return 2


# The languages of the test: how many plural forms each has, its rule as
# the head of a message file writes it, and the same rule as a function.
LANGUAGES = {
    'it': (2, '(n != 1)', lambda number: int(number != 1)),
    'de': (2, '(n != 1)', lambda number: int(number != 1)),
    'es': (2, '(n != 1)', lambda number: int(number != 1)),
    'fr': (2, '(n > 1)', lambda number: int(number > 1)),
    'sr': (3, '(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && '
              '(n%100<10 || n%100>=20) ? 1 : 2)', _serbian),
    'ja': (1, '0', lambda number: 0),
}
in_each_language = pytest.mark.parametrize('language', list(LANGUAGES))

ADMIN = 'voting.admin@example.org'
LETTERS = ('Option A', 'Option B', 'Option C', 'Option D', 'Option E',
           'Option F')

# The texts as their msgids. First the long ones of the ballot page.
SECRET = (
  'This is a secret ballot, and the voting system does not keep direct '
  'links between voters and votes in order to preserve secrecy. You will '
  'receive an email confirming your vote, with data that the voting '
  'administrator can use to identify your vote if there is any problem '
  'with it.')
CHANGE = (
  'If you wish to change your vote, please <a href="mailto:%(email)s">'
  'contact an administrator</a>. Vote changing will be implemented in the '
  'future.')
NOT_VERIFIED = (
  'This topic is awaiting verification by a vote administrator. Email will '
  'be sent to the appropriate list when it is available for voting.')
NO_RESULT = (
  'This ballot did not produce a valid result due to a tie, lack of '
  'quorum, or other condition.')
TOKEN = (
  'This vote requires a token from the mailing list where the discussion '
  'took place. To get a token and vote, please join the '
  '<a href="http://groups.google.com/group/gcd-policy">gcd-policy</a> list.')
UP_TO = (
  'Please vote for up to %(max_votes)s of the following options. You may '
  'vote for fewer options, but you must vote for at least one option if '
  'you vote. You must submit all of your votes at the same time (i.e. '
  'check up to %(max_votes)s options before submitting the form).')
NO_OPTIONS = (
  'ERROR! No options have been defined for this ballot! Please contact the '
  'voting administrator.')
RANKING = (
  'Please rank the following options by giving each option a number, where '
  'your preferred option gets the lowest number and the others '
  'increasingly higher numbers.',
  'You may rank multiple options with the same number to indicate equal '
  'preference.',
  'You may leave one or more options blank- this is the same as giving '
  'those options a rank lower than all numbered options.',
  'Only the order matters, not the exact numbers.',
  'Using 1, 10, 100 has the same effect as 1, 2, 3.',
  'What matters is how many wins your ballot gives each option over the '
  'others.',
  'Voting A: 1, B: 2, C: 3, D:3 gives A three wins, B two wins, and does '
  'not give C or D any wins.',
  'If you changed your ballot to rank D:4, you would still be giving A '
  'three wins and B two wins, but you would now also be giving C one win. '
  'D would still get no wins.',
  "There's more to this than just win counts, but that's the most "
  'accurate simple explanation. See the '
  '<a href="https://en.wikipedia.org/wiki/Schulze_method">Schulze '
  'Method</a> for all the math.',
  'You must submit all of your ranks at the same time.')
DASHBOARD = ('Voting', 'My Ballots', 'Topic', 'Electorate', 'Deadline',
             'Status', 'awaiting your vote', 'vote received', 'Agendas')
NOTHING = ('There are no topics awaiting your vote.',
           'There are no active agendas at this time.')
AGENDA = ('Agenda', 'Quorum:', 'Ballot Type:', 'Agenda Items', 'State',
          'Item', 'Owner', 'Notes', 'Open', 'Pending', 'Ballots', 'Topic',
          'Voting Deadline', 'Status', 'awaiting your vote', 'vote received',
          'Results', '# Voters', 'Valid?', 'Voting Period', '[no result]')
OTHER_AGENDA = ('No topics are awaiting your vote',
                'you are not a voter for this agenda')
BALLOT = ('Ballot', 'Agenda:', 'Agenda Items:', 'Voting Period:', 'Text:')
EMPTY = ('[This topic is not attached to any agenda items.]', '[no text]')
FORM = ('Token:', 'Vote')
THANKS = 'Thank you for voting on this topic!'
VOTERS = 'Total number of voters:'
TALLY = ('Option', 'Votes', 'Voters', 'Rank')
ABSENT = 'Absent Voters'
# The column headings of the ranks that a voter gave on a ranked ballot.
MY_RANKS = ('Option', 'Rank', 'Text')
HIDDEN = 'Voters hidden for invalid results.'
# The two words of a yes or no choice, as one msgid.
CHOICES = ('Secret,Public', 'INVALID,valid')
# The texts with a number: the singular and the plural msgid.
MY_VOTE = ('Your current vote:', 'Your current votes:')
VOTES = ('%(votes)s vote', '%(votes)s votes')
TOO_MANY = ('You may not vote for more than %(max)d option',
            'You may not vote for more than %(max)d options')
# The messages of the views.
NO_PERMISSION = 'You do not have permission to vote on this topic.'
NOT_A_FORM = 'Please access this page through the correct form.'
NOT_A_NUMBER = 'You must enter a full number for the ranking.'
NO_OPTION = 'You must choose at least one option to vote.'
OTHER_PERMISSION = (
  'We are sorry, but you do not have permission to vote on this ballot.  '
  'You must have the "%(permission)s" permission.')
NO_TOKEN = ('You must supply an authorization token in order to vote on '
            'this topic.')
VOTED = ('You have already voted on this ballot.  If you wish to change '
         'your vote, please contact the voting administrator at %(email)s')
TEXTS = set(
  DASHBOARD + NOTHING + AGENDA + OTHER_AGENDA + BALLOT + EMPTY + FORM +
  TALLY + MY_RANKS + RANKING + (
    SECRET, CHANGE, NOT_VERIFIED, NO_RESULT, TOKEN, UP_TO, NO_OPTIONS,
    THANKS, VOTERS, ABSENT, HIDDEN, NO_PERMISSION, NOT_A_FORM,
    NOT_A_NUMBER, NO_OPTION, OTHER_PERMISSION, NO_TOKEN, VOTED))
PLURALS = (MY_VOTE, VOTES, TOO_MANY)


def _in(language, text):
    """
    The test translation of a text in the message file of a language: the
    text between the code of the language and its end mark, so that one
    text is never found inside another.
    """
    return '[%s] %s [/%s]' % (language, text, language)


def _form(language, text, index):
    """The test translation of one plural form of a text."""
    return _in(language, '%s (form %d)' % (text, index))


def _counted(language, text, number):
    """The test translation of a text in the form that a number takes."""
    return _form(language, text, LANGUAGES[language][2](number))


def _shown(text, **values):
    """A text as a reader gets it: its values in, no tags, single spaces."""
    return ' '.join(re.sub(r'<[^>]+>', '', text % values).split())


class _PageText(HTMLParser):
    """
    Reads the texts of a page, the labels of its submit buttons and the
    texts of its column headings.
    """

    def __init__(self):
        """Starts with no text read."""
        super().__init__()
        self.pieces = []
        self.headings = []
        self.heading = None

    def handle_starttag(self, tag, attrs):
        """Keeps the label of a submit button; opens a column heading."""
        attributes = dict(attrs)
        if tag == 'input' and attributes.get('type') == 'submit':
            self.pieces.append(' %s ' % attributes.get('value'))
        if tag == 'th':
            self.heading = []

    def handle_endtag(self, tag):
        """Closes a column heading."""
        if tag == 'th' and self.heading is not None:
            self.headings.append(' '.join(''.join(self.heading).split()))
            self.heading = None

    def handle_data(self, data):
        """Keeps a text."""
        self.pieces.append(data)
        if self.heading is not None:
            self.heading.append(data)


def _read_page(content):
    """The texts of a page as one line with single spaces, and its
    column headings in their order."""
    page = _PageText()
    page.feed(content)
    return ' '.join(''.join(page.pieces).split()), page.headings


def _permission(codename):
    """Return the indexer permission with the given code name."""
    return Permission.objects.get(content_type__app_label='indexer',
                                  codename=codename)


def _user(username, *codenames, **names):
    """Return a user with an indexer record and these permissions."""
    user = User.objects.create_user(username, **names)
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    Indexer.objects.create(user=user, country=country)
    for codename in codenames:
        user.user_permissions.add(_permission(codename))
    return user


def _topic(agenda, name, type_name, max_votes, options=(), days=7,
           **fields):
    """
    Return a ballot of `agenda` with these options, which closes `days`
    from now or closed that many days ago. A Pass / Fail ballot makes its
    own options, For and Against.
    """
    vote_type = VoteType.objects.get_or_create(
      name=type_name, defaults={'max_votes': max_votes,
                                'max_winners': max_votes or 1})[0]
    topic = Topic.objects.create(
      name=name, agenda=agenda, vote_type=vote_type,
      author=User.objects.get(username='author'),
      deadline=timezone.now() + datetime.timedelta(days=days),
      **{'open': True, **fields})
    for option in options:
        topic.options.create(name=option)
    return topic


def _vote(topic, voter, *options, ranked=False):
    """Give `voter`'s vote to these options, ranked in this order or not."""
    for rank, option in enumerate(options, 1):
        Vote.objects.create(option=topic.options.get(name=option),
                            voter=voter, rank=rank if ranked else None)


def _close(topic, *winners, invalid=False):
    """Give a closed ballot its result, with these options as winners."""
    topic.options.filter(name__in=winners).update(result=True)
    Topic.objects.filter(id=topic.id).update(result_calculated=True,
                                             invalid=invalid)
    topic.refresh_from_db()


def _site():
    """
    Return the ballots of an agenda, of an agenda with a secret ballot
    and of an agenda of the board, by a short name. The user 'voter', a
    voting member who is not on the board, voted on some of them; the user
    'reader' has no vote. On the closed ballot 'counted' the winners got
    0, 1, 2 and 5 votes.
    """
    _user('author')
    _user('reader')
    voter = _user('voter', 'can_vote', first_name='Some', last_name='Voter')
    absent = _user('absent', 'can_vote', first_name='Absent',
                   last_name='Member')
    members = [_user('member%d' % number) for number in range(1, 4)]
    agenda = Agenda.objects.create(name='Test Agenda',
                                   permission=_permission('can_vote'))
    secret = Agenda.objects.create(name='Secret Agenda', secret_ballot=True,
                                   permission=_permission('can_vote'))
    board = Agenda.objects.create(name='Board Agenda',
                                  permission=_permission('on_board'))
    AgendaItem.objects.create(name='Open item', agenda=agenda, state=True,
                              owner=voter, notes='Some notes')
    AgendaItem.objects.create(name='Pending item', agenda=agenda)
    for member in (voter, absent):
        ExpectedVoter.objects.create(
          voter=member, agenda=agenda,
          tenure_began=timezone.now() - datetime.timedelta(days=30))

    ballots = {
      'ranked': _topic(agenda, 'Open election', 'Ranked Choice', None,
                       LETTERS[:4], token='TOKEN'),
      'empty': _topic(agenda, 'Open choice', 'Up To Three', 3),
      'voted': _topic(agenda, 'Motion with a vote', TYPE_PASS_FAIL, 1),
      'voted_twice': _topic(agenda, 'Choice with two votes', 'Up To Three',
                            3, LETTERS[:4]),
      'voted_ranked': _topic(agenda, 'Election with five ranks',
                             'Ranked Choice', None, LETTERS[:5]),
      'five': _topic(agenda, 'Choice of five', 'Up To Five', 5, LETTERS),
      'pending': _topic(agenda, 'Pending motion', TYPE_PASS_FAIL, 1,
                        open=False),
      'closed': _topic(agenda, 'Closed election', 'Ranked Choice', None,
                       LETTERS[:2], days=-1),
      'tie': _topic(agenda, 'Closed motion', TYPE_PASS_FAIL, 1, days=-1),
      'counted': _topic(agenda, 'Closed choice', 'Up To Five', 5,
                        LETTERS[:4], days=-1),
      'secret': _topic(secret, 'Secret motion', TYPE_PASS_FAIL, 1),
      'board': _topic(board, 'Board motion', TYPE_PASS_FAIL, 1),
    }
    _vote(ballots['voted'], voter, 'For')
    _vote(ballots['voted_twice'], voter, 'Option A', 'Option B')
    _vote(ballots['voted_ranked'], voter, *LETTERS[:5], ranked=True)
    _vote(ballots['closed'], voter, 'Option A', 'Option B', ranked=True)
    _close(ballots['closed'], 'Option A')
    _vote(ballots['tie'], voter, 'For')
    _close(ballots['tie'], 'For', 'Against', invalid=True)
    _vote(ballots['counted'], voter, 'Option A', 'Option B', 'Option C')
    _vote(ballots['counted'], absent, 'Option A', 'Option C')
    for member in members:
        _vote(ballots['counted'], member, 'Option A')
    _close(ballots['counted'], 'Option A', 'Option B', 'Option C',
           'Option D')
    _vote(ballots['secret'], None, 'For')
    Receipt.objects.create(topic=ballots['secret'], voter=voter,
                           vote_key='key')
    return ballots


def _pages(ballots):
    """
    Return the address of each voting page with the texts that it shows
    to the user 'voter', as their msgids.
    """
    def agenda(name):
        """The address of the agenda of a ballot."""
        return reverse('agenda', kwargs={'id': ballots[name].agenda_id})

    def ballot(name):
        """The address of a ballot."""
        return reverse('ballot', kwargs={'id': ballots[name].id})

    return {
      'dashboard': (reverse('voting_dashboard'), DASHBOARD),
      'agenda': (agenda('ranked'), AGENDA),
      'board agenda': (agenda('board'), OTHER_AGENDA),
      'open ranked ballot': (ballot('ranked'), BALLOT + EMPTY + FORM +
                             RANKING + (TOKEN,)),
      'open ballot with no options': (ballot('empty'), (UP_TO,
                                                        NO_OPTIONS)),
      'ballot with a vote': (ballot('voted'), (THANKS, CHANGE)),
      'secret ballot with a vote': (ballot('secret'), (
        THANKS, SECRET, CHANGE)),
      'pending ballot': (ballot('pending'), (NOT_VERIFIED,)),
      'closed ballot': (ballot('closed'), (VOTERS, ABSENT)),
      'closed ballot with a tie': (ballot('tie'), (NO_RESULT,)),
    }


# The values that a page puts into the texts of _pages.
VALUES = {'email': ADMIN, 'max_votes': 3}
PAGES = ('dashboard', 'agenda', 'board agenda', 'open ranked ballot',
         'open ballot with no options', 'ballot with a vote',
         'secret ballot with a vote', 'pending ballot', 'closed ballot',
         'closed ballot with a tie')


def _refusals(ballots):
    """
    Return each vote that the site refuses, as the address and the data of
    its request, with the message that 'voter' reads and its values.
    """
    def options(name, *names):
        """The ids of these options of a ballot."""
        return [str(ballots[name].options.get(name=option).id)
                for option in names]

    form = reverse('vote')
    rank = 'option_%s' % options('ranked', 'Option A')[0]
    return {
      'not a form': (form, None, NOT_A_FORM, {}),
      'a rank that is not a number': (form, {rank: 'first'}, NOT_A_NUMBER,
                                      {}),
      'no option': (form, {}, NO_OPTION, {}),
      'a ballot of the board': (
        form, {'option': options('board', 'For')}, OTHER_PERMISSION,
        {'permission': _permission('on_board').name}),
      'a wrong token': (form, {rank: '1', 'token': 'wrong'}, NO_TOKEN, {}),
      'a second vote': (form, {'option': options('voted', 'Against')},
                        VOTED, {'email': ADMIN}),
    }


REFUSALS = ('not a form', 'a rank that is not a number', 'no option',
            'a ballot of the board', 'a wrong token', 'a second vote')


def _too_many(ballots, most):
    """
    The data of a vote for one option more than a ballot allows, on the
    ballot that allows `most` options (1, 3 or 5).
    """
    name, letters = {1: ('voted', ('For', 'Against')),
                     3: ('voted_twice', LETTERS[:4]),
                     5: ('five', LETTERS)}[most]
    return {'option': [str(ballots[name].options.get(name=option).id)
                       for option in letters]}


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    Each language of the test has a message file with a test translation
    of every marked text; a page asked with ?lang= uses it. The language
    of the last page asked does not stay on for the next test.
    """
    for language, (forms, rule, form_of) in LANGUAGES.items():
        catalog = polib.POFile()
        catalog.metadata = {
          'Content-Type': 'text/plain; charset=UTF-8',
          'Plural-Forms': 'nplurals=%d; plural=%s;' % (forms, rule)}
        for text in sorted(TEXTS):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
        for text in CHOICES:
            catalog.append(polib.POEntry(
              msgid=text,
              msgstr=','.join(_in(language, word)
                              for word in text.split(','))))
        for one, more in PLURALS:
            catalog.append(polib.POEntry(
              msgid=one, msgid_plural=more,
              msgstr_plural={index: _form(language, one, index)
                             for index in range(forms)}))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    settings.EMAIL_VOTING_ADMIN = ADMIN
    yield
    translation.deactivate()


@pytest.fixture
def voter(db, client):
    """The ballots of _site(), with the user 'voter' logged in."""
    ballots = _site()
    client.force_login(User.objects.get(username='voter'))
    return ballots


def _read(client, address, data=None, language=None):
    """
    The text and the column headings of a page, or of the page that the
    site shows after the form data of a vote, asked in a language or, with
    no language, in English.
    """
    if language:
        address += '?lang=%s' % language
    if data is None:
        response = client.get(address, follow=True)
    else:
        response = client.post(address, data, follow=True)
    assert response.status_code == 200
    return _read_page(response.content.decode())


def _marked(text):
    """The codes of the languages whose test translations a page shows."""
    return [code for code in LANGUAGES if '[/%s]' % code in text]


@in_each_language
@pytest.mark.parametrize('page', PAGES)
def test_voting_page(client, catalogs, voter, page, language):
    """Each voting page shows its texts in the language of the page."""
    address, texts = _pages(voter)[page]

    text, headings = _read(client, address, language=language)

    assert [msgid for msgid in texts
            if _shown(_in(language, msgid), **VALUES) not in text] == []


@in_each_language
def test_yes_or_no_words(client, catalogs, voter, language):
    """
    The type of ballot of an agenda (Public, Secret) and the validity of a
    result (valid, INVALID) show in the language of the page.
    """
    words = []
    for name in ('ranked', 'secret'):
        address = reverse('agenda', kwargs={'id': voter[name].agenda_id})
        words.append(_read(client, address, language=language)[0])

    assert _in(language, 'Public') in words[0]
    assert _in(language, 'INVALID') in words[0]
    assert _in(language, 'valid') in words[0]
    assert _in(language, 'Secret') in words[1]


@in_each_language
def test_tally_headings(client, catalogs, voter, language):
    """The columns of the tally of a closed ballot."""
    address = reverse('ballot', kwargs={'id': voter['closed'].id})

    text, headings = _read(client, address, language=language)

    assert headings == [_in(language, heading) for heading in TALLY]


@in_each_language
def test_my_ranks_headings(client, catalogs, voter, language):
    """The columns of the ranks that a voter gave on a ranked ballot."""
    address = reverse('ballot', kwargs={'id': voter['voted_ranked'].id})

    text, headings = _read(client, address, language=language)

    assert headings == [_in(language, heading) for heading in MY_RANKS]


@in_each_language
@pytest.mark.parametrize('ballot, count', [
    ('voted', 1), ('voted_twice', 2), ('voted_ranked', 5)])
def test_my_votes(client, catalogs, voter, language, ballot, count):
    """
    "Your current vote:" takes the form of the language for the number of
    the voter's votes: Serbian has three, Japanese one.
    """
    address = reverse('ballot', kwargs={'id': voter[ballot].id})

    text, headings = _read(client, address, language=language)

    assert _counted(language, MY_VOTE[0], count) in text
    shown = [index for index in range(LANGUAGES[language][0])
             if _form(language, MY_VOTE[0], index) in text]
    assert shown == [LANGUAGES[language][2](count)]


@in_each_language
def test_votes_of_the_results(client, catalogs, voter, language):
    """
    The number of votes of each winner on an agenda takes the form of the
    language for that number: 0 takes the singular in French.
    """
    address = reverse('agenda', kwargs={'id': voter['ranked'].agenda_id})

    text, headings = _read(client, address, language=language)

    for count in (0, 1, 2, 5):
        assert _shown(_counted(language, VOTES[0], count),
                      votes=count) in text


# The numbers of votes of the one winner of each ballot of _one_winner().
ONE_WINNER = (0, 1, 2, 5)


def _one_winner():
    """
    Return the address of an agenda whose closed ballots each have one
    winner, with 0, 1, 2 and 5 votes: the agenda shows each number of
    votes next to the name of its winner, not in a list.
    """
    agenda = Agenda.objects.create(name='Agenda of one winner',
                                   permission=_permission('can_vote'))
    voters = User.objects.filter(username__in=(
      'voter', 'absent', 'member1', 'member2', 'member3')).order_by('id')
    for count in ONE_WINNER:
        topic = _topic(agenda, 'Closed ballot %d' % count, 'Up To Five', 5,
                       LETTERS[:2], days=-1)
        for user in voters[:count]:
            _vote(topic, user, 'Option A')
        _close(topic, 'Option A')
    return reverse('agenda', kwargs={'id': agenda.id})


@in_each_language
def test_votes_of_one_winner(client, catalogs, voter, language):
    """
    The number of votes of the one winner of a ballot on an agenda takes
    the form of the language for that number, as in a list of winners.
    """
    text, headings = _read(client, _one_winner(), language=language)

    for count in ONE_WINNER:
        assert _shown(_counted(language, VOTES[0], count),
                      votes=count) in text


def test_votes_of_one_winner_in_english(client, catalogs, voter):
    """
    In English the number of votes of the one winner takes the singular
    for 1 and the plural for 0, 2 and 5.
    """
    text = _read(client, _one_winner())[0]

    assert '(0 votes)' in text
    assert '(1 vote)' in text
    assert '(2 votes)' in text
    assert '(5 votes)' in text
    assert _marked(text) == []


@in_each_language
def test_dashboard_with_nothing_to_show(client, catalogs, db, language):
    """The two texts of a dashboard with no ballot and no agenda."""
    text, headings = _read(client, reverse('voting_dashboard'),
                           language=language)

    assert [msgid for msgid in NOTHING
            if _in(language, msgid) not in text] == []


@in_each_language
def test_hidden_voters(catalogs, voter, language):
    """The tally says in the language that it hides the voters of a tie."""
    with translation.override(language):
        tally = render_to_string(
          'voting/tally.html',
          {'topic': voter['tie'], 'agenda': voter['tie'].agenda})

    assert _in(language, HIDDEN) in _read_page(tally)[0]


@in_each_language
@pytest.mark.parametrize('refusal', REFUSALS)
def test_refused_vote(client, catalogs, voter, refusal, language):
    """The site refuses a vote with a message in the language."""
    address, data, message, values = _refusals(voter)[refusal]

    text, headings = _read(client, address, data, language=language)

    assert _shown(_in(language, message), **values) in text


@in_each_language
@pytest.mark.parametrize('most', [1, 3, 5])
def test_too_many_options(client, catalogs, voter, language, most):
    """
    A vote for more options than a ballot allows is refused with the form
    of the message for the number of options allowed.
    """
    text, headings = _read(client, reverse('vote'), _too_many(voter, most),
                           language=language)

    assert _shown(_counted(language, TOO_MANY[0], most), max=most) in text


@in_each_language
def test_ballot_of_a_reader(client, catalogs, voter, language):
    """A member with no vote reads in the language that he cannot vote."""
    client.force_login(User.objects.get(username='reader'))
    address = reverse('ballot', kwargs={'id': voter['ranked'].id})

    text, headings = _read(client, address, language=language)

    assert _in(language, NO_PERMISSION) in text


@pytest.mark.parametrize('page', PAGES)
def test_voting_page_in_english(client, catalogs, voter, page):
    """In English each voting page shows the same texts as before."""
    address, texts = _pages(voter)[page]

    text, headings = _read(client, address)

    assert [msgid for msgid in texts
            if _shown(msgid, **VALUES) not in text] == []
    assert _marked(text) == []


@pytest.mark.parametrize('refusal', REFUSALS)
def test_refused_vote_in_english(client, catalogs, voter, refusal):
    """In English the site refuses a vote with the same message."""
    address, data, message, values = _refusals(voter)[refusal]

    text, headings = _read(client, address, data)

    assert _shown(message, **values) in text
    assert _marked(text) == []


def test_english_numbers(client, catalogs, voter):
    """
    In English a number before a noun takes the singular for 1 and the
    plural for other numbers: "(1 vote)", "(2 votes)", "more than 1
    option", "more than 3 options", "Your current vote:".
    """
    agenda = reverse('agenda', kwargs={'id': voter['ranked'].agenda_id})
    results = _read(client, agenda)[0]
    one = _read(client, reverse('vote'), _too_many(voter, 1))[0]
    three = _read(client, reverse('vote'), _too_many(voter, 3))[0]
    ballot = reverse('ballot', kwargs={'id': voter['voted'].id})
    my_vote = _read(client, ballot)[0]
    ranked = reverse('ballot', kwargs={'id': voter['voted_ranked'].id})
    my_votes = _read(client, ranked)[0]

    assert '(1 vote)' in results
    assert '(0 votes)' in results
    assert '(2 votes)' in results
    assert '(5 votes)' in results
    assert 'You may not vote for more than 1 option' in one
    assert 'You may not vote for more than 1 options' not in one
    assert 'You may not vote for more than 3 options' in three
    assert 'Your current vote:' in my_vote
    assert 'Your current votes:' in my_votes
    assert _marked(results + one + three + my_vote + my_votes) == []
