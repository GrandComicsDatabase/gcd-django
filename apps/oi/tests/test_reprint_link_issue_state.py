"""
The index status of an issue follows the approval of its reprint links,
see #693.

An issue without sequences has "some data" only through a reprint link
that joins it at issue level (Issue.set_indexed_status).  The "issue
indexes" count holds only issues above "some data" (Issue.stat_counts and
CountStats.init_stats), so a link alone never changes it.
"""

import re

import pytest

from django.contrib.auth.models import Permission, User
from django.db import connection, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    INDEXED, Issue, Reprint, SeriesPublicationType, Story, StoryType)
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (
    Changeset, IssueRevision, ReprintRevision, RevisionLock, SeriesRevision,
    StoryRevision, CTYPES, _get_revision_lock)
from apps.oi.tests.lock_waits import wait_for_lock_waits
from apps.oi.tests.test_delete_indicia_publisher_in_use import (
    _approval_started, _approve_change, _held)
from apps.stats.models import CountStats


pytestmark = pytest.mark.django_db

# The queries of the approval of a link between two sequences, measured
# on the code before #693: a link between sequences does not change the
# index status of their issues, so its approval runs no more queries.
STORY_LINK_APPROVAL_QUERIES = 54


@pytest.fixture
def approver(any_country):
    """An editor who approves the changes of the tests."""
    user = User.objects.create_user('approver', password='approver')
    Indexer.objects.create(user=user, country=any_country)
    return user


@pytest.fixture
def language_stats(any_language):
    """
    Make the statistics of the test language, which the commits update.
    Without them the first update makes them and skips the change.
    """
    if not CountStats.objects.filter(language=any_language).exists():
        CountStats.objects.init_stats(language=any_language)


def _open_change(indexer, change_type=CTYPES['issue']):
    """
    Return an open change, by default of an issue, where reprint links
    are edited.
    """
    return Changeset.objects.create(state=states.OPEN, indexer=indexer,
                                    change_type=change_type)


def _approve(changeset, approver):
    """
    Send the change to review and approve it, as an editor does.  The
    approval runs in a transaction of its own, as the approve view runs
    in the one of its request, since the approval locks rows.
    """
    changeset.approver = approver
    changeset.state = states.REVIEWING
    changeset.save()
    with transaction.atomic():
        changeset.approve(notes='')


def _approved(indexer, approver, revision_class, **values):
    """Add an object through an approved change and return the revision."""
    changeset = _open_change(indexer)
    revision = revision_class.objects.create(changeset=changeset, **values)
    _approve(changeset, approver)
    return revision_class.objects.get(id=revision.id)


def _add_issue(indexer, approver, series, like, number, after=None):
    """
    Add an issue without sequences to the series, with the indicia
    publisher of the issue like.
    """
    revision = _approved(
      indexer, approver, IssueRevision, number=number, after=after,
      series=series, indicia_publisher=like.indicia_publisher,
      no_title=True, no_volume=True, no_isbn=True, no_barcode=True,
      no_rating=True, no_brand=True, no_indicia_frequency=True,
      publication_date='February 1947', key_date='1947-02-00',
      page_count=32)
    return Issue.objects.get(id=revision.issue.id)


def _add_sequence(indexer, approver, issue, type_name, page_count=2):
    """Add a sequence of the given type to the issue."""
    revision = _approved(
      indexer, approver, StoryRevision, issue=issue, sequence_number=0,
      title='Some Title', type=StoryType.objects.get(name=type_name),
      feature='Test Feature', page_count=page_count, script='Some Writer',
      pencils='Some Penciller', inks='Some Inker', no_colors=True,
      letters='Some Letterer', no_editing=True)
    return Story.objects.get(id=revision.story.id)


def _existing_link(indexer, approver, origin_issue, target_issue):
    """
    Return an approved link between two issues, with the index status
    that Issue.set_indexed_status gives its issues, as a later sequence
    change of the issues sets it.
    """
    _approved(indexer, approver, ReprintRevision, origin_issue=origin_issue,
              target_issue=target_issue)
    reprint = Reprint.objects.get(origin_issue=origin_issue,
                                  target_issue=target_issue)
    for issue in (origin_issue, target_issue):
        Issue.objects.get(id=issue.id).set_indexed_status()
    return reprint


def _change_link(indexer, reprint):
    """Reserve the link as the reprint edit page does; return the revision."""
    changeset = _open_change(indexer)
    RevisionLock.objects.create(locked_object=reprint, changeset=changeset)
    return ReprintRevision.clone(reprint, changeset=changeset)


def _status(issue):
    """The index status of the issue as stored."""
    return Issue.objects.get(id=issue.id).is_indexed


def _issue_indexes(series):
    """The "issue indexes" counts: total, of the language, of the country."""
    stats = CountStats.objects.filter(name='issue indexes')
    return (stats.get(language=None, country=None).count,
            stats.get(language=series.language, country=None).count,
            stats.get(language=None, country=series.country).count)


@pytest.fixture
def storyless(any_added_issue, any_added_variant, any_indexer, approver,
              language_stats):
    """
    Two issues of a comics series without sequences; the target has a
    variant.
    """
    target = any_added_issue
    origin = _add_issue(any_indexer, approver, target.series, target, '43',
                        after=target)
    assert _status(target) == INDEXED['skeleton']
    assert _status(any_added_variant) == INDEXED['skeleton']
    assert _status(origin) == INDEXED['skeleton']
    return {'origin': origin, 'target': target,
            'variant': any_added_variant, 'series': target.series}


def test_added_link_gives_storyless_issues_some_data(storyless, any_indexer,
                                                     approver):
    """
    An approved link between two issues gives both "some data", and the
    variant of the target follows its base issue.
    """
    _approved(any_indexer, approver, ReprintRevision,
              origin_issue=storyless['origin'],
              target_issue=storyless['target'])

    assert _status(storyless['target']) == INDEXED['some_data']
    assert _status(storyless['variant']) == INDEXED['some_data']
    assert _status(storyless['origin']) == INDEXED['some_data']


def test_added_link_keeps_issue_indexes(storyless, any_indexer, approver):
    """
    "Some data" is not counted as an issue index, so the approval of a
    link between two issues without sequences keeps the count.
    """
    before = _issue_indexes(storyless['series'])

    _approved(any_indexer, approver, ReprintRevision,
              origin_issue=storyless['origin'],
              target_issue=storyless['target'])

    assert _issue_indexes(storyless['series']) == before


def test_deleted_link_returns_issues_to_skeleton(storyless, any_indexer,
                                                 approver):
    """
    The approved deletion of the only link of two issues without
    sequences returns both to skeleton, and the count stays.
    """
    reprint = _existing_link(any_indexer, approver, storyless['origin'],
                             storyless['target'])
    assert _status(storyless['target']) == INDEXED['some_data']
    assert _status(storyless['origin']) == INDEXED['some_data']
    before = _issue_indexes(storyless['series'])
    revision = _change_link(any_indexer, reprint)
    revision.deleted = True
    revision.save()

    _approve(revision.changeset, approver)

    assert not Reprint.objects.filter(id=reprint.id).exists()
    assert _status(storyless['target']) == INDEXED['skeleton']
    assert _status(storyless['variant']) == INDEXED['skeleton']
    assert _status(storyless['origin']) == INDEXED['skeleton']
    assert _issue_indexes(storyless['series']) == before


def test_moved_link_moves_some_data(storyless, any_indexer, approver):
    """
    An approved edit that moves the target of the link to another issue
    without sequences moves "some data" with it.
    """
    other = _add_issue(any_indexer, approver, storyless['series'],
                       storyless['origin'], '44', after=storyless['origin'])
    reprint = _existing_link(any_indexer, approver, storyless['origin'],
                             storyless['target'])
    revision = _change_link(any_indexer, reprint)
    revision.target_issue = other
    revision.save()

    _approve(revision.changeset, approver)

    assert Reprint.objects.get(id=reprint.id).target_issue == other
    assert _status(storyless['target']) == INDEXED['skeleton']
    assert _status(storyless['variant']) == INDEXED['skeleton']
    assert _status(other) == INDEXED['some_data']
    assert _status(storyless['origin']) == INDEXED['some_data']


def test_story_link_keeps_status_and_queries(storyless, any_indexer,
                                             approver,
                                             django_assert_num_queries):
    """
    A link between two sequences leaves the index status of their issues
    as it is, and its approval runs as many queries as before #693.
    """
    origin = _add_sequence(any_indexer, approver, storyless['origin'],
                           'comic story')
    target = _add_sequence(any_indexer, approver, storyless['target'],
                           'comic story')
    statuses = (_status(storyless['origin']), _status(storyless['target']))
    assert statuses == (INDEXED['partial'], INDEXED['partial'])
    changeset = _open_change(any_indexer)
    ReprintRevision.objects.create(changeset=changeset, origin=origin,
                                   target=target)
    changeset.approver = approver
    changeset.state = states.REVIEWING
    changeset.save()

    with django_assert_num_queries(STORY_LINK_APPROVAL_QUERIES):
        changeset.approve(notes='')

    assert Reprint.objects.filter(origin=origin, target=target).exists()
    assert (_status(storyless['origin']),
            _status(storyless['target'])) == statuses


def test_sequence_counts_only_past_some_data(storyless, any_indexer,
                                             approver):
    """
    A cover sequence gives a skeleton issue "some data" and keeps the
    "issue indexes" count; a comic story takes it past "some data" and
    adds it to the count, as the recount (CountStats.init_stats) does.
    """
    issue = storyless['target']
    before = _issue_indexes(storyless['series'])

    _add_sequence(any_indexer, approver, issue, 'cover', page_count=1)

    assert _status(issue) == INDEXED['some_data']
    assert _issue_indexes(storyless['series']) == before

    _add_sequence(any_indexer, approver, issue, 'comic story')

    assert _status(issue) == INDEXED['partial']
    assert _issue_indexes(storyless['series']) == tuple(
      count + 1 for count in before)


def _non_comics_series(indexer, approver, publisher, country, language):
    """Add a series that is not a comics publication."""
    changeset = _open_change(indexer, CTYPES['series'])
    series_revision = SeriesRevision.objects.create(
      changeset=changeset, name='Some Magazine', year_began=1950,
      publication_type=SeriesPublicationType.objects.get_or_create(
        name='magazine')[0],
      is_comics_publication=False, country=country,
      language=language, publisher=publisher,
      has_volume=True, has_issue_title=True, has_indicia_frequency=True,
      has_barcode=True, has_isbn=True, has_rating=True)
    _approve(changeset, approver)
    return SeriesRevision.objects.get(id=series_revision.id).series


def test_link_on_non_comics_issue(any_added_issue, any_added_publisher,
                                  any_country, any_language, any_indexer,
                                  approver, language_stats):
    """
    A link gives "some data" to an issue without sequences of a series
    that is not a comics publication too, and keeps the counts.
    """
    series = _non_comics_series(any_indexer, approver, any_added_publisher,
                                any_country, any_language)
    issue = _add_issue(any_indexer, approver, series, any_added_issue, '1')
    before = _issue_indexes(series)

    _approved(any_indexer, approver, ReprintRevision,
              origin_issue=any_added_issue, target_issue=issue)

    assert _status(issue) == INDEXED['some_data']
    assert _issue_indexes(series) == before


def test_count_follows_status_set_by_link(storyless, any_indexer, approver):
    """
    When the approval of a link sets an issue with a comic story past
    "some data", because its stored status was behind its sequences, the
    "issue indexes" count follows the change, as after a sequence change.
    The test puts the stored status behind by hand, so the count it starts
    from already holds the issue: only the added 1 is checked.
    """
    _add_sequence(any_indexer, approver, storyless['target'], 'comic story')
    Issue.objects.filter(id=storyless['target'].id).update(
      is_indexed=INDEXED['skeleton'])
    before = _issue_indexes(storyless['series'])

    _approved(any_indexer, approver, ReprintRevision,
              origin_issue=storyless['origin'],
              target_issue=storyless['target'])

    assert _status(storyless['target']) == INDEXED['partial']
    assert _issue_indexes(storyless['series']) == tuple(
      count + 1 for count in before)


def test_link_from_sequence_to_issue(storyless, any_indexer, approver):
    """
    A link from a sequence to an issue gives "some data" only to the
    issue end; an edit that moves that end to a sequence of another issue
    returns the issue to skeleton.
    """
    origin = _add_sequence(any_indexer, approver, storyless['origin'],
                           'comic story')
    other = _add_issue(any_indexer, approver, storyless['series'],
                       storyless['origin'], '44', after=storyless['origin'])
    other_story = _add_sequence(any_indexer, approver, other, 'comic story')
    _approved(any_indexer, approver, ReprintRevision, origin=origin,
              target_issue=storyless['target'])

    assert _status(storyless['target']) == INDEXED['some_data']
    assert _status(storyless['variant']) == INDEXED['some_data']
    assert _status(storyless['origin']) == INDEXED['partial']

    reprint = Reprint.objects.get(origin=origin,
                                  target_issue=storyless['target'])
    revision = _change_link(any_indexer, reprint)
    revision.target = other_story
    revision.target_issue = other
    revision.save()

    _approve(revision.changeset, approver)

    assert Reprint.objects.get(id=reprint.id).target == other_story
    assert _status(storyless['target']) == INDEXED['skeleton']
    assert _status(storyless['variant']) == INDEXED['skeleton']
    assert _status(other) == INDEXED['partial']


def test_edited_link_counts_issue_once(storyless, any_indexer, approver):
    """
    An edit of the notes of a link sets the index status of its issues
    once: an issue whose stored status was behind its comic story adds 1
    to the "issue indexes" count, not 2.
    """
    reprint = _existing_link(any_indexer, approver, storyless['origin'],
                             storyless['target'])
    _add_sequence(any_indexer, approver, storyless['target'], 'comic story')
    Issue.objects.filter(id=storyless['target'].id).update(
      is_indexed=INDEXED['skeleton'])
    before = _issue_indexes(storyless['series'])
    revision = _change_link(any_indexer, reprint)
    revision.notes = 'Some note'
    revision.save()

    _approve(revision.changeset, approver)

    assert _status(storyless['target']) == INDEXED['partial']
    assert _issue_indexes(storyless['series']) == tuple(
      count + 1 for count in before)


def test_non_comics_issue_past_some_data_keeps_counts(
        any_added_issue, any_added_publisher, any_country, any_language,
        any_indexer, approver, language_stats):
    """
    An issue of a series that is not a comics publication is never an
    issue index: a link that sets it past "some data" keeps the counts.
    """
    series = _non_comics_series(any_indexer, approver, any_added_publisher,
                                any_country, any_language)
    issue = _add_issue(any_indexer, approver, series, any_added_issue, '1')
    _add_sequence(any_indexer, approver, issue, 'comic story')
    Issue.objects.filter(id=issue.id).update(is_indexed=INDEXED['skeleton'])
    before = _issue_indexes(series)

    _approved(any_indexer, approver, ReprintRevision,
              origin_issue=any_added_issue, target_issue=issue)

    assert _status(issue) == INDEXED['partial']
    assert _issue_indexes(series) == before


def test_deleted_link_takes_issue_out_of_count(storyless, any_indexer,
                                               approver):
    """
    When the deletion of a link sets an issue from above "some data" to
    skeleton, the "issue indexes" count loses 1, as after a sequence
    change.  The test puts the stored status above "some data" by hand.
    """
    reprint = _existing_link(any_indexer, approver, storyless['origin'],
                             storyless['target'])
    Issue.objects.filter(id=storyless['target'].id).update(
      is_indexed=INDEXED['partial'])
    before = _issue_indexes(storyless['series'])
    revision = _change_link(any_indexer, reprint)
    revision.deleted = True
    revision.save()

    _approve(revision.changeset, approver)

    assert _status(storyless['target']) == INDEXED['skeleton']
    assert _issue_indexes(storyless['series']) == tuple(
      count - 1 for count in before)


def _status_queries(issue):
    """
    Put the stored status of the issue behind by hand, set it again and
    return the number of queries that set_indexed_status ran.
    """
    Issue.objects.filter(id=issue.id).update(is_indexed=INDEXED['partial'])
    issue = Issue.objects.get(id=issue.id)
    with CaptureQueriesContext(connection) as queries:
        issue.set_indexed_status()
    return len(queries.captured_queries)


def test_variants_follow_in_constant_queries(storyless, any_indexer,
                                             approver):
    """
    The variants follow the status of their base issue with the same
    number of queries for one variant and for three.
    """
    target = storyless['target']
    one_variant = _status_queries(target)
    for name in ('Second Variant', 'Third Variant'):
        _approved(any_indexer, approver, IssueRevision, variant_of=target,
                  variant_name=name, series=target.series,
                  indicia_publisher=target.indicia_publisher)
    variants = Issue.objects.filter(variant_of=target)
    assert variants.count() == 3

    three_variants = _status_queries(target)

    assert three_variants == one_variant
    assert _status(target) == INDEXED['skeleton']
    assert list(variants.values_list('is_indexed', flat=True)) == [
      INDEXED['skeleton']] * 3


def test_deleted_variant_keeps_its_status(storyless, any_indexer, approver):
    """
    A deleted variant keeps its status when its base issue gets "some
    data" from a link: only the active variants follow, as
    Issue.active_variants() gives them to set_indexed_status before #693.
    """
    variant = storyless['variant']
    Issue.objects.filter(id=variant.id).update(deleted=True)

    _approved(any_indexer, approver, ReprintRevision,
              origin_issue=storyless['origin'],
              target_issue=storyless['target'])

    assert _status(storyless['target']) == INDEXED['some_data']
    assert _status(variant) == INDEXED['skeleton']


def test_link_that_keeps_status_writes_no_issue(storyless, any_indexer,
                                                approver):
    """
    A second link between the same issues keeps their status, so their
    rows and the variant's are not written: set_indexed_status saves only
    a changed status, as it does before #693 and as #892 asks for the
    columns of a save.
    """
    _existing_link(any_indexer, approver, storyless['origin'],
                   storyless['target'])
    issues = Issue.objects.filter(id__in=[
      storyless['origin'].id, storyless['target'].id,
      storyless['variant'].id])
    issues.update(modified='2001-01-01 00:00:00')
    before = sorted(issues.values_list('id', 'is_indexed', 'modified'))

    _approved(any_indexer, approver, ReprintRevision,
              origin_issue=storyless['origin'],
              target_issue=storyless['target'])

    assert sorted(issues.values_list('id', 'is_indexed', 'modified')) == (
      before)
    assert _status(storyless['target']) == INDEXED['some_data']


def _issue_of_new_series(indexer, approver, like, name):
    """
    Add a comics series with the given name, of the publisher of the
    issue like; return its one issue, which has no sequences.

    The approval of an issue change writes the row of the series of the
    issue, so two approvals that run at once wait for each other there
    when their issues are in one series.
    """
    changeset = _open_change(indexer, CTYPES['series'])
    revision = SeriesRevision.objects.create(
      changeset=changeset, name=name, year_began=1947,
      publication_type=like.series.publication_type,
      is_comics_publication=True, country=like.series.country,
      language=like.series.language, publisher=like.series.publisher,
      has_volume=True, has_issue_title=True, has_indicia_frequency=True,
      has_barcode=True, has_isbn=True, has_rating=True)
    _approve(changeset, approver)
    series = SeriesRevision.objects.get(id=revision.id).series
    return _add_issue(indexer, approver, series, like, '1')


def _issue_change(indexer, approver, issue):
    """
    Return a change of the issue in review with its approver, as the
    issue edit page makes it: it holds the lock and a revision of the
    issue, and the links of the issue are edited in it.
    """
    changeset = Changeset.objects.create(
      state=states.REVIEWING, indexer=indexer, approver=approver,
      change_type=CTYPES['issue'])
    assert _get_revision_lock(issue, changeset=changeset)
    IssueRevision.clone(data_object=issue, changeset=changeset)
    return changeset


def _link_in(changeset, reprint):
    """
    Reserve the link in the change, as the reprint edit page does;
    return the revision.
    """
    RevisionLock.objects.create(locked_object=reprint, changeset=changeset)
    return ReprintRevision.clone(reprint, changeset=changeset)


def _approving_client(approver):
    """Return a client of the approver, who may edit and approve changes."""
    approver.user_permissions.set(Permission.objects.filter(
      codename__in=['can_reserve', 'can_approve'],
      content_type__app_label='indexer'))
    assert approver.user_permissions.count() == 2
    client = Client()
    client.force_login(approver)
    return client


def _answer(thread, result):
    """
    Wait for the approval started in the thread; return the status of
    its response, or the error that ended it.
    """
    thread.join(60)
    response = result['response']
    return getattr(response, 'status_code', response)


def _lock_row(revision):
    """Lock the row of the revision, as a request that saves it does."""
    list(type(revision).objects.select_for_update().filter(id=revision.id))


@pytest.mark.django_db(transaction=True)
def test_approvals_at_the_same_moment_keep_the_status(
        storyless, any_indexer, approver):
    """
    Approvals that really run at once, each in a transaction of its own;
    the cases share one test, since a transactional test empties the
    database when it ends.

    Two requests approve two changes of two issues of two series; each
    change has a link to the same third issue, which has no sequences.
    The second approval waits for the first one, then counts the links
    that the first one left: the stored status of the third issue agrees
    with its links, and no approval ends with an error.
    """
    shared = storyless['target']
    first, second, third = (
      _issue_of_new_series(any_indexer, approver, shared, name)
      for name in ('First Series', 'Second Series', 'Third Series'))
    clients = [_approving_client(approver), _approving_client(approver)]

    # One approval deletes the only link of the shared issue while the
    # other one, not yet committed, has added a link to it.
    only_link = _existing_link(any_indexer, approver, first, shared)
    deletes = _issue_change(any_indexer, approver, first)
    revision = _link_in(deletes, only_link)
    revision.deleted = True
    revision.save()
    adds = _issue_change(any_indexer, approver, second)
    ReprintRevision.objects.create(changeset=adds, origin_issue=second,
                                   target_issue=shared)
    with _held(lambda: _approve_change(adds)):
        thread, result = _approval_started(clients[0], deletes)
        wait_for_lock_waits('gcd_issue')

    assert _answer(thread, result) == 302
    assert Changeset.objects.get(id=deletes.id).state == states.APPROVED
    assert Changeset.objects.get(id=adds.id).state == states.APPROVED
    assert not Reprint.objects.filter(id=only_link.id).exists()
    kept_link = Reprint.objects.get(origin_issue=second, target_issue=shared)
    assert _status(shared) == INDEXED['some_data']
    assert _status(storyless['variant']) == INDEXED['some_data']
    assert _status(first) == INDEXED['skeleton']
    assert _status(second) == INDEXED['some_data']

    # Two approvals each add a link to the same skeleton issue; the one
    # of the second issue has written its link and waits to save its
    # revision when the other one starts.
    assert _status(third) == INDEXED['skeleton']
    of_first = _issue_change(any_indexer, approver, first)
    ReprintRevision.objects.create(changeset=of_first, origin_issue=first,
                                   target_issue=third)
    of_second = _issue_change(any_indexer, approver, second)
    revision = ReprintRevision.objects.create(
      changeset=of_second, origin_issue=second, target_issue=third)
    with _held(lambda: _lock_row(revision)):
        second_thread, second_result = _approval_started(clients[1],
                                                         of_second)
        wait_for_lock_waits(ReprintRevision._meta.db_table)
        first_thread, first_result = _approval_started(clients[0], of_first)
        wait_for_lock_waits('gcd_issue')

    assert (_answer(first_thread, first_result),
            _answer(second_thread, second_result)) == (302, 302)
    assert Reprint.objects.filter(target_issue=third).count() == 2
    assert _status(third) == INDEXED['some_data']
    assert _status(first) == INDEXED['some_data']

    # One approval moves the only link of the shared issue to another
    # issue while the other one, not yet committed, has added a link to
    # the shared issue: the issue that the link leaves waits too.
    moves = _issue_change(any_indexer, approver, second)
    revision = _link_in(moves, kept_link)
    revision.target_issue = first
    revision.save()
    adds = _issue_change(any_indexer, approver, third)
    ReprintRevision.objects.create(changeset=adds, origin_issue=third,
                                   target_issue=shared)
    with _held(lambda: _approve_change(adds)):
        thread, result = _approval_started(clients[0], moves)
        wait_for_lock_waits('gcd_issue')

    assert _answer(thread, result) == 302
    assert Reprint.objects.get(id=kept_link.id).target_issue == first
    assert Reprint.objects.filter(origin_issue=third,
                                  target_issue=shared).exists()
    assert _status(shared) == INDEXED['some_data']
    assert _status(storyless['variant']) == INDEXED['some_data']


@pytest.mark.django_db(transaction=True)
def test_issue_change_during_link_approval_keeps_the_status(
        storyless, any_indexer, approver):
    """
    An editor approves a change of an issue without sequences, which
    changes only its price, while another approval, not yet committed,
    has given the issue its first link.  The approval of the issue
    change waits for the other one, then saves the issue with the status
    that the link gave it, and the series page shows that status.
    """
    issue = storyless['target']
    other = _issue_of_new_series(any_indexer, approver, issue,
                                 'Other Series')
    client = _approving_client(approver)
    change = _issue_change(any_indexer, approver, issue)
    revision = IssueRevision.objects.get(changeset=change)
    revision.price = '0.25 USD'
    revision.save()
    adds = _issue_change(any_indexer, approver, other)
    ReprintRevision.objects.create(changeset=adds, origin_issue=other,
                                   target_issue=issue)

    with _held(lambda: _approve_change(adds)):
        thread, result = _approval_started(client, change)
        wait_for_lock_waits('gcd_issue')

    assert _answer(thread, result) == 302
    saved = Issue.objects.get(id=issue.id)
    assert saved.price == '0.25 USD'
    assert Reprint.objects.filter(origin_issue=other,
                                  target_issue=issue).exists()
    assert saved.is_indexed == INDEXED['some_data']
    page = Client().get(reverse('show_series',
                                kwargs={'series_id': issue.series_id}))
    box = re.search('<div class="border ([a-z0-9-]*) [^>]*>[^<]*<a [^>]*'
                    'href="%s"' % issue.get_absolute_url(),
                    page.content.decode())
    assert box and box.group(1) == 'bg-green-200', box
