"""Two buttons of one change page clicked at the same moment, in two
windows or by a double click: Save New Also Known As Issue, Save New
Variant, the move to another series and Submit.

Sources:
- issue #1179 and ballot 179: an issue has two pairs of series name and
  number, so one "also known as" record;
- the docstring of can_add_also_known_as: "One record per issue", added
  to "an open edit of the issue alone".
"""
import threading
from types import SimpleNamespace

import pytest
from django.db import connections, transaction
from django.urls import reverse

from apps.gcd.models import (
    Issue, Publisher, Reprint, Story, STORY_TYPES, StoryType)
from apps.gcd.tests.test_also_known_as_pages import _read
from apps.oi import states
from apps.oi.models import (
    Changeset, CTYPES, IssueRevision, ReprintRevision, RevisionLock)
from apps.oi.tests.lock_waits import wait_for_lock_waits
from apps.oi.tests.test_also_known_as_change_pages import (
    _add_variant, _base_revision, _filled_variant_form, _page_reserve,
    _published, _text, indexer)
from apps.oi.tests.test_also_known_as_editing import (
    _data, _edit_page, _open_add_form, _post_record, _record_form, _series)
from apps.oi.tests.test_also_known_as_review_pages import _form_to
from apps.oi.tests.test_change_state_races import _client, _run

# the fixture of the shared file, which pytest finds by this name
__all__ = ['indexer']

ALSO_KNOWN_AS = 2


@pytest.fixture
def catalog(any_indexer, any_country, any_language):
    """Test Series #1 and Second Series with 12, 13 and 35. It has no
    sequence: a test with real transactions empties the table of the
    sequence types, which the migrations fill."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 3)
    numbers = {}
    for sort_code, number in ((12, '12'), (13, '13'), (20, '35')):
        numbers[number] = Issue.objects.create(
            series=second, number=number, sort_code=sort_code)
    return SimpleNamespace(
        base_series=base_series, second=second, numbers=numbers,
        base=_published(any_indexer, base_series, number='1'))


def _post_and_hold(call, results, saved, release):
    """Keep the response of call at results[0], and commit what it saved
    only after release."""
    try:
        with transaction.atomic():
            results[0] = call()
            saved.set()
            release.wait(60)
    finally:
        saved.set()
        connections.close_all()


def _refused(client, response, changeset, text):
    """Follow a refused save to its error page, which holds text and the
    link to the change; return the text of the page the link opens."""
    if response.status_code == 302:
        response = client.get(response.url)
    page = _read(response)
    assert text in page.text
    links = [href for href, name in page.links
             if name == 'Return to changeset.']
    assert links == [reverse('edit', kwargs={'id': changeset.id})]
    change_page = client.get(links[0])
    assert change_page.status_code == 200
    return _text(change_page)


def _save_record(client, changeset, catalog):
    """Return the address and data of Save New for the record "33"."""
    form = _record_form(_open_add_form(client, changeset, catalog.second))
    save = next(submit for submit in form['submits']
                if not (submit[0] or '').startswith('cancel'))
    return form['action'], _data(form, submit=save,
                                 after=catalog.numbers['13'].id,
                                 number='33')


def _save_variant(client, changeset, catalog):
    """Return the address and data of Save New for the variant
    "Cover B"."""
    return _filled_variant_form(client, changeset, catalog.base)


def _confirm_move(client, changeset, catalog):
    """Return the address and data that confirm the move of the issue to
    Second Series."""
    url = reverse('move_issue', kwargs={
        'issue_revision_id': _base_revision(changeset, catalog.base).id,
        'series_id': catalog.second.id})
    form = _form_to(client.get(url), url)
    return url, _data(form, submit=next(
        submit for submit in form['submits'] if submit[0] != 'cancel'))


def _submit_change(client, changeset, catalog):
    """Return the address and data of Submit Changes For Approval."""
    url = reverse('process', kwargs={'id': changeset.id})
    form = _form_to(_edit_page(client, changeset), url)
    return url, _data(form, comments='Ready for approval', submit=next(
        submit for submit in form['submits'] if submit[0] == 'submit'))


def _at_the_same_moment(user, first, second):
    """Send the second request, an (address, data), before the first one
    is committed; return the responses of both."""
    clients = _client(user), _client(user)
    results = [None, None]
    saved, release = threading.Event(), threading.Event()
    threads = [
        threading.Thread(target=_post_and_hold, args=(
            lambda: clients[0].post(*first), results, saved, release)),
        threading.Thread(target=_run, args=(
            results, 1, lambda: clients[1].post(*second)))]

    threads[0].start()
    try:
        assert saved.wait(30)
        threads[1].start()
        wait_for_lock_waits('oi_changeset')
    finally:
        release.set()
        for thread in threads:
            if thread.ident:
                thread.join(60)
    return results


@pytest.mark.django_db(transaction=True)
def test_two_clicks_on_save_add_one_record(client, indexer, catalog):
    """The second click reaches the site before the first one is
    committed: it waits, finds the record of the first and adds none. Its
    page says so and leads to the change page, which shows the record."""
    changeset = _page_reserve(client, catalog.base)
    save = _save_record(client, changeset, catalog)

    results = _at_the_same_moment(indexer, save, save)

    assert results[0].status_code == 302
    records = IssueRevision.objects.filter(changeset=changeset,
                                           relation_type=ALSO_KNOWN_AS)
    assert [record.number for record in records] == ['33']
    changeset.refresh_from_db()
    assert changeset.change_type == CTYPES['variant_add']
    # a redirect: a reload of the error page does not send the form again
    assert results[1].status_code == 302
    change_page = _refused(
        client, results[1], changeset,
        'This change already holds the other series name and number of this '
        'issue.')
    assert 'Second Series' in change_page and '33' in change_page


NO_VARIANT = 'You cannot add a variant to this changeset: it already ' \
             'holds a second issue.'
NO_RECORD = 'This issue can get no other series name and number in this ' \
            'change.'


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('first, second, refusal', (
    (_save_variant, _save_variant, NO_VARIANT),
    (_save_record, _save_variant, NO_VARIANT),
    (_save_variant, _save_record, NO_RECORD)),
    ids=('variant-variant', 'record-variant', 'variant-record'))
def test_two_saves_add_one_issue(client, indexer, catalog, first, second,
                                 refusal):
    """Of a variant and a record, or of two variants, saved at the same
    moment, the change gets the first. The page of the second says why
    and leads to the change page, whose Remove New button works."""
    changeset = _page_reserve(client, catalog.base)
    forms = [save(client, changeset, catalog) for save in (first, second)]

    results = _at_the_same_moment(indexer, *forms)

    assert results[0].status_code == 302
    added = IssueRevision.objects.get(changeset=changeset, issue=None)
    assert added.is_also_known_as == (first is _save_record)
    _refused(client, results[1], changeset, refusal)
    changeset.refresh_from_db()
    assert changeset.change_type == CTYPES['variant_add']

    remove = client.post(reverse('remove_variant_revision',
                                 kwargs={'id': added.id}))
    assert remove.status_code == 302
    assert changeset.issuerevisions.get().issue == catalog.base


@pytest.mark.django_db(transaction=True)
def test_no_record_in_the_series_the_issue_moves_to(client, indexer,
                                                    catalog):
    """The issue moves to Second Series while its record there is saved:
    the record is refused, as the two names of an issue are in two
    series (#1179)."""
    changeset = _page_reserve(client, catalog.base)
    move = _confirm_move(client, changeset, catalog)
    save = _save_record(client, changeset, catalog)

    results = _at_the_same_moment(indexer, move, save)

    assert results[0].status_code == 302
    assert changeset.issuerevisions.get().series == catalog.second
    assert 'The other name of an issue is in another series.' in \
        _text(results[1])


@pytest.mark.django_db(transaction=True)
def test_no_move_to_the_series_of_the_record_just_saved(client, indexer,
                                                        catalog):
    """The record in Second Series is saved while the issue moves there:
    the move is refused and names the record."""
    changeset = _page_reserve(client, catalog.base)
    move = _confirm_move(client, changeset, catalog)
    save = _save_record(client, changeset, catalog)

    results = _at_the_same_moment(indexer, save, move)

    assert results[0].status_code == 302
    assert 'remove that record first' in _text(results[1])
    assert _base_revision(changeset, catalog.base).series == \
        catalog.base_series


@pytest.mark.django_db(transaction=True)
def test_no_record_is_added_to_a_change_just_submitted(client, indexer,
                                                       catalog):
    """The change is submitted while a record is saved: the approver gets
    the change as it was submitted."""
    changeset = _page_reserve(client, catalog.base)
    submit = _submit_change(client, changeset, catalog)
    save = _save_record(client, changeset, catalog)

    results = _at_the_same_moment(indexer, submit, save)

    assert results[0].status_code == 302
    _refused(client, results[1], changeset, NO_RECORD)
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING
    assert changeset.change_type == CTYPES['issue']
    assert changeset.issuerevisions.get().issue == catalog.base


# A copy of a sequence beside a move


def _story_to_copy(issue):
    """Return a comic story of the issue. The table of the sequence types
    is filled again first, see `catalog`."""
    for name in ('cover', 'comic story'):
        StoryType.objects.get_or_create(
            id=STORY_TYPES[name],
            defaults={'name': name, 'sort_code': STORY_TYPES[name]})
    return Story.objects.create(
        issue=issue, sequence_number=0, title='Copied', page_count=8,
        type=StoryType.objects.get(name='comic story'))


def _copy_one(client, revision, story):
    """Return the address and data that confirm Copy Sequence."""
    return reverse('confirm_copy_story', kwargs={
        'issue_revision_id': revision.id, 'story_id': story.id,
        'sequence_number': 0}), {'confirm': 'yes'}


def _copy_matching(client, revision, story):
    """Return the address and data that copy the sequence at the other
    side of a reprint link."""
    link = ReprintRevision.objects.create(
        changeset=revision.changeset, origin=story,
        origin_issue=story.issue, target_issue=revision.issue, notes='')
    return reverse('create_matching_sequence', kwargs={
        'reprint_revision_id': link.id, 'story_id': story.id,
        'issue_id': revision.issue_id}), {}


def _copy_cached(client, revision, story):
    """Return the address and data of Copy Selected, with none chosen."""
    return client.get(
        reverse('add_story', kwargs={
            'issue_revision_id': revision.id,
            'changeset_id': revision.changeset_id}),
        {'added_sequence_number': '0', 'copy': 'Copy Sequence'}).url, {
            'copy_selected_cached_objects': 'story'}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('copy, status, titles', (
    (_copy_one, 302, ['Copied']), (_copy_matching, 302, ['Copied']),
    (_copy_cached, 400, [])), ids=('one', 'matching', 'cached'))
def test_a_copy_takes_the_change_before_the_issue(
        client, indexer, catalog, copy, status, titles):
    """A move locks the change, then writes the issue. A copy of a sequence
    that starts in between takes both in the same order: with the opposite
    one each waits for the other, and the server stops one of the two
    (MySQL error 1213). The case "cached" chooses no sequence: it proves
    only the order."""
    story = _story_to_copy(catalog.numbers['13'])
    changeset = _page_reserve(client, catalog.base)
    revision = changeset.issuerevisions.get()
    copier = _client(indexer)
    url, data = copy(copier, revision, story)
    results = [None]
    thread = threading.Thread(target=_run, args=(
        results, 0, lambda: copier.post(url, data)))

    try:
        with transaction.atomic():
            Changeset.objects.select_for_update().get(id=changeset.id)
            thread.start()
            wait_for_lock_waits('oi_changeset')
            IssueRevision.objects.filter(id=revision.id).update(
                series=catalog.second)
    finally:
        if thread.ident:
            thread.join(60)

    assert results[0].status_code == status
    revision.refresh_from_db()
    assert revision.series == catalog.second
    assert list(changeset.storyrevisions.values_list(
        'title', flat=True)) == titles


@pytest.mark.django_db(transaction=True)
def test_no_sequence_is_copied_to_a_record_just_removed(
        client, indexer, catalog):
    """Remove New Also Known As Issue while a copy is sent for the record:
    the copy waits, and then its issue is not found."""
    story = _story_to_copy(catalog.numbers['13'])
    changeset = _page_reserve(client, catalog.base)
    assert client.post(
        *_save_record(client, changeset, catalog)).status_code == 302
    record = changeset.issuerevisions.get(issue=None)
    remove = reverse('remove_variant_revision', kwargs={'id': record.id}), {}

    results = _at_the_same_moment(
        indexer, remove, _copy_one(client, record, story))

    assert [result.status_code for result in results] == [302, 404]
    assert not changeset.storyrevisions.exists()
    assert changeset.issuerevisions.get().issue == catalog.base


# A page opened before a record joined the change


@pytest.mark.django_db
def test_cancel_in_a_second_window_goes_back_to_the_change(
        client, indexer, catalog):
    """The form of the record is open in two windows and saved in one:
    Cancel in the other goes back to the change, with no error."""
    changeset = _page_reserve(client, catalog.base)
    url, data = _save_record(client, changeset, catalog)
    assert client.post(url, data).status_code == 302
    assert changeset.issuerevisions.filter(issue=None).count() == 1

    response = client.post(url, {'cancel': 'Cancel'})

    assert response.status_code == 302
    assert response.url == reverse('edit', kwargs={'id': changeset.id})


def _reprint(catalog, indexer):
    """Return an approved reprint link from #1 to 13 of Second Series."""
    ends = {'origin_issue': catalog.base,
            'target_issue': catalog.numbers['13'], 'notes': ''}
    link = Reprint.objects.create(**ends)
    ReprintRevision.objects.create(
        reprint=link, committed=True, changeset=Changeset.objects.create(
            indexer=indexer, state=states.APPROVED,
            change_type=CTYPES['issue']), **ends)
    return link


ONE_ISSUE = 'Reprint links are edited while the changeset holds one issue.'


def _new_link(changeset, catalog):
    """Return the address and data that save a link from 13 of Second
    Series to #1."""
    return (reverse('save_issue_issue_reprint', kwargs={
        'reprint_revision_id': 'None', 'issue_one_id': catalog.base.id,
        'changeset_id': changeset.id,
        'issue_two_id': catalog.numbers['13'].id}),
        {'direction': 'from', 'reprint_link_notes': '', 'comments': ''})


@pytest.mark.django_db
@pytest.mark.parametrize('button', ('edit_note_origin', 'delete',
                                    'matching_sequence'))
def test_no_reprint_link_is_reserved_beside_a_new_record(
        client, indexer, catalog, button):
    """The list of the reprint links is open, a record joins the change in
    another window, then a button of the list is clicked: the page says
    why and the link is not taken."""
    link = _reprint(catalog, indexer)
    changeset = _page_reserve(client, catalog.base)
    assert client.post(
        *_save_record(client, changeset, catalog)).status_code == 302

    response = client.post(reverse('reserve_reprint', kwargs={
        'reprint_id': link.id, 'changeset_id': changeset.id}), {button: ''})

    _refused(client, response, changeset, ONE_ISSUE)
    assert not changeset.reprintrevisions.exists()
    assert not RevisionLock.objects.filter(
        object_id=link.id, content_type__model='reprint').exists()


@pytest.mark.django_db
@pytest.mark.parametrize('button', (None, 'add_reprint_view',
                                    'matching_sequence'))
def test_no_reprint_link_is_saved_beside_a_new_record(
        client, indexer, catalog, button):
    """The page that confirms a new link is open and a record joins the
    change in another window: the link is not saved."""
    changeset = _page_reserve(client, catalog.base)
    assert client.post(
        *_save_record(client, changeset, catalog)).status_code == 302
    url, data = _new_link(changeset, catalog)
    if button:
        data[button] = ''

    response = client.post(url, data)

    _refused(client, response, changeset, ONE_ISSUE)
    assert not changeset.reprintrevisions.exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('button', (None, 'edit_note_origin'),
                         ids=('new', 'reserved'))
def test_a_new_record_stops_a_reprint_link_of_the_same_moment(
        client, indexer, catalog, button):
    """A record is added in one window, a link is saved or reserved in the
    other: the second request finds the record."""
    link = _reprint(catalog, indexer) if button else None
    changeset = _page_reserve(client, catalog.base)
    second = _new_link(changeset, catalog) if link is None else (
        reverse('reserve_reprint', kwargs={
            'reprint_id': link.id, 'changeset_id': changeset.id}),
        {button: ''})

    results = _at_the_same_moment(
        indexer, _save_record(client, changeset, catalog), second)

    assert results[0].status_code == 302
    _refused(client, results[1], changeset, ONE_ISSUE)
    assert not changeset.reprintrevisions.exists()


# An error, its correction and a second save


@pytest.mark.django_db
def test_a_corrected_record_form_saves_one_record(client, indexer,
                                                  catalog):
    """A record saved without its number comes back with the error and
    the place chosen; meanwhile the issue of that place is deleted, so the
    corrected form asks for the place again; then it saves one record."""
    changeset = _page_reserve(client, catalog.base)
    url, data = _save_record(client, changeset, catalog)
    place = catalog.numbers['13']

    page = client.post(url, dict(data, number=['']))

    form = _record_form(page)
    assert 'This field is required.' in _text(page)
    assert form['selects']['after']['chosen'] == [str(place.id)]
    place.deleted = True
    place.save()

    page = client.post(url, data)

    form = _record_form(page)
    assert 'Select a valid choice.' in _text(page)
    assert str(place.id) not in form['selects']['after']['options']
    assert not changeset.issuerevisions.filter(issue=None).exists()

    response = _post_record(client, form, catalog.numbers['12'], '33')

    assert response.status_code == 302
    record = changeset.issuerevisions.get(issue=None)
    assert (record.number, record.after) == ('33', catalog.numbers['12'])


@pytest.mark.django_db
def test_a_corrected_variant_form_is_refused_after_a_record(
        client, indexer, catalog):
    """A variant saved without its number comes back with the error; a
    record is saved in another window; the corrected variant is refused
    and the change keeps the record."""
    changeset = _page_reserve(client, catalog.base)
    url, data = _save_variant(client, changeset, catalog)
    page = client.post(url, dict(data, number=['']))
    assert 'This field is required.' in _text(page)
    assert client.post(
        *_save_record(client, changeset, catalog)).status_code == 302

    response = client.post(url, data)

    _refused(client, response, changeset, NO_VARIANT)
    added = changeset.issuerevisions.get(issue=None)
    assert added.is_also_known_as


@pytest.mark.django_db
def test_refusal_in_a_change_with_a_variant_names_no_record(client, indexer,
                                                            catalog):
    """A change that got a variant after the form was opened holds no
    "also known as" record, and the refusal does not say that it does."""
    changeset = _page_reserve(client, catalog.base)
    form = _record_form(_open_add_form(client, changeset, catalog.second))
    changeset = _add_variant(client, changeset, catalog.base)

    response = _post_record(client, form, catalog.numbers['13'], '33')

    _refused(client, response, changeset, NO_RECORD)
    assert not IssueRevision.objects.filter(
        changeset=changeset, relation_type=ALSO_KNOWN_AS).exists()
