"""API v1 answers an "also known as" record with the data of its issue.

Source: #1179: "The record holds only the second series, the number
printed for it and its place in that series. Its other fields stay empty:
cover, sequences and issue data are shown from the indexed issue." The
field relation_type, as in API v2, tells a record from a variant: both
have variant_of.
"""

import pytest
from django.urls import reverse

from apps.api.tests.test_also_known_as_overview import (
    VARIANT, _record, series)
from apps.gcd.models import Issue

# the fixture of the shared file, which pytest finds by its name
__all__ = ['series']

# the fields that say which row of the catalog the answer is about
OWN_FIELDS = {'api_url', 'series_name', 'descriptor', 'number', 'volume',
              'series', 'variant_of', 'relation_type'}


def _issue(client, issue):
    """Return the answer of API v1 for one issue."""
    response = client.get(reverse('issue-detail', kwargs={'pk': issue.id}),
                          {'format': 'json'})
    assert response.status_code == 200
    return response.json()


def _found(client, name, number):
    """Return the rows of the search by series name and issue number."""
    response = client.get('/api/series/name/%s/issue/%s/' % (name, number),
                          {'format': 'json'})
    assert response.status_code == 200
    return response.json()['results']


@pytest.mark.django_db
def test_a_record_has_the_data_of_its_issue(client, series):
    """The record keeps its address, series and number; every other field
    is the one of the issue it names."""
    record, cover = _record(series, 3)
    Issue.objects.filter(id=record.variant_of_id).update(
        price='5.00 EUR', page_count=100)

    row = _issue(client, record)
    base = _issue(client, record.variant_of)

    assert (row['publication_date'], row['price']) == (
        'gennaio 1966', '5.00 EUR')
    assert '/issue/%d/' % record.id in row['api_url']
    assert (row['series_name'], row['number'], row['descriptor']) == (
        str(series[1]), '33', '33')
    assert row['series'] != base['series']
    assert (row['variant_of'], row.get('relation_type')) == (
        base['api_url'], 'also known as')
    assert row['story_set'][0]['title'] == 'Story 3'
    assert row['cover'].endswith('/w400/%d.jpg' % cover.id)
    assert set(row) == set(base)
    assert {name for name in base if row[name] != base[name]} <= OWN_FIELDS


@pytest.mark.django_db
def test_the_search_finds_the_record_with_its_data(client, series):
    """The search by name and number lists the record with the date and
    the price of its issue."""
    record, _ = _record(series, 3)
    Issue.objects.filter(id=record.variant_of_id).update(price='5.00 EUR')

    [row] = _found(client, 'Second Series', '33')

    assert (row['descriptor'], row['publication_date'], row['price'],
            row.get('relation_type')) == (
        '33', 'gennaio 1966', '5.00 EUR', 'also known as')


@pytest.mark.django_db
def test_a_variant_and_an_issue_keep_their_own_values(client, series):
    """A variant shows its own fields, empty ones too, and is a
    "variant"; an issue has no relation."""
    variant, _ = _record(series, 3, relation_type=VARIANT)

    row = _issue(client, variant)
    base = _issue(client, variant.variant_of)

    assert (row['variant_of'], row.get('relation_type')) == (
        base['api_url'], 'variant')
    assert (row['publication_date'], row['story_set'], row['cover']) == (
        '', [], '')
    assert (base['variant_of'], base.get('relation_type')) == (None, None)
    assert base['publication_date'] == 'gennaio 1966'


@pytest.mark.django_db
def test_a_record_of_an_issue_without_a_cover_has_none(client, series):
    """The cover is empty for the issue and for its record."""
    record, cover = _record(series, 3)
    cover.delete()

    assert _issue(client, record)['cover'] == ''
    assert _issue(client, record.variant_of)['cover'] == ''
    assert _issue(client, record)['on_sale_date'] == '1965-12-28'
