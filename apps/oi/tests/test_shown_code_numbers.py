"""
The publisher code numbers in Issue Data, on the Issue page and in the
Preview of a change.

The Preview shows the issue as it is after the change: a code number that
the change removes is not in its Issue Data and not in the name of the
issue. Compare Changes still shows the removal. Both pages read the types
of the code numbers together.
"""
import re

import pytest

from django.contrib.auth.models import Permission
from django.db import connection
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import CodeNumberType, CreditType, Series
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset,
                            IssueRevision, PublisherCodeNumberRevision)
from apps.oi.views import _add_form_data, _add_formset_data

FORMSETS = ['credits_formset', 'code_number_formset',
            'external_link_formset']
# the type whose code number is shown in the name of an issue
NAME_TYPE = 1

pytestmark = pytest.mark.django_db


@pytest.fixture
def editor(client, any_indexer, any_added_issue):
    """
    A client logged in as an indexer who can reserve changes, for an issue
    of a series with publisher code numbers.
    """
    CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': CREDIT_TYPES['editing']})
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    Series.objects.filter(id=any_added_issue.series.id).update(
      has_publisher_code_number=True)
    client.force_login(any_indexer)
    return client


@pytest.fixture
def name_type():
    """The type whose code number is shown in the name of an issue."""
    return CodeNumberType.objects.update_or_create(
      id=NAME_TYPE, defaults={'name': 'Name Type'})[0]


@pytest.fixture
def other_type():
    """A type whose code number is shown in Issue Data only."""
    return CodeNumberType.objects.create(name='Other Type')


def _store(issue, *code_numbers):
    """
    Store the (type, number) pairs with the issue, each with its approved
    revision, as the change that added them leaves them.
    """
    added = issue.revisions.get()
    for number_type, number in code_numbers:
        revision = PublisherCodeNumberRevision(number_type=number_type,
                                               number=number)
        revision.save_added_revision(changeset=added.changeset,
                                     issue_revision=added)
        revision.commit_to_display()


def _reserve(client, issue):
    """Reserve the issue on its page and return the revision to edit."""
    response = client.post(reverse(
      'reserve_revision', kwargs={'model_name': 'issue', 'id': issue.id}))
    assert response.status_code == 302
    return Changeset.objects.get(
      state=states.OPEN, change_type=CTYPES['issue']).issuerevisions.get()


def _browser_post(client, url, removed=(), added=()):
    """
    Return what a browser posts for the page at the address, with the
    removal box ticked on the rows of the code numbers named in removed,
    and the (type, number) pairs of added typed in new rows.
    """
    page = client.get(url)
    assert page.status_code == 200
    data = QueryDict(mutable=True)
    _add_form_data(data, page.context['form'])
    for name in FORMSETS:
        if page.context.get(name) is not None:
            _add_formset_data(data, page.context[name])
    formset = page.context['code_number_formset']
    rows = {form.instance.number: form.prefix
            for form in formset.initial_forms}
    for number in removed:
        data['%s-DELETE' % rows[number]] = 'on'
    first = formset.initial_form_count()
    for row, (number_type, number) in enumerate(added, first):
        data['%s-%d-number_type' % (formset.prefix, row)] = number_type.id
        data['%s-%d-number' % (formset.prefix, row)] = number
    if added:
        data['%s-TOTAL_FORMS' % formset.prefix] = first + len(added)
    return data


def _save(client, revision, removed=(), added=()):
    """Save the edit page of the revision as a browser does."""
    kwargs = {'model_name': 'issue', 'id': revision.id}
    data = _browser_post(client, reverse('edit_revision', kwargs=kwargs),
                         removed, added)
    data['save'] = ''
    response = client.post(reverse('process_revision', kwargs=kwargs), data)
    assert response.status_code == 302


def _add(client, way, issue, added):
    """
    Add an issue to the series of the issue, or a variant of the issue,
    with the code numbers of added, and return its revision.
    """
    if way == 'issue':
        url = reverse('add_issue', kwargs={'series_id': issue.series.id})
        values = {'number': '43'}
    else:
        url = reverse('add_variant_issue', kwargs={'issue_id': issue.id})
        values = {'variant_name': 'Some Variant'}
    data = _browser_post(client, url, added=added)
    for key, value in values.items():
        data[key] = value
    client.post(url, data)
    return IssueRevision.objects.get(issue=None)


def _preview_url(revision):
    """Return the address of the Preview of the revision."""
    return reverse('preview_revision',
                   kwargs={'model_name': 'issue', 'id': revision.id})


def _text(client, url):
    """Return the text of the page at the address."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _reads(client, url, table):
    """
    Return how many statements the page at the address runs on the code
    number types, and how many on the table of the code numbers.
    """
    with CaptureQueriesContext(connection) as queries:
        assert client.get(url).status_code == 200
    return tuple(sum('FROM `%s`' % name in query['sql'] for query in queries)
                 for name in ('gcd_code_number_type', table))


def _listed(page):
    """Return the code numbers in Issue Data, as (type, number) pairs."""
    return re.findall(r'<li><span class="font-bold">(\w+ Type):</span> '
                      r'([^<]*)</li>', page)


def _name(page):
    """Return the name of the issue in the title of the page."""
    title = re.search(r'<title>(.*?)</title>', page, re.DOTALL).group(1)
    return ' '.join(title.split())


@pytest.fixture(params=['any_added_issue', 'any_added_variant'])
def shown_issue(request, editor):
    """An issue, then a variant, whose Issue page is opened."""
    return request.getfixturevalue(request.param)


def test_removed_code_number_is_not_in_the_preview(
        editor, any_added_issue, name_type, other_type):
    """
    The Preview lists the code number that stays and not the removed one,
    neither in Issue Data nor in the name of the issue; Compare Changes
    names both.
    """
    _store(any_added_issue, (name_type, 'K-111'), (other_type, 'K-222'))
    revision = _reserve(editor, any_added_issue)
    before = _text(editor, _preview_url(revision))
    assert _listed(before) == [('Name Type', 'K-111'),
                               ('Other Type', 'K-222')]
    assert _name(before).endswith('(K-111)')

    _save(editor, revision, removed=['K-111'])

    after = _text(editor, _preview_url(revision))
    assert _listed(after) == [('Other Type', 'K-222')]
    assert 'K-111' not in after
    compare = editor.get(reverse(
      'compare', kwargs={'id': revision.changeset_id}))
    assert compare.status_code == 200
    assert 'K-111' in compare.content.decode()
    assert 'K-222' in compare.content.decode()


def test_issue_page_lists_the_code_numbers(
        editor, shown_issue, name_type, other_type):
    """
    The Issue page lists each code number of the issue with its type, two
    of one type too, and not a deleted one; with none it lists none.
    """
    url = shown_issue.get_absolute_url()
    assert _listed(_text(editor, url)) == []
    _store(shown_issue, (other_type, 'K-222'), (name_type, 'K-111'),
           (other_type, 'K-333'), (name_type, 'K-444'))
    shown_issue.code_number.get(number='K-444').delete()

    page = _text(editor, url)

    assert _listed(page) == [('Other Type', 'K-222'),
                             ('Name Type', 'K-111'),
                             ('Other Type', 'K-333')]
    assert 'K-444' not in page


def test_issue_page_reads_the_types_together(
        editor, any_added_issue, name_type, other_type):
    """
    With three code numbers of three types the Issue page reads the types
    in one statement, as with one code number.
    """
    url = any_added_issue.get_absolute_url()
    table = 'gcd_issue_code_number'
    _store(any_added_issue, (name_type, 'K-111'))
    types, numbers = _reads(editor, url, table)
    assert types == 1
    third_type = CodeNumberType.objects.create(name='Third Type')
    _store(any_added_issue, (other_type, 'K-222'), (third_type, 'K-333'))

    assert _reads(editor, url, table) == (1, numbers)


def test_preview_of_a_change_reads_the_types_together(
        editor, any_added_issue, name_type, other_type):
    """
    With three code numbers of three types the Preview of a change reads
    the types in one statement, as with one code number, and lists what
    the change adds.
    """
    _store(any_added_issue, (name_type, 'K-111'))
    revision = _reserve(editor, any_added_issue)
    url = _preview_url(revision)
    table = 'oi_issue_code_number_revision'
    types, numbers = _reads(editor, url, table)
    assert types == 1
    third_type = CodeNumberType.objects.create(name='Third Type')
    _save(editor, revision,
          added=[(other_type, 'K-222'), (third_type, 'K-333')])

    assert _listed(_text(editor, url)) == [('Name Type', 'K-111'),
                                           ('Other Type', 'K-222'),
                                           ('Third Type', 'K-333')]
    assert _reads(editor, url, table) == (1, numbers)


@pytest.mark.parametrize('way', ['issue', 'variant'])
def test_preview_of_an_added_issue_reads_the_types_together(
        editor, any_added_issue, name_type, other_type, way):
    """
    The Preview of an added issue or variant lists its code numbers and
    reads their types in one statement.
    """
    revision = _add(editor, way, any_added_issue,
                    [(name_type, 'K-111'), (other_type, 'K-222')])
    url = _preview_url(revision)

    assert _listed(_text(editor, url)) == [('Name Type', 'K-111'),
                                           ('Other Type', 'K-222')]
    types, _ = _reads(editor, url, 'oi_issue_code_number_revision')
    assert types == 1
