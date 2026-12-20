"""
The preview of an issue change shows, for each sequence, the awards of the
story of the sequence, not those of a story whose id is the id of the
revision.
"""

import re
from itertools import count

import pytest

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Award, CreditType, Creator, CreatorNameDetail,
                             Issue, ReceivedAward, Story, StoryType)
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueRevision,
                            ReprintRevision, RevisionLock,
                            StoryCreditRevision, StoryRevision)
from apps.oi.tests.test_moved_sequence_reprints import _approved_change
from apps.stddata.models import Date, Script

pytestmark = pytest.mark.django_db

CSRF = re.compile(rb'(name="csrfmiddlewaretoken" value=")[^"]+"')


class _Change:
    """
    An open change of an issue and the makers of what its sequences need:
    other issues, published stories, sequence revisions and links.
    """

    def __init__(self, issue, changeset, revision, artist):
        """Keep the issue, its change and revision and a credited name."""
        self.issue = issue
        self.changeset = changeset
        self.revision = revision
        self.artist = artist
        self.url = reverse('preview_revision',
                           kwargs={'model_name': 'issue', 'id': revision.pk})
        self.numbers = count(70)
        self.sequences = count(1)

    def other_issue(self, key_date):
        """A published issue of the same series with key_date."""
        number = next(self.numbers)
        return Issue.objects.create(series=self.issue.series,
                                    number=str(number), sort_code=number,
                                    key_date=key_date)

    def story(self, title, issue=None, kind='comic story'):
        """A published story of kind in issue, by default the changed one."""
        return Story.objects.create(
          issue=issue or self.issue, title=title,
          type=StoryType.objects.get(id=STORY_TYPES[kind]),
          sequence_number=next(self.sequences), page_count=1)

    def sequence(self, story=None, title='New sequence', kind='comic story'):
        """
        The revision of story in the change, or of a new sequence, with a
        credit.
        """
        if story is None:
            story_type = StoryType.objects.get(id=STORY_TYPES[kind])
            number = next(self.sequences)
        else:
            story_type, number, title = (story.type, story.sequence_number,
                                         story.title)
        revision = StoryRevision.objects.create(
          changeset=self.changeset, issue=self.issue, story=story,
          sequence_number=number, type=story_type, page_count=1,
          title=title)
        StoryCreditRevision.objects.create(
          changeset=self.changeset, story_revision=revision,
          creator=self.artist,
          credit_type=CreditType.objects.get(id=CREDIT_TYPES['script']))
        return revision

    def approved_link(self, **fields):
        """A published link with fields and its approved revision."""
        revision = _approved_change(self.changeset.indexer, ReprintRevision,
                                    **fields)
        return ReprintRevision.objects.get(id=revision.id).reprint

    def edit_link(self, reprint, **changes):
        """Reserve the published link in the change and change its fields."""
        RevisionLock.objects.create(locked_object=reprint,
                                    changeset=self.changeset)
        revision = ReprintRevision.clone(reprint, changeset=self.changeset)
        for field, value in changes.items():
            setattr(revision, field, value)
        revision.save()
        return revision


@pytest.fixture
def artist():
    """An artist with an official name, for the credits of the sequences."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    for name, id in CREDIT_TYPES.items():
        CreditType.objects.get_or_create(
          id=id, defaults={'name': name, 'sort_code': id})
    creator = Creator.objects.create(
      gcd_official_name='Some Artist', sort_name='Artist, Some',
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    return CreatorNameDetail.objects.create(
      name='Some Artist', sort_name='Artist, Some', creator=creator,
      is_official_name=True, in_script=script)


@pytest.fixture
def editor(client, any_indexer):
    """A superuser who is logged in and shows every sequence type."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.issue_detail = 2
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture
def change(editor, any_added_issue, any_indexer, artist):
    """An open change of an issue, made by the editor."""
    changeset = Changeset.objects.create(state=states.OPEN,
                                         indexer=any_indexer,
                                         change_type=CTYPES['issue'])
    revision = IssueRevision.clone(any_added_issue, changeset=changeset)
    return _Change(any_added_issue, changeset, revision, artist)


def _get(client, url):
    """The page at url with its CSRF token masked, and its statements."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return CSRF.sub(rb'\1TOKEN"', response.content), list(queries)


def _award(story, name):
    """An award named name received by story."""
    award = Award.objects.get_or_create(name='Test Award', notes='')[0]
    ReceivedAward.objects.create(recipient=story, award=award,
                                 award_name=name, award_year=1990, notes='')


def test_preview_shows_the_awards_of_the_story_of_the_sequence(
        client, change):
    """
    The preview shows the award of the story of a sequence, and not the
    award of a published story whose id is the id of the revision.
    """
    own = change.story('Story with its own award')
    revision = change.sequence(own)
    while revision.id == own.id:
        revision.delete()
        revision = change.sequence(own)
    unrelated = Story.objects.filter(id=revision.id).first()
    if unrelated is None:
        unrelated = Story.objects.create(
          id=revision.id, issue=change.other_issue('1950-01-00'),
          title='Unrelated story', page_count=1, sequence_number=1,
          type=StoryType.objects.get(id=STORY_TYPES['comic story']))
    _award(unrelated, 'Unrelated Award Marker')
    _award(own, 'Own Award Marker')

    body, _ = _get(client, change.url)

    assert b'Own Award Marker' in body
    assert b'Unrelated Award Marker' not in body


def test_preview_shows_no_award_for_a_new_sequence(client, change):
    """
    A new sequence has no story and no award, also when a published
    story has the id of its revision.
    """
    revision = change.sequence(title='New sequence without awards')
    unrelated = Story.objects.filter(id=revision.id).first()
    if unrelated is None:
        unrelated = Story.objects.create(
          id=revision.id, issue=change.other_issue('1950-01-00'),
          title='Unrelated story', page_count=1, sequence_number=1,
          type=StoryType.objects.get(id=STORY_TYPES['comic story']))
    _award(unrelated, 'Unrelated Award Marker')

    body, _ = _get(client, change.url)

    assert b'New sequence without awards' in body
    assert b'Unrelated Award Marker' not in body
