"""The marks of the Characters row of Compare Changes keep group links.

A change of the group of a sequence changes the address of the group link
in the Characters field. The added and deleted marks of the compare page
must not go into the address of that link, as for creator and character
links.
"""
import re

import pytest

from apps.gcd.models import Group, GroupNameDetail, StoryType
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, StoryGroupRevision, StoryRevision)
from apps.oi.templatetags.compare import diff_list, show_diff

pytestmark = pytest.mark.django_db


def _group_name(name, language):
    """Return the official name of a new group with that name."""
    group = Group.objects.create(name=name, disambiguation='',
                                 language=language, description='',
                                 notes='')
    return GroupNameDetail.objects.create(name=name, sort_name=name,
                                          is_official_name=True, group=group)


def _sequence(indexer, issue, group_name, notes=''):
    """Return a sequence revision whose characters are only that group."""
    changeset = Changeset.objects.create(indexer=indexer, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    revision = StoryRevision.objects.create(
      changeset=changeset, issue=issue,
      type=StoryType.objects.get(name='comic story'), sequence_number=1)
    StoryGroupRevision.objects.create(
      changeset=changeset, story_revision=revision, group_name=group_name,
      group=group_name.group, notes=notes)
    return revision


def _compare(indexer, issue, old_name, new_name, old_notes='', new_notes=''):
    """Return the old and new Characters cells of the compare page."""
    old = _sequence(indexer, issue, old_name, old_notes)
    new = _sequence(indexer, issue, new_name, new_notes)
    diff = diff_list(old, new, 'characters')
    return show_diff(diff, 'orig'), show_diff(diff, 'new')


def _addresses(cell):
    """Return the addresses of all links in a cell."""
    return re.findall(r'<a href="([^"]*)"', cell)


@pytest.mark.parametrize('old, new', [('Test Group', 'Test Group'),
                                      ('Alpha Team', 'Beta Team')])
def test_marks_stay_out_of_group_link_addresses(any_indexer, any_added_issue,
                                                any_language, old, new):
    """Another group in the field keeps both group links whole."""
    old_name = _group_name(old, any_language)
    new_name = _group_name(new, any_language)

    old_cell, new_cell = _compare(any_indexer, any_added_issue,
                                  old_name, new_name)

    assert _addresses(old_cell) == [old_name.group.get_absolute_url()]
    assert _addresses(new_cell) == [new_name.group.get_absolute_url()]


def test_new_group_name_is_marked_as_added(any_indexer, any_added_issue,
                                           any_language):
    """The marks of another group name start in the visible link text."""
    old_cell, new_cell = _compare(
      any_indexer, any_added_issue, _group_name('Alpha Team', any_language),
      _group_name('Beta Team', any_language))

    link_text = new_cell.index('/">') + len('/">')
    assert new_cell.find("<span class='added'>") >= link_text
    assert "Team</b></a>" in new_cell[link_text:]
    link_text = old_cell.index('/">') + len('/">')
    assert old_cell.find("<span class='deleted'>") >= link_text


def test_text_after_a_whole_group_link_stays_marked(any_indexer,
                                                    any_added_issue,
                                                    any_language):
    """Other group notes after the same group link get the usual marks."""
    group_name = _group_name('Test Group', any_language)

    old_cell, new_cell = _compare(any_indexer, any_added_issue, group_name,
                                  group_name, 'first notes', 'other notes')

    assert "<span class='deleted'>first</span>" in old_cell
    assert "<span class='added'>other</span>" in new_cell
    assert _addresses(new_cell) == [group_name.group.get_absolute_url()]


def test_marks_stay_out_of_the_second_group_link(any_indexer,
                                                 any_added_issue,
                                                 any_language):
    """Another second group keeps its link whole after a same first one."""
    first = _group_name('Alpha Team', any_language)
    old_second = _group_name('Test Group', any_language)
    new_second = _group_name('Test Group', any_language)
    old = _sequence(any_indexer, any_added_issue, first)
    new = _sequence(any_indexer, any_added_issue, first)
    for revision, group_name in ((old, old_second), (new, new_second)):
        StoryGroupRevision.objects.create(
          changeset=revision.changeset, story_revision=revision,
          group_name=group_name, group=group_name.group)

    diff = diff_list(old, new, 'characters')

    assert _addresses(show_diff(diff, 'orig')) == [
      first.group.get_absolute_url(), old_second.group.get_absolute_url()]
    assert _addresses(show_diff(diff, 'new')) == [
      first.group.get_absolute_url(), new_second.group.get_absolute_url()]
