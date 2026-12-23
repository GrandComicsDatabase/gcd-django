from collections import Counter
import re

import pytest

from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.db.models.signals import post_init
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
  Cover, Creator, CreatorNameDetail, CreditType, Image, Issue, Publisher,
  Series, Story, StoryCredit)
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
from apps.gcd.views.details import show_series
from apps.stddata.models import Country, Language, Script


def _series(issue_count):
    country = Country.objects.get(code='us')
    publisher = Publisher.objects.create(name='Some Publisher',
                                         country=country)
    series = Series.objects.create(
      name='Some Series', publisher=publisher, country=country,
      language=Language.objects.get(code='en'), year_began=2020)
    Issue.objects.bulk_create(Issue(series=series, number=str(number),
                                    sort_code=number)
                              for number in range(1, issue_count + 1))
    return series


def _story(issue, number, type_name, pages, **fields):
    return Story(issue=issue, sequence_number=number,
                 type_id=STORY_TYPES[type_name], page_count=pages, **fields)


def _creator_name():
    script = Script.objects.get_or_create(
      id=Script.LATIN_PK, defaults={'code': 'Latn', 'name': 'Latin',
                                    'number': Script.LATIN_PK})[0]
    creator = Creator.objects.create(gcd_official_name='Some Creator',
                                     sort_name='Some Creator')
    return CreatorNameDetail.objects.create(name='Some Creator',
                                            creator=creator, in_script=script)


def _status_page(client, series):
    return client.get(reverse('series_index_status',
                              kwargs={'series_id': series.id}))


@pytest.mark.django_db
def test_index_status_shows_the_indexing_state_of_each_issue(client):
    series = _series(2)
    first = series.active_issues().get(number='1')
    Issue.objects.filter(id=first.id).update(page_count=32,
                                             page_count_uncertain=True)
    Story.objects.bulk_create([
      _story(first, 0, 'cover', 1, pencils='?'),
      _story(first, 1, 'comic story', 20, script='?', pencils='? (signed)'),
      _story(first, 2, 'ad', 2),
      _story(first, 3, 'comic story', 5, script='Some Writer'),
      _story(first, 4, 'comic story', 10, script='?', deleted=True)])
    Cover.objects.create(issue=first)
    Image.objects.create(object=first, type_id=1)
    Image.objects.create(object=first, type_id=2, deleted=True)
    # migrated credits: only the uncertain one of a sequence counts as "?"
    story, deleted_story = Story.objects.filter(
      issue=first, sequence_number__in=(3, 4))
    pencils = CreditType.objects.get_or_create(
      id=CREDIT_TYPES['pencils'], defaults={'name': 'pencils',
                                         'sort_code': 2})[0]
    name = _creator_name()
    StoryCredit.objects.bulk_create(
      StoryCredit(story=on_story, creator=name, credit_type=pencils,
                  uncertain=uncertain, deleted=deleted)
      for on_story, uncertain, deleted in ((story, True, False),
                                           (story, False, False),
                                           (story, True, True),
                                           (deleted_story, True, False)))

    response = _status_page(client, series)

    assert response.status_code == 200
    assert list(response.context['table'].as_values()) == [
      ['Issue', 'Total Pages', 'Indexed Pages', 'Comic Pages', 'Ad Pages',
       '"?" Credits', 'Cover Sequence', 'Cover Scan', 'Other Scans'],
      ['1', '32 ?', '28', '25', '2', 4, 'True', 'True', 'indicia scan'],
      ['2', '', '0', '0', '0', 0, 'False', 'False', None]]
    assert '<span class="true">Yes</span>' in response.content.decode()


@pytest.mark.django_db
def test_series_page_links_to_the_index_status(client):
    series = _series(1)

    response = client.get(reverse('show_series',
                                  kwargs={'series_id': series.id}))

    assert 'href="%s"' % reverse('series_index_status',
                                 kwargs={'series_id': series.id}) \
        in response.content.decode()


@pytest.mark.django_db
def test_index_status_needs_no_query_per_issue(client):
    small, large = _series(1), _series(300)
    issues = list(Issue.objects.all())
    Story.objects.bulk_create(_story(issue, 0, 'cover', 1, pencils='?')
                              for issue in issues)
    Cover.objects.bulk_create(Cover(issue=issue) for issue in issues)
    Image.objects.bulk_create(Image(object=issue, type_id=1)
                              for issue in issues)
    _status_page(client, small)

    with CaptureQueriesContext(connection) as small_queries:
        _status_page(client, small)
    with CaptureQueriesContext(connection) as large_queries:
        response = _status_page(client, large)

    assert len(response.context['table'].page.object_list) == 300
    assert len(large_queries) == len(small_queries)


def _variant(base, status, sort_code):
    """
    Add a variant of the base issue with the given variant cover status.
    """
    return Issue.objects.create(series=base.series, number=base.number,
                                sort_code=sort_code, variant_of=base,
                                variant_name='Some Variant',
                                variant_cover_status=status)


def _right(content):
    """
    Return a right-aligned number cell of the table with this content.
    """
    return '<td class="px-2 sm:text-right text-left">%s</td>' % content


@pytest.mark.django_db
def test_index_status_aligns_the_numbers_on_the_decimal_point(client):
    series = _series(2)
    first, second = series.active_issues().order_by('sort_code')
    Issue.objects.filter(id=first.id).update(page_count=32,
                                             page_count_uncertain=True)
    Issue.objects.filter(id=second.id).update(page_count='2.5')
    Story.objects.bulk_create([_story(first, 1, 'comic story', 28),
                               _story(second, 1, 'comic story', '0.25')])

    response = _status_page(client, series)

    page = response.content.decode()
    for cell in ('32<span class="invisible">.000</span> ?',
                 '2.5<span class="invisible">00 ?</span>',
                 '28<span class="invisible">.000</span>',
                 '0.25<span class="invisible">0</span>', '0'):
        assert _right(cell) in page
    rows = list(response.context['table'].as_values())
    assert [row[1:4] for row in rows[1:]] == [['32 ?', '28', '28'],
                                              ['2.5', '0.25', '0.25']]


@pytest.mark.django_db
def test_index_status_shows_the_variants_only_on_request(client):
    series = _series(1)
    base = series.active_issues().get()
    variant = _variant(base, 1, 2)

    response = _status_page(client, series)

    assert [row.record for row in response.context['table'].page] == [base]
    assert '<a href="?variants=1"><button class="btn btn-blue">' \
        'Show With Variants</button></a>' in response.content.decode()

    response = client.get(reverse('series_index_status',
                                  kwargs={'series_id': series.id}),
                          {'variants': '1', 'sort': 'issue', 'page': '1'})

    assert [row.record for row in response.context['table'].page] == [
      base, variant]
    assert '<a href="?sort=issue"><button class="btn btn-blue">' \
        'Show Without Variants</button></a>' in response.content.decode()


@pytest.mark.django_db
def test_index_status_leaves_empty_what_does_not_apply_to_a_variant(client):
    series = _series(1)
    base = series.active_issues().get()
    same, scan, artwork = (_variant(base, status, status + 1)
                           for status in (1, 2, 3))
    Issue.objects.filter(id=same.id).update(page_count=32)
    Cover.objects.bulk_create(Cover(issue=issue)
                              for issue in (base, scan, artwork))
    Story.objects.bulk_create([
      _story(base, 0, 'cover', 1, pencils='?'),
      _story(base, 1, 'comic story', 20),
      _story(artwork, 0, 'cover', 1, pencils='?')])
    Image.objects.create(object=same, type_id=1)

    response = client.get(reverse('series_index_status',
                                  kwargs={'series_id': series.id}),
                          {'variants': '1'})

    table = response.context['table']
    assert [row[1:] for row in list(table.as_values())[1:]] == [
      ['', '21', '20', '0', 1, 'True', 'True', None],
      ['32', None, None, None, None, None, None, 'indicia scan'],
      ['', None, None, None, None, None, 'True', None],
      ['', None, None, None, 1, 'True', 'True', None]]
    page = response.content.decode()
    # the dashes of the page columns line up with the units digits
    aligned_dash = _right('%s<span class="invisible">.000</span>' %
                          table.default)
    assert page.count(aligned_dash) == 3 + 3 + 3
    assert page.count(_right(table.default)) == 1 + 1


def _comics_series(issue_count):
    """
    Return a comics series with a cover gallery and `issue_count` issues.

    Only such a series shows the Cover Status grid and a random cover of
    the gallery on its page.
    """
    series = _series(issue_count)
    Series.objects.filter(id=series.id).update(is_comics_publication=True,
                                               has_gallery=True)
    return Series.objects.get(id=series.id)


def _series_page(client, series):
    """Return the response of the page of the series."""
    return client.get(reverse('show_series',
                              kwargs={'series_id': series.id}))


def _issues_built(client, series):
    """
    Return the series page and the ids of the Issue objects it builds.

    Django builds an Issue object for each issue row that a query reads,
    and again for each later read of a field left out of the query, so
    an id twice means that the page read that issue twice.
    """
    built = []

    def record(sender, instance, **kwargs):
        """Keep the id of each Issue object that Django builds."""
        built.append(instance.pk)

    post_init.connect(record, sender=Issue)
    try:
        response = _series_page(client, series)
    finally:
        post_init.disconnect(record, sender=Issue)
    return response, built


@pytest.mark.django_db
def test_series_page_reads_each_issue_once(client):
    """
    The series page reads each issue once for all its grids.

    Index Status, Cover Status and Image Resources Status show the same
    issues, and the gallery shows the date of the issue of a random
    cover. A long series has thousands of issues: each request must stay
    within 1 s, with queries few and constant in the issues, so one read
    serves all of them.
    """
    series = _comics_series(6)
    issues = list(series.active_issues().order_by('sort_code'))
    Issue.objects.filter(series=series).update(publication_date='May 2020')
    Cover.objects.bulk_create(Cover(issue=issue) for issue in issues[:3])
    Image.objects.create(object=issues[0], type_id=1)

    response, built = _issues_built(client, series)

    assert response.status_code == 200
    assert 'May 2020<br>' in response.content.decode()
    assert Counter(built) == Counter(issue.id for issue in issues)


@pytest.mark.django_db
def test_series_page_reads_the_bases_of_variants_once(client):
    """
    The base of a variant in the same series is one of the issues read.

    Cover Status reads the base of each variant with no cover of its
    own; a base in another series is read once, as the page shows it
    nowhere else.
    """
    series, other = _comics_series(3), _comics_series(1)
    outside_base = other.active_issues().get()
    bases = list(series.active_issues().order_by('sort_code'))
    Cover.objects.create(issue=bases[0])
    Issue.objects.bulk_create(
      Issue(series=series, number=base.number, sort_code=10 + index,
            variant_of=base, variant_name='Some Variant',
            variant_cover_status=status)
      for index, (base, status) in enumerate(
        ((bases[0], 1), (bases[1], 3), (outside_base, 1))))

    response, built = _issues_built(client, series)

    assert response.status_code == 200
    assert Counter(built) == Counter(
      [row.id for row in series.active_issues()] + [outside_base.id])


def _add_series_rows(series):
    """
    Give the issues of the series what each grid reads about an issue.

    Every other issue gets a cover, every third an indicia scan, and each
    issue two variants with no cover: one with a cover of its own to
    come, one that shows the cover of its base. So each grid and the
    labels and colors of Cover Status have rows of every kind.
    """
    issues = list(series.active_issues().order_by('sort_code'))
    Cover.objects.bulk_create(Cover(issue=issue) for issue in issues[::2])
    Image.objects.bulk_create(Image(object=issue, type_id=1)
                              for issue in issues[::3])
    Issue.objects.bulk_create(
      Issue(series=series, number=issue.number,
            sort_code=100 + 2 * index + status // 3, variant_of=issue,
            variant_name='Some Variant', variant_cover_status=status)
      for index, issue in enumerate(issues) for status in (1, 3))


@pytest.mark.django_db
def test_series_page_queries_do_not_grow_with_the_issues(client):
    """
    The series page runs as many queries for 12 issues as for 2.

    Each request must stay within 1 s with queries few and constant in
    the issues; a query for each issue would make a long series slow.
    """
    small, large = _comics_series(2), _comics_series(12)
    _add_series_rows(small)
    _add_series_rows(large)
    _series_page(client, small)

    with CaptureQueriesContext(connection) as small_queries:
        _series_page(client, small)
    with CaptureQueriesContext(connection) as large_queries:
        response = _series_page(client, large)

    assert response.status_code == 200
    assert response.content.decode().count('Some Variant') == 2 * 12
    assert len(large_queries) == len(small_queries)


@pytest.mark.django_db
def test_series_page_queries_do_not_grow_with_titled_issues(client):
    """
    The series page runs as many queries for 12 titled issues as for 2.

    A series with issue titles shows an issue as "1 - Title 1", and the
    label asks the series of the issue whether its issues have titles.
    The issues of the grids carry the series of the page, so no cell
    reads that series again: a query for each titled issue would make a
    long series slow, and each request must stay within 1 s.
    """
    small, large = _comics_series(2), _comics_series(12)
    Series.objects.update(has_issue_title=True)
    issues = list(Issue.objects.order_by('series', 'sort_code'))
    for issue in issues:
        issue.title = 'Title %s' % issue.number
    Issue.objects.bulk_update(issues, ['title'])
    Cover.objects.bulk_create(Cover(issue=issue) for issue in issues[::2])
    _series_page(client, small)

    with CaptureQueriesContext(connection) as small_queries:
        _series_page(client, small)
    with CaptureQueriesContext(connection) as large_queries:
        response = _series_page(client, large)

    assert response.status_code == 200
    page = response.content.decode()
    for number in range(1, 13):
        # Index Status, Image Resources Status and Cover Status
        assert page.count('>%d - Title %d</a>' % (number, number)) == 3
    assert len(large_queries) == len(small_queries)


@pytest.mark.django_db
def test_cover_status_cells_widen_for_variant_names(client):
    """
    The Cover Status cells widen when an issue has a variant name.

    Such a cell shows the number with the variant name, as "1 [Some
    Variant]", so every cell of the grid gets more room; a series with
    no variant name keeps the narrow cells.
    """
    plain, named = _comics_series(2), _comics_series(2)
    base = named.active_issues().order_by('sort_code')[0]
    Issue.objects.create(series=named, number=base.number, sort_code=3,
                         variant_of=base, variant_name='Some Variant')

    plain_page = _series_page(client, plain).content.decode()
    named_page = _series_page(client, named).content.decode()

    assert '1 [Some Variant]' in named_page
    assert named_page.count(' basis-48 text-center') == 3
    assert plain_page.count(' basis-48 text-center') == 0


@pytest.mark.django_db
def test_image_resources_status_colors_each_issue_by_its_scans(client):
    """
    Image Resources Status colors each issue by its active scans.

    An indicia scan alone, a statement of ownership alone, both, or
    none; a deleted scan does not count, and a variant has no cell.
    """
    series = _comics_series(5)
    first, second, third, fourth, fifth = series.active_issues().order_by(
      'sort_code')
    for issue, type_id in ((first, 1), (second, 2), (third, 1), (third, 2)):
        Image.objects.create(object=issue, type_id=type_id)
    Image.objects.create(object=fourth, type_id=1, deleted=True)
    Issue.objects.create(series=series, number='5', sort_code=6,
                         variant_of=fifth, variant_name='Some Variant')

    page = _series_page(client, series).content.decode()

    cells = re.findall(r'<div class="border ([^"]*) text-center[^"]*">'
                       r'\s*<a class="[^"]*" href="([^"]*)image/">', page)
    assert [(href, classes.split()[0]) for classes, href in cells] == [
      (reverse('show_issue', kwargs={'issue_id': issue.id}), color)
      for issue, color in ((first, 'bg-indigo-200'),
                           (second, 'bg-cyan-400'),
                           (third, 'bg-green-600'),
                           (fourth, 'basis-24'), (fifth, 'basis-24'))]


@pytest.mark.django_db
def test_series_page_of_a_non_comics_series_has_no_cover_grid(client):
    """
    A series that is not a comics publication has no Cover Status grid.

    Its page shows one cell for each issue in Index Status and in Image
    Resources Status, and reads no covers, as the scans are not accepted.
    """
    series = _series(2)

    with CaptureQueriesContext(connection) as queries:
        response = _series_page(client, series)

    page = response.content.decode()
    assert '<a name="cover_status"></a>' not in page
    assert "We don't accept cover scans" in page
    assert page.count('hover:bg-blue-400') == 2 + 2
    assert not [query for query in queries
                if 'FROM `gcd_cover`' in query['sql']]


@pytest.mark.django_db
def test_series_preview_shows_the_issue_parts(rf):
    """
    The preview of a series change shows the parts that need issues.

    The editing queue shows a change to a series with the page of the
    series: the Indicia Publishers list and the status grids show only
    when the series has issues.
    """
    with_issues, without_issues = _series(2), _series(0)
    pages = {}
    for series in (with_issues, without_issues):
        request = rf.get('/')
        request.user = AnonymousUser()
        pages[series] = show_series(request, series,
                                    preview=True).content.decode()

    for part in ('Indicia Publishers:', '<a name="index_status"></a>'):
        assert part in pages[with_issues]
        assert part not in pages[without_issues]


@pytest.mark.django_db
def test_series_page_counts_the_issues_to_migrate_once(client):
    """
    The series page counts the issues with content to migrate once.

    The link to the migrate page shows how many issues have text credits
    to migrate; on a long series that count costs a query of its own, and
    each request must stay within 1 s with few queries, so the page runs
    no query twice.
    """
    series = _series(2)
    Issue.objects.filter(series=series, number='1').update(
      editing='Some Editor')
    _series_page(client, series)

    with CaptureQueriesContext(connection) as queries:
        response = _series_page(client, series)

    assert '1 issue</a> with content' in response.content.decode()
    twice = [sql for sql, times in Counter(
      query['sql'] for query in queries).items() if times > 1]
    assert twice == []


@pytest.mark.django_db
def test_gallery_cover_shows_the_number_of_its_issue(client):
    """
    Beside the random cover of the gallery stand its issue and its date.

    The cover is one of the active covers of the series, not the first
    issue: the number links to the issue of that cover.
    """
    series = _comics_series(3)
    first, second, third = series.active_issues().order_by('sort_code')
    Issue.objects.filter(id=first.id).update(publication_date='May 2020')
    Issue.objects.filter(id=second.id).update(publication_date='June 2020')
    Cover.objects.create(issue=second)

    page = _series_page(client, series).content.decode()

    assert '<a href="%s">#2</a><br>\n    June 2020<br>' % (
      second.get_absolute_url()) in page
    assert 'May 2020' not in page


@pytest.mark.django_db
def test_series_brands_count_the_variants_of_the_series(client):
    """
    The Publisher's Brands list hides when no issue has a brand.

    A series whose issues, variants included, all say that they have no
    publisher's brand has nothing to list; a variant counts as an issue
    of the series even when its base is in the same series.
    """
    series = _series(1)
    base = series.active_issues().get()
    Issue.objects.create(series=series, number='1', sort_code=2,
                         variant_of=base, variant_name='Some Variant')
    Issue.objects.filter(series=series).update(no_brand=True)

    page = _series_page(client, series).content.decode()

    assert "Publisher's Brands:" not in page
    assert 'Indicia Publishers:' in page


@pytest.mark.django_db
def test_status_grids_escape_the_issue_titles(client):
    """
    The cells of the status grids show a title as text, never as HTML.

    A title can hold "&" or "<": Index Status, Image Resources Status and
    Cover Status show it escaped, in a cell linked to the issue.
    """
    series = _comics_series(1)
    Series.objects.filter(id=series.id).update(has_issue_title=True)
    issue = series.active_issues().get()
    Issue.objects.filter(id=issue.id).update(title='Cats & <Dogs>')

    page = _series_page(client, series).content.decode()

    label = '1 - Cats &amp; &lt;Dogs&gt;</a>'
    link = reverse('show_issue', kwargs={'issue_id': issue.id})
    upload = reverse('upload_cover', kwargs={'issue_id': issue.id})
    assert '<Dogs>' not in page
    for href in (link, link + 'image/', upload):
        assert 'href="%s">%s' % (href, label) in page


def _grid_cells(page, anchor, end_anchor=None):
    """
    Return the (link, label) pairs of the cells of one status grid.

    The grid is the part of the series page between its anchor and the
    anchor of the next grid, or the end of the page.
    """
    part = page.split('<a name="%s"></a>' % anchor, 1)[1]
    if end_anchor:
        part = part.split('<a name="%s"></a>' % end_anchor, 1)[0]
    return re.findall(r'<a class="block hover:no-underline '
                      r'link-with-text-color font-bold" href="([^"]*)">'
                      r'([^<]*)</a>', part)


@pytest.mark.django_db
def test_status_grids_label_each_issue_by_number_and_code(client):
    """
    Index Status and Image Resources Status label a cell with the number
    of the issue and its one publisher code, never the variant name.

    Index Status shows the issues of Series.active_base_issues(): every
    base issue, and a variant whose base is in another series, as no
    base of the series stands for it; a variant of a base of the series
    has no cell. Image Resources Status shows the issues that are not
    variants. A base issue can have a variant name, as "Newsstand"; the
    cell shows "1 (ABC-1)", as the series page did before this change
    (issue_descriptor_series_status).
    """
    series, other = _comics_series(1), _comics_series(1)
    base = series.active_issues().get()
    Issue.objects.filter(id=base.id).update(variant_name='Newsstand')
    code_type = CodeNumberType.objects.get_or_create(
      id=1, defaults={'name': 'Some Code'})[0]
    PublisherCodeNumber.objects.create(issue=base, number_type=code_type,
                                       number='ABC-1')
    Issue.objects.create(series=series, number='1', sort_code=2,
                         variant_of=base, variant_name='Own Variant')
    outside = Issue.objects.create(
      series=series, number='7', sort_code=3,
      variant_of=other.active_issues().get(), variant_name='Outside Variant')

    page = _series_page(client, series).content.decode()

    base_link = reverse('show_issue', kwargs={'issue_id': base.id})
    outside_link = reverse('show_issue', kwargs={'issue_id': outside.id})
    assert _grid_cells(page, 'index_status', 'cover_status') == [
      (base_link, '1 (ABC-1)'), (outside_link, '7')]
    assert _grid_cells(page, 'image_resources_status') == [
      (base_link + 'image/', '1 (ABC-1)')]
