"""The volume of an "also known as" record in a series with volumes.

Source: the decision P8 of round 2 on #1179
(gcd-pr-testi/cover-indicia/pr-aka/decisione-giro2.md): the record form
adds `volume` and `display_volume_with_number` when the second series
has volumes, for add and edit; empty by default, never computed or
copied. Wiki Issue_Numbers: "use the volume number in addition to the
issue number field and check the 'show volume with number' box to get
numbers in the format 'v1#1'"; #1179: the record holds "the number
printed for it" in the second series.

This file holds only the volume decision, so it can be dropped alone.
"""

from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from apps.gcd.models import Issue, Publisher
from apps.gcd.tests.test_also_known_as_pages import _read
from apps.oi.tests.test_also_known_as_editing import (
    _approve, _data, _open_add_form, _published, _record_form, _reserve,
    _series)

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
        super().__init__()
        self.forms = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.forms.append((attrs.get('action') or '', set()))
        elif self.forms and tag in ('input', 'select', 'textarea') and \
                attrs.get('name') and attrs.get('type') != 'submit':
            self.forms[-1][1].add(attrs['name'])


def _fields(response, form):
    """Return the field names of `form` on the page of `response`,
    unticked boxes included: P8 leaves the flag empty by default."""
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
