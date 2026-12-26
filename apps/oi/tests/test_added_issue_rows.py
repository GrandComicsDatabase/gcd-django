"""
The publisher code numbers and the external links that an editor adds to an
issue in a bulk change or while issues are added.

The approval of the change writes each row to its own issue, a discard marks
the row as discarded, and Compare Changes shows it under the name of its
issue.
"""
import re
from urllib.parse import urlencode

import pytest

from django.contrib.auth.models import Permission, User
from django.db import connection
from django.http import QueryDict
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CodeNumberType, CreditType, ExternalSite, Issue,
                             Series)
from apps.gcd.models.story import CREDIT_TYPES
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, ExternalLinkRevision,
                            IssueRevision, PublisherCodeNumberRevision)
from apps.oi.views import _add_form_data, _add_formset_data

CODE = 'K-901'
LINK = 'https://example.com/added'
FORMSETS = ['credits_formset', 'code_number_formset',
            'external_link_formset']

pytestmark = pytest.mark.django_db


@pytest.fixture
def issue(any_added_issue):
    """The first issue, #42, of a series with publisher code numbers."""
    Series.objects.filter(id=any_added_issue.series.id).update(
      has_publisher_code_number=True)
    return any_added_issue


@pytest.fixture
def indexer(client, any_indexer, any_language, issue):
    """
    A client logged in as an indexer who can reserve changes, with the type
    of a code number and the site of a link to choose on the pages.
    """
    CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': CREDIT_TYPES['editing']})
    CodeNumberType.objects.create(name='Some Type')
    ExternalSite.objects.create(site='Example', matching='example.com')
    Collector.objects.create_collector(
      any_indexer, default_language=any_language,
      grade_system=ConditionGradeScale.objects.create(name='Test scale'))
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return client


@pytest.fixture
def approver(any_country):
    """A client logged in as an editor who can approve changes."""
    user = User.objects.create_user('approver')
    Indexer.objects.create(user=user, country=any_country)
    user.user_permissions.add(*Permission.objects.filter(
      codename__in=['can_reserve', 'can_approve'],
      content_type__app_label='indexer'))
    client = Client()
    client.force_login(user)
    return client


def _more_issues(issue, *numbers):
    """Add issues with the numbers after the issue, in its change."""
    for number in numbers:
        revision = IssueRevision(
          changeset=issue.revisions.first().changeset, number=number,
          series=issue.series, after=issue)
        revision.save()
        revision.commit_to_display()
        issue = revision.issue


def _send(client, url, post_to=None, code=None, link=None, **values):
    """
    Post the form of the page at the address as a browser does, with the
    values, and with the code number and the link typed in new rows.
    """
    page = client.get(url)
    assert page.status_code == 200
    data = QueryDict(mutable=True)
    _add_form_data(data, page.context['form'])
    for name in FORMSETS:
        if page.context.get(name) is not None:
            _add_formset_data(data, page.context[name])
    if code:
        row = page.context['code_number_formset'].forms[-1]
        data[row.add_prefix('number')] = code
        data[row.add_prefix('number_type')] = CodeNumberType.objects.get().id
    if link:
        row = page.context['external_link_formset'].forms[-1]
        data[row.add_prefix('link')] = link
        data[row.add_prefix('site')] = ExternalSite.objects.get().id
    for key, value in values.items():
        data[key] = value
    return client.post(post_to or url, data)


def _edit(client, changeset, issue_number, **values):
    """
    Save "Edit Issue Fields" of the issue with that number in the open
    change, with the values and the rows that _send takes.
    """
    kwargs = {'model_name': 'issue',
              'id': changeset.issuerevisions.get(number=issue_number).id}
    response = _send(client, reverse('edit_revision', kwargs=kwargs),
                     reverse('process_revision', kwargs=kwargs),
                     save='', **values)
    assert response.status_code == 302


def _press(client, changeset, button, comments=''):
    """Press the button on the page of the change."""
    response = client.post(
      reverse('process', kwargs={'id': changeset.id}),
      {button: '', 'comments': comments})
    changeset.refresh_from_db()
    return response


def _open_bulk_change(client, issue):
    """
    Submit the bulk change form for all issues of the series without a
    change or a comment. This is refused and leaves the change open.
    """
    _send(client, '%s?%s' % (reverse('edit_issues_in_bulk'), urlencode({
      'target': 'issue', 'method': 'icontains', 'logic': 'False',
      'series': issue.series.name})))
    return Changeset.objects.get(state=states.OPEN,
                                 change_type=CTYPES['issue_bulk'])


def _change(client, way, issue):
    """
    Submit a change with an added code number and link on one issue, and
    return it: on the second issue of a bulk change, on the one issue that
    is added, or on the second of two that are added together. The checks
    refuse the two at first, for a page count that is uncertain and empty,
    which leaves their change open.
    """
    if way == 'bulk':
        _more_issues(issue, '43')
        changeset = _open_bulk_change(client, issue)
        _edit(client, changeset, '43', code=CODE, link=LINK)
        _press(client, changeset, 'submit', 'Added rows')
    elif way == 'one issue':
        _send(client, reverse('add_issue',
                              kwargs={'series_id': issue.series.id}),
              number='50', code=CODE, link=LINK)
        changeset = Changeset.objects.get(state=states.PENDING)
    else:
        _send(client, reverse('add_multiple_issues',
                              kwargs={'series_id': issue.series.id,
                                      'method': 'number'}),
              number_of_issues=2, first_number=50,
              page_count_uncertain='on')
        changeset = Changeset.objects.get(state=states.OPEN)
        _edit(client, changeset, '50', page_count=36)
        _edit(client, changeset, '51', page_count=36, code=CODE,
              link=LINK)
        _press(client, changeset, 'submit')
    assert changeset.state == states.PENDING
    return changeset


def _approve(approver, changeset):
    """Approve the submitted change as an editor does."""
    _press(approver, changeset, 'assign')
    _press(approver, changeset, 'approve')
    assert changeset.state == states.APPROVED


def _stored(issue_number):
    """Return the stored code numbers and links of the issue."""
    issue = Issue.objects.get(number=issue_number)
    return (list(issue.active_code_numbers().values_list('number',
                                                         flat=True)),
            list(issue.external_link.values_list('link', flat=True)))


def _rows(changeset):
    """Return the code number and link revisions of the change."""
    return [revision for model in (PublisherCodeNumberRevision,
                                   ExternalLinkRevision)
            for revision in model.objects.filter(changeset=changeset)]


def _shown_rows(client, changeset):
    """
    Return the code numbers and links that Compare Changes shows, by the
    number of the issue in the heading above them.
    """
    response = client.get(reverse('compare', kwargs={'id': changeset.id}))
    assert response.status_code == 200
    parts = re.split(r'<h3>(.*?)</h3>', response.content.decode(),
                     flags=re.DOTALL)
    shown = {}
    for heading, below in zip(parts[1::2], parts[2::2]):
        number = re.search(r'#(\w+)', heading)
        rows = re.findall(r'K-\d+|https://example.com/\w+', below)
        if number and rows:
            shown[number.group(1)] = rows
    return shown


WAYS = {'bulk': ('43', '42'), 'one issue': ('50', None),
        'two issues': ('51', '50')}


@pytest.mark.parametrize('way', WAYS)
def test_approval_writes_the_added_rows(indexer, approver, issue, way):
    """
    The code number and the link are stored once with the issue that they
    were added to, and not with the other issue of the change.
    """
    changeset = _change(indexer, way, issue)

    _approve(approver, changeset)

    number, other = WAYS[way]
    assert _stored(number) == ([CODE], [LINK])
    if other:
        assert _stored(other) == ([], [])
    rows = _rows(changeset)
    assert [row.committed for row in rows] == [True, True]
    assert (rows[0].source.number, rows[1].source.link) == (CODE, LINK)


def test_approval_of_a_bulk_change_of_one_issue_writes_the_rows(
        indexer, approver, issue):
    """A bulk change of one issue stores the added code number and link."""
    changeset = _open_bulk_change(indexer, issue)
    assert changeset.issuerevisions.count() == 1
    _edit(indexer, changeset, '42', code=CODE, link=LINK)
    _press(indexer, changeset, 'submit', 'Added rows')

    _approve(approver, changeset)

    assert _stored('42') == ([CODE], [LINK])


def test_bulk_change_keeps_the_stored_rows(indexer, approver, issue):
    """
    The rows that a bulk change adds come beside the stored code number and
    link of the issue, and a later bulk change without rows keeps them all.
    """
    _more_issues(issue, '43')
    for code, link in (('K-100', 'https://example.com/first'),
                       (CODE, LINK), (None, None)):
        changeset = _open_bulk_change(indexer, issue)
        _edit(indexer, changeset, '43', code=code, link=link)
        _press(indexer, changeset, 'submit', 'Some comment')
        _approve(approver, changeset)

    assert _stored('43') == (['K-100', CODE],
                             ['https://example.com/first', LINK])


@pytest.mark.parametrize('way', WAYS)
def test_discard_marks_the_added_rows(indexer, issue, way):
    """The rows of a discarded change are marked and not stored."""
    changeset = _change(indexer, way, issue)

    indexer.post(reverse('confirm_discard', kwargs={'id': changeset.id,
                                                    'has_comment': 0}),
                 {'discard': ''})

    changeset.refresh_from_db()
    assert changeset.state == states.DISCARDED
    assert [(row.committed, row.source) for row in _rows(changeset)] == [
      (False, None), (False, None)]


def test_added_row_is_a_change_of_a_bulk_change(indexer, issue):
    """
    A bulk change of two issues with only an added code number is accepted
    without a comment.
    """
    _more_issues(issue, '43')
    changeset = _open_bulk_change(indexer, issue)
    _edit(indexer, changeset, '43', code=CODE)

    _press(indexer, changeset, 'submit')

    assert changeset.state == states.PENDING


@pytest.mark.parametrize('way', WAYS)
def test_compare_changes_shows_the_added_rows(indexer, approver, issue, way):
    """
    Compare Changes shows the code number and the link once, under the name
    of their issue, before and after the approval.
    """
    changeset = _change(indexer, way, issue)
    expected = {WAYS[way][0]: [CODE, LINK]}

    assert _shown_rows(approver, changeset) == expected
    _approve(approver, changeset)
    assert _shown_rows(approver, changeset) == expected


def test_compare_changes_reads_the_added_rows_together(indexer, issue):
    """
    Compare Changes of a bulk change of three issues runs as many
    statements with rows on all of them as with rows on one.
    """
    _more_issues(issue, '43', '44')
    changeset = _open_bulk_change(indexer, issue)
    url = reverse('compare', kwargs={'id': changeset.id})
    counts = []
    for numbers in (['42'], ['43', '44']):
        for number in numbers:
            _edit(indexer, changeset, number, code=CODE, link=LINK)
        # what the first request of the process reads once
        assert indexer.get(url).status_code == 200
        with CaptureQueriesContext(connection) as queries:
            assert indexer.get(url).status_code == 200
        counts.append(len(queries))

    assert _shown_rows(indexer, changeset) == {
      number: [CODE, LINK] for number in ('42', '43', '44')}
    assert counts[0] == counts[1]
