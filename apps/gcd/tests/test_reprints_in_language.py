"""Stories and issues of a publisher, series or feature with or without a
reprint in a language, e.g. US stories never reprinted in German."""

import csv
import io

import pytest

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.views.details import (annotate_reprinted, in_scope,
                                    issue_counts, original_stories,
                                    stories_by_reprint)
from apps.gcd.models import (Feature, FeatureNameDetail, FeatureType, Issue,
                             Publisher, Reprint, Series, Story, StoryType)
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Language


def _series(name, country, language, publisher):
    return Series.objects.create(
        name=name, sort_name=name, year_began=1990, publisher=publisher,
        country=country, language=language)


def _reprint(target_issue, origin=None, target=None, origin_issue=None):
    Reprint.objects.create(origin=origin,
                           origin_issue=origin_issue or origin.issue,
                           target=target, target_issue=target_issue,
                           notes='')


@pytest.fixture
def data(db):
    """
    Fixture Heroes #1: one story reprinted in German, one never reprinted,
                       one reprinted in German via a US collection.
    Fixture Heroes #2: one story, never reprinted.
    Fixture Heroes #3: one story, only its issue linked to a German issue.
    """
    us, _ = Country.objects.get_or_create(code='us',
                                          defaults={'name': 'United States'})
    de, _ = Country.objects.get_or_create(code='de',
                                          defaults={'name': 'Germany'})
    english, _ = Language.objects.get_or_create(code='en',
                                                defaults={'name': 'English'})
    german, _ = Language.objects.get_or_create(code='de',
                                               defaults={'name': 'German'})
    publisher = Publisher.objects.create(name='Reprint Fixture Comics',
                                         country=us, year_began=1990)
    verlag = Publisher.objects.create(name='Reprint Fixture Verlag',
                                      country=de, year_began=1990)
    heroes = _series('Fixture Heroes', us, english, publisher)
    issues = [Issue.objects.create(series=heroes, number=str(n), sort_code=n)
              for n in range(1, 5)]
    collection = Issue.objects.create(
        series=_series('Fixture Collection', us, english, publisher),
        number='1', sort_code=1)
    german_issue = Issue.objects.create(
        series=_series('Fixture Helden', de, german, verlag),
        number='1', sort_code=1)
    comic_story = StoryType.objects.get(id=STORY_TYPES['comic story'])

    def story(title, issue, **fields):
        return Story.objects.create(
            issue=issue, title=title, type=comic_story,
            sequence_number=Story.objects.filter(issue=issue).count(),
            **fields)

    reprinted = story('Reprinted in German', issues[0])
    _reprint(german_issue, reprinted, story('Nachdruck', german_issue))

    feature = Feature.objects.create(
        name='Fixture Hero', sort_name='Fixture Hero',
        language=english, description='', notes='',
        feature_type=FeatureType.objects.get_or_create(name='story')[0])
    by_feature = story('Story by its feature', issues[0])
    by_feature.feature_name.add(FeatureNameDetail.objects.create(
        feature=feature, name='Fixture Hero'))

    via_collection = story('Reprinted via a collection', issues[0])
    collected = story('Collected', collection)
    _reprint(collection, via_collection, collected)
    _reprint(german_issue, collected)          # no target story

    story('Never reprinted', issues[1])

    story('Only its issue linked', issues[2])
    _reprint(german_issue, origin_issue=issues[2])

    story('German original', german_issue)

    return {'publisher': publisher, 'series': heroes, 'issues': issues,
            'feature': feature}


@pytest.fixture
def collections(data):
    """
    A collection of Fixture Classics, whose issues are not indexed. Its
    sequences link to the source issues only:

    - Collected only: never reprinted in German.
    - Collected, only issues linked: its source issue, Fixture Classics #2,
      is linked to a German issue, which does not say which sequence.
    - Collected, lazily linked: linked to the issue of Fixture Heroes #2,
      which is indexed, but the link does not say which sequence.
    - Collected, reprinted in German: the German reprint links to it.
    """
    us = Country.objects.get(code='us')
    english = Language.objects.get(code='en')
    archives = Publisher.objects.create(name='Reprint Fixture Archives',
                                        country=us, year_began=1990)
    classics = [Issue.objects.create(
        series=_series('Fixture Classics', us, english, archives),
        number=str(n), sort_code=n) for n in (1, 2)]
    collection = Issue.objects.create(
        series=_series('Fixture Classics Collection', us, english, archives),
        number='1', sort_code=1)
    german_issue = Issue.objects.get(series__name='Fixture Helden')
    comic_story = StoryType.objects.get(id=STORY_TYPES['comic story'])

    def collected(title, source_issue):
        story = Story.objects.create(
            issue=collection, title=title, type=comic_story,
            genre='superhero',
            sequence_number=Story.objects.filter(issue=collection).count())
        _reprint(collection, target=story, origin_issue=source_issue)
        return story

    collected('Collected only', classics[0])
    collected('Collected, only issues linked', classics[1])
    _reprint(german_issue, origin_issue=classics[1])
    collected('Collected, lazily linked', data['issues'][1])
    in_german = collected('Collected, reprinted in German', classics[0])
    _reprint(german_issue, in_german, Story.objects.create(
        issue=german_issue, title='Gesammelt', type=comic_story,
        sequence_number=9))
    return archives


def _stories(language='de', hops=1, **scope):
    stories = in_scope(original_stories('us'), **scope)
    return annotate_reprinted(stories, language, hops)


def _titles(stories, reprinted=False):
    return [story.title for story in stories_by_reprint(stories, reprinted)]


def test_stories_of_a_series_without_a_german_reprint(data):
    assert _titles(_stories(series_id=data['series'].id)) == [
        'Story by its feature', 'Never reprinted',
        'Only its issue linked']


def test_stories_of_a_series_with_a_german_reprint(data):
    assert _titles(_stories(series_id=data['series'].id), reprinted=True) == [
        'Reprinted in German', 'Reprinted via a collection']


def test_stories_of_a_publisher(data):
    assert _titles(_stories(publisher_id=data['publisher'].id)) == [
        'Story by its feature', 'Never reprinted',
        'Only its issue linked']


def test_stories_of_a_feature(data):
    assert _titles(_stories(feature_id=data['feature'].id)) == [
        'Story by its feature']


def test_a_collection_of_issues_not_indexed_stands_for_its_sources(
        collections):
    stories = _stories(publisher_id=collections.id)

    assert _titles(stories) == ['Collected only',
                                'Collected, only issues linked',
                                'Collected, lazily linked']
    assert _titles(stories, reprinted=True) == [
        'Collected, reprinted in German']


def test_only_a_reprint_of_a_sequence_is_not_an_original(collections):
    titles = original_stories('us',).values_list(
        'title', flat=True)

    assert 'Collected, lazily linked' in titles
    assert 'Collected' not in titles          # a reprint of a sequence


def test_without_hops_a_reprint_via_a_collection_does_not_count(data):
    assert _titles(_stories(hops=0, series_id=data['series'].id)) == [
        'Story by its feature', 'Reprinted via a collection',
        'Never reprinted', 'Only its issue linked']


def test_nothing_is_reprinted_in_another_language(data):
    assert len(_titles(_stories(language='fr',
                                series_id=data['series'].id))) == 5


def test_issues_without_any_reprinted_story(data):
    issues = issue_counts(_stories(series_id=data['series'].id))

    assert [issue['issue__number'] for issue in issues] == ['2', '3']


def test_issues_with_some_stories_without_a_reprint(data):
    issues = issue_counts(_stories(series_id=data['series'].id),
                          partial=True)

    assert [(issue['issue__number'], issue['stories'],
             issue['match']) for issue in issues] == [
        ('1', 3, 1), ('2', 1, 1), ('3', 1, 1)]


@pytest.mark.parametrize('partial, issues', [
    (False, []),
    (True, [('1', 3, 2),]),
])
def test_issues_with_reprinted_stories(data, partial, issues):
    rows = issue_counts(_stories(series_id=data['series'].id),
                        reprinted=True, partial=partial)

    assert [(row['issue__number'], row['stories'], row['match'])
            for row in rows] == issues


def _command(*args):
    out = io.StringIO()
    call_command('reprints_in_language', *args, stdout=out)
    return list(csv.reader(io.StringIO(out.getvalue())))


def test_command_lists_the_stories(data):
    rows = _command('--series', str(data['series'].id), '--language', 'de')

    assert rows[0] == ['story_id', 'issue_id', 'publisher', 'series',
                       'year_began', 'issue', 'sequence', 'title', 'url']
    assert [row[7] for row in rows[1:]] == ['Story by its feature',
                                            'Never reprinted',
                                            'Only its issue linked']
    assert rows[2][8] == 'https://www.comics.org/issue/%d/' % (
        data['issues'][1].id)


def test_command_lists_the_issues(data):
    rows = _command('--publisher', str(data['publisher'].id),
                    '--list', 'issues', '--partial', '--language', 'de')

    assert rows[0] == ['issue_id', 'publisher', 'series', 'year_began',
                       'issue', 'stories', 'not_reprinted', 'url']
    assert [row[4:7] for row in rows[1:]] == [['1', '3', '1'],
                                              ['2', '1', '1'],
                                              ['3', '1', '1']]


def test_command_lists_the_reprinted_issues(data):
    rows = _command('--series', str(data['series'].id), '--list', 'issues',
                    '--reprinted', '--partial', '--language', 'de')

    assert rows[0][5:7] == ['stories', 'reprinted']
    assert [row[4:7] for row in rows[1:]] == [['1', '3', '2']]


@pytest.mark.parametrize('args, message', [
    ((), 'Give a --publisher, --series and/or --feature id.'),
    (('--series', '1', '--partial'), '--partial only works with --list'),
    (('--series', '1', '--language', 'xx'), 'Unknown language code: xx'),
])
def test_command_rejects_wrong_arguments(data, args, message):
    with pytest.raises(CommandError, match=message):
        _command(*args)


def _page(client, name, object_id, **parameters):
    from django.urls import reverse

    url = reverse(name, args=[object_id])
    response = client.get(url, parameters)
    assert response.status_code == 200
    return response


def _records(response):
    return [row.record for row in response.context['table'].rows]


def test_series_page_lists_the_sequences_not_reprinted_in_german(client,
                                                                 data):
    # English is the language of the series, so German is the default.
    # The page covers comic stories of all genres.
    response = _page(client, 'series_reprints_in_language', data['series'].id,
                     target_language='de')

    assert [story.title for story in _records(response)] == [
        'Story by its feature', 'Never reprinted',
        'Only its issue linked']
    assert response.context['heading'].endswith('not reprinted in German')
    assert 'filter_form' not in response.context


@pytest.mark.parametrize('list_type, numbers', [
    ('issues', ['2', '3',]),
    ('partial', ['1', '2', '3',]),
])
def test_series_page_lists_the_issues(client, data, list_type, numbers):
    response = _page(client, 'series_reprints_in_language', data['series'].id,
                     list=list_type, target_language='de')

    assert sorted(issue.number for issue in _records(response)) == numbers


def test_series_page_in_another_language(client, data):
    response = _page(client, 'series_reprints_in_language', data['series'].id,
                     target_language='fr')

    assert len(_records(response)) == 5


def test_series_page_with_an_unknown_language(client, data):
    from django.urls import reverse

    response = client.get(reverse('series_reprints_in_language',
                                  args=[data['series'].id]),
                          {'language': 'xx'})

    assert response.status_code == 404


def test_feature_page_keeps_its_parameters_in_the_filter_form(client, data):
    response = _page(client, 'feature_reprints_in_language',
                     data['feature'].id,
                     target_language='de', sort='issue')

    # Only the stories of the feature count, so #1 has none reprinted
    assert [story.issue.number for story in _records(response)] == ['1']
    assert 'filter_form' in response.context
    content = response.content.decode()
    assert '<input type="hidden" name="target_language" value="de">' in content
    assert '<input type="hidden" name="sort" value="issue">' in content


def test_feature_page_lists_its_sequences(client, data):
    response = _page(client, 'feature_reprints_in_language',
                     data['feature'].id, target_language='de')
    
    assert [story.title for story in _records(response)] == [
        'Story by its feature']


@pytest.mark.parametrize('list_type, numbers, heading', [
    ('issues', [], 'with all sequences reprinted in German'),
    ('partial', ['1'], 'with some sequences reprinted in German'),
])
def test_series_page_lists_the_reprinted_issues(client, data, list_type,
                                                numbers, heading):
    response = _page(client, 'series_reprints_in_language', data['series'].id,
                     list=list_type, status='reprinted', target_language='de')

    assert sorted(issue.number for issue in _records(response)) == numbers
    assert response.context['heading'].endswith(heading)


def test_feature_page_lists_its_reprinted_sequences(client, data):
    response = _page(client, 'feature_reprints_in_language',
                     data['feature'].id, status='reprinted', target_language='de')

    assert _records(response) == []
    # the filter form keeps the choice
    assert ('<input type="hidden" name="status" value="reprinted">'
            in response.content.decode())


@pytest.mark.parametrize('display', ['list', 'grid', 'csv'])
@pytest.mark.parametrize('list_type, status, language, numbers', [
    ('issues', 'not_reprinted', 'de', ['2', '3']),
    ('partial', 'not_reprinted', 'de', ['1', '2', '3']),
    ('issues', 'reprinted', 'de', []),
    ('partial', 'reprinted', 'de', ['1']),
    ('issues', 'not_reprinted', 'fr', ['1', '2', '3']),
    ('partial', 'reprinted', 'fr', []),
])
def test_series_page_looks_for_the_reprints_once(
        client, data, display, list_type, status, language, numbers):
    """
    The issue lists of a series read the reprints of its sequences in one
    query, not once to count the issues and once more to show them, as a
    list, as a grid and as a download, also when the list is empty.
    """
    Language.objects.get_or_create(code='fr', defaults={'name': 'French'})
    parameters = {'list': list_type, 'status': status,
                  'target_language': language, 'sort': 'issue'}
    if display == 'csv':
        client.force_login(User.objects.create_user('reprint_exporter'))
        parameters['_export'] = 'csv'
    else:
        parameters['display'] = display
    url = reverse('series_reprints_in_language', args=[data['series'].id])

    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, parameters)

    assert response.status_code == 200
    if display == 'csv':
        rows = list(csv.reader(io.StringIO(response.content.decode())))[1:]
        assert len(rows) == len(numbers)
        for row, number in zip(rows, numbers):
            assert '#%s' % number in ' '.join(row)
    else:
        assert [issue.number for issue in _records(response)] == numbers
    reads = [query['sql'] for query in queries
             if '`gcd_reprint`' in query['sql']]
    assert len(reads) == 1, '\n'.join(reads)
