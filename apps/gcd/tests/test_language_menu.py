"""
The language menu of the top bar, on the pages that have the bar of the
Tailwind templates, and what a choice leaves to the page that opens.
"""

import json
import re
import shutil
import subprocess
from html import unescape
from html.parser import HTMLParser

import polib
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

# Opens the menu of a page once for each search of stdin, the end that the
# address of the page has at that moment; prints where the links, {language:
# href}, lead each time. As in a browser, a selector reads the href attribute
# as it is now, and setting a part of the address writes the whole address
# into that attribute.
OPEN_MENU = """
const [script, searches, links] = JSON.parse(
  require('fs').readFileSync(0, 'utf8'))
const listeners = {}
class Anchor {
  constructor(hreflang, href) { Object.assign(this, {hreflang, value: href}) }
  get url() { return new URL(this.value, 'http://site/page/') }
  get href() { return this.url.href }
  set href(value) { this.value = String(value) }
  get search() { return this.url.search }
  set search(value) {
    const url = this.url
    url.search = value
    this.value = url.href
  }
  getAttribute(name) { return name === 'href' ? this.value : null }
  setAttribute(name, value) { if (name === 'href') this.href = value }
}
const anchors = Object.entries(links).map((link) => new Anchor(...link))
const menu = {
  addEventListener: (type, listener) => { listeners[type] = listener },
  querySelectorAll: (selector) => {
    const start = selector.match(/^a\\[href\\^="(.*)"\\]$/)[1]
    return anchors.filter((link) => link.value.startsWith(start))
  },
}
global.window = {addEventListener: () => {}}
global.location = {}
global.document = {
  addEventListener: (type, listener) => listener(),
  querySelectorAll: (name) => name === '.language-menu' ? [menu] : [],
}
require('vm').runInThisContext(script)
console.log(JSON.stringify(searches.map((search) => {
  location.search = search
  listeners.toggle()
  return anchors.map((link) => link.href)
})))
"""


# Opens both menus of the bar and the language menu, gives the event of stdin
# to the listeners of the window; prints which of the three are still open.
OUTSIDE = """
const [script, type, pointerType, place] = JSON.parse(
  require('fs').readFileSync(0, 'utf8'))
const listeners = {}
const menus = {}
const target = {closest: (names) => names.split(', ').includes(place)}
for (const name of ['.navigation-menu', '.dropdown-menu', '.language-menu']) {
  const menu = {
    open: true,
    contains: () => place === name,
    addEventListener: () => {},
    classList: {
      add: () => { menu.open = false },
      toggle: () => { menu.open = !menu.open },
    },
  }
  menus[name] = menu
}
global.window = {addEventListener: (name, listener) => {
  listeners[name] = listener
}}
global.document = {
  addEventListener: (name, listener) => listener(),
  querySelectorAll: (name) => name in menus ? [menus[name]] : [],
}
require('vm').runInThisContext(script)
if (listeners[type]) listeners[type]({type, pointerType, target})
console.log(JSON.stringify(
  Object.keys(menus).filter((name) => menus[name].open)))
"""

# Runs the script of the name search from the address of stdin; prints the
# address after each step [tab, word], as htmx tells of it.
NAME_SEARCH = """
const [script, start, steps] = JSON.parse(
  require('fs').readFileSync(0, 'utf8'))
const listeners = {}
let field = null
global.location = {search: start}
global.history = {state: null, replaceState: (state, title, address) => {
  location.search = new URL(address, 'http://site/search/name/').search
}}
global.document = {getElementById: () => ({
  addEventListener: (name, listener) => { listeners[name] = listener },
  querySelector: () => field,
})}
require('vm').runInThisContext(script)
listeners['htmx:beforeRequest']()
console.log(JSON.stringify(steps.map(([event, tab, value]) => {
  field = {value, getAttribute: () => `/${tab}/search/`}
  listeners[event]()
  return location.search
})))
"""


def _node(program, *values):
    """What the program prints for the values, run by node."""
    result = subprocess.run(
        [shutil.which('node'), '-e', program], capture_output=True,
        input=json.dumps(values), text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _script(content):
    """The first script inside the markup."""
    return re.search(r'<script type="text/javascript">(.*?)</script>',
                     content, re.S).group(1)


class _MenuParser(HTMLParser):
    """
    Keeps the headings and the links of the language menus of a page; the
    bar holds one menu for wide screens and one inside the mobile menu. A
    menu is a <details>, which the browser opens without a script.
    """

    def __init__(self):
        """No part of the menu is read yet."""
        super().__init__()
        self.headings = []
        self.addresses = []
        self.links = {}
        self.names = {}
        self.link = None

    def handle_starttag(self, tag, attrs):
        """The heading of a menu or a link to a language opens."""
        attributes = dict(attrs)
        if tag == 'summary' and 'aria-label' in attributes:
            self.headings.append(attributes)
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
    assert len(parser.headings) == copies, 'menus: %s' % parser.headings
    assert all(heading == parser.headings[0] for heading in parser.headings)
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
    """The heading names the language in use, the list all the others."""
    address = {'home': '/', 'issue': issue.get_absolute_url(),
               'series': issue.series.get_absolute_url(),
               'active search': '/search/name/',
               'missing': '/no-such-page/'}[page]

    menu = _menu(client.get(address).content)

    others = {code: name for code, name in OWN_NAMES.items() if code != 'en'}
    assert list(menu.names.items()) == list(others.items())
    assert menu.headings[0]['aria-label'] == 'Language: English'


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
def test_heading_names_the_chosen_language(client, language):
    """The heading changes its name and English comes into the list."""
    menu = _menu(client.get('/privacy/?lang=%s' % language).content)

    assert menu.headings[0]['aria-label'].endswith(OWN_NAMES[language])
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
        'keywords': ['a&b c'], 'page': ['2'], 'country': ['us', 'it']}


@pytest.mark.django_db
def test_language_is_no_parameter_of_the_page(client):
    """The page reads its own parameters, in any way a view asks them."""
    request = client.get('/privacy/?a=1&lang=it&a=2&lang=de').wsgi_request

    assert request.LANGUAGE_CODE == 'de'
    assert request.GET.urlencode() == 'a=1&a=2'
    assert request.META['QUERY_STRING'] == 'a=1&a=2'
    assert request.get_full_path() == '/privacy/?a=1&a=2'


@pytest.mark.django_db
@pytest.mark.parametrize('query', ['', 'keywords=adventures'])
def test_choice_stays_in_the_query_preview(client, query):
    """The preview of the advanced query does not fall back to Classic."""
    address = '/search/advanced/preview/%s?%s' % (
        'results/' if query else '', query)
    link = _menu(client.get(address).content).links['it']

    chosen = _follow(client, address, link)

    assert chosen.status_code == 200
    assert chosen.wsgi_request.path == address.split('?')[0]
    assert chosen.wsgi_request.LANGUAGE_CODE == 'it'


@pytest.mark.django_db
def test_choice_keeps_the_default_filter_of_a_project(client):
    """The list of a project opens with its own publisher, as before."""
    response = client.get('/projects/issues_with_several_covers/?lang=it')

    assert response.status_code == 200
    assert response.context['query_string'] == 'publisher=709'


@pytest.mark.django_db
def test_language_is_no_search_term(client, issue):
    """The results name the terms the reader wrote, not the language."""
    response = client.get(
        '/search/advanced/process/?target=issue&method=icontains&logic=False'
        '&order1=series&order2=date&order3=&series=Test&lang=it')

    assert response.status_code == 200
    assert response.context['used_search_terms'] == [('series', 'Test')]


@pytest.mark.django_db
def test_choice_keeps_the_address_changed_after_the_page_opened(client):
    """
    A search of the page to choose an object writes its words in the
    address without opening the page again: at every opening of the menu
    the links follow the address of that moment.
    The links to the start page, on the page of a form, stay as they are.
    """
    script = _script(render_to_string(
        'gcd/bits/tw_search_bar.html', request=client.get('/').wsgi_request))

    assert _node(OPEN_MENU, script,
                 ['', '?issue_number=1&lang=sv', '?issue_number=2'],
                 {'it': '?lang=it', 'de': '/?lang=de'}) == [
        ['http://site/page/?lang=it', 'http://site/?lang=de'],
        ['http://site/page/?issue_number=1&lang=it', 'http://site/?lang=de'],
        ['http://site/page/?issue_number=2&lang=it', 'http://site/?lang=de']]


ALL_OPEN = ['.navigation-menu', '.dropdown-menu', '.language-menu']


@pytest.mark.django_db
@pytest.mark.parametrize('event, pointer, place, still_open', [
    ('click', 'mouse', '', []),
    ('click', 'mouse', '.language-menu', ['.language-menu']),
    ('click', 'mouse', '.navigation-menu',
     ['.navigation-menu', '.dropdown-menu']),
    ('click', 'mouse', '.dropdown-toggle', []),
    ('pointerup', 'touch', '', []),
    ('pointerup', 'touch', '.language-menu', ALL_OPEN),
    ('pointerup', 'touch', '.navigation-menu', ALL_OPEN),
    ('pointerup', 'touch', '.dropdown-menu', ALL_OPEN),
    ('pointerup', 'touch', '.dropdown-toggle', ALL_OPEN),
    ('pointerup', 'touch', '.mobile-menu-button-gcd-md', ALL_OPEN),
    ('pointerup', 'mouse', '', ALL_OPEN),
])
def test_click_or_tap_outside_closes_the_menus(
        client, event, pointer, place, still_open):
    """
    A tap on the plain page gives no click in Safari on a phone, only the
    end of the touch. A button gets its click there too and turns its menu
    by it; the mouse closes the menus by its click only. The end of a touch
    inside a menu closes nothing: a list that closes moves the entries under
    it, and the click that follows would miss the entry of the finger.
    """
    script = _script(render_to_string(
        'gcd/bits/tw_search_bar.html', request=client.get('/').wsgi_request))

    assert _node(OUTSIDE, script, event, pointer, place) == still_open


@pytest.fixture
def italian(settings, tmp_path):
    """Makes an Italian catalog of the texts, '[it] ' before each."""
    def catalog(*texts):
        """The catalog takes the place of the folder locale."""
        _catalog(texts, tmp_path)
        settings.LOCALE_PATHS = [str(tmp_path)]
    return catalog


def _catalog(texts, tmp_path):
    """Compile the Italian catalog of the texts."""
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    for text in texts:
        catalog.append(polib.POEntry(msgid=text, msgstr='[it] ' + text))
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))


@pytest.mark.django_db
def test_name_search_is_in_the_language(client, italian):
    """The tabs, the field and the title of the name search are marked."""
    texts = ['Barcode', 'Characters', 'Creators', 'Groups', 'ISBN',
             'Printers', 'Publishers', 'Story Arcs', 'Search:', 'Search',
             'Begin Typing To Search...', 'Searching...']
    italian(*texts)

    content = client.get('/creator/search/?lang=it').content.decode()

    shown = re.findall(r'\[it\] ([^<"\n]+)', content)
    assert sorted(shown) == sorted(texts)
    page = client.get('/search/name/?lang=it').content.decode()
    title = re.search(r'<title>(.*?)</title>', page, re.S).group(1)
    assert title.split() == ['GCD', '::', '[it]', 'Search']


@pytest.mark.django_db
def test_heading_says_language_in_the_language(client, italian):
    """A screen reader hears what the button is for, in Italian."""
    italian('Language')

    menu = _menu(client.get('/privacy/?lang=it').content)

    assert menu.headings[0]['aria-label'] == '[it] Language: Italiano'


NAME_SEARCHES = {
    'barcode': 'Barcode', 'character': 'Characters', 'creator': 'Creators',
    'group': 'Groups', 'isbn': 'ISBN', 'printer': 'Printers',
    'publisher': 'Publishers', 'story_arc': 'Story Arcs'}


def _first_request(content):
    """The address that the name search asks for when it opens."""
    return unescape(re.search(
        r'id="tabs"\s+hx-get="([^"]*)"', content.decode()).group(1))


@pytest.mark.django_db
@pytest.mark.parametrize('tab', NAME_SEARCHES)
def test_name_search_opens_again_with_its_tab_and_word(client, tab):
    """The address brings back the tab, the word and, once, the results."""
    word = 'a&b "c"+/é'
    page = client.get('/search/name/', {
        'tab': tab, 'search': word, 'lang': 'it'})

    address = _first_request(page.content)
    assert address.split('?')[0] == '/%s/search/' % tab
    response = client.get(address)
    content = response.content.decode()

    assert response.wsgi_request.GET['search'] == word
    field = re.search(r'<input [^>]*name="search".*?>', content, re.S).group()
    assert unescape(re.search(r'value="([^"]*)"', field).group(1)) == word
    assert 'hx-post="/%s/search/"' % tab in field
    assert 'hx-trigger="keyup changed delay:500ms, load"' in field


@pytest.mark.django_db
@pytest.mark.parametrize('query', ['', '?tab=', '?tab=/evil/', '?tab=xx'])
def test_name_search_opens_on_the_creators(client, query):
    """Without a tab of the page it opens as before and asks no results."""
    address = _first_request(client.get('/search/name/' + query).content)
    assert address.split('?')[0] == '/creator/search/'

    content = client.get(address).content.decode()

    assert 'hx-trigger="keyup changed delay:500ms"' in content
    assert 'value=""' in content


@pytest.mark.django_db
@pytest.mark.parametrize('tab, name', NAME_SEARCHES.items())
def test_open_tab_has_its_own_colour(client, tab, name):
    """Only the tab in use is darker than the others."""
    content = client.get('/%s/search/' % tab).content.decode()

    dark = [link for link in re.findall(r'<a .*?</a>', content, re.S)
            if re.search(r'[\s"]bg-blue-200', link)]
    assert len(dark) == 1
    assert '>%s<' % name in dark[0]


@pytest.mark.django_db
def test_address_follows_the_name_search(client):
    """
    The word is in the address when its results are asked for, the tab when
    it opens: the links of the language menu keep both.
    """
    content = client.get('/search/name/').content.decode()
    script = _script(content[content.index('id="tabs"'):])

    asks, opens = 'htmx:beforeRequest', 'htmx:afterSwap'
    assert _node(NAME_SEARCH, script, '?lang=it', [
        [opens, 'creator', ''], [asks, 'creator', 'a&b'],
        [opens, 'creator', 'a&b'], [asks, 'creator', ''],
        [opens, 'story_arc', ''], [asks, 'story_arc', 'Zagor']]) == [
        '?lang=it&tab=creator', '?lang=it&tab=creator&search=a%26b',
        '?lang=it&tab=creator&search=a%26b', '?lang=it&tab=creator',
        '?lang=it&tab=story_arc', '?lang=it&tab=story_arc&search=Zagor']


@pytest.mark.django_db
@pytest.mark.parametrize('language, name', [
    ('fr', 'Français'), ('es', 'Español')])
def test_page_in_a_language_outside_the_list(client, language, name):
    """The heading names the language of the page, the list all the six."""
    menu = _menu(client.get('/privacy/?lang=%s' % language).content)

    assert menu.headings[0]['aria-label'].endswith(': ' + name)
    assert list(menu.names.items()) == list(OWN_NAMES.items())


@pytest.mark.django_db
@pytest.mark.parametrize('language, in_use', [
    ('pt-br', 'pt'), ('de-at', 'de'), ('en-gb', 'en')])
def test_regional_code_is_the_language_of_the_site(client, language, in_use):
    """Brazilian Portuguese shows the Portuguese texts, and says so."""
    menu = _menu(client.get('/privacy/?lang=%s' % language).content)

    assert menu.headings[0]['aria-label'].endswith(': ' + OWN_NAMES[in_use])
    assert set(menu.names) == set(OWN_NAMES) - {in_use}


@pytest.mark.django_db
def test_regional_code_of_another_language_has_its_own_name(client):
    """Simplified Chinese is no language of the site: the list has all."""
    menu = _menu(client.get('/privacy/?lang=zh-hans').content)

    assert menu.headings[0]['aria-label'].endswith(': 简体中文')
    assert set(menu.names) == set(OWN_NAMES)


@pytest.mark.django_db
def test_page_in_an_unknown_language_is_in_english(client):
    """No text has a translation into a language that does not exist."""
    menu = _menu(client.get('/privacy/?lang=xx').content)

    assert menu.headings[0]['aria-label'] == 'Language: English'
    assert 'en' not in menu.names


@pytest.mark.django_db
def test_list_pushes_down_the_mobile_menu(client):
    """In the mobile menu the list covers nothing, in the bar it floats."""
    content = client.get('/').content.decode()

    lists = re.findall(r'<details class="language-menu.*?</summary>\s*'
                       r'<div([^>]*)>', content, re.S)

    assert ['absolute' in attributes for attributes in lists] == [False, True]


@pytest.mark.django_db
def test_log_out_keeps_the_language(client, admin_user):
    """The language lasts for the whole visit, also after the log out."""
    client.force_login(admin_user)
    client.get('/privacy/?lang=de')

    response = client.post('/accounts/logout/', {'next': '/privacy/'})

    assert response.status_code == 302
    following = client.get('/privacy/').wsgi_request
    assert following.user.is_anonymous
    assert following.LANGUAGE_CODE == 'de'


@pytest.mark.django_db
def test_log_out_without_a_choice_starts_no_session(client, admin_user):
    """The log out of a reader in English leaves no session behind."""
    client.force_login(admin_user)

    client.post('/accounts/logout/', {'next': '/privacy/'})

    assert not client.session.keys()


def test_search_engines_read_each_page_once():
    """robots.txt leaves out the languages of a page, not of the start page."""
    lines = render_to_string('robots.txt').splitlines()
    lines = lines[lines.index('User-agent: *'):]
    rules = [line.split(': ')[1] for line in lines
             if line.startswith('Disallow: ')]

    def left_out(address):
        """A rule for all the robots matches the address."""
        return any(re.match(re.escape(rule).replace(r'\*', '.*'), address)
                   for rule in rules)

    assert left_out('/series/1/?lang=it')
    assert left_out('/search/?query=a&sort=alpha&lang=it')
    assert not left_out('/series/1/')
    assert not left_out('/series/1/?page=2')
    assert not left_out('/?lang=it')


@pytest.mark.django_db
def test_search_engines_find_the_start_pages(client):
    """Only the menu links to them, and a robot may follow its links."""
    content = client.get('/').content.decode()

    assert 'href="?lang=it"' in content
    assert 'nofollow' not in content


@pytest.mark.django_db
def test_page_of_a_post_goes_to_the_start_page(client):
    """The answer to a form cannot be opened again by its address."""
    response = client.post('/accounts/login/?next=/privacy/',
                           {'username': 'nobody', 'password': 'wrong'})
    assert response.status_code == 200

    assert _menu(response.content).links['it'] == '/?lang=it'


def test_no_menu_without_a_request():
    """Without a request no language is in use and no page can open again."""
    assert not render_to_string('gcd/bits/language_menu.html').strip()


@pytest.mark.django_db
def test_back_to_english(client):
    """English is in the list of every other language and ends the choice."""
    client.get('/?lang=de')
    link = _menu(client.get('/').content).links['en']

    start_page = _follow(client, '/', link)

    assert start_page.context['language'] is None, 'no counts of English'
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
