# -*- coding: utf-8 -*-
"""Tests of the Sequence List of a creator, its names and its signatures.

Each row of the list shows the title of the sequence, its feature names
and text feature, its type and page count, its issue with the publisher
code and the variant label, and the publisher with the flag of its
country. The page reads these values for all its rows together, so its
number of queries does not grow with the rows. Each sequence is listed
once, whatever the number of its credits.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django_tables2 import RequestConfig

from apps.gcd.models import (CodeNumberType, CreditType, Feature,
                             FeatureNameDetail, FeatureType, Issue,
                             Publisher, PublisherCodeNumber, Series, Story,
                             StoryCredit, StoryType)
from apps.gcd.models.creator import (Creator, CreatorNameDetail,
                                     CreatorSignature)
from apps.gcd.models.story import StoryTable
from apps.stddata.models import Country, Date, Language, Script

SCRIPT = 1
PENCILS = 2
PUBLISHER_CODE = 1


@pytest.fixture
def creator(db):
    """A creator with its official name and a second name."""
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name='Some Writer', sort_name='Writer, Some',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        name='Some Writer', creator=creator, in_script=script,
        is_official_name=True)
    CreatorNameDetail.objects.create(
        name='S. Writer', creator=creator, in_script=script)
    return creator


def _names(creator):
    """Return the official name and the second name of the creator."""
    names = creator.creator_names.order_by('-is_official_name', 'id')
    return list(names)


def _credit_type(credit_type_id, name):
    """Return the credit type with this id, made when it is missing."""
    return CreditType.objects.get_or_create(
        id=credit_type_id,
        defaults={'name': name, 'sort_code': credit_type_id})[0]


def _series(number):
    """Make a series of its own publisher, which has its own country."""
    country = Country.objects.get_or_create(
        code='q%d' % number, defaults={'name': 'Testland %d' % number})[0]
    language = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Q'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher %d' % number, country=country,
        year_began=1950)
    return Series.objects.create(
        name='Test Series %d' % number, sort_name='Test Series %d' % number,
        year_began=1950, country=country, language=language,
        publisher=publisher, is_comics_publication=True, has_gallery=False,
        publication_dates='1950')


def _add_rows(creator, first, count):
    """
    Add count groups of two sequences, numbered from first, each group in
    a series of its own. The first sequence of a group has a type, a
    linked feature name and a text feature, and its issue has one active
    publisher code; its credit is for the official name. The second
    sequence is in an unnamed variant of that issue; its credit is for
    the second name. Return the data that each group shows.
    """
    official, other = _names(creator)
    script = _credit_type(SCRIPT, 'script')
    code_type = CodeNumberType.objects.get_or_create(
        id=PUBLISHER_CODE, defaults={'name': 'Test Publisher Code'})[0]
    feature_type = FeatureType.objects.get_or_create(
        name='Test Feature Type')[0]
    comic_story = StoryType.objects.get(name='comic story')
    groups = []
    for number in range(first, first + count):
        series = _series(number)
        issue = Issue.objects.create(
            number='%d' % number, series=series, sort_code=1,
            publication_date='1950', key_date='1950-01-00')
        variant = Issue.objects.create(
            number='%d' % number, series=series, sort_code=2,
            variant_of=issue, publication_date='1950',
            key_date='1950-01-00')
        code = PublisherCodeNumber.objects.create(
            issue=issue, number_type=code_type, number='TC-%d' % number)
        feature = Feature.objects.create(
            name='Test Feature %d' % number,
            sort_name='Test Feature %d' % number,
            language=series.language, feature_type=feature_type,
            year_first_published=1950)
        feature_name = FeatureNameDetail.objects.create(
            feature=feature, name='Test Feature %d' % number,
            sort_name='Test Feature %d' % number)
        story = Story.objects.create(
            issue=issue, sequence_number=1, type=comic_story,
            title='Test Story %d' % number,
            feature='Text Feature %d' % number)
        story.feature_name.add(feature_name)
        StoryCredit.objects.create(creator=official, story=story,
                                   credit_type=script)
        variant_story = Story.objects.create(
            issue=variant, sequence_number=1, type=comic_story,
            title='Variant Story %d' % number)
        StoryCredit.objects.create(creator=other, story=variant_story,
                                   credit_type=script)
        groups.append({'story': story, 'variant_story': variant_story,
                       'feature_name': feature_name, 'code': code,
                       'type': comic_story, 'series': series})
    return groups


def _list(client, url):
    """
    Return the response of the list at the url, its table rows and the
    number of queries it ran.
    """
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    assert response.status_code == 200
    rows = list(response.context['table'].paginated_rows)
    return response, rows, len(context.captured_queries)


@pytest.mark.django_db
def test_queries_do_not_grow_with_the_rows(client, creator):
    """
    The Sequence List of a creator runs the same number of queries for
    three times the rows, each row with every value that the row shows.
    """
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})
    _add_rows(creator, 1, 2)
    client.get(url)

    response, rows, few = _list(client, url)
    assert len(rows) == 4

    groups = _add_rows(creator, 3, 4)
    response, rows, more = _list(client, url)
    assert len(rows) == 12
    page = response.content.decode()
    for group in groups:
        assert group['feature_name'].name in page
        assert '(%s)' % group['code'].number in page

    assert more == few


@pytest.mark.django_db
def test_each_sequence_listed_once(client, creator):
    """
    A sequence credited to two names of the creator, and a sequence with
    two credits of one name, are each listed once, and the number of
    sequences that the page shows counts each once.
    """
    official, other = _names(creator)
    groups = _add_rows(creator, 1, 1)
    story = groups[0]['story']
    variant_story = groups[0]['variant_story']
    StoryCredit.objects.create(creator=other, story=story,
                               credit_type=_credit_type(PENCILS, 'pencils'))
    StoryCredit.objects.create(creator=other, story=variant_story,
                               credit_type=_credit_type(PENCILS, 'pencils'))
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    response, rows, queries = _list(client, url)

    assert sorted(row.record.id for row in rows) == sorted(
        [story.id, variant_story.id])
    assert '1 to 2 of 2 sequences' in response.content.decode()


@pytest.mark.django_db
def test_signature_list_keeps_its_rows(client, creator):
    """
    The list of a signature shows the sequences with a credit of that
    signature, each once, and no sequence of the creator without one.
    """
    official, other = _names(creator)
    signature = CreatorSignature.objects.create(name='Some Signature',
                                                creator=creator)
    groups = _add_rows(creator, 1, 3)
    signed = groups[0]['story']
    twice_signed = groups[1]['story']
    deleted_signed = groups[2]['story']
    pencils = _credit_type(PENCILS, 'pencils')
    StoryCredit.objects.filter(story=signed).update(signature=signature)
    StoryCredit.objects.filter(story=twice_signed).update(
        signature=signature)
    StoryCredit.objects.create(creator=other, story=twice_signed,
                               credit_type=pencils, signature=signature)
    StoryCredit.objects.create(creator=other, story=deleted_signed,
                               credit_type=pencils, signature=signature,
                               deleted=True)
    url = reverse('creator_signature_sequences',
                  kwargs={'creator_id': signature.id})

    response, rows, queries = _list(client, url)

    assert sorted(row.record.id for row in rows) == sorted(
        [signed.id, twice_signed.id])
    assert '1 to 2 of 2 sequences' in response.content.decode()


@pytest.mark.django_db
def test_row_shows_what_it_showed(client, creator):
    """
    A row shows the feature names, the text feature, the type, the
    publisher code of the issue, the label of an unnamed variant and the
    publisher, as their records hold them.
    """
    group = _add_rows(creator, 1, 1)[0]
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    response, rows, queries = _list(client, url)

    cells = {row.record.id: (str(row.get_cell('story')),
                             str(row.get_cell('issue')),
                             str(row.get_cell('publisher')))
             for row in rows}
    story_cell, issue_cell, publisher_cell = cells[group['story'].id]
    assert group['feature_name'].name in story_cell
    assert group['feature_name'].get_absolute_url() in story_cell
    assert group['story'].feature in story_cell
    assert group['type'].name in story_cell
    assert '#%s (%s)' % (group['story'].issue.number,
                         group['code'].number) in issue_cell
    publisher = group['series'].publisher
    assert publisher.name in publisher_cell
    assert publisher.get_absolute_url() in publisher_cell

    variant_cells = cells[group['variant_story'].id]
    assert '#%s [unnamed variant]' % (
        group['variant_story'].issue.number) in variant_cells[1]
    assert group['type'].name in variant_cells[0]


@pytest.mark.django_db
def test_deleted_credit_is_not_listed(client, creator):
    """
    A sequence whose only credit for the creator is deleted is not in the
    list of the creator, nor in the list of that name.
    """
    official, other = _names(creator)
    groups = _add_rows(creator, 1, 2)
    kept = groups[0]['story']
    removed = groups[1]['story']
    StoryCredit.objects.filter(story=removed).update(deleted=True)

    for url in (reverse('creator_sequences',
                        kwargs={'creator_id': creator.id}),
                reverse('creator_name_sequences',
                        kwargs={'creator_id': official.id})):
        response, rows, queries = _list(client, url)
        ids = [row.record.id for row in rows]
        assert kept.id in ids
        assert removed.id not in ids


@pytest.mark.django_db
def test_shown_count_is_the_number_of_rows(client, creator):
    """
    The number of sequences that the page shows is the number of its
    rows, with no filter, with a Story Type filter that keeps some rows,
    and with a Story Type filter that keeps none.
    """
    groups = _add_rows(creator, 1, 2)
    other_type = StoryType.objects.create(name='other type',
                                          sort_code=9001)
    unused = StoryType.objects.create(name='unused type', sort_code=9002)
    Story.objects.filter(id=groups[0]['variant_story'].id).update(
        type=other_type)
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    for query, expected in (('', 4),
                            ('?story_type=%d' % groups[0]['type'].id, 3),
                            ('?story_type=%d' % other_type.id, 1),
                            ('?story_type=%d' % unused.id, 0)):
        response, rows, queries = _list(client, url + query)
        assert len(rows) == expected
        assert response.context['page'].paginator.count == expected


@pytest.mark.django_db
def test_each_sort_has_one_order(client, creator):
    """
    Under each sort of the list, the sequences of one issue come in the
    order of their sequence numbers, and a tie in the sequence number in
    the order of the records. So each order is unique, and each sequence
    is on one page only.
    """
    official, other = _names(creator)
    script = _credit_type(SCRIPT, 'script')
    comic_story = StoryType.objects.get(name='comic story')
    issue = Issue.objects.create(
        number='1', series=_series(1), sort_code=1,
        publication_date='1950', key_date='1950-01-00',
        on_sale_date='1950-01-00')
    stories = []
    for sequence_number in (4, 3, 2, 2, 1, 0):
        story = Story.objects.create(
            issue=issue, sequence_number=sequence_number, type=comic_story,
            title='Same Title')
        StoryCredit.objects.create(creator=official, story=story,
                                   credit_type=script)
        stories.append(story)
    expected = [story.id for story in sorted(
        stories, key=lambda story: (story.sequence_number, story.id))]
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    for sort in ('issue', 'story', 'publisher', 'publication_date',
                 'on_sale_date'):
        response, rows, queries = _list(client, '%s?sort=%s' % (url, sort))
        assert [row.record.id for row in rows] == expected, sort


@pytest.mark.django_db
def test_sequences_of_one_issue_stay_together(client, creator):
    """
    Two series of one publisher with the same sort name, each with an
    issue of the same sort code and dates, tie on every key of the sorts
    by publisher and by date before their last keys. Under each of these
    sorts, ascending and descending, the sequences of one issue still
    come together, in the order of their sequence numbers, and the issue
    of the older record first.
    """
    official, other = _names(creator)
    script = _credit_type(SCRIPT, 'script')
    comic_story = StoryType.objects.get(name='comic story')
    first_series = _series(1)
    second_series = Series.objects.create(
        name=first_series.name, sort_name=first_series.sort_name,
        year_began=1960, country=first_series.country,
        language=first_series.language, publisher=first_series.publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1960')
    expected = []
    for series in (first_series, second_series):
        issue = Issue.objects.create(
            number='1', series=series, sort_code=1,
            publication_date='1950', key_date='1950-01-00',
            on_sale_date='1950-01-00')
        for sequence_number in (0, 1):
            story = Story.objects.create(
                issue=issue, sequence_number=sequence_number,
                type=comic_story, title='Same Title')
            StoryCredit.objects.create(creator=official, story=story,
                                       credit_type=script)
            expected.append(story.id)
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    for sort in ('publisher', 'publication_date', 'on_sale_date'):
        for direction in ('', '-'):
            response, rows, queries = _list(
                client, '%s?sort=%s%s' % (url, direction, sort))
            assert [row.record.id for row in rows] == expected, \
                direction + sort


@pytest.mark.django_db
def test_publisher_sort_reads_the_name_without_a_join(client, creator):
    """
    The sort by publisher orders the sequences by the name of the
    publisher, ascending and descending, and the list query reads that
    name in a subquery, not in a join of the publishers. With the join
    and the credits in a subquery, MySQL joined every publisher before
    the series of the rows: on the whole catalog the list of a creator
    with tens of thousands of credits ran for over a minute.
    """
    official, other = _names(creator)
    script = _credit_type(SCRIPT, 'script')
    comic_story = StoryType.objects.get(name='comic story')
    later_name, earlier_name = _series(1), _series(2)
    later_name.publisher.name = 'Test Publisher Z'
    later_name.publisher.save()
    stories = []
    for series in (later_name, earlier_name):
        issue = Issue.objects.create(
            number='1', series=series, sort_code=1,
            publication_date='1950', key_date='1950-01-00')
        story = Story.objects.create(
            issue=issue, sequence_number=1, type=comic_story,
            title='Same Title')
        StoryCredit.objects.create(creator=official, story=story,
                                   credit_type=script)
        stories.append(story.id)
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    for sort, expected in (('publisher', stories[::-1]),
                           ('-publisher', stories)):
        response, rows, queries = _list(client, '%s?sort=%s' % (url, sort))
        assert [row.record.id for row in rows] == expected, sort
        query = str(response.context['table'].data.data.query)
        tables = query.split(' WHERE ')[0]
        assert 'gcd_publisher' not in tables, sort


@pytest.mark.django_db
def test_publisher_sort_reverses_series_and_issue(client, creator):
    """
    Under the sort by publisher, the sequences of one publisher come in
    the order of the sort name of their series, then of the sort code of
    their issue. The descending sort reverses both keys, as it reverses
    the name of the publisher.
    """
    official, other = _names(creator)
    script = _credit_type(SCRIPT, 'script')
    comic_story = StoryType.objects.get(name='comic story')
    series_a = _series(1)
    series_a.sort_name = 'Test Series A'
    series_a.save()
    series_b = Series.objects.create(
        name='Test Series B', sort_name='Test Series B', year_began=1950,
        country=series_a.country, language=series_a.language,
        publisher=series_a.publisher, is_comics_publication=True,
        has_gallery=False, publication_dates='1950')
    stories = []
    for series, sort_code in ((series_a, 1), (series_a, 2), (series_b, 1)):
        issue = Issue.objects.create(
            number='%d' % sort_code, series=series, sort_code=sort_code,
            publication_date='1950', key_date='1950-01-00')
        story = Story.objects.create(
            issue=issue, sequence_number=1, type=comic_story,
            title='Same Title')
        StoryCredit.objects.create(creator=official, story=story,
                                   credit_type=script)
        stories.append(story.id)
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    for sort, expected in (('publisher', stories),
                           ('-publisher', stories[::-1])):
        response, rows, queries = _list(client, '%s?sort=%s' % (url, sort))
        assert [row.record.id for row in rows] == expected, sort


@pytest.mark.django_db
def test_export_queries_do_not_grow_with_the_rows(client, creator,
                                                  django_user_model):
    """
    The CSV export of the Sequence List of a creator, which a logged-in
    user downloads, runs the same number of queries for three times the
    rows, each row with the sequence, its issue and its publisher.
    """
    client.force_login(django_user_model.objects.create_user(
        username='test_exporter', password='test-password'))
    url = reverse('creator_sequences',
                  kwargs={'creator_id': creator.id}) + '?_export=csv'
    _add_rows(creator, 1, 2)
    client.get(url)

    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    assert response.status_code == 200
    few = len(context.captured_queries)
    assert len(response.content.decode().splitlines()) == 1 + 4

    groups = _add_rows(creator, 3, 4)
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    assert response.status_code == 200
    more = len(context.captured_queries)
    lines = response.content.decode().splitlines()
    assert len(lines) == 1 + 12
    exported = '\n'.join(lines)
    for group in groups:
        assert group['feature_name'].name in exported
        assert group['series'].publisher.name in exported

    assert more == few


@pytest.mark.django_db
def test_filter_form_offers_the_values_of_the_rows(client, creator):
    """
    The filter form of the list offers the countries, the language and
    the publishers of the listed sequences. With a Story Type filter that
    keeps no sequence, the form offers no country, language or
    publisher.
    """
    groups = _add_rows(creator, 1, 2)
    unused = StoryType.objects.create(name='unused type', sort_code=9002)
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    response, rows, queries = _list(client, url)
    form = response.context['filter_form']
    for name in ('country', 'language', 'publisher'):
        assert name in form.fields
    series = [group['series'] for group in groups]
    assert set(form['country'].field.queryset) == {
        one.country for one in series}
    assert set(form['language'].field.queryset) == {
        one.language for one in series}
    assert set(form['publisher'].field.queryset) == {
        one.publisher for one in series}

    response, rows, queries = _list(client,
                                    '%s?story_type=%d' % (url, unused.id))
    assert rows == []
    form = response.context['filter_form']
    for name in ('country', 'language', 'publisher'):
        assert name not in form.fields


def test_each_sort_ends_with_the_story_id(rf):
    """
    Each sort of StoryTable, ascending and descending, ends with the id
    of the sequence, so no two rows tie and each sequence is on one page
    only. The maintainer's rule: "Orders are unique: order_by(..., 'id')"
    (#873 r4733182384).
    """
    columns = [column.name for column in StoryTable(Story.objects.none())
               .columns if column.orderable]
    assert {'story', 'issue', 'publisher', 'publication_date',
            'on_sale_date'} <= set(columns)
    for name in columns:
        for sort in (name, '-' + name):
            table = StoryTable(Story.objects.none())
            RequestConfig(rf.get('/', {'sort': sort}),
                          paginate=False).configure(table)
            order = table.data.data.query.order_by
            assert str(order[-1]).lstrip('-') == 'id', sort
