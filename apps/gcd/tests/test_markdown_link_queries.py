"""The GCD links of a Markdown text are read in queries constant in links.

Notes, biographies and descriptions write [gcd_link_<type>](id) and
[gcd_link_name_<type>](id){text}; render_markdown turns each into a link
whose text is the name of the record. Every request is to stay within
1 s on production with few queries, constant in the number of items, so
the number of links in a text must not change the number of queries.
"""

from itertools import count

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils.html import escape

from apps.gcd.markdown_extension import (
    keep_gcd_references, read_gcd_references, render_markdown)
from apps.gcd.models import (
    Brand, BrandGroup, Character, Creator, Feature, FeatureType, Group,
    IndiciaPublisher, Issue, Multiverse, Printer, Publisher,
    PublisherCodeNumber, Series, Story, StoryArc, StoryType, Universe)
from apps.gcd.models.issue import CodeNumberType
from apps.stddata.models import Country, Date, Language


pytestmark = pytest.mark.django_db

LINKS = 5

# The link types the GCD notes use, with how many links of each the
# catalog of 2026-12-01 holds: story 8925, issue 6639, creator 5776,
# series 3014, story_with_date 1838, issue_with_date 903, character 588,
# feature 318, publisher 296, story_arc 80, indicia_publisher 11,
# group 11, universe 11, brand_emblem 4, printer 2, brand_group 2.
LINK_TYPES = ('story', 'issue', 'creator', 'series', 'story_with_date',
              'issue_with_date', 'character', 'feature', 'publisher',
              'story_arc', 'indicia_publisher', 'group', 'universe',
              'brand_emblem', 'printer', 'brand_group')


@pytest.fixture
def records():
    """Return a function that makes LINKS records for a link type.

    The records carry the related rows their names read: issues of a
    series of a publisher, with a publisher code number and a variant,
    creators with a birth date, features with a language and a type,
    characters and groups in a universe of a multiverse.
    """
    country, _ = Country.objects.get_or_create(
        code='zl', defaults={'name': 'Link Test Country'})
    language, _ = Language.objects.get_or_create(
        code='zl', defaults={'name': 'Link Test Language'})
    code_type, _ = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Publisher code'})
    feature_type, _ = FeatureType.objects.get_or_create(
        id=2, defaults={'name': 'Character'})
    numbers = count(1)

    def publisher():
        number = next(numbers)
        return Publisher.objects.create(
            name='Test Publisher %d' % number, country=country,
            year_began=1950)

    def series():
        number = next(numbers)
        return Series.objects.create(
            name='Test Series %d' % number,
            sort_name='Test Series %d' % number, year_began=1950,
            country=country, language=language, publisher=publisher(),
            is_comics_publication=True)

    def issue():
        number = next(numbers)
        base = Issue.objects.create(
            series=series(), number=str(number), sort_code=number,
            key_date='1950-01-00', publication_date='January 1950')
        variant = Issue.objects.create(
            series=base.series, number=str(number), sort_code=number + 1,
            key_date='1950-01-00', publication_date='January 1950',
            variant_of=base)
        PublisherCodeNumber.objects.create(
            issue=variant, number='C%d' % number, number_type=code_type)
        return variant

    def story():
        return Story.objects.create(
            issue=issue(), title='Test Story', sequence_number=1,
            type=StoryType.objects.get(name='comic story'))

    def creator():
        number = next(numbers)
        return Creator.objects.create(
            gcd_official_name='Some Creator %d' % number,
            sort_name='Some Creator %d' % number,
            birth_date=Date.objects.create(year='1930'),
            death_date=Date.objects.create())

    mainstream = Universe.objects.create(
        multiverse='Test Multiverse', name='Test Mainstream',
        designation='Earth-0', year_first_published=1950)
    multiverse = Multiverse.objects.create(name='Test Multiverse',
                                           mainstream=mainstream)

    def universe():
        number = next(numbers)
        return Universe.objects.create(
            multiverse='Test Multiverse', verse=multiverse,
            name='Test Universe %d' % number,
            designation='Earth-%d' % number, year_first_published=1950)

    def character():
        number = next(numbers)
        return Character.objects.create(
            name='Test Hero %d' % number, sort_name='Test Hero %d' % number,
            language=language, universe=universe())

    def group():
        number = next(numbers)
        return Group.objects.create(
            name='Test Team %d' % number, sort_name='Test Team %d' % number,
            language=language, universe=universe())

    def feature():
        number = next(numbers)
        return Feature.objects.create(
            name='Test Feature %d' % number,
            sort_name='Test Feature %d' % number, genre='',
            language=language, feature_type=feature_type, notes='')

    def story_arc():
        number = next(numbers)
        return StoryArc.objects.create(
            name='Test Arc %d' % number, sort_name='Test Arc %d' % number,
            language=language)

    def indicia_publisher():
        number = next(numbers)
        return IndiciaPublisher.objects.create(
            name='Test Indicia Publisher %d' % number, parent=publisher(),
            country=country)

    def brand_group():
        number = next(numbers)
        return BrandGroup.objects.create(
            name='Test Brand Group %d' % number, parent=publisher())

    def brand_emblem():
        number = next(numbers)
        return Brand.objects.create(name='Test Brand %d' % number)

    def printer():
        number = next(numbers)
        return Printer.objects.create(
            name='Test Printer %d' % number, country=country)

    makers = {
        'publisher': publisher, 'series': series, 'issue': issue,
        'issue_with_date': issue, 'story': story,
        'story_with_date': story, 'creator': creator,
        'universe': universe, 'character': character, 'group': group,
        'feature': feature, 'story_arc': story_arc,
        'indicia_publisher': indicia_publisher,
        'brand_group': brand_group, 'brand_emblem': brand_emblem,
        'printer': printer}

    def make(link_type, how_many=LINKS):
        return [makers[link_type]() for _ in range(how_many)]

    return make


def _text(link_type, objects):
    """Return a note with one link of the type to each object."""
    return '\n\n'.join('See [gcd_link_%s](%d).' % (link_type, obj.id)
                       for obj in objects)


def _queries(text):
    """Render the text; return the HTML and the number of queries."""
    with CaptureQueriesContext(connection) as queries:
        html = render_markdown(text)
    return html, len(queries)


def _assert_links(html, link_type, objects):
    """Check that the HTML links each object with its name.

    The link text is the name the models give: an issue shows its full
    name, a story the full name of its issue, the "_with_date" kinds add
    the publication date of the issue, every other record shows its
    object_markdown_name. That of an indicia publisher is HTML with a
    link to its parent publisher, which the page shows as a link after an
    empty one, so only its address and its own name are checked.
    """
    for obj in objects:
        url = obj.get_absolute_url()
        if link_type == 'indicia_publisher':
            assert 'href="%s"' % url in html
            assert '</a> : %s' % escape(obj.name) in html
            continue
        if link_type in ('issue', 'issue_with_date'):
            issue, name = obj, obj.full_name()
        elif link_type in ('story', 'story_with_date'):
            issue, name = obj.issue, obj.issue.full_name()
        else:
            issue, name = None, obj.object_markdown_name()
        if link_type.endswith('_with_date'):
            name += ' (%s)' % issue.publication_date
        assert ('<a href="%s" rel="noopener noreferrer">%s</a>'
                % (url, escape(name))) in html


@pytest.mark.parametrize('link_type', LINK_TYPES)
def test_five_links_of_a_type_cost_the_queries_of_one(records, link_type):
    """Five links of one type are read with the queries of one link."""
    objects = records(link_type)
    one_html, one_queries = _queries(_text(link_type, objects[:1]))
    five_html, five_queries = _queries(_text(link_type, objects))

    _assert_links(one_html, link_type, objects[:1])
    _assert_links(five_html, link_type, objects)
    assert five_queries == one_queries


def test_links_of_every_type_cost_the_same_with_more_links(records):
    """A note with links of all types costs the same with five of each."""
    objects = {link_type: records(link_type) for link_type in LINK_TYPES}
    one_text = '\n\n'.join(_text(link_type, objects[link_type][:1])
                           for link_type in LINK_TYPES)
    five_text = '\n\n'.join(_text(link_type, objects[link_type])
                            for link_type in LINK_TYPES)

    one_html, one_queries = _queries(one_text)
    five_html, five_queries = _queries(five_text)

    for link_type in LINK_TYPES:
        _assert_links(five_html, link_type, objects[link_type])
    assert five_queries == one_queries


def test_named_links_and_missing_records_keep_their_text(records):
    """A named link shows its text; a missing record is still said."""
    issues = records('issue', 2)
    missing = Issue.objects.order_by('-id').first().id + 1
    text = ('[gcd_link_name_issue](%d){First Issue} and '
            '[gcd_link_issue](%d) and [gcd_link_issue](%d) and '
            '[gcd_link_issue_with_date](%d) and [gcd_link_nothing](1)'
            % (issues[0].id, issues[1].id, missing, missing))

    html, _ = _queries(text)

    assert ('<a href="%s" rel="noopener noreferrer">First Issue</a>'
            % issues[0].get_absolute_url()) in html
    _assert_links(html, 'issue', issues[1:])
    assert html.count('No corresponding GCD object found: issue with id %d'
                      % missing) == 2
    assert 'Not a recognized GCD object: nothing' in html


@pytest.mark.parametrize('extension, text', [
    ('GCDFieldExtension', 'See [gcd_link_issue](%d).'),
    ('GCDFieldLinkNameExtension', 'See [gcd_link_name_issue](%d){First}.'),
])
def test_each_link_extension_works_without_the_other(records, settings,
                                                     extension, text):
    """Either link extension alone still links the record.

    The extensions come from MARKDOWNX_MARKDOWN_EXTENSIONS one by one, so
    each must read the records of its links by itself.
    """
    issue = records('issue', 1)[0]
    settings.MARKDOWNX_MARKDOWN_EXTENSIONS = [
        'apps.gcd.markdown_extension:%s' % extension]

    html, _ = _queries(text % issue.id)

    name = 'First' if 'LinkName' in extension else issue.full_name()
    assert ('<a href="%s" rel="noopener noreferrer">%s</a>'
            % (issue.get_absolute_url(), escape(name))) in html


def test_issue_link_shows_only_its_active_publisher_code(records):
    """An issue link shows the one active code of type publisher code.

    Issue names add "(code)" only when the issue has exactly one active
    code number of type 1. A deleted code and a code of another type do
    not count, as on the issue name the site shows without the link.
    """
    issue = records('issue', 1)[0]
    active = issue.code_number.get()
    other_type, _ = CodeNumberType.objects.get_or_create(
        id=2, defaults={'name': 'Other code'})
    PublisherCodeNumber.objects.create(
        issue=issue, number='DELETED-CODE', number_type=active.number_type,
        deleted=True)
    PublisherCodeNumber.objects.create(
        issue=issue, number='OTHER-CODE', number_type=other_type)
    name = Issue.objects.get(id=issue.id).full_name()

    html, _ = _queries('See [gcd_link_issue](%d).' % issue.id)

    assert name.endswith(' (%s)' % active.number)
    assert ('<a href="%s" rel="noopener noreferrer">%s</a>'
            % (issue.get_absolute_url(), escape(name))) in html
    assert 'DELETED-CODE' not in html
    assert 'OTHER-CODE' not in html


@pytest.mark.parametrize('text, name', [
    ('See [gcd_link_ [gcd_link_issue](%d).', None),
    ('See [gcd_link_name_ [gcd_link_name_issue](%d){First}.', 'First'),
])
def test_link_type_stops_at_the_next_opening_bracket(records, text, name):
    """An unclosed link prefix does not take the link after it.

    The type of a link cannot hold "[": the search for one prefix stops at
    the next "[" instead of going on to the end of the text, so a text
    with many unclosed "[gcd_link_" (in a code span too) is searched in
    a time that grows with its length, not with its square. The link
    after the unclosed prefix is still shown with its record.
    """
    issue = records('issue', 1)[0]

    html, _ = _queries(text % issue.id)

    assert ('<a href="%s" rel="noopener noreferrer">%s</a>'
            % (issue.get_absolute_url(),
               escape(name or issue.full_name()))) in html
    assert 'Not a recognized GCD object' not in html


@pytest.mark.parametrize('text', [
    '`[gcd_link_name_issue](%d){` then [gcd_link_name_issue](%d){Second}.',
    '[gcd_link_name_issue](%d){First\n\n[gcd_link_name_issue](%d){Second}.',
])
def test_named_link_after_an_unclosed_text_shows_its_record(records, text):
    """A named link after an unclosed "{" is shown with its record.

    The records are read for the whole text at once; a link is shown
    inside its paragraph and outside code spans. A "{" that a code span
    or an earlier paragraph leaves open must not take the next named
    link out of the records that are read: that link shows its text, as
    it does alone, never "No corresponding GCD object found".
    """
    issues = records('issue', 2)

    html, _ = _queries(text % (issues[0].id, issues[1].id))

    assert ('<a href="%s" rel="noopener noreferrer">Second</a>'
            % issues[1].get_absolute_url()) in html
    assert 'No corresponding GCD object found' not in html


@pytest.mark.parametrize('text, name', [
    ('[gcd_link_issue](%d) and x](2)', None),
    ('[gcd_link_name_issue](%d){First} and x](2){y}', 'First'),
])
def test_link_type_ends_at_its_closing_bracket(records, text, name):
    """The type of a link ends at the first "]" after it.

    A later "](id)" in the text is part of no link: the link before it
    still shows its record.
    """
    issue = records('issue', 1)[0]

    html, _ = _queries(text % issue.id)

    assert ('<a href="%s" rel="noopener noreferrer">%s</a>'
            % (issue.get_absolute_url(),
               escape(name or issue.full_name()))) in html
    assert 'Not a recognized GCD object' not in html
    assert 'No corresponding GCD object found' not in html


@pytest.mark.parametrize('link_type', LINK_TYPES)
def test_texts_of_a_page_cost_the_queries_of_one_text(records, link_type):
    """Five texts named together are read with the queries of one text.

    Each text shows the same HTML as when it is rendered alone.
    """
    objects = records(link_type)
    texts = [_text(link_type, [obj]) for obj in objects]
    alone = [_queries(text) for text in texts]

    with keep_gcd_references():
        with CaptureQueriesContext(connection) as queries:
            read_gcd_references(texts)
            together = [render_markdown(text) for text in texts]

    assert together == [html for html, _ in alone]
    for html, obj in zip(together, objects):
        _assert_links(html, link_type, [obj])
    assert len(queries) == alone[0][1]


def test_text_that_no_view_named_shows_its_links(records):
    """A text rendered without notice reads what the page has not read."""
    named, other = records('series', 2)
    named_text = _text('series', [named])
    other_text = _text('series', [named, other])
    alone = render_markdown(other_text)

    with keep_gcd_references():
        read_gcd_references([named_text])
        html, queries = _queries(other_text)

    assert html == alone
    _assert_links(html, 'series', [named, other])
    assert queries == _queries(_text('series', [other]))[1]


def test_record_of_two_texts_is_read_once(records):
    """The second text that links a record costs no query for it."""
    series = records('series', 1)
    first_text = _text('series', series)
    second_text = 'Again: ' + first_text
    alone = render_markdown(second_text)

    with keep_gcd_references():
        _, first_queries = _queries(first_text)
        html, second_queries = _queries(second_text)

    assert html == alone
    assert first_queries > 0
    assert second_queries == 0


def test_missing_and_deleted_records_show_as_in_a_text_alone(records):
    """A page asks once for a missing record; a deleted one keeps its link."""
    deleted = records('series', 1)[0]
    deleted.deleted = True
    deleted.save()
    missing = Series.objects.order_by('-id').first().id + 1
    text = ('[gcd_link_series](%d) and [gcd_link_series](%d)'
            % (deleted.id, missing))
    alone = render_markdown(text)

    with keep_gcd_references():
        read_gcd_references([text])
        html, queries = _queries(text)

    assert html == alone
    _assert_links(html, 'series', [deleted])
    assert ('No corresponding GCD object found: series with id %d'
            % missing) in html
    assert queries == 0


@pytest.mark.parametrize('name', ['[gcd_link_series](%d)',
                                  '[gcd_link_name_series](%d){a series}'])
def test_link_in_the_name_of_a_record_shows_as_in_a_text_alone(records,
                                                               name):
    """A text shows only the links that it holds itself.

    The name of a linked record can hold the words of a link. The record
    of that link was not read for the text, and it is not taken from
    another text of the page: the HTML is that of the text alone.
    """
    series = records('series', 1)[0]
    publisher = records('publisher', 1)[0]
    publisher.name = name % series.id
    publisher.save()
    text = _text('publisher', [publisher])
    alone = render_markdown(text)

    with keep_gcd_references():
        read_gcd_references([_text('series', [series]), text])
        html = render_markdown(text)

    assert html == alone


def test_records_are_dropped_when_the_view_ends(records):
    """The next request reads its own records, also after an error."""
    series = records('series', 1)[0]
    text = _text('series', [series])

    @keep_gcd_references()
    def view(fail=False):
        """Render the text as a view does; fail after it on request."""
        html = render_markdown(text)
        if fail:
            raise ValueError('the view failed')
        return html

    assert series.name in view()
    with pytest.raises(ValueError):
        view(fail=True)
    Series.objects.filter(id=series.id).update(name='Renamed Series')

    assert 'Renamed Series' in view()
    assert 'Renamed Series' in render_markdown(text)
