"""
The Compare & Copy page of a sequence reads the credits, characters,
groups, universes and feature names of the two sequences that it compares,
and those of the previous revision of the target, together: its statements
do not grow with them, and it still shows each of them.
"""

import re
from html import unescape

import pytest

from django.contrib.auth.models import Group as UserGroup
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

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
