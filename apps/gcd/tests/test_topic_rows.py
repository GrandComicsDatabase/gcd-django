"""
Tests of the row Topics on the character and group pages.

The row comes under the row Keywords, which stays as it is, and only
when a keyword of the record is a name of a topic.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from taggit.models import Tag

from apps.gcd.models import (Character, CharacterNameDetail, Group,
                             GroupNameDetail, Topic, TopicNameDetail)
from apps.stddata.models import Language


@pytest.fixture
def records(db):
    """
    Returns a character and a group, each tagged with the keywords
    Bat-Cave and Kryptonians, with their pages.
    """
    language = Language.objects.get_or_create(
        code='en', defaults={'name': 'English'})[0]
    character = Character.objects.create(
        name='Example Hero', sort_name='Example Hero', language=language)
    CharacterNameDetail.objects.create(
        character=character, name=character.name, is_official_name=True)
    group = Group.objects.create(
        name='Example Team', sort_name='Example Team', language=language)
    GroupNameDetail.objects.create(
        group=group, name=group.name, is_official_name=True)
    for record in (character, group):
        record.keywords.add('Bat-Cave', 'Kryptonians')
    return [
        (character, 'character',
         reverse('show_character', kwargs={'character_id': character.id})),
        (group, 'group',
         reverse('show_group', kwargs={'group_id': group.id}))]


def _topic(name, keyword, deleted=False):
    """
    Creates a topic with the keyword as its official name.
    """
    topic = Topic.objects.create(name=name, deleted=deleted)
    TopicNameDetail.objects.create(
        topic=topic, is_official_name=True,
        keyword=Tag.objects.get(name=keyword))
    return topic


def _keywords_row(record, model_name):
    """
    Returns the row Keywords as beta renders it.
    """
    links = '; '.join(
        '<a href="%s%s/">%s</a>' % (
          reverse('show_keyword', kwargs={'keyword': keyword}),
          model_name, keyword)
        for keyword in ('Bat-Cave', 'Kryptonians'))
    return ('            <tr>\n'
            '              <td>Keywords:</td>\n'
            '              <td>%s</td>\n'
            '            </tr>\n' % links)


def _topics_row(*topics):
    """
    Returns the row Topics with the links to the topics.
    """
    links = '; '.join('<a href="%s">%s</a>' % (topic.get_absolute_url(),
                                               topic.name)
                      for topic in topics)
    return ('            <tr>\n'
            '              <td>Topics:</td>\n'
            '              <td>%s</td>\n'
            '            </tr>\n' % links)


def _page(client, url):
    """
    Returns the HTML of the page.
    """
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def test_page_without_topics(client, records):
    """
    Without topics the row Keywords is as on beta and there is no row
    Topics.
    """
    for record, model_name, url in records:
        page = _page(client, url)
        assert _keywords_row(record, model_name) in page
        assert 'Topics:' not in page


def test_page_with_one_and_two_topics(client, records):
    """
    The row Topics links each topic, by name, under the row Keywords.
    """
    batcave = _topic('Batcave', 'Bat-Cave')
    for record, model_name, url in records:
        page = _page(client, url)
        keywords = page.index(_keywords_row(record, model_name))
        assert page.index(_topics_row(batcave)) > keywords
    kryptonians = _topic('Kryptonians', 'Kryptonians')
    for record, model_name, url in records:
        assert _topics_row(batcave, kryptonians) in _page(client, url)


def test_deleted_topic_and_name_not_shown(client, records):
    """
    A deleted topic, or a topic whose name is deleted, is not shown.
    """
    _topic('Kryptonians', 'Kryptonians', deleted=True)
    batcave = _topic('Batcave', 'Bat-Cave')
    batcave.topic_names.update(deleted=True)
    for record, model_name, url in records:
        assert 'Topics:' not in _page(client, url)


def test_queries_constant_in_topics(client, records):
    """
    A page with three topics makes as many queries as with one.
    """
    _topic('Batcave', 'Bat-Cave')
    counts = []
    for keywords in (1, 3):
        if keywords == 3:
            for record, model_name, url in records:
                record.keywords.add('Christmas', 'Gotham')
            _topic('Christmas', 'Christmas')
            _topic('Gotham City', 'Gotham')
        for record, model_name, url in records:
            with CaptureQueriesContext(connection) as context:
                page = _page(client, url)
            assert page.count('Topics:') == 1
            counts.append(len(context.captured_queries))
    assert counts[:2] == counts[2:]


def test_topic_with_two_names_of_the_record_shown_once(client, records):
    """
    A record tagged with Bat-Cave and Batcave, two names of the topic
    Batcave, shows the topic once in the row Topics.
    """
    batcave = _topic('Batcave', 'Bat-Cave')
    for record, model_name, url in records:
        record.keywords.add('Batcave')
    TopicNameDetail.objects.create(topic=batcave,
                                   keyword=Tag.objects.get(name='Batcave'))
    for record, model_name, url in records:
        assert _topics_row(batcave) in _page(client, url)


def test_topics_by_name_then_disambiguation(client, records):
    """
    The row Topics lists the topics by name, then by disambiguation,
    whatever the order in which they were added.
    """
    kryptonians = _topic('Kryptonians', 'Kryptonians')
    earth_two = _topic('Batcave', 'Bat-Cave')
    for record, model_name, url in records:
        record.keywords.add('Batcave')
    earth_one = _topic('Batcave', 'Batcave')
    Topic.objects.filter(id=earth_two.id).update(disambiguation='Earth-Two')
    Topic.objects.filter(id=earth_one.id).update(disambiguation='Earth-One')
    links = '; '.join('<a href="%s">%s</a>' % (topic.get_absolute_url(),
                                               text)
                      for topic, text in ((earth_one, 'Batcave [Earth-One]'),
                                          (earth_two, 'Batcave [Earth-Two]'),
                                          (kryptonians, 'Kryptonians')))
    for record, model_name, url in records:
        assert '<td>%s</td>' % links in _page(client, url)
