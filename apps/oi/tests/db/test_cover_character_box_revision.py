# -*- coding: utf-8 -*-


import pytest

from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import AnonymousUser, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.gcd.models.cover import VALID_BOX_COVER
from apps.gcd.models import (
    Character, CharacterNameDetail, CodeNumberType, Cover, CoverCharacterBox,
    Issue, Story,
    StoryCharacter, StoryType, Universe, STORY_TYPES)
from apps.gcd.models.story import CharacterRole
from apps.indexer.models import Indexer
from apps.oi.models import (
    BiblioEntryRevision, Changeset, CoverCharacterBoxRevision, CoverRevision,
    IssueRevision, PublisherCodeNumberRevision, RevisionLock,
    StoryCharacterRevision, StoryRevision, CTYPES,
    _get_revision_lock)
from apps.oi import states
from apps.oi.views import validate_changeset_revisions
from apps.gcd.templatetags.display import changed_story_list


# Three corners of a rectangle turned a quarter counterclockwise, for art
# printed sideways: x in 1/10000 of the width of the front, y in 1/10000 of
# its height; the scan is 400 x 615 pixels.
BOX_VALUES = {
    'top_left_x': 1000,
    'top_left_y': 6500,
    'top_right_x': 1000,
    'top_right_y': 2000,
    'bottom_left_x': 4000,
    'bottom_left_y': 6500,
    'scan_aspect': 15375,
}


def make_name(name, any_language):
    """
    Creates a character and returns its official name.
    """
    character = Character.objects.create(
        name=name,
        sort_name=name,
        disambiguation='',
        language=any_language,
        description='',
        notes='')
    return CharacterNameDetail.objects.create(
        name=name,
        sort_name=name,
        character=character,
        is_official_name=True)


def make_appearance(name_detail, any_added_story_rev, any_added_story):
    """
    Creates an approved appearance of the character name in the story.
    """
    appearance = StoryCharacter.objects.create(
        character=name_detail,
        story=any_added_story,
        notes='')
    StoryCharacterRevision.objects.create(
        changeset=any_added_story_rev.changeset,
        committed=True,
        story_character=appearance,
        character=name_detail,
        story_revision=any_added_story_rev,
        notes='')
    return appearance


def make_box(appearance, cover, changeset):
    """
    Creates an approved box of the appearance on the cover.
    """
    box = CoverCharacterBox.objects.create(
        story_character=appearance, cover=cover, **BOX_VALUES)
    CoverCharacterBoxRevision.objects.create(
        changeset=changeset,
        committed=True,
        cover_character_box=box,
        story_character_revision=appearance.revisions.get(),
        cover=cover,
        **BOX_VALUES)
    return box


def make_variant(issue, status):
    """
    Creates a variant of the issue with the variant cover status.
    """
    return Issue.objects.create(
        number=issue.number, series=issue.series,
        sort_code=issue.sort_code + status,
        publication_date=issue.publication_date, key_date=issue.key_date,
        variant_of=issue, variant_name='Variant %d' % status,
        variant_cover_status=status)


@pytest.fixture
def box_world(any_added_story_rev, any_added_story, any_language,
              any_indexer):
    """
    A cover sequence with an approved appearance of Alpha and its approved
    box on the issue cover, drawn on art printed sideways; a second
    appearance of Alpha with a box on the same cover; and a function
    opening a changeset that edits the first appearance.
    """
    cover_type = StoryType.objects.get(id=STORY_TYPES['cover'])
    for sequence in (any_added_story, any_added_story_rev):
        sequence.type = cover_type
        sequence.save()
    name_detail = make_name('Alpha', any_language)
    changeset = any_added_story_rev.changeset
    cover = Cover.objects.create(issue=any_added_story.issue)
    appearance = make_appearance(name_detail, any_added_story_rev,
                                 any_added_story)
    box = make_box(appearance, cover, changeset)
    other_box = make_box(
        make_appearance(name_detail, any_added_story_rev, any_added_story),
        cover, changeset)

    def editing_revisions():
        """An open change with the revisions of the sequence and appearance."""
        changeset = Changeset.objects.create(
            state=states.OPEN,
            indexer=any_indexer,
            change_type=CTYPES['issue'])
        story_revision = StoryRevision.clone(
            any_added_story, changeset=changeset)
        character_revision = StoryCharacterRevision.clone(
            appearance,
            changeset=changeset,
            story_revision=story_revision)
        return changeset, story_revision, character_revision

    return {
        'appearance': appearance,
        'cover': cover,
        'box': box,
        'other_box': other_box,
        'editing_revisions': editing_revisions,
    }


def edited_box(box_world):
    """
    Opens a changeset editing the first appearance and clones its box,
    returning the changeset, the sequence, appearance and box revisions.
    """
    changeset, story_revision, character_revision = \
        box_world['editing_revisions']()
    revision = CoverCharacterBoxRevision.clone(
        box_world['box'],
        changeset=changeset,
        story_character_revision=character_revision)
    return changeset, story_revision, character_revision, revision


def commit_again(revision):
    """
    Commits the box revision read again from the database, as
    Changeset.approve does after the appearance, sequence and covers.
    """
    revision.refresh_from_db()
    revision.commit_to_display()


def move_box(revision):
    """
    Draws the box of the revision again a little to the right.
    """
    for name in ('top_left_x', 'top_right_x', 'bottom_left_x'):
        setattr(revision, name, getattr(revision, name) + 100)
    revision.save()


def issue_changeset(issue, indexer, delete=False):
    """
    Reserves the issue as the reservation view does: the issue is locked
    and cloned, then its dependent objects are locked and cloned.
    """
    changeset = Changeset.objects.create(
        state=states.UNRESERVED if delete else states.OPEN,
        indexer=indexer,
        change_type=CTYPES['issue'])
    _get_revision_lock(issue, changeset=changeset)
    revision = IssueRevision.clone(issue, changeset)
    if delete:
        revision.deleted = True
        revision.save()
    revision._create_dependent_revisions(delete=delete)
    return changeset


def box_locks(*boxes):
    """
    The revision locks held on the boxes.
    """
    return RevisionLock.objects.filter(
        content_type=ContentType.objects.get_for_model(CoverCharacterBox),
        object_id__in=[box.id for box in boxes])


@pytest.mark.django_db
def test_commit_adds_box_to_appearance(box_world, any_added_story_rev,
                                       any_added_story, any_language):
    """An added box is linked to the appearance and the cover."""
    other = make_appearance(make_name('Beta', any_language),
                            any_added_story_rev, any_added_story)
    changeset, story_revision, _ = box_world['editing_revisions']()
    character_revision = StoryCharacterRevision.clone(
        other, changeset=changeset, story_revision=story_revision)
    scan_date = timezone.now()
    revision = CoverCharacterBoxRevision.objects.create(
        changeset=changeset,
        story_character_revision=character_revision,
        cover=box_world['cover'],
        scan_date=scan_date,
        **BOX_VALUES)

    revision.commit_to_display()

    box = other.cover_boxes.get()
    assert revision.cover_character_box == box
    assert box.cover == box_world['cover']
    for field, value in BOX_VALUES.items():
        assert getattr(box, field) == value
    assert box.scan_date == scan_date


@pytest.mark.django_db
def test_commit_links_box_to_appearance_added_in_same_change(
      box_world, any_added_story, any_language):
    """A box can point to an appearance added in the same changeset."""
    changeset, story_revision, _ = box_world['editing_revisions']()
    character_revision = StoryCharacterRevision.objects.create(
        changeset=changeset,
        character=make_name('Gamma', any_language),
        story_revision=story_revision,
        notes='')
    revision = CoverCharacterBoxRevision.objects.create(
        changeset=changeset,
        story_character_revision=character_revision,
        cover=box_world['cover'],
        **BOX_VALUES)

    # As in Changeset.approve, the appearance is committed first and the
    # box revision is read again from the database.
    character_revision.commit_to_display()
    commit_again(revision)

    appearance = character_revision.story_character
    assert appearance.story == any_added_story
    assert revision.cover_character_box.story_character == appearance


@pytest.mark.django_db
def test_commit_edits_cloned_box(box_world):
    """A cloned box keeps its appearance and takes the edited values."""
    _, _, character_revision, revision = edited_box(box_world)
    assert revision.story_character_revision == character_revision
    assert revision.previous_revision is not None
    assert revision.top_left_y == 6500
    assert revision.scan_aspect == 15375
    # Redrawn upright on a new scan.
    revision.top_left_y = 2000
    revision.top_right_x = 4000
    revision.bottom_left_x = 1000
    revision.scan_aspect = 15000
    revision.save()

    revision.commit_to_display()

    box = CoverCharacterBox.objects.get(id=box_world['box'].id)
    assert (box.top_left_x, box.top_left_y, box.top_right_x,
            box.top_right_y, box.bottom_left_x,
            box.bottom_left_y) == (1000, 2000, 4000, 2000, 1000, 6500)
    assert box.scan_aspect == 15000
    assert box.story_character == box_world['appearance']
    assert box.cover == box_world['cover']


@pytest.mark.django_db
def test_commit_deletes_removed_box(box_world):
    """A removed box is deleted."""
    box_id = box_world['box'].id
    _, _, _, revision = edited_box(box_world)
    revision.deleted = True
    revision.save()

    revision.commit_to_display()

    assert not CoverCharacterBox.objects.filter(id=box_id).exists()
    assert revision.committed is True
    assert revision.cover_character_box is None


@pytest.mark.django_db
def test_commit_deletes_box_of_deleted_appearance(box_world):
    """
    The appearance is only marked as deleted, so its box is deleted
    explicitly.
    """
    box_id = box_world['box'].id
    _, _, character_revision, revision = edited_box(box_world)
    character_revision.deleted = True
    character_revision.save()

    character_revision.commit_to_display()
    commit_again(revision)

    box_world['appearance'].refresh_from_db()
    assert box_world['appearance'].deleted is True
    assert not CoverCharacterBox.objects.filter(id=box_id).exists()
    assert revision.deleted is True
    assert revision.committed is True


@pytest.mark.django_db
def test_commit_deletes_box_of_deleted_sequence(box_world):
    """A deleted sequence takes the boxes of its appearances along."""
    box_id = box_world['box'].id
    _, story_revision, _, revision = edited_box(box_world)
    # Only the sequence is marked, to check the rule of the sequence.
    story_revision.deleted = True
    story_revision.save()

    commit_again(revision)

    assert not CoverCharacterBox.objects.filter(id=box_id).exists()


@pytest.mark.django_db
def test_commit_deletes_box_of_sequence_no_longer_cover(box_world):
    """A sequence changed away from the cover type loses its boxes."""
    box_id = box_world['box'].id
    _, story_revision, _, revision = edited_box(box_world)
    story_revision.type = StoryType.objects.get(
        id=STORY_TYPES['comic story'])
    story_revision.save()

    commit_again(revision)

    assert not CoverCharacterBox.objects.filter(id=box_id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('changed', ['character', 'universe'])
def test_commit_keeps_box_following_its_appearance(
      box_world, any_language, changed):
    """
    An appearance changed to another character or universe keeps its
    box, which goes with it to its new character pages.
    """
    _, _, character_revision, revision = edited_box(box_world)
    if changed == 'character':
        character_revision.character = make_name('Beta', any_language)
    else:
        character_revision.universe = Universe.objects.create(
            multiverse='', name='Second Earth', designation='Earth-2',
            description='', notes='')
    character_revision.save()

    character_revision.commit_to_display()
    commit_again(revision)

    box = CoverCharacterBox.objects.get(id=box_world['box'].id)
    assert box.story_character == box_world['appearance']
    assert box.story_character.character == character_revision.character
    assert box.story_character.universe == character_revision.universe


@pytest.mark.django_db
def test_commit_keeps_box_on_other_name_role_or_flashback(box_world):
    """
    Another name of the same character, a role, a flashback or notes keep
    the box of the appearance.
    """
    _, _, character_revision, revision = edited_box(box_world)
    character = character_revision.character.character
    character_revision.character = CharacterNameDetail.objects.create(
        name='Alpha Prime', sort_name='Alpha Prime', character=character)
    character_revision.role = CharacterRole.objects.create(
        name='Test role', sort_code=99999)
    character_revision.is_flashback = True
    character_revision.notes = 'as a child'
    character_revision.save()

    character_revision.commit_to_display()
    commit_again(revision)

    assert CoverCharacterBox.objects.filter(
        id=box_world['box'].id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('target', ['variant', 'other issue'])
def test_commit_deletes_box_of_sequence_moved_to_variant(box_world, target):
    """
    A cover sequence moved to a variant, or to another issue as a change
    of two issues does, is no longer shown on the cover of the issue, so
    its boxes there are deleted.
    """
    box_id = box_world['box'].id
    _, story_revision, _, revision = edited_box(box_world)
    issue = story_revision.issue
    if target == 'variant':
        story_revision.issue = make_variant(issue, 2)
    else:
        story_revision.issue = Issue.objects.create(
            number='99', series=issue.series, sort_code=issue.sort_code + 99,
            publication_date=issue.publication_date, key_date=issue.key_date)
    story_revision.save()

    commit_again(revision)

    assert not CoverCharacterBox.objects.filter(id=box_id).exists()


@pytest.mark.django_db
def test_issue_deletion_clones_boxes_as_deleted(box_world,
                                                any_indexer):
    """
    Deleting the issue clones the boxes of its cover sequence as deleted,
    with their locks, and their commit deletes them.
    """
    boxes = (box_world['box'], box_world['other_box'])
    changeset = issue_changeset(box_world['cover'].issue, any_indexer,
                                delete=True)

    revisions = changeset.covercharacterboxrevisions.all()
    assert {revision.cover_character_box for revision in revisions} == \
        set(boxes)
    assert all(revision.deleted for revision in revisions)
    assert box_locks(*boxes).filter(changeset=changeset).count() == 2

    for revision in revisions:
        revision.commit_to_display()

    assert not CoverCharacterBox.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('removed', ['box', 'appearance'])
def test_commit_of_box_added_and_removed_only_marks_it(box_world,
                                                       removed):
    """
    A box added and removed in the same changeset, by itself or with its
    appearance, writes nothing; the revision is only marked as committed.
    """
    changeset, _, character_revision = box_world['editing_revisions']()
    revision = CoverCharacterBoxRevision.objects.create(
        changeset=changeset,
        story_character_revision=character_revision,
        cover=box_world['cover'],
        deleted=removed == 'box',
        **BOX_VALUES)
    if removed == 'appearance':
        character_revision.deleted = True
        character_revision.save()

    commit_again(revision)

    assert revision.committed is True
    assert revision.deleted is True
    assert revision.cover_character_box is None
    assert CoverCharacterBox.objects.count() == 2


@pytest.mark.django_db
def test_commit_keeps_box_on_replaced_scan(box_world):
    """
    A replaced scan keeps the box, left out of the character page until
    it is saved on the new scan.
    """
    cover = box_world['cover']
    cover.last_upload = timezone.now()
    cover.save()
    _, _, _, revision = edited_box(box_world)

    commit_again(revision)

    box = CoverCharacterBox.objects.get(id=box_world['box'].id)
    assert box.scan_date != cover.last_upload


@pytest.mark.django_db
@pytest.mark.parametrize('field, kept', [
    ('deleted', False), ('limit_display', True)])
def test_commit_of_box_on_hidden_cover(box_world, field, kept):
    """
    A cover with a limited display only hides its boxes, so they are kept.
    A deleted scan does not come back, so the boxes of a deleted cover go
    when a change that holds them is approved.
    """
    cover = box_world['cover']
    setattr(cover, field, True)
    cover.save()
    _, _, _, revision = edited_box(box_world)

    commit_again(revision)

    assert CoverCharacterBox.objects.filter(
        id=box_world['box'].id).exists() == kept


@pytest.mark.django_db
def test_reservation_locks_boxes_and_discard_frees_them(box_world,
                                                        any_indexer):
    """
    Reserving the issue clones the boxes of the cover sequence with their
    locks; discarding the changeset frees them for the next reservation.
    """
    boxes = (box_world['box'], box_world['other_box'])
    issue = box_world['cover'].issue
    changeset = issue_changeset(issue, any_indexer)
    revisions = changeset.covercharacterboxrevisions.all()
    assert {revision.cover_character_box for revision in revisions} == \
        set(boxes)
    assert box_locks(*boxes).filter(changeset=changeset).count() == 2

    changeset.discard(any_indexer)

    assert not box_locks(*boxes).exists()
    assert not changeset.covercharacterboxrevisions.exclude(
        committed=False).exists()
    second_changeset = issue_changeset(issue, any_indexer)
    assert second_changeset.covercharacterboxrevisions.count() == 2


@pytest.mark.django_db
def test_reservation_needs_the_locks_of_the_boxes(box_world, any_indexer):
    """
    A box locked by another change stops the reservation of its issue,
    which would otherwise edit it twice.
    """
    other = Changeset.objects.create(
        state=states.OPEN, indexer=any_indexer, change_type=CTYPES['issue'])
    _get_revision_lock(box_world['box'], changeset=other)

    with pytest.raises(IntegrityError):
        issue_changeset(box_world['cover'].issue, any_indexer)


@pytest.mark.django_db
def test_approval_commits_cloned_boxes_after_appearances(box_world,
                                                         any_indexer):
    """
    Approving frees the locks of the boxes and commits them after the
    appearances: the box of a removed appearance is deleted, the other
    keeps its values, and the cloned boxes can be reserved again.
    """
    issue = box_world['cover'].issue
    changeset = issue_changeset(issue, any_indexer)
    other_appearance = changeset.storycharacterrevisions.get(
        story_character=box_world['other_box'].story_character)
    other_appearance.deleted = True
    other_appearance.save()
    approver = User.objects.create_user('box_approver',
                                        password='box_approver')
    Indexer.objects.create(user=approver,
                           country=any_indexer.indexer.country)
    changeset.approver = approver
    changeset.state = states.REVIEWING
    changeset.save()

    changeset.approve(notes='')

    box = CoverCharacterBox.objects.get()
    assert box == box_world['box']
    assert box.top_left_y == 6500
    assert not box_locks(box).exists()
    assert set(changeset.covercharacterboxrevisions.values_list(
        'committed', 'deleted')) == {(True, False), (True, True)}
    assert issue_changeset(issue, any_indexer)\
        .covercharacterboxrevisions.get().previous_revision.changeset \
        == changeset


@pytest.mark.django_db
def test_points_of_changeset_with_only_box_changes(box_world):
    """
    A changeset changing only boxes is worth one point for the sequence,
    however many boxes changed, added or removed, as its characters are.
    """
    changeset, story_revision, _, revision = edited_box(box_world)
    changeset.calculate_imps()
    assert changeset.imps == 0

    revision.top_left_x = 1100
    revision.save()
    other_appearance = StoryCharacterRevision.clone(
        box_world['other_box'].story_character,
        changeset=changeset,
        story_revision=story_revision)
    removed = CoverCharacterBoxRevision.clone(
        box_world['other_box'],
        changeset=changeset,
        story_character_revision=other_appearance)
    removed.deleted = True
    removed.save()

    changeset.calculate_imps()
    assert changeset.imps == 1

    # Only the removed box left: still one point, so the change can be
    # submitted.
    revision.top_left_x = box_world['box'].top_left_x
    revision.save()
    changeset.calculate_imps()
    assert changeset.imps == 1

    # A removed box is no deletion of the whole change: the other changes
    # of the sequence count as well.
    imps = story_revision.calculate_imps()
    story_revision.title = 'Another title'
    story_revision.save()
    changeset.calculate_imps()
    assert changeset.imps > imps


@pytest.mark.django_db
def test_compare_changes_detects_box_change(box_world):
    """
    The comparison of the sequence notes a changed box and lists the
    boxes for the table; a box added and removed is left out.
    """
    changeset, story_revision, character_revision, revision = \
        edited_box(box_world)
    story_revision.compare_changes()
    assert story_revision.changed['cover_boxes'] is False
    assert [box_revision.id for box_revision
            in story_revision.cover_box_revisions] == [revision.id]

    move_box(revision)
    CoverCharacterBoxRevision.objects.create(
        changeset=changeset,
        story_character_revision=character_revision,
        cover=Cover.objects.create(issue=box_world['cover'].issue),
        deleted=True,
        **BOX_VALUES)
    story_revision.compare_changes()

    assert story_revision.changed['cover_boxes'] is True
    assert story_revision.is_changed is True
    box_revision, = story_revision.cover_box_revisions
    assert box_revision.id == revision.id
    assert box_revision.is_changed is True
    assert box_revision.changed['top_left_x'] is True
    assert box_revision.is_removed is False


@pytest.mark.django_db
def test_compare_changes_shows_box_going_with_appearance(box_world):
    """A box of a removed appearance is shown as removed."""
    _, story_revision, character_revision, revision = \
        edited_box(box_world)
    character_revision.deleted = True
    character_revision.save()

    story_revision.compare_changes()

    box_revision, = story_revision.cover_box_revisions
    assert box_revision.is_removed is True
    assert box_revision.is_changed is True
    assert story_revision.changed['cover_boxes'] is True


@pytest.mark.django_db
def test_compare_changes_shows_box_of_sequence_leaving_its_cover(box_world):
    """
    A cover sequence moved to a variant leaves the cover of the base issue:
    the approver sees that the box goes on approval.
    """
    _, story_revision, _, revision = edited_box(box_world)
    story_revision.issue = make_variant(story_revision.issue, 2)
    story_revision.save()

    story_revision.compare_changes()

    box_revision, = story_revision.cover_box_revisions
    assert box_revision.is_removed is True
    assert box_revision.is_changed is True
    assert story_revision.changed['cover_boxes'] is True


@pytest.mark.django_db
def test_compare_of_sequence_shows_box_table(box_world):
    """
    The comparison of the sequence shows the boxes with their cut-outs,
    the changed one highlighted.
    """
    changeset, story_revision, _, revision = edited_box(box_world)
    move_box(revision)
    request = RequestFactory().get('/')
    request.user = AnonymousUser()

    html = render_to_string('oi/bits/compare_story.html', {
        'story_revision': story_revision,
        'changeset': changeset,
        'states': states,
        'CTYPES': CTYPES,
        'user': request.user,
    }, request=request)

    assert 'Cut-out before' in html
    assert 'Cut-out after' in html
    assert 'comparison_highlight' in html
    # The cut-outs before and after the change, at the large size.
    assert html.count('aria-label="Alpha on the cover of %s"'
                      % box_world['cover'].issue.full_name()) == 2
    assert html.count('<svg class="max-w-full" width="200" ') == 2
    # The cover with the box numbered as in the table.
    assert html.count('with the marked characters"') == 1
    assert html.count('paint-order="stroke">1</text>') == 1


@pytest.mark.django_db
@pytest.mark.parametrize('change_type', sorted(CTYPES.items()))
def test_changesets_with_appearances_commit_their_boxes(
      change_type, any_indexer, any_added_issue):
    """
    Every kind of change holding revisions of appearances also commits
    their boxes, else a cloned box would stay locked for ever.  An issue
    being added holds no boxes: its sequences have no issue yet, and
    boxes can only be marked on the cover of an existing issue.
    """
    name, value = change_type
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=any_indexer, change_type=value)
    if name in ('issue_add', 'issue_bulk'):
        # The kind holding appearances: one variant added.
        IssueRevision.objects.create(
            changeset=changeset, series=any_added_issue.series, number='1v',
            variant_of=any_added_issue)

    # The unknown kind has no revisions.
    models = {queryset.model
              for queryset in changeset._revision_sets() or ()}

    if name in ('issue_add', 'issue_bulk'):
        assert StoryCharacterRevision in models
        assert CoverCharacterBoxRevision not in models
    elif StoryCharacterRevision in models:
        assert CoverCharacterBoxRevision in models


def issue_in_change(issue, changeset):
    """
    The revision of the issue in the change, cloned from its approved
    revision as reserving does, so that only what the change edits counts
    as edited.  An issue made by a test gets an approved revision first.
    """
    if not issue.revisions.filter(committed=True).exists():
        IssueRevision.objects.create(
            changeset=Changeset.objects.create(
                state=states.APPROVED, indexer=changeset.indexer,
                change_type=CTYPES['issue']),
            committed=True, issue=issue, series=issue.series,
            number=issue.number, variant_of=issue.variant_of,
            variant_name=issue.variant_name,
            variant_cover_status=issue.variant_cover_status)
    return IssueRevision.clone(issue, changeset)


def moving_change(box_world, any_indexer, change_type='two_issues'):
    """
    An open change of two issues, or adding a variant, holding the issue of
    the cover and its cover sequence, with the first box cloned; returns
    the change, the sequence and the box revision.
    """
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=any_indexer,
        change_type=CTYPES[change_type])
    issue_in_change(box_world['cover'].issue, changeset)
    story_revision = StoryRevision.clone(box_world['appearance'].story,
                                         changeset)
    revision = CoverCharacterBoxRevision.clone(
        box_world['box'], changeset=changeset,
        story_character_revision=StoryCharacterRevision.clone(
          box_world['appearance'], changeset=changeset,
          story_revision=story_revision))
    return changeset, story_revision, revision


def other_issue(changeset, issue, status=None):
    """
    The other issue of the change: a new issue of the series, or a variant
    of the issue with the variant cover status, and its revision.
    """
    other = Issue.objects.create(
        number='9', series=issue.series, sort_code=issue.sort_code + 50,
        variant_of=issue if status else None,
        variant_name='Variant' if status else '',
        variant_cover_status=status or 0)
    issue_in_change(other, changeset)
    return other


def preview_and_result(revision, approve):
    """
    Whether the comparison shows the box as removed, and whether the
    approval removes it, after approve has committed the covers, issues
    and sequences of the change as Changeset.approve does before boxes.
    """
    box_id = revision.cover_character_box_id
    revision.refresh_from_db()
    revision.compare_changes()
    preview = revision.is_removed
    approve()
    commit_again(revision)
    return preview, not CoverCharacterBox.objects.filter(id=box_id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('target, removed', [
    ('other issue', True), ('variant 1', True), ('variant 2', False),
    ('variant 3', True)])
def test_cover_moved_in_the_change(box_world, any_indexer, target, removed):
    """
    A cover moved to the other issue of the change keeps its boxes only on
    a variant of their issue with only a scan difference.  The comparison
    shows what the approval does.
    """
    changeset, _, revision = moving_change(box_world, any_indexer)
    cover = box_world['cover']
    status = int(target[-1]) if target.startswith('variant') else None
    other = other_issue(changeset, cover.issue, status)
    CoverRevision.objects.create(changeset=changeset, cover=cover,
                                 issue=cover.issue)

    def approve():
        """The cover goes to the other issue."""
        cover.issue = other
        cover.save()

    assert preview_and_result(revision, approve) == (removed, removed)


@pytest.mark.django_db
@pytest.mark.parametrize('status, removed', [(2, False), (3, True)])
def test_variant_changed_in_the_change(box_world, any_indexer, status,
                                       removed):
    """
    A box on the cover of a scan variant goes when the change makes the
    variant one with other art, and the comparison says so.
    """
    issue = box_world['cover'].issue
    variant = Issue.objects.create(
        number='9', series=issue.series, sort_code=issue.sort_code + 50,
        variant_of=issue, variant_name='Variant', variant_cover_status=2)
    box = make_box(box_world['appearance'], Cover.objects.create(
        issue=variant), box_world['appearance'].revisions.get().changeset)
    changeset, _, _ = moving_change(box_world, any_indexer)
    variant_revision = issue_in_change(variant, changeset)
    variant_revision.variant_cover_status = status
    variant_revision.save()
    revision = CoverCharacterBoxRevision.clone(
        box, changeset=changeset,
        story_character_revision=changeset.storycharacterrevisions.get())

    def approve():
        """The variant gets its new status."""
        variant.variant_cover_status = status
        variant.save()

    assert preview_and_result(revision, approve) == (removed, removed)


@pytest.mark.django_db
@pytest.mark.parametrize('with_cover, issue_status', [
    (False, 3), (True, 3), (False, 2)])
def test_sequence_moved_to_a_variant_added_in_the_change(
      box_world, any_indexer, with_cover, issue_status):
    """
    A cover sequence moved to a variant added in the change leaves the
    cover of its issue, unless that cover moves with it.  The variant has
    no issue before approval, and the comparison says the same, also when
    the issue, not a variant, has the variant cover status of a scan
    variant, as imported data can.
    """
    cover = box_world['cover']
    issue = cover.issue
    issue.variant_cover_status = issue_status
    issue.save()
    changeset, story_revision, revision = moving_change(
        box_world, any_indexer, 'variant_add')
    added = IssueRevision.objects.create(
        changeset=changeset, series=issue.series, number=issue.number,
        variant_of=issue, variant_name='Added',
        variant_cover_status=2)
    story_revision.issue = None
    story_revision.save()
    if with_cover:
        CoverRevision.objects.create(changeset=changeset, cover=cover,
                                     issue=issue)

    def approve():
        """The variant is added, the sequence and the cover go to it."""
        variant = Issue.objects.create(
            number=issue.number, series=issue.series,
            sort_code=issue.sort_code + 60, variant_of=issue,
            variant_name='Added', variant_cover_status=2)
        added.issue = variant
        added.committed = True
        added.save()
        story = story_revision.story
        story.issue = variant
        story.save()
        story_revision.committed = True
        story_revision.save()
        if with_cover:
            cover.issue = variant
            cover.save()

    assert preview_and_result(revision, approve) == (not with_cover,
                                                     not with_cover)


@pytest.mark.django_db
def test_box_hidden_by_another_change_stays(box_world, any_indexer):
    """
    A cover moved away by another change hides its boxes; editing the
    issue later neither removes them nor counts them as changes, and they
    are shown again once the cover is back.
    """
    cover = box_world['cover']
    issue = cover.issue
    cover.issue = Issue.objects.create(
        number='99', series=issue.series, sort_code=issue.sort_code + 99)
    cover.save()
    changeset = issue_changeset(issue, any_indexer)
    story_revision = changeset.storyrevisions.get()
    story_revision.compare_changes()
    assert story_revision.changed['cover_boxes'] is False
    changeset.calculate_imps()
    assert changeset.imps == 0
    approver = User.objects.create_user('move_approver',
                                        password='move_approver')
    Indexer.objects.create(user=approver,
                           country=any_indexer.indexer.country)
    changeset.approver = approver
    changeset.state = states.REVIEWING
    changeset.save()

    changeset.approve(notes='')

    assert CoverCharacterBox.objects.count() == 2
    assert not box_locks(box_world['box'], box_world['other_box']).exists()
    assert not CoverCharacterBox.objects.filter(VALID_BOX_COVER).exists()
    cover.issue = issue
    cover.save()
    assert CoverCharacterBox.objects.filter(VALID_BOX_COVER).count() == 2


@pytest.mark.django_db
def test_box_drawn_on_a_cover_taken_away_before_approval(box_world,
                                                         any_indexer):
    """
    A box drawn in the change on the cover of a scan variant, which another
    change makes a variant with other art before the approval, would start
    hidden: it is not written and, as a box added and removed in the same
    change, it is left out of the comparison and counts no point.  Nothing
    in the change itself moves the sequence or the cover.
    """
    issue = box_world['cover'].issue
    variant = make_variant(issue, 2)
    changeset = issue_changeset(issue, any_indexer)
    revision = CoverCharacterBoxRevision.objects.create(
        changeset=changeset,
        story_character_revision=changeset.storycharacterrevisions.get(
          story_character=box_world['appearance']),
        cover=Cover.objects.create(issue=variant), **BOX_VALUES)
    variant.variant_cover_status = 3
    variant.save()

    revision.compare_changes()
    assert revision.is_removed is True
    story_revision = changeset.storyrevisions.get()
    story_revision.compare_changes()
    assert revision.id not in [box_revision.id for box_revision
                               in story_revision.cover_box_revisions]
    assert story_revision.changed['cover_boxes'] is False
    commit_again(revision)

    assert revision.cover_character_box is None
    assert not CoverCharacterBox.objects.filter(cover__issue=variant).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['variant added', 'other issue edited'])
def test_box_hidden_by_another_change_stays_in_a_change_of_two_issues(
      box_world, any_indexer, change):
    """
    A box hidden by another change, here on a scan variant made one with
    other art, stays as it is in a change adding a variant to its issue or
    changing the variant fields of another issue: only a change of the
    issue of its cover can take it off.  It counts as no change.
    """
    issue = box_world['cover'].issue
    variant = make_variant(issue, 2)
    box = make_box(box_world['appearance'],
                   Cover.objects.create(issue=variant),
                   box_world['appearance'].revisions.get().changeset)
    variant.variant_cover_status = 3
    variant.save()
    changeset, story_revision, _ = moving_change(
        box_world, any_indexer,
        'variant_add' if change == 'variant added' else 'two_issues')
    if change == 'variant added':
        IssueRevision.objects.create(
            changeset=changeset, series=issue.series, number=issue.number,
            variant_of=issue, variant_name='Added', variant_cover_status=2)
    else:
        other_revision = changeset.issuerevisions.get(
            issue=other_issue(changeset, issue, 2))
        other_revision.variant_cover_status = 3
        other_revision.save()
    revision = CoverCharacterBoxRevision.clone(
        box, changeset=changeset,
        story_character_revision=changeset.storycharacterrevisions.get())

    story_revision.compare_changes()
    assert story_revision.changed['cover_boxes'] is False
    assert preview_and_result(revision, lambda: None) == (False, False)


@pytest.mark.django_db
def test_box_on_deleted_cover_goes_when_its_sequence_moves(box_world,
                                                           any_indexer):
    """
    A deleted scan does not come back: a change of two issues that holds a
    box of a deleted cover and moves its sequence to the other issue
    removes the box, and the comparison shows it as removed.
    """
    cover = box_world['cover']
    cover.deleted = True
    cover.save()
    changeset, story_revision, revision = moving_change(box_world,
                                                        any_indexer)
    other = other_issue(changeset, cover.issue)
    story_revision.issue = other
    story_revision.save()

    def approve():
        """The sequence goes to the other issue."""
        story = story_revision.story
        story.issue = other
        story.save()
        story_revision.committed = True
        story_revision.save()

    assert preview_and_result(revision, approve) == (True, True)


@pytest.mark.django_db
def test_history_shows_box_as_approved_after_later_cover_move(
      box_world, any_indexer, any_added_story_rev, any_added_story,
      any_language):
    """
    The comparison of an approved change shows its boxes as they were
    approved, a changed one and an added one, also after a later change
    moved the cover to another issue.
    """
    issue = box_world['cover'].issue
    beta = make_appearance(make_name('Beta', any_language),
                           any_added_story_rev, any_added_story)
    changeset = issue_changeset(issue, any_indexer)
    revision = changeset.covercharacterboxrevisions.get(
        cover_character_box=box_world['box'])
    move_box(revision)
    added = CoverCharacterBoxRevision.objects.create(
        changeset=changeset, cover=box_world['cover'],
        story_character_revision=changeset.storycharacterrevisions.get(
          story_character=beta), **BOX_VALUES)
    approver = User.objects.create_user('history_approver',
                                        password='history_approver')
    Indexer.objects.create(user=approver,
                           country=any_indexer.indexer.country)
    changeset.approver = approver
    changeset.state = states.REVIEWING
    changeset.save()
    changeset.approve(notes='')
    cover = box_world['cover']
    cover.issue = Issue.objects.create(
        number='99', series=issue.series, sort_code=issue.sort_code + 99)
    cover.save()

    story_revision = changeset.storyrevisions.get()
    story_revision.compare_changes()

    shown = {box_revision.id: box_revision
             for box_revision in story_revision.cover_box_revisions}
    for box_revision in (revision, added):
        assert shown[box_revision.id].is_removed is False
        assert shown[box_revision.id].is_changed is True


@pytest.mark.django_db
def test_compare_numbers_boxes_on_two_covers(box_world):
    """
    Boxes on the issue cover and on a scan variant are drawn on their own
    covers, numbered as in the table of the comparison.
    """
    changeset, story_revision, character_revision, revision = \
        edited_box(box_world)
    variant_cover = Cover.objects.create(
        issue=make_variant(box_world['cover'].issue, 2))
    CoverCharacterBoxRevision.objects.create(
        changeset=changeset, story_character_revision=character_revision,
        cover=variant_cover, **BOX_VALUES)
    move_box(revision)

    story_revision.compare_changes()
    tags = story_revision.cover_box_tags()

    assert [box.cover for box in story_revision.cover_box_revisions] == \
        [box_world['cover'], variant_cover]
    assert len(tags) == 2
    assert 'paint-order="stroke">1</text>' in tags[0]
    assert 'paint-order="stroke">2</text>' in tags[1]


def _compare_rows(story_revision, changeset):
    """
    The rows of the table of boxes in the comparison of the sequence, each
    as its class and the contents of its cells.
    """
    html = render_to_string('oi/bits/compare_story.html', {
        'story_revision': story_revision,
        'changeset': changeset,
        'states': states,
        'CTYPES': CTYPES,
        'user': AnonymousUser(),
    }, request=RequestFactory().get('/'))
    if 'Cut-out after' not in html:
        return None
    table = html.split('Cut-out after')[1]\
        .split('</table>')[0]
    rows = []
    for row in table.split('<tr')[1:]:
        row_class = ' '.join(row.split('class="')[1].split('"')[0].split())
        cells = [cell.split('</td>')[0].strip()
                 for cell in row.split('<td>')[1:]]
        rows.append((row_class, cells))
    return rows


@pytest.mark.django_db
def test_other_revisions_in_the_compare_show_no_box_table(box_world):
    """
    The compare of a sequence also serves code numbers and bibliographic
    entries: they show no table of boxes, even when the sequence of the
    change has a changed box.
    """
    changeset, story_revision, _, revision = edited_box(box_world)
    move_box(revision)
    code_number = PublisherCodeNumberRevision.objects.create(
        changeset=changeset, number='123',
        number_type=CodeNumberType.objects.create(name='Some Type'),
        issue_revision=IssueRevision.clone(
            data_object=box_world['cover'].issue, changeset=changeset))
    # as the add_story view makes the entry of a sequence
    entry = BiblioEntryRevision(storyrevision_ptr=story_revision)
    entry.__dict__.update(story_revision.__dict__)
    entry.save()

    assert _compare_rows(story_revision, changeset)
    assert _compare_rows(code_number, changeset) is None
    assert _compare_rows(entry, changeset) is None


@pytest.mark.django_db
def test_compare_table_shows_each_change(box_world, any_added_story_rev,
                                         any_added_story, any_language):
    """
    The table is left out without a changed box.  A removed box shows its
    cut-out before only, an added one after only, each in its colour.
    """
    changeset, story_revision, _, revision = edited_box(box_world)
    story_revision.compare_changes()
    assert _compare_rows(story_revision, changeset) is None

    revision.deleted = True
    revision.save()
    other = make_appearance(make_name('Beta', any_language),
                            any_added_story_rev, any_added_story)
    CoverCharacterBoxRevision.objects.create(
        changeset=changeset, cover=box_world['cover'],
        story_character_revision=StoryCharacterRevision.clone(
          other, changeset=changeset, story_revision=story_revision),
        **BOX_VALUES)
    story_revision.compare_changes()

    removed, added = _compare_rows(story_revision, changeset)
    # Only the box kept after the change is drawn on the cover.
    tag, = story_revision.cover_box_tags()
    assert 'paint-order="stroke">2</text>' in tag
    assert 'paint-order="stroke">1</text>' not in tag
    assert removed[0].endswith('deleted')
    assert '<svg' in removed[1][2] and removed[1][3] == ''
    assert added[0].endswith('added')
    assert added[1][2] == '' and '<svg' in added[1][3]


@pytest.mark.django_db
def test_reservation_reads_boxes_only_of_cover_sequences(box_world,
                                                         any_indexer):
    """
    Reserving an issue reads the boxes of the characters of its cover
    sequence only, not those of other sequences, which have none.
    """
    story = box_world['appearance'].story
    story.type = StoryType.objects.get(id=STORY_TYPES['comic story'])
    story.save()

    with CaptureQueriesContext(connection) as queries:
        changeset = issue_changeset(box_world['cover'].issue, any_indexer)

    assert not [query for query in queries.captured_queries
                if 'gcd_cover_character_box' in query['sql']]
    assert changeset.storycharacterrevisions.count() == 2
    assert not changeset.covercharacterboxrevisions.exists()


@pytest.mark.django_db
def test_change_lists_name_the_changed_boxes(box_world):
    """
    The list of changes of a sequence names the boxes when only they
    changed, as the queues and the history show it.
    """
    changeset, story_revision, _, revision = edited_box(box_world)
    IssueRevision.objects.create(changeset=changeset,
                                 issue=story_revision.issue,
                                 series=story_revision.issue.series)
    assert 'Characters marked on cover' not in changed_story_list(changeset)

    move_box(revision)

    assert 'Characters marked on cover' in changed_story_list(changeset)


@pytest.mark.django_db
def test_compare_flags_cut_outs_on_an_older_scan(box_world):
    """
    A cut-out drawn on a scan replaced since is drawn on the current scan,
    so the comparison says that it was drawn on an older scan.
    """
    cover = box_world['cover']
    cover.last_upload = timezone.now()
    cover.save()
    changeset, story_revision, _, revision = edited_box(box_world)
    move_box(revision)
    story_revision.compare_changes()

    row, = _compare_rows(story_revision, changeset)

    assert 'Drawn on an older scan' in row[1][2]
    assert 'Drawn on an older scan' in row[1][3]

    revision.scan_date = cover.last_upload
    revision.save()
    story_revision.compare_changes()
    row, = _compare_rows(story_revision, changeset)
    assert 'Drawn on an older scan' in row[1][2]
    assert 'Drawn on an older scan' not in row[1][3]


@pytest.mark.django_db
@pytest.mark.parametrize('variant_name', ['Scan', ''])
def test_compare_queries_do_not_grow_with_the_boxes(box_world, variant_name):
    """
    The comparison reads the boxes with their covers and characters at
    once, not again for each box: boxes of the same appearance on more
    covers add no queries, also on variants without a name.
    """
    changeset, story_revision, character_revision, revision = \
        edited_box(box_world)
    move_box(revision)

    def queries():
        """The queries of the comparison of the sequence."""
        with CaptureQueriesContext(connection) as captured:
            story_revision.compare_changes()
            _compare_rows(story_revision, changeset)
        return len(captured.captured_queries)

    # The first comparison also reads what the revisions keep for the next.
    queries()
    one = queries()
    issue = box_world['cover'].issue
    for number in (1, 2):
        variant = Issue.objects.create(
            number=issue.number, series=issue.series,
            sort_code=issue.sort_code + 10 + number, variant_of=issue,
            variant_name=variant_name, variant_cover_status=2)
        CoverCharacterBoxRevision.objects.create(
            changeset=changeset, story_character_revision=character_revision,
            cover=Cover.objects.create(issue=variant), **BOX_VALUES)
    three = queries()

    assert len(story_revision.cover_box_revisions) == 3
    assert three == one


def add_sequences_with_boxes(box_world, changeset, count):
    """
    Adds count sequences to the issue of the change, each with an added
    appearance of Alpha and its added box on the cover.
    """
    appearance = box_world['appearance']
    for number in range(count):
        story_revision = StoryRevision.clone(appearance.story, changeset,
                                             fork=True)
        story_revision.sequence_number = 100 + number
        story_revision.issue = appearance.story.issue
        story_revision.save()
        CoverCharacterBoxRevision.objects.create(
            changeset=changeset, cover=box_world['cover'],
            story_character_revision=StoryCharacterRevision.objects.create(
                changeset=changeset, character=appearance.character,
                story_revision=story_revision, notes=''),
            **BOX_VALUES)


@pytest.mark.django_db
def test_compare_page_reads_boxes_once_for_all_sequences(box_world,
                                                         any_indexer,
                                                         client):
    """
    The compare page of a change reads the boxes of all its sequences and
    what the change moves at once: 31 sequences with boxes take the same
    queries for them as one, and each shows its table of boxes.
    """
    changeset = issue_changeset(box_world['cover'].issue, any_indexer)
    move_box(changeset.covercharacterboxrevisions.get(
        cover_character_box=box_world['box']))
    logged_in_editor(client, any_indexer)
    url = reverse('compare', kwargs={'id': changeset.id})

    def box_queries():
        """
        The page and the queries that read the box revisions or the
        issue revisions of the change, as change_moves does.
        """
        with CaptureQueriesContext(connection) as captured:
            page = client.get(url)
        assert page.status_code == 200
        return page.content.decode(), [
            query['sql'] for query in captured.captured_queries
            if 'oi_cover_character_box_revision' in query['sql'] or
            'FROM `oi_issue_revision`' in query['sql']]

    html, one = box_queries()
    assert html.count('Cut-out after') == 1
    add_sequences_with_boxes(box_world, changeset, 30)
    html, thirty_one = box_queries()

    assert html.count('Cut-out after') == 31
    assert len(thirty_one) == len(one)


@pytest.mark.django_db
def test_history_shows_removed_box_as_removed(box_world, any_indexer):
    """
    The comparison of an approved change still shows its removed box as
    removed: the cut-out before only, in the colour of a deletion.
    """
    changeset = issue_changeset(box_world['cover'].issue, any_indexer)
    revision = changeset.covercharacterboxrevisions.get(
        cover_character_box=box_world['box'])
    revision.deleted = True
    revision.save()
    approve_as(changeset, any_indexer, 'removal_approver')
    revision.refresh_from_db()
    assert (revision.committed, revision.deleted) == (True, True)

    story_revision = changeset.storyrevisions.get()
    story_revision.compare_changes()

    row, = [row for row in _compare_rows(story_revision, changeset)
            if row[0].endswith('deleted')]
    assert '<svg' in row[1][2] and row[1][3] == ''


@pytest.mark.django_db
@pytest.mark.parametrize('step', ['points', 'submission check'])
def test_box_reads_do_not_grow_with_the_sequences(box_world, any_indexer,
                                                  step):
    """
    The points and the check at the submission of a change read the boxes
    of all its sequences and what the change moves at once: 31 sequences
    with boxes take the same queries for them as one.
    """
    changeset = issue_changeset(box_world['cover'].issue, any_indexer)
    move_box(changeset.covercharacterboxrevisions.get(
        cover_character_box=box_world['box']))
    request = RequestFactory().post('/')
    request.user = any_indexer

    def box_queries():
        """The queries of the step that read the box revisions."""
        fresh = Changeset.objects.get(pk=changeset.pk)
        with CaptureQueriesContext(connection) as captured:
            if step == 'points':
                fresh.calculate_imps()
            else:
                validate_changeset_revisions(fresh, request)
        return len([query for query in captured.captured_queries
                    if 'oi_cover_character_box_revision' in query['sql']])

    one = box_queries()
    assert one > 0
    add_sequences_with_boxes(box_world, changeset, 30)
    assert changeset.storyrevisions.count() == 31

    assert box_queries() == one


@pytest.mark.django_db
def test_change_list_reads_boxes_once_for_all_sequences(box_world,
                                                        any_indexer):
    """
    The list of changes of the sequences, as the history shows it, reads
    the boxes of all sequences at once: 31 sequences with boxes take the
    same queries of the boxes as one.
    """
    appearance = box_world['appearance']
    approved_sequence = appearance.revisions.get().story_revision
    approved_change = box_world['box'].revisions.get().changeset

    def reserved_change(count):
        """
        A reservation of the issue after count more approved sequences,
        each with its approved revision, an appearance of Alpha and its
        box on the cover; one box moved in the change.
        """
        for number in range(count):
            story = Story.objects.get(pk=appearance.story_id)
            story.pk = None
            story.sequence_number = 100 + number
            story.save()
            sequence = StoryRevision.objects.get(pk=approved_sequence.pk)
            sequence.pk = None
            sequence.story = story
            sequence.sequence_number = story.sequence_number
            sequence.save()
            make_box(make_appearance(appearance.character, sequence, story),
                     box_world['cover'], approved_change)
        changeset = issue_changeset(box_world['cover'].issue, any_indexer)
        move_box(changeset.covercharacterboxrevisions.get(
            cover_character_box=box_world['box']))
        return changeset

    def box_queries(changeset):
        """The list and the queries that read the box revisions."""
        with CaptureQueriesContext(connection) as captured:
            listed = changed_story_list(changeset)
        return listed, [
            query['sql'] for query in captured.captured_queries
            if 'oi_cover_character_box_revision' in query['sql']]

    changeset = reserved_change(0)
    listed, one = box_queries(changeset)
    assert listed.count('Characters marked on cover') == 1
    changeset.discard(any_indexer)
    changeset = reserved_change(30)
    listed, thirty_one = box_queries(changeset)

    assert changeset.storyrevisions.count() == 31
    assert listed.count('Characters marked on cover') == 1
    assert len(thirty_one) == len(one)


@pytest.mark.django_db
def test_returned_change_keeps_boxes_and_locks(box_world, any_indexer):
    """
    A change sent back to the indexer keeps its boxes and their locks.
    """
    boxes = (box_world['box'], box_world['other_box'])
    changeset = issue_changeset(box_world['cover'].issue, any_indexer)
    approver = User.objects.create_user('return_approver',
                                        password='return_approver')
    Indexer.objects.create(user=approver,
                           country=any_indexer.indexer.country)
    changeset.approver = approver
    changeset.state = states.REVIEWING
    changeset.save()

    changeset.disapprove(notes='')

    assert changeset.state == states.OPEN
    assert changeset.covercharacterboxrevisions.count() == 2
    assert box_locks(*boxes).filter(changeset=changeset).count() == 2


def approve_as(changeset, indexer, name):
    """
    Approves the change from the queue: an approver of the country of the
    indexer reviews it, then approves it with Changeset.approve.
    """
    approver = User.objects.create_user(name, password=name)
    Indexer.objects.create(user=approver, country=indexer.indexer.country)
    changeset.refresh_from_db()
    changeset.approver = approver
    changeset.state = states.REVIEWING
    changeset.save()
    changeset.approve(notes='')


def logged_in_editor(client, indexer):
    """
    Logs the indexer in with the permission to reserve, and room for the
    two reservations of a change of two issues, as an editor of the site
    has them.
    """
    indexer.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    indexer.indexer.max_reservations = 10
    indexer.indexer.save()
    client.force_login(indexer)


def uploaded(cover, indexer):
    """
    The approved upload of the cover, which a deletion, a replacement or a
    move of the cover clones.
    """
    CoverRevision.objects.create(
        changeset=Changeset.objects.create(
            state=states.APPROVED, indexer=indexer,
            change_type=CTYPES['cover']),
        cover=cover, issue=cover.issue, committed=True)


def other_box(box_world, issue):
    """
    A second cover of the issue, as a dust jacket, with an approved box of
    the first appearance on it.
    """
    appearance = box_world['appearance']
    return make_box(appearance, Cover.objects.create(issue=issue),
                    appearance.revisions.get().changeset)


@pytest.mark.django_db
def test_approved_cover_deletion_removes_its_boxes(box_world, any_indexer,
                                                   client):
    """
    A deleted scan does not come back, so the approval of its deletion
    removes its boxes, as the deletion of an appearance, sequence or issue
    removes theirs.  The boxes on the other cover of the issue stay, and
    the revisions of the removed boxes stay as their history.
    """
    cover = box_world['cover']
    uploaded(cover, any_indexer)
    kept = other_box(box_world, cover.issue)
    logged_in_editor(client, any_indexer)

    client.post(reverse('delete_revision',
                        kwargs={'model_name': 'cover', 'id': cover.id}),
                {'comments': 'The scan has a watermark.'})
    approve_as(Changeset.objects.get(coverrevisions__cover=cover,
                                     coverrevisions__deleted=True),
               any_indexer, 'delete_approver')

    assert Cover.objects.get(id=cover.id).deleted is True
    assert list(CoverCharacterBox.objects.all()) == [kept]
    removed = CoverCharacterBoxRevision.objects.filter(cover=cover)
    assert removed.count() == 2
    assert not removed.exclude(cover_character_box=None).exists()


@pytest.mark.django_db
def test_box_held_by_an_open_change_goes_when_it_is_approved(
      box_world, any_indexer, client):
    """
    A box held by an open change of the issue when the deletion of its
    cover is approved is removed when that change is approved, and the
    comparison of the change shows it as removed.  No lock is left.
    """
    cover = box_world['cover']
    uploaded(cover, any_indexer)
    boxes = (box_world['box'], box_world['other_box'])
    changeset = issue_changeset(cover.issue, any_indexer)
    logged_in_editor(client, any_indexer)
    client.post(reverse('delete_revision',
                        kwargs={'model_name': 'cover', 'id': cover.id}),
                {'comments': 'The scan has a watermark.'})
    approve_as(Changeset.objects.get(coverrevisions__cover=cover,
                                     coverrevisions__deleted=True),
               any_indexer, 'delete_approver')

    story_revision = changeset.storyrevisions.get()
    story_revision.compare_changes()
    assert [box_revision.is_removed for box_revision
            in story_revision.cover_box_revisions] == [True, True]
    approve_as(changeset, any_indexer, 'issue_approver')

    assert not CoverCharacterBox.objects.exists()
    assert not box_locks(*boxes).exists()


@pytest.mark.django_db
def test_approved_cover_replacement_keeps_boxes_on_an_older_scan(
      box_world, any_indexer, client):
    """
    The approval of a better scan of the same cover keeps its boxes, now
    on an older scan: the character page leaves them out, and the page
    marking the characters asks to draw them again.
    """
    cover = box_world['cover']
    uploaded(cover, any_indexer)
    drawn = timezone.now() - timedelta(days=30)
    Cover.objects.filter(id=cover.id).update(last_upload=drawn)
    CoverCharacterBox.objects.update(scan_date=drawn)
    assert CoverCharacterBox.objects.filter(VALID_BOX_COVER).count() == 2
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=any_indexer, change_type=CTYPES['cover'])
    _get_revision_lock(cover, changeset=changeset)
    revision = CoverRevision.objects.clone_revision(cover,
                                                    changeset=changeset)
    revision.is_replacement = True
    revision.save()
    changeset.submit(notes='A better scan.')

    with mock.patch('apps.oi.covers.copy_approved_cover'):
        approve_as(changeset, any_indexer, 'replace_approver')

    cover.refresh_from_db()
    assert cover.last_upload > drawn
    assert set(CoverCharacterBox.objects.values_list('scan_date', flat=True)
               ) == {drawn}
    editing = issue_changeset(cover.issue, any_indexer)
    logged_in_editor(client, any_indexer)
    content = client.get(reverse(
        'mark_cover_characters',
        kwargs={'story_revision_id': editing.storyrevisions.get().id})
        ).content.decode()
    assert content.count('Drawn on an older scan: draw it again') == 2


@pytest.mark.django_db
@pytest.mark.parametrize('sequence_moves', [False, True])
def test_approved_cover_move_between_issues(box_world, any_indexer, client,
                                            sequence_moves):
    """
    A cover moved to another issue in a change of two issues loses its
    boxes on approval, as the characters of the other issue are those of
    its own cover sequence.  The boxes stay when the cover sequence moves
    with the cover.
    """
    cover = box_world['cover']
    uploaded(cover, any_indexer)
    issue = cover.issue
    other = Issue.objects.create(
        number='9', series=issue.series, sort_code=issue.sort_code + 50)
    IssueRevision.objects.create(
        changeset=Changeset.objects.create(
            state=states.APPROVED, indexer=any_indexer,
            change_type=CTYPES['issue']),
        committed=True, issue=other, series=other.series,
        number=other.number)
    logged_in_editor(client, any_indexer)
    client.post(reverse('reserve_two_issues',
                        kwargs={'issue_one_id': issue.id,
                                'issue_two_id': other.id}))
    changeset = Changeset.objects.get(change_type=CTYPES['two_issues'])
    client.post(reverse('move_cover', kwargs={'id': changeset.id,
                                              'cover_id': cover.id}))
    if sequence_moves:
        client.post(reverse(
            'move_story_revision',
            kwargs={'id': changeset.storyrevisions.get().id}))

    approve_as(changeset, any_indexer, 'move_approver')

    assert Cover.objects.get(id=cover.id).issue == other
    assert CoverCharacterBox.objects.count() == (2 if sequence_moves else 0)


@pytest.mark.django_db
def test_box_revision_names_its_character_and_cover(box_world):
    """
    A box revision is named by the character with the name of its
    appearance revision and by its cover, as the errors of a submit list
    the revisions.
    """
    revision = CoverCharacterBoxRevision.objects.get(
        cover_character_box=box_world['box'])
    assert str(revision) == (
        'Alpha (Test Language) - Alpha on %s' % box_world['cover'])


# The numbers of marked characters among the twelve of the sequence.
MARKED = (1, 4, 12)

# What the change does to the marked characters before it is approved, and
# whether their boxes stay.
APPROVALS = {
    'boxes unchanged': True,
    'boxes moved': True,
    'boxes added': True,
    'variant added': True,
    'boxes removed': False,
    'characters deleted': False,
    'no longer a cover sequence': False,
    'sequence deleted': False,
    'issue deleted': False,
    'sequence moved': False,
    'cover moved': False,
}


class MarkedCover:
    """
    The cover sequence of box_world with twelve characters, some of them
    marked, and the requests of an editor and an approver on it.
    """

    def __init__(self, box_world, indexer, language, client):
        """Adds the characters without a box and logs both users in."""
        self.cover = box_world['cover']
        self.issue = self.cover.issue
        self.indexer = indexer
        approved = box_world['appearance'].revisions.get().story_revision
        self.appearances = [box_world['appearance'],
                            box_world['other_box'].story_character]
        for number in range(len(self.appearances), max(MARKED)):
            self.appearances.append(make_appearance(
                make_name('Character %02d' % number, language), approved,
                approved.story))
        CoverCharacterBoxRevision.objects.all().delete()
        CoverCharacterBox.objects.all().delete()
        uploaded(self.cover, indexer)
        self.client = client
        logged_in_editor(client, indexer)
        self.approver = User.objects.create_user('box_approver')
        self.approver.user_permissions.add(Permission.objects.get(
            codename='can_approve', content_type__app_label='indexer'))
        Indexer.objects.create(user=self.approver,
                               country=indexer.indexer.country)
        self.approver_client = Client()
        self.approver_client.force_login(self.approver)

    def mark(self, count):
        """Approved boxes for the first count characters."""
        for appearance in self.appearances[:count]:
            make_box(appearance, self.cover,
                     appearance.revisions.get().changeset)

    def post(self, name, data=None, client=None, **kwargs):
        """The number of queries of a request that is not refused."""
        with CaptureQueriesContext(connection) as captured:
            response = (client or self.client).post(
                reverse(name, kwargs=kwargs), data or {})
        assert response.status_code == 302
        assert not response.url.startswith(reverse('error'))
        return len(captured.captured_queries)

    def reserve(self):
        """Reserves the issue; the change and the number of queries."""
        queries = self.post('reserve_revision', model_name='issue',
                            id=self.issue.id)
        return Changeset.objects.latest('id'), queries

    def delete_issue(self):
        """Deletes the issue; the change and the number of queries."""
        queries = self.post('delete_revision', {'comments': 'Delete'},
                            model_name='issue', id=self.issue.id)
        return Changeset.objects.latest('id'), queries

    def reserve_with_other_issue(self):
        """Reserves the issue with another one of the series."""
        other = Issue.objects.create(
            number='9', series=self.issue.series,
            sort_code=self.issue.sort_code + 50)
        IssueRevision.objects.create(
            changeset=Changeset.objects.create(
                state=states.APPROVED, indexer=self.indexer,
                change_type=CTYPES['issue']),
            committed=True, issue=other, series=other.series,
            number=other.number)
        self.post('reserve_two_issues', issue_one_id=self.issue.id,
                  issue_two_id=other.id)
        return Changeset.objects.latest('id')

    def add_boxes(self, changeset, count):
        """Marks the first count characters in the change."""
        for character_revision in changeset.storycharacterrevisions.order_by(
              'id')[:count]:
            CoverCharacterBoxRevision.objects.create(
                changeset=changeset, cover=self.cover,
                story_character_revision=character_revision, **BOX_VALUES)

    def changed(self, kind, count):
        """
        A change with count marked characters, ready to be approved, that
        does what the kind of APPROVALS says.
        """
        if kind != 'boxes added':
            self.mark(count)
        if kind == 'issue deleted':
            return self.delete_issue()[0]
        if kind in ('sequence moved', 'cover moved'):
            changeset = self.reserve_with_other_issue()
        else:
            changeset, _ = self.reserve()
        story_revision = changeset.storyrevisions.get()
        if kind == 'boxes added':
            self.add_boxes(changeset, count)
        elif kind == 'boxes moved':
            for revision in changeset.covercharacterboxrevisions.all():
                move_box(revision)
        elif kind == 'boxes removed':
            changeset.covercharacterboxrevisions.update(deleted=True)
        elif kind == 'characters deleted':
            changeset.storycharacterrevisions.update(deleted=True)
        elif kind == 'no longer a cover sequence':
            story_revision.type_id = STORY_TYPES['comic story']
            story_revision.save()
        elif kind == 'sequence deleted':
            self.post('toggle_delete_story_revision', id=story_revision.id)
        elif kind == 'sequence moved':
            self.post('move_story_revision', id=story_revision.id)
        elif kind == 'cover moved':
            self.post('move_cover', id=changeset.id, cover_id=self.cover.id)
        elif kind == 'variant added':
            IssueRevision.objects.create(
                changeset=changeset, series=self.issue.series,
                number=self.issue.number, variant_of=self.issue,
                variant_name='Added', variant_cover_status=2)
            changeset.change_type = CTYPES['variant_add']
            changeset.save()
        return changeset

    def approve(self, changeset):
        """Approves the change; the number of queries."""
        Changeset.objects.filter(id=changeset.id).update(
            state=states.REVIEWING, approver=self.approver)
        queries = self.post('approve', {'comments': ''},
                            client=self.approver_client, id=changeset.id)
        changeset.refresh_from_db()
        assert changeset.state == states.APPROVED
        return queries

    def save_marks(self, kind, count):
        """
        Saves the page that marks the characters, with count boxes moved,
        added, removed, or removed after they were added in the same change;
        the number of queries.  The boxes left by the save are dated.
        """
        if kind in ('moved', 'removed'):
            self.mark(count)
        changeset, _ = self.reserve()
        if kind == 'added and removed':
            self.add_boxes(changeset, count)
        old = timezone.now() - timedelta(days=30)
        changeset.covercharacterboxrevisions.update(modified=old)
        url_values = {
            'story_revision_id': changeset.storyrevisions.get().id}
        formset = self.client.get(reverse(
            'mark_cover_characters', kwargs=url_values)).context['formset']
        data = {'save': 'Save',
                'box-TOTAL_FORMS': len(formset.forms),
                'box-INITIAL_FORMS': len(formset.forms)}
        moved = dict(BOX_VALUES, scan_aspect=15000)
        for number, form in enumerate(formset.forms):
            values = {name: form[name].value() for name in form.fields}
            if number < count:
                values.update(moved if kind in ('moved', 'added')
                              else {'DELETE': 'on'})
            data.update({form.add_prefix(name): value
                         for name, value in values.items()
                         if value not in (None, False)})
        queries = self.post('mark_cover_characters', data, **url_values)
        saved = changeset.covercharacterboxrevisions
        assert not saved.filter(modified=old).exists()
        if kind == 'added and removed':
            assert not saved.exists()
        elif kind == 'removed':
            assert saved.filter(deleted=True).count() == count
        else:
            assert saved.filter(**moved).count() == count
        return queries


@pytest.fixture
def marked_cover(box_world, any_indexer, any_language, client):
    """The cover sequence with twelve characters and its two users."""
    return MarkedCover(box_world, any_indexer, any_language, client)


@pytest.mark.django_db
@pytest.mark.parametrize('request_kind', [
    'reserve', 'delete issue', 'save moved', 'save added', 'save removed',
    'save added and removed'] + ['approve ' + kind for kind in APPROVALS])
def test_queries_of_a_request_do_not_grow_with_the_boxes(marked_cover,
                                                         request_kind):
    """
    Every request that writes the boxes of a cover takes the same queries
    for 1, 4 and 12 marked characters among the twelve of the sequence.
    """
    def queries(count):
        """The number of queries of the request with count boxes."""
        if request_kind.startswith('save '):
            return marked_cover.save_marks(
                request_kind[len('save '):], count)
        if request_kind.startswith('approve '):
            changeset = marked_cover.changed(
                request_kind[len('approve '):], count)
            result = marked_cover.approve(changeset)
            revisions = changeset.covercharacterboxrevisions.filter(
                committed=True)
        else:
            marked_cover.mark(count)
            changeset, result = (
                marked_cover.reserve() if request_kind == 'reserve'
                else marked_cover.delete_issue())
            revisions = changeset.covercharacterboxrevisions
        assert revisions.count() == count
        return result

    counts = []
    # The first request also reads what Django keeps for the next ones.
    for count in MARKED[:1] + MARKED:
        with transaction.atomic():
            counts.append(queries(count))
            transaction.set_rollback(True)

    assert dict(zip(MARKED, counts[1:])) == dict.fromkeys(MARKED, counts[1])


@pytest.mark.django_db
@pytest.mark.parametrize('kind', APPROVALS)
def test_boxes_revisions_and_locks_left_by_an_approval(marked_cover, kind):
    """
    An approval writes every box of the change as its revision says, or
    deletes it and keeps its history without it, frees the locks, and
    dates the boxes and their revisions.
    """
    changeset = marked_cover.changed(kind, 4)
    revisions = CoverCharacterBoxRevision.objects.filter(changeset=changeset)
    history = CoverCharacterBoxRevision.objects.exclude(changeset=changeset)
    earlier = set(CoverCharacterBox.objects.values_list('id', flat=True))
    assert history.count() == len(earlier)
    old = timezone.now() - timedelta(days=30)
    CoverCharacterBox.objects.update(modified=old)
    CoverCharacterBoxRevision.objects.update(modified=old)

    marked_cover.approve(changeset)

    assert revisions.count() == 4
    assert not box_locks(*CoverCharacterBox.objects.all()).exists()
    assert not RevisionLock.objects.filter(changeset=changeset).exists()
    assert all(revision.committed and revision.modified > old
               for revision in revisions)
    if APPROVALS[kind]:
        boxes = {revision.cover_character_box for revision in revisions}
        assert boxes == set(CoverCharacterBox.objects.all())
        assert len(boxes) == 4
        assert {box.id for box in boxes} == earlier or not earlier
        for revision in revisions:
            box = revision.cover_character_box
            assert not revision.deleted
            assert box.modified > old
            assert box.story_character == \
                revision.story_character_revision.story_character
            for name in ('cover', 'scan_date', *BOX_VALUES):
                assert getattr(box, name) == getattr(revision, name)
        assert {revision.cover_character_box_id
                for revision in history} == earlier
    else:
        assert not CoverCharacterBox.objects.exists()
        assert all(revision.deleted and revision.cover_character_box is None
                   for revision in revisions)
        assert history.count() == 4
        assert all(revision.cover_character_box is None
                   and revision.modified > old for revision in history)


@pytest.mark.django_db
def test_approval_needs_the_locks_of_all_its_boxes(marked_cover):
    """
    A box of the change without its lock stops the approval, as it does for
    other data, because the change can have been approved already.
    """
    changeset = marked_cover.changed('boxes moved', 4)
    boxes = list(CoverCharacterBox.objects.order_by('id'))
    box_locks(boxes[2]).delete()
    changeset.approver = marked_cover.approver
    changeset.state = states.REVIEWING
    changeset.save()

    with pytest.raises(RevisionLock.DoesNotExist), transaction.atomic():
        changeset.approve(notes='')

    changeset.refresh_from_db()
    assert changeset.state == states.REVIEWING
    assert not changeset.covercharacterboxrevisions.filter(
        committed=True).exists()
    assert box_locks(*boxes).count() == 3
    assert {box.top_left_x for box in CoverCharacterBox.objects.all()} == \
        {BOX_VALUES['top_left_x']}


@pytest.mark.django_db
def test_reservation_needs_the_approved_revision_of_each_box(marked_cover,
                                                             any_indexer):
    """
    A box without an approved revision cannot be cloned, as other data,
    instead of losing its history.
    """
    marked_cover.mark(4)
    CoverCharacterBoxRevision.objects.latest('id').delete()

    with pytest.raises(CoverCharacterBoxRevision.DoesNotExist):
        issue_changeset(marked_cover.issue, any_indexer)


@pytest.mark.django_db
def test_reservation_reads_boxes_once_for_all_characters(marked_cover,
                                                         any_indexer):
    """
    Reserving an issue reads the boxes of its cover sequence once, not
    again for each of its twelve characters.
    """
    marked_cover.mark(4)

    with CaptureQueriesContext(connection) as queries:
        changeset = issue_changeset(marked_cover.issue, any_indexer)

    assert changeset.covercharacterboxrevisions.count() == 4
    assert len([query for query in queries.captured_queries
                if 'FROM `gcd_cover_character_box`' in query['sql']]) == 1
