# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""An "also known as" record in the v2 API.

#1179: "These records are not variant issues" and "cover, sequences and
issue data are shown from the indexed issue"; #197 asks for "a new
'relation_type' field", which tells the two kinds of ``variant_of``.
"""

import pytest

from apps.gcd.models import Cover, Issue, Series

VARIANT = 1
ALSO_KNOWN_AS = 2


@pytest.fixture
def records(issue, series):
    """Return the indexed issue, its variant, and its record 34."""
    second = Series.objects.create(
        name='Second Series',
        sort_name='Second Series',
        year_began=1965,
        publication_dates='1965',
        country=series.country,
        language=series.language,
        publisher=series.publisher,
    )
    variant = Issue.objects.create(
        series=series,
        number='1',
        sort_code=2,
        variant_of=issue,
        variant_name='Cover B',
        relation_type=VARIANT,
    )
    record = Issue.objects.create(
        series=second,
        number='34',
        sort_code=1,
        variant_of=issue,
        variant_cover_status=3,
        relation_type=ALSO_KNOWN_AS,
    )
    return issue, variant, record


def _rows(api_client, **query):
    """Return the issues that the list endpoint gives, by id."""
    response = api_client.get(
        '/api/v2/issues/', dict(query, format='json')
    )
    assert response.status_code == 200
    return {row['id']: row for row in response.json()['results']}


def test_variant_filter_leaves_out_the_record(api_client, records):
    """``variant_of=true`` lists the variants only; the record is one of
    the other issues."""
    issue, variant, record = records

    assert set(_rows(api_client, variant_of='true')) == {variant.id}
    assert set(_rows(api_client, variant_of='false')) == {
        issue.id,
        record.id,
    }


def test_record_has_the_cover_of_its_issue(api_client, records):
    """The cover of a record is the one of the indexed issue; a variant
    with a different cover of its own still has none."""
    issue, variant, record = records
    cover = Cover.objects.create(issue=issue)

    rows = _rows(api_client)

    assert f'/w400/{cover.id}.jpg' in rows[record.id]['cover_url']
    assert rows[record.id]['cover_url'].split('?')[0] == (
        rows[issue.id]['cover_url'].split('?')[0]
    )
    assert rows[variant.id]['cover_url'] == ''


@pytest.mark.parametrize('detail', [False, True])
def test_relation_type_tells_a_record_from_a_variant(
    api_client, records, detail
):
    """The list and the detail say what ``variant_of`` stands for."""
    rows = _rows(api_client)
    if detail:
        rows = {
            pk: api_client.get(
                f'/api/v2/issues/{pk}/', {'format': 'json'}
            ).json()
            for pk in rows
        }

    assert [rows[one.id].get('relation_type', '') for one in records] == [
        None,
        'variant',
        'also known as',
    ]
