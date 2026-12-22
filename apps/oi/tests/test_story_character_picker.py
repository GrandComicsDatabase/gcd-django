"""Story character pickers: search on typing, but allow scoped browsing."""

import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.conf import settings

from apps.gcd.models import Character
from apps.oi.forms.story import StoryCharacterRevisionForm, StoryRevisionForm

NODE = shutil.which('node')


def test_appearing_characters_search_starts_with_one_character():
    """Opening the unrestricted picker should not fetch a page of names."""
    form = StoryRevisionForm(user=MagicMock())
    html = str(form['appearing_characters'])
    assert 'data-minimum-input-length="1"' in html
    widget = form.fields['appearing_characters'].widget
    assert widget.forward == ['language_code']


def test_scoped_character_pickers_still_open_without_typing():
    """A selected group or ordered character can offer members or aliases."""
    form = StoryRevisionForm(user=MagicMock())
    assert 'data-minimum-input-length' not in str(form['group_members'])
    row = StoryCharacterRevisionForm()
    assert 'data-minimum-input-length' not in str(row['character'])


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
    script = Path(settings.STATICFILES_DIRS[0], 'js', 'oi',
                  'storyrevision_form_utils.js')
    # Exercise the picker events without loading the rest of the Story form.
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
        $: () => ({on() {}, change() {}, ready() {}}),
        clearTimeout: id => calls.push(id)
    });
const start = name => init({detail: {element: {name}}});
start('group_members');
start('character');
assert.deepEqual(listeners, {});
start('appearing_characters');
listeners['results:message']({message: 'noResults'});
assert.deepEqual(calls, []);
listeners['results:message']({message: 'inputTooShort'});
assert.deepEqual(calls, [42, 'abort']);
calls.length = 0;
listeners.close();
assert.deepEqual(calls, [42, 'abort']);
"""
    subprocess.run([NODE, '-e', check, str(script)], check=True)
