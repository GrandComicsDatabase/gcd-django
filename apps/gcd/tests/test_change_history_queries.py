"""The change history page reads its changes in a few queries.

The page lists every approved change of an object. Each row shows the
fields that the change changed, and for a change of an issue the
changed fields of each sequence. The queries of the page must not grow
with the number of changes it lists.
"""

import re
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.models.signals import post_init
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Character, CharacterNameDetail, \
                            CharacterRole, Cover, Creator, \
                            CreatorNameDetail, CreditType, Group, \
                            GroupNameDetail, Image, ImageType, Issue, \
                            Publisher, Reprint, Series, SeriesBond, \
                            SeriesBondType, Story, StoryType, Universe
from apps.gcd.models.story import CREDIT_TYPES
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, CoverRevision, \
                           CreatorRevision, ImageRevision, \
                           IssueCreditRevision, IssueRevision, \
                           ReprintRevision, SeriesBondRevision, \
                           SeriesRevision, \
                           StoryCharacterRevision, StoryCreditRevision, \
                           StoryGroupRevision, StoryRevision
from apps.stddata.models import Country, Date, Language, Script


pytestmark = pytest.mark.django_db

SEQUENCES = 3


def _user(username, first_name, country):
    """Return a user with its indexer row, as the page links to it."""
    user = get_user_model().objects.create_user(
        username=username, first_name=first_name, last_name='Indexer')
    Indexer.objects.create(user=user, country=country)
    return user


@pytest.fixture
def history():
    """An issue with three sequences, added in one approved change."""
    country, _ = Country.objects.get_or_create(
        code='xh', defaults={'name': 'History test country'})
    language, _ = Language.objects.get_or_create(
        code='xhl', defaults={'name': 'History test language'})
    publisher = Publisher.objects.create(
        name='History Test Publisher', country=country, year_began=1950)
    series = Series.objects.create(
        name='History Test Series', sort_name='History Test Series',
        publisher=publisher, country=country, language=language,
        year_began=1950, is_comics_publication=True)
    issue = Issue.objects.create(
        series=series, number='1', sort_code=1, key_date='1950-01-00')
    story_type = StoryType.objects.get(name='comic story')
    stories = [Story.objects.create(
                 issue=issue, title='Story %d' % number, type=story_type,
                 sequence_number=number, page_count=1)
               for number in range(SEQUENCES)]
    indexer = _user('history_indexer', 'Some', country)
    approver = _user('history_approver', 'Other', country)

    added = _approved_change(indexer, approver)
    revision = IssueRevision.clone(issue, added, fork=True)
    revision.issue = issue
    revision.committed = True
    revision.save()
    for story in stories:
        revision = StoryRevision.clone(story, added, fork=True)
        revision.story = story
        revision.issue = issue
        revision.committed = True
        revision.save()
    return issue, stories, indexer, approver


def _approved_change(indexer, approver):
    """Return an approved change of an issue, as the queue leaves it."""
    return Changeset.objects.create(
        indexer=indexer, approver=approver, state=states.APPROVED,
        change_type=CTYPES['issue'])


def _add_changes(history, count):
    """
    Add count approved changes of the issue. Each one changes the notes
    of the issue and of one sequence; the other sequences are unchanged,
    as an edit of an issue has a revision of each of its sequences. The
    new notes go to the issue and the sequence too, as the approval
    copies them there.
    """
    issue, stories, indexer, approver = history
    for number in range(count):
        change = _approved_change(indexer, approver)
        revision = IssueRevision.clone(issue, change)
        revision.notes = issue.notes = 'Issue note %d' % number
        revision.committed = True
        revision.save()
        Issue.objects.filter(id=issue.id).update(notes=issue.notes)
        changed = stories[number % SEQUENCES]
        for story in stories:
            revision = StoryRevision.clone(story, change)
            if story == changed:
                revision.notes = story.notes = 'Sequence note %d' % number
                Story.objects.filter(id=story.id).update(notes=story.notes)
            revision.committed = True
            revision.save()


def _history_page(client, issue):
    """Return the change history page of the issue and its queries."""
    url = reverse('change_history',
                  kwargs={'model_name': 'issue', 'id': issue.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def _changed_fields(content):
    """Return the text of the Changed Fields cell of each row."""
    cells = re.findall(r'<tr>\s*<td><a href="[^"]*compare[^"]*">'
                       r'.*?</td>.*?</td>.*?</td>\s*<td>(.*?)</td>',
                       content, re.S)
    return [' '.join(re.sub(r'<[^>]+>', ' ', cell).split())
            for cell in cells]


def test_rows_show_the_changed_fields(client, history):
    """
    Each change shows the notes of the issue and the one sequence that
    it changed; the change that added the issue shows that.
    """
    _add_changes(history, 4)
    content, _ = _history_page(client, history[0])
    # the newest change first
    assert _changed_fields(content) == [
        'Notes Sequence 0 : Notes',
        'Notes Sequence 2 : Notes',
        'Notes Sequence 1 : Notes',
        'Notes Sequence 0 : Notes',
        'Issue added Sequence 0 : Sequence added '
        'Sequence 1 : Sequence added Sequence 2 : Sequence added',
    ]


def test_queries_do_not_grow_with_the_changes(client, history):
    """
    The page reads the changes of 1, 5 or 10 listed changes in the same
    number of queries.
    """
    _add_changes(history, 1)
    # the first request also reads the issue content type, which Django
    # then keeps in memory; the counts start from the second request
    _history_page(client, history[0])
    _, one = _history_page(client, history[0])
    _add_changes(history, 4)
    content, five = _history_page(client, history[0])
    assert len(_changed_fields(content)) == 6
    _add_changes(history, 5)
    content, ten = _history_page(client, history[0])
    assert len(_changed_fields(content)) == 11
    assert (one, five, ten) == (one, one, one)


def _add_variant_changes(variant, history, first, count):
    """
    Add count approved changes of the variant, numbered from first, that
    change its notes, as the approval copies them to the variant.
    """
    _, _, indexer, approver = history
    for number in range(first, first + count):
        change = _approved_change(indexer, approver)
        revision = IssueRevision.clone(variant, change)
        revision.notes = 'Variant note %d' % number
        revision.committed = True
        revision.save()
        Issue.objects.filter(id=variant.id).update(notes=revision.notes)


def test_variant_queries_do_not_grow_with_the_changes(client, history):
    """
    The page of a variant reads 1, 5 or 10 listed changes of its notes in
    the same number of queries, and each of these rows shows Notes.
    """
    issue, _, indexer, approver = history
    variant = Issue.objects.create(
        series=issue.series, number='1', sort_code=10,
        key_date='1950-01-00', variant_of=issue, variant_name='Variant')
    revision = IssueRevision.clone(
      variant, _approved_change(indexer, approver), fork=True)
    revision.issue = variant
    revision.committed = True
    revision.save()
    _add_variant_changes(variant, history, 0, 1)
    _history_page(client, variant)
    _, one = _history_page(client, variant)
    _add_variant_changes(variant, history, 1, 4)
    content, five = _history_page(client, variant)
    assert _changed_fields(content)[:5] == ['Notes'] * 5
    assert len(_changed_fields(content)) == 6
    _add_variant_changes(variant, history, 5, 5)
    content, ten = _history_page(client, variant)
    assert _changed_fields(content)[:10] == ['Notes'] * 10
    assert len(_changed_fields(content)) == 11
    assert (one, five, ten) == (one, one, one)


def _reprint_change(history, **links):
    """
    Return an approved change of the issue that changes no field of the
    issue or of its sequences and has one reprint revision with links.
    """
    issue, stories, indexer, approver = history
    change = _approved_change(indexer, approver)
    for revision in [IssueRevision.clone(issue, change)] + \
                    [StoryRevision.clone(story, change) for story in stories]:
        revision.committed = True
        revision.save()
    ReprintRevision.objects.create(changeset=change, **links)
    return change


def _marked(change, issue, prefetched):
    """
    Return has_reprint_revisions of the issue revision and of each
    sequence revision of the change: of the rows that the change history
    page reads with the list of changes, or of rows read one by one.
    """
    if prefetched:
        change = Changeset.objects.prefetch_related(
          *Changeset.history_prefetches(
            'issuerevisions', IssueRevision.objects.filter(issue=issue))) \
          .get(id=change.id)
        [revision] = change.issuerevisions.all()
        stories = change.storyrevisions.all()
    else:
        revision = IssueRevision.objects.get(changeset=change)
        stories = StoryRevision.objects.filter(changeset=change)
    return (revision.has_reprint_revisions(),
            [story.has_reprint_revisions() for story in
             sorted(stories, key=lambda story: story.sequence_number)])


@pytest.fixture
def other_issue(history):
    """A second issue of the series, with one sequence."""
    issue = history[0]
    other = Issue.objects.create(
        series=issue.series, number='2', sort_code=2, key_date='1950-02-00')
    story = Story.objects.create(
        issue=other, title='Other story', type=issue.story_set.first().type,
        sequence_number=0, page_count=1)
    return other, story


@pytest.mark.parametrize('prefetched', [False, True])
def test_sequence_reprint_link_marks_the_sequence(history, other_issue,
                                                  prefetched):
    """
    A reprint revision that links a sequence marks that sequence as
    changed, and not the issue or the other sequences.
    """
    issue, stories, _, _ = history
    change = _reprint_change(history, origin=stories[1], origin_issue=issue,
                             target=other_issue[1],
                             target_issue=other_issue[0])
    assert _marked(change, issue, prefetched) == (
      False, [False, True, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_issue_reprint_link_marks_the_issue(history, other_issue,
                                            prefetched):
    """
    A reprint revision that links the issue itself marks the issue as
    changed, and not its sequences.
    """
    issue = history[0]
    change = _reprint_change(history, origin_issue=issue,
                             target_issue=other_issue[0])
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_issue_reprint_link_as_the_target_marks_the_issue(history,
                                                          other_issue,
                                                          prefetched):
    """
    A reprint revision that links the issue itself as the target, from a
    sequence of another issue, marks the issue as changed, and not its
    sequences, as the check on beta does with the target reprint revisions
    of the issue.
    """
    issue = history[0]
    other, other_story = other_issue
    change = _reprint_change(history, origin=other_story, origin_issue=other,
                             target_issue=issue)
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_moved_reprint_link_marks_the_issue_it_left(history, other_issue,
                                                    prefetched):
    """
    A reprint revision whose previous revision linked a sequence of the
    issue marks the issue as changed once the change is approved.
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')
    previous = ReprintRevision.objects.create(
      changeset=_approved_change(*history[2:]), origin=stories[0],
      origin_issue=issue, target=other_story, target_issue=other)
    change = _reprint_change(history, previous_revision=previous,
                             origin_issue=third, target=other_story,
                             target_issue=other)
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_moved_reprint_link_of_an_open_change_marks_nothing(
        history, other_issue, prefetched):
    """
    A reprint revision whose previous revision linked a sequence of the
    issue does not mark the issue while the change is still open: the
    issue counts it as changed only once the change is approved.
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')
    previous = ReprintRevision.objects.create(
      changeset=_approved_change(*history[2:]), origin=stories[0],
      origin_issue=issue, target=other_story, target_issue=other)
    change = _reprint_change(history, previous_revision=previous,
                             origin_issue=third, target=other_story,
                             target_issue=other)
    Changeset.objects.filter(id=change.id).update(state=states.OPEN)
    assert _marked(change, issue, prefetched) == (
      False, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_changed_reprint_link_marks_what_it_linked(history, other_issue,
                                                   prefetched):
    """
    A reprint revision of an existing reprint link that now links another
    issue marks the sequence and the issue that the link connected.
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')
    from_sequence = Reprint.objects.create(
      origin=stories[2], origin_issue=issue, target=other_story,
      target_issue=other)
    from_issue = Reprint.objects.create(
      origin_issue=issue, target_issue=other)
    change = _reprint_change(history, reprint=from_sequence,
                             origin_issue=third, target=other_story,
                             target_issue=other)
    assert _marked(change, issue, prefetched) == (
      False, [False, False, True])
    ReprintRevision.objects.filter(changeset=change).update(
      reprint=from_issue, target=None)
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_reprint_link_of_an_added_sequence_marks_it(history, other_issue,
                                                    prefetched):
    """
    A reprint revision that links a sequence added in the same change, by
    its revision as the target or as the origin, marks that sequence and
    not the others.
    """
    issue, stories, _, _ = history
    change = _reprint_change(history, origin_issue=other_issue[0],
                             target_issue=issue)
    added = StoryRevision.clone(stories[0], change)
    added.story = None
    added.sequence_number = SEQUENCES
    added.save()
    ReprintRevision.objects.filter(changeset=change).update(
      target_revision=added)
    assert _marked(change, issue, prefetched) == (
      False, [False, False, False, True])
    ReprintRevision.objects.filter(changeset=change).update(
      origin_revision=added, origin_issue=issue, target_revision=None,
      target_issue=other_issue[0])
    assert _marked(change, issue, prefetched) == (
      False, [False, False, False, True])


def _reprint_check_queries(change, issue):
    """
    Return the queries that has_reprint_revisions takes for the issue
    revision and for each sequence revision of the change, read one by
    one as the compare page of a change reads them.
    """
    counts = []
    revisions = [IssueRevision.objects.get(changeset=change, issue=issue)] + \
        list(StoryRevision.objects.filter(changeset=change))
    for revision in revisions:
        with CaptureQueriesContext(connection) as queries:
            revision.has_reprint_revisions()
        counts.append(len(queries))
    return counts


def test_reprint_check_queries_do_not_grow_with_the_links(history,
                                                          other_issue):
    """
    Outside the change history page, has_reprint_revisions of a revision
    takes the same queries for a change with 1 or 6 reprint revisions of
    other issues, each of an existing reprint link and following an
    earlier reprint revision.
    """
    issue, _, indexer, approver = history
    other, other_story = other_issue
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')

    def links():
        """The links of one reprint revision between the other issues."""
        earlier = ReprintRevision.objects.create(
          changeset=_approved_change(indexer, approver), origin=other_story,
          origin_issue=other, target_issue=third)
        reprint = Reprint.objects.create(
          origin=other_story, origin_issue=other, target_issue=third)
        return {'reprint': reprint, 'previous_revision': earlier,
                'origin': other_story, 'origin_issue': other,
                'target_issue': third}

    change = _reprint_change(history, **links())
    one = _reprint_check_queries(change, issue)
    for _ in range(5):
        ReprintRevision.objects.create(changeset=change, **links())
    assert _reprint_check_queries(change, issue) == one


def _reprint_rows_read(change, issue):
    """
    Return the number of reprint revisions that has_reprint_revisions
    reads from the database for the issue revision and for each sequence
    revision of the change, in the order of the sequences, read one by
    one as the compare page of a change reads them.
    """
    revisions = [IssueRevision.objects.get(changeset=change, issue=issue)] + \
        sorted(StoryRevision.objects.filter(changeset=change),
               key=lambda story: story.sequence_number)
    read = []

    def count(sender, instance, **kwargs):
        """Keep each reprint revision made from a row of the database."""
        read.append(instance)

    post_init.connect(count, sender=ReprintRevision)
    try:
        counts = []
        for revision in revisions:
            del read[:]
            revision.has_reprint_revisions()
            counts.append(len(read))
    finally:
        post_init.disconnect(count, sender=ReprintRevision)
    return counts


def _add_other_links(change, history, other_issue, count):
    """
    Add to the change count reprint revisions between the other issue and
    a third issue, each of an existing reprint link and following an
    earlier reprint revision.
    """
    issue, _, indexer, approver = history
    other, other_story = other_issue
    third, _ = Issue.objects.get_or_create(
        series=issue.series, number='3', sort_code=3,
        defaults={'key_date': '1950-03-00'})
    for _ in range(count):
        ReprintRevision.objects.create(
          changeset=change,
          reprint=Reprint.objects.create(
            origin=other_story, origin_issue=other, target_issue=third),
          previous_revision=ReprintRevision.objects.create(
            changeset=_approved_change(indexer, approver),
            origin=other_story, origin_issue=other, target_issue=third),
          origin=other_story, origin_issue=other, target_issue=third)


def test_reprint_check_reads_only_the_links_of_the_revision(history,
                                                            other_issue):
    """
    Outside the change history page, has_reprint_revisions of a revision
    reads only the reprint revisions that link its issue or its sequence:
    a change with one reprint revision from the second sequence reads the
    same rows for each revision after 6 reprint revisions between other
    issues come to the change.
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    change = _reprint_change(history, origin=stories[1], origin_issue=issue,
                             target=other_story, target_issue=other)
    own = _reprint_rows_read(change, issue)
    _add_other_links(change, history, other_issue, 6)
    assert _reprint_rows_read(change, issue) == own


def test_reprint_check_of_an_added_sequence_reads_only_its_links(
        history, other_issue):
    """
    Outside the change history page, has_reprint_revisions of a sequence
    added in the change reads only the reprint revisions that link its
    revision: a change with one reprint revision from the added sequence
    reads the same rows for each revision after 6 reprint revisions
    between other issues come to the change. CodeRabbit asked for this on
    the pull request (discussion_r4985213337).
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    change = _reprint_change(history, origin_issue=issue, target=other_story,
                             target_issue=other)
    added = StoryRevision.clone(stories[0], change)
    added.story = None
    added.sequence_number = SEQUENCES
    added.save()
    ReprintRevision.objects.filter(changeset=change).update(
      origin_revision=added)
    own = _reprint_rows_read(change, issue)
    _add_other_links(change, history, other_issue, 6)
    assert _reprint_rows_read(change, issue) == own


def _linked_reprint_changes(history, other_issue, third, count):
    """
    Add count approved changes of the issue that change no field, each
    with two reprint revisions from the other issue to the third issue,
    of an existing reprint link and following an earlier reprint revision.
    """
    issue, _, indexer, approver = history
    other, other_story = other_issue
    for _ in range(count):
        change = _approved_change(indexer, approver)
        for revision in [IssueRevision.clone(issue, change)] + \
                        [StoryRevision.clone(story, change)
                         for story in history[1]]:
            revision.committed = True
            revision.save()
        for _ in range(2):
            ReprintRevision.objects.create(
              changeset=change,
              reprint=Reprint.objects.create(
                origin=other_story, origin_issue=other, target_issue=third),
              previous_revision=ReprintRevision.objects.create(
                changeset=_approved_change(indexer, approver),
                origin=other_story, origin_issue=other, target_issue=third),
              origin=other_story, origin_issue=other, target_issue=third)


def test_queries_do_not_grow_with_reprint_links(client, history,
                                                other_issue):
    """
    The page reads 1, 5 or 20 listed changes with reprint revisions of
    other issues in the same number of queries; those changes show no
    changed field of the issue.
    """
    issue = history[0]
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')
    _linked_reprint_changes(history, other_issue, third, 1)
    _history_page(client, issue)
    content, one = _history_page(client, issue)
    assert _changed_fields(content)[0] == ''
    _linked_reprint_changes(history, other_issue, third, 4)
    _, five = _history_page(client, issue)
    _linked_reprint_changes(history, other_issue, third, 15)
    content, twenty = _history_page(client, issue)
    assert _changed_fields(content) == [''] * 20 + [
        'Issue added Sequence 0 : Sequence added '
        'Sequence 1 : Sequence added Sequence 2 : Sequence added']
    assert (one, five, twenty) == (one, one, one)


def _named_rows(language):
    """
    Return a creator name, a character name, a group name, a universe and
    a character role, as the credits and the characters of a sequence or
    an issue link to them.
    """
    script, _ = Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'number': 215, 'name': 'Latin'})
    creator = Creator.objects.create(
        gcd_official_name='History Creator', sort_name='Creator, History',
        disambiguation='', birth_province='', birth_city='',
        death_province='', death_city='', bio='', notes='')
    creator_name = CreatorNameDetail.objects.create(
        creator=creator, name='History Creator',
        sort_name='Creator, History', is_official_name=True, given_name='',
        family_name='', in_script=script)
    character = Character.objects.create(
        name='History Hero', sort_name='History Hero', disambiguation='',
        year_first_published=1950, language=language, description='',
        notes='')
    character_name = CharacterNameDetail.objects.create(
        character=character, name='History Hero', sort_name='History Hero',
        is_official_name=True)
    group = Group.objects.create(
        name='History Team', sort_name='History Team', disambiguation='',
        year_first_published=1950, language=language, description='',
        notes='')
    group_name = GroupNameDetail.objects.create(
        group=group, name='History Team', sort_name='History Team',
        is_official_name=True)
    universe = Universe.objects.create(
        multiverse='History', name='History Earth', designation='Earth-H',
        description='', notes='')
    role = CharacterRole.objects.create(name='history role', sort_code=901)
    return creator_name, character_name, group_name, universe, role


def _credit_type(name):
    """Return the credit type of name, with the id the code looks up."""
    credit_type, _ = CreditType.objects.get_or_create(
        id=CREDIT_TYPES[name],
        defaults={'name': name, 'sort_code': CREDIT_TYPES[name]})
    return credit_type


@pytest.fixture
def credited_history(history):
    """
    The issue of history with an approved change that adds an editing
    credit to the issue and, to each sequence, a script credit, a
    character and a group, and the last of these revisions of the issue
    and of each sequence, which the later changes follow.
    """
    issue, stories, indexer, approver = history
    rows = _named_rows(issue.series.language)
    creator_name, character_name, group_name, universe, role = rows
    change = _approved_change(indexer, approver)
    revision = IssueRevision.clone(issue, change)
    revision.committed = True
    revision.save()
    last = {'issue': IssueCreditRevision.objects.create(
              changeset=change, issue_revision=revision,
              creator=creator_name, credit_type=_credit_type('editing'),
              credit_name='')}
    for story in stories:
        revision = StoryRevision.clone(story, change)
        revision.committed = True
        revision.save()
        last[story.id] = (
          StoryCreditRevision.objects.create(
            changeset=change, story_revision=revision, creator=creator_name,
            credit_type=_credit_type('script')),
          StoryCharacterRevision.objects.create(
            changeset=change, story_revision=revision,
            character=character_name, role=role, universe=universe),
          StoryGroupRevision.objects.create(
            changeset=change, story_revision=revision,
            group=group_name.group, group_name=group_name,
            universe=universe))
    return history, rows, last


def _add_credited_changes(credited_history, first, count):
    """
    Add count approved changes of the issue, numbered from first. Change
    number n has, in turn: an added editing credit of the issue, a
    changed one, none; and, for its sequences in turn: an added script
    credit and an added character with a role and universes; a changed
    script credit; an unchanged character with an added group. A changed
    or unchanged credit or character follows the last one of its issue
    or sequence, and becomes the last.
    """
    history, rows, last = credited_history
    issue, stories, indexer, approver = history
    creator_name, character_name, group_name, universe, role = rows
    for number in range(first, first + count):
        change = _approved_change(indexer, approver)
        revision = IssueRevision.clone(issue, change)
        revision.committed = True
        revision.save()
        if number % 3 == 0:
            last['issue'] = IssueCreditRevision.objects.create(
              changeset=change, issue_revision=revision,
              creator=creator_name, credit_type=_credit_type('editing'),
              credit_name='')
        elif number % 3 == 1:
            last['issue'] = IssueCreditRevision.objects.create(
              changeset=change, issue_revision=revision,
              previous_revision=last['issue'], creator=creator_name,
              credit_type=_credit_type('editing'), credit_name='',
              credited_as='Editor %d' % number)
        for place, story in enumerate(stories):
            revision = StoryRevision.clone(story, change)
            revision.committed = True
            revision.save()
            credit, character, group = last[story.id]
            shape = (place + number) % SEQUENCES
            if shape == 0:
                credit = StoryCreditRevision.objects.create(
                  changeset=change, story_revision=revision,
                  creator=creator_name, credit_type=_credit_type('script'))
                character = StoryCharacterRevision.objects.create(
                  changeset=change, story_revision=revision,
                  character=character_name, role=role, universe=universe,
                  group_universe=universe)
            elif shape == 1:
                credit = StoryCreditRevision.objects.create(
                  changeset=change, story_revision=revision,
                  previous_revision=credit, creator=creator_name,
                  credit_type=_credit_type('script'),
                  credited_as='Writer %d' % number)
            else:
                character = StoryCharacterRevision.objects.create(
                  changeset=change, story_revision=revision,
                  previous_revision=character, character=character_name,
                  role=role, universe=character.universe,
                  group_universe=character.group_universe)
                StoryGroupRevision.objects.create(
                  changeset=change, story_revision=revision,
                  group=group_name.group, group_name=group_name,
                  universe=universe)
            last[story.id] = credit, character, group


def test_credits_and_characters_show_as_changed(client, credited_history):
    """
    An added or changed credit shows its credit type as changed, and so
    does a revision without the credits of that type that its previous
    revision had; an added character, or an added group next to an
    unchanged character, shows Characters.
    """
    _add_credited_changes(credited_history, 0, 3)
    content, _ = _history_page(client, credited_history[0][0])
    # the newest change first: number 2, 1, 0, then the change of
    # credited_history; in each change the shapes of the sequences turn,
    # and a sequence without a script credit follows one that had it
    assert _changed_fields(content)[:4] == [
        'Editing Sequence 0 : Script, Characters '
        'Sequence 1 : Script, Characters Sequence 2 : Script',
        'Editing Sequence 0 : Script Sequence 1 : Script, Characters '
        'Sequence 2 : Script, Characters',
        'Editing Sequence 0 : Script, Characters Sequence 1 : Script '
        'Sequence 2 : Script, Characters',
        'Editing Sequence 0 : Script, Characters '
        'Sequence 1 : Script, Characters Sequence 2 : Script, Characters',
    ]


def test_queries_do_not_grow_with_credits_and_characters(client,
                                                         credited_history):
    """
    The page reads 1, 5 or 40 listed changes with added and changed
    credits, characters and groups in the same number of queries.
    """
    issue = credited_history[0][0]
    _add_credited_changes(credited_history, 0, 1)
    # the first request also reads the issue content type, kept after it
    _history_page(client, issue)
    _, one = _history_page(client, issue)
    _add_credited_changes(credited_history, 1, 4)
    _, five = _history_page(client, issue)
    _add_credited_changes(credited_history, 5, 35)
    content, forty = _history_page(client, issue)
    assert len(_changed_fields(content)) == 42
    assert (five, forty) == (one, one)


def _add_bulk_changes(history, first, count):
    """
    Add count approved bulk changes of issues, numbered from first, each
    one of the issue's notes and with no credit, as a change of the notes
    of many issues.
    """
    issue, _, indexer, approver = history
    for number in range(first, first + count):
        change = Changeset.objects.create(
          indexer=indexer, approver=approver, state=states.APPROVED,
          change_type=CTYPES['issue_bulk'])
        revision = IssueRevision.clone(issue, change)
        revision.notes = 'Bulk note %d' % number
        revision.committed = True
        revision.save()


def test_queries_do_not_grow_with_bulk_changes(client, credited_history):
    """
    The page reads 1, 5 or 20 listed bulk changes of an issue with an
    editing credit in the same number of queries, and each shows the
    notes as changed but not the credit, which no bulk change touched.
    """
    history = credited_history[0]
    issue = history[0]
    _add_bulk_changes(history, 0, 1)
    _history_page(client, issue)
    _, one = _history_page(client, issue)
    _add_bulk_changes(history, 1, 4)
    _, five = _history_page(client, issue)
    _add_bulk_changes(history, 5, 15)
    content, twenty = _history_page(client, issue)
    assert _changed_fields(content)[:20] == ['Notes'] * 20
    assert (five, twenty) == (one, one)


@pytest.fixture
def series_history(history):
    """
    The series of history, added in an approved change, and a second
    publisher that its later changes move it to and back.
    """
    issue, _, indexer, approver = history
    series = issue.series
    change = Changeset.objects.create(
      indexer=indexer, approver=approver, state=states.APPROVED,
      change_type=CTYPES['series'])
    revision = SeriesRevision.clone(series, change, fork=True)
    revision.series = series
    revision.committed = True
    revision.save()
    other = Publisher.objects.create(
      name='Other History Publisher', country=series.country,
      year_began=1950)
    return series, [series.publisher, other], indexer, approver


def _add_series_changes(series_history, first, count):
    """
    Add count approved changes of the series, numbered from first: each
    changes its notes, and the odd ones move it to the other publisher
    while the even ones bring it back.
    """
    series, publishers, indexer, approver = series_history
    for number in range(first, first + count):
        change = Changeset.objects.create(
          indexer=indexer, approver=approver, state=states.APPROVED,
          change_type=CTYPES['series'])
        revision = SeriesRevision.clone(series, change)
        revision.notes = 'Series note %d' % number
        revision.publisher = publishers[number % 2]
        revision.committed = True
        revision.save()


def _series_page(client, series):
    """Return the change history page of the series and its queries."""
    url = reverse('change_history',
                  kwargs={'model_name': 'series', 'id': series.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def test_series_rows_show_the_publisher(client, series_history):
    """
    A change that moves the series to another publisher shows Publisher
    with the other changed fields; one that keeps it does not.
    """
    _add_series_changes(series_history, 0, 3)
    content, _ = _series_page(client, series_history[0])
    # the newest change first
    assert _changed_fields(content) == [
        'Publisher, Notes', 'Publisher, Notes', 'Notes', 'Series added']


def test_series_queries_do_not_grow_with_the_changes(client,
                                                     series_history):
    """
    The change history page of a series reads 1, 5 or 40 listed changes,
    some of which move the series, in the same number of queries.
    """
    series = series_history[0]
    _add_series_changes(series_history, 0, 1)
    _series_page(client, series)
    _, one = _series_page(client, series)
    _add_series_changes(series_history, 1, 4)
    _, five = _series_page(client, series)
    _add_series_changes(series_history, 5, 35)
    content, forty = _series_page(client, series)
    assert len(_changed_fields(content)) == 41
    assert (five, forty) == (one, one)


@pytest.fixture
def creator_history(history):
    """
    A creator with a birth date and an empty death date, added in an
    approved change, as the queue leaves it.
    """
    _, _, indexer, approver = history
    creator = Creator.objects.create(
        gcd_official_name='Dated Creator', sort_name='Creator, Dated',
        disambiguation='', birth_province='', birth_city='',
        death_province='', death_city='', bio='', notes='', whos_who='',
        birth_date=Date.objects.create(year='1950', month='03'),
        death_date=Date.objects.create())
    change = Changeset.objects.create(
      indexer=indexer, approver=approver, state=states.APPROVED,
      change_type=CTYPES['creator'])
    revision = CreatorRevision.clone(creator, change, fork=True)
    revision.creator = creator
    revision.committed = True
    revision.save()
    return creator, indexer, approver


def _add_creator_changes(creator_history, first, count):
    """
    Add count approved changes of the creator, numbered from first. Each
    one changes the notes; every third one, from number 2, also changes
    the year of birth. As in the queue, each revision has its own copy of
    the birth date and of the death date, and the approval copies the new
    values to the creator.
    """
    creator, indexer, approver = creator_history
    for number in range(first, first + count):
        change = Changeset.objects.create(
          indexer=indexer, approver=approver, state=states.APPROVED,
          change_type=CTYPES['creator'])
        revision = CreatorRevision.clone(creator, change)
        revision.notes = creator.notes = 'Creator note %d' % number
        if number % 3 == 2:
            revision.birth_date.year = str(1900 + number)
            revision.birth_date.save()
            Date.objects.filter(id=creator.birth_date_id).update(
              year=revision.birth_date.year)
            creator.birth_date.year = revision.birth_date.year
        revision.committed = True
        revision.save()
        Creator.objects.filter(id=creator.id).update(notes=creator.notes)


def _creator_page(client, creator):
    """Return the change history page of the creator and its queries."""
    url = reverse('change_history',
                  kwargs={'model_name': 'creator', 'id': creator.id})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def test_creator_rows_show_a_date_only_when_it_changed(client,
                                                       creator_history):
    """
    A change of the notes of a creator shows Notes and not the birth or
    death date, which only its own copy of each date row holds; a change
    of the year of birth also shows Birth Date.
    """
    _add_creator_changes(creator_history, 0, 3)
    content, _ = _creator_page(client, creator_history[0])
    # the newest change first
    assert _changed_fields(content) == [
        'Birth Date, Notes', 'Notes', 'Notes', 'Creator added']


def test_creator_queries_do_not_grow_with_the_changes(client,
                                                      creator_history):
    """
    The change history page of a creator reads 1, 5 or 40 listed changes,
    some of which change the year of birth, in the same number of
    queries.
    """
    creator = creator_history[0]
    _add_creator_changes(creator_history, 0, 1)
    _creator_page(client, creator)
    _, one = _creator_page(client, creator)
    _add_creator_changes(creator_history, 1, 4)
    _, five = _creator_page(client, creator)
    _add_creator_changes(creator_history, 5, 35)
    content, forty = _creator_page(client, creator)
    assert len(_changed_fields(content)) == 41
    assert (five, forty) == (one, one)


@pytest.mark.parametrize('prefetched', [False, True])
def test_moved_reprint_link_marks_the_target_issue_it_left(
  history, other_issue, prefetched):
    """
    A reprint revision whose previous revision linked a sequence of the
    issue as its target marks the issue as changed once the change is
    approved.
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')
    previous = ReprintRevision.objects.create(
      changeset=_approved_change(*history[2:]), origin=other_story,
      origin_issue=other, target=stories[0], target_issue=issue)
    change = _reprint_change(history, previous_revision=previous,
                             origin=other_story, origin_issue=other,
                             target_issue=third)
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


@pytest.mark.parametrize('prefetched', [False, True])
def test_changed_reprint_link_marks_the_target_it_linked(
  history, other_issue, prefetched):
    """
    A reprint revision of an existing reprint link into the issue that now
    links another issue marks the sequence that the link went to, or the
    issue for a link to the issue itself.
    """
    issue, stories, _, _ = history
    other, other_story = other_issue
    third = Issue.objects.create(
        series=issue.series, number='3', sort_code=3, key_date='1950-03-00')
    to_sequence = Reprint.objects.create(
      origin=other_story, origin_issue=other, target=stories[2],
      target_issue=issue)
    to_issue = Reprint.objects.create(
      origin=other_story, origin_issue=other, target_issue=issue)
    change = _reprint_change(history, reprint=to_sequence,
                             origin=other_story, origin_issue=other,
                             target_issue=third)
    assert _marked(change, issue, prefetched) == (
      False, [False, False, True])
    ReprintRevision.objects.filter(changeset=change).update(
      reprint=to_issue)
    assert _marked(change, issue, prefetched) == (
      True, [False, False, False])


def test_series_move_of_an_issue_shows_the_series(client, history):
    """
    A change that moves the issue to another series shows Series; a
    later change that keeps the series does not.
    """
    issue, _, indexer, approver = history
    other = Series.objects.create(
        name='Other History Series', sort_name='Other History Series',
        publisher=issue.series.publisher, country=issue.series.country,
        language=issue.series.language, year_began=1950,
        is_comics_publication=True)
    change = _approved_change(indexer, approver)
    revision = IssueRevision.clone(issue, change)
    revision.series = other
    revision.committed = True
    revision.save()
    Issue.objects.filter(id=issue.id).update(series=other)
    issue.refresh_from_db()
    change = _approved_change(indexer, approver)
    revision = IssueRevision.clone(issue, change)
    revision.notes = 'Issue note'
    revision.committed = True
    revision.save()
    content, _ = _history_page(client, issue)
    # the newest change first
    assert _changed_fields(content)[:2] == ['Notes', 'Series']


def test_change_of_two_issues_shows_each_issue_its_fields(client, history,
                                                          other_issue):
    """
    A change with a revision of the issue and of a second issue, as a
    move of sequences between two issues makes, shows on the change
    history page of each issue the fields of that issue.
    """
    issue, _, indexer, approver = history
    other = other_issue[0]
    added = _approved_change(indexer, approver)
    revision = IssueRevision.clone(other, added, fork=True)
    revision.issue = other
    revision.committed = True
    revision.save()
    change = Changeset.objects.create(
        indexer=indexer, approver=approver, state=states.APPROVED,
        change_type=CTYPES['two_issues'])
    revision = IssueRevision.clone(issue, change)
    revision.notes = 'Issue note'
    revision.committed = True
    revision.save()
    revision = IssueRevision.clone(other, change)
    revision.page_count = 36
    revision.committed = True
    revision.save()
    content, _ = _history_page(client, issue)
    assert _changed_fields(content)[0] == 'Notes'
    content, _ = _history_page(client, other)
    assert _changed_fields(content) == ['Page Count', 'Issue added']


def _bulk_change(credited_history, credit):
    """
    Return an approved bulk change of the notes of the issue of
    credited_history, with an added editing credit of the issue when
    credit is true.
    """
    history, rows, _ = credited_history
    issue, _, indexer, approver = history
    change = Changeset.objects.create(
      indexer=indexer, approver=approver, state=states.APPROVED,
      change_type=CTYPES['issue_bulk'])
    revision = IssueRevision.clone(issue, change)
    revision.notes = 'Bulk note %d' % change.id
    revision.committed = True
    revision.save()
    if credit:
        IssueCreditRevision.objects.create(
          changeset=change, issue_revision=revision, creator=rows[0],
          credit_type=_credit_type('editing'), credit_name='')
    return change


def test_bulk_change_with_a_credit_shows_the_credit(client,
                                                    credited_history):
    """
    A bulk change that adds an editing credit shows Editing with the
    notes; a bulk change with no credit shows the notes only, though the
    issue had an editing credit that the bulk revision does not list.
    """
    _bulk_change(credited_history, False)
    _bulk_change(credited_history, True)
    content, _ = _history_page(client, credited_history[0][0])
    # the newest change first
    assert _changed_fields(content)[:2] == ['Editing, Notes', 'Notes']


@pytest.mark.parametrize('credit', [False, True])
def test_bulk_change_read_alone_compares_its_credits(credited_history,
                                                     credit):
    """
    An issue revision of a bulk change read alone, as the compare page of
    the change reads it, shows the editing credit as changed only when
    the change has a credit revision.
    """
    change = _bulk_change(credited_history, credit)
    revision = IssueRevision.objects.get(changeset=change)
    revision.compare_changes()
    assert (revision.changed['editing'], revision.changed['notes']) == (
      credit, True)


def test_indicia_scan_rows_show_no_fields(client, history):
    """
    The change history page of an issue with an indicia scan lists the
    approved change of the scan with no changed fields, as for any scan.
    """
    issue, _, indexer, approver = history
    content_type = ContentType.objects.get_for_model(issue)
    scan_type = ImageType.objects.get(name='IndiciaScan')
    image = Image.objects.create(
      content_type=content_type, object_id=issue.id, type=scan_type)
    change = Changeset.objects.create(
      indexer=indexer, approver=approver, state=states.APPROVED,
      change_type=CTYPES['image'])
    ImageRevision.objects.create(
      changeset=change, image=image, content_type=content_type,
      object_id=issue.id, type=scan_type, committed=True)
    content, _ = _history_page(client, issue)
    assert 'Change History For Indicia Scan' in content
    # the change that added the issue, then the change of the scan
    assert _changed_fields(content)[1:] == ['']


def test_cover_change_with_a_sequence_and_no_issue_shows_nothing(
  client, history):
    """
    A change of a cover scan with a cover sequence revision and no issue
    revision, as flip_artwork_flag can make, shows no changed sequence on
    the change history page of the cover: sequences show only for a
    change of an issue.
    """
    issue, _, indexer, approver = history
    member = _user('history_member', 'Member', indexer.indexer.country)
    member.user_permissions.add(Permission.objects.get(
      codename='can_vote', content_type__app_label='indexer'))
    client.force_login(member)
    cover = Cover.objects.create(issue=issue)
    change = Changeset.objects.create(
      indexer=indexer, approver=approver, state=states.APPROVED,
      change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=change, cover=cover, issue=issue,
                                 committed=True)
    StoryRevision.objects.create(
      changeset=change, type=StoryType.objects.get(name='cover'),
      pencils='?', inks='?', colors='?', sequence_number=0, page_count=1)
    url = reverse('change_history',
                  kwargs={'model_name': 'cover', 'id': cover.id})
    response = client.get(url)
    assert response.status_code == 200
    assert _changed_fields(response.content.decode()) == ['']


@pytest.mark.parametrize('state', [states.OPEN, states.PENDING,
                                   states.DISCUSSED, states.REVIEWING,
                                   states.DISCARDED])
def test_only_approved_changes_are_listed(client, history, state):
    """
    A change of the issue that is not approved, still in the queue or
    discarded, is not listed on its change history page.
    """
    issue, _, indexer, approver = history
    change = Changeset.objects.create(
      indexer=indexer, approver=approver, state=state,
      change_type=CTYPES['issue'])
    revision = IssueRevision.clone(issue, change)
    revision.notes = 'Not approved note'
    revision.committed = True
    revision.save()
    content, _ = _history_page(client, issue)
    # only the change that added the issue
    assert len(_changed_fields(content)) == 1
    assert 'Not approved note' not in content


def _page(client, url):
    """Return the change history page at url and its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def _history_url(model_name, object):
    """Return the address of the change history page of object."""
    return reverse('change_history',
                   kwargs={'model_name': model_name, 'id': object.id})


@pytest.fixture
def singleton_table(series_history):
    """
    The table of the series data on the change history page of the issue
    of a singleton series, and how to add changes of the series.
    """
    series = series_history[0]
    Series.objects.filter(id=series.id).update(is_singleton=True)

    def add(first, count):
        _add_series_changes(series_history, first, count)
    return (_history_url('issue', series.issue_set.get()),
            'Change History For Series Data', add)


@pytest.fixture
def cover_table(client, history):
    """
    The table of the cover scans on the change history page of the issue,
    which a member sees, and how to add changes of the cover. Every other
    change, the first one too, has a cover sequence revision, as
    flip_artwork_flag makes.
    """
    issue, _, indexer, approver = history
    member = _user('history_member', 'Member', indexer.indexer.country)
    member.user_permissions.add(Permission.objects.get(
      codename='can_vote', content_type__app_label='indexer'))
    client.force_login(member)
    cover = Cover.objects.create(issue=issue)
    cover_type = StoryType.objects.get(name='cover')

    def add(first, count):
        for number in range(first, first + count):
            change = Changeset.objects.create(
              indexer=indexer, approver=approver, state=states.APPROVED,
              change_type=CTYPES['cover'])
            CoverRevision.objects.create(changeset=change, cover=cover,
                                         issue=issue, committed=True)
            if not number % 2:
                StoryRevision.objects.create(
                  changeset=change, type=cover_type, pencils='?',
                  inks='?', colors='?', sequence_number=0, page_count=1)
    return _history_url('issue', issue), 'Change History For Cover Scans', add


@pytest.fixture
def indicia_table(history):
    """
    The table of the indicia scan on the change history page of the
    issue, and how to add changes of the scan.
    """
    issue, _, indexer, approver = history
    content_type = ContentType.objects.get_for_model(issue)
    scan_type = ImageType.objects.get(name='IndiciaScan')
    image = Image.objects.create(
      content_type=content_type, object_id=issue.id, type=scan_type)

    def add(first, count):
        for number in range(first, first + count):
            change = Changeset.objects.create(
              indexer=indexer, approver=approver, state=states.APPROVED,
              change_type=CTYPES['image'])
            ImageRevision.objects.create(
              changeset=change, image=image, content_type=content_type,
              object_id=issue.id, type=scan_type, committed=True)
    return _history_url('issue', issue), 'Change History For Indicia Scan', add


@pytest.fixture
def bond_table(series_history):
    """
    The table of a series bond, added in an approved change, on the
    change history page of the series, and how to add changes of the
    bond: each one changes its notes.
    """
    series, _, indexer, approver = series_history
    other = Series.objects.create(
        name='Bonded History Series', sort_name='Bonded History Series',
        publisher=series.publisher, country=series.country,
        language=series.language, year_began=1960,
        is_comics_publication=True)
    bond_type, _ = SeriesBondType.objects.get_or_create(
        name='history_test', defaults={'description': 'continues at'})
    bond = SeriesBond.objects.create(origin=series, target=other,
                                     bond_type=bond_type)
    change = Changeset.objects.create(
      indexer=indexer, approver=approver, state=states.APPROVED,
      change_type=CTYPES['series_bond'])
    previous = [SeriesBondRevision.objects.create(
      changeset=change, series_bond=bond, origin=series, target=other,
      bond_type=bond_type, committed=True)]

    def add(first, count):
        for number in range(first, first + count):
            change = Changeset.objects.create(
              indexer=indexer, approver=approver, state=states.APPROVED,
              change_type=CTYPES['series_bond'])
            previous[:] = [SeriesBondRevision.objects.create(
              changeset=change, series_bond=bond, origin=series,
              target=other, bond_type=bond_type,
              notes='Bond note %d' % number, committed=True,
              previous_revision=previous[0])]
    return _history_url('series', series), \
        'Change History For Series Bonds', add


def _table_rows(content, heading):
    """Return the Changed Fields cell of each row after the heading."""
    return _changed_fields(content.split(heading, 1)[1])


@pytest.mark.parametrize('table', ['singleton_table', 'cover_table',
                                   'indicia_table', 'bond_table'])
def test_tables_of_the_page_do_not_grow_with_the_changes(client, request,
                                                         table):
    """
    The change history page reads 1, 5 or 20 listed changes of the series
    data of a singleton series, of a cover scan, of an indicia scan or of
    a series bond in the same number of queries, and shows their changed
    fields.
    """
    url, heading, add = request.getfixturevalue(table)
    add(0, 1)
    _page(client, url)
    _, one = _page(client, url)
    add(1, 4)
    _, five = _page(client, url)
    add(5, 15)
    content, twenty = _page(client, url)
    rows = _table_rows(content, heading)
    if table == 'singleton_table':
        # the newest change first; the odd changes move the series to the
        # other publisher and the even ones bring it back
        assert rows == ['Publisher, Notes'] * 19 + ['Notes', 'Series added']
    elif table == 'bond_table':
        assert rows == ['Notes'] * 20 + ['Series Bond added']
    else:
        # a scan shows no changed fields
        assert rows == [''] * 20
    assert (five, twenty) == (one, one)


@pytest.mark.parametrize('table, revisions', [
  ('cover_table', CoverRevision), ('indicia_table', ImageRevision)])
def test_scan_tables_read_no_revisions_of_the_scan(client, request, table,
                                                   revisions):
    """
    The Changed Fields column of a cover scan or an indicia scan is
    empty (changed_fields returns '' for a Cover or an Image), so the
    change history page does not read the revisions of the scan, nor
    their previous revisions, for its table: no query the page does not
    need (the speed rule of the site; the triage of the queries of the
    open PRs, S968).
    """
    url, heading, add = request.getfixturevalue(table)
    add(0, 3)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    assert _table_rows(response.content.decode(), heading) == [''] * 3
    table_name = '`%s`' % revisions._meta.db_table
    assert not [query['sql'] for query in queries.captured_queries
                if 'FROM ' + table_name in query['sql']]


def _cover_tables(content):
    """
    Return, for each cover scan table of the change history page of an
    issue, the compare address of each of its rows.
    """
    tables = content.split('Change History For Cover Scans', 1)[1]
    return [re.findall(r'<a href="([^"]*)\?collapse=1">',
                       table.split('</table>', 1)[0])
            for table in tables.split('<table')[1:]]


def test_cover_tables_do_not_grow_with_the_covers(client, history):
    """
    The change history page of an issue shows a member a table of the
    approved changes of each of its cover scans, newest first, and a
    change of two covers in both tables. It reads them in the same number
    of queries for 1 or 5 covers: the queries of a request are few and
    constant in the items (the speed rule of the site; S987, the open
    finding of S968 on the cover tables).
    """
    issue, _, indexer, approver = history
    member = _user('history_member', 'Member', indexer.indexer.country)
    member.user_permissions.add(Permission.objects.get(
      codename='can_vote', content_type__app_label='indexer'))
    client.force_login(member)
    url = _history_url('issue', issue)
    cover_type = StoryType.objects.get(name='cover')
    covers = []
    # for each cover, the compare addresses of its changes, newest first
    expected = []

    def change(scans, sequence):
        """Add an approved change of the scans, with a cover sequence."""
        made = Changeset.objects.create(
          indexer=indexer, approver=approver, state=states.APPROVED,
          change_type=CTYPES['cover'])
        for scan in scans:
            CoverRevision.objects.create(changeset=made, cover=scan,
                                         issue=issue, committed=True)
            expected[covers.index(scan)].insert(
              0, reverse('compare', kwargs={'id': made.id}))
        if sequence:
            StoryRevision.objects.create(
              changeset=made, type=cover_type, pencils='?', inks='?',
              colors='?', sequence_number=0, page_count=1)

    def add_cover():
        """Add a cover with as many changes as there are covers."""
        covers.append(Cover.objects.create(issue=issue))
        expected.append([])
        for number in range(len(covers)):
            change([covers[-1]], not number % 2)

    add_cover()
    _page(client, url)
    content, one = _page(client, url)
    assert _cover_tables(content) == expected
    for _ in range(4):
        add_cover()
    change(covers[:2], True)
    content, five = _page(client, url)
    assert [len(rows) for rows in expected] == [2, 3, 3, 4, 5]
    assert _cover_tables(content) == expected
    assert five == one


def _cover_page_of_a_member(client, history):
    """
    Log a member in, who sees the cover scan tables, and return the
    address of the change history page of the issue of history.
    """
    issue, _, indexer, _ = history
    member = _user('history_member', 'Member', indexer.indexer.country)
    member.user_permissions.add(Permission.objects.get(
      codename='can_vote', content_type__app_label='indexer'))
    client.force_login(member)
    return _history_url('issue', issue)


def _cover_change(history, cover):
    """Add an approved change of the cover and return its compare address."""
    issue, _, indexer, approver = history
    change = Changeset.objects.create(
      indexer=indexer, approver=approver, state=states.APPROVED,
      change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=change, cover=cover,
                                 issue=issue, committed=True)
    return change, reverse('compare', kwargs={'id': change.id})


def test_cover_changes_of_one_time_come_newest_first(client, history):
    """
    Changes of a cover approved in the same second, as a bulk approval
    leaves them, come in its table in one order, the newest change first:
    the order of a list is unique, order_by(..., 'id') (the maintainer on
    #873; the S987 review, F1). A newer change with an older date still
    comes after them.
    """
    url = _cover_page_of_a_member(client, history)
    cover = Cover.objects.create(issue=history[0])
    tied = [_cover_change(history, cover) for _ in range(4)]
    older, older_url = _cover_change(history, cover)
    when = tied[0][0].modified
    Changeset.objects.filter(id__in=[change.id for change, _ in tied]) \
                     .update(modified=when)
    Changeset.objects.filter(id=older.id) \
                     .update(modified=when - timedelta(days=1))
    content, _ = _page(client, url)
    assert _cover_tables(content) == [
      [address for _, address in reversed(tied)] + [older_url]]


def test_covers_with_no_change_add_no_queries(client, history):
    """
    A cover scan with no approved change shows an empty table, and its
    changes are read with those of the other covers: the page takes the
    same queries with 1 or 5 such covers, as the queries of a request are
    few and constant in the items (the speed rule of the site; the S987
    review, F2).
    """
    url = _cover_page_of_a_member(client, history)
    cover = Cover.objects.create(issue=history[0])
    changes = [_cover_change(history, cover)[1] for _ in range(2)]
    Cover.objects.create(issue=history[0])
    _page(client, url)
    content, one = _page(client, url)
    assert _cover_tables(content) == [changes[::-1], []]
    for _ in range(4):
        Cover.objects.create(issue=history[0])
    content, five = _page(client, url)
    assert _cover_tables(content) == [changes[::-1]] + [[]] * 5
    assert five == one


@pytest.fixture
def series_bonds(series_history):
    """
    The series of series_history, how to add a bond of it and how to add
    an approved change of some of its bonds. A bond goes to or from
    another series, with or without an issue at each end. The first
    change of a bond adds it; a later one changes its notes, or moves it
    to another bond type.
    """
    series, _, indexer, approver = series_history
    bond_type, _ = SeriesBondType.objects.get_or_create(
        name='history_test', defaults={'description': 'continues at'})
    other_type, _ = SeriesBondType.objects.get_or_create(
        name='history_test_other', defaults={'description': 'merges with'})
    # the last revision of each bond
    last = {}

    def add_bond(number, to, issues):
        """Add a bond of the series to or from a new series."""
        other = Series.objects.create(
          name='Bonded Series %d' % number,
          sort_name='Bonded Series %d' % number, publisher=series.publisher,
          country=series.country, language=series.language,
          year_began=1960 + number, is_comics_publication=True)
        origin, target = (series, other) if to else (other, series)
        ends = {}
        if issues:
            for end, end_series, issue_number in [
                  ('origin_issue', origin, 10 + number),
                  ('target_issue', target, 20 + number)]:
                ends[end] = Issue.objects.create(
                  series=end_series, number=str(issue_number),
                  sort_code=issue_number, key_date='1960-01-00')
        return SeriesBond.objects.create(origin=origin, target=target,
                                         bond_type=bond_type, **ends)

    def change(bonds, moved=()):
        """
        Add an approved change of the bonds: it adds a bond with no
        change yet, else changes its notes, or its bond type for a bond
        in moved.
        """
        made = Changeset.objects.create(
          indexer=indexer, approver=approver, state=states.APPROVED,
          change_type=CTYPES['series_bond'])
        for bond in bonds:
            previous = last.get(bond.id)
            last[bond.id] = SeriesBondRevision.objects.create(
              changeset=made, series_bond=bond, origin=bond.origin,
              target=bond.target, origin_issue=bond.origin_issue,
              target_issue=bond.target_issue,
              bond_type=other_type if bond in moved else bond_type,
              notes='' if previous is None or bond in moved
              else 'Bond note %d' % made.id,
              committed=True, previous_revision=previous)
    return _history_url('series', series), add_bond, change


def _bond_tables(content):
    """
    Return, for each series bond table of the change history page of a
    series, its heading and the Changed Fields cell of each of its rows.
    """
    tables = content.split('Change History For Series Bonds', 1)[1]
    return [(table.split('</h3>', 1)[0].strip(), _changed_fields(table))
            for table in tables.split('<h3>')[1:]]


def test_bond_tables_do_not_grow_with_the_bonds(client, series_bonds):
    """
    The change history page of a series shows a table of the approved
    changes of each of its bonds, to and from other series, under the
    name of the bond, newest first. It reads them in the same number of
    queries for 1 or 4 bonds, with or without changes or issues: the
    queries of a request are few and constant in the items (the speed
    rule of the site; S994).
    """
    url, add_bond, change = series_bonds
    first = add_bond(1, True, False)
    change([first])
    change([first])
    _page(client, url)
    content, one = _page(client, url)
    assert _bond_tables(content) == [
      ('History Test Series (1950 series) continues at '
       'Bonded Series 1 (1961 series)', ['Notes', 'Series Bond added'])]
    second = add_bond(2, False, True)
    third = add_bond(3, True, True)
    add_bond(4, False, False)
    for bond in (second, third):
        change([bond])
        change([bond])
    change([first, second], moved=[second])
    content, four = _page(client, url)
    assert _bond_tables(content) == [
      ('History Test Series (1950 series) continues at '
       'Bonded Series 1 (1961 series)',
       ['Notes', 'Notes', 'Series Bond added']),
      ('History Test Series (1950 series) #13 continues at '
       'Bonded Series 3 (1963 series) #23',
       ['Notes', 'Series Bond added']),
      ('Bonded Series 2 (1962 series) #12 continues at '
       'History Test Series (1950 series) #22',
       ['Bond Type, Notes', 'Notes', 'Series Bond added']),
      ('Bonded Series 4 (1964 series) continues at '
       'History Test Series (1950 series)', [])]
    assert four == one


def test_change_of_two_bonds_shows_each_bond_its_fields(client,
                                                        series_bonds):
    """
    A change of two bonds of the series is listed in the table of each
    bond, and each row shows the fields that the change changed in that
    bond (S994: the bonds read their changes together).
    """
    url, add_bond, change = series_bonds
    first = add_bond(1, True, False)
    second = add_bond(2, True, False)
    change([first, second])
    change([first, second], moved=[second])
    content, _ = _page(client, url)
    assert [rows for _, rows in _bond_tables(content)] == [
      ['Notes', 'Series Bond added'],
      ['Bond Type', 'Series Bond added']]


def _without_csrf(content):
    """Return the page with its csrf tokens masked, all else kept."""
    return re.sub(r'(name="csrfmiddlewaretoken" value=")[^"]*', r'\1',
                  content)


def test_bond_tables_show_what_each_bond_reads_alone(client, series_bonds,
                                                     monkeypatch):
    """
    The change history page of a series is the same, byte for byte but
    for the csrf token, when every table reads the changes of its own
    object alone: ids, dates, rows, order and changed fields (the speed
    rule of the site: a faster version keeps the same results; S994).
    """
    url, add_bond, change = series_bonds
    bonds = [add_bond(1, True, False), add_bond(2, False, True),
             add_bond(3, True, True), add_bond(4, False, False)]
    for bond in bonds[:3]:
        change([bond])
        change([bond])
    change(bonds[:2], moved=[bonds[1]])
    change([bonds[0], bonds[2]])
    content, _ = _page(client, url)
    monkeypatch.setattr(Changeset, 'history_of', staticmethod(
      lambda object: Changeset._history([object])))
    alone, _ = _page(client, url)
    assert len(_bond_tables(content)) == 4
    assert _without_csrf(content) == _without_csrf(alone)
