# -*- coding: utf-8 -*-
"""
Credits on the pages show a non-Latin official name with the creator's
official name in Latin script after it, as "{native} [{Latin}]", to a
visitor whose browser asks for no language in the script of the official
name (issue #1240, policy consensus of 2026-03-16: "Pencils: <native
name> [<Latin name>]"). Here no Accept-Language header is sent, so the
visitor reads Latin script.

The official name in Latin script is, of the active names of the creator
itself in Latin script, the one marked "Official Name for Script" (the
maintainer on PR #1293: "We add in addition to the official name a
corresponding official name per script, e.g. for Japanese, Cyrillic,
Latin"), else one of the type of the official name, else a Common
Alternative Name (wiki page Creator_Names: "we shall require a Romanized
transcription of the name as a Common Alternative Name for all non-Latin
names"), and of several such names the one entered first (issue #1240:
"I'd recommend the 'earliest' one"). An unmarked pen name counts only
beside an official name that is a pen name (wiki page Name_Type: "any known
signature, alias, abbreviation, or collaboration").
The column Matched Search of the
search results shows the credits with links, so with the bracket too. The
search index, API v1, the issue export and the compare stay as stored, with
no bracket (S1039 design, first architect). The visitor's scripts and
the other scripts are tested in test_creator_script_names.py.
"""

import csv
import io
import json
import re
from html import unescape

import pytest
from django.contrib.auth.models import Permission, User
from django.core.management import call_command
from django.db import connection
from django.db.models import prefetch_related_objects
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django_tables2.paginators import LazyPaginator
from haystack.models import SearchResult

from apps.gcd.models import (CreditType, Issue, IssueCredit, Publisher,
                             Series, Story, StoryCredit, StoryType)
from apps.gcd.models.cover import CoverIssueStoryTable
from apps.gcd.models.creator import (Creator, CreatorNameDetail,
                                     CreatorRelation, CreatorSignature,
                                     NameType, RelationType)
from apps.gcd.search_indexes import StoryIndex
from apps.gcd.templatetags.credits import (search_creator_credit,
                                           show_creator_credit)
from apps.gcd.models.story import (CREDIT_TYPES, STORY_TYPES,
                                   HaystackMatchedStoryTable,
                                   MatchedSearchStoryTable)
from apps.oi.import_export import ISSUE_EDITING, PENCILS
from apps.stddata.models import Country, Date, Language, Script

pytestmark = pytest.mark.django_db

NATIVE = '漫画家'
LATIN = 'Latin Name'
COMMON_ALTERNATIVE = 11
PEN_NAME = 7
HOUSE_NAME = 5
GHOST_NAME = 12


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


def _name_type(type_id):
    """Return the name type with type_id, as the migrations load it."""
    return NameType.objects.get_or_create(
        id=type_id, defaults={'type': 'Test name type %d' % type_id})[0]


def _creator(official=NATIVE, official_script=None, names=()):
    """
    Create a creator with its official name in official_script (Japanese
    when not given) and the other names in names, each a tuple
    (name, script, type id or None, deleted). Return the official name.
    """
    official_script = official_script or _japanese()
    creator = Creator.objects.create(
        gcd_official_name=official, sort_name=official,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    official_name = CreatorNameDetail.objects.create(
        name=official, sort_name=official, creator=creator,
        is_official_name=True, in_script=official_script)
    for name, script, type_id, deleted in names:
        CreatorNameDetail.objects.create(
            name=name, sort_name=name, creator=creator, in_script=script,
            type=_name_type(type_id) if type_id else None, deleted=deleted)
    return official_name


def _name(official_name, name):
    """Return the name of the creator of official_name called name."""
    return official_name.creator.creator_names.get(name=name)


def _story():
    """Create a comic story in an issue of a comics series."""
    country = Country.objects.get_or_create(
        code='zl', defaults={'name': 'Testland L'})[0]
    language = Language.objects.get_or_create(
        code='zl', defaults={'name': 'Testish L'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1990,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1990')
    issue = Issue.objects.create(number='1', series=series, sort_code=0,
                                 publication_date='1990',
                                 key_date='1990-01-00')
    story_type = StoryType.objects.get_or_create(
        name='comic story', defaults={'sort_code': 19})[0]
    return Story.objects.create(issue=issue, sequence_number=1,
                                type=story_type, title='Test Story',
                                page_count=1)


def _credit(creator_name, story=None, **fields):
    """Create a pencils credit of creator_name on story."""
    credit_type = CreditType.objects.get_or_create(
        id=2, defaults={'name': 'pencils', 'sort_code': 2})[0]
    return StoryCredit.objects.create(
        creator=creator_name, story=story or _story(),
        credit_type=credit_type, **fields)


def _text(creator_name, **options):
    """Return the credit of creator_name as text, as the search index."""
    credit = _credit(creator_name)
    return str(creator_name.display_credit(credit, url=False, **options))


def _visible(credit_html):
    """Return the text a visitor reads in the HTML of a credit."""
    return unescape(re.sub(r'<[^>]+>', '', str(credit_html)))


def _shown(creator_name, **fields):
    """Return the text a visitor reads in the credit of creator_name on a
    page, with links, created with the credit fields given."""
    credit = _credit(creator_name, **fields)
    return _visible(creator_name.display_credit(credit, url=True))


def test_one_latin_name_follows_the_native_official_name():
    """The policy's own form: "<native name> [<Latin name>]", on a page.
    Source: the maintainer on PR #1293, the bracket shows on the pages
    by the visitor's browser languages (S1039 design)."""
    official = _creator(names=[(LATIN, _latin(), None, False)])

    assert _shown(official).startswith('%s [%s]' % (NATIVE, LATIN))


@pytest.mark.parametrize('type_id', [COMMON_ALTERNATIVE, 10])
def test_a_single_latin_alternative_or_birth_name_counts(type_id):
    """A single name in Latin script is the Latin name, as a common
    alternative name or a name at birth. Source: the maintainer on PR
    #1293, the bracket shows on the pages by the visitor's browser
    languages (S1039 design)."""
    official = _creator(names=[(LATIN, _latin(), type_id, False)])

    assert _shown(official).startswith('%s [%s]' % (NATIVE, LATIN))


def test_the_bracket_is_inside_the_link_and_escaped():
    """In HTML the Latin name is part of the link text, escaped."""
    official = _creator(names=[('Latin & <Co>', _latin(), None, False)])
    credit = _credit(official)

    html = str(official.display_credit(credit, url=True))

    link = '<a href="%s">%s [Latin &amp; &lt;Co&gt;]</a>' % (
        official.creator.get_absolute_url(), NATIVE)
    assert html.startswith(link)
    assert '<Co>' not in html


def test_of_two_latin_names_the_marked_one_is_shown():
    """
    With more Latin names the one marked "Official Name for Script" is
    shown, whatever its type. Source: the maintainer on PR #1293, "a
    corresponding official name per script, e.g. for Japanese, Cyrillic,
    Latin"; it replaces the Common Alternative Name rule (S1039 design).
    """
    official = _creator(names=[
        ('Pen Example', _latin(), COMMON_ALTERNATIVE, False),
        (LATIN, _latin(), PEN_NAME, False)])
    CreatorNameDetail.objects.filter(name=LATIN).update(
        is_script_official_name=True)

    text = _shown(official)

    assert text.startswith('%s [%s]' % (NATIVE, LATIN))
    assert 'Pen Example' not in text


@pytest.mark.parametrize('types, shown', [
    ((PEN_NAME, None), 'Second Example'),
    ((PEN_NAME, COMMON_ALTERNATIVE), 'Second Example'),
    ((COMMON_ALTERNATIVE, COMMON_ALTERNATIVE), 'First Example')])
def test_of_two_latin_names_none_marked_the_romanized_name_is_shown(
        types, shown):
    """
    Of two Latin names, none marked "Official Name for Script", a pen name
    entered first gives way to a name without a type, as the official name
    has none, and to a Common Alternative Name; of two Common Alternative
    Names the one entered first is in brackets. Sources: the wiki page
    Creator_Names, "we shall require a Romanized transcription of the name
    as a Common Alternative Name for all non-Latin names"; issue #1240,
    "I'd recommend the 'earliest' one."
    """
    official = _creator(names=[
        ('First Example', _latin(), types[0], False),
        ('Second Example', _latin(), types[1], False)])

    assert _shown(official) == '%s [%s]' % (NATIVE, shown)


def test_a_deleted_latin_name_is_not_counted():
    """One active and one deleted Latin name are one Latin name.
    Source: the maintainer on PR #1293, the bracket shows on the pages
    by the visitor's browser languages (S1039 design)."""
    official = _creator(names=[
        ('Deleted Example', _latin(), COMMON_ALTERNATIVE, True),
        (LATIN, _latin(), COMMON_ALTERNATIVE, False)])

    text = _shown(official)

    assert text.startswith('%s [%s]' % (NATIVE, LATIN))
    assert 'Deleted Example' not in text


def test_a_deleted_name_alone_gives_no_bracket():
    """A creator whose only Latin name is deleted has no Latin name.
    Source: the maintainer on PR #1293, the bracket shows on the pages
    by the visitor's browser languages (S1039 design)."""
    official = _creator(names=[(LATIN, _latin(), None, True)])

    assert _shown(official) == NATIVE


def test_without_latin_name_the_credit_is_unchanged():
    """A non-Latin official name with no Latin name stays as it is.
    Source: the maintainer on PR #1293, the bracket shows on the pages
    by the visitor's browser languages (S1039 design)."""
    official = _creator(names=[('別名', _japanese(), PEN_NAME, False)])

    assert _shown(official) == NATIVE


def test_the_uncertain_mark_follows_the_bracket():
    """An uncertain credit reads "native [Latin] ?".
    Source: the maintainer on PR #1293, the bracket shows on the pages
    by the visitor's browser languages (S1039 design)."""
    official = _creator(names=[(LATIN, _latin(), None, False)])

    text = _shown(official, uncertain=True)

    assert text.startswith('%s [%s] ?' % (NATIVE, LATIN))


def test_compare_shows_no_bracket():
    """Compare uses brackets for the disambiguation: no Latin name there."""
    official = _creator(names=[(LATIN, _latin(), None, False)])
    official.creator.disambiguation = 'Test Disambiguation'
    official.creator.save()
    credit = _credit(official)

    text = str(official.display_credit(credit, url=False, compare=True))

    assert text.startswith('%s [Test Disambiguation]' % NATIVE)
    assert LATIN not in text


def test_the_search_index_credit_shows_no_bracket():
    """
    The credit as the search index text (display_credit with search,
    which search_creator_credit calls) is as stored, with no bracket:
    the index is one for all visitors. Source: the S1039 design (first
    architect): only the texts with links read the visitor's scripts;
    the texts without links stay as on beta.
    """
    official = _creator(names=[(LATIN, _latin(), None, False)])
    credit = _credit(official)

    text = str(official.display_credit(credit, search=True))

    assert text == NATIVE


def test_the_bracket_shows_the_name_of_the_latin_name_not_its_sort_name():
    """The bracket holds the Latin name as written, "Name Surname", and
    not its sort form, "Surname, Name", which differs from it.
    Source: the maintainer on PR #1293, the bracket shows on the pages
    by the visitor's browser languages (S1039 design)."""
    official = _creator(names=[(LATIN, _latin(), None, False)])
    CreatorNameDetail.objects.filter(name=LATIN).update(
        sort_name='Name, Latin')

    text = _shown(official)

    assert text.startswith('%s [%s]' % (NATIVE, LATIN))
    assert 'Name, Latin' not in text


def test_a_credit_under_the_latin_name_shows_it_first():
    """
    A credit set to the official name in Latin script shows that name
    first, alone to a visitor who reads Latin script. Source: the
    maintainer on PR #1293, "You would see <Cyrillic name> [<Latin
    name>]" for a credit to the Cyrillic name; the S1039 design treats a
    credit set to the official name of its script like one set to the
    official name.
    """
    official = _creator(names=[
        (LATIN, _latin(), COMMON_ALTERNATIVE, False)])

    text = _shown(_name(official, LATIN))

    assert text == LATIN


def test_a_credit_under_another_native_name_shows_the_latin_name():
    """
    A credited non-Latin pen name, not the official name of its script,
    shows the official name with the Latin name in brackets, and
    "credited as" the pen name. Source: issue #1240, "we c/should also
    show the name in a script readable by the site visitor".
    """
    official = _creator(names=[(LATIN, _latin(), None, False),
                               ('別名', _japanese(), PEN_NAME, False)])

    text = _shown(_name(official, '別名'), is_credited=True)

    assert text == '%s [%s] (credited as 別名)' % (NATIVE, LATIN)


def test_a_house_name_shown_as_entered_gets_no_bracket():
    """A house name without a link to a creator shows the name as entered,
    not the official name: no Latin name after it."""
    official = _creator(names=[(LATIN, _latin(), None, False),
                               ('屋号', _japanese(), HOUSE_NAME, False)])
    house_name = _name(official, '屋号')

    assert _shown(house_name).startswith('屋号')
    assert LATIN not in _shown(house_name)


def test_a_latin_official_name_is_unchanged():
    """A creator with a Latin official name shows it alone."""
    official = _creator(official='Some Writer', official_script=_latin(),
                        names=[('Other Example', _latin(),
                                COMMON_ALTERNATIVE, False)])

    assert _shown(official) == 'Some Writer'


def test_a_native_name_of_a_latin_official_creator_on_a_page_and_as_text():
    """A credited credit set to the only Japanese name of a creator whose
    official name is in Latin shows that name on a page, with the
    official name in brackets (the maintainer on PR #1293: "You would see
    <Cyrillic name> [Stan Lee]"); without links, as in the search index,
    it reads as stored."""
    official = _creator(official='Some Writer', official_script=_latin(),
                        names=[('別名', _japanese(), COMMON_ALTERNATIVE,
                                False)])
    japanese = _name(official, '別名')
    credit = _credit(japanese, is_credited=True)

    text = str(japanese.display_credit(credit, url=False))

    assert text == 'Some Writer (credited as 別名)'
    assert _shown(japanese, is_credited=True) == \
        '別名 [Some Writer] (credited)'


def test_a_credit_as_text_reads_no_names():
    """A credited credit set to another name than the official one, as
    text without links (search index, API v1, export), runs no query for
    the names of the creator: only the pages show brackets."""
    official = _creator(names=[(LATIN, _latin(), None, False)])
    name = _name(official, LATIN)
    credit = _credit(name, is_credited=True)

    with CaptureQueriesContext(connection) as queries:
        text = str(name.display_credit(credit, url=False))

    assert text == '%s (credited as %s)' % (NATIVE, LATIN)
    assert not [query for query in queries.captured_queries
                if 'gcd_creator_name_detail' in query['sql']]


def test_the_printed_name_stays_beside_a_bracket_of_the_same_text():
    """A credit set to the native official name and printed under the Latin
    name keeps both texts: the bracket is the name to read, "credited as"
    says what the comic prints (wiki page Credits, "credited as")."""
    official = _creator(names=[(LATIN, _latin(), None, False)])

    text = _shown(official, is_credited=True, credited_as=LATIN)

    assert text == '%s [%s] (credited as %s)' % (NATIVE, LATIN, LATIN)


def test_a_latin_ghost_name_does_not_hide_the_latin_name():
    """
    A Latin ghost name, entered before another unmarked Latin name, is not
    in the brackets of a credit set to the official name; a credit set to
    it shows it and the creator it was ghosted for as on beta, with the
    Latin name of the ghost in brackets. Source: the wiki page Name_Type,
    a ghost name is the "name of a creator ghosted for", so it is no
    Latin name of the ghost itself and does not say who the ghost is.
    """
    official = _creator(names=[
        ('Ghost Example', _latin(), GHOST_NAME, False),
        (LATIN, _latin(), COMMON_ALTERNATIVE, False)])
    ghosted_for = _creator(official='Some Writer',
                           official_script=_latin()).creator
    relation = CreatorRelation.objects.create(
        from_creator=official.creator, to_creator=ghosted_for,
        relation_type=RelationType.objects.get_or_create(
            type='Test ghost of', reverse_type='Test ghosted by')[0])
    ghost_name = _name(official, 'Ghost Example')
    relation.creator_name.add(ghost_name)

    assert _shown(official) == '%s [%s]' % (NATIVE, LATIN)
    assert _shown(ghost_name) == \
        '%s [%s] (ghosted for Some Writer as Ghost Example)' % (
            NATIVE, LATIN)


def _issue_page(client, issue):
    """Return the issue page and the number of its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]))
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def test_the_issue_page_shows_the_latin_name(client):
    """A sequence credit on the issue page reads "native [Latin]"."""
    official = _creator(names=[(LATIN, _latin(), None, False)])
    story = _story()
    _credit(official, story=story)

    content, _ = _issue_page(client, story.issue)

    assert '%s [%s]</a>' % (NATIVE, LATIN) in content


def test_the_issue_page_reads_the_latin_names_in_constant_queries(client):
    """With 1 or 3 such credits the issue page runs as many queries: the
    Latin names are not read one credit at a time."""
    story = _story()
    first = _creator(names=[(LATIN, _latin(), None, False)])
    _credit(first, story=story)
    _issue_page(client, story.issue)
    content, one_credit = _issue_page(client, story.issue)
    assert '%s [%s]</a>' % (NATIVE, LATIN) in content

    for number in (2, 3):
        other = _creator(official='%s%d' % (NATIVE, number),
                         names=[('Latin Example %d' % number, _latin(),
                                 None, False)])
        _credit(other, story=story)
    content, three_credits = _issue_page(client, story.issue)

    shown = re.findall(r'%s\d? \[[^]]+\]</a>' % NATIVE, content)
    assert sorted(shown) == [
        '%s [%s]</a>' % (NATIVE, LATIN),
        '%s2 [Latin Example 2]</a>' % NATIVE,
        '%s3 [Latin Example 3]</a>' % NATIVE]
    assert three_credits == one_credit


def test_the_issue_page_skips_a_deleted_latin_name(client):
    """The page reads only the active Latin names: a deleted one beside
    the active one does not take it away."""
    official = _creator(names=[('Deleted Example', _latin(), None, True),
                               (LATIN, _latin(), None, False)])
    story = _story()
    _credit(official, story=story)

    content, _ = _issue_page(client, story.issue)

    assert '%s [%s]</a>' % (NATIVE, LATIN) in content


def _grid_page(client, issue):
    """Return the issue page in its grid view (?display=grid, a portrait
    and the credit of each creator) and the number of its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]),
                              {'display': 'grid'})
    assert response.status_code == 200
    return response.content.decode(), len(queries)


@pytest.mark.parametrize('credits', [1, 5])
def test_the_grid_view_reads_the_latin_names_at_once(client, credits):
    """
    The grid view of an issue whose credits show "native [Latin]" runs as
    many queries as the grid view of as many credits by creators with a
    Latin official name, which show no bracket: the Latin names are not
    read one credit at a time. Both sides have the same number of
    credits, as the grid view reads other data of each credit.
    """
    native_story = _story()
    latin_story = _story()
    expected = []
    for number in range(1, credits + 1):
        native = '%s%d' % (NATIVE, number)
        latin = 'Latin Example %d' % number
        _credit(_creator(official=native,
                         names=[(latin, _latin(), None, False)]),
                story=native_story)
        _credit(_creator(official='Latin Official %d' % number,
                         official_script=_latin()),
                story=latin_story)
        expected.append('%s [%s]</a>' % (native, latin))
    _grid_page(client, latin_story.issue)
    _grid_page(client, native_story.issue)

    _, latin_queries = _grid_page(client, latin_story.issue)
    content, native_queries = _grid_page(client, native_story.issue)

    grid = content[content.index('flex flex-wrap gap-x-2'):]
    for text in expected:
        assert text in grid
    assert native_queries == latin_queries


def _issue_of_sequences(sequences, latin_official):
    """
    Create an issue with sequences comic stories, each with one pencils
    credit under the official name of its own creator: a Latin official
    name, or a non-Latin one with a Latin name. Return the issue and the
    texts the credits show.
    """
    first = _story()
    texts = []
    for number in range(1, sequences + 1):
        if number == 1:
            story = first
        else:
            story = Story.objects.create(
                issue=first.issue, sequence_number=number,
                type=first.type, title='Test Story %d' % number,
                page_count=1)
        if latin_official:
            official = _creator(official='Latin Official %d' % number,
                                official_script=_latin())
            texts.append('Latin Official %d</a>' % number)
        else:
            native = '%s%d' % (NATIVE, number)
            latin = 'Latin Example %d' % number
            official = _creator(official=native,
                                names=[(latin, _latin(), None, False)])
            texts.append('%s [%s]</a>' % (native, latin))
        _credit(official, story=story)
    return first.issue, texts


def _grid_credit_queries(client, issue):
    """Return the grid view of issue and the number of its queries that
    read the story credits or the creator names."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]),
                              {'display': 'grid'})
    assert response.status_code == 200
    read = [query['sql'] for query in queries.captured_queries
            if 'gcd_story_credit' in query['sql'] or
            'gcd_creator_name_detail' in query['sql']]
    return response.content.decode(), len(read)


@pytest.mark.parametrize('latin_official', [True, False])
def test_the_grid_view_reads_the_credits_of_all_sequences_at_once(
        client, latin_official):
    """
    The grid view of an issue with 5 sequences reads the story credits
    and the creator names in as many queries as the grid view of an issue
    with 1 sequence: it uses the credits that the issue page loads with
    its sequences, and does not read them again for each sequence. The
    speed rule asks for queries constant in the items; on a large issue
    a query per sequence adds up to seconds. Both a Latin official name
    and a non-Latin one with its Latin name count, since the grid reads
    the Latin names too.
    """
    one_issue, one_texts = _issue_of_sequences(1, latin_official)
    five_issue, five_texts = _issue_of_sequences(5, latin_official)
    _grid_credit_queries(client, one_issue)
    _grid_credit_queries(client, five_issue)

    content, one_sequence = _grid_credit_queries(client, one_issue)
    grid = content[content.index('flex flex-wrap gap-x-2'):]
    assert one_texts[0] in grid
    content, five_sequences = _grid_credit_queries(client, five_issue)
    grid = content[content.index('flex flex-wrap gap-x-2'):]
    for text in five_texts:
        assert text in grid
    assert five_sequences == one_sequence


def _grid_of(client, issue):
    """Return the part of the grid view of issue from its first grid of
    creators on."""
    content, _ = _grid_page(client, issue)
    return content[content.index('flex flex-wrap gap-x-2'):]


def test_the_grid_view_leaves_out_a_deleted_credit(client):
    """The grid view shows the active credits of a sequence only, as
    beta's grid did: a deleted credit stays out."""
    story = _story()
    _credit(_creator(official='Active Example', official_script=_latin()),
            story=story)
    _credit(_creator(official='Deleted Example', official_script=_latin()),
            story=story, deleted=True)

    grid = _grid_of(client, story.issue)

    assert 'Active Example</a>' in grid
    assert 'Deleted Example' not in grid


def test_the_grid_view_orders_the_credits_by_credit_type(client):
    """The grid view lists the creators in the order of the credit types
    (script before pencils), as beta's grid did, also when the pencils
    credit was entered first."""
    story = _story()
    _credit(_creator(official='Pencils Example', official_script=_latin()),
            story=story)
    script = CreditType.objects.get_or_create(
        id=CREDIT_TYPES['script'],
        defaults={'name': 'script', 'sort_code': 1})[0]
    StoryCredit.objects.create(
        creator=_creator(official='Script Example',
                         official_script=_latin()),
        story=story, credit_type=script)
    assert script.sort_code < CreditType.objects.get(
        id=CREDIT_TYPES['pencils']).sort_code

    grid = _grid_of(client, story.issue)

    assert grid.index('Script Example</a>') < \
        grid.index('Pencils Example</a>')


def test_the_grid_view_orders_credits_of_one_type_as_entered(client):
    """Two pencils credits keep the order in which they were entered, as
    beta's grid did (credit type, then id: orders are unique). The
    creator entered later and the name later in the alphabet show
    first, so only the order of the credits decides."""
    story = _story()
    alpha = _creator(official='Alpha Example', official_script=_latin())
    zeta = _creator(official='Zeta Example', official_script=_latin())
    first = _credit(zeta, story=story)
    second = _credit(alpha, story=story)
    assert first.id < second.id

    grid = _grid_of(client, story.issue)

    assert grid.index('Zeta Example</a>') < grid.index('Alpha Example</a>')


def test_the_grid_leaves_the_loaded_credits_unchanged():
    """The grid view writes the credited-as text into the credit type of
    its own copies of the credits: the credits loaded with the issue keep
    it, since the rest of the page reads the same credits."""
    story = _story()
    _credit(_creator(names=[(LATIN, _latin(), None, False)]), story=story,
            credit_name='painted')
    _, (shown,) = story.issue.shown_stories()
    # as show_issue loads them
    prefetch_related_objects([shown], *Issue.story_credit_prefetches())

    grid_credits = list(shown.creator_credits.values())

    assert [credit.credit_type_name for credit in grid_credits] == [
        'pencils (painted)']
    assert [credit.credit_name for credit in shown.credits.all()] == [
        'painted']
    assert '(painted)' in str(
        shown.credits.all()[0].creator.display_credit(
            shown.credits.all()[0], url=False))


def test_the_grid_view_of_a_variant_shows_its_own_cover_credits(client):
    """A variant with its own cover shows the credits of that cover in
    the grid view, read for that one sequence, with the Latin name."""
    base_cover = _cover_story()
    variant = Issue.objects.create(
        number='1', series=base_cover.issue.series, sort_code=1,
        publication_date='1990', key_date='1990-01-00',
        variant_of=base_cover.issue, variant_name='Variant Example',
        variant_cover_status=3)
    variant_cover = Story.objects.create(
        issue=variant, sequence_number=0, type=base_cover.type,
        title='', page_count=1)
    _credit(_creator(names=[(LATIN, _latin(), None, False)]),
            story=variant_cover)

    grid = _grid_of(client, variant)

    assert '%s [%s]</a>' % (NATIVE, LATIN) in grid


def _three_credits(story):
    """Add credits of three creators with a non-Latin official name and a
    Latin name to story; return the texts the credits show."""
    texts = []
    for number in (1, 2, 3):
        native = '%s%d' % (NATIVE, number)
        latin = 'Latin Example %d' % number
        _credit(_creator(official=native,
                         names=[(latin, _latin(), None, False)]),
                story=story)
        texts.append('%s [%s]' % (native, latin))
    return texts


def _cover_story():
    """Create a cover sequence in an issue of a comics series."""
    story = _story()
    story.type = StoryType.objects.get_or_create(
        id=STORY_TYPES['cover'], defaults={'name': 'cover',
                                           'sort_code': 6})[0]
    story.sequence_number = 0
    story.save()
    return story


def _shown_without_queries(story):
    """Return the credits of the loaded story as a visitor reads them on a
    page, checking that showing them reads nothing more from the
    database. Source of the change from text without links: the S1039
    design, the bracket shows only on the pages."""
    with CaptureQueriesContext(connection) as queries:
        texts = sorted(_visible(credit.creator.display_credit(credit))
                       for credit in story.credits.all())
    assert len(queries) == 0
    return texts


def test_the_sequence_modal_reads_the_latin_names_at_once(client):
    """The sequence modal runs as many queries with 1 or 3 such credits."""
    story = _story()
    first = _creator(names=[(LATIN, _latin(), None, False)])
    _credit(first, story=story)
    url = reverse('show_story_modal', args=[story.pk])
    client.get(url)
    with CaptureQueriesContext(connection) as one_credit:
        content = client.get(url).content.decode()
    assert '%s [%s]</a>' % (NATIVE, LATIN) in content

    for number in (2, 3):
        _credit(_creator(official='%s%d' % (NATIVE, number),
                         names=[('Latin Example %d' % number, _latin(),
                                 None, False)]),
                story=story)
    with CaptureQueriesContext(connection) as three_credits:
        content = client.get(url).content.decode()

    assert '%s3 [Latin Example 3]</a>' % NATIVE in content
    assert len(three_credits) == len(one_credit)


def _names_read(queries):
    """Return the statements of queries that read the creator names."""
    return [query['sql'] for query in queries.captured_queries
            if 'FROM `gcd_creator_name_detail`' in
            query['sql'].replace('"', '`')]


def test_the_sequence_modal_reads_the_names_of_all_roles_at_once(client):
    """The sequence modal reads the creator names as often for a pencils
    credit alone as for one with inks and colors credits beside it."""
    story = _story()
    url = reverse('show_story_modal', args=[story.pk])
    reads = []
    for number, role in enumerate(('pencils', 'inks', 'colors')):
        credit = _credit(_creator(
            official='%s%d' % (NATIVE, number),
            names=[('Latin Example %d' % number, _latin(), None, False)]),
            story=story)
        credit.credit_type = CreditType.objects.get_or_create(
            id=CREDIT_TYPES[role], defaults={
                'name': role, 'sort_code': CREDIT_TYPES[role]})[0]
        credit.save()
        client.get(url)
        with CaptureQueriesContext(connection) as queries:
            content = client.get(url).content.decode()
        reads.append(len(_names_read(queries)))

    for number in range(3):
        assert '%s%d [Latin Example %d]</a>' % (NATIVE, number,
                                                number) in content
    assert reads == [reads[0]] * 3


def test_the_list_view_leaves_out_a_deleted_credit(client):
    """The list view of the issue page shows the active credits of a
    sequence only, as on beta: a deleted credit stays out."""
    story = _story()
    _credit(_creator(official='Active Example', official_script=_latin()),
            story=story)
    _credit(_creator(official='Deleted Example', official_script=_latin()),
            story=story, deleted=True)

    content, _ = _issue_page(client, story.issue)

    assert 'Active Example</a>' in content
    assert 'Deleted Example' not in content


def test_the_credits_of_a_role_as_text_read_no_names():
    """The credits of a role as text without links, of a sequence loaded
    with its credits and creators, run no query: a text shows no bracket,
    so it needs no other name of the creators."""
    story = _story()
    _three_credits(story)
    [loaded] = Story.objects.filter(pk=story.pk).prefetch_related(
        'credits__creator__creator', 'credits__creator__type')

    with CaptureQueriesContext(connection) as queries:
        text = show_creator_credit(loaded, 'pencils', url=False)

    assert text == '; '.join('%s%d' % (NATIVE, n) for n in (1, 2, 3))
    assert not queries.captured_queries


def test_the_cover_tables_bring_the_latin_names():
    """The credits the cover tables load come with the Latin names."""
    story = _cover_story()
    expected = _three_credits(story)

    [loaded] = Story.objects.filter(pk=story.pk).prefetch_related(
        CoverIssueStoryTable._credits())

    assert _shown_without_queries(loaded) == expected


def test_the_matched_credits_of_a_search_bring_the_latin_names():
    """The matched credits of a credit search show the Latin names with
    no query per credit."""
    story = _story()
    expected = _three_credits(story)
    table = HaystackMatchedStoryTable(
        [SearchResult('gcd', 'story', str(story.pk), score=1)],
        target='pencils')
    table.paginate(paginator_class=LazyPaginator, per_page=2, page=1)
    table.before_render(RequestFactory().get('/'))

    with CaptureQueriesContext(connection) as queries:
        [html] = [table.render_matched_search(row.record)
                  for row in table.paginated_rows]

    assert len(queries) == 0
    for text in expected:
        assert text + '</a>' in html


def _editing_credit(creator_name, issue):
    """Create an issue-level editing credit of creator_name on issue."""
    credit_type = CreditType.objects.get_or_create(
        id=6, defaults={'name': 'editing', 'sort_code': 6})[0]
    return IssueCredit.objects.create(creator=creator_name, issue=issue,
                                      credit_type=credit_type)


def test_the_issue_page_reads_the_editors_latin_names_at_once(client):
    """With 1 or 3 issue-level editing credits the issue page runs as many
    queries, and each editor shows "native [Latin]"."""
    issue = _story().issue
    _editing_credit(_creator(names=[(LATIN, _latin(), None, False)]),
                    issue)
    _issue_page(client, issue)
    content, one_credit = _issue_page(client, issue)
    assert '%s [%s]</a>' % (NATIVE, LATIN) in content

    for number in (2, 3):
        other = _creator(official='%s%d' % (NATIVE, number),
                         names=[('Latin Example %d' % number, _latin(),
                                 None, False)])
        _editing_credit(other, issue)
    content, three_credits = _issue_page(client, issue)

    for number in (2, 3):
        assert '%s%d [Latin Example %d]</a>' % (NATIVE, number,
                                                number) in content
    assert three_credits == one_credit


def test_the_matched_issue_editing_of_a_search_brings_the_latin_names():
    """The issue-level editing credits an editing search matches show the
    Latin names with no query per credit."""
    story = _story()
    expected = []
    for number in (1, 2, 3):
        native = '%s%d' % (NATIVE, number)
        latin = 'Latin Example %d' % number
        _editing_credit(_creator(official=native,
                                 names=[(latin, _latin(), None, False)]),
                        story.issue)
        expected.append('%s [%s]' % (native, latin))
    table = HaystackMatchedStoryTable(
        [SearchResult('gcd', 'story', str(story.pk), score=1)],
        target='editing_search:Latin Example')
    table.paginate(paginator_class=LazyPaginator, per_page=2, page=1)
    table.before_render(RequestFactory().get('/'))

    with CaptureQueriesContext(connection) as queries:
        [html] = [table.render_matched_search(row.record)
                  for row in table.paginated_rows]

    assert len(queries) == 0
    assert 'Issue Editing' in html
    for text in expected:
        assert text + '</a>' in html


def test_the_matched_story_editing_of_a_search_brings_the_latin_names():
    """
    An editing search matches the sequence-level editing credits too: the
    Matched Search column shows the editor of the sequence as "Story
    Editing" and that of the issue as "Issue Editing", each as "native
    [Latin]", with no query per credit (matched_credits_prefetches).
    """
    story = _story()
    editing = CreditType.objects.get_or_create(
        id=CREDIT_TYPES['editing'],
        defaults={'name': 'editing', 'sort_code': 6})[0]
    StoryCredit.objects.create(
        creator=_creator(official='%s1' % NATIVE,
                         names=[('Latin Example 1', _latin(), None,
                                 False)]),
        story=story, credit_type=editing)
    _editing_credit(_creator(official='%s2' % NATIVE,
                             names=[('Latin Example 2', _latin(), None,
                                     False)]),
                    story.issue)
    table = HaystackMatchedStoryTable(
        [SearchResult('gcd', 'story', str(story.pk), score=1)],
        target='editing_search:Latin Example')
    table.paginate(paginator_class=LazyPaginator, per_page=2, page=1)
    table.before_render(RequestFactory().get('/'))

    with CaptureQueriesContext(connection) as queries:
        [html] = [table.render_matched_search(row.record)
                  for row in table.paginated_rows]

    assert len(queries) == 0
    story_part, issue_part = html.split('Issue Editing')
    assert 'Story Editing' in story_part
    assert '%s1 [Latin Example 1]</a>' % NATIVE in story_part
    assert '%s2 [Latin Example 2]</a>' % NATIVE in issue_part


TYPED_NAME = 10


def _typed_editors(issue, first, last):
    """
    Add to issue the editing credits of the creators first to last, each
    with a typed non-Latin official name and a Latin name, as many
    editors are in the catalogue; return the texts the credits show.
    """
    texts = []
    for number in range(first, last + 1):
        native = '%s%d' % (NATIVE, number)
        latin = 'Latin Example %d' % number
        official = _creator(official=native,
                            names=[(latin, _latin(), None, False)])
        official.type = _name_type(TYPED_NAME)
        official.save()
        _editing_credit(official, issue)
        texts.append('%s [%s]</a>' % (native, latin))
    return texts


def test_the_issue_page_reads_typed_editors_in_constant_queries(client):
    """With 1, 5 or 50 editors whose official name has a type the issue
    page runs as many queries, and each editor shows "native [Latin]"."""
    issue = _story().issue
    expected = _typed_editors(issue, 1, 1)
    _issue_page(client, issue)
    counts = []
    for first, last in ((2, 5), (6, 50)):
        content, number = _issue_page(client, issue)
        counts.append(number)
        expected += _typed_editors(issue, first, last)
    content, number = _issue_page(client, issue)
    counts.append(number)

    for text in expected:
        assert text in content
    assert len(expected) == 50
    assert counts[0] == counts[1] == counts[2]


SEARCHED = 'Example Text'


def _matched_rows(rows):
    """
    Create rows stories, each in its own issue, with a pencils credit and
    an issue-level editing credit of creators with a typed non-Latin
    official name and a Latin name, and SEARCHED in the text credits a
    name search matches; return the stories and the texts each row shows.
    """
    stories = []
    texts = {}
    for number in range(rows):
        story = _story()
        story.pencils = SEARCHED
        story.save()
        story.issue.editing = SEARCHED
        story.issue.save()
        penciller = 'Latin Penciller %d' % number
        editor = 'Latin Editor %d' % number
        penciller_name = _creator(official='%sP%d' % (NATIVE, number),
                                  names=[(penciller, _latin(), None, False)])
        editor_name = _creator(official='%sE%d' % (NATIVE, number),
                               names=[(editor, _latin(), None, False)])
        for official in (penciller_name, editor_name):
            official.type = _name_type(TYPED_NAME)
            official.save()
        _credit(penciller_name, story=story)
        _editing_credit(editor_name, story.issue)
        stories.append(story)
        texts[story.pk] = ['%sP%d [%s]</a>' % (NATIVE, number, penciller),
                           '%sE%d [%s]</a>' % (NATIVE, number, editor)]
    return stories, texts


def _matched_search_queries(target, stories):
    """
    Return the cells of the Matched Search column of the stories, as the
    search by name without the search index shows them, and the number
    of queries that loading the page of rows and its cells runs.
    """
    things = Story.objects.filter(pk__in=[story.pk for story in stories])\
                          .select_related('issue__series', 'type')
    table = MatchedSearchStoryTable(things, target=target)
    table.paginate(per_page=100, page=1)
    with CaptureQueriesContext(connection) as queries:
        cells = {row.record.pk: table.render_matched_search(row.record)
                 for row in table.paginated_rows}
    return cells, len(queries)


@pytest.mark.parametrize('target', ['any:' + SEARCHED, 'pencils'])
def test_the_name_search_reads_the_credits_in_constant_queries(target):
    """The Matched Search column of a search by name without the search
    index runs as many queries with 1, 5 or 50 rows, and each row shows
    "native [Latin]" for the credits it matches."""
    counts = []
    for rows in (1, 5, 50):
        stories, texts = _matched_rows(rows)
        cells, number = _matched_search_queries(target, stories)
        counts.append(number)
        for pk, (pencils, editing) in texts.items():
            assert pencils in cells[pk]
            if target.startswith('any:'):
                assert editing in cells[pk]

    assert counts[0] == counts[1] == counts[2]


def _from(queries, *tables):
    """Return the statements of queries that read one of tables on its
    own, not joined to another."""
    return [query['sql'] for query in queries.captured_queries
            if any('FROM `%s`' % table in query['sql'] for table in tables)]


CREDIT_ROWS = ('gcd_creator', 'gcd_name_type', 'gcd_creator_signature')


def test_the_name_search_loads_only_the_credits_it_shows():
    """
    A search by name of any credit or by editor loads with each row the
    credits its Matched Search cell shows and no other: not the deleted
    ones, not those of another credit type; those of one row in the order
    in which they were entered. They come with their creators, name types
    and signatures, in no statement of their own.
    """
    [story], _ = _matched_rows(1)
    [pencils] = story.credits.all()
    pencils.is_signed = True
    pencils.signature = CreatorSignature.objects.create(
        name='Signature Example', creator=pencils.creator.creator)
    pencils.save()
    [editing] = story.issue.credits.all()
    editing_too = _editing_credit(_creator(official='Editor Example'),
                                  story.issue)
    _credit(pencils.creator, story=story, deleted=True)
    IssueCredit.objects.create(creator=editing.creator, issue=story.issue,
                               credit_type=editing.credit_type,
                               deleted=True)
    other = CreditType.objects.get_or_create(
        id=99, defaults={'name': 'other', 'sort_code': 99})[0]
    StoryCredit.objects.create(creator=pencils.creator, story=story,
                               credit_type=other)
    IssueCredit.objects.create(creator=editing.creator, issue=story.issue,
                               credit_type=other)
    table = MatchedSearchStoryTable(
        Story.objects.filter(pk=story.pk).select_related('issue__series',
                                                         'type'),
        target='any:' + SEARCHED)

    with CaptureQueriesContext(connection) as queries:
        [row] = table.rows
        cell = table.render_matched_search(row.record)

    assert 'Signature Example' in cell
    assert row.record._matched_search_credits == [pencils]
    assert row.record.issue._matched_search_credits == [editing,
                                                        editing_too]
    assert _from(queries, *CREDIT_ROWS) == []


def test_a_search_of_characters_reads_no_credits():
    """The Matched Search column of a search by character shows no credit,
    so its rows load none, and are not marked as rows whose credits are
    loaded (the credit tags would show those alone)."""
    [story], _ = _matched_rows(1)
    table = MatchedSearchStoryTable(Story.objects.filter(pk=story.pk),
                                    target='characters:' + SEARCHED)

    with CaptureQueriesContext(connection) as queries:
        [row] = table.rows

    assert row.record == story
    assert not hasattr(row.record, '_matched_search_credits')
    assert _from(queries, 'gcd_story_credit', 'gcd_issue_credit') == []


def test_the_issue_page_reads_the_editors_with_their_creators(client):
    """The issue-level credits of the issue page come with their creators
    and name types, in no statement of their own."""
    issue = _story().issue
    [text] = _typed_editors(issue, 1, 1)
    url = reverse('show_issue', args=[issue.pk])
    client.get(url)

    with CaptureQueriesContext(connection) as queries:
        content = client.get(url).content.decode()

    assert text in content
    assert _from(queries, 'gcd_creator', 'gcd_name_type') == []


@pytest.mark.parametrize('header, bracket', [('en', True), ('ja', False)])
def test_the_matched_search_column_follows_the_browser_languages(
        client, header, bracket):
    """
    On the page of a search by penciller name, the column Matched Search
    shows "native [Latin]" to a browser with no language in the script
    of the native name, the native name alone to a browser with such a
    language, and the page sends "Vary: Accept-Language". Source: the
    maintainer on PR #1293, the bracket follows the browser languages.
    The scripts get the ids of the site's fixture, which the scripts of
    the browser languages use (Script.PKS).
    """
    call_command('loaddata', 'script', verbosity=0)
    official = _creator(official_script=Script.objects.get(code='Jpan'),
                        names=[(LATIN, _latin(), None, False)])
    _credit(official)

    response = client.get(reverse('penciller_by_name', args=[NATIVE]),
                          HTTP_ACCEPT_LANGUAGE=header)

    assert response.status_code == 200
    content = response.content.decode()
    with_bracket = '%s [%s]</a>' % (NATIVE, LATIN)
    assert 'Matched Search' in content
    assert (with_bracket if bracket else '%s</a>' % NATIVE) in content
    assert (with_bracket in content) == bracket
    assert 'Accept-Language' in response.get('Vary', '')


def _credits_to_give_out():
    """
    Create an issue with a credited pencils credit and an issue-level
    editing credit of a creator with a non-Latin official name and a
    Latin name; return the issue.
    """
    official = _creator(names=[(LATIN, _latin(), None, False)])
    story = _story()
    _credit(official, story=story, is_credited=True)
    _editing_credit(official, story.issue)
    return story.issue


def _log_in(client, permission=None):
    """Log a new user in, with the indexer permission given."""
    user = User.objects.create_user('latin_name_tester')
    if permission:
        user.user_permissions.add(Permission.objects.get(
          codename=permission, content_type__app_label='indexer'))
    client.force_login(user)


def test_the_api_gives_the_credits_as_stored(client):
    """API v1 gives the names of the credits as stored, without the Latin
    name in brackets: a reader of the data compares them with the name
    records."""
    issue = _credits_to_give_out()
    _log_in(client)

    response = client.get('/api/issue/%d/?format=json' % issue.pk)

    assert response.status_code == 200
    data = json.loads(response.content.decode())
    assert data['editing'] == NATIVE
    assert data['story_set'][0]['pencils'] == '%s (credited)' % NATIVE


def _exported(client, issue, url_name):
    """Return the issue line and the sequence line of the issue export."""
    _log_in(client, permission='can_reserve')
    response = client.get(reverse(url_name, kwargs={'issue_id': issue.pk}))
    assert response.status_code == 200
    content = response.content.decode()
    if url_name == 'export_issue_csv':
        return list(csv.reader(io.StringIO(content)))
    return [line.split('\t') for line in content.split('\r\n') if line]


@pytest.mark.parametrize('url_name', ['export_issue', 'export_issue_csv'])
def test_the_issue_export_gives_the_credits_as_stored(client, url_name):
    """The issue export (TSV and CSV) gives the names as stored: imported
    again, a name in brackets would read as "[as pseudonym]" (wiki
    Credits)."""
    issue = _credits_to_give_out()

    issue_line, sequence_line = _exported(client, issue, url_name)

    assert issue_line[ISSUE_EDITING] == NATIVE
    assert sequence_line[PENCILS] == '%s (credited)' % NATIVE


def test_the_search_index_text_is_as_on_beta():
    """
    The credit text of the search index is as on beta, with no bracket:
    the index is one for all visitors. Source: the S1039 design (first
    architect): the texts without links stay as on beta.
    """
    official = _creator(names=[(LATIN, _latin(), None, False)])
    story = _story()
    _credit(official, story=story)

    texts = StoryIndex()._prepare_credit(story, 'pencils')

    assert texts == [NATIVE]


def test_the_search_index_document_is_as_on_beta():
    """
    The credit text of the search index document of a sequence (the
    story_text.txt template) is as on beta, with no bracket, as the
    credit fields. Source: the S1039 design (first architect): the texts
    without links stay as on beta.
    """
    official = _creator(names=[(LATIN, _latin(), None, False)])
    story = _story()
    _credit(official, story=story)

    text = search_creator_credit(story, 'pencils')

    assert text == NATIVE
