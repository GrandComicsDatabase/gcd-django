"""
The publisher code numbers and the external links that an editor adds to an
issue while one issue is added.

The approval of the change writes each row to the issue, a discard marks the
row as discarded, and Compare Changes shows it under the name of the issue.
Issues that are added or changed together, and a variant that is added with
the upload of its cover, take no such rows, and their edit pages do not offer
them.
"""
import io
import re
from urllib.parse import urlencode

import pytest
from PIL import Image

from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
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
from apps.oi.forms import (ExternalLinkRevisionFormSet,
                           PublisherCodeNumberFormSet)
from apps.oi.models import (Changeset, ExternalLinkRevision,
                            PublisherCodeNumberRevision)
from apps.oi.views import _add_form_data, _add_formset_data

CODE = 'K-901'
LINK = 'https://example.com/added'
FORMSETS = ['credits_formset', 'code_number_formset',
            'external_link_formset']

CODE_ROWS = PublisherCodeNumberFormSet.get_default_prefix()
LINK_ROWS = ExternalLinkRevisionFormSet.get_default_prefix()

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


def _offered_rows(client, changeset, issue_number):
    """
    Return which of the rows for code numbers and for links "Edit Issue
    Fields" of the issue with that number offers.
    """
    page = client.get(reverse('edit_revision', kwargs={
      'model_name': 'issue',
      'id': changeset.issuerevisions.get(number=issue_number).id}))
    html = page.content.decode()
    assert 'name="page_count"' in html
    return [rows for rows in (CODE_ROWS, LINK_ROWS) if rows in html]


def _typed_rows():
    """Return the data of a request that adds a code number and a link."""
    return {'%s-TOTAL_FORMS' % CODE_ROWS: '1',
            '%s-INITIAL_FORMS' % CODE_ROWS: '0',
            '%s-0-number' % CODE_ROWS: CODE,
            '%s-0-number_type' % CODE_ROWS: CodeNumberType.objects.get().id,
            '%s-TOTAL_FORMS' % LINK_ROWS: '1',
            '%s-INITIAL_FORMS' % LINK_ROWS: '0',
            '%s-0-link' % LINK_ROWS: LINK,
            '%s-0-site' % LINK_ROWS: ExternalSite.objects.get().id}


def _press(client, changeset, button):
    """Press the button on the page of the change."""
    response = client.post(
      reverse('process', kwargs={'id': changeset.id}),
      {button: '', 'comments': ''})
    changeset.refresh_from_db()
    return response


def _open_add(client, issue, count):
    """
    Return the open change that adds as many issues, from #50 on. The
    checks refuse the issues at first, for a page count that is uncertain
    and empty, which leaves their change open.
    """
    _send(client, reverse('add_multiple_issues',
                          kwargs={'series_id': issue.series.id,
                                  'method': 'number'}),
          number_of_issues=count, first_number=50, page_count_uncertain='on')
    return Changeset.objects.get(state=states.OPEN)


def _open_bulk_change(client, issue):
    """
    Return the open bulk change of the issues of the series. Its form is
    sent with no change and no comment, which leaves the change open.
    """
    url = '%s?%s' % (reverse('edit_issues_in_bulk'), urlencode({
      'target': 'issue', 'method': 'icontains', 'logic': 'False',
      'series': issue.series.name}))
    _send(client, url)
    return Changeset.objects.get(state=states.OPEN)


def _store_rows(changeset, issue_number, code=None, link=None):
    """
    Store a code number and a link on an added issue, as the changes hold
    them that were edited while the edit page still offered them for issues
    that are added together.
    """
    revision = changeset.issuerevisions.get(number=issue_number)
    if code:
        PublisherCodeNumberRevision(
          number=code, number_type=CodeNumberType.objects.get()
        ).save_added_revision(changeset=changeset, issue_revision=revision)
    if link:
        ExternalLinkRevision(
          link=link, site=ExternalSite.objects.get()
        ).save_added_revision(
          changeset=changeset, object_id=revision.id,
          content_type=ContentType.objects.get_for_model(revision))


def _reserve(client, issue):
    """Press "Edit" on the page of the issue and return its revision."""
    client.post(reverse('reserve_revision', kwargs={'model_name': 'issue',
                                                    'id': issue.id}))
    return issue.revisions.get(changeset__state=states.OPEN)


def _change(client, way, issue):
    """
    Submit an add of one issue, #50, with a code number and a link, and
    return it. They are typed in the form of "Add single", or in "Edit Issue
    Fields" of an "Add multiple" of one issue that stayed open.
    """
    if way == 'single':
        _send(client, reverse('add_issue',
                              kwargs={'series_id': issue.series.id}),
              number='50', code=CODE, link=LINK)
        changeset = Changeset.objects.get(state=states.PENDING)
    else:
        changeset = _open_add(client, issue, 1)
        _edit(client, changeset, '50', page_count=36, code=CODE, link=LINK)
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


WAYS = ['single', 'multiple']


@pytest.mark.parametrize('way', WAYS)
def test_approval_writes_the_added_rows(indexer, approver, issue, way):
    """The code number and the link are stored once with the issue."""
    changeset = _change(indexer, way, issue)

    _approve(approver, changeset)

    assert _stored('50') == ([CODE], [LINK])
    rows = _rows(changeset)
    assert [row.committed for row in rows] == [True, True]
    assert (rows[0].source.number, rows[1].source.link) == (CODE, LINK)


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


@pytest.mark.parametrize('way', WAYS)
def test_compare_changes_shows_the_added_rows(indexer, approver, issue, way):
    """
    Compare Changes shows the code number and the link once, under the name
    of their issue, before and after the approval.
    """
    changeset = _change(indexer, way, issue)
    expected = {'50': [CODE, LINK]}

    assert _shown_rows(approver, changeset) == expected
    _approve(approver, changeset)
    assert _shown_rows(approver, changeset) == expected


@pytest.mark.parametrize('open_change, numbers', [
  (lambda client, issue: _open_add(client, issue, 2), ['50', '51']),
  (_open_bulk_change, ['42'])], ids=['add of two issues', 'bulk change'])
def test_issues_changed_together_take_no_rows(indexer, approver, issue,
                                              open_change, numbers):
    """
    "Edit Issue Fields" of an add of several issues and of a bulk change,
    here of one issue, offers no code numbers and no links, as the form
    that made the change, and stores none that are posted nevertheless. The
    other fields are saved and approved.
    """
    changeset = open_change(indexer, issue)
    for number in numbers:
        assert _offered_rows(indexer, changeset, number) == []
        _edit(indexer, changeset, number, page_count=36, **_typed_rows())
    _press(indexer, changeset, 'submit')
    _approve(approver, changeset)

    assert _rows(changeset) == []
    for number in numbers:
        assert Issue.objects.get(number=number).page_count == 36
        assert _stored(number) == ([], [])


def test_upload_of_a_variant_cover_takes_no_rows(indexer, issue, tmp_path,
                                                 settings):
    """
    "Edit Issue Fields" of the variant that the upload of a cover adds
    offers no code numbers and no links, and stores none that are posted
    nevertheless. The other fields are saved.
    """
    settings.MEDIA_ROOT = '%s/' % tmp_path
    (tmp_path / 'img' / 'gcd' / 'new_covers').mkdir(parents=True)
    scan = io.BytesIO()
    Image.new('RGB', (600, 900), 'white').save(scan, 'JPEG')
    indexer.post(
      reverse('upload_variant', kwargs={'issue_id': issue.id}),
      {'scan': SimpleUploadedFile('variant.jpg', scan.getvalue()),
       'source': 'scanned myself', 'variant_name': 'Newsstand',
       'comments': ''})
    changeset = Changeset.objects.get(state=states.PENDING)
    _press(indexer, changeset, 'retract')
    assert changeset.state == states.OPEN

    assert _offered_rows(indexer, changeset, issue.number) == []
    _edit(indexer, changeset, issue.number, page_count=36, **_typed_rows())

    assert changeset.issuerevisions.get().page_count == 36
    assert _rows(changeset) == []


@pytest.mark.parametrize('has_codes, offered', [
  (True, [CODE_ROWS, LINK_ROWS]), (False, [LINK_ROWS])])
def test_an_add_of_one_issue_offers_the_rows_of_its_series(
        indexer, issue, has_codes, offered):
    """
    "Edit Issue Fields" of an add of one issue offers links, and code
    numbers only in a series that has them.
    """
    Series.objects.filter(id=issue.series.id).update(
      has_publisher_code_number=has_codes)

    assert _offered_rows(indexer, _open_add(indexer, issue, 1),
                         '50') == offered


def test_compare_changes_names_only_the_issues_with_rows(indexer, issue):
    """
    Compare Changes of an add of three issues shows the code number of the
    one, the link of another, and no heading for the issue without rows.
    The table above them has the preview link of all three.
    """
    changeset = _open_add(indexer, issue, 3)
    _store_rows(changeset, '50', code=CODE)
    _store_rows(changeset, '51', link=LINK)

    assert _shown_rows(indexer, changeset) == {'50': [CODE], '51': [LINK]}
    page = indexer.get(reverse('compare', kwargs={'id': changeset.id}))
    assert re.findall(r'<h3>[^<]*#([0-9]+)</h3>',
                      page.content.decode()) == ['50', '51']
    assert re.findall(r'/issue/revision/([0-9]+)/preview/',
                      page.content.decode()) == [
      str(revision.id) for revision in changeset.ordered_issue_revisions()]


def test_compare_changes_reads_the_added_rows_together(indexer, issue):
    """
    Compare Changes of an add of three issues runs as many statements with
    rows on all of them as with rows on one.
    """
    changeset = _open_add(indexer, issue, 3)
    url = reverse('compare', kwargs={'id': changeset.id})
    counts = []
    for numbers in (['50'], ['51', '52']):
        for number in numbers:
            _store_rows(changeset, number, code=CODE, link=LINK)
        # what the first request of the process reads once
        assert indexer.get(url).status_code == 200
        with CaptureQueriesContext(connection) as queries:
            assert indexer.get(url).status_code == 200
        counts.append(len(queries))

    assert _shown_rows(indexer, changeset) == {
      number: [CODE, LINK] for number in ('50', '51', '52')}
    assert counts[0] == counts[1]


def test_compare_changes_of_an_edited_issue_shows_the_added_rows(
        indexer, issue):
    """
    Compare Changes of a stored issue shows the code number and the link
    that its change adds, once each, as Compare Changes of an add does.
    """
    changeset = _reserve(indexer, issue).changeset
    _edit(indexer, changeset, issue.number, code=CODE, link=LINK)

    page = indexer.get(reverse('compare', kwargs={'id': changeset.id}))

    assert re.findall(r'K-[0-9]+|https://example.com/[a-z]+',
                      page.content.decode()) == [CODE, LINK]


def _statements(client, changeset):
    """Return how many statements Compare Changes of the change runs."""
    url = reverse('compare', kwargs={'id': changeset.id})
    # what the first request of the process reads once
    assert client.get(url).status_code == 200
    with CaptureQueriesContext(connection) as queries:
        assert client.get(url).status_code == 200
    return len(queries)


def test_compare_changes_of_2_and_12_issues_runs_the_same_statements(
        indexer, approver, issue, any_indexer):
    """
    Compare Changes of an add of 12 issues, each with a code number and a
    link, runs as many statements as that of an add of 2: before the
    approval, after it, and when a later change edits each issue again.
    """
    changes = []
    for count in (2, 12):
        changeset = _open_add(indexer, issue, count)
        for number in range(50, 50 + count):
            _edit(indexer, changeset, str(number), page_count=36)
            _store_rows(changeset, str(number), code=CODE, link=LINK)
        _press(indexer, changeset, 'submit')
        assert changeset.state == states.PENDING
        changes.append(changeset)
    few, many = changes
    assert _statements(indexer, few) == _statements(indexer, many)

    for changeset in changes:
        _approve(approver, changeset)
    assert _statements(indexer, few) == _statements(indexer, many)

    any_indexer.indexer.max_reservations = 20
    any_indexer.indexer.save()
    for changeset in changes:
        for added in changeset.issuerevisions.all():
            assert _reserve(indexer, added.issue).previous_revision == added
    assert _statements(indexer, few) == _statements(indexer, many)
