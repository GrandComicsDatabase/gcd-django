"""The menu of the keywords for the names of a topic.

Add Topic and the edit of a topic choose each name from the keywords
already on the records: the menu lists them by their text, as the menu of
the keywords of a story, and never creates a keyword.
"""
import json

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from taggit.models import Tag

pytestmark = pytest.mark.django_db


@pytest.fixture
def menu_client(client):
    """Return a client signed in as a user: the menu asks for a login."""
    client.force_login(User.objects.create_user('topic_menu_user'))
    return client


def _menu(client, data):
    """Return the entries of the menu and whether more follow."""
    response = client.get(reverse('topic_keyword_autocomplete'), data)
    assert response.status_code == 200
    page = json.loads(response.content)
    return page['results'], page['pagination']['more']


def _texts(client, data):
    """Return the texts of the entries of the menu and whether more follow."""
    results, more = _menu(client, data)
    return [result['text'] for result in results], more


def test_entries_are_the_text_of_the_keywords(menu_client):
    """
    The entries show the text of the keyword only, with no number; three
    keywords with the same text follow the order of their ids.
    """
    first = Tag.objects.create(name='Belleau Wood', slug='belleau-wood-1')
    second = Tag.objects.create(name='Belleau Wood', slug='belleau-wood-2')
    third = Tag.objects.create(name='Belleau Wood', slug='belleau-wood-3')

    results, more = _menu(menu_client, {'q': 'Belleau'})

    assert [result['id'] for result in results] == [
        str(first.id), str(second.id), str(third.id)]
    assert [result['text'] for result in results] == ['Belleau Wood'] * 3
    assert not more


def test_keyword_with_the_text_comes_first(menu_client):
    """The keyword with exactly the typed text precedes the longer ones."""
    longer = Tag.objects.create(name='Batcave Annex', slug='batcave-annex')
    before = Tag.objects.create(name='Abatcave', slug='abatcave')
    exact = Tag.objects.create(name='Batcave', slug='batcave')

    texts, more = _texts(menu_client, {'q': 'batcave'})

    assert texts == [exact.name, before.name, longer.name]


def test_menu_creates_no_keyword(menu_client):
    """The menu offers no new keyword and refuses to create one."""
    texts, more = _texts(menu_client, {'q': 'Belleau Wood Memorial'})
    assert texts == []

    response = menu_client.post(reverse('topic_keyword_autocomplete'),
                                {'text': 'Belleau Wood Memorial'})

    assert response.status_code == 403
    assert not Tag.objects.filter(name='Belleau Wood Memorial').exists()


def test_menu_asks_for_a_login(client):
    """Without a login the menu sends to the login page."""
    response = client.get(reverse('topic_keyword_autocomplete'),
                          {'q': 'Bat'})
    assert response.status_code == 302


def test_queries_do_not_grow_with_the_entries(menu_client):
    """1, 5 and 10 entries take the same queries; the next page follows."""
    counts = []
    for number in (1, 5, 10):
        prefix = 'Batmenu%02d' % number
        keywords = [Tag.objects.create(name='%s %d' % (prefix, index),
                                       slug='%s-%d' % (prefix, index))
                    for index in range(number)]

        with CaptureQueriesContext(connection) as context:
            texts, more = _texts(menu_client, {'q': prefix})

        assert texts == [keyword.name for keyword in keywords]
        counts.append(len(context.captured_queries))
    assert counts[0] == counts[1] == counts[2]
    Tag.objects.create(name='Batmenu10 99', slug='batmenu10-99')
    texts, more = _texts(menu_client, {'q': 'Batmenu10'})
    assert len(texts) == 10 and more
    texts, more = _texts(menu_client, {'q': 'Batmenu10', 'page': 2})
    assert texts == ['Batmenu10 99']
    assert not more


def test_spaces_around_the_text_are_ignored(menu_client):
    """Spaces typed around the text find the keywords that the text
    finds, the keyword with exactly the text first."""
    longer = Tag.objects.create(name='Batcave Annex', slug='batcave-annex')
    exact = Tag.objects.create(name='Batcave', slug='batcave')

    texts, more = _texts(menu_client, {'q': '  batcave '})

    assert texts == [exact.name, longer.name]
