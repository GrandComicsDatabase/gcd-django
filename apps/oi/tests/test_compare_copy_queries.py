"""
The Compare & Copy page of a sequence reads the credits, characters,
groups, universes and feature names of the two sequences that it compares,
and those of the previous revision of the target, together: its statements
do not grow with them, and it still shows each of them.
"""

import importlib
import re
from html import unescape

import pytest

from django.contrib.auth.models import Group as UserGroup
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse

from apps.gcd.models import (Character, CharacterNameDetail, Creator,
                             CreatorNameDetail, CreditType, Feature,
                             FeatureNameDetail, FeatureType, Group,
                             GroupNameDetail, Multiverse, Story, StoryType,
                             Universe)
from apps.oi.models import (Changeset, StoryCharacterRevision,
                            StoryCreditRevision, StoryGroupRevision,
                            StoryRevision)
from apps.oi.views import _do_reserve
from apps.stddata.models import Date, Script

# the numbers of credits, characters and groups of the sequences
SIZES = (1, 5, 50)
TAG = re.compile(r'<[^>]+>')
# what each sequence shows of the items with a number
LABELS = ('Writer %d of %s', 'Hero %d of %s', 'Solo %d of %s',
          'Group %d of %s', 'Universe %d of %s', 'Feature %d of %s')


@pytest.fixture
def editor(any_indexer):
    """An editor who can reserve and approve changes of issues."""
    # promotions of the indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        UserGroup.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    return any_indexer


def _text(response):
    """The text of a page, without tags, its spaces collapsed."""
    return ' '.join(unescape(TAG.sub(' ', response.content.decode()))
                    .split())


def _name(model, names, field, label, language):
    """The official name of a new character or group."""
    item = model.objects.create(name=label, sort_name=label,
                                disambiguation='', language=language,
                                description='', notes='')
    return names.objects.create(name=label, sort_name=label,
                                is_official_name=True, **{field: item})


def _fill(revision, side, size, language):
    """
    Give the sequence revision size script credits, each of its own
    creator, size groups, size characters, each in one of the groups,
    size characters without a group, size universes of one multiverse
    and size feature names, each of its own feature, all named with their
    number and side.
    """
    script = CreditType.objects.get_or_create(
      id=1, defaults={'name': 'script', 'sort_code': 1})[0]
    Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    for number in range(size):
        writer, hero, solo, group, universe, feature = (
          label % (number, side) for label in LABELS)
        creator = Creator.objects.create(
          gcd_official_name=writer, birth_date=Date.objects.create(),
          death_date=Date.objects.create())
        StoryCreditRevision.objects.create(
          changeset=revision.changeset, story_revision=revision,
          credit_type=script, creator=CreatorNameDetail.objects.create(
            name=writer, sort_name=writer, creator=creator,
            is_official_name=True))
        group_name = _name(Group, GroupNameDetail, 'group', group,
                           language)
        StoryGroupRevision.objects.create(
          changeset=revision.changeset, story_revision=revision, notes='',
          group_name=group_name)
        for character in (hero, solo):
            appearance = StoryCharacterRevision.objects.create(
              changeset=revision.changeset, story_revision=revision,
              notes='', character=_name(Character, CharacterNameDetail,
                                        'character', character, language))
            if character == hero:
                appearance.group_name.add(group_name)
        universe = Universe.objects.create(
          name=universe, designation='', year_first_published=1950,
          description='', notes='')
        if number == 0:
            verse = Multiverse.objects.create(name='Multiverse of %s' % side,
                                              mainstream=universe)
        universe.verse = verse
        universe.save()
        revision.universe.add(universe)
        feature_type = FeatureType.objects.get_or_create(
          id=1, defaults={'name': 'Character'})[0]
        revision.feature_name.add(FeatureNameDetail.objects.create(
          name=feature, sort_name=feature, is_official_name=True,
          feature=Feature.objects.create(
            name=feature, sort_name=feature, genre='humor',
            language=language, feature_type=feature_type,
            year_first_published=1950, description='', notes='')))


def _sequence(changeset, issue, number, side, size, language):
    """A new sequence revision of issue in changeset, filled."""
    revision = StoryRevision.objects.create(
      changeset=changeset, issue=issue,
      type=StoryType.objects.get(name='comic story'),
      sequence_number=number, page_count=1, no_colors=True,
      no_editing=True)
    _fill(revision, side, size, language)
    return revision


def _approve(changeset, editor):
    """Submit, assign and approve changeset, as the site does."""
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=editor, notes='')
    Changeset.objects.get(id=changeset.id).approve(notes='')


def _pages(editor, issue, language, kind, route, sizes=SIZES):
    """
    For each of sizes the address of a Compare & Copy page and the size.
    An approved change gives issue a source sequence for each size, and
    with kind 'edit' also a target sequence; then the editor reserves the
    issue. With kind 'add' the open change adds the target sequences. The
    page compares the target with the approved source sequence (route
    'story') or with its revision in the open change (route 'revision').
    """
    changeset = _do_reserve(editor, issue, 'issue')
    for position, size in enumerate(sizes):
        _sequence(changeset, issue, 2 * position, 'Source', size, language)
        if kind == 'edit':
            _sequence(changeset, issue, 2 * position + 1, 'Target', size,
                      language)
    _approve(changeset, editor)
    changeset = _do_reserve(editor, issue, 'issue')
    pages = []
    for position, size in enumerate(sizes):
        if kind == 'edit':
            target = changeset.storyrevisions.get(
              sequence_number=2 * position + 1)
        else:
            target = _sequence(changeset, issue, 2 * position + 1, 'Target',
                               size, language)
        if route == 'story':
            source = Story.objects.get(issue=issue,
                                       sequence_number=2 * position)
            url = reverse('compare_stories_copy',
                          kwargs={'story_revision_id': target.id,
                                  'story_id': source.id})
        else:
            source = changeset.storyrevisions.get(
              sequence_number=2 * position)
            url = reverse('compare_revisions_copy',
                          kwargs={'story_revision_id': target.id,
                                  'other_revision_id': source.id})
        pages.append((url, size))
    return pages


@pytest.mark.django_db
@pytest.mark.parametrize('route', ['story', 'revision'])
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_compare_and_copy_reads_do_not_grow(client, editor, any_added_issue,
                                            any_language, kind, route):
    """
    The Compare & Copy page of sequences with 50 credits, characters,
    groups, universes and feature names makes as many statements as that
    of sequences with 1 or 5. With kind 'edit' the feature names of target
    and source differ, so the comparison of the genre also reads those of
    the previous revision of the target.
    """
    pages = _pages(editor, any_added_issue, any_language, kind, route)
    client.force_login(editor)
    counts = []
    for url, size in pages:
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url)
        assert response.status_code == 200
        counts.append(len(queries))
    assert counts == [counts[0]] * len(SIZES)


@pytest.mark.django_db
@pytest.mark.parametrize('route', ['story', 'revision'])
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_compare_and_copy_shows_every_item(client, editor, any_added_issue,
                                           any_language, kind, route):
    """
    The Compare & Copy page shows each credit, each character, in its
    group or alone, each group, each universe and each feature name of
    the source and of the target sequence.
    """
    pages = _pages(editor, any_added_issue, any_language, kind, route,
                   sizes=SIZES[:2])
    client.force_login(editor)
    for url, size in pages:
        text = _text(client.get(url))
        missing = [label % (number, side) for side in ('Source', 'Target')
                   for number in range(size) for label in LABELS
                   if label % (number, side) not in text]
        assert missing == []


# the module of the diff library, whose clock gives each diff of a field
# one second
DIFF_MODULE = importlib.import_module('diff_match_patch.diff_match_patch')
# the old and the new value of a field in its row of the page
CELLS = re.compile(r'<td class="pe-1">(.*?)</td>\s*'
                   r'<td class="pe-1">(.*?)</td>', re.S)
# a mark of the page, its kind and what it holds
MARK = re.compile(r"<span class='(added|deleted)'>((?:(?!</span>).)*)"
                  r"</span>", re.S)


class _SlowClock:
    """
    A clock for the diff library that moves on 0.01 s at each look, so
    that its limit of one second for a diff is reached after 100 looks,
    on a fast machine as on a slow one.
    """

    def __init__(self):
        """Start the clock at zero."""
        self.now = 0.0

    def time(self):
        """The time of the clock, 0.01 s later than at the last look."""
        self.now += 0.01
        return self.now


class _CountedReads:
    """
    A field of StoryCharacterRevision that counts how often the field is
    read on an appearance, and gives the reads to the field itself.
    """

    def __init__(self, descriptor):
        """Count the reads of the field of descriptor."""
        self.descriptor = descriptor
        self.reads = 0

    def __get__(self, instance, owner=None):
        """Count a read on an appearance, then read the field."""
        if instance is not None:
            self.reads += 1
        return self.descriptor.__get__(instance, owner)

    def __set__(self, instance, value):
        """Set the field, as the field itself does."""
        self.descriptor.__set__(instance, value)

    def __getattr__(self, name):
        """The other attributes of the field, used by the prefetches."""
        return getattr(self.descriptor, name)


def _cells(content, field):
    """The old and the new value of field in the Compare & Copy page."""
    row = re.search(r'value="%s">(.*?)</tr>' % field, content, re.S)
    return CELLS.search(row.group(1)).groups()


@pytest.mark.django_db
def test_compare_and_copy_marks_each_name(client, editor, any_added_issue,
                                          any_language, monkeypatch):
    """
    The Compare & Copy page of two sequences with 50 credits, characters
    and groups of other names marks the names one by one in the script
    credits and in the characters, also where the diff library takes all
    of its one second for a field: each name keeps its unchanged words
    outside the marks, and no mark holds a whole link.
    """
    pages = _pages(editor, any_added_issue, any_language, 'add', 'story',
                   sizes=(50,))
    client.force_login(editor)
    monkeypatch.setattr(DIFF_MODULE, 'time', _SlowClock())
    content = client.get(pages[0][0]).content.decode()
    for field, labels in (('script', ('Writer %d of',)),
                          ('characters', ('Hero %d of', 'Solo %d of',
                                          'Group %d of'))):
        old, new = _cells(content, field)
        for value in (old, new):
            assert [mark for kind, mark in MARK.findall(value)
                    if '<a ' in mark] == []
            unmarked = MARK.sub('', value)
            missing = [label % number for label in labels
                       for number in range(50)
                       if label % number not in unmarked]
            assert missing == []


@pytest.mark.django_db
def test_compare_and_copy_marks_a_renamed_character(
        client, editor, any_added_issue, any_language):
    """
    A character of a sequence with 50 characters, given another name of
    it in the open change, is marked letter by letter as before: the
    letters of the old name that went, and those of the new name that
    came, and nothing else of the characters.
    """
    changeset = _do_reserve(editor, any_added_issue, 'issue')
    _sequence(changeset, any_added_issue, 0, 'Source', 50, any_language)
    _approve(changeset, editor)
    changeset = _do_reserve(editor, any_added_issue, 'issue')
    target = changeset.storyrevisions.get(sequence_number=0)
    appearance = target.story_character_revisions.get(
      character__name='Hero 7 of Source')
    appearance.character = CharacterNameDetail.objects.create(
      name='Hero 7 of Sauce', sort_name='Hero 7 of Sauce',
      is_official_name=False, character=appearance.character.character)
    appearance.save()
    source = Story.objects.get(issue=any_added_issue, sequence_number=0)
    client.force_login(editor)
    url = reverse('compare_stories_copy',
                  kwargs={'story_revision_id': target.id,
                          'story_id': source.id})
    content = client.get(url).content.decode()
    old, new = _cells(content, 'characters')
    assert MARK.findall(old) == [('deleted', 'our')]
    assert 'Hero 7 of S<span class=\'deleted\'>our</span>ce' in old
    assert MARK.findall(new) == [('added', 'au')]
    assert 'Hero 7 of S<span class=\'added\'>au</span>ce' in new


def _reads_on_pages(client, editor, issue, language, monkeypatch, field):
    """
    The reads of field on the appearances of the two sequences while the
    Compare & Copy page of sequences with 5 and with 50 credits,
    characters and groups is made, for each of the two sizes.
    """
    pages = _pages(editor, issue, language, 'add', 'story', sizes=(5, 50))
    client.force_login(editor)
    counted = _CountedReads(vars(StoryCharacterRevision)[field])
    monkeypatch.setattr(StoryCharacterRevision, field, counted)
    reads = []
    for url, size in pages:
        counted.reads = 0
        assert client.get(url).status_code == 200
        reads.append(counted.reads)
    return reads


@pytest.mark.django_db
def test_compare_and_copy_reads_group_names_once(
        client, editor, any_added_issue, any_language, monkeypatch):
    """
    The group names of each appearance are read a few times for the
    page, not again for each group of the sequence: with ten times the
    groups and characters, the page reads them at most twelve times as
    often.
    """
    few, many = _reads_on_pages(client, editor, any_added_issue,
                                any_language, monkeypatch, 'group_name')
    assert many <= 12 * few


@pytest.mark.django_db
def test_compare_and_copy_reads_characters_once(
        client, editor, any_added_issue, any_language, monkeypatch):
    """
    The character of each appearance is read a few times for the page,
    not again for each other appearance of its universe when its civilian
    identities are looked for: with ten times the characters, the page
    reads them at most twelve times as often.
    """
    few, many = _reads_on_pages(client, editor, any_added_issue,
                                any_language, monkeypatch, 'character')
    assert many <= 12 * few


# a statement that reads the rows of some sequence revisions in the table
# of their characters or groups, or of their feature logos, story arcs or
# universes: the table and the ids of the revisions
LIST_READ = re.compile(
  r'`(oi_story_character_revision|oi_story_group_revision)`'
  r'\.`story_revision_id` IN \(([^)]*)\)'
  r'|`(oi_story_revision_(?:feature_logo|story_arc|universe))`'
  r'\.`storyrevision_id` IN \(([^)]*)\)')


@pytest.mark.django_db
@pytest.mark.parametrize('route', ['story', 'revision'])
def test_compare_and_copy_skips_lists_of_previous_revisions(
        client, editor, any_added_issue, any_language, route):
    """
    The Compare & Copy page compares the target with the source, not with
    the previous revisions of the two, so it does not read the characters,
    groups, feature logos, story arcs and universes of those previous
    revisions; of them it reads the feature names, for the comparison of
    the genre, and the previous revision of each appearance.
    """
    url = _pages(editor, any_added_issue, any_language, 'edit', route,
                 sizes=(5,))[0][0]
    kwargs = resolve(url).kwargs
    compared = [StoryRevision.objects.get(id=kwargs['story_revision_id'])]
    if 'other_revision_id' in kwargs:
        compared.append(
          StoryRevision.objects.get(id=kwargs['other_revision_id']))
    previous = {str(revision.previous_revision_id) for revision in compared}
    assert 'None' not in previous
    client.force_login(editor)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    reads = [match.group(1) or match.group(3)
             for query in queries
             for match in LIST_READ.finditer(query['sql'])
             if previous & {value.strip() for value in
                            (match.group(2) or match.group(4)).split(',')}]
    assert reads == []
