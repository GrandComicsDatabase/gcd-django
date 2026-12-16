"""The image editor shows on the cover upload pages under BETA only."""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from django.contrib.auth.models import Permission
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


# The output settings of the cover upload card (decision of 2026-12-12:
# Quality, default Lossless (PNG), and Trim Edges, default 0 px, chosen by
# the user and remembered in the browser, never sent to the server).
CARD = ROOT / 'templates/oi/bits/image_upload_card.html'
SETTINGS = 'data-upload="settings"'


class _Elements(HTMLParser):
    """Collects the start tags of a page with their attributes, and the
    text of every label by the id it is for."""

    def __init__(self):
        super().__init__()
        self.elements = []
        self.labels = {}
        self._label = None

    def handle_starttag(self, tag, attrs):
        """Keeps tag and its attributes; starts a label's text."""
        self.elements.append((tag, dict(attrs)))
        if tag == 'label':
            self._label = dict(attrs).get('for')
            self.labels.setdefault(self._label, '')

    def handle_endtag(self, tag):
        """Ends a label's text."""
        if tag == 'label':
            self._label = None

    def handle_data(self, data):
        """Adds data to the text of the open label."""
        if self._label is not None:
            self.labels[self._label] += data

    def find(self, upload):
        """Returns (tag, attrs) of each element with data-upload=upload."""
        return [(tag, attrs) for tag, attrs in self.elements
                if attrs.get('data-upload') == upload]


def _parsed(html):
    """Returns the page parsed by _Elements."""
    parser = _Elements()
    parser.feed(html)
    parser.close()
    return parser


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_have_output_settings_under_beta(
  client, any_indexer, any_added_issue, page):
    """Under BETA the Trim the cover dialog of the three cover pages holds
    the Image Output group (the user, 2026-12-16: "metti Quality e Trim
    Edges dentro la finestra Trim the cover"), not the upload card:
    Quality with Lossless first and chosen, Trim Edges a whole number from
    0 to 100, 0 by default; no name, so nothing new reaches the server."""
    url = _cover_urls(any_added_issue)[page]
    client.force_login(any_indexer)

    with override_settings(BETA=True):
        response = client.get(url)

    assert response.status_code == 200
    page_html = _parsed(response.content.decode())
    groups = page_html.find('settings')
    assert len(groups) == 1
    html = response.content.decode()
    dialog = html.index('<dialog id="image_editor"')
    assert dialog < html.index(SETTINGS) < html.index('</dialog>', dialog)

    selects = page_html.find('quality')
    assert [tag for tag, attrs in selects] == ['select']
    select = selects[0][1]
    assert 'name' not in select
    html = response.content.decode()
    body = html[html.index('data-upload="quality"'):]
    body = body[:body.index('</select>')]
    options = _parsed('<select ' + body + '</select>').elements
    options = [attrs for tag, attrs in options if tag == 'option']
    assert [attrs.get('value') for attrs in options] == [
      'lossless', '95', '90', '80', '70']
    assert [('selected' in attrs) for attrs in options] == [
      True, False, False, False, False]

    trims = page_html.find('trim')
    assert [tag for tag, attrs in trims] == ['input']
    trim = trims[0][1]
    assert 'name' not in trim
    assert {key: trim.get(key) for key in
            ('type', 'value', 'min', 'max', 'step')} == {
      'type': 'number', 'value': '0', 'min': '0', 'max': '100',
      'step': '1'}

    labels = {key: ' '.join(text.split())
              for key, text in page_html.labels.items()}
    assert labels.get(select.get('id')) == 'Quality'
    assert labels.get(trim.get('id')) == 'Trim Edges'


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_trim_help_is_on_the_page(client, any_indexer,
                                              any_added_issue, page):
    """Under BETA the help of Trim Edges, named by its aria-describedby,
    is an element of the rendered cover page, so a screen reader reads
    it with the field."""
    url = _cover_urls(any_added_issue)[page]
    client.force_login(any_indexer)

    with override_settings(BETA=True):
        response = client.get(url)

    assert response.status_code == 200
    page_html = _parsed(response.content.decode())
    trims = page_html.find('trim')
    assert len(trims) == 1
    help_id = trims[0][1].get('aria-describedby')
    assert help_id
    ids = [attrs.get('id') for tag, attrs in page_html.elements]
    assert ids.count(help_id) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_lack_output_settings_without_beta(
  client, any_indexer, any_added_issue, page):
    """Without BETA the cover pages have no Image Output group."""
    url = _cover_urls(any_added_issue)[page]
    client.force_login(any_indexer)

    with override_settings(BETA=False):
        response = client.get(url)

    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-image-upload' in html
    assert SETTINGS not in html


@pytest.mark.django_db
def test_image_page_never_has_output_settings(client, any_indexer,
                                              any_added_issue):
    """The upload page of other images has no Image Output group, even
    under BETA: it has no editor."""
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
    assert SETTINGS not in html


def test_upload_card_classes_exist_in_output_css():
    """Every class of the upload card, the Image Output group included,
    is one the committed stylesheet has."""
    html = CARD.read_text(encoding='utf-8')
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


def test_output_settings_lines_within_79_characters():
    """The Image Output group of the editor and the new script test keep
    their lines to 79 characters."""
    editor = EDITOR.read_text(encoding='utf-8')
    assert SETTINGS in editor
    start = editor.index(SETTINGS)
    group = editor[start:editor.index('</fieldset>', start)].splitlines()
    script_test = (ROOT / 'apps/oi/tests/js/image_upload.test.js').read_text(
      encoding='utf-8').splitlines()

    long_lines = [line for line in group + script_test if len(line) > 79]

    assert long_lines == []


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_editor_link_has_crop_icon(client, any_indexer,
                                               any_added_issue, page):
    """Under BETA the line under the image that opens the editor starts
    with an icon, hidden from screen readers, so that the user sees it is
    a link to an image tool (the user's request of 2026-12-16)."""
    url = _cover_urls(any_added_issue)[page]
    client.force_login(any_indexer)

    with override_settings(BETA=True):
        response = client.get(url)

    assert response.status_code == 200
    html = response.content.decode()
    start = html.index('data-editor-hint')
    hint = html[start:html.index('</span>', start)]
    assert '<svg' in hint
    icon = hint[hint.index('<svg'):]
    assert 'aria-hidden="true"' in icon[:icon.index('>')]
    assert hint.index('<svg') < hint.index('Trim or Rotate the Image')


GUIDELINES = 'Guidelines for Cover Uploads'
# The submit button that ends the upload form; the page header has a
# search form of its own.
SUBMIT = '>Upload Cover</button>'


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_guidelines_before_comments(client, any_indexer,
                                                any_added_issue, page):
    """A user who cannot vote sees the cover guidelines once, below the
    Cover image and Details cards and right before the Comments field
    (the user's request of 2026-12-16), not at the top of the page."""
    url = _cover_urls(any_added_issue)[page]
    client.force_login(any_indexer)

    response = client.get(url)

    assert response.status_code == 200
    html = response.content.decode()
    assert html.count(GUIDELINES) == 1
    at = html.index(GUIDELINES)
    assert html.index('About the scan and the cover.') < at
    assert at < html.index('<label for="id_comments"')
    assert at < html.index(SUBMIT)


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_guidelines_once_for_voters(client, any_indexer,
                                                any_added_issue, page):
    """A user who can vote sees the cover guidelines once, at the end of
    the page as before."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_vote', content_type__app_label='indexer'))
    url = _cover_urls(any_added_issue)[page]
    client.force_login(any_indexer)

    response = client.get(url)

    assert response.status_code == 200
    html = response.content.decode()
    assert html.count(GUIDELINES) == 1
    assert html.index(SUBMIT) < html.index(GUIDELINES)
