"""
The credit labels (Script:, Pencils:, ...) and the Editing label of a
published issue or sequence link to the change history of that credit,
and "(sourced)" behind a credit links to its source.

In a change the sequence and its credits are revisions, and their ids are
not the ids of a story and of its credits. Thus the labels of a sequence
are plain text there, and the text of the source stands in place of the
link to it. The same holds for the first row of the history of a credit.
The Editing label is plain only for an issue not in the database yet.
"""

import pytest

from django.contrib.auth.models import Group
from django.urls import reverse

from apps.gcd.models import (Creator, CreatorNameDetail, CreditType,
                             IssueCredit, StoryCredit, StoryType, VCS_Codes)
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueCreditRevision,
                            IssueRevision, ReprintRevision,
                            StoryCreditRevision, StoryRevision)
from apps.stddata.models import Date, Script

SIDES = ('added in the change', 'approved and reserved again')
SOURCE = 'Some letter column'
SOURCED = {'is_sourced': True, 'sourced_by': SOURCE}
SOURCE_TEXT = '(sourced: %s)' % SOURCE


@pytest.fixture
def editor(any_indexer):
    """An editor who can reserve, approve and look at every page."""
    # promotions of the indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        Group.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    return any_indexer


@pytest.fixture
def artist():
    """The official name of an artist, for the credits of a sequence."""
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
def sourced_issue(any_added_issue_rev, artist):
    """An approved issue whose first revision has a sourced Editing credit."""
    credit_revision = IssueCreditRevision.objects.create(
      changeset=any_added_issue_rev.changeset,
      issue_revision=any_added_issue_rev, creator=artist,
      credit_type=CreditType.objects.get(id=CREDIT_TYPES['editing']),
      **SOURCED)
    any_added_issue_rev.commit_to_display()
    # an approval commits each revision of the change
    credit_revision.commit_to_display()
    any_added_issue_rev.changeset.state = states.APPROVED
    any_added_issue_rev.changeset.save()
    return any_added_issue_rev.issue


def _reserve(client, editor, issue):
    """The change of issue that the editor reserves on the site."""
    client.force_login(editor)
    response = client.post(reverse('reserve_revision',
                                   kwargs={'model_name': 'issue',
                                           'id': issue.id}))
    assert response.status_code == 302
    return Changeset.objects.get(issuerevisions__issue=issue,
                                 state=states.OPEN)


def _add_sequence(changeset, issue, artist, number=0, kind='comic story',
                  **credit):
    """
    Add to changeset a sequence of issue, of the type kind, with a Script
    credit that has the values of credit.
    """
    revision = StoryRevision.objects.create(
      changeset=changeset, issue=issue,
      type=StoryType.objects.get(name=kind),
      sequence_number=number, page_count=1, no_colors=True,
      no_editing=True)
    StoryCreditRevision.objects.create(
      changeset=changeset, story_revision=revision, creator=artist,
      credit_type=CreditType.objects.get(id=CREDIT_TYPES['script']),
      **credit)
    return revision


def _approve(changeset, editor):
    """Submit, assign and approve changeset as on the site."""
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=editor, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')


def _change(client, editor, issue, artist, side, **credit):
    """
    The open change of issue with one sequence with a Script credit that
    has the values of credit: added in it, or approved before and reserved
    again.
    """
    changeset = _reserve(client, editor, issue)
    _add_sequence(changeset, issue, artist, **credit)
    if side == SIDES[1]:
        _approve(changeset, editor)
        changeset = _reserve(client, editor, issue)
    return changeset


def _publish(client, editor, issue, artist, **credit):
    """
    The story of a sequence with a Script credit that has the values of
    credit, added to issue and approved.
    """
    changeset = _change(client, editor, issue, artist, SIDES[0], **credit)
    _approve(changeset, editor)
    return changeset.storyrevisions.get().story


def _another_issue(editor, issue):
    """A second issue of the series of issue, as approved on the site."""
    changeset = Changeset.objects.create(state=states.OPEN, indexer=editor,
                                         change_type=CTYPES['issue_add'])
    revision = IssueRevision.objects.create(
      changeset=changeset, series=issue.series, after=issue, number='43',
      indicia_publisher=issue.indicia_publisher, no_title=True,
      no_volume=True, no_isbn=True, no_barcode=True, no_rating=True,
      indicia_frequency='monthly', page_count=8)
    revision.brand_emblem.set(issue.brand_emblem.all())
    revision.indicia_printer.set(issue.indicia_printer.all())
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return revision.issue


def _get(client, editor, url):
    """The page at url as the editor sees it; it must answer 200."""
    client.force_login(editor)
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _preview(client, editor, issue_revision):
    """The preview of issue_revision as the editor sees it."""
    return _get(client, editor, reverse(
      'preview_revision',
      kwargs={'model_name': 'issue', 'id': issue_revision.id}))


@pytest.mark.django_db
@pytest.mark.parametrize('side', SIDES)
def test_preview_credit_label_is_not_a_history_link(
  client, editor, artist, any_added_issue, side):
    """
    On the preview of a change the Script label of a sequence is plain:
    a history link there would ask the story whose id is the revision's.
    """
    changeset = _change(client, editor, any_added_issue, artist, side)
    page = _preview(client, editor, changeset.issuerevisions.get())
    assert 'Script:' in page
    assert '/script/history/' not in page


@pytest.mark.django_db
def test_preview_editing_label_of_a_new_issue_is_not_a_history_link(
  client, editor, any_added_issue_rev):
    """
    On the preview of an issue that is not in the database yet the Editing
    label is plain: there is no issue whose history it could show.
    """
    assert any_added_issue_rev.issue is None
    page = _preview(client, editor, any_added_issue_rev)
    assert 'Editing:' in page
    assert '/editing/history/' not in page


@pytest.mark.django_db
def test_preview_editing_label_of_an_issue_keeps_its_history_link(
  client, editor, any_added_issue):
    """
    On the preview of a change of an issue in the database the Editing
    label links to the history of that issue, and the link answers.
    """
    changeset = _reserve(client, editor, any_added_issue)
    page = _preview(client, editor, changeset.issuerevisions.get())
    url = '/issue/%d/editing/history/' % any_added_issue.id
    assert 'hx-get="%s"' % url in page
    _get(client, editor, url)


@pytest.mark.django_db
@pytest.mark.parametrize('side', SIDES)
def test_preview_shows_the_source_of_a_sequence_credit_as_text(
  client, editor, artist, any_added_issue, side):
    """
    On the preview of a change a sourced credit of a sequence shows its
    source: a link there would ask the credit whose id is the revision's.
    """
    changeset = _change(client, editor, any_added_issue, artist, side,
                        **SOURCED)
    page = _preview(client, editor, changeset.issuerevisions.get())
    assert 'hx-get="/credit/' not in page
    assert SOURCE_TEXT in page


@pytest.mark.django_db
def test_preview_shows_the_source_of_an_editing_credit_as_text(
  client, editor, sourced_issue):
    """On the preview a sourced Editing credit of the issue shows its
    source, not a link to it."""
    changeset = _reserve(client, editor, sourced_issue)
    page = _preview(client, editor, changeset.issuerevisions.get())
    assert 'hx-get="/issue_credit/' not in page
    assert SOURCE_TEXT in page


@pytest.mark.django_db
@pytest.mark.parametrize('credit_type', ('script', 'editing'))
def test_credit_history_shows_the_source_of_the_first_change_as_text(
  client, editor, artist, sourced_issue, credit_type):
    """
    The history of a credit starts with the first approved revision: a
    sourced credit there shows its source, not a link to it.
    """
    if credit_type == 'script':
        story = _publish(client, editor, sourced_issue, artist, **SOURCED)
        url = '/story/%d/script/history/' % story.id
    else:
        url = '/issue/%d/editing/history/' % sourced_issue.id
    page = _get(client, editor, url)
    assert '/source/' not in page
    assert SOURCE_TEXT in page


@pytest.mark.django_db
@pytest.mark.parametrize('base_in_change', (False, True))
def test_variant_preview_links_only_published_sequences(
  client, editor, artist, any_added_issue, variant_add_values,
  base_in_change):
    """
    The preview of a variant with its own cover shows this cover and the
    sequences of its base issue. The cover has no links. The sequence of
    the base keeps its own when the base is not in the change, since it is
    the published one then; else it is a revision too and has none.
    """
    story = _publish(client, editor, any_added_issue, artist, **SOURCED)
    brand = variant_add_values.pop('brand_emblem')
    if base_in_change:
        changeset = _reserve(client, editor, any_added_issue)
        changeset.change_type = CTYPES['variant_add']
    else:
        changeset = Changeset(state=states.OPEN, indexer=editor,
                              change_type=CTYPES['issue_add'])
    changeset.save()
    variant = IssueRevision.objects.create(
      changeset=changeset, variant_cover_status=VCS_Codes.ARTWORK_DIFFERENCE,
      **variant_add_values)
    variant.brand_emblem.set([brand])
    _add_sequence(changeset, None, artist, kind='cover', **SOURCED)
    page = _preview(client, editor, variant)
    credit = StoryCredit.objects.get(story=story)
    links = 0 if base_in_change else 1
    assert page.count('Script:') == 2
    assert page.count('/script/history/') == links
    assert page.count('/story/%d/script/history/' % story.id) == links
    assert page.count('hx-get="/credit/') == links
    assert page.count('/credit/%d/source/' % credit.id) == links
    assert page.count(SOURCE_TEXT) == 2 - links


@pytest.mark.django_db
def test_remove_new_sequence_page_label_is_not_a_history_link(
  client, editor, artist, any_added_issue):
    """The page that asks to remove an added sequence shows plain labels."""
    changeset = _change(client, editor, any_added_issue, artist, SIDES[0])
    revision = changeset.storyrevisions.get()
    page = _get(client, editor, reverse('remove_story_revision',
                                        kwargs={'id': revision.id}))
    assert 'Script:' in page
    assert '/script/history/' not in page


@pytest.mark.django_db
def test_copy_sequence_page_label_is_not_a_history_link(
  client, editor, artist, any_added_issue):
    """The page that confirms the copy of a sequence of the change shows
    plain labels."""
    changeset = _change(client, editor, any_added_issue, artist, SIDES[0])
    issue_revision = changeset.issuerevisions.get()
    page = _get(client, editor, reverse(
      'copy_story_revision',
      kwargs={'issue_revision_id': issue_revision.id,
              'changeset_id': changeset.id})
      + '?copied_sequence_number=0')
    assert 'Script:' in page
    assert '/script/history/' not in page


@pytest.mark.django_db
def test_remove_reprint_page_links_only_the_published_side(
  client, editor, artist, any_added_issue):
    """
    The page that asks to remove a reprint link between a published
    sequence and one added in the change: the published one keeps its
    history link, the added one is plain.
    """
    published = _publish(client, editor,
                         _another_issue(editor, any_added_issue), artist)
    changeset = _change(client, editor, any_added_issue, artist, SIDES[0])
    added = changeset.storyrevisions.get()
    reprint = ReprintRevision.objects.create(
      changeset=changeset, origin=published, target_revision=added)
    page = _get(client, editor, reverse('remove_reprint_revision',
                                        kwargs={'id': reprint.id}))
    assert page.count('Script:') == 2
    assert page.count('/script/history/') == 1
    assert 'hx-get="/story/%d/script/history/"' % published.id in page


@pytest.mark.django_db
@pytest.mark.parametrize('page_kind', ('matching sequence', 'single copy',
                                       'multiple copy'))
def test_copy_of_a_published_sequence_keeps_its_history_link(
  client, editor, artist, any_added_issue, page_kind):
    """
    The pages that confirm the copy of a published sequence into another
    issue show the published one: its Script label links to its history.
    """
    story = _publish(client, editor, any_added_issue, artist)
    changeset = _reserve(client, editor,
                         _another_issue(editor, any_added_issue))
    issue_revision = changeset.issuerevisions.get()
    if page_kind == 'matching sequence':
        reprint = ReprintRevision.objects.create(
          changeset=changeset, origin=story,
          target_issue=issue_revision.issue)
        response = client.get(reverse(
          'create_matching_sequence',
          kwargs={'reprint_revision_id': reprint.id, 'story_id': story.id,
                  'issue_id': issue_revision.issue.id}))
    elif page_kind == 'single copy':
        # a plan that is not the current one asks to confirm again
        response = client.post(
          reverse('confirm_copy_story',
                  kwargs={'issue_revision_id': issue_revision.id,
                          'story_id': story.id, 'sequence_number': 0}),
          {'cover_plan': 'outdated'})
    else:
        selection = client.get(
          reverse('add_story',
                  kwargs={'issue_revision_id': issue_revision.id,
                          'changeset_id': changeset.id}),
          {'copy': '1', 'added_sequence_number': '0'})
        assert selection.status_code == 302
        session = client.session
        session['cached_stories'] = [story.id]
        session.save()
        response = client.post(selection.url, {
          'copy_selected_cached_objects': 'story',
          'cached_objects': ['story_%d' % story.id]})
    assert response.status_code == 200
    page = response.content.decode()
    assert page.count('/script/history/') == 1
    assert 'hx-get="/story/%d/script/history/"' % story.id in page
    assert not changeset.storyrevisions.exists()


@pytest.mark.django_db
def test_published_issue_keeps_its_source_links(
  client, editor, artist, sourced_issue):
    """
    The published issue page links "(sourced)" of a sequence credit and of
    an Editing credit to their sources, and both links show the source.
    """
    story = _publish(client, editor, sourced_issue, artist, **SOURCED)
    page = _get(client, editor, reverse(
      'show_issue', kwargs={'issue_id': sourced_issue.id}))
    for url in (
      '/credit/%d/source/' % StoryCredit.objects.get(story=story).id,
      '/issue_credit/%d/source/' % IssueCredit.objects.get(
        issue=sourced_issue).id):
        assert 'hx-get="%s"' % url in page
        assert SOURCE in _get(client, editor, url)


@pytest.mark.django_db
def test_published_issue_keeps_its_history_links(
  client, editor, artist, any_added_issue):
    """
    The published issue page still links the Script label of a sequence to
    the history of that story, and the Editing label to the issue's; the
    story's link answers.
    """
    story = _publish(client, editor, any_added_issue, artist)
    page = _get(client, editor, reverse('show_issue',
                                        kwargs={'issue_id':
                                                any_added_issue.id}))
    assert 'hx-get="/story/%d/script/history/"' % story.id in page
    assert ('hx-get="/issue/%d/editing/history/"' % any_added_issue.id
            in page)
    _get(client, editor, '/story/%d/script/history/' % story.id)
