"""The brand, feature logo and signature forms show their image field as the
image upload card."""

import io

import polib
import pytest
from PIL import Image as pyImage

from django import forms
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import override_settings
from django.urls import reverse
from django.utils.translation import gettext, override

from apps.gcd.models import (Creator, Feature, FeatureNameDetail,
                             FeatureType, ImageType)
from apps.oi import states
from apps.oi.forms import get_revision_form
from apps.oi.forms.creator import CreatorSignatureRevisionForm
from apps.oi.forms.feature import FeatureLogoRevisionForm
from apps.oi.forms.image import ImageUploadInput, UploadImageForm
from apps.oi.forms.publisher import BrandRevisionForm
from apps.oi.forms.support import GENERIC_ERROR_MESSAGE
from apps.oi.models import (BrandRevision, Changeset,
                            CreatorSignatureRevision, CTYPES,
                            FeatureLogoRevision)
from apps.stddata.models import Date

SCRIPT = 'js/oi/image_upload.js'
IMAGE_FIELDS = [
  (BrandRevisionForm, 'brand_emblem_image'),
  (FeatureLogoRevisionForm, 'feature_logo_image'),
  (CreatorSignatureRevisionForm, 'signature'),
]


@pytest.fixture
def media_root(tmp_path):
    """Store the uploaded files in a temporary folder."""
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


@pytest.fixture
def add_url(client, any_indexer, any_added_brand_group1):
    """Log in an indexer who may add and return the URL of the brand form."""
    any_indexer.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_reserve'))
    client.force_login(any_indexer)
    return reverse('add_brand_via_publisher',
                   kwargs={'publisher_id': any_added_brand_group1.parent.id})


@pytest.fixture
def changeset_one(any_indexer):
    """
    The brand form saves its image revision with changeset 1 before the view
    moves it to the new change (_create_embedded_image_revision), so a
    changeset with that id must exist.
    """
    Changeset.objects.get_or_create(id=1, defaults={
      'indexer': any_indexer, 'state': states.APPROVED,
      'change_type': CTYPES['brand']})


def _png():
    """Return a small PNG image."""
    data = io.BytesIO()
    pyImage.new('RGB', (300, 200), 'white').save(data, 'PNG')
    return data.getvalue()


@pytest.mark.parametrize('form_class, name', IMAGE_FIELDS)
def test_image_field_is_shown_as_card(form_class, name):
    """The file input is inside the card, whose drop zone is its label."""
    html = str(form_class()[name])

    assert 'data-image-upload' in html
    assert 'type="file"' in html
    assert 'name="%s"' % name in html
    assert 'id="id_%s"' % name in html
    assert 'for="id_%s"' % name in html
    assert 'max-w-md' in html


@pytest.mark.parametrize('form_class, name', IMAGE_FIELDS)
def test_card_of_optional_image_can_be_emptied(form_class, name):
    """The image of the three forms is optional: its card has "Remove"."""
    html = str(form_class()[name])

    assert html.count('data-upload="remove"') == 1


def test_card_of_required_image_has_no_remove():
    """The image upload page needs a file, so its card has no "Remove"."""
    html = render_to_string('oi/bits/image_upload_card.html',
                            {'field': UploadImageForm()['image']})

    assert 'data-upload="change"' in html
    assert 'data-upload="remove"' not in html


@pytest.mark.parametrize('form_class, name', [
  (FeatureLogoRevisionForm, 'feature_logo_image'),
  (CreatorSignatureRevisionForm, 'signature'),
])
def test_image_label_is_in_the_language_of_the_page(form_class, name,
                                                    settings, tmp_path):
    """The label of the image is taken from the German message file."""
    label = str(form_class()[name].label)
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    catalog.append(polib.POEntry(msgid=label, msgstr='Ein Bild'))
    folder = tmp_path / 'de' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]

    with override('de'):
        assert form_class()[name].label == 'Ein Bild'


def test_remove_button_is_in_the_language_of_the_page():
    """The text of "Remove" comes from the translations, here the German."""
    with override('de'):
        html = str(BrandRevisionForm()['brand_emblem_image'])
        translated = gettext('Remove')

    assert translated != 'Remove'
    assert translated in html


def test_widget_of_required_image_has_no_remove():
    """The card of a form field has no "Remove" when the field is required."""
    class RequiredImageForm(forms.Form):
        """A form that is not valid without its image."""
        image = forms.ImageField(widget=ImageUploadInput)

    html = str(RequiredImageForm()['image'])

    assert 'data-upload="change"' in html
    assert 'data-upload="remove"' not in html


@pytest.mark.parametrize('form_class, name', IMAGE_FIELDS)
def test_page_does_not_hide_the_file_input(form_class, name):
    """
    Only the script hides the file input of the browser: without JavaScript
    it stays visible and shows the name of the chosen file.
    """
    html = str(form_class()[name])

    assert 'data-shown="sr-only"' in html
    assert html.count('sr-only') == 1


@pytest.mark.parametrize('form_class', [form for form, _ in IMAGE_FIELDS])
def test_form_media_has_card_script(form_class):
    """The pages that print form.media load the script of the card."""
    assert SCRIPT in str(form_class().media)


@pytest.mark.django_db
def test_add_brand_page_shows_card(client, add_url):
    """The page to add a brand emblem shows the card and loads its script."""
    response = client.get(add_url)

    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-image-upload' in html
    assert SCRIPT in html


@pytest.mark.django_db
def test_add_brand_with_image(client, add_url, any_added_brand_group1,
                              media_root, changeset_one):
    """A brand emblem added with an image gets its image revision."""
    brand_scan, _ = ImageType.objects.get_or_create(
      name='BrandScan', defaults={'description': 'brand emblem'})

    response = client.post(add_url, {
      'name': 'Test Emblem',
      'group': [any_added_brand_group1.id],
      'brand_emblem_image': SimpleUploadedFile('emblem.png', _png(),
                                               'image/png'),
      'comments': 'scanned myself'})

    assert response.status_code == 302
    revision = BrandRevision.objects.get(name='Test Emblem')
    image = revision.image_revision
    assert image.type == brand_scan
    assert image.changeset == revision.changeset
    assert image.object_id == revision.id


@pytest.mark.django_db
def test_generic_brand_keeps_hidden_input(any_indexer, any_added_brand,
                                          any_editing_changeset):
    """A generic brand emblem keeps a hidden field instead of the card."""
    any_added_brand.generic = True
    any_added_brand.save()
    revision = BrandRevision.clone(data_object=any_added_brand,
                                   changeset=any_editing_changeset)

    form = get_revision_form(revision, user=any_indexer)(instance=revision)

    html = str(form['brand_emblem_image'])
    assert 'type="hidden"' in html
    assert 'data-image-upload' not in html


def _name_at(html, name):
    """Return where the input of the field name is printed in the html."""
    position = html.find('name="%s"' % name)
    assert position >= 0, name
    return position


@pytest.mark.django_db
@pytest.mark.parametrize('form_class, name', IMAGE_FIELDS)
def test_image_field_is_last_before_comments(form_class, name):
    """
    The upload comes after every data field of the form, just before the
    comments of the change that close every edit form: the maintainer on
    #1023, "It should be at the end of the form."
    """
    form = form_class()
    html = form.as_table()
    image_at = _name_at(html, name)

    for other in form.fields:
        if other in (name, 'comments'):
            continue
        assert _name_at(html, other) < image_at, other
    assert image_at < _name_at(html, 'comments')


def test_signature_source_fields_follow_name():
    """
    The source fields of a signature stay just after its Name, as before
    the image moved to the end of the form.
    """
    fields = list(CreatorSignatureRevisionForm().fields)
    name_at = fields.index('name')

    assert fields[name_at:name_at + 3] == [
      'name', '_source_description', '_source_type']


@pytest.mark.django_db
def test_add_brand_page_shows_card_after_keywords(client, add_url):
    """On the page to add a brand emblem the card follows the keywords."""
    html = client.get(add_url).content.decode()

    assert (_name_at(html, 'keywords') < _name_at(html, 'brand_emblem_image')
            < _name_at(html, 'comments'))


GENERIC_AND_IMAGE = {
  'brand_emblem_image': 'Either mark the brand emblem as generic or upload '
                        'an image, not both.',
  'feature_logo_image': 'Either mark the feature logo as generic or upload '
                        'an image, not both.',
  'signature': 'Either mark the signature as generic or upload an image.',
}


def _good_image():
    """Return an uploaded PNG image."""
    return SimpleUploadedFile('scan.png', _png(), 'image/png')


def _no_image():
    """Return an uploaded file that is no image, named like one."""
    return SimpleUploadedFile('scan.png', b'not an image', 'image/png')


@pytest.fixture
def add_requests(add_url, any_added_brand_group1, any_language):
    """
    The address of each of the three add pages with the values of its
    required fields, by the name of the image field.
    """
    feature = Feature.objects.create(
      name='Test Feature', sort_name='Test Feature', genre='', notes='',
      language=any_language,
      feature_type=FeatureType.objects.get_or_create(name='character')[0])
    feature_name = FeatureNameDetail.objects.create(
      feature=feature, name=feature.name, sort_name=feature.name,
      is_official_name=True)
    creator = Creator.objects.create(
      gcd_official_name='Test Creator', birth_date=Date.objects.create())
    return {
      'brand_emblem_image': (add_url, {'group': [any_added_brand_group1.id]}),
      'feature_logo_image': (
        reverse('add_feature_logo', kwargs={'feature_id': feature.id}),
        {'feature_name': [feature_name.id]}),
      'signature': (
        reverse('add_creator_signature', kwargs={'creator_id': creator.id}),
        {}),
    }


@pytest.mark.django_db
@pytest.mark.parametrize('generic', [False, True])
@pytest.mark.parametrize('name', [name for _, name in IMAGE_FIELDS])
def test_add_page_refuses_file_that_is_no_image(client, add_requests, name,
                                                generic):
    """
    A file that is no image is refused beside its field; the page keeps
    the other fields. The add pages of the three forms do the same.
    """
    url, values = add_requests[name]
    values = {'name': 'Some Name', 'notes': 'some notes', name: _no_image(),
              **values}
    if generic:
        values['generic'] = 'on'
    changes = Changeset.objects.count()

    response = client.post(url, values)

    assert response.status_code == 200
    form = response.context['form']
    # The file is refused once: no second message asks for an image.
    assert form.non_field_errors() == [GENERIC_ERROR_MESSAGE]
    assert form.errors[name] == [
      'Upload a valid image. The file you uploaded was either not an image '
      'or a corrupted image.']
    html = response.content.decode()
    assert form.errors[name][0] in html
    assert 'value="Some Name"' in html
    assert 'some notes' in html
    assert Changeset.objects.count() == changes


@pytest.mark.django_db
@pytest.mark.parametrize('name', [name for _, name in IMAGE_FIELDS])
def test_add_page_refuses_generic_with_an_image(client, add_requests, name):
    """Generic together with a good image is refused on the add pages."""
    url, values = add_requests[name]
    changes = Changeset.objects.count()

    response = client.post(url, {'name': 'Some Name', 'generic': 'on',
                                 name: _good_image(), **values})

    assert response.status_code == 200
    form = response.context['form']
    assert form.errors == {'__all__': [GENERIC_AND_IMAGE[name]]}
    assert Changeset.objects.count() == changes


@pytest.mark.django_db
@pytest.mark.parametrize('name, model, image_type, with_image', [
  ('feature_logo_image', FeatureLogoRevision, 'FeatureLogo', True),
  ('signature', CreatorSignatureRevision, 'CreatorSignature', True),
  ('signature', CreatorSignatureRevision, 'CreatorSignature', False),
])
def test_add_page_accepts_an_image_or_generic(
      client, add_requests, media_root, changeset_one, name, model,
      image_type, with_image):
    """
    The add pages take a good image without Generic, and a signature that
    is generic without an image: only a sent file gets an image revision.
    """
    ImageType.objects.get_or_create(name=image_type,
                                    defaults={'description': image_type})
    url, values = add_requests[name]
    choice = {name: _good_image()} if with_image else {'generic': 'on'}
    changes = Changeset.objects.count()

    response = client.post(url, {'name': 'Some Name', 'comments': '',
                                 **choice, **values})

    assert response.status_code == 302
    assert Changeset.objects.count() == changes + 1
    revision = model.objects.get(name='Some Name')
    assert revision.generic is not with_image
    assert (revision.image_revision is not None) is with_image


@pytest.fixture
def edit_signature_form(any_indexer, any_adding_changeset, add_requests):
    """
    Return the function that fills the form of a change that adds a
    signature, with or without Generic and a file.
    """
    def fill(generic=False, file=None):
        """Return the form with these values."""
        revision = CreatorSignatureRevision(
          changeset=any_adding_changeset, creator=Creator.objects.get(),
          name='Some Name')
        data = {'name': 'Some Name'}
        if generic:
            data['generic'] = 'on'
        files = {'signature': file} if file else {}
        return get_revision_form(revision, user=any_indexer)(
          data, files, instance=revision)
    return fill


@pytest.mark.django_db
@pytest.mark.parametrize('generic', [False, True])
def test_edit_signature_refuses_file_that_is_no_image(edit_signature_form,
                                                      generic):
    """The form of a change that adds a signature refuses the file too."""
    form = edit_signature_form(generic, _no_image())

    assert not form.is_valid()
    assert form.non_field_errors() == [GENERIC_ERROR_MESSAGE]
    assert len(form.errors['signature']) == 1


@pytest.mark.django_db
def test_edit_signature_is_generic_or_has_an_image(edit_signature_form):
    """The form of a change that adds a signature takes one of the two."""
    refused = {'__all__': [GENERIC_AND_IMAGE['signature']]}

    assert edit_signature_form().errors == refused
    assert edit_signature_form(True, _good_image()).errors == refused
    assert edit_signature_form(True).is_valid()
    assert edit_signature_form(False, _good_image()).is_valid()


@pytest.mark.django_db
def test_add_signature_without_image_asks_for_it(client, add_requests):
    """
    A signature that is not generic needs an image: the page still says so
    together with the message of another refused field.
    """
    url, _ = add_requests['signature']

    form = client.post(url, {'name': ''}).context['form']

    assert form.non_field_errors() == [
      'Either mark the signature as generic or upload an image.']
    assert 'name' in form.errors
