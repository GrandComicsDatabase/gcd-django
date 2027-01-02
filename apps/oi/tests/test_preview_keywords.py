"""
The preview of a change shows the keywords as the editor typed them.

"Preview changes" on the compare page opens the page of the record as the
change would leave it. The change holds its keywords as one text, a saved
record holds them as a list of tags.
"""
import re

import pytest

from apps.oi.tests.test_preview_credit_labels import _preview, _reserve

# the types whose page has a table row "Keywords:", each with the fixture
# of a saved record and the fixture of the change that adds a record
ROW_TYPES = {
    'publisher': ('any_added_publisher', 'any_added_publisher_rev'),
    'indicia_publisher': ('any_added_indicia_publisher',
                          'any_added_indicia_publisher_rev'),
    'brand_group': ('any_added_brand_group1', 'any_added_brand_group_rev1'),
    'brand': ('any_added_brand', 'any_added_brand_rev'),
    'printer': ('any_added_printer', 'any_added_printer_rev'),
    'indicia_printer': ('any_added_indicia_printer',
                        'any_added_indicia_printer_rev'),
}

pytestmark = pytest.mark.django_db


def _edit(client, editor, model_name, record, keywords):
    """Reserve the record and type these keywords; return the revision."""
    changeset = _reserve(client, editor, record, model_name)
    revision = record.revisions.get(changeset=changeset)
    revision.keywords = keywords
    revision.save()
    return revision


def _keyword_rows(page):
    """Return the HTML of the value in each table row "Keywords:"."""
    return re.findall(r'Keywords:</td>\s*<td>(.*?)</td>', page, re.DOTALL)


@pytest.mark.parametrize('model_name', ROW_TYPES)
def test_preview_of_an_edit_shows_typed_keywords(client, editor, request,
                                                 model_name):
    """The typed keywords, not the saved ones, in the typed order."""
    record = request.getfixturevalue(ROW_TYPES[model_name][0])
    revision = _edit(client, editor, model_name, record, 'zeta; alpha & beta')

    page = _preview(client, editor, revision, model_name)

    assert _keyword_rows(page) == ['zeta; alpha &amp; beta']


@pytest.mark.parametrize('model_name', ROW_TYPES)
def test_preview_of_a_new_record_shows_typed_keywords(client, editor,
                                                      request, model_name):
    """A record that no save has made yet has only the typed keywords."""
    revision = request.getfixturevalue(ROW_TYPES[model_name][1])
    revision.keywords = 'zeta; alpha & beta'
    revision.save()
    assert revision.source is None

    page = _preview(client, editor, revision, model_name)

    assert _keyword_rows(page) == ['zeta; alpha &amp; beta']


@pytest.mark.parametrize('model_name', ROW_TYPES)
def test_preview_of_emptied_keywords_has_no_row(client, editor, request,
                                                model_name):
    """The record still has its keywords, the change takes them out."""
    record = request.getfixturevalue(ROW_TYPES[model_name][0])
    assert record.keywords.exists()
    revision = _edit(client, editor, model_name, record, '')

    page = _preview(client, editor, revision, model_name)

    assert 'Keywords:' not in page


@pytest.mark.parametrize('model_name', ['character', 'series', 'issue'])
def test_other_previews_show_typed_keywords(client, editor, request,
                                            model_name):
    """The types whose page shows the keywords in its own way."""
    record = request.getfixturevalue('any_added_' + model_name)
    revision = _edit(client, editor, model_name, record, 'zeta; alpha')

    page = _preview(client, editor, revision, model_name)

    shown = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', page))
    assert 'Keywords: zeta; alpha ' in shown
