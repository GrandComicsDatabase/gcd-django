"""The privacy, award history and calendar pages, on the Tailwind base."""

import copy

import pytest
from django.urls import reverse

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
    """The privacy policy keeps its headings and its three links."""
    page = _page(client, reverse('privacy'))
    assert '<title>GCD Privacy Policy</title>' in page
    assert '<h1>Privacy Policy</h1>' in page
    assert '<h3>Cookies and Web Beacons</h3>' in page
    assert ('<a href="%s">profile page</a>' % reverse('default_profile')
            in page)
    assert '<a href="mailto:contact@comics.org">email us</a>' in page
    assert ('<a href="http://www.networkadvertising.org/choices">'
            'Network Advertising Initiative</a>' in page)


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
