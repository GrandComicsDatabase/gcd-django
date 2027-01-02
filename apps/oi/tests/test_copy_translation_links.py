"""A character or a group goes to another language by its translation."""
import pytest

from django.contrib.auth.models import Permission
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    CharacterRole, FeatureRelation, FeatureRelationType, Issue, Series, Story,
    StoryCharacter, StoryGroup)
from apps.gcd.models.character import (
    Character, CharacterNameDetail, CharacterRelation, CharacterRelationType,
    Group, GroupNameDetail, GroupRelation, GroupRelationType, Universe)
from apps.oi.models import (
    StoryCharacterRevision, StoryGroupRevision, StoryRevision)
from apps.oi.tests.test_copy_story_arc_translation import (
    TRANSLATION as ARC_TRANSLATION, new_arc, relate as relate_arcs)
from apps.oi.tests.test_translation_in_feature import new as new_feature
from apps.stddata.models import Language

MODELS = {
    Character: (CharacterNameDetail, CharacterRelation, CharacterRelationType,
                'character'),
    Group: (GroupNameDetail, GroupRelation, GroupRelationType, 'group'),
}
TRANSLATION, OTHER = 1, 2


@pytest.fixture
def german():
    """Return the language of the translations."""
    return Language.objects.create(code='XZG', name='Test German')


@pytest.fixture
def reprint(any_adding_changeset, story_add_values, any_added_issue, german):
    """Return a revision of a sequence in a series in German."""
    series = Series.objects.get(id=any_added_issue.series_id)
    series.pk = None
    series.language = german
    series.save()
    issue = Issue.objects.get(id=any_added_issue.id)
    issue.pk = None
    issue.series = series
    issue.number = '2'
    issue.save()
    revision = StoryRevision(changeset=any_adding_changeset,
                             **dict(story_add_values, issue=issue))
    revision.save()
    return revision


def new(model, name, language):
    """Return a new character or group with its official name."""
    item = model.objects.create(name=name, disambiguation='',
                                language=language, description='', notes='')
    names, _, _, field = MODELS[model]
    names.objects.create(name=name, is_official_name=True, **{field: item})
    return item


def relate(source, target, type_id):
    """Link two characters or two groups with a relation of a type."""
    _, links, kinds, field = MODELS[type(source)]
    kind = kinds.objects.get_or_create(
      id=type_id, defaults={'type': 'Test', 'reverse_type': 'Test'})[0]
    links.objects.create(relation_type=kind, **{'from_' + field: source,
                                                 'to_' + field: target})


@pytest.mark.django_db
@pytest.mark.parametrize('is_source', [True, False])
def test_other_relations_are_no_translations(
      is_source, client, any_indexer, any_adding_changeset, story_add_values,
      any_language, german, reprint):
    """Another relation with a German object leaves the translation."""
    found = {}
    for model in MODELS:
        found[model] = new(model, 'Spider', any_language)
        pairs = [(found[model], new(model, 'Spinne', german)),
                 (found[model], new(model, 'Other', german))]
        if not is_source:
            pairs = [(target, source) for source, target in pairs]
        relate(*pairs[0], TRANSLATION)
        relate(*pairs[1], OTHER)
    source = StoryRevision(changeset=any_adding_changeset, **story_add_values)
    source.save()
    appearance = StoryCharacterRevision.objects.create(
      changeset=any_adding_changeset, story_revision=source,
      character=found[Character].official_name())
    appearance.group_name.add(found[Group].official_name())

    copied = compare_copy(client, any_indexer, source, reprint).first()

    assert copied is not None
    assert copied.character.name == 'Spinne'
    assert [name.name for name in copied.group_name.all()] == ['Spinne']


@pytest.mark.django_db
@pytest.mark.parametrize('model', [Character, Group],
                         ids=['character', 'group'])
@pytest.mark.parametrize('links, expected', [
    ([('Item', 'Spinne')], 'Spinne'),
    ([('Spinne', 'Item')], 'Spinne'),
    ([('Araignee', 'Item'), ('Araignee', 'Spinne')], 'Spinne'),
    ([('Item', 'Araignee')], None),
    ([('Item', 'Spinne'), ('Item', 'Other')], None),
], ids=['translation', 'source', 'other translation of the source', 'none',
        'two'])
def test_translation_in(model, links, expected, any_language, german):
    """The one object in German is found; with none or two, nothing."""
    french = Language.objects.create(code='XZF', name='Test French')
    items = {'Item': new(model, 'Item', any_language),
             'Araignee': new(model, 'Araignee', french),
             'Spinne': new(model, 'Spinne', german),
             'Other': new(model, 'Other', german)}
    for source, target in links:
        relate(items[source], items[target], TRANSLATION)

    found = items['Item'].translation_in(german)

    assert getattr(found, 'name', None) == expected


@pytest.mark.django_db
def test_copy_keeps_the_translations(any_added_story, any_added_variant_rev,
                                     any_language, german):
    """A sequence copied to German gets the German character and group."""
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    spider = new(Character, 'Spider', any_language)
    team = new(Group, 'Team', any_language)
    relate(spider, new(Character, 'Spinne', german), TRANSLATION)
    relate(new(Group, 'Mannschaft', german), team, TRANSLATION)
    appearance = StoryCharacter.objects.create(
      story=any_added_story, character=spider.official_name(), notes='')
    appearance.group_name.add(team.official_name())
    StoryGroup.objects.create(story=any_added_story,
                              group_name=team.official_name(), notes='')

    revision = StoryRevision.copied_revision(
      any_added_story, any_added_variant_rev.changeset,
      issue_revision=any_added_variant_rev, copy_characters=True)

    character = revision.story_character_revisions.get()
    assert character.character.name == 'Spinne'
    assert [name.name for name in character.group_name.all()] == [
      'Mannschaft']
    assert [group.group_name.name for group
            in revision.story_group_revisions.all()] == ['Mannschaft']


def selects(action):
    """Return the result of the action and the SELECT statements it sent."""
    with CaptureQueriesContext(connection) as queries:
        result = action()
    return result, sum(1 for query in queries.captured_queries
                       if query['sql'].lstrip().upper().startswith('SELECT'))


def german_revision(changeset, story_add_values, german_issue):
    """Return a new revision of a sequence in the German issue."""
    revision = StoryRevision(changeset=changeset,
                             **dict(story_add_values, issue=german_issue))
    revision.save()
    return revision


def translated_pairs(number, language, german):
    """
    Return a new character and group in the language, the character with
    its German translation and the group with its German source.
    """
    spider = new(Character, 'Spider %d' % number, language)
    relate(spider, new(Character, 'Spinne %d' % number, german), TRANSLATION)
    team = new(Group, 'Team %d' % number, language)
    relate(new(Group, 'Mannschaft %d' % number, german), team, TRANSLATION)
    return spider.official_name(), team.official_name()


def fill_story(story, numbers, language, german, universe, role):
    """
    Give the story, for each number, a character in a group, the group, a
    feature and a story arc, each with a German counterpart.
    """
    kind = FeatureRelationType.objects.get_or_create(
      id=1, defaults={'name': 'translation', 'description': '',
                      'reverse_description': ''})[0]
    for number in numbers:
        spider, team = translated_pairs(number, language, german)
        appearance = StoryCharacter.objects.create(
          story=story, character=spider, universe=universe, role=role,
          notes='')
        appearance.group_name.add(team)
        StoryGroup.objects.create(story=story, group_name=team,
                                  universe=universe, notes='')
        feature = new_feature('Feature %d' % number, language)
        FeatureRelation.objects.create(
          from_feature=feature,
          to_feature=new_feature('Merkmal %d' % number, german),
          relation_type=kind, notes='')
        story.feature_name.add(feature.official_name())
        arc = new_arc('Arc %d' % number, language)
        relate_arcs(arc, new_arc('Bogen %d' % number, german),
                    ARC_TRANSLATION)
        story.story_arc.add(arc)


def compare_copy(client, indexer, source, target):
    """
    Copy the characters of the source revision into the target revision on
    the Compare & Copy page (compare_stories_copy), as the holder of the
    reservation, and return the appearances of the target. The page opens
    the sequence form of the target, which has one appearance for each of
    the source: every character of these tests has a German translation.
    """
    indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    client.force_login(indexer)
    response = client.post(
      reverse('compare_revisions_copy',
              kwargs={'story_revision_id': target.id,
                      'other_revision_id': source.id}),
      {'field_to_copy': ['characters'], 'copy_select': 'Copy'})
    assert response.status_code == 302
    assert response.url == reverse(
      'edit_revision', kwargs={'model_name': 'story', 'id': target.id})
    copied = target.story_character_revisions.all()
    assert len(copied) == source.story_character_revisions.count() > 0
    return copied


def copied_characters(revision):
    """Return the characters of a revision with the names of their groups."""
    return sorted((character.character.name,
                   [name.name for name in character.group_name.all()])
                  for character in revision.story_character_revisions.all())


@pytest.mark.django_db
def test_copy_reads_do_not_grow_with_the_items(
      any_added_story, any_added_variant_rev, any_language, german):
    """
    A sequence copied to German reads as much with four characters, groups,
    features and story arcs as with one (speed rule: the queries of a
    request stay few and constant in the items).
    """
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    universe = Universe.objects.create(
      multiverse='Test', name='Other', designation='1', description='',
      notes='')
    role = CharacterRole.objects.create(name='Test role', sort_code=9901)
    counts = []
    # the first copy warms what is read once per process
    for numbers in ([0], [], [1, 2, 3]):
        fill_story(any_added_story, numbers, any_language, german, universe,
                   role)
        story = Story.objects.get(id=any_added_story.id)
        revision, count = selects(lambda: StoryRevision.copied_revision(
          story, any_added_variant_rev.changeset,
          issue_revision=any_added_variant_rev, copy_characters=True))
        counts.append(count)

    assert copied_characters(revision) == [
      ('Spinne %d' % number, ['Mannschaft %d' % number])
      for number in range(4)]
    assert sorted(group.group_name.name for group
                  in revision.story_group_revisions.all()) == [
      'Mannschaft %d' % number for number in range(4)]
    assert sorted(name.name for name in revision.feature_name.all()) == [
      'Merkmal %d' % number for number in range(4)]
    assert sorted(arc.name for arc in revision.story_arc.all()) == [
      'Bogen %d' % number for number in range(4)]
    assert counts[2] == counts[1]


@pytest.mark.django_db
def test_copy_page_reads_do_not_grow_with_the_items(
      client, any_indexer, any_adding_changeset, story_add_values,
      any_language, german, reprint):
    """
    Copying the characters of a sequence to a German one on the compare
    page reads as much for four characters and groups as for one (speed
    rule: queries constant in the items).
    """
    any_indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    client.force_login(any_indexer)
    source = StoryRevision(changeset=any_adding_changeset,
                           **story_add_values)
    source.save()
    universe = Universe.objects.create(
      multiverse='Test', name='Other', designation='1', description='',
      notes='')
    role = CharacterRole.objects.create(name='Test role', sort_code=9901)
    counts = []
    # the first request warms what is read once per process
    for numbers in ([0], [], [1, 2, 3]):
        for number in numbers:
            spider, team = translated_pairs(number, any_language, german)
            appearance = StoryCharacterRevision.objects.create(
              changeset=any_adding_changeset, story_revision=source,
              character=spider, universe=universe, role=role, notes='')
            appearance.group_name.add(team)
            StoryGroupRevision.objects.create(
              changeset=any_adding_changeset, story_revision=source,
              group_name=team, universe=universe, notes='')
        target = german_revision(any_adding_changeset, story_add_values,
                                 reprint.issue)
        response, count = selects(lambda: client.post(
          reverse('compare_revisions_copy',
                  kwargs={'story_revision_id': target.id,
                          'other_revision_id': source.id}),
          {'field_to_copy': ['characters'], 'copy_select': 'Copy'}))
        assert response.status_code == 302
        counts.append(count)

    assert copied_characters(target) == [
      ('Spinne %d' % number, ['Mannschaft %d' % number])
      for number in range(4)]
    assert sorted(group.group_name.name for group
                  in target.story_group_revisions.all()) == [
      'Mannschaft %d' % number for number in range(4)]
    assert counts[2] == counts[1]


def statements(action):
    """Return the result of the action and all the statements it sent."""
    with CaptureQueriesContext(connection) as queries:
        result = action()
    return result, len(queries.captured_queries)


@pytest.mark.django_db
def test_copy_statements_do_not_grow_with_the_translated_items(
      any_added_story, any_added_variant_rev, any_language, german):
    """
    A sequence copied to German runs as many statements, reads and writes,
    for 50 translated characters and groups as for one: each kind is
    stored with one INSERT (speed rule: queries constant in the items).
    Each copied character has its German name and its German group names.
    """
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    universe = Universe.objects.create(
      multiverse='Test', name='Other', designation='1', description='',
      notes='')
    role = CharacterRole.objects.create(name='Test role', sort_code=9901)
    counts = []
    start = 0
    # the first copy warms what is read once per process
    for size in (1, 1, 5, 50):
        numbers = range(start, start + size)
        start += size
        story = Story.objects.get(id=any_added_story.id)
        story.pk = None
        story.save()
        fill_story(story, numbers, any_language, german, universe, role)
        story = Story.objects.get(id=story.id)
        revision, count = statements(lambda: StoryRevision.copied_revision(
          story, any_added_variant_rev.changeset,
          issue_revision=any_added_variant_rev, copy_characters=True))
        assert copied_characters(revision) == sorted(
          ('Spinne %d' % number, ['Mannschaft %d' % number])
          for number in numbers)
        assert sorted(group.group_name.name for group
                      in revision.story_group_revisions.all()) == sorted(
          'Mannschaft %d' % number for number in numbers)
        counts.append(count)

    assert counts[1:] == [counts[1]] * 3


def fill_story_by_source(story, numbers, language, french, german):
    """
    Give the story, for each number, a character in a group, the group, a
    feature and a story arc. Each is translated from a French object that
    also has a German translation, so that the German one is found only
    among the translations of the source.
    """
    kind = FeatureRelationType.objects.get_or_create(
      id=1, defaults={'name': 'translation', 'description': '',
                      'reverse_description': ''})[0]
    for number in numbers:
        found = {}
        for model, name, german_name in ((Character, 'Spider', 'Spinne'),
                                         (Group, 'Team', 'Mannschaft')):
            item = new(model, '%s %d' % (name, number), language)
            source = new(model, 'French %s %d' % (name, number), french)
            relate(source, item, TRANSLATION)
            relate(source, new(model, '%s %d' % (german_name, number),
                               german), TRANSLATION)
            found[model] = item.official_name()
        appearance = StoryCharacter.objects.create(
          story=story, character=found[Character], notes='')
        appearance.group_name.add(found[Group])
        StoryGroup.objects.create(story=story, group_name=found[Group],
                                  notes='')
        feature = new_feature('Feature %d' % number, language)
        source = new_feature('Trait %d' % number, french)
        for target in (feature, new_feature('Merkmal %d' % number, german)):
            FeatureRelation.objects.create(
              from_feature=source, to_feature=target, relation_type=kind,
              notes='')
        story.feature_name.add(feature.official_name())
        arc = new_arc('Arc %d' % number, language)
        source = new_arc('Arche %d' % number, french)
        for target in (arc, new_arc('Bogen %d' % number, german)):
            relate_arcs(source, target, ARC_TRANSLATION)
        story.story_arc.add(arc)


@pytest.mark.django_db
def test_copy_statements_do_not_grow_with_the_translations_of_the_source(
      any_added_story, any_added_variant_rev, any_language, german):
    """
    A sequence copied to German runs as many statements for 50 characters,
    groups, features and story arcs as for one, also when the German
    object is another translation of the object each is translated from:
    the second step of TranslatedMixin._translation_ids reads the links of
    all the sources at once (speed rule: queries constant in the items).
    """
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    french = Language.objects.create(code='XZF', name='Test French')
    counts = []
    start = 0
    # the first copy warms what is read once per process
    for size in (1, 1, 5, 50):
        numbers = range(start, start + size)
        start += size
        story = Story.objects.get(id=any_added_story.id)
        story.pk = None
        story.save()
        fill_story_by_source(story, numbers, any_language, french, german)
        story = Story.objects.get(id=story.id)
        revision, count = statements(lambda: StoryRevision.copied_revision(
          story, any_added_variant_rev.changeset,
          issue_revision=any_added_variant_rev, copy_characters=True))
        assert copied_characters(revision) == sorted(
          ('Spinne %d' % number, ['Mannschaft %d' % number])
          for number in numbers)
        assert sorted(group.group_name.name for group
                      in revision.story_group_revisions.all()) == sorted(
          'Mannschaft %d' % number for number in numbers)
        assert sorted(name.name for name
                      in revision.feature_name.all()) == sorted(
          'Merkmal %d' % number for number in numbers)
        assert sorted(arc.name for arc in revision.story_arc.all()) == sorted(
          'Bogen %d' % number for number in numbers)
        counts.append(count)

    assert counts[1:] == [counts[1]] * 3


@pytest.mark.django_db
@pytest.mark.parametrize('all_translated', [True, False],
                         ids=['all groups translated', 'one group not'])
@pytest.mark.parametrize('route', ['copy', 'compare'])
def test_a_group_without_translation_clears_the_group_universe(
      route, all_translated, client, any_indexer, any_adding_changeset,
      story_add_values, any_added_story, any_added_variant_rev, any_language,
      german):
    """
    A character copied to German keeps only the German names of its
    groups; when one of its groups has no German name, its group universe
    is cleared, else it is kept. The same on the Copy Sequence route
    (copied_revision) and on the compare page (compare_stories_copy).
    """
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    universe = Universe.objects.create(
      multiverse='Test', name='Other', designation='1', description='',
      notes='')
    spider, team = translated_pairs(0, any_language, german)
    other_team = new(Group, 'Other Team', any_language)
    if all_translated:
        relate(other_team, new(Group, 'Andere Mannschaft', german),
               TRANSLATION)
    names = [team, other_team.official_name()]
    if route == 'copy':
        appearance = StoryCharacter.objects.create(
          story=any_added_story, character=spider, group_universe=universe,
          notes='')
        appearance.group_name.add(*names)
        copied = StoryRevision.copied_revision(
          Story.objects.get(id=any_added_story.id),
          any_added_variant_rev.changeset,
          issue_revision=any_added_variant_rev,
          copy_characters=True).story_character_revisions.get()
    else:
        source = StoryRevision(changeset=any_adding_changeset,
                               **story_add_values)
        source.save()
        appearance = StoryCharacterRevision.objects.create(
          changeset=any_adding_changeset, story_revision=source,
          character=spider, group_universe=universe, notes='')
        appearance.group_name.add(*names)
        copied = compare_copy(
          client, any_indexer, source,
          german_revision(any_added_variant_rev.changeset, story_add_values,
                          any_added_variant_rev.issue)).get()
    copied = StoryCharacterRevision.objects.get(id=copied.id)

    assert copied.character.name == 'Spinne 0'
    assert sorted(name.name for name in copied.group_name.all()) == (
      ['Andere Mannschaft', 'Mannschaft 0'] if all_translated
      else ['Mannschaft 0'])
    assert copied.group_universe == (universe if all_translated else None)


@pytest.mark.django_db
def test_copy_leaves_out_a_group_without_translation(
      any_added_story, any_added_variant_rev, any_language, german):
    """
    A sequence copied to German (Copy Sequence, copied_revision) gets the
    German name of a group with a German translation; a group without a
    German translation is not copied.
    """
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    _, team = translated_pairs(0, any_language, german)
    other_team = new(Group, 'Other Team', any_language)
    for name in (team, other_team.official_name()):
        StoryGroup.objects.create(story=any_added_story, group_name=name,
                                  notes='')

    revision = StoryRevision.copied_revision(
      Story.objects.get(id=any_added_story.id),
      any_added_variant_rev.changeset,
      issue_revision=any_added_variant_rev, copy_characters=True)

    assert [group.group_name.name for group
            in revision.story_group_revisions.all()] == ['Mannschaft 0']


@pytest.mark.django_db
@pytest.mark.parametrize('model', [Character, Group],
                         ids=['character', 'group'])
def test_translation_without_official_name_is_an_error(model, any_language,
                                                       german):
    """
    A German translation with no official name stops the copy with the
    error of official_name() (active_names().get(is_official_name=True)),
    as on the rest of the site, and not with another error.
    """
    item = new(model, 'Item', any_language)
    translation = new(model, 'Spinne', german)
    names, _, _, field = MODELS[model]
    names.objects.filter(**{field: translation}).update(
      is_official_name=False)
    relate(item, translation, TRANSLATION)

    with pytest.raises(names.DoesNotExist):
        model.translated_names_of([item.id], german)


@pytest.mark.django_db
@pytest.mark.parametrize('model', [Character, Group],
                         ids=['character', 'group'])
def test_translation_with_two_official_names_is_an_error(model, any_language,
                                                         german):
    """
    A German translation with two official names stops the copy with the
    error of official_name(), as on the rest of the site; the copy does
    not take one of the two names.
    """
    item = new(model, 'Item', any_language)
    translation = new(model, 'Spinne', german)
    names, _, _, field = MODELS[model]
    names.objects.create(name='Spinne II', is_official_name=True,
                         **{field: translation})
    relate(item, translation, TRANSLATION)

    with pytest.raises(names.MultipleObjectsReturned):
        model.translated_names_of([item.id], german)


@pytest.mark.django_db
@pytest.mark.parametrize('model', [Character, Group],
                         ids=['character', 'group'])
@pytest.mark.parametrize('links, deleted, expected', [
    ([('Item', 'Spinne'), ('Item', 'Other')], ['Spinne'], 'Other'),
    ([('Item', 'Spinne')], ['Spinne'], None),
    ([('Spinne', 'Item'), ('Other', 'Item')], ['Spinne'], 'Other'),
    ([('Spinne', 'Item')], ['Spinne'], None),
    ([('Araignee', 'Item'), ('Arana', 'Item'), ('Araignee', 'Spinne'),
      ('Arana', 'Other')], [], None),
    ([('Araignee', 'Item'), ('Araignee', 'Spinne')], ['Araignee'], None),
    ([('Araignee', 'Item'), ('Arana', 'Item'), ('Araignee', 'Spinne')],
     ['Arana'], 'Spinne'),
], ids=['deleted and live translation', 'deleted translation',
        'deleted and live source', 'deleted source', 'two sources',
        'translation of a deleted source', 'deleted and live other source'])
def test_deleted_links_and_two_sources(model, links, deleted, expected,
                                       any_language, german):
    """
    A deleted German object is no translation. An object translated from
    two objects, none of them in German, gets no translation, even when
    each source has one in German. A deleted source does not count:
    its translations are not found, and it does not hide those of the one
    live source.
    """
    french = Language.objects.create(code='XZF', name='Test French')
    spanish = Language.objects.create(code='XZS', name='Test Spanish')
    items = {'Item': new(model, 'Item', any_language),
             'Araignee': new(model, 'Araignee', french),
             'Arana': new(model, 'Arana', spanish),
             'Spinne': new(model, 'Spinne', german),
             'Other': new(model, 'Other', german)}
    for source, target in links:
        relate(items[source], items[target], TRANSLATION)
    model.objects.filter(name__in=deleted).update(deleted=True)

    found = items['Item'].translation_in(german)

    assert getattr(found, 'name', None) == expected


@pytest.mark.django_db
def test_copy_leaves_out_an_object_with_two_sources(
      any_added_story, any_added_variant_rev, any_language, german):
    """
    A sequence copied to German leaves out a character, a group and a
    feature translated from two objects in other languages, also when each
    source has a German translation; the name of the character goes to
    the characters text. The catalog has such characters, groups and
    features.
    """
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    french = Language.objects.create(code='XZF', name='Test French')
    spanish = Language.objects.create(code='XZS', name='Test Spanish')
    found = {}
    for model in MODELS:
        found[model] = new(model, 'Spider', any_language)
        for name, language, translation in (('Araignee', french, 'Spinne'),
                                            ('Arana', spanish, 'Other')):
            source = new(model, name, language)
            relate(source, found[model], TRANSLATION)
            relate(source, new(model, translation, german), TRANSLATION)
    kind = FeatureRelationType.objects.get_or_create(
      id=1, defaults={'name': 'translation', 'description': '',
                      'reverse_description': ''})[0]
    feature = new_feature('Feature', any_language)
    for name, language, translation in (('Trait', french, 'Merkmal'),
                                        ('Rasgo', spanish, 'Zug')):
        source = new_feature(name, language)
        FeatureRelation.objects.create(from_feature=source,
                                       to_feature=feature,
                                       relation_type=kind, notes='')
        FeatureRelation.objects.create(
          from_feature=source, to_feature=new_feature(translation, german),
          relation_type=kind, notes='')
    appearance = StoryCharacter.objects.create(
      story=any_added_story, character=found[Character].official_name(),
      notes='')
    appearance.group_name.add(found[Group].official_name())
    StoryGroup.objects.create(story=any_added_story,
                              group_name=found[Group].official_name(),
                              notes='')
    any_added_story.feature_name.add(feature.official_name())

    revision = StoryRevision.copied_revision(
      Story.objects.get(id=any_added_story.id),
      any_added_variant_rev.changeset,
      issue_revision=any_added_variant_rev, copy_characters=True)

    assert list(revision.story_character_revisions.all()) == []
    assert list(revision.story_group_revisions.all()) == []
    assert list(revision.feature_name.all()) == []
    assert 'Spider' in revision.characters


@pytest.mark.django_db
@pytest.mark.parametrize('translated, group_names, keeps_universe', [
    (True, ['Mannschaft'], True),
    (False, [], False),
], ids=['translated group', 'group without translation'])
def test_copy_drops_the_group_universe_without_the_group(
      translated, group_names, keeps_universe, client, any_indexer,
      any_adding_changeset, story_add_values, any_language, german, reprint):
    """
    A character copied to German keeps the universe of its group only when
    its group has a German translation; without the group, the universe of
    the group goes too.
    """
    spider = new(Character, 'Spider', any_language)
    relate(spider, new(Character, 'Spinne', german), TRANSLATION)
    team = new(Group, 'Team', any_language)
    if translated:
        relate(team, new(Group, 'Mannschaft', german), TRANSLATION)
    universe = Universe.objects.create(
      multiverse='Test', name='Other', designation='1', description='',
      notes='')
    source = StoryRevision(changeset=any_adding_changeset, **story_add_values)
    source.save()
    appearance = StoryCharacterRevision.objects.create(
      changeset=any_adding_changeset, story_revision=source,
      character=spider.official_name(), group_universe=universe, notes='')
    appearance.group_name.add(team.official_name())

    copied = compare_copy(client, any_indexer, source, reprint).get()

    assert copied.character.name == 'Spinne'
    assert [name.name for name in copied.group_name.all()] == group_names
    assert (copied.group_universe == universe) is keeps_universe


@pytest.mark.django_db
def test_copy_takes_the_official_name(
      client, any_indexer, any_adding_changeset, story_add_values,
      any_language, german, reprint):
    """
    A character copied to German gets the official name of the German
    character and of its group, not another name of them.
    """
    spider = new(Character, 'Spider', any_language)
    spinne = new(Character, 'Spinne', german)
    CharacterNameDetail.objects.create(name='Spinnchen',
                                       is_official_name=False,
                                       character=spinne)
    relate(spider, spinne, TRANSLATION)
    team = new(Group, 'Team', any_language)
    mannschaft = new(Group, 'Mannschaft', german)
    GroupNameDetail.objects.create(name='Elf', is_official_name=False,
                                   group=mannschaft)
    relate(team, mannschaft, TRANSLATION)
    source = StoryRevision(changeset=any_adding_changeset, **story_add_values)
    source.save()
    appearance = StoryCharacterRevision.objects.create(
      changeset=any_adding_changeset, story_revision=source,
      character=spider.official_name(), notes='')
    appearance.group_name.add(team.official_name())

    copied = compare_copy(client, any_indexer, source, reprint).get()

    assert copied.character.name == 'Spinne'
    assert [name.name for name in copied.group_name.all()] == ['Mannschaft']


@pytest.mark.django_db
@pytest.mark.parametrize('route', ['copy', 'compare page'])
def test_two_names_of_one_group_give_one_translated_name(
      route, client, any_indexer, any_adding_changeset, story_add_values,
      any_added_story, any_added_variant_rev, any_language, german,
      reprint):
    """
    A character with two names of one group (the character form accepts
    them: it checks only that the character is a member of the group),
    copied to German, gets the German name of that group once, on the
    Copy Sequence route (copied_revision) and on the compare page.
    """
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    spider, team = translated_pairs(0, any_language, german)
    other_name = GroupNameDetail.objects.create(
      name='The Team', is_official_name=False, group=team.group)
    try:
        with transaction.atomic():
            if route == 'copy':
                appearance = StoryCharacter.objects.create(
                  story=any_added_story, character=spider, notes='')
                appearance.group_name.add(team, other_name)
                revision = StoryRevision.copied_revision(
                  Story.objects.get(id=any_added_story.id),
                  any_added_variant_rev.changeset,
                  issue_revision=any_added_variant_rev,
                  copy_characters=True)
            else:
                any_indexer.user_permissions.add(
                  Permission.objects.get(codename='can_reserve'))
                client.force_login(any_indexer)
                source = StoryRevision(changeset=any_adding_changeset,
                                       **story_add_values)
                source.save()
                appearance = StoryCharacterRevision.objects.create(
                  changeset=any_adding_changeset, story_revision=source,
                  character=spider, notes='')
                appearance.group_name.add(team, other_name)
                revision = german_revision(any_adding_changeset,
                                           story_add_values,
                                           reprint.issue)
                response = client.post(
                  reverse('compare_revisions_copy',
                          kwargs={'story_revision_id': revision.id,
                                  'other_revision_id': source.id}),
                  {'field_to_copy': ['characters'], 'copy_select': 'Copy'})
                assert response.status_code == 302
    except IntegrityError as error:
        pytest.fail('The copy wrote the German group name twice: %s' % error)

    assert copied_characters(revision) == [('Spinne 0', ['Mannschaft 0'])]
