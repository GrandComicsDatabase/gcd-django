# -*- coding: utf-8 -*-
"""
The Feature List pages of a creator, character and group run as many
queries for many rows as for one row, and show each row with its name,
its language and the letter of its feature type.
"""
import pytest

from apps.gcd.tests.test_character_list_queries import FEW, MANY, \
                                                      MANY_ROWS, build_set, \
                                                      get_page

# each Feature List page: its URL name and the object of the set whose
# list it is
PAGES = [('creator_features', 'creator_id', 'creator'),
         ('character_features', 'character_id', 'hero'),
         ('group_features', 'group_id', 'group')]


@pytest.fixture
def sets(db):
    """A set of stories with one row and a set with several rows."""
    return {FEW: build_set(FEW, 1), MANY: build_set(MANY, MANY_ROWS)}


@pytest.mark.parametrize(('url_name', 'argument', 'key'), PAGES)
def test_feature_list_queries_do_not_grow_with_rows(client, sets, url_name,
                                                    argument, key):
    """
    The list of the set with several rows runs as many queries as the
    list of the set with one row.
    """
    # the first page of the run also fills the caches of the site, with
    # queries that no later page makes
    get_page(client, url_name, argument, sets[FEW][key])
    _, few_queries = get_page(client, url_name, argument, sets[FEW][key])
    _, many_queries = get_page(client, url_name, argument, sets[MANY][key])

    assert many_queries == few_queries


@pytest.mark.parametrize(('url_name', 'argument', 'key'), PAGES)
def test_feature_list_shows_every_row(client, sets, url_name, argument,
                                      key):
    """
    Each feature of a row is listed with its name, the name of its
    language and the first letter of its feature type, as the feature
    type is not the first one.
    """
    content, _ = get_page(client, url_name, argument, sets[MANY][key])

    for row in sets[MANY]['rows']:
        feature = row['feature']
        assert '>%s (%s) [%s]</a>' % (feature.name, feature.language.name,
                                      feature.feature_type.name[0]) \
            in content
