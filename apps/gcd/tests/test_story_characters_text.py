"""The text form of a sequence's Characters separates every two entries.

``Story.show_characters_as_text()`` gives the Characters of a sequence as
plain text to the API (``characters`` of each story), the Indexing
Offline download of an issue and the search index. The wiki
(Character_Appearances) asks: "Characters in the Characters field (of a
Sequence editing page) should be separated with a semi-colon (;)."; a
group is its name, then its members in square brackets. So "; " goes
between every two entries, and none after the last one.
"""

from itertools import count

import pytest

from apps.gcd.models import (
    Character, CharacterNameDetail, Group, GroupNameDetail, Issue, Publisher,
    Series, Story, StoryCharacter, StoryGroup, StoryType,
)
from apps.gcd.models.story import STORY_TYPES
from apps.stddata.models import Country, Language


pytestmark = pytest.mark.django_db


@pytest.fixture
def make_story():
    """Return a function that makes a story with the given free text
    Characters in one test issue; each call gives the next sequence."""
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Characters text test country'})
    language, _ = Language.objects.get_or_create(
        code='xyp', defaults={'name': 'Characters text test language'})
    publisher = Publisher.objects.create(
        name='Characters text test publisher', country=country,
        year_began=1940)
    series = Series.objects.create(
        name='Characters text test series',
        sort_name='Characters text test series', publisher=publisher,
        country=country, language=language, year_began=1940,
        is_comics_publication=True)
    issue = Issue.objects.create(
        series=series, number='1', sort_code=1, key_date='1950-01-00')
    type_id = STORY_TYPES['comic story']
    story_type, _ = StoryType.objects.get_or_create(
        pk=type_id, defaults={'name': 'comic story',
                              'sort_code': 1000 + type_id})
    sequences = count(1)

    def make(characters=''):
        """A story of the test issue with this free text Characters."""
        return Story.objects.create(
            issue=issue, title='Characters text test story',
            type=story_type, characters=characters, page_count=1,
            sequence_number=next(sequences))

    return make


def _group(story, name):
    """Add the group called name to the story; return its StoryGroup."""
    language = story.issue.series.language
    group = Group.objects.create(name=name, sort_name=name,
                                 language=language)
    name_detail = GroupNameDetail.objects.create(name=name, sort_name=name,
                                                 group=group)
    return StoryGroup.objects.create(story=story, group_name=name_detail)


def _character(story, name, group=None):
    """Add the character called name to the story, as a member of the
    StoryGroup group when one is given."""
    language = story.issue.series.language
    character = Character.objects.create(name=name, sort_name=name,
                                         language=language)
    name_detail = CharacterNameDetail.objects.create(
        name=name, sort_name=name, character=character)
    appearance = StoryCharacter.objects.create(story=story,
                                               character=name_detail)
    if group is not None:
        appearance.group_name.add(group.group_name)
        appearance.group_universe = group.universe
        appearance.save()
    return appearance


def _text(story):
    """The text form of the story's Characters, read from a fresh copy."""
    return Story.objects.get(pk=story.pk).show_characters_as_text()


def test_memberless_last_group_then_character(make_story):
    story = make_story()
    _group(story, 'Empty Team')
    _character(story, 'Lone Hero')
    assert _text(story) == 'Empty Team; Lone Hero'


def test_memberless_last_group_then_free_text(make_story):
    story = make_story(characters='a crowd')
    _group(story, 'Empty Team')
    assert _text(story) == 'Empty Team; a crowd'


def test_last_group_with_members_and_nothing_after(make_story):
    story = make_story()
    team = _group(story, 'Team')
    _character(story, 'Alpha', team)
    _character(story, 'Beta', team)
    assert _text(story) == 'Team [Alpha; Beta]'


def test_memberless_group_then_group_with_members(make_story):
    story = make_story()
    _group(story, 'A Team')
    b_team = _group(story, 'B Team')
    _character(story, 'Alpha', b_team)
    assert _text(story) == 'A Team; B Team [Alpha]'


def test_memberless_group_alone(make_story):
    story = make_story()
    _group(story, 'Lone Team')
    assert _text(story) == 'Lone Team'


def test_group_with_members_then_character_and_free_text(make_story):
    story = make_story(characters='a crowd')
    team = _group(story, 'Team')
    _character(story, 'Alpha', team)
    _character(story, 'Lone Hero')
    assert _text(story) == 'Team [Alpha]; Lone Hero; a crowd'


def test_no_group_character_and_free_text(make_story):
    story = make_story(characters='a crowd')
    _character(story, 'Lone Hero')
    assert _text(story) == 'Lone Hero; a crowd'


def test_html_form_keeps_the_line_break_after_the_last_group(make_story):
    """The HTML form (issue page) ends each group with its own line."""
    story = make_story()
    team = _group(story, 'Team')
    _character(story, 'Alpha', team)
    _character(story, 'Beta', team)
    html = Story.objects.get(pk=story.pk).show_characters(css_style=False)
    assert html.endswith('<br>')
    assert '>Beta</a><br>' in html


def test_api_issue_gives_the_separated_text(client, make_story):
    """The API v1 issue gives this text as the story's characters."""
    story = make_story()
    _group(story, 'Empty Team')
    _character(story, 'Lone Hero')
    response = client.get(f'/api/issue/{story.issue_id}/',
                          {'format': 'json'})
    assert response.status_code == 200
    texts = [item['characters'] for item in response.json()['story_set']]
    assert texts == ['Empty Team; Lone Hero']
