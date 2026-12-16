"""The privacy, award history and calendar pages, on the Tailwind base."""

import copy
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.messages.storage.cookie import CookieStorage
from django.template import Context, Template
from django.urls import reverse

from apps.gcd.views.search_haystack import SEARCH_DEFAULTS_COOKIE

# The three pages, each a template shown as it is.
PAGES = ('/privacy/', '/gcd_history_award/', '/calendar/')

# The text of the award page, edited on the site with templatesadmin.
AWARD = 'managed_content/gcd/en/gcd_history_award.html'

# The banners that the bases of the site show with templatesadmin.
BANNERS = ('managed_content/gcd/messages/special_banner.html',
           'managed_content/gcd/messages/survey_banner.html')

# The GCD's calendar on Google Calendar, shown in the page.
CALENDAR = ('<iframe src="https://www.google.com/calendar/embed?src=comics.org'
            '_v62prlv9dp79hbjt4du2unqmks%40group.calendar.google.com'
            '&ctz=GMT"')

# The folder of the project, to read its templates and code.
ROOT = Path(__file__).resolve().parents[3]

# The outside hosts that pages of www, my and beta.comics.org load, as seen
# in a browser (#991), and the service the server asks at registration.
# A fixed list is still needed: static.cloudflareinsights.com is added by
# Cloudflare at the edge, calendar.google.com is the redirect of the
# calendar frame, www.gstatic.com is loaded by the reCAPTCHA script and
# usercheck.com is asked by the server; none of them is in any HTML the
# code renders.
OUTSIDE_HOSTS = ('static.cloudflareinsights.com', 'www.paypal.com',
                 'www.google.com/calendar', 'calendar.google.com',
                 'www.google.com/recaptcha', 'www.gstatic.com',
                 'fonts.googleapis.com', 'fonts.gstatic.com',
                 'usercheck.com', 'unpkg.com', 'cdn.jsdelivr.net',
                 'cdnjs.cloudflare.com', 'stackpath.bootstrapcdn.com')

# Pages built by package templates that the site serves: reCAPTCHA on
# the two forms, drf-spectacular's two API documentation pages.
PACKAGE_PAGES = ('/accounts/register/', '/contact/',
                 '/api/v2/schema/redoc/', '/api/v2/schema/swagger-ui/')

# The outside host of a file that a tag loads; an <a href> loads nothing.
LOADED_HOST = (r'<(?:script|link|iframe|img)\b[^>]*?\b(?:src|href)='
               r'["\']https?://([^/"\'{]+)')


def _page(client, url):
    """The text of the page, with its white space collapsed."""
    response = client.get(url)
    assert response.status_code == 200
    return ' '.join(response.content.decode().split())


@pytest.fixture
def managed_content(settings, tmp_path):
    """
    Turn templatesadmin on, with its templates empty in a folder searched
    before the site's template folders.
    """
    templates = copy.deepcopy(settings.TEMPLATES)
    templates[0]['DIRS'] = [str(tmp_path)] + templates[0]['DIRS']
    settings.TEMPLATES = templates
    settings.USE_TEMPLATESADMIN = True
    for name in (AWARD,) + BANNERS:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('', encoding='utf-8')
    return tmp_path


@pytest.mark.django_db
@pytest.mark.parametrize('url', PAGES)
def test_page_is_on_the_tailwind_base(client, url):
    """The page is built on the Tailwind base, with its search bar."""
    response = client.get(url)
    assert response.status_code == 200
    names = {template.name for template in response.templates}
    assert 'gcd/tw_base_view.html' in names
    assert 'gcd/bits/tw_search_bar.html' in names
    assert 'gcd/base_view.html' not in names


@pytest.mark.django_db
def test_privacy_page_keeps_its_texts_and_links(client):
    """The privacy policy keeps its headings and its two links."""
    page = _page(client, reverse('privacy'))
    assert '<title>GCD Privacy Policy</title>' in page
    assert '<h1>Privacy Policy</h1>' in page
    assert '<h3>Cookies</h3>' in page
    assert ('<a href="%s">profile page</a>' % reverse('default_profile')
            in page)
    assert '<a href="mailto:contact@comics.org">email us</a>' in page


@pytest.mark.django_db
def test_privacy_page_names_the_outside_services(client):
    """
    The privacy policy has a section on the outside services and names
    each outside host that the pages load (#991).
    """
    page = _page(client, reverse('privacy'))
    assert '<h3>Outside Services</h3>' in page
    for host in OUTSIDE_HOSTS:
        assert host in page, host


@pytest.mark.django_db
def test_privacy_page_names_the_cookies_of_the_site(client):
    """
    The privacy policy names each cookie of the site, with the names
    taken from the settings and the code that set them.
    """
    page = _page(client, reverse('privacy'))
    for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME,
                 CookieStorage.cookie_name, SEARCH_DEFAULTS_COOKIE):
        assert '<li>%s: ' % name in page, name


@pytest.mark.django_db
def test_privacy_page_names_every_outside_host_of_the_templates(client):
    """
    Every outside host that a template of the repository loads a file
    from (src or href of a script, link, iframe or img tag) is named on
    the privacy policy.
    """
    hosts = set()
    for folder in (ROOT / 'templates', ROOT / 'apps'):
        for path in folder.rglob('*.html'):
            text = path.read_text(encoding='utf-8')
            hosts.update(re.findall(LOADED_HOST, text))
    assert hosts
    page = _page(client, reverse('privacy'))
    for host in sorted(hosts):
        assert host in page, (
            'a template loads %s: name it on the privacy page' % host)


@pytest.mark.django_db
def test_privacy_page_names_every_cookie_the_code_sets(client):
    """
    Every cookie that the code of the apps sets, with set_cookie,
    set_signed_cookie or cookies[...] =, is named on the privacy policy.
    """
    cookies = set()
    for path in (ROOT / 'apps').rglob('*.py'):
        if 'tests' in path.parts or 'migrations' in path.parts:
            continue
        text = path.read_text(encoding='utf-8')
        arguments = (
            re.findall(r'\.set_(?:signed_)?cookie\(\s*([^,)\s]+)', text)
            + re.findall(r'\.cookies\[\s*([^\]\s]+)\s*\]\s*=(?!=)', text))
        for argument in arguments:
            if argument[0] in '\'"':
                cookies.add(argument.strip('\'"'))
                continue
            found = re.search(r'^%s = [\'"]([^\'"]+)[\'"]' % argument,
                              text, re.M)
            assert found, ('cannot read the cookie name %s in %s'
                           % (argument, path))
            cookies.add(found.group(1))
    assert cookies
    page = _page(client, reverse('privacy'))
    for cookie in sorted(cookies):
        assert '<li>%s: ' % cookie in page, (
            'the code sets the cookie %s: name it on the privacy page'
            % cookie)


@pytest.mark.django_db
def test_privacy_page_names_every_outside_host_of_the_package_pages(client):
    """
    Every outside host that the HTML of a package template served by the
    site loads a file from is named on the privacy policy: the reCAPTCHA
    widget, the API documentation pages and the Bootstrap tags of
    my.comics.org.
    """
    built = {}
    for url in PACKAGE_PAGES:
        response = client.get(url, HTTP_ACCEPT='text/html')
        assert response.status_code == 200, url
        built[url] = response.content.decode()
    built['bootstrap3'] = Template(
        '{% load bootstrap3 %}{% bootstrap_css %}'
        '{% bootstrap_javascript jquery=1 %}').render(Context())
    page = _page(client, reverse('privacy'))
    found = set()
    for source, text in built.items():
        for host in re.findall(LOADED_HOST, text):
            if host == 'testserver' or host.endswith('comics.org'):
                continue
            found.add(host)
            assert host in page, (
                '%s loads %s: name it on the privacy page' % (source, host))
    assert found


@pytest.mark.django_db
def test_award_page_without_managed_content(client):
    """Without templatesadmin the award page shows its placeholder."""
    page = _page(client, reverse('gcd_history_award'))
    assert '<title> GCD :: Comics History Award </title>' in page
    assert 'placeholder text' in page


@pytest.mark.django_db
def test_award_page_shows_the_managed_content(client, managed_content):
    """With templatesadmin the award page shows the text edited there."""
    (managed_content / AWARD).write_text(
        '<h2>Some Award</h2>', encoding='utf-8')
    page = _page(client, reverse('gcd_history_award'))
    assert '<h2>Some Award</h2>' in page
    assert 'placeholder text' not in page


@pytest.mark.django_db
def test_calendar_page_shows_the_calendar(client):
    """The calendar page shows the GCD's Google Calendar."""
    page = _page(client, '/calendar/')
    assert '<title> GCD :: Calendar </title>' in page
    assert CALENDAR in page
