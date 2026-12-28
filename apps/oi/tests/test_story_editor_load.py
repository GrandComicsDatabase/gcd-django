"""Loading populated character and group tabs in the Story editor."""

import pytest

from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (
    Character, CharacterOrderType, CharacterRole, Group, Universe)
from apps.gcd.models.character import Multiverse
from apps.oi.models import (
    CharacterOrderRevision, CharacterThroughOrderRevision, StoryRevision)


@pytest.fixture
def populated_story(any_adding_changeset, story_add_values, any_language):
    story = StoryRevision.objects.create(changeset=any_adding_changeset,
                                         **story_add_values)
    universe = Universe.objects.create(name='Earth', designation='1')
    universe.verse = Multiverse.objects.create(name='Worlds',
                                               mainstream=universe)
    universe.save()
    role = CharacterRole.objects.create(name='Test cameo', sort_code=901)
    order = CharacterOrderRevision.objects.create(
        changeset=story.changeset, story_revision=story,
        type=CharacterOrderType.objects.create(name='Test order'))

    def add_row(number, with_details=True):
        hero = Character.objects.create(
            name=f'Hero {number}', language=any_language, universe=universe)
        name = hero.character_names.create(name=f'Alias {number}',
                                           sort_name=str(number))
        if not with_details:
            return story.story_character_revisions.create(
                changeset=story.changeset, character=name)
        group = Group.objects.create(name=f'Team {number}',
                                     language=any_language, universe=universe)
        team = group.group_names.create(name=f'Team & Co {number}',
                                        sort_name=str(number))
        story.story_group_revisions.create(
            changeset=story.changeset, group_name=team, universe=universe)
        row = story.story_character_revisions.create(
            changeset=story.changeset, character=name, role=role,
            universe=universe, group_universe=universe)
        row.group_name.add(team)
        CharacterThroughOrderRevision.objects.create(
            order=order, story_character=row, order_code=number)
        return row

    return story, add_row


def render_tabs(story, request):
    forms = story.extra_forms(request)
    return (forms['characters_formset'].as_p(), forms['groups_formset'].as_p())


@pytest.mark.django_db
@pytest.mark.parametrize('with_details', [False, True])
def test_populated_tabs_have_constant_query_count(populated_story, rf,
                                                  with_details):
    story, add_row = populated_story
    add_row(1, with_details)
    with CaptureQueriesContext(connection) as single:
        render_tabs(story, rf.get('/'))
    for number in range(2, 6):
        add_row(number, with_details)
    with CaptureQueriesContext(connection) as many:
        characters, groups = render_tabs(story, rf.get('/'))
    assert 'Alias 5' in characters
    if with_details:
        assert 'Team &amp; Co 5' in groups
    assert len(many) == len(single)


@pytest.mark.django_db
def test_loaded_tabs_match_normal_unbound_forms(populated_story, rf):
    story, add_row = populated_story
    first = add_row(1)
    second = add_row(2)
    second.group_name.add(first.group_name.get())
    add_row(3, with_details=False)
    # Validation also constructs unbound formsets with an empty POST.
    expected = render_tabs(story, rf.post('/'))
    actual = render_tabs(story, rf.get('/'))
    assert actual == expected
    characters, groups = actual
    assert 'current_character_id' in characters
    assert 'Test cameo' in characters
    assert 'Worlds : Earth - 1' in characters
    assert 'Worlds : Earth - 1' in groups
    forms = story.extra_forms(rf.get('/'))['characters_formset'].initial_forms
    assert forms[0].no_delete
    assert not getattr(forms[2], 'no_delete', False)
    teams = str(forms[1]['group_name'])
    assert teams.index('Team &amp; Co 1') < teams.index('Team &amp; Co 2')


@pytest.mark.django_db
def test_bound_character_uses_submitted_choice(populated_story, rf):
    story, add_row = populated_story
    first = add_row(1)
    second = add_row(2)
    prefix = 'story_character_revisions'
    data = {f'{prefix}-TOTAL_FORMS': '1', f'{prefix}-INITIAL_FORMS': '1',
            f'{prefix}-0-id': first.pk,
            f'{prefix}-0-character': second.character_id}
    forms = story.extra_forms(rf.post('/', data))
    form = forms['characters_formset'].forms[0]
    assert form.is_bound
    assert 'Alias 2' in str(form['character'])
    assert 'Alias 1' not in str(form['character'])
    selected = form.fields['character'].clean(second.character_id)
    assert selected == second.character
