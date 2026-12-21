"""Preserve published Issue reprint output with bounded direct-link reads."""

import re
from itertools import count
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Reprint, Series, Story, StoryType
from apps.gcd.models.story import STORY_TYPES
from apps.indexer.models import Indexer
from apps.stddata.models import Country, Language


pytestmark = pytest.mark.django_db


@pytest.fixture
def catalog():
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Public reprint test country'})
    language, _ = Language.objects.get_or_create(
        code='xyp', defaults={'name': 'Public reprint test language'})
    publisher = Publisher.objects.create(
        name='Public reprint test publisher', country=country, year_began=1940)
    series = Series.objects.create(
        name='Public reprint test series',
        sort_name='Public reprint test series',
        publisher=publisher, country=country, language=language,
        year_began=1940, is_comics_publication=True)
    issue_numbers = count(1)
    sequences = {}

    def issue(key_date, **fields):
        number = next(issue_numbers)
        return Issue.objects.create(
            series=series, number=str(number), sort_code=number,
            key_date=key_date, **fields)

    def story(issue, title, *, kind='comic story', sequence=None, **fields):
        if sequence is None:
            sequence = next(sequences.setdefault(issue.pk, count(1)))
        pk = STORY_TYPES[kind]
        story_type, _ = StoryType.objects.get_or_create(
            pk=pk, defaults={'name': kind, 'sort_code': 1000 + pk})
        return Story.objects.create(
            issue=issue, title=title, type=story_type, page_count=1,
            sequence_number=sequence, **fields)

    return issue, story


def _published(client, issue):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]),
                              {'issue_detail': 2})
    assert response.status_code == 200
    content = re.sub(
        rb'(name="csrfmiddlewaretoken"\s+value="|"X-CSRFToken"\s*:\s*")[^"]+',
        rb'\1TOKEN', response.content)
    return content, list(queries)


def _without_batching(client, issue):
    with patch('apps.gcd.views.details._load_public_story_reprints',
               return_value=None, create=True):
        return _published(client, issue)


def _reprint_reads(queries):
    table = Reprint._meta.db_table
    return sum(table in query['sql'] for query in queries)


def test_published_issue_reprint_reads_stay_bounded_without_links(
        client, catalog):
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    for index in range(1, 3):
        story(issue, f'Published sequence {index}')

    small, small_queries = _published(client, issue)
    for index in range(3, 15):
        story(issue, f'Published sequence {index}')

    large, large_queries = _published(client, issue)
    legacy, legacy_queries = _without_batching(client, issue)

    assert b'Published sequence 14' not in small
    assert b'Published sequence 14' in large
    assert large == legacy
    assert _reprint_reads(large_queries) == _reprint_reads(small_queries)
    assert _reprint_reads(large_queries) < _reprint_reads(legacy_queries)


@pytest.mark.parametrize(('use_variant', 'signed_in'), [
    (False, False), (False, True), (True, False),
])
def test_public_reprint_batch_preserves_full_issue_html(
        client, catalog, use_variant, signed_in):
    make_issue, story = catalog
    base = make_issue('1950-01-00')
    variant = make_issue('1950-01-00', variant_of=base, variant_name='Variant',
                         variant_cover_status=3)
    base_cover = story(base, 'Base cover', kind='cover', sequence=0)
    variant_cover = story(variant, 'Variant cover', kind='cover', sequence=0)
    body = story(base, 'Has reprints both ways')
    ad_only = story(base, 'Only an outgoing ad')
    promo = story(base, 'Promo with an outgoing ad', kind='preview')
    story(base, 'Notes without links', reprint_notes='Notes only <escaped>')

    earlier = story(make_issue('1940-01-00'), 'Earlier story')
    later_issue = make_issue('1951-01-00')
    later = story(later_issue, 'Later story')
    same_issue = story(later_issue, 'Another story in the later issue')
    ad = story(make_issue('1952-01-00'), 'Ad target', kind='ad')
    chain = story(make_issue('1953-01-00'), 'Further reprint')
    incoming = story(make_issue('1941-01-00'), 'Source sequence')
    whole_from = make_issue('1942-01-00')
    whole_to = make_issue('1954-01-00')
    deleted = story(make_issue('1955-01-00'), 'Deleted target', deleted=True)
    for origin, target, notes in (
        (incoming, body, 'Incoming sequence note'),
        (body, later, 'Late direct note'),
        (body, same_issue, 'Same target Issue note'),
        (body, earlier, 'Early direct note'),
        (later, chain, 'Recursive chain note'),
        (ad_only, ad, 'Suppressed ad note'),
        (promo, ad, 'Shown promo note'),
        (base_cover, deleted, 'Base cover reprint note'),
        (variant_cover, deleted, 'Variant cover reprint note'),
    ):
        Reprint.objects.create(origin=origin, target=target, notes=notes)

    Reprint.objects.create(origin_issue=whole_from, target=body,
                           notes='Incoming Issue note')
    Reprint.objects.create(origin=body, target_issue=whole_to,
                           notes='Outgoing Issue note')

    if signed_in:
        user = get_user_model().objects.create_user('public-reprint-reader')
        Indexer.objects.create(user=user, country=base.series.country,
                               reprint_threshold=1)
        client.force_login(user)

    displayed = variant if use_variant else base
    optimized, _ = _published(client, displayed)
    legacy, _ = _without_batching(client, displayed)
    assert optimized == legacy
    for note in (
        b'Incoming sequence note', b'Incoming Issue note',
        b'Outgoing Issue note', b'Same target Issue note',
        b'Recursive chain note', b'Shown promo note',
        b'Notes only &lt;escaped&gt;',
    ):
        assert note in optimized
    assert b'Suppressed ad note' not in optimized
    assert b'Reprints (5)' in optimized  # Two incoming, three target Issues.
    assert b'Reprints (0)' in optimized
    assert optimized.index(b'Early direct note') < optimized.index(
        b'Late direct note')
    if use_variant:
        assert b'Variant cover reprint note' in optimized
        assert b'Base cover reprint note' not in optimized
    else:
        assert b'Base cover reprint note' in optimized
        assert b'Variant cover reprint note' not in optimized
