"""The bulk issue edit and its entry from the advanced search."""
from collections import Counter
from urllib.parse import urlencode

import pytest

from django.contrib.auth.models import Permission, User
from django.db import connection
from django.forms import ModelMultipleChoiceField
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import CreditType, Issue
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.issue import IssueCredit
from apps.gcd.models.story import CREDIT_TYPES
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueCreditRevision, \
                           IssueRevision, PreviewIssue
from apps.oi.templatetags.compare import field_value
from apps.stddata.models import Date, Script

SEARCH = {'target': 'issue', 'method': 'icontains', 'logic': 'False'}


@pytest.fixture
def searching_indexer(any_indexer, any_language):
    """An indexer with the collector a confirmed account gets."""
    Collector.objects.create_collector(
      any_indexer,
      grade_system=ConditionGradeScale.objects.create(name='Test scale'),
      default_language=any_language)
    return any_indexer


def _allow_reserving(user):
    """Give a test indexer the permission to reserve changes."""
    user.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))


@pytest.mark.django_db
def test_bulk_edit_of_empty_search_redirects(client, searching_indexer):
    """A search without results goes back to the search, not to an error."""
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)

    response = client.get(reverse('edit_issues_in_bulk'),
                          dict(SEARCH, series='No Such Series'))

    assert response.status_code == 302
    assert response['Location'].startswith(
      reverse('process_advanced_search'))


@pytest.mark.django_db
@pytest.mark.parametrize('method, query', [('get', ''), ('post', ''),
                                           ('post', '?target=series')])
def test_bulk_edit_without_issue_target_redirects(client, searching_indexer,
                                                  method, query):
    """A request without the issue target goes back to the search."""
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)

    response = getattr(client, method)(reverse('edit_issues_in_bulk') + query)

    assert response.status_code == 302
    assert response['Location'].startswith(
      reverse('process_advanced_search'))


@pytest.mark.django_db
@pytest.mark.parametrize('series, can_reserve, shown', [
    ('Series for Issues', True, True),
    ('Series for Issues', False, False),
    ('No Such Series', True, False),
])
def test_bulk_change_link_on_issue_search(client, any_added_issue,
                                          searching_indexer, series,
                                          can_reserve, shown):
    """The link needs results and the permission the bulk edit needs."""
    if can_reserve:
        _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)

    response = client.get(reverse('process_advanced_search'),
                          dict(SEARCH, series=series))

    assert response.status_code == 200
    content = response.content.decode()
    assert (reverse('edit_issues_in_bulk') in content) is shown


@pytest.mark.django_db
def test_bulk_change_link_stays_in_classic_for_matching_results(
    client, any_added_issue, searching_indexer,
):
    """Keep the Classic bulk-edit link out of the preview."""
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)
    query = dict(SEARCH, series=any_added_issue.series.name, order1='series')

    classic = client.get(reverse('process_advanced_search'), query)
    preview = client.get(reverse('process_advanced_search_preview'), query)

    for response in (classic, preview):
        assert response.status_code == 200
        assert response.context['page'].paginator.count == 1
        assert [
            row.record.pk for row in response.context['table'].paginated_rows
        ] == [any_added_issue.pk]

    bulk_url = reverse('edit_issues_in_bulk').encode()
    assert bulk_url in classic.content
    assert bulk_url not in preview.content


def _creator_name(name):
    """A creator name to credit, the official one of a creator of its own."""
    return CreatorNameDetail.objects.create(
      name=name, is_official_name=True,
      in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0],
      creator=Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create()))


def _add_editing_credit(name, issue_revision, credit_name='associate editor'):
    """Give the issue of a revision an editing credit with a description."""
    credit = IssueCredit.objects.create(
      issue=issue_revision.issue, creator=name,
      credit_name=credit_name,
      credit_type=CreditType.objects.get_or_create(
        id=CREDIT_TYPES['editing'],
        defaults={'name': 'editing', 'sort_code': 6})[0])
    IssueCreditRevision.objects.create(
      issue_credit=credit, issue_revision=issue_revision,
      changeset=issue_revision.changeset, creator=name,
      credit_type=credit.credit_type, credit_name=credit.credit_name)
    return credit


def _browser_post(*forms):
    """The values a browser posts for unbound forms as rendered."""
    data = {}
    for form in forms:
        for field in form:
            value = field.value()
            if isinstance(field.field, ModelMultipleChoiceField):
                data[field.html_name] = value or []
            elif value is True:
                data[field.html_name] = 'on'
            elif value is not False:
                data[field.html_name] = '' if value is None else value
    return data


@pytest.mark.django_db
def test_bulk_edit_removes_a_shared_credit(client, any_added_issue,
                                           any_added_issue_rev,
                                           searching_indexer):
    """Remove Above on a shared credit deletes it and keeps the others."""
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)
    other_issue = Issue.objects.create(
      number='2', series=any_added_issue.series,
      sort_code=any_added_issue.sort_code + 1,
      editing=any_added_issue.editing)
    revisions = [any_added_issue_rev, IssueRevision.objects.create(
      changeset=any_added_issue_rev.changeset, issue=other_issue,
      series=other_issue.series, number=other_issue.number)]
    gone, staying = _creator_name('Ed Itor'), _creator_name('Co Editor')
    expected = {}
    for revision in revisions:
        expected[_add_editing_credit(gone, revision).id] = True
        expected[_add_editing_credit(staying, revision).id] = False
    url = reverse('edit_issues_in_bulk')
    search = dict(SEARCH, series='Series for Issues')
    page = client.get(url, search)
    formset = page.context['credits_formset']
    data = _browser_post(page.context['form'], formset.management_form,
                         *formset)
    for form in formset:
        # the only option of the credit type select
        data[form.add_prefix('credit_type')] = CREDIT_TYPES['editing']
        if form.initial.get('creator') == gone.id:
            # what the Remove Above link of the credit sets
            data[form.add_prefix('DELETE')] = 'on'

    response = client.post(url + '?' + urlencode(search), data)

    assert dict(IssueCreditRevision.objects.filter(
      changeset__change_type=CTYPES['issue_bulk']).values_list(
        'issue_credit', 'deleted')) == expected
    assert response.status_code == 302


def _approve(changeset, country):
    """Approve a submitted change as an editor of its own."""
    editor = User.objects.create_user('editor')
    Indexer.objects.create(user=editor, country=country)
    changeset.assign(approver=editor, notes='')
    changeset.approve(notes='')


def _kept_credits(client, any_added_issue, any_added_issue_rev,
                  searching_indexer):
    """
    Two issues with an editor each and the bulk change of their price. A
    bulk change of issues with different credits has no credit revisions,
    and the issues keep their credits.
    """
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)
    source = any_added_issue
    target = Issue.objects.create(
      number='2', series=source.series, sort_code=source.sort_code + 1,
      editing=source.editing, price=source.price)
    target_revision = IssueRevision.objects.create(
      changeset=any_added_issue_rev.changeset, issue=target,
      series=target.series, number=target.number)
    _add_editing_credit(_creator_name('Source Editor'), any_added_issue_rev)
    _add_editing_credit(_creator_name('Target Editor'), target_revision)
    bulk_change = _bulk_change_of_the_price(client, searching_indexer,
                                            '0.25 USD')
    return source, target, bulk_change


def _bulk_change_of_the_price(client, indexer, price):
    """
    Submit on the bulk change page a new price for the issues of the series
    with different editors: the change has no credit revisions.
    """
    url = reverse('edit_issues_in_bulk')
    search = dict(SEARCH, series='Series for Issues')
    page = client.get(url, search)
    assert page.context['credits_formset'] is None
    client.post(url + '?' + urlencode(search),
                dict(_browser_post(page.context['form']), price=price))
    bulk_change = indexer.changesets.filter(
      change_type=CTYPES['issue_bulk']).latest('id')
    assert not bulk_change.issuecreditrevisions.exists()
    return bulk_change


@pytest.mark.django_db
def test_preview_of_a_bulk_change_shows_the_kept_credits(
  client, any_added_issue, any_added_issue_rev, searching_indexer):
    """The preview of each issue has its own editor, not the other one."""
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    for issue, editor, other in (
      (source, 'Source Editor', 'Target Editor'),
      (target, 'Target Editor', 'Source Editor')):
        revision = bulk_change.issuerevisions.get(issue=issue)
        page = client.get(reverse('preview_revision', kwargs={
          'model_name': 'issue', 'id': revision.id})).content.decode()
        assert editor in page
        assert other not in page


@pytest.mark.django_db
def test_editing_differs_from_the_kept_credits(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """Without an editor, the target differs from the kept credits."""
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    _approve(bulk_change, any_country)
    target.credits.update(deleted=True)
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue', 'id': target.id}))
    revision = IssueRevision.objects.get(
      issue=target, changeset__change_type=CTYPES['issue'])

    page = client.get(reverse('compare_issues_copy', kwargs={
      'issue_revision_id': revision.id, 'issue_id': source.id}))

    assert page.context['revision'].changed['editing']


@pytest.mark.django_db
def test_copy_from_an_issue_of_a_bulk_change_takes_its_credits(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """Copying the editing of an issue takes its kept credits."""
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    _approve(bulk_change, any_country)
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue', 'id': target.id}))
    revision = IssueRevision.objects.get(
      issue=target, changeset__change_type=CTYPES['issue'])
    copy_url = reverse('compare_issues_copy', kwargs={
      'issue_revision_id': revision.id, 'issue_id': source.id})
    assert 'Source Editor' in client.get(copy_url).content.decode()

    response = client.post(copy_url, {'field_to_copy': ['editing'],
                                      'copy_select': 'Copy Selected Values'})

    assert response.status_code == 302
    assert dict(revision.issue_credit_revisions.values_list(
      'creator__name', 'deleted')) == {'Source Editor': False,
                                       'Target Editor': True}


def _credits_of_one_creator(issue, issue_rev, roles, swapped=None,
                            other_roles=None):
    """
    Give the issue and a second one a credit of one creator for each role,
    the second one for each of other_roles when given, in the other order
    of id on the issue at the index swapped.
    """
    other_issue = Issue.objects.create(
      number='2', series=issue.series, sort_code=issue.sort_code + 1,
      editing=issue.editing)
    revisions = [issue_rev, IssueRevision.objects.create(
      changeset=issue_rev.changeset, issue=other_issue,
      series=other_issue.series, number=other_issue.number)]
    name = _creator_name('Ed Itor')
    credits = []
    for index, revision in enumerate(revisions):
        own = other_roles if index and other_roles else roles
        order = reversed(own) if index == swapped else own
        credits += [_add_editing_credit(name, revision, role)
                    for role in order]
    return credits


def _post_bulk_edit(client, removed=None, added=None, rejected=False):
    """
    Post the bulk issue edit as the page renders it, with a comment, with
    Remove Above on the row of the removed description and with the name
    and description added entered in the empty row.  When rejected, the
    removed row is also posted with a name as credited and without "Is
    credited", which the form rejects.
    """
    url = reverse('edit_issues_in_bulk')
    search = dict(SEARCH, series='Series for Issues')
    page = client.get(url, search)
    formset = page.context['credits_formset']
    data = _browser_post(page.context['form'], formset.management_form,
                         *formset)
    data['comments'] = 'Credits of one creator'
    for form in formset:
        # the only option of the credit type select
        data[form.add_prefix('credit_type')] = CREDIT_TYPES['editing']
        if removed and form.initial.get('credit_name') == removed:
            # what the Remove Above link of the credit sets
            data[form.add_prefix('DELETE')] = 'on'
            if rejected:
                # a name as credited needs "Is credited": the form rejects
                # the row, and the page still posts it
                data[form.add_prefix('credited_as')] = 'E. Itor'
                data.pop(form.add_prefix('is_credited'), None)
    if added:
        empty = formset.forms[-1]
        data[empty.add_prefix('creator')] = added[0].id
        data[empty.add_prefix('credit_name')] = added[1]
    return client.post(url + '?' + urlencode(search), data)


def _bulk_credit_revisions():
    """The credit, deletion and description of each bulk credit revision."""
    return Counter(IssueCreditRevision.objects.filter(
      changeset__change_type=CTYPES['issue_bulk']).values_list(
        'issue_credit', 'deleted', 'credit_name'))


@pytest.mark.django_db
@pytest.mark.parametrize('removed, swapped, rejected', [
    pytest.param(None, None, False, id='both-kept'),
    pytest.param('editor', None, False, id='first-row-removed'),
    pytest.param('publisher', None, False, id='second-row-removed'),
    pytest.param(None, 1, False, id='second-issue-other-order'),
    pytest.param(None, 0, False, id='first-issue-other-order'),
    pytest.param('editor', None, True, id='first-row-removed-with-errors'),
])
def test_bulk_edit_keeps_two_credits_of_one_creator_apart(
        client, any_added_issue, any_added_issue_rev, searching_indexer,
        removed, swapped, rejected):
    """Each of two credits of one creator follows its own row of the page."""
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)
    credits = _credits_of_one_creator(any_added_issue, any_added_issue_rev,
                                      ['editor', 'publisher'], swapped)

    response = _post_bulk_edit(client, removed=removed, rejected=rejected)

    assert _bulk_credit_revisions() == Counter(
      (credit.id, credit.credit_name == removed, credit.credit_name)
      for credit in credits)
    assert response.status_code == 302


@pytest.mark.django_db
def test_bulk_edit_adds_a_second_credit_of_one_creator(
        client, any_added_issue, any_added_issue_rev, searching_indexer):
    """A credit entered for a creator credited already is a new credit."""
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)
    credits = _credits_of_one_creator(any_added_issue, any_added_issue_rev,
                                      ['editor'])

    response = _post_bulk_edit(client, added=(credits[0].creator,
                                              'publisher'))

    expected = Counter((credit.id, False, 'editor') for credit in credits)
    expected[(None, False, 'publisher')] = 2
    assert _bulk_credit_revisions() == expected
    assert response.status_code == 302


@pytest.mark.django_db
@pytest.mark.parametrize('roles, other_roles, shown', [
    pytest.param(['editor', 'publisher'], ['editor', 'editor'], False,
                 id='one-credit-twice'),
    pytest.param(['editor', 'editor', 'publisher'],
                 ['editor', 'publisher', 'publisher'], False,
                 id='another-credit-twice'),
    pytest.param(['editor', 'editor'], ['editor', 'editor'], True,
                 id='same-credit-twice-on-both'),
])
def test_bulk_edit_shows_credit_rows_for_the_same_credits_only(
        client, any_added_issue, any_added_issue_rev, searching_indexer,
        roles, other_roles, shown):
    """
    The credit rows need each issue to hold the credits of the first one,
    one to one.
    """
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)
    _credits_of_one_creator(any_added_issue, any_added_issue_rev, roles,
                            other_roles=other_roles)

    page = client.get(reverse('edit_issues_in_bulk'),
                      dict(SEARCH, series='Series for Issues'))

    assert (page.context['credits_formset'] is not None) is shown


def _preview(client, user, revision):
    """The text of the Preview page of an issue revision."""
    client.force_login(user)
    return client.get(reverse('preview_revision', kwargs={
      'model_name': 'issue', 'id': revision.id})).content.decode()


def _change_with_a_removed_credit(user, issue, change_type):
    """A change of an issue that keeps one editing credit and removes one."""
    changeset = Changeset.objects.create(
      indexer=user, state=states.OPEN, change_type=CTYPES[change_type])
    revision = IssueRevision.objects.create(
      changeset=changeset, issue=issue, series=issue.series,
      number=issue.number)
    _add_editing_credit(_creator_name('Kept Editor'), revision)
    _add_editing_credit(_creator_name('Removed Editor'), revision)
    revision.issue_credit_revisions.filter(
      creator__name='Removed Editor').update(deleted=True)
    return revision


@pytest.mark.django_db
@pytest.mark.parametrize('change_type', ['issue_bulk', 'issue'])
def test_preview_shows_the_credit_revisions_of_the_change(
  client, any_added_issue, searching_indexer, change_type):
    """
    A bulk change that writes credit revisions, and a change of one issue,
    show their own credits: the kept one, not the removed one.
    """
    revision = _change_with_a_removed_credit(
      searching_indexer, any_added_issue, change_type)

    page = _preview(client, searching_indexer, revision)

    assert 'Kept Editor' in page
    assert 'Removed Editor' not in page


@pytest.mark.django_db
def test_preview_of_an_added_issue_shows_its_credit_revision(
  client, any_added_issue_rev, searching_indexer):
    """An added issue has no issue yet; its credit revision is shown."""
    name = _creator_name('New Editor')
    IssueCreditRevision.objects.create(
      issue_revision=any_added_issue_rev,
      changeset=any_added_issue_rev.changeset, creator=name,
      credit_type=CreditType.objects.get_or_create(
        id=CREDIT_TYPES['editing'],
        defaults={'name': 'editing', 'sort_code': 6})[0],
      credit_name='editor')

    page = _preview(client, searching_indexer, any_added_issue_rev)

    assert 'New Editor' in page


@pytest.mark.django_db
def test_preview_of_an_added_issue_without_credits(
  client, any_added_issue_rev, searching_indexer):
    """An added issue without credit revisions has a Preview."""
    client.force_login(searching_indexer)

    response = client.get(reverse('preview_revision', kwargs={
      'model_name': 'issue', 'id': any_added_issue_rev.id}))

    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize('change_type', ['issue_bulk', 'issue'])
def test_compare_changes_shows_the_kept_credit_revision(
  any_added_issue, searching_indexer, change_type):
    """The Editing value on Compare Changes has no removed credit."""
    revision = _change_with_a_removed_credit(
      searching_indexer, any_added_issue, change_type)

    value = field_value(revision, 'editing')

    assert 'Kept Editor' in value
    assert 'Removed Editor' not in value


@pytest.mark.django_db
def test_preview_issue_has_the_kept_credits(
  client, any_added_issue, any_added_issue_rev, searching_indexer):
    """The issue of the Preview has the credits that the bulk change kept."""
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    revision = bulk_change.issuerevisions.get(issue=target)
    preview = PreviewIssue(target)
    preview.revision = revision

    assert list(preview.active_credits) == list(target.active_credits)
    assert list(preview.credits) == list(target.active_credits)


def _remove_the_removed_editor(revision):
    """Remove the credit of Removed Editor in a change of an issue."""
    revision.issue_credit_revisions.filter(
      creator__name='Removed Editor').update(deleted=True)


def _kept_credits_after_a_removed_credit(client, any_added_issue,
                                         any_added_issue_rev,
                                         searching_indexer, approver):
    """
    Two issues with an editor each and an approved bulk change of their
    price. The first issue had a second editor, Removed Editor: an approved
    change after the bulk change removed that credit, and the issue keeps
    the row of the credit as deleted.
    """
    _add_editing_credit(_creator_name('Removed Editor'), any_added_issue_rev)
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    _approve_by(bulk_change, approver)
    _approved_change(client, source, approver, _remove_the_removed_editor)
    assert source.credits.get(deleted=True).creator.name == 'Removed Editor'
    return source, target


@pytest.mark.django_db
def test_open_bulk_change_does_not_show_a_removed_credit(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    The Preview and the Editing value of an open bulk change show the
    editor that the issue has, and not the editor that the change before
    the bulk change removed.
    """
    source, target = _kept_credits_after_a_removed_credit(
      client, any_added_issue, any_added_issue_rev, searching_indexer,
      _approver(any_country))
    bulk_change = _bulk_change_of_the_price(client, searching_indexer,
                                            '0.50 USD')
    revision = bulk_change.issuerevisions.get(issue=source)

    page = _preview(client, searching_indexer, revision)
    value = field_value(revision, 'editing')

    assert revision.committed is None
    for shown in (page, value):
        assert 'Source Editor' in shown
        assert 'Removed Editor' not in shown


@pytest.mark.django_db
def test_copy_from_an_issue_of_a_bulk_change_skips_a_deleted_credit(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    A credit that the change before a bulk change removed is not among the
    credits that the approved bulk change kept: the copy does not copy it.
    """
    approver = _approver(any_country)
    source, target = _kept_credits_after_a_removed_credit(
      client, any_added_issue, any_added_issue_rev, searching_indexer,
      approver)
    _approve_by(_bulk_change_of_the_price(client, searching_indexer,
                                          '0.50 USD'), approver)
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue', 'id': target.id}))
    revision = IssueRevision.objects.get(
      issue=target, changeset__change_type=CTYPES['issue'])

    client.post(reverse('compare_issues_copy', kwargs={
      'issue_revision_id': revision.id, 'issue_id': source.id}),
      {'field_to_copy': ['editing'], 'copy_select': 'Copy Selected Values'})

    assert dict(revision.issue_credit_revisions.values_list(
      'creator__name', 'deleted')) == {'Source Editor': False,
                                       'Target Editor': True}


@pytest.mark.django_db
def test_bulk_change_with_credit_revisions_shows_only_them(
  client, any_added_issue, any_added_issue_rev, searching_indexer):
    """
    A bulk change with credit revisions shows for each issue its own
    credit revisions, as Compare Changes did before: an issue of it
    without credit revisions shows no credit of the issue.
    """
    other = Issue.objects.create(
      number='2', series=any_added_issue.series,
      sort_code=any_added_issue.sort_code + 1)
    changeset = Changeset.objects.create(
      indexer=searching_indexer, state=states.OPEN,
      change_type=CTYPES['issue_bulk'])
    with_credits, without_credits = (
      IssueRevision.objects.create(
        changeset=changeset, issue=issue, series=issue.series,
        number=issue.number) for issue in (any_added_issue, other))
    _add_editing_credit(_creator_name('Changed Editor'), with_credits)
    issue_credit = _add_editing_credit(_creator_name('Issue Editor'),
                                       without_credits)
    issue_credit.revisions.all().delete()

    page = _preview(client, searching_indexer, without_credits)

    assert 'Issue Editor' not in page
    assert 'Issue Editor' not in field_value(without_credits, 'editing')
    assert 'Changed Editor' in field_value(with_credits, 'editing')


def _approver(country):
    """An editor of its own who approves the changes of a test."""
    approver = User.objects.create_user('approver')
    Indexer.objects.create(user=approver, country=country)
    return approver


def _approve_by(changeset, approver):
    """Approve a submitted change as the given editor."""
    changeset.assign(approver=approver, notes='')
    changeset.approve(notes='')


def _approved_change(client, issue, approver, edit):
    """
    Reserve a change of an issue as the logged-in indexer, let edit change
    its revision, submit the change and approve it. Return its revision.
    """
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue', 'id': issue.id}))
    revision = IssueRevision.objects.get(issue=issue,
                                         changeset__state=states.OPEN)
    edit(revision)
    revision.changeset.submit(notes='')
    _approve_by(revision.changeset, approver)
    return IssueRevision.objects.get(id=revision.id)


def _add_a_note(revision):
    """Give the issue of a change a note, and nothing else."""
    revision.notes = 'A note'
    revision.save()


def _remove_the_credits(revision):
    """Remove all the credits of the issue in a change."""
    revision.issue_credit_revisions.update(deleted=True)


def _add_a_later_editor(revision):
    """Give the issue of a change a new editing credit."""
    IssueCreditRevision.objects.create(
      issue_revision=revision, changeset=revision.changeset,
      creator=_creator_name('Later Editor'),
      credit_type=CreditType.objects.get(id=CREDIT_TYPES['editing']),
      credit_name='editor')


@pytest.mark.django_db
def test_later_editor_does_not_change_an_old_change_after_a_bulk_change(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    An approved change of an issue without editors follows a bulk change.
    A later change gives the issue an editor. The old change still does
    not change Editing.
    """
    third = Issue.objects.create(
      number='3', series=any_added_issue.series,
      sort_code=any_added_issue.sort_code + 2)
    IssueRevision.objects.create(
      changeset=any_added_issue_rev.changeset, issue=third,
      series=third.series, number=third.number)
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    approver = _approver(any_country)
    _approve_by(bulk_change, approver)
    note = _approved_change(client, third, approver, _add_a_note)
    _approved_change(client, third, approver, _add_a_later_editor)

    note.compare_changes()

    assert third.active_credits.get().creator.name == 'Later Editor'
    assert not note.changed['editing']


@pytest.mark.django_db
def test_change_after_the_removal_of_the_editor_does_not_change_editing(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    A change removes the only editor of an issue. A later change of a note
    does not change Editing.
    """
    _add_editing_credit(_creator_name('Removed Editor'), any_added_issue_rev)
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)
    approver = _approver(any_country)
    _approved_change(client, any_added_issue, approver, _remove_the_credits)
    later = _approved_change(client, any_added_issue, approver, _add_a_note)

    later.compare_changes()

    assert not any_added_issue.active_credits.exists()
    assert not later.changed['editing']


@pytest.mark.django_db
def test_approved_bulk_change_shows_the_credits_that_it_kept(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    A later change removes the editor of an issue. The Preview and the
    Editing value of an approved bulk change before it still show that
    editor, which the bulk change kept.
    """
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    approver = _approver(any_country)
    _approve_by(bulk_change, approver)
    _approved_change(client, target, approver, _remove_the_credits)
    revision = bulk_change.issuerevisions.get(issue=target)

    page = _preview(client, searching_indexer, revision)

    assert not target.active_credits.exists()
    assert 'Target Editor' in page
    assert 'Target Editor' in field_value(revision, 'editing')


@pytest.mark.django_db
def test_second_approved_bulk_change_shows_the_credits_that_it_kept(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    Two approved bulk changes follow each other, then a later change
    removes the editor of an issue. The Preview of the second bulk change
    still shows that editor.
    """
    source, target, first = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    approver = _approver(any_country)
    _approve_by(first, approver)
    second = _bulk_change_of_the_price(client, searching_indexer,
                                       '0.50 USD')
    _approve_by(second, approver)
    _approved_change(client, target, approver, _remove_the_credits)

    page = _preview(client, searching_indexer,
                    second.issuerevisions.get(issue=target))

    assert 'Target Editor' in page


@pytest.mark.django_db
def test_discarded_bulk_change_shows_the_credits_that_it_kept(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    A bulk change is discarded, then a later change removes the editor of
    an issue. The Preview of the discarded bulk change still shows that
    editor.
    """
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    bulk_change.discard(searching_indexer, notes='')
    _approved_change(client, source, _approver(any_country),
                     _remove_the_credits)

    page = _preview(client, searching_indexer,
                    bulk_change.issuerevisions.get(issue=source))

    assert not source.active_credits.exists()
    assert 'Source Editor' in page


@pytest.mark.django_db
def test_bulk_change_after_a_discarded_change_shows_the_kept_credits(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    An indexer removes the editor of an issue in a change and discards the
    change: the issue keeps its editor. The Preview of an approved bulk
    change after the discarded change shows that editor.
    """
    source, target, first = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    approver = _approver(any_country)
    _approve_by(first, approver)
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue', 'id': target.id}))
    discarded = IssueRevision.objects.get(issue=target,
                                          changeset__state=states.OPEN)
    _remove_the_credits(discarded)
    discarded.changeset.discard(searching_indexer, notes='')
    second = _bulk_change_of_the_price(client, searching_indexer,
                                       '0.50 USD')
    _approve_by(second, approver)

    page = _preview(client, searching_indexer,
                    second.issuerevisions.get(issue=target))

    assert discarded.issue_credit_revisions.get().deleted
    assert target.active_credits.get().creator.name == 'Target Editor'
    assert 'Target Editor' in page


@pytest.mark.django_db
def test_bulk_change_after_one_with_credit_revisions_shows_its_credits(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    Two issues have the same editor, and an approved bulk change gives
    them a second editor: it has credit revisions. A change then gives the
    second issue one more editor, and a second bulk change, now without
    credit revisions, is approved. The Preview of the first issue in the
    second bulk change shows the editor that the first bulk change added.
    """
    _allow_reserving(searching_indexer)
    client.force_login(searching_indexer)
    other = _credits_of_one_creator(any_added_issue, any_added_issue_rev,
                                    ['editor'])[1].issue
    # the bulk change page has the Price field for issues with one price
    Issue.objects.filter(id=other.id).update(price=any_added_issue.price)
    approver = _approver(any_country)
    _post_bulk_edit(client, added=(_creator_name('Added Editor'), 'editor'))
    first = searching_indexer.changesets.filter(
      change_type=CTYPES['issue_bulk']).latest('id')
    _approve_by(first, approver)
    _approved_change(client, other, approver, _add_a_later_editor)
    second = _bulk_change_of_the_price(client, searching_indexer,
                                       '0.50 USD')
    _approve_by(second, approver)

    page = _preview(client, searching_indexer,
                    second.issuerevisions.get(issue=any_added_issue))

    assert first.issuecreditrevisions.filter(
      issue_revision__issue=any_added_issue).count() == 2
    assert 'Added Editor' in page


@pytest.mark.django_db
def test_preview_of_a_bulk_change_reads_more_editors_in_the_same_queries(
  client, any_added_issue, any_added_issue_rev, searching_indexer):
    """
    The Preview of an issue of an open bulk change reads the editors of the
    issue in the same number of queries for one editor as for two.
    """
    source, target, bulk_change = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    url = reverse('preview_revision', kwargs={
      'model_name': 'issue',
      'id': bulk_change.issuerevisions.get(issue=target).id})
    client.get(url)
    queries = []
    for editor in ('', 'Second Editor'):
        if editor:
            IssueCredit.objects.create(
              issue=target, creator=_creator_name(editor),
              credit_name='editor', credit_type_id=CREDIT_TYPES['editing'])
        with CaptureQueriesContext(connection) as captured:
            page = client.get(url).content.decode()
        queries.append(len(captured))

    assert 'Target Editor' in page
    assert 'Second Editor' in page
    assert queries[1] == queries[0]


def _statements(client, url):
    """The number of statements of the second request of a page."""
    client.get(url)
    with CaptureQueriesContext(connection) as captured:
        response = client.get(url)
    assert response.status_code == 200
    return len(captured)


@pytest.mark.django_db
def test_bulk_changes_in_a_row_do_not_add_statements(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    Compare Changes of a bulk change, open and approved, and the Preview
    of an issue of the approved one take the same number of statements
    after one earlier bulk change without credit revisions as after four,
    and the Preview still shows the editor that the bulk changes kept.
    """
    source, target, earlier = _kept_credits(
      client, any_added_issue, any_added_issue_rev, searching_indexer)
    approver = _approver(any_country)
    _approve_by(earlier, approver)
    statements = {}
    for bulk_changes_before in (1, 2, 3, 4):
        bulk_change = _bulk_change_of_the_price(
          client, searching_indexer, '1.%d0 USD' % bulk_changes_before)
        compare = reverse('compare', kwargs={'id': bulk_change.id})
        preview = reverse('preview_revision', kwargs={
          'model_name': 'issue',
          'id': bulk_change.issuerevisions.get(issue=target).id})
        while_open = _statements(client, compare)
        _approve_by(bulk_change, approver)
        statements[bulk_changes_before] = {
          'Compare Changes, open': while_open,
          'Compare Changes, approved': _statements(client, compare),
          'Preview, approved': _statements(client, preview)}

    assert 'Target Editor' in client.get(preview).content.decode()
    assert statements[4] == statements[1]
