"""Character pickers: search on typing, but allow scoped browsing."""

import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.conf import settings

from apps.gcd.models import Character, CharacterRelationType
from apps.oi.forms.character import (CharacterRelationRevisionForm,
                                     GroupMembershipRevisionForm,
                                     get_character_relation_revision_form)
from apps.oi.forms.story import StoryCharacterRevisionForm, StoryRevisionForm

NODE = shutil.which('node')
PICKER_JS = 'js/oi/name_picker.js'
CHARACTER_FIELDS = [
    (CharacterRelationRevisionForm, 'from_character'),
    (CharacterRelationRevisionForm, 'to_character'),
    (GroupMembershipRevisionForm, 'character'),
]


@pytest.mark.parametrize('form_class, field', CHARACTER_FIELDS)
def test_character_search_starts_with_one_character(form_class, field):
    """The relation and membership pickers should not load a blank page."""
    form = form_class()
    assert 'data-minimum-input-length="1"' in str(form[field])
    assert PICKER_JS in str(form.media)


@pytest.mark.django_db
@pytest.mark.parametrize('form_class, field', CHARACTER_FIELDS)
def test_selected_character_redisplay(any_language, form_class, field):
    """Initial and submitted characters are visible without a search."""
    hero = Character.objects.create(name='Test Hero', sort_name='Test Hero',
                                    language=any_language)
    if form_class is CharacterRelationRevisionForm:
        CharacterRelationType.objects.get_or_create(
          id=1, defaults={'type': 'republished as',
                          'reverse_type': 'originally published as'})
        form_class = get_character_relation_revision_form()
        data = {'from_character': hero.pk, 'to_character': hero.pk,
                'relation_type': '1'}
    else:
        data = {'character': hero.pk}
    bound = form_class(data=data)
    assert not bound.is_valid()
    for form in (form_class(initial={field: hero.pk}), bound):
        html = str(form[field])
        assert f'value="{hero.pk}" selected' in html
        assert 'Test Hero' in html


def test_appearing_characters_search_starts_with_one_character():
    """Opening the unrestricted picker should not fetch a page of names."""
    form = StoryRevisionForm(user=MagicMock())
    html = str(form['appearing_characters'])
    assert 'data-minimum-input-length="1"' in html
    assert PICKER_JS in str(form.media)
    widget = form.fields['appearing_characters'].widget
    assert widget.forward == ['language_code']


def test_scoped_character_pickers_still_open_without_typing():
    """A selected group or ordered character can offer members or aliases."""
    form = StoryRevisionForm(user=MagicMock())
    assert 'data-minimum-input-length' not in str(form['group_members'])
    row = StoryCharacterRevisionForm()
    assert 'data-minimum-input-length' not in str(row['character'])
    membership = GroupMembershipRevisionForm()
    assert 'data-minimum-input-length' not in str(membership['group'])


@pytest.mark.django_db
def test_appearing_characters_redisplays_selected_names(any_language):
    """A previously selected name is available before the first search."""
    hero = Character.objects.create(name='Test Hero', sort_name='Test Hero',
                                    language=any_language)
    alias = hero.character_names.create(name='Alias', sort_name='Alias')
    form = StoryRevisionForm(user=MagicMock(),
                             initial={'appearing_characters': [alias.pk]})
    html = str(form['appearing_characters'])
    assert f'value="{alias.pk}" selected' in html
    assert 'Alias' in html


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_clearing_or_closing_cancels_old_character_searches():
    """A late result must not replace the prompt after clearing the input."""
    script = Path(settings.STATICFILES_DIRS[0], PICKER_JS)
    check = """
const assert = require('assert').strict;
const calls = [];
const listeners = {};
const picker = {
    dataAdapter: {
        _queryTimeout: 42,
        _request: {abort: () => calls.push('abort')}
    },
    on: (name, handler) => { listeners[name] = handler; }
};
let init;
require('vm').runInNewContext(
    require('fs').readFileSync(process.argv[1], 'utf8'), {
        document: {addEventListener(name, fn) {
            if (name === 'dal-element-initialized') init = fn;
        }},
        django: {jQuery: () => ({data: () => picker})},
        clearTimeout: id => calls.push(id)
    });
const start = (name, minimumInputLength) =>
    init({detail: {element: {name, dataset: {minimumInputLength}}}});
start('group_members');
start('character');
start('group');
assert.deepEqual(listeners, {});
for (const name of ['appearing_characters', 'from_character', 'to_character',
                    'character']) {
    delete listeners.close;
    delete listeners['results:message'];
    start(name, '1');
    listeners['results:message']({message: 'noResults'});
    assert.deepEqual(calls, []);
    listeners['results:message']({message: 'inputTooShort'});
    assert.deepEqual(calls, [42, 'abort']);
    calls.length = 0;
    listeners.close();
    assert.deepEqual(calls, [42, 'abort']);
    calls.length = 0;
}
"""
    subprocess.run([NODE, '-e', check, str(script)], check=True)
