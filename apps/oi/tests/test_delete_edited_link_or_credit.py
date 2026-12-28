"""A reprint link or credit that is edited and then deleted in one change."""
import pytest
from django.urls import reverse

from apps.gcd.models import (
    Creator, CreatorNameDetail, CreatorSignature, CreditType, Issue, Reprint)
from apps.oi import states
from apps.oi.models import (
    Changeset, CREDIT_TYPES, CTYPES, IssueCreditRevision, IssueRevision,
    ReprintRevision, StoryCreditRevision, StoryRevision)
from apps.oi.views import _do_reserve
from apps.stddata.models import Date, Script

pytestmark = pytest.mark.django_db


@pytest.fixture
def editor(client, any_indexer):
    """Return a client logged in as the holder of the change."""
    any_indexer.is_superuser = True
    any_indexer.save()
    client.force_login(any_indexer)
    return client


@pytest.fixture
def published(any_indexer):
    """Return an approved change, for the records that were there before."""
    return Changeset.objects.create(
      state=states.APPROVED, indexer=any_indexer, change_type=CTYPES['issue'])


@pytest.fixture
def link(any_added_story, any_indexer, editor, published):
    """Return a link in a change, from issue 901 to a sequence."""
    issue = any_added_story.issue
    origin = Issue.objects.create(number='901', sort_code=901,
                                  series=issue.series)
    ReprintRevision.objects.create(
      changeset=published, origin_issue=origin, target=any_added_story,
      target_issue=issue, notes='Old note').commit_to_display()
    changeset = _do_reserve(any_indexer, issue, 'issue')
    editor.post(reverse('reserve_reprint', kwargs={
      'reprint_id': Reprint.objects.get().id,
      'changeset_id': changeset.id}), {'edit_note_origin': ''})
    return changeset.reprintrevisions.get()


def _press(editor, revision, button):
    """Press a button of a link on the page with the reprint links."""
    response = editor.post(
      reverse('edit_reprint', kwargs={'id': revision.id}), {button: ''})
    assert response.status_code == 302


def _approve(changeset):
    """Approve a change."""
    changeset.state = states.REVIEWING
    changeset.approver = changeset.indexer
    changeset.save()
    changeset.approve()


def _move_to_issue(link):
    """Let the link come from issue 902."""
    link.origin_issue = Issue.objects.create(
      number='902', sort_code=902, series=link.origin_issue.series)


def _move_to_new_sequence(link):
    """Let the link go to a sequence that is added in the same change."""
    link.target_revision = StoryRevision.objects.create(
      changeset=link.changeset, issue=link.target_issue, sequence_number=9,
      title='Brand new', type=link.target.type, no_script=True,
      no_pencils=True, no_inks=True, no_colors=True, no_letters=True,
      no_editing=True)
    link.target = None


@pytest.mark.parametrize('flip', (False, True))
@pytest.mark.parametrize('move', (_move_to_issue, _move_to_new_sequence))
def test_deleted_link_loses_the_edits(link, editor, move, flip):
    """The history shows the link as it was on the site."""
    origin, target = link.origin_issue, link.target
    move(link)
    link.notes = 'New note'
    link.save()
    if flip:
        moved = link.origin, link.origin_revision, link.origin_issue
        _press(editor, link, 'flip_direction')
        link.refresh_from_db()
        assert (link.target, link.target_revision, link.target_issue) == moved
    _press(editor, link, 'delete')
    _approve(link.changeset)

    assert not Reprint.objects.exists()
    link = ReprintRevision.objects.get(id=link.id)
    assert (link.origin, link.origin_issue) == (None, origin)
    assert (link.target, link.target_issue) == (target, target.issue)
    page = editor.get(reverse(
      'compare', kwargs={'id': link.changeset_id})).content.decode()
    assert 'Old note' in page and '#901' in page
    assert 'New note' not in page and '#902' not in page


@pytest.fixture
def name():
    """Return the name of a creator."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    creator = Creator.objects.create(
      gcd_official_name='Some Artist', birth_date=Date.objects.create(),
      death_date=Date.objects.create())
    return CreatorNameDetail.objects.create(
      name='Some Artist', sort_name='Artist, Some', creator=creator,
      in_script=script)


def _credit(model, credit_type, name, changeset, **values):
    """Put a credit on the site."""
    model.objects.create(
      changeset=changeset, creator=name, credited_as='Old',
      credit_type=CreditType.objects.get_or_create(
        id=CREDIT_TYPES[credit_type],
        defaults={'name': credit_type, 'sort_code': 1})[0],
      **values).commit_to_display()


def test_deleted_sequence_credit_loses_the_edits(
  any_added_story, any_indexer, published, name):
    """No signature is made from an edit of a credit that is deleted."""
    _credit(StoryCreditRevision, 'script', name, published,
            story_revision=any_added_story.revisions.get())
    changeset = _do_reserve(any_indexer, any_added_story.issue, 'issue')
    changeset.storycreditrevisions.update(
      credited_as='New', is_signed=True, signed_as='Scrawl', deleted=True)
    _approve(changeset)

    assert changeset.storycreditrevisions.get().credited_as == 'Old'
    assert not CreatorSignature.objects.exists()
    assert not any_added_story.credits.filter(deleted=False).exists()


def test_deleted_issue_credit_loses_the_edits(
  any_added_issue, any_indexer, published, name):
    """The revision of the credit holds what was on the site."""
    _credit(IssueCreditRevision, 'editing', name, published,
            issue_revision=IssueRevision.objects.get(issue=any_added_issue))
    changeset = _do_reserve(any_indexer, any_added_issue, 'issue')
    changeset.issuecreditrevisions.update(credited_as='New', deleted=True)
    _approve(changeset)

    assert changeset.issuecreditrevisions.get().credited_as == 'Old'
    assert not any_added_issue.credits.filter(deleted=False).exists()


def test_credit_added_to_a_deleted_sequence_goes_with_it(
  any_added_story, any_indexer, editor, name):
    """A credit that was never on the site has no values to return to."""
    changeset = _do_reserve(any_indexer, any_added_story.issue, 'issue')
    sequence = changeset.storyrevisions.get()
    credit_type, _ = CreditType.objects.get_or_create(
      id=CREDIT_TYPES['script'], defaults={'name': 'script', 'sort_code': 1})
    StoryCreditRevision.objects.create(
      changeset=changeset, story_revision=sequence, creator=name,
      credit_type=credit_type)
    editor.post(reverse('toggle_delete_story_revision',
                        kwargs={'id': sequence.id}))
    _approve(changeset)

    any_added_story.refresh_from_db()
    assert any_added_story.deleted
    assert not StoryCreditRevision.objects.filter(creator=name).exists()
    assert not any_added_story.credits.exists()
