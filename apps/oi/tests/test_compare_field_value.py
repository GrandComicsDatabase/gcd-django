import io
import re

import pytest

from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import translation
from django.utils.html import strip_tags
from django.utils.translation import trans_real
from PIL import Image as PillowImage

from apps.gcd.models import BrandGroup, BrandUse, ImageType, \
                            IndiciaPublisher, Publisher, Series
from apps.oi import states
from apps.oi.models import (
    BrandGroupRevision, BrandRevision, BrandUseRevision, Changeset, CTYPES,
    ImageRevision, IndiciaPublisherRevision, IssueRevision,
    PublisherRevision, SeriesRevision)
from apps.oi.templatetags.compare import field_value


class _Marked(trans_real.DjangoTranslation):
    """A test translation: "[it] " before every text that is marked."""

    def gettext(self, message):
        """The message after "[it] "."""
        return '[it] ' + message


@pytest.fixture
def italian(monkeypatch):
    """Italian uses the test translation, until the end of the test."""
    monkeypatch.setitem(trans_real._translations, 'it', _Marked('it'))
    yield
    translation.deactivate()


@pytest.mark.parametrize('field', ['has_about_comics',
                                   'has_publisher_code_number'])
@pytest.mark.parametrize('value, expected', [(True, 'Yes'), (False, 'No')])
def test_series_flags_show_yes_no(field, value, expected):
    revision = SeriesRevision(**{field: value})
    assert field_value(revision, field) == expected


def _indicia_publisher_value(key_date, **years):
    publisher = IndiciaPublisher(id=1, name='Ink & Co', **years)
    revision = IssueRevision(key_date=key_date, indicia_publisher=publisher)
    return field_value(revision, 'indicia_publisher')


@pytest.mark.parametrize('key_date, years, expected', [
    ('1965-01-00', {'year_began': 1970, 'year_ended': 2000},
     'used in 1965, before its first year 1970'),
    ('2001-01-00', {'year_began': 1970, 'year_ended': 2000},
     'used in 2001, after its last year 2000'),
    ('2001.01.00', {'year_ended': 2000},
     'used in 2001, after its last year 2000'),
    # the side with a certain year is still compared
    ('2001-01-00', {'year_began': 1970, 'year_began_uncertain': True,
                    'year_ended': 2000},
     'used in 2001, after its last year 2000'),
    ('1965-01-00', {'year_began': 1970, 'year_ended': 2000,
                    'year_ended_uncertain': True},
     'used in 1965, before its first year 1970'),
])
def test_note_when_key_date_outside_indicia_publisher_years(
        key_date, years, expected):
    assert ('<br><br>Note: Indicia publisher "Ink &amp; Co" %s.' % expected
            in _indicia_publisher_value(key_date, **years))


@pytest.mark.parametrize('key_date, years', [
    # inside the years, first and last year included
    ('1970-01-00', {'year_began': 1970, 'year_ended': 2000}),
    ('2000-12-00', {'year_began': 1970, 'year_ended': 2000}),
    # no end year: still active
    ('2030-01-00', {'year_began': 1970, 'year_ended': None}),
    # no start year, or no years at all
    ('1950-01-00', {'year_began': None, 'year_ended': 2000}),
    ('1950-01-00', {'year_began': None, 'year_ended': None}),
    # uncertain years
    ('1965-01-00', {'year_began': 1970, 'year_began_uncertain': True}),
    ('2001-01-00', {'year_ended': 2000, 'year_ended_uncertain': True}),
    # no usable year in the key date
    ('', {'year_began': 1970, 'year_ended': 2000}),
    ('19??-01-00', {'year_began': 1970, 'year_ended': 2000}),
    ('199', {'year_began': 1970, 'year_ended': 2000}),
    ('0000-00-00', {'year_began': 1970, 'year_ended': 2000}),
])
def test_no_note_when_data_shows_no_problem(key_date, years):
    value = _indicia_publisher_value(key_date, **years)
    assert 'Ink &amp; Co</a>' in value
    assert 'Note' not in value


def test_no_note_without_indicia_publisher():
    revision = IssueRevision(key_date='1965-01-00')
    assert field_value(revision, 'indicia_publisher') == ''


def test_no_note_on_a_revision_without_key_date():
    publisher = IndiciaPublisher(id=1, name='Ink', year_began=1970)
    revision = IndiciaPublisherRevision(indicia_publisher=publisher)
    assert 'Note' not in field_value(revision, 'indicia_publisher')


@pytest.mark.django_db
def test_compare_page_notes_key_date_outside_years(
        client, any_indexer, any_added_issue, any_added_brand,
        second_brand_same_group):
    # the key date is 1947-01-00, any_added_brand is from 1988 to 1990
    publisher = any_added_issue.indicia_publisher
    publisher.year_began_uncertain = False
    publisher.save()
    second_brand_same_group.year_began = 1940
    second_brand_same_group.save()
    any_added_issue.brand_emblem.add(second_brand_same_group)
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['issue'])
    IssueRevision.clone(data_object=any_added_issue, changeset=changeset)
    client.force_login(any_indexer)

    response = client.get(reverse('compare', kwargs={'id': changeset.id}))

    assert response.status_code == 200
    content = response.content.decode()
    assert ('Note: Indicia publisher "%s" used in 1947, before its first '
            'year 1970.' % publisher.name) in content
    assert ('Note: Brand emblem "%s" used in 1947, before its first '
            'year 1988.' % any_added_brand.name) in content
    assert 'Note: Brand emblem "%s"' % second_brand_same_group.name \
        not in content


def _year_value(revision_class, field, years, publisher_years):
    publisher = Publisher(id=1, name='Sample Publisher', **publisher_years)
    link = 'publisher' if revision_class is BrandUseRevision else 'parent'
    revision = revision_class(**{link: publisher}, **years)
    return field_value(revision, field)


CHILD_REVISIONS = [IndiciaPublisherRevision, BrandGroupRevision,
                   BrandUseRevision]


@pytest.mark.parametrize('revision_class', CHILD_REVISIONS)
@pytest.mark.parametrize('field, years, expected', [
    ('year_began', {'year_began': 1965},
     '1965 (note: before the first year 1970 of the publisher)'),
    ('year_ended', {'year_ended': 2005},
     '2005 (note: after the last year 2000 of the publisher)'),
    # each year is compared with both years of the publisher
    ('year_began', {'year_began': 2005},
     '2005 (note: after the last year 2000 of the publisher)'),
    ('year_ended', {'year_ended': 1965},
     '1965 (note: before the first year 1970 of the publisher)'),
])
def test_note_when_year_outside_publisher_years(revision_class, field, years,
                                                expected):
    publisher_years = {'year_began': 1970, 'year_ended': 2000}
    assert _year_value(revision_class, field, years,
                       publisher_years) == expected


@pytest.mark.parametrize('revision_class', CHILD_REVISIONS)
@pytest.mark.parametrize('field, years, publisher_years', [
    # inside the years, first and last year included
    ('year_began', {'year_began': 1970}, {'year_began': 1970}),
    ('year_ended', {'year_ended': 2000}, {'year_ended': 2000}),
    # a blank year on either side
    ('year_began', {'year_began': None}, {'year_began': 1970}),
    ('year_ended', {'year_ended': 2005}, {'year_ended': None}),
    # an uncertain year on either side
    ('year_began', {'year_began': 1965, 'year_began_uncertain': True},
     {'year_began': 1970}),
    ('year_ended', {'year_ended': 2005},
     {'year_ended': 2000, 'year_ended_uncertain': True}),
    # the other year of the publisher: equal, or uncertain
    ('year_began', {'year_began': 2000}, {'year_ended': 2000}),
    ('year_ended', {'year_ended': 1970}, {'year_began': 1970}),
    ('year_began', {'year_began': 2005},
     {'year_ended': 2000, 'year_ended_uncertain': True}),
    ('year_ended', {'year_ended': 1965},
     {'year_began': 1970, 'year_began_uncertain': True}),
])
def test_no_note_when_years_show_no_problem(revision_class, field, years,
                                            publisher_years):
    assert _year_value(revision_class, field, years,
                       publisher_years) == years[field]


@pytest.mark.parametrize('revision_class',
                         CHILD_REVISIONS + [PublisherRevision])
def test_no_note_without_publisher(revision_class):
    revision = revision_class(year_began=1965)
    assert field_value(revision, 'year_began') == 1965


@pytest.mark.django_db
def test_compare_page_notes_years_outside_publisher_years(
        client, any_indexer, any_added_indicia_publisher):
    # the indicia publisher runs from 1970 (uncertain) to 2000
    publisher = any_added_indicia_publisher.parent
    publisher.year_began = 1975
    publisher.year_began_uncertain = False
    publisher.year_ended = 1995
    publisher.save()
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN,
      change_type=CTYPES['indicia_publisher'])
    revision = IndiciaPublisherRevision.clone(
      data_object=any_added_indicia_publisher, changeset=changeset)
    revision.year_began_uncertain = False
    revision.save()
    client.force_login(any_indexer)

    response = client.get(reverse('compare', kwargs={'id': changeset.id}))

    assert response.status_code == 200
    content = response.content.decode()
    # each column uses the years of its own revision
    assert content.count(
      '2000 (note: after the last year 1995 of the publisher)') == 2
    assert content.count(
      '1970 (note: before the first year 1975 of the publisher)') == 1


@pytest.mark.django_db
def test_compare_page_notes_brand_use_years_outside_publisher_years(
        client, any_indexer, any_added_brand_use):
    '''The compare page of a brand use change shows the note.'''
    # the brand use runs from 1970 to 1975, both uncertain
    publisher = any_added_brand_use.publisher
    publisher.year_began = 1972
    publisher.year_began_uncertain = False
    publisher.save()
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['brand_use'])
    revision = BrandUseRevision.clone(data_object=any_added_brand_use,
                                      changeset=changeset)
    revision.year_began_uncertain = False
    revision.save()
    client.force_login(any_indexer)

    response = client.get(reverse('compare', kwargs={'id': changeset.id}))

    assert response.status_code == 200
    assert response.content.decode().count(
      '1970 (note: before the first year 1972 of the publisher)') == 1


@pytest.fixture
def publisher_with_children(any_added_indicia_publisher,
                            any_added_brand_group1, any_added_brand_use,
                            second_brand_same_group):
    '''
    A publisher with an indicia publisher from 1975 to 2000, a brand group
    from 1984 to 1999 (uncertain), and brand uses from 1970 to 1975 and
    from 1978 to 1985.
    '''
    publisher = any_added_brand_use.publisher
    # adding a brand group, or a brand to a group, also adds a brand use
    # with its years: keep only the uses below
    BrandUse.objects.filter(publisher=publisher).exclude(
      id=any_added_brand_use.id).delete()
    IndiciaPublisher.objects.filter(parent=publisher).update(
      year_began=1975, year_began_uncertain=False)
    BrandUse.objects.filter(publisher=publisher).update(
      year_began_uncertain=False, year_ended_uncertain=False)
    BrandUse.objects.create(publisher=publisher,
                            emblem=second_brand_same_group,
                            year_began=1978, year_ended=1985)
    return publisher


def _count_note(year, side, count):
    '''The value of a publisher year with its note.'''
    return ('%d (note: indicia publishers, brand groups, brand uses and '
            'comics series with a year %s %d: %d)' % (year, side, year,
                                                      count))


def _publisher_value(publisher, field, **years):
    '''The compare value of a field of a publisher revision with years.'''
    revision = PublisherRevision(publisher=publisher, **years)
    return field_value(revision, field)


@pytest.mark.django_db
@pytest.mark.parametrize('field, years, expected', [
    # 1 indicia publisher and 2 brand uses
    ('year_began', {'year_began': 1980},
     _count_note(1980, 'before', 3)),
    # 1 indicia publisher: the last year 1999 of the brand group is
    # uncertain
    ('year_ended', {'year_ended': 1990},
     _count_note(1990, 'after', 1)),
    # 1 indicia publisher, 1 brand group and 2 brand uses
    ('year_began', {'year_began': 1990},
     _count_note(1990, 'before', 4)),
    # 1 indicia publisher, 1 brand group and 1 brand use
    ('year_ended', {'year_ended': 1980},
     _count_note(1980, 'after', 3)),
])
def test_note_when_years_of_children_outside_publisher_years(
        publisher_with_children, field, years, expected):
    '''The note counts the records with a certain year outside.'''
    assert _publisher_value(publisher_with_children, field,
                            **years) == expected


@pytest.mark.django_db
@pytest.mark.parametrize('field, years', [
    # the first and the last year count as inside
    ('year_began', {'year_began': 1970}),
    ('year_ended', {'year_ended': 2000}),
    # a blank or uncertain year of the publisher
    ('year_began', {'year_began': None}),
    ('year_began', {'year_began': 1990, 'year_began_uncertain': True}),
    ('year_ended', {'year_ended': 1980, 'year_ended_uncertain': True}),
])
def test_no_note_when_years_of_children_show_no_problem(
        publisher_with_children, field, years):
    '''No note on a year at the edge, blank or uncertain.'''
    assert _publisher_value(publisher_with_children, field,
                            **years) == years[field]


@pytest.mark.django_db
def test_note_leaves_out_deleted_children(publisher_with_children):
    '''Deleted indicia publishers and brand groups are not counted.'''
    IndiciaPublisher.objects.filter(parent=publisher_with_children).update(
      deleted=True)
    BrandGroup.objects.filter(parent=publisher_with_children).update(
      deleted=True)
    assert _publisher_value(publisher_with_children, 'year_ended',
                            year_ended=1980) == \
        _count_note(1980, 'after', 1)


@pytest.mark.django_db
def test_compare_page_notes_children_years_outside_publisher_years(
        client, any_indexer, publisher_with_children):
    '''The compare page of a publisher change shows the note.'''
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['publisher'])
    revision = PublisherRevision.clone(data_object=publisher_with_children,
                                       changeset=changeset)
    revision.year_began = 1980
    revision.year_began_uncertain = False
    revision.save()
    client.force_login(any_indexer)

    response = client.get(reverse('compare', kwargs={'id': changeset.id}))

    assert response.status_code == 200
    assert _count_note(1980, 'before', 3) in response.content.decode()


def _add_series(publisher, language, **values):
    '''A comics series of the publisher, in its country.'''
    return Series.objects.create(
      publisher=publisher, country=publisher.country, language=language,
      **{'name': 'Sample Series', 'is_comics_publication': True, **values})


@pytest.mark.django_db
@pytest.mark.parametrize('field, year, expected', [
    # 1 indicia publisher and 2 brand uses, and the series from 1972 and
    # from 1979
    ('year_began', 1980, _count_note(1980, 'before', 5)),
    # 1 indicia publisher and the series to 1995
    ('year_ended', 1990, _count_note(1990, 'after', 2)),
])
def test_note_counts_the_series_of_the_publisher(
        publisher_with_children, any_language, field, year, expected):
    '''The series of the publisher count like its other records; a
    deleted series, a series with an uncertain year or the year 0 and a
    non-comics series do not.'''
    publisher = publisher_with_children
    _add_series(publisher, any_language, year_began=1972, year_ended=1978)
    _add_series(publisher, any_language, year_began=1979, year_ended=1995)
    _add_series(publisher, any_language, year_began=1980, year_ended=1990)
    outside = {'year_began': 1960, 'year_ended': 1999}
    _add_series(publisher, any_language, deleted=True, **outside)
    _add_series(publisher, any_language, year_began_uncertain=True,
                year_ended_uncertain=True, **outside)
    _add_series(publisher, any_language, is_comics_publication=False,
                **outside)
    # the year 0 is a missing year
    _add_series(publisher, any_language, year_began=0, year_ended=0)
    assert _publisher_value(publisher, field, **{field: year}) == expected


@pytest.mark.django_db
def test_children_note_queries_do_not_grow_with_the_records(
        publisher_with_children, any_language, django_assert_num_queries):
    '''Four count queries, one for each kind of record.'''
    for number in range(5):
        _add_series(publisher_with_children, any_language, year_began=1972)
    with django_assert_num_queries(4):
        _publisher_value(publisher_with_children, 'year_began',
                         year_began=1980)


@pytest.fixture
def emblem_revision(any_added_brand_group1, any_indexer):
    '''An open change that adds a brand emblem from 1965 to 2005 to a
    group of a publisher from 1970 to 2000.'''
    Publisher.objects.filter(id=any_added_brand_group1.parent_id).update(
      year_began=1970, year_began_uncertain=False, year_ended=2000,
      year_ended_uncertain=False)
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['brand'])
    revision = BrandRevision.objects.create(
      changeset=changeset, name='Sample Emblem', year_began=1965,
      year_ended=2005)
    revision.group.add(any_added_brand_group1)
    return revision


@pytest.mark.django_db
def test_compare_page_notes_years_of_added_emblem(
        client, any_indexer, emblem_revision):
    '''The approval of an added emblem gives its years to a brand use at
    the publisher of its group, so its compare page notes them.'''
    client.force_login(any_indexer)

    content = client.get(reverse('compare', kwargs={
      'id': emblem_revision.changeset_id})).content.decode()

    assert '1965 (note: before the first year 1970 of the publisher)' \
        in content
    assert '2005 (note: after the last year 2000 of the publisher)' \
        in content
    emblem_revision.commit_to_display()
    use = BrandUse.objects.get(emblem=emblem_revision.brand)
    assert (use.year_began, use.year_ended) == (1965, 2005)


@pytest.mark.django_db
def test_added_emblem_note_reads_each_publisher_of_its_groups(
        emblem_revision, any_country):
    '''A year inside the years of one publisher and outside those of
    another gets the note of the other.'''
    emblem_revision.year_began = 1975
    assert field_value(emblem_revision, 'year_began') == 1975
    other = Publisher.objects.create(
      name='Other Test Publisher', country=any_country, year_began=1980)
    emblem_revision.group.add(BrandGroup.objects.create(
      name='Other Test Group', parent=other))
    assert field_value(emblem_revision, 'year_began') == \
        '1975 (note: before the first year 1980 of the publisher ' \
        'Other Test Publisher)'


@pytest.mark.django_db
def test_added_emblem_note_reads_a_publisher_of_two_groups_once(
        emblem_revision):
    '''Two brand groups of one publisher give its note once, without its
    name.'''
    publisher = emblem_revision.group.get().parent
    emblem_revision.group.add(BrandGroup.objects.create(
      name='Second Test Group', parent=publisher))

    assert field_value(emblem_revision, 'year_began') == \
        '1965 (note: before the first year 1970 of the publisher)'


@pytest.mark.django_db
def test_added_emblem_note_names_each_publisher_outside(
        client, emblem_revision, any_country):
    '''With groups of several publishers the note names every publisher
    whose years leave the year out, and no other.'''
    first = emblem_revision.group.get().parent
    for name, year_began in (('Second & Sons', 1980), ('Third Test', 1950)):
        publisher = Publisher.objects.create(
          name=name, country=any_country, year_began=year_began)
        emblem_revision.group.add(BrandGroup.objects.create(
          name='Group of ' + name, parent=publisher))

    year_began, year_ended = _year_cells(client, emblem_revision)

    assert year_began == [
      '1965 (note: before the first year 1970 of the publisher %s) '
      '(note: before the first year 1980 of the publisher Second &amp; Sons)'
      % first]
    assert year_ended == [
      '2005 (note: after the last year 2000 of the publisher %s)' % first]


@pytest.mark.django_db
def test_no_note_on_the_change_of_an_emblem(emblem_revision, any_indexer):
    '''A change of an emblem that exists does not change its brand uses,
    and its years can come from its use at other publishers.'''
    emblem_revision.commit_to_display()
    emblem_revision.changeset.state = states.APPROVED
    emblem_revision.changeset.save()
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['brand'])
    revision = BrandRevision.clone(data_object=emblem_revision.brand,
                                   changeset=changeset)
    assert field_value(revision, 'year_began') == 1965


def _add_emblem_image(revision):
    '''An uploaded image in the change of the emblem: the change then
    shows on the page of the image.'''
    data = io.BytesIO()
    PillowImage.new('RGB', (60, 20), 'white').save(data, 'JPEG')
    ImageRevision.objects.create(
      changeset=revision.changeset, object_id=revision.id,
      content_type=ContentType.objects.get_for_model(revision),
      type=ImageType.objects.get(name='BrandScan'),
      image_file=ContentFile(data.getvalue(), name='emblem.jpg'))


def _year_cells(client, revision):
    '''The cells of the rows Year Began and Year Ended of the compare
    page, without the name of the field: the Previous column is there on
    the change of a record that exists.'''
    client.force_login(revision.changeset.indexer)
    content = client.get(reverse('compare', kwargs={
      'id': revision.changeset_id})).content.decode()
    rows = [[' '.join(strip_tags(cell).split())
             for cell in re.findall('<td.*?</td>', row, re.DOTALL)]
            for row in re.findall('<tr.*?</tr>', content, re.DOTALL)]
    cells = {row[0]: row[1:] for row in rows if row}
    return cells['Year Began'], cells['Year Ended']


@pytest.mark.django_db
@pytest.mark.parametrize('with_image', [False, True])
def test_both_columns_of_the_change_of_an_added_emblem(
        client, emblem_revision, any_indexer, with_image, settings,
        tmp_path):
    '''The added emblem has the note while it waits for approval. The
    approval ends it, so the first change of the emblem has the note in
    neither column, Previous or Change.'''
    settings.MEDIA_ROOT = str(tmp_path)
    if with_image:
        _add_emblem_image(emblem_revision)
    assert _year_cells(client, emblem_revision) == (
      ['1965 (note: before the first year 1970 of the publisher)'],
      ['2005 (note: after the last year 2000 of the publisher)'])
    emblem_revision.commit_to_display()
    emblem_revision.changeset.state = states.APPROVED
    emblem_revision.changeset.save()
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['brand'])
    revision = BrandRevision.clone(data_object=emblem_revision.brand,
                                   changeset=changeset)
    if with_image:
        _add_emblem_image(revision)
    assert _year_cells(client, revision) == (['1965', '1965'],
                                             ['2005', '2005'])


@pytest.mark.django_db
def test_added_brand_group_notes_the_years_of_its_emblem(
        client, any_added_publisher, any_indexer):
    '''The approval of an added brand group also creates an emblem and
    its use with the years of the group: the group has the note.'''
    Publisher.objects.filter(id=any_added_publisher.id).update(
      year_began=1970, year_began_uncertain=False, year_ended=2000,
      year_ended_uncertain=False)
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN,
      change_type=CTYPES['brand_group'])
    revision = BrandGroupRevision.objects.create(
      changeset=changeset, name='Sample Group', year_began=1965,
      year_ended=2005, parent=any_added_publisher)
    assert _year_cells(client, revision) == (
      ['1965 (note: before the first year 1970 of the publisher)'],
      ['2005 (note: after the last year 2000 of the publisher)'])
    revision.commit_to_display()
    use = BrandUse.objects.get(publisher=any_added_publisher)
    assert (use.year_began, use.year_ended) == (1965, 2005)


def _series_year_value(field, years, publisher_years):
    '''The compare value of a year of a series revision under a publisher.'''
    publisher = Publisher(id=1, name='Sample Publisher', **publisher_years)
    revision = SeriesRevision(**{'publisher': publisher,
                                 'is_comics_publication': True, **years})
    return field_value(revision, field)


@pytest.mark.parametrize('field, years, expected', [
    ('year_began', {'year_began': 1965},
     '1965 (note: before the first year 1970 of the publisher)'),
    ('year_ended', {'year_ended': 2005},
     '2005 (note: after the last year 2000 of the publisher)'),
    # each year is compared with both years of the publisher
    ('year_began', {'year_began': 2005},
     '2005 (note: after the last year 2000 of the publisher)'),
    ('year_ended', {'year_ended': 1965},
     '1965 (note: before the first year 1970 of the publisher)'),
])
def test_note_when_series_year_outside_publisher_years(field, years,
                                                       expected):
    '''A series year outside the years of its publisher gets the note.'''
    publisher_years = {'year_began': 1970, 'year_ended': 2000}
    assert _series_year_value(field, years, publisher_years) == expected


@pytest.mark.parametrize('field, years, publisher_years', [
    # inside the years, first and last year included
    ('year_began', {'year_began': 1970},
     {'year_began': 1970, 'year_ended': 2000}),
    ('year_ended', {'year_ended': 2000},
     {'year_began': 1970, 'year_ended': 2000}),
    # a blank Year Ended of the series: an open end
    ('year_ended', {'year_ended': None},
     {'year_began': 1970, 'year_ended': 2000}),
    # an uncertain year of the series
    ('year_began', {'year_began': 1965, 'year_began_uncertain': True},
     {'year_began': 1970, 'year_ended': 2000}),
    ('year_ended', {'year_ended': 2005, 'year_ended_uncertain': True},
     {'year_began': 1970, 'year_ended': 2000}),
    # the publisher year of that side is blank or uncertain
    ('year_began', {'year_began': 1965}, {'year_ended': 2000}),
    ('year_ended', {'year_ended': 2005}, {'year_began': 1970}),
    ('year_began', {'year_began': 1965},
     {'year_began': 1970, 'year_began_uncertain': True,
      'year_ended': 2000}),
    ('year_ended', {'year_ended': 2005},
     {'year_began': 1970, 'year_ended': 2000,
      'year_ended_uncertain': True}),
    # the publisher years are those of its comics
    ('year_began', {'year_began': 1965, 'is_comics_publication': False},
     {'year_began': 1970, 'year_ended': 2000}),
])
def test_no_note_when_series_years_show_no_problem(field, years,
                                                   publisher_years):
    '''No note for a series year inside, blank or uncertain, nor for a
    non-comics series.'''
    assert _series_year_value(field, years,
                              publisher_years) == years[field]


@pytest.mark.django_db
def test_compare_page_notes_series_years_outside_publisher_years(
        client, any_indexer, any_added_series):
    '''The compare page of a series change shows the note.'''
    # the series runs from 1990, the publisher from 1970 to 2000
    publisher = any_added_series.publisher
    publisher.year_began = 1970
    publisher.year_began_uncertain = False
    publisher.year_ended = 2000
    publisher.save()
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['series'])
    revision = SeriesRevision.clone(data_object=any_added_series,
                                    changeset=changeset)
    revision.year_began = 1965
    revision.save()
    client.force_login(any_indexer)

    response = client.get(reverse('compare', kwargs={'id': changeset.id}))

    assert response.status_code == 200
    assert response.content.decode().count(
      '1965 (note: before the first year 1970 of the publisher)') == 1


def test_note_of_a_series_year_is_marked_for_translation(italian):
    '''On a page in Italian the note on each year is translated.'''
    publisher_years = {'year_began': 1970, 'year_ended': 2000}
    with translation.override('it'):
        assert _series_year_value('year_began', {'year_began': 1965},
                                  publisher_years) == \
            '1965 [it] (note: before the first year 1970 of the ' \
            'publisher)'
        assert _series_year_value('year_ended', {'year_ended': 2005},
                                  publisher_years) == \
            '2005 [it] (note: after the last year 2000 of the ' \
            'publisher)'


@pytest.mark.django_db
def test_note_that_names_publishers_is_marked_for_translation(
        emblem_revision, any_country, italian):
    '''Each note is one translated phrase, the name of the publisher
    included.'''
    other = Publisher.objects.create(
      name='Other Test', country=any_country, year_began=1950,
      year_ended=1990)
    first = emblem_revision.group.get().parent
    emblem_revision.group.add(BrandGroup.objects.create(
      name='Other Test Group', parent=other))
    with translation.override('it'):
        assert field_value(emblem_revision, 'year_began') == \
            '1965 [it] (note: before the first year 1970 of the ' \
            'publisher %s)' % first
        assert field_value(emblem_revision, 'year_ended') == \
            '2005 [it] (note: after the last year 2000 of the ' \
            'publisher %s) [it] (note: after the last year 1990 of the ' \
            'publisher Other Test)' % first


@pytest.mark.django_db
def test_note_on_the_children_is_marked_for_translation(
        publisher_with_children, italian):
    '''The note with the count is one translated phrase for each side.'''
    with translation.override('it'):
        assert _publisher_value(publisher_with_children, 'year_began',
                                year_began=1980) == \
            '1980 [it] (note: indicia publishers, brand groups, ' \
            'brand uses and comics series with a year before 1980: 3)'
        assert _publisher_value(publisher_with_children, 'year_ended',
                                year_ended=1990) == \
            '1990 [it] (note: indicia publishers, brand groups, ' \
            'brand uses and comics series with a year after 1990: 1)'
