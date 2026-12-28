"""
The preview of a change links only to records that the site has.

"Preview changes" on the compare page opens the page of the record as the
change would leave it. A new record has no id before its approval, thus
the preview shows its data as text and leaves out what only leads to
other pages of the record. The public page and the preview of an edit
keep all links.
"""
import re

import pytest

from apps.oi.tests.test_preview_credit_labels import (
    _get, _preview, _reserve)
from apps.oi.tests.test_preview_keywords import ROW_TYPES

# the counts of a page that link to a list: the type, the label of the
# count and the end of the address of the list
COUNT_LINKS = [
    ('publisher', 'Number of Ongoing Series', 'current_series/'),
    ('publisher', 'Number of Issues', 'issues/'),
    ('printer', 'Number of Issues', 'issues/'),
    ('indicia_printer', 'Number of Issues', 'issues/'),
]

pytestmark = pytest.mark.django_db


def _count(page, label):
    """Return the HTML of the count that stands behind this label."""
    counts = re.findall(rf'{label}:</span>(.*?)</li>', page, re.DOTALL)
    assert len(counts) == 1
    return counts[0].strip()


@pytest.mark.parametrize('model_name, label, list_url', COUNT_LINKS)
def test_preview_of_a_new_record_shows_count_without_link(
  client, editor, request, model_name, label, list_url):
    """A record that no save has made yet has no list to open."""
    revision = request.getfixturevalue(ROW_TYPES[model_name][1])
    assert revision.source is None

    page = _preview(client, editor, revision, model_name)

    assert _count(page, label) == '0'


@pytest.mark.parametrize('model_name, label, list_url', COUNT_LINKS)
def test_count_of_a_saved_record_links_to_its_list(
  client, editor, request, model_name, label, list_url):
    """The public page and the preview of an edit open the same list."""
    record = request.getfixturevalue(ROW_TYPES[model_name][0])
    link = f'/{model_name}/{record.id}/{list_url}'

    public_page = _get(client, editor, record.get_absolute_url())
    changeset = _reserve(client, editor, record, model_name)
    preview = _preview(client, editor,
                       record.revisions.get(changeset=changeset), model_name)

    for page in (public_page, preview):
        assert re.fullmatch(rf"""<a href=["']{link}["']>\s*0</a>""",
                            _count(page, label))
    _get(client, editor, link)
