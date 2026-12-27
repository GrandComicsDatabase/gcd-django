"""Name pickers: search on typing, but allow scoped browsing."""

import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.conf import settings
from django.urls import reverse

from apps.gcd.models import Character, Feature, FeatureType
from apps.oi.forms.feature import FeatureLogoRevisionForm
from apps.oi.forms.story import StoryCharacterRevisionForm, StoryRevisionForm

NODE = shutil.which('node')
PICKER_JS = 'js/oi/name_picker.js'


def test_appearing_characters_search_starts_with_one_character():
    """Opening the unrestricted picker should not fetch a page of names."""
    form = StoryRevisionForm(user=MagicMock())
    html = str(form['appearing_characters'])
    assert 'data-minimum-input-length="1"' in html
    widget = form.fields['appearing_characters'].widget
    assert widget.forward == ['language_code']
    assert PICKER_JS in str(form.media)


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


def _feature_form(form_class, **kwargs):
    if form_class is StoryRevisionForm:
        kwargs['user'] = MagicMock()
    return form_class(**kwargs)


@pytest.mark.parametrize('form_class, forward', [
    (StoryRevisionForm, ['language_code', 'type']),
    (FeatureLogoRevisionForm, []),
])
def test_feature_names_wait_for_input(form_class, forward):
    """Both Feature Name pickers start searching with one character."""
    form = _feature_form(form_class)
    html = str(form['feature_name'])
    assert reverse('feature_name_autocomplete') in html
    assert 'data-minimum-input-length="1"' in html
    assert form.fields['feature_name'].widget.forward == forward
    assert PICKER_JS in str(form.media)
    if form_class is StoryRevisionForm:
        assert 'data-minimum-input-length' not in str(form['feature_logo'])


@pytest.mark.django_db
@pytest.mark.parametrize('form_class', [StoryRevisionForm,
                                        FeatureLogoRevisionForm])
def test_feature_names_redisplay_selected_aliases(any_language, form_class):
    """Saved and submitted selections do not require a search."""
    feature = Feature.objects.create(
      name='Test strip', sort_name='Test strip', language=any_language,
      feature_type=FeatureType.objects.create(name='Strip'))
    alias = feature.feature_names.create(name='Alias', sort_name='Alias')
    initial = {'feature_name': [alias.pk]}
    data = {'feature_name': [str(alias.pk)]}
    for form in (_feature_form(form_class, initial=initial),
                 _feature_form(form_class, data=data)):
        html = str(form['feature_name'])
        assert f'value="{alias.pk}" selected' in html
        assert 'Alias' in html


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_clearing_or_closing_cancels_old_name_searches():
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
start('feature_logo');
assert.deepEqual(listeners, {});
for (const name of ['feature_name', 'appearing_characters']) {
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
