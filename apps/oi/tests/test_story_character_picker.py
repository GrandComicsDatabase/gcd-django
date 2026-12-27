"""Name pickers: search on typing, but allow scoped browsing."""

import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.conf import settings
from django.urls import reverse

from apps.gcd.models import Character, Creator
from apps.oi.forms.creator import (CreatorArtInfluenceRevisionForm,
                                   CreatorRelationRevisionForm)
from apps.oi.forms.issue import IssueCreditRevisionForm
from apps.oi.forms.story import (StoryCharacterRevisionForm,
                                 StoryCreditRevisionForm, StoryRevisionForm)
from apps.stddata.models import Date, Script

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


@pytest.mark.parametrize('form_class, field, prefix, forward', [
    (StoryCreditRevisionForm, 'creator', 'story_credit_revisions-2', ['year']),
    (IssueCreditRevisionForm, 'creator', 'issue_credit_revisions-1', []),
    (CreatorArtInfluenceRevisionForm, 'influence_link', None, []),
    (CreatorRelationRevisionForm, 'from_creator', None, []),
    (CreatorRelationRevisionForm, 'to_creator', None, []),
])
def test_creator_names_wait_for_input(form_class, field, prefix, forward):
    """All broad Creator Name fields accept a single typed character."""
    form = form_class(prefix=prefix)
    html = str(form[field])
    assert reverse('creator_name_autocomplete') in html
    assert 'data-minimum-input-length="1"' in html
    assert form.fields[field].widget.forward == forward
    if form_class is not StoryCreditRevisionForm:
        assert PICKER_JS in str(form.media)


def test_creator_specific_pickers_still_open_without_typing():
    """A selected creator already narrows the list to relevant options."""
    for form, field, source in [
        (StoryCreditRevisionForm(), 'signature', 'creator'),
        (CreatorRelationRevisionForm(), 'creator_name', 'from_creator'),
    ]:
        assert 'data-minimum-input-length' not in str(form[field])
        assert form.fields[field].widget.forward == [source]


@pytest.mark.django_db
@pytest.mark.parametrize('form_class', [StoryCreditRevisionForm,
                                        IssueCreditRevisionForm])
def test_selected_credit_survives_redisplay(form_class):
    Script.objects.get_or_create(
      id=Script.LATIN_PK, defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                                    'name': 'Latin'})
    artist = Creator.objects.create(
      gcd_official_name='Test Artist',
      birth_date=Date.objects.create(year='1940'))
    name = artist.creator_names.create(name='Test Alias')
    for form in (form_class(initial={'creator': name.pk}),
                 form_class(data={'creator': str(name.pk)})):
        html = str(form['creator'])
        assert f'value="{name.pk}" selected' in html
        assert 'Test Alias' in html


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
start('story_credit_revisions-2-signature');
start('creator_name');
assert.deepEqual(listeners, {});
for (const name of ['story_credit_revisions-2-creator',
                    'appearing_characters']) {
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
