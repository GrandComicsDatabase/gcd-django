"""Editing pages that read the data of an "also known as" record.

Source: #1179: "The record holds only the second series, the number
printed for it and its place in that series. Its other fields stay empty:
cover, sequences and issue data are shown from the indexed issue."

Second Series holds 12, 13, the record "34" of Test Series #3 and 35.
The Issue Order page shows and sorts the record by the dates of #3, and a
copy from the record copies the data of #3. The pages that remove a new
record and that move an issue say what they do.
"""

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import CreditType, Issue, Series
from apps.gcd.models.story import CREDIT_TYPES
from apps.gcd.tests.test_also_known_as_pages import _read
from apps.oi.models import (
    Changeset, IssueCreditRevision, IssueRevision)
from apps.oi.tests.test_also_known_as_change_guards import MOVE_BUTTON
from apps.oi.tests.test_also_known_as_change_pages import (
    _add_record, _add_variant, _page_reserve, _published, _record_revision,
    _text, catalog, indexer)
from apps.oi.tests.test_also_known_as_double_save import _refused
from apps.oi.tests.test_also_known_as_editing import _data
from apps.oi.tests.test_also_known_as_review_pages import (
    _approved_record, _form_to)
from apps.oi.tests.test_untouched_credit_row import _creator_name

# the fixtures of the shared file, which pytest finds by these names
__all__ = ['catalog', 'indexer']

VARIANT = 1
COPY_BUTTON = 'Compare With & Copy From Preceding Issue'


@pytest.fixture
def dated(catalog, indexer):
    """The catalog with a price and dates: 12, 13, the issue of the record
    and 35 follow each other from January to April 1995. 35 comes from an
    approved change here, so that it can be edited."""
    catalog.numbers['35'].delete()
    catalog.numbers['35'] = _published(indexer, catalog.second, number='35',
                                       after=catalog.record)
    for month, issue in enumerate(
            (catalog.numbers['12'], catalog.numbers['13'], catalog.known,
             catalog.numbers['35']), start=1):
        values = {'key_date': '1995-0%d-00' % month,
                  'publication_date': 'Month %d 1995' % month,
                  'barcode': '97700000000%d' % month,
                  'price': '%d.00 EUR' % month}
        Issue.objects.filter(id=issue.id).update(**values)
        IssueRevision.objects.filter(issue=issue).update(**values)
    catalog.second.has_barcode = True
    catalog.second.save()
    return catalog


# The order of the issues of a series


def _order_url(series, by=''):
    """Return the address of the Issue Order page or of a preview."""
    return reverse('reorder_series' + by, kwargs={'series_id': series.id})


def _listed(response):
    """Return the issue numbers of the Issue Order page, in its order."""
    assert response.status_code == 200
    return [issue.number for issue, _ in response.context['issue_list']]


def _dates_of(response, number):
    """Return the date and barcode cells of an issue of the page."""
    [cells] = [row for table in _read(response).tables for row in table
               if len(row) > 3 and row[1].endswith('#%s' % number)]
    return cells[2:]


@pytest.mark.django_db
def test_key_date_order_puts_the_record_at_its_place(client, dated):
    """Preview Reorder By Key Date: 12, 13, 34, 35; the row of the record
    shows the dates and the barcode of #3, on the open page too."""
    data = ['Month 3 1995', '1995-03-00', '977000000003']

    opened = client.get(_order_url(dated.second))
    preview = client.post(_order_url(dated.second, '_key_date'))

    assert _listed(preview) == ['12', '13', '34', '35']
    assert _dates_of(opened, '34') == data
    assert _dates_of(preview, '34') == data
    links = [href for href, text in _read(preview).links
             if text.endswith('#34')]
    assert links == [dated.record.get_absolute_url()]


@pytest.mark.django_db
def test_committed_key_date_order_keeps_first_and_last(client, dated):
    """Commit To Database of that preview: the sort codes follow it, the
    first issue is 12 and the last 35. Before it the record is the last
    issue, and no first or last issue is set."""
    Issue.objects.filter(id=dated.record.id).update(sort_code=99)
    Series.objects.filter(id=dated.second.id).update(first_issue=None,
                                                     last_issue=None)
    preview = client.post(_order_url(dated.second, '_key_date'))
    form = _form_to(preview, _order_url(dated.second))
    button = next(s for s in form['submits'] if s[0] == 'commit')

    response = client.post(form['action'], _data(form, submit=button))

    assert response.status_code == 302
    assert [issue.number for issue in dated.second.active_issues()] == [
        '12', '13', '34', '35']
    series = Series.objects.get(id=dated.second.id)
    assert (series.first_issue, series.last_issue) == (
        dated.numbers['12'], dated.numbers['35'])


@pytest.mark.django_db
def test_key_date_order_of_issues_without_a_record(client, dated, indexer):
    """An issue without a key date stays first; a series without records
    is ordered by its own dates."""
    Issue.objects.filter(id=dated.numbers['35'].id).update(key_date='')
    _published(indexer, dated.base_series, number='4',
               key_date='1994-01-00')

    second = client.post(_order_url(dated.second, '_key_date'))
    first = client.post(_order_url(dated.base_series, '_key_date'))

    assert _listed(second) == ['35', '12', '13', '34']
    # #3 is of March 1995, #1 and #2 of May 2026
    assert _listed(first)[:2] == ['4', '3']
    assert _dates_of(first, '4')[:2] == ['May 2026', '1994-01-00']


@pytest.mark.django_db
@pytest.mark.parametrize('by', ('', '_key_date'), ids=('page', 'preview'))
def test_order_page_reads_the_records_at_once(client, indexer, dated, by):
    """Two and six records of a series take the same queries."""
    def add_records(numbers):
        """Give new issues of Test Series a record in Second Series."""
        for number in numbers:
            issue = _published(indexer, dated.base_series, number=number)
            _approved_record(indexer, issue, dated.second, number,
                             dated.numbers['35'])

    def queries():
        """Return how many queries the page takes."""
        url = _order_url(dated.second, by)
        send = client.post if by else client.get
        send(url)
        with CaptureQueriesContext(connection) as captured:
            assert send(url).status_code == 200
        return len(captured)

    add_records(['60'])
    two = queries()
    add_records(['61', '62', '63', '64'])

    assert queries() == two


@pytest.mark.django_db
def test_number_order_refuses_a_record_with_the_number_of_an_issue(
        client, dated):
    """A record numbered as an issue of the series is a double number, as
    for two issues; a variant still follows its issue."""
    Issue.objects.filter(id=dated.record.id).update(number='13')
    codes = Issue.objects.order_by('id').values_list('id', 'sort_code')
    before = list(codes)
    url = _order_url(dated.second, '_issue_number')

    for data in ({}, {'commit': 'Commit To Database'}):
        response = client.post(url, data)
        assert 'duplicate issue numbers: 13' in _text(response)
    assert list(codes) == before

    Issue.objects.filter(id=dated.record.id).update(
        variant_of=dated.numbers['13'], relation_type=VARIANT)
    assert _listed(client.post(url)) == ['12', '13', '13', '35']


# Compare With & Copy From Preceding Issue


def _copy_page(client, issue):
    """Reserve an issue and click the copy from the issue before it;
    return the revision of the issue and the address of the page."""
    revision = _page_reserve(client, issue).issuerevisions.get()
    page = _read(client.get(reverse(
        'edit', kwargs={'id': revision.changeset_id})))
    [url] = [href for href, text in page.links if text == COPY_BUTTON]
    return revision, url


@pytest.mark.django_db
def test_copy_page_shows_the_issue_of_a_preceding_record(client, dated):
    """35 follows the record "34": the source is #3, with its price and
    its date."""
    _, url = _copy_page(client, dated.numbers['35'])

    text = _text(client.get(url))

    assert '3.00 EUR' in text
    assert 'Month 3 1995' in text


@pytest.mark.django_db
def test_copy_from_a_preceding_record_takes_the_data_of_its_issue(
        client, dated):
    """Price, date and editing of #3 are copied to 35."""
    source = IssueRevision.objects.get(issue=dated.known)
    editing = CreditType.objects.get_or_create(
        id=CREDIT_TYPES['editing'],
        defaults={'name': 'editing', 'sort_code': 6})[0]
    credit = IssueCreditRevision.objects.create(
        changeset=source.changeset, issue_revision=source,
        creator=_creator_name('Test Editor'),
        credit_type=editing)
    revision, url = _copy_page(client, dated.numbers['35'])

    response = client.post(url, {'field_to_copy': [
        'price', 'publication_date', 'editing']})

    assert response.status_code == 302
    revision.refresh_from_db()
    assert (revision.price, revision.publication_date) == (
        '3.00 EUR', 'Month 3 1995')
    assert revision.issue_credit_revisions.get().creator == credit.creator


@pytest.mark.django_db
def test_copy_from_a_record_does_not_make_a_record(client, dated):
    """A copy of the relation type and the price from the record gives 35
    the price of #3 and leaves it an issue with data of its own."""
    revision, url = _copy_page(client, dated.numbers['35'])

    assert client.post(url, {
        'field_to_copy': ['relation_type', 'price']}).status_code == 302

    revision.refresh_from_db()
    assert revision.price == '3.00 EUR'
    assert revision.relation_type == VARIANT
    assert revision.has_own_data


@pytest.mark.django_db
def test_copy_from_a_preceding_issue_takes_its_own_data(client, dated,
                                                        indexer):
    """The issue before Test Series #4 is #3, not a record: its values
    are copied."""
    issue = _published(indexer, dated.base_series, number='4',
                       after=dated.known)
    revision, url = _copy_page(client, issue)

    assert client.post(url, {
        'field_to_copy': ['price']}).status_code == 302

    revision.refresh_from_db()
    assert revision.price == '3.00 EUR'


# The pages that remove a new record or variant


@pytest.fixture(params=('record', 'variant'))
def added(request, client, indexer, catalog):
    """The revision of a new record or variant in the change of #2, with
    the name its pages give it."""
    changeset = _page_reserve(client, catalog.plain)
    if request.param == 'variant':
        changeset = _add_variant(client, changeset, catalog.plain)
        return changeset.issuerevisions.get(issue=None), 'variant'
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    return _record_revision(changeset), 'also known as issue'


def _removal(client, revision):
    """Return the text of the page that removes a new revision."""
    return _text(client.get(reverse('remove_variant_revision',
                                    kwargs={'id': revision.id}),
                            follow=True))


@pytest.mark.django_db
def test_removal_page_names_what_it_removes(client, added):
    """The title, the question and the button of the page name an also
    known as issue or a variant."""
    revision, name = added
    url = reverse('remove_variant_revision', kwargs={'id': revision.id})

    response = client.get(url)

    text = _text(response)
    assert 'GCD :: Confirm %s Removal' % name.title() in text
    assert 'Do you want to remove the new %s %s ?' % (
        name, revision.full_name()) in text
    buttons = [submit[1] for submit in _form_to(response, url)['submits']
               if submit[1]]
    assert buttons == ['Confirm removal of %s %s' % (name, revision),
                       'Cancel']
    if name != 'variant':
        assert 'variant' not in (text + buttons[0]).lower()


@pytest.mark.django_db
def test_removal_refusals_name_what_is_not_removed(client, added):
    """An issue of the change that is not new, and another person, are
    refused with the name of what the page removes."""
    revision, name = added
    changeset = revision.changeset
    Changeset.objects.filter(id=changeset.id).update(
        indexer=User.objects.create(username='another_indexer'))

    assert 'Only the reservation holder may remove %ss.' % name \
        in _removal(client, revision)

    Changeset.objects.filter(id=changeset.id).update(
        indexer=changeset.indexer)
    approved = Issue.objects.get(id=revision.variant_of_id)
    IssueRevision.objects.filter(id=revision.id).update(issue=approved)

    assert 'Only a new %s added to an issue can be removed.' % name \
        in _removal(client, revision)


# Cancel on the page that confirms a move


def _confirm_page(client, catalog, issue):
    """Reserve an issue and click Move To Series With ID for Second
    Series; return its change and the form that confirms the move."""
    changeset = _page_reserve(client, issue)
    revision = changeset.issuerevisions.get()
    url = reverse('move_issue', kwargs={
        'issue_revision_id': revision.id, 'series_id': catalog.second.id})
    form = _form_to(client.get(url), url)
    assert form is not None, 'no %s' % MOVE_BUTTON
    return changeset, form


def _click(client, form, name):
    """Click Cancel or Confirm on the page that confirms a move."""
    button = next(s for s in form['submits']
                  if (s[0] == 'cancel') == (name == 'Cancel'))
    return client.post(form['action'], _data(form, submit=button))


def _record_after_the_page(client, indexer, catalog, changeset, approved):
    """Give #2 a record in Second Series after the page of its move was
    opened: a new one of the change or an approved one. Return the text
    that refuses the move."""
    if approved:
        _approved_record(indexer, catalog.plain, catalog.second, '33',
                         catalog.numbers['13'])
        return 'delete that record first.'
    _add_record(client, changeset, catalog.second, catalog.numbers['13'],
                '33')
    return 'remove that record first.'


APPROVED = pytest.mark.parametrize('approved', (False, True),
                                   ids=('new', 'approved'))


@pytest.mark.django_db
@APPROVED
def test_cancel_of_a_move_goes_back_beside_a_record(client, indexer,
                                                    catalog, approved):
    """Cancel leads back to the change also when a record was saved in
    that series after the page was opened: nothing moves and the record
    stays."""
    changeset, form = _confirm_page(client, catalog, catalog.plain)
    _record_after_the_page(client, indexer, catalog, changeset, approved)
    records = IssueRevision.objects.filter(variant_of=catalog.plain)
    before = records.count()

    response = _click(client, form, 'Cancel')

    assert response.status_code == 302
    assert response.url.split('?')[0] == reverse(
        'edit', kwargs={'id': changeset.id})
    assert changeset.issuerevisions.get(
        issue=catalog.plain).series == catalog.base_series
    assert records.count() == before == 1


@pytest.mark.django_db
@APPROVED
def test_confirm_of_a_move_is_refused_beside_a_record(client, indexer,
                                                      catalog, approved):
    """Confirm in the same case is refused, with the link to the change,
    and nothing moves."""
    changeset, form = _confirm_page(client, catalog, catalog.plain)
    text = _record_after_the_page(client, indexer, catalog, changeset,
                                  approved)

    _refused(client, _click(client, form, 'Confirm'), changeset, text)

    assert changeset.issuerevisions.get(
        issue=catalog.plain).series == catalog.base_series


@pytest.mark.django_db
def test_a_move_without_a_record_is_cancelled_or_made(client, indexer,
                                                      catalog):
    """Without a record Cancel moves nothing and Confirm moves #2."""
    changeset, form = _confirm_page(client, catalog, catalog.plain)
    revision = changeset.issuerevisions.get()

    assert _click(client, form, 'Cancel').status_code == 302
    revision.refresh_from_db()
    assert revision.series == catalog.base_series

    assert _click(client, form, 'Confirm').status_code == 302
    revision.refresh_from_db()
    assert revision.series == catalog.second
