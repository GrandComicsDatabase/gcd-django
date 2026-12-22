"""A new variant is placed after the variants, never after the record.

Source: #1179: "These records are not variant issues". The places
that take "the last variant" as the place of a new variant read only
the variants (Add Variant Issue from the issue, Add Variant Issue in
a change, the upload of a variant cover, the import of issues, and
the variant fork of a cover). The record is in another series; an
"after" of another series is dropped, and the variant would land
before its base.

The base has its record in Second Series with a sort code above its own,
so "the last of variant_set" would be the record.
"""

import io
import os
from types import SimpleNamespace

import pytest
from PIL import Image as pyImage
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.gcd.models import Issue, Publisher
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision
from apps.oi.tests.test_also_known_as_editing import (
    _approve, _data, _edit_page, _forms, _published, _reserve, _series)
from apps.oi.tests.test_also_known_as_review_pages import _approved_record


@pytest.fixture
def indexer(client, any_indexer):
    """Log in an indexer who may reserve and approve its own changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 20
    any_indexer.indexer.save()
    any_indexer.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture(params=(False, True), ids=('no_variant', 'one_variant'))
def catalog(request, any_indexer, any_country, any_language):
    """Test Series #1, then #2; #1 has its record in Second Series and,
    in the second run, the variant "Cover A"."""
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country,
                                         year_began=1990)
    base_series = _series(publisher, any_language, 'Test Series', 2026, 0)
    second = _series(publisher, any_language, 'Second Series', 1995, 2)
    base = _published(any_indexer, base_series, number='1')
    Issue.objects.create(series=base_series, number='2', sort_code=5)
    thirteen = Issue.objects.create(series=second, number='13',
                                    sort_code=13)
    record = _approved_record(any_indexer, base, second, '34', thirteen)
    variant = None
    if request.param:
        variant = Issue.objects.create(
            series=base_series, number='1', sort_code=1, variant_of=base,
            variant_name='Cover A')
    return SimpleNamespace(base_series=base_series, second=second,
                           base=base, record=record, variant=variant)


def _expected_order(catalog):
    """The base series after the new variant "Cover B": it follows the
    base and its variants, before #2."""
    order = [('1', '')]
    if catalog.variant:
        order.append(('1', 'Cover A'))
    return order + [('1', 'Cover B'), ('2', '')]


def _order(series):
    """Return the (number, variant name) of the issues in sort order."""
    return list(series.active_issues().order_by('sort_code')
                      .values_list('number', 'variant_name'))


def _last_place(catalog):
    """The issue a new variant follows: the last variant, or the base."""
    return catalog.variant or catalog.base


def _variant_form(response):
    """Return the form of the page that asks for a variant name."""
    for form in _forms(response):
        if any(name == 'variant_name' for name, _ in form['fields']):
            return form
    return None


def _post_variant(client, form):
    """Post the variant form as rendered, named "Cover B"."""
    assert 'after' in form['selects']
    submit = next(s for s in form['submits'] if s[0] == 'add')
    return client.post(form['action'], _data(form, submit=submit,
                                             variant_name='Cover B'))


def _approve_new_variant(indexer):
    """Submit, assign and approve the change of the new Cover B."""
    revision = IssueRevision.objects.get(variant_name='Cover B')
    changeset = revision.changeset
    if changeset.state == states.OPEN:
        changeset.submit(notes='')
        changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=indexer, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')


@pytest.mark.django_db
def test_add_variant_issue_places_it_after_the_variants(client, indexer,
                                                        catalog):
    """Add Variant Issue of the base: the place offered and kept is the
    last variant or the base, never the record."""
    response = client.get(reverse('add_variant_issue',
                                  kwargs={'issue_id': catalog.base.id}))
    form = _variant_form(response)
    assert form is not None

    options = form['selects']['after']['options']
    assert str(catalog.record.id) not in options
    assert form['selects']['after']['chosen'] == [
        str(_last_place(catalog).id)]
    # beta's add_issue answers a saved variant with the change page
    assert _post_variant(client, form).status_code == 200
    _approve_new_variant(indexer)

    assert _order(catalog.base_series) == _expected_order(catalog)


@pytest.mark.django_db
def test_add_variant_in_a_change_places_it_after_the_variants(
        client, indexer, catalog):
    """Add Variant Issue on the edit page of the reserved base."""
    changeset = _reserve(client, catalog.base)
    revision = changeset.issuerevisions.get()
    url = reverse('add_variant_to_issue_revision',
                  kwargs={'issue_revision_id': revision.id,
                          'changeset_id': changeset.id})
    button = next(form for form in _forms(_edit_page(client, changeset))
                  if form['action'].split('?', 1)[0] == url)
    form = _variant_form(client.get(url, _data(button)))
    assert form is not None

    assert str(catalog.record.id) not in form['selects']['after']['options']
    assert form['selects']['after']['chosen'] == [
        str(_last_place(catalog).id)]
    assert _post_variant(client, form).status_code == 302
    _approve(changeset, indexer)

    assert _order(catalog.base_series) == _expected_order(catalog)


@pytest.fixture
def media_root(tmp_path):
    """Store the uploaded scans in a temporary media folder."""
    os.makedirs(tmp_path / 'img' / 'gcd' / 'new_covers' / 'tmp')
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


@pytest.mark.django_db
def test_variant_cover_upload_places_it_after_the_variants(
        client, indexer, catalog, media_root):
    """The upload of a variant cover adds a variant placed after the
    last variant or the base."""
    url = reverse('upload_variant', kwargs={'issue_id': catalog.base.id})
    form = _variant_form(client.get(url))
    assert form is not None
    scan = io.BytesIO()
    pyImage.new('RGB', (400, 600), 'white').save(scan, 'JPEG')
    data = _data(form, variant_name='Cover B', source='scanned myself')
    data['scan'] = SimpleUploadedFile('cover.jpg', scan.getvalue())

    client.post(url, data)

    revision = IssueRevision.objects.get(variant_name='Cover B')
    assert revision.after == _last_place(catalog)


@pytest.mark.django_db
def test_import_of_a_variant_places_it_after_the_variants(client, indexer,
                                                          catalog):
    """A variant line of an issue import is placed after the last
    variant or the base."""
    line = ['1', '', '', '', 'January 2026', '2026-01-00', '', '1.00 EUR',
            '32', 'None'] + [''] * 9 + ['Cover B', 'ARTWORK DIFFERENCE']
    upload = SimpleUploadedFile('issues.csv',
                                (','.join(line) + '\n').encode())

    response = client.post(
        reverse('import_issues_to_series',
                kwargs={'series_id': catalog.base_series.id}),
        {'file': upload})

    assert response.status_code == 302
    revision = IssueRevision.objects.get(variant_name='Cover B')
    assert revision.after == _last_place(catalog)


@pytest.mark.django_db
def test_variant_fork_places_it_after_the_variants(indexer, catalog):
    """The variant fork of a cover change follows the last variant or
    the base, as its beta tests check with add_after."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN, change_type=CTYPES['cover'])

    revision, _ = IssueRevision.fork_variant(catalog.base, changeset,
                                             variant_name='Cover B')

    assert revision.add_after == _last_place(catalog)
