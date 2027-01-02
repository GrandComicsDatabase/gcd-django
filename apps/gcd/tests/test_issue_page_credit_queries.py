# -*- coding: utf-8 -*-
"""
The issue page runs as many queries for a sequence of 50 credits as for a
sequence of one, for signed credits, for credits under a name that is
not the official one and for credits under a ghost, house, joint or studio
name with a relation to the creator it stands for, and still shows these
credits as before. The same holds for the credits of the issue itself
(the Editing credits shown above the sequences).
"""
import io
import re
from decimal import Decimal

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image as PillowImage

from apps.gcd.models import (CreditType, Issue, IssueCredit, Publisher,
                             Series, Story, StoryCredit, StoryType)
from apps.gcd.models.creator import (NAME_TYPES, Creator,
                                     CreatorNameDetail, CreatorRelation,
                                     CreatorSignature, NameType,
                                     RelationType)
from apps.gcd.models.image import Image, ImageType
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Date, Language, Script

RELATION_KINDS = ['ghost', 'house', 'joint', 'studio']
KINDS = ['signed', 'other_name', 'other_script'] + RELATION_KINDS


@pytest.fixture
def sequence(db):
    """
    Return a comic story of an issue of a comics series, with no credits
    yet, and what the credits of the tests share.
    """
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Q'})[0]
    language = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Q'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1950)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1950,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True)
    issue = Issue.objects.create(number='1', series=series, sort_code=1,
                                 key_date='1950-01-00')
    story_type = StoryType.objects.get_or_create(
        id=STORY_TYPES['comic story'],
        defaults={'name': 'comic story', 'sort_code': 19})[0]
    story = Story.objects.create(
        issue=issue, sequence_number=1, type=story_type,
        page_count=Decimal(10), title='Test Story')
    latin = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    cyrillic = Script.objects.get_or_create(
        code='Cyrl', defaults={'number': 220, 'name': 'Cyrillic'})[0]
    return {
      'story': story, 'latin': latin, 'cyrillic': cyrillic,
      'name_type': NameType.objects.create(type='Test Name Type'),
      'relation_type': RelationType.objects.create(
        type='Test Relation', reverse_type='Test Relation'),
      'pencils': CreditType.objects.get_or_create(
        id=2, defaults={'name': 'pencils', 'sort_code': 10})[0]}


def _creator(sequence, name):
    """Create a creator with name as its official name and return it."""
    creator = Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        name=name, creator=creator, in_script=sequence['latin'],
        is_official_name=True, type=sequence['name_type'])
    return creator


def _add_credits(sequence, kind, first, last, story=None):
    """
    Add to the sequence, or to story if given, the pencils credits first
    to last - 1 of kind, each by a creator of its own:
    - signed: under the official name, signed with a signature that has
      a scan;
    - other_name: uncredited, under a name that is not the official one,
      in the script of the official name;
    - other_script: uncredited, under a name that is not the official
      one, in another script than the official name;
    - ghost, house, joint or studio: uncredited, under a name of that
      type, linked by a relation to the creator Name Owner kind n it
      stands for.
    """
    for n in range(first, last):
        creator = _creator(sequence, 'Pencils Artist %s %d' % (kind, n))
        fields = {}
        if kind == 'signed':
            name = creator.creator_names.get()
            signature = CreatorSignature.objects.create(
                name='Artist Signature %d' % n, creator=creator, notes='')
            Image.objects.create(
                content_type=ContentType.objects.get_for_model(signature),
                object_id=signature.id, type_id=7, image_file='')
            fields = {'is_signed': True, 'signature': signature}
        elif kind in RELATION_KINDS:
            name = CreatorNameDetail.objects.create(
                name='Artist Alias %s %d' % (kind, n), creator=creator,
                is_official_name=False, type_id=NAME_TYPES[kind],
                in_script=sequence['latin'])
            relation = CreatorRelation.objects.create(
                from_creator=creator, notes='',
                to_creator=_creator(sequence, 'Name Owner %s %d' % (kind, n)),
                relation_type=sequence['relation_type'])
            relation.creator_name.add(name)
        else:
            name = CreatorNameDetail.objects.create(
                name='Artist Alias %s %d' % (kind, n), creator=creator,
                is_official_name=False, type=sequence['name_type'],
                in_script=sequence['cyrillic' if kind == 'other_script'
                                   else 'latin'])
        StoryCredit.objects.create(creator=name,
                                   story=story or sequence['story'],
                                   credit_type=sequence['pencils'],
                                   **fields)


def _get(client, sequence, issue=None):
    """
    Return the issue page of the sequence, or of issue if given, and the
    queries it ran.
    """
    issue_id = issue.id if issue else sequence['story'].issue_id
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue',
                                      kwargs={'issue_id': issue_id}))
    assert response.status_code == 200
    return response.content.decode(), len(queries)


@pytest.mark.parametrize('kind', KINDS)
def test_queries_do_not_grow_with_the_credits(client, sequence, kind):
    """
    The issue page runs as many queries with 50 credits of kind on a
    sequence as with 5 and with one.
    """
    _add_credits(sequence, kind, 0, 1)
    # The first request fills the caches of the process.
    _get(client, sequence)
    one = _get(client, sequence)[1]
    _add_credits(sequence, kind, 1, 5)
    five = _get(client, sequence)[1]
    _add_credits(sequence, kind, 5, 50)
    fifty = _get(client, sequence)[1]

    assert [one, five, fifty] == [one, one, one]


def test_variant_cover_sequence_queries_do_not_grow(client, sequence):
    """
    The page of a variant with its own cover runs as many queries with 50
    signed credits on its cover sequence as with 5 and with one.
    """
    base = sequence['story'].issue
    variant = Issue.objects.create(
        number='1', series=base.series, sort_code=2, key_date='1950-01-00',
        variant_of=base, variant_name='Test Variant', variant_cover_status=3)
    cover_type = StoryType.objects.get_or_create(
        id=STORY_TYPES['cover'], defaults={'name': 'cover', 'sort_code': 6})[0]
    cover = Story.objects.create(
        issue=variant, sequence_number=0, type=cover_type,
        page_count=Decimal(1), title='Test Variant Cover')
    _add_credits(sequence, 'signed', 0, 1, story=cover)
    # The first request fills the caches of the process.
    _get(client, sequence, variant)
    one = _get(client, sequence, variant)[1]
    _add_credits(sequence, 'signed', 1, 5, story=cover)
    five = _get(client, sequence, variant)[1]
    _add_credits(sequence, 'signed', 5, 50, story=cover)
    html, fifty = _get(client, sequence, variant)

    assert '>Artist Signature 49' in html
    assert [one, five, fifty] == [one, one, one]


def _grid_name_reads(client, sequence):
    """
    Return the grid view of the issue page of the sequence and the number
    of its queries that read FROM the tables of creator names or creator
    relations (a JOIN of these tables does not count).
    """
    url = reverse('show_issue',
                  kwargs={'issue_id': sequence['story'].issue_id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url + '?display=grid')
    assert response.status_code == 200
    reads = [query['sql'] for query in queries.captured_queries
             if re.search(r'\bFROM `(gcd_creator_relation|'
                          r'gcd_creator_name_detail)`', query['sql'])]
    return response.content.decode(), len(reads)


def test_grid_view_does_not_read_names_again_for_each_sequence(client,
                                                                sequence):
    """
    The grid view of the issue page reads the creator names and the
    creator relations as often with 5 sequences as with one. Each
    sequence has one pencils credit under the official name of its own
    creator, with no relation: such a credit needs no name read to be
    shown, so a name read that grows with the sequences is the page's
    own prefetch of the credits run again for each sequence. The issue
    page loads these names once (speed rule: queries constant in the
    items).
    """
    StoryCredit.objects.create(
        creator=_creator(sequence, 'Grid Artist 1').creator_names.get(),
        story=sequence['story'], credit_type=sequence['pencils'])
    # The first request fills the caches of the process.
    _grid_name_reads(client, sequence)
    one = _grid_name_reads(client, sequence)[1]
    for number in range(2, 6):
        story = Story.objects.create(
            issue=sequence['story'].issue, sequence_number=number,
            type=sequence['story'].type, page_count=Decimal(10),
            title='Test Story %d' % number)
        StoryCredit.objects.create(
            creator=_creator(sequence,
                             'Grid Artist %d' % number).creator_names.get(),
            story=story, credit_type=sequence['pencils'])
    html, five = _grid_name_reads(client, sequence)

    assert '>Grid Artist 5</a>' in html
    assert five == one


def test_signed_credit_shows_its_signature(client, sequence):
    """
    A signed credit shows its creator and the signature, linked to the
    signature page.
    """
    _add_credits(sequence, 'signed', 0, 1)
    signature = CreatorSignature.objects.get()

    html = _get(client, sequence)[0]

    assert '>Pencils Artist signed 0</a> (signed as <a href="%s"' % \
        signature.get_absolute_url() in html
    assert '>Artist Signature 0' in html


def test_credit_under_other_name_shows_the_official_name(client, sequence):
    """
    An uncredited credit under another name in the script of the official
    name shows only the official name.
    """
    _add_credits(sequence, 'other_name', 0, 1)

    html = _get(client, sequence)[0]

    assert '>Pencils Artist other_name 0</a>' in html
    assert 'Artist Alias other_name 0' not in html


@pytest.mark.parametrize('kind', RELATION_KINDS)
def test_relation_credit_shows_as_elsewhere(client, sequence, kind):
    """
    A credit under a ghost, house, joint or studio name with a relation
    shows the creator it stands for, as the credit shows on the pages
    that read its name and relation from the database.
    """
    _add_credits(sequence, kind, 0, 1)
    credit = StoryCredit.objects.get()
    expected = credit.creator.display_credit(credit)

    html = _get(client, sequence)[0]

    assert 'Name Owner %s 0' % kind in expected
    assert expected in html


def test_house_credit_skips_a_deleted_name_of_the_creator(client, sequence):
    """
    A credit under a house name shows the name of the creator behind the
    house name that matches the house name, as display_credit picks it.
    A deleted name of that creator does not count: with the only match
    deleted, the credit shows the official name of that creator, as for
    a house name with no match (relations_for_credit loads only the names
    that are not deleted).
    """
    _add_credits(sequence, 'house', 0, 1)
    owner = Creator.objects.get(gcd_official_name='Name Owner house 0')
    CreatorNameDetail.objects.create(
        name='Artist Alias house 0', creator=owner, deleted=True,
        is_official_name=False, type=sequence['name_type'],
        in_script=sequence['latin'])

    html = _get(client, sequence)[0]

    assert '(under house name <a href="%s">Name Owner house 0</a>)' \
        % owner.get_absolute_url() in html
    assert 'Artist Alias house 0' not in html


@pytest.mark.parametrize('match', ['ARTIST ALIAS HOUSE 0',
                                   'Artist Al\xedas house 0'])
def test_house_credit_matches_a_name_without_case_or_accents(
        client, sequence, match):
    """
    A credit under a house name shows the name of the creator behind the
    house name that matches the house name when the two differ only in
    case or accents, as the database query of display_credit matched it
    with the case and accent insensitive collation of the name column
    (utf8mb4_0900_ai_ci in the GCD data dump).
    """
    _add_credits(sequence, 'house', 0, 1)
    owner = Creator.objects.get(gcd_official_name='Name Owner house 0')
    matching = CreatorNameDetail.objects.create(
        name=match, creator=owner, is_official_name=False,
        type=sequence['name_type'], in_script=sequence['latin'])

    html = _get(client, sequence)[0]

    assert '(under house name <a href="%s">%s</a>)' \
        % (matching.get_absolute_url(), match) in html


@pytest.mark.parametrize('house, match', [
  ('S\u00f8ren \u0141ukasz', 'Soren Lukasz'),
  ('Ragne N\u00e6ss Man\u0153uvre', 'Ragne Naess Manoeuvre'),
  ('\u0110or\u0111e \u0126al', 'Dorde Hal'),
  ('Ei\u00f0ur \u00d0an', 'Eidur Dan'),
  ('\u4e45\u5bff\u5ddd\u306a\u308b\u304a',
   '\u4e45\u5bff\u5ddd\u30ca\u30eb\u30aa'),
  ('Jean Roba\u200e', 'Jean Roba')])
def test_house_credit_matches_a_name_with_letters_the_collation_folds(
        client, sequence, house, match):
    """
    A credit under a house name shows the name of the creator behind the
    house name that the collation of the name column (utf8mb4_0900_ai_ci)
    finds equal to the house name, also where the two differ in letters
    that have no accent to remove: o and l with a stroke, d and h with a
    bar, the letter eth, the ligatures ae and oe, hiragana against
    katakana, and a left to right mark. The GCD data has names of one
    creator that differ in all of these ways but d and h with a bar and
    eth. These three letters are in the test because the collation finds
    them equal to d and h.
    """
    _add_credits(sequence, 'house', 0, 1)
    CreatorNameDetail.objects.filter(name='Artist Alias house 0')\
        .update(name=house)
    owner = Creator.objects.get(gcd_official_name='Name Owner house 0')
    matching = CreatorNameDetail.objects.create(
        name=match, creator=owner, is_official_name=False,
        type=sequence['name_type'], in_script=sequence['latin'])

    html = _get(client, sequence)[0]

    assert '(under house name <a href="%s">%s</a>)' \
        % (matching.get_absolute_url(), match) in html


def test_credit_in_other_script_shows_both_names(client, sequence):
    """
    An uncredited credit under a name in another script than the official
    name shows the official name and, after it, the name used.
    """
    _add_credits(sequence, 'other_script', 0, 1)
    creator = Creator.objects.get()

    html = _get(client, sequence)[0]

    assert '>Pencils Artist other_script 0</a> (<a href="%s">' \
        'Artist Alias other_script 0</a>)' % creator.get_absolute_url() \
        in html


@pytest.fixture
def real_images(settings, tmp_path):
    """
    Keep the uploaded scans in a temporary folder and show the images on
    the pages, as the production site does.
    """
    settings.MEDIA_ROOT = str(tmp_path)
    settings.FAKE_IMAGES = False


def _scan(signature, deleted=False):
    """Upload a small JPEG as the scan of signature and return it."""
    data = io.BytesIO()
    PillowImage.new('RGB', (60, 20), 'white').save(data, 'JPEG')
    image = Image.objects.create(
        type=ImageType.objects.get(name='CreatorSignature'),
        content_type=ContentType.objects.get_for_model(signature),
        object_id=signature.id, deleted=deleted)
    image.image_file.save('%d.jpg' % image.id, ContentFile(data.getvalue()))
    return image


def test_signed_credit_shows_the_scan_of_its_signature(client, sequence,
                                                       real_images):
    """
    With the images shown, a signed credit shows the scan of its signature
    in a popup on its link; the scan of a deleted image does not show.
    """
    scans = []
    for n, deleted in [(0, False), (1, True)]:
        creator = _creator(sequence, 'Signing Artist %d' % n)
        signature = CreatorSignature.objects.create(
            name='Scanned Signature %d' % n, creator=creator, notes='')
        scans.append(_scan(signature, deleted=deleted))
        StoryCredit.objects.create(creator=creator.creator_names.get(),
                                   story=sequence['story'],
                                   credit_type=sequence['pencils'],
                                   is_signed=True, signature=signature)

    html = _get(client, sequence)[0]

    assert 'Scanned Signature 0<span class="image_popup' in html
    assert '<img src="%s"></span>' % scans[0].thumbnail_url in html
    assert '>Scanned Signature 1</a>' in html
    assert scans[1].thumbnail_url not in html


@pytest.mark.parametrize('variant', [False, True])
def test_issue_popup_does_not_read_the_credits(client, sequence, variant):
    """
    The popup of an issue (show_issue_modal) shows only the titles and
    features of the sequences, so it reads no credits, signatures or
    names of creators, also for a variant with its own cover sequence.
    """
    issue = sequence['story'].issue
    _add_credits(sequence, 'signed', 0, 2)
    _add_credits(sequence, 'house', 2, 4)
    if variant:
        issue = Issue.objects.create(
            number='1', series=issue.series, sort_code=2,
            key_date='1950-01-00', variant_of=issue,
            variant_name='Test Variant', variant_cover_status=3)
        cover_type = StoryType.objects.get_or_create(
            id=STORY_TYPES['cover'],
            defaults={'name': 'cover', 'sort_code': 6})[0]
        cover = Story.objects.create(
            issue=issue, sequence_number=0, type=cover_type,
            page_count=Decimal(1), title='Test Variant Cover')
        _add_credits(sequence, 'signed', 4, 6, story=cover)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue_modal',
                                      kwargs={'issue_id': issue.id}))

    assert response.status_code == 200
    html = response.content.decode()
    assert 'Test Story' in html
    if variant:
        assert 'Test Variant Cover' in html
    read = [query['sql'] for query in queries.captured_queries
            if 'gcd_story_credit' in query['sql'] or
            'gcd_creator' in query['sql']]
    assert read == []


ISSUE_KINDS = ['house', 'other_name', 'other_script', 'ghost']


def _add_issue_credits(sequence, kinds):
    """
    Add to the issue of the sequence an editing credit for each of kinds,
    each by a creator of its own and under a name that is not the official
    one, as _add_credits makes it for a story credit of that kind:
    - other_name: uncredited, in the script of the official name;
    - other_script: uncredited, in another script than the official name;
    - house or ghost: uncredited, a name of that type linked by a
      relation to the creator Editing Owner kind it stands for.
    """
    editing = CreditType.objects.get_or_create(
        id=6, defaults={'name': 'editing', 'sort_code': 60})[0]
    for kind in kinds:
        creator = _creator(sequence, 'Issue Editor %s' % kind)
        if kind in RELATION_KINDS:
            name = CreatorNameDetail.objects.create(
                name='Editor Alias %s' % kind, creator=creator,
                is_official_name=False, type_id=NAME_TYPES[kind],
                in_script=sequence['latin'])
            relation = CreatorRelation.objects.create(
                from_creator=creator, notes='',
                to_creator=_creator(sequence, 'Editing Owner %s' % kind),
                relation_type=sequence['relation_type'])
            relation.creator_name.add(name)
        else:
            name = CreatorNameDetail.objects.create(
                name='Editor Alias %s' % kind, creator=creator,
                is_official_name=False, type=sequence['name_type'],
                in_script=sequence['cyrillic' if kind == 'other_script'
                                   else 'latin'])
        IssueCredit.objects.create(creator=name,
                                   issue=sequence['story'].issue,
                                   credit_type=editing)


def test_issue_credit_queries_do_not_grow(client, sequence):
    """
    The issue page runs as many queries with four credits of the issue,
    under a house name with a relation, a name that is not the official
    one, a name in another script and a ghost name with a relation, as
    with the first of them alone. The first one has a relation, so that
    the page reads each kind of data (names, official names, relations
    and the names of the creators they lead to) with one credit too.
    """
    _add_issue_credits(sequence, ISSUE_KINDS[:1])
    # The first request fills the caches of the process.
    _get(client, sequence)
    one = _get(client, sequence)[1]
    _add_issue_credits(sequence, ISSUE_KINDS[1:])
    html, four = _get(client, sequence)

    for kind in ISSUE_KINDS:
        assert '>Issue Editor %s</a>' % kind in html
    assert four == one


def test_issue_credits_show_as_elsewhere(client, sequence):
    """
    Guard: each credit of the issue shows on the issue page with the text
    written out below, as display_credit shows a credit of that kind on
    the other pages: credited as, the name in another script, under house
    name and ghosted for, each creator linked to its own page.
    """
    _add_issue_credits(sequence, ISSUE_KINDS)
    IssueCredit.objects.filter(creator__name='Editor Alias other_name')\
        .update(is_credited=True, credited_as='Some Credited Name')

    html = _get(client, sequence)[0]

    def link(name, shown=None):
        """
        Return the link to the page of the creator whose official name is
        name, showing shown, or name when shown is not given.
        """
        creator = Creator.objects.get(gcd_official_name=name)
        return '<a href="%s">%s</a>' % (
            reverse('show_creator', kwargs={'creator_id': creator.id}),
            shown or name)

    expected = [
        '%s (under house name %s)' % (link('Issue Editor house'),
                                      link('Editing Owner house')),
        '%s (credited as Some Credited Name)'
        % link('Issue Editor other_name'),
        '%s (%s)' % (link('Issue Editor other_script'),
                     link('Issue Editor other_script',
                          'Editor Alias other_script')),
        '%s (ghosted for %s as Editor Alias ghost)'
        % (link('Issue Editor ghost'), link('Editing Owner ghost')),
    ]
    for text in expected:
        assert text in html
