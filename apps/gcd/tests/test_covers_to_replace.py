# -*- coding: utf-8 -*-
"""The list of the covers marked for replacement, a Tailwind cover grid."""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.stddata.models import Country, Language

PAGE = '/covers_to_replace/'
LETTER_PAGE = '/covers_to_replace/with/A/'

# The bar above and below the list: the count and what is listed.
HEADING = ('<div class="flex-1 font-bold text-lg"> 1 to 2 of 2 covers '
           'marked for replacement </div>')
LETTER_HEADING = ('<div class="flex-1 font-bold text-lg"> 1 to 1 of 1 cover '
                  'marked for replacement for series starting with A </div>')

# The line above the grid that says where its links lead.
INFO = ('A click on the cover leads to the large cover view, a click on the '
        'issue name to the issue data, or one can replace the cover '
        'directly.')

# The columns the header of the grid sorts by.
SORT_KEYS = ('issue', 'publisher', 'publication_date', 'on_sale_date')


@pytest.fixture
def publisher(db):
    """The publisher of the series of the covers."""
    country = Country.objects.get_or_create(
        id=962, defaults={'code': 'r6', 'name': 'Testland R'})[0]
    return Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990)


def _covers(publisher, name, *marks):
    """A series named `name`, one issue per mark, each with one cover."""
    language = Language.objects.get_or_create(
        id=962, defaults={'code': 'r7', 'name': 'Testish R'})[0]
    series = Series.objects.create(
        name=name, sort_name=name, year_began=1990,
        country=publisher.country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=True,
        publication_dates='1990')
    covers = []
    for number, marked in enumerate(marks, 1):
        issue = Issue.objects.create(
            number=str(number), series=series, sort_code=number,
            publication_date='1990', key_date='1990-%02d-00' % number)
        covers.append(Cover.objects.create(issue=issue, marked=marked))
    return covers


@pytest.fixture
def covers(publisher):
    """A marked cover in two series, and in the first a cover not marked."""
    alpha, unmarked = _covers(publisher, 'Alpha Series', True, False)
    beta = _covers(publisher, 'Beta Series', True)[0]
    return {'alpha': alpha, 'beta': beta, 'unmarked': unmarked}


def _get(client, path):
    """The response to `path` and its text with the white space collapsed."""
    response = client.get(path)
    assert response.status_code == 200
    return response, ' '.join(response.content.decode().split())


def _issue_link(cover):
    """The link of the issue of `cover`, as an attribute."""
    return 'href="%s"' % cover.issue.get_absolute_url()


def test_page_is_a_tailwind_grid(client, covers):
    """The page is built on the Tailwind base, with the cover grid."""
    response = client.get(PAGE)
    names = {template.name for template in response.templates}
    assert 'gcd/tw_base_view.html' in names
    assert 'gcd/search/tw_list_header.html' in names
    assert 'gcd/bits/tw_sortable_grid.html' in names
    assert 'gcd/base_view.html' not in names


def test_title_stays(client, covers):
    """The browser tab keeps the title of the page."""
    page = _get(client, PAGE)[1]
    assert re.search(r'<title>\s*GCD :: Covers To Replace\s*</title>', page)


def test_bars_count_the_marked_covers(client, covers):
    """Above and below the grid a bar counts the marked covers."""
    page = _get(client, PAGE)[1]
    assert page.count(HEADING) == 2


def test_only_marked_covers_listed(client, covers):
    """The marked covers are listed in series order, the others are not."""
    page = _get(client, PAGE)[1]
    assert _issue_link(covers['unmarked']) not in page
    assert (page.index(_issue_link(covers['alpha'])) <
            page.index(_issue_link(covers['beta'])))


def test_cover_leads_to_its_large_view(client, covers):
    """A click on a cover opens the large view of the cover."""
    page = _get(client, PAGE)[1]
    for name in ('alpha', 'beta'):
        url = reverse('issue_cover_view',
                      kwargs={'issue_id': covers[name].issue_id, 'size': 4})
        assert 'href="%s"' % url in page


def test_each_cover_has_its_replace_button(client, covers):
    """Each cover has a button that uploads its replacement."""
    page = _get(client, PAGE)[1]
    for name in ('alpha', 'beta'):
        url = reverse('replace_cover', kwargs={'cover_id': covers[name].id})
        assert ('<a class="btn-blue-editing" href="%s">Upload Replacement '
                'Cover</a>' % url) in page
    assert 'Add / Replace Cover' not in page


def test_publisher_is_a_link(client, covers):
    """Each cover names its publisher with a link to it."""
    page = _get(client, PAGE)[1]
    link = '<a href="%s">Test Publisher</a>' % (
        covers['alpha'].issue.series.publisher.get_absolute_url())
    assert page.count(link) == 2


def test_info_line_stays(client, covers):
    """The line that explains the links of a cover is kept."""
    page = _get(client, PAGE)[1]
    assert INFO in page


def test_letters_lead_to_the_series_by_letter(client, covers):
    """Above and below the grid each letter leads to its series."""
    page = _get(client, PAGE)[1]
    for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
        link = 'href="%swith/%s/"' % (PAGE, letter)
        assert page.count(link) == 2
    assert 'all marked covers' not in page


def test_letter_page_lists_its_series(client, covers):
    """A letter lists its series, with a way back to all marked covers."""
    page = _get(client, LETTER_PAGE)[1]
    assert page.count(LETTER_HEADING) == 2
    assert _issue_link(covers['alpha']) in page
    assert _issue_link(covers['beta']) not in page
    back = 'href="%s">all marked covers</a>' % PAGE
    assert page.count(back) == 2
    assert 'href="%s"' % LETTER_PAGE not in page
    assert 'href="%swith/B/"' % PAGE in page


def test_header_sorts_the_grid(client, covers):
    """The header of the grid sorts it; by issue down, Beta comes first."""
    page = _get(client, PAGE)[1]
    for key in SORT_KEYS:
        assert 'href="?sort=%s"' % key in page
    page = _get(client, PAGE + '?sort=-issue')[1]
    assert (page.index(_issue_link(covers['beta'])) <
            page.index(_issue_link(covers['alpha'])))


def test_pages_of_fifty_covers(client, publisher):
    """The grid shows fifty covers a page, with a link to the next one."""
    _covers(publisher, 'Long Series', *([True] * 51))
    page = _get(client, PAGE)[1]
    assert ('<div class="flex-1 font-bold text-lg"> 1 to 50 of 51 covers '
            'marked for replacement </div>') in page
    assert 'page=2"' in page


def test_queries_do_not_grow_with_the_covers(client, publisher):
    """The page reads the same number of queries for more covers."""
    _covers(publisher, 'Some Series', True, True)
    with CaptureQueriesContext(connection) as two:
        _get(client, PAGE)
    _covers(publisher, 'Other Series', True, True, True)
    with CaptureQueriesContext(connection) as five:
        _get(client, PAGE)
    assert len(five) == len(two)


@pytest.mark.parametrize('sort', ('',) + SORT_KEYS + tuple(
    '-' + key for key in SORT_KEYS))
def test_sort_ends_with_the_cover_id(client, covers, sort):
    """
    The query that sorts the covers ends its order with the id of the
    cover, ascending in both directions of a sort, so that covers with the
    same sort values always come in the same order.
    """
    with CaptureQueriesContext(connection) as queries:
        _get(client, PAGE + ('?sort=%s' % sort if sort else ''))

    [order] = [match.group(1) for match in
               (re.search(r' FROM `gcd_cover` .* ORDER BY (.+) LIMIT ',
                          query['sql']) for query in queries)
               if match]
    keys = order.split(', ')
    assert len(keys) > 1
    assert keys[-1] == '`gcd_cover`.`id` ASC', order
    assert order.count('`gcd_cover`.`id`') == 1
