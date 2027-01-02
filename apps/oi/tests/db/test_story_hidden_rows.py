# -*- coding: utf-8 -*-
"""
The sequence form hides, while they are empty, the fields that the save
refuses for the sequence type, and Synopsis on a blank page.
"""

import html
import json
import re

import pytest

from django.urls import reverse

from crispy_forms.layout import HTML

from apps.gcd.models import (Feature, FeatureLogo, FeatureNameDetail,
                             FeatureType, StoryArc, StoryType)
from apps.oi.forms.story import (StoryRevisionForm, _hidden_rows,
                                 get_story_revision_form)
from apps.oi.models import CTYPES, StoryRevision

FEATURE_AND_GENRE = {'feature', 'feature_name', 'feature_genres',
                     'feature_logo', 'genre', 'selected_genres'}

# what the form keeps on a blank page: the wiki takes none of these away
# from a blank page (Title.md, Pencils.md and the other credit pages,
# Formatting_Documentation.md for the No ... boxes)
SHOWN_ON_BLANK_PAGES = {
  'title', 'title_inferred', 'first_line', 'job_number', 'script',
  'pencils', 'inks', 'colors', 'letters', 'editing', 'no_script',
  'no_pencils', 'no_inks', 'no_colors', 'no_letters', 'no_editing',
  'story_credit_revisions', 'creator_help', 'characters', 'universe',
  'appearing_characters', 'group_name', 'group_members',
  'story_character_revisions', 'story_group_revisions',
  'characters_heading', 'character_order', 'reprint_notes', 'keywords',
  'keyword_objects', 'type', 'page_count', 'page_count_uncertain', 'notes',
  'comments'}


def _hidden_names(type_name):
    """
    The names of the form rows that the type hides, looked up as
    storyrevision_form_utils.js looks them up: by type id, else the entry
    for the other types; with no type chosen yet nothing is hidden.
    """
    hidden_rows = _hidden_rows()
    if type_name is None:
        return set()
    type_id = StoryType.objects.get(name=type_name).id
    groups = hidden_rows.get(type_id, hidden_rows.get('other', []))
    return {name for rows, shown_by in groups for name in rows}


@pytest.mark.django_db
def test_rows_hidden_by_type():
    """
    The rows hidden for each type, written from the table of the fields
    that the save refuses: feature and genre on credits pages, statements
    of ownership, blank pages and tables of contents, the feature logo
    also on covers, the story arc on all types but comic story, and
    Synopsis on blank pages.
    """
    assert _hidden_names(None) == set()
    assert _hidden_names('comic story') == set()
    assert _hidden_names('cover') == {'feature_logo', 'story_arc'}
    assert _hidden_names('letters page') == {'story_arc'}
    for type_name in ['credits, title page', 'table of contents',
                      'statement of ownership']:
        assert _hidden_names(type_name) == FEATURE_AND_GENRE | {'story_arc'}
    assert _hidden_names('blank page(s)') == \
        FEATURE_AND_GENRE | {'story_arc', 'synopsis'}


@pytest.mark.django_db
def test_blank_pages_keep_fields_the_wiki_allows():
    """
    A blank page keeps its title, first line, job number, credits,
    characters, reprint notes and keywords: no wiki rule takes them away.
    """
    assert not SHOWN_ON_BLANK_PAGES & _hidden_names('blank page(s)')


def _html_rows(layout):
    """The HTML snippets of a crispy layout, also inside tabs."""
    for field in layout.fields:
        if isinstance(field, HTML):
            yield field.html
        elif hasattr(field, 'fields'):
            yield from _html_rows(field)


@pytest.mark.django_db
@pytest.mark.parametrize('use_tabs', [False, True])
def test_hidden_rows_exist_in_the_form(any_indexer, use_tabs):
    """Each hidden row is a field or a marked row of the form."""
    any_indexer.indexer.use_tabs = use_tabs
    form = StoryRevisionForm(user=any_indexer, instance=StoryRevision())
    rows_html = ''.join(_html_rows(form.helper.layout))
    for groups in _hidden_rows().values():
        for rows, shown_by in groups:
            assert set(shown_by) <= set(rows)
            for name in rows:
                assert name in form.fields or \
                    'data-field="%s"' % name in rows_html, name
    # only the two genre rows without a field are marked, each as a row
    assert re.findall(r'<(\w+)[^>]*data-field="(\w+)"', rows_html) == \
        [('tr', 'feature_genres'), ('tr', 'selected_genres')]


@pytest.mark.django_db
def test_edit_page_tells_the_rows_to_hide(client, any_indexer,
                                          any_edit_story_rev):
    """The Type field of the page carries the rows each type hides."""
    # the edit page of a sequence is that of a change to its issue
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    any_indexer.is_superuser = True
    any_indexer.save()
    client.force_login(any_indexer)
    response = client.get(reverse('edit_revision', kwargs={
      'model_name': 'story', 'id': any_edit_story_rev.id}))

    assert response.status_code == 200
    select = re.search(r'<select name="type"[^>]*>',
                       response.content.decode()).group(0)
    hidden_rows = re.search(r'data-hidden-rows="([^"]*)"', select).group(1)
    assert json.loads(html.unescape(hidden_rows)) == \
        json.loads(json.dumps(_hidden_rows()))


# the refusals of the save of beta, which this form does not change
FEATURE_REFUSED = 'The sequence type cannot have a feature.'
REFUSALS = {
  'feature': [FEATURE_REFUSED],
  'feature_name': [FEATURE_REFUSED],
  'feature_logo': [FEATURE_REFUSED, 'No feature logos for cover sequences.'],
  'genre': ['The sequence type cannot have a genre.'],
  'story_arc': ['The sequence type cannot have a story arc.'],
}


@pytest.fixture
def feature_values(any_language):
    """A value for each field that holds a feature, a genre or an arc."""
    feature = Feature.objects.create(
      name='Some Feature', sort_name='Some Feature', disambiguation='',
      genre='humor', language=any_language,
      feature_type=FeatureType.objects.get_or_create(
        id=1, defaults={'name': 'Character'})[0],
      year_first_published=1940, notes='')
    name = FeatureNameDetail.objects.create(
      feature=feature, name='Some Feature', sort_name='Some Feature',
      is_official_name=True)
    logo = FeatureLogo.objects.create(name='Some Logo',
                                      sort_name='Some Logo', notes='')
    logo.feature.add(feature)
    logo.feature_name.add(name)
    arc = StoryArc.objects.create(name='Some Arc', sort_name='Some Arc',
                                  language=any_language, description='',
                                  notes='')
    return {'feature': 'Some Feature', 'feature_name': [str(name.id)],
            'feature_logo': [str(logo.id)], 'genre': ['humor'],
            'story_arc': [str(arc.id)]}


@pytest.mark.django_db
def test_save_refuses_each_hidden_field(any_indexer, any_edit_story_rev,
                                        feature_values):
    """
    For every type the form offers, a hidden field that holds a value is
    refused by the save; Synopsis on a blank page is the one exception,
    as the save accepts it.
    """
    form_class = get_story_revision_form(revision=any_edit_story_rev,
                                         user=any_indexer)
    types = form_class.base_fields['type'].queryset
    assert types.filter(name__in=['comic story', 'cover', 'blank page(s)',
                                  'credits, title page',
                                  'table of contents',
                                  'statement of ownership']).count() == 6
    checked = 0
    for story_type in types:
        for name in _hidden_names(story_type.name) - {'synopsis'}:
            if name not in REFUSALS:
                # a row of the genre or the feature without a field
                assert name in FEATURE_AND_GENRE, name
                continue
            data = {'sequence_number': '0', 'type': str(story_type.id),
                    'title': '', 'language_code': 'en',
                    name: feature_values[name]}
            form = form_class(data, instance=StoryRevision())
            assert not form.is_valid(), (story_type.name, name)
            assert set(form.non_field_errors()) & set(REFUSALS[name]), \
                (story_type.name, name, form.non_field_errors())
            checked += 1
    # 4 types without feature and genre, 4 fields each, the logo on
    # covers, and the story arc on every type but comic story
    assert checked == 4 * 4 + 1 + types.count() - 1
