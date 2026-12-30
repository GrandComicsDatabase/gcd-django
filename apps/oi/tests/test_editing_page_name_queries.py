# -*- coding: utf-8 -*-
"""
The editing pages that show one sequence with its credits, and the
preview of the editing credits of an issue, read the creators of the
credits and their names in a number of queries that does not grow with
the credits (PR #1293): the maintainer on PR #1293 asks a credit to
show the name of the visitor's script, which needs all names of the
creator.
"""

import pytest
from django.urls import reverse

from apps.gcd.models import CreditType, NameType, StoryCredit
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi.models import (IssueCreditRevision, ReprintRevision,
                            StoryCreditRevision)
from apps.oi.tests.test_compare_added_row import _approve
from apps.oi.tests.test_credit_name_queries import (  # noqa: F401
    CYRILLIC, OFFICIAL, _add_credited, _counted, _cyrillic_name,
    _preview_url, editor)
from apps.oi.tests.test_sequence_credit_queries import (_another_issue,
                                                        _reserve)

pytestmark = pytest.mark.django_db


def _new_sequence_page(client, editor, issue, page):  # noqa: F811
    """
    Return the address of the page, remove or copy, of a sequence that a
    change of issue adds, and what creates a credit of that sequence.
    """
    changeset, _ = _add_credited(client, editor, issue, 1, 0)
    sequence = changeset.storyrevisions.get()
    if page == 'remove':
        url = reverse('remove_story_revision', kwargs={'id': sequence.id})
    else:
        url = reverse('copy_story_revision', kwargs={
            'issue_revision_id': changeset.issuerevisions.get().id,
            'changeset_id': changeset.id}) + '?copied_sequence_number=0'
    return url, lambda **values: StoryCreditRevision.objects.create(
        changeset=changeset, story_revision=sequence, **values)


def _reprint_page(client, editor, issue, page):  # noqa: F811
    """
    Return the address of a page of the reprint link that a change of
    another issue adds from a published sequence of issue, and what
    creates a credit of that sequence. The pages are matching (copy the
    sequence into the issue), confirm (edit the link), internal (another
    end within the issue) and unlink (remove the link).
    """
    changeset, _ = _add_credited(client, editor, issue, 1, 0)
    _approve(changeset)
    story = issue.active_stories().get()
    target = _another_issue(editor, issue)
    changeset = _reserve(client, editor, target)
    link = ReprintRevision.objects.create(
        changeset=changeset, origin=story, target_issue=target)
    url = {
        'matching': reverse('create_matching_sequence', kwargs={
            'reprint_revision_id': link.id, 'issue_id': target.id,
            'story_id': story.id}),
        'confirm': reverse('edit_reprint', kwargs={
            'id': link.id, 'which_side': 'edit_note_origin'}),
        'internal': reverse('select_internal_issue', kwargs={
            'id': link.id, 'changeset_id': changeset.id,
            'issue_id': changeset.issuerevisions.get().id,
            'which_side': 'target'}),
        'unlink': reverse('remove_reprint_revision',
                          kwargs={'id': link.id}),
    }[page]
    return url, lambda **values: StoryCredit.objects.create(
        story=story, **values)


def _issue_page(client, editor, issue, page):  # noqa: F811
    """
    Return the address of the preview of a change of issue, and what
    creates an editing credit of the issue in that change.
    """
    changeset = _reserve(client, editor, issue)
    return _preview_url(changeset), \
        lambda **values: IssueCreditRevision.objects.create(
            changeset=changeset,
            issue_revision=changeset.issuerevisions.get(), **values)


@pytest.mark.parametrize('make, page, credit_type', [
    (_new_sequence_page, 'remove', 'pencils'),
    (_new_sequence_page, 'copy', 'pencils'),
    (_reprint_page, 'matching', 'pencils'),
    (_reprint_page, 'confirm', 'pencils'),
    (_reprint_page, 'internal', 'pencils'),
    (_reprint_page, 'unlink', 'pencils'),
    (_issue_page, 'preview', 'editing'),
])
def test_an_editing_page_reads_the_names_in_constant_queries(
        client, editor, any_added_issue, make, page,  # noqa: F811
        credit_type):
    """
    The page of a sequence, or of an issue, with four credited credits
    set to the Cyrillic name of Latin official creators, to a reader of
    English, runs as many queries as with one such credit, and shows
    every credit as "<Cyrillic> [<Latin>] (credited)".
    """
    url, add_credit = make(client, editor, any_added_issue, page)
    counts = []
    for numbers in (range(1), range(1, 4)):
        for number in numbers:
            add_credit(creator=_cyrillic_name(number), is_credited=True,
                       credit_type=CreditType.objects.get(
                         id=CREDIT_TYPES[credit_type]))
        content, count = _counted(client, url)
        counts.append(count)

    for number in range(4):
        assert '%s %d [%s %d]</a> (credited)' % (
            CYRILLIC, number, OFFICIAL, number) in content
    assert counts[1] == counts[0]


@pytest.mark.parametrize('make, page', [
    (_new_sequence_page, 'remove'), (_new_sequence_page, 'copy'),
    (_reprint_page, 'matching'), (_reprint_page, 'unlink')])
def test_an_editing_page_reads_the_names_of_all_roles_at_once(
        client, editor, any_added_issue, make, page):  # noqa: F811
    """
    The page of a sequence of a change, and of a published sequence, runs
    as many queries with a credit in each of the five roles as with one
    credit, and shows them all.
    """
    url, add_credit = make(client, editor, any_added_issue, page)
    counts = []
    for roles in (['script'], ['pencils', 'inks', 'colors', 'letters']):
        for role in roles:
            add_credit(creator=_cyrillic_name(CREDIT_TYPES[role]),
                       is_credited=True, credit_type=CreditType.objects.get(
                         id=CREDIT_TYPES[role]))
        content, count = _counted(client, url)
        counts.append(count)

    for number in range(1, 6):
        assert '%s %d [%s %d]</a> (credited)' % (
            CYRILLIC, number, OFFICIAL, number) in content
    assert counts[1] == counts[0]


def test_an_editing_page_reads_the_name_types_at_once(
        client, editor, any_added_issue):  # noqa: F811
    """
    The page that removes a new sequence runs as many queries with four
    credits set to names that have a name type, here Pen Name, as with
    one such credit.
    """
    url, add_credit = _new_sequence_page(client, editor, any_added_issue,
                                         'remove')
    pen_name = NameType.objects.get_or_create(
        id=7, defaults={'type': 'Pen Name'})[0]
    counts = []
    for numbers in (range(1), range(1, 4)):
        for number in numbers:
            name = _cyrillic_name(number)
            name.type = pen_name
            name.save()
            add_credit(creator=name, is_credited=True,
                       credit_type=CreditType.objects.get(
                         id=CREDIT_TYPES['pencils']))
        content, count = _counted(client, url)
        counts.append(count)

    for number in range(4):
        assert '%s %d' % (CYRILLIC, number) in content
    assert counts[1] == counts[0]
