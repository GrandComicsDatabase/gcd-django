"""
Checks that the issue and story results pages of an Advanced Query read
what their rows show in a fixed number of queries.

Each row of these pages shows the issue with its publisher code number
(only when exactly one active code of type 1 exists), "[unnamed
variant]" for a variant without a name, and the flag of the publisher
country; a story row also shows its feature names. The rows of a page
are read by id (_AdvancedPageData), and each of these values was read
with one more query per row (on the catalog: 197 queries for the 100
rows of the issues of "batman", 396 for its stories).

The query tests compare a page of few rows with a page of more rows:
the number of queries must be the same. The content tests pin what the
rows show, with values that come from the fixture data.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.gcd.tests.test_advanced_query_story_ids_once import (
    country, language, member,
)
from apps.stddata.models import Country, Language

# The fixtures of the story file for the user of a download, shared
# with it and not copied.
__all__ = ['country', 'language', 'member']

PROCESS = reverse('process_advanced_search')
FEW = 'Row Reads Few'
MANY = 'Row Reads Many'
FEW_ROWS = 1
MANY_ROWS = 3


def _feature(language, feature_type, name):
    """Make a feature and return its official name."""
    feature = Feature.objects.create(
        name=name, sort_name=name, genre='', language=language, notes='',
        feature_type=feature_type)
    return FeatureNameDetail.objects.create(
        feature=feature, name=name, sort_name=name, is_official_name=True)


def _make_rows(label, rows):
    """
    Make `rows` sets of records whose series names and story titles
    contain label. Each set has its own publisher country, a base issue
    with two active type-1 codes (no code shows), and an unnamed variant
    of it with one active type-1 code, a deleted type-1 code and an
    active code of another type (only the first code shows). The variant
    has three stories with no, one and two feature names; the base issue
    has one story. Return, for each set, the texts that its rows show.
    """
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Test Code Type One'})[0]
    other_type = CodeNumberType.objects.exclude(id=1).first()
    if other_type is None:
        other_type = CodeNumberType.objects.create(name='Test Other Code')
    language = Language.objects.get_or_create(
        code='zrr', defaults={'name': 'Testish RR'})[0]
    feature_type = FeatureType.objects.get_or_create(
        name='Row Reads Feature Type')[0]
    story_type = StoryType.objects.get(name='comic story')
    shown = []
    for row in range(rows):
        tag = 'q%s%d' % (label.split()[-1][0].lower(), row)
        country = Country.objects.create(code=tag,
                                         name='Country %s %d' % (label, row))
        publisher = Publisher.objects.create(
            name='Publisher %s %d' % (label, row), country=country,
            year_began=1950)
        series = Series.objects.create(
            name='%s Series %d' % (label, row),
            sort_name='%s Series %d' % (label, row), year_began=1950,
            publisher=publisher, country=country, language=language)
        base = Issue.objects.create(series=series, number='1', sort_code=0)
        variant = Issue.objects.create(series=series, number='1',
                                       sort_code=1, variant_of=base)
        for number in ('TWO-A-%s' % tag, 'TWO-B-%s' % tag):
            PublisherCodeNumber.objects.create(
                issue=base, number_type=code_type, number=number)
        PublisherCodeNumber.objects.create(
            issue=variant, number_type=code_type, number='ONE-%s' % tag)
        PublisherCodeNumber.objects.create(
            issue=variant, number_type=code_type, number='DEL-%s' % tag,
            deleted=True)
        PublisherCodeNumber.objects.create(
            issue=variant, number_type=other_type, number='OTH-%s' % tag)
        Story.objects.create(issue=base, sequence_number=0,
                             type=story_type,
                             title='%s Story Base %d' % (label, row))
        names = []
        for count in range(3):
            story = Story.objects.create(
                issue=variant, sequence_number=count, type=story_type,
                title='%s Story %d-%d' % (label, row, count))
            # Added in reverse order: the row lists them by sort name.
            for name in reversed(names):
                story.feature_name.add(name)
            names.append(_feature(language, feature_type,
                                  '%s Feature %d-%d' % (label, row, count)))
        shown.append({
            'flag': '/flags/%s.png' % tag,
            'variant': '#1 [unnamed variant] (ONE-%s)' % tag,
            'hidden': ['TWO-A-%s' % tag, 'TWO-B-%s' % tag,
                       'DEL-%s' % tag, 'OTH-%s' % tag],
            'features': '%s Feature %d-0</a>; ' % (label, row),
        })
    return shown


@pytest.fixture
def row_sets(db):
    """Make FEW_ROWS sets of records for FEW and MANY_ROWS for MANY."""
    return {FEW: _make_rows(FEW, FEW_ROWS),
            MANY: _make_rows(MANY, MANY_ROWS)}


def _query(target, words):
    """Return the GET values of an Advanced Query for the words."""
    field = 'title' if target == 'sequence' else 'series'
    return {'target': target, 'method': 'icontains', 'logic': 'False',
            field: words}


def _page(client, target, words):
    """Return the HTML of a results page and its number of queries."""
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, _query(target, words))
    assert response.status_code == 200
    return response.content.decode(), len(captured)


@pytest.mark.parametrize('target', ['issue', 'sequence'])
def test_the_page_queries_do_not_grow_with_the_rows(client, row_sets,
                                                    target):
    """
    A results page of more rows sends as many queries as a page of
    fewer rows. The first request only fills the caches of the site.
    """
    _page(client, target, FEW)
    few_html, few = _page(client, target, FEW)
    many_html, many = _page(client, target, MANY)
    rows = 2 if target == 'issue' else 4
    assert few_html.count('/flags/qf') == FEW_ROWS * rows
    assert many_html.count('/flags/qm') == MANY_ROWS * rows
    assert many == few, (few, many)


@pytest.mark.parametrize('target', ['issue', 'sequence'])
def test_the_rows_show_the_code_the_variant_and_the_flag(client, row_sets,
                                                         target):
    """
    The issue of a row shows its publisher code number only when
    exactly one active code of type 1 exists, so neither code of the
    base issue nor the deleted code nor the code of another type shows.
    The unnamed variant shows "[unnamed variant]" and every row shows
    the flag of its publisher country.
    """
    html, _ = _page(client, target, MANY)
    for shown in row_sets[MANY]:
        assert shown['variant'] in html
        assert shown['flag'] in html
        for code in shown['hidden']:
            assert code not in html


def _table_download(client, words):
    """
    Return the lines of the download of the shown table (?_export=csv)
    of the issues found by a story title with words, and its number of
    queries. The file is streamed, so it is read whole in the capture.
    """
    with CaptureQueriesContext(connection) as captured:
        response = client.get(PROCESS, dict(_query('sequence', words),
                                            target='issue',
                                            _export='csv'))
        content = response.getvalue().decode('utf-8-sig')
    assert response.status_code == 200
    return content.splitlines(), len(captured)


def test_the_table_download_queries_do_not_grow_with_the_rows(
        client, member, row_sets):
    """
    The download of the shown table of an issue query found by a story
    title reads its rows by the matching ids with their series and
    publishers: a download of more issues sends as many queries as one
    of fewer issues. Each set of records holds two issues of its own
    series and publisher, so a row that read them again would add
    queries. The first request only fills the caches of the site.
    """
    client.force_login(member)
    _table_download(client, FEW)
    few_lines, few = _table_download(client, FEW)
    many_lines, many = _table_download(client, MANY)
    # The header line, then one line for each issue.
    assert len(few_lines) == 1 + 2 * FEW_ROWS
    assert len(many_lines) == 1 + 2 * MANY_ROWS
    assert all('Publisher %s %d' % (MANY, row) in '\n'.join(many_lines)
               for row in range(MANY_ROWS))
    assert many == few, (few, many)


def test_the_story_rows_show_their_feature_names_in_order(client, row_sets):
    """
    A story row shows each of its feature names, ordered by sort name,
    although they were added in the reverse order.
    """
    html, _ = _page(client, 'sequence', MANY)
    for row, shown in enumerate(row_sets[MANY]):
        assert shown['features'] in html
        assert html.count('>%s Feature %d-0</a>' % (MANY, row)) == 2
        assert html.count('>%s Feature %d-1</a>' % (MANY, row)) == 1
