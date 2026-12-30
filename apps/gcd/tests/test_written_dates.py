# -*- coding: utf-8 -*-
"""
A year or date reads the same on every page: a guess with its question
mark, a missing one never as 0, None or empty brackets.

Sources:
- wiki, Year Began: "A question mark will appear next the Year Began";
- wiki: "the uncertain flag only relates to the actual entered data", so
  the flag without a year shows no question mark in a list, and the flag
  of a date with an unknown digit ('194?') adds its own mark: '194? ?';
- wiki, Unknown Series Began date: "This field will be allowed to be left
  empty if the 'Year Began Uncertain' checkbox is checked." A series keeps
  the unknown year as 0, and the pages show it as '?';
- wiki, Missing PubDates: "(1951 ? series)": a guessed year is '1990 ?'.
  Two kinds keep '1978?': a birth or death, as its year, month and day each
  have their own mark, and the years of a non-comic work, one text that the
  editor types.
"""

import csv
import html
import importlib
import io
import pkgutil
import re
from datetime import datetime, timezone

import django_tables2 as tables
import pytest
from django.apps import apps as django_apps
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType

from apps.gcd import models as gcd_models
from apps.gcd.models import (Brand, BrandGroup, BrandUse, Character, Cover,
                             Feature, FeatureLogo, Group, IndiciaPrinter,
                             IndiciaPublisher, Issue, Multiverse, Printer,
                             Publisher, Reprint, Series, Story, StoryArc,
                             Universe)
from apps.gcd.models.award import Award, ReceivedAward
from apps.gcd.models.character import (CharacterRelation, GroupMembership,
                                       GroupMembershipType, GroupRelation)
from apps.gcd.models.creator import (Creator, CreatorArtInfluence,
                                     CreatorDegree, CreatorMembership,
                                     CreatorNameDetail, CreatorNonComicWork,
                                     CreatorSchool, Degree, NonComicWorkType,
                                     School)
from apps.gcd.models.feature import FeatureNameDetail, FeatureType
from apps.gcd.models.story import STORY_TYPES, CreditType
from apps.oi import states
from apps.oi.models import (CTYPES, BrandGroupRevision, BrandRevision,
                            Changeset, IndiciaPublisherRevision,
                            PublisherRevision)
from apps.stddata.models import Country, Date, Language, Script

pytestmark = pytest.mark.django_db

DASH = '\N{EM DASH}'
# the name of a record, its year and flag, and the text of its year
STATES = (
  ('Known Testmark', 1990, False, '1990'),
  ('Guess Testmark', 1991, True, '1991 ?'),
  ('Flag Testmark', None, True, DASH),
  ('Empty Testmark', None, False, DASH),
  ('Zero Testmark', 0, False, DASH),
)
# the text of the end year, five years later, by the text of the begin year
ENDED = {'1990': '1995', '1991 ?': '1996 ?', DASH: DASH}
DAY = '2020-05-04'
NOON = datetime(2020, 5, 4, 12, 0, tzinfo=timezone.utc)


def _years(year, flag):
    """The begin and end of a record: the end is five years later."""
    return {'year_began': year, 'year_began_uncertain': flag,
            'year_ended': year and year + 5, 'year_ended_uncertain': flag}


def _shown_years(shown, missing=DASH):
    """The begin and end cells, `missing` where the record has no year."""
    return [missing if text == DASH else text
            for text in (shown, ENDED[shown])]


def _get(client, url, **params):
    """The HTML of the page at `url`, its spaces collapsed."""
    response = client.get(url, params)
    assert response.status_code == 200
    return ' '.join(response.content.decode().split())


def _text(fragment):
    """The text that a reader sees of an HTML fragment."""
    fragment = re.sub(r'<script.*?</script>', '', fragment)
    text = html.unescape(re.sub(r'<[^>]*>', '', fragment))
    return ' '.join(re.sub('[\u25b2\u25bc]', '', text).split())


def _cells(page, name, *headers):
    """The cells under the `headers` in the table row that shows `name`."""
    for table in re.findall(r'<table.*?</table>', page):
        columns = []
        for attrs, header in re.findall(r'<th(?:\s([^>]*))?>(.*?)</th>',
                                        table):
            span = re.search(r'colspan="(\d+)"', attrs)
            columns += [_text(header)] * (int(span.group(1)) if span else 1)
        if not set(headers) <= set(columns):
            continue
        for row in re.findall(r'<tr.*?</tr>', table):
            cells = [_text(cell) for cell
                     in re.findall(r'<td.*?>(.*?)</td>', row)]
            if any(name in cell for cell in cells):
                return [cells[columns.index(header)] for header in headers]
    pytest.fail('no row of %s with %s' % (name, ', '.join(headers)))


def _add_issues(series, count):
    """Give the series `count` issues without a date, and return them."""
    issues = [Issue.objects.create(series=series, number=str(number),
                                   sort_code=number)
              for number in range(1, count + 1)]
    series.issue_count = count
    if issues:
        series.first_issue, series.last_issue = issues[0], issues[-1]
    series.save()
    return issues


@pytest.fixture
def place(db):
    """The country and language of the records."""
    return {
      'country': Country.objects.get_or_create(
        code='qdt', defaults={'name': 'Testland Dates'})[0],
      'language': Language.objects.get_or_create(
        code='qdt', defaults={'name': 'Testish Dates'})[0]}


@pytest.fixture
def publisher(place):
    """The publisher of the records."""
    return Publisher.objects.create(name='Test Publisher', year_began=1950,
                                    country=place['country'])


@pytest.fixture
def make_series(place, publisher):
    """A function that makes a series of the publisher."""
    def make(name, year, flag=False):
        return Series.objects.create(
          name=name, sort_name=name, year_began=year,
          year_began_uncertain=flag, publisher=publisher,
          is_comics_publication=True, has_gallery=True,
          publication_dates='', **place)
    return make


@pytest.fixture
def issues(make_series):
    """
    Three issues of a series of a guessed year: number 1 is on sale on a
    known day, number 2 on a guessed one, number 3 has only the flag.
    """
    series = make_series('Guess Series', 1950, True)
    return [Issue.objects.create(
              series=series, number=str(number), sort_code=number,
              key_date='1950-0%d-00' % number,
              publication_date='Month %d 1950' % number,
              on_sale_date=on_sale, on_sale_date_uncertain=flag)
            for number, on_sale, flag in ((1, '1950-01-11', False),
                                          (2, '1950-02-12', True),
                                          (3, '', True))]


@pytest.fixture
def feature(place):
    """A feature with its official name."""
    feature = Feature.objects.create(
      name='Test Feature', sort_name='Test Feature', genre='', notes='',
      language=place['language'],
      feature_type=FeatureType.objects.create(name='Test Feature Type'))
    FeatureNameDetail.objects.create(
      feature=feature, name='Test Feature', sort_name='Test Feature',
      is_official_name=True)
    return feature


@pytest.fixture
def creator(db):
    """A creator with its official name."""
    creator = Creator.objects.create(
      gcd_official_name='Test Person', sort_name='Person, Test',
      birth_date=Date.objects.create(year='19??', year_uncertain=True),
      death_date=Date.objects.create(year='1980', year_uncertain=True))
    CreatorNameDetail.objects.create(
      name='Test Person', creator=creator, is_official_name=True,
      in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0])
    return creator


def _name(record, names):
    """Give the record its official name, which its page shows."""
    getattr(record, names).create(name=record.name, is_official_name=True,
                                  sort_name=record.sort_name)
    return record


@pytest.fixture
def reader(db):
    """A logged-in reader, who may download the lists."""
    return User.objects.create_user('some.reader')


@pytest.fixture
def approve(reader):
    """A function that puts a record in the changes of the day."""
    User.objects.get_or_create(username=settings.ANON_USER_NAME)

    def make(revision_class, kind, record, **values):
        changeset = Changeset.objects.create(
          state=states.APPROVED, indexer=reader, change_type=CTYPES[kind])
        revision_class.objects.create(changeset=changeset, name=record.name,
                                      **{kind: record}, **values)
        Changeset.objects.filter(id=changeset.id).update(modified=NOON)
    return make


# Publishers, brands, printers


@pytest.mark.parametrize('name, year, flag, shown', STATES)
def test_publisher_lists(client, place, approve, name, year, flag, shown):
    """The search, the advanced search and the changes of a day."""
    record = Publisher.objects.create(name=name, country=place['country'],
                                      **_years(year, flag))
    approve(PublisherRevision, 'publisher', record,
            country=place['country'])

    for url, params in (
      ('/publisher/name/Testmark/', {}),
      ('/search/advanced/process/', {'target': 'publisher',
                                     'pub_name': 'Testmark',
                                     'method': 'icontains'}),
      ('/daily_changes/%s/' % DAY, {})):
        page = _get(client, url, **params)
        assert _cells(page, name, 'Began', 'Ended') == _shown_years(shown), url


@pytest.mark.parametrize('name, year, flag, shown', STATES)
def test_indicia_publisher_lists(client, place, publisher, approve, name,
                                 year, flag, shown):
    """The search, the list of a publisher and the changes of a day."""
    record = IndiciaPublisher.objects.create(
      name=name, parent=publisher, country=place['country'],
      **_years(year, flag))
    approve(IndiciaPublisherRevision, 'indicia_publisher', record,
            parent=publisher, country=place['country'])

    for url in ('/indicia_publisher/name/Testmark/',
                '/publisher/%d/indicia_publishers/' % publisher.id):
        page = _get(client, url)
        assert _cells(page, name, 'Began', 'Ended') == _shown_years(shown), url
    page = _get(client, '/daily_changes/%s/' % DAY)
    assert _cells(page, name, 'Year Began', 'Year Ended') == \
        _shown_years(shown, missing='')


@pytest.mark.parametrize('name, year, flag, shown', STATES)
def test_brand_group_lists(client, publisher, approve, name, year, flag,
                           shown):
    """
    The search, the list of a publisher, the groups of an emblem and the
    changes of a day.
    """
    record = BrandGroup.objects.create(name=name, parent=publisher,
                                       **_years(year, flag))
    emblem = Brand.objects.create(name='Test Emblem')
    emblem.group.add(record)
    approve(BrandGroupRevision, 'brand_group', record, parent=publisher)

    for url in ('/brand_group/name/Testmark/',
                '/publisher/%d/brands/' % publisher.id,
                '/brand_emblem/%d/' % emblem.id):
        page = _get(client, url)
        assert _cells(page, name, 'Began', 'Ended') == _shown_years(shown), url
    page = _get(client, '/daily_changes/%s/' % DAY)
    assert _cells(page, name, 'Year Began', 'Year Ended') == \
        _shown_years(shown, missing='')


@pytest.mark.parametrize('name, year, flag, shown', STATES)
def test_brand_emblem_lists(client, publisher, approve, name, year, flag,
                            shown):
    """
    The search, the emblems of a group, those in use at a publisher, the
    uses on the page of the emblem and the changes of a day.
    """
    group = BrandGroup.objects.create(name='Test Group', parent=publisher)
    record = Brand.objects.create(name=name, **_years(year, flag))
    record.group.add(group)
    BrandUse.objects.create(publisher=publisher, emblem=record,
                            **_years(year, flag))
    approve(BrandRevision, 'brand', record)

    for url in ('/brand_emblem/name/Testmark/',
                '/brand_group/%d/' % group.id,
                '/publisher/%d/brand_uses/' % publisher.id):
        page = _get(client, url)
        assert _cells(page, name, 'Began', 'Ended') == _shown_years(shown), url
    page = _get(client, '/brand_emblem/%d/' % record.id)
    uses = page[page.index('emblem is in use at:'):]
    assert _cells(uses, 'Test Publisher', 'Began', 'Ended') == \
        _shown_years(shown, missing='')
    page = _get(client, '/daily_changes/%s/' % DAY)
    assert _cells(page, name, 'Year Began', 'Year Ended') == \
        _shown_years(shown, missing='')


@pytest.mark.parametrize('name, year, flag, shown', STATES)
def test_printer_lists(client, place, name, year, flag, shown):
    """The search and the indicia printers on the page of a printer."""
    record = Printer.objects.create(name=name, country=place['country'],
                                    **_years(year, flag))
    IndiciaPrinter.objects.create(
      name='Indicia ' + name, parent=record, country=place['country'],
      **_years(year, flag))

    page = _get(client, '/printer/name/Testmark/')
    assert _cells(page, name, 'Began', 'Ended') == _shown_years(shown)
    page = _get(client, '/printer/%d/' % record.id)
    assert _cells(page, 'Indicia ' + name, 'Began', 'Ended') == \
        _shown_years(shown, missing='')


# Features, characters, universes


@pytest.mark.parametrize('name, year, flag, shown', STATES)
def test_logos_of_a_feature(client, feature, name, year, flag, shown):
    """The logos on the page of a feature."""
    logo = FeatureLogo.objects.create(name=name, sort_name=name,
                                      **_years(year, flag))
    logo.feature_name.add(FeatureNameDetail.objects.get(feature=feature))

    page = _get(client, '/feature/%d/' % feature.id)
    assert _cells(page, name, 'Year began', 'Year ended') == \
        _shown_years(shown)


@pytest.mark.parametrize('name, year, flag, shown', STATES)
def test_first_published_lists(client, place, feature, name, year, flag,
                               shown):
    """
    Feature, character and group lists show a first year as the other lists
    do, and so does the page of the record, which has no such line for a
    missing one.
    """
    first = {'name': name, 'sort_name': name, 'language': place['language'],
             'year_first_published': year,
             'year_first_published_uncertain': flag}
    records = (
      ('feature', _name(Feature.objects.create(
        genre='', feature_type=feature.feature_type, **first),
        'feature_names')),
      ('character', _name(Character.objects.create(**first),
                          'character_names')),
      ('group', _name(Group.objects.create(**first), 'group_names')))
    line = 'First Published in: '

    for kind, record in records:
        page = _get(client, '/%s/name/Testmark/' % kind)
        assert _cells(page, name, 'First Published') == [shown], kind
        page = _text(_get(client, '/%s/%d/' % (kind, record.id)))
        assert (line in page) is bool(year), kind
        assert not year or line + shown + ' ' in page, kind


@pytest.mark.parametrize('year, flag, shown, in_list', (
  (1990, False, '1990', '1990'), (1991, True, '1991 ?', '1991 ?'),
  (None, True, '?', ''), (None, False, '?', '')))
def test_universe(client, year, flag, shown, in_list):
    """The page of a universe, its row in the multiverse and in a search."""
    universe = Universe.objects.create(
      name='Test Universe', designation='Test-1', multiverse='Test',
      year_first_published=year, year_first_published_uncertain=flag)
    multiverse = Multiverse.objects.create(name='Test', mainstream=universe)
    universe.verse = multiverse
    universe.save()

    page = _get(client, '/universe/%d/' % universe.id)
    line = re.search(r'First Published In:</span>(.*?)</li>', page).group(1)
    assert _text(line) == shown
    page = _get(client, '/multiverse/%d/' % multiverse.id)
    row = page[page.index('<tbody class="sortable_listing">'):]
    row = row[:row.index('</tr>')]
    assert 'Test-1' in row
    assert _text(re.findall(r'<td>(.*?)</td>', row)[-1]) == in_list
    page = _get(client, '/universe/name/Test-1/')
    row = page[page.index('<tbody class="sortable_listing">'):]
    row = row[:row.index('</tr>')]
    assert 'Test Universe' in row
    assert _text(re.findall(r'<td>([^<]*)</td>', row)[-1]) == in_list


@pytest.mark.parametrize('year, flag, key_date, noted', (
  (1990, False, '1989-12-00', True), (1990, False, '1990-01-00', False),
  (1990, False, '1991-01-00', False), (None, False, '1989-12-00', False),
  (1990, True, '1989-12-00', False)))
def test_early_use_of_a_universe(year, flag, key_date, noted):
    """
    Only an issue before the first year of the universe has the note. A
    guessed first year cannot show an error.
    """
    universe = Universe(name='Test Universe', year_first_published=year,
                        year_first_published_uncertain=flag)

    assert bool(universe.early_use_note(key_date)) is noted


# Series, issues, sequences


@pytest.mark.parametrize('year, flag, shown, published', (
  (1990, False, '1990', '1990'), (1991, True, '1991 ?', '1991 ?'),
  (0, False, DASH, '?'), (0, True, DASH, '?')))
@pytest.mark.parametrize('issue_count', (0, 1, 2))
def test_series_lists(client, publisher, make_series, issue_count, year,
                      flag, shown, published):
    """
    The search and the page of the publisher: the begin year, and the dates
    of a series whose issues have no publication date.
    """
    _add_issues(make_series('Some Testmark', year, flag), issue_count)
    if issue_count == 2:
        published += ' - ?'

    for url in ('/series/name/Testmark/', '/publisher/%d/' % publisher.id):
        page = _get(client, url)
        assert _cells(page, 'Some Testmark', 'Year', 'Published') == \
            [shown, published], url


@pytest.mark.parametrize('year, flag, shown', (
  (1950, False, '1950'), (1950, True, '1950 ?'), (0, False, '?'),
  (0, True, '?')))
def test_year_in_the_name_of_a_series(client, publisher, make_series, year,
                                      flag, shown):
    """
    The page of a series, its indexing state, the page of an issue and the
    search for its issues name the series with its begin year.
    """
    series = make_series('Some Series', year, flag)
    issue = _add_issues(series, 2)[0]

    page = _text(_get(client, '/series/%d/' % series.id))
    assert 'Some Series (%s series)' % shown in page
    assert 'Publication Dates: %s - ?' % shown in page
    page = _text(_get(client, '/series/%d/details/index_status/' % series.id))
    assert 'Some Series (Test Publisher, %s series)' % shown in page
    page = _get(client, '/issue/%d/' % issue.id)
    assert 'Some Series (Test Publisher, %s series) #1' % shown in page
    assert 'Test Publisher, %s Series' % shown in _text(page)
    page = _get(client, '/search/advanced/process/', target='issue',
                series='Some Series', method='icontains')
    assert _cells(page, 'Some Series', 'Issue') == \
        ['Some Series (%s series) #1' % shown]


@pytest.mark.parametrize('flag, shown', ((True, '1950 - 1960 ?'),
                                         (False, '1950 - 1960')))
def test_end_year_of_a_series(client, make_series, flag, shown):
    """The list of the series and the choice in a form: the end year."""
    series = make_series('Some Testmark', 1950)
    series.year_ended, series.year_ended_uncertain = 1960, flag
    series.save()
    _add_issues(series, 2)

    page = _get(client, '/series/name/Testmark/')
    assert _cells(page, 'Some Testmark', 'Published') == [shown]
    assert series.search_result_name().endswith(' in ' + shown)


@pytest.mark.parametrize('current, issue_count, year, flag, shown', (
  (False, 1, 0, False, 'issue in ?'),
  (False, 1, 1950, True, 'issue in 1950 ?'),
  (False, 2, 0, True, 'issues in ? - ?'),
  (False, 2, 1950, False, 'issues in 1950 - ?'),
  (True, 2, 0, False, 'issues in ? - Present')))
def test_series_in_a_chooser(make_series, current, issue_count, year, flag,
                             shown):
    """The choice of a series in the forms that select a record."""
    series = make_series('Some Series', year, flag)
    series.is_current = current
    _add_issues(series, issue_count)

    assert series.search_result_name() == \
        'Some Series  (Test Publisher) %d %s' % (issue_count, shown)


def test_issue_lists(client, issues, publisher):
    """The issues of a series and of a publisher, as list and as covers."""
    url = '/publisher/%d/issues/' % publisher.id
    for page in (_get(client, '/series/%d/details/' % issues[0].series.id),
                 _get(client, url)):
        for issue, shown in zip(issues,
                                ('1950-01-11', '1950-02-12 ?', DASH)):
            assert _cells(page, 'Month %s 1950' % issue.number,
                          'On-sale') == [shown]
    page = _get(client, url, display='covers')
    assert re.findall(r'>\s*(1950-\d\d-\d\d[^<]*?)\s*<', page) == \
        ['1950-01-11', '1950-02-12 ?']


@pytest.mark.parametrize('flag, shown', ((True, '194? ?'),
                                         (False, '194?')))
def test_on_sale_date_with_question_marks(client, make_series, flag, shown):
    """
    A year with an unknown digit has its own question mark, and a guess
    another one: the list and the page of the issue show the same text.
    """
    issue = Issue.objects.create(
      series=make_series('Partial Series', 1940), number='1', sort_code=1,
      key_date='1940-01-00', publication_date='January 1940',
      on_sale_date='194?', on_sale_date_uncertain=flag)

    page = _get(client, '/series/%d/details/' % issue.series.id)
    assert _cells(page, 'January 1940', 'On-sale') == [shown]
    page = _get(client, '/issue/%d/' % issue.id)
    line = re.search(r'On-sale Date:</span>(.*?)</div>', page).group(1)
    assert _text(line) == shown


@pytest.mark.parametrize('flag', (True, False))
@pytest.mark.parametrize('on_sale', ('2005-04', '2005', '200?-04'))
def test_on_sale_date_without_day(client, make_series, on_sale, flag):
    """
    A day or month that nobody typed gets no text of its own: the date ends
    where the known part ends, and the mark of a guess follows it.
    """
    issue = Issue.objects.create(
      series=make_series('Short Series', 2005), number='1', sort_code=1,
      key_date='2005-04-00', publication_date='April 2005',
      on_sale_date=on_sale, on_sale_date_uncertain=flag)
    shown = on_sale + (' ?' if flag else '')

    page = _get(client, '/series/%d/details/' % issue.series.id)
    assert _cells(page, 'April 2005', 'On-sale') == [shown]
    page = _get(client, '/issue/%d/' % issue.id)
    line = re.search(r'On-sale Date:</span>(.*?)</div>', page).group(1)
    assert _text(line) == shown


def test_sequence_list(client, issues, feature):
    """The sequences of a feature, whose issue links its series."""
    for issue in issues:
        story = Story.objects.create(
          issue=issue, sequence_number=1, title='Story ' + issue.number,
          type_id=STORY_TYPES['comic story'])
        story.feature_name.add(
          FeatureNameDetail.objects.get(feature=feature))

    page = _get(client, '/feature/%d/sequences/' % feature.id)
    for issue, shown in zip(issues, ('1950-01-11', '1950-02-12 ?', DASH)):
        date, cell = _cells(page, 'Month %s 1950' % issue.number,
                            'On-sale Date', 'Issue')
        assert date == shown
        assert '(1950 ? series)' in cell


def test_covers_to_replace_of_a_series_without_year(client, make_series):
    """The missing year of the series is a question mark, not a gap."""
    issue = _add_issues(make_series('Some Series', 0), 1)[0]
    Cover.objects.create(issue=issue, marked=True, last_upload=NOON)

    page = _text(_get(client, '/covers_to_replace/'))

    assert 'Some Series #1 (? series)' in page


def test_cover_grids(client, issues, publisher):
    """
    The covers of a series, of a month, of a day and those to replace, with
    the day on sale and the year of the series.
    """
    for issue in issues:
        Cover.objects.create(issue=issue, marked=True, last_upload=NOON)

    month = '/publisher/%d/monthly_covers_on_sale/year/1950/month/2/' % \
        publisher.id
    assert '1950-02-12 ?' in _text(_get(client, month))
    for url in ('/series/%d/covers/' % issues[0].series.id,
                '/daily_covers/%s/' % DAY, '/covers_to_replace/'):
        page = _text(_get(client, url))
        assert '1950-02-12 ?' in page, url
        assert '1950-01-11' in page and '1950-01-11 ?' not in page, url
        assert '(1950 series)' not in page, url


# Creators, awards, schools, story arcs


def test_birth_and_death(client, creator):
    """
    A year with question marks in its digits gets no other one, on the
    page of the creator and in the search.
    """
    page = _text(_get(client, '/creator/%d/' % creator.id))
    assert '19?? month?' in page
    assert '1980? month?' in page
    page = _get(client, '/creator/name/Person/')
    assert _cells(page, 'Test Person', 'Date of Birth') == ['19??']


@pytest.mark.parametrize('year, flag, name', (
  ('1978', False, 'Test Person (b. 1978)'),
  ('1978', True, 'Test Person (b. 1978?)'),
  ('19??', True, 'Test Person (b. 19??)'),
  ('', False, 'Test Person'), ('', True, 'Test Person')))
def test_birth_year_in_the_name_of_a_creator(client, reader, creator, issues,
                                             year, flag, name):
    """
    The name of a creator holds the birth year as the page of the creator
    writes it: in titles, lists, links, menus and the birthdays of a day.
    """
    today, birth = datetime.today(), creator.birth_date
    birth.year, birth.year_uncertain = year, flag
    birth.month, birth.day = '%02d' % today.month, '%02d' % today.day
    birth.save()
    detail = creator.creator_names.get()
    story = Story.objects.create(
      issue=issues[0], sequence_number=1, title='Some Story',
      type_id=STORY_TYPES['comic story'])
    story.credits.create(
      creator=detail, credit_type=CreditType.objects.get_or_create(
        id=1, defaults={'name': 'script', 'sort_code': 1})[0])
    school = School.objects.create(school_name='Test School')
    CreatorDegree.objects.create(
      creator=creator, school=school, notes='',
      degree=Degree.objects.create(degree_name='Test Degree'))
    influence = CreatorArtInfluence.objects.create(
      creator=creator, influence_name='Some Painter', notes='')
    # the address, and the text around the name on its page
    pages = (
      ('/creator/name/Person/', '%s'),
      ('/creator/%d/' % creator.id, 'GCD :: Creator :: %s -->'),
      ('/creator/%d/issues/' % creator.id, 'for creator %s -->'),
      ('/series/%d/details/creators/' % issues[0].series.id, 'Role %s '),
      ('/school/%d/' % school.id, 'Test Degree %s -'),
      ('/creator_art_influence/%d/' % influence.id, '%s - Influence'),
      ('/daily_creators/', '%s'),
      ('/autocomplete/creator_name/', '"text": "%s"'),
    )

    client.force_login(reader)

    texts = {url: _text(_get(client, url, q='Test')) for url, _ in pages}
    assert [(url, texts[url]) for url, around in pages
            if around % name not in texts[url]] == []
    assert year or not [url for url in texts if '(b.' in texts[url]]


@pytest.mark.parametrize('kind', ('character', 'group'))
@pytest.mark.parametrize('year, flag, name', (
  (1965, False, 'Test Hero (p. 1965)'), (1965, True, 'Test Hero (p. 1965 ?)'),
  (None, True, 'Test Hero'), (None, False, 'Test Hero')))
def test_first_year_in_the_name_of_a_character(client, reader, place, kind,
                                               year, flag, name):
    """
    The name of a character or group holds its first year as the page of
    the record writes it: in titles, relations and menus.
    """
    model = {'character': Character, 'group': Group}[kind]
    relation = {'character': CharacterRelation, 'group': GroupRelation}[kind]
    relation_type = relation._meta.get_field('relation_type').related_model
    hero, other = [model.objects.create(
                     name=text, sort_name=text, language=place['language'],
                     year_first_published=first,
                     year_first_published_uncertain=guess)
                   for text, first, guess in (('Test Hero', year, flag),
                                              ('Other Hero', None, False))]
    relation.objects.create(
      # type 1 is a translation, which shows its name without the year
      relation_type=relation_type.objects.get_or_create(
        id=2, defaults={'type': 'some kind', 'reverse_type': 'kind of'})[0],
      **{'to_' + kind: other, 'from_' + kind: hero})
    names = {'character': 'character_names', 'group': 'group_names'}[kind]
    for record in (hero, other):
        _name(record, names)

    page = _text(_get(client, '/%s/%d/' % (kind, other.id)))
    assert ' - %s ' % name in page
    page = _text(_get(client, '/%s/%d/issues/' % (kind, hero.id)))
    assert 'for %s %s (Testish Dates)' % (kind, name) in page
    client.force_login(reader)
    page = _get(client, '/autocomplete/%s_name/' % kind, q='Test')
    assert '"%s (Testish Dates)' % name in page


@pytest.mark.parametrize('year, flag, on_creator, on_school', (
  (1990, False, 'in 1990', '1990'), (1991, True, 'in 1991 ?', '1991 ?'),
  (None, True, '', '-'), (None, False, '', '-')))
def test_degree(client, creator, year, flag, on_creator, on_school):
    """The year of a degree, on the pages of its creator and its school."""
    school = School.objects.create(school_name='Test School')
    CreatorDegree.objects.create(
      creator=creator, school=school, notes='',
      degree=Degree.objects.create(degree_name='Test Degree'),
      degree_year=year, degree_year_uncertain=flag)

    page = _get(client, '/creator/%d/' % creator.id)
    line = re.search(r'Test Degree, Test School</a>(.*?)</p>', page).group(1)
    assert _text(line) == on_creator
    page = _get(client, '/school/%d/' % school.id)
    assert _cells(page, 'Test Degree', 'Year Received') == [on_school]


# the begin and end year of a record, their flags, and their text
FULL_SPANS = (
  (1990, 1995, (False, False), '1990 - 1995'),
  (1990, 1995, (True, True), '1990 ? - 1995 ?'),
  (1990, 1995, (True, False), '1990 ? - 1995'),
  (1990, 1995, (False, True), '1990 - 1995 ?'))
SPANS = FULL_SPANS + (
  (1990, None, (False, False), '1990 - ?'),
  (None, 1995, (True, True), '? - 1995 ?'))


@pytest.mark.parametrize('began, ended, flags, shown', SPANS + (
  (None, None, (True, True), '?'),))
def test_school_years(client, creator, began, ended, flags, shown):
    """The years of a creator at a school, on the pages of both."""
    school = School.objects.create(school_name='Test School')
    CreatorSchool.objects.create(
      creator=creator, school=school, notes='', school_year_began=began,
      school_year_began_uncertain=flags[0], school_year_ended=ended,
      school_year_ended_uncertain=flags[1])

    page = _get(client, '/school/%d/' % school.id)

    assert _cells(page, 'Test Person', 'Years') == [shown]


@pytest.mark.parametrize('began, ended, flags, shown', SPANS + (
  (None, None, (True, True), None),))
def test_membership_of_a_creator(client, creator, began, ended, flags, shown):
    """The years of a membership; without any there is no such line."""
    CreatorMembership.objects.create(
      creator=creator, organization_name='Test Club', notes='',
      membership_year_began=began, membership_year_ended=ended,
      membership_year_began_uncertain=flags[0],
      membership_year_ended_uncertain=flags[1])

    page = _text(_get(client, '/creator/%d/' % creator.id))

    assert 'Test Club' in page
    if shown:
        assert 'Duration: %s ' % shown in page
    else:
        assert 'Duration:' not in page


@pytest.mark.parametrize('years, shown', (
  ('1990', '1990'), ('1991?', '1991?'), ('1990 1991 1992', '1990 - 1992'),
  ('1990? 1991?', '1990?; 1991?'), ('1990 1992?', '1990; 1992?'),
  ('1990 1991 1993?', '1990 - 1991; 1993?')))
def test_years_of_a_non_comic_work(client, creator, years, shown):
    """The years of a work as typed: at the creator and on its own page."""
    work = CreatorNonComicWork.objects.create(
      creator=creator, publication_title='Test Work',
      work_type=NonComicWorkType.objects.create(type='some kind'))
    for year in years.split():
        work.noncomicworkyears.create(work_year=int(year[:4]),
                                      work_year_uncertain='?' in year)

    for url in ('/creator/%d/' % creator.id,
                '/creator_non_comic_work/%d/' % work.id):
        page = _text(_get(client, url))
        line = re.search(r'Years?: ([-;? \d]*)', page).group(1)
        assert line.strip() == shown, url


@pytest.mark.parametrize('began, ended, flags, shown', FULL_SPANS + (
  (1990, None, (False, False), '1990 - present'),
  (1990, None, (True, True), '1990 ? - ?'),
  (None, None, (False, False), '? - present')))
def test_membership_of_a_group(client, place, began, ended, flags, shown):
    """The years of a member: at the character, at the group, on its page."""
    names = {'name': 'Test Hero', 'sort_name': 'Test Hero',
             'language': place['language']}
    hero = _name(Character.objects.create(**names), 'character_names')
    group = _name(Group.objects.create(**names), 'group_names')
    member = GroupMembership.objects.create(
      character=hero, group=group, year_joined=began,
      year_joined_uncertain=flags[0], year_left=ended,
      year_left_uncertain=flags[1],
      membership_type=GroupMembershipType.objects.create(type='some kind'))

    for url in ('/character/%d/' % hero.id, '/group/%d/' % group.id):
        assert '%s (some kind)' % shown in _text(_get(client, url)), url
    page = _text(_get(client, '/group_membership/%d/' % member.id))
    assert ' %s ' % shown in page


@pytest.mark.parametrize('began, ended, flags, shown', FULL_SPANS + (
  (1990, None, (False, False), '1990 - present'),
  (1990, None, (True, True), '1990 ? - ?'),
  (None, 1995, (False, False), '? - 1995'),
  (None, None, (True, True), '?')))
def test_years_of_a_feature_logo(client, began, ended, flags, shown):
    """The years on the page of a feature logo."""
    logo = FeatureLogo.objects.create(
      name='Test Logo', sort_name='Test Logo', year_began=began,
      year_began_uncertain=flags[0], year_ended=ended,
      year_ended_uncertain=flags[1])

    page = _text(_get(client, '/feature_logo/%d/' % logo.id))

    assert 'Years: %s Feature Logo:' % shown in page


@pytest.mark.parametrize('year, city, cells', (
  ('1978', 'Paris', ['1978?', 'Paris?']), ('', '', ['', ''])))
def test_download_of_a_birth(client, reader, creator, year, city, cells):
    """
    A download of creators holds the birth with its marks, one of which can
    be a digit, no space at the end, and an empty cell for a missing date
    or place.
    """
    Date.objects.filter(id=creator.birth_date_id).update(year=year)
    Creator.objects.filter(id=creator.id).update(
      birth_city=city, birth_city_uncertain=True)
    client.force_login(reader)

    response = client.get('/creator/name/Person/', {'_export': 'csv'})

    row, = csv.DictReader(io.StringIO(response.content.decode()))
    assert [row['Date of Birth'], row['Place of Birth']] == cells


def test_award_years(client, creator, issues):
    """
    The years of the awards of a creator, of its issue and of its sequence,
    in the list of the award and on the page of each received award.
    """
    name = CreatorNameDetail.objects.get(creator=creator)
    story = Story.objects.create(
      issue=issues[0], sequence_number=1, title='Test Story',
      type_id=STORY_TYPES['comic story'])
    role = CreditType.objects.get_or_create(
      name='test role', defaults={'sort_code': 9000})[0]
    story.credits.create(creator=name, credit_type=role)
    issues[0].credits.create(creator=name, credit_type=role)
    award = Award.objects.create(name='Test Award', notes='')
    received = [
      ReceivedAward.objects.create(
        award=award, award_name='Some Award %s' % (year or 'undated'),
        notes='', content_type=ContentType.objects.get_for_model(recipient),
        object_id=recipient.id, award_year=year,
        award_year_uncertain=flag)
      for recipient in (creator, issues[0], story)
      for year, flag in ((1990, False), (1991, True), (None, True))]

    page = _text(_get(client, '/creator/%d/' % creator.id))
    assert page.count('1991 ?: Test Award') == 3
    assert page.count('1990: Test Award') == 3
    assert page.count('Test Award') == 9
    page = _get(client, '/award/%d/' % award.id)
    for name, shown in (('Some Award 1990', '1990'),
                        ('Some Award 1991', '1991 ?'),
                        ('Some Award undated', '?')):
        assert _cells(page, name, 'Year Awarded') == [shown]
    for one, shown in zip(received, ('1990', '1991 ?', None)):
        page = _text(_get(client, '/received_award/%d/' % one.id))
        found = re.search(r'Award Year: (\d+(?: \?)?)', page)
        assert (found and found.group(1)) == shown


def test_story_arc_without_publication_date(client, place, make_series):
    """
    A story and a reprint of an arc: the brackets hold the publication date
    of the issue, and there are none without it. An issue with two stories
    of the arc is named once.
    """
    arc = StoryArc.objects.create(name='Test Arc', sort_name='Test Arc',
                                  language=place['language'])
    series = make_series('Arc Series', 1950)
    for number, date in enumerate(('May 1950', '', 'June 1950', ''), 1):
        issue = Issue.objects.create(series=series, number=str(number),
                                     sort_code=number, publication_date=date)
        story = Story.objects.create(
          issue=issue, sequence_number=1, title='Arc Story %d' % number,
          type_id=STORY_TYPES['comic story'])
        story.story_arc.add(arc)
        if number > 2:
            origin = Story.objects.create(
              issue=Issue.objects.create(series=series, sort_code=number * 9,
                                         number=str(number * 9)),
              sequence_number=1, type_id=STORY_TYPES['comic story'])
            Reprint.objects.create(origin=origin, target=story)
        else:
            Story.objects.create(
              issue=issue, sequence_number=2, title='Second %d' % number,
              type_id=STORY_TYPES['comic story']).story_arc.add(arc)

    page = _text(_get(client, '/story_arc/%d/' % arc.id))
    for number in range(1, 5):
        assert 'Arc Story %d' % number in page
    assert 'Reprints:' in page
    assert 'Second 1' in page and 'Second 2' in page
    assert page.count('(May 1950)') == 1 and '(June 1950)' in page
    assert '()' not in page


# Downloads and new tables


def test_downloads_keep_the_plain_value(client, reader, place, publisher,
                                        make_series, feature, issues):
    """A download holds the year or date alone, as it always did."""
    feature_name = FeatureNameDetail.objects.get(feature=feature)
    for name, year, flag, _ in STATES:
        Publisher.objects.create(name=name, country=place['country'],
                                 **_years(year, flag))
        first = {'name': name, 'sort_name': name,
                 'language': place['language'], 'year_first_published': year,
                 'year_first_published_uncertain': flag}
        Character.objects.create(**first)
        Feature.objects.create(genre='', feature_type=feature.feature_type,
                               **first)
        FeatureLogo.objects.create(
          name=name, sort_name=name,
          **_years(year, flag)).feature_name.add(feature_name)
    for issue in issues:
        Story.objects.create(
          issue=issue, sequence_number=1, title='Story ' + issue.number,
          type_id=STORY_TYPES['comic story']).feature_name.add(feature_name)
    make_series('Guess Testmark', 1991, True)
    make_series('Zero Testmark', 0)
    client.force_login(reader)

    def rows(url, *headers):
        """The text of the cells under the `headers`, row by row."""
        response = client.get(url, {'_export': 'csv'})
        assert response.status_code == 200
        head, *lines = csv.reader(io.StringIO(response.content.decode()))
        return [[_text(line[head.index(header)]) for header in headers]
                for line in lines]

    def by_name(url, *headers):
        """The cells of each row after the first one, by the first one."""
        return {name: cells for name, *cells in rows(url, *headers)}

    years = {
      'Known Testmark': ['1990', '1995'], 'Guess Testmark': ['1991', '1996'],
      'Flag Testmark': ['', ''], 'Empty Testmark': ['', ''],
      'Zero Testmark': ['0', '0']}
    assert by_name('/publisher/name/Testmark/',
                   'Publisher', 'Began', 'Ended') == years
    assert by_name('/feature/%d/' % feature.id,
                   'Name', 'Year began', 'Year ended') == years
    for kind in ('character', 'feature'):
        url = '/%s/name/Testmark/' % kind
        assert by_name(url, kind.title(), 'First Published') == {
          name: cells[:1] for name, cells in years.items()}, kind
    assert by_name('/series/name/Testmark/', 'Series', 'Year') == {
      'Guess Testmark': ['1991'], 'Zero Testmark': ['0']}
    for url, header in (
      ('/publisher/%d/issues/' % publisher.id, 'On-sale'),
      ('/feature/%d/sequences/' % feature.id, 'On-sale Date')):
        assert rows(url, header) == [
          ['1950-01-11'], ['1950-02-12'], ['']], url


def _all_tables(base=tables.Table):
    """Every table class of the models of apps.gcd."""
    for table in base.__subclasses__():
        if table.__module__.startswith('apps.gcd.models'):
            yield table
        yield from _all_tables(table)


def test_every_table_writes_its_guesses():
    """
    A column of a field that has an _uncertain twin has its own render, so
    a new table cannot forget the question mark.
    """
    for module in pkgutil.iter_modules(gcd_models.__path__):
        importlib.import_module('apps.gcd.models.' + module.name)
    fields = {field.name for model
              in django_apps.get_app_config('gcd').get_models()
              for field in model._meta.get_fields()}
    checked, bare = set(), set()
    for table in _all_tables():
        for name, column in table.base_columns.items():
            field = str(column.accessor or name).split('__')[-1]
            if field + '_uncertain' not in fields:
                continue
            checked.add(field)
            if not hasattr(table, 'render_' + name) and \
               type(column).render is tables.Column.render:
                bare.add('%s.%s' % (table.__name__, name))

    assert {'year_began', 'year_ended', 'on_sale_date',
            'year_first_published'} <= checked
    assert not bare
