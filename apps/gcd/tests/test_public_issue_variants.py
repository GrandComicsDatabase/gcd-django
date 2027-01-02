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
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision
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
        """Return an issue of the series with a cover scan."""
        made = Issue.objects.create(series=series, number='1',
                                    sort_code=next(sort_codes),
                                    key_date='1950-01-00', **fields)
        Cover.objects.create(issue=made)
        return made

    def make(kinds):
        """Return a base issue and its variants, one for each kind."""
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
    """The issue page runs as many queries with 8 variants as with 2."""
    few, _ = catalog(KINDS[:2])
    many, _ = catalog(KINDS)

    _, few_queries = _page(client, few)
    many_html, many_queries = _page(client, many)

    assert 'This issue has 8 variants' in many_html
    assert '8 variant cover scans' in many_html
    assert many_queries == few_queries


def test_a_variant_page_reads_the_same_queries_for_2_and_8_others(
        client, catalog):
    """A variant page runs as many queries with 8 others as with 2."""
    _, few = catalog(KINDS[:3])
    _, many = catalog(KINDS + KINDS[1:2])

    _, few_queries = _page(client, few[0])
    many_html, many_queries = _page(client, many[0])

    assert 'There exist 8 further variants' in many_html
    # the scans of the 8 other variants and of the base issue
    assert '9 variant cover scans' in many_html
    assert many_queries == few_queries


# The names as the model gives them, written out by hand: the number, the
# title after it when the series has issue titles, the variant name or
# "[unnamed variant]", and the publisher code number only when the
# variant has exactly one active code of the first type. The order is
# the one of the page today: by series, then by sort code, so the
# variant of the titled series comes last.
LISTED = [
    (0, '#1 [Direct Market Variant]'),
    (1, '#1 [unnamed variant] (12345)'),
    (3, '#1 [Newsstand] (54321)'),
    (4, '#1 [Two Codes]'),
    (5, '#1 [Deleted Code] (71111)'),
    (6, '#1 [Other Type]'),
    (7, '#1 [unnamed variant]'),
    (2, '#1 - Second Printing Title [Second Printing]'),
]
# The scan text: the series as str() gives it, the number, and the
# variant name when there is one (no code, no "[unnamed variant]").
SCAN_SERIES = 'Variant test series (1950 series)'
SCAN_ALTS = {
    0: SCAN_SERIES + ' #1 [Direct Market Variant]',
    1: SCAN_SERIES + ' #1',
    2: 'Variant titled series (1951 series) #1 - Second Printing Title'
       ' [Second Printing]',
    3: SCAN_SERIES + ' #1 [Newsstand]',
    4: SCAN_SERIES + ' #1 [Two Codes]',
    5: SCAN_SERIES + ' #1 [Deleted Code]',
    6: SCAN_SERIES + ' #1 [Other Type]',
    7: SCAN_SERIES + ' #1',
}


def _positions(html, texts):
    """Return the place of each text in the page; each must be there."""
    for text in texts:
        assert text in html
    return [html.index(text) for text in texts]


def test_guard_the_issue_page_names_each_variant_in_its_list(
        client, catalog):
    """The list names each variant as the model does, in page order."""
    base, variants = catalog(KINDS)

    html, _ = _page(client, base)

    listed = ['href="%s">%s</a>' % (variants[kind].get_absolute_url(), name)
              for kind, name in LISTED]
    positions = _positions(html, listed)
    assert positions == sorted(positions)


def test_guard_the_issue_page_names_each_variant_scan(client, catalog):
    """Each variant scan has the variant name as title and as text."""
    base, variants = catalog(KINDS)

    html, _ = _page(client, base)

    scans = ['title="%s" alt="Cover Thumbnail for %s"' % (name,
                                                          SCAN_ALTS[kind])
             for kind, name in LISTED]
    positions = _positions(html, scans)
    assert positions == sorted(positions)


def test_guard_a_variant_page_names_the_others_and_the_base_scan(
        client, catalog):
    """A variant page lists the other variants and the base scan."""
    base, variants = catalog(KINDS)

    html, _ = _page(client, variants[0])

    listed = ['href="%s">%s</a>' % (variants[kind].get_absolute_url(), name)
              for kind, name in LISTED if kind != 0]
    positions = _positions(html, listed)
    assert positions == sorted(positions)
    assert 'href="%s">#1 [Direct Market Variant]</a>' % (
      variants[0].get_absolute_url()) not in html
    assert 'title="#1" alt="Cover Thumbnail for %s #1"' % SCAN_SERIES in html


def test_guard_a_preview_lists_the_variant_its_changeset_adds(
        client, catalog):
    """The preview of a change lists the variant its changeset adds."""
    base, _ = catalog(KINDS[:2])
    editor = get_user_model().objects.create_user('variant-preview-editor')
    Indexer.objects.create(user=editor, country=base.series.country,
                           seen_privacy_policy=True)
    change = Changeset.objects.create(
        state=states.OPEN, indexer=editor, change_type=CTYPES['issue'])
    revision = IssueRevision.objects.create(
        changeset=change, issue=base, series=base.series,
        number=base.number, key_date=base.key_date)
    IssueRevision.objects.create(
        changeset=change, series=base.series, number=base.number,
        key_date=base.key_date, variant_of=base,
        variant_name='Staged Variant')
    client.force_login(editor)

    response = client.get(reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': revision.pk}))

    assert response.status_code == 200
    html = response.content.decode()
    assert 'This issue has 3 variants' in html
    assert '>#1 [Direct Market Variant]</a>' in html
    assert '>#1 [unnamed variant] (12345)</a>' in html


def test_the_issue_page_and_a_variant_page_read_the_variant_list_once(
        client, catalog):
    """The list of the variants is read once on both kinds of page."""
    base, variants = catalog(KINDS[:3])
    # the whole rows of the variants of the base issue; the scans read
    # only their ids
    rows = 'SELECT `gcd_issue`.`id`, `gcd_issue`.`created`'
    where = '`gcd_issue`.`variant_of_id` = %d AND' % base.pk

    for issue in (base, variants[0]):
        with CaptureQueriesContext(connection) as queries:
            response = client.get(reverse('show_issue', args=[issue.pk]))

        assert response.status_code == 200
        reads = [query['sql'] for query in queries
                 if query['sql'].startswith(rows) and where in query['sql']]
        assert len(reads) == 1
