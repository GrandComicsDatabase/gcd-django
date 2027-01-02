from datetime import timedelta
from decimal import Decimal

import pytest

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.gcd.models import CreditType, Feature, FeatureNameDetail, \
                            FeatureType, StoryType, CREDIT_TYPES, STORY_TYPES
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision, RevisionLock
from apps.oi.views import (SEND_BACK_TO_INDEXER, approve, disapprove,
                           submit, validate_changeset_revisions)


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def required_story_type():
    """Supply reference data when this module runs with --no-migrations."""
    StoryType.objects.get_or_create(
      id=STORY_TYPES['comic story'],
      defaults={'name': 'comic story', 'sort_code': 19})
    CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': CREDIT_TYPES['editing']})


@pytest.fixture
def any_editor(any_country):
    user = User.objects.create_user('editor', password='editor')
    Indexer.objects.create(user=user, country=any_country)
    user.user_permissions.add(Permission.objects.get(
      codename='can_approve', content_type__app_label='indexer'))
    return user


def _request_for(user):
    request = RequestFactory().post('/submit/', {'comments': ''})
    request.user = user
    return request


def _add_feature_object(story_revision, language):
    """Link a feature that the text feature of the sequence names too."""
    feature_type, _ = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'feature'})
    feature = Feature.objects.create(
      name='Test Feature',
      sort_name='Test Feature',
      genre='',
      language=language,
      feature_type=feature_type,
      notes='')
    # The editing form uses feature names after the Feature migration.
    feature_name = FeatureNameDetail.objects.create(
      feature=feature, name=feature.name, sort_name=feature.sort_name,
      is_official_name=True)
    story_revision.feature_name.add(feature_name)
    return feature_name


def _put_in_review(changeset, editor, *locked_objects):
    # Active edit revisions hold this lock until approval commits them.
    for locked_object in locked_objects:
        RevisionLock.objects.create(
          locked_object=locked_object, changeset=changeset)
    changeset.approver = editor
    changeset.state = states.REVIEWING
    changeset.save()


def test_submission_validation_finds_mixed_feature_data(
        any_edit_story_rev, any_indexer):
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    _add_feature_object(any_edit_story_rev,
                        any_edit_story_rev.issue.series.language)

    invalid = validate_changeset_revisions(
      changeset, _request_for(any_indexer))

    assert len(invalid) == 1
    assert invalid[0][0] == any_edit_story_rev
    assert '"Test Feature" is already linked, remove it from the text ' \
           'feature field.' in invalid[0][1]


def test_submission_validation_skips_unchanged_invalid_story(
        any_edit_story_rev, any_indexer):
    feature = _add_feature_object(
      any_edit_story_rev, any_edit_story_rev.issue.series.language)
    # Give the prior revision the same legacy-invalid combination so the
    # cloned sequence is present in the changeset but was not edited.
    any_edit_story_rev.previous().feature_name.add(feature)

    invalid = validate_changeset_revisions(
      any_edit_story_rev.changeset, _request_for(any_indexer))

    assert invalid == []


def test_submission_validation_finds_invalid_issue(any_added_issue,
                                                   any_indexer):
    changeset = Changeset.objects.create(
      change_type=CTYPES['issue'], indexer=any_indexer, state=states.OPEN)
    revision = IssueRevision.clone(any_added_issue, changeset=changeset)
    revision.no_editing = True
    revision.save()

    invalid = validate_changeset_revisions(
      changeset, _request_for(any_indexer))

    assert len(invalid) == 1
    assert invalid[0][0] == revision
    assert 'Editing field and No Editing checkbox cannot both be filled in.' \
           in invalid[0][1]


def test_submission_validation_accepts_empty_multiple_choice(
        any_edit_story_rev, any_indexer):
    any_edit_story_rev.genre = ''
    any_edit_story_rev.save()

    invalid = validate_changeset_revisions(
      any_edit_story_rev.changeset, _request_for(any_indexer))

    assert invalid == []


def test_page_count_sum_message_keeps_the_decimals(any_edit_story_rev,
                                                   any_indexer):
    """
    The message on a sum of sequence page counts above the issue page
    count gives both counts as the site shows them, with their decimals.
    """
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    issue_revision = changeset.issuerevisions.get()
    issue_revision.page_count = 52
    issue_revision.save()
    any_edit_story_rev.page_count = Decimal('52.5')
    any_edit_story_rev.page_count_uncertain = False
    any_edit_story_rev.save()

    invalid = validate_changeset_revisions(
      changeset, _request_for(any_indexer))

    assert len(invalid) == 1
    assert invalid[0][0] == issue_revision
    assert invalid[0][1][0].startswith(
      'Sum of the page count of all sequences is 52.5, which exceeds the '
      'issue page count of 52. ')


def test_submit_keeps_invalid_changeset_open(any_edit_story_rev,
                                             any_indexer):
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    _add_feature_object(any_edit_story_rev,
                        any_edit_story_rev.issue.series.language)

    response = submit.__wrapped__(_request_for(any_indexer), changeset.id)

    changeset.refresh_from_db()
    assert response.status_code == 200
    assert changeset.state == states.OPEN
    assert b'invalid issue or sequence data' in response.content


def test_refused_submit_goes_back_to_the_change(any_edit_story_rev,
                                                any_indexer):
    """Without a referrer, the refusal leads to the edit page of the change."""
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    _add_feature_object(any_edit_story_rev,
                        any_edit_story_rev.issue.series.language)

    response = submit.__wrapped__(_request_for(any_indexer), changeset.id)

    assert b'invalid issue or sequence data' in response.content
    assert ('href="%s">Go Back</a>'
            % reverse('edit', kwargs={'id': changeset.id})) \
        in response.content.decode()


def test_submit_allows_corrected_changeset(any_edit_story_rev,
                                           any_indexer):
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()

    response = submit.__wrapped__(_request_for(any_indexer), changeset.id)

    changeset.refresh_from_db()
    assert response.status_code == 302
    assert changeset.state == states.PENDING


def test_approve_allows_backend_corrections(any_edit_story_rev, any_editor):
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    issue_revision = changeset.issuerevisions.get()
    _put_in_review(changeset, any_editor, any_edit_story_rev.issue,
                   any_edit_story_rev.story)
    _add_feature_object(any_edit_story_rev,
                        any_edit_story_rev.issue.series.language)

    response = approve.__wrapped__(_request_for(any_editor), changeset.id)

    changeset.refresh_from_db()
    issue_revision.refresh_from_db()
    any_edit_story_rev.refresh_from_db()
    # Form-invalid persisted data represents an intentional administrative
    # correction made after submission; approval must still commit it.
    assert response.status_code == 302
    assert changeset.state == states.APPROVED
    assert issue_revision.committed is True
    assert any_edit_story_rev.committed is True
    any_edit_story_rev.story.refresh_from_db()
    assert any_edit_story_rev.story.feature_name.exists()


@pytest.mark.parametrize('characters', [
    '  Superman [Clark Kent]; Lois Lane  ',
    'Justice League [Superman [Clark Kent]; Batman [Bruce Wayne]]',
    'Ren\u00e9e Montoya; Question [Vic Sage] (cameo)',
])
def test_repeated_submission_validation_preserves_characters(
        any_edit_story_rev, any_indexer, characters):
    any_edit_story_rev.characters = characters
    any_edit_story_rev.save()
    story = any_edit_story_rev.story
    original_characters = story.characters

    # Include whitespace that form cleaning normalizes in memory, and check
    # database values after each pass rather than just the caller's instance.
    for _ in range(3):
        assert validate_changeset_revisions(
          any_edit_story_rev.changeset, _request_for(any_indexer)) == []
        any_edit_story_rev.refresh_from_db()
        story.refresh_from_db()
        assert any_edit_story_rev.characters == characters
        assert story.characters == original_characters


def test_approve_allows_corrected_changeset(any_edit_story_rev, any_editor):
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    issue_revision = changeset.issuerevisions.get()
    _put_in_review(changeset, any_editor, any_edit_story_rev.issue,
                   any_edit_story_rev.story)

    response = approve.__wrapped__(_request_for(any_editor), changeset.id)

    changeset.refresh_from_db()
    issue_revision.refresh_from_db()
    any_edit_story_rev.refresh_from_db()
    assert response.status_code == 302
    assert changeset.state == states.APPROVED
    assert issue_revision.committed is True
    assert any_edit_story_rev.committed is True


def test_first_approval_adds_points_once(any_edit_story_rev, any_editor):
    """
    The first approval of a new indexer adds the points of the change
    once, also when it moves the indexer to probation.
    """
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.imps = 5
    _put_in_review(changeset, any_editor, any_edit_story_rev.issue,
                   any_edit_story_rev.story)
    indexer = changeset.indexer.indexer
    assert indexer.max_reservations == settings.RESERVE_MAX_INITIAL
    assert indexer.imps == 0

    approve.__wrapped__(_request_for(any_editor), changeset.id)

    indexer.refresh_from_db()
    assert indexer.max_reservations == settings.RESERVE_MAX_PROBATION
    assert indexer.imps == 5


def test_send_back_requires_comment_using_button_label(any_edit_story_rev,
                                                       any_editor,
                                                       monkeypatch):
    changeset = any_edit_story_rev.changeset
    _put_in_review(changeset, any_editor, any_edit_story_rev.story)
    monkeypatch.setattr(
      'apps.oi.views.render_error',
      lambda request, message: HttpResponse(message))

    response = disapprove.__wrapped__(
      _request_for(any_editor), changeset.id)

    changeset.refresh_from_db()
    assert response.status_code == 200
    assert changeset.state == states.REVIEWING
    assert str(SEND_BACK_TO_INDEXER).encode() in response.content


def _old_legacy_change(indexer, issue, **values):
    """
    An open change of the legacy bulk edit of this issue with these values,
    left alone for longer than the reservation of an issue.
    """
    changeset = Changeset.objects.create(
      change_type=CTYPES['issue_bulk'], indexer=indexer, state=states.OPEN)
    changeset.comments.create(commenter=indexer, text='Used search terms:',
                              old_state=states.OPEN, new_state=states.OPEN)
    revision = IssueRevision.clone(issue, changeset=changeset)
    for field, value in values.items():
        setattr(revision, field, value)
    revision.save()
    RevisionLock.objects.create(locked_object=issue, changeset=changeset)
    Changeset.objects.filter(id=changeset.id).update(
      created=timezone.now() - timedelta(
        weeks=settings.RESERVE_ISSUE_WEEKS + 1))
    changeset.refresh_from_db()
    return changeset


def _sweep(client, coordinator):
    """Run the sweep of old issue reservations, as a coordinator does."""
    coordinator.user_permissions.add(
      Permission.objects.get(codename='change_ongoingreservation'))
    client.force_login(coordinator)
    return client.get(reverse('clear_issues'))


def _parts(response):
    """The submitted part of the sweep's page, and the part after it."""
    text = response.content.decode()
    start = text.index('Changes submitted')
    end = text.index('Changes discarded')
    return text[start:end], text[end:]


def test_sweep_submits_an_invalid_change_with_the_reasons(
  client, any_added_issue, any_indexer, any_editor):
    """The sweep submits a change the edit form refuses, with the reasons."""
    changeset = _old_legacy_change(any_indexer, any_added_issue,
                                   page_count=None,
                                   page_count_uncertain=True)
    compare_url = reverse('compare', kwargs={'id': changeset.id})
    message = 'You cannot check page count uncertain without a page count.'

    response = _sweep(client, any_editor)

    changeset.refresh_from_db()
    any_added_issue.refresh_from_db()
    assert response.status_code == 200
    assert changeset.state == states.PENDING
    comment = changeset.comments.latest().text
    assert comment.startswith('This is an automatic submit')
    assert 'does not pass the edit form' in comment
    assert message in comment
    submitted, rest = _parts(response)
    assert compare_url in submitted
    assert message in submitted
    assert any_added_issue.page_count_uncertain is False


def test_sweep_submits_a_valid_change(client, any_added_issue, any_indexer,
                                      any_editor):
    """The sweep submits a valid change with no edit form reasons."""
    changeset = _old_legacy_change(any_indexer, any_added_issue,
                                   page_count=32)
    compare_url = reverse('compare', kwargs={'id': changeset.id})

    response = _sweep(client, any_editor)

    changeset.refresh_from_db()
    assert response.status_code == 200
    assert changeset.state == states.PENDING
    comment = changeset.comments.latest().text
    assert comment.startswith('This is an automatic submit')
    assert 'does not pass the edit form' not in comment
    submitted, rest = _parts(response)
    assert compare_url in submitted
    assert 'does not pass the edit form' not in response.content.decode()
