# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Performance tests for Series Bond endpoints."""

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Series, SeriesBond, SeriesBondType


def _create_target_series(series, *, name, year_began):
    """Create a Series sharing the fixture Series' reference data."""
    return Series.objects.create(
        name=name,
        sort_name=name,
        year_began=year_began,
        publication_dates=f'{year_began} - present',
        notes='',
        tracking_notes='',
        country=series.country,
        language=series.language,
        publisher=series.publisher,
    )


def _create_issue(series, *, sort_code, **values):
    """Create an Issue whose descriptor needs more than its number."""
    fields = {
        'number': '1',
        'title': '',
        'volume': '',
        'isbn': '',
        'valid_isbn': '',
        'variant_name': '',
        'barcode': '',
        'publication_date': '',
        'key_date': '',
        'on_sale_date': '',
        'indicia_frequency': '',
        'price': '',
        'editing': '',
        'notes': '',
        'indicia_printer_sourced_by': '',
    }
    fields.update(values)
    return Issue.objects.create(series=series, sort_code=sort_code, **fields)


def _create_described_bonds(series):
    """Create a bond for each kind of descriptor, on both of its sides.

    ``issue_descriptor`` reads the series of an issue with a title and of
    an issue [nn], and the volume of an issue that shows it.
    """
    titled = _create_target_series(
        series,
        name='Titled Series',
        year_began=2000,
    )
    titled.has_issue_title = True
    titled.save()
    singleton = _create_target_series(
        series,
        name='Singleton Series',
        year_began=2010,
    )
    singleton.is_singleton = True
    singleton.save()
    issues = [
        _create_issue(titled, sort_code=1, title='Test Title'),
        _create_issue(singleton, sort_code=1, number='[nn]'),
        _create_issue(
            series,
            sort_code=2,
            volume='3',
            volume_not_printed=True,
            display_volume_with_number=True,
        ),
    ]
    bond_type = SeriesBondType.objects.create(
        name='continues',
        description='Continues at',
        notes='',
    )
    return [
        SeriesBond.objects.create(
            origin=origin_issue.series,
            origin_issue=origin_issue,
            target=target_issue.series,
            target_issue=target_issue,
            bond_type=bond_type,
            notes='The numbering continues in the target Series.',
        )
        for origin_issue, target_issue in zip(
            issues,
            issues[1:] + issues[:1],
        )
    ]


def _create_bond(origin, target, bond_type, *, origin_issue=None):
    """Create a Series Bond for performance tests."""
    return SeriesBond.objects.create(
        origin=origin,
        origin_issue=origin_issue,
        target=target,
        target_issue=None,
        bond_type=bond_type,
        notes='',
    )


def test_series_bond_list_query_count(api_client, series, issue):
    """The Series Bond list stays on the expected query budget."""
    target = _create_target_series(
        series,
        name='Target Series',
        year_began=2000,
    )
    other_target = _create_target_series(
        series,
        name='Other Target Series',
        year_began=2010,
    )
    bond_type = SeriesBondType.objects.create(
        name='continues',
        description='Continues at',
        notes='',
    )
    _create_bond(series, target, bond_type, origin_issue=issue)
    _create_bond(series, other_target, bond_type, origin_issue=issue)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-series-bond-list'))

    assert response.status_code == 200
    assert len(context) == 3


def test_series_bond_detail_query_count(api_client, series, issue):
    """The Series Bond detail avoids lazy-loading regressions."""
    target = _create_target_series(
        series,
        name='Target Series',
        year_began=2000,
    )
    bond_type = SeriesBondType.objects.create(
        name='continues',
        description='Continues at',
        notes='',
    )
    bond = _create_bond(
        series,
        target,
        bond_type,
        origin_issue=issue,
    )

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(
            reverse('api-v2-series-bond-detail', kwargs={'pk': bond.pk}),
        )

    assert response.status_code == 200
    assert len(context) == 2


def test_series_bond_list_reads_issue_series_together(api_client, series):
    """The list reads the series of all the bonds' issues in one query."""
    _create_described_bonds(series)

    with CaptureQueriesContext(connection) as context:
        response = api_client.get(reverse('api-v2-series-bond-list'))

    assert response.status_code == 200
    assert [
        (
            bond['origin_issue']['descriptor'],
            bond['target_issue']['descriptor'],
        )
        for bond in response.data['results']
    ] == [
        ('1 - Test Title', ''),
        ('', '[v3]#1'),
        ('[v3]#1', '1 - Test Title'),
    ]
    assert len(context) == 3


def test_series_bond_detail_reads_issue_series_together(api_client, series):
    """The detail reads the bond, its issues and their series at once."""
    for bond in _create_described_bonds(series):
        with CaptureQueriesContext(connection) as context:
            response = api_client.get(
                reverse('api-v2-series-bond-detail', kwargs={'pk': bond.pk}),
            )

        assert response.status_code == 200
        assert response.data['notes'] == bond.notes
        assert len(context) == 2
