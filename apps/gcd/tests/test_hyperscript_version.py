"""The pop-up windows load hyperscript through one file link in static/js."""

import os
import re
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.template.utils import get_app_template_dirs

SCRIPT = re.compile(r'<script[^>]*hyperscript[^>]*>', re.IGNORECASE)
# The whole argument of static in the src of a script tag.
ASSET = re.compile(
    r"""\ssrc=["']\{%\s*static\s+["']([^"']+)["']\s*%\}["']""")
# The link has no version in its name, as js/htmx.min.js.
LINK = 'js/hyperscript.min.js'
# The link leads to the file that has it, as htmx_2_0_8.min.js.
VERSIONED = re.compile(r'hyperscript_[0-9]+_[0-9]+_[0-9]+[.]min[.]js')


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


def link_target(link):
    """The file name that a file link of static/js holds.

    Without symlinks (git on Windows by default), the checkout has a
    small text file in the place of the link, with the same name in it.
    """
    if link.is_symlink():
        return os.readlink(link)
    return link.read_text(encoding='utf-8')[:100]


def test_hyperscript_is_not_loaded_from_an_outside_host():
    """No template asks another site for hyperscript (#859, #991)."""
    outside = [name for name, tag in hyperscript_loaders() if '//' in tag]
    assert outside == []


def test_hyperscript_is_loaded_without_a_version_in_the_name():
    """Every loader names the file link, as for htmx, never a version."""
    names = {}
    for name, tag in hyperscript_loaders():
        found = ASSET.search(tag)
        names.setdefault(found and found[1], []).append(name)
    assert list(names) == [LINK], names


def test_hyperscript_link_leads_to_the_file_with_the_version():
    """The static finders find the link, and its file is beside it."""
    found = finders.find(LINK)
    assert found is not None, LINK
    target = link_target(Path(found))
    assert VERSIONED.fullmatch(target), target
    assert (Path(found).parent / target).is_file(), target
