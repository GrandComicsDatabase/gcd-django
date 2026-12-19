# -*- coding: utf-8 -*-
"""A number typed in the field of a row is not lost.

On the issue change page a number typed in the field of a row moves the
row when the user leaves the field. Two cases must keep the number that
the user typed: a save that ends while the user types in the field
(the page counts the rows again and must not write over the field), and
Ctrl+S pressed before the user leaves the field (the row moves first,
then the save sends the new order). A number that leaves the row in its
place sends no save.

Sources: the two review comments on the pull request, "Preserve the
number field while the editor types" and "Commit the pending number
before Ctrl+S saves"; the other fields of the row already keep what the
user types (calculate() leaves the field that has the focus).
"""

import json

import pytest

from django.urls import reverse

from apps.oi.sequence_workbench import sequence_version
from apps.oi.tests.test_sequence_workbench_add_at_number import (  # noqa
    NODE, _numbered, _rendered_page, _run_page, four_sequences)
from apps.oi.tests.test_sequence_workbench_add_buttons import (  # noqa
    reference_types, workbench)


def _number_field(row_id):
    """The selector of the number field of one row."""
    return '[data-row="%d"] [data-sequence]' % row_id


def _save(changeset):
    """The address of the save and its answer when nothing must be written.

    The answer has the shape that save_sequences gives: the version of
    the sequences and no new type choices.
    """
    url = reverse('save_changeset_sequences', kwargs={'id': changeset.id})
    return url, {'version': sequence_version(changeset), 'allowed': {}}


def _saved_order(request):
    """The ids of the rows of the first issue, in the order a save sent."""
    return [row['id'] for row in json.loads(request['body'])['issues'][0]
            ['rows']]


CTRL_S = {'type': 'key', 'key': 's', 'ctrlKey': True}


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_save_that_ends_while_typing_keeps_the_number(
        four_sequences):  # noqa: F811
    """A save that ends while the user types a number keeps that number.

    The user changes a title and presses Ctrl+S; while the save runs,
    the user types 0 in the field of the last row; the answer comes,
    then the user leaves the field. The row goes to number 0 and the
    field shows its new number.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    url, answer = _save(changeset)
    steps = [
        {'type': 'type', 'value': 'A New Title',
         'selector': '[data-row="%d"] [data-field="title"]' % ids[0]},
        CTRL_S,
        {'type': 'edit', 'selector': _number_field(ids[3]), 'value': '0'},
        {'type': 'answer'},
        {'type': 'leave'},
    ]

    result = _run_page(page, steps, replies={url: (200, answer)},
                       wait=[url])

    assert len(result['requests']) == 1, result['requests']
    assert result['rows'] == _numbered([ids[3]] + ids[:3]), result['error']


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_ctrl_s_moves_the_row_of_the_number_typed(
        four_sequences):  # noqa: F811
    """Ctrl+S in the number field moves the row, then saves.

    The user types 1.5 in the field of the last row and presses Ctrl+S
    without leaving the field: the row goes between 1 and 2, the fields
    show the numbers from 0 again and the save sends the new order.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    url, answer = _save(changeset)
    steps = [
        {'type': 'edit', 'selector': _number_field(ids[3]), 'value': '1.5'},
        CTRL_S,
    ]

    result = _run_page(page, steps, replies={url: (200, answer)})

    order = ids[:2] + [ids[3]] + ids[2:3]
    assert result['rows'] == _numbered(order), result['error']
    assert [request['url'] for request in result['requests']] == [url]
    assert _saved_order(result['requests'][0]) == order


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_ctrl_s_with_the_same_number_sends_no_save(
        four_sequences):  # noqa: F811
    """Ctrl+S after the row's own number moves nothing and saves nothing.

    The user types 3 in the field of the last row, which has number 3,
    and presses Ctrl+S: there is no edit, so no request goes out.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    url, answer = _save(changeset)
    steps = [
        {'type': 'edit', 'selector': _number_field(ids[3]), 'value': '3'},
        CTRL_S,
    ]

    result = _run_page(page, steps, replies={url: (200, answer)})

    assert result['rows'] == _numbered(ids), result['error']
    assert result['requests'] == []


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_leaving_the_number_field_shows_the_new_number(
        four_sequences):  # noqa: F811
    """Leaving the number field moves the row and shows its new number.

    The user types 1.5 in the field of the last row and leaves the
    field: the row goes between 1 and 2 and its field shows 2, not the
    1.5 that the user typed, as calculate() leaves the field that has
    the focus.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    steps = [
        {'type': 'type', 'selector': _number_field(ids[3]), 'value': '1.5'},
    ]

    result = _run_page(page, steps, replies={})

    assert result['rows'] == _numbered(ids[:2] + [ids[3]] + ids[2:3]), \
        result['error']
