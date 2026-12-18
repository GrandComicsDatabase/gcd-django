"""
The issue credits of the tier "Publishing and Business Personnel".

Ballot 382 (https://www.comics.org/voting/ballot/382/) makes "Publishing
and Business Personnel" a top tier of the credits, separate from Editing.
The credit type "publishing and business" records these persons on the
issue, as the editing credits are recorded, with the title they are
credited with in the credit description: an indexer adds them in the
credits of the issue, an approver sees them in the compare page, a reader
sees them on the issue page in a line after Editing. A sequence has no
such credit.
"""
import re

import mock
import pytest

from django.contrib.auth.models import Permission
from django.db import connection
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import CreditType, IssueCredit
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.story import CREDIT_TYPES
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.forms.issue import IssueCreditRevisionForm
from apps.oi.forms.story import StoryCreditRevisionForm
from apps.oi.models import (CTYPES, Changeset, IssueCreditRevision,
                            IssueRevision, _get_revision_lock)
from apps.oi.views import (_add_form_data, _add_formset_data,
                           validate_changeset_revisions)
from apps.stddata.models import Date, Script

# The id that the migration of the tiers gives the new credit type, the
# next one after the 14 types of the site.
PUBLISHING_AND_BUSINESS = 15
ROW = 'issue_credit_revisions-0-'
FORMSETS = ['credits_formset', 'code_number_formset',
            'external_link_formset']
UPDATE_ALL = 'apps.stats.models.CountStats.objects.update_all_counts'


@pytest.fixture
def credit_types(db):
    """
    The types of the issue credits: editing, and the type of ballot 382
    after it in the sort order, with the names of the site.
    """
    return (
      CreditType.objects.get_or_create(
        id=CREDIT_TYPES['editing'],
        defaults={'name': 'editing', 'sort_code': 50})[0],
      CreditType.objects.get_or_create(
        id=PUBLISHING_AND_BUSINESS,
        defaults={'name': 'publishing and business',
                  'sort_code': 60})[0])


@pytest.fixture
def script_type(db):
    """The credit type script, a type of the sequences."""
    return CreditType.objects.get_or_create(
      id=CREDIT_TYPES['script'],
      defaults={'name': 'script', 'sort_code': 1})[0]


def _creator_name(name):
    """Return the official name of a creator of its own."""
    return CreatorNameDetail.objects.create(
      name=name, is_official_name=True,
      in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0],
      creator=Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create()))


def _issue_credit(issue, name, credit_type, credit_name):
    """Credit a new creator of the name on the issue."""
    return IssueCredit.objects.create(
      issue=issue, creator=_creator_name(name), credit_type=credit_type,
      credit_name=credit_name)


def _issue_page(client, issue):
    """Return the issue page, with its spaces made single."""
    response = client.get(reverse('show_issue',
                                  kwargs={'issue_id': issue.id}))
    assert response.status_code == 200
    return re.sub(r'\s+', ' ', response.content.decode())


@pytest.mark.django_db
def test_issue_credit_form_offers_editing_then_publishing_and_business(
      credit_types, script_type):
    """
    The credit type list of an issue credit has editing, first, and
    publishing and business; a sequence type is not in it.
    """
    editing, business = credit_types
    form = IssueCreditRevisionForm()

    assert list(form.fields['credit_type'].queryset) == [editing, business]
    options = re.findall(r'<option value="(\d+)"',
                         str(form['credit_type']))
    assert options == [str(editing.id), str(business.id)]


@pytest.mark.django_db
def test_issue_credit_form_takes_a_publishing_and_business_credit(
      credit_types):
    """An issue credit of the new type with a description is valid."""
    form = IssueCreditRevisionForm(data={
      'creator': _creator_name('Some Publisher').id,
      'credit_type': PUBLISHING_AND_BUSINESS, 'credit_name': 'publisher'})

    assert form.is_valid(), form.errors


@pytest.mark.django_db
def test_sequence_credit_form_refuses_publishing_and_business(
      credit_types, script_type):
    """
    The credit type list of a sequence credit does not have the new type,
    and a sequence credit posted with it is refused.
    """
    form = StoryCreditRevisionForm()
    assert PUBLISHING_AND_BUSINESS not in form.fields['credit_type'] \
        .queryset.values_list('id', flat=True)
    assert 'value="%d"' % PUBLISHING_AND_BUSINESS \
        not in str(form['credit_type'])
    data = {'creator': _creator_name('Some Writer').id,
            'credit_name': 'publisher'}

    refused = StoryCreditRevisionForm(
      data=dict(data, credit_type=PUBLISHING_AND_BUSINESS))
    accepted = StoryCreditRevisionForm(
      data=dict(data, credit_type=script_type.id))

    assert not refused.is_valid()
    assert 'credit_type' in refused.errors
    assert accepted.is_valid(), accepted.errors


@pytest.mark.django_db
def test_issue_page_shows_publishing_and_business_after_editing(
      client, any_added_issue, credit_types):
    """
    The issue page shows the editing credits on the Editing line and the
    publishing and business credits, with their description, on a line
    of their own after it.
    """
    editing, business = credit_types
    _issue_credit(any_added_issue, 'Some Editor', editing, 'editor')
    _issue_credit(any_added_issue, 'Some Publisher', business, 'publisher')
    _issue_credit(any_added_issue, 'Some Director', business,
                  'direttore responsabile')

    page = _issue_page(client, any_added_issue)

    editing_line = re.search(r'Editing:</a> </span>(.*?)(<div|</div>)',
                             page).group(1)
    assert 'Some Editor</a> (editor)' in editing_line
    assert 'Some Publisher' not in editing_line
    assert 'Some Director' not in editing_line
    assert page.index('Editing:</a>') < \
        page.index('Publishing and Business:')
    business_line = re.search(
      r'Publishing and Business:</span>(.*?)</div>', page).group(1)
    assert 'Some Publisher</a> (publisher)' in business_line
    assert 'Some Director</a> (direttore responsabile)' in business_line
    assert 'Some Editor' not in business_line


@pytest.mark.django_db
def test_issue_page_without_such_credits_has_no_line(
      client, any_added_issue, credit_types):
    """An issue with editing credits only shows no new line."""
    _issue_credit(any_added_issue, 'Some Editor', credit_types[0], 'editor')

    page = _issue_page(client, any_added_issue)

    assert 'Some Editor</a> (editor)' in page
    assert 'Publishing and Business' not in page


def _page_queries(client, issue):
    """Return the number of queries of the issue page, drawn a second time."""
    _issue_page(client, issue)
    with CaptureQueriesContext(connection) as queries:
        _issue_page(client, issue)
    return len(queries)


@pytest.mark.django_db
def test_issue_page_queries_do_not_grow_with_the_credits(
      client, any_added_issue, credit_types):
    """
    Speed: every request within 1 s on production, the queries of a
    request few and constant in the items. The issue page with the new
    line makes at most one query more than without it, and the same
    number with 1 and with 10 publishing and business credits.
    """
    editing, business = credit_types
    _issue_credit(any_added_issue, 'Some Editor', editing, 'editor')
    without = _page_queries(client, any_added_issue)
    _issue_credit(any_added_issue, 'Publisher 0', business, 'publisher')
    one = _page_queries(client, any_added_issue)
    for number in range(1, 10):
        _issue_credit(any_added_issue, 'Publisher %d' % number, business,
                      'publisher')
    ten = _page_queries(client, any_added_issue)

    assert 'Publisher 9</a> (publisher)' in _issue_page(client,
                                                        any_added_issue)
    assert one <= without + 1
    assert ten == one


@pytest.fixture
def reserving_client(client, any_indexer, any_language):
    """
    A client logged in as an indexer who can reserve changes, with the
    collector that a confirmed account gets.
    """
    Collector.objects.create_collector(
      any_indexer,
      grade_system=ConditionGradeScale.objects.create(name='Test scale'),
      default_language=any_language)
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return client


def _browser_post(client, url):
    """Return what a browser posts for the page at the address as drawn."""
    page = client.get(url)
    assert page.status_code == 200
    data = QueryDict(mutable=True)
    _add_form_data(data, page.context['form'])
    for name in FORMSETS:
        if page.context.get(name) is not None:
            _add_formset_data(data, page.context[name])
    return dict(data.lists())


@pytest.mark.django_db
def test_added_credit_is_compared_counted_and_approved(
      reserving_client, any_added_issue, any_indexer, credit_types):
    """
    A change that adds a publishing and business credit through the
    issue form shows it on the compare page in its own row, counts it as
    an editing credit is counted, and makes the issue credit on approval.
    """
    changeset = Changeset.objects.create(
      change_type=CTYPES['issue'], indexer=any_indexer, state=states.OPEN)
    # the lock that a reservation takes and the approval frees
    assert _get_revision_lock(any_added_issue, changeset=changeset)
    revision = IssueRevision.clone(any_added_issue, changeset=changeset)
    edit = {'model_name': 'issue', 'id': revision.id}
    data = _browser_post(reserving_client,
                         reverse('edit_revision', kwargs=edit))
    data.update({ROW + 'creator': [str(_creator_name('Some Publisher').id)],
                 ROW + 'credit_type': [str(PUBLISHING_AND_BUSINESS)],
                 ROW + 'credit_name': ['publisher'], 'save': ['']})

    response = reserving_client.post(
      reverse('process_revision', kwargs=edit), data)

    assert response.status_code == 302
    credit = IssueCreditRevision.objects.get(issue_revision=revision)
    assert credit.credit_type_id == PUBLISHING_AND_BUSINESS
    compare = re.sub(r'\s+', ' ', reserving_client.get(
      reverse('compare', kwargs={'id': changeset.id})).content.decode())
    row = re.search(r'<tr[^>]*>((?:(?!</tr>).)*Publishing and Business'
                    r'(?:(?!</tr>).)*)</tr>', compare)
    assert row is not None
    assert 'Some Publisher</a> (publisher)' in row.group(1)
    assert 'changed' in re.search(r'<tr([^>]*)>((?:(?!</tr>).)*)'
                                  r'Publishing and Business', compare) \
        .group(1)
    editing_row = re.search(r'<td[^>]*> Editing </td>((?:(?!</tr>).)*)'
                            r'</tr>', compare).group(1)
    assert 'Some Publisher' not in editing_row
    assert IssueRevision.objects.get(id=revision.id).calculate_imps() == 1

    changeset.state = states.REVIEWING
    changeset.approver = any_indexer
    changeset.save()
    with mock.patch(UPDATE_ALL):
        changeset.approve()

    issue_credit = IssueCredit.objects.get(issue=any_added_issue,
                                           deleted=False)
    assert (issue_credit.credit_type_id, issue_credit.credit_name,
            issue_credit.creator.name) == (PUBLISHING_AND_BUSINESS,
                                           'publisher', 'Some Publisher')


@pytest.mark.django_db
def test_no_editing_takes_a_publishing_and_business_credit(
      reserving_client, any_added_issue, any_indexer, credit_types):
    """
    An issue with no editor can still have a publisher credit: with No
    Editing ticked, the issue form takes a publishing and business credit,
    and still refuses an editing credit.
    """
    changeset = Changeset.objects.create(
      change_type=CTYPES['issue'], indexer=any_indexer, state=states.OPEN)
    assert _get_revision_lock(any_added_issue, changeset=changeset)
    revision = IssueRevision.clone(any_added_issue, changeset=changeset)
    edit = {'model_name': 'issue', 'id': revision.id}
    data = _browser_post(reserving_client,
                         reverse('edit_revision', kwargs=edit))
    # the issue of the fixture has an old editing text: it goes
    data.update({'no_editing': ['on'], 'editing': [''],
                 ROW + 'creator': [str(_creator_name('Some Publisher').id)],
                 ROW + 'credit_type': [str(credit_types[0].id)],
                 ROW + 'credit_name': ['publisher'], 'save': ['']})

    refused = reserving_client.post(
      reverse('process_revision', kwargs=edit), data)

    assert refused.status_code == 200
    assert 'cannot both be filled in' in refused.content.decode()
    assert not IssueCreditRevision.objects.filter(
      issue_revision=revision).exists()

    data[ROW + 'credit_type'] = [str(PUBLISHING_AND_BUSINESS)]
    response = reserving_client.post(
      reverse('process_revision', kwargs=edit), data)

    assert response.status_code == 302
    credit = IssueCreditRevision.objects.get(issue_revision=revision)
    assert credit.credit_type_id == PUBLISHING_AND_BUSINESS
    assert IssueRevision.objects.get(id=revision.id).no_editing


def _credit_revision(revision, name, credit_type, credit_name):
    """Put a credit of a new creator of the name on an issue revision."""
    return IssueCreditRevision.objects.create(
      changeset=revision.changeset, issue_revision=revision,
      creator=_creator_name(name), credit_type=credit_type,
      credit_name=credit_name)


def _credit_queries(revision, compare_revision):
    """
    Compare a fresh copy of the revision with the other one, and return
    the copy and the number of queries that read the issue credit
    revisions.
    """
    revision = IssueRevision.objects.get(id=revision.id)
    with CaptureQueriesContext(connection) as queries:
        revision.compare_changes(compare_revision=compare_revision)
    return revision, len([query for query in queries.captured_queries
                          if 'oi_issue_credit_revision' in query['sql']])


@pytest.mark.django_db
def test_compare_reads_the_issue_credits_in_one_query(
      any_added_issue_rev, any_added_variant_rev, credit_types):
    """
    Speed: every request within 1 s on production, the queries of a
    request few and constant in the items. The compare of an issue
    revision reads the credits of both revisions in one query for the
    Editing and the Publishing and Business rows, with 1 and with 10
    credits on the compared revision.
    """
    editing, business = credit_types
    # the issue of the fixture has an editing text and the variant has
    # none: the same text leaves the Editing row to the credits
    any_added_issue_rev.editing = ''
    any_added_issue_rev.save()
    _credit_revision(any_added_issue_rev, 'Publisher 0', business,
                     'publisher')

    revision, count = _credit_queries(any_added_variant_rev,
                                      any_added_issue_rev)

    assert count == 1
    assert revision.changed['publishing_and_business'] is True
    assert revision.changed['editing'] is False

    for number in range(1, 5):
        _credit_revision(any_added_issue_rev, 'Publisher %d' % number,
                         business, 'publisher')
    for number in range(5):
        _credit_revision(any_added_issue_rev, 'Editor %d' % number,
                         editing, 'editor')

    revision, count = _credit_queries(any_added_variant_rev,
                                      any_added_issue_rev)

    assert count == 1
    assert revision.changed['publishing_and_business'] is True
    assert revision.changed['editing'] is True

    # the read made for submit holds the credits of previous(), the issue
    # with the business credits; a compare with another revision, here
    # one with no credits, reads the credits of that revision
    revision = IssueRevision.objects.get(id=any_added_variant_rev.id)
    IssueRevision.read_credits_for_compare([revision])
    revision.compare_changes(
      compare_revision=IssueRevision.objects.get(id=any_added_variant_rev.id))

    assert revision.changed['publishing_and_business'] is False


@pytest.mark.django_db
def test_compare_reads_the_creator_and_type_with_the_credits(
      any_added_variant_rev, credit_types):
    """
    Speed: every request within 1 s on production, the queries of a
    request few and constant in the items. A compare of an issue
    revision made without the read of submit, here with a new
    publishing and business credit, reads the creator and the credit
    type of its credits in the query of the credits, never in a query
    of their own.
    """
    _editing, business = credit_types
    _credit_revision(any_added_variant_rev, 'Publisher 0', business,
                     'publisher')
    revision = IssueRevision.objects.get(id=any_added_variant_rev.id)

    with CaptureQueriesContext(connection) as queries:
        revision.compare_changes()

    own_reads = [query['sql'] for query in queries.captured_queries
                 if ('gcd_creator_name_detail' in query['sql']
                     or 'gcd_credit_type' in query['sql'])
                 and 'oi_issue_credit_revision' not in query['sql']]
    assert own_reads == []
    assert revision.changed['publishing_and_business'] is True


def _issues_with_an_editing_credit(any_indexer, issue_add_values, editing,
                                   number):
    """
    Add and approve the number of issues in a series of the fixture, one
    changeset each as on the site, each issue with an editing credit.
    """
    issues = []
    for count in range(number):
        changeset = Changeset.objects.create(
          change_type=CTYPES['issue_add'], indexer=any_indexer,
          state=states.OPEN)
        values = dict(issue_add_values, number='%d' % (100 + count))
        values.pop('indicia_printer', None)
        values.pop('brand_emblem', None)
        revision = IssueRevision.objects.create(changeset=changeset,
                                                **values)
        revision.commit_to_display()
        # the credit comes through a revision, as on the site, so that a
        # later change can clone it
        _credit_revision(revision, 'Editor %d' % count, editing,
                         'editor').commit_to_display()
        changeset.state = states.APPROVED
        changeset.save()
        issues.append(revision.issue)
    return issues


def _submit_credit_queries(any_indexer, issues, business=None,
                           business_issues=(), tables=(
                             'oi_issue_credit_revision',)):
    """
    Clone the issues in a bulk change with a new Editing text, run the
    check of submit on it and return the revisions it found changed and
    the number of queries that read the tables, the issue credit
    revisions if not given. The business_issues get a new credit of the
    business credit type.
    """
    changeset = Changeset.objects.create(
      change_type=CTYPES['issue_bulk'], indexer=any_indexer,
      state=states.OPEN)
    for issue in issues:
        revision = IssueRevision.clone(issue, changeset)
        revision.editing = 'Some Editor'
        revision.save()
        # the bulk change carries the credits of the issue, as its view
        # clones them
        for credit in issue.active_credits:
            IssueCreditRevision.clone(credit, changeset,
                                      issue_revision=revision)
        if issue in business_issues:
            _credit_revision(revision, 'New Publisher', business,
                             'publisher')
    changed = []

    def form_checks(revision, request):
        """The form checks are not the subject here: note the revision."""
        changed.append(revision)
        return []

    with mock.patch('apps.oi.views.validate_revision_for_transition',
                    form_checks), \
         CaptureQueriesContext(connection) as queries:
        validate_changeset_revisions(changeset, None)
    return changed, len(
      [query for query in queries.captured_queries
       if any(table in query['sql'] for table in tables)])


@pytest.mark.django_db
def test_submit_reads_the_issue_credits_once(
      any_indexer, issue_add_values, credit_types):
    """
    Speed: every request within 1 s on production, the queries of a
    request few and constant in the items. The check on submit reads the
    issue credits in one query, with 1 and with 10 issue revisions of a
    bulk change whose Editing text changed.
    """
    editing = credit_types[0]
    # 11 issues: one for the change of 1 issue, 10 for the change of 10
    issues = _issues_with_an_editing_credit(any_indexer, issue_add_values,
                                            editing, 11)

    counts = {}
    for number, some_issues in ((1, issues[:1]), (10, issues[1:])):
        revisions, counts[number] = _submit_credit_queries(any_indexer,
                                                           some_issues)
        assert len(revisions) == number
        assert IssueCreditRevision.objects.filter(
          issue_revision__in=revisions).count() == number
        for revision in revisions:
            assert revision.changed['editing'] is True
            assert revision.changed['publishing_and_business'] is False

    assert counts == {1: 1, 10: 1}


@pytest.mark.django_db
def test_submit_finds_a_new_business_credit_of_one_revision(
      any_indexer, issue_add_values, credit_types):
    """
    The read of submit gives each issue revision its own credits: of
    three revisions, only the one with a new publishing and business
    credit has the Publishing and Business row changed.
    """
    editing, business = credit_types
    issues = _issues_with_an_editing_credit(any_indexer, issue_add_values,
                                            editing, 3)

    revisions, _count = _submit_credit_queries(
      any_indexer, issues, business=business, business_issues=issues[:1])

    assert {revision.issue: revision.changed['publishing_and_business']
            for revision in revisions} == {issues[0]: True,
                                           issues[1]: False,
                                           issues[2]: False}


@pytest.mark.django_db
def test_submit_reads_no_creator_or_type_for_each_new_business_credit(
      any_indexer, issue_add_values, credit_types):
    """
    Speed: every request within 1 s on production, the queries of a
    request few and constant in the items. On submit of a bulk change
    whose Editing text changed, with a new publishing and business
    credit on each issue revision, the compare of the credits reads
    their creators and credit types with the credits: the queries of
    these tables are the same for 1 and for 10 issue revisions.
    """
    editing, business = credit_types
    # 11 issues: one for the change of 1 issue, 10 for the change of 10
    issues = _issues_with_an_editing_credit(any_indexer, issue_add_values,
                                            editing, 11)

    counts = {}
    for number, some_issues in ((1, issues[:1]), (10, issues[1:])):
        revisions, counts[number] = _submit_credit_queries(
          any_indexer, some_issues, business=business,
          business_issues=some_issues,
          tables=('gcd_creator_name_detail', 'gcd_credit_type'))
        assert [revision.changed['publishing_and_business']
                for revision in revisions] == [True] * number

    assert counts[10] == counts[1]
