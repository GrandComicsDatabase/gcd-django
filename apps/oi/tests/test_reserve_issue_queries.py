"""
The reservation of an issue runs the same number of statements for one or
many sequences and items, and writes the same locks and revisions as one
clone per object (speed rule: the queries of a request stay few and
constant in the items).
"""
import itertools
import re
from types import SimpleNamespace

import pytest

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    BiblioEntry, CharacterRole, CodeNumberType, Cover, Creator,
    CreatorNameDetail, CreatorSignature, CreditType, ExternalLink,
    ExternalSite, IssueCredit, PublisherCodeNumber, Story, StoryCharacter,
    StoryCredit, StoryGroup, StoryType, STORY_TYPES)
from apps.gcd.models.character import (
    Character, CharacterNameDetail, Group, GroupNameDetail, Universe)
from apps.gcd.models.story import (
    CharacterOrder, CharacterOrderType, CharacterThroughOrder)
from apps.oi import states
from apps.oi.models import (
    CTYPES, BiblioEntryRevision, Changeset, CharacterOrderRevision,
    CharacterThroughOrderRevision, CoverRevision, ExternalLinkRevision,
    IssueCreditRevision, IssueRevision, PublisherCodeNumberRevision,
    RevisionLock, StoryCharacterRevision, StoryCreditRevision,
    StoryGroupRevision, StoryRevision)
from apps.oi.views import _do_reserve
from apps.stddata.models import Date, Script

# the first reservation warms what is read once per process and is not
# counted; the others must run the same statements. A shape is (sequences,
# items of each kind).
WARM_UP = (1, 1)
SHAPES = ((1, 1), (1, 5), (1, 50), (5, 1), (50, 1))


@pytest.fixture
def parts(any_language, any_indexer):
    """
    What the items name: two creator names, two credit types, two
    universes, a role, a code number type, an external site, an order
    type, the language of characters and groups, the changeset that
    approved the data, and a counter that gives each item its number.
    """
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    names = []
    for name, sort_name in (('Some Artist', 'Artist, Some'),
                            ('Other Artist', 'Artist, Other')):
        creator = Creator.objects.create(
          gcd_official_name=name, birth_date=Date.objects.create(),
          death_date=Date.objects.create())
        names.append(CreatorNameDetail.objects.create(
          name=name, sort_name=sort_name, creator=creator, in_script=script))
    credit_types = [CreditType.objects.get_or_create(
                      name=role, defaults={'sort_code': sort_code})[0]
                    for role, sort_code in (('script', 1), ('pencils', 2))]
    universes = [Universe.objects.create(
                   multiverse='Test', name=name, designation='1',
                   description='', notes='')
                 for name in ('Some Universe', 'Other Universe')]
    approved = Changeset.objects.create(indexer=any_indexer,
                                        state=states.APPROVED,
                                        change_type=CTYPES['issue'])
    return SimpleNamespace(
      names=names, credit_types=credit_types, universes=universes,
      role=CharacterRole.objects.create(name='Test Role', sort_code=9901),
      number_type=CodeNumberType.objects.create(name='Test Code Type'),
      site=ExternalSite.objects.create(site='Test Site',
                                       matching='example.org'),
      order_type=CharacterOrderType.objects.create(name='Test Order'),
      language=any_language, approved=approved, numbers=itertools.count())


@pytest.fixture
def reserving(client, any_indexer):
    """The indexer, logged in, with the right to reserve many issues."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    any_indexer.indexer.max_reservations = 100
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


def _named(model, name, language):
    """Return the official name of a new character or group."""
    item = model.objects.create(name=name, sort_name=name, disambiguation='',
                                language=language, description='', notes='')
    if model is Character:
        return CharacterNameDetail.objects.create(
          name=name, sort_name=name, character=item, is_official_name=True)
    return GroupNameDetail.objects.create(
      name=name, sort_name=name, group=item, is_official_name=True)


def _approved(revision_class, data_object, parts, **values):
    """
    Give the data object its approved revision, as an approval leaves
    it: the last revision of its source in an approved changeset.
    """
    return revision_class.objects.create(
      changeset=parts.approved, **{revision_class.source_name: data_object},
      **values)


def _issue_credit_values(number, parts):
    """The values the test writes into the issue credit with this number."""
    return {'creator': parts.names[number % 2],
            'credit_type': parts.credit_types[number % 2],
            'is_credited': True, 'uncertain': number % 2 == 1,
            'credited_as': 'Credited %d' % number,
            'credit_name': 'Credit name %d' % number,
            'is_sourced': True, 'sourced_by': 'Source %d' % number}


def _credit_values(number, parts):
    """The values the test writes into the story credit with this number."""
    creator = parts.names[number % 2]
    return dict(_issue_credit_values(number, parts),
                is_signed=True, signed_as='Signed %d' % number,
                signature=CreatorSignature.objects.create(
                  name='Signature %d' % number, creator=creator.creator,
                  notes=''))


def _character_values(number, parts):
    """The values the test writes into the appearance with this number."""
    return {'character': _named(Character, 'Character %d' % number,
                                parts.language),
            'universe': parts.universes[0],
            'group_universe': parts.universes[1],
            'role': parts.role,
            'is_flashback': True, 'is_origin': number % 2 == 1,
            'is_death': number % 2 == 0, 'notes': 'Notes %d' % number}


def _group_values(number, parts):
    """The values the test writes into the group with this number."""
    return {'group_name': _named(Group, 'Group %d' % number, parts.language),
            'universe': parts.universes[1],
            'notes': 'Group notes %d' % number}


class Written(SimpleNamespace):
    """The data objects a test wrote into an issue, with their values."""


def _sequence(issue, base, number, n, parts, about=False):
    """
    Add to the issue a sequence copied from base, with its approved
    revision, two keywords, a universe, n credits, characters and groups
    with their approved revisions, each character with its own group name
    and old group, and one character order of all its characters; with
    about an "about comics" sequence with its bibliographic entry.
    Return what the test wrote.
    """
    story = Story.objects.get(id=base.id)
    story.pk = None
    story.title = 'Sequence %d' % number
    story.sequence_number = number
    story.deleted = False
    if about:
        story.type = StoryType.objects.get(id=STORY_TYPES['about comics'])
    story.save()
    if about:
        BiblioEntry(story_ptr=story, page_began=3, page_ended=9,
                    abstract='Abstract %d' % number,
                    doi='10.1000/%d' % number).save_base(raw=True)
    story.keywords.add('Keyword %d' % number, 'Theme %d' % number)
    story.universe.add(parts.universes[number % 2])
    story_revision = _approved(StoryRevision, story, parts, issue=issue,
                               type=story.type, sequence_number=number)
    written = Written(story=story, credits=[], characters=[], groups=[],
                      links={})
    for _ in range(n):
        item = next(parts.numbers)
        values = _credit_values(item, parts)
        credit = StoryCredit.objects.create(story=story, **values)
        _approved(StoryCreditRevision, credit, parts,
                  story_revision=story_revision, **values)
        written.credits.append((credit, values))
        values = _character_values(item, parts)
        character = StoryCharacter.objects.create(story=story, **values)
        links = {'group_name': [_named(Group, 'Team %d' % item,
                                       parts.language)],
                 'group': [_named(Group, 'Old Team %d' % item,
                                  parts.language).group]}
        character.group_name.add(*links['group_name'])
        character.group.add(*links['group'])
        _approved(StoryCharacterRevision, character, parts,
                  story_revision=story_revision, **values)
        written.characters.append((character, values))
        written.links[character.id] = links
        values = _group_values(item, parts)
        group = StoryGroup.objects.create(story=story, **values)
        _approved(StoryGroupRevision, group, parts,
                  story_revision=story_revision, **values)
        written.groups.append((group, values))
    written.order = CharacterOrder.objects.create(story=story,
                                                  type=parts.order_type)
    _approved(CharacterOrderRevision, written.order, parts,
              story_revision=story_revision, type=parts.order_type)
    # the order codes run backwards, so they differ from the ids
    written.codes = {}
    for code, (character, _) in enumerate(reversed(written.characters)):
        CharacterThroughOrder.objects.create(
          order=written.order, story_character=character, order_code=code)
        written.codes[character.id] = code
    return written


def _shape(issue, base, sequences, n, parts, about=0):
    """
    Give the issue the given number of sequences and n items of each
    kind, in the issue (credits, code numbers, external links) and in each
    sequence; the first about sequences are "about comics" (True: the
    first one). Return what the test wrote.
    """
    issue_revision = IssueRevision.objects.get(
      issue=issue, changeset__state=states.APPROVED, next_revision=None)
    issue_content = ContentType.objects.get_for_model(issue_revision)
    written = Written(credits=[], code_numbers=[], external_links=[],
                      sequences=[])
    for _ in range(n):
        item = next(parts.numbers)
        values = _issue_credit_values(item, parts)
        credit = IssueCredit.objects.create(issue=issue, **values)
        _approved(IssueCreditRevision, credit, parts,
                  issue_revision=issue_revision, **values)
        written.credits.append((credit, values))
        values = {'number': 'Code %d' % item,
                  'number_type': parts.number_type}
        code_number = PublisherCodeNumber.objects.create(issue=issue,
                                                         **values)
        _approved(PublisherCodeNumberRevision, code_number, parts,
                  issue_revision=issue_revision, **values)
        written.code_numbers.append((code_number, values))
        values = {'site': parts.site,
                  'link': 'https://example.org/%d' % item}
        external_link = ExternalLink.objects.create(**values)
        issue.external_link.add(external_link)
        _approved(ExternalLinkRevision, external_link, parts,
                  content_type=issue_content, object_id=issue_revision.id,
                  **values)
        written.external_links.append((external_link, values))
    for index in range(sequences):
        written.sequences.append(_sequence(
          issue, base, next(parts.numbers), n, parts,
          about=index < about))
    return written


def _clear(issue, written):
    """Take the data of a shape out of the issue, as a deletion does."""
    IssueCredit.objects.filter(
      id__in=[credit.id for credit, _ in written.credits]).update(
      deleted=True)
    PublisherCodeNumber.objects.filter(
      id__in=[code.id for code, _ in written.code_numbers]).update(
      deleted=True)
    issue.external_link.clear()
    Story.objects.filter(
      id__in=[sequence.story.id for sequence in written.sequences]).update(
      deleted=True)


def _objects(issue, written):
    """The content type and id of every object a reservation locks."""
    objects = [issue] + [item for kind in (
      written.credits, written.code_numbers, written.external_links)
      for item, _ in kind]
    for sequence in written.sequences:
        objects += [sequence.story, sequence.order] + [
          item for kind in (sequence.credits, sequence.characters,
                            sequence.groups) for item, _ in kind]
    return {(ContentType.objects.get_for_model(item).id, item.id)
            for item in objects}


def _reserve(client, issue):
    """
    Reserve the issue as the Edit button does; return the changeset, which
    holds one revision of the issue and is the page the button opens.
    """
    response = client.post(reverse(
      'reserve_revision', kwargs={'model_name': 'issue', 'id': issue.id}))
    assert response.status_code == 302
    changeset = Changeset.objects.get(state=states.OPEN,
                                      change_type=CTYPES['issue'])
    assert changeset.issuerevisions.get().issue_id == issue.id
    assert response.url == reverse('edit', kwargs={'id': changeset.id})
    return changeset


@pytest.fixture
def issue(any_added_story):
    """
    An approved issue whose only sequence serves as the model of the
    sequences of the tests and is then taken out of the issue.
    """
    Story.objects.filter(id=any_added_story.id).update(deleted=True)
    return any_added_story.issue


@pytest.mark.django_db
@pytest.mark.parametrize('about', [False, True],
                         ids=['other_sequences', 'about_comics'])
def test_reserve_runs_the_same_statements_for_any_shape(
      client, reserving, parts, issue, any_added_story, about):
    """
    The Edit button of an issue (reserve_revision) runs as many statements
    for 50 sequences, or for 50 credits, characters and groups in the
    issue and in a sequence, as for one; with about, every sequence is
    "about comics" and its bibliographic entry is reserved too.
    """
    counts = []
    for sequences, n in (WARM_UP,) + SHAPES:
        written = _shape(issue, any_added_story, sequences, n, parts,
                         about=sequences if about else 0)
        with CaptureQueriesContext(connection) as queries:
            changeset = _reserve(client, issue)
        assert changeset.storyrevisions.count() == sequences
        assert changeset.storycreditrevisions.count() == sequences * n
        assert BiblioEntryRevision.objects.filter(
          changeset=changeset).count() == (sequences if about else 0)
        counts.append(len(queries.captured_queries))
        changeset.delete()
        _clear(issue, written)

    assert counts[1:] == [counts[1]] * len(SHAPES)


def _single(revision, values):
    """The values of a revision for the fields the test wrote."""
    return {name: getattr(revision, name) for name in values}


def _previous(revision):
    """The approved revision of the source of a reserved revision."""
    return type(revision).objects.get(
      changeset__state=states.APPROVED,
      **{revision.source_name: revision.source})


def _assert_revision(revision, data_object, values, changeset,
                     deleted=False):
    """
    The reserved revision of the data object holds the values the test
    wrote, in the changeset, after the approved revision of its source.
    """
    assert revision.source == data_object
    assert revision.changeset_id == changeset.id
    assert revision.previous_revision == _previous(revision)
    assert revision.deleted is deleted
    assert _single(revision, values) == values


def _assert_reserved(changeset, issue, written, deleted=False, covers=()):
    """
    The changeset holds one revision of every object of the issue with the
    values the test wrote, the many to many values and keywords of the
    sources, the character orders with their codes, the bibliographic
    entry of an "about comics" sequence, and one lock of the changeset
    for every object and for each of the covers.
    """
    issue_revision = changeset.issuerevisions.get()
    assert issue_revision.deleted is deleted
    for revision_class, kind in (
          (IssueCreditRevision, written.credits),
          (PublisherCodeNumberRevision, written.code_numbers),
          (ExternalLinkRevision, written.external_links)):
        revisions = revision_class.objects.filter(changeset=changeset)
        assert revisions.count() == len(kind)
        for data_object, values in kind:
            revision = revisions.get(**{revision_class.source_name:
                                        data_object})
            _assert_revision(revision, data_object, values, changeset,
                             deleted)
            if revision_class is ExternalLinkRevision:
                assert revision.object_revision == issue_revision
            else:
                assert revision.issue_revision_id == issue_revision.id
    stories = changeset.storyrevisions.all()
    assert stories.count() == len(written.sequences)
    for sequence in written.sequences:
        story = sequence.story
        revision = stories.get(story=story)
        _assert_revision(revision, story, {
          'title': story.title, 'sequence_number': story.sequence_number,
          'type': story.type, 'issue': issue, 'page_count': story.page_count,
          'script': story.script, 'synopsis': story.synopsis,
          'notes': story.notes, 'job_number': story.job_number},
          changeset, deleted)
        assert revision.keywords == '; '.join(sorted(
          ('Keyword %d' % story.sequence_number,
           'Theme %d' % story.sequence_number)))
        assert list(revision.universe.all()) == list(story.universe.all())
        if story.type_id == STORY_TYPES['about comics']:
            entry = BiblioEntryRevision.objects.get(storyrevision_ptr=revision)
            assert (entry.page_began, entry.page_ended, entry.abstract,
                    entry.doi) == (3, 9, 'Abstract %d' % story.sequence_number,
                                   '10.1000/%d' % story.sequence_number)
        else:
            assert not BiblioEntryRevision.objects.filter(
              storyrevision_ptr=revision).exists()
        for related, kind in (
              (revision.story_credit_revisions, sequence.credits),
              (revision.story_character_revisions, sequence.characters),
              (revision.story_group_revisions, sequence.groups)):
            assert related.count() == len(kind)
            for data_object, values in kind:
                reserved = related.get(**{related.model.source_name:
                                          data_object})
                _assert_revision(reserved, data_object, values, changeset,
                                 deleted)
        for character, _ in sequence.characters:
            reserved = revision.story_character_revisions.get(
              story_character=character)
            links = sequence.links[character.id]
            assert list(reserved.group_name.all()) == links['group_name']
            assert list(reserved.group.all()) == links['group']
        order = revision.character_order_revisions.get()
        _assert_revision(order, sequence.order, {'type': sequence.order.type},
                         changeset, deleted)
        assert {(row.story_character.story_character_id, row.order_code)
                for row in CharacterThroughOrderRevision.objects.filter(
                  order=order)} == set(sequence.codes.items())
    assert set(RevisionLock.objects.filter(changeset=changeset)
               .values_list('content_type_id', 'object_id')) == \
        _objects(issue, written) | {
          (ContentType.objects.get_for_model(cover).id, cover.id)
          for cover in covers}


@pytest.mark.django_db
def test_reserve_writes_a_revision_and_a_lock_of_each_object(
      client, reserving, parts, issue, any_added_story):
    """
    A reservation holds a revision of each object of the issue with the
    values of its source, the many to many values, keywords, character
    orders and bibliographic entry, and one lock of each object.
    """
    written = _shape(issue, any_added_story, 3, 3, parts, about=True)

    changeset = _reserve(client, issue)

    _assert_reserved(changeset, issue, written)
    assert not changeset.coverrevisions.exists()


@pytest.mark.django_db
def test_reserve_for_deletion_marks_every_revision_deleted(
      reserving, parts, issue, any_added_story):
    """
    A reservation for a deletion holds the same revisions, each marked
    deleted, and a deleted revision of each cover of the issue.
    """
    written = _shape(issue, any_added_story, 2, 2, parts, about=True)
    covers = [Cover.objects.create(issue=issue) for _ in range(2)]

    changeset = _do_reserve(reserving, issue, 'issue', delete=True)

    _assert_reserved(changeset, issue, written, deleted=True, covers=covers)
    reserved = CoverRevision.objects.filter(changeset=changeset)
    assert {(revision.cover, revision.issue, revision.deleted)
            for revision in reserved} == {(cover, issue, True)
                                          for cover in covers}


@pytest.mark.django_db
def test_reserve_leaves_out_the_deleted_items_of_a_sequence(
      client, reserving, parts, issue, any_added_story):
    """
    A credit, a character and a group deleted from a sequence get no
    revision and no lock in the reservation; the other items of the
    sequence are reserved as before. A deleted character has no order
    code, as the approval of its deletion removes it from the order.
    """
    written = _shape(issue, any_added_story, 2, 3, parts)
    sequence = written.sequences[-1]
    deleted = [sequence.credits.pop(1)[0], sequence.characters.pop(1)[0],
               sequence.groups.pop(1)[0]]
    for item in deleted:
        type(item).objects.filter(id=item.id).update(deleted=True)
    CharacterThroughOrder.objects.filter(
      story_character=deleted[1]).delete()
    del sequence.codes[deleted[1].id]

    changeset = _reserve(client, issue)

    _assert_reserved(changeset, issue, written)
    for item, revision_class in zip(deleted, (
          StoryCreditRevision, StoryCharacterRevision, StoryGroupRevision)):
        assert not revision_class.objects.filter(
          changeset=changeset,
          **{revision_class.source_name: item}).exists()
        assert not RevisionLock.objects.filter(
          content_type=ContentType.objects.get_for_model(item),
          object_id=item.id).exists()


def _last(written, kind):
    """The last object of a kind, in the issue or in its last sequence."""
    if kind in ('credits', 'code_numbers', 'external_links'):
        return getattr(written, kind)[-1][0]
    return getattr(written.sequences[-1], kind)[-1][0]


@pytest.mark.django_db
@pytest.mark.parametrize('kind', [
  'credits', 'code_numbers', 'external_links', 'story', 'groups',
  'characters'])
def test_reserve_takes_nothing_when_one_object_is_locked(
      client, reserving, parts, issue, any_added_story, kind):
    """
    When another change holds the lock of one object of the issue, the
    reservation fails and leaves no lock, no revision and no changeset of
    its own; the other lock stays.
    """
    written = _shape(issue, any_added_story, 2, 2, parts)
    locked = written.sequences[-1].story if kind == 'story' else \
        _last(written, kind)
    other = Changeset.objects.create(indexer=reserving, state=states.OPEN,
                                     change_type=CTYPES['issue'])
    RevisionLock.objects.create(locked_object=locked, changeset=other)
    changesets = Changeset.objects.count()

    response = client.post(reverse(
      'reserve_revision', kwargs={'model_name': 'issue', 'id': issue.id}))

    # render_error sends the error page by a redirect
    assert response.status_code == 302
    assert response.url.startswith(reverse('error'))
    assert Changeset.objects.count() == changesets
    assert list(RevisionLock.objects.values_list(
      'changeset_id', 'object_id')) == [(other.id, locked.id)]
    for revision_class in (IssueRevision, IssueCreditRevision,
                           PublisherCodeNumberRevision, ExternalLinkRevision,
                           StoryRevision, StoryCreditRevision,
                           StoryCharacterRevision, StoryGroupRevision,
                           CharacterOrderRevision):
        assert not revision_class.objects.filter(
          changeset__state=states.OPEN).exists()


@pytest.mark.django_db
def test_reserve_takes_the_locks_in_one_order(client, reserving, parts,
                                              issue, any_added_story):
    """
    The locks of the issue's credits, code numbers, sequences and their
    items are written ordered by content type and object, so that two
    reservations take shared rows in the same order.
    """
    written = _shape(issue, any_added_story, 2, 3, parts)
    links = ContentType.objects.get_for_model(ExternalLink)

    changeset = _reserve(client, issue)

    locks = list(RevisionLock.objects.filter(changeset=changeset)
                 .exclude(content_type=links).order_by('id')
                 .values_list('content_type_id', 'object_id'))
    issue_lock = (ContentType.objects.get_for_model(issue).id, issue.id)
    assert locks[0] == issue_lock
    assert locks[1:] == sorted(locks[1:])
    assert len(locks) == len(_objects(issue, written)) - \
        len(written.external_links)


@pytest.mark.django_db
def test_reserve_keeps_the_order_of_the_credits(client, reserving, parts,
                                                issue, any_added_story):
    """
    The edit page lists the credits of the issue and of a sequence by
    credit type, and two credits of one credit type in the order of the
    credits they come from, as before the reservation.
    """
    written = _shape(issue, any_added_story, 1, 4, parts)

    changeset = _reserve(client, issue)

    story_revision = changeset.storyrevisions.get()
    for reserved, kind, source in (
          (changeset.issuerevisions.get().issue_credit_revisions,
           written.credits, 'issue_credit_id'),
          (story_revision.story_credit_revisions,
           written.sequences[0].credits, 'story_credit_id')):
        credits = [credit for credit, _ in kind]
        assert len({credit.credit_type_id for credit in credits}) < \
            len(credits)
        assert list(reserved.values_list(source, flat=True)) == [
          credit.id for credit in sorted(
            credits, key=lambda credit: (credit.credit_type.sort_code,
                                         credit.id))]


def _add_later(sequence, parts):
    """
    Add to a sequence, as an editor does later, an approved credit, and
    an approved character and group that sort before those it has.
    """
    story_revision = StoryRevision.objects.get(story=sequence.story)
    item = next(parts.numbers)
    for kind, model, revision_class, values in (
          (sequence.credits, StoryCredit, StoryCreditRevision,
           _credit_values(item, parts)),
          (sequence.characters, StoryCharacter, StoryCharacterRevision,
           dict(_character_values(item, parts),
                character=_named(Character, 'Added Character',
                                 parts.language))),
          (sequence.groups, StoryGroup, StoryGroupRevision,
           dict(_group_values(item, parts),
                group_name=_named(Group, 'Added Group', parts.language)))):
        added = model.objects.create(story=sequence.story, **values)
        _approved(revision_class, added, parts,
                  story_revision=story_revision, **values)
        kind.append((added, values))


@pytest.mark.django_db
def test_reserve_writes_the_items_sequence_by_sequence_and_by_name(
      client, reserving, parts, issue, any_added_story):
    """
    The new revisions rise sequence by sequence, in each one the credits
    by the id of their source, the characters and the groups by sort
    name, also for a sequence moved to the start of the issue and for
    items added to it later. The page Reorder Characters of a new
    character order lists the characters of the sequence in the order of
    these revisions, so by sort name.
    """
    written = _shape(issue, any_added_story, 2, 3, parts)
    second, first = written.sequences
    Story.objects.filter(id=first.story.id).update(sequence_number=0)
    _add_later(first, parts)

    changeset = _reserve(client, issue)

    story_revision = changeset.storyrevisions.get(story=first.story)
    order_type = CharacterOrderType.objects.create(name='Other Order')
    response = client.get(reverse('create_character_order_revision', kwargs={
      'story_revision_id': story_revision.id, 'type_id': order_type.id}),
      follow=True)
    assert response.status_code == 200
    shown = re.findall(r'name="order_code_(\w+)"', response.content.decode())
    reserved = dict(story_revision.story_character_revisions.values_list(
      'story_character_id', 'id'))
    assert shown == ['boundary'] + [
      str(reserved[character.id]) for character in sorted(
        (character for character, _ in first.characters),
        key=lambda character: character.character.sort_name)]

    for revision_class, kind, sort_key in (
          (StoryCreditRevision, 'credits', lambda credit: credit.id),
          (StoryCharacterRevision, 'characters',
           lambda character: character.character.sort_name),
          (StoryGroupRevision, 'groups',
           lambda group: group.group_name.sort_name)):
        expected = [item.id for sequence in (first, second) for item in
                    sorted((item for item, _ in getattr(sequence, kind)),
                           key=sort_key)]
        assert list(revision_class.objects.filter(changeset=changeset)
                    .order_by('id').values_list(
                      revision_class.source_name + '_id',
                      flat=True)) == expected


@pytest.mark.django_db
def test_reserve_writes_the_keywords_of_a_sequence_by_name(
      client, reserving, parts, issue, any_added_story):
    """
    The keywords of a reserved sequence are written ordered by name, as
    get_keywords gives them to clone(), also when a keyword that sorts
    first was added last and so has the highest id.
    """
    written = _shape(issue, any_added_story, 2, 1, parts)
    story = written.sequences[-1].story
    number = story.sequence_number
    story.keywords.add('Another %d' % number)

    changeset = _reserve(client, issue)

    assert changeset.storyrevisions.get(story=story).keywords == \
        'Another %d; Keyword %d; Theme %d' % (number, number, number)


@pytest.mark.django_db
def test_reserve_fails_for_an_item_with_two_approved_revisions(
      reserving, parts, issue, any_added_story):
    """
    A credit with two approved revisions and no next one is an error, as
    clone() raises for it, and the reservation does not pick one of them.
    """
    written = _shape(issue, any_added_story, 2, 2, parts)
    sequence = written.sequences[-1]
    credit, values = sequence.credits[-1]
    _approved(StoryCreditRevision, credit, parts,
              story_revision=StoryRevision.objects.get(story=sequence.story),
              **values)

    with pytest.raises(StoryCreditRevision.MultipleObjectsReturned):
        _do_reserve(reserving, issue, 'issue')


@pytest.mark.django_db
def test_reserve_fails_for_an_item_without_an_approved_revision(
      reserving, parts, issue, any_added_story):
    """
    A credit without an approved revision is an error of the same kind
    clone() raises for it.
    """
    written = _shape(issue, any_added_story, 2, 2, parts)
    credit, _ = written.sequences[-1].credits[-1]
    StoryCreditRevision.objects.filter(story_credit=credit).delete()

    with pytest.raises(StoryCreditRevision.DoesNotExist):
        _do_reserve(reserving, issue, 'issue')


@pytest.mark.django_db
def test_reserve_fails_for_an_about_comics_sequence_without_its_entry(
      reserving, parts, issue, any_added_story):
    """
    An "about comics" sequence without its bibliographic entry is an
    error: the reservation raises BiblioEntry.DoesNotExist.
    """
    written = _shape(issue, any_added_story, 2, 2, parts, about=True)
    Story.objects.filter(id=written.sequences[-1].story.id).update(
      type_id=STORY_TYPES['about comics'])

    with pytest.raises(BiblioEntry.DoesNotExist):
        _do_reserve(reserving, issue, 'issue')
