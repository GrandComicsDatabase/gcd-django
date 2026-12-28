"""
The preview of a change shows the keywords as the editor typed them, and
a count links to its list only when the record is saved.

"Preview changes" on the compare page opens the page of the record as the
change would leave it. The change holds its keywords as one text, a saved
record holds them as a list of tags. A new record has no list of issues
to open: no save has given it an id yet.
"""
import re

import pytest
from django.urls import reverse

from apps.oi import states
from apps.oi.models import (
    Changeset, CTYPES, CharacterNameDetailRevision, CharacterRevision)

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

# the counts of a page that link to a list: the type, the label of the
# count and the end of the address of the list
COUNT_LINKS = [
    ('publisher', 'Number of Ongoing Series', 'current_series/'),
    ('publisher', 'Number of Issues', 'issues/'),
    ('printer', 'Number of Issues', 'issues/'),
    ('indicia_printer', 'Number of Issues', 'issues/'),
]

pytestmark = pytest.mark.django_db


@pytest.fixture
def editor(client, any_indexer):
    """
    Sign in an editor who may reserve any record. An error of the page is
    the error page that an editor gets, not an exception in the test.
    """
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    client.raise_request_exception = False
    return any_indexer


@pytest.fixture
def any_added_character(any_indexer, any_language):
    """A saved character with its official name, added by a change."""
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=any_indexer,
      change_type=CTYPES['character'])
    revision = CharacterRevision.objects.create(
      changeset=changeset, name='Test Hero',
      sort_name='Test Hero', language=any_language)
    CharacterNameDetailRevision.objects.create(
      changeset=changeset, character_revision=revision,
      name='Test Hero', sort_name='Test Hero', is_official_name=True)
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=changeset.indexer, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')
    return CharacterRevision.objects.get(id=revision.id).character


def _edit(client, model_name, record, keywords):
    """Reserve the record and type these keywords; return the change."""
    response = client.post(reverse('reserve_revision', kwargs={
      'model_name': model_name, 'id': record.id}))
    assert response.status_code == 302
    revision = record.revisions.get(changeset__state=states.OPEN)
    revision.keywords = keywords
    revision.save()
    return revision


def _preview(client, model_name, revision):
    """Open the preview of the change and return its HTML."""
    response = client.get(reverse('preview_revision', kwargs={
      'model_name': model_name, 'id': revision.id}))
    assert response.status_code == 200
    return response.content.decode()


def _keyword_rows(page):
    """Return the HTML of the value in each table row "Keywords:"."""
    return re.findall(r'Keywords:</td>\s*<td>(.*?)</td>', page, re.DOTALL)


def _count(page, label):
    """Return the HTML of the count that stands behind this label."""
    counts = re.findall(rf'{label}:</span>(.*?)</li>', page, re.DOTALL)
    assert len(counts) == 1
    return counts[0].strip()


@pytest.mark.parametrize('model_name', ROW_TYPES)
def test_preview_of_an_edit_shows_typed_keywords(client, editor, request,
                                                 model_name):
    """The typed keywords, not the saved ones, in the typed order."""
    record = request.getfixturevalue(ROW_TYPES[model_name][0])
    revision = _edit(client, model_name, record, 'zeta; alpha & beta')

    page = _preview(client, model_name, revision)

    assert _keyword_rows(page) == ['zeta; alpha &amp; beta']


@pytest.mark.parametrize('model_name', ROW_TYPES)
def test_preview_of_a_new_record_shows_typed_keywords(client, editor,
                                                      request, model_name):
    """A record that no save has made yet has only the typed keywords."""
    revision = request.getfixturevalue(ROW_TYPES[model_name][1])
    revision.changeset = Changeset.objects.create(
      state=states.OPEN, indexer=editor, change_type=CTYPES[model_name])
    revision.keywords = 'zeta; alpha & beta'
    revision.save()
    assert revision.source is None

    page = _preview(client, model_name, revision)

    assert _keyword_rows(page) == ['zeta; alpha &amp; beta']


@pytest.mark.parametrize('model_name', ROW_TYPES)
def test_preview_of_emptied_keywords_has_no_row(client, editor, request,
                                                model_name):
    """The record still has its keywords, the change takes them out."""
    record = request.getfixturevalue(ROW_TYPES[model_name][0])
    assert record.keywords.exists()
    revision = _edit(client, model_name, record, '')

    page = _preview(client, model_name, revision)

    assert 'Keywords:' not in page


@pytest.mark.parametrize('model_name', ['character', 'series', 'issue'])
def test_other_previews_show_typed_keywords(client, editor, request,
                                            model_name):
    """The types whose page shows the keywords in its own way."""
    record = request.getfixturevalue('any_added_' + model_name)
    revision = _edit(client, model_name, record, 'zeta; alpha')

    page = _preview(client, model_name, revision)

    shown = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', page))
    assert 'Keywords: zeta; alpha ' in shown


@pytest.mark.parametrize('model_name, label, list_url', COUNT_LINKS)
def test_preview_of_a_new_record_shows_count_without_link(
  client, editor, request, model_name, label, list_url):
    """A record that no save has made yet has no list to open."""
    revision = request.getfixturevalue(ROW_TYPES[model_name][1])
    revision.changeset = Changeset.objects.create(
      state=states.OPEN, indexer=editor, change_type=CTYPES[model_name])
    revision.save()
    assert revision.source is None

    page = _preview(client, model_name, revision)

    assert _count(page, label) == '0'


@pytest.mark.parametrize('model_name, label, list_url', COUNT_LINKS)
def test_count_of_a_saved_record_links_to_its_list(
  client, editor, request, model_name, label, list_url):
    """The public page and the preview of an edit open the same list."""
    record = request.getfixturevalue(ROW_TYPES[model_name][0])
    revision = _edit(client, model_name, record, 'zeta')
    link = f'/{model_name}/{record.id}/{list_url}'

    response = client.get(f'/{model_name}/{record.id}/')
    assert response.status_code == 200
    public_page = response.content.decode()
    preview = _preview(client, model_name, revision)

    for page in (public_page, preview):
        assert re.fullmatch(rf"""<a href=["']{link}["']>\s*0</a>""",
                            _count(page, label))
    assert client.get(link).status_code == 200
