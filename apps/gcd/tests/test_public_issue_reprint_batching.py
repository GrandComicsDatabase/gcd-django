"""Preserve published Issue reprint output with bounded direct-link reads."""

import re
from itertools import count
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    CodeNumberType, Issue, Publisher, PublisherCodeNumber, Reprint, Series,
    Story, StoryType)
from apps.gcd.models.story import STORY_TYPES
from apps.gcd.views import details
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


def _code_reads(queries):
    table = PublisherCodeNumber._meta.db_table
    return sum(table in query['sql'] for query in queries)


@pytest.fixture
def reprint_chains(catalog):
    """Return a factory of reprint chains around a displayed sequence.

    Each call links one displayed sequence both ways, three levels deep.
    "From": two sequences of one Issue (the page order ties on them) are
    reprinted in the displayed sequence; the first is a reprint of an
    older cover, itself a reprint of an even older cover and of a whole
    Issue of another series; the second is a reprint of a deleted
    sequence.  "In": the displayed sequence is reprinted in a later
    sequence, which is reprinted in three covers of the same series:
    the first is reprinted again, the other two are shown together with
    only the number of the second one.  Every linked Issue has one
    active type-1 publisher code (one Issue also a deleted one), which
    the page shows after the number of a cover or of a whole Issue.
    """
    make_issue, story = catalog
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Public reprint test code'})[0]

    def coded_issue(key_date, label, series=None):
        """Make an Issue with one active type-1 publisher code."""
        if series is None:
            issue = make_issue(key_date, publication_date=key_date[:4])
        else:
            issue = Issue.objects.create(
                series=series, number='1', sort_code=1, key_date=key_date,
                publication_date=key_date[:4])
        PublisherCodeNumber.objects.create(
            issue=issue, number_type=code_type, number=f'C-{label}')
        return issue

    def cover(key_date, label):
        """Make a cover sequence in a new Issue with a code."""
        return story(coded_issue(key_date, label), label, kind='cover',
                     sequence=0)

    def link(displayed, label):
        """Link the displayed sequence; return the notes the page shows."""
        tied = coded_issue('1941-01-00', f'{label} tied')
        first = story(tied, f'{label} first')
        second = story(tied, f'{label} second')
        older = cover('1935-01-00', f'{label} older')
        PublisherCodeNumber.objects.create(
            issue=older.issue, number_type=code_type, number=f'D-{label}',
            deleted=True)
        oldest = cover('1930-01-00', f'{label} oldest')
        name = f'{label} whole series'
        whole = coded_issue('1931-01-00', f'{label} whole', Series.objects
                            .create(name=name, sort_name=name,
                                    publisher=tied.series.publisher,
                                    country=tied.series.country,
                                    language=tied.series.language,
                                    year_began=1940,
                                    is_comics_publication=True))
        gone = story(coded_issue('1936-01-00', f'{label} gone'),
                     f'{label} gone', deleted=True)
        later = story(coded_issue('1960-01-00', f'{label} later'),
                      f'{label} later')
        latest = cover('1970-01-00', f'{label} latest')
        also = cover('1971-01-00', f'{label} also')
        again = cover('1972-01-00', f'{label} again')
        last = story(coded_issue('1980-01-00', f'{label} last'),
                     f'{label} last')
        notes = []
        for origin, target in (
            (first, displayed), (second, displayed), (older, first),
            (oldest, older), (gone, second), (displayed, later),
            (later, latest), (later, also), (later, again), (latest, last),
        ):
            note = f'{label}: {origin.title} to {target.title}'
            Reprint.objects.create(origin=origin, target=target, notes=note)
            notes.append(note.encode())
        note = f'{label}: whole Issue to {older.title}'
        Reprint.objects.create(origin_issue=whole, target=older, notes=note)
        notes.append(note.encode())
        return notes

    return link


def test_reprint_chains_add_no_queries_per_reprinted_sequence(
        client, catalog, reprint_chains):
    """The queries of an Issue page stay the same for more reprints.

    The page shows four sequences.  First two of them have reprint
    chains, then all four: the page must read the reprints, the
    reprints of the sequences they link to, level by level, and the
    publisher codes for all sequences together, so the second page
    needs no more queries than the first, and both show the same HTML
    as the reprints read one sequence and one level at a time.  Every
    sequence has a job number, so that the page shows the details of
    all four on both pages, and only the reprints differ.
    """
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    shown = [story(issue, f'Reprinted sequence {index}',
                   job_number=f'J-{index}')
             for index in range(1, 5)]
    notes = []
    for index, sequence in enumerate(shown[:2], start=1):
        notes += reprint_chains(sequence, f'Link {index}')
    two, two_queries = _published(client, issue)
    assert two == _without_batching(client, issue)[0]
    for index, sequence in enumerate(shown[2:], start=3):
        notes += reprint_chains(sequence, f'Link {index}')
    four, four_queries = _published(client, issue)

    assert four == _without_batching(client, issue)[0]
    for note in notes:
        assert note in four
    assert b'(C-Link 4 oldest)' in four
    assert b'(C-Link 4 whole)' in four
    assert b'D-Link' not in four
    assert len(four_queries) == len(two_queries)


def _many_sequences(issue, story, number):
    """Make ``number`` sequences of ``issue``; return them in order."""
    first = story(issue, 'Sequence of many 1')
    Story.objects.bulk_create([
        Story(issue=issue, title=f'Sequence of many {index}',
              type=first.type, page_count=1, sequence_number=index)
        for index in range(2, number + 1)])
    return list(issue.story_set.order_by('sequence_number'))


def _lengths_of_id_lists(queries, table):
    """Return the length of the longest IN list of each read of table."""
    lengths = []
    for query in queries:
        lists = re.findall(r' IN \(([\d, ]+)\)', query['sql'])
        if f'FROM `{table}`' in query['sql'] and lists:
            lengths.append(max(ids.count(',') + 1 for ids in lists))
    return lengths


def test_reprints_of_many_sequences_are_read_for_250_at_a_time(
        client, catalog):
    """
    An Issue with 251 sequences, each a reprint of the cover of another
    Issue: the reprints and the publisher codes are read with at most
    250 ids in a statement, and the last covers show their codes.
    """
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    shown = _many_sequences(issue, story, 251)
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Public reprint test code'})[0]
    for index, sequence in enumerate(shown, start=1):
        source = make_issue('1940-01-00', publication_date='1940')
        PublisherCodeNumber.objects.create(
            issue=source, number_type=code_type, number=f'M-{index}')
        Reprint.objects.create(
            origin=story(source, f'Cover {index}', kind='cover', sequence=0),
            target=sequence)

    html, queries = _published(client, issue)

    for index in (1, 249, 250, 251):
        assert f'(M-{index})'.encode() in html
    # The rows from and in the sequences, then those of the covers.
    assert sorted(_lengths_of_id_lists(
        queries, Reprint._meta.db_table)) == [1, 1, 1, 250, 250, 250]
    assert sorted(_lengths_of_id_lists(
        queries, PublisherCodeNumber._meta.db_table)) == [1, 250]


def test_one_source_of_many_sequences_is_read_once(client, catalog):
    """
    251 sequences reprinted from one sequence, itself a reprint: the page
    shows the further reprint once for each of them.
    """
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    source = story(make_issue('1940-01-00'), 'Source of all')
    Reprint.objects.create(origin=story(make_issue('1930-01-00'), 'Oldest'),
                           target=source, notes='Further reprint note')
    Reprint.objects.bulk_create([
        Reprint(origin=source, origin_issue=source.issue, target=sequence,
                target_issue=issue)
        for sequence in _many_sequences(issue, story, 251)])

    html, _ = _published(client, issue)

    assert html.count(b'Further reprint note') == 251


def test_reprint_cycle_is_read_once(client, catalog):
    """A sequence reprinted from and in the same sequence ends the page.

    The page shows the same HTML as the reprints read one level at a
    time, and reads the reprint table no more often than for a sequence
    whose two links lead nowhere further.
    """
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    shown = story(issue, 'Sequence in a cycle')
    other = story(make_issue('1940-01-00'), 'Other side of the cycle')
    Reprint.objects.create(origin=other, target=shown, notes='Cycle in')
    Reprint.objects.create(origin=shown, target=other, notes='Cycle out')
    cycle, cycle_queries = _published(client, issue)
    assert cycle == _without_batching(client, issue)[0]
    assert b'Cycle in' in cycle
    assert b'Cycle out' in cycle

    plain_issue = make_issue('1951-01-00')
    plain = story(plain_issue, 'Sequence without a cycle')
    Reprint.objects.create(
        origin=story(make_issue('1941-01-00'), 'Plain source'), target=plain)
    Reprint.objects.create(
        origin=plain, target=story(make_issue('1961-01-00'), 'Plain target'))
    _, plain_queries = _published(client, plain_issue)
    assert _reprint_reads(cycle_queries) <= _reprint_reads(plain_queries)


def test_reprint_publisher_codes_are_read_with_the_reprints(
        client, catalog, reprint_chains):
    """The codes of all Issues of the reprint lines come in one read."""
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    shown = [story(issue, f'Coded sequence {index}') for index in (1, 2)]
    _, bare_queries = _published(client, issue)
    for index, sequence in enumerate(shown, start=1):
        reprint_chains(sequence, f'Code {index}')
    linked, linked_queries = _published(client, issue)

    assert b'(C-Code 2 whole)' in linked
    assert _code_reads(linked_queries) <= _code_reads(bare_queries) + 1


def test_issue_preview_does_not_load_public_reprints(rf, catalog):
    """An OI preview keeps its own reads: the public loader is not used."""
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    story(issue, 'Previewed sequence')
    request = rf.get('/')
    request.user = AnonymousUser()
    with patch.object(details, '_load_public_story_reprints') as loader:
        response = details.show_issue(request, issue, preview=True)
    assert response.status_code == 200
    loader.assert_not_called()


def _ordered_reprint_reads(queries):
    """
    Return the reprint reads of ``queries`` that sort their rows.

    Each read is a pair: its WHERE clause and its ORDER BY clause, as
    the tests below find the read of one list and check its last keys.
    """
    table = Reprint._meta.db_table
    reads = []
    for query in queries:
        sql = query['sql']
        if f'FROM `{table}`' in sql and ' ORDER BY ' in sql:
            where, order = sql.rsplit(' ORDER BY ', 1)
            reads.append((where, order.strip()))
    return reads


def test_sequence_modal_reads_its_reprints_up_to_their_id(client, catalog):
    """
    The sequence modal reads the reprint links of its sequence without
    the rows of the Issue page.  Its four reads (the links from and in
    the sequence, and the further links of the two sequences they lead
    to) end their order with the id of the link, so that links that tie
    on key date, series and sort code come in one order, the order of
    the Issue page.
    """
    make_issue, story = catalog
    shown = story(make_issue('1950-01-00'), 'Modal sequence')
    source = story(make_issue('1940-01-00'), 'Modal source')
    target = story(make_issue('1960-01-00'), 'Modal target')
    Reprint.objects.create(origin=source, target=shown, notes='Modal from')
    Reprint.objects.create(origin=shown, target=target, notes='Modal in')

    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_story_modal', args=[shown.pk]))

    assert response.status_code == 200
    assert b'Modal from' in response.content
    assert b'Modal in' in response.content
    orders = [order for _, order in _ordered_reprint_reads(queries)]
    assert len(orders) == 4, orders
    table = Reprint._meta.db_table
    for order in orders:
        assert order.endswith(f'`{table}`.`id` ASC'), order


def _other_issue(shown, name):
    """
    Make an Issue with sort code 0 in a new series named ``name``.

    The series has the publisher, country and language of the Issue
    ``shown``, so that only the series tells the new Issues apart.
    """
    series = Series.objects.create(
        name=name, sort_name=name, publisher=shown.series.publisher,
        country=shown.series.country, language=shown.series.language,
        year_began=1940, is_comics_publication=True)
    return Issue.objects.create(series=series, number='1', sort_code=0,
                                key_date='1945-01-00')


def test_issue_level_reprints_keep_one_issue_together_up_to_their_id(
        client, catalog):
    """
    "Parts of this issue are reprinted" on the Issue page shows the
    links to one other Issue together, and its two lists have one
    defined order: sort code of the other Issue, the other Issue, the
    id of the link.

    A sort code orders the Issues of one series only, so Issues of two
    series can have the same sort code.  'From': three links with no
    sequence on the shown side, L1 from a sequence of an Issue of
    Series One, L2 from an Issue of Series Two made before it, L3 from
    a second sequence of the Issue of Series One.  'In': two links to
    the Issues of Series Three and Series Four, the link to the Issue
    made last created first.  The statements of both lists end their
    order with the other Issue and the id, so that links that tie on
    every earlier key come in one order on every database plan.
    """
    make_issue, story = catalog
    shown = make_issue('1950-01-00')
    series_two = _other_issue(shown, 'Series Two')
    series_one = _other_issue(shown, 'Series One')
    links = (
        ('L1', story(series_one, 'Series One first')),
        ('L2', story(series_two, 'Series Two only')),
        ('L3', story(series_one, 'Series One second')),
    )
    for label, origin in links:
        Reprint.objects.create(origin=origin, target_issue=shown,
                               notes=f'Issue link {label}')
    series_three = _other_issue(shown, 'Series Three')
    series_four = _other_issue(shown, 'Series Four')
    for label, target in (('Four', series_four), ('Three', series_three)):
        Reprint.objects.create(origin_issue=shown, target_issue=target,
                               notes=f'Issue link to {label}')

    html, queries = _published(client, shown)

    shown_from = [html.index(f'Issue link {label}'.encode())
                  for label in ('L2', 'L1', 'L3')]
    assert shown_from == sorted(shown_from)
    assert (html.index(b'Issue link to Three')
            < html.index(b'Issue link to Four'))
    table = Reprint._meta.db_table
    for empty, other in (('target_id', 'origin_issue_id'),
                         ('origin_id', 'target_issue_id')):
        orders = [order for where, order in _ordered_reprint_reads(queries)
                  if f'`{table}`.`{empty}` IS NULL' in where]
        assert len(orders) == 1, orders
        assert orders[0].endswith(
            f'`{table}`.`{other}` ASC, `{table}`.`id` ASC'), orders[0]


def test_issue_level_reprints_list_lower_sort_codes_first(client, catalog):
    """
    "Parts of this issue are reprinted" on the Issue page lists the
    other Issues by their sort code, the lowest first, in both lists.

    The Issue with sort code 2 is made first in each list, so that the
    id of the other Issue alone would put it first.  'From': a sequence
    of the Issue with sort code 2 and a sequence of the Issue with sort
    code 1 are reprinted in the shown Issue.  'In': the shown Issue is
    reprinted in the Issue with sort code 2 and in the Issue with sort
    code 1.
    """
    make_issue, story = catalog
    shown = make_issue('1950-01-00')

    def other_issue(name, sort_code):
        series = Series.objects.create(
            name=name, sort_name=name, publisher=shown.series.publisher,
            country=shown.series.country, language=shown.series.language,
            year_began=1940, is_comics_publication=True)
        return Issue.objects.create(series=series, number='1',
                                    sort_code=sort_code,
                                    key_date='1945-01-00')

    for sort_code in (2, 1):
        origin = story(other_issue(f'From series {sort_code}', sort_code),
                       f'From story {sort_code}')
        Reprint.objects.create(origin=origin, target_issue=shown,
                               notes=f'Reprinted from sort code {sort_code}')
    for sort_code in (2, 1):
        target = other_issue(f'In series {sort_code}', sort_code)
        Reprint.objects.create(origin_issue=shown, target_issue=target,
                               notes=f'Reprinted in sort code {sort_code}')

    html, _ = _published(client, shown)

    for kind in ('from', 'in'):
        first = html.index(f'Reprinted {kind} sort code 1'.encode())
        second = html.index(f'Reprinted {kind} sort code 2'.encode())
        assert first < second, kind


@pytest.mark.parametrize('kind', ['from', 'in'])
def test_reprints_of_one_date_are_ordered_by_series_and_sort_code(
        client, catalog, kind):
    """
    The reprints of a sequence with Issues of one key date are listed by
    the series, then by the sort code of the Issue, then by the id of the
    link, as each sequence read them.

    The links are created in the opposite order, and the Issue of the
    last series has the lowest sort code.
    """
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    shown = story(issue, 'Sequence with tied reprints')

    def link(name, sort_code, number=1):
        """Link the shown sequence with sequences of one new Issue."""
        series = Series.objects.get_or_create(
            name=name, sort_name=name, publisher=issue.series.publisher,
            country=issue.series.country, language=issue.series.language,
            year_began=1940, is_comics_publication=True)[0]
        other = Issue.objects.create(series=series, number=str(sort_code),
                                     sort_code=sort_code,
                                     key_date='1945-01-00')
        for part in range(1, number + 1):
            ends = [story(other, f'{name} {sort_code}.{part}'), shown]
            origin, target = ends if kind == 'from' else ends[::-1]
            Reprint.objects.create(
                origin=origin, target=target,
                notes=f'Tied {name} {sort_code}.{part}')

    link('Zebra', 1)
    link('Aardvark', 3)
    link('Aardvark', 2, number=3)

    html, queries = _published(client, issue)

    assert html == _without_batching(client, issue)[0]
    assert re.findall(rb'Tied (\w+ \d\.\d)', html) == [
        b'Aardvark 2.1', b'Aardvark 2.2', b'Aardvark 2.3',
        b'Aardvark 3.1', b'Zebra 1.1']
    side = 'target' if kind == 'from' else 'origin'
    table = Reprint._meta.db_table
    orders = [order for where, order in _ordered_reprint_reads(queries)
              if f'`{table}`.`{side}_id` IN (' in where]
    assert orders
    for order in orders:
        assert order.endswith(f'`{table}`.`id` ASC'), order


def test_long_reprint_chains_are_read_down_to_the_level_shown(
        client, catalog):
    """
    Two sequences with reprint chains of 13 levels: the page shows the
    first 11 links of each, as beta does, and reads one level of both
    chains in one statement, no level that it does not show.
    """
    make_issue, story = catalog
    plain_issue = make_issue('1950-01-00')
    issue = make_issue('1950-02-00')
    for index in (1, 2):
        story(plain_issue, f'Plain {index}')
        target = story(issue, f'Chained {index}')
        for level in range(1, 14):
            origin = story(make_issue(f'{1950 - level}-01-00'),
                           f'Level {level} of {index}')
            Reprint.objects.create(origin=origin, target=target,
                                   notes=f'Chain {index}, link {level}.')
            target = origin

    html, queries = _published(client, issue)
    _, plain_queries = _published(client, plain_issue)

    assert html == _without_batching(client, issue)[0]
    for index in (1, 2):
        assert [int(level) for level in re.findall(
            rb'Chain %d, link (\d+)\.' % index, html)] == list(range(1, 12))
    # Level 0 is read for the plain sequences too.
    assert _reprint_reads(queries) == _reprint_reads(plain_queries) + 10


def test_an_issue_reprinted_twice_reads_its_code_once(client, catalog):
    """
    Two sequences reprinted from the same whole Issue both show its
    publisher code, read in one statement; a code of another type does
    not show in the reprint lines.
    """
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    source = make_issue('1940-01-00', publication_date='1940')
    for pk, number in ((1, 'Shown-code'), (2, 'Other-code')):
        PublisherCodeNumber.objects.create(
            issue=source, number=number,
            number_type=CodeNumberType.objects.get_or_create(
                id=pk, defaults={'name': f'Reprint test code {pk}'})[0])
    shown = [story(issue, f'Same source {index}') for index in (1, 2)]
    _, bare_queries = _published(client, issue)
    for sequence in shown:
        Reprint.objects.create(origin_issue=source, target=sequence)

    html, queries = _published(client, issue)

    assert html == _without_batching(client, issue)[0]
    assert html.count(b'(Shown-code)') == 2
    assert b'Other-code' not in html
    assert _code_reads(queries) == _code_reads(bare_queries) + 1


def _ids_asked(queries, source):
    """Return the ids of the sequences whose reprints on one side are read."""
    column = f'`gcd_reprint`.`{source}_id`'
    found = []
    for query in queries:
        for ids in re.findall(re.escape(column) + r' (?:= |IN \()([\d, ]+)',
                              query['sql']):
            found += [int(pk) for pk in ids.split(',')]
    return found


@pytest.mark.parametrize('kind', ['preview', 'comics-form ad'])
def test_the_further_reprints_of_an_ad_that_is_not_shown_are_not_read(
        client, catalog, kind):
    """
    The reprint line of a comic story leaves out its reprint in an ad, so
    the page does not read where that ad is reprinted. A preview and a
    comics-form ad list their ads, and the page reads the further
    reprints of these ads together.
    """
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    comic = story(issue, 'Comic story with an ad')
    promo = story(issue, 'Promotion with two ads', kind=kind)
    left_out = story(make_issue('1951-01-00'), 'Ad left out', kind='ad')
    listed = story(make_issue('1952-01-00'), 'Ad listed', kind='ad')
    second = story(make_issue('1952-02-00'), 'Second ad listed', kind='ad')
    for origin, target, note in (
        (comic, left_out, 'Comic story in the ad'),
        (promo, listed, 'Promotion in the ad'),
        (promo, second, 'Promotion in the second ad'),
        (left_out, story(make_issue('1953-01-00'), 'Further of left out'),
         'Further reprint of the ad left out'),
        (listed, story(make_issue('1954-01-00'), 'Further of listed'),
         'Further reprint of the ad listed'),
    ):
        Reprint.objects.create(origin=origin, target=target, notes=note)

    html, queries = _published(client, issue)

    assert html == _without_batching(client, issue)[0]
    assert b'Comic story in the ad' not in html
    assert b'Further reprint of the ad left out' not in html
    assert b'Promotion in the ad' in html
    assert b'Promotion in the second ad' in html
    assert b'Further reprint of the ad listed' in html
    asked = _ids_asked(queries, 'origin')
    assert left_out.pk not in asked
    assert asked.count(listed.pk) == asked.count(second.pk) == 1
    assert any({listed.pk, second.pk} <= set(_ids_asked([query], 'origin'))
               for query in queries)


def test_an_ad_shown_only_as_a_further_reprint_is_read_with_its_level(
        client, catalog):
    """
    The first sequence leaves out its reprint in an ad. The others are
    reprinted in a sequence that is reprinted in the first one, so their
    lines list that ad and its reprints as further reprints, with the
    publisher code of its issue. The page reads them once for all, also
    when the first sequence is the source of another sequence shown.
    """
    make_issue, story = catalog
    issue = make_issue('1950-01-00')
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Public reprint test code'})[0]
    first = story(issue, 'First sequence')
    ad_issue = make_issue('1951-01-00', publication_date='1951')
    PublisherCodeNumber.objects.create(
        issue=ad_issue, number_type=code_type, number='C-ad')
    ad = story(ad_issue, 'Ad cover', kind='ad')
    last = story(make_issue('1952-01-00'), 'Last sequence')
    middle = story(make_issue('1949-01-00'), 'Middle sequence')
    others = [story(issue, f'Other sequence {number}')
              for number in range(1, 4)]
    between = story(make_issue('1948-01-00'), 'Between sequence')
    later = story(issue, 'Later sequence')
    _, bare_queries = _published(client, issue)
    links = [(first, ad, 'First in the ad'), (ad, last, 'Ad in the last'),
             (middle, first, 'Middle in the first'),
             (first, between, 'First in the one between'),
             (between, later, 'Between in the later')]
    links += [(other, middle, f'{other.title} in the middle')
              for other in others]
    for origin, target, note in links:
        Reprint.objects.create(origin=origin, target=target, notes=note)

    html, queries = _published(client, issue)

    assert html == _without_batching(client, issue)[0]
    assert html.count(b'First in the ad') == len(others)
    assert html.count(b'Ad in the last') == len(others)
    asked = _ids_asked(queries, 'origin')
    assert sorted(asked) == sorted(
        [first.pk, middle.pk, ad.pk, last.pk, between.pk,
         later.pk] +
        [other.pk for other in others])
    assert _code_reads(queries) == _code_reads(bare_queries) + 1
