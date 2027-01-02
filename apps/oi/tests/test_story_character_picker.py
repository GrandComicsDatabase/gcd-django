"""Story pickers: search on typing, but allow scoped browsing."""

import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.conf import settings
from django.urls import reverse

from apps.gcd.models import Character, FeatureLogo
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


def test_feature_logos_wait_for_input():
    """Keep thumbnails and both filters when waiting for one character."""
    form = StoryRevisionForm(user=MagicMock())
    html = str(form['feature_logo'])
    assert reverse('feature_logo_autocomplete') in html
    assert 'data-minimum-input-length="1"' in html
    widget = form.fields['feature_logo'].widget
    assert widget.attrs['data-html'] is True
    assert widget.forward == ['language_code', 'type']


@pytest.mark.django_db
def test_feature_logos_redisplay_selected_logos():
    """Saved and submitted logos appear without an autocomplete request."""
    logo = FeatureLogo.objects.create(name='Strip', sort_name='Strip')
    initial = {'feature_logo': [logo.pk]}
    data = {'feature_logo': [str(logo.pk)]}
    for form in (StoryRevisionForm(user=MagicMock(), initial=initial),
                 StoryRevisionForm(user=MagicMock(), data=data)):
        html = str(form['feature_logo'])
        assert f'value="{logo.pk}" selected' in html
        assert logo.name in html


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_clearing_or_closing_cancels_old_name_searches():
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
const start = (name, minimumInputLength) =>
    init({detail: {element: {name, dataset: {minimumInputLength}}}});
start('group_members');
start('character');
start('story_arc');
assert.deepEqual(listeners, {});
for (const name of ['appearing_characters', 'feature_logo']) {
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
