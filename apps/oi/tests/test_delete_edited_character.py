"""A character of a sequence that is edited, then deleted in one change."""
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (
    Character, CharacterNameDetail, Group, GroupNameDetail)
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, StoryCharacterRevision
from apps.oi.views import _do_reserve

pytestmark = pytest.mark.django_db


@pytest.fixture
def edited(any_added_story, any_indexer, any_language):
    """Return the edited revision of a character, and its published group."""
    values = {'language': any_language, 'disambiguation': '',
              'description': '', 'notes': ''}
    character = CharacterNameDetail.objects.create(
      name='Old Hero', is_official_name=True,
      character=Character.objects.create(name='Old Hero', **values))
    group = GroupNameDetail.objects.create(
      name='Old Team', is_official_name=True,
      group=Group.objects.create(name='Old Team', **values))
    published = StoryCharacterRevision.objects.create(
      changeset=Changeset.objects.create(
        state=states.APPROVED, indexer=any_indexer,
        change_type=CTYPES['issue']),
      story_revision=any_added_story.revisions.get(), character=character,
      notes='Old note')
    published.group_name.add(group)
    published.commit_to_display()

    changeset = _do_reserve(any_indexer, any_added_story.issue, 'issue')
    revision = changeset.storycharacterrevisions.get()
    assert list(revision.group_name.all()) == [group]
    revision.notes = 'New note'
    revision.save()
    revision.group_name.clear()
    return revision, group


def _approve(changeset):
    """Approve a change."""
    changeset.state = states.REVIEWING
    changeset.approver = changeset.indexer
    changeset.save()
    changeset.approve()


def test_deleted_character_loses_the_edits(edited, any_added_story):
    """A character removed from a sequence that stays was never edited."""
    revision, group = edited
    revision.deleted = True
    revision.save()
    _approve(revision.changeset)

    revision = StoryCharacterRevision.objects.get(id=revision.id)
    assert revision.notes == 'Old note'
    assert list(revision.group_name.all()) == [group]
    any_added_story.refresh_from_db()
    assert not any_added_story.deleted
    assert not any_added_story.appearing_characters.filter(
      deleted=False).exists()


def test_deleted_sequence_resets_its_characters_once(edited, any_added_story):
    """The sequence gives the values back, the character does not again."""
    revision, group = edited
    revision.story_revision.toggle_deleted()
    with CaptureQueriesContext(connection) as queries:
        _approve(revision.changeset)

    revision = StoryCharacterRevision.objects.get(id=revision.id)
    assert revision.notes == 'Old note'
    assert list(revision.group_name.all()) == [group]
    any_added_story.refresh_from_db()
    assert any_added_story.deleted
    assert not any_added_story.appearing_characters.filter(
      deleted=False).exists()
    # Django reads the present groups of the revision at each reset
    resets = [query for query in queries.captured_queries
              if query['sql'].startswith(
                'SELECT `gcd_group_name_detail`.`id` AS `id` FROM ')
              and 'oi_story_character_revision_group_name' in query['sql']]
    assert len(resets) == 1
