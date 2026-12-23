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

import datetime
import io
import logging

import pytest
from django.conf import settings
from django.db import connection
from django.db.models import Max
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import (Brand, BrandGroup, Cover, Feature,
                             FeatureNameDetail, FeatureType, Issue,
                             Publisher, Series, Story, StoryType)
from apps.gcd.models.issue import INDEXED, VCS_Codes
from apps.stddata.models import Country, Language
from scripts import name_value

pytestmark = pytest.mark.django_db


@pytest.fixture
def issue():
    """An issue of a comics series, for the sequences of the tests. Its
    covers show on the issue page whatever the issue's indexing status
    (Issue.can_have_cover)."""
    country, _ = Country.objects.get_or_create(
        code='xd', defaults={'name': 'Dump Test Country'})
    language, _ = Language.objects.get_or_create(
        code='xdv', defaults={'name': 'Dump Test Language'})
    publisher = Publisher.objects.create(
        name='Dump Test Publisher', country=country, year_began=2001)
    series = Series.objects.create(
        name='Dump Test Series', sort_name='Dump Test Series',
        year_began=2001, publisher=publisher, country=country,
        language=language, is_comics_publication=True)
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


def test_feature_genre_inside_a_longer_genre_is_given(issue):
    """A feature genre is compared with each whole genre already given,
    not with a part of one: "animal" is a genre of its own beside
    "anthropomorphic-funny animals" (wiki page Official_Genres_List), as
    on Funny Pages #3 (1937), sequence 8, feature Dinky Pup."""
    feature = make_feature(issue, 'Dump Pup', 'animal')
    story = make_story(issue, 1, 'anthropomorphic-funny animals',
                       *feature.feature_names.all())

    assert dumped_genre(story) == 'anthropomorphic-funny animals; animal'


def test_feature_genre_inside_the_genre_of_an_earlier_feature(issue):
    """The genres of an earlier feature count as whole genres too: a
    feature with "animal" after one with "anthropomorphic-funny animals"
    gives "animal", as on Popular Comics #35, sequence 0."""
    first = make_feature(issue, 'Dump A Jeff',
                         'humor; anthropomorphic-funny animals')
    second = make_feature(issue, 'Dump B Tippie', 'animal')
    story = make_story(issue, 1, 'humor', *first.feature_names.all(),
                       *second.feature_names.all())

    assert dumped_genre(story) == \
        'humor; anthropomorphic-funny animals; animal'


def test_feature_with_no_genre_adds_nothing(issue):
    """A feature with no genre adds no empty genre and no separator."""
    feature = make_feature(issue, 'Dump Blank', '')
    story = make_story(issue, 1, 'humor', *feature.feature_names.all())

    assert dumped_genre(story) == 'humor'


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


# The covers file of the dump (<name>_covers.tsv): for each issue the
# image URL, the upload date and the wraparound flag of the cover that the
# issue page shows first.

UPLOADED = datetime.datetime(2020, 1, 2, 3, 4, 5,
                             tzinfo=datetime.timezone.utc)


def image_url(cover):
    """The address that the covers file gives for the cover."""
    return '%s%s%d/w400/%d.jpg' % (settings.IMAGE_SERVER_URL,
                                   settings.COVERS_DIR, cover.id // 1000,
                                   cover.id)


def cover_lines(lines, issue):
    """The lines of the covers file for the issue."""
    return [line for line in lines if line.startswith('"%d"\t' % issue.id)]


def later_issue_with_cover(issue):
    """An issue with a cover, made after the other issues of the test, so
    that it has a higher id in the same range of ids. A range stops at
    the first issue whose cover is missing (the IndexError handler of
    _dump_table), so the line of this issue shows that main did not
    pick the issues of the test with no line."""
    later = make_issue(issue, 99)
    return later, Cover.objects.create(issue=later, last_upload=UPLOADED)


def assert_later_issue_dumped(lines, later):
    """The covers file gives the image URL of the later issue."""
    issue, cover = later
    assert '"%d"\t"image_url"\t"%s"' % (issue.id, image_url(cover)) \
        in cover_lines(lines, issue)


@pytest.mark.django_db(transaction=True)
def test_main_writes_the_covers_file(issue, run_main):
    """main writes the three files; an issue with one cover gets its image
    URL and its upload date, and no wraparound line for a cover that is not
    a wraparound."""
    cover = Cover.objects.create(issue=issue, last_upload=UPLOADED)

    files = run_main()

    assert '"%d"\t"series name"\t"Dump Test Series"' % issue.id \
        in files['issues']
    assert '"%d"\t"1"\t"type"\t"comic story"' % issue.id \
        in files['sequences']
    assert cover_lines(files['covers'], issue) == [
        '"%d"\t"image_url"\t"%s"' % (issue.id, image_url(cover)),
        '"%d"\t"last_upload"\t"2020-01-02 03:04:05+00:00"' % issue.id]


@pytest.mark.django_db(transaction=True)
def test_covers_file_leaves_out_deleted_covers(issue, run_main):
    """A deleted cover is not in the file, even when its position puts it
    first; an issue with only deleted covers has no line, and the issue
    after it has its line."""
    active = Cover.objects.create(issue=issue, last_upload=UPLOADED)
    Cover.objects.create(issue=issue, last_upload=UPLOADED, position=-1,
                         deleted=True)
    other = make_issue(issue, 2)
    Cover.objects.create(issue=other, last_upload=UPLOADED, deleted=True)
    later = later_issue_with_cover(issue)

    files = run_main()

    assert '"%d"\t"image_url"\t"%s"' % (issue.id, image_url(active)) \
        in cover_lines(files['covers'], issue)
    assert cover_lines(files['covers'], other) == []
    assert_later_issue_dumped(files['covers'], later)


@pytest.mark.django_db(transaction=True)
def test_covers_file_gives_the_cover_shown_first(issue, run_main):
    """Of two covers, the file gives the one that Show first put first
    (lowest position), with its own wraparound flag."""
    Cover.objects.create(issue=issue, last_upload=UPLOADED)
    first = Cover.objects.create(issue=issue, last_upload=UPLOADED,
                                 position=-1, is_wraparound=True)

    files = run_main()

    assert cover_lines(files['covers'], issue) == [
        '"%d"\t"image_url"\t"%s"' % (issue.id, image_url(first)),
        '"%d"\t"last_upload"\t"2020-01-02 03:04:05+00:00"' % issue.id,
        '"%d"\t"is_wraparound"\t"True"' % issue.id]


@pytest.mark.django_db(transaction=True)
def test_covers_file_leaves_out_a_deleted_issue(issue, run_main):
    """A deleted issue has no line, even with an active cover."""
    deleted = make_issue(issue, 2, deleted=True)
    Cover.objects.create(issue=deleted, last_upload=UPLOADED)
    Cover.objects.create(issue=issue, last_upload=UPLOADED)

    files = run_main()

    assert cover_lines(files['covers'], deleted) == []
    assert cover_lines(files['covers'], issue) != []


@pytest.mark.django_db(transaction=True)
def test_covers_file_has_no_upload_line_for_a_cover_without_date(
        issue, run_main):
    """A cover with no upload date gets no line "last_upload", as the file
    leaves out every empty value; its image URL stays."""
    cover = Cover.objects.create(issue=issue, last_upload=None)

    files = run_main()

    assert cover_lines(files['covers'], issue) == [
        '"%d"\t"image_url"\t"%s"' % (issue.id, image_url(cover))]


def make_variant(base, status, name='Dump Variant'):
    """A variant of the base issue with the given variant cover status."""
    return make_issue(base, base.number, variant_of=base,
                      variant_name=name, variant_cover_status=status)


@pytest.mark.django_db(transaction=True)
def test_covers_file_gives_a_no_difference_variant_its_base_cover(
        issue, run_main):
    """A variant with the status "No Difference" shows the cover of its
    base issue (wiki page Variant_Cover_Status), so the file gives it the
    lines of the cover that the base shows first, under its own id."""
    cover = Cover.objects.create(issue=issue, last_upload=UPLOADED,
                                 is_wraparound=True)
    variant = make_variant(issue, VCS_Codes.NO_DIFFERENCE)

    files = run_main()

    assert cover_lines(files['covers'], variant) == [
        '"%d"\t"image_url"\t"%s"' % (variant.id, image_url(cover)),
        '"%d"\t"last_upload"\t"2020-01-02 03:04:05+00:00"' % variant.id,
        '"%d"\t"is_wraparound"\t"True"' % variant.id]


@pytest.mark.django_db(transaction=True)
def test_covers_file_gives_no_base_cover_to_other_variants(issue, run_main):
    """Variants with the status "Only Scan Difference" or "Artwork
    Difference" show their own scan, so with no scan they have no line,
    even when their base issue has a cover; the issue after them has its
    line."""
    Cover.objects.create(issue=issue, last_upload=UPLOADED)
    scan = make_variant(issue, VCS_Codes.ONLY_SCAN_DIFFERENCE, 'Dump Scan')
    artwork = make_variant(issue, VCS_Codes.ARTWORK_DIFFERENCE, 'Dump Art')
    later = later_issue_with_cover(issue)

    files = run_main()

    assert cover_lines(files['covers'], issue) != []
    assert cover_lines(files['covers'], scan) == []
    assert cover_lines(files['covers'], artwork) == []
    assert_later_issue_dumped(files['covers'], later)


@pytest.mark.django_db(transaction=True)
def test_covers_file_no_difference_variant_of_base_without_cover(
        issue, run_main):
    """A "No Difference" variant whose base issue has only deleted covers
    has no line, and its base none either; the issue after them has its
    line."""
    Cover.objects.create(issue=issue, last_upload=UPLOADED, deleted=True)
    variant = make_variant(issue, VCS_Codes.NO_DIFFERENCE)
    later = later_issue_with_cover(issue)

    files = run_main()

    assert cover_lines(files['covers'], issue) == []
    assert cover_lines(files['covers'], variant) == []
    assert_later_issue_dumped(files['covers'], later)


def non_comics_issue(issue, number, is_indexed):
    """An issue of a series that is not a comics publication, with the
    given indexing status. The issue page shows its covers only when it
    is indexed fully or at ten percent (Issue.can_have_cover)."""
    series = Series.objects.create(
        name='Dump Non-Comics Series', sort_name='Dump Non-Comics Series',
        year_began=2001, publisher=issue.series.publisher,
        country=issue.series.country, language=issue.series.language,
        is_comics_publication=False)
    return Issue.objects.create(series=series, number=str(number),
                                sort_code=1, is_indexed=is_indexed)


@pytest.mark.django_db(transaction=True)
def test_covers_file_follows_the_cover_eligibility_of_the_issue_page(
        issue, run_main):
    """An issue of a series that is not a comics publication, indexed
    partially, shows "No image" on the issue page even with an active
    cover, so it has no line; indexed at ten percent or fully it shows
    its cover and has its lines. The issue after them has its line."""
    partial = non_comics_issue(issue, 1, INDEXED['partial'])
    Cover.objects.create(issue=partial, last_upload=UPLOADED)
    ten = non_comics_issue(issue, 2, INDEXED['ten_percent'])
    ten_cover = Cover.objects.create(issue=ten, last_upload=UPLOADED)
    full = non_comics_issue(issue, 3, INDEXED['full'])
    full_cover = Cover.objects.create(issue=full, last_upload=UPLOADED)
    later = later_issue_with_cover(issue)

    files = run_main()

    assert cover_lines(files['covers'], partial) == []
    assert '"%d"\t"image_url"\t"%s"' % (ten.id, image_url(ten_cover)) \
        in cover_lines(files['covers'], ten)
    assert '"%d"\t"image_url"\t"%s"' % (full.id, image_url(full_cover)) \
        in cover_lines(files['covers'], full)
    assert_later_issue_dumped(files['covers'], later)


@pytest.mark.django_db(transaction=True)
def test_covers_file_no_difference_variant_follows_its_base_eligibility(
        issue, run_main):
    """A "No Difference" variant shows the covers of its base issue as the
    base issue page shows them (Issue.active_covers): a base that cannot
    show a cover gives the variant no line, even when the variant itself
    is indexed fully; a base that can show it gives the variant its
    lines, even when the variant itself is indexed partially. The issue
    after them has its line."""
    closed = non_comics_issue(issue, 1, INDEXED['partial'])
    Cover.objects.create(issue=closed, last_upload=UPLOADED)
    closed_variant = make_variant(closed, VCS_Codes.NO_DIFFERENCE)
    closed_variant.is_indexed = INDEXED['full']
    closed_variant.save()
    open_base = non_comics_issue(issue, 2, INDEXED['full'])
    cover = Cover.objects.create(issue=open_base, last_upload=UPLOADED)
    open_variant = make_variant(open_base, VCS_Codes.NO_DIFFERENCE)
    open_variant.is_indexed = INDEXED['partial']
    open_variant.save()
    later = later_issue_with_cover(issue)

    files = run_main()

    assert cover_lines(files['covers'], closed) == []
    assert cover_lines(files['covers'], closed_variant) == []
    assert '"%d"\t"image_url"\t"%s"' % (open_variant.id, image_url(cover)) \
        in cover_lines(files['covers'], open_variant)
    assert_later_issue_dumped(files['covers'], later)


def delete_before_cover_prefetch(monkeypatch, cover):
    """The cover is deleted after main picked the issues of the covers file
    and before it fetches their covers, as an editor's deletion between
    the two queries of the dump would do: the issue was picked for an
    active cover that its fetched covers no longer hold."""
    fetch = name_value.prefetch_related_objects

    def fetch_after_deletion(objects, *lookups):
        if lookups == name_value.COVER_PREFETCH:
            Cover.objects.filter(id=cover.id).update(deleted=True)
        return fetch(objects, *lookups)

    monkeypatch.setattr(name_value, 'prefetch_related_objects',
                        fetch_after_deletion)


@pytest.mark.django_db(transaction=True)
def test_covers_file_goes_on_after_a_cover_deleted_during_the_dump(
        issue, run_main, monkeypatch):
    """An issue whose only cover is deleted while main dumps the covers
    has no line, and the issue after it in the same range of ids has its
    lines."""
    cover = Cover.objects.create(issue=issue, last_upload=UPLOADED)
    later = later_issue_with_cover(issue)
    delete_before_cover_prefetch(monkeypatch, cover)

    files = run_main()

    assert cover_lines(files['covers'], issue) == []
    assert_later_issue_dumped(files['covers'], later)


@pytest.mark.django_db(transaction=True)
def test_covers_file_goes_on_after_a_base_cover_deleted_during_the_dump(
        issue, run_main, monkeypatch):
    """A "No Difference" variant whose base cover is deleted while main
    dumps the covers has no line, and its base none either; the issue
    after them in the same range of ids has its lines."""
    cover = Cover.objects.create(issue=issue, last_upload=UPLOADED)
    variant = make_variant(issue, VCS_Codes.NO_DIFFERENCE)
    later = later_issue_with_cover(issue)
    delete_before_cover_prefetch(monkeypatch, cover)

    files = run_main()

    assert cover_lines(files['covers'], issue) == []
    assert cover_lines(files['covers'], variant) == []
    assert_later_issue_dumped(files['covers'], later)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('base_cover', [True, False])
def test_covers_file_gives_an_artwork_variant_its_own_cover(
        issue, run_main, base_cover):
    """A variant with the status "Artwork Difference" shows its own scan
    (wiki page Variant_Cover_Status), so the file gives it the lines of
    its own cover, whether its base issue has another cover or none."""
    if base_cover:
        Cover.objects.create(issue=issue, is_wraparound=True)
    variant = make_variant(issue, VCS_Codes.ARTWORK_DIFFERENCE, 'Dump Art')
    own = Cover.objects.create(issue=variant, last_upload=UPLOADED)

    files = run_main()

    assert cover_lines(files['covers'], variant) == [
        '"%d"\t"image_url"\t"%s"' % (variant.id, image_url(own)),
        '"%d"\t"last_upload"\t"2020-01-02 03:04:05+00:00"' % variant.id]


@pytest.mark.django_db(transaction=True)
def test_covers_file_queries_do_not_grow_with_the_covers(issue, run_main):
    """main takes as many queries for one "No Difference" variant as for
    three under one base issue, and as for five under three base issues,
    each base with a cover; each variant gets the cover of its base."""
    covers = {issue: Cover.objects.create(issue=issue,
                                          last_upload=UPLOADED)}
    variants = []

    def add_variant(base):
        variants.append((make_variant(base, VCS_Codes.NO_DIFFERENCE,
                                      'Dump Variant %d' % len(variants)),
                         base))

    def queries():
        with CaptureQueriesContext(connection) as captured:
            files = run_main()
        return files['covers'], len(captured)

    add_variant(issue)
    _, one = queries()
    add_variant(issue)
    add_variant(issue)
    _, three = queries()
    for number in (2, 3):
        base = make_issue(issue, number)
        covers[base] = Cover.objects.create(issue=base,
                                            last_upload=UPLOADED)
        add_variant(base)
    lines, five = queries()

    assert three == one
    assert five == one
    for variant, base in variants:
        assert '"%d"\t"image_url"\t"%s"' % (
            variant.id, image_url(covers[base])) in lines
