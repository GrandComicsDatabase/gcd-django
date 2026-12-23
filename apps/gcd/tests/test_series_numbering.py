# -*- coding: utf-8 -*-
"""Tests of the page of a numbering across Series Bonds.

Series.numbering_order follows the Series Bonds whose numbering
continues (types 1 to 5) from the first issue of a series; the page
series/<id>/numbering/ lists those issues and is linked from the
Tracking box of the series page.
"""

import csv
import re

import pytest
from django.contrib.auth.models import User
from django.db import connection, reset_queries
from django.db.models import F
from django.db.models.signals import post_init
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, SeriesBond, \
                            SeriesBondType
from apps.gcd.templatetags.display import show_series_tracking
from apps.stddata.models import Country, Language

MINOR, MAJOR, PUBLISHER, SUBNUMBERING, MERGE_NUMBERING = 1, 2, 3, 4, 5
MERGE, REBOOT = 6, 7
# the values of a filter on the id of the issues, in the SQL of a query
ID_LISTS = re.compile(r'gcd_issue\W*\.\W*id\W* IN \(([^)]*)\)')


@pytest.fixture
def make_series(db):
    """Return a function that adds a series with the given issues."""
    # the fixture of the bond types stops at merge
    SeriesBondType.objects.get_or_create(
        id=REBOOT, defaults={'name': 'reboot', 'description': 'Reboot'})
    country = Country.objects.get_or_create(
        id=913, defaults={'code': 'r3', 'name': 'Testland N'})[0]
    language = Language.objects.get_or_create(
        id=913, defaults={'code': 'r3', 'name': 'Testish N'})[0]
    publisher = Publisher.objects.create(name='Numbering Publisher',
                                         country=country, year_began=1990)

    def make(name, numbers):
        series = Series.objects.create(
            name=name, sort_name=name, year_began=1990, country=country,
            language=language, publisher=publisher,
            is_comics_publication=True, has_gallery=False,
            publication_dates='1990')
        for sort_code, number in enumerate(numbers):
            Issue.objects.create(number=number, series=series,
                                 sort_code=sort_code,
                                 key_date='1990-%02d-00' % (sort_code + 1),
                                 publication_date='1990')
        series.set_first_last_issues()
        return series
    return make


def _issue(series, number):
    """Return the issue of the series with that number."""
    return series.issue_set.get(number=number)


def _bond(origin, target, bond_type, origin_issue=None, target_issue=None,
          notes=''):
    """Add a Series Bond of the type, with the issues named by number."""
    return SeriesBond.objects.create(
        origin=origin, target=target, bond_type_id=bond_type, notes=notes,
        origin_issue=origin_issue and _issue(origin, origin_issue),
        target_issue=target_issue and _issue(target, target_issue))


def _numbering(series):
    """Return every issue of the numbering, read as the export does."""
    ids, bonds, shows_title, series_ids = series.numbering_order()
    return Series.load_numbering_issues(ids, bonds, series_ids)


def _rows(series):
    """Return the numbering of the series as 'series name number' rows."""
    return ['%s %s' % (issue.series.name, issue.number)
            for issue in _numbering(series)]


def test_types_one_to_five_are_followed(make_series):
    """Each numbering type leads to the next series, from its end."""
    names = ['A', 'B', 'C', 'D', 'E', 'F']
    chain = [make_series(name, ['%s1' % name, '%s2' % name])
             for name in names]
    for origin, target, bond_type in zip(
      chain, chain[1:],
      (MINOR, MAJOR, PUBLISHER, MERGE_NUMBERING, SUBNUMBERING)):
        _bond(origin, target, bond_type)

    assert _rows(chain[0]) == ['%s %s%d' % (name, name, number)
                               for name in names for number in (1, 2)]
    # from a series in the middle the numbering goes on, not back
    assert _rows(chain[3]) == ['%s %s%d' % (name, name, number)
                               for name in names[3:] for number in (1, 2)]


@pytest.mark.parametrize('bond_type', (MERGE, REBOOT))
def test_merge_and_reboot_are_not_followed(make_series, bond_type):
    """A merge or a reboot does not continue the numbering."""
    first = make_series('A', ['1', '2'])
    second = make_series('B', ['1'])
    _bond(first, second, bond_type)

    assert _rows(first) == ['A 1', 'A 2']


def test_bond_from_an_issue_in_the_middle(make_series):
    """The stretch ends with the issue the bond leaves from."""
    first = make_series('A', ['1', '2', '3', '4'])
    second = make_series('B', ['3', '4'])
    _bond(first, second, MINOR, origin_issue='2')

    assert _rows(first) == ['A 1', 'A 2', 'B 3', 'B 4']


def test_bond_to_an_issue_in_the_middle(make_series):
    """A numbering bond to a later issue starts the stretch there."""
    first = make_series('A', ['1', '2'])
    second = make_series('B', ['1', '2', '3', '4'])
    _bond(first, second, PUBLISHER, target_issue='3')

    assert _rows(first) == ['A 1', 'A 2', 'B 3', 'B 4']


def test_page_series_does_not_stop_at_an_arrival(make_series):
    """T1: a bond arriving in the page series does not end it."""
    series = make_series('S', ['1', '2', '3', '4', '5'])
    other = make_series('X', ['1'])
    _bond(other, series, PUBLISHER, target_issue='3')

    assert _rows(series) == ['S 1', 'S 2', 'S 3', 'S 4', 'S 5']


def test_numbering_bond_ends_the_stretch(make_series):
    """T2: the stretch ends with the issue a numbering bond leaves."""
    series = make_series('S', ['1', '2', '3', '4', '5'])
    target = make_series('T', ['1', '2', '3', '4', '5'])
    bond = _bond(series, target, MINOR, origin_issue='3', target_issue='4')

    issues = _numbering(series)

    assert _rows(series) == ['S 1', 'S 2', 'S 3', 'T 4', 'T 5']
    assert issues[3].numbering_bond == bond
    # S 4 and S 5 come only with a bond back to S 4
    _bond(target, series, MINOR, target_issue='4')
    assert _rows(series) == ['S 1', 'S 2', 'S 3', 'T 4', 'T 5', 'S 4',
                             'S 5']


def test_reached_stretch_does_not_stop_at_an_arrival(make_series):
    """T3: a stretch reached by a numbering bond runs to the end."""
    first = make_series('A', ['1'])
    target = make_series('T', ['5', '6', '7', '8', '9'])
    other = make_series('X', ['1'])
    _bond(first, target, PUBLISHER, target_issue='6')
    _bond(other, target, SUBNUMBERING, target_issue='8')

    assert _rows(first) == ['A 1', 'T 6', 'T 7', 'T 8', 'T 9']


@pytest.mark.parametrize('reached', (False, True))
def test_subnumbering_bonds_leaving_follow_the_stretch(make_series,
                                                       reached):
    """
    T4: subnumbering bonds leaving a stretch do not end it; they are
    followed after it, also when a numbering bond reached the stretch.
    """
    before = make_series('R', ['1'])
    series = make_series('S', ['1', '2', '3', '4', '5'])
    first_branch = make_series('U', ['3', '4'])
    second_branch = make_series('V', ['1'])
    _bond(before, series, PUBLISHER)
    to_u = _bond(series, first_branch, SUBNUMBERING, origin_issue='2',
                 target_issue='3')
    to_v = _bond(series, second_branch, SUBNUMBERING, origin_issue='4')

    issues = _numbering(before if reached else series)

    rows = ['S 1', 'S 2', 'S 3', 'S 4', 'S 5', 'U 3', 'U 4', 'V 1']
    if reached:
        rows.insert(0, 'R 1')
    assert ['%s %s' % (issue.series.name, issue.number)
            for issue in issues] == rows
    assert issues[-3].numbering_bond == to_u
    assert issues[-1].numbering_bond == to_v


def test_subnumbering_at_the_first_issue_ends_at_a_bond(make_series):
    """T5: subnumbering from the first issue ends where a bond leaves."""
    first = make_series('A', ['1'])
    reached = make_series('U', ['1', '2', '3'])
    after = make_series('W', ['1'])
    _bond(first, reached, SUBNUMBERING)
    _bond(reached, after, SUBNUMBERING, origin_issue='2')

    assert _rows(first) == ['A 1', 'U 1', 'U 2', 'W 1']


def test_subnumbering_at_the_first_issue_ends_at_an_arrival(make_series):
    """T6: subnumbering from the first issue ends before an arrival."""
    first = make_series('A', ['1'])
    reached = make_series('U', ['1', '2', '3'])
    other = make_series('X', ['1'])
    after = make_series('Y', ['1'])
    _bond(first, reached, SUBNUMBERING)
    _bond(other, reached, PUBLISHER, target_issue='2')
    # not reached: it leaves from the last issue of U
    _bond(reached, after, MINOR)

    assert _rows(first) == ['A 1', 'U 1']


def test_subnumbering_in_the_middle_gives_one_issue(make_series):
    """
    T7: a subnumbering bond to a later issue gives that issue only, then
    the bonds leaving from it.
    """
    first = make_series('A', ['1'])
    container = make_series('C', ['1', '2', '3', '4', '5'])
    after = make_series('D', ['1'])
    later = make_series('E', ['1'])
    _bond(first, container, SUBNUMBERING, target_issue='3')
    _bond(container, after, PUBLISHER, origin_issue='3')
    _bond(container, later, SUBNUMBERING, origin_issue='5')

    assert _rows(first) == ['A 1', 'C 3', 'D 1']


@pytest.mark.parametrize('named', ('other series', 'variant'))
def test_issue_not_of_the_series_counts_as_not_named(make_series, named):
    """T8: a bond naming an issue not of its series leaves from the end."""
    first = make_series('A', ['1', '2', '3'])
    second = make_series('B', ['1'])
    if named == 'variant':
        origin_issue = Issue.objects.create(
            number='1', series=first, sort_code=10,
            variant_of=_issue(first, '1'), variant_name='Variant')
    else:
        origin_issue = _issue(second, '1')
    SeriesBond.objects.create(origin=first, target=second,
                              bond_type_id=MINOR, origin_issue=origin_issue)

    assert _rows(first) == ['A 1', 'A 2', 'A 3', 'B 1']


def test_subnumbering_to_the_first_issue_continues(make_series):
    """A subnumbering bond to the first issue gives its whole series."""
    first = make_series('A', ['1'])
    second = make_series('B', ['1 (2)', '2 (3)'])
    _bond(first, second, SUBNUMBERING, target_issue='1 (2)')

    assert _rows(first) == ['A 1', 'B 1 (2)', 'B 2 (3)']


def test_every_bond_leaving_the_same_issue_is_followed(make_series):
    """T9: bonds leaving the same issue are followed by id."""
    first = make_series('A', ['1'])
    second = make_series('B', ['2'])
    third = make_series('C', ['2'])
    _bond(first, second, SUBNUMBERING)
    _bond(first, third, SUBNUMBERING)

    assert _rows(first) == ['A 1', 'B 2', 'C 2']


def test_loop_lists_each_issue_once(make_series):
    """T10: bonds that lead back to a series already listed end there."""
    first = make_series('A', ['1', '2'])
    second = make_series('B', ['3'])
    _bond(first, second, MINOR)
    _bond(second, first, MINOR)

    assert _rows(first) == ['A 1', 'A 2', 'B 3']
    assert _rows(second) == ['B 3', 'A 1', 'A 2']


def test_bond_back_into_the_middle_lists_no_issue_twice(make_series):
    """
    A bond that leads back into the middle of a series already listed
    ends there: an issue already given ends its stretch, so the issues
    from the arrival on are not listed a second time.
    """
    first = make_series('A', ['1', '2', '3'])
    second = make_series('B', ['4', '5'])
    _bond(first, second, MINOR)
    _bond(second, first, MINOR, target_issue='2')

    assert _rows(first) == ['A 1', 'A 2', 'A 3', 'B 4', 'B 5']


def test_series_without_issues_leads_on(make_series):
    """A series without base issues gives none; its bonds are followed."""
    first = make_series('A', ['1'])
    empty = make_series('E', [])
    second = make_series('B', ['1', '2'])
    _bond(first, empty, MINOR)
    reached = _bond(empty, second, MINOR, target_issue='2')

    rows = _numbering(empty)

    assert _rows(empty) == ['B 2']
    assert rows[0].numbering_bond == reached
    assert _rows(first) == ['A 1', 'B 2']


def test_variants_and_deleted_issues_are_not_listed(make_series):
    """A variant is not listed beside its base issue."""
    first = make_series('A', ['1'])
    second = make_series('B', ['1', '2', '3'])
    _bond(first, second, PUBLISHER, target_issue='2')
    base = _issue(second, '2')
    Issue.objects.create(number='2', series=second, sort_code=10,
                         variant_of=base, variant_name='Variant')
    Issue.objects.filter(series=second, number='3').update(deleted=True)

    rows = _numbering(first)

    assert [issue.id for issue in rows] == [_issue(first, '1').id, base.id]


def _variant(series, base, variant_name, sort_code):
    """Add a variant of the issue base to the series."""
    return Issue.objects.create(
        number=base.number, series=series, sort_code=sort_code,
        variant_of=base, variant_name=variant_name,
        publication_date='1998')


def _exported(client, series, *columns):
    """Return these columns of the rows of the CSV export of the page."""
    client.force_login(User.objects.get_or_create(
      username='numbering_exporter')[0])
    page = _page(client, series, _export='csv').content.decode()
    head, *rows = csv.reader(page.splitlines())
    return [tuple(row[head.index(column)] for column in columns)
            for row in rows]


def test_variant_of_another_series_is_listed(client, make_series):
    """
    A later printing in its own series, whose base issue is in another
    series, is the only record of that number in its series: the page and
    the export list it, with its variant name. A base issue shows its
    number only, also when it has a variant name.
    """
    base = make_series('First Printing', ['6'])
    first = make_series('Pocket', ['4', '5'])
    second = make_series('Pocket Next', ['7'])
    variant = _variant(first, _issue(base, '6'), 'Print <2>', 5)
    _variant(first, _issue(first, '4'), 'Gold', 6)
    first.issue_set.filter(number='5').update(variant_name='Direct')
    _bond(first, second, PUBLISHER)

    assert _rows(first) == ['Pocket 4', 'Pocket 5', 'Pocket 6',
                            'Pocket Next 7']
    page = _page(client, first).content.decode()
    assert '<a href="%s">6 [Print &lt;2&gt;]</a>' % (
      variant.get_absolute_url()) in page
    assert _exported(client, first, 'Issue') == [
      ('4',), ('5',), ('6 [Print <2>]',), ('7',)]


def test_bond_names_a_variant_of_another_series(make_series):
    """A bond leaves from and arrives at such a variant."""
    base = make_series('First Printing', ['1', '2'])
    first = make_series('A', ['4', '5'])
    second = make_series('B', ['7', '8'])
    first.issue_set.update(sort_code=F('sort_code') + 5)
    SeriesBond.objects.create(
      origin=first, target=second, bond_type_id=PUBLISHER,
      origin_issue=_variant(first, _issue(base, '1'), 'Reprint', 0),
      target_issue=_variant(second, _issue(base, '2'), 'Reprint', 10))

    assert _rows(first) == ['A 1', 'B 2']


def test_page_shows_the_volume_with_the_number(client, make_series):
    """
    An issue with "Display Volume with Issue Number" shows its volume, as
    the bond line does: without it the numbers that start again with each
    volume cannot be told apart. The title stays in its own column, and
    "[nn]" shows as entered.
    """
    series = make_series('V', ['1', '2', '1', '3', '[nn]'])
    series.has_issue_title = True
    series.save()
    for issue, volume, shown, not_printed in zip(
      series.issue_set.order_by('sort_code'), '11223',
      (True, True, True, False, False), (False, False, True, False, False)):
        Issue.objects.filter(id=issue.id).update(
          volume=volume, display_volume_with_number=shown,
          volume_not_printed=not_printed, title='Title')
    expected = ['v1#1', 'v1#2', '[v2]#1', '3', '[nn]']

    page = _page(client, series).content.decode()

    assert re.findall(r'<a href="/issue/\d+/">(.*?)</a>', page) == expected
    assert _exported(client, series, 'Issue', 'Title') == [
      (number, 'Title') for number in expected]


def test_bond_line_names_the_issue_with_its_volume(make_series):
    """
    The bond line names the issue it leaves from with its volume when
    the issue has "Display Volume with Issue Number": the numbers start
    again with each volume, so "#2" alone does not say which issue it
    is (wiki Display_Volume_with_Issue_Number, rule 1).
    """
    series = make_series('V', ['1', '2', '1', '2'])
    for issue, volume in zip(series.issue_set.order_by('sort_code'), '1122'):
        Issue.objects.filter(id=issue.id).update(
          volume=volume, display_volume_with_number=True)
    SeriesBond.objects.create(
      origin=series, target=make_series('W', ['3']), bond_type_id=MINOR,
      origin_issue=series.issue_set.get(sort_code=1))

    assert 'continues after #v1#2 in ' in show_series_tracking(series)


def test_each_row_links_to_its_series(client, make_series):
    """
    The Series column of each row of the page links to the page of the
    series of that issue, so that the reader can open each series of
    the numbering from its rows.
    """
    first = make_series('A', ['1', '2'])
    second = make_series('B', ['3'])
    _bond(first, second, MINOR)

    page = _page(client, first).content.decode()

    # the first cell of each row; the bond line spans all the columns
    cells = re.findall(r'<tr[^>]*>\s*<td(?![^>]*colspan)[^>]*>(.*?)</td>',
                       page, re.S)
    links = [first.full_name_with_link()] * 2 + [second.full_name_with_link()]
    assert [cell.strip() for cell in cells] == links


def test_tracking_box_is_unchanged(make_series):
    """The Tracking box keeps its lines for each kind of bond."""
    series = make_series('S', ['1', '2', '3'])
    before = make_series('X', ['1'])
    after = make_series('Y', ['1'])
    merged = make_series('Z', ['1'])
    rebooted = make_series('W', ['1', '2'])
    _bond(before, series, MINOR, notes='First & <b>')
    _bond(series, after, SUBNUMBERING, origin_issue='2', target_issue='1')
    _bond(series, merged, MERGE)
    _bond(series, rebooted, REBOOT)
    blank = '<dl></dl>'

    assert show_series_tracking(series) == ''.join([
      '<li> numbering continues from %s' % before.full_name_with_link(),
      '<dl class="bond_notes"><dt>Note:</dt>'
      '<dd>First &amp; &lt;b&gt;</dd></dl>',
      '<li> subnumbering continues after #2 with %s'
      % _issue(after, '1').full_name_with_link(), blank,
      '<li> merges into %s' % merged.full_name_with_link(), blank,
      '<li> reboots in %s' % rebooted.full_name_with_link(), blank])


TITLE = 'Tout pour <la> & "co"'
ESCAPED_TITLE = 'Tout pour &lt;la&gt; &amp; &quot;co&quot;'


@pytest.fixture
def titled_bond(make_series):
    """
    Return two series T and U whose issues 2 have a title of markup
    characters, as real titles have them (issue 2530398 'Tout pour
    <la>'), and a numbering bond from issue 2 of T to issue 2 of U. Each
    bond line names the issue of its own series by number and title,
    because issue 2 is neither the last of T nor the first of U.
    """
    pair = []
    for name in 'TU':
        series = make_series(name, ['1', '2', '3'])
        series.has_issue_title = True
        series.save()
        Issue.objects.filter(id=_issue(series, '2').id).update(title=TITLE)
        pair.append(series)
    _bond(pair[0], pair[1], MINOR, origin_issue='2', target_issue='2')
    return pair


def _unescaped_or_twice(html):
    """Say whether the title is in the HTML raw or escaped twice."""
    return '<la>' in html or '&amp;lt;' in html or '&amp;quot;' in html


def test_tracking_box_escapes_the_issue_it_leaves_from(titled_bond):
    """
    The Tracking box of the origin series shows the number and title of
    the issue the bond leaves from as text, escaped once, as
    full_name_with_link shows the issue it arrives at.
    """
    line = show_series_tracking(titled_bond[0])

    assert 'after #2 - %s with ' % ESCAPED_TITLE in line
    assert not _unescaped_or_twice(line)


def test_tracking_box_escapes_the_issue_it_arrives_at(titled_bond):
    """
    The Tracking box of the target series shows the number and title of
    the issue the bond arrives at as text, escaped once (real case: bond
    90, issue '#4 - Aghora & The Last Metabaron').
    """
    line = show_series_tracking(titled_bond[1])

    assert 'continues with #2 - %s from ' % ESCAPED_TITLE in line
    assert not _unescaped_or_twice(line)


def test_page_escapes_the_issue_it_leaves_from(client, titled_bond):
    """
    The page of the numbering shows the bond line with the number and
    title of the issue it leaves from as text, escaped once.
    """
    page = _page(client, titled_bond[0]).content.decode()

    assert 'after #2 - %s with ' % ESCAPED_TITLE in page
    assert not _unescaped_or_twice(page)


def test_page_lists_the_numbering(client, make_series):
    """The page shows each issue as written, after the bond to it."""
    first = make_series('Albo', ['1', '2'])
    second = make_series('Nuova Serie', ['1 (3)', '2 (4)'])
    _bond(first, second, SUBNUMBERING, target_issue='1 (3)',
          notes='Collana n. 3')

    response = client.get(reverse('series_numbering',
                                  kwargs={'series_id': first.id}))

    assert response.status_code == 200
    page = response.content.decode()
    assert 'Issues along the Series Bonds from Albo' in page
    left, arrived = _issue(first, '2'), _issue(second, '1 (3)')
    line = ('subnumbering continues with %s<dl class="bond_notes">'
            '<dt>Note:</dt><dd>Collana n. 3</dd></dl>'
            % arrived.full_name_with_link())
    links = ['<a href="%s">%s</a>' % (issue.get_absolute_url(), issue.number)
             for issue in (left, arrived)]
    # the line of the bond stands between the issues it joins
    assert page.find(links[0]) < page.find(line) < page.find(links[1])
    assert page.count('subnumbering continues') == 1


def test_page_of_a_missing_series(db, client):
    """A series that does not exist gives a 404."""
    response = client.get(reverse('series_numbering',
                                  kwargs={'series_id': 999999999}))

    assert response.status_code == 404


def test_export_of_the_page(client, make_series):
    """The shown rows export; the raw export is not offered."""
    first = make_series('A', ['1'])
    second = make_series('B', ['2'])
    _bond(first, second, MINOR)
    url = reverse('series_numbering', kwargs={'series_id': first.id})
    client.force_login(User.objects.create_user('numbering_exporter'))

    page = client.get(url)
    shown = client.get(url, {'_export': 'csv'})

    assert '_export=csv' in page.content.decode()
    assert '_export=db_csv' not in page.content.decode()
    assert shown.status_code == 200
    # a header and the two issues, each number as entered
    exported = list(csv.reader(shown.content.decode().splitlines()))
    issue = exported[0].index('Issue')
    assert [row[issue] for row in exported[1:]] == ['1', '2']


def test_tracking_links_to_the_page(client, make_series):
    """Only a series whose numbering continues links to the page."""
    first = make_series('A', ['1'])
    second = make_series('B', ['2'])
    third = make_series('C', ['1'])
    _bond(first, second, MINOR)
    _bond(second, third, REBOOT)
    url = reverse('series_numbering', kwargs={'series_id': first.id})

    page = client.get(first.get_absolute_url()).content.decode()

    assert 'href="%s"' % url in page
    assert client.get(url).status_code == 200
    # the target of the bond, with a reboot only, has no link
    page = client.get(second.get_absolute_url()).content.decode()
    assert 'Tracking' in page
    assert 'numbering/' not in page


def test_tracking_to_itself_does_not_link(client, make_series):
    """
    A series whose only numbering bond goes to itself has no link.

    Its numbering does not continue in another series (wiki Tracking
    (Series Bond): "Numbering continuation from one series to
    another"), so the page would list only its own issues. Real case:
    bond 6477 of series 79247, left by an issue that moved.
    """
    series = make_series('A', ['1', '2'])
    _bond(series, series, MINOR, target_issue='2')
    url = reverse('series_numbering', kwargs={'series_id': series.id})

    page = client.get(series.get_absolute_url()).content.decode()

    # the bond still shows in the Tracking box, only the link goes
    assert 'Tracking' in page
    assert 'href="%s"' % url not in page


def test_tracking_to_itself_and_on_links(client, make_series):
    """
    A bond to itself does not take the link from a real continuation.

    The series has a numbering bond to itself and one to another
    series. Its numbering continues in the other series (wiki Tracking
    (Series Bond): "Numbering continuation from one series to
    another"), so the link stays.
    """
    series = make_series('A', ['1', '2'])
    other = make_series('B', ['3'])
    _bond(series, series, MINOR, target_issue='2')
    _bond(series, other, MINOR)
    url = reverse('series_numbering', kwargs={'series_id': series.id})

    page = client.get(series.get_absolute_url()).content.decode()

    assert 'href="%s"' % url in page


def _page_queries(client, series):
    """Return the number of queries of the page of the numbering."""
    url = reverse('series_numbering', kwargs={'series_id': series.id})
    # the log holds a limited number of queries: start it empty
    reset_queries()
    with CaptureQueriesContext(connection) as context:
        response = client.get(url)
    assert response.status_code == 200
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_chain(client, make_series):
    """A chain of 6 series and 30 issues runs the queries of 2 and 2."""
    short = [make_series('S%d' % index, ['1']) for index in range(2)]
    _bond(short[0], short[1], MINOR)
    long = [make_series('L%d' % index, [str(n) for n in range(5)])
            for index in range(6)]
    for origin, target, bond_type in zip(
      long, long[1:],
      (MINOR, MAJOR, PUBLISHER, SUBNUMBERING, MERGE_NUMBERING)):
        _bond(origin, target, bond_type)
    # the first page also fills the caches of the site
    _page_queries(client, short[0])

    short_queries = _page_queries(client, short[0])
    long_queries = _page_queries(client, long[0])

    assert len(_numbering(long[0])) == 30
    assert long_queries == short_queries


def test_queries_do_not_grow_with_volumes_and_variants(client,
                                                       make_series):
    """The volumes and the variant names are read with their issues."""
    base = make_series('First Printing', ['7', '8'])
    plain = make_series('A', ['1', '2'])
    full = make_series('B', ['1', '2'])
    full.issue_set.update(volume='3', display_volume_with_number=True)
    for sort_code, number in enumerate(['7', '8'], start=5):
        _variant(full, _issue(base, number), 'Reprint', sort_code)
    # the first page also fills the caches of the site
    _page_queries(client, plain)

    plain_queries = _page_queries(client, plain)
    full_queries = _page_queries(client, full)

    page = _page(client, full).content.decode()
    assert re.findall(r'<a href="/issue/\d+/">(.*?)</a>', page) == [
      'v3#1', 'v3#2', '7 [Reprint]', '8 [Reprint]']
    assert full_queries == plain_queries


def _chain_of_two(make_series, first_count, second_count, **bond):
    """Add series A and B with numbered issues and a MINOR bond A -> B."""
    first = make_series('A', ['A%d' % n for n in range(1, first_count + 1)])
    second = make_series('B', ['B%d' % n
                               for n in range(1, second_count + 1)])
    return first, second, _bond(first, second, MINOR, **bond)


def _page(client, series, **params):
    """Return the response of the page of the numbering of the series."""
    response = client.get(reverse('series_numbering',
                                  kwargs={'series_id': series.id}), params)
    assert response.status_code == 200
    return response


def test_page_builds_only_the_issues_it_shows(client, make_series):
    """
    A request builds the issues of the rows it shows, not every issue of
    the chain: the page of a long numbering (thousands of issues) must
    stay fast. Besides the 10 shown rows, the table reads one row ahead
    to know if a next page exists, and the bond line before B 1 reads
    the last issue of A and the first issue of B.
    """
    first, second, bond = _chain_of_two(make_series, 25, 5)
    ordered = [issue.id for issue in _numbering(first)]
    allowed = set(ordered[:11]) | {first.last_issue_id,
                                   second.first_issue_id}
    built = []

    def record(sender, instance, **kwargs):
        built.append(instance.id)

    post_init.connect(record, sender=Issue)
    try:
        response = _page(client, first, per_page=10)
    finally:
        post_init.disconnect(record, sender=Issue)

    assert len(ordered) == 30
    assert len(response.context['table'].paginated_rows) == 10
    assert set(built) & set(ordered) <= allowed


def test_every_page_gives_the_numbering_in_order(client, make_series):
    """
    Each slice of the rows of the table, and all of them, are the
    numbering in order, with the bond line before the first issue of B.
    """
    first, second, bond = _chain_of_two(make_series, 20, 20,
                                        origin_issue='A18',
                                        target_issue='B9')
    numbering = _numbering(first)
    expected = [issue.id for issue in numbering]
    data = _page(client, first, per_page=10).context['table'].data

    slices = [data[start:start + 10] for start in (0, 10, 20)]

    assert len(expected) == 30
    assert [issue.id for part in slices for issue in part] == expected
    assert [issue.id for issue in data] == expected
    # B 9 is the 19th row: on the second slice, after the bond line
    arrived = slices[1][8]
    assert arrived.id == _issue(second, 'B9').id
    assert arrived.numbering_bond == bond
    assert not getattr(slices[1][7], 'numbering_bond', None)


def test_title_column_follows_every_shown_issue(client, make_series):
    """
    The Title column is there when an issue of the numbering shows a
    title, also when that issue is on a later page.
    """
    series = make_series('T', [str(n) for n in range(1, 31)])
    series.has_issue_title = True
    series.save()
    last = _issue(series, '30')
    last.title = 'The Last Title'
    last.save()

    def columns():
        table = _page(client, series, per_page=10).context['table']
        return [column.name for column in table.columns]

    assert 'title' in columns()
    series.has_issue_title = False
    series.save()
    assert 'title' not in columns()
    series.has_issue_title = True
    series.save()
    last.title = ''
    last.save()
    assert 'title' not in columns()


def _export_queries(client, series):
    """Return the number of queries and the rows of the CSV export."""
    url = reverse('series_numbering', kwargs={'series_id': series.id})
    reset_queries()
    with CaptureQueriesContext(connection) as context:
        response = client.get(url, {'_export': 'csv'})
    assert response.status_code == 200
    rows = list(csv.reader(response.content.decode().splitlines()))
    return len(context.captured_queries), rows


def test_export_queries_do_not_grow_with_the_chain(client, make_series):
    """
    The export of a chain of 30 issues runs the queries of a chain of 2,
    and gives every issue in order: no field is read one row at a time.
    """
    short = [make_series('S%d' % index, ['1']) for index in range(2)]
    _bond(short[0], short[1], MINOR)
    long = [make_series('L%d' % index, [str(n) for n in range(5)])
            for index in range(6)]
    for origin, target, bond_type in zip(
      long, long[1:],
      (MINOR, MAJOR, PUBLISHER, SUBNUMBERING, MERGE_NUMBERING)):
        _bond(origin, target, bond_type)
    client.force_login(User.objects.create_user('numbering_counter'))
    # the first export also fills the caches of the site
    _export_queries(client, short[0])

    short_queries = _export_queries(client, short[0])[0]
    long_queries, rows = _export_queries(client, long[0])

    named, numbered = rows[0].index('Series'), rows[0].index('Issue')
    assert [(row[named], row[numbered]) for row in rows[1:]] == [
      (issue.series.full_name(), issue.number)
      for issue in _numbering(long[0])]
    assert len(rows) == 31
    assert long_queries == short_queries


def test_export_does_not_list_every_issue_id(client, make_series):
    """
    The export reads all issues of the numbering, but not by a list of
    all their ids: with thousands of ids in one query MySQL reads the
    whole issue table (1.5 s for the 4436 issues of one real chain).
    Only the page rows (10 here, and one more) are read by their ids.
    """
    first, second, bond = _chain_of_two(make_series, 25, 5)
    client.force_login(User.objects.create_user('numbering_exporter'))
    url = reverse('series_numbering', kwargs={'series_id': first.id})
    with CaptureQueriesContext(connection) as context:
        response = client.get(url, {'_export': 'csv', 'per_page': 10})

    listed = [len(ids.split(',')) for query in context.captured_queries
              for ids in ID_LISTS.findall(query['sql'])]
    assert response.status_code == 200
    assert len(response.content.decode().splitlines()) == 31
    assert listed and max(listed) <= 11


def test_export_builds_no_variant_and_no_deleted_issue(client, make_series):
    """
    The export reads the issues of the series of the numbering, but it
    does not build their variants or deleted issues, which it does not
    show: a series can have hundreds of variants.
    """
    first = make_series('A', ['1'])
    second = make_series('B', ['1', '2', '3'])
    _bond(first, second, PUBLISHER, target_issue='2')
    variant = Issue.objects.create(number='2', series=second, sort_code=10,
                                   variant_of=_issue(second, '2'),
                                   variant_name='Variant')
    deleted = _issue(second, '3')
    Issue.objects.filter(id=deleted.id).update(deleted=True)
    client.force_login(User.objects.create_user('numbering_exporter'))
    url = reverse('series_numbering', kwargs={'series_id': first.id})
    built = []

    def record(sender, instance, **kwargs):
        built.append(instance.id)

    post_init.connect(record, sender=Issue)
    try:
        response = client.get(url, {'_export': 'csv'})
    finally:
        post_init.disconnect(record, sender=Issue)

    assert response.status_code == 200
    assert len(response.content.decode().splitlines()) == 3
    assert variant.id not in built
    assert deleted.id not in built
