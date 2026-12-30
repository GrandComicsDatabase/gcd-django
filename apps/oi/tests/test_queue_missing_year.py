# -*- coding: utf-8 -*-
"""
The change queues name a record with its year: a guess with its question
mark, a missing one as '?', never as None.

Source: wiki, Year Began: "A question mark will appear next the Year
Began"; the page of the record shows '?' for a missing year.
"""

import html
import re

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import (Brand, BrandGroup, Issue, Printer, Publisher,
                             Series, StoryType, Universe)
from apps.gcd.models.award import Award
from apps.gcd.models.character import CharacterNameDetail
from apps.gcd.models.creator import Creator, NonComicWorkType
from apps.gcd.models.feature import FeatureType
from apps.oi import models as oi_models
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, CoverRevision,
                            CreatorNonComicWorkRevision,
                            ReceivedAwardRevision, SeriesRevision,
                            StoryRevision)
from apps.oi.templatetags.compare import cell_value, field_value
from apps.stddata.models import Date

pytestmark = pytest.mark.django_db

QUEUES = ('editing', 'pending', 'reviewing')
# the year and flag of a record, and its text in the name
YEARS = ((1990, False, '1990'), (1991, True, '1991 ?'), (None, False, '?'),
         (None, True, '?'))


@pytest.fixture
def editor(any_indexer):
    """An indexer who may open the queues."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    return any_indexer


@pytest.fixture
def changes(editor, any_country, any_language):
    """
    A function that makes a change of each kind under review, with the
    year and flag given, and returns the name of each in the queues.
    """
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=any_country)
    printer = Printer.objects.create(name='Test Printer',
                                     country=any_country)
    group = BrandGroup.objects.create(name='Test Group', parent=publisher)
    emblem = Brand.objects.create(name='Test Emblem')
    place = {'country': any_country}
    language = {'language': any_language}
    kinds = (
      ('publisher', 'Publisher', '%s (%s, XZZ)', 'year_began', place),
      ('indicia_publisher', 'IndiciaPublisher',
       'Test Publisher: %s (%s, XZZ)', 'year_began',
       {**place, 'parent': publisher}),
      ('brand_group', 'BrandGroup', 'Test Publisher: %s (%s)',
       'year_began', {'parent': publisher}),
      ('brand', 'Brand', 'Test Group: %s (%s)', 'year_began', {}),
      ('printer', 'Printer', '%s (%s, XZZ)', 'year_began', place),
      ('indicia_printer', 'IndiciaPrinter', 'Test Printer: %s (%s, XZZ)',
       'year_began', {**place, 'parent': printer}),
      ('feature', 'Feature', '%s (%s, XZZ)', 'year_first_published',
       {**language, 'genre': '',
        'feature_type': FeatureType.objects.create(name='Some Type')}),
      ('feature_logo', 'FeatureLogo', '%s (%s)', 'year_began', {}),
      ('universe', 'Universe', 'Test Verse: %s - Test-1 (%s)',
       'year_first_published',
       {'multiverse': 'Test Verse', 'designation': 'Test-1'}),
      ('character', 'Character', '%s (%s, XZZ)', 'year_first_published',
       language),
      ('group', 'Group', '%s (%s, XZZ)', 'year_first_published', language),
    )

    def add(kind, model, **values):
        """A change of this kind that the editor also reviews."""
        changeset = Changeset.objects.create(
          state=states.REVIEWING, indexer=editor, approver=editor,
          change_type=CTYPES[kind])
        return getattr(oi_models, model + 'Revision').objects.create(
          changeset=changeset, **values)

    def make(year, flag, shown):
        names = []
        for kind, model, pattern, field, values in kinds:
            name = 'Some %s' % model
            revision = add(kind, model, name=name, **values,
                           **{field: year, field + '_uncertain': flag})
            if kind == 'brand':
                revision.group.add(group)
            names.append(pattern % (name, shown))
        add('brand_use', 'BrandUse', emblem=emblem, publisher=publisher,
            year_began=year, year_began_uncertain=flag)
        names.append('Test Emblem at Test Publisher (%s)' % shown)
        return names
    return make


def _page(client, url_name):
    """The text of a queue."""
    response = client.get(reverse(url_name))
    assert response.status_code == 200
    text = html.unescape(re.sub(r'<[^>]*>', '', response.content.decode()))
    return ' '.join(text.split())


@pytest.mark.parametrize('year, flag, shown', YEARS)
@pytest.mark.parametrize('queue', QUEUES)
def test_names_in_the_queues(client, editor, changes, queue, year, flag,
                             shown):
    """Every kind of record is named with its year in the three queues."""
    names = changes(year, flag, shown)
    client.force_login(editor)

    page = _page(client, queue)

    assert [name for name in names if name not in page] == []


@pytest.mark.parametrize('year, flag, shown', (
  (1950, False, '1950'), (1950, True, '1950 ?'), (0, False, '?'),
  (0, True, '?')))
def test_series_year_in_the_covers_queue(client, editor, any_country,
                                         any_language, year, flag, shown):
    """The covers queue shows the year of the series after its publisher."""
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=year,
      year_began_uncertain=flag, country=any_country, language=any_language,
      publisher=Publisher.objects.create(name='Test Publisher',
                                         country=any_country),
      is_comics_publication=True, publication_dates='')
    issue = Issue.objects.create(series=series, number='1', sort_code=1)
    CoverRevision.objects.create(
      issue=issue, changeset=Changeset.objects.create(
        state=states.PENDING, indexer=editor, change_type=CTYPES['cover']))
    client.force_login(editor)

    assert '(Test Publisher, %s)' % shown in _page(client, 'pending_covers')


@pytest.mark.parametrize('year, flag, shown', (
  (1950, False, '1950'), (1950, True, '1950 ?'), (0, False, '?'),
  (0, True, '?')))
@pytest.mark.parametrize('queue', QUEUES)
def test_new_series_in_the_queues(client, editor, any_country, any_language,
                                  queue, year, flag, shown):
    """A series that is being added is named as it will be on its page."""
    SeriesRevision.objects.create(
      changeset=Changeset.objects.create(
        state=states.REVIEWING, indexer=editor, approver=editor,
        change_type=CTYPES['series']),
      name='Some Series', year_began=year, year_began_uncertain=flag,
      country=any_country, language=any_language,
      publisher=Publisher.objects.create(name='Test Publisher',
                                         country=any_country),
      is_comics_publication=True)
    client.force_login(editor)

    assert 'Some Series (%s series)' % shown in _page(client, queue)


@pytest.mark.parametrize('year, flag, shown', (
  (1990, False, ' (1990)'), (1991, True, ' (1991 ?)'), (None, True, ''),
  (None, False, '')))
@pytest.mark.parametrize('queue', QUEUES)
def test_received_award_in_the_queues(client, editor, queue, year, flag,
                                      shown):
    """
    An award is named with its year and with the creator that got it, who
    has a guessed birth year; an award without a year gets no brackets.
    """
    creator = Creator.objects.create(
      gcd_official_name='Test Person', death_date=Date.objects.create(),
      birth_date=Date.objects.create(year='1978', year_uncertain=True))
    ReceivedAwardRevision.objects.create(
      changeset=Changeset.objects.create(
        state=states.REVIEWING, indexer=editor, approver=editor,
        change_type=CTYPES['received_award']),
      recipient=creator, award=Award.objects.create(name='Test Award'),
      award_name='Best Test', award_year=year, award_year_uncertain=flag)
    client.force_login(editor)

    page = _page(client, queue)

    name = 'Test Person (b. 1978?): Test Award - Best Test'
    assert name + shown in page
    assert shown or name + ' (' not in page


@pytest.mark.parametrize('flag, notes', ((False, 2), (True, 0)))
def test_universe_used_before_its_first_year(client, editor, any_language,
                                             any_added_issue, flag, notes):
    """
    The compare page of a sequence notes a universe that is younger than
    the issue, for the universe of the sequence and for the one of a
    character. A guessed first year cannot show an error and has no note.
    """
    universe = Universe.objects.create(
      multiverse='Test Verse', name='Main', designation='Test-1',
      year_first_published=1990, year_first_published_uncertain=flag)
    hero = CharacterNameDetail.objects.create(
      name='Some Hero', sort_name='Some Hero', is_official_name=True,
      character=oi_models.Character.objects.create(
        name='Some Hero', sort_name='Some Hero', universe=universe,
        language=any_language))
    changeset = Changeset.objects.create(
      state=states.REVIEWING, indexer=editor, approver=editor,
      change_type=CTYPES['issue'])
    oi_models.IssueRevision.clone(any_added_issue, changeset)
    revision = StoryRevision.objects.create(
      changeset=changeset, issue=any_added_issue, title='Some Title',
      sequence_number=0, type=StoryType.objects.get_or_create(
        name='comic story', defaults={'sort_code': 1})[0])
    revision.universe.add(universe)
    revision.story_character_revisions.create(
      changeset=changeset, character=hero, universe=universe)
    client.force_login(editor)

    response = client.get('/changeset/%d/compare/' % changeset.id)

    assert response.status_code == 200
    page = ' '.join(response.content.decode().split())
    note = 'Universe "%s" used before its year first published ' % (
      html.escape(str(universe)))
    assert (page.count(note), page.count(note + '1990.')) == (notes, notes)


def _compare_rows(client, changeset):
    """The cells of each row of the compare page, by the name of the field."""
    response = client.get('/changeset/%d/compare/' % changeset.id)
    rows = {}
    for row in re.findall(r'<tr.*?</tr>', response.content.decode(), re.S):
        cells = [' '.join(html.unescape(re.sub(r'<[^>]*>', '', cell)).split())
                 for cell in re.findall(r'<t[dh].*?>(.*?)</t[dh]>', row, re.S)]
        rows[cells[0]] = cells[1:]
    return rows


@pytest.mark.parametrize('model, year, new_year, on_page', (
  ('publisher', None, None, ['', '']), ('publisher', 1990, 1990, ['1990'] * 2),
  ('publisher', None, 1990, ['', '1990']),
  ('publisher', 1990, None, ['1990', '']),
  ('series', 0, 0, ['', '']), ('series', 1990, 1990, ['1990'] * 2),
  ('series', 0, 1990, ['', '1990'])))
def test_missing_year_on_the_compare_page(client, editor, any_country,
                                          any_language, model, year, new_year,
                                          on_page):
    """
    The compare page leaves the cell of a missing year empty, as it does
    for the other missing texts: no None, and no 0 for a series. The same
    when the change adds the year or takes it away.
    """
    values = {'name': 'Some Name', 'country': any_country,
              'year_began': year, 'year_began_uncertain': True}
    if model == 'series':
        values.update(language=any_language, is_comics_publication=True,
                      publisher=Publisher.objects.create(
                        name='Test Publisher', country=any_country))
    kind = {'publisher': oi_models.PublisherRevision,
            'series': SeriesRevision}[model]
    added, changeset = [Changeset.objects.create(
                          state=state, indexer=editor, approver=editor,
                          change_type=CTYPES[model])
                        for state in (states.APPROVED, states.REVIEWING)]
    first = kind.objects.create(changeset=added, **values)
    first.commit_to_display()
    revision = kind.clone(first.source, changeset)
    revision.year_began = new_year
    revision.save()
    client.force_login(editor)

    rows = _compare_rows(client, changeset)

    assert rows['Year Began'] == on_page
    assert rows['Year Began Uncertain'] == ['Yes', 'Yes']
    assert rows['Year Ended'] == ['', '']


@pytest.mark.parametrize('before, after, on_page', (
  ((None, None, None), (1972, 2, None),
   (['', '1972'], ['', '2'], ['', ''])),
  ((1972, 2, 5), (1972, None, None),
   (['1972', '1972'], ['2', ''], ['5', ''])),
  ((1972, 2, 5), (1972, 2, 5),
   (['1972', '1972'], ['2', '2'], ['5', '5']))))
def test_missing_on_sale_month_on_the_compare_page(client, editor,
                                                   any_added_issue, before,
                                                   after, on_page):
    """
    The month or the day of an on-sale date that is missing leaves its
    cell of the compare page empty, like a missing year: no None.
    """
    changeset = Changeset.objects.create(
      state=states.REVIEWING, indexer=editor, approver=editor,
      change_type=CTYPES['issue'])
    revision = oi_models.IssueRevision.clone(any_added_issue, changeset)
    for shown, parts in ((revision.previous(), before), (revision, after)):
        (shown.year_on_sale, shown.month_on_sale,
         shown.day_on_sale) = parts
        shown.save()
    client.force_login(editor)

    rows = _compare_rows(client, changeset)

    assert (rows['Year On Sale'], rows['Month On Sale'],
            rows['Day On Sale']) == on_page


def test_flag_of_a_missing_year_keeps_its_cell():
    """
    Only the year leaves its cell empty: a flag that is not set still
    says so, as in the rows of the other flags.
    """
    revision = oi_models.FeatureRevision()

    assert cell_value(revision, 'year_first_published') == ''
    flag = 'year_first_published_uncertain'
    assert cell_value(revision, flag) == field_value(revision, flag) != ''


def test_change_of_a_non_comic_work_keeps_its_years(editor, client):
    """
    The form of a change holds the years as an editor types them, so that
    the compare page shows no change. The preview shows them as the page.
    """
    def changeset(state):
        """A change of the work in the given state."""
        return Changeset.objects.create(
          state=state, indexer=editor,
          change_type=CTYPES['creator_non_comic_work'])

    added = CreatorNonComicWorkRevision.objects.create(
      changeset=changeset(states.APPROVED), work_years='1976?; 1980',
      creator=Creator.objects.create(
        gcd_official_name='Test Person', sort_name='Person, Test',
        birth_date=Date.objects.create(), death_date=Date.objects.create()),
      publication_title='Test Work',
      work_type=NonComicWorkType.objects.create(type='some kind'))
    added.commit_to_display()

    revision = CreatorNonComicWorkRevision.clone(
      added.creator_non_comic_work, changeset(states.OPEN))

    assert revision.work_years == '1976?; 1980'
    client.force_login(editor)
    for typed in ('1976?; 1980', '1976 ?; 1980'):
        revision.work_years = typed
        revision.save()
        page = client.get(
          '/creator_non_comic_work/revision/%d/preview/' % revision.id)
        assert '1976 ?; 1980' in page.content.decode()
