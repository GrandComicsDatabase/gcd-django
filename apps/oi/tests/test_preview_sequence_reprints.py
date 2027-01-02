"""
The preview of an issue change reads the reprint links, the awards and
the hidden sequence types of all its sequences together, not once for
each sequence, and shows the same reprint links in the same order as
before. The awards it shows for a sequence are those of the story of the
sequence, not those of a story whose id is the id of the revision.
"""

import re
from collections import Counter
from itertools import count
from unittest.mock import patch

import pytest

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Award, CodeNumberType, CreditType, Creator,
                             CreatorNameDetail, Issue, PublisherCodeNumber,
                             ReceivedAward, Reprint, Series, Story,
                             StoryType)
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueRevision, PreviewStory,
                            ReprintRevision, RevisionLock,
                            StoryCreditRevision, StoryRevision)
from apps.oi.tests.test_moved_sequence_reprints import (
  _add_issue, _add_reprint, _add_story, _approved_change, _move_story,
  _reserve_two_issues)
from apps.stddata.models import Date, Script

pytestmark = pytest.mark.django_db

KINDS = ('add', 'edit', 'edit, links')
CSRF = re.compile(rb'(name="csrfmiddlewaretoken" value=")[^"]+"')


class _Change:
    """
    An open change of an issue and the makers of what its sequences need:
    other issues, published stories, sequence revisions and links.
    """

    def __init__(self, issue, changeset, revision, artist):
        """Keep the issue, its change and revision and a credited name."""
        self.issue = issue
        self.changeset = changeset
        self.revision = revision
        self.artist = artist
        self.url = reverse('preview_revision',
                           kwargs={'model_name': 'issue', 'id': revision.pk})
        self.numbers = count(70)
        self.sequences = count(1)

    def other_issue(self, key_date):
        """A published issue of the same series with key_date."""
        number = next(self.numbers)
        return Issue.objects.create(series=self.issue.series,
                                    number=str(number), sort_code=number,
                                    key_date=key_date)

    def story(self, title, issue=None, kind='comic story'):
        """A published story of kind in issue, by default the changed one."""
        return Story.objects.create(
          issue=issue or self.issue, title=title,
          type=StoryType.objects.get(id=STORY_TYPES[kind]),
          sequence_number=next(self.sequences), page_count=1)

    def sequence(self, story=None, title='New sequence', kind='comic story'):
        """
        The revision of story in the change, or of a new sequence, with a
        credit.
        """
        if story is None:
            story_type = StoryType.objects.get(id=STORY_TYPES[kind])
            number = next(self.sequences)
        else:
            story_type, number, title = (story.type, story.sequence_number,
                                         story.title)
        revision = StoryRevision.objects.create(
          changeset=self.changeset, issue=self.issue, story=story,
          sequence_number=number, type=story_type, page_count=1,
          title=title)
        StoryCreditRevision.objects.create(
          changeset=self.changeset, story_revision=revision,
          creator=self.artist,
          credit_type=CreditType.objects.get(id=CREDIT_TYPES['script']))
        return revision

    def approved_link(self, **fields):
        """A published link with fields and its approved revision."""
        revision = _approved_change(self.changeset.indexer, ReprintRevision,
                                    **fields)
        return ReprintRevision.objects.get(id=revision.id).reprint

    def edit_link(self, reprint, **changes):
        """Reserve the published link in the change and change its fields."""
        RevisionLock.objects.create(locked_object=reprint,
                                    changeset=self.changeset)
        revision = ReprintRevision.clone(reprint, changeset=self.changeset)
        for field, value in changes.items():
            setattr(revision, field, value)
        revision.save()
        return revision


@pytest.fixture
def artist():
    """An artist with an official name, for the credits of the sequences."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    for name, id in CREDIT_TYPES.items():
        CreditType.objects.get_or_create(
          id=id, defaults={'name': name, 'sort_code': id})
    creator = Creator.objects.create(
      gcd_official_name='Some Artist', sort_name='Artist, Some',
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    return CreatorNameDetail.objects.create(
      name='Some Artist', sort_name='Artist, Some', creator=creator,
      is_official_name=True, in_script=script)


@pytest.fixture
def editor(client, any_indexer):
    """A superuser who is logged in and shows every sequence type."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.issue_detail = 2
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture
def change(editor, any_added_issue, any_indexer, artist):
    """An open change of an issue, made by the editor."""
    changeset = Changeset.objects.create(state=states.OPEN,
                                         indexer=any_indexer,
                                         change_type=CTYPES['issue'])
    revision = IssueRevision.clone(any_added_issue, changeset=changeset)
    return _Change(any_added_issue, changeset, revision, artist)


def _get(client, url):
    """The page at url with its CSRF token masked, and its statements."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return CSRF.sub(rb'\1TOKEN"', response.content), list(queries)


def _legacy(client, url):
    """The page at url read without the batches of the preview."""
    with patch.object(PreviewStory, 'prepare_reprints',
                      staticmethod(lambda stories: None)), \
         patch.object(PreviewStory, 'prepare_awards',
                      staticmethod(lambda stories: None), create=True):
        return _get(client, url)


def _shape(sql):
    """A statement without its values, to compare statements by kind."""
    sql = re.sub(r"'[^']*'", "?", sql)
    sql = re.sub(r'`s\w+_x\d+`', '`savepoint`', sql)
    sql = re.sub(r'\b\d+\b', '?', sql)
    return re.sub(r'IN \((\?(, )?)+\)', 'IN (...)', sql)


def _fill(change, kind, numbers):
    """
    Add one sequence per number with a credit, a link from a whole issue
    and a link to a whole issue: a new sequence (add), a published one
    (edit), or a published one whose link from an issue the change edits
    (edit, links). The issues of both links have one active publisher
    code, which their names show, and one deleted, which they do not show.
    """
    source = change.other_issue('1950-01-00')
    reprinted_in = change.other_issue('1960-01-00')
    publisher_code, _ = CodeNumberType.objects.get_or_create(
      pk=1, defaults={'name': 'Publisher code'})
    for issue, code in ((source, 'SRC-1950'), (reprinted_in, 'RIN-1960')):
        PublisherCodeNumber.objects.create(
          issue=issue, number_type=publisher_code, number=code)
        PublisherCodeNumber.objects.create(
          issue=issue, number_type=publisher_code, number='OLD-' + code,
          deleted=True)
    for number in numbers:
        if kind == 'add':
            revision = change.sequence(title='Sequence %d' % number)
            ReprintRevision.objects.create(
              changeset=change.changeset, origin_issue=source,
              target_revision=revision, target_issue=change.issue,
              notes='link note %d' % number)
            ReprintRevision.objects.create(
              changeset=change.changeset, origin_revision=revision,
              origin_issue=change.issue, target_issue=reprinted_in,
              notes='reprinted note %d' % number)
            continue
        story = change.story('Sequence %d' % number)
        reprint = change.approved_link(origin_issue=source, target=story,
                                       target_issue=change.issue,
                                       notes='link note %d' % number)
        change.approved_link(origin=story, origin_issue=change.issue,
                             target_issue=reprinted_in,
                             notes='reprinted note %d' % number)
        change.sequence(story)
        if kind == 'edit, links':
            change.edit_link(reprint, notes='edited note %d' % number)


def _outside_characters(queries):
    """
    The statements that do not read the character revisions of a sequence:
    the preview reads those for each sequence, and their batch is the
    subject of #1171. With #1171 merged, the counts are equal also with
    these statements; the change that merges second removes this filter.
    """
    return [q for q in queries
            if 'FROM `oi_story_character_revision`' not in q['sql']]


@pytest.mark.parametrize('kind', KINDS)
def test_preview_runs_the_same_statements_for_two_and_five_sequences(
        client, change, kind):
    """
    The preview of two and of five sequences, each with a credit, a link
    from an issue and a link to an issue, runs the same statements, apart
    from the character revisions, which #1171 reads together. A first
    request fills the caches of the content types.
    """
    _fill(change, kind, range(2))
    _get(client, change.url)
    small, small_queries = _get(client, change.url)
    _fill(change, kind, range(2, 5))
    large, large_queries = _get(client, change.url)

    assert b'link note 1' in small or b'edited note 1' in small
    assert b'Sequence 4' in large and b'Sequence 4' not in small
    grown = Counter(_shape(q['sql'])
                    for q in _outside_characters(large_queries))
    grown.subtract(Counter(_shape(q['sql'])
                           for q in _outside_characters(small_queries)))
    assert {sql: n for sql, n in grown.items() if n} == {}


@pytest.mark.parametrize('kind', KINDS)
def test_preview_shows_what_it_showed_without_the_batches(
        client, change, kind):
    """
    The links, counts and notes of the sequences, and the issue names of
    the links with their active publisher code, are those that the reads
    of each sequence give.
    """
    _fill(change, kind, range(3))

    body, _ = _get(client, change.url)
    legacy, _ = _legacy(client, change.url)

    assert body == legacy
    note = b'edited note' if kind == 'edit, links' else b'link note'
    assert body.count(note) == 3
    assert body.count(b'reprinted note') == 3
    assert body.count(b'Reprints (2)') == 3
    assert body.count(b'(SRC-1950)') == 3
    assert body.count(b'(RIN-1960)') == 3
    assert b'OLD-' not in body


def _ordered_links(change):
    """
    A story with links to and from four issues: the key dates go against
    the order in which the issues were made, and two links come from the
    same issue and two go to the same issue.
    """
    issues = [change.other_issue(key_date) for key_date in
              ('1953-01-00', '1952-01-00', '1951-01-00', '1950-01-00')]
    story = change.story('Story with ordered links')
    for position, issue in enumerate(issues):
        change.approved_link(origin_issue=issue, target=story,
                             target_issue=change.issue,
                             notes='from note %d' % position)
        change.approved_link(origin=story, origin_issue=change.issue,
                             target_issue=issue,
                             notes='in note %d' % position)
    same = issues[1]
    for position in (4, 5):
        change.approved_link(origin_issue=same, target=story,
                             target_issue=change.issue,
                             notes='from note %d' % position)
        change.approved_link(origin=story, origin_issue=change.issue,
                             target_issue=same,
                             notes='in note %d' % position)
    return story


# The key dates first, then the links of one issue in the order they were
# made.
ORDER = [3, 2, 1, 4, 5, 0]


@pytest.mark.parametrize('locked', (False, True))
def test_preview_keeps_the_order_of_the_reprint_links(client, change,
                                                      locked):
    """
    The links of a sequence are ordered by the key date of the other
    issue, then in the order they were made; also when a lock of the
    change on one link makes the preview read the revisions of the links.
    """
    story = _ordered_links(change)
    change.sequence(story)
    if locked:
        RevisionLock.objects.create(locked_object=story.from_reprints.first(),
                                    changeset=change.changeset)

    body, _ = _get(client, change.url)

    for direction in (b'from', b'in'):
        notes = [b'%s note %d' % (direction, n) for n in ORDER]
        positions = [body.index(note) for note in notes]
        assert positions == sorted(positions), direction
    # Each link from an issue counts, the links to one issue count once.
    shown = story.from_reprints.count() + len(set(
      story.to_reprints.values_list('target_issue_id', flat=True)))
    assert body.count(b'Reprints (%d)' % shown) == 1


def test_preview_shows_links_of_each_branch_as_before(client, change):
    """
    The link cases of an issue change show the links as the reads of each
    sequence do: an edited link with its previous revision, a deleted
    one, a link added to a published sequence, the link of another
    approved change kept next to them, a lock of the change on one link,
    a link added in another open change and a new sequence with a link.
    """
    other = change.other_issue('1950-01-00')
    target = change.story('Linked story', issue=other)
    edited = change.story('Edited and kept links')
    change.approved_link(origin=edited, origin_issue=change.issue,
                         target=target, target_issue=other,
                         notes='kept approved note')
    link = change.approved_link(origin_issue=other, target=edited,
                                target_issue=change.issue,
                                notes='old edited note')
    change.edit_link(link, notes='new edited note')
    change.sequence(edited)

    deleted = change.story('Deleted link')
    link = change.approved_link(origin_issue=other, target=deleted,
                                target_issue=change.issue,
                                notes='deleted link note')
    change.edit_link(link, deleted=True)
    change.sequence(deleted)

    added = change.story('Link added to a published sequence')
    ReprintRevision.objects.create(
      changeset=change.changeset, origin=added, origin_issue=change.issue,
      target=target, target_issue=other, notes='added link note')
    change.sequence(added)

    locked = change.story('Locked link')
    link = change.approved_link(origin=locked, origin_issue=change.issue,
                                target_issue=other,
                                notes='locked approved note')
    change.approved_link(origin_issue=other, target=locked,
                         target_issue=change.issue,
                         notes='unlocked direction note')
    RevisionLock.objects.create(locked_object=link,
                                changeset=change.changeset)
    change.sequence(locked)

    foreign = change.story('Link added in another change')
    foreign_change = Changeset.objects.create(
      state=states.PENDING, indexer=change.changeset.indexer,
      change_type=CTYPES['reprint'])
    ReprintRevision.objects.create(
      changeset=foreign_change, origin_issue=other, target=foreign,
      target_issue=change.issue, notes='foreign added note')
    change.approved_link(origin=foreign, origin_issue=change.issue,
                         target_issue=other, notes='foreign kept note')
    change.sequence(foreign)

    new = change.sequence(title='New sequence with links')
    ReprintRevision.objects.create(
      changeset=change.changeset, origin_issue=other, target_revision=new,
      target_issue=change.issue, notes='new sequence from note')
    ReprintRevision.objects.create(
      changeset=change.changeset, origin_revision=new,
      origin_issue=change.issue, target=target, target_issue=other,
      notes='new sequence in note')

    body, _ = _get(client, change.url)
    legacy, _ = _legacy(client, change.url)

    assert body == legacy
    for note in (b'kept approved note', b'new edited note',
                 b'added link note', b'locked approved note',
                 b'unlocked direction note', b'foreign kept note',
                 b'new sequence from note', b'new sequence in note'):
        assert note in body, note
    for note in (b'old edited note', b'deleted link note',
                 b'foreign added note'):
        assert note not in body, note


def test_preview_shows_links_of_a_moved_sequence_as_before(
        client, editor, any_added_issue):
    """
    A sequence moved in from the other issue of a two issue change is
    linked by its revision only; it shows its links as before.
    """
    indexer = editor
    issue_b = _add_issue(any_added_issue, indexer, '43')
    issue_c = _add_issue(issue_b, indexer, '44')
    moved = _add_story(any_added_issue, indexer, 0, 'Moved Story')
    _add_story(issue_b, indexer, 0, 'Story In B')
    origin = _add_story(issue_c, indexer, 0, 'Origin Story')
    target = _add_story(issue_c, indexer, 1, 'Target Story')
    _add_reprint(indexer, origin, moved)
    _add_reprint(indexer, moved, target)
    changeset = _reserve_two_issues(client, {'issue_a': any_added_issue,
                                             'issue_b': issue_b})
    _move_story(client, changeset, moved, issue_b)
    url = reverse('preview_revision', kwargs={
      'model_name': 'issue',
      'id': changeset.issuerevisions.get(issue=issue_b).id})

    body, _ = _get(client, url)
    legacy, _ = _legacy(client, url)

    assert body == legacy
    for story in (origin, target):
        link = '%s#%d' % (issue_c.get_absolute_url(), story.id)
        assert body.count(link.encode()) == 1


def test_preview_orders_links_of_one_key_date_by_series_and_sort_code(
        client, change):
    """
    Links from issues with the same key date are in the order of
    show_reprints: by the series of the other issue (its sort name), then
    by the sort code of the issue; not in the order the issues were made.
    """
    later = change.issue.series
    later.sort_name = 'Zeta Series'
    later.save()
    earlier = Series.objects.get(id=later.id)
    earlier.pk = None
    earlier.name = earlier.sort_name = 'Alpha Series'
    earlier.save()
    story = change.story('Story with links of one key date')
    for position, (series, number) in enumerate(
            ((later, 92), (later, 91), (earlier, 93))):
        issue = Issue.objects.create(series=series, number=str(number),
                                     sort_code=number, key_date='1950-01-00')
        change.approved_link(origin_issue=issue, target=story,
                             target_issue=change.issue,
                             notes='date note %d' % position)
    change.sequence(story)

    body, _ = _get(client, change.url)
    legacy, _ = _legacy(client, change.url)

    assert body == legacy
    positions = [body.index(b'date note %d' % n) for n in (2, 1, 0)]
    assert positions == sorted(positions)


def test_preview_shows_published_links_locked_by_another_change(
        client, change):
    """
    Only a lock of the change itself makes the preview read the link
    revisions of a sequence, as from_reprints_oi does. A published link
    made before link revisions existed has none; a lock of another change
    on it leaves it shown.
    """
    other = change.other_issue('1950-01-00')
    story = change.story('Story with a link locked elsewhere')
    link = Reprint.objects.create(origin_issue=other, target=story,
                                  target_issue=change.issue,
                                  notes='old link note')
    foreign = Changeset.objects.create(
      state=states.OPEN, indexer=change.changeset.indexer,
      change_type=CTYPES['reprint'])
    RevisionLock.objects.create(locked_object=link, changeset=foreign)
    change.sequence(story)

    body, _ = _get(client, change.url)
    legacy, _ = _legacy(client, change.url)

    assert body == legacy
    assert body.count(b'old link note') == 1


def test_preview_counts_the_ad_links_of_a_comics_form_ad(client, change):
    """
    A comics-form ad sequence counts its link to an ad, as
    Story.reprint_count does; a comic story does not count its link to
    the same ad.
    """
    ad_issue = change.other_issue('1952-01-00')
    ad = change.story('Ad destination', issue=ad_issue, kind='ad')
    for title, kind in (('Comics-form ad sequence', 'comics-form ad'),
                        ('Comic story sequence', 'comic story')):
        story = change.story(title, kind=kind)
        change.approved_link(origin=story, origin_issue=change.issue,
                             target=ad, target_issue=ad_issue,
                             notes='%s ad note' % kind)
        change.sequence(story)

    body, _ = _get(client, change.url)
    legacy, _ = _legacy(client, change.url)

    assert body == legacy
    assert b'comics-form ad ad note' in body
    assert body.count(b'Reprints (1)') == 1


def test_preview_gives_every_sequence_its_links_in_batches(change):
    """
    prepare_reprints reads the sequences in batches of
    reprint_batch_size. With batches of 2, each of 5 sequences gets the
    links that from_reprints_oi and to_reprints_oi give it with
    preview=True.
    """
    _fill(change, 'edit, links', range(5))
    revisions = list(StoryRevision.objects.filter(
      changeset=change.changeset).order_by('id'))
    stories = [PreviewStory.init(revision) for revision in revisions]
    assert hasattr(PreviewStory, 'reprint_batch_size')

    with patch.object(PreviewStory, 'reprint_batch_size', 2):
        PreviewStory.prepare_reprints(stories)

    assert len(stories) == 5
    for story, revision in zip(stories, revisions):
        rows = story.__dict__.get('_preview_reprint_rows')
        assert rows is not None, revision.title
        assert [list(rows[0]), list(rows[1])] == [
          list(revision.from_reprints_oi(preview=True)),
          list(revision.to_reprints_oi(preview=True))], revision.title
        assert rows[0][0].notes.startswith('edited note'), revision.title


def _link_reads(change, size):
    """
    The statements on oi_reprint_revision of prepare_reprints for the
    sequences of change, read in batches of size sequences.
    """
    revisions = StoryRevision.objects.filter(
      changeset=change.changeset).order_by('id')
    stories = [PreviewStory.init(revision) for revision in revisions]
    with patch.object(PreviewStory, 'reprint_batch_size', size), \
         CaptureQueriesContext(connection) as queries:
        PreviewStory.prepare_reprints(stories)
    return [query['sql'] for query in queries
            if 'FROM `oi_reprint_revision`' in query['sql']]


def test_preview_reads_the_links_once_for_each_batch(change):
    """
    prepare_reprints reads the links of at most reprint_batch_size
    sequences with one set of statements: 5 sequences in batches of 2
    are 3 batches, so they make 3 times the reads of one batch of 5.
    """
    _fill(change, 'edit, links', range(5))
    assert hasattr(PreviewStory, 'reprint_batch_size')

    one_batch = _link_reads(change, 5)
    three_batches = _link_reads(change, 2)

    assert one_batch
    assert len(three_batches) == 3 * len(one_batch)


def _award(story, name):
    """An award named name received by story."""
    award = Award.objects.get_or_create(name='Test Award', notes='')[0]
    ReceivedAward.objects.create(recipient=story, award=award,
                                 award_name=name, award_year=1990, notes='')


def test_preview_shows_the_awards_of_the_story_of_the_sequence(
        client, change):
    """
    The preview shows the award of the story of a sequence, and not the
    award of a published story whose id is the id of the revision.
    """
    own = change.story('Story with its own award')
    revision = change.sequence(own)
    while revision.id == own.id:
        revision.delete()
        revision = change.sequence(own)
    unrelated = Story.objects.filter(id=revision.id).first()
    if unrelated is None:
        unrelated = Story.objects.create(
          id=revision.id, issue=change.other_issue('1950-01-00'),
          title='Unrelated story', page_count=1, sequence_number=1,
          type=StoryType.objects.get(id=STORY_TYPES['comic story']))
    _award(unrelated, 'Unrelated Award Marker')
    _award(own, 'Own Award Marker')

    body, _ = _get(client, change.url)

    assert b'Own Award Marker' in body
    assert b'Unrelated Award Marker' not in body


def test_preview_shows_no_award_for_a_new_sequence(client, change):
    """
    A new sequence has no story and no award, also when a published
    story has the id of its revision.
    """
    revision = change.sequence(title='New sequence without awards')
    unrelated = Story.objects.filter(id=revision.id).first()
    if unrelated is None:
        unrelated = Story.objects.create(
          id=revision.id, issue=change.other_issue('1950-01-00'),
          title='Unrelated story', page_count=1, sequence_number=1,
          type=StoryType.objects.get(id=STORY_TYPES['comic story']))
    _award(unrelated, 'Unrelated Award Marker')

    body, _ = _get(client, change.url)

    assert b'New sequence without awards' in body
    assert b'Unrelated Award Marker' not in body


def test_preview_hides_the_deleted_awards_of_the_story(client, change):
    """
    The preview shows the awards of the story of a sequence that are not
    deleted, as Story.active_awards does. The revision has another id
    than the story, so the awards of a story whose id is the id of the
    revision cannot pass for them.
    """
    story = change.story('Story with a deleted award')
    revision = change.sequence(story)
    while revision.id == story.id:
        revision.delete()
        revision = change.sequence(story)
    _award(story, 'Kept Award Marker')
    _award(story, 'Deleted Award Marker')
    ReceivedAward.objects.filter(award_name='Deleted Award Marker')\
        .update(deleted=True)

    body, _ = _get(client, change.url)
    legacy, _ = _legacy(client, change.url)

    assert body == legacy
    assert b'Kept Award Marker' in body
    assert b'Deleted Award Marker' not in body


# The reads of the links in the order of show_reprints, and of the awards.
ORDERED_READS = re.compile(
  r'FROM `(gcd_reprint|oi_reprint_revision)`.* ORDER BY \S+`key_date` ASC'
  r'|FROM `(gcd_received_award)`.* ORDER BY ')


def test_preview_orders_the_links_and_awards_by_id_last(client, change):
    """
    Every order is unique (order_by(..., 'id')): the statements of the
    preview that read the links and the awards of the sequences end their
    order with the id. So links or awards that are equal on every earlier
    key come in the order of their ids. Without the id, MySQL is free to
    give such rows in any order, and that order can also be the order of
    the ids; so the test reads the statements, not the page.
    """
    _fill(change, 'edit, links', range(2))

    _, queries = _get(client, change.url)

    ordered = {}
    for query in queries:
        match = ORDERED_READS.search(query['sql'])
        if match:
            table = match.group(1) or match.group(2)
            ordered.setdefault(table, []).append(query['sql'])
    assert set(ordered) == {'gcd_reprint', 'oi_reprint_revision',
                            'gcd_received_award'}
    for table, statements in ordered.items():
        for sql in statements:
            assert sql.endswith(' `%s`.`id` ASC' % table), sql
    for sql in ordered['gcd_received_award']:
        assert sql.endswith('ORDER BY `gcd_received_award`.`award_year` ASC,'
                            ' `gcd_received_award`.`id` ASC'), sql


def _hidden_type_reads(queries):
    """The statements that read the hidden sequence types of the user."""
    return [q['sql'] for q in queries
            if 'gcd_indexer_no_show_sequences' in q['sql']]


@pytest.mark.parametrize('page', ('preview', 'issue'))
def test_hidden_sequence_types_are_read_once(client, change, page):
    """
    The issue page and its preview read the sequence types that the user
    hides once, for two and for five sequences.
    """
    indexer = change.changeset.indexer.indexer
    indexer.no_show_sequences.set(
      [StoryType.objects.get(id=STORY_TYPES['ad'])])
    url = change.url if page == 'preview' else \
        change.issue.get_absolute_url()
    for number in range(2):
        change.sequence(change.story('Shown sequence %d' % number))
    _, small = _get(client, url)
    for number in range(2, 5):
        change.sequence(change.story('Shown sequence %d' % number))
    body, large = _get(client, url)

    assert b'Shown sequence 4' in body
    assert len(_hidden_type_reads(large)) == len(_hidden_type_reads(small))
    assert len(_hidden_type_reads(large)) <= 2


@pytest.mark.parametrize('page', ('preview', 'issue'))
def test_hidden_sequence_types_stay_hidden(client, change, page):
    """
    The entry in the table of contents of a sequence of a type the user
    hides shows all sequences. The issue page leaves the sequence out,
    the preview shows it, as it shows all sequence types; the other
    sequences stay as they are.
    """
    indexer = change.changeset.indexer.indexer
    indexer.issue_detail = 1
    indexer.save()
    indexer.no_show_sequences.set(
      [StoryType.objects.get(id=STORY_TYPES['letters_page'])])
    shown = change.story('Visible comic marker')
    hidden = change.story('Hidden letters marker', kind='letters_page')
    for story in (shown, hidden):
        change.sequence(story)
    if page == 'preview':
        url = change.url
        shown_id, hidden_id = (StoryRevision.objects.get(story=story).id
                               for story in (shown, hidden))
    else:
        url = change.issue.get_absolute_url()
        shown_id, hidden_id = shown.id, hidden.id

    body, _ = _get(client, url)

    assert re.search(rb'href="\?issue_detail=2#%d"' % hidden_id, body)
    assert re.search(rb'href="#%d"' % shown_id, body)
    shown_in_body = 1 if page == 'preview' else 0
    assert body.count(b'<a name="%d"></a>' % hidden_id) == shown_in_body
    assert body.count(b'<a name="%d"></a>' % shown_id) == 1
