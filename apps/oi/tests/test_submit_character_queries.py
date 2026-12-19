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

import pytest

from django.contrib.auth.models import Group as UserGroup
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Creator, CreatorNameDetail, CreditType,
                             Feature, FeatureNameDetail, FeatureType,
                             GroupMembership, GroupMembershipType)
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import Changeset, StoryCreditRevision, StoryRevision
from apps.oi.tests.test_sequence_character_queries import (
  Cast, _add, _another_issue, _reserve)
from apps.oi.views import validate_revision_for_transition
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
