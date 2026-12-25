"""The volume of an "also known as" record in a series with volumes.

Sources: #1179: the record holds "the number printed for it" in the
second series. Wiki Issue_Numbers: "use the volume number in addition
to the issue number field and check the 'show volume with number'
box to get numbers in the format 'v1#1'". So in a series with volumes
the record form adds `volume` and `display_volume_with_number`, for
add and edit; both are empty by default, never computed or copied.
"""

from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from apps.gcd.models import Issue, Publisher
from apps.gcd.tests.test_also_known_as_pages import _read
from apps.oi import states
from apps.oi.models import Changeset, CTYPES
from apps.oi.tests.test_also_known_as_editing import (
    _approve, _data, _open_add_form, _published, _record_form, _reserve,
    _series)
from apps.oi.tests.test_also_known_as_record_editing import (
    _field_names, _form_to, _reserve_url, _revision_form)

ALSO_KNOWN_AS = 2
SECOND_NAME = 'Second Series (Test Publisher, 1995 series)'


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
    """Test Series #1; Second Series, with volumes, holds v2#50 and
    v2#51; Third Series has no volumes."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 2)
    second.has_volume = True
    second.save()
    third = _series(publisher, any_language, 'Third Series', 2001, 1)
    base = _published(any_indexer, base_series, number='1')
    volume_issues = [Issue.objects.create(
        series=second, number=number, sort_code=sort_code, volume='2',
        display_volume_with_number=True)
        for sort_code, number in ((50, '50'), (51, '51'))]
    Issue.objects.create(series=third, number='7', sort_code=1)
    for series in (second, third):
        series.set_first_last_issues()
    return SimpleNamespace(base_series=base_series, second=second,
                           third=third, base=base,
                           fifty_one=volume_issues[1])


class _Names(HTMLParser):
    """Collect the field names of each form, ticked or not."""

    def __init__(self):
        """Start with no forms."""
        super().__init__()
        self.forms = []

    def handle_starttag(self, tag, attrs):
        """Keep a form and the names of its fields."""
        attrs = dict(attrs)
        if tag == 'form':
            self.forms.append((attrs.get('action') or '', set()))
        elif self.forms and tag in ('input', 'select', 'textarea') and \
                attrs.get('name') and attrs.get('type') != 'submit':
            self.forms[-1][1].add(attrs['name'])


def _fields(response, form):
    """Return the field names of `form` on the page of `response`,
    unticked boxes included: the flag is empty by default."""
    page = _Names()
    page.feed(response.content.decode(response.charset))
    return next(names for action, names in page.forms
                if action == form['action'])


@pytest.mark.django_db
def test_record_in_a_series_with_volumes_carries_its_volume(
        client, indexer, catalog):
    """A record added as v2#52 after v2#51 reads "v2#52" in the
    series grid, in the issue menu and on the base's third line."""
    changeset = _reserve(client, catalog.base)
    page = _open_add_form(client, changeset, catalog.second)
    form = _record_form(page)
    assert form is not None, 'no form with "after" and "number"'
    assert {'volume', 'display_volume_with_number'} <= _fields(page, form)
    submit = next(s for s in form['submits']
                  if not (s[0] or '').startswith('cancel'))
    response = client.post(form['action'], _data(
        form, submit=submit, after=catalog.fifty_one.id, number='52',
        volume='2', display_volume_with_number='on'))
    assert response.status_code == 302
    _approve(changeset, indexer)

    record = Issue.objects.get(series=catalog.second, number='52')
    assert (record.volume, record.display_volume_with_number,
            record.relation_type) == ('2', True, ALSO_KNOWN_AS)
    series_page = _read(client.get(catalog.second.get_absolute_url()))
    assert 'v2#50 v2#51 v2#52' in series_page.text
    base_page = _read(client.get(catalog.base.get_absolute_url()))
    assert 'Also known as %s #v2#52' % SECOND_NAME in base_page.text
    labels = [label for select in base_page.selects
              for value, _, label in select['options']
              if value == str(record.id)]
    assert labels == ['v2#52']


@pytest.mark.django_db
def test_record_in_a_series_without_volumes_asks_no_volume(
        client, indexer, catalog):
    """The record form of a series without volumes has no volume
    fields."""
    changeset = _reserve(client, catalog.base)

    page = _open_add_form(client, changeset, catalog.third)
    form = _record_form(page)

    assert form is not None, 'no form with "after" and "number"'
    assert not {'volume', 'display_volume_with_number'} & _fields(page,
                                                                  form)


@pytest.mark.django_db
def test_approved_record_in_a_series_with_volumes_edits_its_volume(
        client, indexer, catalog):
    """Edit of an approved record v2#52 asks its number and its volume,
    not its place; its volume changed to 3 reads "v3#52" once approved.

    Wiki Issue_Numbers: "use the volume number in addition to the issue
    number field"; the record form adds the volume fields "for add and
    edit" (this file's sources); #1179: the record holds "the number
    printed for it".
    """
    changeset = _reserve(client, catalog.base)
    form = _record_form(_open_add_form(client, changeset, catalog.second))
    assert form is not None, 'no form with "after" and "number"'
    submit = next(s for s in form['submits']
                  if not (s[0] or '').startswith('cancel'))
    assert client.post(form['action'], _data(
        form, submit=submit, after=catalog.fifty_one.id, number='52',
        volume='2', display_volume_with_number='on')).status_code == 302
    _approve(changeset, indexer)
    record = Issue.objects.get(series=catalog.second, number='52')
    edit = _form_to(client.get(catalog.base.get_absolute_url()),
                    _reserve_url(record))
    assert edit is not None, 'no Edit for the record'
    assert client.post(edit['action'], _data(edit)).status_code == 302
    changeset = Changeset.objects.get(state=states.OPEN,
                                      change_type=CTYPES['issue'],
                                      issuerevisions__issue=record)
    revision = changeset.issuerevisions.get()

    form = _revision_form(client, changeset, revision)

    assert _field_names(form) == {
        'number', 'volume', 'display_volume_with_number'}
    assert client.post(form['action'], _data(
        form, submit=('save_return', ''), volume='3')).status_code == 302
    _approve(changeset, indexer)
    assert Issue.objects.get(id=record.id).volume == '3'
    series_page = _read(client.get(catalog.second.get_absolute_url()))
    assert 'v2#50 v2#51 v3#52' in series_page.text
