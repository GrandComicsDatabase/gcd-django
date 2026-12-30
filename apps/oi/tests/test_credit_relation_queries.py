# -*- coding: utf-8 -*-
"""
The previews and the editing pages read the relations of the studio,
ghost, house and joint names of their credits with the names of the
credits, in as many queries for many such credits as for few (PR #1293).
The texts are those of apps/gcd/tests/test_credit_relation_queries.py.
"""

import pytest
from django.urls import reverse

from apps.gcd.models import CreditType, Story, StoryCredit, StoryType
from apps.gcd.models.story import CREDIT_TYPES
from apps.gcd.tests.test_credit_relation_queries import assert_constant
from apps.oi.models import StoryCreditRevision
from apps.oi.tests.test_credit_name_queries import (  # noqa: F401
    _add_credited, _preview_url, _variant_with_base_in_change, editor)
from apps.oi.tests.test_editing_page_name_queries import (
    _issue_page, _new_sequence_page, _reprint_page)

pytestmark = pytest.mark.django_db


def _credit_type(name):
    """Return the credit type called name."""
    return CreditType.objects.get(id=CREDIT_TYPES[name])


@pytest.mark.parametrize('display', ['list', 'grid'])
def test_the_preview_reads_the_relations_at_once(
        client, editor, any_added_issue, display):  # noqa: F811
    """The preview of an issue change, for the credits of a sequence."""
    changeset, _ = _add_credited(client, editor, any_added_issue, 1, 0)
    sequence = changeset.storyrevisions.get()

    assert_constant(
        client, _preview_url(changeset) + '?display=' + display,
        lambda name: StoryCreditRevision.objects.create(
            changeset=changeset, story_revision=sequence, creator=name,
            credit_type=_credit_type('pencils')))


@pytest.mark.parametrize('display', ['list', 'grid'])
def test_the_variant_preview_reads_the_relations_at_once(
        client, editor, any_added_variant_rev, display):  # noqa: F811
    """The preview of a new variant whose base issue is not in the
    change, for the credits of a sequence of the base issue."""
    story = Story.objects.create(
        issue=any_added_variant_rev.variant_of, sequence_number=1,
        type=StoryType.objects.get(name='comic story'), title='Test Story',
        page_count=1)
    client.force_login(editor)

    assert_constant(
        client,
        reverse('preview_revision', kwargs={
            'model_name': 'issue',
            'id': any_added_variant_rev.id}) + '?display=' + display,
        lambda name: StoryCredit.objects.create(
            creator=name, story=story,
            credit_type=_credit_type('pencils')))


def test_the_variant_preview_with_its_base_reads_the_relations_at_once(
        client, editor, any_added_issue):  # noqa: F811
    """The preview of a new variant whose base issue is in the change,
    for the credits of the changed sequence of the base issue."""
    client.force_login(editor)
    variant, _ = _variant_with_base_in_change(editor, any_added_issue, 0, 0)
    sequence = variant.changeset.storyrevisions.get()

    assert_constant(
        client,
        reverse('preview_revision',
                kwargs={'model_name': 'issue', 'id': variant.id}),
        lambda name: StoryCreditRevision.objects.create(
            changeset=variant.changeset, story_revision=sequence,
            creator=name, credit_type=_credit_type('pencils')))


@pytest.mark.parametrize('make, page, credit_type', [
    (_new_sequence_page, 'remove', 'pencils'),
    (_new_sequence_page, 'copy', 'pencils'),
    (_reprint_page, 'matching', 'pencils'),
    (_reprint_page, 'confirm', 'pencils'),
    (_reprint_page, 'internal', 'pencils'),
    (_reprint_page, 'unlink', 'pencils'),
    (_issue_page, 'preview', 'editing'),
])
def test_an_editing_page_reads_the_relations_at_once(
        client, editor, any_added_issue, make, page,  # noqa: F811
        credit_type):
    """The pages that show one sequence with its credits, and the preview
    of a change of an issue, for its editing credits."""
    url, add_credit = make(client, editor, any_added_issue, page)

    assert_constant(client, url, lambda name: add_credit(
        creator=name, credit_type=_credit_type(credit_type)))
