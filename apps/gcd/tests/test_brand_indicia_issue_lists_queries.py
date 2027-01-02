# -*- coding: utf-8 -*-
"""
The issue lists of a brand emblem, a brand group, a brand use and an
indicia publisher, as a list and as a grid of covers, run as many
queries for many issues as for few, and still show each issue with its
publisher code number, its unnamed variant name, its cover and the
publisher of its series where it is not the publisher of the brand, as
before.
"""
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import Brand, BrandGroup, BrandUse, Cover, \
                            IndiciaPublisher, Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.stddata.models import Country, Language

FEW_ROWS = 2
MANY_ROWS = 6
DISPLAYS = ['list', 'cover']
DATE_SORTS = ['issue', '-issue', 'publication_date', 'on_sale_date']
# the sorts of each page: its own column after the columns of all lists
PAGES = {
    'brand': DATE_SORTS + ['indicia_publisher', '-indicia_publisher'],
    'brand_group': DATE_SORTS + ['brand_emblem', 'indicia_publisher'],
    'brand_use': DATE_SORTS + ['indicia_publisher'],
    'indicia_publisher': DATE_SORTS + ['brand_emblem', '-brand_emblem'],
}
PAGE_SORTS = [(page, sort) for page, sorts in PAGES.items()
              for sort in sorts]


def _world(name, rows):
    """
    Make a brand emblem in a brand group and in use at a publisher, and
    an indicia publisher of that publisher, with `rows` series. The
    series of an even row are of that publisher, each of the others of
    its own other publisher, of another country. Each series has three
    issues, all with
    the emblem and the indicia publisher:
    - a base issue with one active type-1 code number, one deleted and
      one active of type 2, so its name shows the active type-1 code
      number; and with two covers: the one at position 1 is shown, the
      one at position 2, read first by id, has limit_display and would
      show no image;
    - an unnamed variant of it with the same cover (variant cover status
      1), so its name and its cover come from the base issue;
    - an issue with two active type-1 code numbers and only a deleted
      cover, so its name shows no code number and it has no cover.
    Return a dict with the objects whose pages are tested, the other
    publishers, and the code numbers the pages must show, those of the
    series of the first publisher apart.
    """
    country = Country.objects.get_or_create(
        code='xq', defaults={'name': 'Some Country'})[0]
    other_country = Country.objects.get_or_create(
        code='xs', defaults={'name': 'Other Country'})[0]
    language = Language.objects.get_or_create(
        code='zzq', defaults={'name': 'Some Language'})[0]
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Test Code'})[0]
    other_code_type = CodeNumberType.objects.get_or_create(
        id=2, defaults={'name': 'Other Test Code'})[0]
    publisher = Publisher.objects.create(name='Test Publisher %s' % name,
                                         country=country, year_began=1950)
    group = BrandGroup.objects.create(name='Group %s' % name,
                                      parent=publisher, year_began=1950)
    emblem = Brand.objects.create(name='Emblem %s' % name, year_began=1950)
    emblem.group.add(group)
    use = BrandUse.objects.create(publisher=publisher, emblem=emblem)
    indicia_publisher = IndiciaPublisher.objects.create(
        name='Indicia %s' % name, parent=publisher, country=country,
        year_began=1950)
    codes = {'all': [], 'own': []}
    other_publishers = []
    for row in range(rows):
        label = '%s %d' % (name, row)
        if row % 2 == 0:
            series_publisher = publisher
        else:
            series_publisher = Publisher.objects.create(
                name='Other Publisher %s' % label, country=other_country,
                year_began=1950)
            other_publishers.append(series_publisher)
        series = Series.objects.create(
            name='Series %s' % label, sort_name='Series %s' % label,
            year_began=1950, country=country, language=language,
            publisher=series_publisher, is_comics_publication=True)
        base = Issue.objects.create(
            number='1', series=series, sort_code=0, key_date='1950-01-00',
            indicia_publisher=indicia_publisher)
        variant = Issue.objects.create(
            number='1', series=series, sort_code=1, key_date='1950-01-00',
            variant_of=base, variant_cover_status=1,
            indicia_publisher=indicia_publisher)
        two_codes = Issue.objects.create(
            number='2', series=series, sort_code=2, key_date='1950-02-00',
            indicia_publisher=indicia_publisher)
        for issue in [base, variant, two_codes]:
            issue.brand_emblem.add(emblem)
        Cover.objects.create(issue=base, position=2, limit_display=True)
        Cover.objects.create(issue=base, position=1)
        Cover.objects.create(issue=two_codes, deleted=True)
        PublisherCodeNumber.objects.create(
            issue=base, number_type=code_type, number='C-%s' % label)
        PublisherCodeNumber.objects.create(
            issue=base, number_type=code_type, number='Old-%s' % label,
            deleted=True)
        PublisherCodeNumber.objects.create(
            issue=base, number_type=other_code_type,
            number='Type2-%s' % label)
        for letter in 'AB':
            PublisherCodeNumber.objects.create(
                issue=two_codes, number_type=code_type,
                number='Two-%s-%s' % (letter, label))
        codes['all'].append('(C-%s)' % label)
        if row % 2 == 0:
            codes['own'].append('(C-%s)' % label)
    return {'brand': emblem, 'brand_group': group, 'brand_use': use,
            'indicia_publisher': indicia_publisher,
            'other_publishers': other_publishers, 'codes': codes}


@pytest.fixture
def worlds(db):
    """A brand world with few issues and one with many."""
    return _world('Few', FEW_ROWS), _world('Many', MANY_ROWS)


def _get(client, world, page, display, sort='issue'):
    """Return the text of the issue list of a page and its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(world[page].get_absolute_url(),
                              {'display': display, 'sort': sort})
    assert response.status_code == 200
    return response.content.decode(), len(queries)


@pytest.mark.parametrize('page,sort', PAGE_SORTS)
@pytest.mark.parametrize('display', DISPLAYS)
def test_brand_issue_lists_queries_do_not_grow_with_rows(client, worlds,
                                                         page, display,
                                                         sort):
    """
    The list or grid of a page with many issues runs as many queries as
    that of the same page with few, in every sort order of the page.
    """
    few, many = worlds
    # the first page of the run also fills the caches of Django
    _get(client, few, page, display, sort)
    _, few_queries = _get(client, few, page, display, sort)
    _, many_queries = _get(client, many, page, display, sort)

    assert many_queries == few_queries


@pytest.mark.parametrize('page', list(PAGES))
@pytest.mark.parametrize('display', DISPLAYS)
def test_brand_issue_lists_show_codes_and_variants(client, worlds, page,
                                                   display):
    """
    An issue with one active type-1 code number shows it after its
    number; an issue with two shows none, and a deleted code number or
    one of another type is never shown. An unnamed variant is named as
    such. The brand use lists only the issues of its publisher.
    """
    _, many = worlds
    shown = 'own' if page == 'brand_use' else 'all'
    rows = len(many['codes'][shown])

    content, _ = _get(client, many, page, display)

    for code in many['codes'][shown]:
        assert code in content
    hidden = set(many['codes']['all']) - set(many['codes'][shown])
    for code in hidden:
        assert code not in content
    assert 'Two-' not in content
    assert 'Old-' not in content
    assert 'Type2-' not in content
    # in the grid the alt text of the cover names the variant too
    names_per_variant = 2 if display == 'cover' else 1
    assert content.count('[unnamed variant]') == names_per_variant * rows


@pytest.mark.parametrize('page', ['brand', 'brand_group'])
@pytest.mark.parametrize('display', DISPLAYS)
def test_brand_issue_lists_name_other_publishers(client, worlds, page,
                                                 display):
    """
    The Indicia Publisher column of the brand emblem and brand group
    lists adds the flag and the link of the publisher of the series to
    each issue of a series of another publisher than the one of the
    brand group, and to no other issue.
    """
    _, many = worlds
    other_issues = 3 * len(many['other_publishers'])

    content, _ = _get(client, many, page, display)

    for other in many['other_publishers']:
        assert content.count('href="%s"' % other.get_absolute_url()) == 3
    assert content.count('flags/xs.png') == other_issues
    # the link of the indicia publisher is followed by the publisher of
    # the series only on the issues of the other publishers
    indicia_link = '%s</a>' % many['indicia_publisher']
    assert content.count(indicia_link + ' (') == other_issues


@pytest.mark.parametrize('page', list(PAGES))
def test_brand_issue_lists_grid_shows_covers(client, worlds, page):
    """
    In the grid a base issue shows its first cover by position, its
    unnamed variant shows the same cover, and an issue with only a
    deleted cover shows none.
    """
    _, many = worlds
    shown = 'own' if page == 'brand_use' else 'all'
    rows = len(many['codes'][shown])

    content, _ = _get(client, many, page, 'cover')

    # the dev settings show a placeholder in place of a cover image; a
    # cell links the image to the issue, the random cover of the page
    # header links it to the cover page of the issue
    cells = re.findall(r'<a href="/issue/\d+/"><img src="[^"]*img/(\w+)_',
                       content)
    assert cells.count('placeholder') == 2 * rows
    assert cells.count('nocover') == rows
    assert len(cells) == 3 * rows
