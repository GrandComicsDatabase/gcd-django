"""
The page of a creator, the pages of its signatures, relations, schools,
degrees, memberships, art influences and non-comic works, and the tables
of creators show their texts in the language of the page when the message
file of that language translates them. Six languages stand for all, with
their different plural rules: Italian, German, Spanish, French, Serbian
and Japanese.
"""
import html
from types import SimpleNamespace

import polib
import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import translation
from django.utils.dates import MONTHS

from apps.gcd.models import (
    Award, CreditType, Issue, Publisher, ReceivedAward, Series, Story,
    StoryCredit, StoryType)
from apps.gcd.models.creator import (
    Creator, CreatorArtInfluence, CreatorDegree, CreatorMembership,
    CreatorNameDetail, CreatorNonComicWork, CreatorRelation, CreatorSchool,
    CreatorSignature, Degree, MembershipType, NameType, NonComicWorkRole,
    NonComicWorkType, NonComicWorkYear, RelationType, School)
from apps.indexer.models import Indexer
from apps.stddata.models import Country, Date, Language, Script


def _serbian(number):
    """The plural form of Serbian for a number: 1, 2 to 4, 5 and more."""
    if number % 10 == 1 and number % 100 != 11:
        return 0
    if 2 <= number % 10 <= 4 and not 10 <= number % 100 < 20:
        return 1
    return 2


# The languages of the test: how many plural forms each has, its rule as
# the head of a message file writes it, and the same rule as a function.
LANGUAGES = {
    'it': (2, '(n != 1)', lambda number: int(number != 1)),
    'de': (2, '(n != 1)', lambda number: int(number != 1)),
    'es': (2, '(n != 1)', lambda number: int(number != 1)),
    'fr': (2, '(n > 1)', lambda number: int(number > 1)),
    'sr': (3, '(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && '
              '(n%100<10 || n%100>=20) ? 1 : 2)', _serbian),
    'ja': (1, '0', lambda number: 0),
}
in_each_language = pytest.mark.parametrize('language', list(LANGUAGES))

# The marked texts as their msgids; the test translation of each is the
# msgid after the code of the language in square brackets.
CREATOR_PAGE = (
    'Creator', 'Born:', 'Died:', '%(date)s in %(place)s', 'Issue List',
    'Issue Overview', 'Issue Edit List', 'Cover List', 'Series List',
    'Character List', 'Feature List', 'Sequence List', 'Co-Creator List',
    'via story credit search for "%(name)s"', 'Issues to be Migrated',
    'Story Credits in the GCD', 'external links', 'Biography:', 'Notes:',
    'Name:', 'Type', 'Given name', 'Family name', 'Disambiguation:',
    'Other Names:', 'Signatures:', 'generic', 'Awards:',
    'Awards for Issues:', 'Awards for Stories:', 'Relations:', 'Schools:',
    'to', 'Degrees:', 'in %(year)s', 'Art Influences:',
    '%(creator)s stated influences by:',
    'Influences by %(creator)s were stated by:', 'Memberships:',
    'Duration:', 'Non Comics Works:', 'Publication Title', 'Role:',
    'Employer Name', 'Work Title:')
UNKNOWN = ('year?', 'month?', 'day?')
EDITING = (
    'Add Art Influence', 'Add Award', 'Add Membership', 'Add Non Comic Work',
    'Add Relation', 'Add School', 'Add School Degree', 'Add Signature',
    'Add Portrait Image', 'Add Sample Scan Image')
IMAGES = (
    'Replace Portrait Image', 'Delete Portrait Image',
    'Replace Sample Scan Image', 'Delete Sample Scan Image',
    'Creator sample scan changes pending')
# The pages of the parts of a creator: the name of the address, the
# labels and the heading that follows the link to the creator.
DETAIL_PAGES = (
    ('show_creator_art_influence',
     ('Creator Art Influence', 'Influence:', 'Notes:'),
     '%(creator)s - Influence: %(influence)s'),
    ('show_creator_degree',
     ('Creator Degree', 'School:', 'Degree:', 'Notes:'),
     '%(creator)s - Degree'),
    ('show_creator_membership',
     ('Creator Membership', 'Organization:', 'Membership Type:',
      'Year Began:', 'Year Ended:', 'Notes:'),
     '%(creator)s - Membership'),
    ('show_creator_non_comic_work',
     ('Creator NonComicWork', 'Publication Title:', 'Work Type:',
      'Employer Name:', 'Work Title:', 'Work Role:', 'Work Years:',
      'Work URLs:', 'Notes:'),
     '%(creator)s - Other Work'),
    ('show_creator_relation',
     ('Creator Relation', 'Creator:', 'Relation:', 'Notes:'), None),
    ('show_creator_school',
     ('Creator School', 'School:', 'Year Began:', 'Year Ended:', 'Notes:'),
     '%(creator)s - School'),
    ('show_creator_signature',
     ('Creator Signature', 'Signature Name:', 'Signature:', 'generic',
      'Sequences List (via linked credit records)', 'Notes:'),
     '%(creator)s - Signature'),
)
COLUMNS = ('Creator Name', 'Issues', 'First Credit', 'Date of Birth',
           'Place of Birth', 'Role', 'Used Name')
PLURALS = (('using the name:', 'using the names:'), ('Year:', 'Years:'),
           ('Using Creator Name:', 'Using Creator Names:'))

NAME = 'Some Creator'
SHOWN = NAME + ' (b. 1950)'
OTHER = 'Another Creator'
LINK = "<a href='/creator/9501/'>%s</a>" % SHOWN
# The relations of the creator by the number of names used in each, and
# its non-comic works by the number of their years, with the years shown.
RELATIONS = {1: 9502, 2: 9501, 5: 9503}
WORKS = {1: (9502, (1980,), '1980'),
         2: (9501, (1975, 1976), '1975 - 1976'),
         5: (9503, (1990, 1992, 1994, 1996, 1998),
             '1990; 1992; 1994; 1996; 1998')}


def _in(language, text):
    """The test translation of a text in the message file of a language."""
    return '[%s] %s' % (language, text)


def _form(language, text, index):
    """The test translation of one plural form of a text."""
    return '[%s] %s (form %d)' % (language, text, index)


def _counted(language, text, number):
    """The test translation of a text in the form that a number takes."""
    return _form(language, text, LANGUAGES[language][2](number))


def _forms_shown(page, language, text):
    """The plural forms of a text that the page shows."""
    forms = [_form(language, text, index)
             for index in range(LANGUAGES[language][0])]
    return {form for form in forms if form in page}


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    Each language of the test has a message file with a test translation
    of every marked text; a page asked with ?lang= uses it, and the month
    names of Django. The language of the last page asked does not stay on
    for the next test.
    """
    plural = {one for one, more in PLURALS}
    single = set(CREATOR_PAGE + UNKNOWN + EDITING + IMAGES + COLUMNS)
    for name, labels, heading in DETAIL_PAGES:
        single.update(labels)
        single.update([heading] if heading else [])
    for language, (forms, rule, form_of) in LANGUAGES.items():
        catalog = polib.POFile()
        catalog.metadata = {
          'Content-Type': 'text/plain; charset=UTF-8',
          'Plural-Forms': 'nplurals=%d; plural=%s;' % (forms, rule)}
        # A text that also has a plural form is one entry of the file, as
        # makemessages writes it: "Year:" of the degree page is one.
        for text in sorted(single - plural):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
        for one, more in PLURALS:
            catalog.append(polib.POEntry(
              msgid=one, msgid_plural=more,
              msgstr_plural={index: _form(language, one, index)
                             for index in range(forms)}))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    yield
    translation.deactivate()


def _date(year, month='', day=''):
    """A date of the database with the parts given."""
    return Date.objects.create(year=year, month=month, day=day)


def _name(id, creator, name, **fields):
    """A name of the creator in Latin script."""
    return CreatorNameDetail.objects.create(
      id=id, creator=creator, name=name, sort_name=name,
      in_script_id=Script.LATIN_PK, **fields)


@pytest.fixture
def creator(db):
    """
    A creator with every kind of data its page shows: five names, a
    signature, an award, relations with one, two and five names used, a
    school, a degree, art influences both ways, a membership, non-comic
    works of one, two and five years, and a story with an award, in an
    issue with an award, credited to it and to a second creator. The ids
    are fixed so that the pages are the same on every run.
    """
    Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    country = Country.objects.get_or_create(
      id=951, defaults={'code': 'p5', 'name': 'Testland P'})[0]
    language = Language.objects.get_or_create(
      id=951, defaults={'code': 'p5', 'name': 'Testish P'})[0]
    creator = Creator.objects.create(
      id=9501, gcd_official_name=NAME, sort_name=NAME,
      disambiguation='the painter', birth_date=_date('1950', '03', '05'),
      death_date=_date('2010'), birth_country=country,
      birth_city='Some City', whos_who='https://example.com/whos-who',
      bio='Some biography.', notes='Some notes.')
    name_type = NameType.objects.create(id=9501, type='Some Name Type')
    official = _name(9501, creator, NAME, is_official_name=True,
                     given_name='Some', family_name='Creator',
                     type=name_type)
    names = [official] + [
      _name(id, creator, word + ' Name', given_name=word,
            family_name='Name', type=name_type)
      for id, word in ((9502, 'Other'), (9504, 'Third'), (9505, 'Fourth'),
                       (9506, 'Fifth'))]
    other = Creator.objects.create(
      id=9502, gcd_official_name=OTHER, sort_name=OTHER,
      birth_date=_date(''), death_date=_date(''))
    other_official = _name(9503, other, OTHER, is_official_name=True)
    CreatorSignature.objects.create(
      id=9501, creator=creator, name='Some Signature',
      notes='Signature notes.')
    studio = RelationType.objects.get_or_create(
      id=2, defaults={'type': 'Employee of', 'reverse_type': 'Employer of'})[0]
    for id, source, target, used in (
            (RELATIONS[2], creator, other, names[:2]),
            (RELATIONS[1], other, creator, [other_official]),
            (RELATIONS[5], creator, other, names)):
        CreatorRelation.objects.create(
          id=id, from_creator=source, to_creator=target,
          relation_type=studio,
          notes='Relation notes.').creator_name.add(*used)
    school = School.objects.create(id=9501, school_name='Some School')
    CreatorSchool.objects.create(
      id=9501, creator=creator, school=school, school_year_began=1968,
      school_year_ended=1972, notes='School notes.')
    CreatorDegree.objects.create(
      id=9501, creator=creator, school=school, degree_year=1972,
      degree=Degree.objects.create(id=9501, degree_name='Some Degree'),
      notes='Degree notes.')
    CreatorArtInfluence.objects.create(
      id=9501, creator=creator, influence_name='Some Influence',
      notes='Influence notes.')
    CreatorArtInfluence.objects.create(id=9502, creator=other,
                                       influence_link=creator)
    CreatorMembership.objects.create(
      id=9501, creator=creator, organization_name='Some Society',
      membership_type=MembershipType.objects.create(
        id=9501, type='Some Membership Type'),
      membership_year_began=1980, membership_year_ended=1990,
      notes='Membership notes.')
    work_type = NonComicWorkType.objects.create(id=9501,
                                                type='Some Work Type')
    role = NonComicWorkRole.objects.create(id=9501, role_name='Some Role')
    for id, years, shown in WORKS.values():
        work = CreatorNonComicWork.objects.create(
          id=id, creator=creator, work_type=work_type, work_role=role,
          publication_title='Some Publication %d' % id,
          employer_name='Some Employer', work_title='Some Work',
          work_urls='https://example.com/work', notes='Work notes.')
        for year in years:
            NonComicWorkYear.objects.create(non_comic_work=work,
                                            work_year=year)
    award = Award.objects.create(id=9501, name='Some Award')
    ReceivedAward.objects.create(id=9501, recipient=creator, award=award,
                                 award_name='Best Test', award_year=1999)
    publisher = Publisher.objects.create(
      id=9501, name='Test Publisher', country=country, year_began=1990)
    series = Series.objects.create(
      id=9501, name='Test Series', sort_name='Test Series', year_began=1990,
      country=country, language=language, publisher=publisher,
      is_comics_publication=True, publication_dates='1990')
    issue = Issue.objects.create(id=9501, number='1', series=series,
                                 sort_code=1, publication_date='1990',
                                 key_date='1990-01-00')
    story = Story.objects.create(
      id=9501, issue=issue, sequence_number=0,
      type=StoryType.objects.get_or_create(
        id=19, defaults={'name': 'comic story', 'sort_code': 19})[0])
    for id, name in ((1, official), (2, other_official)):
        StoryCredit.objects.create(
          creator=name, story=story,
          credit_type=CreditType.objects.get_or_create(
            id=id, defaults={'name': 'credit %d' % id, 'sort_code': id})[0])
    ReceivedAward.objects.create(id=9502, recipient=story, award=award,
                                 award_name='Best Story', award_year=1991)
    ReceivedAward.objects.create(id=9503, recipient=issue, award=award,
                                 award_name='Best Issue', award_year=1992)
    return creator


@pytest.fixture
def editor(db, client):
    """An indexer is logged in."""
    user = User.objects.create_user('some.indexer')
    Indexer.objects.create(user=user, country_id=951)
    client.force_login(user)


def _page(client, address, language=None):
    """The text of the page at the address, as a reader gets it."""
    response = client.get(address, {'lang': language} if language else {})
    assert response.status_code == 200
    return html.unescape(response.content.decode())


def _missing(page, texts):
    """The texts of the list that the page does not show."""
    return [text for text in texts if text not in page]


def _creator_url(name, creator):
    """The address of a page of the creator."""
    return reverse(name, kwargs={'creator_id': creator.id})


@in_each_language
@pytest.mark.django_db
def test_creator_page(client, catalogs, creator, editor, language):
    """
    The labels, links, headings, sentences and buttons of the page of a
    creator are in the language of the page, with its name of the month;
    the parts of a date that are not known too.
    """
    page = _page(client, _creator_url('show_creator', creator), language)
    other = _page(client, reverse('show_creator', args=[9502]), language)
    with translation.override(language):
        march = str(MONTHS[3])
    expected = [_in(language, text) for text in CREATOR_PAGE + EDITING
                if '%' not in text]
    expected += [_in(language, sentence) for sentence in (
      '1950 %s 5  in Some City, Testland P' % march,
      '2010 %s %s  in ?' % (_in(language, 'month?'), _in(language, 'day?')),
      'via story credit search for "%s"' % NAME,
      '%s stated influences by:' % SHOWN,
      'Influences by %s were stated by:' % SHOWN,
      'in 1972', 'Creator at my.comics.org')]
    unknown = ' '.join(_in(language, part) for part in UNKNOWN)

    assert march != 'March'
    assert _missing(page, expected) == []
    assert _in(language, unknown + '  in ?') in other


@in_each_language
@pytest.mark.django_db
def test_texts_with_a_number(client, catalogs, creator, language):
    """
    A text that changes with a number takes the form that the language
    has for that number: for one, two and five names used in a relation,
    on the page of the creator and on the page of the relation, and for
    the one, two and five years of a non-comic work. The label of the one
    year of a degree is the form for one. No page shows these texts for
    a number of zero.
    """
    page = _page(client, _creator_url('show_creator', creator), language)
    degree = _page(client, reverse('show_creator_degree', args=[9501]),
                   language)

    assert _forms_shown(page, language, 'using the name:') == {
      _counted(language, 'using the name:', number) for number in RELATIONS}
    for number, (id, years, shown) in WORKS.items():
        assert _counted(language, 'Year:', number) + '</strong> ' + shown \
            in page
    for number, id in RELATIONS.items():
        relation = _page(client, reverse('show_creator_relation', args=[id]),
                         language)
        assert _forms_shown(relation, language, 'Using Creator Name:') == {
          _counted(language, 'Using Creator Name:', number)}
    assert _forms_shown(degree, language, 'Year:') == {
      _counted(language, 'Year:', 1)}


def _image(reserved):
    """
    A stand-in for a portrait or a sample scan, with the parts that the
    page reads; reserved says whether a change of the image is pending.
    """
    url = '/static/img/avatar.png'
    return SimpleNamespace(
      id=9501, reserved=reserved, cropped_face_url=url,
      scaled_image_url=url, approved_changesets=[SimpleNamespace(id=9501)])


@in_each_language
@pytest.mark.django_db
def test_image_buttons(client, catalogs, creator, editor, monkeypatch,
                       language):
    """
    The buttons of the portrait and of the sample scan of a creator, and
    the notice of a sample scan with a pending change, are in the
    language of the page.
    """
    address = _creator_url('show_creator', creator)
    monkeypatch.setattr(Creator, 'portrait',
                        property(lambda self: _image(False)))
    monkeypatch.setattr(Creator, 'samplescan',
                        property(lambda self: _image(False)))
    page = _page(client, address, language)
    monkeypatch.setattr(Creator, 'samplescan',
                        property(lambda self: _image(True)))
    pending = _page(client, address, language)

    assert _missing(page, [_in(language, text) for text in IMAGES[:4]]) == []
    assert _in(language, IMAGES[4]) in pending


@in_each_language
@pytest.mark.django_db
def test_detail_pages(client, catalogs, creator, language):
    """
    The title, the labels and the heading of the page of a signature,
    relation, school, degree, membership, influence or other work are in
    the language of the page.
    """
    missing = []
    for name, labels, heading in DETAIL_PAGES:
        page = _page(client, reverse(name, args=[9501]), language)
        expected = [_in(language, label) for label in labels]
        if heading:
            expected.append(_in(language, heading) % {
              'creator': LINK, 'influence': 'Some Influence'})
        missing += [(name, text) for text in _missing(page, expected)]

    assert missing == []


@in_each_language
@pytest.mark.django_db
def test_table_columns(client, catalogs, creator, language):
    """
    The columns of the co-creator list, of the creator search and of the
    list of the creator names of a series are in the language of the page.
    """
    co_creators = _page(client, _creator_url('creator_creators', creator),
                        language)
    search = _page(client, reverse('creator_by_name',
                                   kwargs={'creator_name': NAME}), language)
    names = _page(client, reverse('series_creator_names',
                                  kwargs={'series_id': 9501}), language)

    assert _missing(co_creators, [
      _in(language, column)
      for column in ('Creator Name', 'Issues', 'First Credit', 'Role')]) == []
    assert _missing(search, [_in(language, column)
                             for column in COLUMNS[:5]]) == []
    assert _missing(names, [_in(language, 'Creator Name'),
                            _in(language, 'Used Name')]) == []


@pytest.mark.django_db
def test_english_pages_keep_their_texts(client, catalogs, creator, editor):
    """In English the pages show the texts as before."""
    page = _page(client, _creator_url('show_creator', creator))
    other = _page(client, reverse('show_creator', args=[9502]))
    work = _page(client, reverse('show_creator_non_comic_work', args=[9501]))
    one_name, two_names, five_names = [
      _page(client, reverse('show_creator_relation', args=[RELATIONS[number]]))
      for number in (1, 2, 5)]

    assert _missing(page, [
      'Born:', '1950 March 5  in Some City, Testland P',
      '2010 month? day?  in ?', 'using the names:', 'using the name:',
      'Years:</strong> 1975 - 1976', 'Year:</strong> 1980',
      'Years:</strong> 1990; 1992; 1994; 1996; 1998',
      'Add Art Influence', 'Creator at my.comics.org']) == []
    assert not [code for code in LANGUAGES if '[%s]' % code in page]
    assert 'year? month? day?  in ?' in other
    assert 'Using Creator Name:' in one_name
    assert 'Using Creator Names:' not in one_name
    assert 'Using Creator Names:' in two_names
    assert 'Using Creator Names:' in five_names
    assert LINK + ' - Other Work' in work
