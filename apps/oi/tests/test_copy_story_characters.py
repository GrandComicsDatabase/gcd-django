"""Copy of the characters and groups of a sequence to another one."""
import pytest

from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import CharacterRole, Issue, Series
from apps.gcd.models.character import (
    Character, CharacterNameDetail, CharacterRelation, CharacterRelationType,
    Group, GroupNameDetail, GroupRelation, GroupRelationType, Universe)
from apps.oi.models import (
    StoryCharacterRevision, StoryGroupRevision, StoryRevision)
from apps.stddata.models import Language

COPY = {'field_to_copy': ['characters'], 'copy_select': 'Copy'}
KEEP = dict(COPY, keep_characters='on')


def story_revision(changeset, values, **others):
    """Return a new revision of a sequence."""
    revision = StoryRevision(changeset=changeset, **dict(values, **others))
    revision.save()
    return revision


@pytest.fixture
def indexer_client(client, any_indexer):
    """Return a client of the indexer who holds the revisions."""
    any_indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    client.force_login(any_indexer)
    return client


@pytest.fixture
def source(any_adding_changeset, story_add_values):
    """Return the revision that is copied from."""
    return story_revision(any_adding_changeset, story_add_values)


@pytest.fixture
def target(any_adding_changeset, story_add_values):
    """Return a revision in the language of the source."""
    return story_revision(any_adding_changeset, story_add_values)


@pytest.fixture
def french():
    """Return the language of the reprint."""
    return Language.objects.create(code='XZF', name='Test French')


@pytest.fixture
def reprint(any_adding_changeset, story_add_values, any_added_issue, french):
    """Return a revision of a sequence in another language."""
    series = Series.objects.get(id=any_added_issue.series_id)
    series.pk = None
    series.language = french
    series.save()
    issue = Issue.objects.get(id=any_added_issue.id)
    issue.pk = None
    issue.series = series
    issue.number = '2'
    issue.save()
    return story_revision(any_adding_changeset, story_add_values, issue=issue)


def character(name, language):
    """Return the official name of a new character."""
    new = Character.objects.create(name=name, disambiguation='',
                                   language=language, description='',
                                   notes='')
    return CharacterNameDetail.objects.create(name=name, character=new,
                                              is_official_name=True)


def group(name, language):
    """Return the official name of a new group."""
    new = Group.objects.create(name=name, disambiguation='',
                               language=language, description='', notes='')
    return GroupNameDetail.objects.create(name=name, group=new,
                                          is_official_name=True)


def appears(name, revision, notes='', universe=None, role=None):
    """Add a character to a revision."""
    StoryCharacterRevision.objects.create(
      changeset=revision.changeset, story_revision=revision, character=name,
      notes=notes, universe=universe, role=role)


def group_appears(name, revision, notes=''):
    """Add a group to a revision."""
    StoryGroupRevision.objects.create(
      changeset=revision.changeset, story_revision=revision, group_name=name,
      notes=notes)


def translated(name, translation):
    """Make a character the translation of another one."""
    kind = CharacterRelationType.objects.get_or_create(
      id=1, defaults={'type': 'translation', 'reverse_type': 'translation'})
    CharacterRelation.objects.create(
      from_character=name.character, to_character=translation.character,
      relation_type=kind[0])


def group_translated(name, translation):
    """Make a group the translation of another one."""
    kind = GroupRelationType.objects.get_or_create(
      id=1, defaults={'type': 'translation', 'reverse_type': 'translation'})
    GroupRelation.objects.create(
      from_group=name.group, to_group=translation.group,
      relation_type=kind[0])


def characters(revision):
    """Return the name and notes of the characters of a revision."""
    return sorted(revision.story_character_revisions.exclude(deleted=True)
                  .values_list('character__name', 'notes'))


def groups(revision):
    """Return the name and notes of the groups of a revision."""
    return sorted(revision.story_group_revisions.exclude(deleted=True)
                  .values_list('group_name__name', 'notes'))


def copy(client, source, target, data):
    """Send the copy form, and return the target as it is stored."""
    response = client.post(reverse(
      'compare_revisions_copy', kwargs={'story_revision_id': target.id,
                                        'other_revision_id': source.id}), data)
    assert response.status_code == 302
    target.refresh_from_db()
    return target


@pytest.mark.django_db
def test_page_offers_keeping(indexer_client, source, target):
    """The page of a sequence has the choice."""
    response = indexer_client.get(reverse(
      'compare_revisions_copy', kwargs={'story_revision_id': target.id,
                                        'other_revision_id': source.id}))
    assert 'name="keep_characters"' in response.content.decode()


@pytest.mark.django_db
def test_copy_replaces_without_keeping(indexer_client, source, target,
                                       any_language):
    """Not asked to keep, the target ends up with what the source has."""
    both = character('Both', any_language)
    appears(character('Only target', any_language), target, 'mine')
    appears(both, target, 'same')
    appears(both, source, 'same')
    appears(character('Only source', any_language), source, 'theirs')

    copy(indexer_client, source, target, COPY)

    assert characters(target) == [('Both', 'same'),
                                  ('Only source', 'theirs')]


@pytest.mark.django_db
def test_keeping_adds_only_the_others(indexer_client, source, target,
                                      any_language):
    """What the target has stays as it is; the rest is added."""
    both = character('Both', any_language)
    appears(character('Only target', any_language), target, 'mine')
    appears(both, target, 'mine')
    appears(both, source, 'theirs')
    appears(character('Only source', any_language), source, 'theirs')

    copy(indexer_client, source, target, KEEP)

    assert characters(target) == [('Both', 'mine'),
                                  ('Only source', 'theirs'),
                                  ('Only target', 'mine')]


@pytest.mark.django_db
def test_keeping_tells_universes_apart(indexer_client, source, target,
                                       any_language):
    """A character of another universe is another appearance."""
    name = character('Twice', any_language)
    universe = Universe.objects.create(
      multiverse='Test', name='Other', designation='1', description='',
      notes='')
    appears(name, target, 'mine')
    appears(name, source, 'theirs', universe)

    copy(indexer_client, source, target, KEEP)

    assert characters(target) == [('Twice', 'mine'), ('Twice', 'theirs')]


def reprint_characters(source, reprint, english, french):
    """Fill a source and its reprint in another language."""
    spider = character('Spider', english)
    hulk = character('Hulk', english)
    araignee = character('Araignee', french)
    translated(spider, araignee)
    translated(hulk, character('Hulk FR', french))
    appears(spider, source, 'theirs')
    appears(hulk, source, 'theirs')
    appears(character('Untranslated', english), source, 'theirs')
    appears(araignee, reprint, 'mine')
    appears(character('Only FR', french), reprint, 'mine')


@pytest.mark.django_db
def test_copy_to_a_reprint_replaces_without_keeping(
      indexer_client, source, reprint, any_language, french):
    """Not asked to keep, what has no counterpart in the source goes."""
    reprint_characters(source, reprint, any_language, french)

    copy(indexer_client, source, reprint, COPY)

    assert characters(reprint) == [('Araignee', 'theirs'),
                                   ('Hulk FR', 'theirs')]


@pytest.mark.django_db
def test_copy_to_a_reprint_puts_the_untranslated_in_the_text(
      indexer_client, source, reprint, any_language, french):
    """A character with no translation is kept by name and role."""
    spider = character('Spider', any_language)
    araignee = character('Araignee', french)
    translated(spider, araignee)
    role = CharacterRole.objects.create(name='Test Role', sort_code=1)
    appears(spider, source, 'theirs')
    appears(character('Untranslated', any_language), source, 'theirs',
            role=role)
    source.characters = 'Theirs'
    source.save()
    reprint.characters = 'Mine'
    reprint.save()

    copied = copy(indexer_client, source, reprint, COPY)

    assert characters(copied) == [('Araignee', 'theirs')]
    assert copied.characters == 'Untranslated (Test Role); Theirs'


@pytest.mark.django_db
def test_copy_to_a_reprint_puts_the_untranslated_groups_in_the_text(
      indexer_client, source, reprint, any_language, french):
    """A group with no single translation is kept by name, with members."""
    team = group('Team', any_language)
    group_translated(team, group('Equipe', french))
    split = group('Split', any_language)
    for name in ('Une', 'Deux'):
        group_translated(split, group(name, french))
    universe = Universe.objects.create(
      multiverse='Test', name='Other', designation='1', description='',
      notes='')
    alone = group('Alone', any_language)
    for name in (team, split, alone):
        group_appears(name, source, 'theirs')
    StoryGroupRevision.objects.create(
      changeset=source.changeset, story_revision=source, group_name=alone,
      notes='', universe=universe)
    # the groups come in the order of their sort names
    split.sort_name = 'Split'
    split.save()
    appears(character('Untranslated', any_language), source, 'theirs')
    # one member of two groups, one of them without a translation
    appears(character('Member', any_language), source, 'theirs')
    source.story_character_revisions.get(
      character__name='Member').group_name.add(team, alone)
    source.characters = 'Theirs'
    source.save()

    copied = copy(indexer_client, source, reprint, COPY)

    assert groups(copied) == [('Equipe', 'theirs')]
    assert copied.characters == (
      'Alone [Member]; Split; Untranslated; Theirs')


@pytest.mark.django_db
def test_copy_to_a_reprint_links_what_is_translated_through_its_original(
      indexer_client, source, reprint, any_language, french):
    """
    A character or group with no translation of its own, whose original
    has one in the language of the target, is linked by that translation
    and stays out of the Characters text.
    """
    german = Language.objects.create(code='XZG', name='Test German')
    spinne = character('Spinne', german)
    ragno = character('Ragno', any_language)
    translated(spinne, ragno)
    translated(spinne, character('Araignee', french))
    bande = group('Bande', german)
    squadra = group('Squadra', any_language)
    group_translated(bande, squadra)
    group_translated(bande, group('Equipe', french))
    appears(ragno, source, 'theirs')
    group_appears(squadra, source, 'theirs')
    source.characters = 'Theirs'
    source.save()
    reprint.characters = 'Mine'
    reprint.save()

    copied = copy(indexer_client, source, reprint, COPY)

    assert characters(copied) == [('Araignee', 'theirs')]
    assert groups(copied) == [('Equipe', 'theirs')]
    assert copied.characters == 'Theirs'


@pytest.mark.django_db
def test_keeping_on_a_reprint_leaves_the_groups_out_of_the_text(
      indexer_client, source, reprint, any_language):
    """The text kept already holds what the target had, groups too."""
    group_appears(group('Alone', any_language), source, 'theirs')
    reprint.characters = 'Mine'
    reprint.save()

    assert copy(indexer_client, source, reprint, KEEP).characters == 'Mine'


@pytest.mark.django_db
def test_keeping_on_a_reprint_leaves_the_text_alone(
      indexer_client, source, reprint, any_language, french):
    """The text kept already holds what the target had; nothing is added."""
    reprint_characters(source, reprint, any_language, french)
    reprint.characters = 'Mine'
    reprint.save()

    assert copy(indexer_client, source, reprint, KEEP).characters == 'Mine'


@pytest.mark.django_db
def test_keeping_on_a_reprint_with_no_text_puts_the_untranslated_in_it(
      indexer_client, source, reprint, any_language, french):
    """
    With no text to keep, the text gets what has no translation, as without
    keeping; a translation that the target already has stays out of it.
    """
    reprint_characters(source, reprint, any_language, french)
    alone = group('Alone', any_language)
    group_appears(alone, source, 'theirs')
    source.story_character_revisions.get(
      character__name='Untranslated').group_name.add(alone)
    team = group('Team', any_language)
    equipe = group('Equipe', french)
    group_translated(team, equipe)
    group_appears(team, source, 'theirs')
    group_appears(equipe, reprint, 'mine')
    source.characters = 'Theirs'
    source.save()
    reprint.characters = ''
    reprint.save()

    copied = copy(indexer_client, source, reprint, KEEP)

    assert copied.characters == 'Alone [Untranslated]; Theirs'
    assert characters(copied) == [('Araignee', 'mine'), ('Hulk FR', 'theirs'),
                                  ('Only FR', 'mine')]
    assert groups(copied) == [('Equipe', 'mine')]


@pytest.mark.django_db
def test_keeping_with_no_text_leaves_out_one_of_several_translations(
      indexer_client, source, reprint, any_language, french):
    """
    A character or group with several translations has none to copy; with
    one of them in the target it stays out of the text, else it goes in.
    """
    linked = character('Linked', any_language)
    une = character('Une', french)
    for name in (une, character('Deux', french)):
        translated(linked, name)
    other = character('Other', any_language)
    for name in ('Trois', 'Quatre'):
        translated(other, character(name, french))
    appears(linked, source, 'theirs')
    appears(other, source, 'theirs')
    appears(une, reprint, 'mine')
    team = group('Team', any_language)
    equipe = group('Equipe', french)
    for name in (equipe, group('Bande', french)):
        group_translated(team, name)
    split = group('Split', any_language)
    for name in ('Cinq', 'Six'):
        group_translated(split, group(name, french))
    group_appears(team, source, 'theirs')
    group_appears(split, source, 'theirs')
    group_appears(equipe, reprint, 'mine')
    source.characters = 'Theirs'
    source.save()
    reprint.characters = ''
    reprint.save()

    copied = copy(indexer_client, source, reprint, KEEP)

    assert copied.characters == 'Split; Other; Theirs'
    assert characters(copied) == [('Une', 'mine')]
    assert groups(copied) == [('Equipe', 'mine')]


@pytest.mark.django_db
def test_keeping_with_no_text_looks_for_each_of_several_translations(
      indexer_client, source, reprint, any_language, french):
    """
    The target that links the second of several translations has the
    character or group as the one that links the first.
    """
    linked = character('Linked', any_language)
    deux = character('Deux', french)
    for name in (character('Une', french), deux):
        translated(linked, name)
    appears(linked, source, 'theirs')
    appears(deux, reprint, 'mine')
    team = group('Team', any_language)
    bande = group('Bande', french)
    for name in (group('Equipe', french), bande):
        group_translated(team, name)
    group_appears(team, source, 'theirs')
    group_appears(bande, reprint, 'mine')
    source.characters = 'Theirs'
    source.save()
    reprint.characters = ''
    reprint.save()

    copied = copy(indexer_client, source, reprint, KEEP)

    assert copied.characters == 'Theirs'
    assert characters(copied) == [('Deux', 'mine')]
    assert groups(copied) == [('Bande', 'mine')]


@pytest.mark.django_db
def test_keeping_with_no_text_tells_universes_of_translations_apart(
      indexer_client, source, reprint, any_language, french):
    """
    A translation that the target links in another universe is another
    appearance: the character or group goes into the text.
    """
    universe = Universe.objects.create(
      multiverse='Test', name='Other', designation='1', description='',
      notes='')
    linked = character('Linked', any_language)
    une = character('Une', french)
    for name in (une, character('Deux', french)):
        translated(linked, name)
    appears(linked, source, 'theirs')
    appears(une, reprint, 'mine', universe)
    team = group('Team', any_language)
    equipe = group('Equipe', french)
    for name in (equipe, group('Bande', french)):
        group_translated(team, name)
    group_appears(team, source, 'theirs')
    StoryGroupRevision.objects.create(
      changeset=reprint.changeset, story_revision=reprint, group_name=equipe,
      notes='mine', universe=universe)
    source.characters = 'Theirs'
    source.save()
    reprint.characters = ''
    reprint.save()

    copied = copy(indexer_client, source, reprint, KEEP)

    assert copied.characters == 'Team; Linked; Theirs'
    assert characters(copied) == [('Une', 'mine')]
    assert groups(copied) == [('Equipe', 'mine')]


@pytest.mark.django_db
def test_keeping_takes_no_query_more_for_each_of_several_translations(
      indexer_client, any_adding_changeset, story_add_values, reprint,
      any_language, french):
    """
    Looking in the target for a character or group with several
    translations costs no query of its own: for each of them a keep copy
    grows by the same queries whether the target links one of its
    translations (the look ends there), another character and group, or
    nothing. Only the growths from one to three are compared, so the
    test holds no number of queries per character or group.
    """
    def queries(scene, count):
        """
        Return the queries of a keep copy of count such characters and
        groups, into a target that links, by scene, nothing ('none'),
        another character and group ('other'), or one translation of
        each of them ('translation').
        """
        source = story_revision(any_adding_changeset, story_add_values)
        target = story_revision(any_adding_changeset, story_add_values,
                                issue=reprint.issue)
        if scene == 'other':
            appears(character('Mine', french), target, 'mine')
            group_appears(group('Ours', french), target, 'mine')
        for number in range(count):
            name = character('Split %d' % number, any_language)
            team = group('Team %d' % number, any_language)
            for other in ('Une', 'Deux'):
                other_name = character('%s %d' % (other, number), french)
                other_team = group('%s %d' % (other, number), french)
                translated(name, other_name)
                group_translated(team, other_team)
                if scene == 'translation' and other == 'Une':
                    appears(other_name, target, 'mine')
                    group_appears(other_team, target, 'mine')
            appears(name, source)
            group_appears(team, source)
        with CaptureQueriesContext(connection) as captured:
            copy(indexer_client, source, target, KEEP)
        return len(captured)

    # the first request reads what later ones find in the caches
    queries('other', 1)
    growth = {scene: queries(scene, 3) - queries(scene, 1)
              for scene in ('none', 'other', 'translation')}
    assert growth['translation'] == growth['other'] == growth['none']


@pytest.mark.django_db
def test_text_of_the_untranslated_takes_the_same_queries_for_any_number(
      source, target, any_language):
    """
    The text costs no query for each character or group, read as the copy
    reads them: their names were already read to look for a translation.
    """
    role = CharacterRole.objects.create(name='Test Role', sort_code=1)
    for number in range(3):
        name = group('Team %d' % number, any_language)
        group_appears(name, source)
        appears(character('Member %d' % number, any_language), source,
                role=role)
        source.story_character_revisions.get(
          character__name='Member %d' % number).group_name.add(name)

    def queries(count):
        """Return the queries of the text of count characters and groups."""
        characters = list(source.story_character_revisions.order_by('id'))
        groups = list(source.story_group_revisions.order_by('id'))
        for appearance in characters:
            appearance.character.character.name
        for appearance in groups:
            appearance.group_name.group.name
        with CaptureQueriesContext(connection) as captured:
            target.add_appearances_as_text(characters[:count],
                                           groups[:count])
        return len(captured)

    assert queries(1) == queries(3)
    assert target.characters == (
      'Team 0 [Member 0 (Test Role)]; Team 1 [Member 1 (Test Role)]; '
      'Team 2 [Member 2 (Test Role)]; Team 0 [Member 0 (Test Role)]; '
      'Blah Blah [Whatever]')


@pytest.mark.django_db
def test_keeping_on_a_reprint_adds_only_missing_translations(
      indexer_client, source, reprint, any_language, french):
    """A translation already there is not added twice."""
    reprint_characters(source, reprint, any_language, french)

    copy(indexer_client, source, reprint, KEEP)

    assert characters(reprint) == [('Araignee', 'mine'),
                                   ('Hulk FR', 'theirs'),
                                   ('Only FR', 'mine')]


@pytest.mark.django_db
def test_keeping_covers_the_groups(indexer_client, source, target,
                                   any_language):
    """Groups follow the characters."""
    both = group('Both', any_language)
    group_appears(group('Only target', any_language), target, 'mine')
    group_appears(both, target, 'mine')
    group_appears(both, source, 'theirs')
    group_appears(group('Only source', any_language), source, 'theirs')

    copy(indexer_client, source, target, KEEP)

    assert groups(target) == [('Both', 'mine'), ('Only source', 'theirs'),
                              ('Only target', 'mine')]


@pytest.mark.django_db
def test_keeping_translates_the_groups(indexer_client, source, reprint,
                                       any_language, french):
    """A group already there in translation is not added twice."""
    team = group('Team', any_language)
    other = group('Other', any_language)
    equipe = group('Equipe', french)
    group_translated(team, equipe)
    group_translated(other, group('Other FR', french))
    group_appears(team, source, 'theirs')
    group_appears(other, source, 'theirs')
    group_appears(equipe, reprint, 'mine')
    group_appears(group('Only FR', french), reprint, 'mine')

    copy(indexer_client, source, reprint, KEEP)

    assert groups(reprint) == [('Equipe', 'mine'), ('Only FR', 'mine'),
                               ('Other FR', 'theirs')]


@pytest.mark.django_db
@pytest.mark.parametrize('data, had, stored', [
    (KEEP, 'Mine', 'Mine'),
    (KEEP, '', 'Theirs'),
    (COPY, 'Mine', 'Theirs'),
])
def test_text_of_the_characters(indexer_client, source, target, data, had,
                                stored):
    """Keeping also keeps the text, unless there is none."""
    source.characters = 'Theirs'
    source.save()
    target.characters = had
    target.save()

    assert copy(indexer_client, source, target, data).characters == stored


@pytest.mark.django_db
def test_keeping_does_not_touch_the_other_fields(indexer_client, source,
                                                 target):
    """The choice is about the characters only."""
    source.title = 'Theirs'
    source.save()

    copied = copy(indexer_client, source, target,
                  dict(KEEP, field_to_copy=['title', 'characters']))

    assert copied.title == 'Theirs'
