"""
The sources of the two pictures of a creator, the portrait and the sample
scan, entered in the creator change like the source of the biography and
shown under the picture on the creator page.
"""
import io
import re
from html import unescape

import pytest

from PIL import Image as pyImage

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags

from apps.gcd.models import Creator, DataSource, Image, ImageType, SourceType
from apps.oi import states
from apps.oi.forms import ExternalLinkRevisionFormSet
from apps.oi.forms.creator import CreatorRevisionFormSet
from apps.oi.models import Changeset, CreatorRevision, CTYPES, \
                           DataSourceRevision
from apps.stddata.models import Script

BOTH_SET = 'Source description and source type must both be set.'
# the field of the source, its name on the pages, the type of its picture
PICTURES = [('portrait', 'Portrait', 4, 'CreatorPortrait'),
            ('sample_scan', 'Sample Scan', 5, 'SampleScan')]
FIELDS = [picture[0] for picture in PICTURES]


@pytest.fixture(autouse=True)
def latin_script(db):
    """The script that a creator name has by default."""
    Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})


@pytest.fixture(autouse=True)
def media_root(tmp_path):
    """A folder of its own for the files of the pictures."""
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


@pytest.fixture
def source_type(db):
    """A source type of the list that the migrations load."""
    return SourceType.objects.get_or_create(type="Publisher's records")[0]


@pytest.fixture
def creator_client(any_indexer):
    """A client of an indexer who may add creators and approve them."""
    for codename in ['can_reserve', 'can_approve']:
        any_indexer.user_permissions.add(Permission.objects.get(
          codename=codename, content_type__app_label='indexer'))
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client = Client()
    client.force_login(any_indexer)
    return client


def _creator_data(names=None, **fields):
    """The data of the creator form: one name, and the fields given."""
    prefix = CreatorRevisionFormSet().prefix
    links = ExternalLinkRevisionFormSet().prefix
    data = {f'{prefix}-TOTAL_FORMS': '1',
            f'{prefix}-INITIAL_FORMS': '1' if names else '0',
            f'{prefix}-0-name': 'Some Creator',
            f'{prefix}-0-sort_name': 'Creator, Some',
            f'{prefix}-0-is_official_name': 'on',
            f'{prefix}-0-in_script': Script.LATIN_PK,
            f'{links}-TOTAL_FORMS': '0', f'{links}-INITIAL_FORMS': '0',
            'comments': ''}
    if names:
        data[f'{prefix}-0-id'] = names.get().id
    data.update(fields)
    return data


def _sources(source_type, *fields):
    """The form data of a source for each of the fields."""
    data = {}
    for field in fields:
        data[f'{field}_source_description'] = f'Origin of the {field}'
        data[f'{field}_source_type'] = source_type.id
    return data


def _add_creator(client, **fields):
    """Post a new creator with the fields given."""
    return client.post(reverse('add_creator'), _creator_data(**fields))


def _approve(changeset):
    """Send a change through the queue, as its indexer and approver."""
    if changeset.state == states.OPEN:
        changeset.submit(notes='')
        changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=changeset.indexer, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')


def _approved_creator(client, **fields):
    """A creator added with the fields given, and approved."""
    assert _add_creator(client, **fields).status_code == 302
    _approve(CreatorRevision.objects.get().changeset)
    return Creator.objects.get()


def _reserve(client, creator):
    """The revision of a new open change of the creator."""
    response = client.post(reverse('reserve_revision', kwargs={
      'model_name': 'creator', 'id': creator.id}))
    assert response.status_code == 302
    return CreatorRevision.objects.get(changeset__state=states.OPEN)


def _save(client, revision, **fields):
    """Save the form of the open change with only the fields given, those
    of its sources: the change then has these sources and no other."""
    response = client.post(
      reverse('process_revision', kwargs={'model_name': 'creator',
                                          'id': revision.id}),
      _creator_data(names=revision.cr_creator_names, save='Save', **fields))
    assert response.status_code == 302
    saved = {}
    for source in DataSourceRevision.objects.filter(
            changeset_id=revision.changeset_id, deleted=False):
        saved[f'{source.field}_source_description'] = \
            source.source_description
        saved[f'{source.field}_source_type'] = source.source_type_id
    assert saved == fields


def _add_picture(creator, type_id, name):
    """Give the creator a picture of the type, with a file."""
    ImageType.objects.get_or_create(
      id=type_id, defaults={'name': name, 'description': name})
    image = Image.objects.create(
      content_type=ContentType.objects.get_for_model(creator),
      object_id=creator.id, type_id=type_id)
    data = io.BytesIO()
    pyImage.new('RGB', (60, 60), 'white').save(data, 'PNG')
    image.image_file.save(f'{image.id}.png', ContentFile(data.getvalue()))
    return image


def _creator_page(client, creator):
    """The page of the creator."""
    response = client.get(reverse('show_creator',
                                  kwargs={'creator_id': creator.id}))
    assert response.status_code == 200
    return response.content.decode()


def _text(html):
    """The text that a reader sees of a part of a page."""
    return ' '.join(unescape(strip_tags(html)).split())


def _under(page, image):
    """The text of the page from the picture to the end of its block."""
    start = page.index(image.scaled_image_url)
    end = page.index('</div>', start)
    return _text(page[page.index('>', start) + 1:end])


def _rows(client, changeset):
    """The rows of the comparison of the change, each as its cells."""
    page = client.get(reverse('compare', kwargs={
      'id': changeset.id})).content.decode()
    return [[_text(cell)
             for cell in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
            for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S)]


@pytest.mark.django_db
def test_source_fields_of_the_pictures_follow_the_notes(creator_client):
    """The notes, the source of the portrait, of the sample scan, then the
    comments."""
    page = creator_client.get(reverse('add_creator')).content.decode()

    for label in ['Portrait source description', 'Portrait source type',
                  'Sample scan source description',
                  'Sample scan source type']:
        assert label in page
    places = [page.find(f'id="id_{field}"') for field in [
      'notes', 'portrait_source_description', 'portrait_source_type',
      'sample_scan_source_description', 'sample_scan_source_type',
      'comments']]
    assert -1 not in places and places == sorted(places)


@pytest.mark.django_db
@pytest.mark.parametrize('fields', [['portrait'], ['sample_scan'], FIELDS])
def test_sources_are_saved_with_the_change(creator_client, source_type,
                                           fields):
    """Each source is a data source of the field of its picture."""
    response = _add_creator(creator_client, **_sources(source_type, *fields))

    assert response.status_code == 302
    saved = CreatorRevision.objects.get().changeset.datasourcerevisions
    assert {(source.field, source.source_type, source.source_description)
            for source in saved.all()} == {
      (field, source_type, f'Origin of the {field}') for field in fields}


@pytest.mark.django_db
@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('part', ['type', 'description'])
def test_source_needs_a_type_and_a_description(creator_client, source_type,
                                               field, part):
    """One of the two alone is refused, as for the biography."""
    name = f'{field}_source_{part}'
    response = _add_creator(creator_client,
                            **{name: _sources(source_type, field)[name]})

    assert response.status_code == 200
    errors = response.context['form'].errors
    assert errors[f'{field}_source_description'] == [BOTH_SET]
    assert not CreatorRevision.objects.exists()


@pytest.mark.django_db
def test_comparison_names_the_source_of_each_picture(creator_client,
                                                     source_type):
    """The rows of the two sources follow the notes and say which picture
    they are of. The source of the birth place, which follows the birth
    place, keeps its row."""
    assert _add_creator(creator_client, **_sources(
      source_type, 'birth_place', *FIELDS)).status_code == 302

    rows = _rows(creator_client, CreatorRevision.objects.get().changeset)

    notes = rows.index(['Notes', ''])
    assert rows[notes + 1:notes + 5] == [
      ['Portrait Source Description', 'Origin of the portrait'],
      ['Portrait Source Type', source_type.type],
      ['Sample Scan Source Description', 'Origin of the sample_scan'],
      ['Sample Scan Source Type', source_type.type]]
    assert ['Source Description', 'Origin of the birth_place'] in rows


@pytest.mark.django_db
@pytest.mark.parametrize('field, name, type_id, image_type', PICTURES)
def test_page_shows_the_source_under_its_picture(
        creator_client, source_type, field, name, type_id, image_type):
    """The approved source is under its picture, for a visitor too. The
    other picture shows none."""
    creator = _approved_creator(creator_client,
                                **_sources(source_type, field))
    images = {picture[0]: _add_picture(creator, picture[2], picture[3])
              for picture in PICTURES}
    [other] = set(FIELDS) - {field}

    page = _creator_page(Client(), creator)

    assert _under(page, images[field]) == \
        f'Source: Origin of the {field} ({source_type.type})'
    assert _under(page, images[other]) == ''


@pytest.mark.django_db
def test_page_without_a_picture_shows_no_source_of_it(creator_client,
                                                      source_type):
    """A source without its picture stays in the data, not on the page."""
    creator = _approved_creator(creator_client,
                                **_sources(source_type, *FIELDS))
    assert 'Origin of the' not in _creator_page(Client(), creator)


@pytest.mark.django_db
@pytest.mark.parametrize('field, name, type_id, image_type', PICTURES)
def test_source_is_changed_and_removed(creator_client, source_type, field,
                                       name, type_id, image_type):
    """The form of a change has the approved source, its preview and its
    comparison show the new one, and an emptied source is gone from the
    page after the approval."""
    creator = _approved_creator(creator_client,
                                **_sources(source_type, field))
    image = _add_picture(creator, type_id, image_type)

    revision = _reserve(creator_client, creator)
    form = creator_client.get(reverse('edit_revision', kwargs={
      'model_name': 'creator', 'id': revision.id})).context['form']
    assert form.fields[f'{field}_source_description'].initial == \
        f'Origin of the {field}'
    assert form.fields[f'{field}_source_type'].initial == source_type

    _save(creator_client, revision,
          **{f'{field}_source_description': 'Another origin',
             f'{field}_source_type': source_type.id})
    preview = reverse('preview_revision', kwargs={
      'model_name': 'creator', 'id': revision.id})
    assert _under(creator_client.get(preview).content.decode(), image) == \
        f'Source: Another origin ({source_type.type})'
    assert [f'{name} Source Description', f'Origin of the {field}',
            'Another origin'] in _rows(creator_client, revision.changeset)
    assert f'Origin of the {field}' in _under(
      _creator_page(Client(), creator), image)
    _approve(Changeset.objects.get(id=revision.changeset_id))
    assert _under(_creator_page(Client(), creator), image) == \
        f'Source: Another origin ({source_type.type})'

    revision = _reserve(creator_client, creator)
    _save(creator_client, revision)
    preview = reverse('preview_revision', kwargs={
      'model_name': 'creator', 'id': revision.id})
    assert _under(creator_client.get(preview).content.decode(), image) == ''
    _approve(Changeset.objects.get(id=revision.changeset_id))
    assert _under(_creator_page(Client(), creator), image) == ''
    assert not creator.data_source.exists()


@pytest.mark.django_db
def test_deletion_of_a_creator_takes_the_sources(creator_client,
                                                 source_type):
    """The change that deletes a creator deletes its two sources."""
    creator = _approved_creator(creator_client,
                                **_sources(source_type, *FIELDS))
    response = creator_client.post(
      reverse('delete_revision', kwargs={'model_name': 'creator',
                                         'id': creator.id}),
      {'comments': 'A double entry.'})
    assert response.status_code == 302
    changeset = Changeset.objects.get(change_type=CTYPES['creator'],
                                      state=states.PENDING)
    assert sorted(changeset.datasourcerevisions.filter(
      deleted=True).values_list('field', flat=True)) == sorted(FIELDS)

    _approve(changeset)

    assert Creator.objects.get().deleted
    assert not DataSource.objects.filter(deleted=False).exists()


@pytest.mark.django_db
def test_queries_of_the_page_do_not_grow_with_the_sources(creator_client,
                                                          source_type):
    """The page reads the source of a picture with one query, its type
    too: a page with sources runs the queries of the page without."""
    creator = _approved_creator(creator_client,
                                **_sources(source_type, *FIELDS))
    for field, name, type_id, image_type in PICTURES:
        _add_picture(creator, type_id, image_type)
    client = Client()
    _creator_page(client, creator)
    counts = []
    for sources in [2, 0]:
        with CaptureQueriesContext(connection) as queries:
            page = _creator_page(client, creator)
        assert page.count('Origin of the') == sources
        counts.append(len(queries.captured_queries))
        creator.data_source.clear()

    assert counts[0] == counts[1]


@pytest.mark.django_db
@pytest.mark.parametrize('field, name, type_id, image_type', PICTURES)
def test_upload_page_says_where_the_source_goes(
        creator_client, field, name, type_id, image_type):
    """The guidelines of the upload name the source fields of the
    creator."""
    creator = _approved_creator(creator_client)
    ImageType.objects.get_or_create(
      id=type_id, defaults={'name': image_type, 'description': name})

    response = creator_client.get(reverse('upload_image', kwargs={
      'model_name': 'creator', 'id': creator.id, 'image_type': image_type}))

    assert response.status_code == 200
    assert f'{name.capitalize()} source' in ' '.join(
      response.context['guidelines'])


@pytest.mark.django_db
def test_revision_of_a_source_belongs_to_the_change_of_the_creator(
        creator_client, source_type):
    """A change that adds a source to an approved creator commits it to
    the creator, once."""
    creator = _approved_creator(creator_client)
    revision = _reserve(creator_client, creator)
    for _ in range(2):
        _save(creator_client, revision, **_sources(source_type, *FIELDS))
    assert DataSourceRevision.objects.count() == 2

    _approve(Changeset.objects.get(id=revision.changeset_id))

    assert sorted(creator.data_source.values_list('field', flat=True)) == \
        sorted(FIELDS)
