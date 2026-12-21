# -*- coding: utf-8 -*-
"""
The pages of the results of a search show their texts in the language of
the page when the message file translates them, and the noun of a number
of items takes the form that the language has for that number.
"""
import html
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest.mock import patch

import polib
import pytest
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse
from django.utils import translation
from haystack.forms import FacetedSearchForm
from haystack.views import search_view_factory

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.views.search_haystack import (EverythingSearchView,
                                            PaginatedFacetedSearchView)
from apps.select.views import process_htmx_select_search
from apps.stddata.models import Country, Language

NAME = 'Search Translation Test'
# The languages of the tests, each with the plural rule of its message
# file and with the form that 0, 1, 2 and 5 items take: French counts none
# as one, Serbian has a form for 2 to 4, Japanese has one form.
TWO_FORMS = 'nplurals=2; plural=(n != 1);'
PLURALS = {
    'it': (TWO_FORMS, {0: 1, 1: 0, 2: 1, 5: 1}),
    'de': (TWO_FORMS, {0: 1, 1: 0, 2: 1, 5: 1}),
    'es': (TWO_FORMS, {0: 1, 1: 0, 2: 1, 5: 1}),
    'fr': ('nplurals=2; plural=(n > 1);', {0: 0, 1: 0, 2: 1, 5: 1}),
    'sr': ('nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && '
           'n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);',
           {0: 2, 1: 0, 2: 1, 5: 2}),
    'ja': ('nplurals=1; plural=0;', {0: 0, 1: 0, 2: 0, 5: 0}),
}
LANGUAGES = tuple(PLURALS)
COUNTS = [(language, count) for language in LANGUAGES
          for count in (0, 1, 2, 5)]
# The context of the nouns of the items of a list in the message file.
ITEMS = 'items of a list'
NOUNS = (('publisher', 'publishers'), ('series', 'series'),
         ('cover for issues', 'covers for issues'), ('object', 'objects'))
RANGE = '%(start)s to %(end)s of %(total)s %(noun)s'
NONE = 'No %(noun)s found.'
RESULTS = ("%(start)s to %(end)s of %(total)s result matching your search "
           "for '%(q)s'",
           "%(start)s to %(end)s of %(total)s results matching your search "
           "for '%(q)s'")
QUERY = "matching your query for '%(query)s'"
REFINE = ('Refine your query using an <a href="%(advanced_url)s?'
          '%(query_string)s">advanced query</a> or go to the <a href="'
          '%(search_url)s?q=%(search_term)s">standard search</a>.')
SUMMARY = ("Advanced search for %(shown_target)s with search method "
           "'%(shown_method)s', behavior '%(shown_logic)s' and the search "
           "terms:")
ENTER = ('Please enter the search word(s) in the box. The search is looking '
         'for exact matches for each word.')
TEXTS = (
    RANGE, NONE, QUERY, REFINE, SUMMARY, ENTER,
    'matching your <a href="#search_terms">query</a>', 'Series', 'Contains',
    'AND all fields', 'Filter Results', 'Search...', 'Type', 'Name', 'SERIES',
    'PUBLISHER', 'Sort:', 'Relevance', 'Date', 'All', 'Story', 'Issue',
    'Publisher', 'Printer', 'Creator', 'Country', 'Language', 'Sequence',
    'Feature', 'Year', 'Search', 'Filters', 'No results.',
    'Remember<br>Countries And Languages')


def _translated(language, text):
    """The test translation of a text in the message file of a language."""
    return '[%s] %s' % (language, text)


def _form(language, count, text):
    """
    The test translation of a text with a number, in the form that the
    language has for a count of items.
    """
    return '[%s form %d] %s' % (language, PLURALS[language][1][count], text)


class _TextParser(HTMLParser):
    """Reads the texts of a page that are not scripts or drawings."""

    def __init__(self):
        """Starts outside scripts and drawings, with no text read."""
        super().__init__()
        self.hidden_depth = 0
        self.texts = []

    def handle_starttag(self, tag, attrs):
        """Enters a script or a drawing."""
        if tag in ('script', 'style', 'svg'):
            self.hidden_depth += 1

    def handle_endtag(self, tag):
        """Leaves a script or a drawing."""
        if tag in ('script', 'style', 'svg') and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data):
        """Keeps a text outside scripts and drawings."""
        if not self.hidden_depth:
            self.texts.append(data)


def _text(page):
    """The text of a page as a reader sees it, with single spaces."""
    parser = _TextParser()
    parser.feed(page)
    return ' '.join(''.join(parser.texts).split())


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    The message file of each language of the tests holds a test translation
    of the texts, and one for each plural form of the language of the texts
    with a number; a page in that language uses it.
    """
    numbered = [(ITEMS, singular, plural) for singular, plural in NOUNS]
    numbered.append((None,) + RESULTS)
    for language, (rule, forms) in PLURALS.items():
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                            'Plural-Forms': rule}
        for text in TEXTS:
            catalog.append(polib.POEntry(
                msgid=text, msgstr=_translated(language, text)))
        for context, singular, plural in numbered:
            catalog.append(polib.POEntry(
                msgctxt=context, msgid=singular, msgid_plural=plural,
                msgstr_plural={
                    form: '[%s form %d] %s' % (language, form, singular)
                    for form in set(forms.values())}))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


def _country():
    """The country of the records of the tests."""
    return Country.objects.get_or_create(
        id=913, defaults={'code': 'q3', 'name': 'Testland T'})[0]


def _publisher(name=NAME):
    """A new publisher with a name."""
    return Publisher.objects.create(name=name, country=_country(),
                                    year_began=1965)


@pytest.fixture
def series(db):
    """A series named NAME of a publisher named NAME."""
    language = Language.objects.get_or_create(
        id=913, defaults={'code': 'q4', 'name': 'Testish T'})[0]
    return Series.objects.create(
        name=NAME, sort_name=NAME, year_began=1965, country=_country(),
        language=language, publisher=_publisher(),
        is_comics_publication=True, has_gallery=False,
        publication_dates='1965')


class _SearchEngine:
    """
    Stands in for the search engine, which the tests do not have: every
    search finds the given results.
    """

    query = SimpleNamespace(
        clean=str, backend=SimpleNamespace(include_spelling=False))

    def __init__(self, results):
        """Keeps the results that every search finds."""
        self.results = results

    def __getattr__(self, name):
        """Any refinement of a search leaves the results as they are."""
        return lambda *args, **kwargs: self

    def facet_counts(self):
        """The kinds of the results and no value to filter them by."""
        kinds = [result.model_name for result in self.results]
        fields = dict.fromkeys(
            ('country', 'language', 'publisher', 'type', 'feature'), [])
        fields['facet_model_name'] = [(kind, kinds.count(kind))
                                      for kind in sorted(set(kinds))]
        return {'fields': fields, 'dates': {'date': []}}

    def spelling_suggestion(self, query=None):
        """The engine suggests no other spelling."""
        return ''

    def __len__(self):
        """The number of results."""
        return len(self.results)

    def __getitem__(self, key):
        """The results of a page."""
        return self.results[key]


def _everything(rf, results, language,
                view_class=PaginatedFacetedSearchView):
    """
    The page of a search of everything that finds the results, in a
    language, with its character references resolved.
    """
    view = search_view_factory(
        view_class=view_class, form_class=FacetedSearchForm,
        template='search/tw_search.html',
        searchqueryset=_SearchEngine(results))
    request = rf.get('/searchNew/', {'q': 'test', 'sort': 'chrono'})
    request.user = AnonymousUser()
    with translation.override(language):
        response = view(request)
    assert response.status_code == 200
    return html.unescape(response.content.decode())


def _found(series, number):
    """A number of results of the search engine: a series, publishers."""
    results = [SimpleNamespace(model_name='series', object=series)]
    results += (number - 1) * [SimpleNamespace(model_name='publisher',
                                               object=series.publisher)]
    return results[:number]


def _name_search(client, name, language='en'):
    """The text of the page of a search of publishers by name."""
    response = client.get(
        reverse('publisher_by_name', kwargs={'publisher_name': name}),
        {'lang': language})
    assert response.status_code == 200
    return _text(html.unescape(response.content.decode()))


def _advanced_search(client, target, language='en'):
    """The text of the page of an advanced search in the series NAME."""
    response = client.get('/search/advanced/process/', {
        'target': target, 'method': 'icontains', 'series': NAME,
        'lang': language})
    assert response.status_code == 200
    return _text(html.unescape(response.content.decode()))


def _covers(series, count):
    """New issues of the series, as many as the count, each with a cover."""
    return [Cover.objects.create(issue=Issue.objects.create(
        series=series, number=str(number), sort_code=number))
        for number in range(count)]


@pytest.mark.parametrize('language', LANGUAGES)
def test_name_search_in_a_language(client, catalogs, series, language):
    """The heading of a search by name is in the language of the page."""
    text = _name_search(client, NAME, language)

    heading = _translated(language, RANGE) % {
        'start': 1, 'end': 1, 'total': 1,
        'noun': _form(language, 1, 'publisher')}
    query = _translated(language, QUERY) % {'query': NAME}
    assert '%s %s' % (heading, query) in text


@pytest.mark.parametrize(('language', 'count'), COUNTS)
def test_noun_of_a_list_takes_the_form_of_its_number(client, catalogs, db,
                                                     language, count):
    """
    The noun in the heading of a list, and in the sentence of a list with
    no rows, has the form of the language for the number of items.
    """
    for number in range(count):
        _publisher('%s %d' % (NAME, number))

    text = _name_search(client, NAME, language)

    noun = _form(language, count, 'publisher')
    assert _translated(language, RANGE) % {
        'start': min(count, 1), 'end': count, 'total': count,
        'noun': noun} in text
    assert (_translated(language, NONE) % {'noun': noun} in text) is (
        count == 0)


@pytest.mark.parametrize('language', LANGUAGES)
def test_advanced_search_in_a_language(client, catalogs, series, language):
    """
    The heading, the links to other searches and the summary of an
    advanced search are in the language of the page.
    """
    text = _advanced_search(client, 'series', language)

    heading = _translated(language, RANGE) % {
        'start': 1, 'end': 1, 'total': 1,
        'noun': _form(language, 1, 'series')}
    assert '%s %s' % (heading, _translated(
        language, 'matching your query')) in text
    assert _translated(language, (
        'Refine your query using an advanced query or go to the standard '
        'search.')) in text
    assert _translated(language, SUMMARY) % {
        'shown_target': _translated(language, 'Series'),
        'shown_method': _translated(language, 'Contains'),
        'shown_logic': _translated(language, 'AND all fields')} in text


@pytest.mark.parametrize('language', LANGUAGES)
def test_search_of_everything_in_a_language(rf, catalogs, series, language):
    """
    The search box, the sort links, the filters, the table and the help of
    a search of everything are in the language of the page.
    """
    page = _everything(rf, _found(series, 2), language)
    text = _text(page)

    def shown(*texts):
        """The texts in the language, as the page shows them in a row."""
        return ' '.join(_translated(language, text) for text in texts)

    assert 'placeholder="%s"' % shown('Search...') in page
    assert shown('All', 'Story', 'Issue', 'Series', 'Publisher', 'Printer',
                 'Creator', 'Relevance', 'Date', 'Sort:', 'Relevance') in text
    assert '%s | %s' % (shown('Relevance'), shown('Date')) in text
    assert '%s %s (0) %s (0) %s (0) %s (0) %s (0) %s (0)' % tuple(
        _translated(language, label) for label in (
            'Filter Results', 'Country', 'Language', 'Publisher', 'Sequence',
            'Feature', 'Year')) in text
    assert '%s [%s]' % (shown('Type', 'Name'), shown('SERIES')) in text
    assert '[%s]' % shown('PUBLISHER') in text
    assert shown(ENTER) in text


@pytest.mark.parametrize(('language', 'count'), COUNTS)
def test_number_of_results_takes_the_form_of_its_number(rf, catalogs, series,
                                                        language, count):
    """
    The heading of a search of everything has the form of the language for
    the number of results.
    """
    text = _text(_everything(rf, _found(series, count), language))

    assert _form(language, count, RESULTS[0]) % {
        'start': min(count, 1), 'end': count, 'total': count,
        'q': 'test'} in text


@pytest.mark.parametrize(('language', 'count'), COUNTS)
def test_covers_for_issues_take_the_form_of_their_number(
        client, catalogs, series, language, count):
    """
    The advanced search of the covers of issues names what it finds in the
    form of the language for their number.
    """
    _covers(series, count)

    text = _advanced_search(client, 'issue_cover', language)

    assert _translated(language, RANGE) % {
        'start': min(count, 1), 'end': count, 'total': count,
        'noun': _form(language, count, 'cover for issues')} in text


def _selection(rf, series, language='en'):
    """
    The text of the list of the issues of the series that an editor can
    select, in a language.
    """
    request = rf.get('/', {'series_auto': str(series.id)})
    request.user = AnonymousUser()
    with patch('apps.select.views.get_select_data',
               return_value={'issue': True}), translation.override(language):
        response = process_htmx_select_search.__wrapped__(request, 'test')
    assert response.status_code == 200
    return _text(html.unescape(response.content.decode()))


@pytest.mark.parametrize('count', (1, 2, 5))
def test_objects_to_select_take_the_form_of_their_number(rf, catalogs,
                                                         series, count):
    """
    The list of what an editor can select counts its objects in the form
    of the language for their number, as in Serbian with its three forms.
    """
    for number in range(count):
        Issue.objects.create(series=series, number=str(number),
                             sort_code=number)

    assert _translated('sr', RANGE) % {
        'start': 1, 'end': count, 'total': count,
        'noun': _form('sr', count, 'object')} in _selection(rf, series, 'sr')


def test_english_pages_keep_their_texts(client, rf, catalogs, series):
    """In English the pages show the same texts as before."""
    assert ("1 to 1 of 1 publisher matching your query for '%s'" % NAME
            in _name_search(client, NAME))
    _publisher('%s Two' % NAME)
    assert ("1 to 2 of 2 publishers matching your query for '%s'" % NAME
            in _name_search(client, NAME))
    assert 'No publishers found.' in _name_search(client, 'Zqxwv')
    text = _advanced_search(client, 'series')
    assert '1 to 1 of 1 series matching your query' in text
    assert ('Refine your query using an advanced query or go to the '
            'standard search.') in text
    assert ("Advanced search for Series with search method 'Contains', "
            "behavior 'AND all fields' and the search terms:") in text
    text = _text(_everything(rf, _found(series, 2), 'en'))
    assert "1 to 2 of 2 results matching your search for 'test'" in text
    assert 'Filter Results Country (0) Language (0)' in text
    assert 'Type Name [SERIES]' in text
    text = _text(_everything(rf, _found(series, 1), 'en'))
    assert "1 to 1 of 1 result matching your search for 'test'" in text


@pytest.mark.parametrize(('count', 'covers', 'objects'), (
    (0, 'No covers for issues found.', 'No results.'),
    (1, '1 to 1 of 1 cover for issues matching your', '1 to 1 of 1 object'),
    (2, '1 to 2 of 2 covers for issues matching your', '1 to 2 of 2 objects'),
))
def test_one_item_is_counted_in_the_singular_in_english(
        client, rf, series, count, covers, objects):
    """
    One cover for issues and one object to select are counted in the
    singular; more of them, and none, read as before.
    """
    _covers(series, count)

    assert covers in _advanced_search(client, 'issue_cover')
    selection = _selection(rf, series)
    assert objects in selection
    assert '1 to 1 of 1 objects' not in selection


@pytest.mark.parametrize('language', LANGUAGES)
def test_buttons_of_the_search_bar_are_in_a_language(rf, catalogs, series,
                                                     language):
    """
    The names of the search and filter buttons, the button that keeps the
    countries and languages, and the page without results of the search of
    the search bar are in the language of the page.
    """
    page = _everything(rf, _found(series, 1), language, EverythingSearchView)

    assert 'aria-label="%s"' % _translated(language, 'Search') in page
    assert 'aria-label="%s"' % _translated(language, 'Filters') in page
    assert _translated(
        language, 'Remember<br>Countries And Languages') in page
    assert _translated(language, 'No results.') in _text(
        _everything(rf, [], language, EverythingSearchView))
