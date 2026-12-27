"""Tests of the option of the copy page for the story details."""
import json
import re
import shutil
import subprocess

import pytest
from django.template import Context
from django.template.loader import get_template
from django.template.loader_tags import BlockNode
from django.urls import reverse

from apps.gcd.models import Story, StoryArc, StoryType, Universe
from apps.oi.models import CTYPES, IssueRevision, StoryRevision

NODE = shutil.which('node')

# Run the script of the page on the checkboxes the page has, then clear one
# row, use the box for all twice, and print the ticks after each step.
BOX_FOR_ALL_CHECK = """
const {boxes, script} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const inputs = boxes.map(box => {
    const listeners = [];
    return {...box, addEventListener: (name, run) => listeners.push(run),
            click() { this.checked = !this.checked;
                      listeners.forEach(run => run()); }};
});
const other = {addEventListener() {}, querySelectorAll: selector =>
    inputs.filter(input => selector === `input[name="${input.name}"]`)};
require('vm').runInNewContext(script, {
    window: {addEventListener() {}},
    document: {getElementById: id => inputs.find(input => input.id === id) ||
        (id.startsWith('copy-all-') ? null : other)}});
const all = inputs.find(input => input.id === 'copy-all-story-details');
const rows = inputs.filter(input => input.name === 'copy_story_details_ids');
const steps = [];
const note = () => steps.push([all.checked, rows.map(row => row.checked)]);
note();
rows[0].click(); note();
all.click(); note();
all.click(); note();
console.log(JSON.stringify(steps));
"""


@pytest.fixture
def indexer_client(client, any_indexer):
    """Return a client logged in as the holder of the changeset."""
    any_indexer.is_superuser = True
    any_indexer.save()
    client.force_login(any_indexer)
    return client


@pytest.fixture
def story_with_details(any_added_story, any_language):
    """Return an approved sequence with a value in each of the details."""
    story = any_added_story
    story.first_line = 'It was a dark night.'
    story.save()
    story.story_arc.add(StoryArc.objects.create(
      name='Some Arc', sort_name='Some Arc', language=any_language))
    story.universe.add(Universe.objects.create(name='Some Universe',
                                               designation='Earth-1'))
    return story


@pytest.fixture
def issue_revision(any_added_issue, any_editing_changeset):
    """Return the revision of an issue that a sequence can be copied into."""
    any_editing_changeset.change_type = CTYPES['issue']
    any_editing_changeset.save()
    return IssueRevision.clone(data_object=any_added_issue,
                               changeset=any_editing_changeset)


def _assert_details_left_out(revision):
    """Check that a revision has none of the details, but its universe."""
    for field in ('first_line', 'job_number', 'keywords', 'synopsis', 'notes',
                  'reprint_notes'):
        assert getattr(revision, field) == '', field
    assert not revision.story_arc.exists()
    assert revision.universe.count() == 1


def _assert_job_kept(revision):
    """Check that a revision still has what the option does not touch."""
    assert revision.title == 'Test Story Title'
    assert revision.feature == 'Test Feature'
    assert revision.script == 'Test Person One'
    assert revision.genre == 'something contentious'
    assert revision.page_count == 8


def _assert_details_kept(revision):
    """Check that a revision has all the details of the original."""
    assert revision.first_line == 'It was a dark night.'
    assert revision.job_number == '1234'
    assert {word.lower() for word in revision.keywords.split('; ')} == {
      'bar', 'foo'}
    assert revision.synopsis == 'Stuff happened.'
    assert revision.notes == 'Random extra info'
    assert revision.reprint_notes == 'Not bothering to format this properly.'
    assert revision.story_arc.count() == 1
    assert revision.universe.count() == 1


def _confirm_copy_url(issue_revision, story):
    """Return the address the confirmation page of a copy posts to."""
    return reverse('confirm_copy_story',
                   kwargs={'issue_revision_id': issue_revision.id,
                           'story_id': story.id, 'sequence_number': 1})


def _new_revision(changeset, exclude=None):
    """Return the only revision of a sequence the copy has added."""
    revisions = changeset.storyrevisions.all()
    if exclude:
        revisions = revisions.exclude(id=exclude.id)
    return revisions.get()


def test_details_are_the_fields_the_option_names():
    """The set must match the list of fields in the label of the option."""
    from apps.oi.models import STORY_DETAIL_FIELDS

    assert STORY_DETAIL_FIELDS == {
      'first_line', 'job_number', 'story_arc', 'keywords', 'synopsis',
      'notes', 'reprint_notes'}


@pytest.mark.django_db
def test_detail_fields_are_all_fields_of_a_sequence():
    """A name that is not a field would be ignored without a word."""
    from apps.oi.models import STORY_DETAIL_FIELDS

    fields = (set(StoryRevision._get_single_value_fields()) |
              set(StoryRevision._get_multi_value_fields()) |
              set(StoryRevision._get_regular_fields()))
    assert STORY_DETAIL_FIELDS <= fields


@pytest.mark.django_db
def test_copied_revision_can_leave_out_the_details(story_with_details,
                                                   issue_revision):
    """Copying a sequence with the option leaves the details empty."""
    revision = StoryRevision.copied_revision(
      story_with_details, issue_revision.changeset,
      issue_revision=issue_revision, omit_story_details=True)

    _assert_details_left_out(revision)
    _assert_job_kept(revision)


@pytest.mark.django_db
def test_copied_revision_keeps_the_details_by_default(story_with_details,
                                                      issue_revision):
    """Copying a sequence without the option works as it always did."""
    revision = StoryRevision.copied_revision(
      story_with_details, issue_revision.changeset,
      issue_revision=issue_revision)

    _assert_details_kept(revision)
    _assert_job_kept(revision)


@pytest.mark.django_db
def test_leaving_out_the_details_keeps_the_characters(story_with_details,
                                                      issue_revision):
    """The characters depend only on their own option."""
    revision = StoryRevision.copied_revision(
      story_with_details, issue_revision.changeset,
      issue_revision=issue_revision, copy_characters=True,
      omit_story_details=True)

    assert revision.characters == 'Blah Blah [Whatever]'
    _assert_details_left_out(revision)


@pytest.mark.django_db
def test_clone_revision_can_leave_out_the_details(story_with_details,
                                                  any_edit_story_rev):
    """Copying a revision with the option leaves the details empty."""
    changeset = any_edit_story_rev.changeset

    revision = StoryRevision.clone_revision(
      any_edit_story_rev, changeset,
      issue_revision=changeset.issuerevisions.get(), omit_story_details=True)

    _assert_details_left_out(revision)
    _assert_job_kept(revision)


@pytest.mark.django_db
def test_clone_revision_keeps_the_details_by_default(story_with_details,
                                                     any_edit_story_rev):
    """Copying a revision without the option works as it always did."""
    changeset = any_edit_story_rev.changeset

    revision = StoryRevision.clone_revision(
      any_edit_story_rev, changeset,
      issue_revision=changeset.issuerevisions.get())

    _assert_details_kept(revision)
    _assert_job_kept(revision)


def _tick(response):
    """Return whether the box of a single copy is ticked on a page."""
    boxes = re.findall(r'<input type="checkbox" name="copy_story_details"'
                       r'[^>]*>', response.content.decode())
    assert len(boxes) == 1
    return 'checked' in boxes[0]


def _row_ticks(response):
    """Return {id of the sequence: ticked} of the page of several copies."""
    return {int(pk): bool(checked) for pk, checked in re.findall(
      r'name="copy_story_details_ids"\s+value="(\d+)"\s*(checked)?',
      response.content.decode())}


def _selection_page(client, issue_revision, stories):
    """Remember sequences, press Copy Sequence, return the next address."""
    for story in stories:
        kind = 'cover' if story.type.name == 'cover' else 'story'
        client.get('/%s/%d/cache/' % (kind, story.id))
    response = client.get(
      reverse('add_story', kwargs={
        'issue_revision_id': issue_revision.id,
        'changeset_id': issue_revision.changeset_id}),
      {'copy': 'Copy Sequence', 'added_sequence_number': '1'})
    assert response.status_code == 302
    return response.url


def _select_several(client, url, stories):
    """Choose remembered sequences and return the page to confirm them."""
    data = {'copy_selected_cached_objects': 'story', 'cached_objects': [],
            'selected_covers': []}
    for story in stories:
        if story.type.name == 'cover':
            data['selected_covers'].append('cover_%d' % story.id)
        else:
            data['cached_objects'].append('story_%d' % story.id)
    if not data['cached_objects']:
        data['copy_selected_cached_objects'] = 'cover'
        data['cached_objects'] = data.pop('selected_covers')
    response = client.post(url, data)
    assert response.status_code == 200
    return response


def _confirm_several(client, url, page, kept, **more):
    """Post the page of several copies, ticked for the sequences in kept."""
    return client.post(url, dict({
      'confirm_bulk_copy': '1', 'per_sequence_options': '1',
      'copy_batch': page.context['copy_batch'],
      'copy_story_details_ids': [str(story.id) for story in kept]}, **more))


@pytest.fixture
def second_story(story_with_details):
    """Return another sequence of the same issue, with a first line."""
    return Story.objects.create(
      issue=story_with_details.issue, type=story_with_details.type,
      title='Second Story', sequence_number=1, first_line='Good morning.')


@pytest.mark.django_db
def test_copy_page_leaves_out_the_details_when_not_ticked(
  indexer_client, story_with_details, issue_revision):
    """Without the tick the confirmation page leaves the details empty."""
    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      {'confirm': 'Confirm Copy'})

    assert response.status_code == 302
    _assert_details_left_out(_new_revision(issue_revision.changeset))


@pytest.mark.django_db
def test_copy_page_keeps_the_details_when_ticked(
  indexer_client, story_with_details, issue_revision):
    """With the tick the confirmation page copies everything."""
    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      {'confirm': 'Confirm Copy', 'copy_story_details': 'True'})

    assert response.status_code == 302
    _assert_details_kept(_new_revision(issue_revision.changeset))


@pytest.mark.django_db
def test_single_copy_page_opens_with_the_tick(
  indexer_client, story_with_details, issue_revision):
    """The page that follows the selection has the option ticked."""
    url = _selection_page(indexer_client, issue_revision,
                          [story_with_details])

    response = indexer_client.post(
      url, {'select_object': 'Select',
            'object_choice': 'story_%d' % story_with_details.id})

    assert response.status_code == 200
    assert _tick(response)


@pytest.mark.django_db
@pytest.mark.parametrize('ticked', [True, False])
def test_choice_survives_the_review_of_a_cover_copy(
  indexer_client, story_with_details, issue_revision, ticked):
    """The page that reviews a cover copy keeps what the indexer chose."""
    story_with_details.type = StoryType.objects.get(name='cover')
    story_with_details.save()
    data = {'confirm': 'Confirm Copy'}
    if ticked:
        data['copy_story_details'] = 'True'

    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details), data)

    assert response.status_code == 200
    assert _tick(response) is ticked
    assert not issue_revision.changeset.storyrevisions.exists()


@pytest.mark.django_db
def test_label_of_the_option_names_its_checkbox(
  indexer_client, story_with_details, issue_revision):
    """The text of the option is the label of its checkbox."""
    story_with_details.type = StoryType.objects.get(name='cover')
    story_with_details.save()

    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      {'confirm': 'Confirm Copy'})

    html = response.content.decode()
    label = re.search(r'<label for="([^"]+)">\s*Copy first line, job number,'
                      r'\s+story arcs, keywords,\s+synopsis,\s+notes and'
                      r'\s+reprint notes:', html)
    checkbox = re.search(r'<input type="checkbox"[^>]*'
                         r'name="copy_story_details"[^>]*>', html)
    assert label, 'the label of the option has no for'
    assert checkbox
    assert 'id="%s"' % label.group(1) in checkbox.group(0)
    assert html.count('id="%s"' % label.group(1)) == 1
    assert 'Leave out' not in html


@pytest.mark.django_db
def test_page_of_a_revision_copy_opens_with_the_tick(
  indexer_client, story_with_details, any_edit_story_rev):
    """The page to copy a sequence of the same change has the option on."""
    changeset = any_edit_story_rev.changeset
    any_edit_story_rev.refresh_from_db()

    response = indexer_client.get(
      reverse('copy_story_revision',
              kwargs={'issue_revision_id': changeset.issuerevisions.get().id,
                      'changeset_id': changeset.id}),
      {'copied_sequence_number': any_edit_story_rev.sequence_number})

    assert response.status_code == 200
    assert _tick(response)


@pytest.mark.django_db
@pytest.mark.parametrize('ticked', [True, False])
def test_copy_of_a_revision_follows_the_tick(
  indexer_client, story_with_details, any_edit_story_rev, ticked):
    """The page of a revision copy keeps the details, keywords too, or not."""
    changeset = any_edit_story_rev.changeset
    target = changeset.issuerevisions.get()
    url = reverse('confirm_copy_story_revision',
                  kwargs={'issue_revision_id': target.id,
                          'story_revision_id': any_edit_story_rev.id})
    data = {'confirm': 'Confirm Copy'}
    if ticked:
        data['copy_story_details'] = 'True'

    response = indexer_client.post(url, data)

    assert response.status_code == 302
    revision = _new_revision(changeset, any_edit_story_rev)
    if ticked:
        _assert_details_kept(revision)
    else:
        _assert_details_left_out(revision)
    _assert_job_kept(revision)


@pytest.mark.django_db
def test_several_copies_follow_the_tick_of_their_row(
  indexer_client, story_with_details, second_story, issue_revision):
    """Each row opens ticked, and only the unticked one loses its details."""
    stories = [story_with_details, second_story]
    url = _selection_page(indexer_client, issue_revision, stories)
    page = _select_several(indexer_client, url, stories)
    assert _row_ticks(page) == {story_with_details.id: True,
                                second_story.id: True}

    response = _confirm_several(indexer_client, url, page,
                                [story_with_details])

    assert response.status_code == 302
    copies = issue_revision.changeset.storyrevisions
    _assert_details_kept(copies.get(title='Test Story Title'))
    assert copies.get(title='Second Story').first_line == ''


@pytest.mark.django_db
@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_box_for_all_sequences_drives_the_box_of_each_row(
  indexer_client, story_with_details, second_story, issue_revision):
    """The box for all opens ticked, follows the rows and changes them."""
    stories = [story_with_details, second_story]
    url = _selection_page(indexer_client, issue_revision, stories)
    html = _select_several(indexer_client, url, stories).content.decode()
    boxes = [{'id': ''.join(re.findall(r' id="([^"]+)"', tag)),
              'name': ''.join(re.findall(r' name="([^"]+)"', tag)),
              'checked': bool(re.search(r'\schecked\b', tag))}
             for tag in re.findall(r'<input type="checkbox"[^>]*>', html)]
    script = re.search(r'<script>(\s*const copyForm.*?)</script>', html, re.S)

    run = subprocess.run(
      [NODE, '-e', BOX_FOR_ALL_CHECK], capture_output=True, text=True,
      input=json.dumps({'boxes': boxes, 'script': script.group(1)}))

    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == [
      [True, [True, True]], [False, [False, True]],
      [True, [True, True]], [False, [False, False]]]


@pytest.mark.django_db
def test_rows_keep_their_tick_when_the_main_cover_is_chosen(
  indexer_client, story_with_details, second_story, issue_revision):
    """The page before and after the choice shows what the indexer chose."""
    cover = StoryType.objects.get(name='cover')
    stories = [story_with_details, second_story]
    for story in stories:
        story.type = cover
        story.save()
    url = _selection_page(indexer_client, issue_revision, stories)
    page = _select_several(indexer_client, url, stories)
    assert page.context['needs_main_cover']
    assert _row_ticks(page) == {story_with_details.id: True,
                                second_story.id: True}

    page = _confirm_several(indexer_client, url, page, [second_story],
                            main_cover=str(second_story.id))

    assert page.status_code == 200
    assert not page.context['needs_main_cover']
    assert _row_ticks(page) == {story_with_details.id: False,
                                second_story.id: True}


@pytest.mark.django_db
def test_rows_keep_their_tick_when_the_destination_changed(
  indexer_client, story_with_details, second_story, issue_revision):
    """The page shown again after a change shows what the indexer chose."""
    story_with_details.type = StoryType.objects.get(name='cover')
    story_with_details.save()
    stories = [story_with_details, second_story]
    url = _selection_page(indexer_client, issue_revision, stories)
    page = _select_several(indexer_client, url, stories)
    StoryRevision.objects.create(
      changeset=issue_revision.changeset, issue=issue_revision.issue,
      type=story_with_details.type, sequence_number=0)

    page = _confirm_several(indexer_client, url, page, [second_story])

    assert page.status_code == 200
    assert page.context['copy_plan_changed']
    assert _row_ticks(page) == {story_with_details.id: False,
                                second_story.id: True}


@pytest.mark.django_db
@pytest.mark.parametrize('left_out', [True, False])
def test_each_row_of_a_bulk_copy_has_the_option(story_with_details, left_out):
    """A row posts its own sequence and shows the choice already made."""
    template = get_template('oi/edit/confirm_copy_sequence.html').template
    body = next(block
                for block in template.nodelist.get_nodes_by_type(BlockNode)
                if block.name == 'view_body')
    context = Context({
      'bulk_copy': True, 'stories': [story_with_details],
      'select_key': 'batch', 'label': 'stories',
      'preview_rows': [{'story': story_with_details, 'position': 0,
                        'copy_type': 'comic story',
                        'omit_story_details': left_out}]})

    with context.bind_template(template):
        html = body.nodelist.render(context)

    found = re.search(r'name="copy_story_details_ids"\s+value="%d"'
                      r'\s*(checked)?' % story_with_details.id, html)
    assert found
    assert bool(found.group(1)) is not left_out
    assert 'Leave out' not in html
