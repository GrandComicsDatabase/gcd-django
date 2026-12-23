"""Adding an "also known as" record through the editing pages.

Sources: issue #1179 ("Editing: on the indexed issue, 'Add Also Known As
Issue In Series With ID', next to 'Move To Series With ID'. The form
asks for 'Add this issue after' (an issue of that series) and the
number; the change goes through the editing queue like any issue
change." and "One 'also known as' record per issue: the two pairs of
ballot 179.") and ballot 179 ("The concept of also-known-as is [...]
limited to the case of two pairs of series names and issue numbers").

The indexer reserves the indexed issue, uses the button of its edit page
and posts the forms as the pages render them; the change is approved in
the queue. The record is then a row of gcd_issue in the second series,
linked to the indexed issue by variant_of, with relation_type 2.
"""

from html.parser import HTMLParser
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision

# The value of relation_type, from #1179: "2 also known as".
ALSO_KNOWN_AS = 2
ADD_BUTTON = 'Add Also Known As Issue In Series With ID'
MOVE_BUTTON = 'Move To Series With ID'


def _series(publisher, language, name, year, issue_count):
    """Return a new comics series of `publisher`."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=year, publisher=publisher,
        country=publisher.country, language=language,
        is_comics_publication=True, has_gallery=False,
        publication_dates=str(year), issue_count=issue_count)


def _published(indexer, series, **fields):
    """Return a new issue of `series`, added through an approved change.

    A reservation copies the issue into a revision and needs the approved
    revision that added it.
    """
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN, change_type=CTYPES['issue_add'])
    revision = IssueRevision.objects.create(changeset=changeset,
                                            series=series, **fields)
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return Issue.objects.get(id=revision.issue.id)


@pytest.fixture
def catalog(any_indexer, any_country, any_language):
    """An indexed issue, a second series to name it in and a third.

    Test Series #1 has data of its own and is added through an approved
    change, so it can be reserved. Second Series holds 12, 13 and 35
    with no gap in their sort codes, so the record placed after 13 needs
    a place made for it.
    """
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 3)
    third = _series(publisher, any_language, 'Third Series', 2001, 1)
    base = _published(
        any_indexer, base_series, number='1', title='Base Title',
        publication_date='May 2026', key_date='2026-05-00',
        price='5.00 EUR', page_count=100, indicia_frequency='monthly',
        notes='Notes of the indexed issue')
    numbers = {}
    for sort_code, number in enumerate(('12', '13', '35'), start=12):
        numbers[number] = Issue.objects.create(
            series=second, number=number, sort_code=sort_code)
    Issue.objects.create(series=third, number='7', sort_code=1)
    return SimpleNamespace(base_series=base_series, second=second,
                           third=third, base=base, numbers=numbers)


@pytest.fixture
def indexer(client, any_indexer):
    """Log in an indexer who may reserve and approve its own changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


class _Forms(HTMLParser):
    """Collect the forms of a page with the values a browser sends."""

    def __init__(self):
        """Start with no forms and no open menu or text area."""
        super().__init__(convert_charrefs=True)
        self.forms = []
        self._select = None
        self._textarea = None

    def handle_starttag(self, tag, attrs):
        """Keep a form and the fields, buttons and menus a browser sends."""
        attrs = dict(attrs)
        if tag == 'form':
            self.forms.append({
                'action': attrs.get('action') or '',
                'method': (attrs.get('method') or 'get').lower(),
                'fields': [], 'submits': [], 'selects': {}})
            return
        if not self.forms:
            return
        form = self.forms[-1]
        kind = (attrs.get('type') or '').lower()
        name = attrs.get('name')
        if tag == 'input':
            if kind == 'submit':
                form['submits'].append((name, attrs.get('value') or ''))
            elif kind in ('checkbox', 'radio'):
                if 'checked' in attrs and name:
                    form['fields'].append((name, attrs.get('value', 'on')))
            elif kind not in ('button', 'reset', 'image', 'file') and name:
                form['fields'].append((name, attrs.get('value') or ''))
        elif tag == 'button' and kind in ('', 'submit'):
            form['submits'].append((name, attrs.get('value') or ''))
        elif tag == 'select' and name:
            self._select = {'name': name, 'options': [], 'chosen': [],
                            'multiple': 'multiple' in attrs}
            form['selects'][name] = self._select
        elif tag == 'option' and self._select is not None:
            value = attrs.get('value', '')
            self._select['options'].append(value)
            if 'selected' in attrs:
                self._select['chosen'].append(value)
        elif tag == 'textarea' and name:
            self._textarea = (name, [])

    def handle_data(self, data):
        """Add the text to the open text area."""
        if self._textarea is not None:
            self._textarea[1].append(data)

    def handle_endtag(self, tag):
        """Close a menu with its chosen value, or keep a text area value."""
        if tag == 'select' and self._select is not None:
            chosen = self._select['chosen']
            if not chosen and not self._select['multiple'] \
               and self._select['options']:
                chosen.append(self._select['options'][0])
            self._select = None
        elif tag == 'textarea' and self._textarea is not None:
            name, text = self._textarea
            self.forms[-1]['fields'].append((name, ''.join(text)))
            self._textarea = None


def _forms(response):
    """Return the forms of a 200 response."""
    assert response.status_code == 200
    parser = _Forms()
    parser.feed(response.content.decode(response.charset))
    return parser.forms


def _data(form, submit=None, **values):
    """Return the data a browser sends for `form`, with `values` typed."""
    data = {}
    for name, value in form['fields']:
        data.setdefault(name, []).append(value)
    for name, select in form['selects'].items():
        data[name] = list(select['chosen'])
    for name, value in values.items():
        data[name] = [str(value)]
    if submit and submit[0]:
        data[submit[0]] = [submit[1]]
    return data


def _edit_page(client, changeset):
    """Return the response of the edit page of a changeset."""
    return client.get(reverse('edit', kwargs={'id': changeset.id}))


def _button_form(response):
    """Return the form of the Add Also Known As button, or None."""
    for form in _forms(response):
        if any(value == ADD_BUTTON for _, value in form['submits']):
            return form
    return None


def _reserve(client, issue):
    """Reserve `issue` as the logged in indexer; return the changeset."""
    response = client.post(reverse(
        'reserve_revision', kwargs={'model_name': 'issue', 'id': issue.id}))
    assert response.status_code == 302
    return Changeset.objects.get(state=states.OPEN,
                                 change_type=CTYPES['issue'],
                                 issuerevisions__issue=issue)


def _open_add_form(client, changeset, series):
    """Click the button on the edit page with the id of `series`.

    Return the response of the click.
    """
    form = _button_form(_edit_page(client, changeset))
    assert form is not None, 'no %r button on the edit page' % ADD_BUTTON
    assert form['method'] == 'get'
    button = next(s for s in form['submits'] if s[1] == ADD_BUTTON)
    return client.get(form['action'],
                      _data(form, submit=button, series_id=series.id))


def _record_form(response):
    """Return the form that asks for the place and the number."""
    for form in _forms(response):
        if 'after' in form['selects'] and \
           any(name == 'number' for name, _ in form['fields']):
            return form
    return None


def _post_record(client, form, after, number):
    """Post the record form as rendered, with `after` and `number`."""
    assert form['method'] == 'post'
    assert str(after.id) in form['selects']['after']['options']
    submit = next(s for s in form['submits']
                  if not (s[0] or '').startswith('cancel'))
    return client.post(form['action'],
                       _data(form, submit=submit, after=after.id,
                             number=number))


def _approve(changeset, approver):
    """Submit the changeset and approve it, as an editor in the queue."""
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=User.objects.get(id=approver.id), notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')


def _numbers(series):
    """Return the numbers of the issues of `series` in their order."""
    return list(series.active_issues().order_by('sort_code')
                      .values_list('number', flat=True))


@pytest.mark.django_db
def test_edit_page_has_the_button_next_to_move(client, indexer, catalog):
    """The edit page of the indexed issue offers the new button.

    #1179: "'Add Also Known As Issue In Series With ID', next to 'Move
    To Series With ID'"; the button has the same form as Move (a series
    id text field).
    """
    changeset = _reserve(client, catalog.base)
    response = _edit_page(client, changeset)

    form = _button_form(response)
    assert form is not None
    assert any(name == 'series_id' for name, _ in form['fields'])
    page = response.content.decode(response.charset)
    assert MOVE_BUTTON in page


@pytest.mark.django_db
def test_added_record_is_approved_in_its_place(client, indexer, catalog):
    """The record goes through the queue and lands after the chosen issue.

    #1179: "The form asks for 'Add this issue after' (an issue of that
    series) and the number; the change goes through the editing queue";
    "The record holds only the second series, the number printed for it
    and its place in that series. Its other fields stay empty". The
    plan: after approval the record must sit after the chosen issue
    (today an "after" of another series is discarded).
    """
    second, thirteen = catalog.second, catalog.numbers['13']
    changeset = _reserve(client, catalog.base)

    response = _open_add_form(client, changeset, second)
    form = _record_form(response)
    assert form is not None, 'no form with "after" and "number"'
    response = _post_record(client, form, thirteen, '34')

    assert response.status_code == 302
    assert urlsplit(response['Location']).path == reverse(
        'edit', kwargs={'id': changeset.id})
    revision = IssueRevision.objects.get(changeset=changeset,
                                         relation_type=ALSO_KNOWN_AS)
    assert (revision.series, revision.variant_of, revision.number,
            revision.after) == (second, catalog.base, '34', thirteen)
    # nothing is shown before an editor approves it
    assert not Issue.objects.filter(series=second, number='34').exists()
    compare = client.get(reverse('compare', kwargs={'id': changeset.id}))
    assert compare.status_code == 200
    assert 'Second Series' in compare.content.decode(compare.charset)

    _approve(changeset, indexer)

    record = Issue.objects.get(series=second, number='34')
    assert record.relation_type == ALSO_KNOWN_AS
    assert record.variant_of == catalog.base
    assert _numbers(second) == ['12', '13', '34', '35']
    assert Series.objects.get(id=second.id).issue_count == 4
    assert Series.objects.get(id=catalog.base_series.id).issue_count == 1
    base = Issue.objects.get(id=catalog.base.id)
    assert (base.series, base.number) == (catalog.base_series, '1')
    # the other fields of the record stay empty: they are read from the
    # indexed issue
    assert (record.title, record.publication_date, record.key_date,
            record.price, record.page_count, record.indicia_frequency,
            record.notes, record.variant_name) == (
        '', '', '', '', None, '', '', '')
    assert record.indicia_publisher is None
    assert not record.brand_emblem.exists()


@pytest.mark.django_db
def test_record_form_offers_the_places_of_the_second_series(client,
                                                            indexer,
                                                            catalog):
    """The place menu of the record form lists the issues of the chosen
    series and the first place, no issue of another series.

    #1179: "The form asks for 'Add this issue after' (an issue of that
    series)". Test Series #1 named in Second Series: 12, 13 and 35;
    not Test Series #1 itself, not Third Series #7.
    """
    changeset = _reserve(client, catalog.base)

    form = _record_form(_open_add_form(client, changeset, catalog.second))

    assert form is not None, 'no form with "after" and "number"'
    assert set(form['selects']['after']['options']) == {''} | {
        str(issue.id) for issue in catalog.numbers.values()}


@pytest.mark.django_db
def test_second_record_in_the_same_change_is_refused(client, indexer,
                                                     catalog):
    """An issue gets one "also known as" record, not two.

    #1179: "One 'also known as' record per issue: the two pairs of
    ballot 179"; ballot 179: "limited to the case of two pairs of series
    names and issue numbers".
    """
    changeset = _reserve(client, catalog.base)
    form = _record_form(_open_add_form(client, changeset, catalog.second))
    assert form is not None, 'no form with "after" and "number"'
    assert _post_record(client, form, catalog.numbers['13'],
                        '34').status_code == 302

    _try_another_record(client, changeset, catalog.third)

    revisions = IssueRevision.objects.filter(
        changeset=changeset, relation_type=ALSO_KNOWN_AS, deleted=False)
    assert [r.series for r in revisions] == [catalog.second]


def _try_another_record(client, changeset, series):
    """Try to add a record in `series` by every way the pages offer."""
    form = _button_form(_edit_page(client, changeset))
    if form is None:
        return
    button = next(s for s in form['submits'] if s[1] == ADD_BUTTON)
    response = client.get(form['action'],
                          _data(form, submit=button, series_id=series.id))
    if response.status_code != 200:
        return
    record_form = _record_form(response)
    if record_form is None:
        return
    issue = series.active_issues().first()
    _post_record(client, record_form, issue, '8')


@pytest.mark.django_db
def test_issue_with_a_record_gets_no_second_one(client, indexer, catalog):
    """An issue already known in a second series gets no third name.

    #1179: "One 'also known as' record per issue". The same pages offer
    the form for an issue with no record, so the refusal comes from the
    record that exists, not from a missing button.
    """
    other = _published(indexer, catalog.base_series, number='2')
    other_changeset = _reserve(client, other)
    assert _record_form(_open_add_form(client, other_changeset,
                                       catalog.third)) is not None
    Issue.objects.create(series=catalog.second, number='34', sort_code=20,
                         variant_of=catalog.base,
                         relation_type=ALSO_KNOWN_AS)
    changeset = _reserve(client, catalog.base)

    _try_another_record(client, changeset, catalog.third)

    assert not IssueRevision.objects.filter(
        changeset=changeset, relation_type=ALSO_KNOWN_AS,
        deleted=False).exists()
    assert _numbers(catalog.third) == ['7']
