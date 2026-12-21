"""The pages of a change read the GCD links of their notes once.

The preview of an issue change, Compare Changes and the page that confirms
the copy of several sequences show the notes of the issue and of each of
its sequences. Each of these texts can hold [gcd_link_<type>](id) links,
which are shown with the name of their record. Every request is to stay
within 1 s on production with few queries, constant in the number of
items, so the number of notes with links on a page must not change the
number of queries that read the linked records.
"""

from itertools import count
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse

from apps.gcd.models import Printer, StoryType
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision, StoryRevision


pytestmark = pytest.mark.django_db

PAGE_SIZE = 'apps.oi.templatetags.compare.COMPARE_SEQUENCES_PER_PAGE'


@pytest.fixture
def linked(any_added_issue):
    """Return a function that makes a linked pair and a note that links it.

    A linked pair is two printers, records that these pages read only for
    a link: the note links one by its name and one with other words.
    """
    country = any_added_issue.series.country
    numbers = count(1)

    def make():
        pair = tuple(
            Printer.objects.create(
                name='Note Link Printer %d' % next(numbers),
                country=country)
            for _ in range(2))
        return pair, ('Printed by [gcd_link_printer](%d), later by '
                      '[gcd_link_name_printer](%d){this printer}.'
                      % (pair[0].id, pair[1].id))

    return make


@pytest.fixture
def indexer_client(client, any_indexer):
    """Return a client of the indexer, who can keep ten sequences in mind."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.cache_size = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return client


def _link_reads(queries):
    """Return how many queries read the printers."""
    table = 'FROM %s' % connection.ops.quote_name(Printer._meta.db_table)
    return sum(table in query['sql'] for query in queries)


def _page(client, url, data=None):
    """Return the text of the page and the queries that it ran."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, data or {})
    assert response.status_code == 200
    return response.content.decode(), list(queries)


def _compare(client, changeset, data=None):
    """Return the text of Compare Changes and the queries that it ran."""
    return _page(client, reverse('compare', kwargs={'id': changeset.id}),
                 data)


def _assert_linked(html, pairs, times=1):
    """Check that the page links both printers of a pair that many times."""
    for first, printer in pairs:
        assert html.count(
            '<a href="%s" rel="noopener noreferrer">%s</a>'
            % (first.get_absolute_url(), first.name)) == times
        assert html.count(
            '<a href="%s" rel="noopener noreferrer">this printer</a>'
            % printer.get_absolute_url()) == times


def _change(indexer, *issues):
    """Return an open change of the issues."""
    change_type = CTYPES['two_issues' if len(issues) > 1 else 'issue']
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN, change_type=change_type)
    for issue in issues:
        IssueRevision.clone(data_object=issue, changeset=changeset)
    return changeset


def _new_sequences(changeset, issue, linked, numbers):
    """Add to the change new sequences with links in their notes.

    Return the linked pairs.
    """
    story_type = StoryType.objects.get(name='comic story')
    pairs = []
    for number in numbers:
        pair, note = linked()
        StoryRevision.objects.create(
            changeset=changeset, issue=issue, type=story_type,
            sequence_number=number, title='Sequence %d' % number,
            page_count=1, notes=note)
        pairs.append(pair)
    return pairs


def _approved_sequences(indexer, issue, linked, how_many):
    """Return approved sequences with links in their notes, and the pairs."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN, change_type=CTYPES['issue'])
    pairs = _new_sequences(changeset, issue, linked,
                           range(1, how_many + 1))
    revisions = list(changeset.storyrevisions.order_by('sequence_number'))
    for revision in revisions:
        revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return [revision.story for revision in revisions], pairs


def _edit(changeset, stories):
    """Put the sequences in the change; return their revisions."""
    return [StoryRevision.clone(data_object=story, changeset=changeset)
            for story in stories]


def test_preview_reads_the_links_of_all_its_notes_once(
        client, any_indexer, any_added_issue, linked):
    """The preview of an issue change costs the same with more notes."""
    client.force_login(any_indexer)
    changeset = _change(any_indexer, any_added_issue)
    revision = changeset.issuerevisions.get()
    issue_pair, revision.notes = linked()
    revision.save()
    url = reverse('preview_revision',
                  kwargs={'model_name': 'issue', 'id': revision.id})

    pairs = [issue_pair] + _new_sequences(changeset, any_added_issue,
                                          linked, range(1, 3))
    html, queries = _page(client, url)
    _assert_linked(html, pairs)
    few = _link_reads(queries)

    pairs += _new_sequences(changeset, any_added_issue, linked,
                            range(3, 11))
    html, queries = _page(client, url)
    _assert_linked(html, pairs)
    assert _link_reads(queries) == few


def test_compare_reads_the_links_of_unchanged_notes_once(
        client, any_indexer, any_added_issue, linked):
    """Notes shown on both sides cost the same with more sequences."""
    client.force_login(any_indexer)
    stories, pairs = _approved_sequences(any_indexer, any_added_issue,
                                         linked, 10)
    changeset = _change(any_indexer, any_added_issue)

    _edit(changeset, stories[:2])
    html, queries = _compare(client, changeset)
    _assert_linked(html, pairs[:2], times=2)
    few = _link_reads(queries)

    _edit(changeset, stories[2:])
    html, queries = _compare(client, changeset)
    _assert_linked(html, pairs, times=2)
    assert _link_reads(queries) == few


def test_compare_reads_the_links_of_changed_notes_once(
        client, any_indexer, any_added_issue, linked):
    """A changed note shows the links of both sides, read with the rest."""
    client.force_login(any_indexer)
    stories, old_pairs = _approved_sequences(any_indexer, any_added_issue,
                                             linked, 10)
    changeset = _change(any_indexer, any_added_issue)

    def change_notes(stories):
        pairs = []
        for revision in _edit(changeset, stories):
            pair, revision.notes = linked()
            revision.save()
            pairs.append(pair)
        return pairs

    new_pairs = change_notes(stories[:2])
    html, queries = _compare(client, changeset)
    _assert_linked(html, old_pairs[:2] + new_pairs)
    few = _link_reads(queries)

    new_pairs += change_notes(stories[2:])
    html, queries = _compare(client, changeset)
    _assert_linked(html, old_pairs + new_pairs)
    assert _link_reads(queries) == few


def test_compare_reads_the_links_of_added_sequences_once(
        client, any_indexer, any_added_issue, linked):
    """New sequences cost the same, with the notes of the issue too."""
    client.force_login(any_indexer)
    changeset = _change(any_indexer, any_added_issue)
    revision = changeset.issuerevisions.get()
    issue_pair, revision.notes = linked()
    revision.save()

    pairs = [issue_pair] + _new_sequences(changeset, any_added_issue,
                                          linked, range(1, 3))
    html, queries = _compare(client, changeset)
    _assert_linked(html, pairs)
    few = _link_reads(queries)

    pairs += _new_sequences(changeset, any_added_issue, linked,
                            range(3, 11))
    html, queries = _compare(client, changeset)
    _assert_linked(html, pairs)
    assert _link_reads(queries) == few


def test_compare_reads_the_links_of_a_discarded_change_once(
        client, any_indexer, any_added_issue, linked):
    """A discarded change shows the approved notes beside its own."""
    client.force_login(any_indexer)
    stories, pairs = _approved_sequences(any_indexer, any_added_issue,
                                         linked, 10)

    small = _change(any_indexer, any_added_issue)
    _edit(small, stories[:2])
    small.discard(discarder=any_indexer)
    html, queries = _compare(client, small)
    _assert_linked(html, pairs[:2], times=2)
    few = _link_reads(queries)

    large = _change(any_indexer, any_added_issue)
    _edit(large, stories)
    large.discard(discarder=any_indexer)
    html, queries = _compare(client, large)
    _assert_linked(html, pairs, times=2)
    assert _link_reads(queries) == few


def test_compare_reads_the_links_of_a_later_page_once(
        client, any_indexer, any_added_issue, linked):
    """A later page of sequences costs the same with one or two notes."""
    client.force_login(any_indexer)
    changeset = _change(any_indexer, any_added_issue)
    pairs = _new_sequences(changeset, any_added_issue, linked, range(1, 6))
    with patch(PAGE_SIZE, 2):
        second, second_queries = _compare(client, changeset, {'page': 2})
        third, third_queries = _compare(client, changeset, {'page': 3})
    _assert_linked(second, pairs[2:4])
    _assert_linked(third, pairs[4:])
    assert _link_reads(second_queries) == _link_reads(third_queries)


def test_compare_reads_the_links_of_both_issues_once(
        client, any_indexer, any_added_issue, any_added_variant, linked):
    """A change of two issues costs the same with more sequences in both."""
    client.force_login(any_indexer)
    changeset = _change(any_indexer, any_added_issue, any_added_variant)

    pairs = []
    for issue in (any_added_issue, any_added_variant):
        pairs += _new_sequences(changeset, issue, linked, range(1, 2))
    html, queries = _compare(client, changeset)
    _assert_linked(html, pairs)
    few = _link_reads(queries)

    for issue in (any_added_issue, any_added_variant):
        pairs += _new_sequences(changeset, issue, linked, range(2, 6))
    html, queries = _compare(client, changeset)
    _assert_linked(html, pairs)
    assert _link_reads(queries) == few


def _copy_page(client, revision, stories):
    """Return the page that confirms the copy of the sequences.

    The route of an indexer: each sequence is remembered, the copy is
    asked from the change of the issue with the sequence number that its
    form proposes, and the remembered sequences are all chosen on the page
    that this opens.
    """
    for story in stories:
        client.get(reverse('cache_story', kwargs={'story_id': story.id}))
    response = client.get(
        reverse('add_story', kwargs={'issue_revision_id': revision.id,
                                     'changeset_id': revision.changeset_id}),
        {'copy': '',
         'added_sequence_number': revision.next_sequence_number()})
    assert response.status_code == 302
    assert resolve(response.url).url_name == 'select_multiple_sequences'
    with CaptureQueriesContext(connection) as queries:
        response = client.post(response.url, {
            'copy_selected_cached_objects': 'story',
            'cached_objects': ['story_%d' % story.id for story in stories]})
    assert response.status_code == 200
    html = response.content.decode()
    assert 'name="confirm_bulk_copy"' in html
    return html, list(queries)


def test_copy_page_reads_the_links_of_all_its_notes_once(
        indexer_client, any_indexer, any_added_issue, linked):
    """The copy of ten sequences reads their links as that of two does."""
    stories, pairs = _approved_sequences(any_indexer, any_added_issue,
                                         linked, 10)
    changeset = _change(any_indexer, any_added_issue)
    revision = changeset.issuerevisions.get()

    html, queries = _copy_page(indexer_client, revision, stories[:2])
    _assert_linked(html, pairs[:2])
    few = _link_reads(queries)

    html, queries = _copy_page(indexer_client, revision, stories)
    _assert_linked(html, pairs)
    assert _link_reads(queries) == few
