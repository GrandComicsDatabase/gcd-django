"""What the indexer and the approver read about an "also known as" record.

Sources: #1179: "These records are not variant issues"; "The record
holds only the second series, the number printed for it and its
place in that series"; "One 'also known as' record per issue". The
approver never reads the record as a moved issue or a new variant:
every page of the editing queue that shows it says "also known as"
with its series and number. A typed URL that would add a second
record is refused with a text that names the existing record, and an
issue cannot be moved into the series of its own record. The guards
at the end check each refusal on a rendered page.

Every page is reached by clicks on rendered pages and every form posted
as rendered. A "typed URL" is the address of the Add Also Known As form
as the site builds it for another issue, with this issue's revision.
"""

from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Permission
from django.db import connection, reset_queries
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.tests.test_also_known_as_pages import _read
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision
from apps.oi.tests.test_also_known_as_editing import (
    ADD_BUTTON, _button_form, _data, _edit_page, _forms, _open_add_form,
    _post_record, _published, _record_form, _reserve, _series)

ALSO_KNOWN_AS = 2


@pytest.fixture
def indexer(client, any_indexer):
    """Log in an indexer who may reserve and approve its own changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 20
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


def _approved_record(indexer, base, series, number, after):
    """Return the record of `base` in `series`, added by an approved
    change, so it can be reserved and deleted."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN,
        change_type=CTYPES['variant_add'])
    revision = IssueRevision.objects.create(
        changeset=changeset, series=series, number=number, variant_of=base,
        relation_type=ALSO_KNOWN_AS, after=after)
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return Issue.objects.get(id=revision.issue.id)


@pytest.fixture
def catalog(any_indexer, any_country, any_language):
    """Test Series #1 (with data) and its approved record "34" in Second
    Series after 13; Test Series #2 with no record; Third Series with 7
    and the issue 8, added by an approved change."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 3)
    third = _series(publisher, any_language, 'Third Series', 2001, 1)
    base = _published(any_indexer, base_series, number='1',
                      title='Base Title', price='5.00 EUR', page_count=100)
    plain = _published(any_indexer, base_series, number='2',
                       title='Plain Title', price='6.00 EUR')
    numbers = {}
    for sort_code, number in ((12, '12'), (13, '13'), (20, '35')):
        numbers[number] = Issue.objects.create(
            series=second, number=number, sort_code=sort_code)
    Issue.objects.create(series=third, number='7', sort_code=1)
    eight = _published(any_indexer, third, number='8')
    record = _approved_record(any_indexer, base, second, '34',
                              numbers['13'])
    return SimpleNamespace(base_series=base_series, second=second,
                           third=third, base=base, plain=plain,
                           numbers=numbers, eight=eight, record=record)


def _text(response):
    """Return the text of a response with its spaces collapsed."""
    return _read(response).text


def _form_to(response, url):
    """Return the form of the page whose action is `url`, or None."""
    for form in _forms(response):
        if form['action'].split('?', 1)[0] == url:
            return form
    return None


def _open_changeset(issue):
    """Return the open changeset that holds a revision of an issue."""
    return Changeset.objects.get(state=states.OPEN,
                                 issuerevisions__issue=issue)


def _add_pending_record(client, indexer, base, series, after, number):
    """Add the record of `base` through the pages and submit it."""
    changeset = _reserve(client, base)
    form = _record_form(_open_add_form(client, changeset, series))
    assert form is not None, 'no form with "after" and "number"'
    assert _post_record(client, form, after, number).status_code == 302
    return Changeset.objects.get(id=changeset.id)


def _compare(client, changeset):
    """Return the response of the compare page of a changeset."""
    return client.get(reverse('compare', kwargs={'id': changeset.id}))


def _edit_number(client, catalog, number):
    """Click the record's Edit on the base page, then Edit Issue
    Fields, and save the new number; return the changeset."""
    reserve = _form_to(client.get(catalog.base.get_absolute_url()),
                       reverse('reserve_revision',
                               kwargs={'model_name': 'issue',
                                       'id': catalog.record.id}))
    assert reserve is not None, 'no Edit for the record'
    assert client.post(reserve['action'], _data(reserve)).status_code == 302
    changeset = _open_changeset(catalog.record)
    revision = changeset.issuerevisions.get()
    edit_url = reverse('edit_revision',
                       kwargs={'model_name': 'issue', 'id': revision.id})
    button = _form_to(_edit_page(client, changeset), edit_url)
    page = client.get(edit_url, _data(button))
    form = _form_to(page, reverse('process_revision',
                                  kwargs={'model_name': 'issue',
                                          'id': revision.id}))
    response = client.post(form['action'], _data(
        form, submit=('save_return', ''), number=number))
    assert response.status_code == 302
    assert IssueRevision.objects.get(id=revision.id).number == number
    return changeset


def _delete_record(client, catalog):
    """Click the record's Delete on the base page and confirm it."""
    url = reverse('delete_revision',
                  kwargs={'model_name': 'issue', 'id': catalog.record.id})
    delete = _form_to(client.get(catalog.base.get_absolute_url()), url)
    assert delete is not None, 'no Delete for the record'
    confirm = _form_to(client.get(url, _data(delete)), url)
    button = next(s for s in confirm['submits'] if s[0] == 'delete')
    response = client.post(url, _data(confirm, submit=button,
                                      comments='Not needed.'))
    assert response.status_code == 302
    return Changeset.objects.get(issuerevisions__issue=catalog.record,
                                 issuerevisions__deleted=True)


# The compare page


@pytest.mark.django_db
def test_compare_of_an_added_record_reads_also_known_as(client, indexer,
                                                        catalog):
    """The approver reads an added record as the other name of its
    issue, not as a moved issue or a new variant.

    #1179: "These records are not variant issues". No "Issue moved
    from", no sort-order line, no variant compare; "This record is the
    also known as name of <base>"; the compare lists only what the
    record holds.
    """
    changeset = _add_pending_record(client, indexer, catalog.plain,
                                    catalog.second, catalog.numbers['13'],
                                    '33')
    changeset.submit(notes='')

    response = _compare(client, changeset)
    text = _text(response)

    assert 'also known as' in text
    assert 'Second Series' in text and '33' in text
    assert catalog.plain.get_absolute_url() in response.content.decode()
    for wrong in ('Issue moved from', 'check the sort order',
                  'new variant', 'This is a variant of', 'Variant Name',
                  'Variant Cover Status', 'Plain Title', '6.00 EUR'):
        assert wrong not in text, wrong


@pytest.mark.django_db
def test_compare_of_a_record_number_edit(client, indexer, catalog):
    """The compare of an edited record shows its number, old and new,
    and nothing of a variant.

    For an edit the compare lists the number only: Number old -> new,
    no "variant of", no page-count note.
    """
    changeset = _edit_number(client, catalog, '34A')
    changeset.submit(notes='')

    text = _text(_compare(client, changeset))

    assert 'Number' in text and '34A' in text
    assert 'variant of' not in text.lower()
    assert 'Base Title' not in text
    # a guard: the note appears only with sequences in the change
    assert 'total sum of story page counts' not in text


@pytest.mark.django_db
def test_compare_of_a_record_deletion(client, indexer, catalog):
    """The compare of a record deletion names it as also known as and
    links its issue.

    The compare page of a record delete contains "also known as" and
    the link of the base.
    """
    changeset = _delete_record(client, catalog)

    response = _compare(client, changeset)

    assert 'also known as' in _text(response)
    assert catalog.base.get_absolute_url() in response.content.decode()


# The changeset page


@pytest.mark.django_db
def test_changeset_page_of_an_added_record(client, indexer, catalog):
    """The changeset page names the added record as also known as and
    offers "Remove New Also Known As Issue", which takes it out.

    The page reads "(also known as name of X)", has the button "Remove
    New Also Known As Issue" with its confirm text "the new also known
    as issue", and has no "Preview (Variant)" and no "No stories for
    this issue/variant.".
    """
    changeset = _add_pending_record(client, indexer, catalog.plain,
                                    catalog.second, catalog.numbers['13'],
                                    '33')
    response = _edit_page(client, changeset)
    text = _text(response)

    assert 'also known as name of' in text
    assert 'Preview (Variant)' not in text
    assert 'No stories for this issue/variant.' not in text
    remove = next((form for form in _forms(response)
                   if any(value == 'Remove New Also Known As Issue'
                          for _, value in form['submits'])), None)
    assert remove is not None
    confirm_page = client.get(remove['action'], _data(remove))
    assert 'the new also known as issue' in _text(confirm_page)
    confirm = _form_to(confirm_page, remove['action'].split('?', 1)[0])
    button = next(s for s in confirm['submits'] if s[0] != 'cancel')
    assert client.post(confirm['action'],
                       _data(confirm, submit=button)).status_code == 302

    changeset = Changeset.objects.get(id=changeset.id)
    assert not changeset.issuerevisions.filter(
        relation_type=ALSO_KNOWN_AS).exists()
    assert changeset.change_type == CTYPES['issue']


# The queue rows


@pytest.fixture
def pending_reader(indexer):
    """Give the indexer the can_reserve permission for the queue."""
    indexer.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    return indexer


def _pending_edit(indexer, issue, deleted=False):
    """Return a pending change of `issue`, an edit or a deletion."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.PENDING, change_type=CTYPES['issue'])
    revision = IssueRevision.clone(data_object=issue, changeset=changeset)
    if deleted:
        revision.deleted = True
        revision.save()
    return changeset


def _queue(client):
    """Return the text and the query count of the pending queue."""
    reset_queries()
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('pending'))
    return _text(response), len(queries)


@pytest.mark.django_db
def test_queue_rows_of_a_record_read_also_known_as(client, pending_reader,
                                                   catalog):
    """An edit row of a record ends with "[ALSO KNOWN AS]", a deletion
    row with "[ALSO KNOWN AS] [DELETED]"; an issue's row has neither.
    """
    other = _approved_record(pending_reader, catalog.eight, catalog.second,
                             '36', catalog.numbers['35'])
    _pending_edit(pending_reader, catalog.record)
    _pending_edit(pending_reader, other, deleted=True)
    _pending_edit(pending_reader, catalog.plain)

    text, _ = _queue(client)

    assert '#34 [ALSO KNOWN AS]' in text
    assert '#34 [ALSO KNOWN AS] [DELETED]' not in text
    assert '#36 [ALSO KNOWN AS] [DELETED]' in text
    assert '#2 [ALSO KNOWN AS]' not in text


@pytest.mark.django_db
def test_queue_row_of_a_record_costs_an_issue_row(client, pending_reader,
                                                  catalog):
    """The queue with a record edit row runs as many queries as with a
    variant edit row, whose variant_of beta's queue reads in the same one
    prefetch: no extra query."""
    variant = _published(pending_reader, catalog.base_series, number='2',
                         variant_of=catalog.plain, variant_name='Cover B')
    issue_change = _pending_edit(pending_reader, variant)
    _queue(client)
    _, with_issue = _queue(client)
    Changeset.objects.filter(id=issue_change.id).update(
        state=states.DISCARDED)
    _pending_edit(pending_reader, catalog.record)

    text, with_record = _queue(client)

    assert '#34 [ALSO KNOWN AS]' in text
    assert with_record == with_issue


# The base issue's own form and preview


def _issue_form_fields(client, changeset, revision):
    """Return the field names of the issue form of `revision`."""
    edit_url = reverse('edit_revision',
                       kwargs={'model_name': 'issue', 'id': revision.id})
    button = _form_to(_edit_page(client, changeset), edit_url)
    assert button is not None
    form = _form_to(client.get(edit_url, _data(button)),
                    reverse('process_revision',
                            kwargs={'model_name': 'issue',
                                    'id': revision.id}))
    return {name for name, _ in form['fields']} | set(form['selects'])


@pytest.mark.django_db
@pytest.mark.parametrize('variant', (False, True))
def test_base_form_asks_a_variant_name_only_with_variants(
        client, indexer, catalog, variant):
    """The base's issue form offers "Variant name" when it has a
    variant, not when it has only a record.

    #1179: "These records are not variant issues". The edit form of a
    base with only a record has no Variant name field; with a record
    and a variant it has one.
    """
    if variant:
        Issue.objects.create(series=catalog.base_series, number='1',
                             sort_code=50, variant_of=catalog.base,
                             variant_name='Cover B')
    changeset = _reserve(client, catalog.base)
    revision = changeset.issuerevisions.get()

    fields = _issue_form_fields(client, changeset, revision)

    assert ('variant_name' in fields) == variant


@pytest.mark.django_db
def test_preview_of_a_base_with_a_record_lists_no_variant(client, indexer,
                                                          catalog):
    """The preview of the base issue has no "This issue has 1 variant".

    #1179: "These records are not variant issues".
    """
    changeset = _reserve(client, catalog.base)
    revision = changeset.issuerevisions.get()

    text = _text(client.get(reverse('preview_revision',
                                    kwargs={'model_name': 'issue',
                                            'id': revision.id})))

    assert 'Base Title' in text or '#1' in text
    assert 'This issue has 1 variant' not in text


# Refusals


def _typed_url(client, issue, model_revision):
    """Return the Add Also Known As address the site builds for
    `issue`, turned to `model_revision`: a typed URL."""
    changeset = _reserve(client, issue)
    revision = changeset.issuerevisions.get()
    form = _button_form(_edit_page(client, changeset))
    assert form is not None, 'no %r button' % ADD_BUTTON
    action = form['action'].split('?', 1)[0]
    marker = '/%d/' % revision.id
    assert marker in action
    return action.replace(marker, '/%d/' % model_revision.id), form


def _no_record_revision(changeset):
    """Return True when a changeset has no also known as revision."""
    return not IssueRevision.objects.filter(
        changeset=changeset, relation_type=ALSO_KNOWN_AS).exists()


@pytest.mark.django_db
def test_typed_url_on_an_issue_with_a_record_names_it(client, indexer,
                                                      catalog):
    """A second record by a typed URL is refused with the name of the
    record the issue already has.

    #1179: "One 'also known as' record per issue". The refusal reads
    "This issue is already also known as <record series> <number>."
    """
    changeset = _reserve(client, catalog.base)
    revision = changeset.issuerevisions.get()
    url, form = _typed_url(client, catalog.eight, revision)

    response = client.get(url, _data(form, series_id=catalog.third.id))

    text = _text(response)
    assert 'already also known as' in text
    assert 'Second Series' in text and '34' in text
    assert _record_form(response) is None
    assert _no_record_revision(changeset)


@pytest.mark.django_db
def test_base_cannot_move_into_its_records_series(client, indexer,
                                                  catalog):
    """Moving the base into the series of its record is refused; a move
    to another series still works.

    The refusal reads "<issue> is also known as <record> in this
    series; delete that record first."
    """
    changeset = _reserve(client, catalog.base)
    revision = changeset.issuerevisions.get()
    move = next(form for form in _forms(_edit_page(client, changeset))
                if any(value == 'Move To Series With ID'
                       for _, value in form['submits']))

    refused = client.get(move['action'],
                         _data(move, series_id=catalog.second.id))
    assert 'delete that record first' in _text(refused)
    client.post(reverse('move_issue',
                        kwargs={'issue_revision_id': revision.id,
                                'series_id': catalog.second.id}))
    assert IssueRevision.objects.get(id=revision.id).series == \
        catalog.base_series

    page = client.get(move['action'], _data(move,
                                            series_id=catalog.third.id))
    confirm = _form_to(page, reverse(
        'move_issue', kwargs={'issue_revision_id': revision.id,
                              'series_id': catalog.third.id}))
    assert confirm is not None
    button = next(s for s in confirm['submits'] if s[0] != 'cancel')
    client.post(confirm['action'], _data(confirm, submit=button))
    assert IssueRevision.objects.get(id=revision.id).series == catalog.third


@pytest.mark.django_db
def test_record_in_the_issues_own_series_is_refused(client, indexer,
                                                    catalog):
    """The series id of the issue's own series gives an error page
    and no record."""
    changeset = _reserve(client, catalog.plain)

    response = _open_add_form(client, changeset, catalog.base_series)

    assert _record_form(response) is None
    assert _no_record_revision(changeset)


@pytest.mark.django_db
def test_record_in_a_singleton_series_is_refused(client, indexer, catalog):
    """The id of a singleton series gives an error page and no
    record."""
    singleton = Series.objects.create(
        name='Single Book', sort_name='Single Book', year_began=2010,
        publisher=catalog.base_series.publisher,
        country=catalog.base_series.country,
        language=catalog.base_series.language, is_singleton=True,
        is_comics_publication=True, issue_count=1)
    Issue.objects.create(series=singleton, number='[nn]', sort_code=1)
    changeset = _reserve(client, catalog.plain)

    response = _open_add_form(client, changeset, singleton)

    assert _record_form(response) is None
    assert _no_record_revision(changeset)


@pytest.mark.django_db
def test_variant_gets_no_record(client, indexer, catalog):
    """The edit page of a variant has no Add Also Known As button,
    and its typed URL is refused."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN,
        change_type=CTYPES['variant_add'])
    added = IssueRevision.objects.create(
        changeset=changeset, series=catalog.base_series, number='2',
        variant_of=catalog.plain, variant_name='Cover B')
    added.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    variant = Issue.objects.get(id=added.issue.id)
    variant_change = _reserve(client, variant)
    revision = variant_change.issuerevisions.get(issue=variant)

    assert _button_form(_edit_page(client, variant_change)) is None
    url, form = _typed_url(client, catalog.eight, revision)
    response = client.get(url, _data(form, series_id=catalog.third.id),
                          follow=True)

    assert _record_form(response) is None
    assert ('This issue can get no other series name and number in this '
            'change.') in _text(response)
    assert _no_record_revision(variant_change)
