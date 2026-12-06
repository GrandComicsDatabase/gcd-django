# -*- coding: utf-8 -*-


import re
import mock
import pytest

from dal import autocomplete
from django.forms import ValidationError

from apps.gcd.models import ALSO_KNOWN_AS_TRACKING, Issue
from apps.oi.forms import get_revision_form
from apps.oi.forms.series import (
    SeriesRevisionForm, get_series_bond_revision_form)
from apps.oi.models import SeriesBondRevision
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


@pytest.mark.django_db
def test_series_bond_type_menu_offers_also_known_as():
    """ The migration adds the type and the Bond type menu offers it. """
    form = get_series_bond_revision_form()()

    bond_type = form.fields['bond_type'].queryset.get(
        id=ALSO_KNOWN_AS_TRACKING)
    assert bond_type.name == 'issue_also_known_as'
    assert '<option value="%d">%s</option>' % (
        ALSO_KNOWN_AS_TRACKING, bond_type.description) in str(form)


@pytest.mark.django_db
@pytest.mark.parametrize('bond_type_id, with_issue, valid', [
    (ALSO_KNOWN_AS_TRACKING, False, False),
    (ALSO_KNOWN_AS_TRACKING, True, True),
    (1, False, True)])
def test_series_bond_form_also_known_as_needs_a_target_issue(
        series_bond_add_values, any_adding_changeset, bond_type_id,
        with_issue, valid):
    """ Only the also known as type needs a target issue. """
    target = series_bond_add_values['target']
    revision = SeriesBondRevision(changeset=any_adding_changeset,
                                  origin=series_bond_add_values['origin'],
                                  target=target)
    if with_issue:
        revision.target_issue = Issue.objects.create(
            series=target, number='1', sort_code=1)
    form = get_series_bond_revision_form(revision)(
        {'bond_type': bond_type_id, 'notes': ''}, instance=revision)

    assert form.is_valid() is valid
    if not valid:
        assert form.non_field_errors()[0].startswith(
            'This bond type needs an issue, not a series,')
