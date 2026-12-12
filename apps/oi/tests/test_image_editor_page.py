"""The image editor shows on the cover upload pages under BETA only."""

import re
from pathlib import Path

import pytest

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, ImageType

ROOT = Path(__file__).resolve().parents[3]
EDITOR = ROOT / 'templates/oi/bits/image_editor.html'
OUTPUT_CSS = ROOT / 'static/css/output.css'
# Markers of the editor in a page.
MARKERS = ['<dialog id="image_editor"',
           'data-editor-title="Trim or rotate the image"',
           'data-editor-hint',
           'js/oi/cover_trim.js', 'js/oi/image_editor.js']


def _cover_urls(issue):
    """Returns the URLs of the first cover, replacement and variant pages."""
    cover = Cover.objects.create(issue=issue)
    return [reverse('upload_cover', kwargs={'issue_id': issue.id}),
            reverse('replace_cover', kwargs={'cover_id': cover.id}),
            reverse('upload_variant', kwargs={'issue_id': issue.id})]


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_have_editor_under_beta(client, any_indexer,
                                            any_added_issue, page):
    """First cover, replacement and variant pages carry the editor."""
    url = _cover_urls(any_added_issue)[page]
    client.force_login(any_indexer)

    # Uncompressed, the page names the scripts whatever settings_local says.
    with override_settings(BETA=True, COMPRESS_ENABLED=False):
        response = client.get(url)

    assert response.status_code == 200
    html = response.content.decode()
    for marker in MARKERS:
        assert marker in html
    # The engine comes first: the editor finds window.CoverTrim.
    assert (html.index('js/oi/cover_trim.js') <
            html.index('js/oi/image_editor.js'))
    dialog = html[html.index('<dialog id="image_editor"'):
                  html.index('</dialog>')]
    # The corners found are already proposed: no Auto Trim button.
    assert 'data-editor="detect"' not in dialog
    assert '>Trim</button>' in dialog
    assert '>Exit</button>' in dialog


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_lack_editor_without_beta(client, any_indexer,
                                              any_added_issue, page):
    """Without BETA the cover pages stay as they were."""
    url = _cover_urls(any_added_issue)[page]
    client.force_login(any_indexer)

    with override_settings(BETA=False):
        response = client.get(url)

    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-image-upload' in html
    for marker in MARKERS:
        assert marker not in html


@pytest.mark.django_db
def test_image_page_never_has_editor(client, any_indexer, any_added_issue):
    """The upload page of other images has no editor, even under BETA."""
    ImageType.objects.get_or_create(
      name='IndiciaScan', defaults={'description': 'Indicia Scan'})
    client.force_login(any_indexer)

    with override_settings(BETA=True):
        response = client.get(reverse('upload_image', kwargs={
          'model_name': 'issue', 'id': any_added_issue.id,
          'image_type': 'IndiciaScan'}))

    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-image-upload' in html
    for marker in MARKERS:
        assert marker not in html


@pytest.mark.django_db
def test_editor_adds_no_query(client, any_indexer, any_added_issue):
    """The page asks the database the same with the editor and without."""
    url = reverse('upload_cover', kwargs={'issue_id': any_added_issue.id})
    client.force_login(any_indexer)
    # A first request fills the caches that both counts then share.
    client.get(url)
    counts = {}
    for beta in (False, True):
        with override_settings(BETA=beta), \
             CaptureQueriesContext(connection) as queries:
            assert client.get(url).status_code == 200
        counts[beta] = len(queries)

    assert counts[True] == counts[False]


def test_editor_scripts_in_own_compress_block():
    """The engine and the editor load in a compressed block of their own,
    whose URL changes with their content, the engine first; both come
    before the cover page's block with image_upload.js."""
    page = (ROOT / 'templates/oi/edit/upload_cover.html').read_text(
      encoding='utf-8')
    editor = EDITOR.read_text(encoding='utf-8')
    include = page.index('{% include "oi/bits/image_editor.html" %}')
    engine = editor.index("{% static 'js/oi/cover_trim.js' %}")
    script = editor.index("{% static 'js/oi/image_editor.js' %}")

    assert include < page.index('{% compress js %}')
    assert (editor.index('{% compress js %}') < engine < script <
            editor.index('{% endcompress %}'))


def test_editor_classes_exist_in_output_css():
    """Every class of the editor is one the committed stylesheet has."""
    html = EDITOR.read_text(encoding='utf-8')
    css = OUTPUT_CSS.read_text(encoding='utf-8')
    tokens = set()
    for value in re.findall(r'(?:class|data-shown)="([^"]*)"', html):
        tokens.update(value.split())

    assert tokens
    missing = []
    for token in sorted(tokens):
        # Tailwind escapes every character outside [A-Za-z0-9_-].
        escaped = re.sub(r'([^A-Za-z0-9_-])', r'\\\1', token)
        selector = re.escape('.' + escaped) + r'(?![A-Za-z0-9_\\-])'
        if not re.search(selector, css):
            missing.append(token)
    assert missing == []


@pytest.mark.parametrize('path, marker', [
  ('templates/oi/bits/image_editor.html', ''),
  ('static/js/oi/image_editor.js', ''),
  ('static/js/oi/cover_trim.js', ''),
  ('apps/oi/tests/js/cover_trim.test.js', ''),
  ('apps/oi/tests/test_image_editor_page.py', ''),
  ('static/js/oi/image_upload.js', 'open'),
  ('templates/oi/bits/image_upload_card.html', 'editor'),
  ('templates/oi/bits/image_upload_card.html', 'focus-visible'),
  ('templates/oi/edit/upload_cover.html', 'editor=1'),
  ('templates/oi/edit/upload_cover.html', 'image_editor'),
])
def test_editor_lines_within_79_characters(path, marker):
    """The editor's lines keep to 79 characters: whole new files, and the
    lines with the marker in the files it changes."""
    lines = (ROOT / path).read_text(encoding='utf-8').splitlines()

    long_lines = [line for line in lines
                  if marker in line and len(line) > 79]

    assert long_lines == []
