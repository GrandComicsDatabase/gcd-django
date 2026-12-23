import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch
from copy import deepcopy
from decimal import Decimal

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.template.loader import render_to_string

from apps.gcd.models import StoryType, CreditType
from apps.oi import states
from apps.oi.models import CTYPES, IssueRevision, StoryRevision
from apps.oi.sequence_workbench import (
    migrate_all_credits, plain_change, save_sequences, sequence_snapshot,
    sequence_version, workbench_context,
)


@pytest.fixture(autouse=True)
def reference_types(db):
    for pk, name in [(19, 'comic story'), (6, 'cover'),
                     (7, 'cover reprint (on interior page)'), (8, 'credits')]:
        StoryType.objects.get_or_create(
            pk=pk, defaults={'name': name, 'sort_code': pk})
    CreditType.objects.get_or_create(
        pk=6, defaults={'name': 'editing', 'sort_code': 6})


@pytest.fixture
def workbench(any_edit_story_rev, any_indexer):
    story = any_edit_story_rev
    changeset = story.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    # The issue revision that any_edit_story_rev puts in the change: a
    # second clone of the issue would find no approved revision to follow.
    issue = changeset.issuerevisions.get(issue=story.issue)
    any_indexer.user_permissions.add(
        Permission.objects.get(codename='can_reserve'))
    return changeset, issue, story, any_indexer


def payload(changeset):
    return {'issues': deepcopy(sequence_snapshot(changeset)),
            'version': sequence_version(changeset)}


def json_post(path, data):
    return RequestFactory().post(path, json.dumps(data),
                                 content_type='application/json')


def post(changeset, user, data):
    request = json_post('/sequences/', data)
    request.user = user
    return save_sequences(request, changeset.pk)


def test_bulk_migration_only_active_legacy_credits(workbench):
    changeset, issue, story, user = workbench
    story.script = 'Legacy creator'
    story.save()
    deleted = StoryRevision.clone_revision(story, changeset, issue)
    deleted.deleted = True
    deleted.save()
    clean = StoryRevision.clone_revision(story, changeset, issue)
    for field in ('script', 'pencils', 'inks', 'colors', 'letters', 'editing'):
        setattr(clean, field, '')
    clean.save()
    request = RequestFactory().post('/migrate/')
    request.user = user
    with patch.object(StoryRevision, 'migrate_credits',
                      autospec=True) as migrate:
        response = migrate_all_credits(request, changeset.pk)
    assert response.status_code == 302
    assert response.url == '/changeset/%s/edit/' % changeset.pk
    assert [call.args[0].pk for call in migrate.call_args_list] == [story.pk]
    html = render_to_string('oi/edit/issue_changeset.html', {
        'changeset': changeset, 'user': user, 'CTYPES': CTYPES,
        **workbench_context(changeset),
    })
    assert html.count('>Migrate Credits</span>') == 1
    assert 'Migrate All Credits <span data-migration-count>' in html


def test_inline_migration_returns_rows_and_checks_version(workbench):
    changeset, issue, story, user = workbench
    story.script = 'Legacy creator'
    story.save()
    data = {'version': sequence_version(changeset), 'story': story.pk}

    def migrate(revision):
        revision.script = ''
        revision.save()

    request = json_post('/migrate/', data)
    request.user = user
    with patch.object(StoryRevision, 'migrate_credits', autospec=True,
                      side_effect=migrate) as converter:
        response = migrate_all_credits(request, changeset.pk)
    assert response.status_code == 200
    assert converter.call_count == 1
    result = json.loads(response.content)
    assert result['version'] == sequence_version(changeset)
    assert result['rows'][0]['id'] == story.pk
    assert 'data-row=' in result['rows'][0]['html']
    data['version'] = 'stale'
    request = json_post('/migrate/', data)
    request.user = user
    assert migrate_all_credits(request, changeset.pk).status_code == 409


def test_inline_migration_accepts_story_id_as_text(workbench):
    changeset, issue, story, user = workbench

    def migrate(story_id):
        data = {'version': sequence_version(changeset), 'story': story_id}
        request = json_post('/migrate/', data)
        request.user = user
        return migrate_all_credits(request, changeset.pk)

    response = migrate(str(story.pk))
    assert response.status_code == 200
    rows = json.loads(response.content)['rows']
    assert [row['id'] for row in rows] == [story.pk]
    assert migrate('first').status_code == 400


def test_migration_links_text_feature_like_production(workbench):
    from apps.gcd.models import Feature, FeatureNameDetail, FeatureType
    changeset, issue, story, user = workbench
    feature_type, _ = FeatureType.objects.get_or_create(
        pk=1, defaults={'name': 'feature'})
    feature = Feature.objects.create(name='Avengers', sort_name='Avengers',
                                     language=issue.series.language,
                                     feature_type=feature_type)
    name = FeatureNameDetail.objects.create(feature=feature, name='Avengers',
                                            sort_name='Avengers',
                                            is_official_name=True)
    story.feature = 'Avengers; Unknown Strip'
    story.save()
    request = RequestFactory().post('/migrate/')
    request.user = user
    assert migrate_all_credits(request, changeset.pk).status_code == 302
    story.refresh_from_db()
    assert list(story.feature_name.all()) == [name]
    assert story.feature == 'Unknown Strip'


def test_bulk_migration_access_and_post_only(workbench, django_user_model):
    changeset, issue, story, user = workbench
    request = RequestFactory().get('/migrate/')
    request.user = user
    assert migrate_all_credits(request, changeset.pk).status_code == 405
    request = RequestFactory().post('/migrate/')
    other = django_user_model.objects.create_user('other-migration')
    other.user_permissions.add(Permission.objects.get(codename='can_reserve'))
    request.user = other
    assert migrate_all_credits(request, changeset.pk).status_code == 403
    request.user = user
    changeset.state = states.PENDING
    changeset.save()
    assert migrate_all_credits(request, changeset.pk).status_code == 403


def test_bulk_migration_rolls_back_on_failure(workbench):
    changeset, issue, story, user = workbench
    story.script = 'Legacy creator'
    story.save()
    request = RequestFactory().post('/migrate/')
    request.user = user

    def fail(revision):
        revision.script = ''
        revision.save()
        raise ValueError('Migration failed')

    with patch.object(StoryRevision, 'migrate_credits', autospec=True,
                      side_effect=fail):
        with pytest.raises(ValueError, match='Migration failed'):
            migrate_all_credits(request, changeset.pk)
    story.refresh_from_db()
    assert story.script == 'Legacy creator'


def test_edit_and_stale_draft_conflict(workbench):
    changeset, issue, story, user = workbench
    data = payload(changeset)
    data['issues'][0]['rows'][0].update(title='Updated', pages='3.33')
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.title == 'Updated'
    assert story.page_count == Decimal('3.33')
    data['issues'][0]['rows'][0]['title'] = 'Stale overwrite'
    assert post(changeset, user, data).status_code == 409
    story.refresh_from_db()
    assert story.title == 'Updated'


@pytest.mark.parametrize('pages', ['-1', '0', 'NaN', 'Infinity', '0.0001',
                                   '10000000', ''])
def test_invalid_pages_roll_back(workbench, pages):
    changeset, issue, story, user = workbench
    story.page_count_uncertain = False
    story.save()
    data = payload(changeset)
    data['issues'][0]['rows'][0].update(title='Must not save', pages=pages)
    assert post(changeset, user, data).status_code == 400
    story.refresh_from_db()
    assert story.title != 'Must not save'


def test_foreign_rows_rejected(workbench):
    changeset, issue, story, user = workbench
    data = payload(changeset)
    data['issues'][0]['rows'][0]['id'] += 99999
    assert post(changeset, user, data).status_code == 400


def test_owner_and_state_enforced(workbench, django_user_model):
    changeset, issue, story, user = workbench
    other = django_user_model.objects.create_user('other')
    other.user_permissions.add(Permission.objects.get(codename='can_reserve'))
    assert post(changeset, other, payload(changeset)).status_code == 403
    changeset.state = states.PENDING
    changeset.save()
    assert post(changeset, user, payload(changeset)).status_code == 403


@pytest.mark.parametrize('replacement_type', [19, 7])
def test_retyped_cover_reordered_without_cover_starts_at_zero(
        workbench, replacement_type):
    changeset, issue, story, user = workbench
    cover = StoryRevision.clone_revision(story, changeset, issue)
    cover.type_id = 6
    cover.sequence_number = 0
    cover.save()
    data = payload(changeset)
    rows = data['issues'][0]['rows']
    moved = next(row for row in rows if row['id'] == cover.pk)
    moved['type'] = replacement_type
    rows.remove(moved)
    rows.append(moved)
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    cover.refresh_from_db()
    assert story.sequence_number == 0
    assert cover.sequence_number == 1
    assert cover.type_id == replacement_type


def test_cover_zero_reprints_and_reorder(workbench):
    """The list is saved in the order sent, numbered from 0, types kept.

    The page sends a cover reprint, then the cover, then a story. The
    user's request for the number field of each row: "Devono valere i
    decimali e i negativi come nella pagina classica: 1.5 va tra 1 e 2,
    -1 va prima di 0"; the classic Reorder page numbers the sequences
    from 0 in the order given and keeps their types. So the cover reprint
    stays 0 and keeps its type, the cover becomes 1 and stays a cover,
    and the story 2.
    """
    changeset, issue, story, user = workbench
    cover = StoryRevision.clone_revision(story, changeset, issue)
    cover.type_id = 6
    cover.page_count = 2
    cover.save()
    second = StoryRevision.clone_revision(cover, changeset, issue)
    second.type_id = 7
    second.save()
    data = payload(changeset)
    data['issues'][0]['rows'].reverse()
    assert post(changeset, user, data).status_code == 200
    cover.refresh_from_db()
    second.refresh_from_db()
    story.refresh_from_db()
    assert second.sequence_number == 0
    assert second.type_id == 7
    assert cover.sequence_number == 1
    assert cover.type_id == 6
    assert story.sequence_number == 2


@pytest.mark.parametrize('type_id', [8, 22, 24, 25])
def test_no_feature_type_clears_legacy_feature(workbench, type_id):
    changeset, issue, story, user = workbench
    StoryType.objects.get_or_create(
        pk=type_id, defaults={'name': 'No feature type', 'sort_code': type_id})
    story.genre = ''
    story.save()
    data = payload(changeset)
    data['issues'][0]['rows'][0]['type'] = type_id
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.feature == ''


def test_issue_page_count_uses_revision_including_unknown(workbench):
    changeset, issue, story, user = workbench
    issue.page_count = None
    issue.save()
    assert sequence_snapshot(changeset)[0]['declared'] is None
    issue.page_count = 120
    issue.save()
    assert Decimal(sequence_snapshot(changeset)[0]['declared']) == 120


def test_snapshot_and_version_carry_page_count_uncertain(workbench):
    """
    The page gets the uncertain flags of the page counts, with which a
    total may differ from the issue as on Submit, and a new flag of the
    issue makes a draft of the page stale.
    """
    changeset, issue, story, user = workbench
    story.page_count_uncertain = True
    story.save()
    issue.page_count_uncertain = False
    issue.save()
    version = sequence_version(changeset)
    entry = next(entry for entry in sequence_snapshot(changeset)
                 if entry['id'] == issue.pk)
    row = next(row for row in entry['rows'] if row['id'] == story.pk)
    assert entry['uncertain'] is False
    assert row['uncertain'] is True
    issue.page_count_uncertain = True
    issue.save()
    assert sequence_version(changeset) != version


def test_duplicate_preserves_all_scalar_fields(workbench):
    changeset, issue, story, user = workbench
    response = add_request(changeset, issue, user, duplicate=story.pk)
    assert response.status_code == 200, response.content
    row_id = json.loads(response.content)['row_id']
    duplicate = StoryRevision.objects.get(pk=row_id)
    assert duplicate.pk != story.pk
    assert duplicate.story_id is None
    for field in StoryRevision._get_single_value_fields():
        if field not in ('sequence_number',):
            assert getattr(duplicate, field) == getattr(story, field), field
    assert duplicate.keywords == story.keywords


def test_duplicate_preserves_linked_creator_details(workbench):
    from apps.gcd.models import Creator, CreatorNameDetail
    from apps.stddata.models import Script
    from apps.oi.models import StoryCreditRevision
    changeset, issue, story, user = workbench
    creator = Creator.objects.create(gcd_official_name='Test Creator')
    script = Script.objects.create(code='Tst', number=999, name='Test Script')
    name = CreatorNameDetail.objects.create(name='Test Creator',
                                            creator=creator,
                                            is_official_name=True,
                                            in_script=script)
    credit = StoryCreditRevision.objects.create(
        changeset=changeset, story_revision=story, creator=name,
        credit_type_id=6,
        is_credited=True, credited_as='Pen name', uncertain=True,
        is_sourced=True, sourced_by='Publisher archive', credit_name='Editor')
    response = add_request(changeset, issue, user, duplicate=story.pk)
    assert response.status_code == 200, response.content
    row_id = json.loads(response.content)['row_id']
    duplicate = StoryRevision.objects.get(pk=row_id)
    copied = duplicate.story_credit_revisions.get()
    assert copied.pk != credit.pk
    for field in ('creator_id', 'credit_type_id', 'is_credited', 'credited_as',
                  'uncertain', 'is_sourced', 'sourced_by', 'credit_name'):
        assert getattr(copied, field) == getattr(credit, field)


def test_multiple_feature_names_saved_as_objects(workbench):
    from apps.gcd.models import Feature, FeatureNameDetail, FeatureType
    changeset, issue, story, user = workbench
    feature_type, _ = FeatureType.objects.get_or_create(
        pk=1, defaults={'name': 'feature'})
    names = []
    for label in ('Avengers', 'Zagor'):
        feature = Feature.objects.create(name=label, sort_name=label,
                                         language=issue.series.language,
                                         feature_type=feature_type)
        names.append(FeatureNameDetail.objects.create(
            feature=feature, name=label, sort_name=label,
            is_official_name=True))
    data = payload(changeset)
    data['issues'][0]['rows'][0].update(
        selected_features=[{'id': name.pk, 'text': str(name)}
                           for name in names],
        feature_text='')
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.feature == ''
    assert set(story.feature_name.values_list('pk', flat=True)) == \
        {name.pk for name in names}
    data = payload(changeset)
    data['issues'][0]['rows'][0].update(selected_features=[],
                                        feature_text='New feature')
    assert post(changeset, user, data).status_code == 200
    story.refresh_from_db()
    assert story.feature == 'New feature'
    assert not story.feature_name.exists()


def test_copy_and_reprint_actions_use_existing_views(workbench):
    from django.urls import reverse
    changeset, issue, story, user = workbench
    html = render_to_string('oi/edit/issue_changeset.html', {
        **workbench_context(changeset), 'changeset': changeset,
        'user': user, 'CTYPES': CTYPES})
    assert reverse('add_story', kwargs={
        'issue_revision_id': issue.pk,
        'changeset_id': changeset.pk}) in html
    assert 'name="copy"' in html
    assert '>Add Reprint</a>' in html


def test_template_renders_actions_and_empty_table(workbench):
    changeset, issue, story, user = workbench
    context = dict(changeset=changeset, user=user, CTYPES=CTYPES,
                   **workbench_context(changeset))
    html = render_to_string('oi/edit/issue_changeset.html', context)
    assert 'Reorder Issue Sequences' not in html
    assert 'Duplicate Sequence' in html
    # the import zone is one line of text (prompt point 13)
    assert ('Import sequences: drop file here or click to browse'
            in ' '.join(re.sub(r'<[^>]+>', ' ', html).split()))
    assert 'data-row=' in html
    full_page = render_to_string('oi/edit/changeset.html', {
        **context, 'states': states,
        'workflow_action_labels': {'submit': 'Submit Changes For Approval'},
    })
    assert full_page.count('<h1') == 1
    assert 'data-save-sequences' in full_page
    assert 'data-save-status' in full_page
    story.delete()
    html = render_to_string('oi/edit/issue_changeset.html', context)
    assert 'No sequences yet.' in html


def test_linked_feature_preserved_then_cleared_inline(workbench):
    from apps.gcd.models import Feature, FeatureNameDetail, FeatureType
    changeset, issue, story, user = workbench
    feature_type, _ = FeatureType.objects.get_or_create(
        pk=1, defaults={'name': 'feature'})
    feature = Feature.objects.create(name='Avengers', sort_name='Avengers',
                                     language=issue.series.language,
                                     feature_type=feature_type, genre='',
                                     notes='')
    name = FeatureNameDetail.objects.create(feature=feature, name='Avengers',
                                            sort_name='Avengers',
                                            is_official_name=True)
    story.feature = ''
    story.save()
    story.feature_name.add(name)
    data = payload(changeset)
    assert 'Avengers' in data['issues'][0]['rows'][0]['feature']
    data['issues'][0]['rows'][0]['title'] = 'Title only'
    assert post(changeset, user, data).status_code == 200
    assert story.feature_name.filter(pk=name.pk).exists()
    data = payload(changeset)
    data['issues'][0]['rows'][0]['feature'] = ''
    data['issues'][0]['rows'][0]['selected_features'] = []
    assert post(changeset, user, data).status_code == 200
    assert not story.feature_name.exists()


def test_late_validation_failure_rolls_back_all_rows(workbench):
    changeset, issue, story, user = workbench
    second = StoryRevision.clone_revision(story, changeset, issue)
    data = payload(changeset)
    data['issues'][0]['rows'][0]['title'] = 'Must roll back'
    data['issues'][0]['rows'][1]['pages'] = '-2'
    assert post(changeset, user, data).status_code == 400
    story.refresh_from_db()
    second.refresh_from_db()
    assert story.title != 'Must roll back'
    assert second.page_count > 0


def add_request(changeset, issue, user, **overrides):
    from apps.oi.sequence_workbench import add_sequence
    data = {'issue': issue.pk, 'version': sequence_version(changeset)}
    data.update(overrides)
    request = json_post('/sequences/add/', data)
    request.user = user
    return add_sequence(request, changeset.pk)


def test_add_inline_returns_editable_row_and_correct_issue(workbench):
    changeset, issue, story, user = workbench
    response = add_request(changeset, issue, user)
    assert response.status_code == 200, response.content
    result = json.loads(response.content)
    added = changeset.storyrevisions.get(pk=result['row_id'])
    assert added.issue_id == issue.issue_id
    assert added.page_count is None
    assert added.type_id == 19
    assert added.title == added.feature == ''
    assert 'data-field="title"' in result['row_html']
    from django.urls import reverse
    assert reverse('edit_revision', kwargs={
        'model_name': 'story', 'id': added.pk}) in result['row_html']
    assert 'Location' not in response


def test_first_inline_sequence_defaults_to_cover_without_page_total(workbench):
    changeset, issue, story, user = workbench
    story.delete()
    issue.page_count = None
    issue.save()
    issue.issue.page_count = None
    issue.issue.save()
    response = add_request(changeset, issue, user)
    assert response.status_code == 200, response.content
    result = json.loads(response.content)
    assert result['issues'][0]['declared'] is None
    added = changeset.storyrevisions.get(pk=result['row_id'])
    assert added.type_id == 6
    assert added.sequence_number == 0
    assert added.page_count is None


def test_new_sequence_without_pages_does_not_block_other_rows(workbench):
    changeset, issue, story, user = workbench
    assert add_request(changeset, issue, user).status_code == 200
    data = payload(changeset)
    data['issues'][0]['rows'][0]['title'] = 'Saved anyway'
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.title == 'Saved anyway'


def test_inline_add_rejects_missing_issue_and_stale_version(workbench):
    changeset, issue, story, user = workbench
    response = add_request(changeset, issue, user, version='stale')
    assert response.status_code == 409
    issue.issue = None
    issue.save()
    assert add_request(changeset, issue, user).status_code == 400
    assert changeset.storyrevisions.count() == 1


def test_inline_add_rejects_other_owner_and_closed_changeset(
        workbench, django_user_model):
    changeset, issue, story, user = workbench
    other = django_user_model.objects.create_user('other-inline')
    other.user_permissions.add(Permission.objects.get(codename='can_reserve'))
    assert add_request(changeset, issue, other).status_code == 403
    changeset.state = states.PENDING
    changeset.save()
    assert add_request(changeset, issue, user).status_code == 403


def test_type_change_preserves_genre_as_text(workbench):
    changeset, issue, story, user = workbench
    original_genre = story.genre
    data = payload(changeset)
    data['issues'][0]['rows'][0]['type'] = 7
    assert post(changeset, user, data).status_code == 200
    story.refresh_from_db()
    assert story.genre == original_genre


def test_type_change_rejects_incompatible_hidden_genre_atomically(workbench):
    changeset, issue, story, user = workbench
    data = payload(changeset)
    data['issues'][0]['rows'][0]['type'] = 8
    response = post(changeset, user, data)
    assert response.status_code == 400
    assert b'cannot have a genre' in response.content
    story.refresh_from_db()
    assert story.type_id == 19
    assert story.feature == 'Test Feature'


def test_credit_colors_preserve_legacy_complete_and_incomplete_states(
        workbench):
    from apps.oi.templatetags.compare import show_credit_status
    changeset, issue, story, user = workbench
    assert 'text-green-500' in show_credit_status(story)
    story.script = ''
    story.no_script = False
    assert 'text-red-500' in show_credit_status(story)
    story.no_script = True
    assert 'text-green-500' in show_credit_status(story)


def test_hidden_type_rule_matches_full_editor(workbench):
    from apps.oi.views import validate_revision_for_transition
    changeset, issue, story, user = workbench
    story.type_id = 8
    story.feature = ''
    story.save()
    request = RequestFactory().post('/edit/')
    request.user = user
    messages = validate_revision_for_transition(story, request)
    assert 'The sequence type cannot have a genre.' in messages


def test_page_field_shows_the_count_with_a_point(workbench):
    """
    The page field is a text field, as in the full sequence form, so the
    browser shows the count with a point, as in the summary, whatever its
    language; its pattern takes the counts that the server saves.
    """
    changeset, issue, story, user = workbench
    story.page_count = Decimal('2.5')
    story.save()
    html = render_to_string('oi/bits/sequence_row.html', {
        'story': story, 'issue_revision': issue, 'changeset': changeset,
        'sequence_types': StoryType.objects.all(), 'CTYPES': CTYPES,
    })
    field = re.search(r'<input data-field="pages"[^>]*>', html).group()
    assert 'type="text"' in field
    assert 'value="2.5"' in field
    pattern = re.search(r'pattern="([^"]*)"', field).group(1)
    for pages in ['', '2', '0.5', '2.001', '9999999.999']:
        assert re.fullmatch(pattern, pages)
    for pages in ['2,5', '1.2345', '-1', '.', '12345678']:
        assert not re.fullmatch(pattern, pages)


def test_insert_accepts_unknown_page_count_inline(workbench):
    changeset, issue, story, user = workbench
    StoryType.objects.get_or_create(
        pk=11, defaults={'name': 'insert or dust jacket', 'sort_code': 11})
    story.page_count_uncertain = False
    story.save()
    data = payload(changeset)
    data['issues'][0]['rows'][0].update(type=11, pages='')
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.page_count is None


def test_inline_type_change_rejects_existing_story_arc(workbench):
    from apps.gcd.models import StoryArc
    changeset, issue, story, user = workbench
    arc = StoryArc.objects.create(name='Arc', sort_name='Arc',
                                  language=issue.series.language)
    story.story_arc.add(arc)
    data = payload(changeset)
    data['issues'][0]['rows'][0]['type'] = 7
    response = post(changeset, user, data)
    assert response.status_code == 400
    assert b'cannot have a story arc' in response.content
    story.refresh_from_db()
    assert story.type_id == 19
    assert story.story_arc.filter(pk=arc.pk).exists()


def add_rows(story, changeset, issue, count):
    """Add rows after the existing ones, numbered as the workbench does."""
    story.sequence_number = 0
    story.save()
    start = changeset.storyrevisions.count()
    rows = []
    for number in range(start, start + count):
        row = StoryRevision.clone_revision(story, changeset, issue)
        row.sequence_number = number
        row.save()
        rows.append(row)
    return rows


def save_queries(changeset, user, title):
    """Queries of a save that changes only the title of the first row."""
    data = payload(changeset)
    data['issues'][0]['rows'][0]['title'] = title
    with CaptureQueriesContext(connection) as queries:
        response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    return len(queries)


def test_save_writes_only_changed_rows(workbench):
    changeset, issue, story, user = workbench
    other, = add_rows(story, changeset, issue, 1)
    other.refresh_from_db()
    untouched = other.modified
    data = payload(changeset)
    data['issues'][0]['rows'][0]['title'] = 'Only this one'
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    other.refresh_from_db()
    assert story.title == 'Only this one'
    assert other.modified == untouched
    assert json.loads(response.content)['version'] == \
        sequence_version(changeset)


def test_save_cost_does_not_grow_with_unchanged_rows(workbench):
    changeset, issue, story, user = workbench
    add_rows(story, changeset, issue, 1)
    # Loads the user's permissions once.
    save_queries(changeset, user, 'Warm up')
    few = save_queries(changeset, user, 'Two rows')
    add_rows(story, changeset, issue, 5)
    assert save_queries(changeset, user, 'Seven rows') == few


def move_last_to_first(changeset, user):
    """Save the rows with the last one moved to the top, as the Up button
    or the number field does; returns the queries and the response.

    Every row gets a new number, so every row of the issue is written.
    """
    data = payload(changeset)
    rows = data['issues'][0]['rows']
    rows.insert(0, rows.pop())
    with CaptureQueriesContext(connection) as queries:
        response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    return len(queries), [row['id'] for row in rows]


def test_reorder_save_cost_does_not_grow_with_the_rows(workbench):
    """A Save after a move costs the same queries with 2 or 7 rows.

    Speed target: the queries of a request few and constant in the
    sequences, never one per renumbered row.
    """
    changeset, issue, story, user = workbench
    add_rows(story, changeset, issue, 1)
    # Loads the user's permissions once.
    save_queries(changeset, user, 'Warm up')
    few, _ = move_last_to_first(changeset, user)
    add_rows(story, changeset, issue, 5)
    many, _ = move_last_to_first(changeset, user)
    assert many == few


def test_reorder_save_writes_numbers_and_a_new_version(workbench):
    """After a move every row has its new number and a new modified time,
    so a window that still holds the old order gets the reload message.
    """
    changeset, issue, story, user = workbench
    add_rows(story, changeset, issue, 3)
    before = {row.pk: row.modified
              for row in changeset.storyrevisions.all()}
    stale = payload(changeset)
    _, order = move_last_to_first(changeset, user)
    saved = changeset.storyrevisions.order_by('sequence_number', 'id')
    assert [row.pk for row in saved] == order
    assert [row.sequence_number for row in saved] == [0, 1, 2, 3]
    assert all(row.modified > before[row.pk] for row in saved)
    assert sequence_version(changeset) != stale['version']
    stale['issues'][0]['rows'][0]['title'] = 'From the old window'
    assert post(changeset, user, stale).status_code == 409


def test_changed_unofficial_title_mark_is_not_a_plain_change(workbench):
    """A row whose unofficial title mark changes is not a plain change:
    the one-query write saves only number, title and modified. Values
    without the mark keep the stored one.
    """
    changeset, issue, story, user = workbench
    values = {'sequence_number': story.sequence_number + 1,
              'title': 'Moved Story', 'type': story.type_id,
              'pages': story.page_count, 'features': None}
    assert plain_change(story, values)
    values['title_inferred'] = story.title_inferred
    assert plain_change(story, values)
    values['title_inferred'] = not story.title_inferred
    assert not plain_change(story, values)


def test_retry_after_lost_response_succeeds_without_writing(workbench):
    changeset, issue, story, user = workbench
    data = payload(changeset)
    data['issues'][0]['rows'][0]['title'] = 'Saved once'
    assert post(changeset, user, data).status_code == 200
    story.refresh_from_db()
    saved = story.modified
    # The same data again, with the version the response would have replaced.
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.modified == saved
    assert json.loads(response.content)['version'] == \
        sequence_version(changeset)


def test_save_elsewhere_makes_the_version_stale(workbench):
    changeset, issue, story, user = workbench
    data = payload(changeset)
    story.save()  # as the full sequence editor does
    data['issues'][0]['rows'][0]['title'] = 'Inline edit'
    assert post(changeset, user, data).status_code == 409
    story.refresh_from_db()
    assert story.title != 'Inline edit'


def test_unedited_legacy_row_does_not_block_other_rows(workbench):
    changeset, issue, story, user = workbench
    legacy, = add_rows(story, changeset, issue, 1)
    legacy.type_id = 8  # credits: a type that cannot have a genre
    legacy.feature = ''
    legacy.save()
    assert legacy.genre
    data = payload(changeset)
    data['issues'][0]['rows'][0]['title'] = 'Still saved'
    response = post(changeset, user, data)
    assert response.status_code == 200, response.content
    story.refresh_from_db()
    assert story.title == 'Still saved'


SEQUENCE_WORKBENCH_JS = Path(settings.STATICFILES_DIRS[0], 'js',
                             'sequence_workbench.js')
NODE = shutil.which('node')
# loads the script, with no page for its main block, and prints the Range
# column that pageRanges gives for the arguments read from stdin
RUN_RANGES = (
    "const fs = require('fs');"
    "globalThis.document = {getElementById: () => null};"
    "require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));"
    "const args = JSON.parse(fs.readFileSync(0, 'utf8'));"
    "console.log(JSON.stringify(pageRanges(...args)));")


def page_ranges(pages, wrap, last):
    """Run pageRanges of sequence_workbench.js in Node; return its result.

    pages: the page counts of the sequences of an issue in their order
    (None where unknown); wrap: the first is a wraparound or gatefold
    cover; last: the last page of the issue, shown in that cover's range.
    """
    result = subprocess.run(
        [NODE, '-e', RUN_RANGES, str(SEQUENCE_WORKBENCH_JS)],
        input=json.dumps([pages, wrap, last]), capture_output=True,
        text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_range_counts_fractional_sequences_on_shared_pages():
    """The ranges follow the total of the page counts (wiki Page_Count).

    Dylan Dog #97: three sequences of 0.33, 0.34 and 0.33 pages share
    page 2, so the last sequence ends on page 100, the page count of the
    issue; one page shows as "2", a span as "5-98" with an en dash.
    """
    pages = [1, 0.33, 0.34, 0.33, 1, 1, 94, 1, 1]
    assert sum(Decimal(str(count)) for count in pages) == 100

    assert page_ranges(pages, False, 100) == [
        '1', '2', '2', '2', '3', '4', '5\u201398', '99', '100']


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('cover, last, shown', [
    (2, 24, '[1, 24] \u00b7 wraparound'),
    (2, 'last', '[1, last] \u00b7 wraparound'),
    (3, 24, '[1, 24] \u00b7 gatefold'),
])
def test_range_after_a_wraparound_cover(cover, last, shown):
    """A wraparound or gatefold cover keeps its range and takes page 1.

    The sequences after it start on page 2 and follow the total of their
    page counts.
    """
    assert page_ranges([cover, 1, 0.5, 0.5, 20], True, last) == [
        shown, '2', '3', '3', '4\u201323']


# runs the top-level function of sequence_workbench.js named in argv on the
# JSON array of arguments read from stdin, and prints its result as JSON
RUN_FUNCTION = (
    "const fs = require('fs');"
    "globalThis.document = {getElementById: () => null};"
    "require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));"
    "const args = JSON.parse(fs.readFileSync(0, 'utf8'));"
    "console.log(JSON.stringify(globalThis[process.argv[2]](...args)));")


def run_function(name, *args):
    """Run the top-level function name of sequence_workbench.js in Node.

    args go to it as JSON (None as null); returns its result read back
    from JSON. Used by the guard tests of the Range column below.
    """
    result = subprocess.run(
        [NODE, '-e', RUN_FUNCTION, str(SEQUENCE_WORKBENCH_JS), name],
        input=json.dumps(list(args)), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_range_of_unknown_page_counts():
    """The first unknown page count shows '? pages', the rows after it none.

    The sequences after a missing count cannot be placed on a page, so
    their Range cell shows a dash, as calculate() did before the Range
    logic moved into pageRanges.
    """
    assert run_function('pageRanges', [1, None, 2, 1], False, 4) == [
        '1', '? pages', '\u2014', '\u2014']


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_range_rounds_page_counts_to_thousandths():
    """Page counts are rounded to thousandths, as the page totals are.

    1.001 pages is 1001 thousandths: the sequence ends on page 2 and the
    next one of 0.999 pages starts and ends there.
    """
    assert run_function('pageRanges', [1.001, 0.999], False, 2) == [
        '1\u20132', '2']


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_range_of_a_count_under_a_thousandth():
    """A count that rounds to 0 thousandths still shows the page it is on.

    The range never ends before it starts: 0.0004 pages after one page
    shows "2", and so does the page that follows it.
    """
    assert run_function('pageRanges', [1, 0.0004, 1], False, 2) == [
        '1', '2', '2']


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('pages, count', [
    ('', None), ('0', None), ('-1', None), ('abc', None), (None, None),
    ('0.33', 0.33), (2, 2),
])
def test_page_count_of_a_row(pages, count):
    """A page count that is missing or not a positive number is unknown.

    pageCount gives null for it, so the Range column and the totals show
    it as unknown; a positive number is kept as it is.
    """
    assert run_function('pageCount', {'pages': pages}) == count


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('rows, cover, declared, shown', [
    ([{'pages': 1}, {'pages': 1, 'deleted': True}, {'pages': 1}], None, 3,
     ['1', '2']),
    ([{'pages': 2}, {'pages': 1}], 0, None,
     ['[1, last] \u00b7 wraparound', '2']),
    ([{'pages': 2}, {'pages': 1}], 0, 23.5,
     ['[1, 24] \u00b7 wraparound', '2']),
    ([{'pages': 1}, {'pages': 1}], 0, 2, ['1', '2']),
    ([{'pages': 2}, {'pages': 1}], None, 3, ['1\u20132', '3']),
])
def test_sequence_ranges_of_an_issue(rows, cover, declared, shown):
    """The Range column of an issue as calculate() shows it.

    Rows marked to delete take no page and get no range; a cover of two
    pages shows the wraparound range up to the issue page count, rounded
    up, or "last" when it is not declared; a cover of one page and a
    first sequence of two pages that is not a cover are ranged like the
    other rows. cover is the index of the cover row in rows, or None.
    """
    cover_row = None if cover is None else rows[cover]
    assert run_function('sequenceRanges', rows, cover_row, declared) == shown


DUPLICATE = '>Duplicate Sequence</button>'


def issue_counts(queries, changeset):
    """The queries that count the issue revisions of the change."""
    pattern = re.compile(
        r'SELECT COUNT\(\*\).* FROM `%s` WHERE `%s`.`changeset_id` = %d$'
        % ((IssueRevision._meta.db_table,) * 2 + (changeset.pk,)))
    return [query['sql'] for query in queries.captured_queries
            if pattern.match(query['sql'])]


def edit_page(client, changeset):
    """The edit page of the change and the queries that built it."""
    from django.urls import reverse
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('edit', kwargs={'id': changeset.pk}))
    assert response.status_code == 200
    return response.content.decode(), queries


def add_variant(issue):
    """
    Add a new variant of the issue to the change, a second issue, as
    add_variant_to_issue_revision does: the change becomes a variant_add.
    """
    base = issue.issue
    changeset = issue.changeset
    changeset.change_type = CTYPES['variant_add']
    changeset.save()
    return IssueRevision.objects.create(
        changeset=changeset, series=base.series, variant_of=base,
        variant_name='Shiny', number=base.number,
        indicia_publisher=base.indicia_publisher, no_title=True,
        no_volume=True, no_isbn=True, no_rating=True, no_brand=True,
        no_indicia_frequency=True, publication_date='February 1947',
        key_date='1947-02-00', page_count=32)


def test_edit_page_counts_the_issues_once_for_all_rows(workbench, client):
    """
    The Actions menu of each row offers Duplicate Sequence only in a change
    of one issue. The page counts the issues of the change a fixed number
    of times, the same with 2 and with 6 sequences, not once per row.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    add_rows(story, changeset, issue, 1)
    html, queries = edit_page(client, changeset)
    assert html.count(DUPLICATE) == 2
    two_rows = issue_counts(queries, changeset)
    add_rows(story, changeset, issue, 4)
    html, queries = edit_page(client, changeset)
    assert html.count(DUPLICATE) == 6
    assert issue_counts(queries, changeset) == two_rows


def test_inline_migration_counts_the_issues_once_for_all_rows(workbench):
    """
    Migrating all credits from the table returns every row again, with
    its Actions menu; the issues of the change are counted a fixed number
    of times, the same with 2 and with 6 sequences.
    """
    changeset, issue, story, user = workbench

    def migrate_rows():
        request = json_post('/migrate/',
                            {'version': sequence_version(changeset)})
        request.user = user
        with patch.object(StoryRevision, 'migrate_credits', autospec=True), \
                patch.object(StoryRevision, 'migrate_feature',
                             autospec=True), \
                CaptureQueriesContext(connection) as queries:
            response = migrate_all_credits(request, changeset.pk)
        assert response.status_code == 200, response.content
        rows = json.loads(response.content)['rows']
        return rows, issue_counts(queries, changeset)

    add_rows(story, changeset, issue, 1)
    rows, two_rows = migrate_rows()
    assert [DUPLICATE in row['html'] for row in rows] == [True] * 2
    add_rows(story, changeset, issue, 4)
    rows, six_rows = migrate_rows()
    assert [DUPLICATE in row['html'] for row in rows] == [True] * 6
    assert six_rows == two_rows


def test_added_row_offers_duplicate_only_with_one_issue(workbench, client):
    """
    The row returned by Quick Add and by Duplicate Sequence has the same
    Actions menu as the page: Duplicate Sequence in a change of one issue,
    not once the change has a second issue (here a new variant).
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    for response in (add_request(changeset, issue, user),
                     add_request(changeset, issue, user,
                                 duplicate=story.pk)):
        assert response.status_code == 200, response.content
        assert DUPLICATE in json.loads(response.content)['row_html']
    add_variant(issue)
    html, _ = edit_page(client, changeset)
    assert 'data-row="%d"' % story.pk in html
    assert DUPLICATE not in html
    for response in (add_request(changeset, issue, user),
                     add_request(changeset, issue, user,
                                 duplicate=story.pk)):
        assert response.status_code == 200, response.content
        assert DUPLICATE not in json.loads(response.content)['row_html']


def type_options(html):
    """The option names of each Type select of the sequence rows in html."""
    return [re.findall(r'<option [^>]*>([^<]*)</option>', select)
            for select in re.findall(r'<select data-field="type".*?</select>',
                                     html, re.S)]


def test_every_row_builder_lists_every_sequence_type(workbench, client):
    """
    Guard of row_context, which gives the rows their Type choices: on the
    edit page, in the rows returned by a credit migration and in a Quick
    Add row, the Type select of each row offers one option per StoryType.
    """
    changeset, issue, story, user = workbench
    client.force_login(user)
    add_rows(story, changeset, issue, 1)
    html, _ = edit_page(client, changeset)
    page = type_options(html)
    request = json_post('/migrate/', {'version': sequence_version(changeset)})
    request.user = user
    with patch.object(StoryRevision, 'migrate_credits', autospec=True), \
            patch.object(StoryRevision, 'migrate_feature', autospec=True):
        response = migrate_all_credits(request, changeset.pk)
    assert response.status_code == 200, response.content
    migrated = [options for row in json.loads(response.content)['rows']
                for options in type_options(row['html'])]
    response = add_request(changeset, issue, user)
    assert response.status_code == 200, response.content
    added = type_options(json.loads(response.content)['row_html'])
    assert (len(page), len(migrated), len(added)) == (2, 2, 1)
    for options in page + migrated + added:
        assert len(options) == StoryType.objects.count()
        assert {'cover', 'comic story'} <= set(options)
