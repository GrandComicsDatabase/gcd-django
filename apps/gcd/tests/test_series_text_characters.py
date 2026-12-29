# -*- coding: utf-8 -*-
"""The list of the names in the characters text of a series."""

import csv
import io

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Language


@pytest.fixture
def series(db):
    """A series with two issues, and an empty cache."""
    cache.clear()
    return _series('Test Series')


def _series(name):
    """Create a series of two issues, numbered 1 and 2."""
    country = Country.objects.get_or_create(
        code='zc', defaults={'name': 'Testland C'})[0]
    language = Language.objects.get_or_create(
        code='zc', defaults={'name': 'Testish C'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1950)
    series = Series.objects.create(
        name=name, sort_name=name, year_began=1950, country=country,
        language=language, publisher=publisher, is_comics_publication=True,
        has_gallery=False, publication_dates='1950')
    for number in range(2):
        Issue.objects.create(number=str(number + 1), series=series,
                             sort_code=number, publication_date='1950',
                             key_date='1950-01-00')
    return series


def _sequence(issue, text, type_id=STORY_TYPES['comic story'],
              deleted=False):
    """Add a sequence with the characters text to the issue."""
    story_type = StoryType.objects.get_or_create(
        id=type_id, defaults={'name': 'type %d' % type_id,
                              'sort_code': type_id})[0]
    return Story.objects.create(issue=issue, type=story_type,
                                sequence_number=issue.story_set.count(),
                                characters=text, deleted=deleted)


def _issues(series):
    """The issues of the series, in their order."""
    return list(series.issue_set.order_by('sort_code'))


def _page(client, series, query=''):
    """The response of the list page of the series."""
    url = reverse('series_text_characters', kwargs={'series_id': series.id})
    response = client.get(url + query)
    assert response.status_code == 200
    return response


def _rows(response):
    """(name, issues, sequences, first issue) of each row of the page."""
    return [(row.record['name'], row.record['issue_count'],
             row.record['sequence_count'], row.record['first_number'])
            for row in response.context['table'].paginated_rows]


def test_one_row_per_name_most_frequent_first(client, series):
    """
    A name is one row whatever its case and spaces, in its most frequent
    spelling; names in square brackets are not rows.
    """
    first, second = _issues(series)
    _sequence(first, 'Some Hero [Civil Name]; Other Name (cameo)',
              type_id=STORY_TYPES['cover'])
    _sequence(first, 'SOME  HERO; Test Team [Member One; Member Two]')
    _sequence(second, 'Some Hero; Other Name; Some Hero')

    response = _page(client, series)

    assert _rows(response) == [('Some Hero', 2, 3, '1'),
                               ('Other Name', 2, 2, '1'),
                               ('Test Team', 1, 1, '1')]
    row = response.context['table'].paginated_rows[0]
    assert row.get_cell('first_appearance') == (
      '<a href="%s">1</a> (1950)' % first.get_absolute_url())


def test_a_row_shows_the_most_frequent_spelling_not_the_first(client,
                                                             series):
    """
    A row shows the spelling the texts use most, also when a rarer one
    comes first in the series.
    """
    first, second = _issues(series)
    _sequence(first, 'SOME HERO')
    _sequence(second, 'Some Hero')
    _sequence(second, 'Some Hero')

    assert _rows(_page(client, series)) == [('Some Hero', 2, 3, '1')]


def test_first_appearance_is_the_first_issue_of_the_name(client, series):
    """
    The first appearance is the first issue in the series order, with the
    name of a variant.
    """
    first, second = _issues(series)
    second.sort_code = -1
    second.variant_name = 'Test Variant'
    second.save()
    _sequence(first, 'Some Hero')
    _sequence(second, 'Some Hero')

    assert _rows(_page(client, series)) == [
      ('Some Hero', 2, 2, '2 [Test Variant]')]


def test_first_appearance_shows_the_volume_with_the_number(
        client, series, django_user_model):
    """
    An issue that displays its volume with its number has it in the first
    appearance as on the other pages, in brackets when the volume is not
    printed; the download of the shown rows gives the same.
    """
    first, second = _issues(series)
    first.volume = '2'
    first.display_volume_with_number = True
    first.variant_name = 'Test Variant'
    first.save()
    second.volume = '3'
    second.display_volume_with_number = True
    second.volume_not_printed = True
    second.save()
    plain = Issue.objects.create(number='5', volume='4', series=series,
                                 sort_code=2)
    _sequence(first, 'First Hero')
    _sequence(second, 'Second Hero')
    _sequence(plain, 'Third Hero')

    response = _page(client, series, '?sort=first_appearance')

    assert [row[3] for row in _rows(response)] == [
      'v2#1 [Test Variant]', '[v3]#2', '5']
    row = response.context['table'].paginated_rows[0]
    assert row.get_cell('first_appearance') == (
      '<a href="%s">v2#1 [Test Variant]</a> (1950)'
      % first.get_absolute_url())

    client.force_login(django_user_model.objects.create_user('some-reader'))
    response = _page(client, series, '?sort=first_appearance&_export=csv')
    lines = list(csv.reader(io.StringIO(response.content.decode())))

    assert [line[3] for line in lines[1:]] == [
      'v2#1 [Test Variant] (1950)', '[v3]#2 (1950)', '5']


def test_first_appearance_shows_the_title_of_the_issue(client, series):
    """
    In a series whose issues have titles the first appearance has the
    title after the number, as on the other pages, before the variant.
    """
    series.has_issue_title = True
    series.save()
    first, second = _issues(series)
    first.title = 'Some <Title>'
    first.variant_name = 'Test Variant'
    first.save()
    _sequence(first, 'Some Hero')

    response = _page(client, series)

    assert _rows(response) == [
      ('Some Hero', 1, 1, '1 - Some <Title> [Test Variant]')]
    row = response.context['table'].paginated_rows[0]
    assert '>1 - Some &lt;Title&gt; [Test Variant]</a>' in \
        row.get_cell('first_appearance')


def test_first_appearance_in_an_unnumbered_singleton_is_a_link(
        client, series):
    """
    The issue of a singleton without a number has no descriptor on the
    other pages: its variant shows by its name alone, and the issue
    itself keeps [nn], since the link to it needs a text.
    """
    series.is_singleton = True
    series.save()
    first, second = _issues(series)
    Issue.objects.filter(series=series).update(number='[nn]')
    second.refresh_from_db()
    second.variant_name = 'Test Variant'
    second.save()
    _sequence(first, 'First Hero')
    _sequence(second, 'Second Hero')

    response = _page(client, series, '?sort=first_appearance')

    assert [row.get_cell('first_appearance') for row
            in response.context['table'].paginated_rows] == [
      '<a href="%s">[nn]</a> (1950)' % first.get_absolute_url(),
      '<a href="%s">[Test Variant]</a> (1950)' % second.get_absolute_url()]


def test_the_queries_do_not_grow_with_the_issues(client, series):
    """The labels of the issues need no query of their own: a list of
    twelve issues takes as many queries as a list of two."""
    for issue in _issues(series):
        _sequence(issue, 'Hero %s' % issue.number)
    # what the first request of a process reads once
    _page(client, series)
    cache.clear()
    with CaptureQueriesContext(connection) as two_issues:
        assert len(_rows(_page(client, series))) == 2

    for number in range(2, 12):
        issue = Issue.objects.create(number=str(number + 1), volume='2',
                                     display_volume_with_number=True,
                                     series=series, sort_code=number)
        _sequence(issue, 'Hero %s' % issue.number)
    cache.clear()
    with CaptureQueriesContext(connection) as twelve_issues:
        assert len(_rows(_page(client, series))) == 12

    assert len(twelve_issues) == len(two_issues)


def test_sequences_outside_the_list_are_left_out(client, series):
    """
    Deleted sequences, sequences of deleted issues, other sequence types
    and other series are not read.
    """
    first, second = _issues(series)
    _sequence(first, 'Kept Name')
    _sequence(first, 'Deleted Name', deleted=True)
    _sequence(first, 'Letters Name', type_id=STORY_TYPES['letters_page'])
    _sequence(second, 'Deleted Issue Name')
    second.deleted = True
    second.save()
    other = _issues(_series('Other Series'))[0]
    _sequence(other, 'Other Series Name')

    assert _rows(_page(client, series)) == [('Kept Name', 1, 1, '1')]


def test_items_that_cannot_be_read_are_counted(client, series):
    """An item with a bracket never closed is left out and counted."""
    first, second = _issues(series)
    _sequence(first, 'Good Name; Broken (cameo')

    response = _page(client, series)

    assert _rows(response) == [('Good Name', 1, 1, '1')]
    assert '1 item in 1 sequence could not be read and is not counted.' \
        in response.context['result_disclaimer']


def test_unread_items_and_their_sequences_are_counted_apart(client,
                                                           series):
    """
    The line above the list counts the items that could not be read and,
    apart, the sequences with them; two such sequences of one issue are
    two sequences.
    """
    first, second = _issues(series)
    _sequence(first, 'Bad Name); Broken (cameo')
    _sequence(first, 'Good Name; Third Broken [Member')

    response = _page(client, series)

    assert _rows(response) == [('Good Name', 1, 1, '1')]
    assert '3 items in 2 sequences could not be read and are not ' \
        'counted.' in response.context['result_disclaimer']


def test_sorted_by_name(client, series):
    """Sorting by name ignores case."""
    first, second = _issues(series)
    _sequence(first, 'beta Name; Gamma Name')
    _sequence(second, 'Alpha Name; Gamma Name')

    response = _page(client, series, '?sort=name')

    assert [row[0] for row in _rows(response)] == ['Alpha Name', 'beta Name',
                                                   'Gamma Name']


def test_cached_until_the_series_changes(client, series):
    """The list is read again once the modified time of the series
    changes, as the approval of an issue changeset does."""
    story = _sequence(_issues(series)[0], 'Old Name')
    _page(client, series)
    Story.objects.filter(id=story.id).update(characters='New Name')

    assert _rows(_page(client, series)) == [('Old Name', 1, 1, '1')]

    series.save()

    assert _rows(_page(client, series)) == [('New Name', 1, 1, '1')]


def test_a_list_cached_before_the_volume_labels_is_not_shown(
        client, series):
    """A list kept in the cache under the earlier key, whose labels lack
    the volume, is not shown."""
    first = _issues(series)[0]
    first.volume = '2'
    first.display_volume_with_number = True
    first.save()
    _sequence(first, 'Some Hero')
    series.refresh_from_db()
    old_row = {'key': 'some hero', 'name': 'Some Hero', 'issue_count': 1,
               'sequence_count': 1, 'first_issue_id': first.id,
               'first_number': '1', 'first_date': '1950', 'first_sort': 0}
    cache.set('series_text_characters_%d_%s' % (
                series.id, series.modified.strftime('%Y%m%d%H%M%S%f')),
              ([old_row], 0, 0))

    assert _rows(_page(client, series)) == [('Some Hero', 1, 1, 'v2#1')]


def test_no_raw_database_export(client, series, django_user_model):
    """The rows are no database objects: the page offers a logged-in
    reader the export of the shown rows, not the raw export."""
    _sequence(_issues(series)[0], 'Some Hero')
    client.force_login(django_user_model.objects.create_user('some-reader'))

    content = _page(client, series).content.decode()

    assert '_export=csv' in content
    assert '_export=db_csv' not in content


def test_export_gives_the_first_appearance_with_its_date(
        client, series, django_user_model):
    """The download of the shown rows gives the first appearance as the
    page shows it, the issue number and its publication date, without the
    link."""
    _sequence(_issues(series)[1], 'Some Hero')
    client.force_login(django_user_model.objects.create_user('some-reader'))

    response = _page(client, series, '?_export=csv')
    lines = list(csv.reader(io.StringIO(response.content.decode())))

    assert lines == [['Name', 'Issues', 'Sequences', 'First Appearance'],
                     ['Some Hero', '1', '1', '2 (1950)']]


def test_series_page_links_to_the_list_if_there_is_text(client, series):
    """The series page links to the list only when a sequence has text."""
    url = reverse('series_text_characters', kwargs={'series_id': series.id})
    series_url = reverse('show_series', kwargs={'series_id': series.id})
    story = _sequence(_issues(series)[0], '')

    assert url not in client.get(series_url).content.decode()

    story.characters = 'Some Hero'
    story.save()

    assert 'href=\'%s\'' % url in client.get(series_url).content.decode()
