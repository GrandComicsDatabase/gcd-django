# -*- coding: utf-8 -*-
"""
The pages of the results of a search show their texts in the language of
the page when the message file translates them, and the noun of a number
of items takes the form that the language has for that number.
"""
import ast
import html
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import polib
import pytest
from django.contrib.auth.models import AnonymousUser, Permission, User
from django.core.paginator import Paginator
from django.http import QueryDict
from django.template.defaultfilters import pluralize
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation
from haystack.forms import FacetedSearchForm
from haystack.views import search_view_factory

from apps.gcd import search_indexes
from apps.gcd.forms.search import AdvancedSearch
from apps.gcd.models import (Award, Brand, BrandGroup, Character, Cover,
                             Creator, CreatorArtInfluence, CreatorMembership,
                             CreatorNonComicWork, Feature, FeatureType, Group,
                             IndiciaPrinter, IndiciaPublisher, Issue,
                             MembershipType, NonComicWorkRole,
                             NonComicWorkType, Printer, Publisher,
                             ReceivedAward, School, Series, Story, StoryArc,
                             StoryType, Universe)
from apps.gcd.views import details
from apps.gcd.views.search import used_search
from apps.gcd.views.search_haystack import (EverythingSearchView,
                                            PaginatedFacetedSearchView)
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.select.views import process_htmx_select_search
from apps.stddata.models import Country, Date, Language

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
         ('covers for issue', 'covers for issues'), ('objects', 'objects'),
         ('object', 'objects'),
         ('issue', 'issues'), ('universe', 'universes'),
         ('creatormembership', 'creatormemberships'),
         ("publisher's brand group", "publisher's brand groups"),
         ("publisher's brand emblem", "publisher's brand emblems"),
         ('indicia / colophon publisher', 'indicia / colophon publishers'))
# The context of the names of the kinds of records that the search of
# everything finds, and the kinds that the tests find.
KIND = 'kind of record'
KINDS = ('character', 'issue', 'publisher', 'series', 'story')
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
QUERY_IN = "matching your query for '%(query)s' in %(field)s"
DISPLAYING = 'Displaying %(start)s to %(end)s of %(total)s %(noun)s'
BULK = ('Note that for a bulk change the number of %(noun)s cannot be '
        'larger than 100.')
SHORT = 'A search for characters must use more than 3 letters.'
NOT_FOUND = ('For the following lines no corresponding issue was found, you '
             'might can do a search-and-replace on the series or publisher '
             'names:')
SEARCH_RESULTS = '%(name)s Search Results'
SELECT = 'Select This %(kind)s'
ISSUES_IN = ('%(count)d issue in %(dates)s',
             '%(count)d issues in %(dates)s')
# The help below the results of a search of everything, in its order.
HELP = (
    ENTER, 'You can use four ways to further modify a search:',
    '""-quotes search for phrases, e.g. "Batman and Superman" or "Asterix 1"',
    "'-' in front of a word or phrase filters out matching results, e.g. "
    'Spider-Man Ditko -Lee',
    '* acts as a wild card, e.g. Spir* finds Spirit and Spirou',
    'using OR in a search finds matches for the terms before the OR or the '
    '<b>one</b> term/phrase directly after the OR, e.g. Grant Morrison OR '
    '"Warren Ellis", which is different to Grant Morrison OR Warren Ellis.',
    'Special characters, e.g. ,;/, are ignored.')
TOO_MANY = ('Too many results? Try adding further terms to limit the matches, '
            'e.g. publication year or publisher. Or put search terms in '
            '""-quotes for exact matches, which also works for (exact) '
            'series name and issue number.')
NO_DATE = 'Objects with no date information are listed at the end.'
PER_COUNTRY = ('Sort is per <a href="%(codes)s">country code</a>, within a '
               'country by relevance.')
CODES = ('https://docs.comics.org/wiki/'
         'Country_and_Currency_and_Language_Codes')
DID_YOU_MEAN = 'Did you mean <a href="?q=%(suggestion)s">%(suggestion)s</a> ?'
FORGET = 'Forget<br>Countries And Languages'
UNFILTERED = 'Search again without the filters'
# The columns of the lists of the records of creators found by name.
COLUMNS = {
    'creator_art_influence': ('Creator', 'Influence Name'),
    'creator_membership': (
        'Creator', 'Organization Name', 'Membership Type',
        'Membership Begin Year', 'Membership End Year'),
    'creator_non_comic_work': (
        'Creator', 'Publication Title', 'Work Type', 'Employer Name',
        'Work Title', 'Work Role'),
}
# The kinds that the table of a search of everything names, each with the
# name that the search index gives to it.
LABELS = {
    'award': 'AWARD', 'brand': 'BRAND EMBLEM', 'brandgroup': 'BRAND GROUP',
    'creator': 'CREATOR', 'creatorartinfluence': 'CREATOR ART INFLUENCE',
    'creatormembership': 'CREATOR MEMBERSHIP',
    'creatornoncomicwork': 'CREATOR NONCOMICWORK', 'feature': 'FEATURE',
    'group': 'GROUP', 'indiciaprinter': 'INDICIA PRINTER',
    'indiciapublisher': 'INDICIA PUBLISHER', 'issue': 'ISSUE',
    'printer': 'PRINTER', 'receivedaward': 'RECEIVED AWARD',
    'school': 'SCHOOL', 'storyarc': 'STORY ARC', 'universe': 'UNIVERSE',
}
TEXTS = (
    RANGE, NONE, QUERY, REFINE, SUMMARY, ENTER, QUERY_IN, DISPLAYING, BULK,
    SHORT, NOT_FOUND, SEARCH_RESULTS, SELECT, 'Show as a list',
    'Show as a grid', 'STORY', 'CHARACTER', 'from',
    'Year of First Publication', 'Organization Name',
    'matching your <a href="#search_terms">query</a>', 'Series', 'Contains',
    'AND all fields', 'Filter Results', 'Search...', 'Type', 'Name', 'SERIES',
    'PUBLISHER', 'Sort:', 'Relevance', 'Date', 'All', 'Story', 'Issue',
    'Publisher', 'Printer', 'Creator', 'Country', 'Language', 'Sequence',
    'Feature', 'Year', 'Search', 'Filters', 'No results.',
    'Remember<br>Countries And Languages', 'Present', TOO_MANY, NO_DATE,
    PER_COUNTRY, DID_YOU_MEAN, FORGET, UNFILTERED, 'Select', 'Selection',
    'preview', 'Award') + HELP[1:] + tuple(LABELS.values()) + tuple(
        column for column in dict.fromkeys(sum(COLUMNS.values(), ()))
        if column not in ('Creator', 'Organization Name'))


@pytest.fixture(autouse=True)
def database_search(settings):
    """
    The searches by name read the database, as with the settings of the
    site and of CI, also on a dev stack that turns Elasticsearch on.
    """
    settings.USE_ELASTICSEARCH = False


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
    numbered.append((None,) + ISSUES_IN)
    for language, (rule, forms) in PLURALS.items():
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                            'Plural-Forms': rule}
        for text in TEXTS:
            catalog.append(polib.POEntry(
                msgid=text, msgstr=_translated(language, text)))
        for kind in KINDS:
            catalog.append(polib.POEntry(
                msgctxt=KIND, msgid=kind,
                msgstr=_translated(language, kind)))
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
    search finds the given results, and suggests the given spelling.
    """

    query = SimpleNamespace(
        clean=str, backend=SimpleNamespace(include_spelling=False))

    def __init__(self, results, suggestion=''):
        """Keeps what every search finds and the spelling it suggests."""
        self.results = results
        self.suggestion = suggestion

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
        """The other spelling that the engine suggests, if any."""
        return self.suggestion

    def __len__(self):
        """The number of results."""
        return len(self.results)

    def __getitem__(self, key):
        """The results of a page."""
        return self.results[key]


def _everything(rf, results, language,
                view_class=PaginatedFacetedSearchView, suggestion='',
                **data):
    """
    The page of a search of everything that finds the results, in a
    language, with its character references resolved. The data are the
    values of the address beside the search word.
    """
    view = search_view_factory(
        view_class=view_class, form_class=FacetedSearchForm,
        template='search/tw_search.html',
        searchqueryset=_SearchEngine(results, suggestion))
    request = rf.get('/searchNew/', {'q': 'test', 'sort': 'chrono', **data})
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
        'noun': _form(language, count, 'covers for issue')} in text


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
        'noun': _form('sr', count, 'objects')} in _selection(rf, series, 'sr')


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
    (1, '1 to 1 of 1 covers for issue matching your', '1 to 1 of 1 objects'),
    (2, '1 to 2 of 2 covers for issues matching your', '1 to 2 of 2 objects'),
))
def test_items_are_counted_in_english_as_on_beta(
        client, rf, series, count, covers, objects):
    """
    In English the covers for issues and the objects to select are
    counted with the same words as before, for none, one and more.
    """
    _covers(series, count)

    assert covers in _advanced_search(client, 'issue_cover')
    assert objects in _selection(rf, series)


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


def _page(client, address, language='en', data=None):
    """The text of a page in a language, with its character references."""
    data = dict(data or {}, lang=language)
    response = client.get(address, data)
    assert response.status_code == 200
    return html.unescape(response.content.decode())


@pytest.mark.parametrize('language', LANGUAGES)
def test_filter_buttons_of_lists_are_in_a_language(client, catalogs, series,
                                                   language):
    """
    The button that filters a list of publishers found by name, and the
    one of the list of the objects of a keyword, are in the language of
    the page; so is the sentence of the keyword list with no objects.
    """
    publishers = _text(_page(
        client, reverse('publisher_by_name',
                        kwargs={'publisher_name': NAME}), language))
    objects = _text(_page(client, '/keyword/Zqxwv/', language))

    assert _translated(language, 'Filter Results') in publishers
    assert _translated(language, 'Filter Results') in objects
    assert _translated(language, NONE) % {
        'noun': _form(language, 0, 'object')} in objects


@pytest.mark.parametrize('language', LANGUAGES)
def test_list_and_grid_buttons_are_in_a_language(client, catalogs, series,
                                                 language):
    """The buttons that show the issues of a publisher as a list or as a
    grid are named in the language of the page."""
    page = _page(client, '/publisher/%d/issues/' % series.publisher.id,
                 language)

    assert 'aria-label="%s"' % _translated(language, 'Show as a list') in page
    assert 'aria-label="%s"' % _translated(language, 'Show as a grid') in page


def _story_and_character(series):
    """A story of an issue of the series, and a character."""
    story = Story.objects.create(
        issue=Issue.objects.create(series=series, number='1', sort_code=1),
        type=StoryType.objects.get_or_create(
            name='Search Translation Test Story',
            defaults={'sort_code': 99013})[0],
        sequence_number=0)
    character = Character.objects.create(
        name='%s Hero' % NAME, sort_name='%s Hero' % NAME,
        language=series.language)
    return story, character


@pytest.mark.parametrize('language', LANGUAGES)
def test_kinds_of_results_are_in_a_language(rf, catalogs, series, language):
    """
    The list of the kinds of the results, and the kind of a story and of a
    character in the table of a search of everything, are in the language
    of the page.
    """
    story, character = _story_and_character(series)
    results = _found(series, 2) + [
        SimpleNamespace(model_name='story', object=story),
        SimpleNamespace(model_name='character', object=character)]

    text = _text(_everything(rf, results, language))

    assert ' '.join('%s (1)' % _translated(language, kind) for kind in (
        'character', 'publisher', 'series', 'story')) in text
    assert '[%s]' % _translated(language, 'STORY') in text
    assert '(%s' % _translated(language, 'from') in text
    assert '[%s]' % _translated(language, 'CHARACTER') in text


def _selectable(rf, series, language, **context):
    """
    The page of a search of everything that an editor makes to select a
    series, in a language. The context is what a collector adds to select
    more than one.
    """
    view = PaginatedFacetedSearchView(
        form_class=FacetedSearchForm, template='search/tw_search.html',
        searchqueryset=_SearchEngine(_found(series, 1)))
    request = rf.get('/searchNew/', {'q': 'test'})
    request.user = AnonymousUser()
    with translation.override(language):
        response = view(request, context={'select_key': 'test',
                                          'allowed_selects': ['series'],
                                          **context})
    assert response.status_code == 200
    return _text(html.unescape(response.content.decode()))


@pytest.mark.parametrize('language', LANGUAGES)
def test_select_button_names_its_kind_in_a_language(rf, catalogs, series,
                                                    language):
    """
    The button that selects a result, and the menu of the kinds that the
    editor can select, name the kind in the language of the page.
    """
    text = _selectable(rf, series, language)
    with translation.override(language):
        menu = _text(render_to_string('gcd/bits/hs_search_for.html',
                                      {'allowed_selects': ['series']}))

    assert _translated(language, SELECT) % {
        'kind': _translated(language, 'series')} in text
    assert menu == '%s %s' % (_translated(language, 'All'),
                              _translated(language, 'series'))


def test_select_button_names_its_kind_in_english(rf, series):
    """In English the button and the menu name the kind as before."""
    assert 'Select This Series' in _selectable(rf, series, 'en')
    assert _text(render_to_string('gcd/bits/hs_search_for.html',
                                  {'allowed_selects': ['series']})) == (
        'All Series')


@pytest.mark.parametrize(('language', 'count'), COUNTS)
def test_universes_found_are_counted_in_a_language(client, catalogs, db,
                                                   language, count):
    """
    The list of the universes found by the name search of a page names its
    column and counts its universes in the language of the page.
    """
    for number in range(count):
        Universe.objects.create(
            multiverse='Test Multiverse', name='%s %d' % (NAME, number),
            designation='Earth-%d' % number, year_first_published=1965)

    address = '%s?lang=%s' % (reverse('universe_search_hx'), language)
    response = client.post(address, {'search': NAME})
    assert response.status_code == 200
    text = _text(html.unescape(response.content.decode()))

    assert '%s %s' % (_form(language, 1, 'universe'), _translated(
        language, 'Year of First Publication')) in text
    assert _translated(language, DISPLAYING) % {
        'start': min(count, 1), 'end': count, 'total': count,
        'noun': _form(language, count, 'universe')} in text


@pytest.mark.parametrize('language', LANGUAGES)
def test_creator_memberships_found_are_in_a_language(client, catalogs, db,
                                                     language):
    """
    The page of the creator memberships found by name has its heading and
    its column names in the language of the page.
    """
    text = _text(_page(client, '/creator_membership/name/Zqxwv/', language))

    assert '%s %s' % (_translated(language, RANGE) % {
        'start': 0, 'end': 0, 'total': 0,
        'noun': _form(language, 0, 'creatormembership')},
        _translated(language, SEARCH_RESULTS) % {
            'name': 'CreatorMembership'}) in text
    assert '%s %s' % (_translated(language, 'Creator'),
                      _translated(language, 'Organization Name')) in text


def test_creator_memberships_found_keep_their_texts_in_english(client, db):
    """In English the page reads as before."""
    assert ('0 to 0 of 0 creatormemberships CreatorMembership Search '
            'Results') in _text(_page(client,
                                      '/creator_membership/name/Zqxwv/'))


@pytest.mark.parametrize('language', LANGUAGES)
def test_search_in_a_field_is_in_a_language(client, catalogs, db, language):
    """The heading of a search of issues by ISBN names the field in the
    language of the page."""
    text = _text(_page(client, reverse('issue_by_isbn',
                                       kwargs={'isbn': '9913'}), language))

    assert _translated(language, QUERY_IN) % {
        'query': '9913', 'field': 'isbn'} in text


@pytest.mark.parametrize('language', LANGUAGES)
def test_short_search_of_characters_is_in_a_language(client, catalogs, db,
                                                     language):
    """The page that refuses a search of characters with 3 letters is in
    the language of the page."""
    text = _text(_page(client, reverse('story_by_character',
                                       kwargs={'character': 'Zqx'}),
                       language))

    assert _translated(language, SHORT) in text


@pytest.mark.parametrize('language', LANGUAGES)
def test_lines_of_an_import_not_found_are_in_a_language(catalogs, language):
    """The sentence above the lines of an import of a collection that
    found no issue is in the language of the page. The page is
    paginated, as paginate_response() gives it to the import."""
    with translation.override(language):
        page = render_to_string('gcd/search/issue_list.html', {
            'items': [], 'page': Paginator([], 1).page(1),
            'item_name': 'issue', 'plural_suffix': 's',
            'not_found': 'Zqxwv 1'})

    assert _translated(language, NOT_FOUND) in _text(html.unescape(page))


@pytest.mark.parametrize('language', LANGUAGES)
def test_no_covers_found_is_in_a_language(client, catalogs, series,
                                          language):
    """An advanced search of covers for issues that finds none says so in
    the language of the page, with the noun in its form for none."""
    text = _advanced_search(client, 'issue_cover', language)

    assert _translated(language, NONE) % {
        'noun': _form(language, 0, 'covers for issue')} in text


@pytest.fixture
def editor(client, series):
    """A logged in editor who can reserve, with a collection."""
    user = User.objects.create_user('search_translation_test')
    user.user_permissions.add(Permission.objects.get(codename='can_reserve'))
    Indexer.objects.create(user=user, country=series.country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Search Translation Test Scale'),
        default_language=series.language)
    client.force_login(user)
    return user


def test_bulk_change_counts_its_issues_in_a_language(client, catalogs,
                                                     series, editor):
    """
    The sentence that limits a bulk change of the issues of an advanced
    search with more than one page counts the issues in the language of
    the page, and in English as before. French takes its form for 101,
    which is not its form for none.
    """
    Issue.objects.bulk_create(
        Issue(series=series, number=str(number), sort_code=number)
        for number in range(101))

    assert _translated('it', BULK) % {'noun': '[it form 1] issue'} in (
        _advanced_search(client, 'issue', 'it'))
    assert _translated('fr', BULK) % {'noun': '[fr form 1] issue'} in (
        _advanced_search(client, 'issue', 'fr'))
    assert ('Note that for a bulk change the number of issues cannot be '
            'larger than 100.') in _advanced_search(client, 'issue')


PUBLISHER_LISTS = (('brands', "publisher's brand group"),
                   ('brand_uses', "publisher's brand emblem"),
                   ('indicia_publishers', 'indicia / colophon publisher'))


@pytest.mark.parametrize('language', LANGUAGES)
@pytest.mark.parametrize(('address', 'noun'), PUBLISHER_LISTS)
def test_empty_lists_of_a_publisher_are_in_a_language(
        client, catalogs, series, language, address, noun):
    """
    The lists of the brand groups, brand uses and indicia publishers of a
    publisher that has none say so in the language of the page, with the
    noun in the form of the language for none.
    """
    text = _text(_page(client, '/publisher/%d/%s/' % (
        series.publisher.id, address), language))

    assert _translated(language, NONE) % {
        'noun': _form(language, 0, noun)} in text


@pytest.mark.parametrize(('address', 'sentence'), (
    ('brands', "No publisher's brand groups found."),
    ('brand_uses', "No publisher's brand emblems found."),
    ('indicia_publishers', 'No indicia / colophon publishers found.')))
def test_empty_lists_of_a_publisher_keep_their_texts_in_english(
        client, series, address, sentence):
    """In English the empty lists of a publisher read as before."""
    assert sentence in _text(_page(client, '/publisher/%d/%s/' % (
        series.publisher.id, address)))


# The functions whose literal arguments makemessages puts in the message
# files, with the position of the context, the text and the plural.
MARKERS = {'gettext_noop': (None, 0, None), '_': (None, 0, None),
           'pgettext_lazy': (0, 1, None), 'npgettext_lazy': (0, 1, 2)}


def _marked(path):
    """
    The texts that makemessages finds in a source file: the literal
    arguments of the calls of the translation functions, each as
    (context, text, plural).
    """
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    found = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in MARKERS):
            continue
        values = [arg.value if isinstance(arg, ast.Constant) else None
                  for arg in node.args]
        found.add(tuple(None if position is None else values[position]
                        for position in MARKERS[node.func.id]))
    return found


def test_texts_of_the_summary_are_in_the_message_files(db):
    """
    The target, the method and the behavior that the summary of every
    advanced search shows are named for the message files.
    """
    marked = _marked('apps/gcd/views/search.py')
    form = AdvancedSearch()
    shown = set()
    for target, _label in form.fields['target'].choices:
        for method, _label in form.fields['method'].choices:
            for logic in ('True', 'False'):
                values = QueryDict(mutable=True)
                values.update({'target': target, 'method': method,
                               'logic': logic})
                shown.update(used_search(values)[:3])

    assert {text for text in shown if (None, text, None) not in marked} == (
        set())


# The pages of lists: the searches by name of each kind of record (the
# story arcs have only the list of all of them), the advanced searches of
# each target, and the lists of a publisher and of a keyword.
NAMED = ('award', 'brand', 'brand_emblem', 'brand_group', 'character',
         'creator', 'creator_art_influence', 'creator_membership',
         'creator_non_comic_work', 'feature', 'group', 'indicia_publisher',
         'printer', 'publisher', 'series', 'universe', 'writer')


def test_nouns_of_every_list_are_in_the_message_files(client, series):
    """
    The noun that every list of results counts is named for the message
    files, in its singular and plural, with the context of the nouns.
    """
    addresses = ['/%s/name/%s/' % (kind, NAME) for kind in NAMED]
    addresses += ['/search/advanced/process/?target=%s&method=icontains'
                  '&series=%s' % (target, NAME) for target, _label in
                  AdvancedSearch().fields['target'].choices]
    addresses += ['/publisher/%d/%s/' % (series.publisher.id, address)
                  for address, _noun in PUBLISHER_LISTS]
    addresses += ['/keyword/Zqxwv/', '/story_by_character/%s/' % NAME,
                  '/story_arc/name/',
                  reverse('issue_by_isbn', kwargs={'isbn': '9913'})]
    marked = _marked('apps/gcd/templatetags/list_items.py')
    missing = set()
    for address in addresses:
        response = client.get(address)
        assert response.status_code == 200, address
        suffix = response.context.get('plural_suffix') or ''
        name = response.context['item_name']
        noun = (ITEMS, name + pluralize(1, suffix),
                name + pluralize(2, suffix))
        if noun not in marked:
            missing.add(noun)

    assert missing == set()


def test_noun_of_the_objects_to_select_is_in_the_message_files(rf, series):
    """
    The noun that the list of the objects to select counts is named for
    the message files, in its singular and plural, with the context of
    the nouns.
    """
    Issue.objects.create(series=series, number='1', sort_code=1)
    contexts = []
    list_view = details.generic_sortable_list

    def listed(request, items, table, template, context, *args, **kwargs):
        """Keeps the context of the list and shows the list."""
        contexts.append(context)
        return list_view(request, items, table, template, context, *args,
                         **kwargs)

    with patch('apps.gcd.views.details.generic_sortable_list', listed):
        _selection(rf, series)
    nouns = {(ITEMS, context['item_name'] + pluralize(
        1, context['plural_suffix']), context['item_name'] + pluralize(
        2, context['plural_suffix'])) for context in contexts}

    assert nouns
    assert nouns - _marked('apps/gcd/templatetags/list_items.py') == set()


def test_kinds_of_the_search_index_are_in_the_message_files():
    """Every kind of record of the search index is named for the message
    files, with the context of the kinds."""
    marked = _marked('apps/gcd/templatetags/list_items.py')
    kinds = {index().prepare_facet_model_name(None)
             for index in vars(search_indexes).values()
             if isinstance(index, type)
             and hasattr(index, 'prepare_facet_model_name')}

    assert kinds
    assert {kind for kind in kinds if (KIND, kind, None) not in marked} == (
        set())


def _series_result(rf, series, language, **fields):
    """
    The text of the page of a search of everything that finds only the
    series, with the values of its fields, in a language.
    """
    for name, value in fields.items():
        setattr(series, name, value)
    return _text(_everything(rf, _found(series, 1), language))


@pytest.mark.parametrize(('language', 'count'), COUNTS)
def test_issues_of_a_series_found_take_the_form_of_their_number(
        rf, catalogs, series, language, count):
    """
    The series of a search of everything says how many issues it has in
    which years in the language of the page, an ongoing one with its word.
    """
    if count == 1:
        # one issue has no range of years, unless the series goes on
        fields = {'issue_count': 1, 'is_current': True}
    else:
        fields = {'issue_count': count, 'is_current': count == 5,
                  'year_ended': 1990}
    text = _series_result(rf, series, language, **fields)

    if fields['is_current']:
        dates = '1965 - %s' % _translated(language, 'Present')
    else:
        # no issue has no range of years, as one issue
        dates = '1965' if count == 0 else '1965 - 1990'
    assert '(%s) %s' % (NAME, _form(language, count, ISSUES_IN[0]) % {
        'count': count, 'dates': dates}) in text


@pytest.mark.parametrize('language', LANGUAGES)
def test_ongoing_singleton_found_is_in_a_language(rf, catalogs, series,
                                                  language):
    """A singleton series that goes on has no number of issues."""
    text = _series_result(rf, series, language, issue_count=1,
                          is_singleton=True, is_current=True)

    assert '(%s) 1965 - %s' % (NAME, _translated(language, 'Present')) in text


@pytest.mark.parametrize(('fields', 'line'), (
    ({'issue_count': 0}, '0 issues in 1965'),
    ({'issue_count': 1}, '1 issue in 1965'),
    ({'issue_count': 1, 'year_began_uncertain': True}, '1 issue in 1965 ?'),
    ({'issue_count': 2, 'year_ended': 1990}, '2 issues in 1965 - 1990'),
    ({'issue_count': 2, 'year_ended': 1990, 'year_ended_uncertain': True},
     '2 issues in 1965 - 1990 ?'),
    ({'issue_count': 2}, '2 issues in 1965 - ?'),
    ({'issue_count': 2, 'is_current': True}, '2 issues in 1965 - Present'),
    ({'issue_count': 1, 'is_singleton': True}, ' 1965'),
    ({'issue_count': 1, 'is_singleton': True, 'is_current': True},
     ' 1965 - Present'),
))
def test_series_found_keeps_its_english_name(series, fields, line):
    """In English the name of a series found is the same as on beta."""
    for name, value in fields.items():
        setattr(series, name, value)

    with translation.override('en'):
        assert series.search_result_name() == '%s  (%s) %s' % (NAME, NAME,
                                                               line)


@pytest.fixture
def creator(db):
    """A creator with an art influence, a membership and another work."""
    creator = Creator.objects.create(
        gcd_official_name='%s Creator' % NAME, birth_country=_country(),
        birth_date=Date.objects.create(year='1930'))
    CreatorArtInfluence.objects.create(
        creator=creator, influence_name='%s Influence' % NAME)
    CreatorMembership.objects.create(
        creator=creator, organization_name='%s Society' % NAME,
        membership_type=MembershipType.objects.create(type='Honorary T'))
    CreatorNonComicWork.objects.create(
        creator=creator, publication_title='%s Novel' % NAME,
        employer_name='Testing House', work_title='A Novel',
        work_type=NonComicWorkType.objects.create(type='Book T'),
        work_role=NonComicWorkRole.objects.create(role_name='Author T'))
    return creator


@pytest.mark.parametrize('language', LANGUAGES)
@pytest.mark.parametrize(('kind', 'record'), (
    ('creator_art_influence', 'Influence'),
    ('creator_membership', 'Society Honorary T'),
    ('creator_non_comic_work',
     'Novel Book T Testing House A Novel Author T')))
def test_columns_of_the_records_of_creators_are_in_a_language(
        client, catalogs, creator, language, kind, record):
    """
    The art influences, the memberships and the other works of creators
    found by name have all their column names, above the record, in the
    language of the page.
    """
    text = _text(_page(client, '/%s/name/%s/' % (kind, NAME), language))

    columns = ' '.join(_translated(language, column)
                       for column in COLUMNS[kind])
    assert '%s %s %s %s' % (columns, creator, NAME, record) in text


@pytest.mark.parametrize('language', LANGUAGES)
def test_columns_of_awards_and_story_arcs_are_in_a_language(
        client, catalogs, series, language):
    """
    The awards found by name and the list of the story arcs have their
    column name, above the record, in the language of the page.
    """
    Award.objects.create(name='%s Award' % NAME)
    StoryArc.objects.create(name='%s Arc' % NAME, sort_name='%s Arc' % NAME,
                            language=series.language)

    awards = _text(_page(client, '/award/name/%s/' % NAME, language))
    arcs = _text(_page(client, '/story_arc/name/', language))

    assert '%s %s Award' % (_translated(language, 'Award'), NAME) in awards
    assert '%s %s Arc' % (_translated(language, 'Name'), NAME) in arcs


@pytest.mark.parametrize('language', LANGUAGES)
def test_help_of_a_search_of_everything_is_in_a_language(rf, catalogs, db,
                                                         language):
    """Every line of the help of a search of everything is in the language
    of the page, in its order."""
    text = _text(_everything(rf, [], language))

    assert ' '.join(_text(_translated(language, line))
                    for line in HELP) in text


@pytest.mark.parametrize('language', LANGUAGES)
def test_notes_on_the_results_are_in_a_language(rf, catalogs, series,
                                                language):
    """
    The advice to limit more than 100 results, the notes on a sort by date
    and by country, and the other spelling that the search suggests are in
    the language of the page.
    """
    many = _everything(rf, _found(series, 101), language)
    by_country = _everything(rf, _found(series, 1), language, sort='country')
    suggested = _everything(rf, [], language, suggestion='text')

    assert _translated(language, TOO_MANY) in many
    assert _translated(language, NO_DATE) in many
    assert _translated(language, PER_COUNTRY) % {'codes': CODES} in by_country
    assert _translated(language, DID_YOU_MEAN) % {
        'suggestion': 'text'} in suggested


@pytest.mark.parametrize('language', LANGUAGES)
def test_ways_out_of_the_filters_are_in_a_language(rf, catalogs, series,
                                                   language):
    """
    The button that forgets the kept countries and languages, and the link
    of a filtered search without results, are in the language of the page.
    """
    kept = _everything(rf, _found(series, 1), language, EverythingSearchView,
                       keep='1', country='q3')
    nothing = _text(_everything(rf, [], language, EverythingSearchView,
                                country='q3'))

    assert _translated(language, FORGET) in kept
    assert '%s %s' % (_translated(language, 'No results.'),
                      _translated(language, UNFILTERED)) in nothing


@pytest.mark.parametrize('language', LANGUAGES)
def test_selection_of_results_is_in_a_language(rf, catalogs, series,
                                               language):
    """
    The column of what can be selected, and the two buttons that select
    several results at once, are in the language of the page.
    """
    one = _selectable(rf, series, language)
    several = _selectable(rf, series, language, multiple_selects=True)

    columns = ' '.join(_translated(language, column)
                       for column in ('Selection', 'Type', 'Name'))
    select = _translated(language, 'Select')
    assert columns in one
    assert '%s %s' % (select, columns) in several
    assert '%s %s' % (select, _translated(language, ENTER)) in several


def _record_of_each_kind(series, creator):
    """A record of each kind of LABELS, with the text that names it."""
    named = {'name': NAME}
    publisher, country = series.publisher, series.country
    language = {'language': series.language}
    award = Award.objects.create(name='%s Award' % NAME)
    printer = Printer.objects.create(country=country, **named)
    return {
        'award': (award, '%s Award' % NAME),
        'brand': (Brand.objects.create(**named), NAME),
        'brandgroup': (BrandGroup.objects.create(
            name='%s Group' % NAME, parent=publisher),
            '%s : %s Group' % (NAME, NAME)),
        'creator': (creator, '%s Creator' % NAME),
        'creatorartinfluence': (creator.art_influences.get(),
                                '%s Influence' % NAME),
        'creatormembership': (creator.membership_set.get(),
                              '%s Society' % NAME),
        'creatornoncomicwork': (creator.non_comic_work_set.get(),
                                '%s Novel' % NAME),
        'feature': (Feature.objects.create(
            feature_type=FeatureType.objects.get_or_create(
                id=1, defaults={'name': 'standard'})[0],
            **named, **language), NAME),
        'group': (Group.objects.create(**named, **language), NAME),
        'indiciaprinter': (IndiciaPrinter.objects.create(
            parent=printer, country=country, **named), NAME),
        'indiciapublisher': (IndiciaPublisher.objects.create(
            name='%s Inc.' % NAME, parent=publisher, country=country),
            '%s : %s Inc.' % (NAME, NAME)),
        'issue': (Issue.objects.create(series=series, number='1',
                                       sort_code=1), NAME),
        'printer': (printer, NAME),
        'receivedaward': (ReceivedAward.objects.create(
            recipient=creator, award=award, award_name='Best Test'),
            '%s Award - Best Test: %s Creator' % (NAME, NAME)),
        'school': (School.objects.create(school_name='%s School' % NAME),
                   '%s School' % NAME),
        'storyarc': (StoryArc.objects.create(**named, **language), NAME),
        'universe': (Universe.objects.create(**named), NAME),
    }


@pytest.mark.parametrize('language', LANGUAGES)
def test_kind_of_each_record_found_is_in_a_language(
        rf, catalogs, series, creator, language):
    """
    The table of a search of everything names the kind of each record, in
    front of its name, in the language of the page.
    """
    records = _record_of_each_kind(series, creator)
    assert set(records) == set(LABELS)

    text = _text(_everything(rf, [
        SimpleNamespace(model_name=kind, object=record)
        for kind, (record, _name) in records.items()], language))

    missing = {kind for kind, (_record, name) in records.items()
               if '[%s] %s' % (_translated(language, LABELS[kind]), name)
               not in text}
    assert missing == set()


@pytest.mark.parametrize('language', LANGUAGES)
@pytest.mark.parametrize('kind', ('issue', 'story'))
def test_preview_icon_is_named_in_a_language(rf, catalogs, series, language,
                                             kind):
    """The icon that previews an issue or a story found has its name in
    the language of the page."""
    story, _character = _story_and_character(series)
    record = {'issue': story.issue, 'story': story}[kind]

    page = _everything(rf, [SimpleNamespace(model_name=kind, object=record)],
                       language)

    name = _translated(language, 'preview')
    assert 'title="%s"' % name in page
    assert 'alt="%s"' % name in page
