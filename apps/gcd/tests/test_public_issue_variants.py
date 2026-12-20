"""The variants on a public Issue page: names, scans and their queries.

The Issue page lists the other variants of the issue by name and shows
their cover scans with the name as the scan title. A name shows the
number, the title when the series has issue titles, the variant name
and the publisher code number when the variant has exactly one active
code of the first type.
"""

import re
from itertools import count

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.stddata.models import Country, Language


pytestmark = pytest.mark.django_db

# The kinds of variants, in the order they are made. Each entry: the
# variant name, whether it sits in the series with issue titles, and the
# publisher codes as (type id, number, deleted).
KINDS = [
    ('Direct Market Variant', False, []),
    ('', False, [(1, '12345', False)]),
    ('Second Printing', True, []),
    ('Newsstand', False, [(1, '54321', False)]),
    ('Two Codes', False, [(1, '61111', False), (1, '62222', False)]),
    ('Deleted Code', False, [(1, '71111', False), (1, '72222', True)]),
    ('Other Type', False, [(2, '81111', False)]),
    ('', False, [(1, '91111', True)]),
]


@pytest.fixture
def catalog():
    """Return a maker of a base issue with variants of the given kinds.

    The base issue and most variants are in a series without issue
    titles; the titled variant is in a second series that has them.
    Every issue has a cover scan.
    """
    country, _ = Country.objects.get_or_create(
        code='xv', defaults={'name': 'Variant test country'})
    language, _ = Language.objects.get_or_create(
        code='var-qa', defaults={'name': 'Variant test language'})
    publisher = Publisher.objects.create(
        name='Variant test publisher', country=country, year_began=1950)
    plain = Series.objects.create(
        name='Variant test series', sort_name='Variant test series',
        publisher=publisher, country=country, language=language,
        year_began=1950, is_comics_publication=True)
    titled = Series.objects.create(
        name='Variant titled series', sort_name='Variant titled series',
        publisher=publisher, country=country, language=language,
        year_began=1951, is_comics_publication=True, has_issue_title=True)
    code_types = {
        type_id: CodeNumberType.objects.get_or_create(
            id=type_id, defaults={'name': 'Variant test code %d' % type_id}
        )[0]
        for type_id in (1, 2)}
    sort_codes = count(1)

    def issue(series, **fields):
        made = Issue.objects.create(series=series, number='1',
                                    sort_code=next(sort_codes),
                                    key_date='1950-01-00', **fields)
        Cover.objects.create(issue=made)
        return made

    def make(kinds):
        base = issue(plain)
        variants = []
        for name, in_titled, codes in kinds:
            variant = issue(
                titled if in_titled else plain, variant_of=base,
                variant_name=name, variant_cover_status=3,
                title='Second Printing Title' if in_titled else '')
            for type_id, number, deleted in codes:
                PublisherCodeNumber.objects.create(
                    issue=variant, number_type=code_types[type_id],
                    number=number, deleted=deleted)
            variants.append(variant)
        return base, variants

    return make


def _page(client, issue):
    """Return the public page of the issue and the queries it read.

    The content types the page reads are cached after the first page of
    a test: the cache is emptied first, so that every page reads them.
    """
    ContentType.objects.clear_cache()
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]))
    assert response.status_code == 200
    html = re.sub(
        rb'(name="csrfmiddlewaretoken"\s+value="|"X-CSRFToken"\s*:\s*")[^"]+',
        rb'\1TOKEN', response.content)
    return html.decode(), len(queries)


def test_the_issue_page_reads_the_same_queries_for_2_and_8_variants(
        client, catalog):
    few, _ = catalog(KINDS[:2])
    many, _ = catalog(KINDS)

    _, few_queries = _page(client, few)
    many_html, many_queries = _page(client, many)

    assert 'This issue has 8 variants' in many_html
    assert '8 variant cover scans' in many_html
    assert many_queries == few_queries


def test_a_variant_page_reads_the_same_queries_for_2_and_8_others(
        client, catalog):
    _, few = catalog(KINDS[:3])
    _, many = catalog(KINDS + KINDS[1:2])

    _, few_queries = _page(client, few[0])
    many_html, many_queries = _page(client, many[0])

    assert 'There exist 8 further variants' in many_html
    # the scans of the 8 other variants and of the base issue
    assert '9 variant cover scans' in many_html
    assert many_queries == few_queries
