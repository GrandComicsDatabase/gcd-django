# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for the series filter set."""

from datetime import timedelta

import pytest
from django.db import OperationalError, transaction
from django.db.models import CharField, F, Func
from django.db.models.functions import Collate
from django.utils import timezone

from apps.api_v2.filters.series import ConvertToUtf8mb4, SeriesFilterSet
from apps.gcd.models import Publisher, Series, SeriesPublicationType
from apps.stddata.models import Country, Language
from settings import COLLATE_SEARCH


@pytest.fixture
def other_country(db):
    """Return a second country for series filter tests."""
    obj, _ = Country.objects.get_or_create(
        code='yy',
        defaults={'name': 'Other Country'},
    )
    return obj


@pytest.fixture
def other_language(db):
    """Return a second language for series filter tests."""
    obj, _ = Language.objects.get_or_create(
        code='yy',
        defaults={'name': 'Other Language'},
    )
    return obj


@pytest.fixture
def series_publication_type(db):
    """Return a publication type for series filter tests."""
    return SeriesPublicationType.objects.create(
        name='Comic Book',
        notes='',
    )


def _set_timestamps(obj, *, created, modified):
    """Persist explicit created/modified timestamps for filter tests."""
    Series.objects.filter(pk=obj.pk).update(
        created=created,
        modified=modified,
    )
    obj.refresh_from_db()


def _create_series(
    *,
    country,
    language,
    name,
    publication_type,
    publisher,
    sort_name=None,
    year_began,
    year_ended=None,
):
    """Create a minimal series row for filter tests."""
    return Series.objects.create(
        name=name,
        sort_name=sort_name or name,
        year_began=year_began,
        year_ended=year_ended,
        publication_dates='1990 - present',
        notes='',
        tracking_notes='',
        country=country,
        language=language,
        publisher=publisher,
        publication_type=publication_type,
    )


def test_series_filter_matches_name_icontains(
    country,
    language,
    publisher,
    series_publication_type,
):
    """The name filter uses case-insensitive containment."""
    matching = _create_series(
        country=country,
        language=language,
        name='Batman Adventures',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1992,
    )
    _create_series(
        country=country,
        language=language,
        name='Superman Adventures',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1992,
    )

    qs = SeriesFilterSet(
        {'name': 'batman'},
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [matching]


@pytest.mark.parametrize('query', ['batman', 'BATMAN', 'BaTmAn'])
def test_series_search_ranks_matches_deterministically(
    country,
    language,
    publisher,
    series_publication_type,
    query,
):
    """Search ranks exact, prefix, token-prefix, then substring matches."""
    exact_later = _create_series(
        country=country,
        language=language,
        name='BATMAN',
        publication_type=series_publication_type,
        publisher=publisher,
        sort_name='Batman',
        year_began=2000,
    )
    exact_earlier = _create_series(
        country=country,
        language=language,
        name='Batman',
        publication_type=series_publication_type,
        publisher=publisher,
        sort_name='Batman',
        year_began=1940,
    )
    prefix_first = _create_series(
        country=country,
        language=language,
        name='Batman Adventures',
        publication_type=series_publication_type,
        publisher=publisher,
        sort_name='Batman Adventures',
        year_began=1992,
    )
    prefix_second = _create_series(
        country=country,
        language=language,
        name='Batman Beyond',
        publication_type=series_publication_type,
        publisher=publisher,
        sort_name='Batman Beyond',
        year_began=1999,
    )
    token_prefix = _create_series(
        country=country,
        language=language,
        name='The Batman Chronicles',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1995,
    )
    substring = _create_series(
        country=country,
        language=language,
        name='Combatman',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1962,
    )
    _create_series(
        country=country,
        language=language,
        name='Båtman',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1966,
    )

    qs = SeriesFilterSet(
        {'search': query},
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [
        exact_earlier,
        exact_later,
        prefix_first,
        prefix_second,
        token_prefix,
        substring,
    ]
    assert [result._search_rank for result in qs] == [0, 0, 1, 1, 2, 3]


def test_series_search_normalizes_query_whitespace(
    country,
    language,
    publisher,
    series_publication_type,
):
    """Search ignores query case and trims and collapses whitespace."""
    exact = _create_series(
        country=country,
        language=language,
        name='Batman Adventures',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1992,
    )
    prefix = _create_series(
        country=country,
        language=language,
        name='Batman Adventures Continued',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1993,
    )

    qs = SeriesFilterSet(
        {'search': '  batman   ADVENTURES  '},
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [exact, prefix]


def test_series_search_collates_a_utf8mb3_name(
    country,
    language,
    publisher,
    series_publication_type,
):
    """Search converts the name to utf8mb4 before its collation.

    The database of the site keeps the series names in utf8mb3, where
    COLLATE with the utf8mb4 search collation fails; the name converted
    to utf8mb3 in the query stands in for that column.
    """
    matching = _create_series(
        country=country,
        language=language,
        name='Batman Adventures',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1992,
    )
    _create_series(
        country=country,
        language=language,
        name='Batmán Adventures',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1993,
    )
    utf8mb3_name = Func(
        F('name'),
        template='CONVERT(%(expressions)s USING utf8mb3)',
        output_field=CharField(),
    )

    with pytest.raises(OperationalError), transaction.atomic():
        list(
            Series.objects.annotate(
                title=Collate(utf8mb3_name, COLLATE_SEARCH),
            ),
        )
    qs = Series.objects.annotate(
        title=Collate(ConvertToUtf8mb4(utf8mb3_name), COLLATE_SEARCH),
    ).filter(title__icontains='BATMAN')
    search = SeriesFilterSet(
        {'search': 'batman'},
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [matching]
    assert 'CONVERT(`gcd_series`.`name` USING utf8mb4) COLLATE' in str(
        search.query,
    )


@pytest.mark.parametrize(
    ('query', 'nonmatching_title'),
    [('C++', 'CCCC'), ('A_B', 'AxB'), ('100%', '1000')],
)
def test_series_search_treats_punctuation_as_literal_text(
    country,
    language,
    publisher,
    series_publication_type,
    query,
    nonmatching_title,
):
    """SQL wildcards and regex punctuation in a query remain literal."""
    exact = _create_series(
        country=country,
        language=language,
        name=query,
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1995,
    )
    token_prefix = _create_series(
        country=country,
        language=language,
        name=f'Learn {query} Today',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1996,
    )
    _create_series(
        country=country,
        language=language,
        name=nonmatching_title,
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1997,
    )

    qs = SeriesFilterSet(
        {'search': query},
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [exact, token_prefix]


def test_series_search_combines_with_existing_filters(
    country,
    language,
    publisher,
    series_publication_type,
):
    """Ranked search composes with existing exact filters."""
    other_publisher = Publisher.objects.create(
        name='Other Publisher',
        year_began=1940,
        notes='',
        country=country,
    )
    matching = _create_series(
        country=country,
        language=language,
        name='Batman',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1940,
    )
    _create_series(
        country=country,
        language=language,
        name='Batman',
        publication_type=series_publication_type,
        publisher=other_publisher,
        year_began=1940,
    )
    _create_series(
        country=country,
        language=language,
        name='Batman Adventures',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1992,
    )

    qs = SeriesFilterSet(
        {
            'search': 'Batman',
            'publisher': str(publisher.pk),
            'year_began': '1940',
            'country': country.code,
            'language': language.code,
        },
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [matching]


def test_series_filter_matches_exact_fields(
    country,
    other_country,
    language,
    other_language,
    publisher,
    series_publication_type,
):
    """Exact filters narrow the series collection correctly."""
    other_publisher = Publisher.objects.create(
        name='Other Publisher',
        year_began=1940,
        notes='',
        country=country,
    )
    other_publication_type = SeriesPublicationType.objects.create(
        name='Magazine',
        notes='',
    )
    matching = _create_series(
        country=country,
        language=language,
        name='Matching Series',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1985,
        year_ended=1989,
    )
    _create_series(
        country=other_country,
        language=language,
        name='Wrong Country',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1985,
        year_ended=1989,
    )
    _create_series(
        country=country,
        language=other_language,
        name='Wrong Language',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1985,
        year_ended=1989,
    )
    _create_series(
        country=country,
        language=language,
        name='Wrong Publisher',
        publication_type=series_publication_type,
        publisher=other_publisher,
        year_began=1985,
        year_ended=1989,
    )
    _create_series(
        country=country,
        language=language,
        name='Wrong Type',
        publication_type=other_publication_type,
        publisher=publisher,
        year_began=1985,
        year_ended=1989,
    )
    _create_series(
        country=country,
        language=language,
        name='Wrong Year',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1984,
        year_ended=1989,
    )

    qs = SeriesFilterSet(
        {
            'year_began': '1985',
            'year_ended': '1989',
            'country': country.code,
            'language': language.code,
            'publisher': str(publisher.pk),
            'publication_type': str(series_publication_type.pk),
        },
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [matching]


def test_series_filter_language_avoids_language_table_join(
    country,
    language,
    publisher,
    series_publication_type,
):
    """The shared language-code filter resolves to language_id."""
    _create_series(
        country=country,
        language=language,
        name='Matching Series',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1985,
    )

    qs = SeriesFilterSet(
        {'language': language.code},
        queryset=Series.objects.all(),
    ).qs
    sql = str(qs.query).lower()

    assert 'stddata_language' not in sql
    assert 'language_id' in sql


def test_series_filter_matches_modified_range(
    country,
    language,
    publisher,
    series_publication_type,
):
    """Modified range filters support delta-style sync queries."""
    older = _create_series(
        country=country,
        language=language,
        name='Older Series',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1980,
    )
    newer = _create_series(
        country=country,
        language=language,
        name='Newer Series',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1990,
    )
    now = timezone.now()
    _set_timestamps(
        older,
        created=now - timedelta(days=3),
        modified=now - timedelta(days=2),
    )
    _set_timestamps(
        newer,
        created=now - timedelta(days=1),
        modified=now - timedelta(hours=1),
    )

    qs = SeriesFilterSet(
        {'modified__gt': (now - timedelta(days=1)).isoformat()},
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [newer]


def test_series_filter_matches_created_range(
    country,
    language,
    publisher,
    series_publication_type,
):
    """Created range filters support bounded series queries."""
    older = _create_series(
        country=country,
        language=language,
        name='Older Series',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1980,
    )
    newer = _create_series(
        country=country,
        language=language,
        name='Newer Series',
        publication_type=series_publication_type,
        publisher=publisher,
        year_began=1990,
    )
    now = timezone.now()
    older_created = now - timedelta(days=3)
    newer_created = now - timedelta(hours=1)
    _set_timestamps(
        older,
        created=older_created,
        modified=older_created,
    )
    _set_timestamps(
        newer,
        created=newer_created,
        modified=newer_created,
    )

    qs = SeriesFilterSet(
        {'created__lte': (now - timedelta(days=1)).isoformat()},
        queryset=Series.objects.all(),
    ).qs

    assert list(qs) == [older]
