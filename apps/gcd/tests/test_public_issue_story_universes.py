"""Batch published Story universes without changing Issue or Preview output."""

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
    Issue, Multiverse, Publisher, Series, Story, StoryType, Universe,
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
        code='xy', defaults={'name': 'Story universe test country'})
    language, _ = Language.objects.get_or_create(
        code='uv-qa', defaults={'name': 'Story universe test language'})
    publisher = Publisher.objects.create(
        name='Story universe test publisher', country=country,
        year_began=1940)
    series = Series.objects.create(
        name='Story universe test series',
        sort_name='Story universe test series',
        publisher=publisher, country=country, language=language,
        year_began=1940, is_comics_publication=True)
    issue_numbers = count(1)
    sequence_numbers = {}

    def issue(**fields):
        number = next(issue_numbers)
        return Issue.objects.create(series=series, number=str(number),
                                    sort_code=number, key_date='1950-01-00',
                                    **fields)

    def story(parent, title, *, kind='comic story'):
        type_id = STORY_TYPES[kind]
        story_type, _ = StoryType.objects.get_or_create(
            pk=type_id, defaults={'name': kind, 'sort_code': 1000 + type_id})
        sequence = 0 if kind == 'cover' else next(
            sequence_numbers.setdefault(parent.pk, count(1)))
        return Story.objects.create(issue=parent, title=title, type=story_type,
                                    sequence_number=sequence, page_count=1,
                                    synopsis='Show the sequence details')

    return issue, story


def _published(client, issue):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]),
                              {'issue_detail': 2})
    assert response.status_code == 200
    html = re.sub(
        rb'(name="csrfmiddlewaretoken"\s+value="|"X-CSRFToken"\s*:\s*")[^"]+',
        rb'\1TOKEN', response.content)
    return html, list(queries)


def _unbatched(client, issue):
    with patch.object(details, '_load_public_story_universes',
                      return_value=None, create=True):
        return _published(client, issue)


def _universe_reads(queries):
    tables = (Universe._meta.db_table, Multiverse._meta.db_table,
              Story.universe.through._meta.db_table)
    return [query['sql'] for query in queries
            if query['sql'].lstrip().upper().startswith('SELECT') and
            any(table in query['sql'] for table in tables)]


def _universe_link(universe):
    label = escape(universe)
    return f'href="{universe.get_absolute_url()}">{label}</a>'.encode()


def test_public_issue_prefetch_preserves_html_and_bounds_universe_reads(
        client, catalog):
    make_issue, story = catalog
    issue = make_issue()
    linked = story(issue, 'Sequence with universes')
    unlinked = story(issue, 'Sequence without universes')

    # Create Zulu first so sorting by multiverse PK would give a different
    # order. The ungrouped universe must survive the nullable verse join.
    ungrouped = Universe.objects.create(name='Independent <world>')
    zulu = Multiverse.objects.create(name='Zulu verse', mainstream=ungrouped)
    alpha = Multiverse.objects.create(name='Alpha <verse>',
                                      mainstream=ungrouped)
    final = Universe.objects.create(name='Aardvark world', verse=zulu)
    newer = Universe.objects.create(name='Bumblebee world', designation='Z',
                                    verse=alpha)
    older = Universe.objects.create(name='Zebra <world>', designation='A',
                                    verse=alpha)
    linked.universe.add(final, newer, older, ungrouped)

    small, small_queries = _published(client, issue)
    for number in range(10):
        story(issue, f'Extra sequence {number}')
    large, large_queries = _published(client, issue)
    legacy, legacy_queries = _unbatched(client, issue)

    assert large == legacy  # Includes ordered TOC links and their anchors.
    assert len(_universe_reads(small_queries)) == 1
    assert len(_universe_reads(large_queries)) == 1
    assert len(_universe_reads(legacy_queries)) > 1
    assert b'Extra sequence 9' not in small
    assert b'Extra sequence 9' in large
    assert b'Alpha &lt;verse&gt; : Zebra &lt;world&gt; - A' in large
    assert b'Independent <world>' not in large
    assert large.count(b'Universe:') == 1
    positions = [large.index(_universe_link(world))
                 for world in (ungrouped, older, newer, final)]
    assert positions == sorted(positions)
    for sequence in (linked, unlinked):
        assert f'href="#{sequence.pk}"'.encode() in large
        assert f'name="{sequence.pk}"'.encode() in large


def test_variant_uses_replacement_cover_and_base_universes(client, catalog):
    make_issue, story = catalog
    base = make_issue()
    variant = make_issue(variant_of=base, variant_name='Different artwork',
                         variant_cover_status=3)
    base_cover_world = Universe.objects.create(name='Base Cover World')
    variant_world = Universe.objects.create(name='Variant Cover World')
    inherited_world = Universe.objects.create(name='Inherited Interior World')
    story(base, 'Base Cover', kind='cover').universe.add(base_cover_world)
    story(variant, 'Variant Cover', kind='cover').universe.add(variant_world)
    story(base, 'Base Interior').universe.add(inherited_world)

    html, queries = _published(client, variant)
    legacy, _ = _unbatched(client, variant)

    assert html == legacy
    assert len(_universe_reads(queries)) == 1
    assert _universe_link(variant_world) in html
    assert _universe_link(inherited_world) in html
    assert _universe_link(base_cover_world) not in html


def test_issue_preview_keeps_staged_universe_out_of_prefetch(client, catalog):
    make_issue, story = catalog
    issue = make_issue()
    sequence = story(issue, 'Published sequence')
    published = Universe.objects.create(name='Published-only World')
    staged = Universe.objects.create(name='Staged-only World')
    sequence.universe.add(published)
    editor = get_user_model().objects.create_user('story-universe-editor')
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
    story_revision.universe.add(staged)
    client.force_login(editor)
    url = reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': revision.pk,
    })

    with patch.object(details, '_load_public_story_universes',
                      create=True) as load:
        response = client.get(url)

    load.assert_not_called()
    assert response.status_code == 200
    assert _universe_link(staged) in response.content
    assert _universe_link(published) not in response.content
