# -*- coding: utf-8 -*-
"""
The Name and Date links above the results of the "Everything" search.

A results page of one kind of record offers both links, the page of all
kinds only Date; a second click on a link turns its order around. The page
says "Objects with no date information are listed at the end".

The tests stand in for the Elasticsearch server, as the test stack of
bin/dev runs no Elasticsearch: the client of the haystack backend holds
the documents that the index classes make from the records of a test, and
answers a search with all of them in the order that the request asks for,
as Elasticsearch 7 orders them. The rows are read from the results page.
"""

import re
from types import SimpleNamespace

import pytest
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from haystack import connections

from apps.gcd.models import (
    Award, Creator, CreatorArtInfluence, CreatorMembership,
    CreatorNonComicWork, Group, IndiciaPrinter, Issue, NonComicWorkType,
    Printer, Publisher, ReceivedAward, School, Series, Story, StoryType,
    Universe)
from apps.stddata.models import Country, Date, Language, Script

# The records of a kind, as (name, year), in the order they are created and
# in which the relevance order gives them. Two of them have no year.
RECORDS = [('Cedar', 1950), ('elm', None), ('Birch', 1970),
           ('apple', None), ('dune', 1960)]
BY_NAME = ['apple', 'Birch', 'Cedar', 'dune', 'elm']
OLDEST_FIRST = ['Cedar', 'dune', 'Birch', 'apple', 'elm']
NEWEST_FIRST = ['Birch', 'dune', 'Cedar', 'apple', 'elm']


class SortingElasticsearch:
    """
    Answers the searches of haystack with the documents it holds, in the
    order of the 'sort' of the request, or as they are without one.
    """

    def __init__(self, documents):
        self.documents = documents

    @staticmethod
    def _value(document, key, options):
        """
        Returns the value a document is sorted by for one key of 'sort',
        None if it has none. A script is a Lucene expression on fields of
        numbers, with the operators that Python writes as words.
        """
        if key == '_score':
            return 1.0
        if key != '_script':
            return document.get(key)
        fields = {name: SimpleNamespace(empty=value is None, value=value)
                  for name, value in document.items()}
        fields.setdefault('year', SimpleNamespace(empty=True, value=0))
        script = options['script']
        assert script['lang'] == 'expression'
        return float(eval(script['source'].replace('||', ' or '),
                          {'__builtins__': {}}, {'doc': fields}))

    def _sorted(self, sort):
        """
        Returns the documents in the order of 'sort'. A document without a
        value comes last in both directions, as Elasticsearch puts it.
        """
        documents = list(self.documents)
        for entry in reversed(sort):
            (key, options), = entry.items()
            values = {document['id']: self._value(document, key, options)
                      for document in documents}
            having = [document for document in documents
                      if values[document['id']] is not None]
            having.sort(key=lambda document: values[document['id']],
                        reverse=options['order'] == 'desc')
            documents = having + [document for document in documents
                                  if values[document['id']] is None]
        return documents

    def search(self, body=None, index=None, **kwargs):
        """Returns the hits from 'from' for 'size' (10 if not given)."""
        documents = self._sorted(body.get('sort', []))
        start = body.get('from', 0)
        return {
          'hits': {
            'total': {'value': len(documents), 'relation': 'eq'},
            'hits': [{'_index': index, '_id': document['id'],
                      '_score': 1.0, '_source': document}
                     for document in
                     documents[start:start + body.get('size', 10)]]},
          'aggregations': {
            name: {'meta': aggregation.get('meta', {'_type': 'terms'}),
                   'buckets': []}
            for name, aggregation in body.get('aggs', {}).items()},
        }


@pytest.fixture
def make(db):
    """
    The functions that create a record of each kind from a name and a year
    (None if not known), by the name of the kind; a kind without a year in
    the index ignores it.
    """
    Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})
    country = Country.objects.get_or_create(
        id=911, defaults={'code': 'q9', 'name': 'Testland D'})[0]
    language = Language.objects.get_or_create(
        id=911, defaults={'code': 'q0', 'name': 'Testish D'})[0]
    story_type = StoryType.objects.get_or_create(
        name='sorted-search-sequence', defaults={'sort_code': 99031})[0]
    work_type = NonComicWorkType.objects.get_or_create(
        type='Sorted Search Work')[0]
    company = Publisher.objects.create(name='Test Publisher',
                                       country=country)
    printer = Printer.objects.create(name='Test Printer', country=country)
    award = Award.objects.create(name='Test Award')
    creator = Creator.objects.create(gcd_official_name='Some Creator',
                                     sort_name='Creator, Some',
                                     birth_date=Date.objects.create(),
                                     death_date=Date.objects.create())
    recipient = {'content_type': ContentType.objects.get_for_model(Creator),
                 'object_id': creator.id}

    def make_issue(name, year):
        """An issue of a new series of that name."""
        series = Series.objects.create(
            name=name, sort_name=name, year_began=1950, country=country,
            language=language, publisher=company,
            is_comics_publication=True, has_gallery=False)
        return Issue.objects.create(
            number='1', series=series, sort_code=0,
            key_date='%d-00-00' % year if year else '')

    return {
        'received award': lambda name, year: ReceivedAward.objects.create(
            award=award, award_name=name, award_year=year, **recipient),
        'creator art influence':
            lambda name, year: CreatorArtInfluence.objects.create(
                creator=creator, influence_name=name),
        'creator non comic work':
            lambda name, year: CreatorNonComicWork.objects.create(
                creator=creator, publication_title=name,
                work_type=work_type),
        'group': lambda name, year: Group.objects.create(
            name=name, sort_name=name, year_first_published=year,
            language=language),
        'indicia printer': lambda name, year: IndiciaPrinter.objects.create(
            name=name, year_began=year, country=country, parent=printer),
        'printer': lambda name, year: Printer.objects.create(
            name=name, year_began=year, country=country),
        'universe': lambda name, year: Universe.objects.create(
            name=name, year_first_published=year),
        'school': lambda name, year: School.objects.create(
            school_name=name),
        'award': lambda name, year: Award.objects.create(name=name),
        'creator membership':
            lambda name, year: CreatorMembership.objects.create(
                creator=creator, organization_name=name),
        'publisher': lambda name, year: Publisher.objects.create(
            name=name, sort_name=name, year_began=year, country=country),
        'issue': make_issue,
        'story': lambda name, year: Story.objects.create(
            issue=make_issue(name, year), type=story_type,
            sequence_number=0, title='Some Title'),
    }


# The kinds whose links did nothing: with a year in the index, and without.
DATED_KINDS = ['received award', 'group', 'indicia printer', 'printer',
               'universe']
UNDATED_KINDS = ['creator art influence', 'creator non comic work',
                 'school', 'award']
# Kinds that both links sorted already.
SORTED_KINDS = ['publisher', 'issue', 'story']


@pytest.fixture
def shown(client, settings, monkeypatch):
    """
    A function that searches records and returns those of the results page
    in the order of its rows, for the kind and the sort of the address.
    """
    settings.USE_ELASTICSEARCH = True

    def rows(records, sort='', kind=None, **address):
        """The records of the rows of the results page."""
        connection = connections['default']
        backend = connection.get_backend()
        documents = []
        for record in records:
            index = connection.get_unified_index().get_index(type(record))
            documents.append({
              key: backend._from_python(value)
              for key, value in index.full_prepare(record).items()})
            if kind:
                assert documents[-1]['facet_model_name'] == kind
        monkeypatch.setattr(backend, 'conn',
                            SortingElasticsearch(documents))
        monkeypatch.setattr(backend, 'setup_complete', True)
        address.update({'q': 'anything', 'sort': sort})
        if kind:
            address['selected_facets'] = 'facet_model_name_exact:' + kind
        response = client.get(reverse('haystack_search'), address)
        assert response.status_code == 200
        page = response.content.decode()
        table = page[page.index('<table class="border">'):]
        links = [re.search(r'<a href="([^"]+)"', row)[1] for row in
                 table[:table.index('</table>')].split('<tr class="hover')[1:]]
        by_link = {record.get_absolute_url(): record for record in records}
        assert len(by_link) == len(records)
        return [by_link[link] for link in links]

    return rows


def _names(make, shown, kind, sort):
    """The names of RECORDS in the rows of a search of one kind."""
    records = [make[kind](name, year) for name, year in RECORDS]
    names = {record.pk: name for record, (name, _year)
             in zip(records, RECORDS)}
    return [names[record.pk] for record in shown(records, sort, kind)]


@pytest.mark.parametrize('kind',
                         DATED_KINDS + UNDATED_KINDS + SORTED_KINDS)
def test_name_link_sorts_by_name(make, shown, kind):
    """The Name link gives A to Z, capitals or not, for every kind."""
    assert _names(make, shown, kind, 'alpha') == BY_NAME


@pytest.mark.parametrize('kind',
                         DATED_KINDS + UNDATED_KINDS + SORTED_KINDS)
def test_second_click_on_name_gives_z_to_a(make, shown, kind):
    """The second click on Name turns its order around, for every kind."""
    assert _names(make, shown, kind, '-alpha') == BY_NAME[::-1]


@pytest.mark.parametrize('kind', DATED_KINDS + SORTED_KINDS)
@pytest.mark.parametrize(('sort', 'expected'), [
  ('chrono', OLDEST_FIRST), ('-chrono', NEWEST_FIRST)],
  ids=('oldest-first', 'newest-first'))
def test_date_link_lists_records_without_a_date_last(make, shown, kind,
                                                     sort, expected):
    """
    The Date link gives the oldest first, a second click the newest first;
    the records without a date come at the end both times, by name.
    """
    assert _names(make, shown, kind, sort) == expected


@pytest.mark.parametrize('kind', UNDATED_KINDS + ['creator membership'])
@pytest.mark.parametrize('sort', ['chrono', '-chrono'])
def test_date_link_lists_kinds_without_a_date_by_name(make, shown, kind,
                                                      sort):
    """The kinds that hold no date in the index are listed by name."""
    assert _names(make, shown, kind, sort) == BY_NAME


@pytest.mark.parametrize(('sort', 'dated'), [
  ('chrono', ['Cedar', 'dune', 'Birch']),
  ('-chrono', ['Birch', 'dune', 'Cedar'])],
  ids=('oldest-first', 'newest-first'))
def test_date_link_of_all_kinds_lists_the_undated_last(make, shown, sort,
                                                       dated):
    """
    Without a kind chosen, a record without a date (elm) and one of a kind
    that never has a date (apple) come after all the dated records.
    """
    kinds = {'Cedar': 'publisher', 'elm': 'publisher', 'Birch': 'issue',
             'apple': 'award', 'dune': 'group'}
    records = {name: make[kinds[name]](name, year)
               for name, year in RECORDS}
    rows = shown(list(records.values()), sort)

    assert rows[:3] == [records[name] for name in dated]
    assert set(rows[3:]) == {records['apple'], records['elm']}


@pytest.mark.parametrize('sort', ['alpha', '-alpha', 'chrono', '-chrono'])
@pytest.mark.parametrize('kind', DATED_KINDS + UNDATED_KINDS + SORTED_KINDS)
def test_records_that_tie_have_a_fixed_order(make, shown, kind, sort):
    """
    Records with the same name and date keep one order, whatever the order
    in which Elasticsearch holds them, so none can show on two pages of
    the results or on none.
    """
    records = [make[kind]('Same Name', 1960) for _ in range(4)]

    assert shown(records, sort, kind) == shown(records[::-1], sort, kind)


@pytest.mark.parametrize('sort', ['chrono', '-chrono'])
def test_records_of_all_kinds_that_tie_have_a_fixed_order(make, shown,
                                                          sort):
    """The same without a kind chosen, where only Date is offered."""
    records = [make[kind]('Same Name', 1960)
               for kind in ('publisher', 'group', 'printer') * 2]

    assert shown(records, sort) == shown(records[::-1], sort)


@pytest.mark.parametrize(('sort', 'address'), [
  ('chrono', {}), ('-chrono', {}),
  ('alpha', {'selected_facets': 'country_exact:q9'}),
  ('-alpha', {'selected_facets': 'country_exact:q9'}),
  ('chrono', {'selected_facets': 'country_exact:q9'}),
  ('-chrono', {'selected_facets': 'country_exact:q9'})],
  ids=('oldest-first', 'newest-first', 'a-country-by-name',
       'a-country-by-name-turned', 'a-country-oldest-first',
       'a-country-newest-first'))
def test_two_kinds_with_the_same_id_have_a_fixed_order(db, shown, sort,
                                                       address):
    """
    Ids repeat between kinds, so the id alone does not fix the order of a
    page of several kinds, as the search of all of them or of a country.
    """
    country = Country.objects.get_or_create(
        id=911, defaults={'code': 'q9', 'name': 'Testland D'})[0]
    same = {'id': 990001, 'name': 'Same Name', 'year_began': 1960,
            'country': country}
    records = [Publisher.objects.create(sort_name='Same Name', **same),
               Printer.objects.create(**same)]

    assert (shown(records, sort, **address)
            == shown(records[::-1], sort, **address))


def test_every_kind_of_the_index_has_a_name_to_sort_by():
    """
    The Name link is offered for every kind, so each index class must hold
    the sort_name that it sorts by; a new class too.
    """
    indexes = connections['default'].get_unified_index().get_indexes()

    assert len(indexes) > 15
    assert [model.__name__ for model, index in indexes.items()
            if 'sort_name' not in index.fields] == []


class CountingElasticsearch(SortingElasticsearch):
    """
    Keeps the number of its requests, and has a suggestion for a search
    for the misspelled word 'anythng'. As Elasticsearch, it refuses a
    request for hits past its window.
    """
    requests = 0
    window = 10000

    def search(self, body=None, index=None, **kwargs):
        """Returns the answer with the words of the suggestion."""
        self.requests += 1
        assert body.get('from', 0) + body.get('size', 10) <= self.window
        text = body['suggest']['suggest']['text']
        options = [{'text': 'anything'}] if text == 'anythng' else []
        answer = super().search(body, index, **kwargs)
        answer['suggest'] = {'suggest': [{'text': text,
                                          'options': options}]}
        return answer


@pytest.fixture
def ask(make, client, settings, monkeypatch):
    """
    A function that searches for the groups of a number of names, and
    returns the server that answered, the response and all names by A to Z.
    """
    settings.USE_ELASTICSEARCH = True

    def response_to(found, gone=0, **address):
        """
        The answer to the misspelled search in 'found' groups, of which
        the first 'gone' are deleted after they were indexed.
        """
        backend = connections['default'].get_backend()
        index = connections['default'].get_unified_index().get_index(Group)
        names = ['Group %03d' % number for number in range(found)]
        server = CountingElasticsearch([
          {key: backend._from_python(value) for key, value in
           index.full_prepare(make['group'](name, 1960)).items()}
          for name in names])
        Group.objects.filter(name__in=names[:gone]).delete()
        monkeypatch.setattr(backend, 'conn', server)
        monkeypatch.setattr(backend, 'setup_complete', True)
        response = client.get(reverse('haystack_search'), {
          'q': 'anythng', 'sort': 'alpha',
          'selected_facets': 'facet_model_name_exact:group', **address})
        return server, response, names

    return response_to


def _rows_of_groups(response):
    """The names of the groups in the rows of a results page."""
    return re.findall(r'<a href="[^"]+">(Group \d+)',
                      response.content.decode())


@pytest.mark.parametrize(('found', 'page', 'rows'), [
  (30, 1, slice(0, 30)), (150, 1, slice(0, 100)), (150, 2, slice(100, 150)),
  (0, 1, slice(0, 0))],
  ids=('one-page', 'first-page', 'second-page', 'nothing-found'))
def test_a_results_page_asks_the_search_server_once(ask, found, page, rows):
    """
    One request gives the rows, the number of results, the numbers of the
    filters and the suggestion: with millions of records each one counts.
    """
    server, response, names = ask(found, page=page)

    assert response.status_code == 200
    assert _rows_of_groups(response) == names[rows]
    content = response.content.decode()
    assert 'of %d results matching' % found in content
    assert '<a href="?q=anything">anything</a>' in content
    assert server.requests == 1


@pytest.mark.parametrize('sort', ['', 'alpha', 'chrono', '-chrono'])
@pytest.mark.parametrize('words', ['', ' ', '\\'],
                         ids=('empty', 'space', 'backslash'))
def test_a_search_without_words_asks_nothing(ask, words, sort):
    """
    With no word to search for there are no rows and no suggestion, so no
    request is sent: it would read and sort the whole index.
    """
    server, response, _names = ask(3, q=words, sort=sort)

    assert response.status_code == 200
    assert _rows_of_groups(response) == []
    assert 'of 0 results matching' in response.content.decode()
    assert server.requests == 0


def test_an_empty_box_with_a_filter_gives_no_suggestion(ask):
    """
    With no word there is nothing to correct: the page offered the
    filter itself as a search, "Did you mean country us ?".
    """
    server, response, _names = ask(3, q='', country='us')

    assert response.status_code == 200
    assert 'Did you mean' not in response.content.decode()
    assert server.requests == 0


def test_a_page_with_a_deleted_record_is_full(ask):
    """
    A record deleted since the index was made has no row: a second request
    reads the rows after it, so that the page still has 100.
    """
    server, response, names = ask(150, gone=1)

    assert _rows_of_groups(response) == names[1:101]
    assert server.requests == 2


@pytest.mark.parametrize(('page', 'status'), [
  ('0', 404), ('two', 404), ('2', 200), ('3', 404)])
def test_a_page_past_the_last_one(ask, page, status):
    """
    30 results fill one page. The number of the page is checked by 20
    results, so page 2 shows the last page and page 3 does not exist.
    """
    _server, response, names = ask(30, page=page)

    assert response.status_code == status
    if status == 200:
        assert _rows_of_groups(response) == names


def test_a_page_past_the_window_of_the_search_server(ask, monkeypatch):
    """
    The search server gives no hits past its window, 10000 on the site:
    the address of a page behind it shows the last page.
    """
    monkeypatch.setattr(connections['default'].get_backend().__class__,
                        'MAX_RESULT_WINDOW', 200)
    monkeypatch.setattr(CountingElasticsearch, 'window', 200)
    server, response, names = ask(200, page=10)

    assert _rows_of_groups(response) == names[100:]
    assert server.requests == 1


def test_a_record_that_is_gone_stays_in_the_number_of_results(ask):
    """
    A record deleted since the index was made has no row, but the number
    of results counts it, so that it is the same on every page.
    """
    _server, response, names = ask(3, gone=1)

    assert _rows_of_groups(response) == names[1:]
    assert 'of 3 results matching' in response.content.decode()
