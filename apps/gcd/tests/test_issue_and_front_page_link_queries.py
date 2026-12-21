"""The issue page and the front page read the GCD links of their notes once.

An issue page shows the notes of the issue and the notes of each of its
sequences; the front page shows the biography of each creator of its
timeline. Each of these texts can hold [gcd_link_<type>](id) links, which
are shown with the name of their record. Every request is to stay within
1 s on production with few queries, constant in the number of items, so
the number of notes with links on a page must not change the number of
queries that read the linked records.
"""

import copy
from datetime import datetime
from itertools import count

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    Creator, CreatorNameDetail, CreditType, Issue, Printer, Publisher,
    Series, Story, StoryCredit, StoryType)
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Date, Language, Script


pytestmark = pytest.mark.django_db

# The templates that the front page takes from templatesadmin.
MANAGED = ('en/front_page_title.html', 'en/front_page_main.html',
           'en/front_page_lower.html', 'en/fb_feed.html',
           'messages/front_page_notice.html',
           'messages/special_banner.html', 'messages/survey_banner.html')


@pytest.fixture
def catalog():
    """Return functions that make an issue, a sequence and a linked pair.

    A linked pair is two printers, records that these pages read only for
    a link, with the text of a note that links both: one by its name and
    one with other words.
    """
    country, _ = Country.objects.get_or_create(
        code='zn', defaults={'name': 'Note Link Country'})
    language, _ = Language.objects.get_or_create(
        code='zn', defaults={'name': 'Note Link Language'})
    publisher = Publisher.objects.create(
        name='Note Link Publisher', country=country, year_began=1950)
    numbers = count(1)

    def series():
        number = next(numbers)
        return Series.objects.create(
            name='Note Link Series %d' % number,
            sort_name='Note Link Series %d' % number, year_began=1950,
            country=country, language=language, publisher=publisher,
            is_comics_publication=True)

    def issue(**fields):
        number = next(numbers)
        return Issue.objects.create(
            series=series(), number=str(number), sort_code=number,
            key_date='1950-01-00', **fields)

    def sequence(issue, number, kind='comic story', **fields):
        pk = STORY_TYPES[kind]
        story_type, _ = StoryType.objects.get_or_create(
            pk=pk, defaults={'name': kind, 'sort_code': 1000 + pk})
        return Story.objects.create(
            issue=issue, title='Sequence %d' % number, type=story_type,
            page_count=1, sequence_number=number, **fields)

    def linked():
        pair = tuple(
            Printer.objects.create(
                name='Note Link Printer %d' % next(numbers),
                country=country)
            for _ in range(2))
        return pair, ('Printed by [gcd_link_printer](%d), later by '
                      '[gcd_link_name_printer](%d){this printer}.'
                      % (pair[0].id, pair[1].id))

    return issue, sequence, linked


def _link_reads(queries):
    """Return how many queries read the printers."""
    table = 'FROM %s' % connection.ops.quote_name(Printer._meta.db_table)
    return sum(table in query['sql'] for query in queries)


def _page(client, url, data=None):
    """Return the text of the page and the queries that it ran."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, data or {})
    assert response.status_code == 200
    return response.content.decode(), list(queries)


def _assert_linked(html, pairs):
    """Check that the page links both printers of every pair."""
    for first, printer in pairs:
        assert ('<a href="%s" rel="noopener noreferrer">%s</a>'
                % (first.get_absolute_url(), first.name)) in html
        assert ('<a href="%s" rel="noopener noreferrer">this printer</a>'
                % printer.get_absolute_url()) in html


def _issue_with_notes(catalog, sequences):
    """Return an issue whose notes and sequence notes all hold links."""
    make_issue, make_sequence, linked = catalog
    pair, note = linked()
    issue = make_issue(notes=note)
    pairs = [pair]
    for number in range(1, sequences + 1):
        pair, note = linked()
        make_sequence(issue, number, notes=note)
        pairs.append(pair)
    return issue, pairs


@pytest.mark.parametrize('display', ['list', 'grid'])
def test_issue_page_reads_the_links_of_all_its_notes_once(
        client, catalog, display):
    """One query reads the links of the page, with two sequences or ten."""
    few, few_pairs = _issue_with_notes(catalog, 2)
    many, many_pairs = _issue_with_notes(catalog, 10)
    data = {'issue_detail': 2, 'display': display}

    few_html, few_queries = _page(
        client, reverse('show_issue', args=[few.id]), data)
    many_html, many_queries = _page(
        client, reverse('show_issue', args=[many.id]), data)

    _assert_linked(few_html, few_pairs)
    _assert_linked(many_html, many_pairs)
    assert _link_reads(many_queries) == _link_reads(few_queries) == 1


def test_issue_page_does_not_read_the_links_of_a_hidden_sequence(
        client, catalog):
    """The links in the notes of a sequence that is not shown are not read.

    Without "issue_detail=2" the page hides the sequences of the ad types:
    the note of an advertisement is not on the page, so its records are
    not read. With it the note is shown with its links.
    """
    make_issue, make_sequence, linked = catalog
    pair, note = linked()
    issue = make_issue()
    make_sequence(issue, 1, kind='ad', notes=note)
    url = reverse('show_issue', args=[issue.id])

    hidden_html, hidden_queries = _page(client, url, {'issue_detail': 1})
    shown_html, shown_queries = _page(client, url, {'issue_detail': 2})

    assert pair[1].get_absolute_url() not in hidden_html
    _assert_linked(shown_html, [pair])
    printers = 'FROM %s' % connection.ops.quote_name(Printer._meta.db_table)
    assert not [query for query in hidden_queries
                if printers in query['sql']]
    assert [query for query in shown_queries if printers in query['sql']]


@pytest.fixture
def timeline(settings, tmp_path, monkeypatch):
    """Turn the timeline of the front page on, for November 28.

    Return a function that adds a creator born on that day, credited in
    eleven issues as the timeline asks, with the given biography. The
    creator has an empty date of death, as the site keeps one for every
    creator who is alive.
    """
    templates = copy.deepcopy(settings.TEMPLATES)
    templates[0]['DIRS'] = [str(tmp_path)] + templates[0]['DIRS']
    settings.TEMPLATES = templates
    settings.USE_TEMPLATESADMIN = True
    for name in MANAGED:
        path = tmp_path / 'managed_content' / 'gcd' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('', encoding='utf-8')

    class FixedDate(datetime):
        """A datetime whose today() is November 28, 2026."""

        @classmethod
        def today(cls):
            """Return noon of that day."""
            return cls(2026, 11, 28, 12)

    monkeypatch.setattr('apps.gcd.views.datetime', FixedDate)

    country, _ = Country.objects.get_or_create(
        code='zn', defaults={'name': 'Note Link Country'})
    language, _ = Language.objects.get_or_create(
        code='zn', defaults={'name': 'Note Link Language'})
    script, _ = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    story_type, _ = StoryType.objects.get_or_create(
        name='timeline-link-test', defaults={'sort_code': 99070})
    credit_type, _ = CreditType.objects.get_or_create(
        name='timeline-link-test', defaults={'sort_code': 99070})
    publisher = Publisher.objects.create(
        name='Timeline Publisher', country=country, year_began=1991)
    series = Series.objects.create(
        name='Timeline Series', sort_name='Timeline Series',
        publisher=publisher, country=country, language=language,
        year_began=1991)
    stories = [
        Story.objects.create(
            issue=Issue.objects.create(series=series, number=str(number),
                                       sort_code=number),
            type=story_type, sequence_number=0)
        for number in range(11)]
    numbers = count(1)

    def creator(bio):
        name = 'Timeline Creator %02d' % next(numbers)
        creator = Creator.objects.create(
            gcd_official_name=name, sort_name=name, bio=bio,
            birth_date=Date.objects.create(year='1970', month='11',
                                           day='28'),
            death_date=Date.objects.create())
        creator_name = CreatorNameDetail.objects.create(
            name=name, creator=creator, in_script=script)
        for story in stories:
            StoryCredit.objects.create(story=story, creator=creator_name,
                                       credit_type=credit_type)
        return creator

    cache.clear()
    yield creator
    cache.clear()


def test_front_page_reads_the_links_of_all_biographies_once(
        client, catalog, timeline):
    """One query reads the links, with two biographies or ten."""
    linked = catalog[2]
    pairs = []
    for _ in range(2):
        pair, note = linked()
        timeline(note)
        pairs.append(pair)
    few_html, few_queries = _page(client, reverse('home'))
    for _ in range(8):
        pair, note = linked()
        timeline(note)
        pairs.append(pair)
    # The list of the day is kept in the cache: compute it again.
    cache.clear()

    many_html, many_queries = _page(client, reverse('home'))

    _assert_linked(few_html, pairs[:2])
    _assert_linked(many_html, pairs)
    assert _link_reads(many_queries) == _link_reads(few_queries) == 1
