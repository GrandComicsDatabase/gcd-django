import pytest

from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import (BiblioEntry, Series, Story, StoryType,
                             STORY_TYPES)
from apps.oi import states
from apps.oi.models import (BiblioEntryRevision, Changeset, CTYPES,
                            IssueRevision, ReprintRevision, StoryRevision)

ABOUT_COMICS = STORY_TYPES['about comics']


@pytest.fixture
def about_comics_story(any_indexer, any_added_series):
    """An "about comics" sequence in a series which has them."""
    Series.objects.filter(id=any_added_series.id).update(
      has_about_comics=True)
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=any_indexer, change_type=CTYPES['issue_add'])
    issue_revision = IssueRevision.objects.create(
      changeset=changeset, series=any_added_series, number='1',
      no_title=True, no_volume=True, no_isbn=True, no_barcode=True,
      no_rating=True, no_indicia_frequency=True, no_editing=True,
      publication_date='May 1990', key_date='1990-05-00')
    issue_revision.commit_to_display()
    revision = StoryRevision.objects.create(
      changeset=changeset, issue=issue_revision.issue,
      type=StoryType.objects.get(id=ABOUT_COMICS), sequence_number=0,
      title='How Comics Are Made', no_editing=True, page_count=4)
    # as done by the add_story view for "about comics" sequences
    biblio_revision = BiblioEntryRevision(storyrevision_ptr=revision)
    biblio_revision.__dict__.update(revision.__dict__)
    biblio_revision.save()
    StoryRevision.objects.get(id=revision.id).commit_to_display()
    return Story.objects.get(issue=issue_revision.issue)


@pytest.fixture
def target_revision(client, any_indexer, any_added_issue):
    """The reserved issue revision of an issue to copy into."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue',
                                'id': any_added_issue.id}))
    return IssueRevision.objects.get(issue=any_added_issue,
                                     changeset__state=states.OPEN)


def _copied(issue_revision):
    return issue_revision.changeset.storyrevisions.filter(
      issue=issue_revision.issue, type_id=ABOUT_COMICS).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('has_about_comics', [False, True])
def test_copy_of_about_comics_sequence(client, about_comics_story,
                                       target_revision, has_about_comics):
    Series.objects.filter(id=target_revision.series_id).update(
      has_about_comics=has_about_comics)

    client.post(reverse('confirm_copy_story',
                        kwargs={'issue_revision_id': target_revision.id,
                                'story_id': about_comics_story.id,
                                'sequence_number': 0}))

    assert _copied(target_revision) is has_about_comics


@pytest.mark.django_db
def test_matching_sequence_refuses_about_comics(client, about_comics_story,
                                               target_revision):
    assert not target_revision.series.has_about_comics
    reprint_revision = ReprintRevision.objects.create(
      changeset=target_revision.changeset, origin=about_comics_story,
      target_issue=target_revision.issue)

    client.post(reverse('create_matching_sequence',
                        kwargs={'reprint_revision_id': reprint_revision.id,
                                'issue_id': target_revision.issue.id,
                                'story_id': about_comics_story.id}))

    assert not _copied(target_revision)


@pytest.mark.django_db
def test_copy_page_names_the_data_only_this_type_has(client,
                                                     about_comics_story,
                                                     target_revision):
    """The pages, DOI and abstract have no checkbox and are copied."""
    Series.objects.filter(id=target_revision.series_id).update(
      has_about_comics=True)
    BiblioEntry.objects.filter(pk=about_comics_story.pk).update(
      page_began=3, page_ended=6, doi='10.1000/182', abstract='About it.')
    url = reverse('confirm_copy_story',
                  kwargs={'issue_revision_id': target_revision.id,
                          'story_id': about_comics_story.id,
                          'sequence_number': 0})

    # an outdated plan of the destination shows the page again
    page = client.post(url, {'cover_plan': 'outdated'}).content.decode()
    assert 'The pages, DOI and abstract are always copied too.' in page

    client.post(url, {'copy_shown': 'title'})
    copy = BiblioEntryRevision.objects.get(
      changeset=target_revision.changeset)
    assert copy.title == ''
    assert (copy.page_began, copy.page_ended) == (3, 6)
    assert (copy.doi, copy.abstract) == ('10.1000/182', 'About it.')
