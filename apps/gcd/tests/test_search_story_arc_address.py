# -*- coding: utf-8 -*-
"""Tests of the addresses of the story arc search.

/story_arc/name/<text>/ lists the story arcs with the text in the name,
as the addresses of the other name searches do for their records. The
same address with /sort/<order>/ at its end sets the order.
"""

import re

import pytest

from apps.gcd.models import StoryArc
from apps.gcd.tests.test_name_search_id_batches import index_records
from apps.stddata.models import Language


def _story_arc(name):
    """Return a new story arc with this name."""
    language, _ = Language.objects.get_or_create(
        id=919, defaults={'code': 'q9', 'name': 'Testish B'})
    return StoryArc.objects.create(name=name, sort_name=name,
                                   language=language)


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'elasticsearch'))
@pytest.mark.parametrize('ending', ('', 'sort/alpha/', 'sort/chrono/'))
def test_the_address_with_a_text_lists_the_story_arcs(
        client, settings, monkeypatch, db, engine, ending):
    """The page lists the two story arcs that have the text in the name."""
    settings.USE_ELASTICSEARCH = engine
    found = [_story_arc('Night/Day Two'), _story_arc('Night/Day One')]
    other = _story_arc('Other Arc')
    index_records(monkeypatch, found)

    response = client.get('/story_arc/name/Night/Day/%s' % ending)

    assert response.status_code == 200
    links = re.findall(r'href="(/story_arc/\d+/)"',
                       response.content.decode())
    assert links == [found[1].get_absolute_url(),
                     found[0].get_absolute_url()]
    assert other.get_absolute_url() not in links
