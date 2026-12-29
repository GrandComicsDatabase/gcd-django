from contextlib import ExitStack
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from django.core import signing
from django.core.cache.backends.locmem import LocMemCache
from django.http import HttpResponse
from django.test import RequestFactory
from django.template.loader import get_template, render_to_string
from django.urls import reverse

from apps.gcd.models import STORY_TYPES, Story
from apps.oi import states
from apps.oi.views import (
    _selected_copy_sequence, copy_cached_sequences, copy_sequence)


def related(*rows):
    """Return the manager of related objects of a sequence."""
    return SimpleNamespace(all=lambda: rows)


def source(pk, kind='comic story'):
    """Return a sequence to copy that has something for some checkboxes."""
    return SimpleNamespace(
        id=pk, type_id=STORY_TYPES[kind], type=SimpleNamespace(name=kind),
        issue=SimpleNamespace(series=SimpleNamespace(language_id=1)),
        title='Some Title', first_line='', job_number='', synopsis='',
        reprint_notes='', notes='Some notes', characters='Some Hero',
        story_arc=related(), has_keywords=lambda: False,
        appearing_characters=related(), appearing_groups=related(),
        credits=related(SimpleNamespace(
            deleted=False, credit_type_id=1, is_credited=True,
            credited_as='', is_signed=False, signed_as='', signature_id=None,
            credit_name='')))


def ticks(row):
    """Return {name of the checkbox: ticked} of a row of the page."""
    return {box['name']: box['checked']
            for box in row['copy_options']['boxes']}


@pytest.fixture
def copy_context():
    user = SimpleNamespace(id=1)
    changeset = SimpleNamespace(id=10, indexer=user, state=states.OPEN)
    existing = [MagicMock(id=100, type_id=STORY_TYPES['comic story'], sequence_number=0),
                MagicMock(id=101, type_id=STORY_TYPES['comic story'], sequence_number=1)]
    issue = MagicMock(id=20, changeset_id=10, variant_of=None)
    issue.series.language_id = 1
    issue.active_stories.return_value = existing
    sources = [source(7), source(8)]
    data = {'issue_revision_id': 20, 'story': True, 'sequence_number': 1}
    with ExitStack() as stack:
        stack.enter_context(patch('apps.oi.views.IssueRevision.objects.select_for_update'))
        stack.enter_context(patch('apps.oi.views.get_object_or_404', return_value=issue))
        locked = stack.enter_context(patch('apps.oi.views.Changeset.objects.select_for_update'))
        locked.return_value.get.return_value = changeset
        receipts = stack.enter_context(patch(
            'apps.oi.views.cache', wraps=LocMemCache(uuid4().hex, {})))
        callbacks = []
        stack.enter_context(patch('apps.oi.views.transaction.on_commit',
                                  side_effect=callbacks.append))
        queryset = MagicMock()
        queryset.__iter__.side_effect = lambda: iter(sources)
        queryset.select_for_update.return_value = queryset
        def filter_sources(**kwargs):
            queryset.__iter__.side_effect = lambda: iter(
                s for s in sources if s.id in kwargs['id__in'])
            return queryset
        stack.enter_context(patch('apps.oi.views.Story.objects.filter', side_effect=filter_sources))
        # the sources are no models, there is nothing to read for them
        stack.enter_context(patch('apps.oi.views.prefetch_related_objects'))
        copier = stack.enter_context(patch('apps.oi.views.StoryRevision.copied_revision'))
        copier.side_effect = lambda *a, **kw: MagicMock(id=200, sequence_number=99)
        render = stack.enter_context(patch('apps.oi.views.oi_render', return_value=HttpResponse()))
        yield SimpleNamespace(user=user, issue=issue, data=data, sources=sources,
                              existing=existing, receipts=receipts, copier=copier,
                              render=render, callbacks=callbacks)


def request_for(context, post):
    request = RequestFactory().post('/select_object/batch/', post)
    request.user = context.user
    request.session = {'cached_stories': [8, 7]}
    return request


def confirmation(context):
    operation_id = uuid4().hex
    context.receipts.set('story-copy:20:' + operation_id, 'ready', timeout=3600)
    context.receipts.reset_mock()
    return signing.dumps({'select_key': 'batch', 'issue_revision_id': 20,
                          'operation_id': operation_id,
                          'kind': 'story', 'ids': [8, 7]},
                         salt='copy-cached-sequences')


def test_bulk_copy_preview_uses_cache_order_without_writing(copy_context):
    c = copy_context
    request = request_for(c, {'copy_selected_cached_objects': 'story',
                             'cached_objects': ['story_7', 'story_8', 'story_7']})
    copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    context = c.render.call_args.args[2]
    assert [story.id for story in context['stories']] == [8, 7]
    assert context['issue_revision'] == c.issue
    assert context['sequence_number'] == 1
    c.copier.assert_not_called()
    c.receipts.delete.assert_not_called()
    get_template('oi/edit/confirm_copy_sequence.html')


def test_distinct_operations_with_same_selection_key_copy_independently(copy_context):
    c = copy_context
    tokens = []
    for _ in range(2):
        request = request_for(c, {'copy_selected_cached_objects': 'story',
                                 'cached_objects': ['story_7', 'story_8']})
        copy_cached_sequences.__wrapped__(request, c.data, 'batch')
        tokens.append(c.render.call_args.args[2]['copy_batch'])
    assert tokens[0] != tokens[1]
    for token in tokens:
        request = request_for(c, {'confirm_bulk_copy': '1', 'copy_batch': token})
        for _ in range(2):
            assert copy_cached_sequences.__wrapped__(request, c.data, 'batch').status_code == 302
            for callback in c.callbacks:
                callback()
            c.callbacks.clear()
    assert c.copier.call_count == 4
    assert c.receipts.delete.call_count == 2


def test_legacy_confirmation_without_operation_id_is_rejected(copy_context):
    c = copy_context
    token = signing.dumps({'select_key': 'batch', 'issue_revision_id': 20,
                           'kind': 'story', 'ids': [8, 7]},
                          salt='copy-cached-sequences')
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': token}), c.data, 'batch')
    assert response.status_code == 400
    c.copier.assert_not_called()
    c.receipts.delete.assert_not_called()


def test_evicted_confirmation_cannot_copy_again(copy_context):
    c = copy_context
    token = confirmation(c)
    c.receipts.clear()
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': token}), c.data, 'batch')
    assert response.status_code == 400
    c.copier.assert_not_called()


def test_failed_copy_does_not_mark_done_or_allow_replay(copy_context):
    c = copy_context
    token = confirmation(c)
    request = request_for(c, {'confirm_bulk_copy': '1', 'copy_batch': token})
    c.copier.side_effect = RuntimeError('Copy failed')
    with pytest.raises(RuntimeError, match='Copy failed'):
        copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    assert not c.callbacks
    assert copy_cached_sequences.__wrapped__(request, c.data, 'batch').status_code == 400
    assert c.copier.call_count == 1


def test_submission_before_commit_cannot_copy_twice(copy_context):
    c = copy_context
    request = request_for(c, {'confirm_bulk_copy': '1', 'copy_batch': confirmation(c)})
    assert copy_cached_sequences.__wrapped__(request, c.data, 'batch').status_code == 302
    assert copy_cached_sequences.__wrapped__(request, c.data, 'batch').status_code == 400
    assert c.copier.call_count == 2


def test_bulk_copy_preview_uses_manual_order_instead_of_eviction_order(copy_context):
    c = copy_context
    request = request_for(c, {'copy_selected_cached_objects': 'story',
                             'cached_objects': ['story_8', 'story_7']})
    request.session['cached_stories_order'] = [7, 8]
    copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    assert [s.id for s in c.render.call_args.args[2]['stories']] == [7, 8]


def test_bulk_copy_confirmation_applies_options_order_and_receipt(copy_context):
    c = copy_context
    request = request_for(c, {'confirm_bulk_copy': '1', 'copy_batch': confirmation(c),
                             'copy_characters': 'on', 'copy_credit_info': 'on'})
    response = copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    assert response.status_code == 302
    assert [call.args[0].id for call in c.copier.call_args_list] == [8, 7]
    assert all(call.kwargs['copy_characters'] and call.kwargs['copy_credit_info']
               for call in c.copier.call_args_list)
    assert c.existing[1].sequence_number == 3
    c.receipts.delete.assert_called_once()
    for callback in c.callbacks:
        callback()
    copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    assert c.copier.call_count == 2


@pytest.mark.parametrize('post', [
    {'copy_selected_cached_objects': 'story', 'cached_objects': ['story_7', 'cover_8']},
    {'copy_selected_cached_objects': 'story', 'cached_objects': ['story_999']},
    {'copy_selected_cached_objects': 'story', 'cached_objects': []},
    {'confirm_bulk_copy': '1', 'copy_batch': 'tampered'},
])
def test_invalid_bulk_copy_never_writes(copy_context, post):
    c = copy_context
    response = copy_cached_sequences.__wrapped__(request_for(c, post), c.data, 'batch')
    assert response.status_code == 400
    c.copier.assert_not_called()
    c.receipts.delete.assert_not_called()


def test_unavailable_source_aborts_whole_copy(copy_context):
    c = copy_context
    c.sources.pop()
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': confirmation(c)}), c.data, 'batch')
    assert response.status_code == 400
    c.copier.assert_not_called()


def test_other_user_cannot_copy(copy_context):
    c = copy_context
    request = request_for(c, {'confirm_bulk_copy': '1', 'copy_batch': confirmation(c)})
    request.user = SimpleNamespace(id=2)
    with patch('apps.oi.views.render_error', return_value=HttpResponse(status=403)):
        response = copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    assert response.status_code == 403
    c.copier.assert_not_called()


def test_mixed_copy_places_one_cover_at_zero_and_keeps_story_order(copy_context):
    c = copy_context
    c.sources.append(source(9, 'cover'))
    request = request_for(c, {
        'copy_selected_cached_objects': 'story',
        'cached_objects': ['story_7', 'story_8'], 'selected_cover': 'cover_9'})
    request.session['cached_covers'] = [9]
    copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    context = c.render.call_args.args[2]
    assert [s.id for s in context['stories']] == [9, 8, 7]
    assert context['has_cover'] is True
    created = []
    def record_copy(*args, **kwargs):
        revision = MagicMock(sequence_number=99)
        created.append(revision)
        return revision
    c.copier.side_effect = record_copy
    confirm = request_for(c, {'confirm_bulk_copy': '1',
                              'copy_batch': context['copy_batch']})
    response = copy_cached_sequences.__wrapped__(confirm, c.data, 'batch')
    assert response.status_code == 302
    assert [r.sequence_number for r in created] == [0, 2, 3]
    assert [r.sequence_number for r in c.existing] == [1, 4]


def test_radio_cover_can_be_copied_without_stories(copy_context):
    c = copy_context
    c.sources[:] = [source(9, 'cover')]
    request = request_for(c, {'copy_selected_cached_objects': 'story',
                             'selected_cover': 'cover_9'})
    request.session['cached_covers'] = [9]
    response = copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    assert response.status_code == 200
    assert [s.id for s in c.render.call_args.args[2]['stories']] == [9]


@pytest.mark.parametrize('post', [
    {'copy_selected_cached_objects': 'story',
     'selected_cover': ['cover_7', 'cover_8']},
    {'copy_selected_cached_objects': 'cover',
     'cached_objects': ['cover_7', 'cover_8']},
])
def test_non_cover_sources_cannot_be_submitted_as_covers(copy_context, post):
    c = copy_context
    request = request_for(c, post)
    request.session['cached_covers'] = [7, 8]
    response = copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    assert response.status_code == 400
    c.copier.assert_not_called()


@pytest.mark.parametrize('existing_cover', [False, True])
def test_three_covers_have_explicit_main_or_all_become_reprints(
        copy_context, existing_cover):
    c = copy_context
    c.sources[:] = [source(pk, 'cover') for pk in [7, 8, 9]]
    if existing_cover:
        c.existing[0].type_id = STORY_TYPES['cover']
    request = request_for(c, {'copy_selected_cached_objects': 'story',
                             'selected_covers': ['cover_9', 'cover_8', 'cover_7']})
    request.session['cached_covers'] = [7, 8, 9]
    copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    preview = c.render.call_args.args[2]
    assert preview['needs_main_cover'] is (not existing_cover)
    c.copier.assert_not_called()
    if not existing_cover:
        copy_cached_sequences.__wrapped__(request_for(c, {
            'confirm_bulk_copy': '1', 'copy_batch': preview['copy_batch'],
            'main_cover': '9'}), c.data, 'batch')
        preview = c.render.call_args.args[2]
        c.copier.assert_not_called()
        assert preview['needs_main_cover'] is False
        assert [s.id for s in preview['stories']] == [9, 7, 8]
        assert [r['position'] for r in preview['preview_rows']] == [0, 2, 3]
        assert preview['preview_rows'][0]['copy_type'] == 'cover'
    else:
        assert all(r['copy_type'] == 'cover reprint (on interior page)'
                   for r in preview['preview_rows'])
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': preview['copy_batch']}),
        c.data, 'batch')
    assert response.status_code == 302
    assert c.copier.call_count == 3


def test_main_cover_must_belong_to_signed_selection(copy_context):
    c = copy_context
    preview = cover_preview(c)
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': preview['copy_batch'],
        'main_cover': '999'}), c.data, 'batch')
    assert response.status_code == 400
    c.copier.assert_not_called()


def cover_preview(c):
    c.sources[:] = [source(9, 'cover')]
    request = request_for(c, {'copy_selected_cached_objects': 'story',
                             'selected_cover': 'cover_9'})
    request.session['cached_covers'] = [9]
    copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    return c.render.call_args.args[2]


def test_existing_cover_keeps_zero_and_reprint_uses_insertion_point(copy_context):
    c = copy_context
    c.existing[0].type_id = STORY_TYPES['cover']
    c.data['sequence_number'] = 0
    preview = cover_preview(c)
    assert preview['cover_mode'] == 'reprint'
    assert preview['cover_position'] == 1
    created = MagicMock(id=200, sequence_number=99)
    c.copier.side_effect = None
    c.copier.return_value = created
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': preview['copy_batch']}),
        c.data, 'batch')
    assert response.status_code == 302
    assert c.existing[0].sequence_number == 0
    assert created.sequence_number == 1


@pytest.mark.parametrize('had_cover', [False, True])
def test_cover_state_change_requires_new_confirmation(copy_context, had_cover):
    c = copy_context
    if had_cover:
        c.existing[0].type_id = STORY_TYPES['cover']
    preview = cover_preview(c)
    c.existing[0].type_id = (STORY_TYPES['comic story'] if had_cover
                             else STORY_TYPES['cover'])
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': preview['copy_batch'],
        'copy_characters': 'on'}), c.data, 'batch')
    assert response.status_code == 200
    c.copier.assert_not_called()
    c.receipts.delete.assert_not_called()
    updated = c.render.call_args.args[2]
    assert updated['copy_plan_changed'] is True
    assert updated['cover_mode'] == ('main' if had_cover else 'reprint')
    assert [ticks(row)['copy_characters_ids']
            for row in updated['preview_rows']] == [True]
    assert updated['copy_batch'] != preview['copy_batch']
    original_payload = signing.loads(preview['copy_batch'], salt='copy-cached-sequences')
    updated_payload = signing.loads(updated['copy_batch'], salt='copy-cached-sequences')
    assert updated_payload['operation_id'] == original_payload['operation_id']


def test_reprint_at_end_uses_end_position(copy_context):
    c = copy_context
    c.existing[0].type_id = STORY_TYPES['cover']
    c.data['sequence_number'] = None
    preview = cover_preview(c)
    assert preview['cover_mode'] == 'reprint'
    assert preview['cover_position'] == 2


@pytest.mark.parametrize('with_cover', [False, True])
def test_individual_copy_options_override_batch_options(copy_context, with_cover):
    c = copy_context
    if with_cover:
        c.sources[1].type_id = STORY_TYPES['cover']
        c.existing[0].type_id = STORY_TYPES['cover']
    token = confirmation(c)
    post = {'confirm_bulk_copy': '1', 'copy_batch': token,
            'per_sequence_options': '1',
            'copy_credit_info_ids': ['8', '999'],
            'copy_characters_ids': ['7'],
            'copy_credit_info': 'on', 'copy_characters': 'on'}
    if with_cover:
        # A newly detected cover requires a placement review first.
        copy_cached_sequences.__wrapped__(request_for(c, post), c.data, 'batch')
        preview = c.render.call_args.args[2]
        assert [(r['story'].id, ticks(r)['copy_credit_info_ids'],
                 ticks(r)['copy_characters_ids'])
                for r in preview['preview_rows']] == [(8, True, False), (7, False, True)]
        post['copy_batch'] = preview['copy_batch']
        c.copier.assert_not_called()
    response = copy_cached_sequences.__wrapped__(request_for(c, post), c.data, 'batch')
    assert response.status_code == 302
    assert [(call.args[0].id, call.kwargs['copy_credit_info'],
             call.kwargs['copy_characters']) for call in c.copier.call_args_list] == [
                 (8, True, False), (7, False, True)]


def test_individual_options_can_all_be_unchecked(copy_context):
    c = copy_context
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': confirmation(c),
        'per_sequence_options': '1', 'copy_credit_info': 'on',
        'copy_characters': 'on'}), c.data, 'batch')
    assert response.status_code == 302
    assert all(not call.kwargs['copy_credit_info'] and
               not call.kwargs['copy_characters']
               for call in c.copier.call_args_list)


def test_main_cover_review_preserves_options_by_source_id(copy_context):
    c = copy_context
    c.sources[:] = [source(pk, 'cover') for pk in [7, 8]]
    request = request_for(c, {'copy_selected_cached_objects': 'cover',
                             'selected_covers': ['cover_7', 'cover_8']})
    request.session['cached_covers'] = [7, 8]
    copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    preview = c.render.call_args.args[2]
    assert preview['needs_main_cover']
    post = {'confirm_bulk_copy': '1', 'copy_batch': preview['copy_batch'],
            'main_cover': '8', 'per_sequence_options': '1',
            'copy_credit_info_ids': ['7'], 'copy_characters_ids': ['8']}
    copy_cached_sequences.__wrapped__(request_for(c, post), c.data, 'batch')
    preview = c.render.call_args.args[2]
    assert not preview['needs_main_cover']
    assert [(r['story'].id, ticks(r)['copy_credit_info_ids'],
             ticks(r)['copy_characters_ids'])
            for r in preview['preview_rows']] == [(8, False, True), (7, True, False)]
    c.copier.assert_not_called()
    post['copy_batch'] = preview['copy_batch']
    assert copy_cached_sequences.__wrapped__(
        request_for(c, post), c.data, 'batch').status_code == 302
    assert [(call.args[0].id, call.kwargs['copy_credit_info'],
             call.kwargs['copy_characters']) for call in c.copier.call_args_list] == [
                 (8, False, True), (7, True, False)]


@pytest.mark.parametrize('kind, existing_cover', [
    ('story', False), ('cover', False), ('cover', True),
])
def test_single_selection_opens_copied_sequence_editor(
        copy_context, kind, existing_cover):
    c = copy_context
    c.sources[:] = c.sources[:1]
    if kind == 'cover':
        c.sources[0].type_id = STORY_TYPES['cover']
    if existing_cover:
        c.existing[0].type_id = STORY_TYPES['cover']
    request = request_for(c, {'copy_selected_cached_objects': kind,
                             'cached_objects': [kind + '_7']})
    request.session['cached_covers'] = [7]
    copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    preview = c.render.call_args.args[2]
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': preview['copy_batch'],
        'per_sequence_options': '1', 'copy_characters_ids': ['7'],
    }), c.data, 'batch')
    assert response.url == reverse('edit_revision', kwargs={
        'model_name': 'story', 'id': 200})
    c.copier.assert_called_once()
    assert c.copier.call_args.kwargs['copy_characters'] is True


def test_multiple_selection_still_returns_to_changeset(copy_context):
    c = copy_context
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': confirmation(c),
    }), c.data, 'batch')
    assert response.url == reverse('edit', kwargs={'id': 10})


@pytest.fixture
def variant_copy(copy_context):
    """Copy one cover into a new variant which can take it."""
    c = copy_context
    c.issue.issue = None
    c.issue.variant_of = MagicMock()
    c.issue.variant_cover_status = 3
    c.issue.active_stories.return_value = []
    c.sources[:] = [source(9, 'cover')]

    def lookup(model, **kwargs):
        """Answer get_object_or_404 for both models the views ask for."""
        return (c.sources[0] if getattr(model, 'model', model) is Story
                else c.issue)

    with patch('apps.oi.views.get_object_or_404', side_effect=lookup), \
            patch('apps.oi.views.render_error',
                  return_value=HttpResponse(status=403)) as error:
        c.error = error
        yield c


def new_variant(c):
    """Leave the destination a variant which is not approved yet."""


def approved_variant(c):
    """Make the destination a variant which is already approved."""
    c.issue.issue = MagicMock()


def new_issue(c):
    """Make the destination a new issue which is not a variant."""
    c.issue.variant_of = None


def no_difference(c):
    """Make the destination a variant with the cover of its base."""
    c.issue.variant_cover_status = 1


def only_scan_difference(c):
    """Make the destination a variant differing only in the scan."""
    c.issue.variant_cover_status = 2


def holds_sequence(c):
    """Give the destination variant its one sequence already."""
    c.issue.active_stories.return_value = [
        MagicMock(id=100, sequence_number=0, type_id=STORY_TYPES['cover'])]


def not_a_cover(c):
    """Make the source a sequence which is not a cover."""
    c.sources[0].type_id = STORY_TYPES['comic story']
    c.sources[0].type = SimpleNamespace(name='comic story')


def cover_reprint(c):
    """Make the source a cover reprinted on an interior page."""
    name = 'cover reprint (on interior page)'
    c.sources[0].type_id = STORY_TYPES[name]
    c.sources[0].type = SimpleNamespace(name=name)


def several_covers(c):
    """Copy two covers at once."""
    c.sources[:] = [source(pk, 'cover') for pk in (8, 9)]


def bulk_copy(c):
    """Post Copy Selected for all the sources."""
    covers = [s.id for s in c.sources if s.type_id == STORY_TYPES['cover']]
    stories = [s.id for s in c.sources if s.id not in covers]
    request = request_for(c, {
        'copy_selected_cached_objects': 'story',
        'cached_objects': ['story_%d' % pk for pk in stories],
        'selected_covers': ['cover_%d' % pk for pk in covers]})
    request.session.update(cached_stories=stories, cached_covers=covers)
    return copy_cached_sequences.__wrapped__(request, c.data, 'batch')


def ticked_cover_copy(c):
    """Tick the source in the Covers group and post Copy Selected."""
    pk = c.sources[0].id
    request = request_for(c, {'copy_selected_cached_objects': 'story',
                              'selected_covers': ['cover_%d' % pk]})
    request.session.update(cached_stories=[], cached_covers=[pk])
    return copy_cached_sequences.__wrapped__(request, c.data, 'batch')


def selected_copy(c):
    """Pick the source on the selection page."""
    return _selected_copy_sequence(request_for(c, {}), c.data, 'story',
                                   c.sources[0].id)


def single_copy(c, **post):
    """Post the confirmation of a single copy."""
    return unwrap(copy_sequence)(request_for(c, post), 20,
                                 story_id=c.sources[0].id)


def selection_start(c):
    """Press the copy button which opens the selection."""
    request = RequestFactory().get('/issue/revision/20/add_story/')
    request.user = c.user
    return unwrap(copy_sequence)(request, 20, sequence_number=0, cover=True)


@pytest.mark.parametrize('state, view', [
    (state, view)
    for state in (new_issue, no_difference, only_scan_difference,
                  holds_sequence, not_a_cover)
    for view in (bulk_copy, selected_copy, single_copy)
] + [
    (state, selection_start)
    for state in (new_issue, no_difference, only_scan_difference,
                  holds_sequence)
] + [(several_covers, bulk_copy)])
def test_refused_copy_never_writes(variant_copy, state, view):
    """Every entry point shows the refusal and copies nothing."""
    c = variant_copy
    state(c)
    with patch('apps.oi.views.store_select_data') as store:
        response = view(c)
    assert response.status_code == 403
    c.error.assert_called_once()
    c.copier.assert_not_called()
    c.receipts.delete.assert_not_called()
    store.assert_not_called()


def test_refusal_applies_again_at_the_bulk_confirmation(variant_copy):
    """A destination changed after the preview is refused as well."""
    c = variant_copy
    preview = cover_preview(c)
    c.issue.variant_cover_status = 1
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': preview['copy_batch']}),
        c.data, 'batch')
    assert response.status_code == 403
    c.copier.assert_not_called()
    c.receipts.delete.assert_not_called()


@pytest.mark.parametrize('destination', [new_variant, approved_variant])
@pytest.mark.parametrize('view', [bulk_copy, selected_copy])
def test_variant_accepts_one_cover_for_confirmation(variant_copy, destination,
                                                    view):
    """One cover for a suitable variant reaches the confirmation."""
    c = variant_copy
    destination(c)
    assert view(c).status_code == 200
    c.error.assert_not_called()
    c.render.assert_called_once()


@pytest.mark.parametrize('destination', [new_variant, approved_variant])
def test_variant_starts_the_selection(variant_copy, destination):
    """The copy button of a suitable variant opens the selection."""
    c = variant_copy
    destination(c)
    with patch('apps.oi.views.store_select_data', return_value='key') as store:
        response = selection_start(c)
    assert response.status_code == 302
    c.error.assert_not_called()
    store.assert_called_once()


@pytest.mark.parametrize('destination', [new_variant, approved_variant])
def test_variant_copies_one_cover_once_confirmed(variant_copy, destination):
    """After the confirmation the single copy is made."""
    c = variant_copy
    destination(c)
    assert single_copy(c).status_code == 200
    plan = c.render.call_args.args[2]['cover_plan']
    assert single_copy(c, cover_plan=plan).status_code == 302
    c.error.assert_not_called()
    c.copier.assert_called_once()


@pytest.mark.parametrize('destination', [new_variant, approved_variant])
def test_variant_accepts_a_cover_reprint_for_confirmation(variant_copy,
                                                          destination):
    """A cover reprint for a suitable variant reaches the confirmation."""
    c = variant_copy
    destination(c)
    cover_reprint(c)
    assert selected_copy(c).status_code == 200
    c.error.assert_not_called()
    c.render.assert_called_once()


@pytest.mark.parametrize('destination', [new_variant, approved_variant])
def test_variant_copies_a_cover_reprint_at_once(variant_copy, destination):
    """A cover reprint has no placement to review, so it is copied at once."""
    c = variant_copy
    destination(c)
    cover_reprint(c)
    assert single_copy(c).status_code == 302
    c.error.assert_not_called()
    c.copier.assert_called_once()


@pytest.mark.parametrize('destination', [new_variant, approved_variant])
def test_copy_selected_takes_no_cover_reprint(variant_copy, destination):
    """A cover reprint ticked as a cover is turned down and not copied."""
    c = variant_copy
    destination(c)
    cover_reprint(c)
    response = ticked_cover_copy(c)
    assert response.status_code == 400
    assert response.content == b'A selected cover is no longer a cover.'
    c.error.assert_not_called()
    c.render.assert_not_called()
    c.copier.assert_not_called()
    c.receipts.delete.assert_not_called()


@pytest.mark.parametrize('destination', [new_variant, approved_variant])
def test_copy_selected_takes_no_cover_reprint_as_a_story(variant_copy,
                                                         destination):
    """A cover reprint ticked as a story is turned down and not copied."""
    c = variant_copy
    destination(c)
    cover_reprint(c)
    assert bulk_copy(c).status_code == 403
    c.error.assert_called_once()
    assert c.error.call_args.args[1] == \
        'Only a cover sequence can be copied into a variant issue.'
    c.render.assert_not_called()
    c.copier.assert_not_called()
    c.receipts.delete.assert_not_called()


def test_copy_selected_keeps_cover_reprints_for_other_issues(variant_copy):
    """An issue which is not a variant still takes a cover reprint."""
    c = variant_copy
    c.issue.variant_of = None
    c.issue.issue = MagicMock()
    cover_reprint(c)
    assert bulk_copy(c).status_code == 200
    c.error.assert_not_called()
    c.render.assert_called_once()


@pytest.mark.parametrize('count', [1, 2])
def test_global_copy_controls_only_render_for_multiple_sequences(
        copy_context, count):
    c = copy_context
    c.sources[:] = c.sources[:count]
    copy_cached_sequences.__wrapped__(request_for(c, {
        'copy_selected_cached_objects': 'story',
        'cached_objects': ['story_7', 'story_8'][:count],
    }), c.data, 'batch')
    html = render_to_string('oi/bits/copy_options.html', {
        'options': c.render.call_args.args[2]['copy_options']})
    for name in ('copy_credit_info_ids', 'copy_characters_ids',
                 'copy_title_ids', 'copy_notes_ids'):
        assert ('data-copy-all="%s"' % name in html) is (count > 1)
    assert 'data-copy-all="copy_synopsis_ids"' not in html


@pytest.mark.parametrize('with_cover', [False, True])
def test_copy_of_details_is_chosen_for_each_sequence(copy_context, with_cover):
    c = copy_context
    if with_cover:
        c.sources[1].type_id = STORY_TYPES['cover']
        c.existing[0].type_id = STORY_TYPES['cover']
    post = {'confirm_bulk_copy': '1', 'copy_batch': confirmation(c),
            'per_sequence_options': '1', 'copy_shown_7': 'title notes',
            'copy_shown_8': 'title notes', 'copy_notes_ids': ['8'],
            'copy_title_ids': ['8', '7']}
    if with_cover:
        # A newly detected cover requires a placement review first.
        copy_cached_sequences.__wrapped__(request_for(c, post), c.data, 'batch')
        preview = c.render.call_args.args[2]
        assert [(r['story'].id, ticks(r)['copy_title_ids'],
                 ticks(r)['copy_notes_ids'])
                for r in preview['preview_rows']] == [(8, True, True),
                                                      (7, True, False)]
        post['copy_batch'] = preview['copy_batch']
        c.copier.assert_not_called()
    response = copy_cached_sequences.__wrapped__(request_for(c, post), c.data,
                                                 'batch')
    assert response.status_code == 302
    assert [(call.args[0].id, call.kwargs['omit_fields'])
            for call in c.copier.call_args_list] == [(8, set()),
                                                     (7, {'notes'})]


def test_details_are_copied_without_options_per_sequence(copy_context):
    """A confirmation that names no option per sequence copies the details."""
    c = copy_context
    response = copy_cached_sequences.__wrapped__(request_for(c, {
        'confirm_bulk_copy': '1', 'copy_batch': confirmation(c),
    }), c.data, 'batch')
    assert response.status_code == 302
    assert [call.kwargs['omit_fields']
            for call in c.copier.call_args_list] == [set(), set()]


def test_about_comics_cannot_be_copied_to_series_without_them(copy_context):
    c = copy_context
    c.issue.series.has_about_comics = False
    c.sources[0].type_id = STORY_TYPES['about comics']
    request = request_for(c, {'copy_selected_cached_objects': 'story',
                             'cached_objects': ['story_7', 'story_8']})
    with patch('apps.oi.views.render_error',
               return_value=HttpResponse('refused')) as error:
        copy_cached_sequences.__wrapped__(request, c.data, 'batch')
    error.assert_called_once()
    c.render.assert_not_called()
    c.copier.assert_not_called()
