"""The pictures of the site have a text for screen readers."""

import io
import re
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image as pyImage

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.template import Context
from django.template.defaulttags import ForNode
from django.template.loader import get_template, render_to_string
from django.templatetags.static import static
from django.test import override_settings

from apps.gcd.models import (Brand, BrandUse, Creator, CreatorNameDetail,
                             CreatorSignature, CreditType, FeatureLogo,
                             Image, ImageType, Issue, Publisher, Series,
                             Story, StoryCredit, StoryType)
from apps.gcd.models.creator import CreatorPortraitTable
from apps.gcd.models.feature import FeatureLogoTable
from apps.gcd.models.publisher import (BrandEmblemGroupTable,
                                       BrandEmblemPublisherTable,
                                       BrandEmblemSearchTable)
from apps.gcd.templatetags.display import absolute_url
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, ImageRevision
from apps.oi.templatetags.compare import field_value
from apps.select.views import (BrandEmblemAutocomplete,
                               CreatorSignatureAutocomplete,
                               FeatureLogoAutocomplete)
from apps.stddata.models import Country, Date, Language, Script

ROOT = Path(__file__).resolve().parents[3]
# The templates and the scripts of the site that write a page; a .min.js
# is a copy of a library, not code of the site.
SOURCES = sorted([*ROOT.glob('templates/**/*.html'),
                  *ROOT.glob('apps/*/templates/**/*.html'),
                  *(path for path in ROOT.glob('static/js/**/*.js')
                    if not path.name.endswith('.min.js'))])
# An <img> start tag; a {% %} or {{ }} inside it may hold a ">".
IMG = re.compile(r'<img\b(?:\{%.*?%\}|\{\{.*?\}\}|[^>])*>',
                 re.IGNORECASE | re.DOTALL)
# An icon, a file of the site or a flag that show_country_info writes, is
# not a picture.
ICON = re.compile(r'\{%\s*static\s|STATIC_URL|show_country_info')
ALT = re.compile(r'\salt\s*=', re.IGNORECASE)


def _pictures_without_alt():
    """
    Return the place, as 'file:line', and the text of each <img> of the
    templates and scripts that shows a picture and has no alt attribute.
    """
    missing = []
    for path in SOURCES:
        text = path.read_text(encoding='utf-8')
        for tag in IMG.finditer(text):
            html = ' '.join(tag.group().split())
            if not ICON.search(html) and not ALT.search(html):
                line = text.count('\n', 0, tag.start()) + 1
                missing.append('%s:%d %s' % (path.relative_to(ROOT), line,
                                             html))
    return missing


def test_every_picture_of_the_templates_and_scripts_has_an_alt():
    """
    A picture needs an alt: empty when the text next to it says the
    same, else what it shows or, alone in a link, where the link leads.
    """
    assert _pictures_without_alt() == []


# The alt of a portrait that is alone in its link to the compare page of
# the portrait's change.
PORTRAIT_LINK = 'Change of the portrait'


class _Pictures(HTMLParser):
    """
    Read a page: each <img> as (src, alt, address of the link it is in or
    None), and the address of each link that a next link finds open.
    """

    def __init__(self):
        """Start outside any link."""
        super().__init__()
        self.link = None
        self.pictures = []
        self.unclosed = []

    def handle_starttag(self, tag, attrs):
        """Note each link, and each picture with the link it is in."""
        attrs = dict(attrs)
        if tag == 'a':
            if self.link is not None:
                self.unclosed.append(self.link)
            self.link = attrs.get('href')
        elif tag == 'img':
            self.pictures.append((attrs.get('src'), attrs.get('alt'),
                                  self.link))

    def handle_endtag(self, tag):
        """Leave the link at its end tag."""
        if tag == 'a':
            self.link = None


def _creator_page(client, creator):
    """Return the creator page of creator, read by _Pictures."""
    response = client.get(creator.get_absolute_url())
    assert response.status_code == 200
    page = _Pictures()
    page.feed(response.content.decode())
    return page


@pytest.fixture
def creator(db):
    """A creator with an official name and no portrait."""
    Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})
    creator = Creator.objects.create(
        gcd_official_name='Some Creator', sort_name='Creator, Some',
        birth_date=Date.objects.create(year='1950'),
        death_date=Date.objects.create())
    CreatorNameDetail.objects.create(creator=creator, name='Some Creator',
                                     is_official_name=True)
    return creator


@pytest.fixture
def portrait(creator, tmp_path):
    """The portrait of the creator and the approved change that added it."""
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        portrait_type, _ = ImageType.objects.get_or_create(
            id=4, defaults={'name': 'CreatorPortrait',
                            'description': 'portrait image'})
        image = Image.objects.create(
            content_type=ContentType.objects.get_for_model(creator),
            object_id=creator.id, type=portrait_type)
        data = io.BytesIO()
        pyImage.new('RGB', (60, 80), 'white').save(data, 'PNG')
        image.image_file.save('portrait.png', ContentFile(data.getvalue()))
        changeset = Changeset.objects.create(
            indexer=User.objects.create_user('portrait_indexer'),
            state=states.APPROVED, change_type=CTYPES['image'])
        ImageRevision.objects.create(
            changeset=changeset, image=image, type=portrait_type,
            content_type=image.content_type, object_id=creator.id)
        yield image, changeset


def test_creator_page_names_where_the_portrait_links_lead(client, creator,
                                                          portrait):
    """
    Both pictures of the portrait are alone in a closed link to the
    compare page of its change, and their alt says so.
    """
    image, changeset = portrait
    compare = '/changeset/%d/compare/' % changeset.id

    page = _creator_page(client, creator)

    linked = [(src, alt) for src, alt, link in page.pictures
              if link == compare]
    assert linked == [(image.cropped_face_url, PORTRAIT_LINK),
                      (image.scaled_image_url, PORTRAIT_LINK)]
    assert compare not in page.unclosed


def test_creator_page_placeholder_portrait_is_no_link(client, creator):
    """
    Without a portrait the placeholder is a picture with an empty alt and
    not a link: there is no change of a portrait to lead to.
    """
    avatar = static('img/avatar.png')

    page = _creator_page(client, creator)

    assert [picture for picture in page.pictures
            if picture[0] == avatar] == [(avatar, '', None)]


# A name that breaks the page when it is written without its escapes.
QUOTED_NAME = 'The "Best" & Co\'s'


def _cell(table, column):
    """Return the cell of column in the first row of table, read."""
    page = _Pictures()
    page.feed(str(table.rows[0].get_cell(column)))
    return page


def _picture_of(record, type_id, type_name):
    """Give record an image of the type type_id, with a real PNG file."""
    image_type, _ = ImageType.objects.get_or_create(
        id=type_id, defaults={'name': type_name,
                              'description': type_name})
    image = Image.objects.create(
        content_type=ContentType.objects.get_for_model(record),
        object_id=record.id, type=image_type)
    data = io.BytesIO()
    pyImage.new('RGB', (60, 80), 'white').save(data, 'PNG')
    image.image_file.save('picture.png', ContentFile(data.getvalue()))
    return image


@pytest.fixture
def media(tmp_path):
    """Real image files under tmp_path, shown as on the site."""
    with override_settings(MEDIA_ROOT=f'{tmp_path}/', FAKE_IMAGES=False):
        yield


@pytest.fixture
def brand(db, media):
    """A brand emblem with a quoted name and its emblem picture."""
    brand = Brand.objects.create(name=QUOTED_NAME, year_began=1960)
    _picture_of(brand, 3, 'BrandScan')
    return brand


@pytest.fixture
def brand_use(brand):
    """The use of the brand emblem by a publisher."""
    publisher = Publisher.objects.create(
        name='Some Publisher', year_began=1960,
        country=Country.objects.get_or_create(
            id=914, defaults={'code': 'r4', 'name': 'Testland T'})[0])
    return BrandUse.objects.create(emblem=brand, publisher=publisher,
                                   year_began=1960, notes='')


@pytest.fixture
def logo(db, media):
    """A feature logo with a quoted name and its logo picture."""
    logo = FeatureLogo.objects.create(name=QUOTED_NAME,
                                      sort_name=QUOTED_NAME, notes='')
    _picture_of(logo, 6, 'FeatureLogo')
    return logo


@pytest.fixture
def signature(creator, media):
    """A signature of the creator with its picture."""
    signature = CreatorSignature.objects.create(
        name='Some Creator Signature', creator=creator, notes='')
    _picture_of(signature, 7, 'CreatorSignature')
    return signature


@pytest.mark.parametrize('with_portrait', [False, True],
                         ids=['placeholder', 'portrait'])
def test_creator_grid_portrait_names_the_creator(request, creator,
                                                 with_portrait):
    """
    In the grid of the creator lists the portrait is alone in a link to
    the creator page, so its alt is the creator's name next to it.
    """
    if with_portrait:
        request.getfixturevalue('portrait')
    creator.gcd_official_name = QUOTED_NAME
    creator.save()

    cell = _cell(CreatorPortraitTable([creator]), 'creator')

    assert [(alt, link) for src, alt, link in cell.pictures
            if src == creator.get_portrait_url()] == [
      (str(creator), creator.get_absolute_url())]


@pytest.mark.parametrize('table_class', [
  BrandEmblemSearchTable, BrandEmblemGroupTable, BrandEmblemPublisherTable])
def test_emblem_lists_name_the_brand(brand, brand_use, table_class):
    """
    In the Emblem column of the brand lists the emblem is alone in a link,
    so its alt is the name of the brand emblem.
    """
    record = brand_use if table_class is BrandEmblemPublisherTable \
        else brand

    cell = _cell(table_class([record]), 'emblem')

    assert cell.pictures == [(brand.emblem.thumbnail_url, brand.name,
                              record.get_absolute_url())]


def test_feature_logo_list_names_the_logo(logo):
    """
    In the logo table of the feature page the logo is alone in a link,
    so its alt is the name of the logo.
    """
    cell = _cell(FeatureLogoTable([logo], feature_id=1), 'logo')

    assert cell.pictures == [(logo.logo.thumbnail_url, logo.name,
                              logo.get_absolute_url())]


# Each writes a picture next to the name it shows: (fixture, function of
# the fixture's record that returns the HTML).
BESIDE_THE_NAME = {
  'issue page emblem popup': (
    'brand', lambda brand: absolute_url(brand, brand.emblem)),
  'compare changes brand emblem': (
    'brand', lambda brand: field_value(
      SimpleNamespace(brand_emblem=SimpleNamespace(all=lambda: [brand])),
      'brand_emblem')),
  'signature field': (
    'signature', CreatorSignatureAutocomplete().get_result_label),
  'feature logo field': (
    'logo', FeatureLogoAutocomplete().get_result_label),
  'brand emblem field': (
    'brand', BrandEmblemAutocomplete().get_result_label),
}


@pytest.mark.parametrize('place', BESIDE_THE_NAME)
def test_pictures_beside_their_name_have_an_empty_alt(request, place):
    """
    A picture next to the name it belongs to has an empty alt: the name
    already says it, so a screen reader does not read it twice.
    """
    fixture, html_of = BESIDE_THE_NAME[place]
    page = _Pictures()

    page.feed(str(html_of(request.getfixturevalue(fixture))))

    assert [alt for src, alt, link in page.pictures] == ['']


# The words of the gatefold upload page that ask for the part of the cover
# that the preview shows.
GATEFOLD_ASK = 'Please select the front part of the cover'


def test_gatefold_preview_says_it_shows_the_front_part():
    """
    After a gatefold upload the script shows a preview of the part the
    editor selects; its alt names that part with the words of the page.
    """
    script = (ROOT / 'static/js/oi/gatefoldcover.js').read_text(
        encoding='utf-8')
    page = (ROOT / 'templates/oi/edit/upload_gatefold_cover.html'
            ).read_text(encoding='utf-8')
    preview = [tag.group() for tag in IMG.finditer(script)
               if 'id="preview"' in tag.group()]
    assert len(preview) == 1
    alt = re.search(r'\salt="([^"]*)"', preview[0])

    assert GATEFOLD_ASK in page
    assert alt and alt.group(1) == 'Front part of the cover'


def _page(client, address):
    """Return the page at address, read by _Pictures."""
    response = client.get(address)
    assert response.status_code == 200
    page = _Pictures()
    page.feed(response.content.decode())
    return page


def _alts_of(page, src):
    """Return the alt of each picture of page that shows the file src."""
    return [alt for shown, alt, link in page.pictures if shown == src]


def _loop(template_name, sequence, context):
    """
    Return the {% for %} loop over sequence of the template template_name,
    rendered with context and read by _Pictures.
    """
    template = get_template(template_name).template
    loop, = [node for node in template.nodelist.get_nodes_by_type(ForNode)
             if node.sequence.token == sequence]
    context = Context(context)
    with context.bind_template(template):
        rendered = loop.render(context)
    page = _Pictures()
    page.feed(rendered)
    return page


def test_brand_page_emblem_names_the_brand(client, brand):
    """
    The brand page shows the emblem after "Publisher's Brand Emblem:";
    its alt is the name of the brand emblem.
    """
    page = _page(client, brand.get_absolute_url())

    assert _alts_of(page, brand.emblem.scaled_image_url) == [QUOTED_NAME]


def test_brand_use_page_emblem_names_the_brand(client, brand_use):
    """
    The brand use page shows the emblem after "Publisher's Brand
    Emblem:"; its alt is the name of the brand emblem.
    """
    page = _page(client, brand_use.get_absolute_url())

    assert _alts_of(page, brand_use.emblem.emblem.scaled_image_url) == [
      QUOTED_NAME]


def test_signature_page_names_the_signature(client, signature):
    """
    The signature page shows the signature after "Signature:"; its alt
    is the name of the signature.
    """
    signature.name = QUOTED_NAME
    signature.save()

    page = _page(client, signature.get_absolute_url())

    assert _alts_of(page, signature.signature.scaled_image_url) == [
      QUOTED_NAME]


def test_feature_logo_page_names_the_logo(client, logo):
    """
    The feature logo page shows the logo after "Feature Logo:"; its alt
    is the name of the logo.
    """
    page = _page(client, logo.get_absolute_url())

    assert _alts_of(page, logo.logo.scaled_image_url) == [QUOTED_NAME]


def test_creator_page_signature_beside_its_name_has_an_empty_alt(
        client, creator, signature):
    """
    The creator page lists the signatures, each picture after the link
    with the name of the signature, so the picture has an empty alt.
    """
    page = _page(client, creator.get_absolute_url())

    assert _alts_of(page, signature.signature.thumbnail_url) == ['']


def test_creator_page_sample_scan_says_it_is_a_sample_scan(client, creator,
                                                           media):
    """
    The bottom of the creator page shows the sample scan of the creator's
    work; its alt says that it is a sample scan.
    """
    scan = _picture_of(creator, 5, 'SampleScan')

    page = _page(client, creator.get_absolute_url())

    assert _alts_of(page, scan.scaled_image_url) == ['Sample scan']


@pytest.mark.parametrize('with_portrait', [False, True],
                         ids=['placeholder', 'portrait'])
def test_front_page_timeline_portrait_names_the_creator(request, creator,
                                                        with_portrait):
    """
    In the creators of the front page timeline the portrait is alone in
    a link to the creator page, so its alt is the creator's name.
    """
    if with_portrait:
        request.getfixturevalue('portrait')
    creator.gcd_official_name = QUOTED_NAME
    creator.save()

    page = _loop('gcd/bits/tw_front_page_content.html', 'creators',
                 {'creators': [creator]})

    assert [(alt, link) for src, alt, link in page.pictures
            if src == creator.get_portrait_url()] == [
      (str(creator), creator.get_absolute_url())]


def test_brand_list_emblem_names_the_brand(brand):
    """
    In the list of brands the emblem is alone in a link to the brand, so
    its alt is the name of the brand emblem.
    """
    page = _loop('gcd/search/brand_list.html', 'items', {'items': [brand]})

    assert [(alt, link) for src, alt, link in page.pictures
            if src == brand.emblem.thumbnail_url] == [
      (QUOTED_NAME, brand.get_absolute_url())]


def test_calendar_feed_post_picture_has_an_empty_alt():
    """
    The calendar feed shows the picture of a post after the text of the
    post, so the picture has an empty alt.
    """
    picture = 'https://example.org/post.jpg'
    post = SimpleNamespace(content='Text of the post', picture=picture,
                           url='https://example.org/post', mail_body='b',
                           mail_subject='s')
    page = _Pictures()

    page.feed(render_to_string('gcd/bits/calendar_feed.html',
                               {'posts': [post]}))

    assert _alts_of(page, picture) == ['']


def test_issue_page_grid_portrait_above_the_credit_has_an_empty_alt(
        client, creator):
    """
    The issue page shown as a grid has a portrait above each credit; the
    credit below it names the creator, so the portrait has an empty alt.
    """
    country, _ = Country.objects.get_or_create(
        code='zz', defaults={'name': 'Test Country'})
    language, _ = Language.objects.get_or_create(
        code='zz', defaults={'name': 'Test Language'})
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1991)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', publisher=publisher,
        country=country, language=language, year_began=1991)
    issue = Issue.objects.create(series=series, number='1', sort_code=1)
    story = Story.objects.create(
        issue=issue, sequence_number=0, title='Test Story',
        type=StoryType.objects.get_or_create(
          name='picture-text-test', defaults={'sort_code': 99070})[0])
    StoryCredit.objects.create(
        story=story, creator=creator.creator_names.get(),
        credit_type=CreditType.objects.get_or_create(
          name='picture-text-test', defaults={'sort_code': 99070})[0])

    page = _page(client, issue.get_absolute_url() + '?display=grid')

    assert _alts_of(page, creator.get_portrait_url()) == ['']
