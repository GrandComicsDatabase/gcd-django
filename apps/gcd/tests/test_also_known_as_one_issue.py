"""An "also known as" record is a name of its issue, not one more issue.

Sources, all from #1179: "These records are not variant issues", "Its
other fields stay empty: cover, sequences and issue data are shown from
the indexed issue" and "In the second series the record sits at its
place"; ballot 179: "to have the same issue index appear in two series.
The same story sequences would be shown in two places".

So a page that asks for missing data (a cover, a brand, an indicia
publisher, an indicia scan) does not ask it for the record, and a page
that shows the issues of the second series (its dates, its overview,
its timeline) shows the record with the data of the indexed issue. Each
page is also read with an ordinary issue in the same place, so that the
rule leaves the other issues as they were.
"""

from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.gcd.models import Brand, Cover, IndiciaPublisher, Issue, \
                            Publisher, Series, Story, StoryType
from apps.gcd.tests.test_also_known_as_pages import _counted, _path, _read
from apps.stddata.models import Country, Language

VARIANT = 1
ALSO_KNOWN_AS = 2
# the values of the search form for "no data" and "no brand printed"
EMPTY = '[IS_EMPTY]'
CLASSIC = 'process_advanced_search'
PREVIEW = 'process_advanced_search_preview'


def _series(publisher, name, year_began, year_ended, issue_count):
    """Return a new comics series of `publisher` that has ended."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=year_began,
        year_ended=year_ended, publisher=publisher,
        country=publisher.country, language=Language.objects.get(code='zq'),
        is_comics_publication=True, has_gallery=True, is_current=False,
        publication_dates=str(year_began), issue_count=issue_count)


def _story(issue, name, title, number, page_count):
    """Return a new sequence of `issue`, of the type of that name."""
    return Story.objects.create(
        issue=issue, title=title, type=StoryType.objects.get(name=name),
        sequence_number=number, page_count=page_count)


@pytest.fixture
def catalog(db):
    """Second Series holds 12, 13 and, last, the record 34 of Test
    Series #1. The indexed issue has a cover, a price, a page count, a
    cover sequence and a story; 12 has a cover, 13 has none."""
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland One'})[0]
    Language.objects.get_or_create(code='zq',
                                   defaults={'name': 'Testish One'})
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1960)
    base_series = _series(publisher, 'Test Series', 1966, 1966, 1)
    second = _series(publisher, 'Second Series', 1965, 1966, 3)
    base = Issue.objects.create(
        series=base_series, number='1', sort_code=1, price='300 ITL',
        page_count=98, publication_date='gennaio 1966',
        key_date='1966-01-00', on_sale_date='1965-12-28')
    base_cover = Cover.objects.create(issue=base)
    _story(base, 'cover', 'The Cover Title', 0, 1)
    _story(base, 'comic story', 'The Long Story', 1, 96)
    twelve = Issue.objects.create(
        series=second, number='12', sort_code=12,
        publication_date='novembre 1965', key_date='1965-11-00')
    Cover.objects.create(issue=twelve)
    thirteen = Issue.objects.create(
        series=second, number='13', sort_code=13,
        publication_date='dicembre 1965', key_date='1965-12-00')
    record = Issue.objects.create(series=second, number='34', sort_code=14,
                                  variant_of=base, variant_cover_status=3,
                                  relation_type=ALSO_KNOWN_AS)
    for series in (base_series, second):
        series.set_first_last_issues()
    return SimpleNamespace(
        publisher=publisher, base_series=base_series, second=second,
        base=base, base_cover=base_cover, twelve=twelve, thirteen=thirteen,
        record=record)


def _only_the_record(catalog):
    """Leave the record alone in Second Series; return the series."""
    catalog.second.issue_set.exclude(id=catalog.record.id).update(
        deleted=True)
    Cover.objects.filter(issue=catalog.twelve).update(deleted=True)
    second = Series.objects.get(id=catalog.second.id)
    second.issue_count = 1
    second.save()
    second.set_first_last_issues()
    return second


def _more_records(catalog, count):
    """Give `count` more issues of Test Series a record in series of
    their own, first and last there; return the names of the series."""
    names = []
    for number in range(2, 2 + count):
        base = Issue.objects.create(
            series=catalog.base_series, number=str(number),
            sort_code=number, publication_date='anno 19%d' % (70 + number),
            key_date='19%d-01-00' % (70 + number))
        name = 'Second Series %d' % number
        series = _series(catalog.publisher, name, 1960, 1990, 2)
        for sort_code in (1, 2):
            Issue.objects.create(series=series, number=str(sort_code),
                                 sort_code=sort_code, variant_of=base,
                                 relation_type=ALSO_KNOWN_AS)
        series.set_first_last_issues()
        names.append(name)
    return names


def _series_page(client, series):
    """Return the parsed series page of a series."""
    return _read(client.get(series.get_absolute_url()))


def _search(client, view=CLASSIC, **query):
    """Return the response of an advanced search."""
    query = dict({'method': 'icontains', 'logic': 'False'}, **query)
    response = client.get(reverse(view), query)
    assert response.status_code == 200
    return response


def _found(response):
    """Return the ids that the pages of a search list."""
    return {item.id for item in response.context['page'].paginator
            .object_list}


def _row(page, name):
    """Return the cells of the row of a page table with that text in a
    cell, by the title of their column."""
    for table in page.tables:
        rows = [row for row in table if row]
        for row in rows[1:]:
            if any(name in cell for cell in row):
                return dict(zip(rows[0], row))
    raise AssertionError('no row of %s' % name)


# Covers


def test_covers_needed_of_a_series_leaves_out_its_record(client, catalog):
    """The Covers column says "Need 1": 13 needs a cover, the record
    shows the one of its indexed issue."""
    page = _read(_search(client, target='series', series='Second Series'))

    assert 'Have 1 (Need 1)' in page.text


def test_covers_needed_counts_a_variant_of_another_series(client, catalog):
    """A variant whose base is in another series still needs its cover."""
    Issue.objects.filter(id=catalog.record.id).update(relation_type=VARIANT)

    page = _read(_search(client, target='series', series='Second Series'))

    assert 'Have 1 (Need 2)' in page.text


def test_series_with_its_covers_leads_to_the_gallery(client, catalog):
    """A series where only the record has no cover of its own needs none:
    its column leads to the gallery."""
    Cover.objects.create(issue=catalog.thirteen)

    page = _read(_search(client, target='series', series='Second Series'))

    assert 'Gallery (2)' in page.text
    assert 'Need' not in page.text


def test_series_of_records_only_has_no_covers(client, catalog):
    """A series that holds only the record has no cover to show and none
    to ask for."""
    _only_the_record(catalog)

    page = _read(_search(client, target='series', series='Second Series'))

    assert _row(page, 'Second Series')['Covers'] == 'No Covers'


def test_covers_needed_of_the_series_of_a_keyword(client, catalog):
    """The list of the series of a keyword counts the same covers."""
    catalog.second.keywords.add('dual title')

    page = _read(client.get(reverse('show_keyword', kwargs={
        'keyword': 'dual title', 'model_name': 'series'})))

    assert 'Have 1 (Need 1)' in page.text


def test_series_of_a_keyword_with_its_covers_leads_to_the_gallery(client,
                                                                  catalog):
    """The list of the series of a keyword asks no cover of the record:
    once 13 has a cover, its column leads to the gallery, as the column
    of the search does (test_series_with_its_covers_leads_to_the_gallery).
    """
    Cover.objects.create(issue=catalog.thirteen)
    catalog.second.keywords.add('dual title')

    page = _read(client.get(reverse('show_keyword', kwargs={
        'keyword': 'dual title', 'model_name': 'series'})))

    assert 'Gallery (2)' in page.text
    assert 'Need' not in page.text


def test_cover_status_asks_again_for_a_deleted_cover(client, catalog):
    """An issue whose only cover was deleted has no cover: Cover Scan
    Status keeps its cell, at its place, and the cell leads to the
    upload of a cover, as for an issue that never had one. A deleted
    cover is no cover ("deleted revisions should be filtered out",
    maintainer's review of #1147)."""
    Cover.objects.create(issue=catalog.thirteen, deleted=True)

    page = _series_page(client, catalog.second)

    cells = [(href, text) for href, text in page.links
             if text in ('12', '13', '34') and 'cover' in href]
    assert [text for _, text in cells] == ['12', '13', '34']
    assert _path(cells[1][0]) == reverse(
        'upload_cover', kwargs={'issue_id': catalog.thirteen.id})


def test_cover_status_draws_the_record_at_its_place(client, catalog):
    """Cover Scan Status keeps the cell of the record, after 13, once,
    with the cover of the indexed issue."""
    page = _series_page(client, catalog.second)

    status = [(href, text) for href, text in page.links
              if text in ('12', '13', '34') and 'cover' in href]
    assert [text for _, text in status] == ['12', '13', '34']
    assert status[-1][0] == catalog.base_cover.get_status_url()


def test_cover_status_cell_reads_its_cover_from_the_issue_model(catalog):
    """The issue model names the cover that the cover status table of a
    series shows for an issue without a cover of its own: for the
    record, the cover of the indexed issue; for 13, none. The shared
    template gcd/bits/scan_tables.html reads it and makes no record
    choice of its own (the maintainer, #944: a shared template calls one
    generic method)."""
    assert getattr(catalog.record, 'status_cover', None) == \
        catalog.base_cover
    assert getattr(catalog.thirteen, 'status_cover', 'no method') is None


def test_cover_status_of_a_record_without_cover_asks_it_of_its_issue(
        client, catalog):
    """When the indexed issue has no cover, the cell of the record asks
    for one: it leads to a cover upload, which takes the indexed issue
    whether it is opened with the id of the record or of that issue
    (apps/oi/tests/test_also_known_as_chosen_issue.py), never to the
    cover of another issue (#1179: "cover [...] shown from the indexed
    issue")."""
    catalog.base_cover.delete()

    page = _series_page(client, catalog.second)

    status = [href for href, text in page.links
              if text == '34' and 'cover' in href]
    assert len(status) == 1
    assert _path(status[0]) in [
        reverse('upload_cover', kwargs={'issue_id': issue.id})
        for issue in (catalog.record, catalog.base)]


@pytest.mark.parametrize('view, target', [
    (CLASSIC, 'issue'), (PREVIEW, 'issue'), (CLASSIC, 'series')])
def test_search_for_covers_needed_leaves_out_the_record(client, catalog,
                                                        view, target):
    """The advanced search for issues that need a cover finds 13 only;
    for series, none once 13 has its cover."""
    if target == 'issue':
        expected = {catalog.thirteen.id}
    else:
        Cover.objects.create(issue=catalog.thirteen)
        expected = set()

    response = _search(client, view, target=target, series='Second Series',
                       cover_needed='on')

    assert _found(response) == expected


def test_search_for_indicia_scans_needed_leaves_out_the_record(client,
                                                               catalog):
    """The indicia scan is asked at the indexed issue, once."""
    response = _search(client, target='issue', series='Second Series',
                       image_resources='needs_indicia')

    assert _found(response) == {catalog.twelve.id, catalog.thirteen.id}


# Publication dates


def test_series_page_ends_at_the_date_of_a_last_record(client, catalog):
    """Second Series ends with the record: the page prints the date of
    the indexed issue, not only the year."""
    page = _series_page(client, catalog.second)

    assert 'Publication Dates: novembre 1965 - gennaio 1966' in page.text


def test_series_page_begins_at_the_date_of_a_first_record(client, catalog):
    """A record placed first gives the first date of the series."""
    Issue.objects.filter(id=catalog.record.id).update(sort_code=1)
    Issue.objects.filter(id=catalog.base.id).update(
        publication_date='ottobre 1965', key_date='1965-10-00')
    catalog.second.set_first_last_issues()

    page = _series_page(client, catalog.second)

    assert 'Publication Dates: ottobre 1965 - dicembre 1965' in page.text


def test_series_of_one_record_has_the_date_of_its_issue(client, catalog):
    """A series of one issue, the record, prints the date of the indexed
    issue."""
    second = _only_the_record(catalog)

    page = _series_page(client, second)

    assert 'Publication Date: gennaio 1966' in page.text


@pytest.mark.parametrize('key_date, printed, dates', [
    ('1965-02-00', 'febbraio 1965', 'febbraio 1965 - dicembre 1966'),
    ('1967-02-00', 'febbraio 1967', 'novembre 1966 - febbraio 1967'),
])
def test_dates_of_a_record_between_two_issues(client, catalog, key_date,
                                              printed, dates):
    """A record between two issues, of a year before the first or after
    the last of them, gives the date that starts or ends the series, as
    any other base issue does."""
    for issue, month in ((catalog.twelve, 11), (catalog.thirteen, 12)):
        Issue.objects.filter(id=issue.id).update(
            key_date='1966-%d-00' % month,
            publication_date=issue.publication_date.replace('1965', '1966'))
    Issue.objects.filter(id=catalog.base.id).update(
        key_date=key_date, publication_date=printed)
    Issue.objects.filter(id=catalog.twelve.id).update(sort_code=11)
    Issue.objects.filter(id=catalog.record.id).update(sort_code=12)
    Series.objects.filter(id=catalog.second.id).update(year_ended=1967)
    second = Series.objects.get(id=catalog.second.id)
    second.set_first_last_issues()

    page = _series_page(client, second)

    assert 'Publication Dates: %s' % dates in page.text


@pytest.mark.parametrize('order, dates', [
    # the record is at an end, 13 inside is of a year beyond it
    (['record 1965', '13 1963', '12 1966'], '1963 - 1966'),
    (['12 1964', '13 1967', 'record 1965'], '1964 - 1967'),
    # the record and 13 are inside, both beyond an end
    (['12 1965', 'record 1964', '13 1963', '14 1966'], '1963 - 1966'),
    (['12 1965', 'record 1963', '13 1964', '14 1966'], '1963 - 1966'),
    (['12 1963', 'record 1966', '13 1965', '14 1964'], '1963 - 1966'),
    (['12 1963', 'record 1965', '13 1966', '14 1964'], '1963 - 1966'),
    # a variant inside, beyond both ends, gives no date
    (['12 1964', 'variant 1963', 'record 1965', '14 1966'],
     '1964 - 1966'),
    (['12 1964', 'variant 1967', 'record 1965', '14 1966'],
     '1964 - 1966'),
])
def test_dates_of_a_series_look_at_all_its_issues(client, catalog, order,
                                                  dates):
    """The first and the last date are those of the earliest and of the
    latest issue, wherever they stand; the record has the date of its
    indexed issue."""
    # a series goes with the issue it names as its first or its last
    Series.objects.filter(id=catalog.second.id).update(
        first_issue=None, last_issue=None)
    catalog.second.issue_set.exclude(id=catalog.record.id).delete()
    base = None
    for place, words in enumerate(order, 1):
        name, year = words.split()
        date = {'key_date': year + '-05-00',
                'publication_date': 'maggio ' + year}
        if name == 'record':
            Issue.objects.filter(id=catalog.record.id).update(
                sort_code=place)
            Issue.objects.filter(id=catalog.base.id).update(**date)
        elif name == 'variant':
            Issue.objects.create(
                series=catalog.second, number='12', sort_code=place,
                variant_of=base, variant_name='Cover B', **date)
        else:
            base = Issue.objects.create(series=catalog.second, number=name,
                                        sort_code=place, **date)
    Series.objects.filter(id=catalog.second.id).update(
        year_began=1963, year_ended=1967)
    second = Series.objects.get(id=catalog.second.id)
    second.set_first_last_issues()

    page = _series_page(client, second)

    first, last = dates.split(' - ')
    assert 'Publication Dates: maggio %s - maggio %s' % (first, last) \
        in page.text


def test_last_record_compares_the_year_of_its_issue(client, catalog):
    """A record last in a series that ends after its year ends the dates,
    as an ordinary issue does, when only an issue of its own year comes
    later: the year compared is that of the indexed issue."""
    Series.objects.filter(id=catalog.second.id).update(
        first_issue=None, last_issue=None, year_began=1964,
        year_ended=1967)
    catalog.second.issue_set.exclude(id=catalog.record.id).delete()
    Issue.objects.create(series=catalog.second, number='12', sort_code=1,
                         key_date='1964-05-00',
                         publication_date='maggio 1964')
    Issue.objects.create(series=catalog.second, number='13', sort_code=2,
                         key_date='1965-09-00',
                         publication_date='settembre 1965')
    Issue.objects.filter(id=catalog.record.id).update(sort_code=3)
    Issue.objects.filter(id=catalog.base.id).update(
        key_date='1965-05-00', publication_date='maggio 1965')
    second = Series.objects.get(id=catalog.second.id)
    second.set_first_last_issues()

    page = _series_page(client, second)

    assert 'Publication Dates: maggio 1964 - maggio 1965' in page.text


def test_dates_of_series_with_records_cost_no_query_each(client, catalog):
    """A list of four series with records at their ends takes one query
    more than the same list with ordinary issues there: it reads all the
    indexed issues at once."""
    url = '%s?target=series&method=icontains&logic=False' \
          '&series=Second+Series' % reverse('process_advanced_search')
    names = _more_records(catalog, 3)
    _counted(client, url)

    with_records, page = _counted(client, url)

    assert 'novembre 1965 - gennaio 1966' in page.text
    for number, name in enumerate(names, 2):
        date = 'anno 19%d' % (70 + number)
        assert '%s - %s' % (date, date) in _row(page, name)['Published']
    for record in Issue.objects.filter(relation_type=ALSO_KNOWN_AS):
        Issue.objects.filter(id=record.id).update(
            variant_of=None, relation_type=VARIANT,
            publication_date=record.variant_of.publication_date,
            key_date=record.variant_of.key_date)
    ordinary, same_page = _counted(client, url)
    assert [_row(same_page, name)['Published'] for name in names] == [
        _row(page, name)['Published'] for name in names]
    assert with_records == ordinary + 1


# Brands and indicia publishers


@pytest.mark.parametrize('label', ['without indicia publisher data',
                                   "without publisher's brand data"])
def test_missing_brand_data_counts_the_issues_only(client, catalog, label):
    """The series page counts 12 and 13 as issues without that data, not
    the record, and the search behind the number finds the same two."""
    page = _series_page(client, catalog.second)

    assert '%s (2 issues)' % label in page.text
    field = 'indicia_publisher' if 'indicia' in label else 'brand_emblem'
    links = [href for href, text in page.links
             if text == '2 issues' and '%s=%s' % (field, EMPTY) in href]
    assert len(links) == 1
    response = client.get(links[0])
    assert response.status_code == 200
    assert _found(response) == {catalog.twelve.id, catalog.thirteen.id}


def test_series_without_printed_brands_shows_no_brand_block(client,
                                                            catalog):
    """When every issue has no publisher's brand printed, the record does
    not open the block of the brands."""
    catalog.second.issue_set.filter(variant_of=None).update(no_brand=True)

    page = _series_page(client, catalog.second)

    assert "Publisher's Brands:" not in page.text
    assert 'Indicia Publishers:' in page.text


def test_series_of_records_only_has_no_brand_blocks(client, catalog):
    """A series that holds only the record has no brand and no indicia
    publisher of its own: neither block is drawn."""
    second = _only_the_record(catalog)

    page = _series_page(client, second)

    assert "Publisher's Brands:" not in page.text
    assert 'Indicia Publishers:' not in page.text


# Pages with the issues of the second series


def _overview(client, series):
    """Return the response of the overview page of a series."""
    return client.get(reverse('series_overview',
                              kwargs={'series_id': series.id}))


def test_overview_shows_the_record_with_the_data_of_its_issue(client,
                                                              catalog):
    """The Cover and Main Story Overview of the second series has the
    row of the record, with the cover, price, pages, dates, cover
    sequence and longest story of the indexed issue."""
    page = _read(_overview(client, catalog.second))

    row = _row(page, 'The Long Story')
    assert '#34' in row['Issue']
    assert '300 ITL / 98 pages' in row['Issue']
    assert row['Publication Date'] == 'gennaio 1966'
    assert row['On-sale'] == '1965-12-28'
    covers = [_path(href) for href, _ in page.links]
    assert catalog.base_cover.get_absolute_url() in covers
    # the credits of the cover sequence are a table in the cell
    catalog.base.story_set.filter(sequence_number=0).update(
        pencils='The Cover Penciller')
    page = _read(_overview(client, catalog.second))
    assert 'The Cover Penciller' in page.text


@pytest.mark.parametrize('order, expected', [
    ('publication_date', ['#34', '#12', '#13']),
    ('-publication_date', ['#13', '#12', '#34']),
    ('on_sale_date', ['#34', '#12', '#13']),
])
def test_overview_orders_the_record_by_the_dates_of_its_issue(
        client, catalog, order, expected):
    """The columns of the dates order the record by what they print."""
    Issue.objects.filter(id=catalog.base.id).update(
        key_date='1965-10-00', on_sale_date='1965-09-20')
    Issue.objects.filter(id=catalog.twelve.id).update(
        on_sale_date='1965-10-20')
    Issue.objects.filter(id=catalog.thirteen.id).update(
        on_sale_date='1965-11-20')

    response = client.get(reverse(
        'series_overview', kwargs={'series_id': catalog.second.id}),
        {'sort': order})

    page = _read(response)
    assert [text for _, text in page.links
            if text in ('#12', '#13', '#34')] == expected


@pytest.mark.parametrize('order, expected', [
    ('publication_date', ['#12', '#13', '#34']),
    ('-publication_date', ['#34', '#13', '#12']),
    ('on_sale_date', ['#12', '#13', '#34']),
    ('-on_sale_date', ['#34', '#13', '#12']),
])
def test_overview_orders_equal_dates_by_place(
        client, catalog, order, expected):
    """Issues of one date stay in the order of the series, reversed when
    the column is, and the record stands at its own place."""
    Issue.objects.filter(id__in=[
        catalog.base.id, catalog.twelve.id, catalog.thirteen.id]).update(
        key_date='1965-10-00', on_sale_date='1965-09-20')

    response = client.get(reverse(
        'series_overview', kwargs={'series_id': catalog.second.id}),
        {'sort': order})

    page = _read(response)
    assert [text for _, text in page.links
            if text in ('#12', '#13', '#34')] == expected


@pytest.mark.parametrize('method, is_descending, last', [
    ('order_publication_date', False, 'id'),
    ('order_publication_date', True, '-id'),
    ('order_on_sale_date', False, 'id'),
    ('order_on_sale_date', True, '-id'),
])
def test_date_order_of_the_overview_ends_with_the_id(
        catalog, method, is_descending, last):
    """Orders are unique (the maintainer, #873: order_by(..., 'id')).
    The issue lists of a feature, a character or a code number hold
    issues of several series, and two series can have the same sort
    name: two issues with the same dates, the same sort name and the same
    place keep one order, that of their ids, reversed when the column
    is."""
    from apps.gcd.models.cover import CoverIssueStoryTable
    other = _series(catalog.publisher, 'Other Series', 1965, 1966, 1)
    Series.objects.filter(id=other.id).update(sort_name='Second Series')
    same = Issue.objects.create(
        series=other, number='12', sort_code=catalog.twelve.sort_code,
        publication_date='novembre 1965', key_date='1965-11-00')
    issues = Issue.objects.filter(id__in=[catalog.twelve.id, same.id])
    table = CoverIssueStoryTable(issues)

    ordered, done = getattr(table, method)(issues, is_descending)

    assert done
    assert ordered.query.order_by[-1] == last
    ids = sorted([catalog.twelve.id, same.id], reverse=is_descending)
    assert [issue.id for issue in ordered] == ids


@pytest.mark.parametrize('order, expected', [
    ('publication_date', ['#11', '#12', '#13', '#34']),
    ('-publication_date', ['#34', '#13', '#12', '#11']),
    ('on_sale_date', ['#11', '#12', '#13', '#34']),
    ('-on_sale_date', ['#34', '#13', '#12', '#11']),
])
def test_overview_orders_equal_dates_by_place_not_by_id(
        client, catalog, order, expected):
    """An issue added later at an earlier place (#11, entered after the
    others, so with the highest id) stands at its place among the issues
    of the same date, as in the series, not at the end."""
    eleven = Issue.objects.create(
        series=catalog.second, number='11', sort_code=11,
        publication_date='ottobre 1965', key_date='1965-10-00')
    Issue.objects.filter(id__in=[
        catalog.base.id, catalog.twelve.id, catalog.thirteen.id,
        eleven.id]).update(key_date='1965-10-00',
                           on_sale_date='1965-09-20')

    response = client.get(reverse(
        'series_overview', kwargs={'series_id': catalog.second.id}),
        {'sort': order})

    page = _read(response)
    assert [text for _, text in page.links
            if text in ('#11', '#12', '#13', '#34')] == expected


@pytest.mark.parametrize('method', ['order_publication_date',
                                    'order_on_sale_date'])
def test_date_order_of_issues_of_two_series_follows_the_series_name(
        catalog, method):
    """The issue lists of a feature, a character or a code number hold
    issues of several series: on the same dates, the issues of a series
    whose name sorts first come first, whatever their places and the
    order in which they were entered."""
    from apps.gcd.models.cover import CoverIssueStoryTable
    later = _series(catalog.publisher, 'Zeta Series', 1965, 1966, 1)
    earlier = _series(catalog.publisher, 'Alpha Series', 1965, 1966, 1)
    # entered first and at an earlier place, in the series that sorts last
    of_later = Issue.objects.create(
        series=later, number='1', sort_code=1,
        publication_date='novembre 1965', key_date='1965-11-00',
        on_sale_date='1965-10-20')
    of_earlier = Issue.objects.create(
        series=earlier, number='5', sort_code=5,
        publication_date='novembre 1965', key_date='1965-11-00',
        on_sale_date='1965-10-20')
    issues = Issue.objects.filter(id__in=[of_later.id, of_earlier.id])
    table = CoverIssueStoryTable(issues)

    ordered, done = getattr(table, method)(issues, False)

    assert done
    assert [issue.id for issue in ordered] == [of_earlier.id, of_later.id]


@pytest.mark.parametrize('order, expected', [
    ('publication_date', ['#13', '#34', '#12']),
    ('-publication_date', ['#34', '#13', '#12']),
    ('on_sale_date', ['#34', '#13', '#12']),
    ('-on_sale_date', ['#13', '#34', '#12']),
])
def test_overview_orders_each_date_on_its_own(client, catalog, order,
                                              expected):
    """The two dates give two orders; 12, without a date, is last in
    both, up and down."""
    for issue, key_date, on_sale_date in (
            (catalog.twelve, '', ''),
            (catalog.thirteen, '1965-10-00', '1965-12-20'),
            (catalog.base, '1965-11-00', '1965-09-20')):
        Issue.objects.filter(id=issue.id).update(
            key_date=key_date, on_sale_date=on_sale_date)

    response = client.get(reverse(
        'series_overview', kwargs={'series_id': catalog.second.id}),
        {'sort': order})

    page = _read(response)
    assert [text for _, text in page.links
            if text in ('#12', '#13', '#34')] == expected


@pytest.mark.parametrize('order, expected', [
    ('on_sale_date', ['#34', '#13', '#12']),
    ('-on_sale_date', ['#12', '#13', '#34']),
])
def test_overview_orders_one_on_sale_date_by_key_date(client, catalog,
                                                      order, expected):
    """Issues on sale on the same day are in the order of their key
    dates, not of their places."""
    for issue, key_date in ((catalog.twelve, '1965-12-00'),
                            (catalog.thirteen, '1965-11-00'),
                            (catalog.base, '1965-10-00')):
        Issue.objects.filter(id=issue.id).update(
            key_date=key_date, on_sale_date='1965-09-20')

    response = client.get(reverse(
        'series_overview', kwargs={'series_id': catalog.second.id}),
        {'sort': order})

    page = _read(response)
    assert [text for _, text in page.links
            if text in ('#12', '#13', '#34')] == expected


def test_overview_leaves_out_a_variant(client, catalog):
    """A variant whose base is in another series stays out of the
    overview, as before."""
    Issue.objects.filter(id=catalog.record.id).update(relation_type=VARIANT)

    page = _read(_overview(client, catalog.second))

    assert '#13' in page.text
    assert '#34' not in page.text


def test_overview_queries_do_not_grow_with_the_records(client, catalog):
    """The overview runs as many queries with four records as with one."""
    url = reverse('series_overview',
                  kwargs={'series_id': catalog.second.id})
    _counted(client, url)
    one, page = _counted(client, url)
    assert '#34' in page.text
    for number in range(2, 5):
        base = Issue.objects.create(series=catalog.base_series,
                                    number=str(number), sort_code=number)
        Cover.objects.create(issue=base)
        _story(base, 'cover', 'Cover %d' % number, 0, 1)
        _story(base, 'comic story', 'Story %d' % number, 1, 20)
        Issue.objects.create(
            series=catalog.second, number='4%d' % number,
            sort_code=20 + number, variant_of=base, variant_cover_status=3,
            relation_type=ALSO_KNOWN_AS)

    four, page = _counted(client, url)

    assert 'Story 4' in page.text
    assert four == one


def test_preview_window_of_a_record_shows_its_issue(client, catalog):
    """The preview button of a row with the record opens the indexed
    issue: its page, its sequences and its cover."""
    response = client.get(reverse('show_issue_modal',
                                  kwargs={'issue_id': catalog.record.id}))

    page = _read(response)
    assert 'The Long Story' in page.text
    expected = _read(client.get(reverse(
        'show_issue_modal', kwargs={'issue_id': catalog.base.id})))
    assert page.text == expected.text
    assert page.links == expected.links


def test_timeline_asks_no_data_of_the_record(client, catalog):
    """In the Monthly Timeline the row of the record has no "?": nothing
    is missing there. An issue without data keeps its "?"."""
    page = _read(client.get(reverse(
        'series_timeline', kwargs={'series_id': catalog.second.id})))

    record = _row(page, '34')
    assert record['Number'] == '34'
    assert '?' not in record.values()
    assert _row(page, '13')['Indicia Publisher'] == '?'


def test_timeline_cells_of_the_record_are_empty(client, catalog):
    """The columns that a series opens for the data of its issues have a
    "?" for 13, whose data is missing, and nothing for the record."""
    Series.objects.filter(id=catalog.second.id).update(
        has_issue_title=True, has_indicia_frequency=True, has_isbn=True,
        has_barcode=True, has_rating=True)
    Issue.objects.filter(id=catalog.twelve.id).update(
        title='The Title', indicia_frequency='monthly', isbn='8869610002',
        barcode='977112200000', rating='Teen',
        indicia_publisher=IndiciaPublisher.objects.create(
            name='Test Publisher Inc.', parent=catalog.publisher,
            country=catalog.publisher.country))
    catalog.twelve.brand_emblem.add(Brand.objects.create(
        name='Test Brand', year_began=1960))

    page = _read(client.get(reverse(
        'series_timeline', kwargs={'series_id': catalog.second.id})))

    twelve, thirteen, record = [
        _row(page, number) for number in ('12', '13', '34')]
    opened = [name for name, cell in thirteen.items() if cell == '?']
    assert len(opened) == 7
    assert '?' not in twelve.values()
    assert [record[name] for name in opened] == [''] * 7


def test_gallery_shows_the_cover_once_at_the_indexed_issue(client, catalog):
    """A cover is counted and shown once, in the series of the indexed
    issue: the gallery of the second series holds its own covers."""
    second = _read(client.get(reverse(
        'series_covers', kwargs={'series_id': catalog.second.id})))
    base = _read(client.get(reverse(
        'series_covers', kwargs={'series_id': catalog.base_series.id})))

    assert '1 cover for 3 issues available' in second.text
    address = catalog.base_cover.get_absolute_url()
    assert address not in [_path(href) for href, _ in second.links]
    assert address in [_path(href) for href, _ in base.links]
