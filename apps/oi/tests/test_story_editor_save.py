"""Read batching when saving a Story with existing appearances."""

import pytest

from django.core.exceptions import ValidationError
from django.db import connection
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (
    Character, CharacterRelation, CharacterRelationType, Group, Universe)
from apps.gcd.models.character import GroupMembership, GroupMembershipType
from apps.oi.models import StoryRevision
from apps.oi.views import _add_formset_data


@pytest.fixture
def story(any_adding_changeset, story_add_values):
    return StoryRevision.objects.create(changeset=any_adding_changeset,
                                        **story_add_values)


@pytest.fixture
def team(any_language):
    group = Group.objects.create(name='Team', language=any_language)
    return group.group_names.create(name='Team', is_official_name=True)


@pytest.fixture
def name(any_language):
    def create(label):
        character = Character.objects.create(
            name=label, sort_name=label, language=any_language)
        return character.character_names.create(
            name=label, sort_name=label, is_official_name=True)
    return create


def appearance(story, character, **kwargs):
    return story.story_character_revisions.create(
        changeset=story.changeset, character=character, **kwargs)


def identity(hero, civilian):
    kind, _ = CharacterRelationType.objects.get_or_create(
        pk=2, defaults={'type': 'civilian identity', 'reverse_type': 'alias'})
    CharacterRelation.objects.create(
        from_character=hero.character, to_character=civilian.character,
        relation_type=kind)


def post_data(story, rf):
    data = QueryDict(mutable=True)
    for formset in story.extra_forms(rf.get('/')).values():
        _add_formset_data(data, formset)
    return data


@pytest.mark.django_db
def test_submitted_memberships_are_validated_and_saved(story, name, team, rf):
    hero = name('Hero')
    row = appearance(story, hero)
    earth = Universe.objects.create(name='Earth')
    data = post_data(story, rf)
    prefix = 'story_character_revisions-0-'
    data[prefix + 'universe'] = str(earth.pk)
    data[prefix + 'group_name'] = str(team.pk)

    invalid = story.extra_forms(rf.post('/', data))['characters_formset']
    assert not invalid.is_valid()
    assert 'not member' in str(invalid.errors)
    assert not row.group_name.exists()

    GroupMembership.objects.create(
        character=hero.character, group=team.group,
        membership_type=GroupMembershipType.objects.create(
            type='member', reverse_type='has member'))
    forms = story.extra_forms(rf.post('/', data))
    assert all(formset.is_valid() for formset in forms.values())
    story.process_extra_forms(forms)
    story.post_form_save()
    row.refresh_from_db()
    assert row.group_name.get() == team
    assert row.group_universe == earth
    assert story.story_group_revisions.get(group_name=team).universe == earth

    data = post_data(story, rf)
    del data[prefix + 'group_name']
    data[prefix + 'group_universe'] = ''
    forms = story.extra_forms(rf.post('/', data))
    assert all(formset.is_valid() for formset in forms.values())
    story.process_extra_forms(forms)
    story.post_form_save()
    row.refresh_from_db()
    assert not row.group_name.exists()
    assert row.group_universe is None


@pytest.mark.django_db
def test_initializing_submitted_rows_batches_reads(story, name, team, rf):
    def build(count):
        data = post_data(story, rf)
        request = rf.post('/', data)
        with CaptureQueriesContext(connection) as queries:
            forms = story.extra_forms(request)['characters_formset']
            assert forms.is_bound
            assert len(forms.initial_forms) == count
            for form in forms.initial_forms:
                assert form.fields['additional_information'].initial
        return len(queries)

    appearance(story, name('First')).group_name.add(team)
    single = build(1)
    for i in range(4):
        appearance(story, name(str(i))).group_name.add(team)
    assert build(5) == single


@pytest.mark.django_db
def test_saved_links_have_bounded_reads_and_no_writes(story, name, team):
    def add_pair(i):
        hero, civilian = name(f'Hero {i}'), name(f'Civilian {i}')
        identity(hero, civilian)
        appearance(story, hero).group_name.add(team)
        appearance(story, civilian)

    def check():
        with CaptureQueriesContext(connection) as queries:
            story.post_form_save()
        assert all(q['sql'].startswith('SELECT') for q in queries)
        return len(queries)

    story.story_group_revisions.create(
        changeset=story.changeset, group_name=team)
    add_pair(0)
    single = check()
    for i in range(1, 5):
        add_pair(i)
    assert check() == single


@pytest.mark.django_db
def test_missing_links_are_added_once_per_universe(story, name, team):
    earth = Universe.objects.create(name='Earth')
    civilian = name('Civilian')
    appearance(story, civilian)
    story.story_group_revisions.create(
        changeset=story.changeset, group_name=team, universe=earth,
        deleted=True)
    for label in ('Alpha', 'Beta'):
        hero = name(label)
        identity(hero, civilian)
        row = appearance(story, hero, universe=earth, group_universe=earth,
                         notes='Hero only')
        row.group_name.add(team)

    story.post_form_save()
    added = story.story_character_revisions.get(
        character=civilian, universe=earth)
    assert not added.group_name.exists()
    assert added.group_universe is None
    assert added.notes == ''
    assert story.story_group_revisions.filter(
        group_name=team, universe=earth, deleted=False).count() == 1


@pytest.mark.django_db
def test_deleted_and_ambiguous_identities_are_not_added(story, name, team):
    hero, civilian = name('Hero'), name('Civilian')
    identity(hero, civilian)
    appearance(story, hero)
    appearance(story, civilian, deleted=True)
    other, target = name('Other'), name('Target')
    identity(other, target)
    identity(other, target)
    appearance(story, other)
    appearance(story, name('Deleted'), deleted=True).group_name.add(team)

    story.post_form_save()
    assert story.story_character_revisions.count() == 4
    assert not story.story_group_revisions.exists()


@pytest.mark.django_db
def test_complete_links_still_clean_up_duplicate_groups(story, name, team):
    appearance(story, name('Hero')).group_name.add(team)
    kept = story.story_group_revisions.create(
        changeset=story.changeset, group_name=team, notes='Keep this one')
    story.story_group_revisions.create(
        changeset=story.changeset, group_name=team)

    story.post_form_save()
    assert story.story_group_revisions.get() == kept


@pytest.fixture
def member(story, name, team):
    kind = GroupMembershipType.objects.create(
        type='member', reverse_type='has member')

    def add(label):
        hero = name(label)
        GroupMembership.objects.create(
            character=hero.character, group=team.group, membership_type=kind)
        row = appearance(story, hero)
        row.group_name.add(team)
        return row
    return add


def submitted(story, rf, data):
    return story.extra_forms(rf.post('/', data))['characters_formset']


@pytest.mark.django_db
def test_character_validation_batches_choices_not_model_checks(story, member,
                                                               rf):
    def validate():
        forms = submitted(story, rf, post_data(story, rf))
        with CaptureQueriesContext(connection) as queries:
            assert forms.is_valid(), forms.errors
        return len(queries)

    member('Alpha')
    single = validate()
    for i in range(4):
        member(str(i))
    # One live model ForeignKey check per additional character.
    assert validate() == single + 4


@pytest.mark.django_db
def test_membership_uses_submitted_character_and_group(story, member, name,
                                                       team, rf):
    member('Alpha')
    member('Beta')
    alias = team.group.group_names.create(name='Another name')
    outsider = name('Outsider')
    data = post_data(story, rf)
    for i in range(2):
        data[f'story_character_revisions-{i}-group_name'] = str(alias.pk)
    data['story_character_revisions-1-character'] = str(outsider.pk)
    forms = submitted(story, rf, data)
    assert not forms.is_valid()
    assert not forms.errors[0]
    assert 'not member' in str(forms.errors[1])


@pytest.mark.django_db
def test_membership_rechecked_for_each_submission(story, member, rf):
    row = member('Alpha')
    data = post_data(story, rf)
    assert submitted(story, rf, data).is_valid()
    forms = submitted(story, rf, data)
    row.character.character.memberships.all().delete()
    assert not forms.is_valid()
    assert 'not member' in str(forms.errors[0])


@pytest.mark.django_db
@pytest.mark.parametrize('field, value, code', [
    ('character', 'bad', 'invalid_choice'),
    ('character', '', 'required'),
    ('character', '99999999', 'invalid_choice'),
    ('id', 'bad', 'invalid_choice'),
    ('id', '', 'required'),
    ('group_name', 'bad', 'invalid_pk_value'),
    ('group_name', '99999999', 'invalid_choice'),
    ('group_universe', '99999999', 'invalid_choice'),
])
def test_invalid_character_row_values(story, member, rf, field, value, code):
    member('Alpha')
    data = post_data(story, rf)
    data['story_character_revisions-0-' + field] = value
    forms = submitted(story, rf, data)
    assert not forms.is_valid()
    assert forms.forms[0].has_error(field, code)


@pytest.mark.django_db
@pytest.mark.parametrize('field', ['character', 'id', 'group_name'])
def test_per_row_restrictions_are_respected(story, member, rf, field):
    member('Alpha')
    member('Beta')
    forms = submitted(story, rf, post_data(story, rf))
    restricted = forms.forms[1].fields[field]
    restricted.queryset = restricted.queryset.none()
    assert not forms.is_valid()
    assert not forms.errors[0]
    assert forms.forms[1].has_error(field, 'invalid_choice')


@pytest.mark.django_db
def test_hidden_id_is_rechecked_after_form_construction(story, member, rf):
    row = member('Alpha')
    forms = submitted(story, rf, post_data(story, rf))
    assert forms.forms[0].instance.pk == row.pk
    row.delete()
    assert not forms.is_valid()
    assert forms.forms[0].has_error('id', 'invalid_choice')


@pytest.mark.django_db
@pytest.mark.parametrize('field', ['id', 'character', 'group_name'])
def test_batched_choices_still_run_row_validators(story, member, rf, field):
    def reject(value):
        raise ValidationError('Rejected', code='rejected')

    member('Alpha')
    member('Beta')
    forms = submitted(story, rf, post_data(story, rf))
    forms.forms[1].fields[field].validators.append(reject)
    assert not forms.is_valid()
    assert not forms.errors[0]
    assert forms.forms[1].has_error(field, 'rejected')


@pytest.mark.django_db
def test_new_character_and_changed_choice(story, member, name, rf):
    row = member('Alpha')
    new = name('New')
    data = post_data(story, rf)
    prefix = 'story_character_revisions-'
    data[prefix + '0-character'] = str(new.pk)
    del data[prefix + '0-group_name']
    data[prefix + '1-character'] = str(row.character_id)
    forms = submitted(story, rf, data)
    assert forms.is_valid(), forms.errors
    assert forms.forms[0].cleaned_data['character'] == new
    assert forms.forms[0].cleaned_data['id'].character_id == row.character_id
    assert forms.forms[1].cleaned_data['character'] == row.character
    assert forms.forms[1].cleaned_data['id'] is None


@pytest.mark.django_db
def test_group_universe_requires_a_group(story, member, rf):
    member('Alpha')
    data = post_data(story, rf)
    prefix = 'story_character_revisions-0-'
    del data[prefix + 'group_name']
    data[prefix + 'group_universe'] = str(Universe.objects.create().pk)
    forms = submitted(story, rf, data)
    assert not forms.is_valid()
    assert 'without a group' in str(forms.errors[0])
