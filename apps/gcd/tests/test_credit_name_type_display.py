# -*- coding: utf-8 -*-
"""
Credits of names with a display of their own, and the credit attributes,
on the issue page, with the visitor's scripts of PR #1293 (S1039, fourth
architect, sections 1 and 2).

Names of type ghost, house, joint, studio and misspelled keep the
display upstream/beta gives them beside an official name of another
type, also when such a name is the only name of its script or marked: the
Credits page of the wiki describes it ("The credit
will display as 'Frank Frazetta (ghosted as Al Capp)'", "Clayton Cowles
of Virtual Calligraphy", "Joint names behave just like house names").
The texts expected for them are those of upstream/beta, which reads no
Accept-Language header, and the tests of those texts use nothing that
upstream/beta lacks.

Beside an official name of the same type such a name is the creator's own,
as the Latin name of a studio, and is shown as any other name; a credited
and signed credit set to the official name of its own script reads
"(credited, signed)" as one set to the official name.
"""

import re
from html import unescape

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.gcd.models import (CreditType, Issue, Publisher, Series, Story,
                             StoryCredit, StoryType)
from apps.gcd.models.creator import (NAME_TYPES, Creator, CreatorNameDetail,
                                     NameType)
from apps.stddata.models import Country, Date, Language, Script

pytestmark = pytest.mark.django_db

OFFICIAL = 'Some Writer'
CYRILLIC = 'Некий Автор'
JAPANESE = '漫画家'
TYPED = 'Some Typed Name'


@pytest.fixture
def scripts():
    """The scripts of the site, with the ids its fixture gives them."""
    call_command('loaddata', 'script', verbosity=0)


def _name_type(type_id):
    """Return the name type of the id type_id, or None without an id."""
    if not type_id:
        return None
    return NameType.objects.get_or_create(
        id=type_id, defaults={'type': 'Test name type %d' % type_id})[0]


def _creator(official, script, names=(), official_type=None, marked=()):
    """
    Create a creator with the official name official in the script of
    the code script, of the type of the id official_type, and the other
    names, each a tuple (name, script code, name type id or None); those
    in marked are marked "Official Name for Script". Return the creator.
    """
    creator = Creator.objects.create(
        gcd_official_name=official, sort_name=official,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        name=official, sort_name=official, creator=creator,
        is_official_name=True, type=_name_type(official_type),
        in_script=Script.objects.get(code=script))
    for name, code, type_id in names:
        CreatorNameDetail.objects.create(
            name=name, sort_name=name, creator=creator,
            type=_name_type(type_id), in_script=Script.objects.get(code=code),
            is_script_official_name=name in marked)
    return creator


def _story():
    """Create a comic story in an issue of a comics series."""
    country = Country.objects.get_or_create(
        code='zt', defaults={'name': 'Testland T'})[0]
    language = Language.objects.get_or_create(
        code='zt', defaults={'name': 'Testish T'})[0]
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


def _issue_page(client, creator, name, header, **fields):
    """
    Return the issue page of a story with a pencils credit, with the
    credit fields given, set to the name of the creator called name, as
    a browser with the Accept-Language header given gets it.
    """
    story = _story()
    credit_type = CreditType.objects.get_or_create(
        id=2, defaults={'name': 'pencils', 'sort_code': 2})[0]
    StoryCredit.objects.create(
        creator=creator.creator_names.get(name=name), story=story,
        credit_type=credit_type, **fields)
    response = client.get(reverse('show_issue', args=[story.issue.pk]),
                          HTTP_ACCEPT_LANGUAGE=header)
    assert response.status_code == 200
    return response.content.decode()


def _beta_text(name_type, creator):
    """
    Return the credit as upstream/beta shows it on a page, for a credit
    set to the only Latin name, of type name_type and with no relation
    to another creator, of a creator with a Japanese official name.
    """
    official = '<a href="%s">%s</a>' % (creator.get_absolute_url(),
                                        JAPANESE)
    typed = '<a href="%s">%s</a>' % (
        creator.creator_names.get(name=TYPED).get_absolute_url(), TYPED)
    return {
        'ghost': '%s (ghosted for %s)' % (official, typed),
        'house': '<a href="%s">%s</a> (house name)' % (
            creator.get_absolute_url(), TYPED),
        'joint': '%s (under joint name %s)' % (official, typed),
        'studio': '%s (%s)' % (official, typed),
        'misspelled': '%s (misspelled as %s)' % (official, typed),
    }[name_type]


@pytest.mark.parametrize('marked', [(), (TYPED,)])
@pytest.mark.parametrize('header', ['en', 'ja'])
@pytest.mark.parametrize('name_type', ['ghost', 'house', 'joint', 'studio',
                                       'misspelled'])
def test_a_typed_latin_name_keeps_the_display_of_beta(
        scripts, client, name_type, header, marked):
    """
    A credit set to the only Latin name of a creator with a Japanese
    official name, a name of type ghost, house, joint, studio or
    misspelled (credited, so that it reads "misspelled as") with no
    relation, shows as on upstream/beta to a reader of English and to
    a reader of Japanese: the text of its type, not the Latin name shown
    as an official name, also when the name is marked "Official Name for
    Script", as after a later change of its type.
    """
    creator = _creator(JAPANESE, 'Jpan',
                       [(TYPED, 'Latn', NAME_TYPES[name_type])],
                       marked=marked)

    content = _issue_page(client, creator, TYPED, header,
                          is_credited=name_type == 'misspelled')

    assert _beta_text(name_type, creator) in content
    assert '%s [' % TYPED not in content


def test_a_joint_name_is_shown_in_the_bracket(scripts, client):
    """
    A credit set to the Japanese official name, a joint name, whose only
    Latin name is a joint name too, to a reader of English:
    "<Japanese> [<joint name>]", the bracket of any other Latin name.
    """
    creator = _creator(JAPANESE, 'Jpan',
                       [(TYPED, 'Latn', NAME_TYPES['joint'])],
                       NAME_TYPES['joint'])

    content = _issue_page(client, creator, JAPANESE, 'en')

    assert '%s [%s]</a>' % (JAPANESE, TYPED) in content


def test_a_credited_signed_cyrillic_name_reads_credited_signed(
        scripts, client):
    """
    A credited and signed credit, without credited as, signed as or
    signature, set to the only Cyrillic name of a Latin official creator,
    to a reader of English: "<Cyrillic> [<Latin>] (credited, signed)",
    as a credit set to the official name reads.
    """
    creator = _creator(OFFICIAL, 'Latn', [(CYRILLIC, 'Cyrl', None)])

    content = _issue_page(client, creator, CYRILLIC, 'en',
                          is_credited=True, is_signed=True)

    assert '%s [%s]</a> (credited, signed)' % (CYRILLIC, OFFICIAL) \
        in content
    assert 'credited as' not in content


# The table of the rule: what a credit reads, by the names of its creator
# and the languages of the browser. Each row has a real case of the
# catalog behind it, written here with placeholders.

ALIAS = 'ペンネーム'
CYRILLIC_ALIAS = 'Другой Автор'
OTHER_LATIN = 'Some W. Writer'
HAN = '作者'
STUDIO = 'Some Studio'
PEN_NAME = 7
COMMON_ALTERNATIVE = 11

CREATORS = {
    # one name in each of two scripts
    'latin': (OFFICIAL, 'Latn', [(CYRILLIC, 'Cyrl', None)]),
    'japanese': (JAPANESE, 'Jpan', [(OFFICIAL, 'Latn', None)]),
    # an alias in the script of the official name, one Latin name
    'japanese alias': (JAPANESE, 'Jpan', [
        (ALIAS, 'Jpan', None), (OFFICIAL, 'Latn', None)]),
    'cyrillic alias': (CYRILLIC, 'Cyrl', [
        (CYRILLIC_ALIAS, 'Cyrl', None), (OFFICIAL, 'Latn', None)]),
    # several Latin names of one type, none marked, the first entered
    # counts, and one Cyrillic name
    'several latin': (JAPANESE, 'Jpan', [
        (OFFICIAL, 'Latn', None), (OTHER_LATIN, 'Latn', None),
        (CYRILLIC, 'Cyrl', None)]),
    # a person with a studio name beside the only own Latin name
    'person of a studio': (HAN, 'Hans', [
        (OFFICIAL, 'Latn', None),
        (STUDIO, 'Latn', NAME_TYPES['studio'])]),
    # a pen name entered before the romanized official name
    'pen name first': (JAPANESE, 'Jpan', [
        (OTHER_LATIN, 'Latn', PEN_NAME),
        (OFFICIAL, 'Latn', COMMON_ALTERNATIVE)]),
    # a pen name as the only Latin name: unmarked, marked, and beside an
    # official name that is a pen name too
    'only a pen name': (JAPANESE, 'Jpan', [
        (OTHER_LATIN, 'Latn', PEN_NAME)]),
    'only a marked pen name': (JAPANESE, 'Jpan', [
        (OTHER_LATIN, 'Latn', PEN_NAME)], None, (OTHER_LATIN,)),
    'two pen names': (JAPANESE, 'Jpan', [
        (OTHER_LATIN, 'Latn', PEN_NAME)], PEN_NAME),
    # a ghost, house and joint name beside the only own Latin name
    'person of a ghost': (JAPANESE, 'Jpan', [
        (OFFICIAL, 'Latn', None), (STUDIO, 'Latn', NAME_TYPES['ghost'])]),
    'person of a house': (JAPANESE, 'Jpan', [
        (OFFICIAL, 'Latn', None), (STUDIO, 'Latn', NAME_TYPES['house'])]),
    'person of a joint name': (JAPANESE, 'Jpan', [
        (OFFICIAL, 'Latn', None), (STUDIO, 'Latn', NAME_TYPES['joint'])]),
    # a studio with two Latin names of its own
    'studio with two': (JAPANESE, 'Jpan', [
        (STUDIO, 'Latn', NAME_TYPES['studio']),
        (OTHER_LATIN, 'Latn', NAME_TYPES['studio'])], NAME_TYPES['studio']),
    'latin with han': (OFFICIAL, 'Latn', [(HAN, 'Hani', None)]),
    'latin with hant': (OFFICIAL, 'Latn', [(HAN, 'Hant', None)]),
    'latin with three': (OFFICIAL, 'Latn', [
        (OTHER_LATIN, 'Latn', None), (JAPANESE, 'Jpan', None),
        (HAN, 'Hani', None)]),
    # a joint name, a studio: the official name has the type too
    'joint': (JAPANESE, 'Jpan', [
        (OFFICIAL, 'Latn', NAME_TYPES['joint'])], NAME_TYPES['joint']),
    'studio': (JAPANESE, 'Jpan', [
        (STUDIO, 'Latn', NAME_TYPES['studio'])], NAME_TYPES['studio']),
    # a studio name beside an official name without a type
    'untyped studio': (JAPANESE, 'Jpan', [
        (STUDIO, 'Latn', NAME_TYPES['studio'])]),
    'marked studio': (JAPANESE, 'Jpan', [
        (STUDIO, 'Latn', NAME_TYPES['studio'])], None, (STUDIO,)),
}


@pytest.mark.parametrize('creator, name, header, credited, shown', [
    ('latin', CYRILLIC, 'en', False, f'{CYRILLIC} [{OFFICIAL}]'),
    ('latin', CYRILLIC, 'bg', False, CYRILLIC),
    ('latin', OFFICIAL, 'bg', False, f'{OFFICIAL} [{CYRILLIC}]'),
    ('latin', OFFICIAL, 'ru,en', False, OFFICIAL),
    ('japanese', JAPANESE, 'en', False, f'{JAPANESE} [{OFFICIAL}]'),
    ('japanese', JAPANESE, 'ja', False, JAPANESE),
    ('japanese', OFFICIAL, 'en', True, f'{OFFICIAL} (credited)'),
    ('japanese', OFFICIAL, 'ja,en', True, f'{OFFICIAL} (credited)'),
    ('japanese', OFFICIAL, 'ja', True,
     f'{OFFICIAL} [{JAPANESE}] (credited)'),
    ('japanese alias', ALIAS, 'en', False, f'{JAPANESE} [{OFFICIAL}]'),
    ('japanese alias', ALIAS, 'en', True,
     f'{JAPANESE} [{OFFICIAL}] (credited as {ALIAS})'),
    ('cyrillic alias', CYRILLIC_ALIAS, 'en', True,
     f'{CYRILLIC} [{OFFICIAL}] (credited as {CYRILLIC_ALIAS})'),
    ('cyrillic alias', CYRILLIC_ALIAS, 'bg', True,
     f'{CYRILLIC} (credited as {CYRILLIC_ALIAS})'),
    ('several latin', JAPANESE, 'en', False, f'{JAPANESE} [{OFFICIAL}]'),
    ('several latin', OFFICIAL, 'en', True, f'{OFFICIAL} (credited)'),
    ('several latin', OTHER_LATIN, 'en', True,
     f'{JAPANESE} (credited as {OTHER_LATIN})'),
    ('several latin', OTHER_LATIN, 'en', False,
     f'{JAPANESE} ({OTHER_LATIN})'),
    ('several latin', OTHER_LATIN, 'bg', True,
     f'{JAPANESE} [{CYRILLIC}] (credited as {OTHER_LATIN})'),
    ('several latin', CYRILLIC, 'en', True,
     f'{CYRILLIC} [{OFFICIAL}] (credited)'),
    ('several latin', CYRILLIC, 'bg', True, f'{CYRILLIC} (credited)'),
    ('several latin', CYRILLIC, 'el', True,
     f'{CYRILLIC} [{OFFICIAL}] (credited)'),
    ('person of a studio', HAN, 'en', False, f'{HAN} [{OFFICIAL}]'),
    ('person of a studio', OFFICIAL, 'en', True, f'{OFFICIAL} (credited)'),
    ('person of a studio', STUDIO, 'en', True,
     f'{HAN} [{OFFICIAL}] (credited as {STUDIO})'),
    ('person of a studio', STUDIO, 'zh', True,
     f'{HAN} (credited as {STUDIO})'),
    ('pen name first', JAPANESE, 'en', False, f'{JAPANESE} [{OFFICIAL}]'),
    ('pen name first', OFFICIAL, 'en', True, f'{OFFICIAL} (credited)'),
    ('pen name first', OTHER_LATIN, 'en', True,
     f'{JAPANESE} (credited as {OTHER_LATIN})'),
    ('only a pen name', OTHER_LATIN, 'en', True,
     f'{JAPANESE} (credited as {OTHER_LATIN})'),
    ('only a pen name', JAPANESE, 'en', False, JAPANESE),
    ('only a marked pen name', OTHER_LATIN, 'en', True,
     f'{OTHER_LATIN} (credited)'),
    ('only a marked pen name', JAPANESE, 'en', False,
     f'{JAPANESE} [{OTHER_LATIN}]'),
    ('two pen names', OTHER_LATIN, 'en', True, f'{OTHER_LATIN} (credited)'),
    ('two pen names', JAPANESE, 'en', False, f'{JAPANESE} [{OTHER_LATIN}]'),
    ('person of a ghost', STUDIO, 'en', False,
     f'{JAPANESE} [{OFFICIAL}] (ghosted for {STUDIO})'),
    ('person of a house', STUDIO, 'en', False, f'{STUDIO} (house name)'),
    ('person of a joint name', STUDIO, 'en', False,
     f'{JAPANESE} [{OFFICIAL}] (under joint name {STUDIO})'),
    ('studio with two', OTHER_LATIN, 'en', True,
     f'{JAPANESE} (credited as {OTHER_LATIN})'),
    ('latin with han', OFFICIAL, 'zh-CN,zh', False, f'{OFFICIAL} [{HAN}]'),
    ('latin with han', OFFICIAL, 'ja', False, f'{OFFICIAL} [{HAN}]'),
    ('latin with han', OFFICIAL, 'zh-CN,zh,en', False, OFFICIAL),
    ('latin with hant', OFFICIAL, 'zh-CN', False, f'{OFFICIAL} [{HAN}]'),
    ('latin with hant', OFFICIAL, 'he,zh-TW', False, f'{OFFICIAL} [{HAN}]'),
    ('latin with three', OTHER_LATIN, 'ja', True,
     f'{OFFICIAL} [{JAPANESE}] (credited as {OTHER_LATIN})'),
    ('joint', JAPANESE, 'en', False,
     f'{JAPANESE} [{OFFICIAL}] (joint name)'),
    ('joint', OFFICIAL, 'en', False, f'{OFFICIAL} (joint name)'),
    ('studio', STUDIO, 'en', True, f'{STUDIO} (credited)'),
    ('untyped studio', STUDIO, 'en', True,
     f'{JAPANESE} (credited as {STUDIO})'),
    ('untyped studio', JAPANESE, 'en', False, JAPANESE),
    ('marked studio', STUDIO, 'en', True,
     f'{JAPANESE} (credited as {STUDIO})'),
    ('marked studio', JAPANESE, 'en', False, JAPANESE),
])
def test_a_credit_reads_as_the_rule_says(scripts, client, creator, name,
                                         header, credited, shown):
    """
    The credit of the issue page, as a visitor reads it: the name it is
    set to when that is an official name (the creator's or that of its
    script), else the creator's official name with the chosen name after
    it; in brackets, for a visitor who reads the script of neither (a
    ghost, house, joint, studio or misspelled name beside an official name
    of another type is no name of the person, and does not count), the
    first official name in a script not yet shown, of the visitor's
    scripts in browser order, Latin script and the creator's official
    name. Source: the maintainer on PR #1293, issue #1240.
    """
    content = _issue_page(client, _creator(*CREATORS[creator]), name,
                          header, is_credited=credited)

    [credit] = re.findall(r'Pencils:.*?<td><div[^>]*><div>(.*?)</div>',
                          content, re.S)
    assert unescape(re.sub(r'<[^>]+>', '', credit)).strip() == shown


@pytest.mark.parametrize('turned', [False, True])
@pytest.mark.parametrize('official_type, types, marked, expected', [
    # the type of the official name wins over a name entered before
    (None, (PEN_NAME, None), None, 1),
    (None, (COMMON_ALTERNATIVE, None), None, 1),
    (PEN_NAME, (COMMON_ALTERNATIVE, PEN_NAME), None, 1),
    (PEN_NAME, (None, PEN_NAME), None, 1),
    # a pen name entered before a Common Alternative Name does not count
    (None, (PEN_NAME, COMMON_ALTERNATIVE), None, 1),
    # a Common Alternative Name wins over a name at birth entered before
    (None, (10, COMMON_ALTERNATIVE), None, 1),
    # a name at birth counts, a pen name entered before does not
    (None, (PEN_NAME, 10), None, 1),
    # beside an official name of another type no pen name counts
    (None, (PEN_NAME, PEN_NAME), None, None),
    # of two of the same type the first entered
    (None, (COMMON_ALTERNATIVE, COMMON_ALTERNATIVE), None, 0),
    (PEN_NAME, (PEN_NAME, PEN_NAME), None, 0),
    # the mark wins over both
    (None, (None, PEN_NAME), 1, 1),
    (None, (COMMON_ALTERNATIVE, PEN_NAME), 1, 1),
])
def test_the_official_name_of_a_script_by_the_name_types(
        scripts, official_type, types, marked, expected, turned):
    """
    Of two names of one script the one marked is its official name; else
    one of the type of the official name, else a Common Alternative Name,
    else the one of the lowest id, in whatever order the names are loaded.
    An unmarked pen name counts only beside an official name that is a pen
    name. Sources: the wiki page Name_Type, "Pen Name - any known
    signature, alias, abbreviation, or collaboration"; the wiki page
    Creator_Names, "we shall require a Romanized transcription of the name
    as a Common Alternative Name for all non-Latin names"; issue #1240,
    "I'd recommend the 'earliest' one".
    """
    names = (OFFICIAL, OTHER_LATIN)
    creator = _creator(
        JAPANESE, 'Jpan',
        [(name, 'Latn', type_id) for name, type_id in zip(names, types)],
        official_type, () if marked is None else (names[marked],))
    creator.prefetched_active_names = sorted(
        creator.creator_names.all(), key=lambda name: name.id,
        reverse=turned)

    found = creator.script_official_name(Script.LATIN_PK)

    assert (found and found.name) == (
        None if expected is None else names[expected])


@pytest.mark.parametrize('name_type', ['ghost', 'house', 'joint', 'studio',
                                       'misspelled'])
@pytest.mark.parametrize('official_type, marked, expected', [
    # the only name of the script, of somebody else
    (None, (), None),
    # the only name of the script, of the creator itself
    ('same', (), TYPED),
    # marked, but of somebody else
    (None, (TYPED,), None),
])
def test_a_typed_name_is_official_for_the_creator_it_names(
        scripts, name_type, official_type, marked, expected):
    """
    A ghost, house, joint, studio or misspelled name, alone in its
    script, is its official name only beside an official name of the same
    type, marked or not. Source: the wiki page Name_Type:
    a ghost name is the "name of a creator ghosted for", a studio name
    the "name of shop or studio worked for".
    """
    type_id = NAME_TYPES[name_type]
    creator = _creator(JAPANESE, 'Jpan', [(TYPED, 'Latn', type_id)],
                       official_type and type_id, marked)

    found = creator.script_official_name(Script.LATIN_PK)

    assert (found and found.name) == expected


@pytest.mark.parametrize('name_type', ['ghost', 'house', 'joint', 'studio',
                                       'misspelled'])
@pytest.mark.parametrize('marked', [(), (TYPED,)])
def test_a_typed_name_does_not_hide_the_name_of_the_creator(
        scripts, name_type, marked):
    """Beside one Latin name of the creator itself, a typed Latin name of
    somebody else, entered before it, does not count, marked or not."""
    creator = _creator(JAPANESE, 'Jpan', [
        (TYPED, 'Latn', NAME_TYPES[name_type]), (OFFICIAL, 'Latn', None)],
        marked=marked)

    found = creator.script_official_name(Script.LATIN_PK)

    assert found.name == OFFICIAL


def test_the_script_of_the_credit_gives_no_bracket(scripts):
    """The brackets skip the scripts that the credit shows, those of the
    name it is set to and of the name shown first, and give nothing to
    a visitor who reads one of them."""
    creator = _creator(JAPANESE, 'Jpan', [
        (OFFICIAL, 'Latn', None), (OTHER_LATIN, 'Latn', None),
        (CYRILLIC, 'Cyrl', None)])
    official = creator.official_creator_detail
    other = creator.creator_names.get(name=OTHER_LATIN)
    greek, cyrillic = Script.PKS['Grek'], Script.PKS['Cyrl']

    assert creator.reader_bracket(official, official,
                                  [greek]).name == OFFICIAL
    assert creator.reader_bracket(other, official, [greek]) is None
    assert creator.reader_bracket(other, official,
                                  [cyrillic]).name == CYRILLIC
    assert creator.reader_bracket(other, official,
                                  [cyrillic, Script.LATIN_PK]) is None


def test_the_official_name_wins_over_a_marked_name_of_its_script(scripts):
    """The official name is the official name of its own script, also
    beside another name of that script marked before it became so."""
    creator = _creator(OFFICIAL, 'Latn', [(OTHER_LATIN, 'Latn', None)],
                       marked=(OTHER_LATIN,))

    found = creator.script_official_name(Script.LATIN_PK)

    assert found.name == OFFICIAL
