# -*- coding: utf-8 -*-
"""A button puts the title of a sequence or an issue in title case."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from django.conf import settings
from django.urls import reverse

from apps.oi.models import CTYPES
from apps.stddata.models import Language

TITLE_CASE_JS = Path(settings.STATICFILES_DIRS[0], 'js', 'oi', 'title_case.js')
NODE = shutil.which('node')
# loads the script and prints a function of it, put in for %s, of each
# title read from stdin
RUN_SCRIPT = (
    "const fs = require('fs');"
    "require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));"
    "const titles = JSON.parse(fs.readFileSync(0, 'utf8'));"
    "console.log(JSON.stringify(titles.map(%s)));")
# a click on the button for the title read from stdin, with the warning of
# an earlier click still shown; prints the field, whether the warning is
# shown after the click and whether it is still shown after an edit
RUN_BUTTON = (
    "const fs = require('fs');"
    "require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));"
    "const classes = new Set();"
    "const warning = {classList: {add: name => classes.add(name),"
    "  toggle: (name, on) => on ? classes.add(name) : classes.delete(name)}};"
    "const edits = [];"
    "const field = {value: JSON.parse(fs.readFileSync(0, 'utf8')),"
    "  parentElement: {querySelector: () => warning},"
    "  addEventListener: (type, listener) => edits.push([type, listener])};"
    "titleCaseField(field);"
    "const shown = () => !classes.has('hidden');"
    "const clicked = [field.value, shown()];"
    "edits.forEach(([type, listener]) => type === 'input' && listener());"
    "console.log(JSON.stringify(clicked.concat(shown())));")


def _run_script(script, data):
    """Run a script that loads title_case.js; return what it prints."""
    result = subprocess.run([NODE, '-e', script, str(TITLE_CASE_JS)],
                            input=json.dumps(data), capture_output=True,
                            text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture
def indexer_client(client, any_indexer):
    """A logged in indexer with superuser rights."""
    any_indexer.is_superuser = True
    any_indexer.save()
    client.force_login(any_indexer)
    return client


def _edit_page(client, story_revision, model_name):
    """Return the edit page and the label of its title field."""
    # the edit page of a sequence is that of a change to its issue
    changeset = story_revision.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    revision = {'story': story_revision,
                'issue': changeset.issuerevisions.get()}[model_name]
    url = reverse('edit_revision', kwargs={'model_name': model_name,
                                           'id': revision.id})
    response = client.get(url)

    assert response.status_code == 200
    page = response.content.decode()
    label = re.search(r'<label for="id_title"[^>]*>(.*?)</label>', page,
                      re.S)
    assert label
    return page, label.group(1)


@pytest.mark.django_db
@pytest.mark.parametrize('model_name', ['story', 'issue'])
def test_title_has_title_case_button(indexer_client, any_edit_story_rev,
                                     model_name):
    """The title of a series in English has the button."""
    series = any_edit_story_rev.issue.series
    series.language = Language.objects.get_or_create(
      code='en', defaults={'name': 'English'})[0]
    series.save()
    # both forms read the language from this series
    assert any_edit_story_rev.changeset.issuerevisions.get().series == series

    page, label = _edit_page(indexer_client, any_edit_story_rev, model_name)

    # the button sits in the label and changes the field of the label
    assert re.search(
      r'<button type="button" [^>]*'
      r'onclick="titleCaseField\(this\.parentElement\.control\)"', label)
    # behind the field name, as To Official in the creator tab: the name,
    # its colon, then the button, and no colon after the button
    assert re.match(r'\s*Title: <br class="max-sm:hidden"><button ', label)
    assert re.search(r'</button>(\s*<a [^>]*>\[\?\]</a>)?\s*$', label)
    # the rule of the button comes from a static script
    assert 'src="/static/js/oi/title_case.js"' in page
    # only the title has it: the feature keeps the spelling it is given
    assert page.count('titleCaseField(') == 1
    # its warning waits hidden next to the field, in the cell of the field
    cell = re.search(r'<input [^>]*id="id_title".*?</td>', page, re.S)
    assert cell
    warning = re.search(r'<p data-title-case="warning" '
                        r'class="hidden [^"]*">([^<]*)</p>', cell.group(0))
    assert warning
    assert 'abbreviations' in warning.group(1)
    assert 'USA' in warning.group(1) and 'iTunes' in warning.group(1)
    assert page.count('data-title-case=') == 1


@pytest.mark.django_db
@pytest.mark.parametrize('model_name', ['story', 'issue'])
def test_title_has_no_button_in_another_language(
        indexer_client, any_edit_story_rev, model_name):
    """The button knows only the English rules."""
    assert any_edit_story_rev.issue.series.language.code != 'en'

    page, label = _edit_page(indexer_client, any_edit_story_rev, model_name)

    assert '<button' not in label
    assert label.strip().startswith('Title')
    assert 'data-title-case=' not in page


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('typed, expected', [
    # prepositions of fewer than five letters stay in lower case
    ('journey up the river', 'Journey up the River'),
    ('war over the world', 'War over the World'),
    ('the house near the sea', 'The House near the Sea'),
    ('a step off the edge', 'A Step off the Edge'),
    ('the man down the hall', 'The Man down the Hall'),
    ('a walk past the gate', 'A Walk past the Gate'),
    ('from dusk till dawn', 'From Dusk till Dawn'),
    ('a day like no other', 'A Day like No Other'),
    ('running with scissors', 'Running with Scissors'),
    # prepositions of five or more letters get a capital
    ('a dialogue between the soul and body',
     'A Dialogue Between the Soul and Body'),
    # so does the first word of a compound preposition
    ('time out of mind', 'Time Out of Mind'),
    # and a short word with no object after it, here an adverb
    ('go down, moses', 'Go Down, Moses'),
])
def test_prepositions_get_a_capital_from_five_letters(typed, expected):
    """The wiki capitalizes only the prepositions of five or more letters."""
    assert _run_script(RUN_SCRIPT % 'toTitleCase', [typed]) == [expected]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('typed, expected', [
    # a word with a capital after its first letter stays as typed
    ('the story of iTunes', 'The Story of iTunes'),
    ('eBay and iPod', 'eBay and iPod'),
    ('a visit to the USA', 'A Visit to the USA'),
    # typed in lower case, such a word gets only its first capital
    ('itunes on the go', 'Itunes on the Go'),
    # in a title in capitals only, it loses its other capitals
    ('THE STORY OF ITUNES', 'The Story of Itunes'),
])
def test_capitals_after_the_first_letter_stay(typed, expected):
    """The button keeps the capitals it finds inside a word."""
    assert _run_script(RUN_SCRIPT % 'toTitleCase', [typed]) == [expected]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('typed, capitals_only', [
    ('THE STORY OF ITUNES', True),
    ('IPOD', True),
    ('THE 2ND COMING', True),
    ('the story of iTunes', False),
    ('A Visit to the USA', False),
    ('2001', False),
])
def test_title_in_capitals_only(typed, capitals_only):
    """Rule 6 is for a title with letters and none in lower case."""
    assert _run_script(RUN_SCRIPT % 'inCapitalsOnly', [typed]) == \
        [capitals_only]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('typed, expected, warned', [
    # a title in capitals only is changed: the warning is shown
    ('THE STORY OF ITUNES', 'The Story of Itunes', True),
    ('IPOD', 'Ipod', True),
    # any other title hides the warning of an earlier click
    ('the story of iTunes', 'The Story of iTunes', False),
    ('itunes on the go', 'Itunes on the Go', False),
    # so does a title in capitals that the button does not change
    ('X', 'X', False),
])
def test_button_warns_after_a_title_in_capitals_only(typed, expected,
                                                     warned):
    """The warning asks to check the abbreviations until the next edit."""
    value, shown, shown_after_edit = _run_script(RUN_BUTTON, typed)

    assert (value, shown) == (expected, warned)
    assert not shown_after_edit
