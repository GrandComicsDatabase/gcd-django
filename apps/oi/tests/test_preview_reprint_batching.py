"""Reprint output and bounded reads on the issue preview."""

import re
from itertools import count
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    Cover, Issue, Reprint, Series, Story, StoryType)
from apps.gcd.models.story import STORY_TYPES
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, IssueRevision, PreviewStory, ReprintRevision,
    RevisionLock, StoryRevision,
)


pytestmark = pytest.mark.django_db


@pytest.fixture
def preview_data(client, any_added_issue, any_indexer):
    issue = any_added_issue
    change = Changeset.objects.create(state=states.OPEN, indexer=any_indexer,
                                      change_type=CTYPES['issue'])
    revision = IssueRevision.clone(issue, changeset=change)
    client.force_login(any_indexer)
    url = reverse('preview_revision', kwargs={'model_name': 'issue',
                                               'id': revision.pk})
    sequence_numbers = count(1)
    issue_numbers = count(70)

    def make_issue(key_date):
        number = next(issue_numbers)
        return Issue.objects.create(series=issue.series, number=str(number),
                                    sort_code=number, key_date=key_date)

    def story_type(name):
        pk = STORY_TYPES[name]
        return StoryType.objects.get_or_create(
            pk=pk, defaults={'name': name, 'sort_code': 1000 + pk})[0]

    def make_story(title, *, obj=issue, kind='comic story'):
        return Story.objects.create(
            issue=obj, title=title, type=story_type(kind),
            sequence_number=next(sequence_numbers), page_count=1)

    def add_sequence(story=None, *, title='New sequence'):
        return StoryRevision.objects.create(
            changeset=change, issue=issue, story=story,
            sequence_number=story.sequence_number if story else
            next(sequence_numbers), type=story.type if story else
            story_type('comic story'), page_count=1,
            title=story.title if story else title)

    return issue, change, url, make_issue, make_story, add_sequence


def _preview(client, url):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    content = re.sub(rb'(name="csrfmiddlewaretoken" value=")[^"]+"',
                     rb'\1TOKEN"', response.content)
    return content, list(queries)


def _legacy_preview(client, url):
    with patch.object(PreviewStory, 'prepare_reprints',
                      staticmethod(lambda stories: None), create=True):
        return _preview(client, url)


def _reprint_reads(queries):
    tables = re.compile(
        r'\b(gcd_reprint|oi_reprint_revision|oi_revision_lock)\b')
    return sum(bool(tables.search(row['sql'])) for row in queries)


def test_preview_reprint_reads_do_not_grow_for_sequences_without_links(
        client, preview_data):
    _, _, url, _, story, sequence = preview_data
    for number in range(1, 3):
        sequence(story(f'Preview sequence {number}'))
    small_body, small_queries = _preview(client, url)
    for number in range(3, 15):
        sequence(story(f'Preview sequence {number}'))
    large_body, large_queries = _preview(client, url)
    legacy_body, legacy_queries = _legacy_preview(client, url)

    assert b'Preview sequence 14' not in small_body
    assert b'Preview sequence 14' in large_body
    assert large_body == legacy_body
    small_reads = _reprint_reads(small_queries)
    large_reads = _reprint_reads(large_queries)
    assert large_reads == small_reads, (small_reads, large_reads)
    assert large_reads < _reprint_reads(legacy_queries)


def test_preview_preserves_reprint_direction_counts_ad_rules_and_order(
        client, preview_data):
    _, _, url, other_issue, story, sequence = preview_data
    original = story('Has an original and a reprint')
    hidden = story('Does not list outgoing ads')
    promo = story('Lists outgoing ads', kind='preview')
    several = story('Several links, two destinations')
    for source in (original, hidden, promo, several):
        sequence(source)

    early_issue, late_issue, ad_issue, chain_issue = [other_issue(date)
        for date in ('1950-01-00', '1951-01-00', '1952-01-00', '1953-01-00')]
    early = story('Earlier story', obj=early_issue)
    late = story('Later story', obj=late_issue)
    another = story('Same destination issue', obj=late_issue)
    ad = story('Ad destination', obj=ad_issue, kind='ad')
    chain = story('Chain destination', obj=chain_issue)
    for source, target, notes in (
        (early, original, 'incoming preview note'),
        (original, late, 'outgoing preview note'),
        (late, chain, 'recursive preview note'),
        (hidden, ad, 'hidden outgoing ad note'),
        (promo, ad, 'visible outgoing ad note'),
        (several, late, 'second date preview note'),
        (several, another, 'same issue preview note'),
        (several, early, 'first date preview note'),
    ):
        Reprint.objects.create(origin=source, target=target, notes=notes)

    body, _ = _preview(client, url)
    legacy_body, _ = _legacy_preview(client, url)

    assert body == legacy_body
    assert b'incoming preview note' in body
    assert b'outgoing preview note' in body
    assert b'recursive preview note' in body
    assert b'hidden outgoing ad note' not in body
    assert b'visible outgoing ad note' in body
    assert body.count(b'Reprints (2)') == 2
    assert body.count(b'Reprints (1)') == 1
    assert body.index(b'first date preview note') < body.index(
        b'second date preview note')
    assert b'same issue preview note' in body


def test_preview_preserves_issue_only_links_and_notes_without_links(
        client, preview_data):
    _, _, url, other_issue, story, sequence = preview_data
    source_issue = other_issue('1950-01-00')
    target_issue = other_issue('1951-01-00')
    linked = story('Links to whole issues')
    sequence(linked)
    Reprint.objects.create(origin_issue=source_issue, target=linked,
                           notes='whole source issue note')
    Reprint.objects.create(origin=linked, target_issue=target_issue,
                           notes='whole target issue note')

    notes = sequence(story('Reprint notes without links'))
    notes.reprint_notes = 'notes-only preview marker'
    notes.save(update_fields=['reprint_notes'])

    body, _ = _preview(client, url)
    legacy_body, _ = _legacy_preview(client, url)

    assert body == legacy_body
    for direction, issue in ((b'from', source_issue), (b'in', target_issue)):
        href = re.escape(issue.get_absolute_url().encode())
        assert re.search(direction + rb'\s+<a href="' + href + b'">', body)
    assert b'whole source issue note' in body
    assert b'whole target issue note' in body
    assert b'notes-only preview marker' in body
    assert body.count(b'Reprints (2)') == 1
    assert body.count(b'Reprints (0)') == 1


def test_preview_falls_back_for_new_moved_edited_or_locked_reprints(
        client, preview_data):
    issue, change, url, other_issue, story, sequence = preview_data
    other = other_issue('1950-01-00')
    target = story('Target sequence', obj=other)
    plain = sequence(story('No overlay'))
    edited = sequence(story('Edited live link'))
    removed = sequence(story('Removed live link'))
    locked = sequence(story('Locked live link'))
    foreign = sequence(story('Link edited in another changeset'))
    moved = sequence(story('Moved from a different issue',
                           obj=other_issue('1951-01-00')))
    added = sequence(title='Entirely new story')

    edited_link = Reprint.objects.create(origin=edited.story, target=target,
                                         notes='old live overlay note')
    ReprintRevision.objects.create(
        changeset=change, reprint=edited_link, origin=edited.story,
        target=target, origin_issue=issue, target_issue=other,
        notes='current revision preview note')
    removed_link = Reprint.objects.create(origin=removed.story, target=target,
                                          notes='removed live preview note')
    ReprintRevision.objects.create(
        changeset=change, reprint=removed_link, origin=removed.story,
        target=target, origin_issue=issue, target_issue=other, deleted=True,
        notes='deleted revision preview note')
    foreign_change = Changeset.objects.create(
        state=states.PENDING, indexer=change.indexer,
        change_type=CTYPES['reprint'])
    foreign_link = Reprint.objects.create(origin=foreign.story, target=target,
                                          notes='foreign live preview note')
    ReprintRevision.objects.create(
        changeset=foreign_change, reprint=foreign_link, origin=foreign.story,
        target=target, origin_issue=issue, target_issue=other,
        notes='foreign pending preview note')
    ReprintRevision.objects.create(
        changeset=change, origin_revision=added, target=target,
        origin_issue=issue, target_issue=other, notes='added preview note')
    Reprint.objects.create(origin=moved.story, target=target,
                           notes='moved sequence preview note')

    locked_link = Reprint.objects.create(origin=locked.story, target=target,
                                         notes='hidden direct lock note')
    # The legacy lock test uses the object ID even for a different type.
    cover = Cover.objects.create(pk=locked_link.pk, issue=other)
    RevisionLock.objects.create(locked_object=cover, changeset=change)

    observed = {'from': set(), 'to': set()}

    def track(direction, original):
        def record(obj, preview=False):
            if preview:
                observed[direction].add(obj.pk)
            return original(obj, preview=preview)
        return record

    with patch.object(StoryRevision, 'from_reprints_oi', track(
            'from', StoryRevision.from_reprints_oi)), patch.object(
            StoryRevision, 'to_reprints_oi', track(
                'to', StoryRevision.to_reprints_oi)):
        body, _ = _preview(client, url)
    legacy_body, _ = _legacy_preview(client, url)

    assert body == legacy_body
    for note in (b'current revision preview note', b'added preview note',
                 b'moved sequence preview note'):
        assert note in body
    assert b'old live overlay note' not in body
    assert b'hidden direct lock note' not in body
    assert b'removed live preview note' not in body
    assert b'deleted revision preview note' not in body
    assert b'foreign live preview note' not in body
    assert b'foreign pending preview note' not in body
    expected_fallback = {rev.pk for rev in (edited, removed, added, moved,
                                            locked, foreign)}
    assert observed == {'from': expected_fallback, 'to': expected_fallback}
    assert all(plain.pk not in seen for seen in observed.values())


def _issue_in_new_series(issue, name):
    """
    Make an Issue with sort code 0 in a new series named ``name``.

    The series has the publisher, country and language of the series of
    ``issue``, so that only the series tells the new Issues apart.
    """
    series = Series.objects.create(
        name=name, sort_name=name, publisher=issue.series.publisher,
        country=issue.series.country, language=issue.series.language,
        year_began=1940, is_comics_publication=True)
    return Issue.objects.create(series=series, number='1', sort_code=0,
                                key_date='1945-01-00')


def test_preview_issue_level_link_revisions_have_one_order(
        client, preview_data):
    """
    The Preview of an issue change shows "Parts of this issue are
    reprinted" from the link revisions of the change in the order of
    the Issue page.  Link revisions with the same sort code come 'from'
    by their id, 'in' by the other Issue and then by their id.

    'From': three new link revisions with no sequence on the previewed
    side, L1 from a sequence of an Issue of Series One, L2 from an
    Issue of Series Two made before it, L3 from a second sequence of
    the Issue of Series One.  'In': two new link revisions to the
    Issues of Series Three and Series Four, the one to the Issue made
    last created first.  The statements that read the link revisions
    end their order with these keys.
    """
    issue, change, url, _, story, _ = preview_data
    series_two = _issue_in_new_series(issue, 'Series Two')
    series_one = _issue_in_new_series(issue, 'Series One')
    for label, origin in (
            ('L1', story('Series One first', obj=series_one)),
            ('L2', story('Series Two only', obj=series_two)),
            ('L3', story('Series One second', obj=series_one))):
        ReprintRevision.objects.create(
            changeset=change, origin=origin, origin_issue=origin.issue,
            target_issue=issue, notes=f'Issue link revision {label}')
    series_three = _issue_in_new_series(issue, 'Series Three')
    series_four = _issue_in_new_series(issue, 'Series Four')
    for label, target in (('Four', series_four), ('Three', series_three)):
        ReprintRevision.objects.create(
            changeset=change, origin_issue=issue, target_issue=target,
            notes=f'Issue link revision to {label}')

    body, queries = _preview(client, url)

    shown_from = [body.index(f'Issue link revision {label}'.encode())
                  for label in ('L1', 'L2', 'L3')]
    assert shown_from == sorted(shown_from)
    assert (body.index(b'Issue link revision to Three')
            < body.index(b'Issue link revision to Four'))
    table = ReprintRevision._meta.db_table
    orders = [row['sql'].rsplit(' ORDER BY ', 1)[-1].strip()
              for row in queries
              if f'FROM `{table}`' in row['sql']
              and ' ORDER BY ' in row['sql']]
    # The lists of the sequences order by key date first, and the look
    # ups of earlier revisions by their creation time; only the two
    # lists of whole Issue links order by the sort code.
    orders = [order for order in orders
              if 'key_date' not in order and 'sort_code' in order]
    assert len(orders) == 2, orders
    for before_id in ('sort_code` ASC', 'target_issue_id` ASC'):
        ends = f'{before_id}, `{table}`.`id` ASC'
        assert sum(order.endswith(ends) for order in orders) == 1, orders
