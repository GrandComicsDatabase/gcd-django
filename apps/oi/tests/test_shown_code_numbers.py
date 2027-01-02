"""
The publisher code numbers in Issue Data, on the Issue page and in the
Preview of a change.

The Preview shows the issue as it is after the change: a code number that
the change removes is not in its Issue Data and not in the name of the
issue. Compare Changes still shows the removal. A change of an issue and
its variant names each of them so in the Preview of the other one. Both
pages read the types of the code numbers together.
"""
import re
from urllib.parse import urlencode

import pytest

from django.contrib.auth.models import Permission
from django.db import connection
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CodeNumberType, Cover, CreditType, Issue,
                             Series)
from apps.gcd.models.story import CREDIT_TYPES
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, IssueRevision,
                            PreviewIssue, PublisherCodeNumberRevision)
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
def other_type(name_type):
    """
    A type whose code number is shown in Issue Data only. It needs the
    type of the name first: on a new test database it would get its id.
    """
    return CodeNumberType.objects.create(name='Other Type')


@pytest.fixture
def collector(any_indexer, any_language):
    """The collection account of the indexer, which the search reads."""
    return Collector.objects.create_collector(
      any_indexer, default_language=any_language,
      grade_system=ConditionGradeScale.objects.create(name='Test scale'))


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


def _reserve_two(client, variant):
    """
    Reserve the variant with its base issue, as the "Edit With Base Issue"
    button of its page does, and return the revisions of both, base first.
    """
    response = client.post(reverse(
      'reserve_two_issues', kwargs={'issue_one_id': variant.id,
                                    'issue_two_id': variant.variant_of_id}))
    assert response.status_code == 302
    revisions = Changeset.objects.get(
      state=states.OPEN, change_type=CTYPES['two_issues']).issuerevisions
    return (revisions.get(issue=variant.variant_of),
            revisions.get(issue=variant))


def _open_bulk_change(client, series):
    """
    Submit the bulk change form for all issues of the series with a
    comment, retract the change, and return it, open again.
    """
    url = '%s?%s' % (reverse('edit_issues_in_bulk'), urlencode({
      'target': 'issue', 'method': 'icontains', 'logic': 'False',
      'series': series.name}))
    page = client.get(url)
    assert page.status_code == 200
    data = QueryDict(mutable=True)
    _add_form_data(data, page.context['form'])
    if page.context.get('credits_formset') is not None:
        _add_formset_data(data, page.context['credits_formset'])
    data['comments'] = 'A bulk change'
    assert client.post(url, data).status_code == 302
    changeset = Changeset.objects.get(change_type=CTYPES['issue_bulk'])
    client.post(reverse('process', kwargs={'id': changeset.id}),
                {'retract': '', 'comments': ''})
    changeset.refresh_from_db()
    assert changeset.state == states.OPEN
    return changeset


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
    """
    Save the edit page of the revision as a browser does, and check that
    the change holds the removals and the added (type, number) pairs.
    """
    kwargs = {'model_name': 'issue', 'id': revision.id}
    data = _browser_post(client, reverse('edit_revision', kwargs=kwargs),
                         removed, added)
    data['save'] = ''
    response = client.post(reverse('process_revision', kwargs=kwargs), data)
    assert response.status_code == 302
    rows = revision.code_number_revisions()
    assert (set(rows.filter(deleted=True).values_list('number', flat=True))
            == set(removed))
    kept = rows.filter(deleted=False).values_list('number_type', 'number')
    assert {(number_type.id, number)
            for number_type, number in added} <= set(kept)


def _add(client, way, issue, added=()):
    """
    Add an issue to the series of the issue, or a variant of the issue,
    with the code numbers of added, and return its revision. The way "both"
    adds a variant and reserves the issue in the same change.
    """
    if way == 'issue':
        url = reverse('add_issue', kwargs={'series_id': issue.series.id})
        values = {'number': '43'}
    else:
        url = reverse('add_variant_issue', kwargs={'issue_id': issue.id})
        values = {'variant_name': 'Some Variant'}
        if way == 'both':
            values['edit_with_base'] = ''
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


def _codes_with(page, issue):
    """
    Return the code number in each name of the issue that the page shows in
    a link to it, as text or as the title of its cover; '' for a name with
    no code number.
    """
    links = re.findall(r'<a href="%s">(.*?)</a>' % issue.get_absolute_url(),
                       page, re.DOTALL)
    names = [name for link in links
             for name in re.findall(r'title="([^"]*)"', link) or [link]
             if issue.display_number in name]
    codes = [re.search(r'\((K-\d+)\)$', name) for name in names]
    return [code.group(1) if code else '' for code in codes]


@pytest.fixture
def two_issues(any_added_issue, any_added_variant, editor, name_type,
               other_type):
    """
    An issue and its variant of the same number, each with a cover, with a
    code number that its name shows, K-111 the issue and K-555 the variant,
    and with one that only Issue Data shows.
    """
    any_added_variant.number = any_added_issue.number
    any_added_variant.save()
    for issue, number in ((any_added_issue, 'K-111'),
                          (any_added_variant, 'K-555')):
        _store(issue, (name_type, number), (other_type, 'K-222'))
        Cover.objects.create(issue=issue)
    return any_added_issue, any_added_variant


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
    in the statement of the code numbers, as with one code number.
    """
    url = any_added_issue.get_absolute_url()
    table = 'gcd_issue_code_number'
    _store(any_added_issue, (name_type, 'K-111'))
    types, numbers = _reads(editor, url, table)
    assert types == 0
    third_type = CodeNumberType.objects.create(name='Third Type')
    _store(any_added_issue, (other_type, 'K-222'), (third_type, 'K-333'))

    assert _reads(editor, url, table) == (0, numbers)


def test_preview_of_a_change_reads_the_types_together(
        editor, any_added_issue, name_type, other_type):
    """
    With three code numbers of three types the Preview of a change reads
    the types in the statement of the code numbers, as with one code
    number, and lists what the change adds.
    """
    _store(any_added_issue, (name_type, 'K-111'))
    revision = _reserve(editor, any_added_issue)
    url = _preview_url(revision)
    table = 'oi_issue_code_number_revision'
    types, numbers = _reads(editor, url, table)
    assert types == 0
    third_type = CodeNumberType.objects.create(name='Third Type')
    _save(editor, revision,
          added=[(other_type, 'K-222'), (third_type, 'K-333')])

    assert _listed(_text(editor, url)) == [('Name Type', 'K-111'),
                                           ('Other Type', 'K-222'),
                                           ('Third Type', 'K-333')]
    assert _reads(editor, url, table) == (0, numbers)


@pytest.mark.parametrize('way', ['issue', 'variant'])
def test_preview_of_an_added_issue_reads_the_types_together(
        editor, any_added_issue, name_type, other_type, way):
    """
    The Preview of an added issue or variant lists its code numbers and
    reads their types in the statement of the code numbers.
    """
    revision = _add(editor, way, any_added_issue,
                    [(name_type, 'K-111'), (other_type, 'K-222')])
    url = _preview_url(revision)

    assert _listed(_text(editor, url)) == [('Name Type', 'K-111'),
                                           ('Other Type', 'K-222')]
    types, _ = _reads(editor, url, 'oi_issue_code_number_revision')
    assert types == 0


@pytest.mark.parametrize('from_base, from_variant, base_code, variant_code', [
    (['K-111'], ['K-555'], '', ''),
    (['K-111'], [], '', 'K-555'),
    ([], ['K-555'], 'K-111', ''),
    ([], [], 'K-111', 'K-555'),
])
def test_preview_names_the_other_issue_as_after_the_change(
        editor, two_issues, from_base, from_variant, base_code,
        variant_code):
    """
    In a change of an issue and its variant, the Preview of each one names
    the other, in the text and on its cover, without the code number that
    the change removes and with the one that stays.
    """
    base, variant = two_issues
    base_revision, variant_revision = _reserve_two(editor, variant)
    _save(editor, base_revision, removed=from_base)
    _save(editor, variant_revision, removed=from_variant)

    of_base = _text(editor, _preview_url(base_revision))
    of_variant = _text(editor, _preview_url(variant_revision))

    assert _codes_with(of_variant, base) == [base_code] * 2
    assert _codes_with(of_base, variant) == [variant_code] * 2


def test_preview_names_the_other_issue_with_an_added_code_number(
        editor, two_issues, name_type):
    """
    A code number that the change adds in place of the removed one is in
    the name of the issue in the Preview of its variant.
    """
    base, variant = two_issues
    base_revision, variant_revision = _reserve_two(editor, variant)
    _save(editor, base_revision, removed=['K-111'],
          added=[(name_type, 'K-999')])

    page = _text(editor, _preview_url(variant_revision))

    assert _codes_with(page, base) == ['K-999'] * 2


def test_preview_reads_the_names_of_the_change_together(
        editor, two_issues, other_type):
    """
    One more variant, or more code numbers in the change, add no statement
    on the code numbers of the change and on its issues to the Preview.
    """
    base, variant = two_issues
    base_revision, variant_revision = _reserve_two(editor, variant)
    url = _preview_url(base_revision)
    tables = ('oi_issue_code_number_revision', 'oi_issue_revision')
    before = [_reads(editor, url, table)[1] for table in tables]
    _save(editor, variant_revision,
          added=[(other_type, 'K-333'), (other_type, 'K-444')])
    Issue.objects.create(
      number=base.number, variant_of=base, variant_name='Other Variant',
      series=base.series, sort_code=base.sort_code + 1000)

    page = _text(editor, url)
    assert 'Other Variant' in page
    assert _codes_with(page, variant) == ['K-555'] * 2
    assert [_reads(editor, url, table)[1] for table in tables] == before


@pytest.mark.parametrize('changed', ['base', 'variant'])
def test_preview_names_an_issue_out_of_the_change_as_stored(
        editor, two_issues, changed):
    """
    When only one of the two is in the change, its Preview names the other
    one with the code number that is stored.
    """
    base, variant = two_issues
    issue, number, other, stays = {
        'base': (base, 'K-111', variant, 'K-555'),
        'variant': (variant, 'K-555', base, 'K-111')}[changed]
    revision = _reserve(editor, issue)
    _save(editor, revision, removed=[number])

    page = _text(editor, _preview_url(revision))

    assert _codes_with(page, other) == [stays] * 2
    assert number not in page


@pytest.mark.parametrize('row_type', ['name_type', 'other_type'])
@pytest.mark.parametrize('changed', ['base', 'variant'])
def test_preview_in_a_bulk_change_names_the_other_issue_as_stored(
        editor, collector, two_issues, request, changed, row_type):
    """
    A bulk change does not change code numbers: when an open one holds a
    code number of an issue, from the time when the edit page offered it,
    the Preview of the other issue still names the first one with the code
    number that is stored.
    """
    base, variant = two_issues
    issue, other, stored = {'base': (base, variant, 'K-111'),
                            'variant': (variant, base, 'K-555')}[changed]
    changeset = _open_bulk_change(editor, base.series)
    revisions = changeset.issuerevisions
    PublisherCodeNumberRevision(
      number='K-999', number_type=request.getfixturevalue(row_type)
    ).save_added_revision(changeset=changeset,
                          issue_revision=revisions.get(issue=issue))

    page = _text(editor, _preview_url(revisions.get(issue=other)))

    assert _codes_with(page, issue) == [stored] * 2


@pytest.mark.parametrize('way, code', [('variant', 'K-111'), ('both', '')])
def test_preview_of_a_new_variant_names_its_issue(
        editor, any_added_issue, name_type, way, code):
    """
    The Preview of a new variant names its issue with the stored code
    number, and without it when the change edits both and removes it.
    """
    _store(any_added_issue, (name_type, 'K-111'))
    variant = _add(editor, way, any_added_issue)
    if way == 'both':
        _save(editor, variant.changeset.issuerevisions.get(
          issue=any_added_issue), removed=['K-111'])

    page = _text(editor, _preview_url(variant))

    assert _codes_with(page, any_added_issue) == [code]


def test_issue_page_reads_the_code_numbers_of_the_list_once(
        editor, any_added_issue, other_type):
    """
    A code number in Issue Data adds no statement on the code numbers to
    the Issue page: the page does not count them before it reads them.
    """
    url = any_added_issue.get_absolute_url()
    table = 'gcd_issue_code_number'
    without = _reads(editor, url, table)[1]
    _store(any_added_issue, (other_type, 'K-222'))

    assert _listed(_text(editor, url)) == [('Other Type', 'K-222')]
    assert _reads(editor, url, table)[1] == without


@pytest.mark.parametrize('count', [2, 12])
def test_active_code_numbers_hold_their_types(
        editor, any_added_issue, count):
    """
    One statement reads the code numbers of an issue in the order in which
    they were added, each with its type; and one those of its Preview.
    """
    rows = [('Type %d' % row, 'K-%d' % row) for row in range(count)]
    # the types in the other order: the order is not the one of the types
    types = {name: CodeNumberType.objects.create(name=name)
             for name, _ in reversed(rows)}
    _store(any_added_issue, *[(types[name], number)
                              for name, number in rows])
    preview = PreviewIssue.init(_reserve(editor, any_added_issue))
    for issue in (Issue.objects.get(id=any_added_issue.id), preview):
        with CaptureQueriesContext(connection) as queries:
            shown = [(code_number.number_type.name, code_number.number)
                     for code_number in issue.active_code_numbers()]
        assert shown == rows
        assert len(queries) == 1
