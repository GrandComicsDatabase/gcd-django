# -*- coding: utf-8 -*-
"""
The genre of a sequence in the Name-Value Dump, one of the three files of
the Data Dumps page (/download/). The dump gives the sequence's own genre
and the genre of each feature linked to the sequence, each genre once. A
sequence links a feature through one of its names (Story.feature_name),
the same link that the column "feature" of the dump shows. The sequences
are dumped a chunk at a time with their related records fetched for the
whole chunk, so the number of queries does not grow with the sequences.
"""

import io
import logging

import pytest
from django.db import connection
from django.db.models import Max
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Brand, BrandGroup, Cover, Feature,
                             FeatureNameDetail, FeatureType, Issue,
                             Publisher, Series, Story, StoryType)
from apps.stddata.models import Country, Language
from scripts import name_value

pytestmark = pytest.mark.django_db


@pytest.fixture
def issue():
    """An issue of a series, for the sequences of the tests."""
    country, _ = Country.objects.get_or_create(
        code='xd', defaults={'name': 'Dump Test Country'})
    language, _ = Language.objects.get_or_create(
        code='xdv', defaults={'name': 'Dump Test Language'})
    publisher = Publisher.objects.create(
        name='Dump Test Publisher', country=country, year_began=2001)
    series = Series.objects.create(
        name='Dump Test Series', sort_name='Dump Test Series',
        year_began=2001, publisher=publisher, country=country,
        language=language)
    return Issue.objects.create(series=series, number='1', sort_code=1)


def make_feature(issue, name, genre):
    """A feature of the given genre and its official name."""
    feature_type = FeatureType.objects.get_or_create(
        id=1, defaults={'name': 'Character'})[0]
    feature = Feature.objects.create(
        name=name, sort_name=name, genre=genre,
        language=issue.series.language, feature_type=feature_type,
        year_first_published=2001, description='', notes='')
    FeatureNameDetail.objects.create(feature=feature, name=name,
                                     sort_name=name, is_official_name=True)
    return feature


def make_story(issue, sequence_number, genre, *names):
    """A comic story of the issue with its own genre, linked to the
    given feature names."""
    story = Story.objects.create(
        issue=issue, sequence_number=sequence_number, genre=genre,
        type=StoryType.objects.get(name='comic story'))
    story.feature_name.add(*names)
    return story


def dumped_genre(story):
    """The genre that the dump gives for the sequence, read as main reads
    the sequence: with the related records of STORY_PREFETCH."""
    story = Story.objects.prefetch_related(*name_value.STORY_PREFETCH) \
                         .get(id=story.id)
    return name_value.STORY_FIELDS['genre'](story)


def test_genre_only_on_the_linked_feature(issue):
    """A sequence with no genre of its own gets the genre of its
    feature."""
    feature = make_feature(issue, 'Dump Riders', 'martial arts')
    story = make_story(issue, 1, '', *feature.feature_names.all())

    assert dumped_genre(story) == 'martial arts'


def test_own_genre_and_feature_genre_each_once(issue):
    """The own genre comes first, then each genre of the feature that the
    sequence does not have already."""
    feature = make_feature(issue, 'Dump West', 'western; humor')
    story = make_story(issue, 1, 'Humor', *feature.feature_names.all())

    assert dumped_genre(story) == 'humor; western'


def test_genres_of_two_features(issue):
    """Two linked features give their genres, a genre they share once."""
    first = make_feature(issue, 'Dump Laughs', 'humor')
    second = make_feature(issue, 'Dump West', 'western; humor')
    story = make_story(issue, 1, '', *first.feature_names.all(),
                       *second.feature_names.all())

    assert sorted(dumped_genre(story).split('; ')) == ['humor', 'western']


def test_two_names_of_one_feature_give_its_genre_once(issue):
    """A sequence linked to two names of one feature gets its genre
    once."""
    feature = make_feature(issue, 'Dump West', 'western; humor')
    other = FeatureNameDetail.objects.create(
        feature=feature, name='Dump Ouest', sort_name='Dump Ouest')
    story = make_story(issue, 1, '', feature.feature_names.get(
        name='Dump West'), other)

    assert dumped_genre(story) == 'western; humor'


def dump_sequences(issue, monkeypatch):
    """The lines that main writes for the sequences of the issue, and the
    number of queries it took. One chunk holds them all, whatever their
    ids, so that the count does not depend on the ids of the database."""
    monkeypatch.setattr(name_value, 'DELTA', 10 ** 9)
    stories = Story.objects.filter(issue=issue,
                                   type__name__in=name_value.STORY_TYPES,
                                   deleted=False) \
                           .order_by('issue_id', 'sequence_number') \
                           .select_related('type')
    top = stories.aggregate(Max('id'))['id__max']
    dumpfile = io.BytesIO()
    with CaptureQueriesContext(connection) as queries:
        name_value._dump_table(dumpfile, stories, top,
                               name_value.STORY_FIELDS,
                               lambda s: s.issue_id,
                               *name_value.STORY_PREFETCH)
    return dumpfile.getvalue().decode('utf-8').splitlines(), len(queries)


@pytest.mark.parametrize('count', [2, 10])
def test_dumped_sequences_give_the_genre_of_their_feature(
        issue, monkeypatch, count):
    """Each dumped sequence has a line for its feature and one for the
    genre of that feature."""
    feature = make_feature(issue, 'Dump Riders', 'martial arts')
    for number in range(count):
        make_story(issue, number, '', *feature.feature_names.all())

    lines, _ = dump_sequences(issue, monkeypatch)

    for number in range(count):
        row = '"%d"\t"%d"\t' % (issue.id, number)
        assert row + '"feature"\t"Dump Riders"' in lines
        assert row + '"genre"\t"martial arts"' in lines


def test_dump_queries_do_not_grow_with_the_sequences(issue, monkeypatch):
    """Ten sequences, each with two features, take as many queries as two
    sequences."""
    first = make_feature(issue, 'Dump Riders', 'martial arts')
    second = make_feature(issue, 'Dump West', 'western')
    names = (*first.feature_names.all(), *second.feature_names.all())
    for number in range(2):
        make_story(issue, number, '', *names)
    _, two = dump_sequences(issue, monkeypatch)
    for number in range(2, 10):
        make_story(issue, number, '', *names)
    _, ten = dump_sequences(issue, monkeypatch)

    assert ten == two


# The tests below run main of the script as the dump job runs it. main
# sends BEGIN itself, which on MySQL commits the transaction of a test, so
# these tests run with transaction=True and make every row they need, the
# story type too: the flush at their end empties the rows that the
# migrations load.

@pytest.fixture
def run_main(issue, tmp_path, monkeypatch):
    """main of the script as the dump job runs it, with all ids in one
    chunk; it gives the lines of each of its three files. The issue gets
    one sequence and another issue of its series one cover: main stops
    with an error on a table with no rows, which no table of the site is.
    The logging that main sets up is undone after the test."""
    monkeypatch.setattr(name_value, 'DELTA', 10 ** 9)
    StoryType.objects.get_or_create(name='comic story',
                                    defaults={'sort_code': 19})
    make_story(issue, 1, '')
    Cover.objects.create(issue=make_issue(issue, 'Dump Cover Issue'))
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level

    def run():
        name = str(tmp_path / 'gcd')
        name_value.main(name)
        files = {}
        for part in ('issues', 'sequences', 'covers'):
            with open('%s_%s.tsv' % (name, part), 'rb') as dumped:
                files[part] = dumped.read().decode('utf-8').splitlines()
        return files

    yield run
    for handler in root.handlers[:]:
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


def make_issue(issue, number, **fields):
    """Another issue of the series of the issue, after the last one: a
    series has one issue for each sort code, variants and deleted issues
    included."""
    last = Issue.objects.filter(series=issue.series) \
                        .aggregate(Max('sort_code'))
    return Issue.objects.create(series=issue.series, number=str(number),
                                sort_code=last['sort_code__max'] + 1,
                                **fields)


def brand_emblems(issue):
    """Two brand emblems of the publisher of the issue: "Dump Helix" in
    the groups "Dump Zeta Group" and "Dump Alpha Group", "Dump Beta" in
    "Dump Zeta Group" only. Helix is made before Beta and Zeta before
    Alpha, so an order by id gives other lines than the order by name."""
    publisher = issue.series.publisher
    zeta = BrandGroup.objects.create(name='Dump Zeta Group',
                                     parent=publisher, year_began=2001)
    alpha = BrandGroup.objects.create(name='Dump Alpha Group',
                                      parent=publisher, year_began=2001)
    helix = Brand.objects.create(name='Dump Helix', year_began=2001)
    helix.group.add(zeta, alpha)
    beta = Brand.objects.create(name='Dump Beta', year_began=2001)
    beta.group.add(zeta)
    return helix, beta


def brand_lines(lines, issue):
    """The lines of the issues file with the brand fields of the issue."""
    return [line for line in lines
            if line.startswith('"%d"\t"brand ' % issue.id)]


@pytest.mark.django_db(transaction=True)
def test_issues_file_gives_the_brand_emblems_and_their_groups(
        issue, run_main):
    """The field "brand name" gives the names of the brand emblems of an
    issue in name order, separated by "; " as on the issue page; "brand
    group names" gives their groups, those of the first emblem first,
    each group once, separated by ", ". An issue with no emblem has no
    brand line."""
    helix, beta = brand_emblems(issue)
    one = make_issue(issue, 2)
    one.brand_emblem.add(helix)
    two = make_issue(issue, 3)
    two.brand_emblem.add(helix, beta)

    lines = run_main()['issues']

    assert brand_lines(lines, issue) == []
    assert brand_lines(lines, one) == [
        '"%d"\t"brand name"\t"Dump Helix"' % one.id,
        '"%d"\t"brand group names"\t"Dump Alpha Group, Dump Zeta Group"'
        % one.id]
    assert brand_lines(lines, two) == [
        '"%d"\t"brand name"\t"Dump Beta; Dump Helix"' % two.id,
        '"%d"\t"brand group names"\t"Dump Zeta Group, Dump Alpha Group"'
        % two.id]


@pytest.mark.django_db(transaction=True)
def test_issues_file_queries_do_not_grow_with_the_issues(issue, run_main):
    """main takes as many queries for an issue and four variants of it,
    each with two brand emblems and their groups, as for the issue and one
    variant; each variant has the line of the issue it is a variant of."""
    helix, beta = brand_emblems(issue)
    issue.brand_emblem.add(beta)
    variants = []

    def add_variant():
        variant = make_issue(issue, 1, variant_of=issue,
                             variant_name='Dump Variant %d' % len(variants))
        variant.brand_emblem.add(helix, beta)
        variants.append(variant)

    add_variant()
    with CaptureQueriesContext(connection) as queries:
        run_main()
    one = len(queries)
    for _ in range(3):
        add_variant()
    with CaptureQueriesContext(connection) as queries:
        lines = run_main()['issues']

    assert len(queries) == one
    for variant in variants:
        assert '"%d"\t"variant_of"\t"%d"' % (variant.id, issue.id) in lines
