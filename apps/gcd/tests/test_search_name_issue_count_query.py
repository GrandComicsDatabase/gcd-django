# -*- coding: utf-8 -*-
"""The issue counts of the character, group and feature name searches.

Each row of these searches shows the number of issues of the record, a
count that joins the appearances and the stories of all the records
found. The rule of the site is that every request ends within 1 s, with
few queries, constant in the rows. So only the query of the rows of the
page joins the stories: the languages of the filter form and the total
of the found records are read from the records alone.
"""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Character, CharacterNameDetail, Feature, \
                            Group, GroupNameDetail, Issue, Publisher, \
                            Series, Story, StoryCharacter, StoryType
from apps.gcd.models.feature import FeatureType
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db

NAME = 'Issue Count Test'
# The story table, which the query of the issue counts joins.
STORY_TABLE = connection.ops.quote_name(Story._meta.db_table)


class _SearchEngine:
    """Stand in for the search engine, which finds the matching records."""

    def filter(self, **kwargs):
        """Keep the searched field, where the name of the tests is."""
        self.field = next(iter(kwargs))
        return self

    def models(self, model):
        """Search the records of `model`."""
        self.model = model
        return self

    @property
    def query(self):
        """The query of the search, which reads the ids of the matches."""
        return self

    def run_ids(self):
        """Return the ids of the matching records, as the engine does."""
        return list(self.model.objects
                              .filter(**{self.field + '__startswith': NAME})
                              .values_list('pk', flat=True))


def _language(number):
    """Return a test language, made once."""
    return Language.objects.get_or_create(
        id=980 + number,
        defaults={'code': 'u%d' % number,
                  'name': 'Testish U%d' % number})[0]


def _issues(number):
    """Return `number` issues of a test series."""
    country = Country.objects.get_or_create(
        id=981, defaults={'code': 'u1', 'name': 'Testland U1'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1960)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', publisher=publisher,
        country=country, language=_language(1), year_began=1960,
        is_comics_publication=True)
    return [Issue.objects.create(series=series, number=str(sort_code),
                                 sort_code=sort_code)
            for sort_code in range(1, number + 1)]


def _story(issue):
    """Add a comic story to the issue."""
    type_id = STORY_TYPES['comic story']
    story_type = StoryType.objects.get_or_create(
        id=type_id, defaults={'name': 'comic story',
                              'sort_code': type_id})[0]
    return Story.objects.create(issue=issue, title='Test Story',
                                type=story_type, page_count=1,
                                sequence_number=issue.story_set.count())


def _character_name(name, language):
    """Add a character with its name."""
    character = Character.objects.create(name=name, sort_name=name,
                                         language=language)
    return CharacterNameDetail.objects.create(name=name, sort_name=name,
                                              character=character)


def _character(name, language, issues):
    """Add a character that appears in a story of each issue."""
    character_name = _character_name(name, language)
    for issue in issues:
        StoryCharacter.objects.create(story=_story(issue),
                                      character=character_name)
    return character_name.character


def _group(name, language, issues):
    """Add a group, with a member that appears in a story of each issue."""
    group = Group.objects.create(name=name, sort_name=name,
                                 language=language)
    group_name = GroupNameDetail.objects.create(name=name, sort_name=name,
                                                group=group)
    member = _character_name('Member', language)
    for issue in issues:
        appearance = StoryCharacter.objects.create(story=_story(issue),
                                                   character=member)
        appearance.group_name.add(group_name)
    return group


def _feature(name, language, issues):
    """Add a feature of a story of each issue."""
    feature_type = FeatureType.objects.get_or_create(
        id=981, defaults={'name': 'Test Type'})[0]
    feature = Feature.objects.create(name=name, sort_name=name, genre='',
                                     language=language,
                                     feature_type=feature_type)
    for issue in issues:
        _story(issue).feature_object.add(feature)
    return feature


def _issue_list_url(record):
    """Return the address of the issue list that the issue count links."""
    if isinstance(record, Feature):
        return reverse('feature_issues', kwargs={'feature_id': record.id})
    return record.get_issue_list_url()


# For each search: the names of its page and of its inline search, the
# keyword of the searched text in the address, the function that adds a
# record and the name of the records in the total.
SEARCHES = {
  'character': ('character_by_name', 'character_search_hx',
                'character_name', _character, 'characters'),
  'group': ('group_by_name', 'group_search_hx', 'group_name', _group,
            'groups'),
  'feature': ('feature_by_name', 'feature_search_hx', 'feature_name',
              _feature, 'features'),
}


def _records(add):
    """
    Add three records that match: two in a first language, in 2 and 1
    issues, and one in a second language, in 3 issues. Return each record
    with its number of issues.
    """
    issues = _issues(3)
    return [(add('%s 1' % NAME, _language(1), issues[:2]), 2),
            (add('%s 2' % NAME, _language(1), issues[2:]), 1),
            (add('%s 3' % NAME, _language(2), issues), 3)]


def _check_rows(page, shown, hidden):
    """
    The page shows each shown record with its language and its issue
    count, linked to its issues, and none of the hidden records.
    """
    text = re.sub(r'<[^>]+>', '', page)
    for record, issue_count in shown:
        assert '%s (%s)' % (record.name, record.language.name) in text
        assert 'href="%s">%d</a>' % (_issue_list_url(record),
                                     issue_count) in page
    for record, issue_count in hidden:
        assert record.name not in text


def _check_language_filter(page, shown):
    """
    The page holds the filter form of the languages, which offers the
    languages of the shown records and no other language.
    """
    choices = set(re.findall(r'id="language_(\d+)"', page))
    assert choices == {str(record.language.id) for record, _ in shown}


def _story_queries(context):
    """Return the queries that join the story table."""
    return [query['sql'] for query in context.captured_queries
            if STORY_TABLE in query['sql']]


@pytest.mark.parametrize('engine', (False, True),
                         ids=('database', 'search_engine'))
@pytest.mark.parametrize('filtered', (False, True),
                         ids=('all_languages', 'one_language'))
@pytest.mark.parametrize('search', SEARCHES)
def test_page_joins_the_stories_in_one_query(client, settings, monkeypatch,
                                             engine, filtered, search):
    """
    The page of three records, also with a language filter, reads the
    issue counts in the query of its rows alone, and shows each row with
    its issue count and language, the languages of the shown records in
    the filter form, and the total of the records.
    """
    url_name, hx_name, keyword, add, plural = SEARCHES[search]
    settings.USE_ELASTICSEARCH = engine
    monkeypatch.setattr('apps.gcd.views.search.SearchQuerySet',
                        _SearchEngine)
    records = _records(add)
    url = reverse(url_name, kwargs={keyword: NAME})
    shown, hidden = records, []
    params = {}
    if filtered:
        params = {'language': _language(1).id}
        shown, hidden = records[:2], records[2:]
    # the first page also fills the caches of the site
    client.get(url, params)

    with CaptureQueriesContext(connection) as context:
        response = client.get(url, params)

    assert response.status_code == 200
    page = response.content.decode()
    _check_rows(page, shown, hidden)
    _check_language_filter(page, shown)
    assert '1 to %d of %d %s' % (len(shown), len(shown), plural) in page
    assert len(_story_queries(context)) == 1


@pytest.mark.parametrize('search', SEARCHES)
def test_inline_search_joins_the_stories_in_one_query(client, settings,
                                                      search):
    """
    The search as you type of three records reads the issue counts in the
    query of its rows alone, and shows each row with its issue count and
    language, and the total of the records.

    The search reads the database, not Elasticsearch, whatever the setting
    of the environment, because the records are not in an index.
    """
    settings.USE_ELASTICSEARCH = False
    url_name, hx_name, keyword, add, plural = SEARCHES[search]
    records = _records(add)
    url = reverse(hx_name)
    client.post(url, {'search': NAME})

    with CaptureQueriesContext(connection) as context:
        response = client.post(url, {'search': NAME})

    assert response.status_code == 200
    page = response.content.decode()
    _check_rows(page, records, [])
    assert '1 to 3 of 3 %s' % plural in page
    assert len(_story_queries(context)) == 1
