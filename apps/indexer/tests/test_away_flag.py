"""
An editor sets or clears the away flag on their own profile edit page;
other users neither see nor set it. The admin page of an indexer lists
the flag in its Indexing group. Setting it, in either place, unassigns
the changes in the editor's Reviewing queue, besides those of indexers
who are being mentored.
"""
import re
from datetime import timedelta
from smtplib import SMTPRecipientsRefused
from unittest import mock

import pytest
from django.conf import settings
from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.core.mail.backends.locmem import EmailBackend
from django.db import DataError, connection
from django.db.models import F
from django.forms import model_to_dict
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.indexer.admin import IndexerAdmin
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import CTYPES, Changeset
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db

AWAY_NOTE = 'The editor is away. Another editor can take over.'


@pytest.fixture
def country():
    """A country for the indexers of the tests."""
    return Country.objects.get_or_create(code='XZZ',
                                         name='Test Country')[0]


def _user(country, editor):
    """
    A user with a profile, given the permission to approve changes when
    editor is True. The login name differs from the e-mail address, as
    the profile form refuses an address that is some user's login name.
    """
    user = User.objects.create_user(
      'some_user', first_name='Some', last_name='Editor',
      email='editor@example.com', password='editor')
    Indexer.objects.create(user=user, country=country,
                           seen_privacy_policy=True)
    if editor:
        user.user_permissions.add(Permission.objects.get(
          codename='can_approve', content_type__app_label='indexer'))
    return user


def _set_away(user):
    """Store the away flag of user as set, and check it reads back."""
    indexer = Indexer.objects.get(user=user)
    indexer.is_away = True
    indexer.save()
    assert Indexer.objects.get(user=user).is_away is True


def _away_boxes(client, user):
    """The away inputs on the profile edit page of user, as user sees it."""
    client.force_login(user)
    response = client.get(reverse('edit_profile',
                                  kwargs={'user_id': user.id}))
    assert response.status_code == 200
    return re.findall(r'<input[^>]*name="is_away"[^>]*>',
                      response.content.decode())


def _profile_data(user, country, away):
    """
    The profile edit form of user as the browser sends it, with the away
    box ticked when away is True, and cleared otherwise.
    """
    data = {'email': user.email, 'first_name': 'Some',
            'last_name': 'Editor', 'country': country.id,
            'seen_privacy_policy': 'on', 'issue_detail': '1',
            'cache_size': 3, 'variant_threshold': 5,
            'reprint_threshold': 6, 'items_per_page': -1}
    if away:
        data['is_away'] = 'on'
    return data


def _save_profile(client, user, country, away):
    """
    Save the profile edit form of user with the away box ticked when
    away is True, and cleared otherwise, and return the stored flag.
    """
    client.force_login(user)
    with TestCase.captureOnCommitCallbacks(execute=True):
        response = client.post(reverse('edit_profile',
                                       kwargs={'user_id': user.id}),
                               _profile_data(user, country, away))
    assert response.status_code == 302
    return Indexer.objects.get(user=user).is_away


def test_an_editor_sees_the_away_box_cleared(client, country):
    """An editor who is not away sees one away checkbox, not ticked."""
    user = _user(country, editor=True)

    boxes = _away_boxes(client, user)

    assert len(boxes) == 1
    assert 'type="checkbox"' in boxes[0]
    assert 'checked' not in boxes[0]


def test_an_editor_who_is_away_sees_the_box_ticked(client, country):
    """An editor who is away sees the away checkbox ticked."""
    user = _user(country, editor=True)
    _set_away(user)

    boxes = _away_boxes(client, user)

    assert len(boxes) == 1
    assert 'checked' in boxes[0]


def test_ticking_the_box_sets_the_editor_away(client, country):
    """An editor who saves the profile with the box ticked is away."""
    user = _user(country, editor=True)

    assert _save_profile(client, user, country, away=True) is True


def test_clearing_the_box_sets_the_editor_back(client, country):
    """
    An editor who is away and saves the profile with the box cleared is
    no longer away.
    """
    user = _user(country, editor=True)
    _set_away(user)

    assert _save_profile(client, user, country, away=False) is False


def test_a_user_who_is_not_an_editor_cannot_set_the_flag(client, country):
    """
    A user without the permission to approve changes does not see the
    away box, and a saved profile that carries it leaves the flag unset.
    """
    user = _user(country, editor=False)

    assert _away_boxes(client, user) == []
    assert _save_profile(client, user, country, away=True) is False


def test_the_admin_indexing_group_lists_the_away_flag():
    """
    The admin page of an indexer lists the away flag in its Indexing
    group, where an administrator sets it for an editor gone without
    notice.
    """
    groups = dict(IndexerAdmin.fieldsets)

    assert 'is_away' in groups['Indexing']['fields']


def _indexer(country, name, **profile):
    """A user who sends changes, with the given values on the profile."""
    user = User.objects.create_user(name, email='%s@example.com' % name)
    Indexer.objects.create(user=user, country=country, **profile)
    return user


def _change(indexer, editor, state=states.REVIEWING):
    """A change of indexer in state that editor has under review."""
    return Changeset.objects.create(indexer=indexer, approver=editor,
                                    state=state,
                                    change_type=CTYPES['publisher'])


def _stored(change):
    """State, editor and comments of the change in the database."""
    change.refresh_from_db()
    return change.state, change.approver, list(
      change.comments.values_list('commenter__username', 'text',
                                  'old_state', 'new_state'))


def _released(old_state, new_state):
    """What _stored gives for a change that the away editor gave up."""
    return new_state, None, [('some_user', AWAY_NOTE, old_state, new_state)]


def _link(change):
    """The address of the change in a mail."""
    return settings.SITE_URL.rstrip('/') + reverse(
      'compare', kwargs={'id': change.id})


def test_ticking_the_box_unassigns_the_changes_under_review(client, country):
    """
    Each change in the Reviewing queue of an editor who ticks the box is
    unassigned as with the Unassign button: one under review or in
    discussion goes to the Pending queue, one that was sent back stays
    with its indexer. A comment in the name of the editor says why, and
    the last activity of the change is now.
    """
    user = _user(country, editor=True)
    indexer = _indexer(country, 'indexer')
    reviewing = _change(indexer, user)
    discussed = _change(indexer, user, states.DISCUSSED)
    sent_back = _change(indexer, user, states.OPEN)
    before = timezone.now() - timedelta(days=5)
    Changeset.objects.update(modified=before)

    assert _save_profile(client, user, country, away=True) is True

    assert _stored(reviewing) == _released(states.REVIEWING, states.PENDING)
    assert sent_back.approver == user and discussed.state == states.DISCUSSED
    assert sent_back.approver == user and sent_back.state == states.OPEN
    for change in (reviewing, discussed, sent_back):
        assert change.modified > before + timedelta(days=4)


def test_each_indexer_gets_one_mail_with_the_links(client, mailoutbox,
                                                   country):
    """
    Each indexer gets one "GCD comment" mail, however many of their
    changes lose the editor, with the comment and the link to each of
    them, and with no link to the change of another indexer.
    """
    user = _user(country, editor=True)
    one, two = _indexer(country, 'one'), _indexer(country, 'two')
    first, second = _change(one, user), _change(one, user, states.OPEN)
    third = _change(two, user)

    _save_profile(client, user, country, away=True)

    mails = {mail.to[0]: mail for mail in mailoutbox}
    assert len(mailoutbox) == 2
    assert set(mails) == {one.email, two.email}
    for mail in mailoutbox:
        assert mail.subject == 'GCD comment'
        assert mail.from_email == settings.EMAIL_INDEXING
        assert '"%s"' % AWAY_NOTE in mail.body
    body = mails[one.email].body
    assert 'editor Some Editor released 1 change of yours' in body
    assert _link(first) in body
    assert _link(third) not in body and _link(second) not in body
    body = mails[two.email].body
    assert 'editor Some Editor released 1 change of yours' in body
    assert _link(third) in body
    assert _link(first) not in body and _link(second) not in body


def test_a_refused_address_does_not_stop_the_editor(client, mailoutbox,
                                                    caplog, country):
    """
    The mail server refuses the address of one of three indexers: the box
    is saved, all the changes move, the other two indexers get their mail,
    and the log has the failure.
    """
    client.raise_request_exception = False
    user = _user(country, editor=True)
    indexers = [_indexer(country, name) for name in ('one', 'two', 'three')]
    changes = [_change(indexer, user) for indexer in indexers]
    refused = SMTPRecipientsRefused({'two@example.com': (550, b'')})
    send_messages = EmailBackend.send_messages

    def send_or_refuse(backend, messages):
        """Send the messages one by one, and refuse those to one address."""
        for message in messages:
            if message.to == ['two@example.com']:
                raise refused
            send_messages(backend, [message])

    with mock.patch.object(EmailBackend, 'send_messages', send_or_refuse):
        assert _save_profile(client, user, country, away=True) is True

    for change in changes:
        assert _stored(change) == _released(states.REVIEWING, states.PENDING)
    assert sorted(mail.to for mail in mailoutbox
                  if mail.subject == 'GCD comment') == [
      ['one@example.com'], ['three@example.com']]
    assert refused in [record.exc_info[1] for record in caplog.records
                       if record.exc_info]


def test_no_mail_leaves_when_the_profile_is_not_saved(client, mailoutbox,
                                                      country):
    """
    The database refuses a value of the profile after the changes moved:
    nothing is saved, and no indexer reads that a change lost its editor.
    The only mail is the server error, to the administrators.
    """
    client.raise_request_exception = False
    user = _user(country, editor=True)
    change = _change(_indexer(country, 'indexer'), user)
    data = _profile_data(user, country, away=True)
    data['cache_size'] = 99999999999
    client.force_login(user)

    with TestCase.captureOnCommitCallbacks(execute=True):
        response = client.post(reverse('edit_profile',
                                       kwargs={'user_id': user.id}), data)

    assert response.status_code == 500
    assert isinstance(response.exc_info[1], DataError)
    assert 'cache_size' in str(response.exc_info[1])
    assert _stored(change) == (states.REVIEWING, user, [])
    assert 'GCD comment' not in [mail.subject for mail in mailoutbox]


def test_the_changes_of_mentored_indexers_stay(client, mailoutbox, country):
    """
    The changes of an indexer who is being mentored, by the editor who
    goes away or by another one, stay with the editor, with no comment
    and no mail.
    """
    user = _user(country, editor=True)
    other = _indexer(country, 'other_editor')
    changes = [
      _change(_indexer(country, name, is_new=True, mentor=mentor), user,
              state)
      for name, mentor, state in (('mine', user, states.REVIEWING),
                                  ('mine_open', user, states.OPEN),
                                  ('of_other', other, states.DISCUSSED))]
    before = [_stored(change) for change in changes]

    assert _save_profile(client, user, country, away=True) is True

    assert [_stored(change) for change in changes] == before
    assert [editor for _, editor, _ in before] == [user] * 3
    assert mailoutbox == []


@pytest.mark.parametrize('is_new', [True, False])
def test_the_changes_of_indexers_without_mentoring_move(client, country,
                                                        is_new):
    """
    A new indexer without a mentor is not being mentored, nor is one who
    is no longer new and whose former mentor is still on record: the
    editor who goes away loses their changes.
    """
    user = _user(country, editor=True)
    indexer = _indexer(country, 'indexer', is_new=is_new,
                       mentor=None if is_new else user)
    change = _change(indexer, user)

    _save_profile(client, user, country, away=True)

    assert _stored(change) == _released(states.REVIEWING, states.PENDING)


def test_closed_changes_and_those_of_other_editors_stay(client, mailoutbox,
                                                        country):
    """
    The changes that the editor approved or rejected keep the editor, and
    those under review by another editor are not touched.
    """
    user = _user(country, editor=True)
    other, indexer = _indexer(country, 'other'), _indexer(country, 'indexer')
    changes = [_change(indexer, user, states.APPROVED),
               _change(indexer, user, states.DISCARDED),
               _change(indexer, other)]
    before = [_stored(change) for change in changes]

    assert _save_profile(client, user, country, away=True) is True

    assert [_stored(change) for change in changes] == before
    assert [editor for _, editor, _ in before] == [user, user, other]
    assert mailoutbox == []


@pytest.mark.parametrize('away', [True, False])
def test_a_later_save_of_the_profile_unassigns_nothing(client, country,
                                                       away):
    """
    A change that the editor takes on while away stays with them when they
    save the profile again, with the box still ticked or cleared.
    """
    user = _user(country, editor=True)
    _set_away(user)
    change = _change(_indexer(country, 'indexer'), user)

    assert _save_profile(client, user, country, away=away) is away

    assert _stored(change) == (states.REVIEWING, user, [])


@pytest.mark.parametrize('old, new, fields, errors', [
  ('wrong-one', 'new-one', [],
   ['Old password incorrect, please try again.']),
  ('editor', 'new', ['new_password', 'confirm_new_password'], None)])
def test_a_refused_profile_form_unassigns_nothing(client, country, old, new,
                                                  fields, errors):
    """
    A profile form that ticks the box and is refused, for a wrong old
    password or for a new one that is too short, sets no flag and leaves
    the changes with the editor.
    """
    user = _user(country, editor=True)
    change = _change(_indexer(country, 'indexer'), user)
    data = _profile_data(user, country, away=True)
    data.update(old_password=old, new_password=new, confirm_new_password=new)
    client.force_login(user)

    response = client.post(reverse('edit_profile',
                                   kwargs={'user_id': user.id}), data)

    assert response.status_code == 200
    assert list(response.context['form'].errors) == fields
    assert response.context.get('error_list') == errors
    assert Indexer.objects.get(user=user).is_away is False
    assert _stored(change) == (states.REVIEWING, user, [])


def _save_in_admin(client, user, **values):
    """
    Save the admin page of the indexer of user with the given values, as
    an administrator who is another user.
    """
    administrator = User.objects.create_superuser(
      'administrator', first_name='Some', last_name='Administrator')
    Indexer.objects.create(user=administrator,
                           country=user.indexer.country)
    client.force_login(administrator)
    fields = [field for _, options in IndexerAdmin.fieldsets
              for field in options['fields'] if field != 'registration_key']
    data = {name: value for name, value in
            model_to_dict(user.indexer, fields=fields).items()
            if value is not None and value is not False}
    data.update(languages=[Language.objects.first().id], **values)
    page = reverse('%s:indexer_indexer_change' % admin.site.name,
                   args=[user.indexer.id])
    assert client.get(page).status_code == 200
    with TestCase.captureOnCommitCallbacks(execute=True):
        response = client.post(page, data)
    assert response.status_code == 302, \
        response.context['adminform'].form.errors


def test_an_administrator_unassigns_the_changes_too(client, mailoutbox,
                                                    country):
    """
    An administrator who sets the flag for an editor gone without notice
    unassigns the changes like the box does. The comment and the mail name
    the editor, not the administrator.
    """
    user = _user(country, editor=True)
    indexer = _indexer(country, 'indexer')
    change = _change(indexer, user)
    mentee = _indexer(country, 'mentee', is_new=True, mentor=user)
    mentored = _change(mentee, user)

    _save_in_admin(client, user, is_away='on')

    assert Indexer.objects.get(user=user).is_away is True
    assert _stored(change) == _released(states.REVIEWING, states.PENDING)
    assert _stored(mentored) == (states.REVIEWING, user, [])
    [mail] = mailoutbox
    assert mail.to == [indexer.email]
    assert 'editor Some Editor released 1 change of yours' in mail.body


@pytest.mark.parametrize('in_admin', [False, True])
def test_a_save_leaves_the_points_added_meanwhile(client, country, in_admin):
    """
    An editor gets points for a change that is closed while the profile
    page or the admin page of the editor is being saved. The save does not
    write back the points it read before.
    """
    user = _user(country, editor=True)
    Indexer.objects.filter(user=user).update(imps=100)
    user.refresh_from_db()
    save = Indexer.save

    def points_then_save(indexer, *args, **kwargs):
        """Add the points just before the row is written."""
        Indexer.objects.filter(pk=indexer.pk).update(imps=F('imps') + 3)
        save(indexer, *args, **kwargs)

    with mock.patch.object(Indexer, 'save', points_then_save):
        if in_admin:
            _save_in_admin(client, user, is_away='on')
        else:
            _save_profile(client, user, country, away=True)

    stored = Indexer.objects.get(user=user)
    assert stored.is_away is True
    assert stored.imps == 103


def test_another_edit_in_the_admin_unassigns_nothing(client, country):
    """
    An administrator who changes another value of an editor who is away,
    or clears the flag of the editor, leaves the changes.
    """
    user = _user(country, editor=True)
    _set_away(user)
    user.refresh_from_db()
    change = _change(_indexer(country, 'indexer'), user)

    _save_in_admin(client, user, is_away='on', max_ongoing=7)

    assert Indexer.objects.get(user=user).max_ongoing == 7
    assert _stored(change) == (states.REVIEWING, user, [])

    client.logout()
    User.objects.get(username='administrator').delete()
    _save_in_admin(client, user, is_away='', max_ongoing=7)

    assert Indexer.objects.get(user=user).is_away is False
    assert _stored(change) == (states.REVIEWING, user, [])


def test_the_queries_do_not_grow_with_the_changes(client, country):
    """
    Ticking the box takes the same number of queries for one change and
    for twelve changes of four indexers.
    """
    counts = []
    user = _user(country, editor=True)
    # The first login of a client writes more queries than the later ones.
    client.force_login(user)
    for names, each in ((['a'], 1), (['b', 'c', 'd', 'e'], 3)):
        for name in names:
            indexer = _indexer(country, name)
            for number in range(each):
                _change(indexer, user)
        Indexer.objects.filter(user=user).update(is_away=False)
        with CaptureQueriesContext(connection) as queries:
            assert _save_profile(client, user, country, away=True) is True
        assert not Changeset.objects.filter(approver=user).exists()
        counts.append(len(queries))

    assert counts[0] == counts[1]
