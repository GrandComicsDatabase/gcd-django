"""
The pages of a publisher, brand group, brand emblem, brand use, indicia
publisher, printer, indicia printer, award and received award, the lists
of the brand groups, brand emblems and indicia publishers of a publisher,
the columns of the publisher tables, the "Indicia Publisher" and
"Publisher's Brand Emblem" columns of the issue tables and the "Country"
filter of the searches by name show their texts in the language of the
page when the message file of that language translates them.
Three texts are not checked here: the "Issues" column of the publisher
tables, the "Issues" column of the indicia printers of a printer and
the words after the number of issues of a brand group and a brand
emblem. Another change gives them new words, and they are marked for
translation with those words. Six
languages stand for all, with their different plural rules: Italian,
German, Spanish, French, Serbian and Japanese. No text of these pages
changes with a number, so no text has plural forms.
"""
import re

import polib
import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import translation
from django.utils.html import conditional_escape

from apps.gcd.models import (
    Award, Brand, BrandGroup, BrandUse, Cover, Image, IndiciaPrinter,
    IndiciaPublisher, Issue, Printer, Publisher, ReceivedAward, Series)
from apps.gcd.models.publisher import (
    BrandEmblemGroupTable, BrandEmblemPublisherTable, BrandEmblemSearchTable,
    BrandGroupEmblemTable, BrandGroupSearchTable, DailyChangesPublisherTable,
    IndiciaPublisherSearchTable, PrinterSearchTable, PublisherSearchTable)
from apps.indexer.models import Indexer
from apps.oi.models import RevisionLock
from apps.stddata.models import Country, Language

# The languages of the test and the plural rule of each, as the head of
# a message file writes it.
PLURAL_FORMS = {
    'it': 'nplurals=2; plural=(n != 1);',
    'de': 'nplurals=2; plural=(n != 1);',
    'es': 'nplurals=2; plural=(n != 1);',
    'fr': 'nplurals=2; plural=(n > 1);',
    'sr': 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && '
          'n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);',
    'ja': 'nplurals=1; plural=0;',
}
in_each_language = pytest.mark.parametrize('language', list(PLURAL_FORMS))

# The marked texts as their msgids; the test translation of each is the
# msgid after the code of the language in square brackets, "[it] Notes:".
LABELS = (
    'Comics Publishing:', 'Overall Publishing:', 'Comics Printing:',
    'Overall Printing:', 'Comics Published Between:', 'Country:',
    'Number of Issues:', 'Web Site:', 'Keywords:', 'Notes:',
    'No issues found.', 'No series found.', 'generic')
PUBLISHER = (
    'Indicia / Colophon Publishers:', "Publisher's Brand Groups:",
    "Publisher's Brand Emblems:", 'Number of Series:',
    'Number of Ongoing Series:', 'Covers by Month:', 'Issues by Month:',
    'using on-sale date', 'or', 'using publication date', 'Creator List:',
    'via linked story records', 'Add Indicia / Colophon Publisher',
    "Add Publisher's Brand Group", "Add Publisher's Brand Emblem",
    'Add Series')
BRANDS = (
    "Publisher's Brand Groups", "Publisher's Brand Emblem:",
    "Publisher's Brand Emblems:", "Publisher's brand emblem belongs to:",
    "Publisher's brand emblem is in use at:", 'Issues', 'Action', 'Edit',
    'Delete', 'is reserved', "Add Publisher's Brand Image",
    "Replace Publisher's Brand Image", "Delete Publisher's Brand Image",
    "Add Publisher's Brand Use", '%(emblem)s at %(publisher)s')
PRINTERS = ('Number of Indicia Printers:', 'Indicia Printers:',
            'Indicia Printers', 'Add Indicia Printer')
AWARDS = ('Award', 'Recipient', 'Year Awarded', 'Add Award',
          'Received Award', 'Award:', 'Award Name:', 'Award Year:',
          '[no name]', '%(award)s for %(recipient)s')
TITLES = ('Publisher', 'Indicia / Colophon Publisher',
          "Publisher's Brand Group", "Publisher's Brand Emblem",
          "Publisher's Brand Emblem Usage", 'Printer', 'Indicia Printer')
COLUMNS = ('Name', 'Began', 'Ended', 'Series', 'Brands',
           'Indicia / Colophon Publishers', 'Parent Publisher', 'Surrogate',
           'Yes', "Publisher's Brand Group(s)", 'Emblem', 'Brand Emblems',
           'Change History', 'Notes', 'Indicia Publisher')
# The label of the filter in the searches for publishers, indicia
# publishers and printers by name.
FILTERS = ('Country',)
# The image text of the random cover on the publisher, indicia publisher,
# brand group, brand emblem and brand use pages.
ALTS = ('Random Cover from Publisher', 'Random Cover from Indicia Publisher',
        'Random Cover from Brand', 'Random Cover from Brand Emblem',
        'Random Cover from %s')
# The description of a brand use, which the image text of its random
# cover holds, the heading of the lists of the brand groups, brand
# emblems and indicia publishers of a publisher, and the name of a
# generic brand emblem.
SENTENCES = ('emblem %(emblem)s was used from %(began)s to %(ended)s by '
             '%(publisher)s.', 'used at %(publisher)s', '%(name)s [generic]')
MSGIDS = sorted(set(LABELS + PUBLISHER + BRANDS + PRINTERS + AWARDS +
                    TITLES + COLUMNS + FILTERS + ALTS + SENTENCES))
# The test translation of each of the four whole image texts puts the
# name first, as in a language with another word order. A page shows it
# only when the code translates the whole text, not 'Random Cover from %s'
# with the name put in after.
NAME_FIRST = {alt: alt.replace('Random Cover from ', '') + ': Random Cover'
              for alt in ALTS[:4]}
# Data of the test publisher: its name, country, keyword and notes. The
# message files also hold a test translation of each, so that a page that
# sends a data value through the translation shows it.
DATA = ('Test Publisher', 'Testland Q', 'some keyword', 'Some notes.')


def _in(language, text):
    """The test translation of a text in the language."""
    return '[%s] %s' % (language, text)


def _all(language, texts):
    """The test translations of the texts in the language."""
    return [_in(language, text) for text in texts]


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    The message file of each test language holds a test translation of
    each marked text; a page asked with ?lang=<code> uses it.
    """
    settings.LANGUAGES = [('en', 'English')] + [
      (code, code) for code in PLURAL_FORMS]
    for code, plural_forms in PLURAL_FORMS.items():
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                            'Plural-Forms': plural_forms}
        for text in MSGIDS + list(DATA):
            catalog.append(polib.POEntry(
              msgid=text, msgstr=_in(code, NAME_FIRST.get(text, text))))
        folder = tmp_path / code / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


@pytest.fixture
def data(db):
    """
    A publisher with an indicia publisher, a brand group, a brand emblem
    in use and a generic one, a series with an issue, a printer with an
    indicia printer, and an award received by the issue, once with a
    name and once without. The ids are fixed so that the pages are the
    same on every run.
    """
    country = Country.objects.get_or_create(
      id=961, defaults={'code': 'q6', 'name': 'Testland Q'})[0]
    language = Language.objects.get_or_create(
      id=961, defaults={'code': 'q6', 'name': 'Testish Q'})[0]
    years = {'year_began': 1990, 'year_overall_began': 1985,
             'year_overall_ended': 2005, 'url': 'https://example.com/',
             'notes': 'Some notes.'}
    publisher = Publisher.objects.create(
      id=9601, name='Test Publisher', sort_name='Test Publisher',
      country=country, brand_count=1, indicia_publisher_count=1,
      series_count=1, issue_count=1, **years)
    publisher.keywords.add('some keyword')
    indicia_publisher = IndiciaPublisher.objects.create(
      id=9601, name='Test Indicia Publisher', parent=publisher,
      country=country, is_surrogate=True, **years)
    indicia_publisher.keywords.add('some keyword')
    group = BrandGroup.objects.create(id=9601, name='Test Brand Group',
                                      parent=publisher, **years)
    group.keywords.add('some keyword')
    emblem = Brand.objects.create(id=9601, name='Test Emblem', **years)
    emblem.keywords.add('some keyword')
    emblem.group.add(group)
    generic = Brand.objects.create(id=9602, name='Generic Emblem',
                                   generic=True, year_began=1990)
    BrandUse.objects.create(id=9601, publisher=publisher, emblem=emblem,
                            year_began=1990, notes='Use notes.')
    BrandUse.objects.create(id=9602, publisher=publisher, emblem=generic,
                            year_began=1990)
    series = Series.objects.create(
      id=9601, name='Test Series', sort_name='Test Series', year_began=1990,
      country=country, language=language, publisher=publisher,
      is_comics_publication=True, is_current=True, publication_dates='1990')
    issue = Issue.objects.create(id=9601, number='1', series=series,
                                 sort_code=1, publication_date='1990',
                                 key_date='1990-01-00')
    printer = Printer.objects.create(id=9601, name='Test Printer',
                                     country=country, indicia_printer_count=1,
                                     **years)
    printer.keywords.add('some keyword')
    indicia_printer = IndiciaPrinter.objects.create(
      id=9601, name='Test Indicia Printer', parent=printer, country=country,
      **years)
    indicia_printer.keywords.add('some keyword')
    award = Award.objects.create(id=9601, name='Some Award',
                                 notes='Award notes.')
    ReceivedAward.objects.create(id=9601, recipient=issue, award=award,
                                 award_name='Best Test', award_year=1999,
                                 notes='Received notes.')
    ReceivedAward.objects.create(id=9602, recipient=issue, award=award,
                                 no_award_name=True, award_year=2000)
    return publisher


@pytest.fixture
def editor(data, client):
    """An indexer is logged in."""
    user = User.objects.create_user('some.indexer')
    Indexer.objects.create(user=user, country_id=961)
    client.force_login(user)


def _page(client, address, language=None):
    """
    The HTML of the page at the address. Only the escaped apostrophe is
    turned back, so that a link sent as text is not taken for a link.
    """
    response = client.get(address, {'lang': language} if language else {})
    assert response.status_code == 200
    return response.content.decode().replace('&#x27;', "'")


def _missing(page, texts):
    """The texts of the list that the page does not show."""
    return [text for text in texts if text not in page]


PAGES = [
  ('show_publisher', 'publisher_id', 'Publisher',
   ('Comics Publishing:', 'Overall Publishing:', 'Country:',
    'Number of Issues:', 'Web Site:', 'Keywords:', 'Notes:') + PUBLISHER),
  ('show_indicia_publisher', 'indicia_publisher_id',
   'Indicia / Colophon Publisher',
   ('Indicia / Colophon Publishers', 'Comics Publishing:',
    'Overall Publishing:', 'Country:', 'Number of Issues:', 'Web Site:',
    'Keywords:', 'Notes:', 'No issues found.')),
  ('show_brand_group', 'brand_group_id', "Publisher's Brand Group",
   ("Publisher's Brand Groups", 'Comics Publishing:', 'Overall Publishing:',
    'Number of Issues:', 'Web Site:', 'Keywords:', 'Notes:',
    "Publisher's Brand Emblems:", 'No issues found.',
    "Add Publisher's Brand Emblem", "Publisher's Brand Emblem", 'Began',
    'Ended')),
  ('show_brand', 'brand_id', "Publisher's Brand Emblem",
   ('Comics Publishing:', 'Overall Publishing:', 'Number of Issues:',
    "Publisher's Brand Emblem:", 'Web Site:',
    'Keywords:', 'Notes:', "Publisher's brand emblem belongs to:",
    "Publisher's brand emblem is in use at:", 'Publisher', 'Began', 'Ended',
    'Issues', 'Action', 'Edit', 'Delete', 'No issues found.',
    "Add Publisher's Brand Image", "Add Publisher's Brand Use",
    "Publisher's Brand Group", 'Parent Publisher')),
  ('show_printer', 'printer_id', 'Printer',
   ('Comics Printing:', 'Overall Printing:', 'Country:',
    'Number of Indicia Printers:', 'Number of Issues:', 'Web Site:',
    'Keywords:', 'Notes:', 'Indicia Printers:', 'Indicia Printer', 'Began',
    'Ended', 'Add Indicia Printer')),
  ('show_indicia_printer', 'indicia_printer_id', 'Indicia Printer',
   ('Indicia Printers', 'Comics Printing:', 'Overall Printing:',
    'Country:', 'Number of Issues:', 'Web Site:', 'Keywords:', 'Notes:')),
  ('show_award', 'award_id', 'Award',
   ('Notes:', 'Name', 'Recipient', 'Year Awarded', 'Add Award',
    '[no name]')),
]


@pytest.mark.parametrize('name, kwarg, title, texts', PAGES)
@in_each_language
@pytest.mark.django_db
def test_page(client, catalogs, editor, language, name, kwarg, title,
              texts):
    """
    The title, labels, headings, columns and buttons of the page are in
    the language of the page.
    """
    page = _page(client, reverse(name, kwargs={kwarg: 9601}), language)

    assert _missing(page, ['GCD :: %s ::' % _in(language, title)] +
                    _all(language, texts)) == []


# The pages with a table that their template writes by hand, and its
# columns, except "Issues" of the printer (see the module docstring).
HEADER_CELLS = [
  ('show_award', 'award_id', ('Name', 'Recipient', 'Year Awarded')),
  ('show_brand', 'brand_id',
   ('Publisher', 'Began', 'Ended', 'Notes', 'Issues', 'Action')),
  ('show_printer', 'printer_id', ('Indicia Printer', 'Began', 'Ended')),
]


@pytest.mark.parametrize('name, kwarg, columns', HEADER_CELLS)
@in_each_language
@pytest.mark.django_db
def test_header_cells(client, catalogs, editor, language, name, kwarg,
                      columns):
    """
    Each header cell of the table is in the language of the page. The
    whole cell is compared, because the title, the labels and the other
    tables of the page have the same words. Only the header row of a
    table written by hand has a background color.
    """
    page = _page(client, reverse(name, kwargs={kwarg: 9601}), language)
    rows = re.findall(r'<tr class="bg-blue-100 [^"]*">(.*?)</tr>', page,
                      re.DOTALL)

    assert len(rows) == 1
    cells = [cell.strip()
             for cell in re.findall(r'<th>([^<]*)</th>', rows[0])]
    assert _missing(cells, _all(language, columns)) == []


@pytest.mark.parametrize('kind', ['covers', 'issues'])
@in_each_language
@pytest.mark.django_db
def test_month_links(client, catalogs, data, language, kind):
    """
    The two links to the covers by month and the two to the issues by
    month, and the "or" between them, are in the language of the page.
    Each link is found by its address, because both pairs have the same
    words.
    """
    on_sale, pub_date = [
      reverse('publisher_monthly_%s_%s' % (kind, date),
              kwargs={'publisher_id': 9601})
      for date in ('on_sale', 'pub_date')]

    page = _page(client, reverse('show_publisher',
                                 kwargs={'publisher_id': 9601}), language)
    links = re.findall(
      r"<a\s+href='%s'\s*>([^<]*)</a>([^<]*)<br>\s*"
      r"<a\s+href='%s'\s*>([^<]*)</a>" % (on_sale, pub_date), page)

    assert [[text.strip() for text in link] for link in links] == [
      _all(language, ('using on-sale date', 'or',
                      'using publication date'))]


@in_each_language
@pytest.mark.django_db
def test_publisher_without_series(client, catalogs, data, language):
    """A publisher with no series says so in the language of the page."""
    Series.objects.filter(id=9601).update(deleted=True)

    page = _page(client, reverse('show_publisher',
                                 kwargs={'publisher_id': 9601}), language)

    assert _in(language, 'No series found.') in page


@in_each_language
@pytest.mark.django_db
def test_publisher_data_as_stored(client, catalogs, data, language):
    """
    The name, country, keyword and notes of the publisher are data, not
    texts of the site: the page shows them as stored in every language,
    even when the message file holds a text with the same words.
    """
    page = _page(client, reverse('show_publisher',
                                 kwargs={'publisher_id': 9601}), language)

    assert _missing(page, DATA) == []
    assert [text for text in DATA if _in(language, text) in page] == []


@in_each_language
@pytest.mark.django_db
def test_generic_emblem(client, catalogs, data, language):
    """A generic brand emblem is called so in the language of the page."""
    page = _page(client, reverse('show_brand', kwargs={'brand_id': 9602}),
                 language)

    assert _in(language, 'generic') in page


@in_each_language
@pytest.mark.django_db
def test_generic_brand_use(client, catalogs, data, language):
    """
    The page of the use of a generic brand emblem, which has no image,
    calls the emblem generic in the language of the page.
    """
    page = _page(client, reverse('show_brand_use',
                                 kwargs={'brand_use_id': 9602}), language)

    assert _in(language, 'generic') in page


@in_each_language
@pytest.mark.django_db
def test_generic_emblem_name(client, catalogs, data, language):
    """
    The name of a generic brand emblem says that it is generic in the
    language of the page, on its own page and on the page of its use.
    """
    name = _in(language, '%(name)s [generic]') % {'name': 'Generic Emblem'}

    emblem = _page(client, reverse('show_brand', kwargs={'brand_id': 9602}),
                   language)
    use = _page(client, reverse('show_brand_use',
                                kwargs={'brand_use_id': 9602}), language)

    assert [kind for kind, page in (('emblem', emblem), ('use', use))
            if name not in page] == []


@in_each_language
@pytest.mark.django_db
def test_reserved_brand_use(client, catalogs, editor, language):
    """
    A use of the emblem with a pending change says so in the language of
    the page.
    """
    RevisionLock.objects.create(
      locked_object=BrandUse.objects.get(id=9601))

    page = _page(client, reverse('show_brand', kwargs={'brand_id': 9601}),
                 language)

    assert _in(language, 'is reserved') in page


@in_each_language
@pytest.mark.django_db
def test_emblem_image_buttons(client, catalogs, editor, monkeypatch,
                              language):
    """
    The buttons that replace and delete the image of an emblem are in the
    language of the page.
    """
    image = Image(id=9601)
    monkeypatch.setattr(Brand, 'emblem', property(lambda self: image))
    monkeypatch.setattr(Image, 'scaled_image_url',
                        property(lambda self: '/static/img/avatar.png'))

    page = _page(client, reverse('show_brand', kwargs={'brand_id': 9601}),
                 language)

    assert _missing(page, _all(language, (
      "Replace Publisher's Brand Image",
      "Delete Publisher's Brand Image"))) == []


@in_each_language
@pytest.mark.django_db
def test_brand_use_page(client, catalogs, data, language):
    """
    The title, the heading at the top and at the bottom and the labels of
    a brand use are in the language of the page.
    """
    links = '<a href="%s">Test Emblem</a> at <a href="%s">%s</a>' % (
      reverse('show_brand', kwargs={'brand_id': 9601}),
      reverse('show_publisher', kwargs={'publisher_id': 9601}),
      'Test Publisher')
    title = "Publisher's Brand Emblem Usage"

    page = _page(client, reverse('show_brand_use',
                                 kwargs={'brand_use_id': 9601}), language)

    assert page.count(_in(language, links)) == 2
    assert _missing(page, ['GCD :: %s ::' % _in(language, title)] +
                    _all(language, ['Comics Published Between:',
                                    'Number of Issues:',
                                    "Publisher's Brand Emblem:", 'Notes:',
                                    'No issues found.'])) == []


@in_each_language
@pytest.mark.django_db
def test_received_award_page(client, catalogs, data, language):
    """
    The title, heading and labels of a received award are in the language
    of the page, and so is the name of an award that has none.
    """
    issue = Issue.objects.get(id=9601)
    heading = 'Best Test for <a href="%s">%s</a>' % (
      issue.get_absolute_url(), issue)
    page = _page(client, reverse('show_received_award',
                                 kwargs={'received_award_id': 9601}),
                 language)
    unnamed = _page(client, reverse('show_received_award',
                                    kwargs={'received_award_id': 9602}),
                    language)

    assert _missing(page, [
      'GCD :: %s ::' % _in(language, 'Received Award'),
      _in(language, heading)] + _all(language, [
        'Award:', 'Award Name:', 'Award Year:', 'Notes:'])) == []
    assert _in(language, '[no name]') in unnamed


def _api_names(client, language=None):
    """
    The names of the recipients of the test award, as the API v2 gives
    them, by received award id.
    """
    response = client.get(
      reverse('api-v2-award-recipients', kwargs={'pk': 9601}),
      {'lang': language} if language else {},
      HTTP_ACCEPT='application/json')
    assert response.status_code == 200
    return {row['id']: row['name'] for row in response.json()['results']}


@in_each_language
@pytest.mark.django_db
def test_api_received_award_without_name(client, catalogs, data,
                                         language):
    """
    The API v2 gives the name of a received award that has none in the
    language of ?lang=, and in English when the request names no
    language; a received award with a name keeps it.
    """
    english = _api_names(client)
    named = _api_names(client, language)

    assert english == {9601: 'Best Test', 9602: '[no name]'}
    assert named == {9601: 'Best Test',
                     9602: _in(language, '[no name]')}


@pytest.mark.parametrize('list_name, columns', [
  ('brands', ("Publisher's Brand Group", 'Began', 'Ended',
              'Brand Emblems')),
  ('brand_uses', ("Publisher's Brand Emblem", "Publisher's Brand Group(s)",
                  'Emblem', 'Began', 'Ended')),
  ('indicia_publishers', ('Indicia / Colophon Publisher', 'Surrogate',
                          'Yes', 'Began', 'Ended')),
])
@in_each_language
@pytest.mark.django_db
def test_publisher_list(client, catalogs, data, language, list_name,
                        columns):
    """
    The heading and the columns of the lists of the brand groups, brand
    emblems and indicia publishers of a publisher are in the language of
    the page; the heading links the publisher.
    """
    heading = 'used at <a href="%s">Test Publisher</a>' % reverse(
      'show_publisher', kwargs={'publisher_id': 9601})

    page = _page(client, '/publisher/9601/%s/' % list_name, language)

    assert _missing(page, _all(language, (heading,) + columns)) == []


@pytest.mark.parametrize('table_class, model', [
  (BrandGroupEmblemTable, BrandGroup),
  (BrandEmblemGroupTable, Brand),
  (BrandEmblemPublisherTable, BrandUse),
])
@in_each_language
@pytest.mark.django_db
def test_notes_column(catalogs, data, language, table_class, model):
    """
    The column of the notes in the lists of the brand groups of an
    emblem, of the emblems of a brand group and of the emblems of a
    publisher is in the language of the page.
    """
    with translation.override(language):
        table = table_class(model.objects.filter(id=9601))
        headers = [str(column.header) for column in table.columns]

    assert _in(language, 'Notes') in headers


@pytest.mark.parametrize('table_class, model, columns', [
  (PublisherSearchTable, Publisher,
   ('Publisher', 'Series', 'Brands', 'Indicia / Colophon Publishers',
    'Began', 'Ended')),
  (IndiciaPublisherSearchTable, IndiciaPublisher,
   ('Indicia / Colophon Publisher', 'Parent Publisher', 'Began', 'Ended')),
  (BrandGroupSearchTable, BrandGroup,
   ("Publisher's Brand Group", 'Parent Publisher', 'Began', 'Ended')),
  (BrandEmblemSearchTable, Brand,
   ('Emblem', "Publisher's Brand Emblem", "Publisher's Brand Group(s)",
    'Began', 'Ended')),
  (PrinterSearchTable, Printer, ('Name', 'Began', 'Ended')),
])
@in_each_language
@pytest.mark.django_db
def test_search_table_columns(catalogs, data, language, table_class, model,
                              columns):
    """
    The columns of the search results for these objects are in the
    language of the page, except the column of the number of issues
    (see the module docstring).
    """
    with translation.override(language):
        table = table_class(model.objects.filter(id=9601))
        headers = [str(column.header) for column in table.columns
                   if column.name != 'issue_count']

    assert sorted(headers) == sorted(_all(language, columns))


@in_each_language
@pytest.mark.django_db
def test_daily_changes_publisher_table(catalogs, data, language):
    """
    The table of the publishers changed on a day names its columns and
    the link to the change history in the language of the page. The link
    is sent as a link, not as text.
    """
    with translation.override(language):
        table = DailyChangesPublisherTable(Publisher.objects.filter(id=9601))
        headers = [str(column.header) for column in table.columns]
        link = table.render_change_history(data)

    assert _missing(headers, [_in(language, 'Publisher') + ' (1)',
                              _in(language, 'Change History')]) == []
    assert conditional_escape(link) == (
      '<a href="/publisher/9601/history">%s</a>' %
      _in(language, 'Change History'))


@pytest.fixture
def cover(data):
    """
    The issue of the test series has the indicia publisher and the brand
    emblem of the test publisher and one cover, so that the publisher,
    indicia publisher, brand group, brand emblem and brand use pages all
    pick that cover as their random cover, and the last four list the
    issue in their issue table.
    """
    issue = Issue.objects.get(id=9601)
    issue.indicia_publisher_id = 9601
    issue.save()
    issue.brand_emblem.add(9601)
    Cover.objects.create(issue=issue)


# The pages with an issue table and its columns that name an indicia
# publisher or a brand emblem.
ISSUE_TABLES = [
  ('show_indicia_publisher', 'indicia_publisher_id',
   ("Publisher's Brand Emblem",)),
  ('show_brand_group', 'brand_group_id',
   ("Publisher's Brand Emblem", 'Indicia Publisher')),
  ('show_brand', 'brand_id', ('Indicia Publisher',)),
  ('show_brand_use', 'brand_use_id', ('Indicia Publisher',)),
]


def _issue_columns(client, name, kwarg, language):
    """
    The column names of the issue table of the page. They come from that
    table, because the brand group page has the same words in the table
    of its brand emblems.
    """
    response = client.get(reverse(name, kwargs={kwarg: 9601}),
                          {'lang': language})
    assert response.status_code == 200
    with translation.override(language):
        return [str(column.header)
                for column in response.context['table'].columns]


@pytest.mark.parametrize('name, kwarg, columns', ISSUE_TABLES)
@in_each_language
@pytest.mark.django_db
def test_issue_table_columns(client, catalogs, cover, language, name, kwarg,
                             columns):
    """
    The columns of the indicia publisher and of the brand emblem in the
    issue table of the page are in the language of the page.
    """
    headers = _issue_columns(client, name, kwarg, language)

    assert _missing(headers, _all(language, columns)) == []


# The searches by name with a filter by country, and the name to search.
SEARCHES = [
  ('publisher_by_name', 'publisher_name', 'Test Publisher'),
  ('indicia_publisher_by_name', 'ind_pub_name', 'Test Indicia Publisher'),
  ('printer_by_name', 'printer_name', 'Test Printer'),
]


def _filter_labels(client, name, kwarg, value, language=None):
    """The labels of the filters of the search for the name."""
    page = _page(client, reverse(name, kwargs={kwarg: value}), language)
    return re.findall(r'<label[^>]*>([^<]*)</label>', page)


@pytest.mark.parametrize('name, kwarg, value', SEARCHES)
@in_each_language
@pytest.mark.django_db
def test_country_filter(client, catalogs, data, settings, language, name,
                        kwarg, value):
    """
    The label of the country filter in the searches by name is in the
    language of the page.
    """
    settings.USE_ELASTICSEARCH = False

    labels = _filter_labels(client, name, kwarg, value, language)

    assert _in(language, 'Country') in labels


@pytest.mark.django_db
def test_english_pages_keep_their_texts(client, catalogs, editor, cover,
                                        settings):
    """
    In English the pages show the texts as before, with no test
    translation of any language; the white space between the words may
    change.
    """
    publisher = _page(client, reverse('show_publisher',
                                      kwargs={'publisher_id': 9601}))
    use = _page(client, reverse('show_brand_use',
                                kwargs={'brand_use_id': 9601}))
    received = _page(client, reverse('show_received_award',
                                     kwargs={'received_award_id': 9602}))
    brands = _page(client, '/publisher/9601/brands/')
    generic = _page(client, reverse('show_brand', kwargs={'brand_id': 9602}))
    settings.USE_ELASTICSEARCH = False

    assert _missing(publisher, [
      'GCD :: Publisher :: Test Publisher', 'Comics Publishing:',
      'Overall Publishing:', "Add Publisher's Brand Emblem",
      'Publisher at my.comics.org']) == []
    assert [code for code in PLURAL_FORMS
            if '[%s]' % code in publisher + use + received + brands +
            generic] == []
    assert ' '.join(use.split()).count('Test Emblem</a> at <a') == 2
    assert 'Comics Published Between:' in use
    assert '[no name]' in received
    assert 'Generic Emblem [generic]' in generic
    assert 'used at <a href="%s">Test Publisher</a>' % reverse(
      'show_publisher', kwargs={'publisher_id': 9601}) in brands
    assert [name for name, kwarg, columns in ISSUE_TABLES
            if _missing(_issue_columns(client, name, kwarg, 'en'),
                        columns)] == []
    assert [name for name, kwarg, value in SEARCHES
            if 'Country' not in _filter_labels(client, name, kwarg,
                                               value)] == []


# The pages with a random cover, and the image text of that cover in
# English, as on beta.
COVER_PAGES = [
  ('show_publisher', 'publisher_id', 'Random Cover from Publisher'),
  ('show_indicia_publisher', 'indicia_publisher_id',
   'Random Cover from Indicia Publisher'),
  ('show_brand_group', 'brand_group_id', 'Random Cover from Brand'),
  ('show_brand', 'brand_id', 'Random Cover from Brand Emblem'),
]
BRAND_USE_TEXT = ('emblem Test Emblem was used from 1990 to ? by Test '
                  'Publisher.')


@pytest.mark.parametrize('name, kwarg, alt', COVER_PAGES)
@in_each_language
@pytest.mark.django_db
def test_random_cover_text(client, catalogs, cover, language, name, kwarg,
                           alt):
    """The image text of the random cover is in the language of the page."""
    page = _page(client, reverse(name, kwargs={kwarg: 9601}), language)

    assert 'alt="%s"' % _in(language, NAME_FIRST[alt]) in page


@in_each_language
@pytest.mark.django_db
def test_brand_use_random_cover_text(client, catalogs, cover, language):
    """
    The image text of the random cover of a brand use is in the language
    of the page, and so is the description of the brand use inside it:
    its words come from the code, only the names and years are data.
    """
    page = _page(client, reverse('show_brand_use',
                                 kwargs={'brand_use_id': 9601}), language)

    assert 'alt="%s"' % (_in(language, 'Random Cover from %s')
                         % _in(language, BRAND_USE_TEXT)) in page


@pytest.mark.django_db
def test_english_random_cover_text(client, catalogs, cover):
    """In English the image text of each random cover is as before."""
    pages = [(_page(client, reverse(name, kwargs={kwarg: 9601})), alt)
             for name, kwarg, alt in COVER_PAGES]
    pages.append((_page(client, reverse('show_brand_use',
                                        kwargs={'brand_use_id': 9601})),
                  'Random Cover from ' + BRAND_USE_TEXT))

    assert [alt for page, alt in pages if 'alt="%s"' % alt not in page] == []
