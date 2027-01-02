"""The language menu of the top bar, on every page of the site."""

from html.parser import HTMLParser

import pytest
from django.conf import settings as site_settings
from django.template.loader import render_to_string
from django.utils import translation

from apps.stddata.models import Country, Language
from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.templatetags.languages import site_languages

# Each language of the site as its own readers write it in a menu, in the
# order of the menu.
OWN_NAMES = {
    'de': 'Deutsch', 'en': 'English', 'it': 'Italiano', 'nl': 'Nederlands',
    'pt': 'Português', 'sv': 'Svenska',
}


class _MenuParser(HTMLParser):
    """
    Keeps the buttons and the links of the language menus of a page; the
    bar holds one menu for wide screens and one inside the mobile menu.
    """

    def __init__(self):
        """No part of the menu is read yet."""
        super().__init__()
        self.buttons = []
        self.addresses = []
        self.links = {}
        self.names = {}
        self.link = None

    def handle_starttag(self, tag, attrs):
        """A toggle button or a link to a language opens."""
        attributes = dict(attrs)
        if tag == 'button' and 'aria-expanded' in attributes:
            self.buttons.append(attributes)
        elif tag == 'a' and 'hreflang' in attributes:
            self.link = attributes['hreflang']
            assert attributes['lang'] == self.link
            self.addresses.append(attributes['href'])
            self.links[self.link] = attributes['href']
            self.names[self.link] = ''

    def handle_endtag(self, tag):
        """The link closes."""
        if tag == 'a':
            self.link = None

    def handle_data(self, data):
        """The text inside an open link is the name of its language."""
        if self.link:
            self.names[self.link] += data


def _menu(content, copies=2):
    """The language menu of the page; its copies are all the same."""
    parser = _MenuParser()
    parser.feed(content if isinstance(content, str) else content.decode())
    assert len(parser.buttons) == copies, 'menus: %s' % parser.buttons
    assert all(button == parser.buttons[0] for button in parser.buttons)
    assert sorted(parser.addresses) == sorted(
        list(parser.links.values()) * copies)
    return parser


def _follow(client, address, link):
    """Open the link of the page at the address, as a browser does."""
    return client.get(address.split('?')[0] + link if link.startswith('?')
                      else link)


@pytest.fixture(autouse=True)
def _active_language_back_after_the_test():
    """The language a request activates does not reach the next tests."""
    with translation.override(translation.get_language()):
        yield


@pytest.fixture
def issue(db):
    """An issue of a series, to open their pages."""
    country = Country.objects.get(code='us')
    language = Language.objects.get(code='en')
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1950)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1950,
        publication_dates='1950', publisher=publisher, country=country,
        language=language, is_comics_publication=True)
    return Issue.objects.create(number='1', series=series, sort_code=1)


@pytest.mark.parametrize('page', ['home', 'issue', 'series', 'active search',
                                  'missing'])
def test_menu_names_every_other_language_in_itself(client, issue, page):
    """The button names the language in use, the list all the others."""
    address = {'home': '/', 'issue': issue.get_absolute_url(),
               'series': issue.series.get_absolute_url(),
               'active search': '/search/name/',
               'missing': '/no-such-page/'}[page]

    menu = _menu(client.get(address).content)

    others = {code: name for code, name in OWN_NAMES.items() if code != 'en'}
    assert list(menu.names.items()) == list(others.items())
    assert menu.buttons[0]['aria-label'] == 'Language: English'
    assert menu.buttons[0]['aria-expanded'] == 'false'


@pytest.mark.parametrize('language', [code for code in OWN_NAMES
                                      if code != 'en'])
def test_choice_keeps_the_page_and_the_language(client, issue, language):
    """The same issue opens in the language, and so do the next pages."""
    address = issue.get_absolute_url()
    link = _menu(client.get(address).content).links[language]

    chosen = _follow(client, address, link)
    assert chosen.wsgi_request.path == address
    assert chosen.wsgi_request.LANGUAGE_CODE == language

    following = client.get(issue.series.get_absolute_url())
    assert following.wsgi_request.LANGUAGE_CODE == language


@pytest.mark.django_db
@pytest.mark.parametrize('language', ['de', 'it', 'nl', 'pt', 'sv'])
def test_button_names_the_chosen_language(client, language):
    """The button changes its name and English comes into the list."""
    menu = _menu(client.get('/privacy/?lang=%s' % language).content)

    assert menu.buttons[0]['aria-label'].endswith(OWN_NAMES[language])
    assert language not in menu.names
    assert menu.names['en'] == 'English'


@pytest.mark.django_db
def test_choice_keeps_the_parameters_of_the_address(client):
    """A search keeps its words, its page and its repeated parameters."""
    address = ('/search/advanced/?keywords=a%26b+c&page=2&country=us'
               '&country=it&lang=de')
    link = _menu(client.get(address).content).links['it']

    request = _follow(client, address, link).wsgi_request

    assert request.LANGUAGE_CODE == 'it'
    assert dict(request.GET.lists()) == {
        'keywords': ['a&b c'], 'page': ['2'], 'country': ['us', 'it'],
        'lang': ['it']}


@pytest.mark.django_db
def test_page_of_a_post_goes_to_the_start_page(client):
    """The answer to a form cannot be opened again by its address."""
    response = client.post('/accounts/login/?next=/privacy/',
                           {'username': 'nobody', 'password': 'wrong'})
    assert response.status_code == 200

    assert _menu(response.content).links['it'] == '/?lang=it'


@pytest.mark.django_db
def test_back_to_english(client):
    """English is in the list of every other language and ends the choice."""
    client.get('/?lang=de')
    link = _menu(client.get('/').content).links['en']

    _follow(client, '/', link)

    assert client.get('/privacy/').wsgi_request.LANGUAGE_CODE == 'en'


@pytest.mark.django_db
@pytest.mark.parametrize('language', ['en', 'sv'])
def test_menu_makes_no_query(rf, django_assert_num_queries, language):
    """The names come from the settings and Django, not the database."""
    with translation.override(language), django_assert_num_queries(0):
        content = render_to_string('gcd/bits/language_menu.html',
                                   request=rf.get('/'))

    assert len(_menu(content, copies=1).links) == len(OWN_NAMES) - 1


@pytest.mark.django_db
def test_menu_on_my_comics_has_its_colours(rf, settings):
    """The menu follows the bar of my.comics.org."""
    settings.MYCOMICS = True
    content = render_to_string('gcd/bits/language_menu.html',
                               request=rf.get('/'))

    assert 'bg-my-comics' in content
    assert 'bg-gcd' not in content and 'bg-blue' not in content


@pytest.mark.django_db
def test_start_page_has_no_second_list_of_languages(client):
    """The menu takes the place of the links to the start pages."""
    content = client.get('/').content.decode()

    assert content.count('lang=de"') == 2, 'one link in each menu'
    assert 'Deutsche Startseite' not in content
    assert 'Svensk startsida' not in content


def _names(rf, address='/'):
    """The names of the languages of the site, in the order of the menu."""
    return [language['name'] for language in
            site_languages({'request': rf.get(address)})]


def test_order_is_the_alphabet_and_then_the_other_letters(rf, settings):
    """
    A reader looks for the own name: Suomi, not Finnish, stands before
    Svenska, an accent changes no place, and the names in Greek, Cyrillic
    and Japanese follow the names in Latin letters.
    """
    settings.LANGUAGES = [(code, code) for code in (
        'sv', 'ja', 'fi', 'cs', 'ru', 'da', 'el', 'es', 'en', 'de')]

    assert _names(rf) == [
        'Česky', 'Dansk', 'Deutsch', 'English', 'Español', 'Suomi',
        'Svenska', 'Ελληνικά', 'Русский', '日本語']


def test_language_unknown_to_django_has_the_name_of_the_settings(
        rf, settings):
    """A code without an own name in Django does not break the pages."""
    settings.LANGUAGES = [('en', 'English'), ('tl', 'Tagalog')]

    assert _names(rf) == ['English', 'Tagalog']


@pytest.mark.django_db
def test_menu_link_stays_on_the_site(client):
    """An address inside the parameters is never the address of a link."""
    content = client.get(
        '/privacy/?next=//example.org/&lang=//example.org/').content

    assert all(address.startswith('?next=%2F%2Fexample.org%2F&lang=')
               for address in _menu(content).addresses)


@pytest.mark.django_db
def test_choice_lasts_for_a_reader_and_for_a_user(client, admin_user):
    """The choice needs no account, and a user has it as well."""
    client.get('/privacy/?lang=it')
    assert client.get('/').wsgi_request.LANGUAGE_CODE == 'it'

    client.force_login(admin_user)
    client.get('/privacy/?lang=de')
    assert client.get('/').wsgi_request.LANGUAGE_CODE == 'de'


def test_names_cover_the_languages_of_the_site():
    """A language added to the settings is added to these tests."""
    assert set(OWN_NAMES) == set(dict(site_settings.LANGUAGES))
