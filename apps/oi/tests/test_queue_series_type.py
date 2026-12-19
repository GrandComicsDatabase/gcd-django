"""The publication type after the series name in the change queues.

Sources:
- issue #1243: the editing queue shows identical rows for series of
  one name and year, and no way to tell the magazine from the others;
  the [m], [a] or [b] of the search results tell them apart;
- wiki Publication_Type: the types are book, magazine and album, shown
  in some places as "[b]", "[m]" or "[a]"; the field is optional;
- maintainer on #801: series named as search_result_name names them
  ("Batman [m] (DC) ...");
- decisions approved by the user: the row reads "Name [m] (2026
  series)"; the type is the one of the open change; a series without
  type keeps today's text; the Editing, Pending and Reviews queues show
  it; str() of a changeset does not change; the queries of a page stay
  constant in the number of rows.
"""

import re
from html import unescape

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Publisher, Series, SeriesPublicationType
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, SeriesRevision


pytestmark = pytest.mark.django_db

NAME = 'Same Name Series'
NEW_NAME = 'New Same Name Series'


@pytest.fixture
def queue_reader(any_indexer):
    """An indexer who may open the queues (indexer.can_reserve)."""
    any_indexer.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    return any_indexer


@pytest.fixture
def pub_types():
    """The three publication types of the wiki, by name."""
    return {name: SeriesPublicationType.objects.get_or_create(
                name=name, defaults={'notes': ''})[0]
            for name in ('book', 'magazine', 'album')}


@pytest.fixture
def series_values(queue_reader, any_country, any_language, pub_types):
    """A function giving the values of a 2026 series of one publisher,
    with the publication type named (None for no type)."""
    publisher = Publisher.objects.create(name='Queue Type Publisher',
                                         country=any_country, year_began=2026)

    def values(type_name, name=NAME):
        return {'name': name, 'year_began': 2026, 'publisher': publisher,
                'country': any_country, 'language': any_language,
                'publication_type': pub_types[type_name] if type_name
                else None}
    return values


def _changeset(user, state=states.OPEN, approver=None):
    """A series changeset of the user in the given state."""
    return Changeset.objects.create(indexer=user, approver=approver,
                                    state=state, change_type=CTYPES['series'])


@pytest.fixture
def make_series(queue_reader, series_values):
    """A function making an existing 2026 series of the given type as the
    site makes it: an added series, approved."""
    def make(type_name):
        revision = SeriesRevision.objects.create(
            changeset=_changeset(queue_reader), **series_values(type_name))
        revision.commit_to_display()
        revision.changeset.state = states.APPROVED
        revision.changeset.save()
        return Series.objects.get(pk=revision.series_id)
    return make


@pytest.fixture
def add_series(queue_reader, series_values):
    """A function making an open change that adds a new 2026 series (no
    series yet) of the given type."""
    def add(type_name):
        return SeriesRevision.objects.create(
            changeset=_changeset(queue_reader),
            **series_values(type_name, name=NEW_NAME))
    return add


def _edit(series, user, state=states.OPEN, approver=None, **changes):
    """A change of an existing series, as the edit link makes it."""
    revision = SeriesRevision.clone(
        data_object=series, changeset=_changeset(user, state, approver))
    if changes:
        for field, value in changes.items():
            setattr(revision, field, value)
        revision.save()
    return revision


def _queue(client, user, url_name='editing'):
    """The queue page as the user sees it, and its queries."""
    client.force_login(user)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse(url_name))
    assert response.status_code == 200
    return response.content.decode(response.charset), queries


def _text(fragment):
    """The text a reader sees in an HTML fragment, spaces normalised."""
    return ' '.join(unescape(re.sub(r'<[^>]+>', ' ', fragment)).split())


def _row(html, changeset):
    """The text of the queue link of one changeset (edit or compare)."""
    urls = (reverse('edit', kwargs={'id': changeset.id}),
            reverse('compare', kwargs={'id': changeset.id}))
    found = [_text(body) for href, body in re.findall(
                 r'<a\b[^>]*href="([^"?]*)[^"]*"[^>]*>(.*?)</a>', html, re.S)
             if href in urls]
    assert len(found) == 1, found
    return found[0]


def test_editing_queue_tells_same_name_series_apart_by_type(
        client, queue_reader, make_series):
    """The request of 2026-12-11: three series with one name, a magazine,
    a book and an album, each in the editing queue; the user wants to
    see which one is the magazine, as "[m]" after the name like the
    search results (wiki Publication_Type, maintainer on #801)."""
    revisions = [_edit(make_series(name), queue_reader)
                 for name in ('magazine', 'book', 'album')]

    html, _ = _queue(client, queue_reader)

    assert [_row(html, r.changeset) for r in revisions] == [
        f'{NAME} [m] (2026 series)',
        f'{NAME} [b] (2026 series)',
        f'{NAME} [a] (2026 series)']
    text = _text(html)
    for tag in ('[m]', '[b]', '[a]'):
        assert text.count(f'{NAME} {tag} (2026 series)') == 1


def test_new_series_shows_its_type(client, queue_reader, add_series):
    """Decisions: a new series (no series yet) shows the type of its
    change, "Name [a] (2026 series)", still marked [ADDED]."""
    revision = add_series('album')

    html, _ = _queue(client, queue_reader)

    assert _row(html, revision.changeset) == (
        f'{NEW_NAME} [a] (2026 series) [ADDED]')


def test_deleted_series_shows_its_type(client, queue_reader, make_series):
    """Decisions: a deletion shows the type of the series it deletes,
    "[m]" for a magazine, still marked [DELETED]."""
    revision = _edit(make_series('magazine'), queue_reader, deleted=True)

    html, _ = _queue(client, queue_reader)

    assert _row(html, revision.changeset) == (
        f'{NAME} [m] (2026 series) [DELETED]')


def test_change_of_type_shows_the_new_type(
        client, queue_reader, make_series, pub_types):
    """Decisions: the type is the one of the open change; a change that
    turns a magazine into a book shows [b]."""
    revision = _edit(make_series('magazine'), queue_reader,
                     publication_type=pub_types['book'])

    html, _ = _queue(client, queue_reader)

    assert _row(html, revision.changeset) == f'{NAME} [b] (2026 series)'


@pytest.mark.parametrize('url_name, state, approved', [
    ('editing', states.OPEN, False),
    ('pending', states.PENDING, False),
    ('reviewing', states.REVIEWING, True),
])
def test_type_in_each_standard_queue(
        client, queue_reader, make_series, url_name, state, approved):
    """Decisions: the Editing, Pending and Reviews queues all show the
    type after the series name (states and approver as show_queue
    filters each queue)."""
    approver = queue_reader if approved else None
    revision = _edit(make_series('magazine'), queue_reader, state=state,
                     approver=approver)

    html, _ = _queue(client, queue_reader, url_name)

    assert _row(html, revision.changeset) == f'{NAME} [m] (2026 series)'


def test_series_without_type_keeps_todays_text(
        client, queue_reader, make_series, add_series):
    """Wiki Publication_Type: the field is optional. Decisions: a series
    without type keeps today's text exactly, no "[]" and no double
    space."""
    edited = _edit(make_series(None), queue_reader)
    added = add_series(None)

    html, _ = _queue(client, queue_reader)

    assert _row(html, edited.changeset) == f'{NAME} (2026 series)'
    assert _row(html, added.changeset) == (
        f'{NEW_NAME} (2026 series) [ADDED]')
    assert '[]' not in _text(html)


def test_changeset_str_has_no_type(queue_reader, make_series, add_series):
    """Decisions: str() of a changeset (mails, Approved, Editor Log) does
    not change: no type tag."""
    edited = _edit(make_series('magazine'), queue_reader)
    added = add_series('album')

    assert str(edited.changeset) == f'{NAME} (2026 series)'
    assert str(added.changeset) == f'{NEW_NAME} (2026 series)'


def test_editing_queue_queries_do_not_grow_with_series_rows(
        client, queue_reader, make_series):
    """Decisions and the speed rule: every request within 1 s on
    production, the queries of a page few and constant in the number of
    rows. One and three changes of existing series, each with a type,
    make the same number of queries."""
    _edit(make_series('magazine'), queue_reader)
    _, one_row = _queue(client, queue_reader)

    for name in ('book', 'album'):
        _edit(make_series(name), queue_reader)
    html, three_rows = _queue(client, queue_reader)

    assert _text(html).count('(2026 series)') == 3
    assert len(three_rows) == len(one_row), (
        [q['sql'] for q in three_rows.captured_queries])


def test_bracket_in_series_name_keeps_the_type_after_the_whole_name(
        client, queue_reader, series_values):
    """Decisions: the tag follows the series name, where
    search_result_name puts it ("Batman [m] (DC) ..."); a name that holds
    a bracket of its own stays whole before the tag."""
    name = 'Same Name (Special Edition) Series'
    added = SeriesRevision.objects.create(
        changeset=_changeset(queue_reader),
        **series_values('magazine', name=name))
    added.commit_to_display()
    added.changeset.state = states.APPROVED
    added.changeset.save()
    edited = _edit(Series.objects.get(pk=added.series_id), queue_reader)

    html, _ = _queue(client, queue_reader)

    assert _row(html, edited.changeset) == f'{name} [m] (2026 series)'


def test_queue_name_without_type_is_todays_name_exactly(
        queue_reader, make_series, add_series):
    """Wiki Publication_Type: the field is optional. Decisions: without a
    type the name in the queue is today's text to the character; the
    page folds runs of spaces, so this reads the name itself."""
    edited = _edit(make_series(None), queue_reader)
    added = add_series(None)

    assert edited.queue_name() == f'{NAME} (2026 series)'
    assert added.queue_name() == f'{NEW_NAME} (2026 series)'
