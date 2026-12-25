"""The series overview of API v1 mirrors the overview page: an "also
known as" record of the series has its row, with the cover, the dates and
the longest story of the indexed issue (#1179: "cover, sequences and
issue data are shown from the indexed issue").
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series, Story, StoryType
from apps.stddata.models import Country, Language

VARIANT = 1
ALSO_KNOWN_AS = 2


def _story(issue, title, page_count):
    """Return a new comic story of `issue`."""
    return Story.objects.create(
        issue=issue, title=title, page_count=page_count, sequence_number=1,
        type=StoryType.objects.get(name='comic story'))


@pytest.fixture
def series(db):
    """Test Series and Second Series; the second has the issue 12."""
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Overview'})[0]
    language = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Overview'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1960)
    first, second = [Series.objects.create(
        name=name, sort_name=name, year_began=1965, country=country,
        language=language, publisher=publisher, is_comics_publication=True,
        publication_dates='1965')
        for name in ('Test Series', 'Second Series')]
    twelve = Issue.objects.create(series=second, number='12', sort_code=1,
                                  publication_date='novembre 1965')
    _story(twelve, 'Story 12', 20)
    return first, second


def _record(series, number, relation_type=ALSO_KNOWN_AS):
    """Give an issue of the first series, with cover, dates and story, a
    record in the second; return the record and the cover."""
    base = Issue.objects.create(
        series=series[0], number=str(number), sort_code=number,
        publication_date='gennaio 1966', key_date='1966-01-00',
        on_sale_date='1965-12-28')
    _story(base, 'Story %d' % number, 90)
    cover = Cover.objects.create(issue=base)
    record = Issue.objects.create(
        series=series[1], number='3%d' % number, sort_code=30 + number,
        variant_of=base, variant_cover_status=3,
        relation_type=relation_type)
    return record, cover


def _overview(client, series):
    """Return the rows of the overview and the number of its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('series-overview-list', kwargs={
            'series_id': series[1].id}), {'format': 'json'})
    assert response.status_code == 200
    data = response.json()
    return data.get('results', data) if isinstance(data, dict) else data, \
        len(queries)


@pytest.mark.django_db
def test_overview_has_the_record_with_the_data_of_its_issue(client, series):
    """The row keeps the id and the number of the record; its data is the
    one of the indexed issue."""
    record, cover = _record(series, 4)

    rows, _ = _overview(client, series)

    assert [row['number'] for row in rows] == ['12', '34']
    row = rows[1]
    assert (row['issue_id'], row['descriptor']) == (record.id, '34')
    assert (row['publication_date'], row['key_date'],
            row['on_sale_date']) == ('gennaio 1966', '1966-01-00',
                                     '1965-12-28')
    assert row['cover_url'].endswith('/w400/%d.jpg' % cover.id)
    assert row['longest_story']['title'] == 'Story 4'
    assert rows[0]['publication_date'] == 'novembre 1965'
    assert rows[0]['longest_story']['title'] == 'Story 12'


@pytest.mark.django_db
def test_overview_has_no_variant(client, series):
    """A variant of an issue of another series stays out."""
    _record(series, 4, relation_type=VARIANT)

    rows, _ = _overview(client, series)

    assert [row['number'] for row in rows] == ['12']


@pytest.mark.django_db
def test_overview_queries_do_not_grow_with_the_records(client, series):
    """Four records take the queries of four ordinary issues with the
    same data, plus the four that read the indexed issues, their covers,
    their stories and the credits of these, all at once."""
    for number in range(4, 8):
        _record(series, number)
    _overview(client, series)

    rows, with_records = _overview(client, series)

    assert len(rows) == 5
    for record in Issue.objects.filter(series=series[1],
                                       relation_type=ALSO_KNOWN_AS):
        record.variant_of.story_set.update(issue=record)
        record.variant_of.cover_set.update(issue=record)
        Issue.objects.filter(id=record.id).update(
            variant_of=None, relation_type=VARIANT)
    same_rows, ordinary = _overview(client, series)
    assert [row['longest_story'] for row in same_rows] == [
        row['longest_story'] for row in rows]
    assert with_records == ordinary + 4
