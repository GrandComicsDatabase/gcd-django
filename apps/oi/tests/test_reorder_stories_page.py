"""
The Reorder Issue Sequences page reads and saves its sequences with a
number of queries that does not grow with the number of sequences.

Speed rule of our GCD work: every request within 1 s on production, the
queries of a request few and constant in the items, never proportional
to them.
"""
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
  Feature, FeatureNameDetail, FeatureType, StoryType)
from apps.oi import states
from apps.oi.models import Changeset, StoryRevision


@pytest.fixture
def reorder_page(client, any_indexer, any_added_issue):
    """
    The URL of the Reorder page of an issue reserved by a logged in
    indexer, and the open changeset of the reservation.
    """
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue',
                                'id': any_added_issue.id}))
    changeset = Changeset.objects.get(issuerevisions__issue=any_added_issue,
                                      state=states.OPEN)
    url = reverse('reorder_stories', kwargs={'issue_id': any_added_issue.id,
                                             'changeset_id': changeset.id})
    return url, changeset, any_added_issue


def _add_sequences(changeset, issue, count):
    """Add count sequences to the issue in the open changeset."""
    story_type = StoryType.objects.get(name='comic story')
    start = changeset.storyrevisions.count()
    for number in range(start, start + count):
        StoryRevision.objects.create(
          changeset=changeset, issue=issue, sequence_number=number,
          type=story_type, title='Story %d' % number, page_count=8)


def _post_data(changeset):
    """The form of the page with the sequences in the reverse order."""
    revisions = changeset.storyrevisions.order_by('sequence_number', 'id')
    data = {'commit': 'Reorder'}
    for place, revision in enumerate(reversed(list(revisions))):
        data['sequence_number_%d' % revision.id] = str(place)
    return data


@pytest.mark.django_db
def test_reorder_page_reads_the_same_queries_for_more_sequences(
      client, reorder_page):
    """Showing 5 sequences takes the queries of showing 2."""
    url, changeset, issue = reorder_page
    _add_sequences(changeset, issue, 2)
    with CaptureQueriesContext(connection) as two:
        response = client.get(url)
    assert response.status_code == 200
    _add_sequences(changeset, issue, 3)
    with CaptureQueriesContext(connection) as five:
        response = client.get(url)
    assert response.status_code == 200
    assert response.content.decode().count('name="sequence_number_') == 5

    assert len(five) == len(two)


def _stored_order(changeset):
    """The ids of the sequences of the changeset by their stored number."""
    return list(changeset.storyrevisions.order_by('sequence_number', 'id')
                .values_list('id', flat=True))


@pytest.mark.django_db
def test_reorder_saves_the_same_queries_for_more_sequences(
      client, reorder_page):
    """
    Saving the order of 5 sequences takes the queries of saving 2.

    Each POST must store the reversed order: a refused Reorder answers
    302 too (render_error), so only the stored numbers tell a save from
    a refusal.
    """
    url, changeset, issue = reorder_page
    _add_sequences(changeset, issue, 2)
    reversed_two = _stored_order(changeset)[::-1]
    with CaptureQueriesContext(connection) as two:
        response = client.post(url, _post_data(changeset))
    assert response.status_code == 302
    assert _stored_order(changeset) == reversed_two
    _add_sequences(changeset, issue, 3)
    reversed_five = _stored_order(changeset)[::-1]
    with CaptureQueriesContext(connection) as five:
        response = client.post(url, _post_data(changeset))
    assert response.status_code == 302
    assert _stored_order(changeset) == reversed_five

    assert len(five) == len(two)


@pytest.mark.django_db
def test_reorder_saves_the_new_order_and_the_time_of_the_change(
      client, reorder_page):
    """
    The sequences get the numbers 0, 1, 2 ... in the order of the form,
    and their time of change moves on; their other columns stay.
    """
    url, changeset, issue = reorder_page
    _add_sequences(changeset, issue, 3)
    before = list(changeset.storyrevisions.order_by('sequence_number', 'id'))

    response = client.post(url, _post_data(changeset))

    assert response.status_code == 302
    after = [StoryRevision.objects.get(id=revision.id)
             for revision in before]
    assert [revision.sequence_number for revision in after] == [2, 1, 0]
    for old, new in zip(before, after):
        assert new.modified > old.modified
        assert new.title == old.title


@pytest.mark.django_db
def test_reorder_page_shows_the_sequences_in_order_with_their_features(
      client, reorder_page):
    """
    The page lists the sequences by sequence number, not in the order in
    which they were added; it leaves out a deleted sequence and shows the
    feature names of each sequence.
    """
    url, changeset, issue = reorder_page
    story_type = StoryType.objects.get(name='comic story')
    feature_type, _ = FeatureType.objects.get_or_create(
      pk=1, defaults={'name': 'feature'})
    stories = {}
    for title, number, deleted in (('Third Story', 2, False),
                                   ('First Story', 0, False),
                                   ('Gone Story', 1, True),
                                   ('Second Story', 1, False)):
        stories[title] = StoryRevision.objects.create(
          changeset=changeset, issue=issue, sequence_number=number,
          type=story_type, title=title, page_count=8, deleted=deleted)
    for title, name in (('First Story', 'Zagor'),
                        ('Third Story', 'Mister No')):
        feature = Feature.objects.create(
          name=name, sort_name=name, language=issue.series.language,
          feature_type=feature_type)
        stories[title].feature_name.add(FeatureNameDetail.objects.create(
          feature=feature, name=name, sort_name=name,
          is_official_name=True))

    response = client.get(url)

    assert response.status_code == 200
    rows = re.findall(r'name="sequence_number_(\d+)"(.*?)</tr>',
                      response.content.decode(), re.DOTALL)
    assert [int(story_id) for story_id, row in rows] == [
      stories['First Story'].id, stories['Second Story'].id,
      stories['Third Story'].id]
    first, second, third = [row for story_id, row in rows]
    assert 'First Story' in first and '>Zagor</a>' in first
    assert 'Second Story' in second and 'no feature' in second
    assert 'Third Story' in third and '>Mister No</a>' in third
