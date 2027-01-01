"""The buttons that copy sequences send the form one time: a second click
finds the button off."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from django.conf import settings
from django.template import Context
from django.template.loader import get_template
from django.template.loader_tags import BlockNode

NODE = shutil.which('node')
# Runs the scripts of the page with one form and its button. Reads from stdin
# the scripts, the button as [what finds it, its text] and the events; prints
# after each event if it was stopped, if the button is off and its text.
RUN_PAGE = '''
const page = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const element = more => Object.assign({listeners: [], querySelectorAll: () =>
  [], addEventListener(...one) { this.listeners.push(one); }}, more);
const form = element({});
const button = element({form, disabled: false, textContent: page.button[1]});
const find = what => what.includes(page.button[0]) ? button :
  what.includes('confirm') ? form : null;
globalThis.window = element({});
globalThis.document = {getElementById: find, querySelector: find};
require('vm').runInThisContext(page.scripts.join('\\n'));
console.log(JSON.stringify(page.events.map(type => {
  let stopped = false;
  (type == 'submit' ? form : window).listeners.forEach(([on, listener]) => {
    if (on == type) listener({preventDefault() { stopped = true; }});
  });
  return [stopped, button.disabled, button.textContent];
})));
'''


def _scripts(context):
    """Return the scripts that the copy page has for these values."""
    template = get_template('oi/edit/confirm_copy_sequence.html').template
    body = next(block
                for block in template.nodelist.get_nodes_by_type(BlockNode)
                if block.name == 'view_body')
    context = Context(context)
    with context.bind_template(template):
        html = body.nodelist.render(context)
    return [Path(settings.STATICFILES_DIRS[0],
                 source.removeprefix(settings.STATIC_URL)).read_text('utf-8')
            if source else text for source, text in
            re.findall(r'<script(?: src="([^"]*)")?>(.*?)</script>', html,
                       re.DOTALL)]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.django_db
@pytest.mark.parametrize('many, button, busy', [
  (False, ['name="confirm"', ''], ''),
  (True, ['copy-batch-submit', 'Confirm Copy of 2 Stories'], 'Copying…'),
])
def test_second_click_copies_nothing(any_edit_story_rev, many, button, busy):
    """The first click sends the form and turns the button off, the second
    one is stopped; the button is on when the browser comes back."""
    story = any_edit_story_rev.story
    scripts = _scripts({
      'bulk_copy': many, 'stories': [story, story], 'label': 'stories',
      'select_key': 'batch', 'preview_rows': [], 'story': story,
      'sequence_number': 0,
      'issue_revision': any_edit_story_rev.changeset.issuerevisions.get()})

    run = subprocess.run(
      [NODE, '-e', RUN_PAGE], capture_output=True, encoding='utf-8',
      check=True, input=json.dumps({
        'scripts': scripts, 'button': button,
        'events': ['pageshow', 'submit', 'submit', 'pageshow', 'submit']}))

    text = button[1]
    assert json.loads(run.stdout) == [
      [False, False, text], [False, True, busy], [True, True, busy],
      [False, False, text], [False, True, busy]]
