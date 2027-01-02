"""
A discard runs the same number of statements whatever the size of the
change, and frees the same locks as before: those of the sources of its
revisions, for each kind of change that takes a lock.
"""

import datetime
import io
from types import SimpleNamespace

import pytest
from PIL import Image as pyImage

from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.gcd.models import (Character, CharacterNameDetail, Cover, Creator,
                             CreatorNameDetail, CreditType, ImageType,
                             StoryType)
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (Changeset, CoverRevision, CTYPES,
                            IMP_APPROVER_VALUE, RevisionLock,
                            StoryCharacterRevision, StoryCreditRevision,
                            StoryRevision)
from apps.oi.tests.test_moved_sequence_reprints import (
  _add_issue, _add_reprint, _add_story, _move_story)
from apps.oi.tests.test_variant_add_comments import _variant_add_form_data
from apps.oi.views import _do_reserve
from apps.stddata.models import Date, Script


@pytest.fixture
def people(any_indexer, any_country, any_language):
    """
    The indexer, an approver, and the creator, credit types and character
    that the sequences name.
    """
    for name in ('member', 'indexer', 'editor'):
        Group.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    approver = User.objects.create_user(
      'someeditor', email='editor@example.org', is_superuser=True)
    # a full member already, so that no approval promotes him
    Indexer.objects.create(user=approver, country=any_country, imps=5000)
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    creator = Creator.objects.create(
      gcd_official_name='Some Artist', birth_date=Date.objects.create(),
      death_date=Date.objects.create())
    name = CreatorNameDetail.objects.create(
      name='Some Artist', sort_name='Artist, Some', creator=creator,
      in_script=script)
    credit_types = [CreditType.objects.get_or_create(
                      name=role, defaults={'sort_code': sort_code})[0]
                    for role, sort_code in (('script', 1), ('pencils', 2))]
    character = Character.objects.create(
      name='Some Character', sort_name='Some Character', disambiguation='',
      year_first_published=1980, language=any_language, description='',
      notes='')
    character_name = CharacterNameDetail.objects.create(
      name='Some Character', sort_name='Some Character',
      character=character, is_official_name=True)
    return SimpleNamespace(indexer=any_indexer, approver=approver,
                           name=name, credit_types=credit_types,
                           character=character_name)


def _add_sequences(changeset, issue, numbers, people):
    """Add a sequence with two credits and a character for each number."""
    comic = StoryType.objects.get(name='comic story')
    for number in numbers:
        story = StoryRevision.objects.create(
          changeset=changeset, issue=issue, type=comic,
          sequence_number=number, page_count=1, no_colors=True,
          no_editing=True)
        for credit_type in people.credit_types:
            StoryCreditRevision.objects.create(
              changeset=changeset, story_revision=story,
              creator=people.name, credit_type=credit_type)
        StoryCharacterRevision.objects.create(
          changeset=changeset, story_revision=story,
          character=people.character)


def _review(changeset, approver):
    """Submit the change and give it to the approver."""
    Changeset.objects.get(id=changeset.id).submit(notes='')
    Changeset.objects.get(id=changeset.id).assign(approver=approver,
                                                  notes='')
    return Changeset.objects.get(id=changeset.id)


def _grow(issue, people, count):
    """Give the issue count sequences in all, with an approved change."""
    changeset = _do_reserve(people.indexer, issue, 'issue')
    _add_sequences(changeset, issue,
                   range(issue.active_stories().count(), count), people)
    _review(changeset, people.approver).approve(notes='')


def _edit(issue, people, add=True):
    """An open edit of the whole issue, with one sequence more if add."""
    changeset = _do_reserve(people.indexer, issue, 'issue')
    if add:
        _add_sequences(changeset, issue, [issue.active_stories().count()],
                       people)
    return changeset


def _discard_as_approver(client, changeset, approver):
    """The approver discards the change; return the statements it ran."""
    client.force_login(approver)
    with CaptureQueriesContext(connection) as queries:
        response = client.post(
          reverse('process', kwargs={'id': changeset.id}),
          {'discard': '', 'comments': 'Not this way.'})
    assert response.status_code == 302
    return queries.captured_queries


def _sources(changeset):
    """The content type and id of the source of each revision."""
    return {(ContentType.objects.get_for_model(revision.source).id,
             revision.source.id)
            for revision in changeset.revisions
            if revision.source is not None}


def _locks(changeset):
    """The content type and object id of each lock of the change."""
    return set(changeset.revision_locks.values_list('content_type_id',
                                                    'object_id'))


def _locked(keys):
    """The keys among these that still have a lock."""
    return {(content_type_id, object_id)
            for content_type_id, object_id in keys
            if RevisionLock.objects.filter(content_type_id=content_type_id,
                                           object_id=object_id).exists()}


@pytest.mark.django_db
def test_discard_runs_the_same_statements_for_two_and_five_sequences(
      client, any_added_issue, people):
    """
    The discard of an edit by the approver: the statements of the request
    do not grow with the sequences.
    """
    _grow(any_added_issue, people, 2)
    small = _discard_as_approver(
      client, _review(_edit(any_added_issue, people), people.approver),
      people.approver)
    _grow(any_added_issue, people, 5)
    large = _discard_as_approver(
      client, _review(_edit(any_added_issue, people), people.approver),
      people.approver)

    assert len(large) == len(small)
    assert len([query for query in large
                if 'oi_revision_lock' in query['sql']]) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('caller', ['approver', 'indexer', 'sweep'])
def test_discard_leaves_no_lock_and_no_open_revision(
      client, any_added_issue, people, caller):
    """
    The approver from the queue, the indexer on the confirmation page or
    the sweep of old reservations: after the discard the change holds no
    lock, none of its sources is locked, no revision is committed or
    keeps its previous revision, and each revision was saved.
    """
    _grow(any_added_issue, people, 2)
    # the sweep submits a change that adds something
    changeset = _edit(any_added_issue, people, add=caller != 'sweep')
    if caller == 'approver':
        changeset = _review(changeset, people.approver)
    sources = _sources(changeset)
    assert len(sources) == 1 + 2 * 4
    assert _locks(changeset) == sources
    assert all(revision.previous_revision_id
               for revision in changeset.revisions
               if revision.source is not None)
    long_ago = timezone.now() - datetime.timedelta(days=400)
    for revision_set in changeset._revision_sets():
        revision_set.update(modified=long_ago)
    imps = Indexer.objects.get(user=people.approver).imps

    if caller == 'approver':
        _discard_as_approver(client, changeset, people.approver)
    elif caller == 'indexer':
        client.force_login(people.indexer)
        response = client.post(
          reverse('confirm_discard',
                  kwargs={'id': changeset.id, 'has_comment': 0}),
          {'discard': ''})
        assert response.status_code == 302
    else:
        Changeset.objects.filter(id=changeset.id).update(created=long_ago)
        client.force_login(people.approver)
        assert client.get(reverse('clear_issues')).status_code == 200

    changeset = Changeset.objects.get(id=changeset.id)
    assert changeset.state == states.DISCARDED
    assert not changeset.revision_locks.exists()
    assert not _locked(sources)
    revisions = list(changeset.revisions)
    assert len(revisions) == 1 + (2 if caller == 'sweep' else 3) * 4
    assert all(revision.committed is False for revision in revisions)
    assert all(revision.previous_revision_id is None
               for revision in revisions if revision.source is not None)
    assert all(revision.modified > long_ago for revision in revisions)
    assert Indexer.objects.get(user=people.approver).imps == imps + (
      IMP_APPROVER_VALUE if caller == 'approver' else 0)


@pytest.mark.django_db
@pytest.mark.parametrize('change_type',
                         [name for name in CTYPES if name != 'unknown'])
def test_discard_of_each_kind_of_change(any_indexer, change_type):
    """Each kind of revision of each kind of change can be discarded."""
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN,
      change_type=CTYPES[change_type])

    changeset.discard(any_indexer)

    assert Changeset.objects.get(id=changeset.id).state == states.DISCARDED


def _discard_frees_the_sources(changeset, discarder):
    """
    The locks of the change are those of the sources of its revisions,
    and the discard leaves none of them and no open revision.
    """
    changeset = Changeset.objects.get(id=changeset.id)
    sources = _sources(changeset)
    assert sources
    assert _locks(changeset) == sources

    changeset.discard(discarder)

    assert not RevisionLock.objects.filter(changeset=changeset).exists()
    assert not _locked(sources)
    assert all(revision.committed is False for revision in
               Changeset.objects.get(id=changeset.id).revisions)


@pytest.fixture
def media_root(tmp_path):
    """Keep the uploaded scans in a temporary folder."""
    (tmp_path / 'img' / 'gcd' / 'new_covers' / 'tmp').mkdir(parents=True)
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


def _scan(width=600, height=900):
    """The bytes of a white JPEG."""
    data = io.BytesIO()
    pyImage.new('RGB', (width, height), 'white').save(data, 'JPEG')
    return data.getvalue()


def _post_image(client, url):
    """Upload a scan to the image form at url; its change is submitted."""
    response = client.post(url, {
      'image': SimpleUploadedFile('scan.jpg', _scan(), 'image/jpeg'),
      'comments': ''})
    assert response.status_code == 302


def _approved_cover(issue, indexer):
    """A cover of the issue with its approved upload."""
    cover = Cover.objects.create(issue=issue)
    upload = Changeset.objects.create(
      indexer=indexer, state=states.APPROVED, change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=upload, cover=cover, issue=issue,
                                 committed=True)
    return cover


@pytest.mark.django_db
def test_discard_of_a_cover_replacement(client, any_added_issue, people,
                                        media_root):
    """The lock taken on the cover before its change exists."""
    cover = _approved_cover(any_added_issue, people.indexer)
    client.force_login(people.indexer)
    response = client.post(
      reverse('replace_cover', kwargs={'cover_id': cover.id}),
      {'scan': SimpleUploadedFile('scan.jpg', _scan(), 'image/jpeg'),
       'source': 'scanned myself', 'comments': ''})
    assert response.status_code == 302

    _discard_frees_the_sources(
      Changeset.objects.get(coverrevisions__cover=cover,
                            state__in=states.ACTIVE), people.approver)


@pytest.mark.django_db
def test_discard_of_a_gatefold_cover_replacement(client, any_added_issue,
                                                 people, media_root):
    """The same for the gatefold cover, which takes the lock again."""
    cover = _approved_cover(any_added_issue, people.indexer)
    scan_name = '%d_%d_%d.jpg' % (people.indexer.id, any_added_issue.id,
                                  cover.id)
    (media_root / 'img' / 'gcd' / 'new_covers' / 'tmp' / scan_name) \
        .write_bytes(_scan(1000, 600))
    client.force_login(people.indexer)
    response = client.post(reverse('gatefold_cover'), {
      'left': 0, 'width': 500, 'real_width': 1000, 'top': 0, 'height': 600,
      'issue_id': any_added_issue.id, 'cover_id': cover.id,
      'scan_name': scan_name, 'source': 'scanned myself', 'comments': ''})
    assert response.status_code == 302

    _discard_frees_the_sources(
      Changeset.objects.get(coverrevisions__cover=cover,
                            state__in=states.ACTIVE), people.approver)


@pytest.mark.django_db
def test_discard_of_an_image_replacement(client, any_added_issue, people,
                                         media_root):
    """The lock taken on the image before its change exists."""
    ImageType.objects.get_or_create(
      name='IndiciaScan', defaults={'description': 'Indicia Scan'})
    client.force_login(people.indexer)
    _post_image(client, reverse('upload_image', kwargs={
      'model_name': 'issue', 'id': any_added_issue.id,
      'image_type': 'IndiciaScan'}))
    upload = Changeset.objects.get(state=states.PENDING)
    upload.assign(approver=people.approver, notes='')
    upload.approve(notes='')
    _post_image(client, reverse('replace_image', kwargs={
      'model_name': 'issue', 'id': any_added_issue.id,
      'image_id': upload.imagerevisions.get().image.id}))

    _discard_frees_the_sources(
      Changeset.objects.get(change_type=CTYPES['image'],
                            state=states.PENDING), people.approver)


@pytest.mark.django_db
@pytest.mark.parametrize('base', ['issue', 'cover'])
def test_discard_of_a_variant_added_with_its_base(client, any_added_issue,
                                                  people, base):
    """The base issue, or its cover, reserved into the change."""
    _grow(any_added_issue, people, 2)
    kwargs = {'issue_id': any_added_issue.id}
    if base == 'cover':
        kwargs['cover_id'] = _approved_cover(any_added_issue,
                                             people.indexer).id
    data = _variant_add_form_data(any_added_issue, people.indexer)
    data['edit_with_base'] = 'Save New Variant Issue And Edit Both'
    client.force_login(people.indexer)
    response = client.post(reverse('add_variant_issue', kwargs=kwargs),
                           data)
    assert response.status_code == 302

    _discard_frees_the_sources(
      Changeset.objects.get(change_type=CTYPES['variant_add'],
                            state=states.OPEN), people.indexer)


@pytest.mark.django_db
def test_discard_of_two_issues_with_a_moved_sequence(client, any_added_issue,
                                                     people):
    """The second issue and the reprint links of the moved sequence."""
    issue_two = _add_issue(any_added_issue, people.indexer, '43')
    other = _add_issue(issue_two, people.indexer, '44')
    moved = _add_story(any_added_issue, people.indexer, 0, 'Moved Story')
    _add_reprint(people.indexer,
                 _add_story(other, people.indexer, 0, 'Origin Story'), moved)
    client.force_login(people.indexer)
    response = client.post(reverse(
      'reserve_two_issues', kwargs={'issue_one_id': any_added_issue.id,
                                    'issue_two_id': issue_two.id}))
    assert response.status_code == 302
    changeset = Changeset.objects.get(change_type=CTYPES['two_issues'],
                                      state=states.OPEN)
    _move_story(client, changeset, moved, issue_two)
    assert changeset.reprintrevisions.exists()

    _discard_frees_the_sources(changeset, people.indexer)
