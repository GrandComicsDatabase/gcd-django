"""Adding "also known as" records in both directions between two series.

Sources: issue #1179 ("Editing: [...] The form asks for 'Add this issue
after' (an issue of that series) and the number; the change goes through
the editing queue like any issue change."), ballot 179 ("These can be in
either the indicia or the cover") and the user's word of 2026-12-07: an
issue may be indexed under the indicia name, as US indexers do, or
under the commercial name, as some Italian series are; "Potrebbe essere
un ottimo modo per verificare anche il veceversa che deve funzionare".

X is indexed in First Series and gets its record in Second Series; Y is
indexed in Second Series and gets its record in First Series. Both
changes go through the pages and the queue; then each series counts and
orders its own issues and the record it holds.
"""

from types import SimpleNamespace

import pytest

from apps.gcd.models import Issue, Publisher, Series
from apps.oi.tests.test_also_known_as_editing import (
    _approve, _numbers, _open_add_form, _post_record, _published,
    _record_form, _reserve, _series)

ALSO_KNOWN_AS = 2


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
def pair(any_indexer, any_country, any_language):
    """First Series: X (#1, indexed) and 3. Second Series: 10, Y (#11,
    indexed) and 13. X and Y are added through approved changes, so they
    can be reserved."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    first = _series(publisher, any_language, 'First Series', 2000, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 0)
    x = _published(any_indexer, first, number='1')
    y = _published(any_indexer, second, number='11')
    Issue.objects.filter(id=y.id).update(sort_code=11)
    three = Issue.objects.create(series=first, number='3', sort_code=3)
    Issue.objects.create(series=second, number='10', sort_code=10)
    thirteen = Issue.objects.create(series=second, number='13',
                                    sort_code=13)
    Series.objects.filter(id=first.id).update(issue_count=2)
    Series.objects.filter(id=second.id).update(issue_count=3)
    return SimpleNamespace(first=first, second=second, x=x, y=y,
                           three=three, thirteen=thirteen)


def _add_record(client, indexer, base, series, after, number):
    """Add and approve, through the pages, the record of `base`."""
    changeset = _reserve(client, base)
    form = _record_form(_open_add_form(client, changeset, series))
    assert form is not None, 'no form with "after" and "number"'
    assert _post_record(client, form, after, number).status_code == 302
    _approve(changeset, indexer)
    return Issue.objects.get(series=series, number=number)


@pytest.mark.django_db
def test_records_in_both_directions_are_approved_in_place(
        client, indexer, pair):
    """Each series gets the record of the other's issue at its place
    and counts it once.

    #1179: "Add this issue after" and the number; "In the second series
    the record sits at its place: issue menu, [...] issue count".
    """
    record_x = _add_record(client, indexer, pair.x, pair.second, pair.y,
                           '12')
    record_y = _add_record(client, indexer, pair.y, pair.first, pair.x, '2')

    assert (record_x.variant_of, record_x.relation_type) == (
        pair.x, ALSO_KNOWN_AS)
    assert (record_y.variant_of, record_y.relation_type) == (
        pair.y, ALSO_KNOWN_AS)
    assert _numbers(pair.first) == ['1', '2', '3']
    assert _numbers(pair.second) == ['10', '11', '12', '13']
    assert Series.objects.get(id=pair.first.id).issue_count == 3
    assert Series.objects.get(id=pair.second.id).issue_count == 4
    # the indexed issues stay in their own series
    assert Issue.objects.get(id=pair.x.id).series == pair.first
    assert Issue.objects.get(id=pair.y.id).series == pair.second
