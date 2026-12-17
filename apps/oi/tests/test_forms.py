# -*- coding: utf-8 -*-


import re
import mock
import pytest

from dal import autocomplete
from django.core.management import call_command
from django.db.models import Max
from django.forms import ValidationError

from apps.gcd.models import (
    Character, CharacterNameDetail, Group, GroupMembership, GroupNameDetail,
    Universe)
from apps.gcd.models.character import GroupMembershipType
from apps.oi.forms import get_revision_form
from apps.oi.forms.series import SeriesRevisionForm
from apps.oi.forms.story import (
    StoryCharacterRevisionForm, StoryCreditRevisionForm,
    StoryGroupRevisionForm, StoryRevisionForm)
from apps.oi.forms.support import KeywordsWidget, KeywordsField


@pytest.fixture
def tag_objects():

    foo = mock.MagicMock()
    foo.name = 'Foo'
    foo.slug = 'foo'

    bar_baz = mock.MagicMock()
    bar_baz.name = 'Bar Baz'
    bar_baz.slug = 'bar-baz'

    more_words = mock.MagicMock()
    more_words.name = 'these. are. more words'
    more_words.slug = 'these-are-more-words'

    return [mock.MagicMock(tag=bar_baz),
            mock.MagicMock(tag=foo),
            mock.MagicMock(tag=more_words)]


@pytest.fixture
def tag_list(tag_objects):
    return [o.tag.name for o in tag_objects]


@pytest.fixture
def tag_string(tag_list):
    return '; '.join(tag_list)


def test_keywords_widget(tag_objects, tag_string):
    # Semantically weird, but works for returning something
    # that iterates like a query set of tagged objects.
    value = mock.MagicMock()
    value.select_related.return_value = tag_objects

    kww = KeywordsWidget()
    html = kww.render("any name", value)

    value.select_related.assert_called_once_with('tag')

    # Note:  Not a raw string so that the embedded single quotes are easier.
    regex = 'value=[\'"]%s[\'"]' % tag_string
    assert re.search(regex, html)


def test_keywords_form_field_uses_correct_widget():
    kwf = KeywordsField()
    assert isinstance(kwf.widget, KeywordsWidget)


def test_keywords_form_field_clean_good_data(tag_string, tag_list):
    kwf = KeywordsField()
    data = kwf.clean(tag_string)
    assert data == tag_list


def test_keywords_form_field_clean_repeated_semicolons(tag_string, tag_list):
    kwf = KeywordsField()

    # Repeated a semicolon
    first, semicolon, remainder = tag_string.partition(';')
    modified = first + semicolon + semicolon + remainder

    # Add a trailing semicolon, not repeated
    modified += semicolon

    data = kwf.clean(modified)
    assert data == tag_list


def test_keywords_form_field_clean_unsorted(tag_list):
    unsorted_string = '; '.join(reversed(tag_list))
    kwf = KeywordsField()
    data = kwf.clean(unsorted_string)
    assert data == tag_list


def test_keywords_form_field_clean_required():
    kwf = KeywordsField()
    with pytest.raises(ValidationError):
        kwf.clean('')


def test_keywords_form_field_clean_none():
    kwf = KeywordsField(required=False)
    data = kwf.clean(None)
    assert data == []


def test_keywords_form_field_clean_empty_string():
    kwf = KeywordsField(required=False)
    data = kwf.clean('')
    assert data == []


def test_keywords_form_field_clean_bad_chars():
    kwf = KeywordsField()
    for c in KeywordsField._NOT_ALLOWED:
        with pytest.raises(ValidationError):
            kwf.clean(c)


@pytest.mark.parametrize('form_class', [StoryRevisionForm,
                                        StoryCreditRevisionForm,
                                        StoryCharacterRevisionForm,
                                        StoryGroupRevisionForm])
def test_story_autocomplete_selects_span_the_cell(form_class):
    """
    The plain select shows until Select2 replaces it on page load, so it
    spans the cell instead of the browser's default width. Select2 copies
    these classes to its box, which input.css already sizes, so lg:w-4/5
    would make the box narrower than the other fields.
    """
    select2_widgets = (autocomplete.ModelSelect2,
                       autocomplete.ModelSelect2Multiple)
    wrong_width = []
    for name, field in form_class.base_fields.items():
        if isinstance(field.widget, select2_widgets):
            classes = field.widget.attrs.get('class', '').split()
            if 'w-full' not in classes or 'lg:w-4/5' in classes:
                wrong_width.append(name)
    assert wrong_width == []


def test_series_edit_form_keeps_the_excluded_fields_of_the_base_form():
    """
    The form of an existing series leaves out imprint and format without
    adding them to the list of SeriesRevisionForm, which every series form
    of the process shares, however many times the form is built.
    """
    revision = mock.MagicMock(source_name='series')
    excluded = list(SeriesRevisionForm.Meta.exclude)

    for _ in range(2):
        form_class = get_revision_form(revision, user=mock.MagicMock())
        assert 'imprint' not in form_class.base_fields
        assert 'format' not in form_class.base_fields

    assert SeriesRevisionForm.Meta.exclude == excluded


def _missing_id(model):
    """
    An id that no row of the model has, as a picker sends for a record
    that was deleted after the page was opened.
    """
    return (model.objects.aggregate(Max('id'))['id__max'] or 0) + 1


@pytest.mark.django_db
def test_story_character_form_group_not_found_is_a_field_error():
    """
    A group name that is not in the database is refused with an error on
    the group field of the character row; the form does not stop with a
    server error.
    """
    form = StoryCharacterRevisionForm(
        data={'group_name': [str(_missing_id(GroupNameDetail))]})

    assert form.is_valid() is False
    assert 'group_name' in form.errors


@pytest.mark.django_db
def test_story_character_form_group_universe_not_found_is_a_field_error():
    """
    A group universe that is not in the database is refused with an error
    on the group universe field; the form does not stop with a server
    error.
    """
    form = StoryCharacterRevisionForm(
        data={'group_universe': str(_missing_id(Universe))})

    assert form.is_valid() is False
    assert 'group_universe' in form.errors


@pytest.mark.django_db
def test_story_character_form_group_universe_with_group_not_found():
    """
    With a group universe and a group name that is not in the database,
    the error is on the group field only: the row has a group, so the
    message "Cannot select a group universe without a group." does not
    show.
    """
    universe = Universe.objects.create(
        multiverse='Test Multiverse', name='Test Universe',
        designation='Earth-T', description='', notes='')
    form = StoryCharacterRevisionForm(
        data={'group_universe': str(universe.id),
              'group_name': [str(_missing_id(GroupNameDetail))]})

    assert form.is_valid() is False
    assert 'group_name' in form.errors
    assert form.non_field_errors() == []


@pytest.fixture
def member_row(db):
    """
    The ids a character row of a sequence sends for the seeded character,
    one of its groups and a universe: the character is a member of the
    group, so the group may be picked for the row.
    """
    call_command('seed_development_data', verbosity=0)
    character = Character.objects.get(name='[GCD DEV] Captain Example')
    group = Group.objects.get(name='[GCD DEV] Example League')
    membership_type, _ = GroupMembershipType.objects.get_or_create(
      type='member', defaults={'reverse_type': 'members'})
    GroupMembership.objects.get_or_create(
      character=character, group=group,
      defaults={'membership_type': membership_type, 'notes': ''})
    return {
      'character': str(CharacterNameDetail.objects.get(
        character=character, name='[GCD DEV] Captain Example').id),
      'group_name': [str(GroupNameDetail.objects.get(
        group=group, name='[GCD DEV] Example League').id)],
      'group_universe': str(Universe.objects.get(
        name='[GCD DEV] Main Universe').id),
    }


def test_story_character_form_plain_row_is_valid(member_row):
    """
    A character row with neither a group nor a group universe is valid.
    """
    form = StoryCharacterRevisionForm(
        data={'character': member_row['character']})

    assert form.is_valid() is True, form.errors


def test_story_character_form_group_universe_without_group(member_row):
    """
    A character row with a group universe and no group is refused with
    "Cannot select a group universe without a group.".
    """
    form = StoryCharacterRevisionForm(
        data={'character': member_row['character'],
              'group_universe': member_row['group_universe']})

    assert form.is_valid() is False
    assert form.non_field_errors() == [
        'Cannot select a group universe without a group.']


def test_story_character_form_group_universe_with_group_is_valid(
        member_row):
    """
    A character row with a group universe and a group of the character
    is valid.
    """
    form = StoryCharacterRevisionForm(data=member_row)

    assert form.is_valid() is True, form.errors
