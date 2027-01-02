# -*- coding: utf-8 -*-
"""
The grid view of the issue page (?display=grid, tw_single_story.html)
shows a card for each creator of a sequence: the portrait, the credit
and its credit type. The speed rule asks for queries few and constant in
the items: the credit types and the portraits are read for all the
sequences at once, not once per credit, and the page shows the same.

The own cover of a variant (variant_cover_status 3) reads the Latin
names of its credits at once too (issue #1240: "native [Latin]").
"""

import io
import re

import pytest
from PIL import Image as pyImage
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.db import connection
from django.db.models import Prefetch
from django.templatetags.static import static
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CreditType, Issue, Publisher, Series, Story,
                             StoryCredit, StoryType)
from apps.gcd.models.creator import Creator, CreatorNameDetail, NameType
from apps.gcd.models.image import Image, ImageType
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
from apps.stddata.models import Country, Date, Language, Script

pytestmark = pytest.mark.django_db

# image types of the site: a creator portrait, a creator sample scan
PORTRAIT = 4
SAMPLE_SCAN = 5
NATIVE = '漫画家'


@pytest.fixture
def media_root(tmp_path):
    """Keep the uploaded portraits and their cropped copies in a
    temporary folder."""
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


def _latin():
    """Return the Latin script, with the id the site gives it."""
    return Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]


def _japanese():
    """Return a non-Latin script for the native names."""
    return Script.objects.get_or_create(
        code='Jpan', defaults={'number': 413, 'name': 'Japanese'})[0]


def _creator(official, script=None, latin=None, name_type=None):
    """
    Create a creator with its official name official in script (Latin
    when not given) and of the name type name_type (none when not given)
    and, when latin is given, a Latin name beside it. Return the official
    name, which the credits point to.
    """
    creator = Creator.objects.create(
        gcd_official_name=official, sort_name=official,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    official_name = CreatorNameDetail.objects.create(
        name=official, sort_name=official, creator=creator,
        is_official_name=True, in_script=script or _latin(),
        type=name_type)
    if latin:
        CreatorNameDetail.objects.create(
            name=latin, sort_name=latin, creator=creator,
            in_script=_latin())
    return official_name


def _image(creator, type_id, deleted=False):
    """Attach a small JPEG image of type type_id to creator, as an
    upload does: the file goes under the id of the image."""
    image_type = ImageType.objects.get_or_create(
        id=type_id, defaults={'name': 'Test Image Type %d' % type_id,
                              'description': 'Test'})[0]
    image = Image.objects.create(
        content_type=ContentType.objects.get_for_model(Creator),
        object_id=creator.id, type=image_type, deleted=deleted)
    data = io.BytesIO()
    pyImage.new('RGB', (60, 80), 'white').save(data, 'JPEG')
    image.image_file.save('%d.jpg' % image.id, ContentFile(data.getvalue()))
    return image


def _credit_type(name):
    """Return the credit type name with the id the site gives it."""
    return CreditType.objects.get_or_create(
        id=CREDIT_TYPES[name],
        defaults={'name': name, 'sort_code': CREDIT_TYPES[name]})[0]


def _issue():
    """Create an issue of a comics series."""
    country = Country.objects.get_or_create(
        code='zg', defaults={'name': 'Testland G'})[0]
    language = Language.objects.get_or_create(
        code='zg', defaults={'name': 'Testish G'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1990,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1990')
    return Issue.objects.create(number='1', series=series, sort_code=0,
                                publication_date='1990',
                                key_date='1990-01-00')


def _story(issue, number, type_id=None):
    """Create sequence number of issue, a comic story unless type_id."""
    if type_id is None:
        story_type = StoryType.objects.get_or_create(
            name='comic story', defaults={'sort_code': 19})[0]
    else:
        story_type = StoryType.objects.get_or_create(
            id=type_id, defaults={'name': 'Test Type %d' % type_id,
                                  'sort_code': type_id})[0]
    return Story.objects.create(issue=issue, sequence_number=number,
                                type=story_type, title='Test Story',
                                page_count=1)


def _issue_of_portraits(sequences):
    """
    Create an issue with sequences comic stories, each with a script and
    a pencils credit by two creators of their own, each creator with a
    portrait. Return the issue and the portraits.
    """
    issue = _issue()
    portraits = []
    for number in range(1, sequences + 1):
        story = _story(issue, number)
        for kind in ('script', 'pencils'):
            name = _creator('%s Example %d' % (kind.title(), number))
            portraits.append(_image(name.creator, PORTRAIT))
            StoryCredit.objects.create(creator=name, story=story,
                                       credit_type=_credit_type(kind))
    return issue, portraits


def _page(client, issue, display, tables):
    """
    Return the issue page in the display view (list or grid) and the
    number of its queries whose SQL names one of tables.
    """
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]),
                              {'display': display})
    assert response.status_code == 200
    read = [query['sql'] for query in queries.captured_queries
            if any(table in query['sql'] for table in tables)]
    return response.content.decode(), len(read)


GRID_TABLES = ('gcd_credit_type', 'gcd_image')


def test_the_grid_view_reads_credit_types_and_portraits_at_once(
        client, media_root):
    """
    The grid view of an issue with 5 sequences reads the credit types
    and the portraits in as many queries as the grid view of an issue
    with 1 sequence: not once per credit or per creator. Each sequence
    has two credits of two credit types by two creators with a
    portrait, so that each kind of read would grow. Only the queries on
    the credit types and the images are counted, since the rest of the
    page still reads other data of each sequence.
    """
    one_issue, _ = _issue_of_portraits(1)
    five_issue, portraits = _issue_of_portraits(5)
    # first requests: the cropped copies of the portraits are made
    _page(client, one_issue, 'grid', GRID_TABLES)
    _page(client, five_issue, 'grid', GRID_TABLES)

    _, one_sequence = _page(client, one_issue, 'grid', GRID_TABLES)
    content, five_sequences = _page(client, five_issue, 'grid',
                                    GRID_TABLES)

    for portrait in portraits:
        shown = Image.objects.get(pk=portrait.pk)
        assert 'src="%s"' % shown.cropped_face_url in content
    assert five_sequences == one_sequence


def test_the_grid_view_reads_no_credits_of_hidden_sequences(client):
    """The grid view does not read the credit types and the portraits of
    a sequence it does not show, here an advertisement, which the page
    hides from a visitor without a setting of its own."""
    issue = _issue()
    _story(issue, 1)
    StoryCredit.objects.create(
        creator=_creator('Hidden Example'),
        story=_story(issue, 2, type_id=STORY_TYPES['ad']),
        credit_type=_credit_type('pencils'))

    content, read = _page(client, issue, 'grid',
                          ('FROM `gcd_credit_type`',
                           '`gcd_image`.`type_id` = %d' % PORTRAIT))

    assert 'Hidden Example' not in content
    assert read == 0


def test_the_cards_of_one_credit_type_follow_the_order_of_entry():
    """The cards of two pencils credits stand in the order in which the
    credits were entered, whatever the order in which the page loaded
    them: the database promises none."""
    story = _story(_issue(), 1)
    credits = [StoryCredit.objects.create(
        creator=_creator('Example %d' % number), story=story,
        credit_type=_credit_type('pencils')) for number in (1, 2)]
    [loaded] = Story.objects.filter(pk=story.pk).prefetch_related(
        Prefetch('credits', queryset=StoryCredit.objects.order_by('-id')))
    assert list(loaded.credits.all()) == credits[::-1]

    assert list(loaded.creator_credits.values()) == credits


def _card_image(content, name):
    """Return the address of the image on the grid card of name."""
    grid = content[content.index('flex flex-wrap gap-x-2'):]
    cards = grid.split('min-w-[120px]')[1:]
    [card] = [card for card in cards if '>%s</a>' % name in card]
    return re.search(r'<img [^>]*src="([^"]*)"', card).group(1)


def test_the_grid_view_shows_the_portrait_of_each_creator(
        client, media_root):
    """
    Each card of the grid view shows the cropped portrait of its creator;
    a creator whose portrait is deleted, or who has only a sample scan,
    shows the site's avatar instead.
    """
    issue = _issue()
    story = _story(issue, 1)
    names = {}
    for label in ('Portrait', 'Deleted Portrait', 'Sample Scan'):
        names[label] = _creator('%s Example' % label)
        StoryCredit.objects.create(creator=names[label], story=story,
                                   credit_type=_credit_type('pencils'))
    portrait = _image(names['Portrait'].creator, PORTRAIT)
    _image(names['Deleted Portrait'].creator, PORTRAIT, deleted=True)
    _image(names['Sample Scan'].creator, SAMPLE_SCAN)

    content, _ = _page(client, issue, 'grid', ())

    assert _card_image(content, 'Portrait Example') == \
        Image.objects.get(pk=portrait.pk).cropped_face_url
    assert _card_image(content, 'Deleted Portrait Example') == \
        static('img/avatar.png')
    assert _card_image(content, 'Sample Scan Example') == \
        static('img/avatar.png')


def test_the_grid_view_links_a_sourced_credit_to_its_source(client):
    """
    The card of a sourced credit in the grid view of the issue page shows
    "(sourced)" as a link with the id of the credit, not the text of the
    source; the link opens the source of that credit.
    """
    issue = _issue()
    credit = StoryCredit.objects.create(
        creator=_creator('Sourced Example'), story=_story(issue, 1),
        credit_type=_credit_type('pencils'), is_sourced=True,
        sourced_by='Letter from the artist')

    content, _ = _page(client, issue, 'grid', ())

    grid = content[content.index('flex flex-wrap gap-x-2'):]
    [card] = grid.split('min-w-[120px]')[1:]
    [link] = re.findall(r'<a hx-get="([^"]*)"[^>]*>\(sourced\)</a>', card)
    assert link == '/credit/%d/source/' % credit.id
    assert '(sourced:' not in card
    source = client.get(link)
    assert source.status_code == 200
    assert 'Sourced Example' in source.content.decode()
    assert 'Letter from the artist' in source.content.decode()


def _variant_with_own_cover(credits, name_type=None):
    """
    Create a variant with its own cover (variant_cover_status 3) of an
    issue with a cover; the cover of the variant has credits credits by
    creators with a non-Latin official name of the name type name_type
    (none when not given) and a Latin name. Return the variant and the
    texts the credits show.
    """
    base = _issue()
    _story(base, 0, type_id=STORY_TYPES['cover'])
    variant = Issue.objects.create(
        number='1', series=base.series, sort_code=1,
        publication_date='1990', key_date='1990-01-00',
        variant_of=base, variant_name='Variant Example',
        variant_cover_status=3)
    cover = _story(variant, 0, type_id=STORY_TYPES['cover'])
    texts = []
    for number in range(1, credits + 1):
        native = '%s%d' % (NATIVE, number)
        latin = 'Latin Example %d' % number
        StoryCredit.objects.create(
            creator=_creator(native, script=_japanese(), latin=latin,
                             name_type=name_type),
            story=cover, credit_type=_credit_type('pencils'))
        texts.append('%s [%s]</a>' % (native, latin))
    return variant, texts


@pytest.mark.parametrize('display, tables', [
    ('list', ('gcd_creator_name_detail',)),
    ('grid', ('gcd_creator_name_detail',) + GRID_TABLES)])
def test_the_cover_of_a_variant_reads_the_latin_names_at_once(
        client, display, tables):
    """
    The own cover of a variant with 3 credits under a non-Latin official
    name reads the creator names, their Latin names and, in the grid
    view, the credit types and portraits in as many queries as with 1
    credit, as the sequences of the issue do; the credits show
    "native [Latin]".
    """
    one_variant, _ = _variant_with_own_cover(1)
    three_variant, texts = _variant_with_own_cover(3)
    _page(client, one_variant, display, tables)
    _page(client, three_variant, display, tables)

    _, one_credit = _page(client, one_variant, display, tables)
    content, three_credits = _page(client, three_variant, display, tables)

    for text in texts:
        assert text in content
    assert three_credits == one_credit


@pytest.mark.parametrize('display', ['list', 'grid'])
def test_the_cover_of_a_variant_reads_the_name_types_at_once(
        client, display):
    """
    The own cover of a variant with 3 credits under official names that
    have a name type reads the name types in as many queries as with 1
    credit, as the sequences of the issue do: the credits show "house
    name" or "joint name" from the type of the name (CreatorNameDetail.
    display_credit). The test name type is neither of those, so that the
    credits show only "native [Latin]" and nothing else is read for them.
    """
    name_type = NameType.objects.create(type='Test Name Type')
    one_variant, _ = _variant_with_own_cover(1, name_type)
    three_variant, texts = _variant_with_own_cover(3, name_type)
    tables = ('gcd_name_type',)
    _page(client, one_variant, display, tables)
    _page(client, three_variant, display, tables)

    _, one_credit = _page(client, one_variant, display, tables)
    content, three_credits = _page(client, three_variant, display, tables)

    for text in texts:
        assert text in content
    assert three_credits == one_credit


def test_the_list_view_reads_no_credit_types_and_no_portraits(
        client, media_root):
    """
    The list view shows no cards: it reads no credit types and no
    portraits of the creators, so it runs as many queries on these tables
    for an issue whose sequences have credits by creators with a portrait
    as for an issue whose sequences have no credits. Only the grid view
    reads them (test above).
    """
    with_credits, _ = _issue_of_portraits(2)
    without_credits = _issue()
    for number in (1, 2):
        _story(without_credits, number)
    _page(client, with_credits, 'list', GRID_TABLES)
    _page(client, without_credits, 'list', GRID_TABLES)

    content, credited = _page(client, with_credits, 'list', GRID_TABLES)
    _, uncredited = _page(client, without_credits, 'list', GRID_TABLES)

    assert 'Script Example 1' in content
    assert credited == uncredited
