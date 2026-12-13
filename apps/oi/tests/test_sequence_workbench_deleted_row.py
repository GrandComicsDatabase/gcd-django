# -*- coding: utf-8 -*-
"""A row marked to delete does not repeat the number of another row.

On the issue change page every row shows its sequence number in a small
field. A sequence marked to delete keeps its number in the data until
the change is approved, so after a move and Save its number can be the
one of an active sequence ("Gli arretrati" 4 and "Notte", to delete, 4).
The wiki page Sequence_Number says the number is "An integer, unique to
every story/item in the issue": the row to delete shows its number field
empty, and "Mark to delete" in its Range column says why.
"""

import pytest

from apps.gcd.models import StoryType
from apps.oi.models import CTYPES, StoryRevision
from apps.oi.tests.test_sequence_workbench_reorder import _Tree, _page


@pytest.fixture
def two_rows_with_number_4(db, any_edit_story_rev, any_indexer):
    """An issue change with two sequences numbered 4, one to delete.

    Returns the changeset, the active sequence, the sequence marked to
    delete and the indexer who sees the page.
    """
    for pk, name in [(19, 'comic story'), (6, 'cover'),
                     (7, 'cover reprint (on interior page)'),
                     (8, 'credits')]:
        StoryType.objects.get_or_create(
            pk=pk, defaults={'name': name, 'sort_code': pk})
    active = any_edit_story_rev
    changeset = active.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    active.sequence_number = 4
    active.deleted = False
    active.save()
    deleted = StoryRevision.objects.create(
        changeset=changeset, issue=active.issue, type=active.type,
        sequence_number=4, page_count=1, title='Notte', deleted=True)
    return changeset, active, deleted, any_indexer


def _number_field(tree, story):
    """The number field of the row of the sequence on the parsed page."""
    rows = tree.root.find_all(
        lambda e: e.tag == 'tr' and e.attrs.get('data-row') == str(story.id))
    assert len(rows) == 1, 'no single row for sequence %d' % story.id
    fields = rows[0].find_all(
        lambda e: e.tag == 'input' and 'data-sequence' in e.attrs)
    assert len(fields) == 1, 'no single number field in the row'
    return fields[0]


def test_row_to_delete_shows_no_number(two_rows_with_number_4):
    """The row to delete has an empty number field, the active one 4.

    Wiki Sequence_Number, line 14: "An integer, unique to every
    story/item in the issue"; review of the buttons, S756 1(e): the
    sequence to delete showed 4 next to the active sequence 4.
    """
    changeset, active, deleted, user = two_rows_with_number_4
    tree = _Tree(_page(changeset, user))

    assert _number_field(tree, active).attrs.get('value') == '4'
    assert not _number_field(tree, deleted).attrs.get('value'), \
        'the row to delete repeats the number of an active row'


def test_number_field_of_row_to_delete_stays_off(two_rows_with_number_4):
    """The number field of a row to delete stays disabled (a guard).

    OI_Tutorial, line 167: "Mark To Delete: This button allows you to
    delete any sequences that existed before you reserved the issue";
    a row marked so is not moved (maintainer, D3: deleted rows are
    filtered out), so its number field takes no typing.
    """
    changeset, active, deleted, user = two_rows_with_number_4
    tree = _Tree(_page(changeset, user))

    assert 'disabled' in _number_field(tree, deleted).attrs
    assert 'disabled' not in _number_field(tree, active).attrs
