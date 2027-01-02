"""Compare and copy is for the holder of a change that is open."""
import pytest
from django.contrib.auth.models import Permission, User
from django.forms.models import model_to_dict
from django.urls import reverse

from apps.gcd.models import StoryType
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import CTYPES, IssueRevision, StoryRevision

pytestmark = pytest.mark.django_db

SENT = {'page': {},
        'copy': {'field_to_copy': ['notes', 'keywords', 'page_count'],
                 'copy_select': 'Copy'},
        'cancel': {'cancel': 'Cancel'}}
CLOSED = {'pending': states.PENDING, 'discussed': states.DISCUSSED,
          'reviewing': states.REVIEWING, 'approved': states.APPROVED,
          'discarded': states.DISCARDED}


def _indexer(user):
    """Give a user the permission to edit."""
    user.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    return user


def _stored(revision):
    """Return the values that the database has for a revision."""
    return model_to_dict(type(revision).objects.get(pk=revision.pk))


def _send(client, url, action):
    """Return the page after it opens, or after a click on a button."""
    if action == 'page':
        response = client.get(url, follow=True)
    else:
        response = client.post(url, SENT[action], follow=True)
    return response.content.decode()


@pytest.fixture
def holder(any_indexer):
    """Return the indexer who holds the change."""
    return _indexer(any_indexer)


@pytest.fixture
def other_indexer(any_country):
    """Return an indexer with the same permission."""
    user = User.objects.create_user('other', password='other')
    Indexer.objects.create(user=user, country=any_country)
    return _indexer(user)


@pytest.fixture(params=['issue', 'sequence'])
def copy_page(request, holder, any_editing_changeset, any_added_story):
    """Return an issue or a sequence in the change, and its copy page."""
    changeset = any_editing_changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    source = any_added_story.issue
    revision = IssueRevision.clone(source, changeset)
    if request.param == 'issue':
        url = reverse('compare_issues_copy', kwargs={
          'issue_revision_id': revision.id, 'issue_id': source.id})
    else:
        revision = StoryRevision(
          changeset=changeset, issue=source, sequence_number=7,
          type=StoryType.objects.get(name='cover'))
        url = None
    revision.notes = 'Notes of the holder'
    revision.keywords = 'own'
    revision.page_count = 3
    revision.save()
    return revision, url or reverse('compare_stories_copy', kwargs={
      'story_revision_id': revision.id, 'story_id': any_added_story.id})


@pytest.mark.parametrize('action', SENT)
def test_another_indexer_gets_the_message(action, copy_page, other_indexer,
                                          client):
    """Only the holder of the change can use the page and its buttons."""
    revision, url = copy_page
    before = _stored(revision)
    client.force_login(other_indexer)

    page = _send(client, url, action)

    assert _stored(revision) == before
    # The whole page as the text of a failure takes many seconds.
    shown = 'Only the reservation holder may access this page.' in page
    assert shown


@pytest.mark.parametrize('action', ['page', 'copy'])
@pytest.mark.parametrize('state', CLOSED)
def test_a_change_that_is_not_open_gets_the_message(state, action, copy_page,
                                                    holder, client):
    """The holder can copy only while the change is open."""
    revision, url = copy_page
    revision.changeset.state = CLOSED[state]
    revision.changeset.save()
    before = _stored(revision)
    client.force_login(holder)

    page = _send(client, url, action)

    assert _stored(revision) == before
    # The whole page as the text of a failure takes many seconds.
    shown = 'This changeset is no longer open for editing.' in page
    assert shown


def test_the_holder_copies_into_an_open_change(copy_page, holder, client):
    """The page opens for the holder, and the ticked fields arrive."""
    revision, url = copy_page
    before = _stored(revision)
    client.force_login(holder)

    assert 'Copy Selected Values' in _send(client, url, 'page')
    assert _stored(revision) == before
    _send(client, url, 'copy')

    after = _stored(revision)
    assert {name for name in after if after[name] != before[name]} == {
      'notes', 'keywords', 'page_count'}
