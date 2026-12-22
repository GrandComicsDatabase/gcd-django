"""
The parts of a page that many pages share show their texts in the language
of the page when the message file of that language translates them: the
editing bar, the icon of the menu buttons, the error page and the pages
"Page not found" and "Internal Server Error". Six languages stand for all:
Italian, German, Spanish, French, Serbian and Japanese.
"""
from html.parser import HTMLParser
from unittest import mock

import polib
import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils import translation
from django.views.generic import TemplateView

# The languages of the test.
LANGUAGES = ('it', 'de', 'es', 'fr', 'sr', 'ja')
in_each_language = pytest.mark.parametrize('language', LANGUAGES)

GITHUB_NEW_ISSUE = \
    'https://github.com/GrandComicsDatabase/gcd-django/issues/new'

# The editing bar, in the order of its links, for each kind of member; the
# last link, with no text, says in its title where it goes.
INDEXER_BAR = ('Help', 'Editing', 'Pending', 'Covers', 'Approved',
               'Commented', 'Add New', 'Voting')
EDITOR_BAR = ('Help', 'Editing', 'Pending', 'Covers', 'Reviewing',
              'Editor Log', 'Approved', 'Commented', 'Add New', 'Mentoring',
              'Voting')
TO_TOP = 'go to the top'
TO_BOTTOM = 'go to the bottom'
ICON = 'Menu'

ERROR = 'Error'
ERROR_PAGE = ('Sorry, an error occurred.', 'Unknown error.', 'Go Back')

NOT_FOUND = 'Page not found'
BAD_LINK = (
  "Looks like you followed a bad link. If you think it's our fault, please "
  '<a href="%(contact_url)s">let us know.</a>')
ON_GITHUB = (
  'For a problem in the code of the site you can also '
  '<a href="%(issue_url)s">open an issue on GitHub</a>.')
SERVER_ERROR = 'Internal Server Error'
SOMETHING_WRONG = "Something is wrong. We don't really know what."
IF_IT_PERSISTS = (
  'If the problem persists please '
  '<a href="%(contact_url)s">let us know.</a>')

TEXTS = set(EDITOR_BAR + ERROR_PAGE) | {
  TO_TOP, TO_BOTTOM, ICON, ERROR, NOT_FOUND, BAD_LINK, ON_GITHUB,
  SERVER_ERROR, SOMETHING_WRONG, IF_IT_PERSISTS}


def _in(language, text):
    """
    The test translation of a text in the message file of a language, or
    the text itself with no language.
    """
    if language is None:
        return text
    return '[%s] %s [/%s]' % (language, text, language)


def _one_line(text):
    """A text with single spaces, as a browser shows it."""
    return ' '.join(text.split())


class _Page(HTMLParser):
    """
    Reads a page: the text of its title, the texts of its body, the names
    of its drawings, the links of each text and each list of links that
    holds the link to the top or to the bottom of the page, the editing
    bar, and the address of each link whose class marks it as the queue
    of the page.
    """

    def __init__(self, content):
        """Reads the page from its HTML."""
        super().__init__()
        self.title = ''
        self.text = ''
        self.icons = []
        self.links = {}
        self.marked = []
        self.bars = []
        self._inside = []
        self._bar = None
        self._link = None
        self.feed(content)
        self.title = _one_line(self.title)
        self.text = _one_line(self.text)

    def handle_starttag(self, tag, attrs):
        """Starts a title, a drawing, a list or a link."""
        attributes = dict(attrs)
        if tag in ('svg', 'script', 'style', 'title'):
            self._inside.append(tag)
        if tag == 'title' and 'svg' in self._inside:
            self.icons.append('')
        if tag == 'ul':
            self._bar = {'texts': [], 'title': None}
        if tag == 'a':
            self._link = [attributes.get('href'), '']
            if 'bg-blue-400' in (attributes.get('class') or '').split():
                self.marked.append(attributes['href'])
            if self._bar and attributes.get('name') in ('top', 'bottom'):
                self._bar['title'] = (attributes['href'],
                                      attributes['title'])

    def handle_endtag(self, tag):
        """Ends what a tag started, and keeps what was read in it."""
        if self._inside and tag == self._inside[-1]:
            self._inside.pop()
        if tag == 'a' and self._link:
            address, text = self._link
            text = _one_line(text)
            self.links[text] = address
            if self._bar and text:
                self._bar['texts'].append(text)
            self._link = None
        if tag == 'ul' and self._bar:
            if self._bar['title']:
                self.bars.append((self._bar['title'],
                                  tuple(self._bar['texts'])))
            self._bar = None

    def handle_data(self, data):
        """Adds a text to the title, a drawing or the body."""
        if self._inside == ['title']:
            self.title += data
        elif self._inside[-1:] == ['title']:
            self.icons[-1] += data
        elif not self._inside:
            self.text += data
            if self._link:
                self._link[1] += data


def _shown(language, text, **values):
    """
    A text as a reader sees it on a page in a language, with its values
    and without its tags.
    """
    reader = _Page('<p>%s</p>' % (_in(language, text) % values))
    return reader.text


def _read(client, address, language=None, status=200):
    """
    A page asked in a language, or in English with none, that answers with
    the given status.
    """
    separator = '&' if '?' in address else '?'
    if language:
        address += '%slang=%s' % (separator, language)
    response = client.get(address)
    assert response.status_code == status
    return _Page(response.content.decode())


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    Each language of the test has a message file with a test translation
    of every text of the shared parts; a page asked with ?lang= uses it.
    The language of the last page asked does not stay on for the next test.
    """
    for language in LANGUAGES:
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
        for text in sorted(TEXTS):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    yield
    translation.deactivate()


@pytest.fixture
def failing_page(client):
    """The address of a page of the site whose view breaks."""
    client.raise_request_exception = False
    with mock.patch.object(TemplateView, 'get_context_data',
                           side_effect=RuntimeError('forced error')):
        yield reverse('donate')


def _member(client, permissions=()):
    """Logs a member with permissions of the indexer app in."""
    user = User.objects.create_user('some.member')
    for codename in permissions:
        user.user_permissions.add(Permission.objects.get(
            codename=codename, content_type__app_label='indexer'))
    client.force_login(user)


def _check_bars(page, texts, language):
    """
    The page has the editing bar above its content, that goes to the
    bottom, and below it, that goes to the top, with the texts in the
    language.
    """
    texts = tuple(_in(language, text) for text in texts)
    assert (('#bottom', _in(language, TO_BOTTOM)), texts) in page.bars
    assert (('#top', _in(language, TO_TOP)), texts) in page.bars
    assert {bar for _, bar in page.bars} == {texts}


def _check_error_page(client, address, language):
    """The error page shows its title, its texts and an unknown error."""
    page = _read(client, address, language)

    assert page.title == 'GCD :: %s' % _in(language, ERROR)
    assert ' '.join(_in(language, text)
                    for text in ERROR_PAGE) in page.text


def _check_not_found(client, language):
    """The page of a bad link shows its title, its texts and two links."""
    page = _read(client, '/no-such-page/', language, status=404)

    assert page.title == 'GCD :: %s' % _in(language, NOT_FOUND)
    assert ' '.join((
      _in(language, NOT_FOUND), _shown(language, BAD_LINK, contact_url=''),
      _shown(language, ON_GITHUB, issue_url=''))) in page.text
    assert page.links['let us know.'] == reverse('contact_form')
    assert page.links['open an issue on GitHub'].startswith(
      GITHUB_NEW_ISSUE + '?body=Occurred+at+http%3A//testserver'
                         '/no-such-page/')


def _check_server_error(client, address, language):
    """The page of a failed request shows these texts and no other."""
    page = _read(client, address, language, status=500)

    assert page.title == 'GCD :: %s' % _in(language, SERVER_ERROR)
    assert page.text == ' '.join((
      _in(language, SERVER_ERROR), _in(language, SOMETHING_WRONG),
      _shown(language, IF_IT_PERSISTS, contact_url=''),
      _shown(language, ON_GITHUB, issue_url='')))
    assert page.links == {'let us know.': reverse('contact_form'),
                          'open an issue on GitHub': GITHUB_NEW_ISSUE}


@in_each_language
@pytest.mark.django_db
def test_editing_bar_of_an_indexer(client, catalogs, language):
    """The editing bar of a member without permissions is translated."""
    _member(client)

    _check_bars(_read(client, reverse('add'), language), INDEXER_BAR,
                language)


@in_each_language
@pytest.mark.django_db
def test_editing_bar_of_an_editor(client, catalogs, language):
    """The editing bar of an editor who also mentors is translated."""
    _member(client, ('can_approve', 'can_mentor'))

    _check_bars(_read(client, reverse('add'), language), EDITOR_BAR,
                language)


@pytest.mark.parametrize('queue', ['add', 'editing', 'pending',
                                   'pending_covers', 'reviewing',
                                   'editor_log', 'approved', 'commented',
                                   'mentoring'])
@pytest.mark.django_db
def test_editing_bar_marks_the_queue_of_the_page(client, catalogs, queue):
    """
    On the page of a queue, the editing bar above and below the content
    marks the link to that queue, and no other link.
    """
    _member(client, ('can_reserve', 'can_approve', 'can_mentor'))

    page = _read(client, reverse(queue), 'it')

    assert page.marked == [reverse(queue)] * 2


@pytest.mark.django_db
def test_editing_bar_in_english(client, catalogs):
    """In English the editing bar shows the same texts as before."""
    _member(client, ('can_approve', 'can_mentor'))

    _check_bars(_read(client, reverse('add')), EDITOR_BAR, None)


@pytest.mark.parametrize('language', LANGUAGES + (None,))
@pytest.mark.django_db
def test_icon_of_the_menu_button(client, catalogs, language):
    """The name of the icon of the menu button is translated."""
    page = _read(client, reverse('donate'), language)

    assert _in(language, ICON) in page.icons
    assert {icon for icon in page.icons if ICON in icon} == {
      _in(language, ICON)}


@pytest.mark.parametrize('language', LANGUAGES + (None,))
@pytest.mark.django_db
@pytest.mark.parametrize('query', ['', '?error_key=no-such-error'])
def test_error_page(client, catalogs, query, language):
    """
    The error page, asked with no error or with one that is not known, is
    translated.
    """
    _check_error_page(client, reverse('error') + query, language)


@pytest.mark.parametrize('language', LANGUAGES + (None,))
@pytest.mark.django_db
def test_page_not_found(client, catalogs, language):
    """The page of a bad link is translated, and keeps its two links."""
    _check_not_found(client, language)


@pytest.mark.parametrize('language', LANGUAGES + (None,))
@pytest.mark.django_db
def test_internal_server_error(client, catalogs, failing_page, language):
    """The page of a failed request is translated, with its two links."""
    _check_server_error(client, failing_page, language)
