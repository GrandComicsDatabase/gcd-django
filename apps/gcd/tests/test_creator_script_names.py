# -*- coding: utf-8 -*-
"""
Credits in the visitor's script (the maintainer on PR #1293, issue #1240).

His two cases, with a placeholder for the Latin name of his example:
"You would see <Latin name> [<Cyrillic name>] if you access it with a
selected browser language that is in Cyrillic script, and no other
Latin-using language selected. You would see <Cyrillic name> [<Latin
name>] if you access it with a selected browser language that is not in
Cyrillic, and no other Cyrillic-using language selected."

The rule (S1039 design, first and second architects):
- the official name of a creator in a script is the official name when
  it is in that script; else, of the active names in it of the creator
  itself, not a ghost, house, joint, studio or misspelled name beside an
  official name of another type, the one marked "Official Name for
  Script", without a mark one of the type of the official name, else a
  Common Alternative Name (wiki page Creator_Names), and of several such
  names the one entered first (issue #1240, "I'd recommend the 'earliest'
  one"), but no unmarked pen name beside an official name that is none
  (wiki page Name_Type); else none;
- the visitor's scripts come from the Accept-Language header of the
  browser (ISO 15924 codes, the codes of the catalog's scripts);
- a credit set to the official name, or to the official name of its own
  script, shows that name first; any other shows the official name first
  and the chosen name after it, as on upstream/beta;
- a bracket follows the first name only when the visitor reads neither its
  script nor that of the name the credit is set to: the first official
  name in a script not yet shown, of the visitor's scripts, in browser
  order, of Latin script, and the creator's official name;
- every text without a link (API v1, the issue export, the search index,
  the compare) stays as on upstream/beta;
- the pages that read the visitor's scripts send "Vary: Accept-Language"
  and "Cache-Control: private" (third architect).
"""

import pytest
from django.core.management import call_command
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.urls import reverse

from apps.gcd.models import (CreditType, Issue, Publisher, Series, Story,
                             StoryCredit, StoryType)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.search_indexes import StoryIndex
from apps.gcd.templatetags.credits import search_creator_credit
from apps.stddata.models import Country, Date, Language, Script

pytestmark = pytest.mark.django_db

OFFICIAL = 'Some Writer'
CYRILLIC = 'Некий Автор'
CYRILLIC_OTHER = 'Другой Автор'
JAPANESE = '漫画家'
LATIN_OTHER = 'Other Writer'

# the pks of stddata/fixtures/script.yaml, loaded on the site
FIXTURE_PKS = {'Latn': 37, 'Cyrl': 14, 'Jpan': 31, 'Hang': 22, 'Hani': 23,
               'Hans': 25, 'Hant': 26, 'Grek': 18, 'Arab': 2, 'Hebr': 27,
               'Thai': 79}
LATN, CYRL, JPAN, HANG, HANI, HANS, HANT, GREK, ARAB, HEBR, THAI = (
    37, 14, 31, 22, 23, 25, 26, 18, 2, 27, 79)


@pytest.fixture
def scripts():
    """The scripts of the site, with the ids its fixture gives them, and
    no visitor's scripts left set after the test."""
    call_command('loaddata', 'script', verbosity=0)
    yield
    Script.deactivate_reader()


def _script(code):
    """Return the script with the ISO 15924 code."""
    return Script.objects.get(code=code)


def _creator(official, script, names=()):
    """
    Create a creator with the official name official in the script of
    the code script and the other names, each a tuple (name, script code,
    marked, deleted). Return the creator.
    """
    creator = Creator.objects.create(
        gcd_official_name=official, sort_name=official,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        name=official, sort_name=official, creator=creator,
        is_official_name=True, in_script=_script(script))
    for name, code, marked, deleted in names:
        extra = {'is_script_official_name': True} if marked else {}
        CreatorNameDetail.objects.create(
            name=name, sort_name=name, creator=creator,
            in_script=_script(code), deleted=deleted, **extra)
    return creator


def _name(creator, name):
    """Return the name record of the creator called name."""
    return creator.creator_names.get(name=name)


# Creator.script_official_name

def test_the_official_name_is_the_official_name_of_its_script(scripts):
    """In the script of the official name, the official name is it, also
    beside another unmarked name of that script."""
    creator = _creator(OFFICIAL, 'Latn',
                       [(LATIN_OTHER, 'Latn', False, False)])

    assert creator.script_official_name(LATN) == _name(creator, OFFICIAL)


def test_the_only_name_of_a_script_is_its_official_name(scripts):
    """An unmarked name alone in its script counts as marked."""
    creator = _creator(OFFICIAL, 'Latn', [(CYRILLIC, 'Cyrl', False, False)])

    assert creator.script_official_name(CYRL) == _name(creator, CYRILLIC)


def test_of_several_names_of_a_script_the_marked_one_counts(scripts):
    """Of two Cyrillic names, the marked one is the official name of the
    script, whichever was entered first."""
    creator = _creator(OFFICIAL, 'Latn', [
        (CYRILLIC, 'Cyrl', False, False),
        (CYRILLIC_OTHER, 'Cyrl', True, False)])

    assert creator.script_official_name(CYRL) == _name(creator,
                                                       CYRILLIC_OTHER)


@pytest.mark.parametrize('turned', [False, True])
def test_of_several_unmarked_names_the_first_entered_counts(scripts, turned):
    """Two Cyrillic names of the same type, none marked: the one entered
    first is the official name of the script (issue #1240), in whatever
    order the names are loaded."""
    creator = _creator(OFFICIAL, 'Latn', [
        (CYRILLIC, 'Cyrl', False, False),
        (CYRILLIC_OTHER, 'Cyrl', False, False)])
    creator.prefetched_active_names = sorted(
        creator.creator_names.all(), key=lambda name: name.id,
        reverse=turned)

    assert creator.script_official_name(CYRL) == _name(creator, CYRILLIC)


def test_of_two_marked_names_the_first_entered_counts(scripts):
    """The forms refuse two marked names of one script; if a creator has
    them all the same, of two of the same type the one entered first is
    chosen, also after an unmarked name."""
    creator = _creator(OFFICIAL, 'Latn', [
        ('Третий Автор', 'Cyrl', False, False),
        (CYRILLIC, 'Cyrl', True, False),
        (CYRILLIC_OTHER, 'Cyrl', True, False)])

    assert creator.script_official_name(CYRL) == _name(creator, CYRILLIC)


def test_a_script_without_names_gives_none(scripts):
    """A creator with no Japanese name has no official name in Japanese."""
    creator = _creator(OFFICIAL, 'Latn', [(CYRILLIC, 'Cyrl', False, False)])

    assert creator.script_official_name(JPAN) is None


def test_deleted_names_never_count(scripts):
    """A deleted marked name is no official name: the only active name of
    the script is; a deleted name alone gives none."""
    creator = _creator(OFFICIAL, 'Latn', [
        (CYRILLIC, 'Cyrl', True, True),
        (CYRILLIC_OTHER, 'Cyrl', False, False),
        (JAPANESE, 'Jpan', True, True)])

    assert creator.script_official_name(CYRL) == _name(creator,
                                                       CYRILLIC_OTHER)
    assert creator.script_official_name(JPAN) is None


def _loaded_creator(creator):
    """Return the creator of the only credit of a story, loaded with its
    active names as the pages load it."""
    story = _story()
    _credit(creator.creator_names.first(), story)
    [credit] = StoryCredit.objects.filter(story=story).prefetch_related(
        *CreatorNameDetail.credit_name_prefetches('creator'))
    return credit.creator.creator


@pytest.mark.parametrize('loaded', [True, False])
def test_the_names_are_read_from_their_own_table_alone(scripts, loaded):
    """The active names of a creator, loaded with the credits of a page
    or read for one creator, are read with no other table: their order
    means nothing here, and the default order of the names joins the
    creators and their birth dates."""
    creator = _latin_creator()

    with CaptureQueriesContext(connection) as queries:
        if loaded:
            creator = _loaded_creator(creator)
        assert creator.script_official_name(CYRL).name == CYRILLIC

    [names] = [query['sql'] for query in queries.captured_queries
               if 'FROM `gcd_creator_name_detail`' in query['sql'] and
               '`deleted`' in query['sql'].split('WHERE')[1]]
    assert 'JOIN' not in names


def test_the_official_name_is_found_among_the_loaded_names(scripts):
    """The official name of a creator loaded with its active names is the
    one marked so, also when another name was entered before it."""
    creator = _latin_creator()
    creator.creator_names.update(is_official_name=False)
    official = CreatorNameDetail.objects.create(
        name=LATIN_OTHER, sort_name=LATIN_OTHER, creator=creator,
        is_official_name=True, in_script=_script('Latn'))

    assert _loaded_creator(creator).official_creator_detail == official


def test_a_deleted_official_name_is_still_the_official_name(scripts):
    """The official name of a deleted creator, whose names are deleted
    with it, is found as on beta when the creator is loaded with its
    active names, none here."""
    creator = _latin_creator()
    creator.creator_names.update(deleted=True)

    loaded = _loaded_creator(creator)

    assert loaded.prefetched_active_names == []
    assert loaded.official_creator_detail == _name(creator, OFFICIAL)


# The visitor's scripts

def test_the_script_pks_are_those_of_the_site(scripts):
    """Script.PKS gives each code the id of its script on the site, and
    Latin is Script.LATIN_PK."""
    assert Script.PKS == FIXTURE_PKS
    for code, pk in Script.PKS.items():
        assert Script.objects.get(code=code).pk == pk
    assert Script.PKS['Latn'] == Script.LATIN_PK


@pytest.mark.parametrize('header, expected', [
    (None, [LATN]),
    ('', [LATN]),
    ('en', [LATN]),
    ('de-DE,de;q=0.9', [LATN]),
    ('hi', [LATN]),
    ('ru', [CYRL]),
    ('ru-RU', [CYRL]),
    ('ru, en', [CYRL, LATN]),
    ('en;q=0.5, ru', [CYRL, LATN]),
    ('en, ru;q=0.8, en-GB;q=0.7', [LATN, CYRL]),
    ('ba', [CYRL]), ('be', [CYRL]), ('bg', [CYRL]), ('cv', [CYRL]),
    ('kk', [CYRL]), ('ky', [CYRL]), ('mk', [CYRL]), ('mn', [CYRL]),
    ('tg', [CYRL]), ('tt', [CYRL]), ('uk', [CYRL]),
    ('sr', [CYRL]),
    ('sr-Latn', [LATN]),
    ('sr-Cyrl', [CYRL]),
    ('uz-Cyrl', [CYRL]),
    ('ja', [JPAN, HANI]),
    ('ja-JP', [JPAN, HANI]),
    ('ko', [HANG, HANI]),
    ('zh', [HANS, HANT, HANI]),
    ('zh-CN', [HANS, HANT, HANI]),
    ('zh-TW', [HANT, HANS, HANI]),
    ('zh-HK', [HANT, HANS, HANI]),
    ('zh-MO', [HANT, HANS, HANI]),
    ('yue', [HANT, HANS, HANI]),
    ('zh-Hant', [HANT, HANS, HANI]),
    ('zh-Hant-TW', [HANT, HANS, HANI]),
    ('zh-Hans', [HANS, HANT, HANI]),
    ('ja-Latn', [LATN]),
    ('ko-Kore-KR', [HANG, HANI]),
    ('ru-Xxxx', [LATN]),
    ('kk-CN', [ARAB]),
    ('el', [GREK]),
    ('ar', [ARAB]), ('fa', [ARAB]), ('ps', [ARAB]), ('ur', [ARAB]),
    ('ug', [ARAB]), ('sd', [ARAB]), ('ckb', [ARAB]),
    ('he', [HEBR]), ('iw', [HEBR]), ('yi', [HEBR]),
    ('th', [THAI]),
    ('hi-Deva', [LATN]),
    ('ja, ru, ja', [JPAN, HANI, CYRL]),
    ('*', [LATN]),
    ('ru;q=0', [LATN]),
    ('ru;q=0, en', [LATN]),
    ('*, ru', [CYRL]),
    ('a', [LATN]), ('x-y', [LATN]),
])
def test_the_scripts_of_the_browser_languages(scripts, header, expected):
    """
    The visitor's scripts from the Accept-Language header, in q order,
    without repeats: the script the language is mostly written in, by its
    region too, or that of its script subtag, with the scripts read
    beside it for Japanese, Korean and Chinese; a script not in
    Script.PKS and a malformed tag: Latin; '*' and q=0 left out, nothing
    left: Latin. Source: the likely subtags of Unicode (CLDR).
    """
    Script.activate_reader(header)

    assert Script.reader_script_pks() == expected


def test_the_scripts_are_marked_as_read_until_cleared(scripts):
    """
    The scripts are not read after the activation, read once asked for,
    and cleared by the deactivation, after which Latin is the default.
    """
    Script.activate_reader('ru')
    assert not Script.reader_scripts_read()

    assert Script.reader_script_pks() == [CYRL]
    assert Script.reader_scripts_read()

    Script.deactivate_reader()
    assert not Script.reader_scripts_read()
    assert Script.reader_script_pks() == [LATN]


def test_an_activation_starts_with_the_scripts_not_read(scripts):
    """The scripts of a new visitor are not marked as read, also when the
    thread still has the mark of an earlier visitor: only a page that
    reads them depends on Accept-Language."""
    Script.activate_reader('ru')
    Script.reader_script_pks()

    Script.activate_reader('en')

    assert not Script.reader_scripts_read()


# The issue page

def _story():
    """Create a comic story in an issue of a comics series."""
    country = Country.objects.get_or_create(
        code='zs', defaults={'name': 'Testland S'})[0]
    language = Language.objects.get_or_create(
        code='zs', defaults={'name': 'Testish S'})[0]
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


def _credit(creator_name, story, **fields):
    """Create a pencils credit of the name record on story."""
    credit_type = CreditType.objects.get_or_create(
        id=2, defaults={'name': 'pencils', 'sort_code': 2})[0]
    return StoryCredit.objects.create(creator=creator_name, story=story,
                                      credit_type=credit_type, **fields)


def _issue_page(client, creator, name, header=None, **fields):
    """
    Return the issue page of a story with a pencils credit set to the
    name of the creator, as a browser sends it with the Accept-Language
    header given (none when not given).
    """
    story = _story()
    _credit(_name(creator, name), story, **fields)
    extra = {'HTTP_ACCEPT_LANGUAGE': header} if header is not None else {}
    response = client.get(reverse('show_issue', args=[story.issue.pk]),
                          **extra)
    assert response.status_code == 200
    return response.content.decode()


def _latin_creator():
    """A creator with a Latin official name and one Cyrillic name."""
    return _creator(OFFICIAL, 'Latn', [(CYRILLIC, 'Cyrl', False, False)])


def test_a_cyrillic_reader_sees_the_cyrillic_name_in_brackets(scripts, client):
    """The maintainer's first case: the credit set to the Latin official
    name reads "<Latin> [<Cyrillic>]" to a reader of Russian alone."""
    content = _issue_page(client, _latin_creator(), OFFICIAL, 'ru')

    assert '%s [%s]</a>' % (OFFICIAL, CYRILLIC) in content


@pytest.mark.parametrize('header', ['en', 'ru, en', 'en, ru', None])
def test_a_latin_reader_sees_no_bracket(scripts, client, header):
    """The credit set to the Latin official name shows it alone to a
    reader with any language in Latin script, and with no header."""
    content = _issue_page(client, _latin_creator(), OFFICIAL, header)

    assert '%s</a>' % OFFICIAL in content
    assert CYRILLIC not in content


@pytest.mark.parametrize('header', ['en', 'de', None])
def test_a_latin_reader_sees_the_latin_name_in_brackets(
        scripts, client, header):
    """The maintainer's second case: the credit set to the Cyrillic name,
    the official name of its script, reads "<Cyrillic> [<Latin>]" to a
    reader with no Cyrillic language, and with no header."""
    content = _issue_page(client, _latin_creator(), CYRILLIC, header)

    assert '%s [%s]</a>' % (CYRILLIC, OFFICIAL) in content
    assert '%s</a> (' % OFFICIAL not in content


@pytest.mark.parametrize('header', ['ru', 'en, ru', 'bg'])
def test_a_cyrillic_reader_sees_the_cyrillic_credit_alone(
        scripts, client, header):
    """The credit set to the Cyrillic name shows it alone to a reader with
    a Cyrillic language, even beside a Latin one."""
    content = _issue_page(client, _latin_creator(), CYRILLIC, header)

    assert '%s</a>' % CYRILLIC in content
    assert OFFICIAL not in content


def test_a_credited_cyrillic_name_reads_credited(scripts, client):
    """A credited credit set to the Cyrillic name, the official name of its
    script, is treated as one set to the official name: "(credited)",
    not "(credited as ...)"."""
    content = _issue_page(client, _latin_creator(), CYRILLIC, 'en',
                          is_credited=True)

    assert '%s [%s]</a> (credited)' % (CYRILLIC, OFFICIAL) in content
    assert 'credited as' not in content


@pytest.mark.parametrize('name, shown', [
    (CYRILLIC, '%s [%s]</a> (credited, signed)' % (CYRILLIC, OFFICIAL)),
    (LATIN_OTHER, '%s</a>) (signed)' % LATIN_OTHER),
])
def test_a_signed_credit_reads_credited_under_an_official_name_only(
        scripts, client, name, shown):
    """A credited and signed credit set to the official name of its script
    reads "(credited, signed)", as one set to the official name does; set
    to another name of the creator it does not, as on beta."""
    creator = _creator(OFFICIAL, 'Latn', [
        (CYRILLIC, 'Cyrl', False, False),
        (LATIN_OTHER, 'Latn', False, False)])

    content = _issue_page(client, creator, name, 'en', is_credited=True,
                          is_signed=True)

    assert shown in content
    assert ('(credited, signed)' in content) == (name == CYRILLIC)


def _japanese_creator(latin_names=((OFFICIAL, False),), cyrillic=False):
    """A creator with a Japanese official name, the Latin names given,
    each a tuple (name, marked), and a Cyrillic name if asked."""
    names = [(name, 'Latn', marked, False) for name, marked in latin_names]
    if cyrillic:
        names.append((CYRILLIC, 'Cyrl', False, False))
    return _creator(JAPANESE, 'Jpan', names)


def test_a_japanese_official_name_shows_the_latin_name_to_english(
        scripts, client):
    """A Japanese official name with one Latin name reads "<Japanese>
    [<Latin>]" to a reader of English."""
    content = _issue_page(client, _japanese_creator(), JAPANESE, 'en')

    assert '%s [%s]</a>' % (JAPANESE, OFFICIAL) in content


def test_a_japanese_official_name_shows_alone_to_japanese(scripts, client):
    """A reader of Japanese reads the Japanese official name alone."""
    content = _issue_page(client, _japanese_creator(), JAPANESE, 'ja')

    assert '%s</a>' % JAPANESE in content
    assert OFFICIAL not in content


def test_the_bracket_is_in_the_readers_first_script(scripts, client):
    """A reader of Russian sees the creator's Cyrillic name in brackets,
    not the Latin one."""
    content = _issue_page(client, _japanese_creator(cyrillic=True),
                          JAPANESE, 'ru')

    assert '%s [%s]</a>' % (JAPANESE, CYRILLIC) in content
    assert OFFICIAL not in content


def test_without_a_name_in_the_readers_script_the_latin_one_is_shown(
        scripts, client):
    """A reader of Russian, for a creator with no Cyrillic name, sees the
    official name in Latin script in brackets."""
    content = _issue_page(client, _japanese_creator(), JAPANESE, 'ru')

    assert '%s [%s]</a>' % (JAPANESE, OFFICIAL) in content


@pytest.mark.parametrize('header, first, other', [
    ('ru, ja', CYRILLIC, JAPANESE),
    ('ja, ru', JAPANESE, CYRILLIC),
])
def test_of_two_reader_scripts_the_first_is_in_brackets(
        scripts, client, header, first, other):
    """
    A credit set to the Latin official name of a creator with a Cyrillic
    and a Japanese name, to a reader of Russian and Japanese and no
    Latin language: the name in the reader's first script is in
    brackets, the name in the other script is not shown.
    """
    creator = _creator(OFFICIAL, 'Latn', [
        (CYRILLIC, 'Cyrl', False, False),
        (JAPANESE, 'Jpan', False, False)])

    content = _issue_page(client, creator, OFFICIAL, header)

    assert '%s [%s]</a>' % (OFFICIAL, first) in content
    assert other not in content


def test_the_official_name_is_the_last_choice_of_the_bracket(scripts,
                                                             client):
    """
    A credit set to the only Latin name of a Japanese official creator
    with no Cyrillic name, to a reader of Russian: the Latin name is the
    name shown, so the official name follows, as upstream/beta shows it
    too, never "<Latin> [<Latin>]".
    """
    content = _issue_page(client, _japanese_creator(), OFFICIAL, 'ru')

    assert '%s [%s]</a>' % (OFFICIAL, JAPANESE) in content


def test_of_two_latin_names_the_marked_one_is_in_brackets(scripts, client):
    """With two Latin names, the one marked "Official Name for Script" is
    the one in brackets."""
    creator = _japanese_creator([(LATIN_OTHER, False), (OFFICIAL, True)])

    content = _issue_page(client, creator, JAPANESE, 'en')

    assert '%s [%s]</a>' % (JAPANESE, OFFICIAL) in content
    assert LATIN_OTHER not in content


def test_of_two_latin_names_none_marked_the_first_is_in_brackets(
        scripts, client):
    """With two Latin names of the same type, none marked, the one entered
    first is the one in brackets."""
    creator = _japanese_creator([(LATIN_OTHER, False), (OFFICIAL, False)])

    content = _issue_page(client, creator, JAPANESE, 'en')

    assert '%s [%s]</a>' % (JAPANESE, LATIN_OTHER) in content
    assert OFFICIAL not in content


@pytest.mark.parametrize('header', ['en', 'ru'])
@pytest.mark.parametrize('credited, after', [
    (True, ' (credited as <a '), (False, ' (<a ')])
def test_no_bracket_when_the_name_of_the_credit_is_readable(
        scripts, client, header, credited, after):
    """
    A credit set to the second Latin name of a Japanese official creator
    shows the official name with that Latin name after it, as on beta: a
    reader of English reads it, and a reader of Russian, for whom the
    creator has no name, has a Latin name already; no second Latin name
    in brackets.
    """
    creator = _japanese_creator([(LATIN_OTHER, False), (OFFICIAL, False)])

    content = _issue_page(client, creator, OFFICIAL, header,
                          is_credited=credited)

    assert '%s</a>%s' % (JAPANESE, after) in content
    assert '%s</a>)' % OFFICIAL in content
    assert LATIN_OTHER not in content


def test_a_credit_under_another_name_has_the_bracket(scripts, client):
    """A credited Latin pen name of a Latin official creator, to a reader
    of Russian: "<official> [<Cyrillic>] (credited as <pen name>)", so
    that the reader finds a name in a script they read (issue #1240)."""
    creator = _creator(OFFICIAL, 'Latn', [
        (LATIN_OTHER, 'Latn', False, False),
        (CYRILLIC, 'Cyrl', False, False)])

    content = _issue_page(client, creator, LATIN_OTHER, 'ru',
                          is_credited=True)

    assert '%s [%s]</a> (credited as ' % (OFFICIAL, CYRILLIC) in content
    assert '%s</a>)' % LATIN_OTHER in content


def test_the_second_unmarked_name_of_a_script_is_as_on_beta(scripts, client):
    """A credit set to the second of two unmarked Cyrillic names, to a
    reader of English: "<official> (<Cyrillic name>)" as on beta, with no
    bracket; set to the first, it shows that name first."""
    creator = _creator(OFFICIAL, 'Latn', [
        (CYRILLIC, 'Cyrl', False, False),
        (CYRILLIC_OTHER, 'Cyrl', False, False)])

    content = _issue_page(client, creator, CYRILLIC_OTHER, 'en')

    assert '%s</a> (<a ' % OFFICIAL in content
    assert '%s</a>)' % CYRILLIC_OTHER in content
    assert '[' + OFFICIAL not in content
    assert CYRILLIC_OTHER + ' [' not in content

    content = _issue_page(client, creator, CYRILLIC, 'en')

    assert '%s [%s]</a>' % (CYRILLIC, OFFICIAL) in content


@pytest.mark.parametrize('credits', [1, 4])
def test_the_page_reads_the_names_in_constant_queries(
        scripts, client, credits):
    """
    The issue page with 1 or 4 credits set to the Cyrillic name of Latin
    official creators, to a reader of English, runs as many queries as
    with as many credits of creators with only a Latin name: the names
    are not read one credit at a time.
    """
    pages = []
    for with_cyrillic in (False, True):
        story = _story()
        for number in range(credits):
            names = [('%s %d' % (CYRILLIC, number), 'Cyrl', False, False)] \
                if with_cyrillic else []
            creator = _creator('%s %d' % (OFFICIAL, number), 'Latn', names)
            credited = names[0][0] if names else '%s %d' % (OFFICIAL,
                                                            number)
            _credit(_name(creator, credited), story)
        url = reverse('show_issue', args=[story.issue.pk])
        client.get(url, HTTP_ACCEPT_LANGUAGE='en')
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, HTTP_ACCEPT_LANGUAGE='en')
        pages.append((response.content.decode(), len(queries)))

    (_, latin_queries), (content, cyrillic_queries) = pages
    for number in range(credits):
        assert '%s %d [%s %d]</a>' % (CYRILLIC, number, OFFICIAL,
                                      number) in content
    assert cyrillic_queries == latin_queries


def _variant_cover(story):
    """
    Create a variant of the issue of story with a cover of its own: a
    cover sequence of the variant. Return that cover sequence.
    """
    base = story.issue
    variant = Issue.objects.create(
        number=base.number, series=base.series, sort_code=1,
        publication_date='1990', key_date='1990-01-00', variant_of=base,
        variant_name='Variant Example', variant_cover_status=3)
    cover = StoryType.objects.get_or_create(
        id=6, defaults={'name': 'cover', 'sort_code': 6})[0]
    return Story.objects.create(issue=variant, sequence_number=0,
                                type=cover, title='', page_count=1)


def _unmarked_cyrillic_credits(story, credits):
    """
    Add to story credits uncredited pencils credits, each of a creator
    with a Latin official name and two unmarked Cyrillic names, set to
    the second Cyrillic name: a name that is not the official name of its
    script. Return, for each credit, the official name and the name.
    """
    names = []
    for number in range(credits):
        official = '%s %d' % (OFFICIAL, number)
        cyrillic = '%s %d' % (CYRILLIC, number)
        creator = _creator(official, 'Latn', [
            ('%s %d' % (CYRILLIC_OTHER, number), 'Cyrl', False, False),
            (cyrillic, 'Cyrl', False, False)])
        _credit(_name(creator, cyrillic), story)
        names.append((official, cyrillic))
    return names


@pytest.mark.parametrize('display', ['list', 'grid'])
@pytest.mark.parametrize('variant', [False, True])
def test_credits_under_another_name_read_in_constant_queries(
        scripts, client, variant, display):
    """
    The issue page, in its list and grid views, with 1 or 3 uncredited
    credits set to an unmarked Cyrillic name of Latin official creators,
    each "<official> (<Cyrillic name>)" as on beta, to a reader of
    English, runs as many queries for 3 credits as for 1: the official
    names are read with the names of the page, not one credit at a
    time. The same for a variant with a cover of its own, the credits on
    that cover sequence.
    """
    pages = []
    for credits in (1, 3):
        story = _story()
        shown = _variant_cover(story) if variant else story
        names = _unmarked_cyrillic_credits(shown, credits)
        url = reverse('show_issue', args=[shown.issue.pk])
        client.get(url, {'display': display}, HTTP_ACCEPT_LANGUAGE='en')
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, {'display': display},
                                  HTTP_ACCEPT_LANGUAGE='en')
        assert response.status_code == 200
        content = response.content.decode()
        for official, cyrillic in names:
            assert '%s</a> (<a ' % official in content
            assert '%s</a>)' % cyrillic in content
        pages.append(len(queries))

    assert pages[1] == pages[0]


# Headers

def test_a_page_with_credits_varies_on_the_languages(scripts, client):
    """The issue page with a credit, to a reader of Russian, says that it
    depends on Accept-Language and keeps out of shared caches."""
    story = _story()
    _credit(_name(_latin_creator(), OFFICIAL), story)

    response = client.get(reverse('show_issue', args=[story.issue.pk]),
                          HTTP_ACCEPT_LANGUAGE='ru')

    assert response.status_code == 200
    assert 'Accept-Language' in response.get('Vary', '')
    assert 'private' in response.get('Cache-Control', '')


def test_a_page_without_credits_keeps_its_headers(scripts, client):
    """The publisher page, which shows no credits, to a reader of
    Russian: no Vary on Accept-Language and no private."""
    publisher = _story().issue.series.publisher

    response = client.get(reverse('show_publisher', args=[publisher.pk]),
                          HTTP_ACCEPT_LANGUAGE='ru')

    assert response.status_code == 200
    assert 'Accept-Language' not in response.get('Vary', '')
    assert 'private' not in response.get('Cache-Control', '')


def test_the_scripts_are_cleared_after_the_request(scripts, client):
    """After a page for a reader of Russian, nothing is left set for the
    next request: the scripts are not read and Latin is the default."""
    story = _story()
    _credit(_name(_latin_creator(), OFFICIAL), story)
    client.get(reverse('show_issue', args=[story.issue.pk]),
               HTTP_ACCEPT_LANGUAGE='ru')

    assert not Script.reader_scripts_read()
    assert Script.reader_script_pks() == [LATN]


# Texts without a link: as on upstream/beta

def _texts(name, credit):
    """Return the credit as text, as compare and as search text."""
    url = name.creator.get_absolute_url()
    return (str(name.display_credit(credit, url=False)),
            str(name.display_credit(credit, compare=True)),
            str(name.display_credit(credit, search=True)), url)


@pytest.mark.parametrize('header', ['ru', 'en'])
def test_texts_of_the_official_name_are_as_on_beta(scripts, header):
    """The credit set to the official name, as text, compare and search
    text, for a visitor of any script: as on beta, no bracket."""
    creator = _japanese_creator(cyrillic=True)
    official = _name(creator, JAPANESE)
    credit = _credit(official, _story())
    Script.activate_reader(header)

    text, compare, search, url = _texts(official, credit)

    assert text == JAPANESE
    assert compare == '<a href="%s">%s</a>' % (url, JAPANESE)
    assert search == JAPANESE


@pytest.mark.parametrize('header', ['ru', 'en'])
def test_texts_of_the_script_official_name_are_as_on_beta(scripts, header):
    """The credit set to the only Cyrillic name of a Latin official
    creator, as text, compare and search text: as on beta,
    "<official> (<Cyrillic name>)", no bracket."""
    cyrillic = _name(_latin_creator(), CYRILLIC)
    credit = _credit(cyrillic, _story())
    Script.activate_reader(header)

    text, compare, search, url = _texts(cyrillic, credit)

    assert text == '%s (%s)' % (OFFICIAL, CYRILLIC)
    assert compare == '<a href="%s">%s</a> (<a href="%s">%s</a>)' % (
        url, OFFICIAL, url, CYRILLIC)
    assert search == '%s (%s)' % (OFFICIAL, CYRILLIC)


@pytest.mark.parametrize('name', [JAPANESE, OFFICIAL])
def test_the_search_index_text_is_as_on_beta(scripts, name):
    """The credit texts of the search index of a sequence, the credit
    fields and the document, are as on beta, with a visitor of Russian
    set: the index is one for all visitors."""
    creator = _japanese_creator(cyrillic=True)
    story = _story()
    _credit(_name(creator, name), story)
    Script.activate_reader('ru')
    expected = JAPANESE if name == JAPANESE else '%s (%s)' % (JAPANESE,
                                                              OFFICIAL)

    assert StoryIndex()._prepare_credit(story, 'pencils') == [expected]
    assert search_creator_credit(story, 'pencils') == expected
