"""Import Issues Into A Collection: the pop-up of the collection list
sends a file to import_items, which offers the matching issues of each
line of the file for selection."""
from runpy import run_path

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils.html import escape
from django.urls import include, path, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

# apps.mycomics.urls has the import view only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]

NOTHING = 'No issues to select from.'


def _series(name, publisher, language, country):
    """A series of the publisher with the issues 1, 2 and 3."""
    series = Series.objects.create(
      name=name, sort_name=name, year_began=1990, country=country,
      language=language, is_comics_publication=True,
      publisher=publisher, publication_dates='1990')
    for number in ('1', '2', '3'):
        Issue.objects.create(
          number=number, series=series, sort_code=int(number),
          publication_date='1990', key_date='1990-01-00')
    return series


@pytest.fixture
def catalog(db, settings):
    """Two series with the same issue numbers, of two publishers and two
    languages, and a variant of issue 1 of the first series."""
    settings.ROOT_URLCONF = __name__
    country = Country.objects.get_or_create(
      id=951, defaults={'code': 'w1', 'name': 'Testland M'})[0]
    some = Language.objects.get_or_create(
      id=951, defaults={'code': 'w1', 'name': 'Testish M'})[0]
    other = Language.objects.get_or_create(
      id=952, defaults={'code': 'w2', 'name': 'Othish M'})[0]
    first = _series('Some Series', Publisher.objects.create(
      name='Test Publisher', country=country, year_began=1990), some,
      country)
    second = _series('Some Series Extra', Publisher.objects.create(
      name='Other House', country=country, year_began=1990), other,
      country)
    base = first.active_issues().get(number='1')
    variant = Issue.objects.create(
      number='1', series=first, sort_code=10, variant_of=base,
      variant_name='Cover B', publication_date='1990',
      key_date='1990-01-00')
    return {'first': first, 'second': second, 'variant': variant}


@pytest.fixture
def collector(client, catalog):
    """A logged-in user with the collections every account gets."""
    user = User.objects.create_user('collector')
    Indexer.objects.create(user=user, country=catalog['first'].country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(
        name='Some Scale'),
      default_language=catalog['first'].language)
    client.force_login(user)
    return user


def _import(client, content, base_only=False):
    """Posts a file as the pop-up of the collection list does."""
    data = {'import_my_issues': SimpleUploadedFile('issues.csv', content)}
    if base_only:
        data['import_my_issues_base_only'] = 'Import No Variants'
    return client.post(reverse('import_items'), data)


def _offered(response):
    """The (series name, number, variant name) of the offered issues."""
    assert response.status_code == 200
    assert NOTHING not in response.content.decode()
    return {(issue.series.name, issue.number, issue.variant_name)
            for issue in response.context['items']}


def _lines(*lines):
    """The bytes of a file with these lines."""
    return ''.join(line + '\n' for line in lines).encode('utf-8')


FIRST_ONE = {('Some Series', '1', ''), ('Some Series', '1', 'Cover B'),
             ('Some Series Extra', '1', '')}
THREE = {('Some Series', '3', ''), ('Some Series Extra', '3', '')}


def test_the_first_row_of_a_plain_file_is_imported(client, collector):
    """The issues of the first line are offered with the other lines."""
    response = _import(client, _lines('Some Series,1', 'Some Series,3'))

    assert _offered(response) == FIRST_ONE | THREE


def test_a_plain_file_of_one_row_offers_its_issues(client, collector):
    """A file of one line offers the issues of that line."""
    response = _import(client, _lines('Some Series,1'))

    assert _offered(response) == FIRST_ONE


def test_a_first_row_that_matches_nothing_is_in_the_not_found_list(
        client, collector):
    """A header of the collector's own is a line like the others: it
    matches no issue and the page names it."""
    response = _import(client, _lines('Series,Number', 'Some Series,3'))

    assert _offered(response) == THREE
    assert response.context['not_found'] == 'Series","Number\n'


def test_a_plain_file_that_matches_nothing_has_no_issues(client, collector):
    """Lines that match no issue end in the error of an empty choice."""
    response = _import(client, _lines('Series,Number', 'No Such,1'))

    assert NOTHING in response.content.decode()


@pytest.mark.parametrize('first_line, expected', [
  ('Some Series,1,Other House', {('Some Series Extra', '1', '')}),
  ('Some Series,1,,w1', {('Some Series', '1', ''),
                         ('Some Series', '1', 'Cover B')})])
def test_the_publisher_and_language_columns_filter_the_first_row(
        client, collector, first_line, expected):
    """The third column (publisher) and the fourth (language code) filter
    the issues of the first line too."""
    response = _import(client, _lines(first_line, 'No Such,9'))

    assert _offered(response) == expected


@pytest.mark.parametrize('encoding', ['utf-8-sig', 'utf-16'])
def test_the_first_row_is_read_in_every_encoding(client, collector,
                                                 encoding):
    """A file with a byte order mark (as Excel saves it) or in UTF-16
    gives its first line too."""
    content = 'Some Series,1\nSome Series,3\n'.encode(encoding)

    response = _import(client, content)

    assert _offered(response) == FIRST_ONE | THREE


def test_import_no_variants_keeps_the_first_row(client, collector):
    """The button "Import No Variants" leaves out the variants, not the
    first line."""
    response = _import(client, _lines('Some Series,1', 'Some Series,3'),
                       base_only=True)

    assert _offered(response) == {('Some Series', '1', ''),
                                  ('Some Series Extra', '1', '')} | THREE


COMICBOOKDB_HEADER = 'Title,Issue Number,Publisher'


def test_a_comicbookdb_file_skips_its_header(client, collector):
    """A comicbookdb export: the header is no line to import; each line
    matches series name, number and publisher exactly."""
    response = _import(client, _lines(
      COMICBOOKDB_HEADER, 'Some Series (1990),#1,Test Publisher',
      'Some Series (1990),9,Test Publisher'))

    assert _offered(response) == {('Some Series', '1', ''),
                                  ('Some Series', '1', 'Cover B')}
    assert response.context['not_found'] == \
        'Some Series (1990)","9","Test Publisher\n'


@pytest.mark.parametrize('content, message', [
  (_lines('Title,Issue Number,Format', 'Some Series (1990),1,Comic'),
   "We cannot find 'Publisher' in the list of columns"),
  (_lines(COMICBOOKDB_HEADER, 'Some Series,1,Test Publisher'),
   "Cannot find '(year)'")])
def test_a_wrong_comicbookdb_file_gives_its_error(client, collector,
                                                  content, message):
    """A comicbookdb header without Publisher, or a title without its
    year, ends with an error page that says so."""
    response = _import(client, content)

    assert escape(message) in response.content.decode()
    assert response.context['error_text'] == message


def test_a_comicbookdb_header_and_500_rows_are_imported(client,
                                                        collector):
    """501 lines, a comicbookdb header and 500 rows, are the most that
    the import takes: their issues are offered."""
    response = _import(client, _lines(
      COMICBOOKDB_HEADER,
      *['Some Series (1990),#1,Test Publisher'] * 500))

    assert _offered(response) == {('Some Series', '1', ''),
                                  ('Some Series', '1', 'Cover B')}


def test_a_file_of_more_than_501_lines_is_refused(client, collector):
    """More than 501 lines (a comicbookdb header and 500 rows) go back
    to the collection list with an error."""
    response = _import(client, _lines(*['Some Series,1'] * 502))

    assert response.status_code == 302
    assert response['Location'] == reverse('collections_list')
    assert [str(message) for message in
            get_messages(response.wsgi_request)] == [
      'More than 500 lines. Please split the import file into smaller'
      ' chunks.']


@pytest.mark.parametrize('content', [
  _lines('No Such,9', 'Some Series,2'),
  _lines(COMICBOOKDB_HEADER, 'Some Series (1990),2,Test Publisher')])
def test_a_deleted_issue_is_not_offered(client, collector, catalog,
                                        content):
    """A deleted issue with the series name and number of a line is no
    candidate, in a plain file and in a comicbookdb file."""
    live = catalog['first'].active_issues().get(number='2')
    deleted = Issue.objects.create(
      number='2', series=catalog['first'], sort_code=20, deleted=True,
      publication_date='1990', key_date='1990-01-00')

    response = _import(client, content)

    offered = {issue.id for issue in response.context['items']}
    assert live.id in offered
    assert deleted.id not in offered
