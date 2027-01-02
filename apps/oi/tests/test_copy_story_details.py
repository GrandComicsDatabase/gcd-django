"""Tests of the checkboxes of the pages that confirm a copy of sequences."""
import json
import re
import shutil
import subprocess
from unittest import mock

import pytest
from django.db import connection
from django.http import HttpResponse
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags

from apps.gcd.models import (
    CREDIT_TYPES, Character, CreatorSignature, CreditType, FeatureLogo, Group,
    Issue, Series, Story, StoryArc, StoryCharacter, StoryGroup, StoryType,
    Universe)
from apps.oi.models import (
    CTYPES, IssueRevision, StoryCreditRevision, StoryGroupRevision,
    StoryRevision)
from apps.oi.tests.db.test_copy_to_added_variant import (
    add_character, add_credit, add_feature, translate_feature)
from apps.oi.tests.db.test_matching_sequence_variant import (
    link_to_issue, request_sequence, reserve)
from apps.oi.tests.test_copy_translation_links import (
    TRANSLATION, new, relate)
from apps.stddata.models import Language

NODE = shutil.which('node')

ALWAYS = ('Always copied: type, feature, feature logo, genre, universe, page '
          'count and creators.')
ALWAYS_IN_ANOTHER_LANGUAGE = ALWAYS.replace('feature logo, ', '')
ANOTHER_LANGUAGE = (
  'This issue is in another language. The title, first line, story arcs, '
  'feature logo and letters credits are not copied. Features, characters and '
  'groups get their name in that language when the database has exactly one; '
  'without it a character is copied as text, a linked feature or a group is '
  'not copied.')
ADDED = [('copy_credit_info', 'Credit qualifiers (credited, signed, etc.)'),
         ('copy_characters', 'Characters and groups')]
FIELDS = [('title', 'Title'), ('first_line', 'First line'),
          ('story_arc', 'Story arcs'), ('job_number', 'Job number'),
          ('keywords', 'Keywords'), ('synopsis', 'Synopsis'),
          ('reprint_notes', 'Reprint notes'), ('notes', 'Notes')]
NAMES = [name for name, _ in FIELDS]
DETAILS = frozenset(NAMES) - {'title'}
BOXES = [name for name, _ in ADDED] + ['copy_' + name for name in NAMES]
FIRST_TICKS = {name: name not in dict(ADDED) for name in BOXES}

# Run the script of the page on the checkboxes the page has. Then clear the
# title of one row, use the box of the title for all twice, and print the
# ticks of the title and of the notes after each step.
BOX_FOR_ALL_CHECK = """
const {boxes, script} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const inputs = boxes.map(box => {
    const listeners = [];
    return {...box, dataset: {copyAll: box.all},
            addEventListener: (name, run) => listeners.push(run),
            click() { this.checked = !this.checked;
                      listeners.forEach(run => run()); }};
});
const page = {addEventListener() {}, querySelectorAll: selector =>
    inputs.filter(input => selector === `input[name="${input.name}"]` ||
                           (selector === '[data-copy-all]' && input.all))};
require('vm').runInNewContext(script, {
    window: {addEventListener() {}},
    document: {getElementById: id =>
        ['confirm-bulk-copy', 'copy-batch-submit'].includes(id) ? page
                                                                : null}});
const group = name => ({
    all: inputs.find(input => input.all === name),
    rows: inputs.filter(input => input.name === name)});
const title = group('copy_title_ids');
const notes = group('copy_notes_ids');
const steps = [];
const note = () => steps.push([title, notes].map(({all, rows}) =>
    [all.checked, rows.map(row => row.checked)]));
note();
title.rows[0].click(); note();
title.all.click(); note();
title.all.click(); note();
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
    """Return an approved sequence with a value for each checkbox."""
    story = any_added_story
    story.first_line = 'It was a dark night.'
    story.save()
    story.story_arc.add(StoryArc.objects.create(
      name='Some Arc', sort_name='Some Arc', language=any_language))
    story.universe.add(Universe.objects.create(name='Some Universe',
                                               designation='Earth-1'))
    add_credit(story)
    story.credits.update(is_signed=True, signed_as='T. C.')
    return story


@pytest.fixture
def bare_story(any_added_story):
    """Return an approved sequence with nothing a checkbox stands for."""
    return Story.objects.create(
      issue=any_added_story.issue, type=any_added_story.type,
      sequence_number=2, feature='Some Feature', genre='humor', page_count=1,
      script='Some Person')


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


def test_copy_fields_are_the_fields_with_a_checkbox():
    """The list gives the order and the labels of the checkboxes."""
    from apps.oi.models import COPY_FIELDS

    assert list(COPY_FIELDS) == FIELDS


@pytest.mark.django_db
def test_copy_fields_are_all_fields_of_a_sequence():
    """A name that is not a field would be ignored without a word."""
    from apps.oi.models import COPY_FIELDS

    fields = (set(StoryRevision._get_single_value_fields()) |
              set(StoryRevision._get_multi_value_fields()) |
              set(StoryRevision._get_regular_fields()))
    assert {name for name, _ in COPY_FIELDS} <= fields


@pytest.mark.django_db
def test_copied_revision_can_leave_out_the_details(story_with_details,
                                                   issue_revision):
    """Copying a sequence with the option leaves the details empty."""
    revision = StoryRevision.copied_revision(
      story_with_details, issue_revision.changeset,
      issue_revision=issue_revision, omit_fields=DETAILS)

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
      omit_fields=DETAILS)

    assert revision.characters == 'Blah Blah [Whatever]'
    _assert_details_left_out(revision)


@pytest.mark.django_db
def test_clone_revision_can_leave_out_the_details(story_with_details,
                                                  any_edit_story_rev):
    """Copying a revision with the option leaves the details empty."""
    changeset = any_edit_story_rev.changeset

    revision = StoryRevision.clone_revision(
      any_edit_story_rev, changeset,
      issue_revision=changeset.issuerevisions.get(), omit_fields=DETAILS)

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


def _text(html):
    """Return what a page says, on one line."""
    return ' '.join(strip_tags(html).split())


def _boxes(html):
    """Return the attributes and the label of each checkbox of a page."""
    return [({'name': ''.join(re.findall(r' name="([^"]+)"', tag)),
              'value': ''.join(re.findall(r' value="([^"]+)"', tag)),
              'all': ''.join(re.findall(r' data-copy-all="([^"]+)"', tag)),
              'checked': bool(re.search(r'\schecked\b', tag))},
             ' '.join(label.split()))
            for tag, label in re.findall(
              r'<label>\s*(<input type="checkbox"[^>]*>)([^<]*)</label>',
              html)]


def _ticks(response):
    """Return {name of the checkbox: ticked} of the page of one copy."""
    return {box['name']: box['checked']
            for box, _ in _boxes(response.content.decode())}


def _row_ticks(response, story):
    """Return {name: ticked} of the row of a sequence."""
    return {box['name'].removesuffix('_ids'): box['checked']
            for box, _ in _boxes(response.content.decode())
            if box['value'] == str(story.id)}


def _shown(response, story=None):
    """Return the fields that a page says it has a checkbox for."""
    name = 'copy_shown' if story is None else 'copy_shown_%d' % story.id
    found = re.findall(r'<input type="hidden" name="%s"\s+value="([^"]*)">'
                       % name, response.content.decode())
    assert len(found) < 2
    return found[0].split() if found else []


def _all_ticked(but=()):
    """Return what a page with every box ticked sends, but for some."""
    return dict({name: 'True' for name in BOXES if name not in but},
                confirm='Confirm Copy', copy_shown=' '.join(NAMES))


def _values(sequence):
    """Return the data of a sequence that a copy can leave out."""
    values = {name: getattr(sequence, name)
              for name in ['title_inferred', *NAMES]}
    values['story_arc'] = [arc.name for arc in sequence.story_arc.all()]
    keywords = (values['keywords'] if isinstance(sequence, StoryRevision)
                else sequence.display_keywords())
    values['keywords'] = {word.lower() for word in keywords.split('; ')
                          if word}
    return values


def _without(values, *names):
    """Return the data of a sequence with some of the fields empty."""
    values = dict(values)
    for name in names:
        values[name] = type(values[name])()
        if name == 'title':
            values['title_inferred'] = False
    return values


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


def _confirm_several(client, url, page, **more):
    """Post the page of several copies with the checkboxes in more."""
    return client.post(url, dict({
      'confirm_bulk_copy': '1', 'per_sequence_options': '1',
      'copy_batch': page.context['copy_batch']}, **more))


def _rows_shown(stories, *names):
    """Return what tells which checkboxes each row of a page has."""
    return {'copy_shown_%d' % story.id: ' '.join(names) for story in stories}


def _single_page(client, issue_revision, story):
    """Select a sequence and return the page that confirms its copy."""
    url = _selection_page(client, issue_revision, [story])
    response = client.post(url, {'select_object': 'Select',
                                 'object_choice': 'story_%d' % story.id})
    assert response.status_code == 200
    return response


def _same_change_page(client, revision):
    """Return the page that copies a sequence within its change."""
    changeset = revision.changeset
    response = client.get(
      reverse('copy_story_revision',
              kwargs={'issue_revision_id': changeset.issuerevisions.get().id,
                      'changeset_id': changeset.id}),
      {'copied_sequence_number': revision.sequence_number})
    assert response.status_code == 200
    return response


def _same_change_url(revision):
    """Return the address that the page of a copy in the change posts to."""
    return reverse('confirm_copy_story_revision', kwargs={
      'issue_revision_id': revision.changeset.issuerevisions.get().id,
      'story_revision_id': revision.id})


@pytest.fixture
def second_story(story_with_details):
    """Return another sequence of the same issue, with a first line."""
    return Story.objects.create(
      issue=story_with_details.issue, type=story_with_details.type,
      title='Second Story', sequence_number=1, first_line='Good morning.')


def _german_issue(issue):
    """Return a new issue like the given one, of a series in German."""
    series = Series.objects.get(id=issue.series_id)
    series.pk = None
    series.language = Language.objects.create(code='XZG', name='Test German')
    series.save()
    german = Issue.objects.get(id=issue.id)
    german.pk = None
    german.series = series
    german.save()
    return german


@pytest.fixture
def german_revision(issue_revision):
    """Return the revision of an issue of a series in German."""
    issue_revision.issue = _german_issue(issue_revision.issue)
    issue_revision.series = issue_revision.issue.series
    issue_revision.save()
    return issue_revision


@pytest.mark.django_db
def test_page_has_a_box_for_each_field_with_data(
  indexer_client, story_with_details, issue_revision):
    """The page says what is always copied and offers all the rest."""
    html = _single_page(indexer_client, issue_revision,
                        story_with_details).content.decode()

    assert [(box['name'], label) for box, label in _boxes(html)] == [
      *ADDED, *(('copy_' + name, label) for name, label in FIELDS)]
    assert '%s Also copy Credit' % ALWAYS in _text(html)
    assert _text(html).count('Always copied:') == 1
    assert ANOTHER_LANGUAGE not in _text(html)
    assert 'DOI' not in _text(html)


@pytest.mark.django_db
def test_page_of_the_same_change_has_the_same_boxes(
  indexer_client, story_with_details, any_edit_story_rev):
    """A copy within a change offers what the sequence has in the change."""
    StoryRevision.objects.filter(id=any_edit_story_rev.id).update(notes='')
    StoryCreditRevision.clone(
      story_with_details.credits.get(), any_edit_story_rev.changeset,
      fork=True, story_revision=any_edit_story_rev)

    response = _same_change_page(indexer_client, any_edit_story_rev)

    names = [name for name in NAMES if name != 'notes']
    assert _shown(response) == names
    assert _ticks(response) == {name: ticked
                                for name, ticked in FIRST_TICKS.items()
                                if name != 'copy_notes'}
    assert ALWAYS in _text(response.content.decode())


@pytest.mark.django_db
@pytest.mark.parametrize('deleted', [False, True])
def test_box_of_the_same_change_follows_the_groups_of_the_change(
  indexer_client, any_edit_story_rev, any_language, deleted):
    """A group added in the change can be copied, a removed one cannot."""
    StoryRevision.objects.filter(id=any_edit_story_rev.id).update(
      characters='')
    StoryGroupRevision.objects.create(
      changeset=any_edit_story_rev.changeset, deleted=deleted, notes='',
      story_revision=any_edit_story_rev,
      group_name=new(Group, 'Some Group', any_language).official_name())

    response = _same_change_page(indexer_client, any_edit_story_rev)

    assert ('copy_characters' in _ticks(response)) is not deleted


@pytest.mark.django_db
def test_sequence_without_other_data_has_only_the_fixed_line(
  indexer_client, bare_story, issue_revision):
    """Without anything to choose the page shows no empty frame."""
    response = _single_page(indexer_client, issue_revision, bare_story)

    html = response.content.decode()
    assert ALWAYS in _text(html)
    assert _boxes(html) == []
    assert 'Also copy' not in html
    assert 'copy_shown' not in html


def _credit_type(name):
    """Return the type of a credit, with the id the code knows it by."""
    return CreditType.objects.get_or_create(
      id=CREDIT_TYPES[name],
      defaults={'name': name, 'sort_code': CREDIT_TYPES[name]})[0]


def _add_credit_text(story):
    """Give the sequence a credit that has no qualifier."""
    add_credit(story)


def _add_deleted_qualifier(story):
    """Give the sequence a deleted credit that has a qualifier."""
    add_credit(story)
    story.credits.update(credited_as='T. C.', deleted=True)


def _add_qualifier(story):
    """Give the sequence a credit with one qualifier."""
    add_credit(story)
    story.credits.update(credited_as='T. C.')


def _add_characters_text(story):
    """Give the sequence characters that are typed as text."""
    Story.objects.filter(id=story.id).update(characters='Some Hero')


def _add_linked_character(story):
    """Give the sequence a linked character."""
    StoryCharacter.objects.create(
      story=story, character=add_character(story.issue.series.language),
      notes='')


def _add_deleted_character(story):
    """Give the sequence a linked character that is deleted."""
    _add_linked_character(story)
    story.appearing_characters.update(deleted=True)


def _add_group(story):
    """Give the sequence a linked group."""
    group = new(Group, 'Some Group', story.issue.series.language)
    StoryGroup.objects.create(story=story, notes='',
                              group_name=group.official_name())


@pytest.mark.django_db
@pytest.mark.parametrize('add, names', [
  (_add_credit_text, []), (_add_deleted_qualifier, []),
  (_add_qualifier, ['copy_credit_info']),
  (_add_characters_text, ['copy_characters']),
  (_add_linked_character, ['copy_characters']),
  (_add_deleted_character, []),
  (_add_group, ['copy_characters'])])
@pytest.mark.parametrize('several', [False, True])
def test_box_of_credits_and_characters_needs_something_to_copy(
  indexer_client, bare_story, issue_revision, add, names, several):
    """The two boxes show only for data that their tick would copy."""
    add(bare_story)

    if several:
        url = _selection_page(indexer_client, issue_revision, [bare_story])
        page = _select_several(indexer_client, url, [bare_story])
        ticks = _row_ticks(page, bare_story)
    else:
        ticks = _ticks(_single_page(indexer_client, issue_revision,
                                    bare_story))

    assert ticks == dict.fromkeys(names, False)


@pytest.mark.django_db
@pytest.mark.parametrize('qualifier', [
  {'is_credited': True}, {'credited_as': 'T. C.'}, {'is_signed': True},
  {'signed_as': 'T. C.'}, {'signature': 'T. C.'}, {'credit_name': 'plot'}])
@pytest.mark.parametrize('credit_type', ['script', 'letters'])
def test_each_qualifier_alone_has_the_box_and_is_copied(
  indexer_client, bare_story, issue_revision, qualifier, credit_type):
    """One value on one credit is enough, letters too in one language."""
    creator = add_credit(bare_story).creator
    qualifier = dict(qualifier, credit_type=_credit_type(credit_type))
    if 'signature' in qualifier:
        qualifier['signature'] = CreatorSignature.objects.create(
          name=qualifier['signature'], creator=creator, notes='')
    bare_story.credits.update(**qualifier)

    page = _single_page(indexer_client, issue_revision, bare_story)
    assert _ticks(page) == {'copy_credit_info': False}

    indexer_client.post(_confirm_copy_url(issue_revision, bare_story),
                        _all_ticked())
    revision = _new_revision(issue_revision.changeset)
    credit = revision.story_credit_revisions.get()
    assert {name: getattr(credit, name) for name in qualifier} == qualifier


@pytest.mark.django_db
def test_single_copy_page_opens_with_the_ticks_of_a_plain_copy(
  indexer_client, story_with_details, issue_revision):
    """The page that follows the selection leaves out only what it adds."""
    response = _single_page(indexer_client, issue_revision,
                            story_with_details)

    assert _ticks(response) == FIRST_TICKS
    assert _shown(response) == NAMES


@pytest.mark.django_db
def test_plain_confirm_copies_what_it_always_copied(
  indexer_client, story_with_details, issue_revision):
    """Who only confirms the page gets all fields, and no qualifiers."""
    page = _single_page(indexer_client, issue_revision, story_with_details)

    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      dict({name: 'True' for name, tick in _ticks(page).items() if tick},
           confirm='Confirm Copy', copy_shown=' '.join(_shown(page))))

    assert response.status_code == 302
    revision = _new_revision(issue_revision.changeset)
    assert _values(revision) == _values(story_with_details)
    _assert_job_kept(revision)
    assert revision.characters == ''
    credit = revision.story_credit_revisions.get()
    assert not credit.is_signed
    assert credit.signed_as == ''


@pytest.mark.django_db
def test_added_ticks_copy_qualifiers_and_characters(
  indexer_client, story_with_details, issue_revision):
    """The two boxes that open without a tick add their data."""
    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details), _all_ticked())

    assert response.status_code == 302
    revision = _new_revision(issue_revision.changeset)
    assert revision.characters == 'Blah Blah [Whatever]'
    credit = revision.story_credit_revisions.get()
    assert credit.is_signed
    assert credit.signed_as == 'T. C.'


@pytest.mark.django_db
@pytest.mark.parametrize('name', NAMES)
def test_copy_leaves_out_only_the_field_without_tick(
  indexer_client, story_with_details, issue_revision, name):
    """Each box governs its own field, the title also "unofficial"."""
    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      _all_ticked(but=['copy_' + name]))

    assert response.status_code == 302
    source = _values(story_with_details)
    assert source != _without(source, name)
    revision = _new_revision(issue_revision.changeset)
    assert _values(revision) == _without(source, name)
    assert revision.universe.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize('name', NAMES)
def test_copy_in_the_same_change_leaves_out_only_the_field_without_tick(
  indexer_client, story_with_details, any_edit_story_rev, name):
    """Each box governs its own field in a copy within a change too."""
    response = indexer_client.post(_same_change_url(any_edit_story_rev),
                                   _all_ticked(but=['copy_' + name]))

    assert response.status_code == 302
    source = _values(any_edit_story_rev)
    assert source != _without(source, name)
    revision = _new_revision(any_edit_story_rev.changeset, any_edit_story_rev)
    assert _values(revision) == _without(source, name)


@pytest.mark.django_db
def test_copy_without_the_list_of_boxes_leaves_out_nothing(
  indexer_client, story_with_details, issue_revision):
    """A page opened before the boxes existed copies as it did then."""
    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      {'confirm': 'Confirm Copy'})

    assert response.status_code == 302
    revision = _new_revision(issue_revision.changeset)
    assert _values(revision) == _values(story_with_details)
    assert revision.characters == ''


@pytest.mark.django_db
def test_copy_in_the_same_change_without_the_list_leaves_out_nothing(
  indexer_client, story_with_details, any_edit_story_rev):
    """A post without boxes keeps all, also the keywords."""
    response = indexer_client.post(_same_change_url(any_edit_story_rev),
                                   {'confirm': 'Confirm Copy'})

    assert response.status_code == 302
    revision = _new_revision(any_edit_story_rev.changeset, any_edit_story_rev)
    assert _values(revision) == _values(any_edit_story_rev)
    _assert_job_kept(revision)
    assert revision.characters == ''


@pytest.mark.django_db
def test_only_a_field_that_had_a_box_is_left_out(
  indexer_client, story_with_details, issue_revision):
    """Data that came after the display is copied, other names do nothing."""
    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      {'confirm': 'Confirm Copy', 'copy_shown': 'title genre no_such_field'})

    assert response.status_code == 302
    revision = _new_revision(issue_revision.changeset)
    assert _values(revision) == _without(_values(story_with_details), 'title')
    assert revision.genre == 'something contentious'


@pytest.fixture
def foreign_story(story_with_details, any_language, german_revision):
    """Return a sequence with all that a copy into German changes."""
    german = german_revision.series.language
    story = story_with_details
    logo = FeatureLogo.objects.create(name='Logo', sort_name='Logo', notes='')
    story.feature_logo.add(logo)
    known = add_feature(any_language, 'Known Feature')
    translate_feature(known, add_feature(german, 'Bekannt'))
    story.feature_name.add(known, add_feature(any_language, 'Unknown'))
    for model, rows, field in (
      (Character, StoryCharacter, 'character'),
      (Group, StoryGroup, 'group_name')):
        source = new(model, 'Known', any_language)
        relate(source, new(model, 'Bekannt', german), TRANSLATION)
        for item in (source, new(model, 'Unknown', any_language)):
            rows.objects.create(story=story, notes='',
                                **{field: item.official_name()})
    return story


@pytest.mark.django_db
def test_page_for_another_language_says_what_is_not_copied(
  indexer_client, foreign_story, german_revision):
    """No box promises a field that such a copy always empties."""
    response = _single_page(indexer_client, german_revision, foreign_story)

    text = _text(response.content.decode())
    assert '%s %s Also copy' % (ALWAYS_IN_ANOTHER_LANGUAGE,
                                ANOTHER_LANGUAGE) in text
    assert _shown(response) == ['job_number', 'keywords', 'synopsis',
                                'reprint_notes', 'notes']
    assert not {'copy_title', 'copy_first_line',
                'copy_story_arc'} & set(_ticks(response))


@pytest.mark.django_db
def test_copy_to_another_language_does_what_its_page_says(
  indexer_client, foreign_story, german_revision):
    """Each thing the page names is missing, translated, or kept as text."""
    response = indexer_client.post(
      _confirm_copy_url(german_revision, foreign_story), _all_ticked())

    assert response.status_code == 302
    revision = _new_revision(german_revision.changeset)
    assert _values(revision) == _without(
      _values(foreign_story), 'title', 'first_line', 'story_arc')
    assert not revision.feature_logo.exists()
    assert revision.letters == '?'
    assert [name.name for name in revision.feature_name.all()] == ['Bekannt']
    assert revision.feature == 'Test Feature'
    assert [appearance.character.name for appearance
            in revision.story_character_revisions.all()] == ['Bekannt']
    assert revision.characters == 'Unknown; Blah Blah [Whatever]'
    assert [group.group_name.name for group
            in revision.story_group_revisions.all()] == ['Bekannt']


@pytest.mark.django_db
def test_qualifier_of_letters_has_no_box_in_another_language(
  indexer_client, foreign_story, german_revision):
    """The credit is not copied there, so its qualifier is not either."""
    foreign_story.credits.update(credit_type=_credit_type('letters'))

    response = _single_page(indexer_client, german_revision, foreign_story)
    assert 'copy_credit_info' not in _ticks(response)
    assert 'copy_characters' in _ticks(response)

    indexer_client.post(_confirm_copy_url(german_revision, foreign_story),
                        _all_ticked())
    revision = _new_revision(german_revision.changeset)
    assert not revision.story_credit_revisions.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('cleared', [
  [], ['copy_title'], ['copy_notes', 'copy_credit_info'],
  ['copy_characters', *('copy_' + name for name in NAMES)]])
def test_choice_survives_the_review_of_a_cover_copy(
  indexer_client, story_with_details, issue_revision, cleared):
    """The page that reviews a cover copy keeps what the indexer chose."""
    story_with_details.type = StoryType.objects.get(name='cover')
    story_with_details.save()

    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      _all_ticked(but=cleared))

    assert response.status_code == 200
    assert response.context['copy_plan_changed']
    assert _ticks(response) == {name: name not in cleared for name in BOXES}
    assert not issue_revision.changeset.storyrevisions.exists()


@pytest.mark.django_db
def test_box_that_appears_in_the_review_opens_as_the_first_time(
  indexer_client, story_with_details, issue_revision):
    """Data added after the first display has a box in its usual state."""
    story_with_details.type = StoryType.objects.get(name='cover')
    story_with_details.save()

    response = indexer_client.post(
      _confirm_copy_url(issue_revision, story_with_details),
      {'confirm': 'Confirm Copy', 'copy_shown': 'title'})

    assert _ticks(response) == dict(FIRST_TICKS, copy_title=False)


@pytest.mark.django_db
def test_several_copies_follow_the_ticks_of_their_row(
  indexer_client, story_with_details, second_story, issue_revision):
    """Each row has its own boxes, and only its own choice counts."""
    stories = [story_with_details, second_story]
    url = _selection_page(indexer_client, issue_revision, stories)
    page = _select_several(indexer_client, url, stories)
    assert _row_ticks(page, story_with_details) == FIRST_TICKS
    assert _shown(page, story_with_details) == NAMES
    assert _row_ticks(page, second_story) == {'copy_title': True,
                                              'copy_first_line': True}
    assert _shown(page, second_story) == ['title', 'first_line']

    first, second = [str(story.id) for story in stories]
    response = _confirm_several(
      indexer_client, url, page, copy_title_ids=[first],
      copy_first_line_ids=[second], copy_synopsis_ids=[first],
      copy_characters_ids=[first],
      **{'copy_shown_' + first: 'title first_line synopsis notes',
         'copy_shown_' + second: 'title first_line'})

    assert response.status_code == 302
    copies = issue_revision.changeset.storyrevisions
    revision = copies.get(title='Test Story Title')
    assert _values(revision) == _without(_values(story_with_details),
                                         'first_line', 'notes')
    assert revision.characters == 'Blah Blah [Whatever]'
    assert copies.get(title='').first_line == 'Good morning.'


@pytest.mark.django_db
@pytest.mark.parametrize('per_sequence', [True, False])
def test_several_copies_without_the_lists_leave_out_nothing(
  indexer_client, story_with_details, second_story, issue_revision,
  per_sequence):
    """A page of several copies from before the boxes copies as then."""
    stories = [story_with_details, second_story]
    url = _selection_page(indexer_client, issue_revision, stories)
    page = _select_several(indexer_client, url, stories)
    data = {'confirm_bulk_copy': '1',
            'copy_batch': page.context['copy_batch']}
    if per_sequence:
        data['per_sequence_options'] = '1'

    response = indexer_client.post(url, data)

    assert response.status_code == 302
    copies = issue_revision.changeset.storyrevisions
    for story in stories:
        assert _values(copies.get(title=story.title)) == _values(story)


@pytest.mark.django_db
@pytest.mark.parametrize('several', [False, True])
def test_box_for_all_needs_several_sequences_and_the_data(
  indexer_client, story_with_details, second_story, issue_revision, several):
    """There is a box for all for each box that at least one row has."""
    stories = [second_story] + [story_with_details] * several
    url = _selection_page(indexer_client, issue_revision, stories)

    html = _select_several(indexer_client, url, stories).content.decode()

    names = [name + '_ids' for name in BOXES] if several else []
    assert [box['all'] for box, _ in _boxes(html) if box['all']] == names
    assert ('Options for All Sequences' in html) is several
    assert _text(html).count('Always copied:') == 1
    assert ('%s Options for All Sequences Also copy, for all sequences:'
            % ALWAYS in _text(html)) is several


@pytest.mark.django_db
@pytest.mark.parametrize('same_language', [True, False])
def test_rows_of_another_language_say_so_themselves(
  indexer_client, story_with_details, second_story, german_revision,
  same_language):
    """The line at the top holds for the rows, the paragraph for its row."""
    if same_language:
        second_story.issue = german_revision.issue
        second_story.save()
    stories = [story_with_details, second_story]
    url = _selection_page(indexer_client, german_revision, stories)

    page = _select_several(indexer_client, url, stories)

    text = _text(page.content.decode())
    assert (ALWAYS in text) is same_language
    assert (ALWAYS_IN_ANOTHER_LANGUAGE in text) is not same_language
    assert text.count(ANOTHER_LANGUAGE) == (1 if same_language else 2)
    assert 'copy_title' not in _row_ticks(page, story_with_details)
    assert ('copy_title' in _row_ticks(page, second_story)) is same_language


@pytest.mark.django_db
@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_box_for_all_sequences_drives_the_box_of_each_row(
  indexer_client, story_with_details, second_story, issue_revision):
    """The box for all follows the rows and changes those of its field."""
    second_story.notes = 'Some notes'
    second_story.save()
    stories = [story_with_details, second_story]
    url = _selection_page(indexer_client, issue_revision, stories)
    html = _select_several(indexer_client, url, stories).content.decode()
    script = re.search(r'<script>(\s*const copyForm.*?)</script>', html, re.S)

    run = subprocess.run(
      [NODE, '-e', BOX_FOR_ALL_CHECK], capture_output=True, text=True,
      input=json.dumps({'boxes': [box for box, _ in _boxes(html)],
                        'script': script.group(1)}))

    assert run.returncode == 0, run.stderr
    notes = [True, [True, True]]
    assert json.loads(run.stdout) == [
      [[True, [True, True]], notes], [[False, [False, True]], notes],
      [[True, [True, True]], notes], [[False, [False, False]], notes]]


@pytest.mark.django_db
def test_rows_keep_their_ticks_when_the_main_cover_is_chosen(
  indexer_client, story_with_details, second_story, issue_revision):
    """The page after the choice shows what the indexer chose before."""
    cover = StoryType.objects.get(name='cover')
    stories = [story_with_details, second_story]
    for story in stories:
        story.type = cover
        story.save()
    url = _selection_page(indexer_client, issue_revision, stories)
    page = _select_several(indexer_client, url, stories)
    assert page.context['needs_main_cover']
    assert _row_ticks(page, story_with_details) == FIRST_TICKS

    page = _confirm_several(
      indexer_client, url, page, main_cover=str(second_story.id),
      copy_title_ids=[str(second_story.id)],
      copy_characters_ids=[str(story_with_details.id)],
      **_rows_shown(stories, 'title', 'first_line'))

    assert page.status_code == 200
    assert not page.context['needs_main_cover']
    assert _row_ticks(page, story_with_details) == dict(
      FIRST_TICKS, copy_characters=True, copy_title=False,
      copy_first_line=False)
    assert _row_ticks(page, second_story) == {'copy_title': True,
                                              'copy_first_line': False}


@pytest.mark.django_db
def test_rows_keep_their_ticks_when_the_destination_changed(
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

    page = _confirm_several(
      indexer_client, url, page, copy_title_ids=[str(second_story.id)],
      **_rows_shown(stories, 'title'))

    assert page.status_code == 200
    assert page.context['copy_plan_changed']
    assert _row_ticks(page, story_with_details) == dict(FIRST_TICKS,
                                                        copy_title=False)
    assert _row_ticks(page, second_story) == {'copy_title': True,
                                              'copy_first_line': True}


@pytest.mark.django_db
def test_queries_do_not_grow_with_the_number_of_sequences(
  indexer_client, any_indexer, story_with_details, issue_revision):
    """What the page needs to know of the rows is read for all at once."""
    any_indexer.indexer.cache_size = 6
    any_indexer.indexer.save()
    stories = [story_with_details]
    for number in range(2, 7):
        story = Story.objects.create(
          issue=story_with_details.issue, type=story_with_details.type,
          title='Story %d' % number, sequence_number=number)
        story.keywords.add('word %d' % number)
        story.story_arc.set(story_with_details.story_arc.all())
        _add_group(story)
        stories.append(story)
    counts = []
    for chosen in (stories[:2], stories):
        url = _selection_page(indexer_client, issue_revision, chosen)
        # the page itself also reads what the preview of each row shows
        with mock.patch('apps.oi.views.oi_render',
                        return_value=HttpResponse()) as render, \
                CaptureQueriesContext(connection) as queries:
            _select_several(indexer_client, url, chosen)
        assert len(render.call_args.args[2]['preview_rows']) == len(chosen)
        counts.append(len(queries))

    assert counts[0] == counts[1]


@pytest.fixture
def matching(indexer_client, any_indexer, story_with_details,
             any_added_variant):
    """Return the function that asks for the sequence a reprint link lacks."""
    base = Issue.objects.get(id=any_added_variant.variant_of_id)
    story = story_with_details
    story.issue = any_added_variant
    story.save()
    changeset = reserve(base, any_indexer)
    # the change starts without a sequence of its own
    changeset.storyrevisions.all().delete()
    link = link_to_issue(story, base, changeset)

    def ask(route, data=None):
        """Open the page, or post it, or press a button without a page."""
        if data is None:
            response = request_sequence(indexer_client, route, link, story,
                                        base)
        else:
            response = indexer_client.post(
              reverse('create_matching_sequence', kwargs={
                'reprint_revision_id': link.id, 'story_id': story.id,
                'issue_id': base.id}), data)
        return response, changeset.storyrevisions.first()
    return ask


@pytest.mark.django_db
def test_matching_page_opens_with_the_characters_ticked(matching):
    """This page has the same boxes and copies the characters too."""
    page, revision = matching('confirm')

    html = page.content.decode()
    assert '%s Also copy Credit' % ALWAYS in _text(html)
    assert _shown(page) == NAMES
    assert _ticks(page) == dict(FIRST_TICKS, copy_characters=True)
    assert revision is None


@pytest.mark.django_db
def test_matching_page_for_another_language_says_what_is_not_copied(
  matching, story_with_details):
    """The language of the issue that gets the sequence is what counts."""
    story_with_details.issue = _german_issue(story_with_details.issue)
    story_with_details.save()

    page, _ = matching('confirm')

    assert ('%s %s Also copy' % (ALWAYS_IN_ANOTHER_LANGUAGE, ANOTHER_LANGUAGE)
            in _text(page.content.decode()))
    assert _shown(page) == ['job_number', 'keywords', 'synopsis',
                            'reprint_notes', 'notes']


@pytest.mark.django_db
def test_matching_sequence_follows_the_ticks(matching, story_with_details):
    """Only the field without its tick is missing in the new sequence."""
    response, revision = matching(
      'create', _all_ticked(but=['copy_title', 'copy_characters']))

    assert response.status_code == 302
    assert _values(revision) == _without(_values(story_with_details), 'title')
    assert revision.characters == ''
    assert revision.story_credit_revisions.get().is_signed


@pytest.mark.django_db
@pytest.mark.parametrize('route, characters, signed', [
  ('create', '', False), ('edit', 'Blah Blah [Whatever]', False),
  ('edit_qualifier', 'Blah Blah [Whatever]', True)])
def test_matching_sequence_without_boxes_leaves_out_nothing(
  matching, story_with_details, route, characters, signed):
    """An old page, and the buttons that have none, copy all fields."""
    response, revision = matching(route)

    assert response.status_code == 302
    assert _values(revision) == _values(story_with_details)
    assert revision.characters == characters
    assert revision.story_credit_revisions.get().is_signed is signed
