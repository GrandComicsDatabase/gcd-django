"""The bulk issue edit and its entry from the advanced search."""
from urllib.parse import urlencode

import pytest

from django.contrib.auth.models import Permission, User
from django.forms import ModelMultipleChoiceField
from django.urls import reverse

from apps.gcd.models import CreditType, Issue
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.issue import IssueCredit
from apps.gcd.models.story import CREDIT_TYPES
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi.models import CTYPES, IssueCreditRevision, IssueRevision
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


def _add_editing_credit(name, issue_revision):
    """Give the issue of a revision an editing credit with a description."""
    credit = IssueCredit.objects.create(
      issue=issue_revision.issue, creator=name,
      credit_name='associate editor',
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


@pytest.mark.django_db
def test_copy_from_an_issue_of_a_bulk_change_takes_its_credits(
  client, any_added_issue, any_added_issue_rev, searching_indexer,
  any_country):
    """
    A bulk change of issues with different credits has no credit
    revisions, and the issues keep their credits. Copying the editing of
    one of them to another issue takes those credits.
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
    url = reverse('edit_issues_in_bulk')
    search = dict(SEARCH, series='Series for Issues')
    page = client.get(url, search)
    assert page.context['credits_formset'] is None
    client.post(url + '?' + urlencode(search),
                dict(_browser_post(page.context['form']), price='0.25 USD'))
    bulk_change = searching_indexer.changesets.get(
      change_type=CTYPES['issue_bulk'])
    assert not bulk_change.issuecreditrevisions.exists()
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
