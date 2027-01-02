"""
Tests of a sequence that is edited and then deleted in the same change.

Its last revision shows the sequence as it was, without the edits, which
were never approved.
"""
import pytest

from django.urls import reverse

from apps.gcd.models import (
    Feature, FeatureLogo, FeatureNameDetail, FeatureType, StoryArc, StoryType,
    Universe)
from apps.oi import states
from apps.oi.models import (
    BiblioEntryRevision, Changeset, CTYPES, IssueRevision, RevisionLock,
    StoryRevision, get_keywords)
from apps.oi.views import _do_reserve

pytestmark = pytest.mark.django_db

LINKED = ('feature_object', 'feature_name', 'feature_logo', 'story_arc',
          'universe')
BIBLIO = {'page_began': 12, 'page_ended': 15, 'abstract': 'Old abstract',
          'doi': '10.1000/old'}


@pytest.fixture
def linked(any_language):
    """Return a maker of one record for each linked field of a sequence."""
    feature_type, _ = FeatureType.objects.get_or_create(
      name='ongoing series')

    def make(name):
        feature = Feature.objects.create(
          name=name, sort_name=name, genre='', language=any_language,
          feature_type=feature_type, notes='')
        feature_name = FeatureNameDetail.objects.create(
          feature=feature, name=name, sort_name=name, is_official_name=True)
        logo = FeatureLogo.objects.create(name=name, sort_name=name, notes='')
        logo.feature_name.add(feature_name)
        return {
            'feature_object': feature,
            'feature_name': feature_name,
            'feature_logo': logo,
            'story_arc': StoryArc.objects.create(
              name=name, sort_name=name, language=any_language),
            'universe': Universe.objects.create(name=name, designation=name)}
    return make


@pytest.fixture
def editor(client, any_indexer):
    """Return a client logged in as the holder of the change."""
    any_indexer.is_superuser = True
    any_indexer.save()
    client.force_login(any_indexer)
    return client


@pytest.fixture
def approve(any_indexer):
    """Return a function that approves a change."""
    def approve_change(changeset):
        changeset.state = states.REVIEWING
        changeset.approver = any_indexer
        changeset.save()
        changeset.approve()
    return approve_change


def _set(sequence, values, links):
    """Give a sequence or its revision these values and linked records."""
    for field, value in values.items():
        setattr(sequence, field, value)
    sequence.save()
    for field, record in links.items():
        getattr(sequence, field).set([record])


def _links(sequence):
    """Return the linked records of a sequence or of its revision."""
    return {field: list(getattr(sequence, field).all()) for field in LINKED}


def _press_delete_or_restore(client, revision):
    """Press the button of a sequence on the page of the change."""
    before = StoryRevision.objects.get(id=revision.id).deleted
    response = client.post(reverse('toggle_delete_story_revision',
                                   kwargs={'id': revision.id}))
    assert response.status_code == 302
    assert StoryRevision.objects.get(id=revision.id).deleted is not before


@pytest.fixture
def edited(any_added_story, any_indexer, linked):
    """Return the edited revision of a sequence, and what it had before."""
    old, new = linked('Old Name'), linked('New Name')
    _set(any_added_story, {'title': '', 'first_line': 'Old line.'}, old)
    keywords = get_keywords(any_added_story)
    assert keywords
    changeset = _do_reserve(any_indexer, any_added_story.issue, 'issue')
    revision = changeset.storyrevisions.get()
    _set(revision, {'first_line': 'New line.', 'keywords': 'new'}, new)
    return revision, keywords, {field: [old[field]] for field in LINKED}


def test_revision_and_record_lose_the_edits(edited, editor, approve):
    """The approved delete holds the values that the sequence had."""
    revision, keywords, links = edited
    _press_delete_or_restore(editor, revision)
    approve(revision.changeset)

    revision = StoryRevision.objects.get(id=revision.id)
    assert revision.deleted and revision.story.deleted
    assert revision.first_line == 'Old line.'
    assert revision.keywords == keywords
    assert _links(revision) == links
    assert revision.story.first_line == 'Old line.'
    assert _links(revision.story) == links


def test_history_names_the_deleted_sequence(edited, editor, approve):
    """The heading of the approved change has the old line and feature."""
    revision = edited[0]
    _press_delete_or_restore(editor, revision)
    approve(revision.changeset)

    page = editor.get(reverse(
      'compare', kwargs={'id': revision.changeset_id})).content.decode()
    assert 'Old line.' in page
    assert 'Old Name' in page
    assert 'New line.' not in page
    assert 'New Name' not in page


def test_restore_gives_the_edits_back(edited, editor):
    """A sequence deleted by mistake returns with what was typed."""
    revision = edited[0]
    links = _links(revision)
    assert all(links[field] != edited[2][field] for field in LINKED)
    _press_delete_or_restore(editor, revision)
    _press_delete_or_restore(editor, revision)

    revision = StoryRevision.objects.get(id=revision.id)
    assert not revision.deleted
    assert revision.first_line == 'New line.'
    assert revision.keywords == 'new'
    assert _links(revision) == links


def test_biblio_entry_loses_the_edits(any_added_issue, any_indexer,
                                      any_adding_changeset, editor, approve):
    """The four fields of an "about comics" sequence are reset too."""
    revision = StoryRevision.objects.create(
      changeset=any_adding_changeset, issue=any_added_issue,
      type=StoryType.objects.get(name='about comics'), sequence_number=0,
      title='How Comics Are Made', keywords='history', no_editing=True)
    # as done by the add_story view for "about comics" sequences
    biblio = BiblioEntryRevision(storyrevision_ptr=revision)
    biblio.__dict__.update(revision.__dict__)
    _set(biblio, BIBLIO, {})
    any_adding_changeset.change_type = CTYPES['issue']
    approve(any_adding_changeset)

    changeset = _do_reserve(any_indexer, any_added_issue, 'issue')
    biblio = changeset.storyrevisions.get().biblioentryrevision
    _set(biblio, {'title': 'New Title', 'keywords': 'new', 'page_began': 1,
                  'page_ended': None, 'abstract': 'New abstract', 'doi': ''},
         {})
    _press_delete_or_restore(editor, biblio)
    approve(changeset)

    biblio = BiblioEntryRevision.objects.get(pk=biblio.pk)
    assert biblio.deleted and biblio.story.deleted
    assert biblio.title == biblio.story.title == 'How Comics Are Made'
    assert biblio.keywords == 'history'
    for field, value in BIBLIO.items():
        assert getattr(biblio, field) == value, field
        assert getattr(biblio.story.biblioentry, field) == value, field


def test_moved_sequence_returns_to_its_issue(
        any_added_story, any_indexer, issue_add_values, any_adding_changeset,
        editor, approve):
    """A sequence moved to the other issue and deleted never moved."""
    issue = any_added_story.issue
    other = IssueRevision.objects.create(
      changeset=any_adding_changeset,
      **dict(issue_add_values, number='77', after=issue))
    other.commit_to_display()
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=any_indexer,
      change_type=CTYPES['two_issues'])
    for data_object in (issue, other.issue):
        IssueRevision.clone(data_object, changeset)
    for data_object in (issue, other.issue, any_added_story):
        RevisionLock.objects.create(locked_object=data_object,
                                    changeset=changeset)
    revision = StoryRevision.clone(any_added_story, changeset)
    editor.post(reverse('move_story_revision', kwargs={'id': revision.id}))
    revision.refresh_from_db()
    assert revision.issue == other.issue
    _press_delete_or_restore(editor, revision)
    approve(changeset)

    revision = StoryRevision.objects.get(id=revision.id)
    assert revision.story.deleted
    assert revision.issue == revision.story.issue == issue
