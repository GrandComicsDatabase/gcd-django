"""Under BETA the cover upload page takes the cover with the camera."""

import re

import pytest

from django.test import override_settings
from django.urls import reverse

BUTTONS = ['Use Camera', 'Take Photo', 'Use Photo', 'Retake', 'Cancel']


def _upload_page(client, indexer, issue):
    """Return the cover upload page of the issue for the indexer."""
    client.force_login(indexer)
    response = client.get(reverse('upload_cover',
                                  kwargs={'issue_id': issue.id}))
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.django_db
# Uncompressed, the page names the script whatever settings_local says.
@override_settings(BETA=True, COMPRESS_ENABLED=False)
def test_camera_button_next_to_the_scan(client, any_indexer,
                                        any_added_issue):
    """The button sits in the head of the cover image card, hidden until
    the script finds a camera, with the look of the card's Choose another
    button; the modal and script come with it, next to the image
    editor."""
    html = _upload_page(client, any_indexer, any_added_issue)

    head = re.search(r'<h2 class="text-gray-900">Cover image</h2>(.*?)'
                     r'data-image-upload', html, re.S)
    assert head
    button = re.search(r'<button type="button" data-camera-for="id_scan"\s+'
                       r'class="hidden ([^"]*)">\s*Use Camera',
                       head.group(1))
    assert button
    choose = re.search(r'data-upload="change" class="([^"]*)"', html)
    assert button.group(1).split() == choose.group(1).split()
    assert '<template id="cover_camera">' in html
    assert 'css/gcd/default/modal.css' in html
    assert '/static/js/oi/cover_camera.js' in html
    # the photo goes into the field whose preview opens the image editor
    assert re.search(r'data-image-upload.*data-editor-title.*'
                     r'id="image_editor"', html, re.S)
    for text in BUTTONS:
        assert re.search(r'>\s*%s\s*</button>' % text, html), text
    # every button of the modal has the same width
    modal = html[html.index('<template id="cover_camera">'):]
    modal = modal[:modal.index('</template>')]
    assert modal.count('<button') == modal.count('btn-blue-editing') == 4
    assert modal.count('w-28') == 4


@pytest.mark.django_db
@override_settings(BETA=False)
def test_no_camera_outside_beta(client, any_indexer, any_added_issue):
    """Outside BETA the page stays as it was."""
    html = _upload_page(client, any_indexer, any_added_issue)

    assert 'data-image-upload' in html
    assert 'data-camera' not in html
    assert 'cover_camera' not in html


@pytest.mark.django_db
@override_settings(BETA=True)
def test_camera_modal_is_a_named_dialog(client, any_indexer,
                                        any_added_issue):
    """Assistive technology announces the modal as a dialog named by its
    heading."""
    html = _upload_page(client, any_indexer, any_added_issue)

    modal = html[html.index('<template id="cover_camera">'):]
    modal = modal[:modal.index('</template>')]
    box = re.search(r'<div id="modal"[^>]*>', modal)
    assert box
    assert 'role="dialog"' in box.group(0)
    name = re.search(r'aria-labelledby="([^"]+)"', box.group(0))
    assert name
    assert re.search(r'<h2 id="%s"[^>]*>\s*Photo of the cover' %
                     name.group(1), modal)


@pytest.mark.django_db
@override_settings(BETA=True)
def test_camera_and_editor_read_one_settings_group(client, any_indexer,
                                                    any_added_issue):
    """The page holds the Image Output group once, in the "Trim the cover"
    dialog and not in the card of the camera's file field, so Use Photo
    and Trim read the same Quality; its text says it sets both (decisions
    of 2026-12-12 and 2026-12-16)."""
    html = _upload_page(client, any_indexer, any_added_issue)

    card = html[html.index('data-image-upload'):]
    card = card[:card.index('id="image_editor"')]
    assert 'id="id_scan"' in card
    assert 'data-upload="settings"' not in card
    dialog = html[html.index('<dialog id="image_editor"'):]
    dialog = dialog[:dialog.index('</dialog>')]
    assert html.count('data-upload="settings"') == 1
    assert 'data-upload="settings"' in dialog
    group = dialog[dialog.index('data-upload="settings"'):]
    group = group[:group.index('</fieldset>')]
    assert group.count('data-upload="quality"') == 1
    assert group.count('data-upload="trim"') == 1
    assert re.search(r'How Trim and Use Photo save the cover\.\s+Defaults:'
                     r'\s+Lossless, 0 px\.', group)
