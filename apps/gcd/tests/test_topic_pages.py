# -*- coding: utf-8 -*-
"""Tests of the topic pages and of the line "Topic:" of a keyword page.

The topic page shows the names of the topic with their languages of use
and the numbers of its tagged stories, characters and groups, each linked
to its list. The page of a keyword links to the topic that has the
keyword as a name. Each test creates its records.
"""

import re

import pytest
from django.db import connection, reset_queries
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from taggit.models import Tag

from apps.gcd.models import (Character, CharacterNameDetail, Group, Issue,
                             Publisher, Series, Story, StoryArc, StoryType,
                             Topic, TopicNameDetail, TopicQuestion,
                             TopicType)
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db


@pytest.fixture
def catalog(db):
    """Return a series in each of two languages, by language code."""
    country = Country.objects.get_or_create(
        code='t7', defaults={'name': 'Testland T'})[0]
    publisher = Publisher.objects.create(
        name='Topic Test Publisher', country=country, year_began=1965)
    series = {}
    for code, name in (('t7', 'Testish T'), ('t8', 'Otherish T')):
        language = Language.objects.get_or_create(
            code=code, defaults={'name': name})[0]
        series[code] = Series.objects.create(
            name='Topic Test Series %s' % code,
            sort_name='Topic Test Series %s' % code, year_began=1965,
            country=country, language=language, publisher=publisher,
            is_comics_publication=True, has_gallery=False,
            publication_dates='1965')
    return series


def _story(series, *keywords, type_name='comic story', deleted=False):
    """Return a new story of the type in a new issue, with the keywords."""
    issue = Issue.objects.create(
        number=str(series.issue_set.count() + 1), series=series,
        sort_code=series.issue_set.count(), publication_date='1965',
        key_date='1965-01-00')
    story = Story.objects.create(
        issue=issue, sequence_number=0, deleted=deleted,
        type=StoryType.objects.get_or_create(
            id=STORY_TYPES[type_name],
            defaults={'name': 'topic-test %s' % type_name,
                      'sort_code': 99070 + STORY_TYPES[type_name]})[0])
    story.keywords.add(*keywords)
    return story


def _character(name, *keywords, group=False, deleted=False):
    """Return a new character, with group a group, with the keywords."""
    model = Group if group else Character
    record = model.objects.create(
        name=name, sort_name=name, deleted=deleted,
        language=Language.objects.get(code='t7'))
    record.keywords.add(*keywords)
    return record


def _topic(name, keywords, **fields):
    """Return a new topic with a name for each keyword.

    keywords are pairs (keyword, language code or None); the first one is
    the official name.
    """
    topic = Topic.objects.create(name=name, **fields)
    for number, (keyword, code) in enumerate(keywords):
        TopicNameDetail.objects.create(
            topic=topic, keyword=Tag.objects.get_or_create(name=keyword)[0],
            language=Language.objects.get(code=code) if code else None,
            is_official_name=number == 0)
    return topic


def _page(client, url):
    """Return the content of the page, which must answer 200."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _row(content, label):
    """Return the html of the value of the row with the label, or None."""
    match = re.search(r'<td[^>]*>%s:</td>\s*<td>(.*?)</td>'
                      % re.escape(label), content, re.DOTALL)
    return match.group(1) if match else None


def _names(content):
    """Return the links of the row Names."""
    return re.findall(r'<a [^>]*>[^<]*</a>', _row(content, 'Names'))


def _link(content, label):
    """Return the url of the link of the row with the label."""
    return re.search(r'href="([^"]*)"', _row(content, label)).group(1)\
             .replace('&amp;', '&')


def _keyword_link(keyword, languages=''):
    """Return a name of the row Names: its keyword, linked, then its
    languages of use in brackets."""
    return '<a href="%s">%s</a>%s' % (
        reverse('show_keyword', kwargs={'keyword': keyword}), keyword,
        ' (%s)' % languages if languages else '')


def _rows(client, url):
    """Return the records of the list, which must answer 200."""
    response = client.get(url)
    assert response.status_code == 200
    return {row.record for row in response.context['table'].page.object_list}


@pytest.fixture
def kryptonians(catalog):
    """Return the topic Kryptonians with its tagged records.

    Its names are Kryptonian, Kryptonians and Kryptonier, and the deleted
    name Krypto-people. Of its stories, two of the core types are counted,
    one with two names once; an ad, a deleted story and a story with the
    deleted name are not.
    """
    topic = _topic('Kryptonians',
                   [('Kryptonian', None), ('Kryptonians', None),
                    ('Kryptonier', 't8'), ('Krypto-people', None)],
                   topic_type=TopicType.objects.create(
                       name='Topic test type',
                       question=TopicQuestion.SUBJECT),
                   disambiguation='people of Krypton',
                   notes='The **people** of the planet.')
    TopicNameDetail.objects.filter(keyword__name='Krypto-people')\
                           .update(deleted=True)
    _story(catalog['t7'], 'Kryptonian', 'Kryptonians')
    _story(catalog['t8'], 'Kryptonier')
    _story(catalog['t7'], 'Kryptonians', type_name='ad')
    _story(catalog['t7'], 'Kryptonians', deleted=True)
    _story(catalog['t7'], 'Krypto-people')
    _character('Kal-El', 'Kryptonian', 'Kryptonians')
    _character('Zod', 'Kryptonians')
    _character('Deleted Kryptonian', 'Kryptonian', deleted=True)
    _character('Krypto', 'Krypto-people')
    _character('Phantom Zone Villains', 'Kryptonian', group=True)
    return topic


def test_topic_page_shows_the_names_the_type_and_the_numbers(client,
                                                             kryptonians):
    """The official name comes first, each name links to its keyword with
    the languages of its stories of the core types, and the numbers leave
    out the deleted records and the other types."""
    content = _page(client, kryptonians.get_absolute_url())

    assert re.search(r'<h1[^>]*>\s*Kryptonians\s*</h1>', content)
    assert _row(content, 'Disambiguation') == 'people of Krypton'
    assert _row(content, 'Type') == 'Topic test type'
    assert _row(content, 'Names') == ', '.join((
        _keyword_link('Kryptonian', 'Testish T'),
        _keyword_link('Kryptonians', 'Testish T'),
        _keyword_link('Kryptonier', 'Otherish T')))
    assert 'Krypto-people' not in content
    assert re.search(r'>2</a>', _row(content, 'Number of Stories'))
    assert re.search(r'>2</a>',
                     _row(content, 'Number of Tagged Characters'))
    assert re.search(r'>1</a>', _row(content, 'Number of Tagged Groups'))
    assert '<strong>people</strong>' in content
    assert 'View Change History' not in content


def test_topic_page_without_type_tagged_records_or_names(client, catalog):
    """A topic without type and names has no rows for them, a Number of
    Stories of 0 and no rows for the tagged characters and groups."""
    topic = _topic('Gothamites', [])

    content = _page(client, topic.get_absolute_url())

    for label in ('Disambiguation', 'Type', 'Names',
                  'Number of Tagged Characters', 'Number of Tagged Groups'):
        assert _row(content, label) is None
    assert re.search(r'>0</a>', _row(content, 'Number of Stories'))


def test_numbers_lead_to_the_lists_they_count(client, kryptonians):
    """Each number of the topic page links to its list, whose rows are the
    records it counts; the list of the stories has the other types without
    its filter."""
    content = _page(client, kryptonians.get_absolute_url())
    stories = Story.objects.filter(
        keywords__name__in=['Kryptonian', 'Kryptonier'], deleted=False)

    url = _link(content, 'Number of Stories')
    assert url.startswith(reverse('topic_sequences',
                                  kwargs={'topic_id': kryptonians.id}))
    assert _rows(client, url) == set(stories)
    assert len(_rows(client, url.split('?')[0])) == 3
    url = _link(content, 'Number of Tagged Characters')
    assert url == reverse('topic_tagged_characters',
                          kwargs={'topic_id': kryptonians.id})
    assert {character.name for character in _rows(client, url)} == {
        'Kal-El', 'Zod'}
    url = _link(content, 'Number of Tagged Groups')
    assert url == reverse('topic_tagged_groups',
                          kwargs={'topic_id': kryptonians.id})
    assert {group.name for group in _rows(client, url)} == {
        'Phantom Zone Villains'}
    response = client.get(url)
    assert response.context['heading'] == \
        'tagged Kryptonians [people of Krypton]'
    assert response.context['item_name'] == 'group'


def test_sequences_list_has_the_story_arcs(client, kryptonians):
    """The Sequences List of a topic has the column Story Arc, with each
    story arc of a sequence linked to its page."""
    story = Story.objects.get(keywords__name='Kryptonier')
    story_arc = StoryArc.objects.create(
        name='Last Son', language=Language.objects.get(code='t8'))
    story.story_arc.add(story_arc)

    content = _page(client, reverse('topic_sequences',
                                    kwargs={'topic_id': kryptonians.id}))

    assert 'Story Arc' in content
    assert '<a href="%s">Last Son</a>' % story_arc.get_absolute_url() \
        in content


@pytest.mark.parametrize('url_name', ('show_topic', 'topic_sequences',
                                      'topic_tagged_characters',
                                      'topic_tagged_groups'))
def test_pages_of_a_deleted_topic_lead_to_its_history(client, catalog,
                                                      url_name):
    """A deleted topic has no page and no lists, as a deleted multiverse:
    they redirect to the change history."""
    topic = _topic('Deleted topic', [('Deleted topic', None)], deleted=True)

    response = client.get(reverse(url_name, kwargs={'topic_id': topic.id}))

    assert response.status_code == 302
    assert response['Location'] == reverse(
        'change_history', kwargs={'model_name': 'topic', 'id': topic.id})


def _queries(client, url):
    """Return the number of queries of the page, without the savepoints
    of the transaction of the test."""
    # the log holds a limited number of queries: start it empty
    reset_queries()
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    assert response.status_code == 200
    return len([query for query in context.captured_queries
                if 'SAVEPOINT' not in query['sql']])


def test_topic_page_queries_do_not_grow_with_the_names(client, catalog):
    """The page of a topic with 4 names, each with its stories, characters
    and groups, runs the queries of the page with 1 name: the topic, its
    type, its names, their languages and the three numbers."""
    topic = _topic('Dogs', [('dogs', None)],
                   topic_type=TopicType.objects.create(
                       name='Topic test type',
                       question=TopicQuestion.SUBJECT))
    _story(catalog['t7'], 'dogs')
    _character('Krypto', 'dogs')
    _character('Pets', 'dogs', group=True)
    url = topic.get_absolute_url()
    # the first page also fills the caches of the site
    _queries(client, url)
    one_name = _queries(client, url)
    for keyword, code in (('dog', None), ('cani', 't8'), ('cane', 't8')):
        TopicNameDetail.objects.create(
            topic=topic, keyword=Tag.objects.create(name=keyword),
            language=Language.objects.get(code=code) if code else None)
        _story(catalog[code or 't7'], keyword)
        _character('Dog %s' % keyword, keyword)
        _character('Dogs %s' % keyword, keyword, group=True)

    four_names = _queries(client, url)

    assert four_names == one_name == 7
    assert len(_names(_page(client, url))) == 4


# the queries of each list of a topic: the topic, the number of rows and
# the rows; the Sequences List also reads the choices of its filter and,
# for the rows of the page, their story arcs, features and publisher codes
LIST_QUERIES = {'topic_sequences': 16,
                'topic_tagged_characters': 3,
                'topic_tagged_groups': 3}


@pytest.mark.parametrize('url_name', LIST_QUERIES)
def test_list_queries_do_not_grow_with_the_rows(client, catalog, url_name):
    """A list of a topic with 4 rows runs the queries of the list with 1."""
    topic = _topic('Dogs', [('dogs', None)])
    url = reverse(url_name, kwargs={'topic_id': topic.id})

    def add_row(number):
        """Add a row to each list: a tagged story with a story arc, a
        tagged character and a tagged group."""
        story = _story(catalog['t7'], 'dogs')
        story.story_arc.add(StoryArc.objects.create(
            name='Arc %d' % number, language=story.issue.series.language))
        _character('Dog %d' % number, 'dogs')
        _character('Dogs %d' % number, 'dogs', group=True)

    add_row(1)
    _queries(client, url)
    one_row = _queries(client, url)
    for number in range(2, 5):
        add_row(number)

    four_rows = _queries(client, url)

    assert four_rows == one_row == LIST_QUERIES[url_name]
    assert len(_rows(client, url)) == 4


def test_keyword_page_links_to_the_topic_of_the_keyword(client,
                                                        kryptonians):
    """The page of a keyword that is a name of a topic has a line "Topic:"
    linking to the topic page, also when it lists one kind of record."""
    for kwargs in ({}, {'model_name': 'character'}):
        content = _page(client, reverse(
            'show_keyword', kwargs=dict(kwargs, keyword='Kryptonier')))

        assert ('<div class="mt-1"><span class="font-bold">Topic:</span> '
                '<a href="%s">Kryptonians [people of Krypton]</a></div>'
                % kryptonians.get_absolute_url()) in content


@pytest.mark.parametrize('keyword', ('Krypto-people', 'Kandorians',
                                     'Deleted topic'))
def test_keyword_page_without_a_topic_is_as_before(client, catalog,
                                                   kryptonians, keyword):
    """The page of a keyword that is no name, a deleted name or a name of
    a deleted topic has no line "Topic:"."""
    _topic('Deleted topic', [('Deleted topic', None)], deleted=True)
    _story(catalog['t7'], 'Kandorians', 'Deleted topic')

    response = client.get(reverse('show_keyword',
                                  kwargs={'keyword': keyword}))

    assert response.status_code == 200
    assert 'result_disclaimer' not in response.context
    assert 'Topic:' not in response.content.decode()


def test_keyword_page_queries_with_and_without_a_topic(client, catalog,
                                                       kryptonians):
    """The page of a keyword reads its topics with one query, with or
    without a topic."""
    _story(catalog['t7'], 'Kandorians')
    with_topic = reverse('show_keyword', kwargs={'keyword': 'Kryptonier'})
    without_topic = reverse('show_keyword', kwargs={'keyword': 'Kandorians'})
    _queries(client, with_topic)

    assert _queries(client, with_topic) == \
        _queries(client, without_topic) == 8


# markup in a keyword, a topic name and a disambiguation
MARKUP = '<b x> & "q"'
ESCAPED_MARKUP = '&lt;b x&gt; &amp; &quot;q&quot;'


def test_pages_escape_the_names_and_the_disambiguation(client, catalog):
    """The topic page, the row Topics of a character page and the line
    "Topic:" of a keyword page show the markup of a keyword, a topic name
    and a disambiguation as text."""
    topic = _topic(MARKUP, [(MARKUP, None)], disambiguation=MARKUP)
    _story(catalog['t7'], MARKUP)
    character = _character('Escaped Hero', MARKUP)
    CharacterNameDetail.objects.create(
        character=character, name=character.name, is_official_name=True)

    topic_link = '<a href="%s">%s [%s]</a>' % (
        topic.get_absolute_url(), ESCAPED_MARKUP, ESCAPED_MARKUP)

    for url in (reverse('show_character',
                        kwargs={'character_id': character.id}),
                reverse('show_keyword', kwargs={'keyword': MARKUP})):
        content = _page(client, url)

        assert '<b x>' not in content
        assert topic_link in content
    content = _page(client, topic.get_absolute_url())
    assert '<b x>' not in content
    assert re.search(r'<h1[^>]*>\s*%s\s*</h1>' % re.escape(ESCAPED_MARKUP),
                     content)
    assert _row(content, 'Disambiguation') == ESCAPED_MARKUP
    assert '>%s</a> (Testish T)' % ESCAPED_MARKUP in _row(content, 'Names')
