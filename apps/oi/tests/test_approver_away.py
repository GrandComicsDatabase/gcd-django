"""
A change that an editor sent back and that is submitted again skips this
editor when they have the away flag set: it goes to the general Pending
queue, the editor gets no "GCD change to review" mail, and a comment of
the editor and a "GCD comment" mail to the indexer say why. Without the
flag it goes to the editor. A change of an indexer who is being mentored
goes to its editor or to the mentor in both cases.
"""
from datetime import timedelta
from itertools import chain, repeat
from smtplib import SMTPRecipientsRefused
from unittest import mock

import pytest

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.coordinators import clear_reservations
from apps.oi.models import Changeset, PublisherRevision

pytestmark = pytest.mark.django_db

REVIEW_SUBJECT = 'GCD change to review'
AWAY_NOTE = 'The editor is away. Another editor can take over.'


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


def _submit(client, changeset, comment=''):
    """Submit the change as its author and read it back."""
    author = changeset.indexer
    author.is_superuser = True
    author.save()
    client.force_login(author)
    with TestCase.captureOnCommitCallbacks(execute=True):
        response = client.post(reverse('submit', kwargs={'id': changeset.id}),
                               {'comments': comment})
    assert response.status_code == 302
    changeset.refresh_from_db()


def _review_mails(mailbox):
    """The recipients of each "GCD change to review" mail sent."""
    return [message.to for message in mailbox
            if message.subject == REVIEW_SUBJECT]


def _comments(changeset):
    """Commenter, text, old and new state of the comments of the change."""
    return list(changeset.comments.order_by('id').values_list(
      'commenter__username', 'text', 'old_state', 'new_state'))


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


def test_change_of_a_mentored_indexer_goes_to_the_mentor_who_is_away(
        client, mailoutbox, any_country, any_added_publisher_rev):
    """
    A change of a new indexer whose mentor has the away flag is in the
    mentor's Reviewing queue all the same, and the mentor is mailed: other
    editors have no knowledge of what the two are working through.
    """
    mentor = _editor(any_country, True)
    changeset = _mentored(any_added_publisher_rev.changeset, mentor)

    _submit(client, changeset)

    assert changeset.state == states.REVIEWING
    assert changeset.approver == mentor
    assert _review_mails(mailoutbox) == [[mentor.email]]
    assert _comments(changeset) == [
      ('indexer', '', states.OPEN, states.REVIEWING)]


@pytest.mark.parametrize('by_mentor', [True, False])
def test_sent_back_change_of_a_mentored_indexer_stays_with_the_editor(
        client, mailoutbox, any_country, any_added_publisher_rev,
        by_mentor):
    """
    A change of an indexer who is being mentored goes back to the editor
    who returned it, the mentor or another one, although they are away.
    """
    editor = _editor(any_country, True)
    mentor = editor if by_mentor else User.objects.create_user('mentor')
    changeset = _mentored(any_added_publisher_rev.changeset, mentor)
    _send_back(changeset, editor)

    _submit(client, changeset)

    assert changeset.state == states.REVIEWING
    assert changeset.approver == editor
    assert _review_mails(mailoutbox) == [[editor.email]]
    assert [text for _, text, _, _ in _comments(changeset)] == ['']


@pytest.mark.parametrize('is_new', [True, False])
def test_sent_back_change_of_an_indexer_without_mentoring_moves(
        client, any_country, any_added_publisher_rev, is_new):
    """
    A new indexer without a mentor is not being mentored, nor is one who
    is no longer new and whose former mentor is still on record: the
    change that the away editor returned goes to the Pending queue.
    """
    editor = _editor(any_country, True)
    changeset = _mentored(any_added_publisher_rev.changeset,
                          None if is_new else editor)
    Indexer.objects.filter(user=changeset.indexer).update(is_new=is_new)
    _send_back(changeset, editor)

    _submit(client, changeset)

    assert changeset.state == states.PENDING
    assert changeset.approver is None


def test_the_indexer_and_the_next_editor_read_why_the_change_moved(
        client, mailoutbox, any_country, any_added_publisher_rev):
    """
    A change that skips the away editor has a comment of this editor
    before the one of the indexer, which keeps its text. The indexer gets
    it in one "GCD comment" mail with the link to the change, and the
    editor who opens the change from the Pending queue reads it there.
    """
    editor = _editor(any_country, True)
    changeset = _send_back(any_added_publisher_rev.changeset, editor)

    _submit(client, changeset, comment='Corrected the year.')

    assert _comments(changeset) == [
      ('editor', AWAY_NOTE, states.OPEN, states.OPEN),
      ('indexer', 'Corrected the year.', states.OPEN, states.PENDING)]
    compare = reverse('compare', kwargs={'id': changeset.id})
    [mail] = [mail for mail in mailoutbox
              if mail.to == [changeset.indexer.email]]
    assert mail.subject == 'GCD comment'
    assert mail.from_email == settings.EMAIL_INDEXING
    assert 'editor Some Editor released 1 change of yours' in mail.body
    assert '"%s"' % AWAY_NOTE in mail.body
    assert settings.SITE_URL.rstrip('/') + compare in mail.body
    next_editor = User.objects.create_superuser('next_editor')
    Indexer.objects.create(user=next_editor, country=any_country)
    client.force_login(next_editor)
    page = client.get(compare).content.decode()
    assert AWAY_NOTE in page


def test_no_note_without_an_editor_who_is_away(
        client, mailoutbox, any_country, any_added_publisher_rev):
    """
    A change that goes back to an editor who is present, or that has no
    editor, has only the comment of its indexer, who gets no mail.
    """
    changeset = any_added_publisher_rev.changeset
    _submit(client, changeset, comment='First try.')
    assert changeset.state == states.PENDING
    Changeset.objects.filter(id=changeset.id).update(state=states.OPEN)
    changeset.refresh_from_db()
    _send_back(changeset, _editor(any_country, False))

    _submit(client, changeset, comment='Second try.')

    assert _comments(changeset) == [
      ('indexer', 'First try.', states.OPEN, states.PENDING),
      ('indexer', 'Second try.', states.OPEN, states.REVIEWING)]
    assert [mail for mail in mailoutbox
            if mail.to == [changeset.indexer.email]] == []


@pytest.mark.parametrize('commented', [False, True])
def test_the_away_editor_gets_later_comments_only_after_an_own_one(
        client, mailoutbox, any_country, any_added_publisher_rev, commented):
    """
    The automatic comment does not make the editor who gave up the change
    one of those who are mailed about its later comments. An editor who
    had written a comment before is mailed, as after Unassign.
    """
    editor = _editor(any_country, True)
    changeset = _send_back(any_added_publisher_rev.changeset, editor)
    changeset.comments.create(commenter=editor, old_state=states.REVIEWING,
                              text='Which year?' if commented else '',
                              new_state=states.OPEN)
    _submit(client, changeset)
    next_editor = User.objects.create_superuser('next_editor')
    Indexer.objects.create(user=next_editor, country=any_country)
    client.force_login(next_editor)
    mailoutbox.clear()

    response = client.post(reverse('assign', kwargs={'id': changeset.id}),
                           {'comments': 'I take over.'})

    assert response.status_code == 302
    receivers = [changeset.indexer.email]
    if commented:
        receivers.append(editor.email)
    assert [mail.to for mail in mailoutbox] == [[to] for to in receivers]


def _coordinator(country):
    """A user who may open the page that submits old reservations."""
    coordinator = User.objects.create_user('coordinator')
    Indexer.objects.create(user=coordinator, country=country)
    coordinator.user_permissions.add(Permission.objects.get(
      codename='change_ongoingreservation', content_type__app_label='oi'))
    return coordinator


def _sweep(client, country, changeset):
    """
    Open the page that submits old reservations, as a coordinator, when
    changeset is one of them, and return the response.
    """
    Changeset.objects.filter(id=changeset.id).update(
      created=timezone.now() - timedelta(weeks=52))
    client.force_login(_coordinator(country))
    with TestCase.captureOnCommitCallbacks(execute=True):
        return client.get(reverse('clear_publisher_series'))


def test_a_refused_address_does_not_stop_the_automatic_submit(
        client, caplog, any_country, any_added_publisher_rev):
    """
    The mail server refuses the address of an indexer who left: the old
    change is submitted all the same, and the log has the failure.
    """
    client.raise_request_exception = False
    changeset = _send_back(any_added_publisher_rev.changeset,
                           _editor(any_country, True))
    refused = SMTPRecipientsRefused({changeset.indexer.email: (550, b'')})

    with mock.patch('django.core.mail.backends.locmem.EmailBackend.'
                    'send_messages',
                    side_effect=chain([refused], repeat(1))) as send:
        response = _sweep(client, any_country, changeset)

    assert response.status_code == 200
    [message] = send.call_args_list[0].args[0]
    assert message.to == [changeset.indexer.email]
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING
    assert refused in [record.exc_info[1] for record in caplog.records
                       if record.exc_info]


def test_automatic_submit_skips_the_editor_who_is_away(
        client, mailoutbox, any_country, any_added_publisher_rev):
    """
    The automatic submit of old reservations follows the same rule: the
    change goes to the Pending queue, with the comment and the mail.
    """
    editor = _editor(any_country, True)
    changeset = _send_back(any_added_publisher_rev.changeset, editor)

    response = _sweep(client, any_country, changeset)

    assert response.status_code == 200
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING
    assert changeset.approver is None
    comments = _comments(changeset)
    assert comments[0] == ('editor', AWAY_NOTE, states.OPEN, states.OPEN)
    assert comments[1][1].startswith('This is an automatic submit')
    assert [(mail.subject, mail.to) for mail in mailoutbox] == [
      ('GCD comment', [changeset.indexer.email])]


def test_automatic_submit_leaves_alone_a_change_submitted_meanwhile(
        rf, any_country, any_added_publisher_rev, publisher_add_values):
    """
    The page chose two old changes, and the indexer submits the first one
    before the page reaches it: that change gets no second submit and no
    comment, and the page goes on with the other one.
    """
    submitted = any_added_publisher_rev.changeset
    other = Changeset.objects.create(
      indexer=submitted.indexer, state=states.OPEN,
      change_type=submitted.change_type)
    PublisherRevision.objects.create(changeset=other, **publisher_add_values)
    chosen = list(Changeset.objects.filter(state=states.OPEN).order_by('id'))
    assert chosen == [submitted, other]
    Changeset.objects.filter(id=submitted.id).update(state=states.PENDING)
    request = rf.get(reverse('clear_publisher_series'))
    request.user = _coordinator(any_country)

    response = clear_reservations(request, chosen)

    assert response.status_code == 200
    submitted.refresh_from_db()
    assert submitted.state == states.PENDING
    assert _comments(submitted) == []
    other.refresh_from_db()
    assert other.state == states.PENDING
    [comment] = _comments(other)
    assert comment[1].startswith('This is an automatic submit')
