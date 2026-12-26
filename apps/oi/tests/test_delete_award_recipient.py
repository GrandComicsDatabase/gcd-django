"""
The deletion of an issue, a series, a sequence or a creator that has
received an award, and the addition of an award to a record that is
deleted or waits for its deletion.
"""
import pytest

from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from apps.gcd.models import (
    Award, Creator, NameType, ReceivedAward, Story)
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (
    Changeset, CreatorNameDetailRevision, CreatorRevision,
    ReceivedAwardRevision, CTYPES)
from apps.stddata.models import Date, Script

DELETE_REFUSED = 'This object fails the requirements for deletion.'
MARK_REFUSED = 'since it has received awards'
ADD_REFUSED = 'since the record is deleted or pending deletion.'


def _client(user, *codenames):
    """A client of the user, who gets the permissions of these names."""
    user.user_permissions.add(*Permission.objects.filter(
      codename__in=codenames, content_type__app_label='indexer'))
    user.indexer.max_reservations = 20
    user.indexer.save()
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def indexer(any_indexer):
    """The client of an indexer, who makes the changes."""
    return _client(any_indexer, 'can_reserve')


@pytest.fixture
def approver(any_country):
    """The client of an editor, who approves the changes."""
    user = User.objects.create_user('approver', password='approver')
    Indexer.objects.create(user=user, country=any_country)
    return _client(user, 'can_reserve', 'can_approve')


@pytest.fixture
def award():
    """An award that records can receive."""
    return Award.objects.create(name='Test Award')


@pytest.fixture
def creator(any_indexer):
    """A creator with one name and no credits, added and approved."""
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['creator'])
    revision = CreatorRevision.objects.create(
      changeset=changeset, gcd_official_name='Alex Example',
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetailRevision.objects.create(
      changeset=changeset, creator_revision=revision, name='Alex Example',
      sort_name='Example, Alex', is_official_name=True,
      type=NameType.objects.get_or_create(type='Studio')[0],
      in_script=Script.objects.get_or_create(
        code='Latn', defaults={'number': 215, 'name': 'Latin'})[0])
    changeset.submit(notes='')
    changeset.assign(approver=any_indexer, notes='')
    Changeset.objects.get(id=changeset.id).approve(notes='')
    return Creator.objects.get(gcd_official_name='Alex Example')


def _record(request, model_name):
    """The added issue, series or sequence of the fixtures."""
    return request.getfixturevalue('any_added_' + model_name)


def _add_award(indexer, award, model_name, record):
    """Post the form that adds the award to the record."""
    values = {'award_name': 'Best Example', 'award_year': 2001,
              'comments': 'New award'}
    if model_name == 'creator':
        return indexer.post(
          reverse('add_creator_award', kwargs={'creator_id': record.id}),
          dict(values, award=award.id))
    return indexer.post(
      reverse('add_received_award', kwargs={
        'award_id': award.id, 'model_name': model_name, 'id': record.id}),
      values)


def _open_addition(indexer, award, model_name, record):
    """The change that adds the award to the record, not approved yet."""
    response = _add_award(indexer, award, model_name, record)
    assert response.status_code == 302
    return ReceivedAwardRevision.objects.get(object_id=record.id).changeset


def _approve(approver, changeset):
    """Assign the change and approve it, as an editor does."""
    for step in ('assign', 'approve'):
        response = approver.post(
          reverse('process', kwargs={'id': changeset.id}),
          {step: step.capitalize(), 'comments': ''})
        assert response.status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED


def _received(indexer, approver, award, model_name, record):
    """The award that the record has received, added and approved."""
    _approve(approver, _open_addition(indexer, award, model_name, record))
    return ReceivedAward.objects.get(object_id=record.id)


def _delete(client, model_name, record):
    """Post the deletion of the record; return the page that follows."""
    return client.post(
      reverse('delete_revision', kwargs={'model_name': model_name,
                                         'id': record.id}),
      {'comments': 'Duplicate entry'}, follow=True).content.decode()


def _deletion(record):
    """The change that deletes the record, or None."""
    return Changeset.objects.filter(
      id__in=record.revisions.pending_deletions().values('changeset')).first()


def _check_refused(client, model_name, record):
    """
    The record cannot be deleted: its page shows Delete as disabled, the
    address of the deletion refuses, and no change is made.
    """
    page = client.get(record.get_absolute_url(), follow=True)
    assert 'cant_delete' in page.content.decode()
    form = client.get(reverse('delete_revision', kwargs={
      'model_name': model_name, 'id': record.id})).content.decode()
    assert 'cannot be deleted.' in form
    assert DELETE_REFUSED in _delete(client, model_name, record)
    assert _deletion(record) is None


def _reserve_sequence(indexer, story):
    """The revision of the sequence in an open change of its issue."""
    response = indexer.post(reverse('reserve_revision', kwargs={
      'model_name': 'issue', 'id': story.issue_id}))
    assert response.status_code == 302
    return story.revisions.active_set().get()


def _toggle(indexer, revision):
    """Send Mark To Delete, or Restore; return the page that follows."""
    response = indexer.post(
      reverse('toggle_delete_story_revision', kwargs={'id': revision.id}),
      follow=True)
    revision.refresh_from_db()
    return response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('model_name', ['issue', 'series'])
def test_a_record_with_an_award_is_not_deleted(
        request, indexer, approver, award, model_name):
    """An award holds its issue or series, whose page links to it."""
    record = _record(request, model_name)
    received = _received(indexer, approver, award, model_name, record)

    _check_refused(indexer, model_name, record)

    page = indexer.get(record.get_absolute_url()).content.decode()
    assert 'href="%s"' % received.get_absolute_url() in page


@pytest.mark.django_db
@pytest.mark.parametrize('model_name', ['issue', 'series'])
def test_a_record_with_an_open_addition_is_not_deleted(
        request, indexer, award, model_name):
    """An award that waits for its approval holds the record too."""
    record = _record(request, model_name)
    _open_addition(indexer, award, model_name, record)

    _check_refused(indexer, model_name, record)


@pytest.mark.django_db
def test_an_issue_with_an_award_on_a_sequence_is_not_deleted(
        any_added_story, indexer, approver, award):
    """The deletion of an issue takes its sequences along, so the award of
    a sequence holds the issue, before its approval and after."""
    changeset = _open_addition(indexer, award, 'story', any_added_story)
    _check_refused(indexer, 'issue', any_added_story.issue)

    _approve(approver, changeset)

    _check_refused(indexer, 'issue', any_added_story.issue)


@pytest.mark.django_db
@pytest.mark.parametrize('model_name', ['issue', 'series', 'story'])
def test_the_award_is_deleted_and_then_the_record(
        request, indexer, approver, award, model_name):
    """
    The award keeps its own Delete. Once that is approved, the record is
    deleted as before: for a sequence, together with its issue.
    """
    record = _record(request, model_name)
    received = _received(indexer, approver, award, model_name, record)
    _delete(indexer, 'received_award', received)
    _approve(approver, _deletion(received))
    received.refresh_from_db()
    assert received.deleted is True

    held = 'issue' if model_name == 'story' else model_name
    _delete(indexer, held, record.issue if model_name == 'story' else record)
    assert _deletion(record) is not None
    _approve(approver, _deletion(record))

    record.refresh_from_db()
    assert record.deleted is True


@pytest.mark.django_db
@pytest.mark.parametrize('model_name', ['issue', 'series'])
def test_a_record_without_awards_is_deleted(
        request, indexer, approver, model_name):
    """A record that has never received an award is deleted as before."""
    record = _record(request, model_name)
    _delete(indexer, model_name, record)
    _approve(approver, _deletion(record))

    record.refresh_from_db()
    assert record.deleted is True


@pytest.mark.django_db
def test_a_sequence_with_an_award_is_not_marked(
        any_added_story, indexer, approver, award):
    """Mark To Delete refuses, with a link to the award to delete first."""
    received = _received(indexer, approver, award, 'story', any_added_story)
    revision = _reserve_sequence(indexer, any_added_story)

    page = _toggle(indexer, revision)

    assert revision.deleted is False
    assert MARK_REFUSED in page
    assert 'href="%s"' % received.get_absolute_url() in page
    assert 'href="%s"' % reverse(
      'edit', kwargs={'id': revision.changeset_id}) in page


@pytest.mark.django_db
def test_a_sequence_with_an_open_addition_is_not_marked(
        any_added_story, indexer, award):
    """
    Mark To Delete refuses, with a link to the change that adds the award;
    the title of the sequence is shown as text, not as HTML.
    """
    changeset = _open_addition(indexer, award, 'story', any_added_story)
    revision = _reserve_sequence(indexer, any_added_story)
    revision.title = 'A <b>bold</b> title'
    revision.save()

    page = _toggle(indexer, revision)

    assert revision.deleted is False
    assert MARK_REFUSED in page
    assert 'href="%s"' % reverse(
      'compare', kwargs={'id': changeset.id}) in page
    assert escape(revision.title) in page
    assert revision.title not in page


@pytest.mark.django_db
def test_an_award_with_an_open_change_is_listed_once(
        any_added_story, indexer, approver, award):
    """The refusal links to the award, and not to the change of it too."""
    received = _received(indexer, approver, award, 'story', any_added_story)
    _delete(indexer, 'received_award', received)
    revision = _reserve_sequence(indexer, any_added_story)

    page = _toggle(indexer, revision)

    assert revision.deleted is False
    assert 'href="%s"' % received.get_absolute_url() in page
    assert reverse(
      'compare', kwargs={'id': _deletion(received).id}) not in page


@pytest.mark.django_db
def test_a_sequence_with_a_discarded_addition_is_marked(
        any_added_story, indexer, award):
    """An addition that is no longer open does not hold its sequence."""
    changeset = _open_addition(indexer, award, 'story', any_added_story)
    changeset.discard(discarder=changeset.indexer)
    assert changeset.state == states.DISCARDED
    revision = _reserve_sequence(indexer, any_added_story)

    _toggle(indexer, revision)

    assert revision.deleted is True


@pytest.mark.django_db
def test_a_sequence_with_a_deleted_award_is_marked(
        any_added_story, indexer, approver, award):
    """A deleted award does not hold its sequence."""
    received = _received(indexer, approver, award, 'story', any_added_story)
    _delete(indexer, 'received_award', received)
    _approve(approver, _deletion(received))
    revision = _reserve_sequence(indexer, any_added_story)

    _toggle(indexer, revision)

    assert revision.deleted is True


@pytest.mark.django_db
def test_a_sequence_without_awards_is_marked_and_restored(
        any_added_story, indexer):
    """Mark To Delete and Restore work as before."""
    revision = _reserve_sequence(indexer, any_added_story)

    _toggle(indexer, revision)
    assert revision.deleted is True

    _toggle(indexer, revision)
    assert revision.deleted is False


@pytest.mark.django_db
def test_a_marked_sequence_with_an_award_is_restored(
        any_added_story, indexer, approver, award):
    """Restore is never refused, also when the sequence has an award."""
    _received(indexer, approver, award, 'story', any_added_story)
    revision = _reserve_sequence(indexer, any_added_story)
    revision.toggle_deleted()

    _toggle(indexer, revision)

    assert revision.deleted is False


@pytest.mark.django_db
def test_a_creator_with_an_open_addition_is_not_deleted(
        creator, indexer, award):
    """An award that waits for its approval holds the creator."""
    _open_addition(indexer, award, 'creator', creator)

    _check_refused(indexer, 'creator', creator)


@pytest.mark.django_db
def test_a_creator_is_deleted_with_its_award(
        creator, indexer, approver, award):
    """An approved award goes with its creator, in the same change."""
    received = _received(indexer, approver, award, 'creator', creator)

    _delete(indexer, 'creator', creator)
    _approve(approver, _deletion(creator))

    creator.refresh_from_db()
    received.refresh_from_db()
    assert (creator.deleted, received.deleted) == (True, True)


def _check_no_award(indexer, award, model_name, record):
    """The form that adds an award refuses, when it opens and when it is
    sent."""
    url = reverse('add_received_award', kwargs={
      'award_id': award.id, 'model_name': model_name, 'id': record.id})
    assert ADD_REFUSED in indexer.get(url, follow=True).content.decode()
    _add_award(indexer, award, model_name, record)
    assert not ReceivedAwardRevision.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('model_name', ['issue', 'series', 'story'])
def test_a_deleted_record_receives_no_award(
        request, indexer, approver, award, model_name):
    """No award is added while the deletion waits, nor after it: a sequence
    is deleted together with its issue."""
    record = _record(request, model_name)
    if model_name == 'story':
        _delete(indexer, 'issue', record.issue)
    else:
        _delete(indexer, model_name, record)
    _check_no_award(indexer, award, model_name, record)

    _approve(approver, _deletion(record))

    record.refresh_from_db()
    assert record.deleted is True
    _check_no_award(indexer, award, model_name, record)


@pytest.mark.django_db
def test_a_sequence_marked_in_an_open_change_receives_no_award(
        any_added_story, indexer, award):
    """The mark counts before the change of the issue is submitted."""
    _toggle(indexer, _reserve_sequence(indexer, any_added_story))

    _check_no_award(indexer, award, 'story', any_added_story)


def _award_queries(record):
    """How many queries about awards the check of the deletion makes."""
    with CaptureQueriesContext(connection) as queries:
        assert record.deletable() is True
    return sum('received_award' in query['sql'] for query in queries)


@pytest.mark.django_db
def test_the_queries_do_not_grow_with_the_sequences(any_added_story):
    """Two queries for the issue and two for all its sequences."""
    issue = any_added_story.issue
    assert _award_queries(issue) == 4

    for number in range(1, 5):
        Story.objects.create(
          issue=issue, sequence_number=number, type=any_added_story.type)

    assert issue.active_stories().count() == 5
    assert _award_queries(issue) == 4


@pytest.mark.django_db
def test_a_series_makes_two_queries_about_awards(any_added_series):
    """One for its awards and one for the open changes of them."""
    assert _award_queries(any_added_series) == 2
