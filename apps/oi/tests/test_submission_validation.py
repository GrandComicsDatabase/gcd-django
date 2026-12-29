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
from apps.oi.models import (Changeset, CTYPES, IssueCreditRevision,
                            IssueRevision, RevisionLock)
from apps.oi.tests.test_cover_order import _cover
from apps.oi.tests.test_issue_bulk_edit import _creator_name
from apps.oi.tests.test_move_series_imps import (
    _move_series, _reserve_series, _target_publisher, _two_issues_of_a_series)
from apps.oi.views import (SEND_BACK_TO_INDEXER, approve, disapprove,
                           submit, validate_changeset_revisions,
                           validate_revision_for_transition)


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
    feature_type, _ = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'feature'})
    feature = Feature.objects.create(
      name='Migrated Feature',
      sort_name='Migrated Feature',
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
    assert 'Either use the text feature field or the database objects.' \
           in invalid[0][1]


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


# Data of an approved issue that the rules of the form refuse today, each
# with its message.
OLD_DATA = {
    'credit without description': 'This field is required.',
    'no key date': 'Dates are present, but the key date is empty.',
    'page count uncertain only': 'You cannot check page count uncertain '
                                 'without a page count.',
}


def _give_old_data(issue, old_data):
    """Give the issue and its approved revision data of before a rule."""
    if old_data == 'credit without description':
        approved = issue.revisions.get(changeset__state=states.APPROVED)
        IssueCreditRevision.objects.create(
          changeset=approved.changeset, issue_revision=approved,
          creator=_creator_name('Some Editor'), credit_name='',
          credit_type_id=CREDIT_TYPES['editing']).commit_to_display()
        return
    values = {'key_date': ''} if old_data == 'no key date' else \
             {'page_count': None, 'page_count_uncertain': True}
    for records in (type(issue).objects.filter(id=issue.id),
                    IssueRevision.objects.filter(issue=issue)):
        records.update(**values)
    issue.refresh_from_db()


def _move(client, indexer, country, issue, with_same_names=True):
    """The change after the confirm click of a move of the issue's series."""
    target, _, _ = _target_publisher(issue, country, with_same_names)
    _, series_revision = _reserve_series(client, indexer, issue.series)
    return _move_series(client, series_revision, target)


def _take_back(client, changeset):
    """Take the change back from the approval queue, to edit it again."""
    client.post(reverse('retract', args=[changeset.id]), {'comments': ''})
    changeset.refresh_from_db()
    assert changeset.state == states.OPEN


def _submit(client, changeset):
    """Submit the change; the text of the answer."""
    response = client.post(reverse('submit', args=[changeset.id]),
                           {'comments': ''})
    changeset.refresh_from_db()
    return response.content.decode()


@pytest.mark.parametrize('with_same_names', [True, False])
@pytest.mark.parametrize('old_data', OLD_DATA)
def test_series_move_accepts_old_data_of_its_issues(
        client, any_indexer, any_country, any_added_issue, old_data,
        with_same_names):
    """
    A move sets the emblem and the indicia publisher of each issue. What
    else is in the issues was there before, and does not stop the move.
    """
    _two_issues_of_a_series(any_indexer, any_added_issue)
    _give_old_data(any_added_issue, old_data)

    changeset = _move(client, any_indexer, any_country, any_added_issue,
                      with_same_names)

    assert changeset.state == states.PENDING
    assert changeset.imps == 1
    revision = changeset.issuerevisions.get(issue=any_added_issue)
    revision.compare_changes()
    assert {field for field, changed in revision.changed.items()
            if changed} == {'brand_emblem', 'indicia_publisher'}
    assert client.get(reverse('compare',
                              args=[changeset.id])).status_code == 200


@pytest.mark.parametrize('own_change', ['note', 'credit'])
@pytest.mark.parametrize('old_data', OLD_DATA)
def test_own_change_to_a_moved_issue_is_validated(
        client, any_indexer, any_country, any_added_issue, old_data,
        own_change):
    """An issue that the editor changed as well shows its old errors."""
    _give_old_data(any_added_issue, old_data)
    changeset = _move(client, any_indexer, any_country, any_added_issue)
    _take_back(client, changeset)
    revision = changeset.issuerevisions.get(issue=any_added_issue)
    if own_change == 'note':
        revision.notes = 'A note of the editor'
        revision.save()
    else:
        IssueCreditRevision.objects.create(
          changeset=changeset, issue_revision=revision,
          creator=_creator_name('Some Other Editor'),
          credit_name='associate editor',
          credit_type_id=CREDIT_TYPES['editing'])

    page = _submit(client, changeset)

    assert changeset.state == states.OPEN
    assert OLD_DATA[old_data] in page


def test_changed_sequence_of_a_series_move_is_validated(
        client, any_indexer, any_country, any_added_story):
    """
    A sequence that differs is validated, also when the comparison names no
    field: a genre with other capitals is a change without a changed field.
    """
    changeset = _move(client, any_indexer, any_country, any_added_story.issue)
    _take_back(client, changeset)
    revision = changeset.storyrevisions.get()
    feature = _add_feature_object(revision, revision.issue.series.language)
    revision.previous().feature_name.add(feature)
    revision.genre = revision.genre.upper()
    revision.save()

    page = _submit(client, changeset)

    assert changeset.state == states.OPEN
    assert 'Either use the text feature field or the database objects.' \
           in page


def test_new_wrong_cover_order_in_a_series_move_is_refused(
        client, any_indexer, any_country, any_added_story,
        story_add_values):
    """The order of the covers is checked whatever changed in the issue."""
    changeset = _move(client, any_indexer, any_country, any_added_story.issue)
    _take_back(client, changeset)
    _cover(story_add_values, changeset, 2)

    page = _submit(client, changeset)

    assert changeset.state == states.OPEN
    assert 'The cover must be the first sequence.' in page


@pytest.mark.parametrize('change_type', ['issue', 'issue_bulk'])
def test_new_emblem_outside_a_series_move_is_validated(
        any_indexer, any_added_issue, change_type):
    """Only the move of a series sets the emblem without the editor."""
    _give_old_data(any_added_issue, 'no key date')
    changeset = Changeset.objects.create(
      change_type=CTYPES[change_type], indexer=any_indexer,
      state=states.OPEN)
    revision = IssueRevision.clone(any_added_issue, changeset=changeset)
    revision.brand_emblem.clear()

    invalid = validate_changeset_revisions(
      changeset, _request_for(any_indexer))

    assert invalid == [(revision, [OLD_DATA['no key date']])]


@pytest.mark.parametrize('with_same_names', [True, False])
def test_series_move_makes_no_error_of_its_own(
        client, any_indexer, any_country, any_added_issue, with_same_names):
    """
    Issues without errors have none after the move, whether they have an
    emblem or the No Publisher's Brand checkbox: what the move sets never
    needs the validation that it does not get.
    """
    _, unbranded = _two_issues_of_a_series(any_indexer, any_added_issue)
    unbranded.brand_emblem.clear()
    unbranded.revisions.get().brand_emblem.clear()
    for records in (type(unbranded).objects.filter(id=unbranded.id),
                    unbranded.revisions.all()):
        records.update(no_brand=True)

    changeset = _move(client, any_indexer, any_country, any_added_issue,
                      with_same_names)

    revisions = changeset.issuerevisions.all()
    assert len(revisions) == 2
    for revision in revisions:
        revision.compare_changes()
        assert revision.changed['indicia_publisher']
        assert validate_revision_for_transition(
          revision, _request_for(any_indexer)) == []
