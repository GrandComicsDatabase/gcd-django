"""The pop-up windows load hyperscript from one copy in static/js."""

import re
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.template.utils import get_app_template_dirs

SCRIPT = re.compile(r'<script[^>]*hyperscript[^>]*>', re.IGNORECASE)
# The whole argument of static in the src of a script tag.
ASSET = re.compile(
    r"""\ssrc=["']\{%\s*static\s+["']([^"']+)["']\s*%\}["']""")
# The version is in the file name, as in htmx_2_0_8.min.js.
COPY = re.compile(r'js/hyperscript_[0-9]+_[0-9]+_[0-9]+[.]min[.]js')


def hyperscript_loaders():
    """The (template name, script tag) of every loader of hyperscript."""
    folders = [*settings.TEMPLATES[0]['DIRS'],
               *get_app_template_dirs('templates')]
    loaders = []
    for folder in folders:
        for path in sorted(Path(folder).rglob('*.html')):
            text = path.read_text(encoding='utf-8', errors='replace')
            loaders += [(path.name, tag) for tag in SCRIPT.findall(text)]
    return loaders


def test_hyperscript_is_not_loaded_from_an_outside_host():
    """No template asks another site for hyperscript (#859, #991)."""
    outside = [name for name, tag in hyperscript_loaders() if '//' in tag]
    assert outside == []


def test_hyperscript_is_loaded_at_one_version_everywhere():
    """Every loader names the same copy, and static/js has that file."""
    copies = {}
    for name, tag in hyperscript_loaders():
        found = ASSET.search(tag)
        copies.setdefault(found and found[1], []).append(name)
    assert len(copies) == 1, copies
    copy, = copies
    assert copy is not None and COPY.fullmatch(copy), copies
    assert finders.find(copy) is not None, copy
