# -*- coding: utf-8 -*-
"""
The filters of the covers marked for replacement (issue #1191).

The page /covers_to_replace/ gets the Country, Language and Publisher
filters that the covers uploaded on a day already have: the filters narrow
the list and its count, offer only values of the marked covers, and are
kept by the letter links and the page links.
"""

import html
import re
from urllib.parse import parse_qs, urljoin, urlsplit

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.stddata.models import Country, Language

PAGE = '/covers_to_replace/'
FIELDS = ('country', 'language', 'publisher')
LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'


def _place(tag):
    """A country, a language and a publisher of that country for `tag`."""
    country = Country.objects.create(code='q%s' % tag,
                                     name='Testland %s' % tag)
    language = Language.objects.create(code='q%s' % tag,
                                       name='Testish %s' % tag)
    publisher = Publisher.objects.create(
        name='Test Publisher %s' % tag, country=country, year_began=1990)
    return {'country': country, 'language': language,
            'publisher': publisher}


def _covers(place, name, *marks):
    """A series `name` of `place`, one issue per mark, each with a cover."""
    series = Series.objects.create(
        name=name, sort_name=name, year_began=1990,
        country=place['country'], language=place['language'],
        publisher=place['publisher'], is_comics_publication=True,
        has_gallery=True, publication_dates='1990')
    covers = []
    for number, marked in enumerate(marks, 1):
        issue = Issue.objects.create(
            number=str(number), series=series, sort_code=number,
            publication_date='1990', key_date='1990-%02d-00' % (
                number % 12 + 1))
        covers.append(Cover.objects.create(issue=issue, marked=marked))
    return covers


@pytest.fixture
def places(db):
    """Three places; the third one only has a cover that is not marked."""
    return {tag: _place(tag) for tag in ('1', '2', '3')}


@pytest.fixture
def covers(places):
    """
    Marked covers: Alpha One and Beta Three of place 1, Alpha Two of
    place 2; an unmarked cover of place 3.
    """
    return {
        'alpha_one': _covers(places['1'], 'Alpha One', True)[0],
        'alpha_two': _covers(places['2'], 'Alpha Two', True)[0],
        'beta_three': _covers(places['1'], 'Beta Three', True)[0],
        'unmarked': _covers(places['3'], 'Gamma Four', False)[0],
    }


def _get(client, path, params=None):
    """The response to `path` with `params` and its collapsed text."""
    response = client.get(path, params or {})
    assert response.status_code == 200
    return response, ' '.join(response.content.decode().split())


def _count(page):
    """The number of covers that the bar above the list counts."""
    found = re.search(r'of (\d+) covers? marked for replacement', page)
    assert found, 'no count of the marked covers on the page'
    return int(found.group(1))


def _listed(page, cover):
    """Whether the link of the issue of `cover` is on the page."""
    return 'href="%s"' % cover.issue.get_absolute_url() in page


def _choice(field, value):
    """The checkbox of the filter `field` for the object `value`."""
    return 'name="%s" value="%d"' % (field, value.id)


def _hrefs(page, pattern, base=''):
    """
    The links of the page whose path matches `pattern`, unescaped and
    resolved against `base`, the URL of the page, as a browser does.
    """
    links = [urljoin(base, html.unescape(href))
             for href in re.findall(r'href="([^"]*)"', page)]
    return [link for link in links
            if re.fullmatch(pattern, urlsplit(link).path)]


def test_filter_form_on_the_page(client, covers, places):
    """The page shows the Country, Language and Publisher filter form."""
    page = _get(client, PAGE)[1]
    assert 'Filter Results' in page
    for field in FIELDS:
        assert _choice(field, places['1'][field]) in page
        assert _choice(field, places['2'][field]) in page


def test_filter_form_on_the_letter_page(client, covers, places):
    """The page of the series of one letter shows the filter form too."""
    page = _get(client, PAGE + 'with/A/')[1]
    for field in FIELDS:
        assert _choice(field, places['1'][field]) in page
        assert _choice(field, places['2'][field]) in page


@pytest.mark.parametrize('field', FIELDS)
def test_filter_narrows_list_and_count(client, covers, places, field):
    """Each filter keeps only the marked covers that match it."""
    page = _get(client, PAGE, {field: places['1'][field].id})[1]
    assert _listed(page, covers['alpha_one'])
    assert _listed(page, covers['beta_three'])
    assert not _listed(page, covers['alpha_two'])
    assert _count(page) == 2


def test_filter_with_several_values(client, covers, places):
    """
    Several values of one filter keep the covers of each value and drop
    a marked cover of another value.
    """
    other = _covers(places['3'], 'Gamma Five', True)[0]
    page = _get(client, PAGE, {'country': [places['1']['country'].id,
                                           places['2']['country'].id]})[1]
    assert _count(page) == 3
    for name in ('alpha_one', 'alpha_two', 'beta_three'):
        assert _listed(page, covers[name])
    assert not _listed(page, other)


def test_filters_combine(client, covers, places):
    """Two filters together keep the covers that match both."""
    page = _get(client, PAGE, {
        'country': [places['1']['country'].id, places['2']['country'].id],
        'publisher': places['2']['publisher'].id})[1]
    assert _count(page) == 1
    assert _listed(page, covers['alpha_two'])
    assert not _listed(page, covers['alpha_one'])


def test_country_is_the_country_of_the_series(client, places):
    """
    The country filter takes the country of the cover's series, not the
    country of the series' publisher.
    """
    abroad = _covers({'country': places['2']['country'],
                      'language': places['1']['language'],
                      'publisher': places['1']['publisher']},
                     'Delta Abroad', True)[0]
    page = _get(client, PAGE, {'country': places['2']['country'].id})[1]
    assert _listed(page, abroad)
    page = _get(client, PAGE, {'country': places['1']['country'].id})[1]
    assert not _listed(page, abroad)


def test_no_filter_lists_all_marked_covers(client, covers):
    """Without a filter the page lists every marked cover, as before."""
    page = _get(client, PAGE)[1]
    assert _count(page) == 3
    for name in ('alpha_one', 'alpha_two', 'beta_three'):
        assert _listed(page, covers[name])
    assert not _listed(page, covers['unmarked'])


def test_choices_only_from_marked_covers(client, covers, places):
    """The choices hold the values of the marked covers, not the others."""
    page = _get(client, PAGE)[1]
    for field in FIELDS:
        assert _choice(field, places['1'][field]) in page
        assert _choice(field, places['2'][field]) in page
        assert _choice(field, places['3'][field]) not in page


def test_choices_only_from_the_letter_page(client, covers, places):
    """On a letter page the choices hold the values of its covers only."""
    page = _get(client, PAGE + 'with/B/')[1]
    for field in FIELDS:
        assert _choice(field, places['1'][field]) in page
        assert _choice(field, places['2'][field]) not in page


def test_letter_links_keep_the_filter(client, covers, places):
    """Each letter link above and below the list keeps the filters set."""
    country = places['1']['country'].id
    publisher = places['1']['publisher'].id
    page = _get(client, PAGE, {'country': country,
                               'publisher': publisher})[1]
    links = _hrefs(page, r'%swith/[A-Z]/' % PAGE)
    assert {urlsplit(link).path[-2] for link in links} == set(LETTERS)
    for link in links:
        query = parse_qs(urlsplit(link).query)
        assert query.get('country') == [str(country)], link
        assert query.get('publisher') == [str(publisher)], link


def test_letter_narrows_the_filtered_list(client, covers, places):
    """A letter with a filter lists the series of the letter that match."""
    page = _get(client, PAGE + 'with/A/',
                {'country': places['2']['country'].id})[1]
    assert _count(page) == 1
    assert _listed(page, covers['alpha_two'])
    assert not _listed(page, covers['alpha_one'])
    assert not _listed(page, covers['beta_three'])


def test_page_links_keep_the_filter(client, places):
    """The pages of a filtered list keep the filter and its count."""
    _covers(places['1'], 'Long Series', *([True] * 51))
    _covers(places['2'], 'Other Series', True, True)
    country = places['1']['country'].id
    page = _get(client, PAGE, {'country': country})[1]
    assert _count(page) == 51
    links = [link for link in _hrefs(page, PAGE, base=PAGE)
             if parse_qs(urlsplit(link).query).get('page') == ['2']]
    assert links
    for link in links:
        query = parse_qs(urlsplit(link).query)
        assert query.get('country') == [str(country)], link
    page = _get(client, PAGE, {'country': country, 'page': 2})[1]
    assert '51 to 51 of 51 covers' in page


def test_queries_do_not_grow_with_the_filtered_covers(client, places):
    """
    With a filter set, the page reads the same number of queries for a
    few and for many marked covers, also when the covers bring more
    countries, languages and publishers to choose from.
    """
    country = places['1']['country'].id
    _covers(places['1'], 'Some Series', True, True)
    _get(client, PAGE, {'country': country})
    with CaptureQueriesContext(connection) as few:
        page = _get(client, PAGE, {'country': country})[1]
    assert _count(page) == 2
    _covers(places['1'], 'More Series', True, True, True)
    for tag in ('4', '5', '6'):
        _covers(_place(tag), 'Series %s' % tag, True, True)
    with CaptureQueriesContext(connection) as many:
        page = _get(client, PAGE, {'country': country})[1]
    assert _count(page) == 5
    assert len(many) == len(few)


def _no_choice(page):
    """Whether the page offers no Country, Language or Publisher box."""
    return not re.search(r'name="(%s)" value="\d+"' % '|'.join(FIELDS),
                         page)


def test_no_choices_on_a_letter_page_without_covers(client, covers,
                                                    places):
    """
    A letter page with no marked series offers no checkbox (point 3: the
    choices list only values of the page's marked covers, and the page
    has none). Place 3 has a publisher, a country and a language with no
    marked cover, so a form that offers every row is caught too.
    """
    page = _get(client, PAGE + 'with/Q/')[1]
    assert not _listed(page, covers['alpha_one'])
    assert _no_choice(page)


def test_no_choices_outside_the_page_with_a_filter(client, covers,
                                                   places):
    """
    A filter and a letter that match no cover offer no value outside the
    marked covers of the letter (point 3): the series of the country of
    place 2 do not start with B, place 3 has no marked cover.
    """
    page = _get(client, PAGE + 'with/B/',
                {'country': places['2']['country'].id})[1]
    assert not _listed(page, covers['alpha_two'])
    for tag in ('2', '3'):
        for field in FIELDS:
            assert _choice(field, places[tag][field]) not in page, (
                field, tag)


def test_all_covers_link_keeps_the_filter(client, covers, places):
    """
    On a letter page with a filter, the link to all the marked covers
    keeps the filter (point 4: the links of the page keep the filter set).
    """
    country = places['1']['country'].id
    base = PAGE + 'with/A/'
    page = _get(client, base, {'country': country})[1]
    links = _hrefs(page, PAGE, base=base)
    assert links, 'no link to all the marked covers'
    for link in links:
        query = parse_qs(urlsplit(link).query)
        assert query.get('country') == [str(country)], link


def test_letter_links_from_page_two(client, places):
    """
    From page 2 of a filtered list, the letter links keep the filter and
    do not carry page=2. This reads point 4: a letter narrows the
    filtered list, so it opens the first page of the narrowed list.
    """
    _covers(places['1'], 'Long Series', *([True] * 51))
    country = places['1']['country'].id
    page = _get(client, PAGE, {'country': country, 'page': 2})[1]
    assert '51 to 51 of 51 covers' in page
    links = _hrefs(page, r'%swith/[A-Z]/' % PAGE, base=PAGE)
    assert {urlsplit(link).path[-2] for link in links} == set(LETTERS)
    for link in links:
        query = parse_qs(urlsplit(link).query)
        assert query.get('country') == [str(country)], link
        assert 'page' not in query, link
