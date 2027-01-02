# -*- coding: utf-8 -*-
"""Tests of the order of the story searches with Elasticsearch.

The heading of a column sorts the whole list, of which a page shows a
part. The order of each column ends with the id, so that it is unique.
"""

import pytest
from haystack.query import SearchQuerySet

from apps.gcd.models import Story
from apps.gcd.models.story import HaystackMatchedStoryTable, \
                                  HaystackStoryTable
from apps.gcd.tests.test_name_search_id_batches import index_records


@pytest.mark.parametrize('direction', ('', '-'),
                         ids=('ascending', 'descending'))
@pytest.mark.parametrize('column', ('story', 'issue', 'publisher',
                                    'publication_date'))
@pytest.mark.parametrize(('table_class', 'options'), (
    (HaystackStoryTable, {}),
    (HaystackMatchedStoryTable, {'target': 'script'})),
    ids=('stories', 'matched_stories'))
def test_order_of_each_column_ends_with_the_id(monkeypatch, table_class,
                                               options, column, direction):
    """
    Stories of one issue, publisher or date have the same sort values:
    the id comes last, so that each story is on one page of the list only.
    """
    server = index_records(monkeypatch, [])
    table = table_class(SearchQuerySet().models(Story),
                        order_by=direction + column, **options)

    assert list(table.rows) == []

    assert server.bodies
    for body in server.bodies:
        assert len(body['sort']) > 1
        assert body['sort'][-1] == {'django_id': {'order': 'asc'}}
