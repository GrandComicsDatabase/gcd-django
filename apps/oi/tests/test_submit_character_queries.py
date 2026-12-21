"""
Submitting an issue change compares its sequences twice, once to find
the sequences to validate and once for the IMPs. Both comparisons read
the characters, groups, universes, feature names, bibliographic entries
and story types of all the sequences together, not once for each
sequence, and the validation of a changed sequence reads no more than
its forms read alone. Which sequences are validated, the validation
errors and the IMPs stay as they were.
"""

import re
import sys

import pytest

from django.contrib.auth.models import Group as UserGroup
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail, Creator,
                             CreatorNameDetail, CreatorSignature,
                             CreditType, Feature, FeatureNameDetail,
                             FeatureType, GroupMembership,
                             GroupMembershipType, StoryArc, StoryType)
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (Changeset, CharacterOrderRevision,
                            CharacterThroughOrderRevision,
                            StoryCharacterRevision, StoryCreditRevision,
                            StoryRevision)
from apps.oi.tests.test_sequence_character_queries import (
  Cast, _add, _another_issue, _reserve)
from apps.oi.views import (validate_changeset_revisions,
                           validate_revision_for_transition)
from apps.stddata.models import Date, Script

# the tables that comparing a sequence reads besides its credits: the
# appearances of characters and groups and the table that ties a
# character to the group it appears in, the characters, groups, their
# names, relations and memberships, the roles, the universes, the
# features and their names, logos and story arcs of the sequence, its
# bibliographic entry and its story type
COMPARED_TABLES = re.compile(
  r'^(oi_story_character_revision\w*|oi_story_group_revision'
  r'|gcd_character\w*|gcd_group\w*|gcd_universe|gcd_multiverse'
  r'|gcd_feature\w*|gcd_story_arc|oi_biblio_entry_revision'
  r'|gcd_biblio_entry|gcd_story_type)$')
FROM = re.compile(r'\bFROM `(\w+)`')
# the tables that the forms of a changed sequence read besides the checks
# of their values: the credits, characters and groups of the sequence, the
# groups of each character, the character orders and the characters in
# them, the relations of the characters and the story types
FORM_TABLES = re.compile(
  r'^(oi_story_credit_revision|oi_story_character_revision\w*'
  r'|oi_story_group_revision|oi_character_order_revision\w*'
  r'|gcd_character_relation|gcd_story_type)$')
TABLES = re.compile(r'\b(?:FROM|JOIN) `(\w+)`')
# a check of a value reads the one row of that value by its id: a field
# takes it with get (LIMIT 21), the model checks a foreign key with
# exists (LIMIT 1)
BY_ID = r'`%s`\.`id` = \d+\)? LIMIT (?:1|21)$'
# the hero and the team are shown with their language and disambiguation
MEMBER_ERROR = re.compile(rb'Some Hero[^<]* is not member of the group '
                          rb'Some Team')


@pytest.fixture
def editor(any_indexer):
    """An editor who can reserve, approve and submit."""
    # promotions of the indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        UserGroup.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    return any_indexer


class SubmitCast(Cast):
    """
    The cast of the compare page tests, with the two team members as
    members of the team, an artist for the credits and a feature with
    its name for the sequences.
    """

    def __init__(self, language):
        """Create the cast, the memberships, the artist and the feature."""
        super().__init__(language)
        member = GroupMembershipType.objects.get_or_create(type='member')[0]
        for name in (self.first, self.second):
            GroupMembership.objects.create(
              character=name.character, group=self.team.group,
              membership_type=member, notes='')
        script = Script.objects.get_or_create(
          id=Script.LATIN_PK,
          defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                    'name': 'Latin'})[0]
        for name, id in CREDIT_TYPES.items():
            CreditType.objects.get_or_create(
              id=id, defaults={'name': name, 'sort_code': id})
        creator = Creator.objects.create(
          gcd_official_name='Some Artist', sort_name='Artist, Some',
          birth_date=Date.objects.create(), death_date=Date.objects.create())
        self.artist = CreatorNameDetail.objects.create(
          name='Some Artist', sort_name='Artist, Some', creator=creator,
          is_official_name=True, in_script=script)
        feature = Feature.objects.create(
          name='Some Feature', sort_name='Some Feature', disambiguation='',
          genre='', language=language, year_first_published=1940,
          notes='', feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'Character'})[0])
        self.feature = FeatureNameDetail.objects.create(
          feature=feature, name='Some Feature', sort_name='Some Feature',
          is_official_name=True)


@pytest.fixture
def cast(any_language):
    """The characters, groups, artist and feature of the sequences."""
    return SubmitCast(any_language)


def _approved(client, editor, issue, n, cast, legacy=False):
    """
    Add n sequences with the cast, the four credits of a comic story by
    the artist and the feature name, approve them and reserve the issue
    again. With legacy the hero of the second sequence appears in the
    team, which he is not a member of, as old data can.
    """
    changeset = _add(client, editor, issue, n, cast)
    for revision in changeset.storyrevisions.all():
        for credit_type in ('script', 'pencils', 'inks', 'letters'):
            StoryCreditRevision.objects.create(
              changeset=changeset, story_revision=revision,
              creator=cast.artist,
              credit_type=CreditType.objects.get(
                id=CREDIT_TYPES[credit_type]))
        revision.feature_name.set([cast.feature])
    if legacy:
        second = changeset.storyrevisions.get(sequence_number=1)
        second.story_character_revisions.get(character=cast.hero)\
              .group_name.set([cast.team])
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=editor, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')
    return _reserve(client, editor, issue)


def _sequence(changeset, number):
    """The revision of the sequence with the given number."""
    return changeset.storyrevisions.get(sequence_number=number)


def _change_title(changeset, number=0):
    """Give the sequence with the given number another title."""
    revision = _sequence(changeset, number)
    revision.title = 'Another Title'
    revision.save()


def _submit(client, editor, changeset):
    """Submit changeset as the editor; the response and its statements."""
    client.force_login(editor)
    with CaptureQueriesContext(connection) as queries:
        response = client.post(reverse('submit', kwargs={'id': changeset.id}),
                               {'comments': ''})
    changeset.refresh_from_db()
    return response, queries


def _reads(queries):
    """The statements on each of COMPARED_TABLES, by table."""
    reads = {}
    for query in queries.captured_queries:
        table = FROM.search(query['sql'])
        if table and COMPARED_TABLES.match(table.group(1)):
            reads[table.group(1)] = reads.get(table.group(1), 0) + 1
    return reads


@pytest.mark.django_db
def test_submit_compare_reads_do_not_grow(client, editor, cast,
                                          any_added_issue):
    """
    Three more unchanged sequences cost no more statements on the tables
    of the characters, groups, universes, features, bibliographic entries
    and story types; one sequence has another title.
    """
    reads = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        changeset = _approved(client, editor, issue, n, cast)
        _change_title(changeset)
        response, queries = _submit(client, editor, changeset)
        assert response.status_code == 302
        assert changeset.state == states.PENDING
        reads.append(_reads(queries))
    assert reads[0] == reads[1]


@pytest.mark.django_db
def test_validation_reads_no_more_than_the_forms(client, editor, cast,
                                                 any_added_issue):
    """
    A second changed sequence costs the submit no more statements on the
    tables of the characters, groups, universes, features, bibliographic
    entries and story types than the validation of that sequence alone,
    on a revision read from the database without the lists of the submit.
    """
    reads = []
    for issue, changed in ((any_added_issue, 1),
                           (_another_issue(editor, any_added_issue), 2)):
        changeset = _approved(client, editor, issue, 3, cast)
        for number in range(changed):
            _change_title(changeset, number)
        if changed == 2:
            alone = StoryRevision.objects.get(
              id=_sequence(changeset, 1).id)
            request = RequestFactory().post('/')
            request.user = editor
            with CaptureQueriesContext(connection) as queries:
                assert validate_revision_for_transition(alone, request) \
                  == []
            by_forms = _reads(queries)
        response, queries = _submit(client, editor, changeset)
        assert response.status_code == 302
        reads.append(_reads(queries))
    for table in set(reads[0]) | set(reads[1]):
        assert reads[1].get(table, 0) - reads[0].get(table, 0) <= \
          by_forms.get(table, 0), table


@pytest.mark.django_db
@pytest.mark.parametrize('change', ['role', 'group universe'])
def test_changed_appearance_scores(client, editor, cast, any_added_issue,
                                   change):
    """
    A changed role or group universe of a character makes its sequence
    changed: the submit goes through and the change gets the IMPs that
    the revisions read one by one give.
    """
    changeset = _approved(client, editor, any_added_issue, 3, cast)
    appearance = _sequence(changeset, 2).story_character_revisions.get(
      character=cast.first)
    if change == 'role':
        appearance.role = cast.role
    else:
        appearance.group_universe = cast.other_universe
    appearance.save()
    expected = 0
    for revision in Changeset.objects.get(id=changeset.id).revisions:
        revision.compare_changes()
        expected += revision.calculate_imps()

    response, queries = _submit(client, editor, changeset)
    assert response.status_code == 302
    assert changeset.state == states.PENDING
    assert changeset.imps == expected > 0


@pytest.mark.django_db
def test_member_of_another_group_is_refused(client, editor, cast,
                                            any_added_issue):
    """
    A character put in a group he is not a member of still stops the
    submit with the error of the form.
    """
    changeset = _approved(client, editor, any_added_issue, 3, cast)
    _sequence(changeset, 2).story_character_revisions.get(
      character=cast.hero).group_name.set([cast.team])

    response, queries = _submit(client, editor, changeset)
    assert response.status_code == 200
    assert MEMBER_ERROR.search(response.content)
    assert changeset.state == states.OPEN


@pytest.mark.django_db
def test_unchanged_legacy_sequence_does_not_block(client, editor, cast,
                                                  any_added_issue):
    """
    An unchanged sequence with old data that its form refuses, a hero in
    a team he is not a member of, does not stop the submit of a change
    to another sequence.
    """
    changeset = _approved(client, editor, any_added_issue, 3, cast,
                          legacy=True)
    _change_title(changeset)

    response, queries = _submit(client, editor, changeset)
    assert not MEMBER_ERROR.search(response.content)
    assert response.status_code == 302
    assert changeset.state == states.PENDING


def _form_reads(queries):
    """
    The statements on FORM_TABLES, by the first of them that each one
    reads, without the checks of the values, which read one row by its id.
    """
    reads = {}
    for query in queries.captured_queries:
        sql = query['sql']
        tables = [table for table in TABLES.findall(sql)
                  if FORM_TABLES.match(table)]
        if tables and not re.search(BY_ID % tables[0], sql):
            reads[tables[0]] = reads.get(tables[0], 0) + 1
    return reads


def _signed_and_ordered(changeset, cast):
    """
    Sign the pencils of each sequence of changeset with a signature of the
    artist, and order the first member before the hero by importance in
    the second sequence; the first one keeps its order by appearance.
    """
    signature = CreatorSignature.objects.create(
      name='Some Artist', creator=cast.artist.creator, notes='')
    pencils = StoryCreditRevision.objects.filter(
      changeset=changeset, credit_type_id=CREDIT_TYPES['pencils'])
    pencils.update(is_signed=True, signature=signature)
    second = _sequence(changeset, 1)
    order = CharacterOrderRevision.objects.create(
      changeset=changeset, story_revision=second, type=cast.by_importance)
    for code, name in enumerate((cast.first, cast.hero)):
        CharacterThroughOrderRevision.objects.create(
          order=order, order_code=code,
          story_character=second.story_character_revisions.get(
            character=name))


def _check(changeset, editor):
    """The sequence numbers and messages of the invalid revisions."""
    request = RequestFactory().post('/')
    request.user = editor
    return [(revision.sequence_number, messages) for revision, messages
            in validate_changeset_revisions(changeset, request)]


@pytest.mark.django_db
def test_form_check_reads_do_not_grow(client, editor, cast,
                                      any_added_issue):
    """
    Three more changed sequences cost the check of their forms no more
    statements on the rows of their credits, characters, groups and
    character orders, on the relations of the characters and on the story
    types: the forms take the rows that the submit read for all the
    sequences together. Only the checks of the values, each one row read
    by its id, grow with the sequences. The IMPs are those that the
    revisions read one by one give.
    """
    reads = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        changeset = _approved(client, editor, issue, n, cast)
        _signed_and_ordered(changeset, cast)
        for number in range(n):
            _change_title(changeset, number)
        expected = 0
        for revision in Changeset.objects.get(id=changeset.id).revisions:
            revision.compare_changes()
            expected += revision.calculate_imps()

        response, queries = _submit(client, editor, changeset)
        assert response.status_code == 302
        assert changeset.state == states.PENDING
        assert changeset.imps == expected > 0
        reads.append(_form_reads(queries))
    assert reads[0] == reads[1]


@pytest.mark.django_db
def test_form_check_messages(client, editor, cast, any_added_issue):
    """
    The forms check the rows that the submit read as they check the rows
    of a sequence alone: a credited name equal to the name of the creator
    and a hero in a team he is not a member of give their messages on
    their sequences; the unchanged sequence is not checked.
    """
    changeset = _approved(client, editor, any_added_issue, 3, cast)
    _signed_and_ordered(changeset, cast)
    _sequence(changeset, 0).story_credit_revisions.filter(
      credit_type_id=CREDIT_TYPES['pencils']).update(
      is_credited=True, credited_as='Some Artist')
    _sequence(changeset, 1).story_character_revisions.get(
      character=cast.hero).group_name.set([cast.team])

    assert _check(changeset, editor) == [
      (1, ['Some Hero [golden age] (Test Language) is not member of the '
           'group Some Team (Test Language)']),
      (0, ['Name entered as "credited as" is identical to the creator '
           'name.'])]


class _FormCheckStatements:
    """
    Counts the statements that the form check of Submit sends: those sent
    while validate_revision_for_transition runs for a changed sequence.
    """

    def __init__(self):
        """Start the count at zero."""
        self.count = 0

    def __call__(self, execute, sql, params, many, context):
        """Count the statement when the form check sends it; send it."""
        frame = sys._getframe()
        while frame is not None:
            if frame.f_code is validate_revision_for_transition.__code__:
                self.count += 1
                break
            frame = frame.f_back
        return execute(sql, params, many, context)


@pytest.mark.django_db
def test_form_check_statements_do_not_grow(client, editor, cast,
                                           any_added_issue):
    """
    Three more changed sequences cost the form check of Submit no more
    statements. Each sequence has the four credits of the artist, one of
    them signed with a signature, the hero with his civilian identity,
    the two team members with the group universe, one with a role, the
    team, story universes, a feature name and a story arc: the forms take
    these values from the rows that the submit read for all the sequences
    together, and do not read them again one by one.
    """
    arc = StoryArc.objects.create(
      name='Some Arc', sort_name='Some Arc', disambiguation='',
      language=cast.hero.character.language, description='', notes='')
    counts = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        changeset = _approved(client, editor, issue, n, cast)
        _signed_and_ordered(changeset, cast)
        for number in range(n):
            revision = _sequence(changeset, number)
            revision.title = 'Another Title'
            revision.save()
            revision.universe.set([cast.universe, cast.other_universe])
            revision.story_arc.set([arc])

        statements = _FormCheckStatements()
        client.force_login(editor)
        with connection.execute_wrapper(statements):
            response = client.post(
              reverse('submit', kwargs={'id': changeset.id}),
              {'comments': ''})
        changeset.refresh_from_db()
        assert response.status_code == 302
        assert changeset.state == states.PENDING
        counts.append(statements.count)
    assert counts[0] == counts[1]


def _approved_with_orders(client, editor, issue, n, cast):
    """
    As _approved, and then order the first member before the hero by
    importance in each sequence, approve that change too and reserve the
    issue again: each character order has a previous revision.
    """
    changeset = _approved(client, editor, issue, n, cast)
    for number in range(n):
        revision = _sequence(changeset, number)
        order = CharacterOrderRevision.objects.create(
          changeset=changeset, story_revision=revision,
          type=cast.by_importance)
        for code, name in enumerate((cast.first, cast.hero)):
            CharacterThroughOrderRevision.objects.create(
              order=order, order_code=code,
              story_character=revision.story_character_revisions.get(
                character=name))
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=editor, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')
    return _reserve(client, editor, issue)


@pytest.mark.django_db
def test_submit_statements_with_orders_do_not_grow(client, editor, cast,
                                                   any_added_issue):
    """
    Three more changed sequences, each with a character order of an
    earlier approved change, cost the whole Submit no more statements:
    counting the IMPs takes the previous revision of each order with the
    list of the orders, not one by one.
    """
    counts = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        changeset = _approved_with_orders(client, editor, issue, n, cast)
        for number in range(n):
            _change_title(changeset, number)
        client.force_login(editor)
        with CaptureQueriesContext(connection) as queries:
            response = client.post(
              reverse('submit', kwargs={'id': changeset.id}),
              {'comments': ''})
        changeset.refresh_from_db()
        assert response.status_code == 302
        assert changeset.state == states.PENDING
        counts.append(len(queries.captured_queries))
    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_old_type_of_changed_sequence_is_refused(client, editor, cast,
                                                 any_added_issue):
    """
    A changed sequence of a comics series whose type is an old one gets
    the message of the type field, and Submit leaves the change open.
    """
    changeset = _approved(client, editor, any_added_issue, 2, cast)
    second = _sequence(changeset, 1)
    second.type = StoryType.objects.get(name='(unknown)')
    second.save()
    _change_title(changeset, 1)
    assert _check(changeset, editor) == [
      (1, ['Select a valid choice. That choice is not one of the available '
           'choices.',
           'Please correct the field errors.  Scroll down to see the '
           'specific error message(s) next to each field.'])]
    response, queries = _submit(client, editor, changeset)
    assert response.status_code == 200
    assert changeset.state == states.OPEN


@pytest.mark.django_db
def test_saved_filler_passes_the_check(client, editor, cast,
                                       any_added_issue):
    """
    A sequence saved as a filler, a type that a new sequence of a comics
    publication cannot take, keeps it: the check of its form allows the
    type the sequence has.
    """
    changeset = _approved(client, editor, any_added_issue, 2, cast)
    StoryRevision.objects.filter(id=_sequence(changeset, 1).id).update(
      type=StoryType.objects.get(name='filler'))

    assert _check(changeset, editor) == []


TYPE_NOT_ALLOWED = [
  'Sequence type not allowed for this issue or series.',
  'Please correct the field errors.  Scroll down to see the specific '
  'error message(s) next to each field.']


@pytest.mark.django_db
def test_type_on_a_series_that_is_not_comics(client, editor, cast,
                                             any_added_issue):
    """
    A changed sequence of a series that is not a comics publication keeps
    a comic story, a type that such a series allows, and gets the message
    of the type for an illustration, which it does not allow.
    """
    series = any_added_issue.series
    series.is_comics_publication = False
    series.has_about_comics = False
    series.save()
    changeset = _approved(client, editor, any_added_issue, 2, cast)
    StoryRevision.objects.filter(id=_sequence(changeset, 1).id).update(
      type=StoryType.objects.get(name='illustration'))
    _change_title(changeset, 0)
    _change_title(changeset, 1)
    assert _check(changeset, editor) == [(1, TYPE_NOT_ALLOWED)]


@pytest.mark.django_db
def test_type_of_a_sequence_on_a_variant(client, editor, cast,
                                         any_added_variant):
    """
    A sequence added to a variant gets the message of the type for a
    comic story, as a variant takes only a cover, and none as a cover
    with its credit fields marked empty.
    """
    changeset = _add(client, editor, any_added_variant, 1, cast)
    assert _check(changeset, editor) == [(0, TYPE_NOT_ALLOWED)]
    StoryRevision.objects.filter(id=_sequence(changeset, 0).id).update(
      type=StoryType.objects.get(name='cover'), no_script=True,
      no_pencils=True, no_inks=True, no_letters=True)
    assert _check(changeset, editor) == []


@pytest.mark.django_db
def test_order_notice_on_the_edit_page(client, editor, cast,
                                       any_added_issue):
    """
    The edit page of a sequence with an order of its characters, by
    appearance or by importance, says that orders exist; the page of a
    sequence without one does not.
    """
    changeset = _approved(client, editor, any_added_issue, 3, cast)
    _signed_and_ordered(changeset, cast)
    client.force_login(editor)
    notices = []
    for number in range(3):
        response = client.get(reverse(
          'edit_revision', kwargs={'model_name': 'story',
                                   'id': _sequence(changeset, number).id}))
        assert response.status_code == 200
        notices.append(b'Character orders exist.' in response.content)
    assert notices == [True, True, False]


@pytest.mark.django_db
def test_civilian_after_alias_on_the_edit_page(client, editor, cast,
                                               any_added_issue):
    """
    The edit page of a sequence lists the civilian identity of the hero
    after the hero, also when its name sorts first, and the other
    characters by their names.
    """
    cast.person.sort_name = 'Aaa Person'
    cast.person.save()
    changeset = _approved(client, editor, any_added_issue, 1, cast)
    client.force_login(editor)
    response = client.get(reverse(
      'edit_revision', kwargs={'model_name': 'story',
                               'id': _sequence(changeset, 0).id}))
    assert response.status_code == 200
    names = [form.instance.character.name
             for form in response.context['characters_formset'].forms
             if form.instance.id]
    assert names == ['First Member', 'Other Hero', 'Second Member',
                     'Some Hero', 'Some Person']


@pytest.mark.django_db
def test_deleted_credit_is_not_checked(client, editor, cast,
                                       any_added_issue):
    """
    A credit that the indexer deleted is not checked: its credited name,
    equal to the name of the creator, gives no message on the changed
    sequence.
    """
    changeset = _approved(client, editor, any_added_issue, 2, cast)
    _change_title(changeset, 0)
    StoryCreditRevision.objects.create(
      changeset=changeset, story_revision=_sequence(changeset, 0),
      creator=cast.artist, credit_type_id=CREDIT_TYPES['pencils'],
      is_credited=True, credited_as='Some Artist', deleted=True)

    assert _check(changeset, editor) == []


@pytest.mark.django_db
def test_messages_follow_the_order_of_the_credits(client, editor, cast,
                                                  any_added_issue):
    """
    Two wrong credits of one sequence give their messages in the order of
    the credits on the edit page: the pencils before the inks.
    """
    changeset = _approved(client, editor, any_added_issue, 2, cast)
    credits = _sequence(changeset, 0).story_credit_revisions
    credits.filter(credit_type_id=CREDIT_TYPES['pencils']).update(
      is_credited=True, credited_as='Some Artist')
    credits.filter(credit_type_id=CREDIT_TYPES['inks']).update(
      credit_name='credited')

    assert _check(changeset, editor) == [
      (0, ['Name entered as "credited as" is identical to the creator '
           'name.',
           '"Credit description" cannot be "credited". Please tick '
           '"Is credited" instead.'])]


def _character_forms(client, editor, changeset, number):
    """The forms of the characters on the edit page of the sequence."""
    client.force_login(editor)
    response = client.get(reverse(
      'edit_revision', kwargs={'model_name': 'story',
                               'id': _sequence(changeset, number).id}))
    assert response.status_code == 200
    return response.context['characters_formset'].forms


@pytest.mark.django_db
def test_blank_character_form_is_last(client, editor, cast,
                                      any_added_issue):
    """
    On the edit page of a sequence the blank form for a new character
    comes after the forms of the saved characters.
    """
    changeset = _approved(client, editor, any_added_issue, 1, cast)
    forms = _character_forms(client, editor, changeset, 0)

    assert forms[-1].instance.id is None
    assert all(form.instance.id for form in forms[:-1])


@pytest.mark.django_db
def test_civilian_right_after_hero(client, editor, cast, any_added_issue):
    """
    On the edit page of a sequence the civilian identity of the hero comes
    right after the hero, also before a character whose name sorts after
    both.
    """
    character = Character.objects.create(
      name='Zzz Member', sort_name='Zzz Member', disambiguation='',
      language=cast.hero.character.language, description='', notes='')
    last = CharacterNameDetail.objects.create(
      name='Zzz Member', sort_name='Zzz Member', character=character,
      is_official_name=True)
    changeset = _approved(client, editor, any_added_issue, 1, cast)
    StoryCharacterRevision.objects.create(
      changeset=changeset, story_revision=_sequence(changeset, 0),
      character=last)
    names = [form.instance.character.name
             for form in _character_forms(client, editor, changeset, 0)
             if form.instance.id]

    assert names == ['First Member', 'Other Hero', 'Second Member',
                     'Some Hero', 'Some Person', 'Zzz Member']
