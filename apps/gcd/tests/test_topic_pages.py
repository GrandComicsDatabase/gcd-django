# -*- coding: utf-8 -*-
"""Tests of the topic pages and of the line "Topic:" of a keyword page.

The topic page shows the names of the topic with their languages of use
and the numbers of its tagged stories, characters and groups, each linked
to its list. The page of a keyword links to the topic that has the
keyword as a name. The pages of the queue: the row Add Topic of the Add
page, the form with the keyword menu, Edit and Delete on the topic page,
the queue, the preview, the change history and the daily changes. Each
test creates its records.
"""

import re

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection, reset_queries
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from taggit.models import Tag

from apps.gcd.models import (Character, CharacterNameDetail, Group, Issue,
                             Publisher, Series, Story, StoryArc, StoryType,
                             Topic, TopicNameDetail, TopicQuestion,
                             TopicType)
from apps.gcd.models.story import STORY_TYPES
from apps.oi.tests.test_topic_revision import (PREFIX, _approve,
                                               _approved_topic, _data,
                                               _keywords, _make_user,
                                               _propose)
from apps.oi.views import _do_reserve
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
    assert reverse('change_history',
                   kwargs={'model_name': 'topic',
                           'id': kryptonians.id}) in content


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
    type, its names, their languages, the three numbers and the lock of
    the box Editing."""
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

    assert four_names == one_name == 8
    assert len(_names(_page(client, url))) == 4


# the queries of each list of a topic: the topic, the number of rows and
# the rows; the Sequences List also reads the choices of its filter, the
# ids of the rows of the page apart from the rows and, for these rows,
# their story arcs, features and publisher codes
LIST_QUERIES = {'topic_sequences': 17,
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


def test_sequences_list_sorts_and_counts_the_story_ids(client, kryptonians):
    """The Sequences List filtered by the core types, the link of the
    Number of Stories, is sorted by publication date, and its count and
    its sort read the ids of the stories, not their whole rows: no query
    selects the distinct stories with their titles."""
    later = Story.objects.get(keywords__name='Kryptonier')
    Issue.objects.filter(id=later.issue_id).update(key_date='1966-01-00')
    content = _page(client, kryptonians.get_absolute_url())
    url = _link(content, 'Number of Stories')

    reset_queries()
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)

    assert response.status_code == 200
    assert response.context['page'].paginator.count == 2
    assert [row.record.id for row in response.context['table'].page
            .object_list][-1] == later.id
    assert not [query for query in context.captured_queries
                if 'DISTINCT' in query['sql']
                and '`gcd_story`.`title`' in query['sql']]


def test_sequences_list_export_has_all_its_rows(client, kryptonians):
    """The export of the Sequences List, for a user who is logged in, has
    a line for each sequence of the list, with its publisher."""
    client.force_login(_make_user('topic_exporter'))

    response = client.get(reverse('topic_sequences',
                                  kwargs={'topic_id': kryptonians.id}),
                          {'_export': 'csv'})

    assert response.status_code == 200
    export = response.content.decode()
    assert len(export.splitlines()) == 4
    assert export.count('Topic Test Publisher') == 3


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


@pytest.fixture
def indexers(db):
    """Return an indexer who proposes the topics and an editor who
    approves them."""
    return (_make_user('topic-page-author'),
            _make_user('topic-page-editor', approver=True))


def _topic_names(label, count):
    """Return the names of a new topic: count new keywords in use, each
    for every language; the first one is the official name."""
    return [(keyword, None) for keyword in _keywords(
        *['%s %d-%d' % (label, count, number) for number in range(count)])]


MENU_URL = 'data-autocomplete-light-url="%s"'
# select2.js with DEBUG, select2.min.js without.
MENU_SCRIPT = 'autocomplete_light/select2'


def test_add_page_leads_to_the_topic_form(client, indexers):
    """The Add page has the row Add Topic, whose form has the official
    name on top, then the disambiguation, then the other names, each
    keyword with the menu that never creates one."""
    client.force_login(indexers[0])

    assert '<a href="%s">Add Topic</a>' % reverse('add_topic') in \
        _page(client, reverse('add'))
    content = _page(client, reverse('add_topic'))
    assert MENU_URL % reverse('topic_keyword_autocomplete') in content
    assert MENU_SCRIPT in content
    assert content.index('Official name') < \
        content.index('Disambiguation') < content.index('Additional Names')


def test_topic_page_edit_delete_and_history(client, indexers):
    """A signed-in user finds Edit and Delete on the topic page, the
    approved change is in the change history, and the edit loads the
    keyword menu."""
    author, editor = indexers
    topic = _approved_topic(client, author, editor,
                            _topic_names('Cave', 1))
    added = topic.revisions.get().changeset

    content = _page(client, topic.get_absolute_url())
    for url_name in ('reserve_revision', 'delete_revision'):
        assert reverse(url_name, kwargs={'model_name': 'topic',
                                         'id': topic.id}) in content
    content = _page(client, reverse('change_history', kwargs={
        'model_name': 'topic', 'id': topic.id}))
    assert reverse('compare', kwargs={'id': added.id}) in content
    changeset = _do_reserve(author, topic, 'topic')
    client.force_login(author)
    content = _page(client, reverse('edit', kwargs={'id': changeset.id}))
    assert MENU_URL % reverse('topic_keyword_autocomplete') in content
    assert MENU_SCRIPT in content


def _keyword_menu_classes(content):
    """Return the class names of each keyword select of the page."""
    return [classes.split() for classes in re.findall(
        r'<select name="[^"]*-keyword" class="([^"]*)"', content)]


def test_keyword_menus_open_on_add_and_edit(client, indexers):
    """No keyword select of Add Topic and of its edit has the class
    select2: select2 gives it to its own box, and on a mouse press closes
    every open menu but the nearest element with that class, so a select
    with it closes its menu as it opens and nothing can be typed."""
    author, editor = indexers
    client.force_login(author)
    add_menus = _keyword_menu_classes(_page(client, reverse('add_topic')))
    topic = _approved_topic(client, author, editor,
                            _topic_names('Lair', 1))
    changeset = _do_reserve(author, topic, 'topic')
    client.force_login(author)
    edit_menus = _keyword_menu_classes(
        _page(client, reverse('edit', kwargs={'id': changeset.id})))

    assert len(add_menus) == 2
    assert len(edit_menus) == 2
    assert [menu for menu in add_menus + edit_menus
            if 'select2' in menu] == []


def _name_rows(content):
    """Return the class names and the other attributes of each row of the
    names, by the number of its form."""
    rows = {}
    for row in content.split('<tr class="')[1:]:
        match = re.search(r'name="%s-(\d+)-keyword"' % PREFIX, row)
        if match:
            classes, attributes = row[:row.index('>')].split('"', 1)
            rows[int(match.group(1))] = (classes.split(), attributes.split())
    return rows


def test_add_page_back_with_an_error_hides_the_empty_name_row(client,
                                                               indexers):
    """Add Topic opens with its empty row hidden, the one Add Another
    copies; when the page comes back with an error, the rows sent with a
    keyword are shown and the rows sent empty stay hidden. A row of the
    names is a row of an editing table, whose display in output.css
    outranks the class hidden: the row is hidden by its hidden attribute
    with the class that output.css gives display none for it."""
    author, editor = indexers
    kree = _topic_names('Kree', 1)
    _approved_topic(client, author, editor, kree)
    data = _data(_topic_names('Cave', 1) + kree)
    # the empty row the page opened with, the row of Add Another with
    # Kree, then a row of Add Another left empty
    for field in ('keyword', 'language'):
        data['%s-2-%s' % (PREFIX, field)] = data['%s-1-%s' % (PREFIX, field)]
        data['%s-1-%s' % (PREFIX, field)] = ''
        data['%s-3-%s' % (PREFIX, field)] = ''
    data['%s-TOTAL_FORMS' % PREFIX] = '4'
    client.force_login(author)

    response = client.post(reverse('add_topic'), data)

    content = response.content.decode()
    rows = _name_rows(content)
    assert response.status_code == 200
    assert 'is already a name of the topic' in content
    assert sorted(rows) == [0, 1, 2, 3]
    for empty in (1, 3):
        classes, attributes = rows[empty]
        assert 'hidden' in attributes
        assert '[&[hidden]]:hidden' in classes
    for sent in (0, 2):
        assert 'hidden' not in rows[sent][1]


def test_queue_preview_and_compare_with_1_and_10_names(client, indexers):
    """A proposed topic is in the section Topics of the queue; its preview
    shows the names without the numbers and its compare page the names.
    The queries of the three pages do not grow with the names; the queue
    reads one revision per change, as for every type of record."""
    author, editor = indexers
    counts = []
    for count in (1, 10):
        names = _topic_names('Cave', count)
        changeset = _propose(client, author, _data(names))
        revision = changeset.topicrevisions.get()
        client.force_login(editor)
        urls = (reverse('pending'),
                reverse('preview_revision', kwargs={'model_name': 'topic',
                                                    'id': revision.id}),
                reverse('compare', kwargs={'id': changeset.id}))
        queue, preview, compare = (_page(client, url) for url in urls)
        counts.append([_queries(client, url) for url in urls])

        assert 'href="#Topics"' in queue
        assert re.search(r'<h1[^>]*>\s*Cave %d-0\s*</h1>' % count, preview)
        assert 'Number of Stories' not in preview
        assert all(keyword.name in compare for keyword, code in names)
        assert _approve(client, editor, changeset).status_code == 302
    assert counts[0] == counts[1], counts

    # the queue reads the revision of each change, as for every type of
    # record; the type of the topic comes with it, not in a query more
    locations = TopicType.objects.get(name='Locations')
    queue = []
    for label in ('Lair', 'Den', 'Hideout'):
        _propose(client, author, _data(_topic_names(label, 1),
                                       topic_type=locations))
        client.force_login(editor)
        queue.append(_queries(client, reverse('pending')))
    assert queue == [queue[0], queue[0] + 1, queue[0] + 2], queue


def _daily_changes(client):
    """Return the content of the changes of today and its queries."""
    url = reverse('changes_today')
    return _page(client, url), _queries(client, url)


def test_daily_changes_with_and_without_topics(client, indexers):
    """Without topics of the day the daily changes have no section Topic;
    with 1 or 10 topics they list each with its change history, with three
    queries more in both cases: the menu at the top counts twice and the
    section reads the rows, as for the creators."""
    author, editor = indexers
    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    content, without_topics = _daily_changes(client)
    assert 'Topic (' not in content
    counts = []
    for count in (1, 10):
        topics = [_approved_topic(client, author, editor,
                                  _topic_names('Day %d' % count, number + 1))
                  for number in range(count)]
        client.logout()

        content, queries = _daily_changes(client)

        assert 'href="#Topics"' in content
        for topic in topics:
            assert reverse('change_history', kwargs={
                'model_name': 'topic', 'id': topic.id}) in content
        counts.append(queries)
    assert counts == [without_topics + 3] * 2


def test_add_topic_needs_the_permission_to_reserve(client):
    """An indexer who cannot reserve does not open Add Topic and goes to
    the login page, as for the other Add pages."""
    indexer = _make_user('topic_no_reserve')
    indexer.user_permissions.clear()
    client.force_login(indexer)

    response = client.get(reverse('add_topic'))

    assert response.status_code == 302
    assert response.url.startswith(settings.LOGIN_URL)


def test_names_start_with_the_official_name(client, catalog):
    """The row Names starts with the official name also when another name
    comes before it in alphabetical order: Gotham City, then Gotham."""
    topic = _topic('Gotham City', [('Gotham City', None), ('Gotham', None)])

    content = _page(client, topic.get_absolute_url())

    assert _row(content, 'Names') == ', '.join((
        _keyword_link('Gotham City'), _keyword_link('Gotham')))


@pytest.mark.parametrize('other', ({'deleted': True}, {'type_name': 'ad'}))
def test_name_languages_count_the_stories_of_the_number(client, catalog,
                                                        other):
    """The languages beside a name come from the stories that the Number
    of Stories counts: a language whose only story with the name is
    deleted, or an advertisement, is not shown."""
    topic = _topic('Kryptonians', [('Kryptonier', None)])
    _story(catalog['t7'], 'Kryptonier')
    _story(catalog['t8'], 'Kryptonier', **other)

    content = _page(client, topic.get_absolute_url())

    assert _row(content, 'Names') == _keyword_link('Kryptonier',
                                                   'Testish T')
    assert re.search(r'>1</a>', _row(content, 'Number of Stories'))


def test_name_in_two_languages_is_shown_once(client, catalog):
    """A keyword that is a name in two languages, jul in Danish and in
    Swedish, appears once in the row Names."""
    topic = _topic('Christmas', [('jul', 't7'), ('jul', 't8')])

    content = _page(client, topic.get_absolute_url())

    assert _row(content, 'Names') == _keyword_link('jul')


def test_languages_of_a_name_most_stories_first(client, catalog):
    """Among the languages of a name, the language with more stories comes
    first, before a language that comes earlier by name."""
    topic = _topic('Kryptonians', [('Kryptonier', None)])
    _story(catalog['t7'], 'Kryptonier')
    _story(catalog['t7'], 'Kryptonier')
    _story(catalog['t8'], 'Kryptonier')

    content = _page(client, topic.get_absolute_url())

    assert _row(content, 'Names') == _keyword_link(
        'Kryptonier', 'Testish T, Otherish T')


def _topic_lines(content):
    """Return the links of the lines "Topic:" of a keyword page."""
    return re.findall(r'<span class="font-bold">Topic:</span> '
                      r'<a href="([^"]*)">', content)


def test_keyword_page_shows_a_topic_once(client, catalog):
    """Two keywords with the same text in a different case, Batcave and
    batcave, both names of the topic Batcave, give one line "Topic:" on
    the page of the keyword."""
    upper = Tag.objects.create(name='Batcave', slug='batcave-topic-1')
    lower = Tag.objects.create(name='batcave', slug='batcave-topic-2')
    _story(catalog['t7'], upper, lower)
    topic = Topic.objects.create(name='Batcave')
    TopicNameDetail.objects.create(topic=topic, keyword=upper,
                                   is_official_name=True)
    TopicNameDetail.objects.create(topic=topic, keyword=lower)

    content = _page(client, reverse('show_keyword',
                                    kwargs={'keyword': 'Batcave'}))

    assert _topic_lines(content) == [topic.get_absolute_url()]


def test_keyword_page_topics_in_the_order_of_the_keywords(client,
                                                          catalog):
    """Two keywords with the same text, each a name of its own topic, give
    their lines "Topic:" in the order of the keywords, the older keyword
    first, whatever the order of the topics."""
    older = Tag.objects.create(name='Batcave', slug='batcave-order-1')
    newer = Tag.objects.create(name='batcave', slug='batcave-order-2')
    _story(catalog['t7'], older, newer)
    newer_topic = Topic.objects.create(name='Batcave',
                                       disambiguation='Earth-Two')
    older_topic = Topic.objects.create(name='Batcave',
                                       disambiguation='Earth-One')
    TopicNameDetail.objects.create(topic=newer_topic, keyword=newer,
                                   is_official_name=True)
    TopicNameDetail.objects.create(topic=older_topic, keyword=older,
                                   is_official_name=True)

    content = _page(client, reverse('show_keyword',
                                    kwargs={'keyword': 'Batcave'}))

    assert _topic_lines(content) == [older_topic.get_absolute_url(),
                                     newer_topic.get_absolute_url()]


def test_sequences_list_rows_in_the_order_of_the_table(client, catalog):
    """The Sequences List shows its rows by publication date, and in the
    reverse order when the user sorts by the column Publication Date,
    also when the stories were entered in another order."""
    stories = {}
    for name, key_date in (('middle', '1966-01-00'),
                           ('latest', '1967-01-00'),
                           ('earliest', '1965-01-00')):
        stories[name] = _story(catalog['t7'], 'dogs')
        Issue.objects.filter(id=stories[name].issue_id).update(
            key_date=key_date)
    topic = _topic('Dogs', [('dogs', None)])
    url = reverse('topic_sequences', kwargs={'topic_id': topic.id})

    for data, order in (({}, ['earliest', 'middle', 'latest']),
                        ({'sort': '-publication_date'},
                         ['latest', 'middle', 'earliest'])):
        response = client.get(url, data)

        assert response.status_code == 200
        assert [row.record for row in response.context['table'].page
                .object_list] == [stories[name] for name in order]


def test_sequences_export_queries_do_not_grow_with_the_rows(client,
                                                            catalog):
    """The export of the Sequences List with 4 rows, each with a story
    arc, runs the queries of the export with 1 row, and has all its
    rows."""
    client.force_login(_make_user('topic_export_queries'))
    topic = _topic('Dogs', [('dogs', None)])
    url = '%s?_export=csv' % reverse('topic_sequences',
                                     kwargs={'topic_id': topic.id})

    def add_row(number):
        """Add a tagged story with a story arc."""
        story = _story(catalog['t7'], 'dogs')
        story.story_arc.add(StoryArc.objects.create(
            name='Arc %d' % number, language=story.issue.series.language))

    add_row(1)
    _queries(client, url)
    one_row = _queries(client, url)
    for number in range(2, 5):
        add_row(number)

    four_rows = _queries(client, url)

    assert four_rows == one_row
    export = client.get(url).content.decode()
    assert len(export.splitlines()) == 5
    assert all('Arc %d' % number in export for number in range(1, 5))


def test_my_daily_changes_leave_out_the_topics_of_others(client,
                                                         indexers):
    """The daily changes of a user list the topics the user changed, not
    those changed by another user."""
    author, editor = indexers
    other = _make_user('topic-page-other')
    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    topic = _approved_topic(client, author, editor,
                            _topic_names('Mine', 1))
    history = reverse('change_history', kwargs={'model_name': 'topic',
                                                'id': topic.id})

    for user, listed in ((author, True), (other, False)):
        client.force_login(user)
        content = _page(client, reverse('my_changes_today'))

        assert (history in content) == listed


def test_daily_changes_types_of_the_topics(client, indexers):
    """The section Topics of the daily changes shows the type of each
    topic, "without type" for a topic without one, and reads the types
    with the same queries for 1 and for 3 topics with a type."""
    author, editor = indexers
    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    _approved_topic(client, author, editor, _topic_names('Untyped', 1))
    client.logout()
    content = _daily_changes(client)[0]
    assert re.search(r'<td>\s*without type\s*</td>', content)
    counts = []
    for label, count, total in (('Typed', 1, 2), ('More typed', 2, 4)):
        for number in range(count):
            _approved_topic(
                client, author, editor, _topic_names(label, number + 1),
                topic_type=TopicType.objects.create(
                    name='%s type %d' % (label, number),
                    question=TopicQuestion.SUBJECT))
        client.logout()

        content, queries = _daily_changes(client)

        assert content.count('<td> <a href="/topic/') == total
        counts.append(queries)
    assert 'More typed type 1' in content
    assert counts[0] == counts[1], counts


def test_topic_without_notes_has_no_heading_notes(client, catalog):
    """A topic without notes shows no heading Notes; a topic with notes
    shows the heading and the notes."""
    without_notes = _topic('Gothamites', [])
    with_notes = _topic('Metropolitans', [], notes='People of Metropolis.')

    assert 'Notes:' not in _page(client, without_notes.get_absolute_url())
    content = _page(client, with_notes.get_absolute_url())
    assert '<h3 class="mt-2">Notes:</h3>' in content
    assert 'People of Metropolis.' in content
