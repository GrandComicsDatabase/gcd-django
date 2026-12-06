"""
A submitted change skips the editor who would get it (the editor who sent
it back, or the mentor of a new indexer) when that editor has the away
flag set: it goes to the general Pending queue and the editor gets no
"GCD change to review" mail. Without the flag it goes to the editor.
"""
import pytest

from django.contrib.auth.models import User
from django.urls import reverse

from apps.indexer.models import Indexer
from apps.oi import states

pytestmark = pytest.mark.django_db

REVIEW_SUBJECT = 'GCD change to review'


def _editor(country, is_away):
    """
    An editor whose away flag, as stored in the database, is is_away; a
    flag that is not set must read back as False.
    """
    user = User.objects.create_user(
      'editor', first_name='Some', last_name='Editor',
      email='editor@example.com', password='editor')
    editor = Indexer.objects.create(user=user, country=country)
    if is_away:
        editor.is_away = True
        editor.save()
    assert Indexer.objects.get(id=editor.id).is_away is is_away
    return user


def _submit(client, changeset):
    """Submit the change as its author and read it back."""
    author = changeset.indexer
    author.is_superuser = True
    author.save()
    client.force_login(author)
    response = client.post(reverse('submit', kwargs={'id': changeset.id}),
                           {'comments': ''})
    assert response.status_code == 302
    changeset.refresh_from_db()


def _review_mails(mailbox):
    """The recipients of each "GCD change to review" mail sent."""
    return [message.to for message in mailbox
            if message.subject == REVIEW_SUBJECT]


def _send_back(changeset, editor):
    """The change as sent back to its author by editor."""
    changeset.approver = editor
    changeset.save()
    return changeset


def _mentored(changeset, mentor):
    """The change of a new indexer whose mentor is mentor."""
    author = changeset.indexer.indexer
    author.is_new = True
    author.mentor = mentor
    author.save()
    return changeset


def test_sent_back_change_goes_to_the_editor_who_is_not_away(
        client, mailoutbox, any_country, any_added_publisher_rev):
    """
    A change sent back by an editor without the away flag and submitted
    again is in that editor's Reviewing queue, and the editor is mailed.
    """
    editor = _editor(any_country, False)
    changeset = _send_back(any_added_publisher_rev.changeset, editor)

    _submit(client, changeset)

    assert changeset.state == states.REVIEWING
    assert changeset.approver == editor
    assert _review_mails(mailoutbox) == [[editor.email]]


def test_sent_back_change_skips_the_editor_who_is_away(
        client, mailoutbox, any_country, any_added_publisher_rev):
    """
    A change sent back by an editor with the away flag and submitted
    again is in the general Pending queue, with no approver and no
    review mail.
    """
    editor = _editor(any_country, True)
    changeset = _send_back(any_added_publisher_rev.changeset, editor)

    _submit(client, changeset)

    assert changeset.state == states.PENDING
    assert changeset.approver is None
    assert _review_mails(mailoutbox) == []


def test_change_of_a_new_indexer_goes_to_the_mentor_who_is_not_away(
        client, mailoutbox, any_country, any_added_publisher_rev):
    """
    A change of a new indexer whose mentor has no away flag is in the
    mentor's Reviewing queue, and the mentor is mailed.
    """
    mentor = _editor(any_country, False)
    changeset = _mentored(any_added_publisher_rev.changeset, mentor)

    _submit(client, changeset)

    assert changeset.state == states.REVIEWING
    assert changeset.approver == mentor
    assert _review_mails(mailoutbox) == [[mentor.email]]


def test_change_of_a_new_indexer_skips_the_mentor_who_is_away(
        client, mailoutbox, any_country, any_added_publisher_rev):
    """
    A change of a new indexer whose mentor has the away flag is in the
    general Pending queue, with no approver and no review mail.
    """
    mentor = _editor(any_country, True)
    changeset = _mentored(any_added_publisher_rev.changeset, mentor)

    _submit(client, changeset)

    assert changeset.state == states.PENDING
    assert changeset.approver is None
    assert _review_mails(mailoutbox) == []
