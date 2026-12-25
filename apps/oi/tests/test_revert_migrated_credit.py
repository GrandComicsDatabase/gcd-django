# -*- coding: utf-8 -*-
"""Tests of undoing the migration of a text credit on the edit form."""

import re
from urllib.parse import urlencode

import pytest

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.signals import request_started
from django.db import connection
from django.forms import CheckboxInput
from django.http import QueryDict
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from apps.gcd.models import (Creator, CreatorNameDetail, CreatorSignature,
                             CreditType, NameType, StoryCredit)
from apps.gcd.models.issue import IssueCredit
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi.forms import get_revision_form
from apps.oi.forms.issue import IssueRevisionFormSet
from apps.oi.forms.story import StoryRevisionFormSet
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, IssueCreditRevision,
                            IssueRevision, StoryCreditRevision,
                            StoryRevision)
from apps.oi.views import validate_revision_for_transition
from apps.stddata.models import Date, Script

SCRIPT = 'Anna Alpha; Some Stranger; Bob Beta'
ANNA = ('Anna Alpha', 'script')
BOB = ('Bob Beta', 'script')
ISSUE_ANNA = ('Anna Alpha', 'editing')
REFUSAL = 'would migrate this credit again'


def _creator(name):
    """Create a creator and return the official name."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    creator = Creator.objects.create(
      gcd_official_name=name, birth_date=Date.objects.create(),
      death_date=Date.objects.create(), birth_province='', birth_city='',
      death_province='', death_city='', bio='', notes='')
    return CreatorNameDetail.objects.create(
      name=name, creator=creator, is_official_name=True, in_script=script)


def _refetch(revision):
    """Return a new copy of the revision, without any cached state."""
    return type(revision).objects.get(id=revision.id)


def _migrated_with(revision, **old_text):
    """Give the revision and its approved version the text, then migrate."""
    type(revision).objects.filter(
      id__in=[revision.id, revision.previous_revision_id]).update(**old_text)
    revision = _refetch(revision)
    revision.migrate_credits()
    return _refetch(revision)


def _rows(revision):
    """Return the forms of the credit rows of the revision."""
    formset = revision.extra_forms(RequestFactory().get('/'))[
      'credits_formset']
    return formset.initial_forms


def _key(form):
    """Return the creator name and credit type of a credit row."""
    return (form.instance.creator.name, form.instance.credit_type.name)


def _offered(revision):
    """Return the credit rows which offer to revert the migration."""
    return [_key(form) for form in _rows(revision)
            if 'revert_migration' in form.fields]


def _credits(revision):
    """Return all the credit rows of the revision, by name and type."""
    return [_key(form) for form in _rows(revision)]


def _form_data(form):
    """Return the data a browser sends for a form saved unchanged."""
    data = QueryDict(mutable=True)
    for bound_field in form:
        value = bound_field.value()
        if isinstance(bound_field.field.widget, CheckboxInput):
            if value:
                data[bound_field.html_name] = 'on'
        elif isinstance(value, (list, tuple)):
            data.setlist(bound_field.html_name, [str(v) for v in value])
        elif value is not None:
            data[bound_field.html_name] = str(value)
    return data


def _save(client, user, revision, revert=(), remove=(), button='save',
          **changes):
    """Press a button on the edit page, after changing the given things."""
    revision = _refetch(revision)
    form = get_revision_form(revision, user=user)(instance=revision)
    data = _form_data(form)
    extra_forms = revision.extra_forms(RequestFactory().get('/'))
    for formset in extra_forms.values():
        if formset:
            data.update(_form_data(formset.management_form))
            for row in formset.forms:
                data.update(_form_data(row))
    for row in extra_forms['credits_formset'].initial_forms:
        if _key(row) in revert:
            data[row.add_prefix('revert_migration')] = 'on'
        if _key(row) in remove:
            data[row.add_prefix('DELETE')] = 'on'
    data.update(changes)
    data[button] = 'Save'
    return client.post(reverse('process_revision',
                               kwargs={'id': revision.id,
                                       'model_name': revision.source_name}),
                       data)


@pytest.fixture(autouse=True)
def credit_types(db):
    """The credit types, which migration refers to by their id."""
    for name, type_id in CREDIT_TYPES.items():
        CreditType.objects.get_or_create(
          id=type_id, defaults={'name': name, 'sort_code': type_id})


@pytest.fixture
def names(db):
    """The names of two creators, who are in the text credits."""
    return {name: _creator(name) for name in ('Anna Alpha', 'Bob Beta')}


@pytest.fixture
def indexer(client, any_indexer):
    """Log in the indexer who owns the changes."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture
def issue_change(any_editing_changeset):
    """An open change of the kind that edits an issue and its sequences."""
    any_editing_changeset.change_type = CTYPES['issue']
    any_editing_changeset.save()
    return any_editing_changeset


@pytest.fixture
def migrated(issue_change, any_edit_story_rev, names):
    """An edited sequence whose script has just been migrated."""
    return _migrated_with(any_edit_story_rev, script=SCRIPT)


@pytest.fixture
def migrated_issue(issue_change, any_added_issue, names):
    """An edited issue whose editing has just been migrated."""
    return _migrated_with(IssueRevision.clone(any_added_issue, issue_change),
                          editing='Anna Alpha; Some Stranger')


@pytest.mark.django_db
def test_revert_puts_one_credit_back_in_its_old_place(client, indexer,
                                                      migrated):
    """Only the checked row is reverted, in its place in the old order."""
    assert migrated.script == 'Some Stranger'
    assert _offered(migrated) == [ANNA, BOB]

    response = _save(client, indexer, migrated, revert=[ANNA])

    assert response.status_code == 302
    migrated = _refetch(migrated)
    assert migrated.script == 'Anna Alpha; Some Stranger'
    assert _credits(migrated) == [BOB]


@pytest.mark.django_db
def test_revert_of_the_last_credit_goes_after_the_rest(client, indexer,
                                                       migrated):
    """A credit which came last in the old text is put back at the end."""
    response = _save(client, indexer, migrated, revert=[BOB])

    assert response.status_code == 302
    migrated = _refetch(migrated)
    assert migrated.script == 'Some Stranger; Bob Beta'
    assert _credits(migrated) == [ANNA]


@pytest.mark.django_db
def test_the_edit_page_shows_the_checkbox(client, indexer, migrated):
    """The row of a migrated credit has the checkbox on the real page."""
    response = client.get(reverse('edit_revision',
                                  kwargs={'id': migrated.id,
                                          'model_name': 'story'}))

    assert response.status_code == 200
    page = response.content.decode()
    assert 'name="story_credit_revisions-0-revert_migration"' in page
    assert '<i>Anna Alpha</i>' in page


@pytest.mark.django_db
def test_the_help_text_escapes_the_old_credit(issue_change,
                                              any_edit_story_rev, names):
    """Text from the old credit cannot add markup to the edit page."""
    revision = _migrated_with(any_edit_story_rev,
                              script='Anna Alpha (<b>plot</b>)')

    help_text = _rows(revision)[0].fields['revert_migration'].help_text

    assert '&lt;b&gt;plot' in help_text
    assert '<b>' not in help_text


@pytest.mark.django_db
def test_no_revert_on_an_added_sequence(any_added_story_rev, names):
    """A new sequence has no approved text to go back to."""
    any_added_story_rev.script = SCRIPT
    any_added_story_rev.save()
    any_added_story_rev.migrate_credits()

    assert len(_credits(any_added_story_rev)) == 2
    assert _offered(any_added_story_rev) == []


@pytest.mark.django_db
def test_no_revert_on_a_forked_sequence(any_added_story, issue_change, names):
    """A sequence copied from another one has no approved text either."""
    revision = StoryRevision.clone(any_added_story, issue_change, fork=True)
    revision.script = SCRIPT
    revision.save()
    revision.migrate_credits()

    assert len(_credits(revision)) == 2
    assert _offered(revision) == []


@pytest.mark.django_db
def test_no_revert_on_an_added_variant(any_added_variant_rev, names):
    """The approved text of the base issue is not the variant's own."""
    any_added_variant_rev.variant_of.revisions.update(editing='Anna Alpha')
    IssueCreditRevision.objects.create(
      changeset=any_added_variant_rev.changeset, credit_name='editor',
      issue_revision=any_added_variant_rev, creator=names['Anna Alpha'],
      credit_type_id=CREDIT_TYPES['editing'])

    assert _refetch(any_added_variant_rev).previous() is not None
    assert len(_credits(any_added_variant_rev)) == 1
    assert _offered(any_added_variant_rev) == []


@pytest.mark.django_db
def test_no_revert_of_a_credit_from_an_approved_change(migrated, names):
    """A row with a source was not migrated in this change."""
    row = migrated.story_credit_revisions.get(creator=names['Anna Alpha'])
    row.story_credit = StoryCredit.objects.create(
      story=migrated.story, creator=row.creator, credit_type=row.credit_type,
      signed_as='', credited_as='', sourced_by='', credit_name='')
    row.save()

    assert _offered(migrated) == [BOB]


@pytest.mark.django_db
def test_no_revert_of_a_sourced_credit(migrated, names):
    """Migration never sets a source, so an indexer has worked on the row."""
    row = migrated.story_credit_revisions.get(creator=names['Anna Alpha'])
    row.is_sourced = True
    row.sourced_by = 'an interview'
    row.save()

    assert _offered(migrated) == [BOB]


@pytest.mark.django_db
def test_no_revert_of_a_credit_with_a_signature(migrated, names):
    """Migration never picks a signature either."""
    row = migrated.story_credit_revisions.get(creator=names['Anna Alpha'])
    row.is_signed = True
    row.signature = CreatorSignature.objects.create(
      name='AA', creator=row.creator.creator, notes='', generic=True)
    row.save()

    assert _offered(migrated) == [BOB]


@pytest.mark.django_db
def test_no_revert_of_a_hand_added_credit(migrated):
    """A row for somebody not named in the old text cannot be traced."""
    StoryCreditRevision.objects.create(
      changeset=migrated.changeset, story_revision=migrated,
      creator=_creator('Carla Gamma'), credit_type_id=CREDIT_TYPES['script'])

    assert len(_credits(migrated)) == 3
    assert _offered(migrated) == [ANNA, BOB]


@pytest.mark.django_db
def test_no_revert_when_the_creator_is_in_two_credits(issue_change,
                                                      any_edit_story_rev,
                                                      names):
    """Two old credits of the same creator cannot be told apart."""
    revision = _migrated_with(any_edit_story_rev,
                              script='Anna Alpha; Anna Alpha (plot); Bob Beta')

    assert len(_credits(revision)) == 3
    assert _offered(revision) == [BOB]


@pytest.mark.django_db
def test_a_combination_is_judged_per_resulting_type(issue_change,
                                                    any_edit_story_rev, names):
    """The rows of a combined credit only trace to the text of their type."""
    revision = _migrated_with(any_edit_story_rev, pencils='Anna Alpha')
    StoryCreditRevision.objects.create(
      changeset=revision.changeset, story_revision=revision,
      creator=names['Anna Alpha'], credit_type_id=CREDIT_TYPES['inks'])

    assert len(_credits(revision)) == 2
    assert _offered(revision) == [('Anna Alpha', 'pencils')]


@pytest.mark.django_db
def test_a_later_edit_of_the_text_survives(client, indexer, migrated):
    """Text typed after the migration is kept next to the restored credit."""
    response = _save(client, indexer, migrated, revert=[ANNA],
                     script='Some Stranger; New Person')

    assert response.status_code == 302
    migrated = _refetch(migrated)
    assert migrated.script == 'Anna Alpha; Some Stranger; New Person'
    assert _credits(migrated) == [BOB]


@pytest.mark.django_db
def test_an_invalid_form_changes_nothing(client, indexer, migrated):
    """A form with errors reverts nothing, whatever is checked."""
    response = _save(client, indexer, migrated, revert=[ANNA],
                     page_count='not a number')

    assert response.status_code == 200
    assert 'Enter a number' in response.content.decode()
    migrated = _refetch(migrated)
    assert migrated.script == 'Some Stranger'
    assert _credits(migrated) == [ANNA, BOB]


@pytest.mark.django_db
def test_issue_editing_round_trip(client, indexer, migrated_issue):
    """The editing of an issue is migrated, then put back in the text."""
    assert migrated_issue.editing == 'Some Stranger'
    assert _offered(migrated_issue) == [('Anna Alpha', 'editing')]

    response = _save(client, indexer, migrated_issue,
                     revert=[('Anna Alpha', 'editing')])

    assert response.status_code == 302
    migrated_issue = _refetch(migrated_issue)
    assert migrated_issue.editing == 'Anna Alpha; Some Stranger'
    assert _credits(migrated_issue) == []


@pytest.mark.django_db
def test_reverting_everything_leaves_no_change(client, indexer, migrated):
    """After a full revert the comparison has nothing to report."""
    response = _save(client, indexer, migrated, revert=[ANNA, BOB])

    assert response.status_code == 302
    migrated = _refetch(migrated)
    assert migrated.script == SCRIPT
    assert _credits(migrated) == []
    migrated.compare_changes()
    assert migrated.is_changed is False


@pytest.mark.django_db
def test_save_and_migrate_refuses_a_checked_revert(client, indexer, migrated):
    """Migrating would silently undo the revert, so nothing is saved."""
    response = _save(client, indexer, migrated, revert=[ANNA],
                     button='save_migrate', title='Not saved')

    assert response.status_code == 200
    assert REFUSAL in response.content.decode()
    migrated = _refetch(migrated)
    assert migrated.script == 'Some Stranger'
    assert migrated.title != 'Not saved'
    assert _credits(migrated) == [ANNA, BOB]


@pytest.mark.django_db
def test_save_and_migrate_refuses_a_revert_on_an_issue(client, indexer,
                                                       migrated_issue):
    """The issue form refuses the combination in the same way."""
    response = _save(client, indexer, migrated_issue, revert=[ISSUE_ANNA],
                     button='save_migrate', notes='Not saved')

    assert response.status_code == 200
    assert REFUSAL in response.content.decode()
    migrated_issue = _refetch(migrated_issue)
    assert migrated_issue.editing == 'Some Stranger'
    assert migrated_issue.notes != 'Not saved'
    assert _credits(migrated_issue) == [ISSUE_ANNA]


@pytest.mark.django_db
def test_save_and_migrate_works_without_a_revert(client, indexer, migrated):
    """Only a checked revert stops Save And Migrate."""
    response = _save(client, indexer, migrated, button='save_migrate')

    assert response.status_code == 302
    assert _credits(_refetch(migrated)) == [ANNA, BOB]


@pytest.mark.django_db
@pytest.mark.parametrize('other_name', [False, True])
def test_no_revert_when_two_rows_could_claim_one_credit(
        issue_change, any_edit_story_rev, names, other_name):
    """A hand-added row of the creator, in any name, makes it ambiguous."""
    revision = _migrated_with(any_edit_story_rev, script='Anna Alpha')
    assert _offered(revision) == [ANNA]
    name = names['Anna Alpha']
    if other_name:
        name = CreatorNameDetail.objects.create(
          name='A. Alpha', creator=name.creator, in_script=name.in_script)
    StoryCreditRevision.objects.create(
      changeset=revision.changeset, story_revision=revision, creator=name,
      credit_type_id=CREDIT_TYPES['script'])

    assert len(_credits(revision)) == 2
    assert _offered(revision) == []


@pytest.mark.django_db
def test_no_revert_when_two_issue_rows_could_claim_one_credit(migrated_issue,
                                                              names):
    """The rows of an issue are counted in the same way."""
    assert _offered(migrated_issue) == [ISSUE_ANNA]
    IssueCreditRevision.objects.create(
      changeset=migrated_issue.changeset, issue_revision=migrated_issue,
      creator=names['Anna Alpha'], credit_name='assistant',
      credit_type_id=CREDIT_TYPES['editing'])

    assert len(_credits(migrated_issue)) == 2
    assert _offered(migrated_issue) == []


@pytest.mark.django_db
def test_a_row_with_a_source_cannot_claim_the_credit(migrated, names):
    """Only rows without a source compete for an old text credit."""
    name = names['Anna Alpha']
    StoryCreditRevision.objects.create(
      changeset=migrated.changeset, story_revision=migrated, creator=name,
      credit_type_id=CREDIT_TYPES['script'],
      story_credit=StoryCredit.objects.create(
        story=migrated.story, creator=name, signed_as='', credited_as='',
        credit_type_id=CREDIT_TYPES['script'], sourced_by='', credit_name=''))

    assert len(_credits(migrated)) == 3
    assert _offered(migrated) == [ANNA, BOB]


@pytest.mark.django_db
def test_revert_finds_a_neighbour_that_migration_renamed(
        client, indexer, issue_change, any_edit_story_rev, names):
    """Migration turns Typeset into typeset, which still follows the credit."""
    revision = _migrated_with(any_edit_story_rev,
                              letters='Anna Alpha; Typeset')
    assert revision.letters == 'typeset'

    response = _save(client, indexer, revision,
                     revert=[('Anna Alpha', 'letters')])

    assert response.status_code == 302
    assert _refetch(revision).letters == 'Anna Alpha; typeset'


@pytest.mark.django_db
@pytest.mark.parametrize('old, kept', [
    ('Some Stranger (plot)?', 'Some Stranger (plot)'),
    ('Some Stranger (plot)?', 'Some Stranger (plot)?'),
    ('Some  Stranger (plot)', 'Some Stranger (plot)')])
def test_revert_finds_a_neighbour_however_migration_left_it(
        client, indexer, issue_change, any_edit_story_rev, names, old, kept):
    """The ? after a note and double spaces may or may not have been kept."""
    revision = _migrated_with(any_edit_story_rev,
                              script='Anna Alpha; ' + old)
    StoryRevision.objects.filter(id=revision.id).update(script=kept)

    response = _save(client, indexer, revision, revert=[ANNA])

    assert response.status_code == 302
    assert _refetch(revision).script == 'Anna Alpha; ' + kept


@pytest.mark.django_db
@pytest.mark.parametrize('kept', ['Some Stranger (plot)',
                                  'Some Stranger (plot)?'])
def test_a_credit_left_in_the_text_is_recognised_however_written(
        issue_change, any_edit_story_rev, names, kept):
    """A credit which migration only rewrote has not gone from the text."""
    revision = _migrated_with(any_edit_story_rev,
                              script='Bob Beta; Some Stranger (plot)?')
    StoryRevision.objects.filter(id=revision.id).update(script=kept)
    StoryCreditRevision.objects.create(
      changeset=revision.changeset, story_revision=revision,
      creator=_creator('Some Stranger'),
      credit_type_id=CREDIT_TYPES['script'])

    assert len(_credits(revision)) == 2
    assert _offered(_refetch(revision)) == [BOB]


@pytest.mark.django_db
def test_no_revert_while_the_credit_is_still_in_the_text(migrated):
    """A credit typed back by hand has nothing left to restore."""
    StoryRevision.objects.filter(id=migrated.id).update(
      script='Anna Alpha; Some Stranger')

    assert _offered(_refetch(migrated)) == [BOB]


@pytest.mark.django_db
def test_revert_goes_between_the_credits_around_it(
        client, indexer, issue_change, any_edit_story_rev, names):
    """A credit goes back after the earlier credits, before the later."""
    revision = _migrated_with(any_edit_story_rev,
                              script='First One; Anna Alpha; Last One')
    assert revision.script == 'First One; Last One'

    response = _save(client, indexer, revision, revert=[ANNA])

    assert response.status_code == 302
    assert _refetch(revision).script == 'First One; Anna Alpha; Last One'


@pytest.mark.django_db
def test_remove_wins_over_revert_on_a_sequence(client, indexer, migrated):
    """A row checked for both is only removed."""
    response = _save(client, indexer, migrated, revert=[ANNA], remove=[ANNA])

    assert response.status_code == 302
    migrated = _refetch(migrated)
    assert migrated.script == 'Some Stranger'
    assert _credits(migrated) == [BOB]


@pytest.mark.django_db
def test_remove_wins_over_revert_on_an_issue(client, indexer, migrated_issue):
    """A row of an issue checked for both is only removed as well."""
    response = _save(client, indexer, migrated_issue, revert=[ISSUE_ANNA],
                     remove=[ISSUE_ANNA])

    assert response.status_code == 302
    migrated_issue = _refetch(migrated_issue)
    assert migrated_issue.editing == 'Some Stranger'
    assert _credits(migrated_issue) == []


@pytest.mark.django_db
@pytest.mark.parametrize('credit', [
    'Anna Alpha?', 'Anna  Alpha', 'Anna Alpha? (plot)',
    'Someone [as Anna Alpha]', 'Anna Alpha [as A.A.] (signed)'])
def test_revert_traces_every_way_of_writing_a_name(
        client, indexer, issue_change, any_edit_story_rev, names, credit):
    """The name is found wherever migration reads it in the credit."""
    revision = _migrated_with(any_edit_story_rev, script=credit)
    assert revision.script == ''
    assert _offered(revision) == [ANNA]

    response = _save(client, indexer, revision, revert=[ANNA])

    assert response.status_code == 302
    assert _refetch(revision).script == credit


def _queries(action):
    """Return the number of database queries the action makes."""
    with CaptureQueriesContext(connection) as context:
        action()
    return len(context.captured_queries)


def _text_field(revision):
    """Return the credit field the tests of an edit fill in."""
    return 'script' if isinstance(revision, StoryRevision) else 'editing'


def _with_rows(revision, count, migrated):
    """
    Give the revision credit rows for count other creators, and no other
    rows: migrated from its approved text, or added by hand to an empty
    text which did not change.
    """
    revision = _refetch(revision)
    rows = revision.story_credit_revisions \
        if isinstance(revision, StoryRevision) \
        else revision.issue_credit_revisions
    rows.all().delete()
    field = _text_field(revision)
    first = CreatorNameDetail.objects.count()
    names = [_creator('Person %d %s' % (first, chr(ord('A') + number)))
             for number in range(count)]
    if migrated:
        return _migrated_with(revision,
                              **{field: '; '.join(n.name for n in names)})
    type(revision).objects.filter(
      id__in=[revision.id, revision.previous_revision_id]).update(
      **{field: ''})
    for name in names:
        rows.create(changeset=revision.changeset, creator=name,
                    credit_type_id=CREDIT_TYPES[field])
    return _refetch(revision)


def _page_queries(client, user, revision):
    """
    Return the queries of building the credit rows, of the edit page and of
    the check of the forms that runs on submit, for the stored revision.
    """
    request = RequestFactory().get('/')
    request.user = user
    page = reverse('edit_revision', kwargs={
      'id': revision.id, 'model_name': revision.source_name})
    return (
      _queries(lambda: _rows(_refetch(revision))),
      _queries(lambda: client.get(page)),
      _queries(lambda: validate_revision_for_transition(_refetch(revision),
                                                        request)))


@pytest.fixture(params=['sequence', 'issue'])
def any_edited(request, issue_change):
    """An edited sequence or an edited issue, in an open change."""
    if request.param == 'sequence':
        return request.getfixturevalue('any_edit_story_rev')
    return IssueRevision.clone(request.getfixturevalue('any_added_issue'),
                               issue_change)


@pytest.mark.django_db
def test_ten_migrated_rows_read_their_old_credits_once(client, indexer,
                                                       any_edited):
    """
    Ten migrated rows take no more queries than one, beyond what ten rows
    added by hand take: on building the rows, on the edit page and on the
    check of submit. The old text credits are read once per form.
    """
    counts = {}
    for migrated in (True, False):
        for count in (1, 10):
            revision = _with_rows(any_edited, count, migrated)
            assert len(_credits(revision)) == count
            assert len(_offered(revision)) == (count if migrated else 0)
            counts[migrated, count] = _page_queries(client, indexer,
                                                    revision)

    for measure in range(3):
        assert (counts[True, 10][measure] - counts[True, 1][measure]
                == counts[False, 10][measure] - counts[False, 1][measure])


def _table_queries(action):
    """Return the queries of the action on credit rows and creator names."""
    with CaptureQueriesContext(connection) as context:
        action()
    tables = ('credit_revision', 'gcd_creator_name_detail')
    return {table: sum(table in query['sql']
                       for query in context.captured_queries)
            for table in tables}


@pytest.mark.django_db
@pytest.mark.parametrize('case', ['no source', 'nothing gone'])
def test_rows_with_nothing_to_revert_read_no_rows_or_names(
        issue_change, any_added_story_rev, any_edit_story_rev, names, case):
    """
    A new sequence, and a text with no credit gone, read the rows only for
    the formset itself, and no creator name.
    """
    if case == 'no source':
        any_added_story_rev.script = SCRIPT
        any_added_story_rev.save()
        any_added_story_rev.migrate_credits()
        revision = _refetch(any_added_story_rev)
    else:
        revision = _with_rows(any_edit_story_rev, 3, migrated=False)
    assert len(_credits(revision)) == {'no source': 2, 'nothing gone': 3}[case]

    counts = _table_queries(lambda: _rows(_refetch(revision)))

    assert counts == {'credit_revision': 1, 'gcd_creator_name_detail': 0}


@pytest.mark.django_db
@pytest.mark.parametrize('credit', ['anna alpha', 'Anna \u00c1lpha'])
def test_a_name_in_other_case_or_accents_is_still_traced(
        client, indexer, issue_change, any_edit_story_rev, names, credit):
    """Names compare as migration compares them, in the database."""
    revision = _migrated_with(any_edit_story_rev, script=credit)
    assert _credits(revision) == [ANNA]
    assert _offered(revision) == [ANNA]

    response = _save(client, indexer, revision, revert=[ANNA])

    assert response.status_code == 302
    assert _refetch(revision).script == credit


def _ghost_name(name, credited):
    """
    Give the creator of name the ghost name of the credited creator, as
    the wiki page Credits tells for a creator who works as a ghost.
    """
    ghost, _ = NameType.objects.get_or_create(id=12,
                                              defaults={'type': 'ghost'})
    return CreatorNameDetail.objects.create(
      name=credited.name, creator=name.creator, type=ghost,
      in_script=name.in_script)


@pytest.fixture(params=['pseudonym of another creator', 'ghost name'])
def claimed_twice(request, issue_change, any_edit_story_rev, names):
    """
    A sequence whose only old script credit names the creators of two rows.

    Migration made the row of Anna Alpha. An editor added the row of Bob
    Beta by hand. The old credit names Bob Beta too: as the real name
    before a pseudonym that is a name of Anna Alpha alone, or because
    Bob Beta has the ghost name Anna Alpha.
    """
    script = 'Anna Alpha'
    if request.param == 'ghost name':
        _ghost_name(names['Bob Beta'], names['Anna Alpha'])
    else:
        script = 'Bob Beta [as Anna Alpha]'
    revision = _migrated_with(any_edit_story_rev, script=script)
    assert revision.script == ''
    assert _credits(revision) == [ANNA]
    StoryCreditRevision.objects.create(
      changeset=revision.changeset, story_revision=revision,
      creator=names['Bob Beta'], credit_type_id=CREDIT_TYPES['script'])
    return revision


@pytest.mark.django_db
@pytest.mark.parametrize('ticked', [[BOB], [ANNA, BOB]],
                         ids=['the row added by hand', 'both rows'])
def test_a_tick_on_rows_that_share_one_credit_changes_nothing(
        client, indexer, claimed_twice, ticked):
    """
    Two rows that one old credit names cannot be told apart.

    A save with the tick of the row added by hand, or of both rows, keeps
    the two rows and puts nothing back in the text field.
    """
    response = _save(client, indexer, claimed_twice, revert=ticked)

    assert response.status_code == 302
    revision = _refetch(claimed_twice)
    assert revision.script == ''
    assert _credits(revision) == [ANNA, BOB]


@pytest.mark.django_db
def test_no_revert_when_one_credit_names_the_creators_of_two_rows(
        claimed_twice):
    """Neither of two rows that one old credit names gets the box."""
    assert _credits(claimed_twice) == [ANNA, BOB]
    assert _offered(claimed_twice) == []


@pytest.mark.django_db
def test_a_row_that_cannot_be_reverted_still_claims_its_credit(
        claimed_twice):
    """
    A source mark on the migrated row takes its box away, and the row
    added by hand does not get the old credit in its place.
    """
    migrated_row = claimed_twice.story_credit_revisions.order_by('id').first()
    assert migrated_row.creator.name == 'Anna Alpha'
    StoryCreditRevision.objects.filter(id=migrated_row.id).update(
      is_sourced=True, sourced_by='the indicia')

    assert _credits(claimed_twice) == [ANNA, BOB]
    assert _offered(claimed_twice) == []


@pytest.mark.django_db
@pytest.mark.parametrize('script', ['Anna Alpha; Bob Beta',
                                    'Anna Alpha; Carl Gamma [as Bob Beta]'],
                         ids=['under his name', 'under his pseudonym'])
def test_a_ghost_with_an_old_credit_of_his_own_leaves_the_other_box(
        client, indexer, issue_change, any_edit_story_rev, names, script):
    """
    The old text credits Anna Alpha and Bob Beta, her ghost, one by one.

    Migration made the two rows. The ghost name of Bob Beta is in the
    credit of Anna Alpha, but his row has an old credit of its own. So
    the row of Anna Alpha keeps its box, which puts her credit back and
    removes her row alone.
    """
    _ghost_name(names['Bob Beta'], names['Anna Alpha'])
    revision = _migrated_with(any_edit_story_rev, script=script)
    assert revision.script == ''
    assert _credits(revision) == [ANNA, BOB]
    assert _offered(revision) == [ANNA]

    response = _save(client, indexer, revision, revert=[ANNA])

    assert response.status_code == 302
    revision = _refetch(revision)
    assert revision.script == 'Anna Alpha'
    assert _credits(revision) == [BOB]


@pytest.mark.django_db
def test_a_deleted_second_row_of_the_creator_still_counts(migrated, names):
    """A deleted row of the same creator and type makes it ambiguous."""
    StoryCreditRevision.objects.create(
      changeset=migrated.changeset, story_revision=migrated,
      creator=names['Anna Alpha'], credit_type_id=CREDIT_TYPES['script'],
      deleted=True)

    assert _credits(migrated) == [ANNA, BOB]
    assert _offered(migrated) == [BOB]


@pytest.mark.django_db
def test_a_tick_is_judged_on_the_text_the_form_sends(client, indexer,
                                                     migrated):
    """A credit typed back in the same save has nothing left to restore."""
    response = _save(client, indexer, migrated, revert=[ANNA],
                     script='Anna Alpha; Some Stranger')

    assert response.status_code == 302
    migrated = _refetch(migrated)
    assert migrated.script == 'Anna Alpha; Some Stranger'
    assert _credits(migrated) == [ANNA, BOB]


@pytest.mark.django_db
def test_new_rows_and_the_empty_form_have_no_box(migrated):
    """Only saved rows can be traced: not a new sequence, not a new row."""
    new_sequence = StoryRevisionFormSet(instance=StoryRevision())
    formset = _refetch(migrated).extra_forms(RequestFactory().get('/'))[
      'credits_formset']

    for form in [*new_sequence.forms, new_sequence.empty_form,
                 *formset.extra_forms, formset.empty_form]:
        assert 'revert_migration' not in form.fields
    assert [_key(form) for form in formset.initial_forms
            if 'revert_migration' in form.fields] == [ANNA, BOB]


def _edit_page_queries(client, revision):
    """
    Return the queries of the edit page of the revision, from its second
    load, so that what one load keeps for the next is not counted.
    """
    page = reverse('edit_revision', kwargs={
      'id': revision.id, 'model_name': revision.source_name})
    client.get(page)
    return _queries(lambda: client.get(page))


def _sign_rows(revision):
    """Give every credit row of the sequence a signature of its creator."""
    for row in revision.story_credit_revisions.all():
        row.is_signed = True
        row.signature = CreatorSignature.objects.create(
          name='Signature', creator=row.creator.creator, notes='',
          generic=True)
        row.save()


@pytest.mark.django_db
def test_the_edit_page_reads_its_credit_rows_at_once(client, indexer,
                                                     any_edited):
    """
    Ten credit rows added by hand take the same queries on the edit page as
    one: the creator names and the credit types are read for all rows at
    once.
    """
    counts = []
    for count in (1, 10):
        revision = _with_rows(any_edited, count, migrated=False)
        assert len(_credits(revision)) == count
        counts.append(_edit_page_queries(client, revision))

    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_the_edit_page_reads_the_signatures_at_once(
        client, indexer, issue_change, any_edit_story_rev):
    """Ten signed credit rows take the same queries on the edit page as one."""
    counts = []
    for count in (1, 10):
        revision = _with_rows(any_edit_story_rev, count, migrated=False)
        _sign_rows(revision)
        assert revision.story_credit_revisions.filter(
          signature__isnull=False).count() == count
        counts.append(_edit_page_queries(client, revision))

    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_a_form_sent_back_shows_the_creator_picked_in_it(client, indexer,
                                                         migrated):
    """A row whose creator the editor changed shows the new creator."""
    row = _rows(_refetch(migrated))[0]
    other = _creator('Carla Gamma')

    response = _save(client, indexer, migrated, page_count='not a number',
                     **{row.add_prefix('creator'): str(other.id)})

    assert response.status_code == 200
    assert ('<option value="%d" selected>Carla Gamma</option>' % other.id
            in response.content.decode())


def _edit_page(client, revision):
    """Return the text of the edit page of the revision."""
    return client.get(reverse('edit_revision', kwargs={
      'id': revision.id,
      'model_name': revision.source_name})).content.decode()


def _options(page, name):
    """Return the value and the label of each choice the page has in name."""
    listed = re.search('<select name="%s".*?</select>' % re.escape(name),
                       page, re.DOTALL)
    return re.findall('<option value="([^"]*)"[^>]*>([^<]*)</option>',
                      listed.group())


@pytest.mark.django_db
def test_a_creator_value_that_is_no_record_gets_the_error_on_its_row(
        client, indexer, migrated):
    """A row whose creator is the id of no record gets the field error."""
    row = _rows(_refetch(migrated))[0]
    gone = _creator('Gone Person')
    CreatorNameDetail.objects.filter(id=gone.id).delete()

    response = _save(client, indexer, migrated,
                     **{row.add_prefix('creator'): str(gone.id)})

    assert response.status_code == 200
    errors = [form.errors for form in response.context['credits_formset']]
    assert list(errors[0]) == ['creator']
    assert 'Select a valid choice' in errors[0]['creator'][0]
    assert not any(errors[1:])
    assert _credits(_refetch(migrated)) == [ANNA, BOB]


@pytest.mark.django_db
def test_the_box_of_a_row_has_the_empty_choice_and_its_own_creator(
        client, indexer, any_edited):
    """With two rows, each creator box has the empty choice, then its own."""
    revision = _with_rows(any_edited, 2, migrated=False)
    rows = _rows(revision)
    assert len(rows) == 2

    page = _edit_page(client, revision)

    for row in rows:
        creator = row.instance.creator
        assert _options(page, row.add_prefix('creator')) == [
          ('', '---------'), (str(creator.id), escape(str(creator)))]


@pytest.mark.django_db
def test_only_the_type_list_of_a_new_row_starts_with_the_empty_choice(
        client, indexer, migrated):
    """A saved row of a sequence must keep a type; a new row has none yet."""
    formset = _refetch(migrated).extra_forms(RequestFactory().get('/'))[
      'credits_formset']

    page = _edit_page(client, migrated)

    saved = _options(page, formset.initial_forms[0].add_prefix('credit_type'))
    new = _options(page, formset.extra_forms[0].add_prefix('credit_type'))
    assert saved
    assert '' not in [value for value, label in saved]
    assert new == [('', '---------')] + saved


def _type_lists(formset):
    """Return the credit types that each row of the formset offers."""
    return [[label for value, label in form.fields['credit_type'].choices
             if value != ''] for form in [*formset.forms, formset.empty_form]]


@pytest.mark.django_db
def test_a_sequence_and_an_issue_each_offer_their_own_credit_types():
    """The rows of an issue offer editing alone, those of a sequence all.

    The formsets are made one after the other, so that the list one of
    them reads cannot reach the rows of the next one.
    """
    every_type = [str(credit_type)
                  for credit_type in CreditType.objects.all()]

    first = _type_lists(StoryRevisionFormSet(instance=StoryRevision()))
    issue = _type_lists(IssueRevisionFormSet(instance=IssueRevision()))
    then = _type_lists(StoryRevisionFormSet(instance=StoryRevision()))

    assert len(every_type) > 1
    assert first and all(row == every_type for row in first + then)
    assert issue and all(row == ['editing'] for row in issue)


@pytest.mark.django_db
def test_no_revert_when_the_name_in_the_text_is_deleted(
        issue_change, any_edit_story_rev, names):
    """A deleted name does not trace its creator to the old text credit."""
    anna = names['Anna Alpha']
    other = CreatorNameDetail.objects.create(
      name='A. Alpha', creator=anna.creator, in_script=anna.in_script)
    revision = _migrated_with(any_edit_story_rev, script='A. Alpha')
    assert _offered(revision) == [('A. Alpha', 'script')]

    CreatorNameDetail.objects.filter(id=other.id).update(deleted=True)

    assert _credits(revision) == [('A. Alpha', 'script')]
    assert _offered(revision) == []


@pytest.mark.django_db
def test_no_revert_of_the_row_left_of_two_credits_of_the_creator(
        issue_change, any_edit_story_rev, names):
    """One row left cannot tell which of the two old credits is its own."""
    revision = _migrated_with(any_edit_story_rev,
                              script='Anna Alpha; Anna Alpha (plot)')
    assert _credits(revision) == [ANNA, ANNA]

    StoryCreditRevision.objects.filter(
      id=revision.story_credit_revisions.first().id).delete()

    assert _credits(revision) == [ANNA]
    assert _offered(revision) == []


@pytest.mark.django_db
def test_two_sent_rows_with_one_id_remove_the_row_once(client, indexer,
                                                       migrated):
    """Each sent row has its own copy of its record, also of one id twice."""
    rows = _rows(_refetch(migrated))

    response = _save(client, indexer, migrated, remove=[ANNA, BOB],
                     **{rows[1].add_prefix('id'): str(rows[0].instance.id)})

    assert response.status_code == 302
    assert _credits(_refetch(migrated)) == [BOB]


@pytest.mark.django_db
@pytest.mark.parametrize('ticked, changed, script', [
  (ANNA, BOB, 'Anna Alpha; Some Stranger'),
  (BOB, ANNA, 'Some Stranger; Bob Beta')],
  ids=['first row ticked', 'second row ticked'])
def test_the_box_is_judged_on_the_rows_before_the_save(
        client, indexer, migrated, ticked, changed, script):
    """
    A save ticks one row and gives the other row the creator of the first.

    The ticked row is reverted, and the changed row stays: two rows of one
    creator after the save do not take away the box of the ticked row.
    """
    rows = {_key(row): row for row in _rows(_refetch(migrated))}
    creator = str(rows[ticked].instance.creator_id)

    response = _save(client, indexer, migrated, revert=[ticked],
                     **{rows[changed].add_prefix('creator'): creator})

    assert response.status_code == 302
    migrated = _refetch(migrated)
    assert migrated.script == script
    assert _credits(migrated) == [ticked]


@pytest.mark.django_db
def test_the_row_of_a_credit_form_refuses_an_empty_creator(migrated):
    """The row of a form has the check of a record field with no record."""
    row = _rows(_refetch(migrated))[0].instance
    row.creator = None

    with pytest.raises(ValidationError) as refused:
        row.clean_fields()

    assert 'creator' in refused.value.message_dict


def _request_queries(send):
    """
    Return the response of send() and the queries of its request, without
    the queries that build the data of the request.
    """
    starts = []

    def note_start(**kwargs):
        """Keep the number of queries made before the request."""
        starts.append(len(connection.queries_log))

    request_started.connect(note_start)
    try:
        with CaptureQueriesContext(connection) as context:
            response = send()
    finally:
        request_started.disconnect(note_start)
    queries = context.captured_queries[starts[-1] - context.initial_queries:]
    return response, [query['sql'] for query in queries]


def _sent_form_queries(client, user, revision, **changes):
    """
    Return the response and the queries of the Save button of the edit
    page, from its second press, so that what one request keeps for the
    next is not counted.
    """
    _save(client, user, revision, **changes)
    return _request_queries(lambda: _save(client, user, revision, **changes))


def _row_writes(queries):
    """Return the queries that write a credit row."""
    return [sql for sql in queries
            if sql.startswith('UPDATE') and '_credit_revision' in sql]


@pytest.mark.django_db
def test_the_check_of_submit_reads_its_credit_rows_at_once(indexer,
                                                           any_edited):
    """
    Ten credit rows take the same queries as one on the check of the forms
    that runs on submit: the records the rows hold are read for all rows
    at once.
    """
    request = RequestFactory().get('/')
    request.user = indexer
    counts = []
    for count in (1, 10):
        revision = _with_rows(any_edited, count, migrated=True)
        assert len(_credits(revision)) == count
        assert validate_revision_for_transition(_refetch(revision),
                                                request) == []
        counts.append(_queries(lambda: validate_revision_for_transition(
          _refetch(revision), request)))

    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_a_form_with_an_error_reads_its_credit_rows_at_once(client, indexer,
                                                            any_edited):
    """
    Ten credit rows take the same queries as one when Save finds an error
    and the page shows the form again.
    """
    counts = []
    for count in (1, 10):
        revision = _with_rows(any_edited, count, migrated=True)
        assert len(_credits(revision)) == count
        response, queries = _sent_form_queries(client, indexer, revision,
                                               page_count='not a number')
        assert response.status_code == 200
        assert len(response.context['credits_formset'].initial_forms) == count
        counts.append(len(queries))

    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_a_save_reads_its_credit_rows_at_once(client, indexer, any_edited):
    """
    A Save of ten credit rows writes each row once. Its other queries are
    as many as for one row: the records the rows hold are read for all
    rows at once.
    """
    counts = []
    for count in (1, 10):
        revision = _with_rows(any_edited, count, migrated=True)
        assert len(_credits(revision)) == count
        response, queries = _sent_form_queries(client, indexer, revision)
        assert response.status_code == 302
        assert len(_row_writes(queries)) == count
        counts.append(len(queries) - count)

    assert counts[0] == counts[1]


@pytest.mark.django_db
def test_a_save_reads_the_signatures_at_once(client, indexer, issue_change,
                                             any_edit_story_rev):
    """
    A Save of ten signed credit rows writes each row once. Its other
    queries are as many as for one signed row.
    """
    counts = []
    for count in (1, 10):
        revision = _with_rows(any_edit_story_rev, count, migrated=False)
        _sign_rows(revision)
        response, queries = _sent_form_queries(client, indexer, revision)
        assert response.status_code == 302
        assert revision.story_credit_revisions.filter(
          signature__isnull=False).count() == count
        assert len(_row_writes(queries)) == count
        counts.append(len(queries) - count)

    assert counts[0] == counts[1]


@pytest.fixture
def bulk_indexer(indexer, any_language):
    """
    The indexer, with the collector that a confirmed account gets, who may
    hold more open changes.
    """
    Collector.objects.create_collector(
      indexer,
      grade_system=ConditionGradeScale.objects.create(name='Test scale'),
      default_language=any_language)
    indexer.indexer.max_reservations = 10
    indexer.indexer.save()
    return indexer


def _issue_with_credits(revision, count):
    """
    Give the issue of the revision count editing credits of other creators
    and no other credits, each with its credit row in the revision.
    """
    issue = revision.issue
    IssueCreditRevision.objects.filter(issue_credit__issue=issue).delete()
    IssueCredit.objects.filter(issue=issue).delete()
    first = CreatorNameDetail.objects.count()
    for number in range(count):
        name = _creator('Person %d %s' % (first, chr(ord('A') + number)))
        credit = IssueCredit.objects.create(
          issue=issue, creator=name, credit_type_id=CREDIT_TYPES['editing'])
        IssueCreditRevision.objects.create(
          issue_credit=credit, issue_revision=revision,
          changeset=revision.changeset, creator=name,
          credit_type_id=CREDIT_TYPES['editing'])


def _copying_page(name, revision):
    """
    Return the address of a page that copies the editing credits of the
    issue of the revision into new credit rows.
    """
    if name == 'add_variant_issue':
        return reverse(name, kwargs={'issue_id': revision.issue.id})
    if name == 'add_variant_to_issue_revision':
        return reverse(name, kwargs={'issue_revision_id': revision.id,
                                     'changeset_id': revision.changeset.id})
    return reverse(name) + '?' + urlencode({
      'target': 'issue', 'method': 'icontains', 'logic': 'False',
      'series': revision.issue.series.name})


@pytest.mark.django_db
@pytest.mark.parametrize('name', ['add_variant_issue',
                                  'add_variant_to_issue_revision',
                                  'edit_issues_in_bulk'])
def test_a_page_that_copies_credits_reads_them_at_once(
        client, bulk_indexer, any_added_issue, name):
    """
    The page that adds a variant of an issue, the page that adds a variant
    in an open change and the bulk change of issues copy the editing
    credits into new rows. Ten credits take the same queries as one: the
    creator names and the credit types are read for all rows at once.
    """
    revision = IssueRevision.clone(any_added_issue, Changeset.objects.create(
      change_type=CTYPES['issue'], indexer=bulk_indexer, state=states.OPEN))
    counts = []
    for count in (1, 10):
        _issue_with_credits(revision, count)
        assert revision.issue_credit_revisions.count() == count
        url = _copying_page(name, revision)
        page = client.get(url)
        assert page.status_code == 200
        # the copied credits, and one empty row
        assert len(page.context['credits_formset'].forms) == count + 1
        counts.append(_queries(lambda: client.get(url)))

    assert counts[0] == counts[1]
