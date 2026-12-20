# -*- coding: utf-8 -*-
"""
Credits of names with a display of their own, and the credit attributes,
on the issue page, with the visitor's scripts of PR #1293 (S1039, fourth
architect, sections 1 and 2).

Names of type ghost, house, joint, studio and misspelled keep the
display upstream/beta gives them, also when such a name is the only name
of its script: the Credits page of the wiki describes it ("The credit
will display as 'Frank Frazetta (ghosted as Al Capp)'", "Clayton Cowles
of Virtual Calligraphy", "Joint names behave just like house names").
The texts expected for them are those of upstream/beta, which reads no
Accept-Language header, and the tests of those texts use nothing that
upstream/beta lacks.

Such a name in the bracket after the official name is shown as any other
name; a credited and signed credit set to the official name of its own
script reads "(credited, signed)" as one set to the official name.
"""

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


@pytest.fixture(autouse=True)
def scripts():
    """The scripts of the site, with the ids its fixture gives them."""
    call_command('loaddata', 'script', verbosity=0)


def _creator(official, script, names=()):
    """
    Create a creator with the official name official in the script of
    the code script and the other names, each a tuple (name, script code,
    name type id or None). Return the creator.
    """
    creator = Creator.objects.create(
        gcd_official_name=official, sort_name=official,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        name=official, sort_name=official, creator=creator,
        is_official_name=True, in_script=Script.objects.get(code=script))
    for name, code, type_id in names:
        name_type = NameType.objects.get_or_create(
            id=type_id, defaults={'type': 'Test name type %d' % type_id}
        )[0] if type_id else None
        CreatorNameDetail.objects.create(
            name=name, sort_name=name, creator=creator, type=name_type,
            in_script=Script.objects.get(code=code))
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


@pytest.mark.parametrize('header', ['en', 'ja'])
@pytest.mark.parametrize('name_type', ['ghost', 'house', 'joint', 'studio',
                                       'misspelled'])
def test_a_typed_latin_name_keeps_the_display_of_beta(client, name_type,
                                                      header):
    """
    A credit set to the only Latin name of a creator with a Japanese
    official name, a name of type ghost, house, joint, studio or
    misspelled (credited, so that it reads "misspelled as") with no
    relation, shows as on upstream/beta to a reader of English and to
    a reader of Japanese: the text of its type, not the Latin name shown
    as an official name.
    """
    creator = _creator(JAPANESE, 'Jpan',
                       [(TYPED, 'Latn', NAME_TYPES[name_type])])

    content = _issue_page(client, creator, TYPED, header,
                          is_credited=name_type == 'misspelled')

    assert _beta_text(name_type, creator) in content
    assert '%s [' % TYPED not in content


def test_a_joint_name_is_shown_in_the_bracket(client):
    """
    A credit set to the Japanese official name of a creator whose only
    Latin name is a joint name with no relation, to a reader of English:
    "<Japanese> [<joint name>]", the bracket of any other Latin name.
    """
    creator = _creator(JAPANESE, 'Jpan',
                       [(TYPED, 'Latn', NAME_TYPES['joint'])])

    content = _issue_page(client, creator, JAPANESE, 'en')

    assert '%s [%s]</a>' % (JAPANESE, TYPED) in content


def test_a_credited_signed_cyrillic_name_reads_credited_signed(client):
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
