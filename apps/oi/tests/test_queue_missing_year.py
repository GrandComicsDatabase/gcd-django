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
                             Series)
from apps.gcd.models.feature import FeatureType
from apps.oi import models as oi_models
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, CoverRevision,
                            SeriesRevision)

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
