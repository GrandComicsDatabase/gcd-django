# -*- coding: utf-8 -*-
"""Tests of giving a creator name to another creator, through the views."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin

import polib
import pytest

from django.conf import settings as site_settings
from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from apps.gcd.models import (Creator, CreatorRelation, CreatorSignature,
                             CreditType, IssueCredit, NameType, RelationType,
                             StoryCredit)
from apps.gcd.models.creator import NAME_TYPES
from apps.indexer.models import Indexer
from apps.oi import states, views
from apps.oi.forms.creator import CreatorNameDetailRevisionForm
from apps.oi.models import (Changeset, CreatorNameDetailRevision,
                            CreatorRelationRevision,
                            CreatorRevision, CTYPES, IssueCreditRevision,
                            StoryCreditRevision,
                            _get_revision_lock)
from apps.oi.templatetags.editing import is_locked
from apps.oi.tests.test_add_official_name import rendered_form
from apps.stddata.models import Date, Script

NODE = shutil.which('node')


def _script():
    """Return the script that names are in by default."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    return script


def _open_changes():
    """Say whether any change is still waiting, besides the approved ones."""
    return Changeset.objects.exclude(state=states.APPROVED).exists()


def _approved_change(indexer):
    """Return a changeset for revisions that are already approved."""
    return Changeset.objects.create(indexer=indexer, state=states.APPROVED,
                                    change_type=CTYPES['creator'])


def _commit_name(changeset, creator_revision, **values):
    """Add a name to the creator of the revision through an approved one."""
    revision = CreatorNameDetailRevision.objects.create(
      changeset=changeset, creator_revision=creator_revision,
      in_script=_script(), sort_name=values['name'], **values)
    revision.commit_to_display()
    return revision.creator_name_detail


def _creator(name, indexer):
    """Create a creator with its official name through approved revisions."""
    changeset = _approved_change(indexer)
    revision = CreatorRevision.objects.create(
      changeset=changeset, gcd_official_name=name,
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetailRevision.objects.create(
      changeset=changeset, creator_revision=revision, name=name,
      sort_name=name, is_official_name=True, in_script=_script())
    revision.commit_to_display()
    changeset.creatornamedetailrevisions.get().commit_to_display()
    return revision.creator


def _other_name(creator, name='J. Smith', type_id=None):
    """Add a name that is not the official one to the creator."""
    name_type = None
    if type_id:
        name_type, _ = NameType.objects.get_or_create(
          id=type_id, defaults={'type': 'type %d' % type_id})
    creator_revision = creator.revisions.latest('id')
    return _commit_name(_approved_change(creator_revision.changeset.indexer),
                        creator_revision, name=name, type=name_type)


def _editor(username, country):
    """Create a user who may reserve and approve."""
    user = User.objects.create_user(username, password=username)
    Indexer.objects.create(user=user, country=country)
    user.user_permissions.add(*Permission.objects.filter(
      codename__in=['can_reserve', 'can_approve'],
      content_type__app_label='indexer'))
    return user


def _url(name):
    """Return the address of the page that moves the name."""
    return reverse('move_creator_name', kwargs={'creator_name_id': name.id})


def _credit_type():
    """Return the credit type used by the credits of these tests."""
    return CreditType.objects.get_or_create(
      name='script', defaults={'sort_code': 1})[0]


def _relation(from_creator, to_creator, name):
    """Create a relation between two creators that uses the name."""
    relation = CreatorRelation.objects.create(
      from_creator=from_creator, to_creator=to_creator,
      relation_type=RelationType.objects.create(type='alias',
                                                reverse_type='alias of'))
    relation.creator_name.add(name)
    return relation


def _approve(client, changeset, country):
    """Assign the changeset to a second editor, who approves it."""
    client.force_login(_editor('approver', country))
    for action in ('assign', 'approve'):
        response = client.post(
          reverse('process', kwargs={'id': changeset.id}),
          {action: action.title(), 'comments': ''})
        assert response.status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED


@pytest.fixture
def creators(any_indexer):
    """The creator who has the name, and the one who should have it."""
    return (_creator('Wrong Creator', any_indexer),
            _creator('Right Creator', any_indexer))


@pytest.fixture
def editor(client, any_country):
    """Log in an editor."""
    user = _editor('mover', any_country)
    client.force_login(user)
    return user


def _submit_move(client, name, new_creator, comments=''):
    """Move the name and return the changeset now in the queue."""
    response = client.post(_url(name), {'creator': new_creator.id,
                                        'comments': comments})
    # The form is in a modal: htmx takes the browser to the queue.
    assert response.status_code == 200
    assert response['HX-Redirect'] == reverse('editing')
    return Changeset.objects.get(
      creatornamedetailrevisions__creator_name_detail=name,
      state=states.PENDING)


@pytest.mark.django_db
def test_the_name_and_its_credits_move_on_approval(
        client, creators, editor, any_added_story, any_country):
    """The name and its credits reach the new creator only on approval."""
    wrong, right = creators
    name = _other_name(wrong)
    credit = StoryCredit.objects.create(
      story=any_added_story, creator=name, credit_type=_credit_type())

    changeset = _submit_move(client, name, right)

    assert changeset.change_type == CTYPES['creator']
    # No points, as saved by the move and as a count of them gives.
    assert changeset.imps == 0
    changeset.calculate_imps()
    assert changeset.imps == 0
    comment = changeset.comments.latest('created').text
    assert comment == ('"J. Smith" moves from Wrong Creator to Right Creator,'
                       ' 1 credit(s) follow the name.')
    name.refresh_from_db()
    assert name.creator == wrong

    _approve(client, changeset, any_country)

    name.refresh_from_db()
    credit.refresh_from_db()
    assert name.creator == right
    assert credit.creator.creator == right
    assert name in right.active_names()
    assert name not in wrong.active_names()
    assert wrong.official_creator_detail.name == 'Wrong Creator'
    assert right.official_creator_detail.name == 'Right Creator'


@pytest.mark.django_db
def test_a_move_can_be_undone_with_the_same_steps(client, creators, editor,
                                                  any_country):
    """A second move in the opposite direction brings the name back."""
    wrong, right = creators
    name = _other_name(wrong)
    _approve(client, _submit_move(client, name, right), any_country)

    client.force_login(editor)
    changeset = _submit_move(client, name, wrong)
    client.force_login(User.objects.get(username='approver'))
    for action in ('assign', 'approve'):
        client.post(reverse('process', kwargs={'id': changeset.id}),
                    {action: action.title(), 'comments': ''})

    name.refresh_from_db()
    assert name.creator == wrong


@pytest.mark.django_db
def test_the_compare_page_shows_the_move(client, creators, editor):
    """The approver sees a row with both creators on the compare page."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)
    right.disambiguation = 'inker'
    right.save()

    html = client.get(reverse('compare',
                              kwargs={'id': changeset.id})).content.decode()

    row = re.search(r'>\s*Creator\s*</td>(.*?)</tr>', html, re.S).group(1)
    assert 'Wrong Creator' in row
    assert 'Right Creator [inker]' in row
    assert right.get_absolute_url() in row
    assert 'moves from Wrong Creator to Right Creator' in html


@pytest.mark.django_db
def test_the_comment_of_the_editor_is_kept(client, creators, editor):
    """The comment of the form is added to the automatic note."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right,
                             'See the signature.')

    assert changeset.comments.latest('created').text.endswith(
      '\nSee the signature.')


@pytest.mark.django_db
def test_the_note_tells_namesakes_apart(client, creators, editor):
    """The automatic note gives the disambiguation of both creators."""
    wrong, right = creators
    for creator, disambiguation in ((wrong, 'inker'), (right, 'penciller')):
        creator.disambiguation = disambiguation
        creator.save()

    changeset = _submit_move(client, _other_name(wrong), right)

    assert ('from Wrong Creator [inker] to Right Creator [penciller],'
            in changeset.comments.latest('created').text)


@pytest.mark.django_db
def test_an_ordinary_edit_of_a_name_is_not_a_move(client, creators, editor):
    """A name edited together with its creator shows no creator change."""
    wrong, _ = creators
    name = _other_name(wrong)
    changeset = Changeset.objects.create(indexer=editor, state=states.OPEN,
                                         change_type=CTYPES['creator'])
    CreatorRevision.clone(wrong, changeset)._create_dependent_revisions()
    revision = changeset.creatornamedetailrevisions.get(
      creator_name_detail=name)
    revision.compare_changes()

    assert 'creator' not in revision.field_list()
    assert revision.is_changed is False
    assert not CreatorNameDetailRevisionForm(
      instance=revision).fields['is_official_name'].disabled


@pytest.mark.django_db
def test_a_later_edit_of_the_new_creator_shows_no_move(client, creators,
                                                       editor, any_country):
    """Once moved, the name is an ordinary name of the new creator."""
    wrong, right = creators
    name = _other_name(wrong)
    _approve(client, _submit_move(client, name, right), any_country)
    changeset = Changeset.objects.create(indexer=editor, state=states.OPEN,
                                         change_type=CTYPES['creator'])
    CreatorRevision.clone(right, changeset)._create_dependent_revisions()
    revision = changeset.creatornamedetailrevisions.get(
      creator_name_detail=name)
    revision.compare_changes()

    assert 'creator' not in revision.field_list()
    assert revision.is_changed is False


@pytest.mark.django_db
def test_a_retracted_move_cannot_make_the_name_official(client, creators,
                                                        editor):
    """The form of a move in progress ignores the official flag and type."""
    wrong, right = creators
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    revision = changeset.creatornamedetailrevisions.get(
      creator_name_detail=name)

    form = CreatorNameDetailRevisionForm(
      {'name': name.name, 'sort_name': name.sort_name,
       'is_official_name': 'on', 'in_script': _script().id},
      instance=revision)

    assert form.is_valid(), form.errors
    assert form.cleaned_data['is_official_name'] is False
    assert form.fields['type'].disabled


@pytest.mark.django_db
def test_approval_keeps_a_change_of_the_new_creator_made_meanwhile(
        client, creators, editor, any_country):
    """Marking the new creator as changed writes no older values of it."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)
    post_save_object = CreatorNameDetailRevision._post_save_object

    def change_meanwhile(revision, changes):
        """Another approval changes the new creator after it was read."""
        if revision.creator_id == right.id:
            Creator.objects.filter(id=right.id).update(
              notes='Changed meanwhile')
        post_save_object(revision, changes)

    with patch.object(CreatorNameDetailRevision, '_post_save_object',
                      change_meanwhile):
        _approve(client, changeset, any_country)

    right.refresh_from_db()
    assert right.notes == 'Changed meanwhile'


@pytest.mark.django_db
def test_a_signature_that_came_while_the_move_waited_stops_it(
        client, creators, editor, any_added_story, any_country):
    """The approval checks the name again: a signed credit came since."""
    wrong, right = creators
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    StoryCredit.objects.create(
      story=any_added_story, creator=name, credit_type=_credit_type(),
      signature=CreatorSignature.objects.create(creator=wrong, name='Scrawl'))

    client.force_login(_editor('approver', any_country))
    url = reverse('process', kwargs={'id': changeset.id})
    client.post(url, {'assign': 'Assign', 'comments': ''})
    response = client.post(url, {'approve': 'Approve', 'comments': ''})

    assert 'can no longer be moved' in response.content.decode()
    name.refresh_from_db()
    assert name.creator == wrong
    changeset.refresh_from_db()
    assert changeset.state == states.REVIEWING


@pytest.mark.django_db
@pytest.mark.parametrize('approved', [True, False])
def test_a_relation_that_came_while_the_move_waited_stops_it(
        client, creators, editor, any_indexer, any_country, approved):
    """The approval looks for a relation too, approved or in the queue."""
    wrong, right = creators
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    if approved:
        _relation(wrong, right, name)
    else:
        _pending_relation(any_indexer, wrong, right, name, states.PENDING)

    client.force_login(_editor('approver', any_country))
    url = reverse('process', kwargs={'id': changeset.id})
    client.post(url, {'assign': 'Assign', 'comments': ''})
    response = client.post(url, {'approve': 'Approve', 'comments': ''})

    assert 'can no longer be moved' in response.content.decode()
    name.refresh_from_db()
    assert name.creator == wrong


def _pending_edit_that_adds(creator, name, indexer):
    """Put in the queue an edit of the creator that adds the name.

    As the edit form saves an added name, its revision has the revision
    of the creator, and no creator until the approval. The change holds
    the lock of the creator.
    """
    changeset = Changeset.objects.create(indexer=indexer,
                                         state=states.PENDING,
                                         change_type=CTYPES['creator'])
    assert _get_revision_lock(creator, changeset=changeset)
    creator_revision = CreatorRevision.objects.create(
      changeset=changeset, creator=creator,
      gcd_official_name=creator.gcd_official_name,
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    return CreatorNameDetailRevision.objects.create(
      changeset=changeset, creator_revision=creator_revision, name=name,
      sort_name=name, in_script=_script())


def _ask(client, action, creator):
    """Ask to reserve or to delete the creator, and return the last page."""
    return client.post(reverse('%s_revision' % action,
                               kwargs={'model_name': 'creator',
                                       'id': creator.id}),
                       {'comments': 'Test'}, follow=True)


@pytest.mark.django_db
@pytest.mark.parametrize('side', [0, 1])
def test_both_creators_are_reserved_while_the_move_waits(
        client, creators, editor, any_country, side):
    """Nobody can edit either creator before the move is approved."""
    changeset = _submit_move(client, _other_name(creators[0]), creators[1])
    client.force_login(_editor('mover2', any_country))

    response = _ask(client, 'reserve', creators[side])

    assert 'as it is reserved' in response.content.decode()
    assert is_locked(creators[side]).changeset == changeset
    assert Changeset.objects.exclude(state=states.APPROVED).get() == changeset


@pytest.mark.django_db
@pytest.mark.parametrize('side, reason', [
  ('to', 'This creator is reserved by another change.'),
  ('from', 'Right Creator is reserved by another change.')])
def test_the_new_creator_has_no_second_move_while_the_first_waits(
        client, creators, editor, any_indexer, any_country, side, reason):
    """No other name goes to the new creator, or leaves it, meanwhile."""
    wrong, right = creators
    third = _creator('Third Creator', any_indexer)
    source, target = (third, right) if side == 'to' else (right, third)
    second = _other_name(source, 'J. Harlan')
    changeset = _submit_move(client, _other_name(wrong), right)
    client.force_login(_editor('mover2', any_country))

    response = client.post(_url(second), {'creator': target.id})

    assert reason in response.content.decode()
    assert Changeset.objects.exclude(state=states.APPROVED).get() == changeset
    assert not is_locked(third)


@pytest.mark.django_db
def test_the_new_creator_is_free_after_the_approval(client, creators, editor,
                                                    any_country):
    """The approval frees the lock of the new creator too."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)
    assert is_locked(right)

    _approve(client, changeset, any_country)

    assert not is_locked(right)
    assert not is_locked(wrong)
    _open_edit(client, right)


@pytest.mark.django_db
def test_a_name_given_to_the_new_creator_before_its_lock_is_refused(
        client, creators, editor):
    """The names are compared again once the new creator is reserved.

    An approval gives the new creator the same name after the form was
    checked, before the move reserves that creator.
    """
    wrong, right = creators
    name = _other_name(wrong)
    lock_current = views._lock_current

    def approval_before_the_lock(creator, *args):
        """The new creator gets the name, then its lock is asked for."""
        if creator == right:
            _other_name(right, name.name)
        return lock_current(creator, *args)

    with patch.object(views, '_lock_current', approval_before_the_lock):
        response = client.post(_url(name), {'creator': right.id})

    assert 'already has this name' in response.content.decode()
    assert not _open_changes()
    assert not is_locked(right)
    assert not is_locked(wrong)


@pytest.mark.django_db
def test_an_edit_of_another_creator_that_adds_the_name_stops_no_move(
        client, creators, editor, any_indexer, any_country):
    """An edit of a third creator in the queue adds the same name.

    The name is not on its way to the new creator, so the form takes the
    move and the approval moves the name.
    """
    wrong, right = creators
    name = _other_name(wrong)
    third = _creator('Third Creator', any_indexer)
    _pending_edit_that_adds(third, name.name, any_indexer)

    changeset = _submit_move(client, name, right)
    _approve(client, changeset, any_country)

    name.refresh_from_db()
    assert name.creator == right


def _retract(client, changeset):
    """Take the change of the editor back from the queue."""
    client.post(reverse('process', kwargs={'id': changeset.id}),
                {'retract': 'Retract', 'comments': ''})
    changeset.refresh_from_db()
    assert changeset.state == states.OPEN


def _open_edit(client, creator):
    """Reserve the creator for an edit and return the open changeset."""
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'creator', 'id': creator.id}))
    return Changeset.objects.get(state=states.OPEN,
                                 change_type=CTYPES['creator'],
                                 creatorrevisions__creator=creator)


def _row(data, name):
    """Return the start of the fields of the row of the edit with name."""
    return next(field for field, value in data.items()
                if field.endswith('-name') and value == name)[:-len('name')]


def _submit_name(client, edit, present, typed):
    """Submit the edit with a name typed over the present one of a row.

    The empty row has '' as its present name. Return the answer.
    """
    data = rendered_form(client.get(reverse('edit', kwargs={'id': edit.id})))
    row = _row(data, present)
    data[row + 'name'] = data[row + 'sort_name'] = typed
    data['submit'] = 'Submit'
    return client.post(reverse('process', kwargs={'id': edit.id}), data)


@pytest.mark.django_db
@pytest.mark.parametrize('typed', ['J. Smyth', 'J. Sm' + chr(0xfd) + 'th'])
def test_a_retracted_move_renamed_to_a_name_of_the_new_creator_stops_it(
        client, creators, editor, typed):
    """The edit page compares the final name with the new creator's names.

    Accents and umlauts do not count, as for a name twice in one edit.
    """
    wrong, right = creators
    _other_name(right, 'J. Smyth')
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    _retract(client, changeset)

    response = _submit_name(client, changeset, name.name, typed)

    assert ('Name %s is entered twice' % typed) in response.content.decode()
    changeset.refresh_from_db()
    assert changeset.state == states.OPEN
    assert changeset.creatornamedetailrevisions.get(
      creator_name_detail=name).name == 'J. Smith'


@pytest.mark.django_db
def test_a_retracted_move_that_is_renamed_gets_the_points_of_the_rename(
        client, creators, editor):
    """The move gives no points; a rename gives those that it always gives."""
    wrong, right = creators
    _other_name(right, 'J. Jones')
    move = _submit_move(client, _other_name(wrong), right)
    assert move.imps == 0
    _retract(client, move)
    _submit_name(client, move, 'J. Smith', 'J. Smythe')
    move.refresh_from_db()
    points = move.imps
    assert move.state == states.PENDING
    move.retract()
    move.discard(editor)

    edit = _open_edit(client, right)
    _submit_name(client, edit, 'J. Jones', 'J. Johns')
    edit.refresh_from_db()

    assert edit.state == states.PENDING
    assert points == edit.imps > 0


@pytest.mark.django_db
def test_a_retracted_move_can_be_renamed_to_a_free_name(
        client, creators, editor, any_country):
    """A name that the new creator does not have moves under that name."""
    wrong, right = creators
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    _retract(client, changeset)
    assert is_locked(right)

    response = _submit_name(client, changeset, name.name, 'J. Harlow')

    assert response.status_code == 302
    _approve(client, changeset, any_country)
    name.refresh_from_db()
    assert (name.creator, name.name) == (right, 'J. Harlow')


@pytest.mark.django_db
def test_the_old_creator_can_get_the_name_that_leaves(
        client, creators, editor, any_country):
    """A retracted move adds a row with the name that moves.

    The old creator does not keep the name that leaves, so the new row
    does not give it the name twice.
    """
    wrong, right = creators
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    _retract(client, changeset)

    response = _submit_name(client, changeset, '', name.name)

    assert response.status_code == 302
    _approve(client, changeset, any_country)
    for creator in creators:
        assert creator.active_names().filter(name=name.name).count() == 1
    name.refresh_from_db()
    assert name.creator == right


@pytest.mark.django_db
@pytest.mark.parametrize('tied', [False, True])
def test_a_retracted_move_can_remove_the_name(client, creators, editor,
                                              any_country, tied):
    """A removed name moves nowhere, so its approval asks for no move.

    It passes too when a relation got the name while the move waited, and
    it frees both creators.
    """
    wrong, right = creators
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    _retract(client, changeset)
    data = rendered_form(client.get(reverse('edit',
                                            kwargs={'id': changeset.id})))
    data[_row(data, name.name) + 'DELETE'] = 'on'
    data['submit'] = 'Submit'
    client.post(reverse('process', kwargs={'id': changeset.id}), data)
    if tied:
        _relation(wrong, right, name)
    assert is_locked(right)

    _approve(client, changeset, any_country)

    name.refresh_from_db()
    assert name.deleted
    assert not is_locked(right)
    assert not is_locked(wrong)


@pytest.mark.django_db
def test_the_preview_of_a_move_leaves_out_the_name(client, creators, editor):
    """The preview of the old creator is the page after the approval.

    The name that leaves is not on it, a name added in the same change is.
    """
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)
    _retract(client, changeset)
    _submit_name(client, changeset, '', 'J. Harlan')
    revision = changeset.creatorrevisions.get()

    html = client.get(reverse('preview_revision', kwargs={
      'model_name': 'creator', 'id': revision.id})).content.decode()

    assert 'J. Harlan' in html
    assert 'J. Smith' not in html


@pytest.mark.django_db
@pytest.mark.parametrize('present', ['J. Harlan', ''])
def test_the_name_that_an_edit_removed_is_free_in_the_same_edit(
        client, creators, editor, any_country, present):
    """A retracted edit removed an alias: another row can take its name.

    The row is another alias, or the empty one. The page of the edit no
    longer has the row of the removed alias, which the creator keeps until
    the approval. After it the creator has the name once.
    """
    right = creators[1]
    removed = _other_name(right)
    _other_name(right, 'J. Harlan')
    edit = _open_edit(client, right)
    data = rendered_form(client.get(reverse('edit', kwargs={'id': edit.id})))
    data[_row(data, removed.name) + 'DELETE'] = 'on'
    data['submit'] = 'Submit'
    client.post(reverse('process', kwargs={'id': edit.id}), data)
    _retract(client, edit)
    assert edit.creatornamedetailrevisions.get(
      creator_name_detail=removed).deleted

    response = _submit_name(client, edit, present, removed.name)

    assert response.status_code == 302
    edit.refresh_from_db()
    assert edit.state == states.PENDING
    _approve(client, edit, any_country)
    assert right.active_names().filter(name=removed.name).count() == 1


@pytest.mark.django_db
def test_an_edit_keeps_two_names_alike_that_the_creator_had(
        client, creators, editor):
    """Names twice on one creator from before do not stop another edit."""
    right = creators[1]
    twins = [_other_name(right), _other_name(right)]
    alias = _other_name(right, 'J. Harlan')
    edit = _open_edit(client, right)

    response = _submit_name(client, edit, alias.name, 'J. Harlow')

    assert response.status_code == 302
    edit.refresh_from_db()
    assert edit.state == states.PENDING
    assert edit.creatornamedetailrevisions.filter(
      creator_name_detail__in=twins, name='J. Smith').count() == 2


@pytest.mark.django_db
def test_a_name_deleted_before_the_edit_is_free(client, creators, editor):
    """A deleted name of the creator is not one that a move brought."""
    right = creators[1]
    deleted = _other_name(right)
    deleted.delete()
    edit = _open_edit(client, right)

    response = _submit_name(client, edit, '', deleted.name)

    assert response.status_code == 302
    edit.refresh_from_db()
    assert edit.state == states.PENDING


@pytest.mark.django_db
def test_a_new_name_is_compared_with_the_other_rows(client, creators, editor):
    """The empty row, and a name added before a retract, take no twin."""
    right = creators[1]
    alias = _other_name(right, 'A. Harlan')
    edit = _open_edit(client, right)
    refusal = 'Name A. Harlan is entered twice'

    response = _submit_name(client, edit, '', alias.name)
    assert refusal in response.content.decode()

    response = _submit_name(client, edit, '', 'J. Smith')
    assert response.status_code == 302
    _retract(client, edit)
    response = _submit_name(client, edit, 'J. Smith', alias.name)
    assert refusal in response.content.decode()


@pytest.mark.django_db
def test_approval_marks_the_new_creator_as_changed(client, creators, editor,
                                                   any_country):
    """The search entry of the new creator is rebuilt from its names."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)
    Creator.objects.filter(id=right.id).update(modified='2000-01-01 00:00:00')

    _approve(client, changeset, any_country)

    right.refresh_from_db()
    assert right.modified.year > 2000


def _history(client, creator):
    """Return the html of the change history of the creator."""
    response = client.get(reverse('change_history',
                                  kwargs={'model_name': 'creator',
                                          'id': creator.id}))
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.django_db
def test_a_removed_name_leaves_the_new_creator_unchanged(
        client, creators, editor, any_country):
    """A move whose name was removed gives the new creator nothing."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)
    _retract(client, changeset)
    data = rendered_form(client.get(reverse('edit',
                                            kwargs={'id': changeset.id})))
    data[_row(data, 'J. Smith') + 'DELETE'] = 'on'
    data['submit'] = 'Submit'
    client.post(reverse('process', kwargs={'id': changeset.id}), data)
    right.refresh_from_db()
    modified = right.modified

    _approve(client, changeset, any_country)

    right.refresh_from_db()
    assert right.modified == modified


@pytest.mark.django_db
def test_a_removed_name_is_not_compared_with_the_new_creator(
        client, creators, editor):
    """The editor may type a name that is taken, and then remove the row."""
    wrong, right = creators
    _other_name(right, 'J. Smyth')
    changeset = _submit_move(client, _other_name(wrong), right)
    _retract(client, changeset)
    data = rendered_form(client.get(reverse('edit',
                                            kwargs={'id': changeset.id})))
    row = _row(data, 'J. Smith')
    data[row + 'name'] = 'J. Smyth'
    data[row + 'DELETE'] = 'on'
    data['submit'] = 'Submit'

    client.post(reverse('process', kwargs={'id': changeset.id}), data)

    changeset.refresh_from_db()
    assert changeset.state == states.PENDING


@pytest.mark.django_db
def test_a_name_that_the_new_creator_lost_is_free(client, creators, editor):
    """A deleted name of the new creator does not refuse the move."""
    wrong, right = creators
    _other_name(right).delete()

    _submit_move(client, _other_name(wrong), right)


@pytest.mark.django_db
def test_the_preview_has_no_move_link(client, creators, editor, any_country):
    """The preview shows a change, also when the creator is free again."""
    wrong, right = creators
    _other_name(wrong, 'J. Harlan')
    changeset = _submit_move(client, _other_name(wrong), right)
    _approve(client, changeset, any_country)
    revision = changeset.creatorrevisions.get()

    html = client.get(reverse('preview_revision', kwargs={
      'model_name': 'creator', 'id': revision.id})).content.decode()

    assert 'J. Harlan' in html
    assert 'Move to another creator' not in html
    # nor the scripts and the place of the window
    assert 'htmx-config' not in html
    assert 'move-name-window' not in html


@pytest.mark.django_db
def test_the_history_of_the_old_creator_lists_the_move(client, creators,
                                                       editor, any_country):
    """The approved move is in the history of the creator that had the name."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)
    _approve(client, changeset, any_country)

    assert _history(client, wrong).count(
      reverse('compare', kwargs={'id': changeset.id})) == 1


@pytest.mark.django_db
def test_the_history_of_the_new_creator_lists_the_move(client, creators,
                                                       editor, any_country):
    """The new creator got a name: its history has the move, once."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)
    _approve(client, changeset, any_country)

    html = _history(client, right)

    assert html.count(reverse('compare', kwargs={'id': changeset.id})) == 1
    assert 'Creator Names' in html


@pytest.mark.django_db
def test_the_history_lists_an_edit_of_the_creator_once(client, creators,
                                                       editor, any_country):
    """An edit has a revision of the creator and of each of its names."""
    right = creators[1]
    alias = _other_name(right)
    edit = _open_edit(client, right)
    _submit_name(client, edit, alias.name, 'J. Harlan')
    _approve(client, edit, any_country)

    html = _history(client, right)

    assert html.count(reverse('compare', kwargs={'id': edit.id})) == 1


@pytest.mark.django_db
def test_the_history_of_the_new_creator_leaves_out_a_waiting_move(
        client, creators, editor):
    """The history lists what was approved, not what is in the queue."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)

    assert reverse('compare', kwargs={'id': changeset.id}) \
        not in _history(client, right)


@pytest.mark.django_db
def test_the_history_has_the_newest_change_first(client, creators, editor,
                                                 any_country):
    """A move and a later edit of the creator are in the order of time."""
    wrong, right = creators
    alias = _other_name(right, 'R. Creator')
    move = _submit_move(client, _other_name(wrong), right)
    _approve(client, move, any_country)
    client.force_login(editor)
    edit = _open_edit(client, right)
    _submit_name(client, edit, alias.name, 'J. Harlan')
    client.force_login(User.objects.get(username='approver'))
    for action in ('assign', 'approve'):
        client.post(reverse('process', kwargs={'id': edit.id}),
                    {action: action.title(), 'comments': ''})

    html = _history(client, right)

    assert html.index(reverse('compare', kwargs={'id': edit.id})) < \
        html.index(reverse('compare', kwargs={'id': move.id}))


@pytest.mark.django_db
def test_the_history_leaves_out_a_move_that_removed_the_name(
        client, creators, editor, any_country):
    """The new creator never got a name that the change removed."""
    wrong, right = creators
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    revision = changeset.creatornamedetailrevisions.get(
      creator_name_detail=name)
    revision.deleted = True
    revision.save()
    _approve(client, changeset, any_country)

    link = reverse('compare', kwargs={'id': changeset.id})
    assert link in _history(client, wrong)
    assert link not in _history(client, right)


@pytest.mark.django_db
def test_the_list_of_creators_tells_namesakes_apart(client, creators, editor):
    """The disambiguation is part of the label in the autocomplete."""
    _, right = creators
    right.disambiguation = 'inker'
    right.save()

    results = client.get(reverse('creator_autocomplete'),
                         {'q': 'Right'}).json()['results']

    assert [result['text'] for result in results] == ['Right Creator [inker]']


@pytest.mark.django_db
def test_the_list_of_creators_leaves_out_the_present_one(client, creators,
                                                         editor):
    """The form sends the creator who has the name; the list omits it."""
    wrong, right = creators
    name = _other_name(wrong)

    html = client.get(_url(name)).content.decode()
    results = client.get(reverse('creator_autocomplete'), {
      'q': 'Creator',
      'forward': json.dumps({'exclude_creator': str(wrong.id)})},
    ).json()['results']

    assert ('{"type": "const", "val": %d, "dst": "exclude_creator"}'
            % wrong.id) in html
    assert [result['id'] for result in results] == [str(right.id)]


@pytest.mark.django_db
def test_the_page_counts_story_and_issue_credits(client, creators, editor,
                                                 any_added_story):
    """Credits of sequences and of issues both follow the name."""
    name = _other_name(creators[0])
    StoryCredit.objects.create(story=any_added_story, creator=name,
                               credit_type=_credit_type())
    IssueCredit.objects.create(issue=any_added_story.issue, creator=name,
                               credit_type=_credit_type())

    html = client.get(_url(name)).content.decode()

    assert '2 credits using this name' in html


@pytest.mark.django_db
def test_the_count_of_credits_is_found_by_the_name(client, creators, editor,
                                                   any_added_story):
    """
    A deleted credit is not counted, and the database finds the credits by
    the name alone. With "deleted" in the condition, MySQL reads the index
    of all the credits that are not deleted: seconds instead of hundredths.
    """
    name = _other_name(creators[0])
    for deleted in (False, True):
        StoryCredit.objects.create(story=any_added_story, creator=name,
                                   credit_type=_credit_type(),
                                   deleted=deleted)

    with CaptureQueriesContext(connection) as queries:
        html = client.get(_url(name)).content.decode()

    assert '1 credit using this name' in html
    counts = [query['sql'] for query in queries.captured_queries
              if 'COUNT(' in query['sql'] and '_credit' in query['sql']]
    assert len(counts) == 2
    for sql in counts:
        assert 'deleted' not in sql.split('WHERE')[1]


@pytest.mark.django_db
def test_an_edit_finds_the_credits_by_the_name(client, creators, editor,
                                               any_added_story):
    """
    The edit page of a creator and its submission ask for the credits of a
    name as the window does: by the name alone, one time for each table.
    """
    name = _other_name(creators[0])
    StoryCredit.objects.create(story=any_added_story, creator=name,
                               credit_type=_credit_type(), is_credited=True)
    edit = _open_edit(client, creators[0])
    tables = ['FROM `%s` WHERE' % model._meta.db_table
              for model in (StoryCredit, IssueCredit)]

    def asked(call):
        """Return the queries of the call on the credits of the name."""
        with CaptureQueriesContext(connection) as queries:
            call()
        return [query['sql'] for query in queries
                if any(table in query['sql'] for table in tables)
                and '`creator_id` = %d' % name.id in query['sql']]

    address = reverse('edit', kwargs={'id': edit.id})
    data = rendered_form(client.get(address))
    row = _row(data, '')
    data[row + 'name'] = data[row + 'sort_name'] = 'New Name'
    data['submit'] = 'Submit'
    page = asked(lambda: client.get(address))
    submission = asked(lambda: client.post(
      reverse('process', kwargs={'id': edit.id}), data))

    edit.refresh_from_db()
    assert edit.state == states.PENDING
    for queries in (page, submission):
        assert len(queries) == 2
        for sql in queries:
            assert 'deleted' not in sql.split('WHERE')[1]


@pytest.mark.django_db
@pytest.mark.parametrize('model, values, kept, fixed', [
  (None, {}, False, False),
  (StoryCredit, {'deleted': True, 'is_credited': True}, False, False),
  (IssueCredit, {'deleted': True}, False, False),
  (StoryCredit, {}, True, False),
  (StoryCredit, {'is_credited': True, 'credited_as': 'J.'}, True, False),
  (StoryCredit, {'is_credited': True}, True, True),
  (IssueCredit, {'is_credited': True}, True, False),
])
def test_the_credits_of_a_name_decide_what_an_edit_may_change(
        client, creators, editor, any_added_story, model, values, kept,
        fixed):
    """
    An edit cannot remove a name that a credit uses, and cannot change the
    text of one that a story credit shows as it is. Deleted credits do not
    count.
    """
    name = _other_name(creators[0])
    if model:
        on = {'story': any_added_story} if model is StoryCredit else \
          {'issue': any_added_story.issue}
        model.objects.create(creator=name, credit_type=_credit_type(), **on,
                             **values)
    edit = _open_edit(client, creators[0])

    response = client.get(reverse('edit', kwargs={'id': edit.id}))
    html = response.content.decode()
    data = rendered_form(response)
    row = _row(data, name.name)
    field = re.search('<input[^>]*name="%sname"[^>]*>' % row, html).group()
    assert ('readonly' in field) == fixed
    assert ('cannot be changed, nor can the creator name be removed' in
            html) == fixed
    assert ('Creator names with existing credits cannot be removed.' in
            html) == (kept and not fixed)

    data[row + 'DELETE'] = 'on'
    # A change that is saved also when the name stays.
    new = _row(data, '')
    data[new + 'name'] = data[new + 'sort_name'] = 'New Name'
    data['submit'] = 'Submit'
    client.post(reverse('process', kwargs={'id': edit.id}), data)

    edit.refresh_from_db()
    assert edit.state == states.PENDING
    assert edit.creatornamedetailrevisions.get(
      creator_name_detail=name).deleted != kept


@pytest.mark.django_db
@pytest.mark.parametrize('reason', ['story', 'issue', 'official'])
def test_an_edit_keeps_a_name_that_the_queue_uses_or_the_official_one(
        client, creators, editor, any_added_story_rev, any_added_issue_rev,
        reason):
    """
    A removal that reaches the site does nothing when a credit in the queue
    uses the name, or when the name is the official one, also when the same
    edit makes another name official.
    """
    other = _other_name(creators[0])
    name = creators[0].official_creator_detail if reason == 'official' \
        else other
    if reason != 'official':
        revision, model = {
          'story': (any_added_story_rev, StoryCreditRevision),
          'issue': (any_added_issue_rev, IssueCreditRevision)}[reason]
        Changeset.objects.filter(id=revision.changeset_id).update(
          state=states.PENDING)
        model.objects.create(changeset=revision.changeset, creator=name,
                             credit_type=_credit_type(),
                             **{reason + '_revision': revision})
    edit = _open_edit(client, creators[0])
    data = rendered_form(client.get(reverse('edit',
                                            kwargs={'id': edit.id})))
    if reason == 'official':
        del data[_row(data, name.name) + 'is_official_name']
        data[_row(data, other.name) + 'is_official_name'] = 'on'
    data[_row(data, name.name) + 'DELETE'] = 'on'
    # A change that is saved also when the name stays.
    new = _row(data, '')
    data[new + 'name'] = data[new + 'sort_name'] = 'New Name'
    data['submit'] = 'Submit'
    client.post(reverse('process', kwargs={'id': edit.id}), data)

    edit.refresh_from_db()
    assert edit.state == states.PENDING
    assert not edit.creatornamedetailrevisions.get(
      creator_name_detail=name).deleted


@pytest.mark.django_db
def test_the_page_says_how_many_credits_follow(client, creators, editor):
    """The form page states the number of credits that follow the name."""
    name = _other_name(creators[0])

    response = client.get(_url(name))

    assert response.status_code == 200
    assert '0 credits using this name' in response.content.decode()


@pytest.mark.django_db
def test_the_page_says_credit_for_a_single_credit(client, creators, editor,
                                                  any_added_story):
    """One credit is named in the singular: "1 credit", not "1 credits"."""
    name = _other_name(creators[0])
    StoryCredit.objects.create(story=any_added_story, creator=name,
                               credit_type=_credit_type())

    html = client.get(_url(name)).content.decode()

    assert '1 credit using this name' in html
    assert '1 credits' not in html


@pytest.mark.django_db
def test_only_an_editor_can_move_a_name(client, creators, any_indexer):
    """An indexer without the approve permission is sent to the login."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    name = _other_name(creators[0])

    response = client.post(_url(name), {'creator': creators[1].id})

    assert response.status_code == 302
    assert 'login' in response['Location']
    assert not _open_changes()


@pytest.mark.django_db
def test_the_move_asks_for_the_permission_to_reserve(client, creators,
                                                     editor):
    """A move reserves two creators, so it asks what other changes ask."""
    wrong, right = creators
    name = _other_name(wrong)
    editor.user_permissions.remove(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))

    page = client.get(wrong.get_absolute_url()).content.decode()
    response = client.post(_url(name), {'creator': right.id})

    assert _url(name) not in page
    assert response.status_code == 302
    assert 'login' in response['Location']
    assert not _open_changes()
    assert not is_locked(wrong) and not is_locked(right)


@pytest.mark.django_db
def test_the_official_name_cannot_move(client, creators, editor):
    """The official name stays with its creator."""
    official = creators[0].official_creator_detail

    response = client.post(_url(official), {'creator': creators[1].id})

    assert 'cannot be moved' in response.content.decode()
    assert not _open_changes()


@pytest.mark.django_db
@pytest.mark.parametrize('type_name', ['house', 'studio', 'ghost', 'joint'])
def test_a_name_of_a_relation_type_cannot_move(client, creators, editor,
                                               type_name):
    """House, studio, ghost and joint names are refused."""
    name = _other_name(creators[0], type_id=NAME_TYPES[type_name])

    response = client.post(_url(name), {'creator': creators[1].id})

    assert 'cannot be moved' in response.content.decode()
    assert not _open_changes()


@pytest.mark.django_db
def test_a_name_used_by_a_relation_cannot_move(client, creators, editor):
    """A name attached to a creator relation is refused."""
    wrong, right = creators
    name = _other_name(wrong)
    _relation(wrong, right, name)

    response = client.post(_url(name), {'creator': right.id})

    assert 'cannot be moved' in response.content.decode()
    assert not _open_changes()


@pytest.mark.django_db
def test_a_deleted_relation_does_not_stop_a_move(client, creators, editor):
    """Only a relation still in place keeps the name where it is."""
    wrong, right = creators
    name = _other_name(wrong)
    relation = _relation(wrong, right, name)
    relation.deleted = True
    relation.save()

    assert client.get(_url(name)).status_code == 200
    assert _submit_move(client, name, right).state == states.PENDING


@pytest.mark.django_db
def test_a_name_with_a_signed_credit_cannot_move(client, creators, editor,
                                                 any_added_story):
    """The signature on a credit belongs to the present creator."""
    wrong, right = creators
    name = _other_name(wrong)
    StoryCredit.objects.create(
      story=any_added_story, creator=name, credit_type=_credit_type(),
      signature=CreatorSignature.objects.create(creator=wrong, name='Scrawl'))

    response = client.post(_url(name), {'creator': right.id})

    assert 'cannot be moved' in response.content.decode()
    assert not Changeset.objects.filter(indexer=editor).exists()


@pytest.mark.django_db
def test_a_name_with_a_pending_signed_credit_cannot_move(client, creators,
                                                         editor,
                                                         any_added_story_rev):
    """A signature waiting in the queue blocks the move as well."""
    wrong, right = creators
    name = _other_name(wrong)
    changeset = any_added_story_rev.changeset
    changeset.state = states.PENDING
    changeset.save()
    StoryCreditRevision.objects.create(
      changeset=changeset, story_revision=any_added_story_rev, creator=name,
      credit_type=_credit_type(),
      signature=CreatorSignature.objects.create(creator=wrong, name='Scrawl'))

    response = client.post(_url(name), {'creator': right.id})

    assert 'cannot be moved' in response.content.decode()
    assert not Changeset.objects.filter(indexer=editor).exists()


@pytest.mark.django_db
def test_a_name_with_a_signature_still_to_create_cannot_move(
  client, creators, editor, any_added_story_rev):
    """A signature that approval will create blocks the move as well."""
    wrong, right = creators
    name = _other_name(wrong)
    changeset = any_added_story_rev.changeset
    changeset.state = states.PENDING
    changeset.save()
    StoryCreditRevision.objects.create(
      changeset=changeset, story_revision=any_added_story_rev, creator=name,
      credit_type=_credit_type(), signed_as='Scrawl')

    response = client.post(_url(name), {'creator': right.id})

    assert 'cannot be moved' in response.content.decode()
    assert not Changeset.objects.filter(indexer=editor).exists()


def _pending_relation(indexer, from_creator, to_creator, name, state):
    """Create a relation revision that uses the name, in a given state."""
    relation = CreatorRelationRevision.objects.create(
      changeset=Changeset.objects.create(
        indexer=indexer, state=state, change_type=CTYPES['creator_relation']),
      from_creator=from_creator, to_creator=to_creator,
      relation_type=RelationType.objects.create(type='alias',
                                                reverse_type='alias of'))
    relation.creator_name.add(name)
    return relation


@pytest.mark.django_db
def test_a_name_used_by_a_pending_relation_cannot_move(client, creators,
                                                       editor, any_indexer):
    """A relation waiting in the queue blocks the move as well."""
    wrong, right = creators
    name = _other_name(wrong)
    _pending_relation(any_indexer, wrong, right, name, states.PENDING)

    response = client.post(_url(name), {'creator': right.id})

    assert 'cannot be moved' in response.content.decode()
    assert not Changeset.objects.filter(indexer=editor).exists()


@pytest.mark.django_db
def test_a_discarded_relation_does_not_stop_a_move(client, creators, editor,
                                                   any_indexer):
    """A relation change that was discarded no longer holds the name."""
    wrong, right = creators
    name = _other_name(wrong)
    _pending_relation(any_indexer, wrong, right, name, states.DISCARDED)

    assert client.get(_url(name)).status_code == 200
    assert _submit_move(client, name, right).state == states.PENDING


@pytest.mark.django_db
def test_the_refusal_page_escapes_the_name(client, creators, editor):
    """A name is shown as text on the page of the refusal."""
    name = _other_name(creators[0], '<b>House</b>', NAME_TYPES['house'])

    html = client.get(_url(name)).content.decode()

    assert '&lt;b&gt;House' in html
    assert '<b>House' not in html


@pytest.mark.django_db
def test_a_deleted_name_is_not_found(client, creators, editor):
    """The page of a deleted name does not exist."""
    name = _other_name(creators[0])
    name.deleted = True
    name.save()

    assert client.get(_url(name)).status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize('same_name', ['J. Smith', 'J. Sm' + chr(0xed) + 'th'])
def test_a_name_the_new_creator_already_has_is_refused(client, creators,
                                                       editor, same_name):
    """The new creator would have the same name twice."""
    wrong, right = creators
    name = _other_name(wrong)
    _other_name(right, same_name)

    response = client.post(_url(name), {'creator': right.id})

    assert 'already has this name' in response.content.decode()
    assert not _open_changes()


@pytest.mark.django_db
def test_a_name_already_on_its_way_to_the_new_creator_is_refused(
        client, creators, editor, any_indexer, any_country):
    """The first move reserves the new creator until its approval."""
    wrong, right = creators
    _submit_move(client, _other_name(wrong), right)
    name = _other_name(_creator('Third Creator', any_indexer))

    client.force_login(_editor('mover2', any_country))
    response = client.post(_url(name), {'creator': right.id})

    assert ('This creator is reserved by another change.'
            in response.content.decode())
    assert not is_locked(name.creator)
    assert Changeset.objects.filter(state=states.PENDING).count() == 1


@pytest.mark.django_db
def test_a_name_added_by_an_edit_in_the_queue_is_refused(
        client, creators, editor, any_indexer):
    """An edit in the queue, here one that adds the name, has the lock."""
    wrong, right = creators
    name = _other_name(wrong)
    _pending_edit_that_adds(right, name.name, any_indexer)

    response = client.post(_url(name), {'creator': right.id})

    assert ('This creator is reserved by another change.'
            in response.content.decode())
    assert not is_locked(name.creator)
    assert Changeset.objects.filter(state=states.PENDING).count() == 1


@pytest.mark.django_db
def test_a_new_creator_with_an_open_edit_is_refused(client, creators, editor,
                                                    any_country):
    """An edit that is still open has the lock of the new creator."""
    wrong, right = creators
    name = _other_name(wrong)
    client.force_login(_editor('mover2', any_country))
    edit = _open_edit(client, right)
    client.force_login(editor)

    response = client.post(_url(name), {'creator': right.id})

    html = response.content.decode()
    assert 'This creator is reserved by another change.' in html
    # The creator chosen before stays in the form, to choose again.
    assert _in_modal(html) and '>Right Creator</option>' in html
    assert Changeset.objects.exclude(state=states.APPROVED).get() == edit
    assert is_locked(right).changeset == edit
    assert not is_locked(wrong)


@pytest.mark.django_db
def test_a_name_reserved_on_its_own_stops_the_move(client, creators, editor,
                                                   any_indexer):
    """A failed reservation deletes its change and frees the creator."""
    wrong, right = creators
    name = _other_name(wrong)
    other = Changeset.objects.create(indexer=any_indexer, state=states.OPEN,
                                     change_type=CTYPES['creator'])
    assert _get_revision_lock(name, changeset=other)

    # The models that only the tests define have no table to delete from.
    with patch.object(Changeset, 'delete') as delete:
        response = client.post(_url(name), {'creator': right.id})

    assert ('Wrong Creator is reserved by another change.'
            in response.content.decode())
    assert not is_locked(wrong)
    assert not is_locked(right)
    delete.assert_called_once()


@pytest.mark.django_db
def test_an_editor_at_the_reservation_limit_is_refused(client, creators,
                                                       editor):
    """An editor who cannot reserve another change gets a message."""
    Indexer.objects.filter(user=editor).update(max_reservations=0)
    name = _other_name(creators[0])

    response = client.post(_url(name), {'creator': creators[1].id})

    html = response.content.decode()
    assert 'You have reached your limit of open changes.' in html
    assert 'is reserved' not in html
    assert not _open_changes()
    assert not is_locked(creators[1])


@pytest.mark.django_db
def test_a_name_cannot_move_to_its_own_creator(client, creators, editor):
    """The form refuses the creator that already has the name."""
    name = _other_name(creators[0])

    response = client.post(_url(name), {'creator': creators[0].id})

    assert 'already belongs to this creator' in response.content.decode()
    assert not _open_changes()


@pytest.mark.django_db
def test_a_name_cannot_move_to_a_deleted_creator(client, creators, editor):
    """A deleted creator is not a valid choice."""
    wrong, right = creators
    name = _other_name(wrong)
    right.deleted = True
    right.save()

    response = client.post(_url(name), {'creator': right.id})

    assert response.status_code == 200
    assert 'Select a valid choice' in response.content.decode()
    assert not _open_changes()


@pytest.mark.django_db
def test_a_name_cannot_move_to_a_creator_being_deleted(client, creators,
                                                       editor):
    """A creator with a pending deletion is reserved."""
    wrong, right = creators
    name = _other_name(wrong)
    _ask(client, 'delete', right)
    deletion = Changeset.objects.get(state=states.PENDING)

    response = client.post(_url(name), {'creator': right.id})

    assert ('This creator is reserved by another change.'
            in response.content.decode())
    assert Changeset.objects.exclude(state=states.APPROVED).get() == deletion
    assert not is_locked(wrong)


@pytest.mark.django_db
def test_a_creator_with_a_name_on_its_way_cannot_be_deleted(client, creators,
                                                            editor):
    """While a move waits, its lock stops the deletion of the new creator."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)

    response = _ask(client, 'delete', right)

    assert 'as it is reserved' in response.content.decode()
    assert Changeset.objects.exclude(state=states.APPROVED).get() == changeset


@pytest.mark.django_db
@pytest.mark.parametrize('method', ['get', 'post'])
def test_a_reserved_creator_is_refused(client, creators, editor, any_indexer,
                                       method):
    """A creator reserved by someone else stops the move at once.

    The window gives the reason and no form, already when it opens.
    """
    wrong, right = creators
    name = _other_name(wrong)
    other = Changeset.objects.create(indexer=any_indexer, state=states.OPEN,
                                     change_type=CTYPES['creator'])
    assert _get_revision_lock(wrong, changeset=other)

    response = getattr(client, method)(_url(name), {'creator': right.id})

    html = response.content.decode()
    assert 'Wrong Creator is reserved by another change.' in html
    assert _in_modal(html) and '<form' not in html
    assert not is_locked(right)
    name.refresh_from_db()
    assert name.creator == wrong


@pytest.mark.django_db
def test_the_page_of_a_reserved_creator_has_no_move_link(client, creators,
                                                         editor):
    """No link, and no scripts for it, while a change has the creator."""
    wrong = creators[0]
    name = _other_name(wrong)
    assert _url(name) in client.get(wrong.get_absolute_url()).content.decode()
    _open_edit(client, wrong)

    html = client.get(wrong.get_absolute_url()).content.decode()

    assert _url(name) not in html
    assert 'autocomplete_light' not in html


def _buttons(html):
    """Return the opening tags of the buttons in the html."""
    return re.findall(r'<button[^>]*>', html)


def _in_modal(html):
    """Say whether the html is the modal alone, without a page around it."""
    return ('<div id="modal"' in html and 'class="modal-content"' in html
            and '<body' not in html)


@pytest.mark.django_db
def test_cancel_closes_the_modal(client, creators, editor):
    """Cancel only closes the modal: nothing goes to the server."""
    name = _other_name(creators[0])

    html = client.get(_url(name)).content.decode()

    cancel = [tag for tag in _buttons(html) if 'type="button"' in tag]
    assert len(cancel) == 1
    assert '_="on click trigger closeModal"' in cancel[0]
    assert 'name="cancel"' not in html
    assert not _open_changes()


@pytest.mark.django_db
def test_the_creator_page_opens_the_move_in_a_modal(client, creators,
                                                    editor):
    """The link loads the form into the page, with what the form needs.

    The link has an href, so the keyboard reaches it.
    """
    name = _other_name(creators[0])

    html = client.get(creators[0].get_absolute_url()).content.decode()

    link = re.search(r'<a[^>]*hx-get="%s"[^>]*>' % re.escape(_url(name)),
                     html)
    assert link
    # Each click fills the same place, so there is one window at most. It
    # is outside the list of names, whose items have their own style.
    assert 'hx-target="#move-name-window"' in link.group(0)
    assert 'hx-swap="innerHTML"' in link.group(0)
    assert html.count('id="move-name-window"') == 1
    assert re.search(r'</ol>\s*<div id="move-name-window"></div>', html)
    # A link without an href cannot be reached with the keyboard. htmx
    # does not let the browser follow "#": it opens the modal.
    assert 'href="#"' in link.group(0)
    # htmx, jQuery and the autocomplete come with the page, as the
    # autocomplete starts on the load of the page.
    assert 'js/htmx.min.js' in html
    assert 'jquery' in html
    assert 'autocomplete_light' in html and 'select2' in html
    # htmx gives the new field no classes of the old one: select2 hides
    # the field by a class, so a field shown again would sit next to it.
    meta = re.search(r'<meta name="htmx-config"[^>]*>', html)
    assert meta
    assert '"attributesToSettle": []' in meta.group(0)


@pytest.mark.django_db
def test_the_move_link_opened_in_a_new_tab_gives_a_whole_page(
        client, creators, editor):
    """A new tab from the link opens a whole page, not the bare modal.

    The modal alone has no scripts: its creator list cannot open and its
    form cannot be sent.
    """
    name = _other_name(creators[0])
    page = creators[0].get_absolute_url()
    html = client.get(page).content.decode()
    link = re.search(r'<a[^>]*hx-get="%s"[^>]*>' % re.escape(_url(name)),
                     html)
    href = re.search(r'href="([^"]*)"', link.group(0)).group(1)

    opened = client.get(urljoin(page, href)).content.decode()

    assert '<html' in opened
    assert 'GCD :: Creator ::' in opened


@pytest.mark.django_db
def test_the_creator_page_loads_no_scripts_for_others(client, creators,
                                                      any_indexer):
    """A user who cannot move a name does not load the modal scripts."""
    client.force_login(any_indexer)

    response = client.get(creators[0].get_absolute_url())

    html = response.content.decode()
    assert 'autocomplete_light' not in html
    assert 'htmx-config' not in html
    assert 'move_name_media' not in response.context


@pytest.mark.django_db
def test_the_form_comes_as_a_modal(client, creators, editor):
    """The address answers with the modal, its form posted by htmx."""
    name = _other_name(creators[0])

    html = client.get(_url(name)).content.decode()

    assert _in_modal(html)
    form = re.search(r'<form[^>]*>', html).group(0)
    assert 'hx-post="%s"' % _url(name) in form
    assert 'name="csrfmiddlewaretoken"' in html
    # The script that opens and closes the modal comes with it.
    assert 'js/hyperscript.min.js"></script>' in html
    # The answer replaces the inside of the modal, which stays open.
    assert '<div id="move-creator-name" class="relative">' in html
    assert 'hx-target="#move-creator-name"' in form
    assert 'hx-select="#move-creator-name"' in form
    assert 'hx-swap="outerHTML"' in form
    # On a low screen the modal scrolls, and the list of the autocomplete
    # opens in the part that scrolls, so it stays at its field.
    assert re.search(r'<div id="modal" class="overflow-y-auto"', html)
    assert 'data-dropdown-parent="#move-creator-name"' in html
    # Only Submit and Cancel, of one width.
    buttons = _buttons(html)
    assert len(buttons) == 2
    assert len({re.search(r'class="([^"]*)"', tag).group(1)
                for tag in buttons}) == 1


@pytest.fixture
def german(settings, tmp_path):
    """The German message file holds test translations of some texts."""
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                        'Plural-Forms': 'nplurals=2; plural=(n != 1);'}
    for text, translated in (
          ('Submit Move For Approval', 'Umzug einreichen'),
          ('The name already belongs to this creator.', 'Schon hier.'),
          ('This creator already has this name.', 'Gibt es dort.'),
          ('The name "%(name)s" can no longer be moved to another creator: '
           'it stands for a relation between creators, or has credits with '
           'a signature of its creator. Please discard this change.',
           '%(name)s bleibt.'),
          ('New creator', 'Neue Person'),
          ('Cancel', 'Abbruch'),
          ('Move to another creator', 'Umziehen')):
        catalog.append(polib.POEntry(msgid=text, msgstr=translated))
    folder = tmp_path / 'de' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    with translation.override(translation.get_language()):
        yield


@pytest.mark.django_db
def test_the_texts_of_the_move_are_translated(client, creators, editor,
                                              german, any_country):
    """The link, the window and the refusals follow the language."""
    wrong, right = creators
    _other_name(right, 'J. Smyth')
    taken = _other_name(wrong, 'J. Smyth')
    name = _other_name(wrong)
    address = _url(name) + '?lang=de'

    page = client.get(wrong.get_absolute_url() + '?lang=de').content.decode()
    window = client.get(address).content.decode()
    refusal = client.post(address, {'creator': wrong.id}).content.decode()

    assert 'Umziehen</a>' in page
    assert 'Umzug einreichen' in window
    assert 'Neue Person' in window
    assert 'Abbruch</button>' in window
    assert 'Schon hier.' in refusal
    assert 'Gibt es dort.' in client.post(
      _url(taken) + '?lang=de', {'creator': right.id}).content.decode()

    changeset = _submit_move(client, name, right)
    _relation(wrong, right, name)
    client.force_login(_editor('approver', any_country))
    process = reverse('process', kwargs={'id': changeset.id})
    client.post(process, {'assign': 'Assign', 'comments': ''})
    stopped = client.post(process + '?lang=de',
                          {'approve': 'Approve', 'comments': ''})
    assert 'J. Smith bleibt.' in stopped.content.decode()


@pytest.mark.django_db
def test_an_invalid_move_comes_back_in_the_modal(client, creators, editor):
    """The errors of the form show in the modal."""
    name = _other_name(creators[0])

    response = client.post(_url(name), {'creator': creators[0].id})

    html = response.content.decode()
    assert response.status_code == 200
    assert _in_modal(html)
    assert 'already belongs to this creator' in html
    assert not _open_changes()


@pytest.mark.django_db
def test_the_refused_creator_keeps_its_disambiguation(client, creators,
                                                      editor):
    """The creator chosen before shows as in the list of the autocomplete."""
    wrong = creators[0]
    wrong.disambiguation = 'inker'
    wrong.save()

    html = client.post(_url(_other_name(wrong)),
                       {'creator': wrong.id}).content.decode()

    assert '>Wrong Creator [inker]</option>' in html


@pytest.mark.django_db
def test_a_refusal_shows_in_the_modal(client, creators, editor):
    """A name that cannot move gets its reason in the modal, no form."""
    official = creators[0].official_creator_detail

    html = client.get(_url(official)).content.decode()

    assert _in_modal(html)
    assert 'cannot be moved' in html
    assert '<form' not in html
    assert len(_buttons(html)) == 1


@pytest.mark.django_db
def test_the_target_cannot_be_deleted_while_the_move_is_pending(
        client, creators, editor):
    """The page of the new creator has the pending move, and no buttons."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right)

    html = client.get(right.get_absolute_url()).content.decode()

    assert reverse('compare', kwargs={'id': changeset.id}) in html
    for action in ('delete', 'reserve'):
        assert reverse('%s_revision' % action,
                       kwargs={'model_name': 'creator',
                               'id': right.id}) not in html


@pytest.mark.django_db
def test_discarding_the_move_leaves_the_name_where_it_was(client, creators,
                                                          editor, any_country):
    """A discarded move frees the locks and changes nothing."""
    wrong, right = creators
    name = _other_name(wrong)
    changeset = _submit_move(client, name, right)
    assert is_locked(right)

    changeset.discard(editor)

    changeset.refresh_from_db()
    assert changeset.state == states.DISCARDED
    name.refresh_from_db()
    assert name.creator == wrong
    assert not is_locked(wrong)
    assert not is_locked(right)
    assert not is_locked(name)


@pytest.mark.django_db
def test_the_creator_page_links_the_move_for_editors_only(client, creators,
                                                          any_indexer, editor):
    """The link appears for editors, only on names that can move."""
    wrong, _ = creators
    name = _other_name(wrong)
    house = _other_name(wrong, 'House Name', NAME_TYPES['house'])

    html = client.get(wrong.get_absolute_url()).content.decode()

    assert _url(name) in html
    assert _url(house) not in html
    assert _url(wrong.official_creator_detail) not in html

    client.force_login(any_indexer)
    assert _url(name) not in client.get(
      wrong.get_absolute_url()).content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('missing', ['can_reserve', 'can_approve'])
def test_the_link_asks_for_the_permissions_of_the_move(client, creators,
                                                       editor, missing):
    """Who lacks one of the two permissions of the move has no link."""
    name = _other_name(creators[0])
    editor.user_permissions.remove(Permission.objects.get(
      codename=missing, content_type__app_label='indexer'))

    html = client.get(creators[0].get_absolute_url()).content.decode()

    assert name.name in html
    assert _url(name) not in html


@pytest.mark.django_db
def test_the_creator_page_has_no_move_link_for_a_name_of_a_relation(
      client, creators, editor):
    """
    A house, studio, ghost or joint name stands for a relation: no link.
    A plain name that a relation uses has the link, and the window gives
    the reason why it cannot move.
    """
    wrong, right = creators
    tied = _other_name(wrong, 'Relation Name')
    _relation(wrong, right, tied)
    typed = [_other_name(wrong, 'Name %s' % kind, NAME_TYPES[kind])
             for kind in ('house', 'studio', 'ghost', 'joint')]

    html = client.get(wrong.get_absolute_url()).content.decode()

    assert not any(_url(name) in html for name in typed)
    assert _url(tied) in html
    window = client.get(_url(tied)).content.decode()
    assert 'cannot be moved' in window and '<form' not in window


def _page_queries(client, creator):
    """Return the queries of the page of the creator, and its html."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(creator.get_absolute_url())
    assert response.status_code == 200
    return ([query['sql'] for query in queries],
            response.content.decode())


@pytest.mark.django_db
def test_the_move_links_ask_the_same_queries_for_any_number_of_names(
      client, creators, editor):
    """
    The links ask nothing about the names, only whether the creator is
    reserved: the queries that they add are the same for 2 names and for 6.
    The queries of the rest of the page come from the page of an anonymous
    user, who sees no link, and are taken away.
    """
    added = []
    for creator, count in zip(creators, (2, 6)):
        names = [_other_name(creator, 'Name %d' % number)
                 for number in range(count)]
        client.force_login(editor)
        approver, html = _page_queries(client, creator)
        assert all(_url(name) in html for name in names)
        client.logout()
        anonymous, html = _page_queries(client, creator)
        assert not any(_url(name) in html for name in names)
        added.append(len(approver) - len(anonymous))
    assert added[0] == added[1]


@pytest.mark.django_db
def test_the_creator_page_checks_no_name_for_its_readers(client, creators):
    """The page of a reader looks for no signed credit and no relation.

    A signed credit or a relation in the queue would only matter for a
    move, and only when an editor opens its window.
    """
    _other_name(creators[0])

    queries, html = _page_queries(client, creators[0])

    assert 'J. Smith' in html
    for part in ('oi_story_credit_revision', 'oi_creator_relation_revision',
                 'signature_id` IS NOT NULL'):
        assert not [sql for sql in queries if part in sql], part


@pytest.mark.django_db
def test_the_move_asks_the_same_queries_for_any_number_of_credits(
      client, editor, any_indexer, any_country, any_added_story):
    """
    The credits point to the row of the name, so they follow it: the move
    and its approval ask the same queries for a name with 1 credit and for
    a name with 5, and the 5 credits are then on the new creator. The
    first move only fills the caches of the first requests of the test
    (content types, permissions) and is not counted.
    """
    approver = _editor('approver', any_country)
    counts = {}
    for credits in (0, 1, 5):
        old = _creator('Old Creator %d' % credits, any_indexer)
        new = _creator('New Creator %d' % credits, any_indexer)
        name = _other_name(old)
        for number in range(credits):
            StoryCredit.objects.create(
              story=any_added_story, creator=name,
              credit_type=_credit_type(), credited_as='As %d' % number)
        client.force_login(editor)
        with CaptureQueriesContext(connection) as move:
            changeset = _submit_move(client, name, new)
        # counted now: the next requests empty the log the count reads
        move_count = len(move)
        client.force_login(approver)
        process = reverse('process', kwargs={'id': changeset.id})
        assert client.post(process, {'assign': 'Assign',
                                     'comments': ''}).status_code == 302
        with CaptureQueriesContext(connection) as approval:
            assert client.post(process, {'approve': 'Approve',
                                         'comments': ''}).status_code == 302
        changeset.refresh_from_db()
        assert changeset.state == states.APPROVED
        counts[credits] = (move_count, len(approval))
        assert StoryCredit.objects.filter(
          creator=name, creator__creator=new).count() == credits

    assert counts[1] == counts[5], counts


def _failure_texts(html):
    """Return the text that the creator page has for each failed request."""
    assert 'const moveFailures = {' in html
    return dict(re.findall(r"(\w+): '([^']+)',", html.split(
      'const moveFailures = {')[1].split('};')[0]))


@pytest.mark.django_db
def test_the_creator_page_has_a_reason_for_each_failed_request(
        client, creators, editor):
    """
    htmx puts no failed answer in the page, so the page itself says why:
    logged out, name gone, error of the site, site busy, no answer.
    """
    _other_name(creators[0])

    html = client.get(creators[0].get_absolute_url()).content.decode()

    texts = _failure_texts(html)
    assert set(texts) == {'login', '404', '500', '503', 'other'}
    assert len(set(texts.values())) == 5
    for failure, cause in (
            ('login', 'logged out'), ('404', 'does not exist'),
            ('500', 'had an error'), ('503', 'was busy'),
            ('other', 'did not answer')):
        assert cause in texts[failure]
    for event in ('htmx:beforeSwap', 'htmx:sendError'):
        assert event in html


@pytest.mark.django_db
def test_only_the_window_has_the_mark_that_the_page_looks_for(
        client, creators, editor):
    """
    The page shows an answer only when it is the window. The login page
    that a logged out editor gets has not its mark, each window has it.
    """
    wrong, right = creators
    name = _other_name(wrong)
    page = client.get(wrong.get_absolute_url()).content.decode()
    mark = re.search(r"serverResponse\.includes\('([^']+)'\)", page)
    assert mark
    mark = mark.group(1)

    for address in (_url(name), _url(wrong.official_creator_detail)):
        assert mark in client.get(address).content.decode()
    assert mark in client.post(_url(name),
                               {'creator': wrong.id}).content.decode()
    client.logout()
    for answer in (client.get(_url(name), follow=True),
                   client.post(_url(name), {'creator': right.id},
                               follow=True)):
        assert answer.status_code == 200
        assert mark not in answer.content.decode()


@pytest.mark.django_db
def test_opposite_moves_take_the_locks_in_the_same_order(client, creators,
                                                         editor):
    """
    A move from A to B and one from B to A at the same moment: with the
    locks in one order the second waits, in two orders MySQL stops one.
    """
    wrong, right = creators
    lock_current = views._lock_current
    orders = []

    def noted(creator, *args):
        """Note the creator whose lock is asked for."""
        orders[-1].append(creator.id)
        return lock_current(creator, *args)

    for old, new in ((wrong, right), (right, wrong)):
        orders.append([])
        name = _other_name(old, 'Name of %d' % old.id)
        with patch.object(views, '_lock_current', noted):
            changeset = _submit_move(client, name, new)
        changeset.discard(editor)

    assert orders == [sorted((wrong.id, right.id))] * 2


@pytest.mark.django_db
def test_my_comics_has_no_move_link(client, creators, editor, settings):
    """The addresses of the editing do not exist on my.comics.org."""
    name = _other_name(creators[0])
    settings.MYCOMICS = True
    # the pages of my.comics.org, which the page frame links to
    settings.ROOT_URLCONF = 'apps.gcd.tests.test_list_links_keep_query'

    html = client.get(creators[0].get_absolute_url()).content.decode()

    assert name.name in html
    assert 'Move to another creator' not in html
    assert 'move-name-window' not in html


@pytest.mark.django_db
def test_the_fields_stay_inside_a_narrow_window(client, creators, editor):
    """The table and its fields are as wide as the window, not wider."""
    html = client.get(_url(_other_name(creators[0]))).content.decode()

    table = re.search(r'<table class="([^"]*)"', html).group(1).split()
    comments = re.search(r'<textarea[^>]*class="([^"]*)"', html)
    # The autocomplete is 20em wide or more, wider than the window's text.
    assert re.search(r'<form class="-mx-2"\s+hx-post=', html)
    assert {'editing', 'table-fixed', 'w-full'} <= set(table)
    assert comments and 'max-w-full' in comments.group(1).split()
    assert 'data-width="100%"' in re.search(r'<select[^>]*>', html).group(0)


@pytest.mark.django_db
def test_an_edit_is_no_move_when_the_name_came_without_a_change(
        client, creators, editor, any_country, any_added_story):
    """
    A name was given to the creator outside the editing of the site. An
    edit of that creator is approved as any other, also when the name has
    a signed credit, and its compare page shows no move.
    """
    wrong, right = creators
    name = _other_name(wrong)
    type(name).objects.filter(id=name.id).update(creator=right)
    StoryCredit.objects.create(
      story=any_added_story, creator=name, credit_type=_credit_type(),
      signature=CreatorSignature.objects.create(creator=right,
                                                name='Scrawl'))
    edit = _open_edit(client, right)
    client.post(reverse('process', kwargs={'id': edit.id}),
                {'submit': 'Submit', 'comments': ''})
    edit.submit()

    compare = client.get(reverse('compare', kwargs={'id': edit.id}))
    _approve(client, edit, any_country)

    assert not edit.creatornamedetailrevisions.get(
      creator_name_detail=name)._moves_to_other_creator()
    assert 'Wrong Creator' not in compare.content.decode()
    assert not is_locked(right)
    name.refresh_from_db()
    assert name.creator == right


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['deleted', 'moved', 'official'])
def test_a_name_that_changed_before_the_locks_is_refused(
        client, creators, editor, any_indexer, change):
    """The name is read again once both creators are reserved."""
    wrong, right = creators
    name = _other_name(wrong)
    values = {'deleted': {'deleted': True},
              'moved': {'creator': _creator('Third', any_indexer)},
              'official': {'is_official_name': True}}[change]
    lock_current = views._lock_current

    def approval_before_the_lock(creator, *args):
        """An approval changes the name, then a lock is asked for."""
        type(name).objects.filter(id=name.id).update(**values)
        return lock_current(creator, *args)

    client.raise_request_exception = False
    with patch.object(views, '_lock_current', approval_before_the_lock):
        response = client.post(_url(name), {'creator': right.id,
                                            'comments': 'my reason'})

    assert response.status_code == 200
    html = response.content.decode()
    assert 'The name has changed since you opened this window.' in html
    assert 'my reason' in html
    assert not _open_changes()
    assert not is_locked(right)
    assert not is_locked(wrong)


@pytest.mark.django_db
def test_a_window_of_the_creator_before_is_refused(client, creators, editor,
                                                   any_indexer):
    """
    The window says whose name it moves. When the name went to a third
    creator meanwhile, the submit does not take it from that one.
    """
    wrong, right = creators
    name = _other_name(wrong)
    window = client.get(_url(name)).content.decode()
    present = re.search(r'<input type="hidden" name="present_creator" '
                        r'value="(\d+)"', window)
    assert present and present.group(1) == str(wrong.id)
    type(name).objects.filter(id=name.id).update(
      creator=_creator('Third', any_indexer))

    html = client.post(_url(name), {
      'creator': right.id, 'present_creator': wrong.id}).content.decode()

    assert 'The name has changed since you opened this window.' in html
    assert not _open_changes()


@pytest.mark.django_db
def test_the_keyboard_goes_into_the_window_and_back(client, creators,
                                                    editor):
    """The page moves the focus on the opening and on the closing."""
    _other_name(creators[0])

    html = client.get(creators[0].get_absolute_url()).content.decode()

    assert "'htmx:afterSettle'" in html
    assert "'closeModal'" in html


@pytest.mark.django_db
def test_a_creator_reserved_just_before_the_lock_keeps_both_free(
        client, creators, editor):
    """
    Another change reserves the present creator while the move takes its
    locks: the form says so, and the new creator is free again.
    """
    lower, higher = sorted(creators, key=lambda one: one.id)
    name = _other_name(higher)
    lock_current = views._lock_current

    def reserved_meanwhile(creator, *args):
        """The present creator has a lock already, the new one gets it."""
        return None if creator == higher else lock_current(creator, *args)

    client.raise_request_exception = False
    with patch.object(views, '_lock_current', reserved_meanwhile):
        response = client.post(_url(name), {'creator': lower.id,
                                            'comments': 'my reason'})

    assert response.status_code == 200
    html = response.content.decode()
    assert html.count('%s is reserved by another change.' % higher) == 1
    assert 'my reason' in html
    assert not _open_changes()
    assert not is_locked(lower)


@pytest.mark.django_db
def test_an_old_revision_without_its_creator_revision_is_no_move(
        client, creators, editor):
    """The compare page of such a revision shows the usual fields."""
    edit = _open_edit(client, creators[0])
    revision = edit.creatornamedetailrevisions.first()
    revision.creator_revision = None
    revision.save()

    assert 'creator' not in revision._field_list()


@pytest.mark.django_db
def test_the_names_of_a_change_ask_nothing_more_for_a_move(
        client, creators, editor, django_assert_num_queries):
    """The revisions of the names come with that of their creator."""
    for number in range(3):
        _other_name(creators[0], 'Name %d' % number)
    edit = _open_edit(client, creators[0])
    names = [revision for revision in edit.revisions
             if isinstance(revision, CreatorNameDetailRevision)]
    assert len(names) >= 4

    with django_assert_num_queries(0):
        assert not any(name._moves_to_other_creator() for name in names)


@pytest.mark.django_db
def test_more_names_ask_no_more_for_the_creator_revision(
        client, creators, editor, any_country):
    """
    The compare page and the approval of an edit read the revision of the
    creator as often with 1 more name as with 5 more names.
    """
    asked = 'FROM `oi_creator_revision` WHERE `oi_creator_revision`.`id` ='
    approver = _editor('approver', any_country)
    counts = []
    for creator, names in zip(creators, (1, 5)):
        for number in range(names):
            _other_name(creator, 'Name %d' % number)
        edit = _open_edit(client, creator)
        client.post(reverse('process', kwargs={'id': edit.id}),
                    {'submit': 'Submit', 'comments': ''})
        edit.submit()
        client.force_login(approver)
        process = reverse('process', kwargs={'id': edit.id})
        client.post(process, {'assign': 'Assign', 'comments': ''})
        with CaptureQueriesContext(connection) as compare:
            client.get(reverse('compare', kwargs={'id': edit.id}))
        with CaptureQueriesContext(connection) as approval:
            client.post(process, {'approve': 'Approve', 'comments': ''})
        edit.refresh_from_db()
        assert edit.state == states.APPROVED
        counts.append([sum(asked in query['sql'] for query in queries)
                       for queries in (compare, approval)])
        client.force_login(editor)

    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_a_name_revision_is_read_again_as_the_caller_asks(client, creators,
                                                          editor):
    """Only the fields asked for, or only from the rows given."""
    revision = _open_edit(client,
                          creators[0]).creatornamedetailrevisions.first()
    name = revision.name
    revision.name = revision.sort_name = 'not saved'

    revision.refresh_from_db(fields=['name'])

    assert (revision.name, revision.sort_name) == (name, 'not saved')
    with pytest.raises(CreatorNameDetailRevision.DoesNotExist):
        revision.refresh_from_db(
          from_queryset=CreatorNameDetailRevision.objects.none())


# A page as small as the scripts of the creator page need, for Node.js: the
# event given to fire() reaches the scripts as htmx and the window send it.
PAGE_IN_NODE = r"""
const assert = require('assert').strict;
const vm = require('vm');
const scripts = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const listeners = {};
const listen = (name, handler) =>
  (listeners[name] = listeners[name] || []).push(handler);
const fire = (name, detail = {}) => {
  const event = {detail};
  (listeners[name] || []).forEach(handler => handler(event));
  return event;
};
const notice = () => {
  const classes = new Set(['hidden']);
  return {classList: {remove: name => classes.delete(name)},
          querySelector: () => ({}),
          hidden: () => classes.has('hidden')};
};
const notices = [notice(), notice()];
let reasons = [];
let focused;
const element = name => ({name, focus() { focused = name; }});
const names = {addEventListener: listen,
               querySelector: () => ({querySelector: () =>
                                      element('field')})};
const link = {...element('link'),
              parentElement: {append: reason => reasons.push(reason)}};
let ajaxComplete;
const jQuery = () => ({ajaxComplete: handler => { ajaxComplete = handler; }});
const document = {
  addEventListener: listen,
  cookie: 'other=1; csrftoken=new; last=2',
  createElement: () => ({
    setAttribute() {},
    remove() { reasons = reasons.filter(reason => reason !== this); }}),
  getElementById: id => id === 'move-name-window' ?
    {parentElement: names} : reasons.find(reason => reason.id === id),
  querySelectorAll: () => notices};
scripts.forEach(script => vm.runInNewContext(
  script, {document, jQuery, window: {document, jQuery}}));
const answer = (status, serverResponse = '', headers = {}, verb = 'get') => {
  const detail = {
    serverResponse, shouldSwap: true, requestConfig: {elt: link, verb},
    xhr: {status, getResponseHeader: name => headers[name] || null}};
  fire('htmx:beforeSwap', detail);
  fire('htmx:afterRequest', detail);
  return detail.shouldSwap;
};
const said = () => reasons.map(reason => reason.textContent);
"""


def _run_in_page(html, check):
    """
    Run the check in Node.js, next to the script of the creator page and
    the one that looks for a challenge of Cloudflare.
    """
    own = [script for script in re.findall(
             r'<script>(.*?)</script>', html, re.DOTALL)
           if 'moveFailures' in script]
    assert len(own) == 1
    challenge = Path(site_settings.STATICFILES_DIRS[0], 'js',
                     'cloudflare_challenge.js')
    result = subprocess.run(
      [NODE, '-e', PAGE_IN_NODE + check], capture_output=True, text=True,
      input=json.dumps(own + [challenge.read_text(encoding='utf-8')]))
    assert result.returncode == 0, result.stderr


def _page_with_a_name(client, creator):
    """Return the html of the page of the creator, with a name to move."""
    _other_name(creator)
    return client.get(creator.get_absolute_url()).content.decode()


in_node = pytest.mark.skipif(NODE is None,
                             reason='the script runs in Node.js')


@in_node
@pytest.mark.django_db
def test_the_keyboard_goes_into_the_window_and_back_to_the_link(
        client, creators, editor):
    """The focus is in the window once it is open, on the link after it."""
    _run_in_page(_page_with_a_name(client, creators[0]), """
      assert.equal(answer(200, '<div id="move-creator-name">'), true);
      assert.deepEqual(said(), []);
      fire('htmx:afterSettle');
      assert.equal(focused, 'field');
      fire('closeModal');
      assert.equal(focused, 'link');
    """)


@in_node
@pytest.mark.django_db
@pytest.mark.parametrize('status, reason', [
  (200, 'login'), (403, 'login'), (404, '404'), (500, '500'),
  (503, '503'), (502, 'other')])
def test_an_answer_without_the_window_says_its_reason(
        client, creators, editor, status, reason):
    """The page puts the reason once, and nothing of the answer."""
    html = _page_with_a_name(client, creators[0])
    _run_in_page(html, """
      const expected = [%s];
      assert.equal(answer(%d, 'another page'), false);
      assert.deepEqual(said(), expected);
      assert.equal(answer(%d, 'another page'), false);
      assert.deepEqual(said(), expected);
      assert(notices.every(notice => notice.hidden()));
    """ % (json.dumps(_failure_texts(html)[reason]), status, status))


@in_node
@pytest.mark.django_db
def test_a_lost_connection_says_its_reason_until_the_next_request(
        client, creators, editor):
    """No answer came: the page says so, and a new try takes it away."""
    html = _page_with_a_name(client, creators[0])
    _run_in_page(html, """
      fire('htmx:sendError', {requestConfig: {elt: link}});
      assert.deepEqual(said(), [%s]);
      fire('htmx:beforeRequest');
      assert.deepEqual(said(), []);
    """ % json.dumps(_failure_texts(html)['other']))


@in_node
@pytest.mark.django_db
def test_the_form_goes_with_the_token_of_the_last_login(client, creators,
                                                        editor):
    """A login in another tab gave a new token; the link sends none."""
    _run_in_page(_page_with_a_name(client, creators[0]), """
      const sent = verb => fire('htmx:configRequest', {
        verb, parameters: {csrfmiddlewaretoken: 'old'}}).detail.parameters;
      assert.equal(sent('post').csrfmiddlewaretoken, 'new');
      assert.equal(sent('get').csrfmiddlewaretoken, 'old');
    """)


@in_node
@pytest.mark.django_db
@pytest.mark.parametrize('request_of', ['answer(403, "", challenge)',
                                        'ajaxComplete({}, xhr)'])
def test_a_challenge_of_cloudflare_shows_the_notice_of_the_site(
        client, creators, editor, request_of):
    """
    The link and the form ask by htmx, the list of creators by jQuery: both
    show the last notice, that of the window when it is open, and no reason
    of the page next to it.
    """
    _run_in_page(_page_with_a_name(client, creators[0]), """
      const challenge = {'cf-mitigated': 'challenge'};
      const xhr = {getResponseHeader: name => challenge[name] || null};
      %s;
      assert.deepEqual(notices.map(notice => notice.hidden()),
                       [true, false]);
      assert.deepEqual(said(), []);
    """ % request_of)


@pytest.mark.django_db
def test_the_notice_of_cloudflare_is_on_the_page_and_in_the_window(
        client, creators, editor):
    """
    The window lies over the notice of the page, so it has its own. A
    reader, who cannot move names, gets none; a form of the site has it.
    """
    notice = 'Cloudflare verification is required.'
    name = _other_name(creators[0])
    page = client.get(creators[0].get_absolute_url()).content.decode()
    form = client.get(reverse('add_creator_relation',
                              kwargs={'creator_id': creators[0].id}))

    assert page.split('id="move-name-window"')[0].count(notice) == 1
    assert client.get(_url(name)).content.decode().count(notice) == 1
    assert form.content.decode().count(notice) == 1
    # Another address than before: a browser may hold the script that looks
    # for the notice in the old way.
    for html in (page, form.content.decode()):
        assert '/js/cloudflare_challenge.js?v=2"' in html
    client.logout()
    assert notice not in client.get(
      creators[0].get_absolute_url()).content.decode()


@pytest.mark.django_db
def test_the_move_itself_asks_the_same_queries_for_any_number_of_names(
        client, editor, any_indexer):
    """
    Only the reservation, the one of every edit, asks for each name. The
    rest of the move asks the same for a creator with 2 names and for one
    with 20.
    """
    reserve = views._do_reserve
    inside = []

    def counted_reserve(*args, **kwargs):
        """Reserve the creator, and note the queries of it."""
        with CaptureQueriesContext(connection) as queries:
            changeset = reserve(*args, **kwargs)
        inside.append(len(queries))
        return changeset

    added = {}
    # The first move only fills the caches of the first requests.
    for count in (1, 2, 20):
        old = _creator('Old Creator %d' % count, any_indexer)
        names = [_other_name(old, 'Name %d' % number,
                             NAME_TYPES['misspelled'])
                 for number in range(count)]
        new = _creator('New Creator %d' % count, any_indexer)
        with patch.object(views, '_do_reserve', counted_reserve), \
                CaptureQueriesContext(connection) as move:
            _submit_move(client, names[0], new)
        added[count] = len(move) - inside.pop()

    assert added[2] == added[20], added


@pytest.mark.django_db
def test_the_compare_page_escapes_the_new_creator(client, creators, editor):
    """A name with characters of HTML shows as it is written."""
    wrong, right = creators
    right.gcd_official_name = 'Tom & <b>Jerry</b>'
    right.save()
    changeset = _submit_move(client, _other_name(wrong), right)

    html = client.get(reverse('compare', kwargs={
      'id': changeset.id})).content.decode()

    assert 'Tom &amp; &lt;b&gt;Jerry&lt;/b&gt;</a>' in html
    assert '<b>Jerry</b>' not in html


@pytest.mark.django_db
@pytest.mark.parametrize('of_another, deleted', [(True, False),
                                                 (False, True)])
def test_a_signed_credit_that_does_not_stop_a_move(
        client, creators, editor, any_added_story, of_another, deleted):
    """
    The signature of another creator, or one on a deleted credit, says
    nothing about the present creator of the name.
    """
    wrong, right = creators
    name = _other_name(wrong)
    StoryCredit.objects.create(
      story=any_added_story, creator=name, credit_type=_credit_type(),
      deleted=deleted, signature=CreatorSignature.objects.create(
        creator=right if of_another else wrong, name='Scrawl'))

    _submit_move(client, name, right)


@pytest.mark.django_db
def test_the_list_of_creators_asks_the_same_for_any_number_of_them(
        client, editor, any_indexer):
    """The list shows the year of birth and asks nothing more for it."""
    asked = []
    for number in range(1, 5):
        _creator('Creator %d' % number, any_indexer)
        with CaptureQueriesContext(connection) as queries:
            results = client.get(reverse('creator_autocomplete'),
                                 {'q': 'Creator'}).json()['results']
        assert len(results) == number
        asked.append(len(queries))

    # The first request also fills the caches.
    assert len(set(asked[1:])) == 1, asked


@pytest.mark.django_db
def test_a_comment_of_blanks_adds_nothing_to_the_note(client, creators,
                                                      editor):
    """The note then ends with its own text, without an empty line."""
    wrong, right = creators
    changeset = _submit_move(client, _other_name(wrong), right, ' \n ')

    assert changeset.comments.latest('created').text.endswith(
      'follow the name.')


@pytest.mark.django_db
def test_the_history_of_the_old_creator_says_what_changed(
        client, creators, editor, any_country):
    """
    The move changed the names of the old creator too. An edit without a
    move lists no names. One query reads the names that moved, and only
    those, with the revision of their creator.
    """
    wrong, right = creators
    changes = []
    for name in ('First Name', 'Second Name', None):
        change = _submit_move(client, _other_name(wrong, name), right) \
            if name else _open_edit(client, wrong)
        if not name:
            change.submit()
        change.assign(editor)
        change.approve()
        changes.append(change)

    with CaptureQueriesContext(connection) as queries:
        html = _history(client, wrong)

    rows = [html.split(reverse('compare', kwargs={'id': change.id}))[1]
            .split('</tr>')[0] for change in changes]
    assert ['Creator Names' in row for row in rows] == [True, True, False]
    asked = [query['sql'] for query in queries]
    names = [sql for sql in asked
             if 'FROM `oi_creator_name_detail_revision`' in sql]
    assert len(names) == 1
    with connection.cursor() as cursor:
        assert cursor.execute(names[0]) == 2
    # Each change asks for the revision before its own, the names for none.
    assert sum('FROM `oi_creator_revision` WHERE `oi_creator_revision`.`id` ='
               in sql for sql in asked) == len(changes)


@pytest.mark.django_db
def test_a_retracted_move_says_why_two_fields_are_closed(client, creators,
                                                         editor):
    """
    The row of the name says where it goes and how to choose another
    creator. The rows of the other names, open as ever, do not.
    """
    wrong, right = creators
    right.gcd_official_name = 'Tom & <b>Jerry</b>'
    right.save()
    changeset = _submit_move(client, _other_name(wrong), right)
    _retract(client, changeset)

    html = client.get(reverse('edit', kwargs={
      'id': changeset.id})).content.decode()

    text = ('This name goes to Tom &amp; &lt;b&gt;Jerry&lt;/b&gt;, so this '
            'field cannot change. For another creator, discard this change '
            'and move the name again.')
    assert html.count(text) == 2
    assert '<b>Jerry</b>' not in html
