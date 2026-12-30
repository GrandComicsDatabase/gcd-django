"""What the server does with a request that writes on an "also known as"
record, also one that no page offers.

Sources: #1179: "The record holds only the second series, the number
printed for it and its place in that series. Its other fields stay
empty: cover, sequences and issue data are shown from the indexed
issue."

A request that names the revision of a record in a change is refused: the
page says why, leads back to the change, and nothing is saved. A request
that starts at the page address of a record goes to the indexed issue, as
Upload Cover does. Each request is also sent for an issue or a variant,
where it works.
"""

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.gcd.models import Cover, ImageType, Reprint, StoryType
from apps.indexer.views import ViewTerminationError
from apps.oi import states
from apps.oi.models import (
    Changeset, CoverRevision, CTYPES, ImageRevision, IssueRevision,
    ReprintRevision, StoryRevision)
from apps.oi.tests.test_also_known_as_change_guards import (
    _approved_variant)
from apps.oi.tests.test_also_known_as_change_pages import (
    _add_record, _add_variant, _page_reserve, _record_revision, _text,
    _with_cover_sequence, catalog, indexer)
from apps.oi.tests.test_also_known_as_chosen_issue import (
    _choose, _scan, media_root)
from apps.oi.tests.test_also_known_as_double_save import _refused
from apps.oi.tests.test_also_known_as_editing import _data, _forms
from apps.oi.tests.test_also_known_as_review_pages import _form_to
from apps.oi.tests.test_import_table_after_added_issue import (
    FORMATS, _file, _page_reserve_record)
from apps.oi.views import refuse_data_of_a_record

# the fixtures of the shared files, which pytest finds by these names
__all__ = ['catalog', 'indexer', 'media_root']

REFUSAL = 'An "also known as" record holds only its series, its number ' \
          'and its place.'


def _reserved_record(client, catalog):
    """Return the revision of the approved record, alone in its change."""
    return _page_reserve_record(client,
                                catalog.record).issuerevisions.get()


def _new_record(client, catalog):
    """Return the revision of a new record in the change of #1."""
    changeset = _add_record(client, _page_reserve(client, catalog.base),
                            catalog.second, catalog.numbers['13'], '33')
    return _record_revision(changeset)


RECORDS = pytest.mark.parametrize(
    'record_of', (_reserved_record, _new_record),
    ids=('reserved-record', 'new-record'))


def _state(changeset):
    """Return everything a request can write on the issues of a change."""
    changeset = Changeset.objects.get(id=changeset.id)
    return (
        changeset.change_type,
        list(changeset.issuerevisions.order_by('id').values()),
        list(changeset.storyrevisions.order_by('id').values()),
        list(changeset.coverrevisions.order_by('id').values()),
        list(changeset.reprintrevisions.order_by('id').values()),
        list(changeset.issuecreditrevisions.order_by('id').values()))


def _assert_refused(client, revision, send):
    """Call `send`, which makes one request on the record: the answer is
    the refusal, which names the issue of the record and links to the
    change, and nothing is written."""
    changeset = revision.changeset
    before = _state(changeset)
    _refused(client, send(), changeset,
             '%s Make this change on the issue it names, %s.'
             % (REFUSAL, revision.variant_of))
    assert _state(changeset) == before


def _variant_revision(client, catalog):
    """Return the revision of a new variant in the change of #2."""
    changeset = _add_variant(client, _page_reserve(client, catalog.plain),
                             catalog.plain)
    return changeset.issuerevisions.get(issue=None)


def _story_url(name, revision, **kwargs):
    """Return an address that adds a sequence to an issue revision."""
    return reverse(name, kwargs=dict(
        issue_revision_id=revision.id, changeset_id=revision.changeset_id,
        **kwargs))


def _button(form):
    """Return the first button of a form that is not a cancel."""
    return next(submit for submit in form['submits']
                if not (submit[0] or '').startswith('cancel'))


# Import from a file


@pytest.mark.django_db
@pytest.mark.parametrize('file_format', FORMATS)
@pytest.mark.parametrize('kind', ('Issue', 'Sequences'))
def test_no_file_is_imported_into_a_record(client, indexer, catalog, kind,
                                           file_format):
    """A reserved record takes no price, no page count and no sequence
    from a file, in each format."""
    revision = _reserved_record(client, catalog)
    name = 'import_issue' if kind == 'Issue' else 'import_stories'
    url = reverse(name, kwargs={'issue_id': catalog.record.id,
                                'changeset_id': revision.changeset_id})
    number = '34' if kind == 'Issue' else None

    _assert_refused(client, revision, lambda: client.post(url, {
        'Import %s (%s)' % (kind, file_format): '',
        file_format.lower(): '',
        'flatfile': SimpleUploadedFile(
            'upload', _file(file_format, number).encode())}))


# Sequences


@pytest.mark.django_db
@RECORDS
@pytest.mark.parametrize('query', (
    {'added_sequence_number': '0'},
    {'added_sequence_number': '0', 'copy': 'Copy Sequence'},
    {'added_sequence_number': '0', 'copy_cover': 'Copy Cover'}),
    ids=('add', 'copy', 'copy-cover'))
def test_no_form_adds_a_sequence_to_a_record(client, indexer, catalog,
                                             record_of, query):
    """The pages to add or copy a sequence do not open for a record."""
    revision = record_of(client, catalog)

    _assert_refused(client, revision, lambda: client.get(
        _story_url('add_story', revision), query))


@pytest.mark.django_db
@RECORDS
def test_no_sequence_is_saved_on_a_record(client, indexer, catalog,
                                          record_of):
    """The filled form of Add Sequence, sent for a record, saves nothing;
    the same form sent for a new variant saves its cover sequence."""
    variant = _variant_revision(client, catalog)
    url = _story_url('add_story', variant)
    form = _form_to(client.get(url, {'added_sequence_number': '0'}), url)
    data = _data(
        form, submit=_button(form), title='New Cover', page_count='1',
        type=StoryType.objects.get(name='cover').id, pencils='Penciller',
        inks='Inker', no_script='on', no_colors='on', no_letters='on',
        no_editing='on')
    revision = record_of(client, catalog)

    _assert_refused(client, revision, lambda: client.post(
        _story_url('add_story', revision), data))

    assert client.post(url, data).status_code == 302
    assert variant.ordered_story_revisions().get().title == 'New Cover'


def _copy_story(client, revision, story):
    """Confirm the copy of an approved sequence into an issue revision,
    and once more where the page asks it for a cover."""
    url = reverse('confirm_copy_story', kwargs={
        'issue_revision_id': revision.id, 'story_id': story.id,
        'sequence_number': 0})
    response = client.post(url, {'confirm': 'yes'})
    if response.status_code == 200:
        form = _form_to(response, url)
        if form is not None:
            response = client.post(url, _data(form, submit=_button(form)))
    return response


@pytest.mark.django_db
@RECORDS
def test_no_sequence_is_copied_to_a_record(client, indexer, catalog,
                                           record_of):
    """The copy of a cover sequence confirmed for a record saves nothing;
    confirmed for a new variant it is saved."""
    variant = _variant_revision(client, catalog)
    revision = record_of(client, catalog)

    _assert_refused(client, revision, lambda: _copy_story(
        client, revision, catalog.story))

    assert _copy_story(client, variant, catalog.story).status_code == 302
    assert variant.ordered_story_revisions().count() == 1


@pytest.mark.django_db
def test_no_sequence_of_the_change_is_copied_to_a_record(client, indexer,
                                                         catalog):
    """The copy of a sequence of #1 confirmed for its new record saves
    nothing; confirmed for #1 it is saved."""
    record = _new_record(client, catalog)
    base = record.changeset.issuerevisions.get(issue=catalog.base)
    story = record.changeset.storyrevisions.get()

    def copy_to(revision):
        """Confirm the copy of the sequence into an issue revision."""
        return client.post(reverse('confirm_copy_story_revision', kwargs={
            'issue_revision_id': revision.id,
            'story_revision_id': story.id}))

    _assert_refused(client, record, lambda: copy_to(record))

    assert copy_to(base).status_code == 302
    assert base.ordered_story_revisions().count() == 2


# Fields and series of the record


@pytest.mark.django_db
@RECORDS
def test_no_field_is_copied_to_a_record(client, indexer, catalog,
                                        record_of):
    """Compare and Copy does not open for a record and copies no field to
    it; to a reserved issue it copies the publication date."""
    revision = record_of(client, catalog)
    data = {'field_to_copy': ['publication_date', 'page_count']}

    def url(target):
        """Return the address that copies from #1 to a revision."""
        return reverse('compare_issues_copy', kwargs={
            'issue_revision_id': target.id, 'issue_id': catalog.base.id})

    _assert_refused(client, revision, lambda: client.get(url(revision)))
    _assert_refused(client, revision,
                    lambda: client.post(url(revision), data))

    issue = _page_reserve(client, catalog.plain).issuerevisions.get()
    IssueRevision.objects.filter(id=issue.id).update(publication_date='')
    assert client.post(url(issue), data).status_code == 302
    issue.refresh_from_db()
    assert issue.publication_date == 'May 2026'


@pytest.mark.django_db
@RECORDS
def test_a_record_is_not_moved_to_another_series(client, indexer, catalog,
                                                 record_of):
    """A move of the record into the series of its issue would name the
    issue twice in one series."""
    revision = record_of(client, catalog)
    url = reverse('move_issue', kwargs={
        'issue_revision_id': revision.id,
        'series_id': catalog.base_series.id})

    _assert_refused(client, revision, lambda: client.get(url))
    _assert_refused(client, revision, lambda: client.post(url))


@pytest.mark.django_db
def test_a_record_is_refused_at_any_place_of_the_list(
        client, indexer, catalog):
    """One record among the issue revisions given to the check is enough,
    first or last; the issue alone passes."""
    changeset = _add_record(client, _page_reserve(client, catalog.plain),
                            catalog.second, catalog.numbers['13'], '33')
    record = _record_revision(changeset)
    issue = changeset.issuerevisions.get(issue=catalog.plain)
    request = client.get(
        reverse('edit', kwargs={'id': changeset.id})).wsgi_request

    refuse_data_of_a_record(request, issue)
    for revisions in ((record, issue), (issue, record)):
        with pytest.raises(ViewTerminationError):
            refuse_data_of_a_record(request, *revisions)


# Covers


@pytest.mark.django_db
def test_no_cover_is_moved_to_a_record(client, indexer, catalog):
    """The cover of #1 does not go to its new record, by the page of the
    move or by its button; to a new variant it goes."""
    cover = Cover.objects.create(issue=catalog.plain)
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    record = _record_revision(changeset)
    page = reverse('move_cover', kwargs={'id': changeset.id})
    url = reverse('move_cover', kwargs={'id': changeset.id,
                                        'cover_id': cover.id})

    _assert_refused(client, record, lambda: client.get(page))
    _assert_refused(client, record, lambda: client.post(url))

    remove = reverse('remove_variant_revision', kwargs={'id': record.id})
    assert client.post(remove).status_code == 302
    changeset = _add_variant(client, changeset, catalog.plain)
    CoverRevision.objects.create(
        changeset=Changeset.objects.create(
            indexer=indexer, state=states.APPROVED,
            change_type=CTYPES['cover']),
        cover=cover, issue=catalog.plain, committed=True)
    assert client.get(page).status_code == 200
    assert client.post(url).status_code == 302
    assert changeset.coverrevisions.get().cover == cover


# Variants


@pytest.mark.django_db
def test_no_variant_is_added_to_a_record_in_its_change(client, indexer,
                                                       catalog):
    """Add Variant Issue does not open for a reserved record, and the
    filled form of an issue, sent for the record, saves nothing."""
    revision = _reserved_record(client, catalog)
    url = _story_url('add_variant_to_issue_revision', revision)

    _assert_refused(client, revision, lambda: client.get(url))
    _assert_refused(client, revision, lambda: client.post(
        url, {'number': '34', 'variant_name': 'Cover B'}))


@pytest.mark.django_db
@pytest.mark.parametrize('button', ('add', 'edit_with_base'))
def test_a_variant_added_at_a_record_is_one_of_its_issue(
        client, indexer, catalog, button):
    """The form opened at the address of the record is the one of #3, and
    a variant sent to that address is a variant of #3, alone or in one
    change with it."""
    url = reverse('add_variant_issue',
                  kwargs={'issue_id': catalog.record.id})
    issue_url = reverse('add_variant_issue',
                        kwargs={'issue_id': catalog.known.id})
    page = client.get(url)
    assert _form_to(page, url) is None
    form = _form_to(page, issue_url)
    submit = next(s for s in form['submits'] if s[0] == button)

    client.post(url, _data(form, submit=submit, variant_name='Cover B'))

    variant = IssueRevision.objects.get(variant_name='Cover B')
    assert (variant.variant_of, variant.series) == (catalog.known,
                                                    catalog.base_series)
    assert variant.changeset.issuerevisions.count() == (
        1 if button == 'add' else 2)


@pytest.mark.django_db
def test_a_variant_for_a_cover_of_the_issue_at_a_record(client, indexer,
                                                        catalog):
    """The form of a variant with a cover of #3 opens at the address of
    the record too; a cover of another issue is refused at both."""
    cover = Cover.objects.create(issue=catalog.known)
    other = Cover.objects.create(issue=catalog.plain)
    for issue in (catalog.known, catalog.record):
        page = client.get(reverse('add_variant_issue', kwargs={
            'issue_id': issue.id, 'cover_id': cover.id}))
        assert _form_to(page, reverse('add_variant_issue', kwargs={
            'issue_id': catalog.known.id,
            'cover_id': cover.id})) is not None

        page = client.get(reverse('add_variant_issue', kwargs={
            'issue_id': issue.id, 'cover_id': other.id}), follow=True)
        assert 'Selected cover does not correspond to selected issue.' \
            in _text(page)


# Two issues in one change


@pytest.mark.django_db
def test_two_issues_started_at_a_record_edits_its_issue(client, indexer,
                                                        catalog):
    """Edit With Another Issue at the address of the record names #3 and
    reserves #3 with the issue chosen; #3 itself cannot be chosen, and
    Cancel goes to its page."""
    start = reverse('edit_two_issues',
                    kwargs={'issue_id': catalog.record.id})
    cancelled = client.post(client.get(start).url, {'cancel': 'Cancel'})
    assert cancelled.url == catalog.known.get_absolute_url()
    refused = _choose(client, start, catalog.known)
    assert 'Choose an issue other than Test Series' in _text(refused)

    page = _choose(client, start, catalog.plain)
    assert 'Second Series' not in _text(page)
    form = next(form for form in _forms(page)
                if 'edit_with' in form['action'])
    assert client.post(form['action'], _data(form)).status_code == 302

    changeset = Changeset.objects.get(state=states.OPEN)
    assert changeset.change_type == CTYPES['two_issues']
    assert {revision.issue for revision in
            changeset.issuerevisions.all()} == {catalog.known,
                                                catalog.plain}


@pytest.mark.django_db
def test_two_issues_posted_from_a_record_edits_its_issue(client, indexer,
                                                         catalog):
    """A confirmation sent with the id of the record as the first issue
    reserves #3."""
    response = client.post(reverse('reserve_two_issues', kwargs={
        'issue_one_id': catalog.record.id,
        'issue_two_id': catalog.plain.id}))

    assert response.status_code == 302
    changeset = Changeset.objects.get(state=states.OPEN)
    assert {revision.issue for revision in
            changeset.issuerevisions.all()} == {catalog.known,
                                                catalog.plain}


# Scans of the indicia


@pytest.mark.django_db
def test_an_indicia_scan_sent_to_a_record_goes_to_its_issue(
        client, indexer, catalog, media_root):
    """The upload page at the address of the record names #3, and the
    scan sent there is one of #3; a variant keeps its own."""
    ImageType.objects.get_or_create(
        name='IndiciaScan', defaults={'unique': True,
                                      'description': 'indicia scan'})
    variant = _approved_variant(indexer, catalog.known, 'Cover B')
    content_type = ContentType.objects.get_for_model(catalog.known)
    for sent, wanted in ((catalog.record, catalog.known),
                         (variant, variant)):
        url = reverse('upload_image', kwargs={
            'model_name': 'issue', 'id': sent.id,
            'image_type': 'IndiciaScan'})
        assert 'Second Series' not in _text(client.get(url))

        assert client.post(url, {
            'image': _scan(), 'marked': '',
            'comments': ''}).status_code == 302

        image = ImageRevision.objects.latest('id')
        assert (image.content_type, image.object_id) == (content_type,
                                                         wanted.id)


# Reprint links


def _reprint_of(catalog):
    """Return an approved reprint link from #1 to #2."""
    link = Reprint.objects.create(origin_issue=catalog.base,
                                  target_issue=catalog.plain, notes='')
    changeset = Changeset.objects.create(
        indexer=catalog.indexer, state=states.APPROVED,
        change_type=CTYPES['issue'])
    ReprintRevision.objects.create(
        reprint=link, changeset=changeset, origin_issue=catalog.base,
        target_issue=catalog.plain, notes='', committed=True)
    return link


@pytest.mark.django_db
@RECORDS
def test_no_page_starts_a_reprint_link_of_a_record(client, indexer,
                                                   catalog, record_of):
    """The selector of the other side of a reprint link does not open for
    a record; a link belongs to the indexed issue."""
    revision = record_of(client, catalog)

    _assert_refused(client, revision, lambda: client.get(
        reverse('add_issue_reprint', kwargs={
            'issue_id': revision.id,
            'changeset_id': revision.changeset_id})))


@pytest.mark.django_db
@pytest.mark.parametrize('direction', ('from', 'to'))
@pytest.mark.parametrize('first', ('record', 'story'))
@pytest.mark.parametrize('second', ('issue', 'story'))
def test_no_reprint_link_is_saved_in_the_change_of_a_record(
        client, indexer, catalog, first, second, direction):
    """A new link confirmed in the change of a reserved record saves
    nothing, of the record or of a sequence of #1."""
    other = _with_cover_sequence(indexer, catalog.plain)
    revision = _reserved_record(client, catalog)
    name, ends = {
        'record': ('issue', {'issue_one_id': catalog.record.id}),
        'story': ('story', {'story_one_id': catalog.story.id})}[first]
    ends[second + '_two_id'] = {'issue': catalog.plain, 'story': other}[
        second].id

    _assert_refused(client, revision, lambda: client.post(
        reverse('save_%s_%s_reprint' % (name, second), kwargs=dict(
            ends, reprint_revision_id='None',
            changeset_id=revision.changeset_id)),
        {'direction': direction, 'reprint_link_notes': '',
         'comments': ''}))


@pytest.mark.django_db
@pytest.mark.parametrize('direction', ('from', 'to'))
def test_no_reprint_link_of_a_sequence_is_saved_beside_a_new_record(
        client, indexer, catalog, direction):
    """The page that confirms a link of a sequence of #2 is open while a
    record joins the change of #2: neither the link nor the reprint notes
    are saved."""
    _with_cover_sequence(indexer, catalog.plain)
    changeset = _page_reserve(client, catalog.plain)
    sequence = changeset.storyrevisions.get()
    _add_record(client, changeset, catalog.second, catalog.numbers['13'],
                '33')

    response = client.post(
        reverse('save_revision_issue_reprint', kwargs={
            'reprint_revision_id': 'None', 'changeset_id': changeset.id,
            'story_revision_id': sequence.id,
            'issue_two_id': catalog.numbers['13'].id}),
        {'direction': direction, 'reprint_link_notes': '',
         'reprint_notes': 'not saved', 'comments': ''})

    assert 'Reprint links are edited while the changeset holds one issue.' \
        in _text(response)
    assert not changeset.reprintrevisions.exists()
    sequence.refresh_from_db()
    assert sequence.reprint_notes == ''


@pytest.mark.django_db
@pytest.mark.parametrize('direction', ('from', 'to'))
def test_a_reprint_link_sent_with_a_record_is_one_of_its_issue(
        client, indexer, catalog, direction):
    """In the change of #3, a link confirmed with the id of the record as
    the first issue is a link of #3."""
    changeset = _page_reserve(client, catalog.known)

    response = client.post(
        reverse('save_issue_issue_reprint', kwargs={
            'reprint_revision_id': 'None',
            'issue_one_id': catalog.record.id,
            'changeset_id': changeset.id,
            'issue_two_id': catalog.plain.id}),
        {'direction': direction, 'reprint_link_notes': '',
         'comments': ''})

    assert response.status_code == 302
    link = changeset.reprintrevisions.get()
    ends = [link.origin_issue, link.target_issue]
    assert ends == ([catalog.plain, catalog.known] if direction == 'from'
                    else [catalog.known, catalog.plain])


@pytest.mark.django_db
def test_no_reprint_link_is_reserved_in_the_change_of_a_record(
        client, indexer, catalog):
    """An approved link is not taken into the change of a reserved
    record; the change of one of its issues takes it."""
    catalog.indexer = indexer
    link = _reprint_of(catalog)
    revision = _reserved_record(client, catalog)

    def reserve(changeset):
        """Click the edit of the notes of the link, in a change."""
        return client.post(
            reverse('reserve_reprint', kwargs={
                'reprint_id': link.id, 'changeset_id': changeset.id}),
            {'edit_note_origin': 'Edit Note'})

    _assert_refused(client, revision,
                    lambda: reserve(revision.changeset))

    changeset = _page_reserve(client, catalog.base)
    assert reserve(changeset).status_code == 302
    assert changeset.reprintrevisions.get().reprint == link


# Data that another change or another page changed in between


@pytest.mark.django_db
def test_nothing_is_added_to_a_removed_record(client, indexer, catalog):
    """A sequence or a variant sent for a record that Remove New Also
    Known As Issue removed in between is not found: nothing is saved."""
    record = _new_record(client, catalog)
    url = _story_url('add_story', record)
    assert client.post(reverse('remove_variant_revision', kwargs={
        'id': record.id})).status_code == 302
    before = _state(record.changeset)

    variant_url = _story_url('add_variant_to_issue_revision', record)

    assert client.post(url, {'title': 'Late'}).status_code == 404
    assert client.post(variant_url,
                       {'variant_name': 'Late'}).status_code == 404

    assert _state(record.changeset) == before
    assert not StoryRevision.objects.filter(title='Late').exists()


@pytest.mark.django_db
def test_an_issue_being_deleted_is_not_moved(client, indexer, catalog):
    """The page of a move opened before the issue was put up for deletion
    moves nothing: the revision that deletes an issue is not found."""
    issue = catalog.plain
    assert client.post(
        reverse('delete_revision',
                kwargs={'model_name': 'issue', 'id': issue.id}),
        {'comments': 'Indexed twice'}).status_code == 302
    revision = IssueRevision.objects.get(issue=issue, deleted=True)

    response = client.post(reverse('move_issue', kwargs={
        'issue_revision_id': revision.id,
        'series_id': catalog.second.id}))

    assert response.status_code == 404
    revision.refresh_from_db()
    assert revision.series == catalog.base_series
