"""The dialog that sets the corners of a cover, on the pages under BETA."""

import re
from pathlib import Path

import pytest

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, ImageType

ROOT = Path(__file__).resolve().parents[3]
DIALOG = ROOT / 'templates/oi/bits/cover_corners.html'
CARD = ROOT / 'templates/oi/bits/image_upload_card.html'
SCRIPT = ROOT / 'static/js/oi/cover_corners.js'
OUTPUT_CSS = ROOT / 'static/css/output.css'
# What the dialog adds to a page.
MARKERS = ['Trim or Rotate the Image', 'data-corners=',
           '<dialog id="cover_corners"', 'js/oi/cover_corners.js']


def _cover_urls(issue):
    """Returns the URLs of the first cover, replacement and variant pages."""
    cover = Cover.objects.create(issue=issue)
    return [reverse('upload_cover', kwargs={'issue_id': issue.id}),
            reverse('replace_cover', kwargs={'cover_id': cover.id}),
            reverse('upload_variant', kwargs={'issue_id': issue.id})]


def _page(client, url, beta):
    """Returns the HTML of the page, with its scripts named in it."""
    with override_settings(BETA=beta, COMPRESS_ENABLED=False):
        response = client.get(url)
    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-image-upload' in html
    return html


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_have_dialog_under_beta(client, any_indexer,
                                            any_added_issue, page):
    """First cover, replacement and variant pages carry the dialog, its
    link and the hidden field the corners are sent in."""
    client.force_login(any_indexer)

    html = _page(client, _cover_urls(any_added_issue)[page], beta=True)

    for marker in MARKERS:
        assert marker in html
    form = html[html.index('data-image-upload'):]
    form = form[:form.index('</form>')]
    assert re.search('<input type="hidden" name="corners"[^>]* '
                     'autocomplete="off"', form)
    # The script listens before the card shows a file the browser kept.
    assert (html.index('js/oi/cover_corners.js') <
            html.index('js/oi/image_upload.js'))


@pytest.mark.django_db
@pytest.mark.parametrize('page', [0, 1, 2])
def test_cover_pages_lack_dialog_without_beta(client, any_indexer,
                                              any_added_issue, page):
    """Without BETA the cover pages show nothing of the dialog."""
    client.force_login(any_indexer)

    html = _page(client, _cover_urls(any_added_issue)[page], beta=False)

    for marker in MARKERS:
        assert marker not in html


@pytest.mark.django_db
def test_image_page_never_has_dialog(client, any_indexer, any_added_issue):
    """The upload page of other images has no dialog, even under BETA."""
    ImageType.objects.get_or_create(
      name='IndiciaScan', defaults={'description': 'Indicia Scan'})
    client.force_login(any_indexer)

    html = _page(client, reverse('upload_image', kwargs={
      'model_name': 'issue', 'id': any_added_issue.id,
      'image_type': 'IndiciaScan'}), beta=True)

    for marker in MARKERS:
        assert marker not in html


@pytest.mark.django_db
def test_script_finds_its_elements_on_the_page(client, any_indexer,
                                               any_added_issue):
    """Every element the script looks for is once on the page, and every
    button of the dialog has a value the script knows."""
    script = SCRIPT.read_text(encoding='utf-8')
    names = re.findall(r'\[data-corners=(\w+)\]', script)
    client.force_login(any_indexer)

    html = _page(client, _cover_urls(any_added_issue)[0], beta=True)

    assert names
    for name in names:
        assert html.count('data-corners="%s"' % name) == 1, name
    dialog = html[html.index('<dialog id="cover_corners"'):]
    dialog = dialog[:dialog.index('</dialog>')]
    values = re.findall(r'<button[^>]* value="(\w+)"', dialog)
    assert values == ['turn', 'remove', 'trim']
    assert dialog.count('<button') == len(values)
    for value in values:
        assert "'%s'" % value in script
    assert dialog.count('<circle') == 4


@pytest.mark.django_db
def test_dialog_adds_no_query(client, any_indexer, any_added_issue):
    """The page asks the database the same with the dialog and without."""
    url = reverse('upload_cover', kwargs={'issue_id': any_added_issue.id})
    client.force_login(any_indexer)
    # A first request fills the caches that both counts then share.
    client.get(url)
    counts = {}
    for beta in (False, True):
        with CaptureQueriesContext(connection) as queries:
            _page(client, url, beta)
        counts[beta] = len(queries)

    assert counts[True] == counts[False]


@pytest.mark.parametrize('template', [DIALOG, CARD])
def test_classes_exist_in_output_css(template):
    """Every class of the dialog and of the card is one the committed
    stylesheet has."""
    html = template.read_text(encoding='utf-8')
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
