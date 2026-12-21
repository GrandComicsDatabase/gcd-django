"""
The forms of a sequence and of its credits, characters and groups take
the rows that their instance already holds, so that the form check of
Submit does not read them again. Any other value is read and checked as
Django does, with its own messages, and a revision still refuses a key
that is not the row it holds.
"""

import pytest

from django.core.exceptions import ValidationError

from apps.gcd.models import Universe
from apps.oi.forms.story import (LoadedModelChoiceField,
                                 LoadedModelMultipleChoiceField,
                                 StoryGroupRevisionForm)
from apps.oi.models import StoryCreditRevision, StoryGroupRevision
from apps.oi.tests.test_submit_character_queries import SubmitCast


@pytest.fixture
def cast(any_language):
    """The artist, the team and the universes of the cast of Submit."""
    return SubmitCast(any_language)


def _universe(name):
    """A universe with the given name."""
    return Universe.objects.create(
      name=name, designation='', year_first_published=1950,
      description='', notes='')


@pytest.mark.django_db
def test_loaded_row_for_its_own_id(django_assert_num_queries):
    """The id of the loaded row gives that row, without a statement."""
    first = _universe('First')
    field = LoadedModelChoiceField(queryset=Universe.objects.all())
    field.loaded = first
    with django_assert_num_queries(0):
        assert field.clean(str(first.id)) is first


@pytest.mark.django_db
def test_other_id_is_read_and_checked():
    """
    Another id gives the row that Django reads for it, and an id of no
    row gives Django's message.
    """
    first, second = _universe('First'), _universe('Second')
    field = LoadedModelChoiceField(queryset=Universe.objects.all())
    field.loaded = first
    assert field.clean(str(second.id)) == second
    with pytest.raises(ValidationError) as error:
        field.clean(str(second.id + 1000))
    assert error.value.messages == [
      'Select a valid choice. That choice is not one of the available '
      'choices.']


@pytest.mark.django_db
def test_loaded_rows_for_their_own_ids(django_assert_num_queries):
    """The ids of the loaded rows give those rows, without a statement."""
    first, second = _universe('First'), _universe('Second')
    loaded = list(Universe.objects.filter(id__in=[first.id, second.id]))
    field = LoadedModelMultipleChoiceField(queryset=Universe.objects.all())
    field.loaded = loaded
    with django_assert_num_queries(0):
        assert field.clean([str(second.id), str(first.id)]) is loaded


@pytest.mark.django_db
def test_other_ids_are_read_and_checked():
    """
    Ids other than those of the loaded rows give the rows that Django
    reads for them, and an id of no row gives Django's message.
    """
    first, second = _universe('First'), _universe('Second')
    field = LoadedModelMultipleChoiceField(queryset=Universe.objects.all())
    field.loaded = [first]
    both = field.clean([str(first.id), str(second.id)])
    assert list(both) == [first, second]
    assert list(field.clean([str(second.id)])) == [second]
    missing = str(second.id + 1000)
    with pytest.raises(ValidationError) as error:
        field.clean([str(first.id), missing])
    assert error.value.messages == [
      'Select a valid choice. %s is not one of the available choices.'
      % missing]


@pytest.mark.django_db
def test_fewer_ids_than_the_loaded_rows():
    """
    Ids that are only some of the loaded rows give the rows of those ids
    only, not all the loaded rows: a value left out stays out.
    """
    first, second = _universe('First'), _universe('Second')
    field = LoadedModelMultipleChoiceField(queryset=Universe.objects.all())
    field.loaded = [first, second]
    assert list(field.clean([str(second.id)])) == [second]


@pytest.mark.django_db
def test_filtered_choice_is_checked(cast):
    """
    A field that takes only some rows checks the row of its instance
    against them: the instance holding the row does not make it valid.
    """
    class OnlyOtherUniverse(StoryGroupRevisionForm):
        """The group form, with the second universe of the cast only."""

        universe = LoadedModelChoiceField(
          queryset=Universe.objects.filter(id=cast.other_universe.id),
          required=False)

    revision = StoryGroupRevision(group_name=cast.team,
                                  universe=cast.universe)
    data = {'group_name': str(cast.team.id),
            'universe': str(cast.universe.id), 'notes': ''}
    assert StoryGroupRevisionForm(data, instance=revision).is_valid()
    form = OnlyOtherUniverse(data, instance=revision)
    assert not form.is_valid()
    assert form.errors['universe'] == [
      'Select a valid choice. That choice is not one of the available '
      'choices.']


@pytest.mark.django_db
def test_key_other_than_the_held_row_is_checked(cast,
                                                django_assert_num_queries):
    """
    A revision that holds the row of its key does not read it again to
    check it; a key that is not the id of that row is checked and
    refused when no row has it.
    """
    revision = StoryCreditRevision(creator=cast.artist)
    others = [field.name for field in StoryCreditRevision._meta.fields
              if field.name != 'creator']
    with django_assert_num_queries(0):
        revision.clean_fields(exclude=others)
    revision.creator_id = cast.artist.id + 1000
    with pytest.raises(ValidationError) as error:
        revision.clean_fields(exclude=others)
    assert list(error.value.message_dict) == ['creator']
