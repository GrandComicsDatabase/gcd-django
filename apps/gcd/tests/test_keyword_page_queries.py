# -*- coding: utf-8 -*-
"""
The page of a keyword, with all its objects or with one kind of them,
runs as many queries for many tagged rows as for one, and still shows
each row with what it showed before: names, publisher code numbers,
issue counts, sorting and downloads.
"""
import json

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.gcd.models.character import Character, Group, Universe
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.gcd.models.series import SeriesPublicationType
from apps.stddata.models import Country, Language

FEW = 'Keyword Few Rows'
MANY = 'Keyword Many Rows'
MANY_ROWS = 4
KINDS = ['', 'story', 'issue', 'series', 'character', 'group', 'feature']
# the sortings of the tables that read a related record of the rows
SORTS = [('story', 'publisher'), ('story', '-issue'),
         ('issue', 'publisher'), ('series', 'covers'),
         ('series', '-year_began'), ('character', 'year_first_published'),
         ('feature', '-name')]


def _tag_records(keyword, rows):
    """
    Tag with the keyword `rows` objects of each kind, and a publisher,
    each with its own publisher, series, issue, language and type, so
    that nothing a row shows is shared with another row. Return, for
    each kind of page, the texts the rows of that page show.
    """
    shown = {kind: [] for kind in KINDS}
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Test Code'})[0]
    for row in range(rows):
        label = '%s %d' % (keyword, row)
        country = Country.objects.create(code='%s%d' % (keyword[8], row),
                                         name='Country %s' % label)
        language = Language.objects.create(code='%s%d' % (keyword[8], row),
                                           name='Language %s' % label)
        publisher = Publisher.objects.create(
            name='Publisher %s' % label, country=country, year_began=1950)
        series = Series.objects.create(
            name='Series %s' % label, sort_name='Series %s' % label,
            year_began=1950, country=country, language=language,
            publisher=publisher, is_comics_publication=True,
            has_gallery=False, publication_dates='1950', issue_count=2,
            publication_type=SeriesPublicationType.objects.create(
                name='Type %s' % label))
        base_issue = Issue.objects.create(
            number=str(row + 1), series=series, sort_code=0,
            publication_date='1950', key_date='1950-01-00')
        # an unnamed variant: its name reads the issue it is a variant of
        issue = Issue.objects.create(
            number=str(row + 1), series=series, sort_code=1,
            variant_of=base_issue, publication_date='1950',
            key_date='1950-01-00')
        Series.objects.filter(pk=series.pk).update(first_issue=base_issue,
                                                   last_issue=issue)
        # one active publisher code number, shown after the issue number,
        # and a deleted one, which is not counted
        PublisherCodeNumber.objects.create(
            issue=issue, number_type=code_type, number='C-%s' % label)
        PublisherCodeNumber.objects.create(
            issue=issue, number_type=code_type, number='Old %s' % label,
            deleted=True)
        story = Story.objects.create(
            issue=issue, sequence_number=0, title='Story %s' % label,
            type=StoryType.objects.get(name='comic story'))
        feature = Feature.objects.create(
            name='Feature %s' % label, sort_name='Feature %s' % label,
            genre='', language=language, notes='',
            feature_type=FeatureType.objects.create(
                name='Feature Type %s' % label))
        story.feature_name.add(FeatureNameDetail.objects.create(
            feature=feature, name=feature.name, sort_name=feature.name,
            is_official_name=True))
        universe = Universe.objects.create(name='Universe %s' % label)
        character = Character.objects.create(
            name='Character %s' % label, sort_name='Character %s' % label,
            language=language, universe=universe)
        group = Group.objects.create(
            name='Group %s' % label, sort_name='Group %s' % label,
            language=language, universe=universe)
        for record in [publisher, series, issue, story, feature, character,
                       group]:
            record.keywords.add(keyword)
        code = '[unnamed variant] (C-%s)' % label
        shown[''] += [publisher.name, series.name, story.title,
                      'Universe %s' % label, feature.name, character.name,
                      group.name]
        shown['story'] += [story.title, feature.name, code,
                           publisher.name, country.name]
        shown['issue'] += [series.name, code, publisher.name, country.name]
        shown['series'] += [series.name]
        shown['character'] += [character.name, language.name]
        shown['group'] += [group.name, language.name]
        shown['feature'] += [feature.name]
    return shown


@pytest.fixture
def tagged(db):
    """Tag one object of each kind with FEW and several with MANY."""
    _tag_records(FEW, 1)
    return _tag_records(MANY, MANY_ROWS)


def _get(client, keyword, kind, data=None):
    """Return the response of the keyword page and its queries."""
    kwargs = {'keyword': keyword}
    if kind:
        kwargs['model_name'] = kind
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_keyword', kwargs=kwargs), data)
    assert response.status_code == 200
    return response, len(queries)


def _content(response):
    """Return the text of a response, streamed or not."""
    if response.streaming:
        return b''.join(response.streaming_content).decode()
    return response.content.decode()


@pytest.mark.parametrize('kind', KINDS)
def test_keyword_page_queries_do_not_grow_with_rows(client, tagged, kind):
    """
    The page with several rows of each kind runs as many queries as the
    page with one row of each kind.
    """
    # the first page of the run also fills Django's cache of content
    # types, with a query that no later page makes
    _get(client, FEW, kind)
    _, few_queries = _get(client, FEW, kind)
    _, many_queries = _get(client, MANY, kind)

    assert many_queries == few_queries


@pytest.mark.parametrize(('kind', 'sort'), SORTS)
def test_sorted_keyword_page_queries_do_not_grow_with_rows(client, tagged,
                                                           kind, sort):
    """
    Sorted by a column, the page with several rows runs as many queries
    as the page with one row, and lists each row.
    """
    _get(client, FEW, kind, {'sort': sort})
    _, few_queries = _get(client, FEW, kind, {'sort': sort})
    response, many_queries = _get(client, MANY, kind, {'sort': sort})

    assert many_queries == few_queries
    for text in tagged[kind]:
        assert text in _content(response)


@pytest.mark.parametrize('kind', KINDS)
def test_keyword_page_shows_every_row(client, tagged, kind):
    """
    Each tagged object of the kind is listed on the page, with what its
    row shows: the feature, the publisher code number and the publisher
    of a sequence or issue, the language of a character or group.
    """
    response, _ = _get(client, MANY, kind)
    content = _content(response)

    assert len(tagged[kind]) >= MANY_ROWS
    for text in tagged[kind]:
        assert text in content


def test_keyword_series_page_shows_the_issue_counts(client, tagged):
    """
    The series of a keyword show their publication type, their issues and
    their indexed issues.
    """
    response, _ = _get(client, MANY, 'series')

    content = _content(response)
    assert content.count('2 issues (0 indexed)') == MANY_ROWS
    # the first letter of the publication type of each series
    assert content.count('[T]') == MANY_ROWS


@pytest.mark.parametrize('kind', KINDS[1:])
@pytest.mark.parametrize('export', ['db_csv', 'db_json'])
def test_keyword_page_download_lists_every_row(client, django_user_model,
                                               tagged, kind, export):
    """
    The download of the data of a page of one kind lists each of its
    rows.
    """
    client.force_login(django_user_model.objects.create_user(
        'keyword_download_user'))

    response, _ = _get(client, MANY, kind, {'_export': export})

    if export == 'db_json':
        assert len(json.loads(_content(response))) == MANY_ROWS
    else:
        assert len(_content(response).strip().splitlines()) \
            == 1 + MANY_ROWS


@pytest.mark.parametrize('kind', KINDS)
def test_keyword_page_table_download_lists_every_row(
        client, django_user_model, tagged, kind):
    """The download of the table of the page lists each of its rows."""
    client.force_login(django_user_model.objects.create_user(
        'keyword_table_download_user'))

    response, _ = _get(client, MANY, kind, {'_export': 'json'})

    rows = json.loads(_content(response))
    expected = 7 * MANY_ROWS if kind == '' else MANY_ROWS
    assert len(rows) == expected


@pytest.mark.parametrize('export', ['csv', 'json'])
def test_keyword_series_download_queries_do_not_grow_with_rows(
        client, django_user_model, tagged, export):
    """
    The download of the shown data of the series of a keyword runs as many
    queries for several series as for one, and gives each series with its
    issues and its indexed issues.
    """
    client.force_login(django_user_model.objects.create_user(
        'keyword_series_download_user'))
    params = {'_export': export}
    # the first page of the run also fills Django's cache of content
    # types, with a query that no later page makes
    _get(client, FEW, 'series', params)
    _, few_queries = _get(client, FEW, 'series', params)
    response, many_queries = _get(client, MANY, 'series', params)

    assert many_queries == few_queries
    assert _content(response).count('2 issues (0 indexed)') == MANY_ROWS
