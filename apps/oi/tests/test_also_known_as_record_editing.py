"""Editing and deleting an "also known as" record from its base issue.

Sources: #1179: "the page of the record leads to the page of the
indexed issue"; "The record holds only the second series, the number
printed for it and its place in that series"; "the change goes
through the editing queue like any issue change". The wiki page
Cannot Edit or Delete: "We currently only allow deleting something
if no other objects depend on it. Otherwise, you must first delete
the dependent objects before you can delete the thing they depend
on".

The record's page redirects to the base issue, so the base issue page
carries the record's status banner under "Editing Also Known As Issue":
its Edit and Delete lead into the editing queue, as for any issue.
Every step here is a click on a rendered page; the forms are posted as
the pages render them.
"""

import re
from types import SimpleNamespace

import pytest
from django.db import connection, reset_queries
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher
from apps.oi import states
from apps.oi.models import (
    Changeset, CTYPES, ExternalLinkRevision, IssueCreditRevision,
    IssueRevision, PublisherCodeNumberRevision)
from apps.oi.tests.test_also_known_as_editing import (
    _approve, _data, _edit_page, _forms, _numbers, _open_add_form,
    _post_record, _published, _record_form, _reserve, _series)

ALSO_KNOWN_AS = 2
HEADING = 'Editing Also Known As Issue'
SKIPPED = {'csrfmiddlewaretoken', 'comments'}


@pytest.fixture
def indexer(client, any_indexer):
    """Log in an indexer who may reserve and approve its own changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture
def catalog(any_indexer, any_country, any_language):
    """Test Series #1 with its approved record "34" in Second Series.

    Second Series holds 12, 13, the record after 13, then 35. Base and
    record are added through approved changes, as on the site, so both
    can be reserved and deleted.
    """
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 3)
    base = _published(any_indexer, base_series, number='1')
    numbers = {}
    for sort_code, number in ((12, '12'), (13, '13'), (20, '35')):
        numbers[number] = Issue.objects.create(
            series=second, number=number, sort_code=sort_code)
    changeset = Changeset.objects.create(
        indexer=any_indexer, state=states.OPEN,
        change_type=CTYPES['variant_add'])
    revision = IssueRevision.objects.create(
        changeset=changeset, series=second, number='34', variant_of=base,
        relation_type=ALSO_KNOWN_AS, after=numbers['13'])
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    record = Issue.objects.get(id=revision.issue.id)
    return SimpleNamespace(base_series=base_series, second=second,
                           base=base, record=record, numbers=numbers)


def _form_to(response, url):
    """Return the form of the page whose action is `url`, or None."""
    for form in _forms(response):
        if form['action'].split('?', 1)[0] == url:
            return form
    return None


def _base_page(client, catalog):
    """Return the response of the issue page of the base issue."""
    return client.get(catalog.base.get_absolute_url())


def _field_names(form):
    """Return the names of the data fields of a revision form."""
    names = {name for name, _ in form['fields']} | set(form['selects'])
    return names - SKIPPED


def _reserve_url(issue):
    """Return the address that reserves an issue for an edit."""
    return reverse('reserve_revision',
                   kwargs={'model_name': 'issue', 'id': issue.id})


def _delete_url(issue):
    """Return the address that deletes an issue."""
    return reverse('delete_revision',
                   kwargs={'model_name': 'issue', 'id': issue.id})


def _revision_form(client, changeset, revision):
    """Click "Edit Issue Fields" of `revision`; return the page's form."""
    edit_url = reverse('edit_revision',
                       kwargs={'model_name': 'issue', 'id': revision.id})
    button = _form_to(_edit_page(client, changeset), edit_url)
    assert button is not None, 'no Edit Issue Fields for the record'
    assert any(value == 'Edit Issue Fields'
               for _, value in button['submits'])
    page = client.get(edit_url, _data(button))
    form = _form_to(page, reverse('process_revision',
                                  kwargs={'model_name': 'issue',
                                          'id': revision.id}))
    assert form is not None, 'no revision form for the record'
    return form


def _delete_record(client, indexer, catalog):
    """Click the record's Delete, confirm with a comment, approve."""
    delete = _form_to(_base_page(client, catalog),
                      _delete_url(catalog.record))
    assert delete is not None, "no Delete for the record"
    page = client.get(delete['action'], _data(delete))
    confirm = _form_to(page, _delete_url(catalog.record))
    assert confirm is not None
    button = next(s for s in confirm['submits'] if s[0] == 'delete')
    response = client.post(confirm['action'], _data(
        confirm, submit=button, comments='The record is not needed.'))
    assert response.status_code == 302
    changeset = Changeset.objects.get(issuerevisions__issue=catalog.record,
                                      issuerevisions__deleted=True)
    assert changeset.state == states.PENDING
    changeset.assign(approver=indexer, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')


@pytest.mark.django_db
def test_base_page_has_the_record_banner_for_indexers(client, indexer,
                                                      catalog):
    """An indexer finds the record's Edit and Delete on the base page;
    a visitor does not.

    #1179: "the change goes through the editing queue like any issue
    change". On the base issue page the existing status banner of the
    record stands under the heading "Editing Also Known As Issue", with
    the existing Edit (reserve_revision issue <record>) and Delete
    (delete_revision issue <record>) buttons.
    """
    response = _base_page(client, catalog)

    assert HEADING in response.content.decode(response.charset)
    edit = _form_to(response, _reserve_url(catalog.record))
    assert edit is not None and edit['method'] == 'post'
    delete = _form_to(response, _delete_url(catalog.record))
    assert delete is not None and delete['method'] == 'get'

    client.logout()
    page = _base_page(client, catalog).content.decode()
    assert HEADING not in page
    assert _reserve_url(catalog.record) not in page
    assert _delete_url(catalog.record) not in page


@pytest.mark.django_db
def test_issue_without_record_has_no_heading_of_one(client, indexer,
                                                    catalog):
    """For an indexer, the page of an issue that has no record keeps its
    own Edit and gets no heading "Editing ... Issue" of another issue
    edited from there, as on beta; the base issue gets the heading of its
    record (test_base_page_has_the_record_banner_for_indexers)."""
    issue = catalog.numbers['12']

    response = client.get(issue.get_absolute_url())

    assert response.status_code == 200
    content = response.content.decode(response.charset)
    assert _reserve_url(issue) in content
    assert re.search(r'>\s*Editing\s[^<]*Issue\s*<', content) is None


def _change_number(client, indexer, catalog, number):
    """Click Edit for the record on the base page, then Edit Issue
    Fields, save `number` in the form as rendered, which has only
    `number`, and approve the change; return its changeset."""
    edit = _form_to(_base_page(client, catalog),
                    _reserve_url(catalog.record))
    assert edit is not None, 'no Edit for the record'
    assert client.post(edit['action'], _data(edit)).status_code == 302
    changeset = Changeset.objects.get(state=states.OPEN,
                                      change_type=CTYPES['issue'],
                                      issuerevisions__issue=catalog.record)
    revision = changeset.issuerevisions.get()

    form = _revision_form(client, changeset, revision)
    assert _field_names(form) == {'number'}
    response = client.post(form['action'], _data(
        form, submit=('save_return', ''), number=number))
    assert response.status_code == 302
    assert IssueRevision.objects.get(id=revision.id).number == number
    _approve(changeset, indexer)
    return changeset


@pytest.mark.django_db
def test_record_number_is_changed_through_the_queue(client, indexer,
                                                    catalog):
    """Edit on the base page, then Edit Issue Fields, changes the
    number of an approved record and nothing else.

    The rendered form has only `number`; posted as rendered with a new
    number, submitted and approved, the record's number is changed, the
    second series lists it, and no credit or link revision is created.
    #1179: the record holds only series, number and place.
    """
    changeset = _change_number(client, indexer, catalog, '34A')

    record = Issue.objects.get(id=catalog.record.id)
    assert (record.number, record.series, record.variant_of,
            record.relation_type) == ('34A', catalog.second, catalog.base,
                                      ALSO_KNOWN_AS)
    assert _numbers(catalog.second) == ['12', '13', '34A', '35']
    for revisions in (IssueCreditRevision, ExternalLinkRevision,
                      PublisherCodeNumberRevision):
        assert not revisions.objects.filter(changeset=changeset).exists()


@pytest.mark.django_db
def test_history_of_a_record_lists_its_changes(client, indexer, catalog):
    """The change history of the record lists its number change, then
    its add, each with its changed fields.

    #1179: "the change goes through the editing queue like any issue
    change"; the history page of an issue names the fields each
    approved change changed.
    """
    _change_number(client, indexer, catalog, '34A')

    response = client.get(reverse('change_history',
                                  kwargs={'model_name': 'issue',
                                          'id': catalog.record.id}))

    assert response.status_code == 200
    body = response.content.decode(response.charset)
    listing = body.split('sortable_listing', 1)[1].split('</tbody>', 1)[0]
    rows = re.findall(r'<tr>(.*?)</tr>', listing, re.S)
    changed = [re.sub(r'\s+', ' ', re.findall(r'<td>(.*?)</td>', row,
                                              re.S)[3]).strip()
               for row in rows]
    assert changed == ['Number', 'Issue added']


@pytest.mark.django_db
def test_added_record_form_asks_place_and_number(client, indexer, catalog):
    """While a record is not approved, Edit Issue Fields asks for its
    place and its number only.

    For an added record (variant_add changeset), Edit Issue Fields
    opens a form with `after` and `number` only; `after` only while
    revision.source is None.
    """
    third = _series(catalog.base_series.publisher,
                    catalog.base_series.language, 'Third Series', 2001, 1)
    Issue.objects.create(series=third, number='7', sort_code=1)
    other = _published(indexer, catalog.base_series, number='2')
    changeset = _reserve(client, other)
    form = _record_form(_open_add_form(client, changeset, third))
    assert form is not None, 'no form with "after" and "number"'
    after = third.active_issues().get()
    assert _post_record(client, form, after, '8').status_code == 302
    revision = IssueRevision.objects.get(changeset=changeset,
                                         relation_type=ALSO_KNOWN_AS)

    form = _revision_form(client, changeset, revision)

    assert _field_names(form) == {'after', 'number'}


@pytest.mark.django_db
def test_record_is_deleted_through_the_queue(client, indexer, catalog):
    """Delete on the base page removes the record once approved.

    #1179: "the change goes through the editing queue like any issue
    change". Once the Delete of the record via the banner is approved,
    the base page has no third line and the record URL goes to its
    change history.
    """
    _delete_record(client, indexer, catalog)

    assert Issue.objects.get(id=catalog.record.id).deleted
    page = _base_page(client, catalog)
    assert 'Also known as' not in page.content.decode(page.charset)
    response = client.get(reverse('show_issue',
                                  kwargs={'issue_id': catalog.record.id}))
    assert response.status_code == 302
    assert response['Location'] == reverse(
        'change_history', kwargs={'model_name': 'issue',
                                  'id': catalog.record.id})


@pytest.mark.django_db
def test_base_issue_is_deleted_only_after_its_record(client, indexer,
                                                     catalog):
    """A base issue with a record cannot be deleted; once the record is
    deleted, it can.

    Wiki Cannot Edit or Delete: "you must first delete the dependent
    objects". The base banner has a disabled "Delete (?)", and right
    below it the record's banner has an active Delete. After that
    deletion is approved, the base Delete is active.
    """
    assert not Issue.objects.get(id=catalog.base.id).deletable()
    response = _base_page(client, catalog)
    assert _form_to(response, _delete_url(catalog.base)) is None
    assert 'Cannot_Edit_or_Delete' in response.content.decode(
        response.charset)
    assert _form_to(response, _delete_url(catalog.record)) is not None

    _delete_record(client, indexer, catalog)

    assert Issue.objects.get(id=catalog.base.id).deletable()
    assert _form_to(_base_page(client, catalog),
                    _delete_url(catalog.base)) is not None


@pytest.mark.django_db
def test_base_page_with_the_banner_keeps_its_queries(client, indexer,
                                                     catalog):
    """The base page of an indexer, with the record's banner, runs as
    many queries with 5 more issues in the second series as with none.

    One banner, a fixed number of queries for at most one record per
    issue. Speed: every request within
    1 s on production, queries few and constant in the items.
    """
    def counted():
        """Return the query count of the base page with its reserve form."""
        reset_queries()
        with CaptureQueriesContext(connection) as context:
            response = _base_page(client, catalog)
        assert _form_to(response, _reserve_url(catalog.record)) is not None
        return len(context.captured_queries)

    # the first page also fills the caches of the site
    counted()
    before = counted()
    for number in range(5):
        Issue.objects.create(series=catalog.second, number=str(40 + number),
                             sort_code=30 + number)

    assert counted() == before


@pytest.mark.django_db
def test_deletion_sent_back_offers_no_record(client, indexer, catalog):
    """An issue deletion that the approver sends back offers no "also
    known as" record: its changeset page has no Add Also Known As
    button.

    #1179: the record is added "on the indexed issue"; an issue that the
    change deletes is no indexed issue. Test Series #2 is deleted with
    its Delete and a comment; the approver sends the change back.
    """
    issue = _published(indexer, catalog.base_series, number='2')
    delete = _form_to(client.get(issue.get_absolute_url()),
                      _delete_url(issue))
    assert delete is not None, 'no Delete for the issue'
    confirm = _form_to(client.get(delete['action'], _data(delete)),
                       _delete_url(issue))
    assert confirm is not None
    button = next(s for s in confirm['submits'] if s[0] == 'delete')
    assert client.post(confirm['action'], _data(
        confirm, submit=button,
        comments='Entered twice.')).status_code == 302
    changeset = Changeset.objects.get(issuerevisions__issue=issue,
                                      issuerevisions__deleted=True)
    changeset.assign(approver=indexer, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.disapprove(notes='This issue is not entered twice.')

    page = _edit_page(client, changeset)

    assert Changeset.objects.get(id=changeset.id).state == states.OPEN
    assert 'Add Also Known As Issue In Series With ID' not in \
        page.content.decode(page.charset)
    assert changeset.issuerevisions.get().deleted
