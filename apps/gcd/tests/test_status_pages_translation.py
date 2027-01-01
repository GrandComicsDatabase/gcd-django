"""
The pages of the data download, the international statistics, the daily
changes, the covers to replace, the projects, the donations, the privacy
policy and the site-down notice show their texts in the language of the
page when the message file translates them, and their counts take the
plural forms of the language.
"""
import html
import re
import runpy
import sys
from datetime import date
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import polib
import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import translation
from django.utils.translation import trans_real

from apps.gcd.models import (
    Brand, BrandGroup, Character, Cover, Creator, Feature, FeatureType, Group,
    Image, ImageType, IndiciaPublisher, Issue, Publisher, Series, SeriesBond,
    SeriesBondType, Story, StoryType)
from apps.gcd.views import read_only
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (
    CTYPES, BrandGroupRevision, BrandRevision, Changeset, CharacterRevision,
    CreatorRevision, FeatureRevision, GroupRevision, ImageRevision,
    IndiciaPublisherRevision, IssueRevision, PublisherRevision,
    SeriesBondRevision, SeriesRevision)
from apps.stats.models import CountStats, Download
from apps.stddata.forms import DateForm
from apps.stddata.models import Country, Date, Language

# The marked texts as the English page shows them, long ones by their
# first words; the test translation puts "[it] " before each.
DOWNLOAD = (
    'GCD Data Dumps', 'Data License', 'By downloading the data dump',
    'For details, please read the following Board Resolutions:',
    'Data License and crediting guidelines',
    'Data distribution policy', 'Upgrade Data License to CC BY-SA 4.0',
    'Technical and Licensing Contact Information',
    'All questions about licensing', 'A mailing list you may join',
    'A low-traffic announcement-only list', 'Documentation',
    'The data is offered in three files', 'We used to offer a dump',
    'Additional formats are under investigation',
    '<a href="https://docs.comics.org/wiki/Current_Schema">Schema',
    'Downloads', 'Date of the last update and size', 'never',
    '[Optional] Purpose:',
    'Private use', 'Public / Non-Commercial use', 'Public / Commercial use',
    '[Optional] How or where do you plan to use the data?',
    'I have read and accept the GCD data licensing terms',
    'Download MySQL Dump', 'Download Name-Value Dump',
    'Download SQLite Dump')
STATISTICS = ('International Statistics', 'Reorder')
DAILY_CHANGES = (
    'Daily Changes', 'Images', 'Creator (1)', 'Brand Group (1)',
    'Brand (1)', 'Indicia Publisher (1)', 'Parent', '# Issues',
    'Year Began', 'Year Ended', 'Surrogate?', 'Yes',
    'Numbering From', 'Continues In', 'Change History',
    'Creators (1)', 'Brand Groups (1)', 'Brand Emblems (1)',
    'Indicia Publishers (1)', 'Series Bonds (1)', 'Brand emblem',
    'Indicia Scan', 'Statement of ownership')
# The headings of each table of the daily changes, in their order.
DAILY_HEADINGS = {
    'Creators': ('Creator (1)', 'Change History'),
    'Brand Groups': ('Brand Group (1)', 'Parent', '# Issues', 'Year Began',
                     'Year Ended', 'Change History'),
    'Brand Emblems': ('Brand (1)', 'Group', '# Issues', 'Year Began',
                      'Year Ended', 'Change History'),
    'Indicia Publishers': (
      'Indicia Publisher (1)', 'Parent', '# Issues', 'Year Began',
      'Year Ended', 'Surrogate?', 'Change History'),
    'Series Bonds': ('Numbering From', 'Continues In', 'Change History'),
    'Images': ('Image', 'Change History'),
}
COVERS = (
    'Covers To Replace', 'all marked covers',
    'marked for replacement for series starting with T',
    'A click on the cover leads', 'Upload Replacement Cover')
SEVERAL_COVERS = (
    'Issues with Several Covers', 'Issues: with several covers',
    'Displaying 1 to 1 of 1 issue with several covers.',
    'Submit')
PAGES = (
    ('projects_toc', ('Projects Overview',
                      'Overview of Current Data Projects',
                      'Issues with several covers to move to variants',
                      'Stories with type filler',
                      'Special projects page in the wiki')),
    ('donate', ('Donations', 'The GCD is available for public use',
                'Donations are accepted from most countries',
                'The Grand Comicbook Database Foundation, Inc.',
                'The Grand Comicbook Database Foundation Board')),
    ('donate_thanks', ('Donations', 'Thanks',
                       'Thank you for your donation!')),
    ('privacy', ('GCD Privacy Policy', 'Privacy Policy',
                 'The Grand Comics Database <strong>',
                 'We ask for personal information',
                 'When a visitor requests or reads a page',
                 'Please <a href="mailto:contact@comics.org">',
                 'Cookies', 'We do use')),
    ('gcd_history_award', ('Comics History Award',)))


class _Bracketed(trans_real.DjangoTranslation):
    """The test translation: "[it] " before every marked text."""

    def gettext(self, message):
        """The message after "[it] "."""
        return '[it] ' + message

    def ngettext(self, singular, plural, number):
        """The form for the number after "[it] "."""
        return '[it] ' + (singular if number == 1 else plural)


class _Enclosed(_Bracketed):
    """
    The test translation with " [end]" after every marked text too: a
    name inside a sentence comes before it, one added after the marked
    text comes after it.
    """

    def gettext(self, message):
        """The message between "[it] " and " [end]"."""
        return super().gettext(message) + ' [end]'


@pytest.fixture
def italian(monkeypatch):
    """
    A page asked with ?lang=it, or rendered in Italian, uses the test
    translation. A request leaves its language active, so the end of the
    test turns the active translation off.
    """
    monkeypatch.setitem(trans_real._translations, 'it', _Bracketed('it'))
    yield
    translation.deactivate()


def _text(content):
    """The page as a reader gets its text, white space collapsed."""
    if isinstance(content, bytes):
        content = content.decode()
    return ' '.join(html.unescape(content).split())


def _assert_italian(content, texts):
    """Each of the texts is on the page after "[it] "."""
    _assert_shown(content, ['[it] ' + text for text in texts])


def _assert_marked_alone(content, tag, texts):
    """
    Each of the texts after "[it] " is all that an element of that tag
    holds: a longer text that starts the same does not count.
    """
    held = [_text(text) for text in re.findall(
      '<%s(?: [^>]*)?>(.*?)</%s>' % (tag, tag), content.decode(),
      re.DOTALL)]
    missing = [text for text in texts if '[it] ' + text not in held]
    assert not missing


def _tables(content):
    """The tables of the daily changes by the id that is before each."""
    return dict(re.findall(r'<a id="([^"]+)"></a>\s*(<table.*?</table>)',
                           content.decode(), re.DOTALL))


def _assert_shown(content, texts):
    """Each of the texts is on the page."""
    page = _text(content)
    missing = [text for text in texts if _text(text) not in page]
    assert not missing


def site_data():
    """
    A member with an approved change of today of a creator, a brand group,
    a brand, an indicia publisher, a series bond, a brand emblem and the
    scans of the indicia and of the ownership statement of an issue; the
    statistics of a language and a country; an issue on sale today with
    two covers, one marked for replacement, from the publisher that the
    list of issues with several covers shows first. Returns the member.
    """
    country = Country.objects.get_or_create(
      id=961, defaults={'code': 'q6', 'name': 'Testland Q'})[0]
    language = Language.objects.get_or_create(
      id=961, defaults={'code': 'q6', 'name': 'Testish Q'})[0]
    publisher = Publisher.objects.create(
      id=709, name='Test Publisher', country=country, year_began=1990)
    series = [Series.objects.create(
      id=9600 + number, name='Test Series %d' % number,
      sort_name='Test Series %d' % number, year_began=1990, country=country,
      language=language, publisher=publisher, is_comics_publication=True,
      publication_dates='1990') for number in (1, 2)]
    issue = Issue.objects.create(
      id=9601, number='1', series=series[0], sort_code=1,
      publication_date='1990', key_date='1990-01-00',
      on_sale_date=date.today().isoformat())
    Cover.objects.create(id=9601, issue=issue, marked=True)
    Cover.objects.create(id=9602, issue=issue)
    CountStats.objects.init_stats(language=language)
    CountStats.objects.init_stats(country=country)

    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    member = User.objects.create_user('some.indexer')
    Indexer.objects.create(user=member, country=country, imps=1)
    creator = Creator.objects.create(
      id=9601, gcd_official_name='Some Creator', sort_name='Creator, Some',
      birth_date=Date.objects.create(year='1950'),
      death_date=Date.objects.create())
    brand_group = BrandGroup.objects.create(
      id=9601, name='Test Brand Group', parent=publisher, year_began=1990)
    brand = Brand.objects.create(id=9601, name='Test Brand',
                                 year_began=1990)
    brand.group.add(brand_group)
    indicia_publisher = IndiciaPublisher.objects.create(
      id=9601, name='Test Indicia Publisher', parent=publisher,
      country=country, is_surrogate=True)
    bond = SeriesBond.objects.create(
      id=9601, origin=series[0], target=series[1],
      bond_type=SeriesBondType.objects.get_or_create(
        id=1, defaults={'name': 'numbering',
                        'description': 'numbering continues'})[0])
    images = []
    for name, pictured in (('BrandScan', brand), ('IndiciaScan', issue),
                           ('SoOScan', issue)):
        image_type = ImageType.objects.get_or_create(
          name=name, defaults={'description': name, 'unique': True})[0]
        images.append(Image.objects.create(
          content_type=ContentType.objects.get_for_model(pictured),
          object_id=pictured.id, type=image_type))
    for change_type, model, values in (
      ('creator', CreatorRevision, {'creator': creator}),
      ('brand_group', BrandGroupRevision, {'brand_group': brand_group}),
      ('brand', BrandRevision, {'brand': brand}),
      ('indicia_publisher', IndiciaPublisherRevision,
       {'indicia_publisher': indicia_publisher, 'country': country}),
      ('series_bond', SeriesBondRevision, {'series_bond': bond}),
      *[('image', ImageRevision, {'image': image, 'type': image.type})
        for image in images],
    ):
        model.objects.create(changeset=Changeset.objects.create(
          indexer=member, state=states.APPROVED,
          change_type=CTYPES[change_type]), **values)
    return member


# The texts with a number: singular, plural, and what the test translation
# shows after "[<language> <form>]".
PLURALS = (
    ('You have started a download of this file within the last '
     '%(minutes)d minute.  Please check your download window.  If you '
     'need to start a new download, please wait at least %(minutes)d '
     'minute in order to avoid consuming excess bandwidth.',
     'You have started a download of this file within the last '
     '%(minutes)d minutes.  Please check your download window.  If you '
     'need to start a new download, please wait at least %(minutes)d '
     'minutes in order to avoid consuming excess bandwidth.',
     'minutes %(minutes)d'),
    ('Displaying %(start)s to %(end)s of %(total)s issue with several '
     'covers.',
     'Displaying %(start)s to %(end)s of %(total)s issues with several '
     'covers.',
     'issues %(total)s'))
# The plural rule of each language, and the form it gives 0, 1, 2 and 5.
PLURAL_FORMS = {
    'it': ('nplurals=2; plural=(n != 1);', {0: 1, 1: 0, 2: 1, 5: 1}),
    'de': ('nplurals=2; plural=(n != 1);', {0: 1, 1: 0, 2: 1, 5: 1}),
    'fr': ('nplurals=2; plural=(n > 1);', {0: 0, 1: 0, 2: 1, 5: 1}),
    'es': ('nplurals=2; plural=(n != 1);', {0: 1, 1: 0, 2: 1, 5: 1}),
    'sr': ('nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && '
           'n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);',
           {0: 2, 1: 0, 2: 1, 5: 2}),
    'ja': ('nplurals=1; plural=0;', {0: 0, 1: 0, 2: 0, 5: 0})}
# The publishers of the list of issues with several covers that have so
# many of them: each is a choice of the list.
COUNTS = {0: 1984, 1: 1082, 2: 4475, 5: 78}


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    A message file in each of the six languages, with its plural rule:
    each form of a text with a number is "[<language> <form>]" and the
    number.
    """
    for language, (rule, _) in PLURAL_FORMS.items():
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                            'Plural-Forms': rule}
        forms = int(rule.split(';')[0].split('=')[1])
        for one, more, shown in PLURALS:
            catalog.append(polib.POEntry(
              msgid=one, msgid_plural=more, msgstr_plural={
                form: '[%s %d] %s' % (language, form, shown)
                for form in range(forms)}))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


@pytest.fixture
def counted(member):
    """
    For each count of COUNTS, a series of its publisher with as many
    issues, each with two covers.
    """
    language = Language.objects.get(id=961)
    country = Country.objects.get(id=961)
    for count, publisher_id in COUNTS.items():
        name = 'Publisher %d' % publisher_id
        series = Series.objects.create(
          name=name, sort_name=name, year_began=1990, country=country,
          language=language, is_comics_publication=True,
          publication_dates='1990', publisher=Publisher.objects.create(
            id=publisher_id, name=name, country=country, year_began=1990))
        for number in range(1, count + 1):
            issue = Issue.objects.create(
              number=str(number), series=series, sort_code=number,
              publication_date='1990', key_date='1990-01-00')
            for _ in range(2):
                Cover.objects.create(issue=issue)


@pytest.fixture
def member(db):
    """The data of site_data(); its member is logged in."""
    return site_data()


@pytest.mark.django_db
@pytest.mark.parametrize('name, texts', PAGES)
def test_page_in_italian(client, italian, name, texts):
    """The texts of a page without data are in Italian."""
    response = client.get(reverse(name) + '?lang=it')

    assert response.status_code == 200
    _assert_italian(response.content, texts)


@pytest.mark.django_db
def test_donations_headline_in_italian(client, italian):
    """The title and the headline of the donations page are in Italian."""
    response = client.get(reverse('donate') + '?lang=it')

    title = re.search('<title>(.*?)</title>', response.content.decode(),
                      re.DOTALL).group(1)
    assert _text(title) == 'GCD :: [it] Donations'
    _assert_marked_alone(response.content, 'h2', ('Donations',))


@pytest.mark.django_db
@pytest.mark.parametrize('query', ('', '?lang=it'))
def test_privacy_page_links_to_the_profile(client, italian, query):
    """The privacy policy links to the profile page of the reader."""
    response = client.get(reverse('privacy') + query)

    links = re.findall('<a href="([^"]*)">profile page</a>',
                       response.content.decode())
    assert links == ['/accounts/profile/']


@pytest.fixture
def english_after():
    """After the test, a text asked outside a request is in English."""
    yield
    assert translation.gettext('Donations') == 'Donations'


@pytest.mark.django_db
def test_test_translation_ends_with_the_test(english_after, client,
                                             italian):
    """
    A request leaves its language active, and with it the test
    translation; it is no longer the active one when the test is over.
    """
    client.get(reverse('donate') + '?lang=it')

    assert translation.gettext('Donations') == '[it] Donations'


@pytest.mark.django_db
def test_calendar_in_italian(client, italian):
    """The title of the calendar is in Italian."""
    response = client.get('/calendar/?lang=it')

    _assert_italian(response.content, ('Calendar',))


def _form_address(content, address, marker):
    """
    Where the browser sends the form that holds the marker: the action of
    the form, or the address of the page when the action is empty.
    """
    form = [form for form in re.findall('<form.*?</form>',
                                        content.decode(), re.DOTALL)
            if marker in form]
    assert len(form) == 1
    action = re.match('<form[^>]*action="([^"]*)"', form[0])
    return html.unescape(action.group(1)) or address


def test_download_page_in_italian(client, italian, member, settings,
                                  tmp_path):
    """
    The texts of the download page, of its form and of a dump that is not
    there, and the error of a form sent without the license accepted, are
    in Italian.
    """
    settings.MEDIA_ROOT = str(tmp_path)
    client.force_login(member)
    address = reverse('stats:download') + '?lang=it'

    page = client.get(address).content
    _assert_italian(page, DOWNLOAD)
    _assert_marked_alone(page, 'h2', (
      'Data License', 'Technical and Licensing Contact Information',
      'Documentation', 'Downloads'))
    target = _form_address(page, address, 'mysqldump')
    _assert_italian(client.post(target).content, (
      'You must check the box indicating your acceptance',))


def test_second_download_in_italian(client, italian, member):
    """
    The error of a download started again too soon is in Italian, on a
    page that states Italian.
    """
    Download.objects.create(user=member, description=repr(
      {'file': settings.MYSQL_DUMP}))
    client.force_login(member)
    address = reverse('stats:download') + '?lang=it'
    target = _form_address(client.get(address).content, address,
                           'mysqldump')

    response = client.post(target, {'accept_license': 'on'}, follow=True)

    _assert_italian(response.content, (
      'You have started a download of this file within the last %d '
      'minutes.' % settings.DOWNLOAD_DELTA,))
    assert '<html lang="it"' in response.content.decode()


@pytest.mark.django_db
def test_countries_refused_in_italian(client, italian):
    """The refusal of the list of countries in use is in Italian."""
    response = client.get('/countries/?lang=it')

    _assert_italian(response.content, (
      'You are not allowed to access this page.',))


@pytest.mark.parametrize('kind, order, heading', (
  ('language', 'Statistics by language, ordered by number of',
   'Statistics for comics in Testish Q (Testisch)'),
  ('country', 'Statistics by country, ordered by number of',
   'Statistics for comics published in Testland Q')))
def test_international_statistics_in_italian(client, italian, monkeypatch,
                                             member, kind, order, heading):
    """
    The statistics by language and by country are in Italian, each
    heading as one sentence with the name of the language or country.
    """
    monkeypatch.setitem(trans_real._translations, 'it', _Enclosed('it'))
    Language.objects.filter(id=961).update(native_name='Testisch')

    response = client.get(reverse('international_stats_' + kind) +
                          '?lang=it')

    _assert_italian(response.content, STATISTICS + (order,))
    _assert_italian(re.sub('<[^>]+>', '', response.content.decode()),
                    (heading + ' [end]',))


@pytest.mark.parametrize('kind', ('language', 'country'))
def test_statistics_link_to_the_series(client, member, kind):
    """
    The name in a heading links to the comics series of that language
    or country, by name and then date; only a country has its flag.
    """
    content = client.get(
      reverse('international_stats_' + kind)).content.decode()

    href = re.search('href="([^"]*logic=False[^"]*)"', content).group(1)
    address = urlsplit(html.unescape(href))
    assert address.path == reverse('process_advanced_search')
    assert parse_qsl(address.query) == [
      ('target', 'series'), ('method', 'icontains'), ('logic', 'False'),
      ('order1', 'series'), ('order2', 'date'), ('is_comics', 'True'),
      (kind, 'q6')]
    flags = re.findall('<img [^>]*src="([^"]*/flags/[^"]*)" alt="([^"]*)"',
                       content)
    assert flags == ([(settings.STATIC_URL + 'img/gcd/flags/q6.png',
                       'Testland Q')] if kind == 'country' else [])


@pytest.mark.parametrize('kind', ('language', 'country'))
def test_statistics_link_finds_the_counted_series(client, member, kind):
    """
    The link in a heading finds the series that the statistics below it
    count: a series that is not a comics publication is in neither.
    """
    comics = Series.objects.get(id=9601)
    Series.objects.create(
      id=9603, name='Test Magazine', sort_name='Test Magazine',
      year_began=1990, country=comics.country, language=comics.language,
      publisher=comics.publisher, is_comics_publication=False,
      publication_dates='1990')
    CountStats.objects.init_stats(**{kind: getattr(comics, kind)})

    content = client.get(
      reverse('international_stats_' + kind)).content.decode()

    _assert_shown(content, ('2 series',))
    href = re.search('href="([^"]*logic=False[^"]*)"', content).group(1)
    query = dict(parse_qsl(urlsplit(html.unescape(href)).query))
    assert _results(client, query) == [9601, 9602]


@pytest.mark.parametrize('name, marker', (
  ('international_stats_language', 'Reorder'),
  ('international_stats_country', 'Reorder'),
  ('issues_with_several_covers', 'imp_in_use_form')))
def test_form_keeps_the_language(client, italian, member, name, marker):
    """The form that reloads the page sends the language of the page."""
    content = client.get(reverse(name) + '?lang=it').content.decode()
    english = client.get(reverse(name)).content.decode()

    def fields(page):
        """The hidden fields of the form with the marker."""
        form = [form for form in re.findall('<form.*?</form>', page,
                                            re.DOTALL) if marker in form]
        assert len(form) == 1
        return re.findall('<input type="hidden" name="([^"]*)" '
                          'value="([^"]*)">', form[0])

    assert fields(content) == [('lang', 'it')]
    assert fields(english) == []


@pytest.mark.parametrize('name, switch', (
  ('changes_by_date', 'my changes'), ('my_changes_by_date', ' all changes')))
def test_daily_changes_in_italian(client, italian, member, name, switch):
    """
    The headings and links of the changes of a day, and the link to the
    member's own changes or to all changes, are in Italian.
    """
    client.force_login(member)
    today = {'show_date': date.today().isoformat()}

    response = client.get(reverse(name, kwargs=today) + '?lang=it')

    _assert_italian(response.content, DAILY_CHANGES)
    headings = {
      name: [_text(heading) for heading in re.findall(
        '<th(?: [^>]*)?>(.*?)</th>', table, re.DOTALL)]
      for name, table in _tables(response.content).items()}
    assert headings == {name: ['[it] ' + text for text in texts]
                        for name, texts in DAILY_HEADINGS.items()}
    assert re.search(r'\[it\] Switch to <a href="[^"]+">%s</a>\.' % switch,
                     response.content.decode())


@pytest.mark.parametrize('query', ('', '?lang=it'))
def test_daily_changes_link_to_the_histories(client, italian, member, query):
    """
    Each row of the changes of a day links to the change history of its own
    record; the row of a scan links to that of the brand or the issue.
    """
    content = client.get(reverse('changes_by_date', kwargs={
      'show_date': date.today().isoformat()}) + query).content

    links = {name: re.findall(
      r'<a href="([^"]*)">(?:\[it\] )?Change History</a>', table)
      for name, table in _tables(content).items()}
    assert links == {
      'Creators': ['/creator/9601/history/'],
      'Brand Groups': ['/brand_group/9601/history/'],
      'Brand Emblems': ['/brand/9601/history/'],
      'Indicia Publishers': ['/indicia_publisher/9601/history/'],
      'Series Bonds': ['/series_bond/9601/history/'],
      'Images': ['/brand/9601/history/', '/issue/9601/history/',
                 '/issue/9601/history/'],
    }


@pytest.mark.parametrize('query', ('', '?lang=it'))
def test_daily_changes_links_lead_to_their_tables(client, italian, member,
                                                  query):
    """
    On a day with a change of every kind, each link of the bar leads to
    an id of the page, in every language.
    """
    country = Country.objects.get(id=961)
    language = Language.objects.get(id=961)
    issue = Issue.objects.get(id=9601)
    named = {'name': 'Some Name', 'sort_name': 'Some Name',
             'language': language}
    feature = Feature.objects.create(
      feature_type=FeatureType.objects.get_or_create(
        id=1, defaults={'name': 'some type'})[0], **named)
    character = Character.objects.create(**named)
    group = Group.objects.create(**named)
    for change_type, model, record in (
      ('publisher', PublisherRevision, issue.series.publisher),
      ('series', SeriesRevision, issue.series),
      ('feature', FeatureRevision, feature),
      ('character', CharacterRevision, character),
      ('group', GroupRevision, group),
      ('issue', IssueRevision, issue),
    ):
        revision = model.clone(record, Changeset.objects.create(
          indexer=member, state=states.APPROVED,
          change_type=CTYPES[change_type]), fork=True)
        revision.source = record
        revision.save()

    content = client.get(reverse('changes_by_date', kwargs={
      'show_date': date.today().isoformat()}) + query).content.decode()

    links = re.findall('href="#([^"]+)"', content)
    assert links == [
      'Creators', 'Publishers', 'Brand Groups', 'Brand Emblems',
      'Indicia Publishers', 'Series', 'Series Bonds', 'Features',
      'Characters', 'Groups', 'Issues', 'Images']
    ids = re.findall('<a id="([^"]*)">', content)
    assert [link for link in links if link not in ids] == []


def test_covers_to_replace_in_italian(client, italian, member):
    """
    The list of the covers marked for replacement is in Italian, its
    heading as one text for all covers and for those of a letter.
    """
    response = client.get('/covers_to_replace/with/T/?lang=it')
    all_covers = client.get('/covers_to_replace/?lang=it')

    _assert_italian(response.content, COVERS)
    _assert_italian(all_covers.content, ('marked for replacement',))


def test_issues_with_several_covers_in_italian(client, italian, member):
    """
    The list of the issues with several covers and the label of its
    field are in Italian.
    """
    response = client.get(reverse('issues_with_several_covers') +
                          '?lang=it')

    _assert_italian(response.content, SEVERAL_COVERS)
    _assert_marked_alone(response.content, 'th',
                         ('Publisher', 'Series', 'Issue'))
    _assert_shown(response.content,
                  ['<label for="id_publisher">[it] Publisher',
                   '1 to 1 of 1 issue [it] Issues </div>'])


@pytest.fixture
def site_down(settings, monkeypatch):
    """The addresses of the site as they are while it is down."""
    settings.SITE_DOWN = True
    settings.SITE_DOWN_MESSAGE = ''
    monkeypatch.setitem(sys.modules, 'urls_of_the_site_down',
                        SimpleNamespace(**runpy.run_module('urls')))
    settings.ROOT_URLCONF = 'urls_of_the_site_down'


@pytest.mark.django_db
@pytest.mark.parametrize('back_up_at, texts', (
  ('', ('We are working to bring the site back online',)),
  ('10:00 UTC', ('We expect the site to be back up at 10:00 UTC.',))))
def test_site_down_page_in_italian(client, italian, site_down, settings,
                                   back_up_at, texts):
    """
    A visitor of any page in Italian gets the notice that the site is
    down in Italian.
    """
    settings.SITE_BACK_UP_AT = back_up_at

    response = client.get('/series/1/?lang=it', follow=True)

    _assert_italian(response.content, texts + (
      'GCD Down for Upgrade', 'The GCD is Down for Maintenance', 'thanks,',
      '-The GCD Tech Team'))


@pytest.mark.django_db
def test_site_down_page_in_english(client, site_down):
    """An address without a language leads to the notice in English."""
    response = client.get('/series/1/', follow=True)

    assert response.redirect_chain == [('/site-down/', 302)]
    _assert_shown(response.content, ('The GCD is Down for Maintenance',))


@pytest.mark.django_db
def test_read_only_notice_in_italian(rf, italian):
    """The notice that editing is turned off is in Italian."""
    request = rf.get('/queues/editing/')
    request.user = AnonymousUser()

    with translation.override('it'):
        response = read_only.dummy(request)

    _assert_italian(response.content, (
      'Online editing and change history are currently turned off.',))


def test_date_help_text_in_italian(italian):
    """The help text of a date field is in Italian."""
    with translation.override('it'):
        help_text = str(DateForm().fields['date'].help_text)

    assert help_text == ('[it] Enter date as YYYY-MM-DD. A ? can be used in '
                         'each part to indicate uncertainty.')


@pytest.mark.parametrize('language', PLURAL_FORMS)
def test_several_covers_count_in_six_languages(client, catalogs, counted,
                                               language):
    """
    The number of the issues with several covers takes the plural form
    of the language.
    """
    forms = PLURAL_FORMS[language][1]
    for count, publisher in COUNTS.items():
        response = client.get(
          reverse('issues_with_several_covers') +
          '?publisher=%d&lang=%s' % (publisher, language))

        _assert_shown(response.content, (
          '[%s %d] issues %d' % (language, forms[count], count),))


@pytest.mark.parametrize('language', PLURAL_FORMS)
def test_download_minutes_in_six_languages(client, catalogs, member,
                                           settings, language):
    """
    The minutes of the error of a download started again too soon take
    the plural form.
    """
    forms = PLURAL_FORMS[language][1]
    Download.objects.create(user=member, description=repr(
      {'file': settings.MYSQL_DUMP}))
    client.force_login(member)
    address = reverse('stats:download') + '?lang=' + language
    target = _form_address(client.get(address).content, address,
                           'mysqldump')
    for minutes in (1, 2, 5):
        settings.DOWNLOAD_DELTA = minutes

        response = client.post(target, {'accept_license': 'on'},
                               follow=True)

        _assert_shown(response.content, (
          '[%s %d] minutes %d' % (language, forms[minutes], minutes),))


# The links of the download and projects pages, as the pages write them.
BOARD_VOTES = 'https://docs.comics.org/wiki/GCD_Board_Votes_-_'
LICENSE_HREF = ('href="' + BOARD_VOTES +
                '2009#Data_License_and_proper_credit_in_derived_works"')
POLICY_HREF = 'href="' + BOARD_VOTES + '2010#Data_Distribution_Policy"'
FILLER_HREF = ('href="https://www.comics.org/search/advanced/process/'
               '?target=sequence&amp;method=icontains&amp;logic=False'
               '&amp;type=9&amp;in_selected_collection=on'
               '&amp;order1=series&amp;order2=date"')


def test_download_page_links_to_the_board_votes(client, member, settings,
                                                tmp_path):
    """The two links to the Board resolutions hold no white space."""
    settings.MEDIA_ROOT = str(tmp_path)
    client.force_login(member)

    content = client.get(reverse('stats:download')).content.decode()

    assert LICENSE_HREF in content
    assert POLICY_HREF in content


def _results(client, query):
    """The ids of the records that the advanced query finds."""
    response = client.get(reverse('process_advanced_search'), query)
    assert response.status_code == 200
    return [row.record.id for row in response.context['table'].rows]


# The fields that the link to the stories with type filler named empty,
# before it named only the fields with a value.
EMPTY_FIELDS = """
  keywords credit_is_linked title feature feature_is_linked job_number
  pages pages_uncertain script pencils inks colors letters story_editing
  first_line characters synopsis reprint_notes story_reprinted notes
  issues volume issue_title variant_name is_variant issue_date
  indicia_frequency price issue_pages issue_pages_uncertain issue_editing
  isbn barcode rating issue_notes issue_reprinted is_indexed order3
  start_date end_date updated_since pub_name pub_notes brand_group
  brand_emblem brand_notes indicia_publisher is_surrogate ind_pub_notes
  series series_year_began series_notes tracking_notes issue_count
  is_comics color dimensions paper_stock binding publishing_format
  """.split()


def test_projects_page_links_to_the_filler_stories(client, member):
    """
    The link to the stories with type filler holds no white space, and it
    finds what the link with the empty fields also named finds.
    """
    issue = Issue.objects.get(id=9601)
    filler = Story.objects.create(
      issue=issue, sequence_number=0, type=StoryType.objects.get(id=9))
    Story.objects.create(
      issue=issue, sequence_number=1,
      type=StoryType.objects.get(name='comic story'))

    content = client.get(reverse('projects_toc')).content.decode()

    assert FILLER_HREF in content
    href = html.unescape(re.search('href="([^"]*type=9[^"]*)"',
                                   content).group(1))
    query = dict(parse_qsl(urlsplit(href).query))
    every_field = dict.fromkeys(EMPTY_FIELDS, '')
    every_field.update(query)
    assert len(every_field) == len(EMPTY_FIELDS) + len(query) == 67
    assert _results(client, query) == [filler.id]
    assert _results(client, every_field) == [filler.id]
