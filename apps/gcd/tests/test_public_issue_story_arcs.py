"""Batch published Story arcs without changing Issue or Preview output."""

import re
from itertools import count
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from apps.gcd.models import (
    Issue, Publisher, Series, Story, StoryArc, StoryType,
)
from apps.gcd.models.story import STORY_TYPES
from apps.gcd.views import details
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision, StoryRevision
from apps.stddata.models import Country, Language


pytestmark = pytest.mark.django_db


@pytest.fixture
def catalog():
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Story arc test country'})
    first_language, _ = Language.objects.get_or_create(
        code='arc-qa-a', defaults={'name': 'Story arc test Alpha'})
    second_language, _ = Language.objects.get_or_create(
        code='arc-qa-z', defaults={'name': 'Story arc test Zulu'})
    publisher = Publisher.objects.create(
        name='Story arc test publisher', country=country, year_began=1940)
    series = Series.objects.create(
        name='Story arc test series', sort_name='Story arc test series',
        publisher=publisher, country=country, language=first_language,
        year_began=1940, is_comics_publication=True)
    issue_numbers = count(1)
    sequence_numbers = {}

    def issue(**fields):
        number = next(issue_numbers)
        return Issue.objects.create(series=series, number=str(number),
                                    sort_code=number, key_date='1950-01-00',
                                    **fields)

    def story(parent, title, *, kind='comic story', **fields):
        type_id = STORY_TYPES[kind]
        story_type, _ = StoryType.objects.get_or_create(
            pk=type_id, defaults={'name': kind, 'sort_code': 1000 + type_id})
        sequence = 0 if kind == 'cover' else next(
            sequence_numbers.setdefault(parent.pk, count(1)))
        return Story.objects.create(issue=parent, title=title, type=story_type,
                                    sequence_number=sequence, page_count=1,
                                    **fields)

    def arc(name, *, sort_name=None, second=False):
        return StoryArc.objects.create(
            name=name, sort_name=sort_name or name,
            language=second_language if second else first_language)

    return issue, story, arc


def _published(client, issue, params=None):
    if params is None:
        params = {'issue_detail': 2}
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]), params)
    assert response.status_code == 200
    html = re.sub(
        rb'(name="csrfmiddlewaretoken"\s+value="|"X-CSRFToken"\s*:\s*")[^"]+',
        rb'\1TOKEN', response.content)
    return html, list(queries)


def _unbatched(client, issue, params=None):
    with patch.object(details, '_load_public_story_arcs',
                      return_value=None, create=True):
        return _published(client, issue, params)


def _arc_reads(queries):
    tables = (StoryArc._meta.db_table, Story.story_arc.through._meta.db_table)
    return sum(query['sql'].lstrip().upper().startswith('SELECT') and
               any(table in query['sql'] for table in tables)
               for query in queries)


def _arc_link(arc):
    return f'href="{arc.get_absolute_url()}">{escape(arc.name)}</a>'.encode()


def test_public_issue_prefetch_preserves_html_and_bounds_arc_reads(
        client, catalog):
    make_issue, story, arc = catalog
    issue = make_issue()
    # The displayed labels intentionally sort differently from the stored
    # sort names, and the creation/link order differs from both.
    later = arc('Aardvark arc', sort_name='Z')
    second = arc('Bumblebee arc', sort_name='A', second=True)
    first = arc('Zebra <arc>', sort_name='A')
    arc_only = story(issue, 'Sequence with only arcs')
    arc_only.story_arc.add(later, second, first)
    empty = story(issue, 'Sequence without arcs')

    small, small_queries = _published(client, issue)
    for number in range(10):
        story(issue, f'Extra empty sequence {number}')
    large, large_queries = _published(client, issue)
    legacy, legacy_queries = _unbatched(client, issue)

    assert large == legacy  # Includes ordered TOC links and their anchors.
    assert _arc_reads(small_queries) == _arc_reads(large_queries) == 1
    assert _arc_reads(legacy_queries) > 1
    assert b'Extra empty sequence 9' not in small
    assert b'Extra empty sequence 9' in large
    assert b'Zebra <arc>' not in large
    assert large.count(b'Story Arc:') == 1
    positions = [large.index(_arc_link(entry))
                 for entry in (first, second, later)]
    assert positions == sorted(positions)
    for sequence in (arc_only, empty):
        assert f'href="#{sequence.pk}"'.encode() in large
        assert f'name="{sequence.pk}"'.encode() in large


def test_variant_uses_replacement_cover_and_base_interiors(client, catalog):
    make_issue, story, arc = catalog
    base = make_issue()
    variant = make_issue(variant_of=base, variant_name='Different artwork',
                         variant_cover_status=3)
    base_cover_arc = arc('Base Cover Arc')
    variant_cover_arc = arc('Variant Cover Arc')
    inherited_arc = arc('Inherited Interior Arc')
    story(base, 'Base Cover', kind='cover').story_arc.add(base_cover_arc)
    replacement = story(variant, 'Variant Cover', kind='cover')
    replacement.story_arc.add(variant_cover_arc)
    story(base, 'Base Interior').story_arc.add(inherited_arc)

    html, queries = _published(client, variant)
    legacy, _ = _unbatched(client, variant)

    assert html == legacy
    assert _arc_reads(queries) == 1
    assert _arc_link(variant_cover_arc) in html
    assert _arc_link(inherited_arc) in html
    assert _arc_link(base_cover_arc) not in html


def test_issue_preview_keeps_staged_arc_out_of_prefetch(client, catalog):
    make_issue, story, arc = catalog
    issue = make_issue()
    sequence = story(issue, 'Published sequence')
    published_arc = arc('Published-only Story Arc')
    staged_arc = arc('Staged-only Story Arc')
    sequence.story_arc.add(published_arc)
    editor = get_user_model().objects.create_user('story-arc-preview-editor')
    Indexer.objects.create(user=editor, country=issue.series.country,
                           seen_privacy_policy=True)
    change = Changeset.objects.create(
        state=states.OPEN, indexer=editor, change_type=CTYPES['issue'])
    revision = IssueRevision.objects.create(
        changeset=change, issue=issue, series=issue.series,
        number=issue.number, key_date=issue.key_date)
    story_revision = StoryRevision.objects.create(
        changeset=change, issue=issue, story=sequence, type=sequence.type,
        title=sequence.title, sequence_number=sequence.sequence_number,
        page_count=sequence.page_count, synopsis='Staged synopsis')
    story_revision.story_arc.add(staged_arc)
    client.force_login(editor)
    url = reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': revision.pk,
    })

    with patch.object(details, '_load_public_story_arcs', create=True) as load:
        response = client.get(url)

    load.assert_not_called()
    assert response.status_code == 200
    assert _arc_link(staged_arc) in response.content
    assert _arc_link(published_arc) not in response.content
