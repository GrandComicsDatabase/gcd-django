"""Where an indexer chooses an issue, or changes many, an "also known as"
record stands for its indexed issue.

Sources: #1179: "The record holds only the second series, the number
printed for it and its place in that series. Its other fields stay
empty: cover, sequences and issue data are shown from the indexed
issue" and "the page of the record leads to the page of the indexed
issue". A reprint link, a second issue to edit, an award or a cover put
on the record would be on a page that no reader sees. The wiki, Reprints:
"one should (and needs to) add reprint links only to one issue" of a pair
that shows the same sequences.

Each choice is sent as the pages send it: the form of the selector, then
the form of the page after it, as rendered.
"""

import io
import os
from types import SimpleNamespace

import pytest
from PIL import Image as pyImage
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.gcd.models import Award, Cover, Issue, Publisher
from apps.gcd.tests.test_also_known_as_pages import _path, _read
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.models import Changeset, CoverRevision, CTYPES, \
                           IssueRevision, ReprintRevision, \
                           SeriesRevision, StoryRevision
from apps.oi.tests.test_also_known_as_change_pages import (
    _published, _with_cover_sequence)
from apps.oi.tests.test_also_known_as_editing import _data, _forms, _series
from apps.oi.tests.test_also_known_as_review_pages import (
    _approved_record, _form_to)

BULK_SEARCH = {'target': 'issue', 'method': 'icontains', 'logic': 'False'}


@pytest.fixture
def indexer(client, any_indexer):
    """Log in an indexer who may reserve and approve its own changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 20
    any_indexer.indexer.save()
    Collector.objects.create_collector(
        user=any_indexer, grade_system=ConditionGradeScale.objects.create(
            name='Test Scale'))
    any_indexer.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture
def catalog(any_indexer, any_country, any_language):
    """Second Series holds 12, 13, the record "34" of Test Series #1,
    and 35. Test Series #2 is the other issue of each choice."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 0)
    base = _published(any_indexer, base_series, number='1')
    other = _published(any_indexer, base_series, number='2')
    numbers = {}
    last = None
    for number in ('12', '13', '35'):
        last = numbers[number] = _published(
            any_indexer, second, number=number, no_brand=False, after=last)
    record = _approved_record(any_indexer, base, second, '34',
                              numbers['13'])
    return SimpleNamespace(
        publisher=publisher, base_series=base_series, second=second,
        base=base, other=other, numbers=numbers, record=record)


@pytest.fixture
def media_root(tmp_path):
    """Store the uploaded scans in a temporary media folder."""
    os.makedirs(tmp_path / 'img' / 'gcd' / 'new_covers' / 'tmp')
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


def _choose(client, start, issue):
    """Open the selector at `start`, choose `issue` among the results of
    its search and return the page that follows."""
    response = client.get(start)
    assert response.status_code == 302
    selector = response['Location']
    assert client.get(selector).status_code == 200
    return client.post(selector, {'object_choice': 'issue_%d' % issue.id,
                                  'search_select': 'Select'})


def _reserved(indexer, issue):
    """Return the revision of `issue` in an open change of `indexer`."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN, change_type=CTYPES['issue'])
    return IssueRevision.clone(issue, changeset=changeset)


# Reprint links


@pytest.mark.django_db
@pytest.mark.parametrize('direction', ['from', 'to'])
@pytest.mark.parametrize('kind', ['issue', 'story'])
def test_reprint_link_with_a_record_goes_to_its_issue(
        client, indexer, catalog, direction, kind):
    """The record chosen for a reprint link of an issue, or of one of its
    sequences, gives the link to the indexed issue, named on the page
    that confirms it."""
    if kind == 'story':
        sequence = _with_cover_sequence(indexer, catalog.other)
    revision = _reserved(indexer, catalog.other)
    if kind == 'story':
        story = StoryRevision.clone(sequence, changeset=revision.changeset)
        start = reverse('add_story_reprint', kwargs={
            'story_id': story.id, 'changeset_id': revision.changeset_id})
    else:
        start = reverse('add_issue_reprint', kwargs={
            'issue_id': revision.id, 'changeset_id': revision.changeset_id})

    response = _choose(client, start, catalog.record)

    text = _read(response).text
    assert 'Test Series (Test Publisher, 2026 series) #1' in text
    assert '#34' not in text
    form = next(form for form in _forms(response)
                if 'confirm_reprint' in form['action'])
    response = client.post(form['action'],
                           _data(form, direction=direction, comments='',
                                 reprint_link_notes=''))
    assert response.status_code == 302
    link = ReprintRevision.objects.get(changeset=revision.changeset)
    end = link.origin_issue if direction == 'from' else link.target_issue
    assert end == catalog.base


@pytest.mark.django_db
def test_reprint_link_posted_with_a_record_goes_to_its_issue(
        client, indexer, catalog):
    """A page to confirm the link that was open since before holds the id
    of the record: the link goes to the indexed issue too."""
    revision = _reserved(indexer, catalog.other)

    response = client.post(
        reverse('save_issue_issue_reprint', kwargs={
            'reprint_revision_id': 'None', 'issue_one_id': catalog.other.id,
            'changeset_id': revision.changeset_id,
            'issue_two_id': catalog.record.id}),
        {'direction': 'from', 'reprint_link_notes': '', 'comments': ''})

    assert response.status_code == 302
    link = ReprintRevision.objects.get(changeset=revision.changeset)
    assert (link.origin_issue, link.target_issue) == (catalog.base,
                                                      catalog.other)


@pytest.mark.django_db
def test_reprint_link_posted_to_a_record_goes_to_its_issue(
        client, indexer, catalog):
    """The same page with the record as the reprint: the link leads to
    the indexed issue."""
    revision = _reserved(indexer, catalog.other)

    response = client.post(
        reverse('save_issue_issue_reprint', kwargs={
            'reprint_revision_id': 'None', 'issue_one_id': catalog.other.id,
            'changeset_id': revision.changeset_id,
            'issue_two_id': catalog.record.id}),
        {'direction': 'to', 'reprint_link_notes': '', 'comments': ''})

    assert response.status_code == 302
    link = ReprintRevision.objects.get(changeset=revision.changeset)
    assert (link.origin_issue, link.target_issue) == (catalog.other,
                                                      catalog.base)


@pytest.mark.django_db
def test_reprint_link_of_an_issue_with_its_own_record_is_refused(
        client, indexer, catalog):
    """The record is the same issue: no reprint link between the two."""
    revision = _reserved(indexer, catalog.base)

    response = _choose(client, reverse('add_issue_reprint', kwargs={
        'issue_id': revision.id, 'changeset_id': revision.changeset_id}),
        catalog.record)

    assert 'Reprint links must connect different issues.' in \
        response.content.decode()
    assert not ReprintRevision.objects.exists()


# Two issues in one change


@pytest.mark.django_db
def test_two_issues_with_a_record_edits_its_issue(client, indexer, catalog):
    """The record chosen as the second issue to edit reserves the indexed
    issue, whose sequences are the ones to move."""
    response = _choose(client, reverse('edit_two_issues', kwargs={
        'issue_id': catalog.other.id}), catalog.record)

    text = _read(response).text
    assert 'Test Series (Test Publisher, 2026 series) #1 ?' in text
    form = next(form for form in _forms(response)
                if 'edit_with' in form['action'])
    response = client.post(form['action'], _data(form))
    assert response.status_code == 302
    changeset = Changeset.objects.get(state=states.OPEN)
    assert changeset.change_type == CTYPES['two_issues']
    assert {revision.issue for revision in
            changeset.issuerevisions.all()} == {catalog.base, catalog.other}


@pytest.mark.django_db
def test_two_issues_are_not_an_issue_and_its_record(client, indexer,
                                                    catalog):
    """The record chosen for a second issue is the first one: refused
    before anything is reserved."""
    response = _choose(client, reverse('edit_two_issues', kwargs={
        'issue_id': catalog.base.id}), catalog.record)

    text = _read(response).text
    assert 'Choose an issue other than Test Series' in text
    assert not Changeset.objects.filter(state=states.OPEN).exists()


@pytest.mark.django_db
def test_two_issues_posted_with_a_record_edits_its_issue(client, indexer,
                                                         catalog):
    """The address of an older page with the id of the record reserves
    the indexed issue."""
    response = client.post(reverse('reserve_two_issues', kwargs={
        'issue_one_id': catalog.other.id,
        'issue_two_id': catalog.record.id}))

    assert response.status_code == 302
    changeset = Changeset.objects.get(state=states.OPEN)
    assert {revision.issue for revision in
            changeset.issuerevisions.all()} == {catalog.base, catalog.other}


# Awards


@pytest.mark.django_db
def test_award_for_a_record_goes_to_its_issue(client, indexer, catalog):
    """The record chosen as the recipient of an award gives the award to
    the indexed issue, named on the form."""
    award = Award.objects.create(name='Test Award', notes='')

    response = _choose(client, reverse('select_award_recipient', kwargs={
        'award_id': award.id}), catalog.record)
    assert response.status_code == 302
    page = client.get(response['Location'])

    text = _read(page).text
    assert 'Issue: Test Series (2026 series) #1' in text
    assert '#34' not in text
    assert _form_to(page, reverse('add_received_award', kwargs={
        'award_id': award.id, 'model_name': 'issue',
        'id': catalog.base.id})) is not None


# Covers


def _scan():
    """Return a scan large enough for the upload form."""
    scan = io.BytesIO()
    pyImage.new('RGB', (400, 600), 'white').save(scan, 'JPEG')
    return SimpleUploadedFile('cover.jpg', scan.getvalue())


@pytest.mark.django_db
@pytest.mark.parametrize('url_name', ['upload_cover', 'edit_covers',
                                      'upload_variant'])
def test_cover_form_of_a_record_is_the_one_of_its_issue(
        client, indexer, catalog, url_name):
    """The upload forms opened with the id of the record name the indexed
    issue, where the cover belongs."""
    response = client.get(reverse(url_name,
                                  kwargs={'issue_id': catalog.record.id}))

    page = _read(response)
    assert 'Second Series' not in page.text
    assert catalog.base.get_absolute_url() in [
        _path(href) for href, _ in page.links]


@pytest.mark.django_db
def test_covers_of_a_record_are_those_of_its_issue(client, indexer,
                                                   catalog):
    """With a cover at the indexed issue, Edit Covers of the record shows
    that cover, as the page of the issue does."""
    Cover.objects.create(issue=catalog.base)

    pages = [_read(client.get(reverse('edit_covers',
                                      kwargs={'issue_id': issue.id})))
             for issue in (catalog.record, catalog.base)]

    assert pages[0].text == pages[1].text
    # the link to report an error of the page names its address
    of_record, of_issue = [
        [link for link in page.links if 'enter_bug.cgi' not in link[0]]
        for page in pages]
    assert of_record == of_issue


@pytest.mark.django_db
def test_cover_form_of_a_variant_is_its_own(client, indexer, catalog):
    """A variant has its own cover: its form does not go to its base."""
    variant = Issue.objects.create(
        series=catalog.base.series, number=catalog.base.number,
        sort_code=99, variant_of=catalog.base, variant_name='Cover B')

    page = _read(client.get(reverse('upload_cover',
                                    kwargs={'issue_id': variant.id})))

    links = [_path(href) for href, _ in page.links]
    assert variant.get_absolute_url() in links
    assert catalog.base.get_absolute_url() not in links


@pytest.mark.django_db
def test_cover_uploaded_to_a_record_goes_to_its_issue(
        client, indexer, catalog, media_root):
    """A cover sent to the address of the record is one of the indexed
    issue."""
    response = client.post(
        reverse('upload_cover', kwargs={'issue_id': catalog.record.id}),
        {'scan': _scan(), 'source': 'scanned myself', 'comments': ''})

    assert response.status_code == 302
    assert CoverRevision.objects.get().issue == catalog.base


@pytest.mark.django_db
def test_variant_uploaded_to_a_record_is_one_of_its_issue(
        client, indexer, catalog, media_root):
    """A variant with its cover sent to the address of the record is a
    variant of the indexed issue."""
    response = client.post(
        reverse('upload_variant', kwargs={'issue_id': catalog.record.id}),
        {'scan': _scan(), 'source': 'scanned myself', 'comments': '',
         'variant_name': 'Newsstand'})

    assert response.status_code == 302
    revision = IssueRevision.objects.filter(
        variant_name='Newsstand').first()
    assert revision is not None
    assert (revision.variant_of, revision.series) == (catalog.base,
                                                      catalog.base_series)


@pytest.mark.django_db
def test_upload_page_does_not_offer_the_record_as_blank(client, indexer,
                                                        catalog):
    """After an upload the page offers the other issues of the series
    without a cover: 13 and 35, not the record, which has its own."""
    Cover.objects.create(issue=catalog.base)
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.PENDING, change_type=CTYPES['cover'])
    revision = CoverRevision.objects.create(changeset=changeset,
                                            issue=catalog.numbers['12'])

    page = _read(client.get(reverse('upload_cover_complete', kwargs={
        'revision_id': revision.id})))

    links = [_path(href) for href, _ in page.links]
    offered = [number for number, issue in (
        ('13', catalog.numbers['13']), ('34', catalog.record),
        ('35', catalog.numbers['35']))
        if reverse('upload_cover', kwargs={'issue_id': issue.id}) in links]
    assert offered == ['13', '35']


# Bulk edit


@pytest.mark.django_db
def test_bulk_change_leaves_out_the_record(client, indexer, catalog):
    """A bulk change of the issues of the second series changes 12, 13
    and 35: the record has no data to change."""
    query = dict(BULK_SEARCH, series='Second Series')
    url = reverse('edit_issues_in_bulk')
    response = client.get(url, query)
    assert response.context['nr_items'] == 3
    form = next(form for form in _forms(response)
                if any(name == 'price' for name, _ in form['fields']))

    response = client.post(
        '%s?target=issue&method=icontains&logic=False&series=Second+Series'
        % url, _data(form, price='1.00 EUR', comments='The same price.'))

    assert response.status_code == 302
    changed = IssueRevision.objects.filter(price='1.00 EUR')
    assert {revision.issue for revision in changed} == set(
        catalog.numbers.values())


@pytest.mark.django_db
def test_bulk_change_of_a_record_alone_goes_back(client, indexer, catalog):
    """With only the record found there is nothing to change: back to the
    search."""
    response = client.get(reverse('edit_issues_in_bulk'), dict(
        BULK_SEARCH, series='Second Series', issues='34'))

    assert response.status_code == 302
    assert response['Location'].startswith(
        reverse('process_advanced_search'))


# Compare pages


@pytest.mark.django_db
def test_new_issue_with_the_number_of_a_record_is_told(client, indexer,
                                                       catalog):
    """The number 34 is taken in Second Series: the approver of a new
    issue 34 reads it next to the change."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.PENDING,
        change_type=CTYPES['issue_add'])
    IssueRevision.objects.create(changeset=changeset, series=catalog.second,
                                 number='34')

    page = _read(client.get(reverse('compare',
                                    kwargs={'id': changeset.id})))

    assert 'Issues of this series with the same number' in page.text
    assert catalog.record.get_absolute_url() in [
        _path(href) for href, _ in page.links]


@pytest.mark.django_db
def test_new_issue_with_the_number_of_a_queued_record_is_told(
        client, indexer, catalog):
    """The same for a record that waits in the queue."""
    queued = Changeset.objects.create(
        indexer=indexer, state=states.PENDING,
        change_type=CTYPES['variant_add'])
    IssueRevision.objects.create(
        changeset=queued, series=catalog.second, number='14',
        variant_of=catalog.other, relation_type=2,
        after=catalog.numbers['13'])
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.PENDING,
        change_type=CTYPES['issue_add'])
    IssueRevision.objects.create(changeset=changeset, series=catalog.second,
                                 number='14')

    page = _read(client.get(reverse('compare',
                                    kwargs={'id': changeset.id})))

    assert 'Issues of this series with the same number' in page.text
    assert reverse('compare', kwargs={'id': queued.id}) in [
        _path(href) for href, _ in page.links]


@pytest.mark.django_db
def test_moved_series_counts_the_set_data_of_its_issues(client, indexer,
                                                        catalog):
    """The page of a series that moves to another publisher tells how
    many brands and indicia publishers go: none is set on 12, 13 and 35,
    and the record has none to lose."""
    new_publisher = Publisher.objects.create(
        name='New Publisher', country=catalog.publisher.country,
        year_began=1990)
    first = Changeset.objects.create(
        indexer=indexer, state=states.APPROVED,
        change_type=CTYPES['series'])
    revision = SeriesRevision.clone(catalog.second, changeset=first,
                                    fork=True)
    revision.series = catalog.second
    revision.committed = True
    revision.save()
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.PENDING, change_type=CTYPES['series'])
    revision = SeriesRevision.clone(catalog.second, changeset=changeset)
    revision.publisher = new_publisher
    revision.save()

    page = _read(client.get(reverse('compare',
                                    kwargs={'id': changeset.id})))

    assert 'The 0 set brands and 0 set indicia publishers of the 4 issues' \
        in page.text
