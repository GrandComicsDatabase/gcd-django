"""Keep published Issue character panels unchanged when Name has no rows."""

import re
from itertools import count
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.gcd.models import (
    Character, CharacterNameDetail, CharacterOrder, CharacterOrderType, Group,
    GroupNameDetail, Issue, Publisher, Series, Story, StoryCharacter,
    StoryGroup, StoryType,
)
from apps.gcd.models import story as story_model
from apps.gcd.models.story import STORY_TYPES
from apps.gcd.views import details
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, IssueRevision, StoryCharacterRevision, StoryRevision,
)
from apps.stddata.models import Country, Language


pytestmark = pytest.mark.django_db


@pytest.fixture
def catalog():
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Name panel test country'})
    language, _ = Language.objects.get_or_create(
        code='xyp', defaults={'name': 'Name panel test language'})
    publisher = Publisher.objects.create(
        name='Name panel test publisher', country=country, year_began=1940)
    series = Series.objects.create(
        name='Name panel test series', sort_name='Name panel test series',
        publisher=publisher, country=country, language=language,
        year_began=1940, is_comics_publication=True)
    issue = Issue.objects.create(
        series=series, number='1', sort_code=1, key_date='1950-01-00')
    sequences = count(1)

    def make_story(title, *, characters='Legacy <name>', kind='comic story'):
        type_id = STORY_TYPES[kind]
        story_type, _ = StoryType.objects.get_or_create(
            pk=type_id, defaults={'name': kind, 'sort_code': 1000 + type_id})
        return Story.objects.create(
            issue=issue, title=title, type=story_type, characters=characters,
            page_count=1, sequence_number=next(sequences))

    return issue, make_story


def _character_name(issue, name):
    character = Character.objects.create(
        name=name, sort_name=name, language=issue.series.language)
    return CharacterNameDetail.objects.create(
        name=name, sort_name=name, character=character)


def _group_name(issue, name):
    group = Group.objects.create(
        name=name, sort_name=name, language=issue.series.language)
    return GroupNameDetail.objects.create(name=name, sort_name=name,
                                          group=group)


def _published(client, issue, params=None):
    url = reverse('show_issue', args=[issue.pk])
    with patch.object(story_model, 'process_appearing_characters',
                      wraps=story_model.process_appearing_characters) as names:
        response = client.get(url, params or {})
    assert response.status_code == 200
    html = re.sub(
        rb'(name="csrfmiddlewaretoken"\s+value="|"X-CSRFToken"\s*:\s*")[^"]+',
        rb'\1TOKEN', response.content)
    return html, [call.args[0].pk for call in names.call_args_list]


def _legacy(client, issue, params=None):
    with patch.object(details, '_mark_empty_public_character_panels'):
        return _published(client, issue, params)[0]


def test_name_shortcut_skips_row_reads_for_any_number_of_stories(
        client, catalog):
    """
    Name panels with text but no linked rows are not read, also for
    fewer than sixteen of them, and give the same page.
    """
    issue, story = catalog
    visible = [story(f'Legacy sequence {i}') for i in range(15)]
    ad = story('Hidden ad sequence', characters='Legacy ad marker', kind='ad')

    default, rendered = _published(client, issue)
    assert default == _legacy(client, issue)
    assert rendered == []
    assert b'Legacy ad marker' not in default
    for item in visible:
        assert f'id="character-tabs-{item.pk}"'.encode() in default

    params = {'issue_detail': 2}
    expanded, rendered = _published(client, issue, params)
    assert expanded == _legacy(client, issue, params)
    assert rendered == []
    assert b'Legacy ad marker' in expanded
    assert b'Legacy &lt;name&gt;' in expanded
    assert b'data-character-panel="1"' in expanded


def test_published_name_shortcut_preserves_structured_rows_and_order_tabs(
        client, catalog):
    issue, story = catalog
    with_order = story('Legacy sequence with an order')
    deleted_only = story('Legacy sequence with deleted appearances')
    with_character = story('Legacy sequence with a linked character')
    with_group = story('Legacy sequence with an empty linked group')
    for i in range(12):
        story(f'Other legacy sequence {i}')
    structured_only = story('Structured-only sequence', characters='')

    order_type, _ = CharacterOrderType.objects.get_or_create(
        pk=1, defaults={'name': 'Name panel test appearance order'})
    order = CharacterOrder.objects.create(story=with_order, type=order_type)
    StoryCharacter.objects.create(
        story=with_character,
        character=_character_name(issue, 'Visible published character'))
    StoryGroup.objects.create(
        story=with_group, group_name=_group_name(issue, 'Empty published group'),
        notes='Published <group note>')
    StoryCharacter.objects.create(
        story=structured_only,
        character=_character_name(issue, 'Visible structured-only character'))
    StoryCharacter.objects.create(
        story=deleted_only, deleted=True,
        character=_character_name(issue, 'Deleted published character'))
    StoryGroup.objects.create(
        story=deleted_only, deleted=True,
        group_name=_group_name(issue, 'Deleted published group'))

    formatter = story_model.process_ordered_appearing_characters
    with patch.object(story_model, 'process_ordered_appearing_characters',
                      wraps=formatter) as ordered:
        html, rendered = _published(client, issue)
    assert [call.args[0].pk for call in ordered.call_args_list] == [order.pk]
    assert html == _legacy(client, issue)
    assert rendered == [with_character.pk, with_group.pk, structured_only.pk]
    assert b'data-character-panel="2"' in html
    assert b'Visible published character' in html
    assert b'Visible structured-only character' in html
    assert b'Empty published group' in html
    assert b'Published &lt;group note&gt;' in html
    assert b'Deleted published character' not in html
    assert b'Deleted published group' not in html


def test_issue_preview_keeps_revision_appearances_out_of_public_precheck(
        client, catalog):
    issue, story = catalog
    source = story('Published sequence')
    editor = get_user_model().objects.create_user('name-panel-editor')
    Indexer.objects.create(user=editor, country=issue.series.country,
                           seen_privacy_policy=True)
    change = Changeset.objects.create(
        state=states.OPEN, indexer=editor, change_type=CTYPES['issue'])
    revision = IssueRevision.objects.create(
        changeset=change, issue=issue, series=issue.series,
        number=issue.number, key_date=issue.key_date)
    sequence = StoryRevision.objects.create(
        changeset=change, issue=issue, story=source, type=source.type,
        title=source.title, sequence_number=source.sequence_number,
        page_count=source.page_count, characters='Preview legacy name')
    StoryCharacterRevision.objects.create(
        changeset=change, story_revision=sequence,
        character=_character_name(issue, 'Staged preview character'))
    client.force_login(editor)
    url = reverse('preview_revision', kwargs={'model_name': 'issue',
                                               'id': revision.pk})

    with patch.object(details, '_mark_empty_public_character_panels') as mark:
        response = client.get(url)

    mark.assert_not_called()
    assert response.status_code == 200
    assert b'Staged preview character' in response.content
    assert b'Preview legacy name' in response.content
