# -*- coding: utf-8 -*-
"""The overview of the data projects, a page on the Tailwind base."""

import re

import pytest

from django.urls import reverse

# The saved search of the stories with the type filler (type 9).
FILLER = ('https://www.comics.org/search/advanced/process/'
          '?target=sequence&method=icontains&logic=False&')

WIKI = 'https://docs.comics.org/wiki/Special_Projects'


@pytest.fixture
def overview(client, db):
    """The overview of the data projects as a visitor gets it."""
    response = client.get(reverse('projects_toc'))
    assert response.status_code == 200
    return response


def link_list(response):
    """
    The address and the text of each link in the link list of the
    Tailwind pages, an empty list when the page has no such list.
    """
    found = re.search(
        r'<ul class="object-page-link-list ps-8 columns-1">(.*?)</ul>',
        response.content.decode(), re.S)
    if not found:
        return []
    return [(href, ' '.join(text.split())) for href, text in
            re.findall(r'<a href="([^"]+)">(.*?)</a>', found.group(1),
                       re.S)]


def test_page_is_built_on_the_tailwind_base(overview):
    """The page extends the Tailwind base, with its search bar."""
    names = {template.name for template in overview.templates}
    assert 'gcd/tw_base_view.html' in names
    assert 'gcd/bits/tw_search_bar.html' in names
    assert 'gcd/base_view.html' not in names


def test_page_keeps_its_title_and_heading(overview):
    """The title of the window and the heading are those of before."""
    page = ' '.join(overview.content.decode().split())
    assert '<title> GCD :: Projects Overview </title>' in page
    assert '<h2> Overview of Current Data Projects </h2>' in page


def test_list_keeps_its_four_links(overview):
    """The two lists, the saved search and the wiki page, in this order."""
    links = link_list(overview)
    assert [text for href, text in links] == [
        'Issues with several covers to move to variants',
        'Series whose country is not the country of their publisher',
        'Stories with type filler',
        'Special projects page in the wiki']
    assert links[0][0] == reverse('issues_with_several_covers')
    assert links[1][0] == reverse('series_with_other_country')
    assert links[2][0].startswith(FILLER)
    assert '&type=9&' in links[2][0]
    assert links[3][0] == WIKI
