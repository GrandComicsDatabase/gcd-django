import json

import pytest

from django.contrib.auth.models import Permission, User
from django.urls import reverse

from apps.gcd.models import Series, Story, StoryType, STORY_TYPES
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (BiblioEntryRevision, Changeset, CTYPES,
                            IssueRevision, ReprintRevision, RevisionLock,
                            StoryRevision)
from apps.oi.tests import test_sequence_workbench as bench
from apps.oi.tests.test_sequence_workbench_add_at_number import _added_rows
from apps.oi.tests.test_sequence_workbench_add_buttons import _Tree, _only

# The fixtures of the workbench tests: the sequence types and the change
# of one issue with one saved sequence.
reference_types = bench.reference_types
workbench = bench.workbench

ABOUT_COMICS = STORY_TYPES['about comics']
EMPTY = {'page_began': None, 'page_ended': None, 'abstract': '', 'doi': ''}
FILLED = {'page_began': 3, 'page_ended': 7, 'abstract': 'On lettering.',
          'doi': '10.1000/182'}


@pytest.fixture
def about_comics_story(any_indexer, any_added_series):
    """An "about comics" sequence in a series which has them."""
    Series.objects.filter(id=any_added_series.id).update(
      has_about_comics=True)
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=any_indexer, change_type=CTYPES['issue_add'])
    issue_revision = IssueRevision.objects.create(
      changeset=changeset, series=any_added_series, number='1',
      no_title=True, no_volume=True, no_isbn=True, no_barcode=True,
      no_rating=True, no_indicia_frequency=True, no_editing=True,
      publication_date='May 1990', key_date='1990-05-00')
    issue_revision.commit_to_display()
    revision = StoryRevision.objects.create(
      changeset=changeset, issue=issue_revision.issue,
      type=StoryType.objects.get(id=ABOUT_COMICS), sequence_number=0,
      title='How Comics Are Made', no_editing=True, page_count=4)
    # as done by the add_story view for "about comics" sequences
    biblio_revision = BiblioEntryRevision(storyrevision_ptr=revision)
    biblio_revision.__dict__.update(revision.__dict__)
    biblio_revision.save()
    StoryRevision.objects.get(id=revision.id).commit_to_display()
    return Story.objects.get(issue=issue_revision.issue)


@pytest.fixture
def target_revision(client, any_indexer, any_added_issue):
    """The reserved issue revision of an issue to copy into."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue',
                                'id': any_added_issue.id}))
    return IssueRevision.objects.get(issue=any_added_issue,
                                     changeset__state=states.OPEN)


def _copied(issue_revision):
    return issue_revision.changeset.storyrevisions.filter(
      issue=issue_revision.issue, type_id=ABOUT_COMICS).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('has_about_comics', [False, True])
def test_copy_of_about_comics_sequence(client, about_comics_story,
                                       target_revision, has_about_comics):
    Series.objects.filter(id=target_revision.series_id).update(
      has_about_comics=has_about_comics)

    client.post(reverse('confirm_copy_story',
                        kwargs={'issue_revision_id': target_revision.id,
                                'story_id': about_comics_story.id,
                                'sequence_number': 0}))

    assert _copied(target_revision) is has_about_comics


@pytest.mark.django_db
def test_matching_sequence_refuses_about_comics(client, about_comics_story,
                                               target_revision):
    assert not target_revision.series.has_about_comics
    reprint_revision = ReprintRevision.objects.create(
      changeset=target_revision.changeset, origin=about_comics_story,
      target_issue=target_revision.issue)

    client.post(reverse('create_matching_sequence',
                        kwargs={'reprint_revision_id': reprint_revision.id,
                                'issue_id': target_revision.issue.id,
                                'story_id': about_comics_story.id}))

    assert not _copied(target_revision)


@pytest.fixture
def typed_rows(client, workbench):
    """The issue change page after its Save gave two rows this type.

    One row is a sequence of the catalog, the other was added on the page.
    Neither ever passed through the full form. Gives the change, its issue
    revision, the row of the catalog and the added row; the client is
    logged in as the holder.
    """
    changeset, issue, story, user = workbench
    Series.objects.filter(id=issue.series_id).update(has_about_comics=True)
    reply = bench.add_request(changeset, issue, user)
    assert reply.status_code == 200, reply.content
    added_id = json.loads(reply.content)['row_id']
    client.force_login(user)
    data = bench.payload(changeset)
    for row in data['issues'][0]['rows']:
        row.update(type=ABOUT_COMICS, pages='2')
    response = client.post(reverse('save_changeset_sequences',
                                   kwargs={'id': changeset.id}),
                           json.dumps(data), content_type='application/json')
    assert response.status_code == 200, response.content
    rows = [StoryRevision.objects.get(id=row_id)
            for row_id in (story.id, added_id)]
    assert [row.type_id for row in rows] == [ABOUT_COMICS] * 2
    assert not BiblioEntryRevision.objects.exists()
    return changeset, issue, *rows


def _biblio_values(record):
    """The bibliographic fields of a sequence or of its revision."""
    return {field: getattr(record, field) for field in EMPTY}


def _fill(row):
    """Give the row the bibliographic fields, as the full form does."""
    record = BiblioEntryRevision(storyrevision_ptr=row)
    record.__dict__.update(row.__dict__)
    for field, value in FILLED.items():
        setattr(record, field, value)
    record.save()


def _duplicate(client, changeset, issue, row):
    """Copy the row with Duplicate Sequence; return the response."""
    data = {'version': bench.sequence_version(changeset), 'issue': issue.id,
            'duplicate': row.id}
    return client.post(reverse('add_changeset_sequence',
                               kwargs={'id': changeset.id}),
                       json.dumps(data), content_type='application/json')


def _confirm_copy(client, issue, row, **choices):
    """Press Confirm Copy on the page Duplicate Sequence & Edit opens."""
    return client.post(
        reverse('confirm_copy_story_revision',
                kwargs={'issue_revision_id': issue.id,
                        'story_revision_id': row.id}),
        {'confirm': 'Confirm Copy', **choices})


def _ids(changeset):
    """The ids of the sequence revisions of the change, in their order."""
    return list(changeset.storyrevisions.order_by('id')
                .values_list('id', flat=True))


def _copy_values(changeset, before):
    """The bibliographic fields of the one row added to the change."""
    copy_id = _only(_added_rows(changeset, before), 'copy')
    copy = BiblioEntryRevision.objects.get(id=copy_id)
    assert copy.type_id == ABOUT_COMICS
    return copy_id, _biblio_values(copy)


@pytest.mark.parametrize('position', [2, 3], ids=['catalog', 'added'])
def test_duplicate_and_edit_copies_a_row_typed_on_the_page(
        client, typed_rows, position):
    """The copy has empty bibliographic fields, and its full form opens."""
    changeset, issue, row = typed_rows[0], typed_rows[1], typed_rows[position]
    before = _ids(changeset)
    client.raise_request_exception = False

    response = _confirm_copy(client, issue, row)

    assert response.status_code == 302
    copy_id, values = _copy_values(changeset, before)
    assert values == EMPTY
    assert response.url == reverse('edit_revision', kwargs={
        'model_name': 'story', 'id': copy_id})
    assert client.get(response.url).status_code == 200


@pytest.mark.parametrize('position', [2, 3], ids=['catalog', 'added'])
def test_duplicate_sequence_copies_a_row_typed_on_the_page(
        client, typed_rows, position):
    """The copy is added at once, with empty bibliographic fields."""
    changeset, issue, row = typed_rows[0], typed_rows[1], typed_rows[position]
    before = _ids(changeset)
    client.raise_request_exception = False

    response = _duplicate(client, changeset, issue, row)

    assert response.status_code == 200
    copy_id, values = _copy_values(changeset, before)
    assert values == EMPTY
    assert json.loads(response.content)['row_id'] == copy_id


def test_approval_of_a_row_typed_on_the_page(
        client, typed_rows, any_country):
    """Both sequences reach the catalog with empty bibliographic fields."""
    changeset, issue, catalog_row, added_row = typed_rows
    # The change holds what it took from the catalog, as a reserved one.
    for held in (issue.issue, catalog_row.story):
        RevisionLock.objects.create(locked_object=held, changeset=changeset)
    editor = User.objects.create_user('approving-editor')
    Indexer.objects.create(user=editor, country=any_country)
    editor.user_permissions.add(*Permission.objects.filter(
        codename__in=('can_reserve', 'can_approve')))
    Changeset.objects.get(id=changeset.id).submit(notes='')
    Changeset.objects.get(id=changeset.id).assign(
        approver=editor, notes='')
    client.force_login(editor)
    client.raise_request_exception = False

    response = client.post(reverse('process', kwargs={'id': changeset.id}),
                           {'approve': 'Approve', 'comments': ''})

    assert response.status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    for row in (catalog_row, added_row):
        story = StoryRevision.objects.get(id=row.id).story
        assert story.type_id == ABOUT_COMICS
        assert _biblio_values(story.biblioentry) == EMPTY


@pytest.mark.parametrize('way', ['duplicate', 'copy page', 'leave out'])
def test_both_copies_keep_the_bibliographic_fields(client, typed_rows, way):
    """The fields of the source are in the copy, and stay in the source."""
    changeset, issue, _, row = typed_rows
    _fill(row)
    before = _ids(changeset)

    if way == 'duplicate':
        response = _duplicate(client, changeset, issue, row)
        assert response.status_code == 200
    else:
        choices = {'omit_story_details': 'on'} if way == 'leave out' else {}
        response = _confirm_copy(client, issue, row, **choices)
        assert response.status_code == 302

    assert _copy_values(changeset, before)[1] == FILLED
    assert _biblio_values(
        BiblioEntryRevision.objects.get(id=row.id)) == FILLED


def _full_form(client, row):
    """The address and the values of the full form of a row, as opened."""
    page = client.get(reverse('edit_revision', kwargs={
        'model_name': 'story', 'id': row.id}))
    assert page.status_code == 200
    form = _only(_Tree(page.content.decode()).root.find_all(
        lambda e: e.tag == 'form' and e.find_all(
            lambda b: b.attrs.get('name') == 'save_return')), 'full form')
    values = {}
    for field in form.find_all(lambda e: e.attrs.get('name')):
        name, kind = field.attrs['name'], field.attrs.get('type')
        if field.tag == 'textarea':
            values[name] = field.text().strip()
        elif field.tag == 'select':
            values[name] = [
                option.attrs.get('value', '') for option in field.find_all(
                    lambda e: e.tag == 'option' and 'selected' in e.attrs)]
        elif field.tag == 'input' and kind not in ('submit', 'button') and (
                kind != 'checkbox' or 'checked' in field.attrs):
            values[name] = field.attrs.get('value', '')
    return form.attrs['action'], values


@pytest.mark.parametrize('expected', [EMPTY, FILLED],
                         ids=['without a record', 'with a record'])
def test_save_and_return_opens_the_bibliographic_form(
        client, typed_rows, expected):
    """The full form is followed by the form of the bibliographic fields."""
    row = typed_rows[3]
    if expected is FILLED:
        _fill(row)
    address, values = _full_form(client, row)

    response = client.post(address, {
        **values, 'title': 'How Comics Are Lettered',
        'save_return': 'Save And Return To Changeset'})

    assert response.status_code == 302
    assert response.url == reverse('edit_revision', kwargs={
        'model_name': 'biblio_entry', 'id': row.id})
    assert client.get(response.url).status_code == 200
    record = BiblioEntryRevision.objects.get(id=row.id)
    assert record.title == 'How Comics Are Lettered'
    assert _biblio_values(record) == expected
