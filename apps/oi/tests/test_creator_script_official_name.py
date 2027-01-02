# -*- coding: utf-8 -*-
"""Tests of the box "Official Name for Script" of the creator names.

Beside the one official name, a creator has an official name per script,
for example for Japanese, Cyrillic, Latin (the maintainer on PR #1293:
"We add in addition to the official name a corresponding official name
per script, e.g. for Japanese, Cyrillic, Latin"; issue #1240). An editor
marks it in the names of the creator edit page, and the change goes
through the queue. The rules, from the S1039 design:
- the box sits right after the script select of a name row;
- it cannot be marked on a name in the script of the official name;
- at most one name per script is marked;
- it cannot be marked on a ghost, house, joint, studio or misspelled
  name, unless the official name has the same type;
- the form marks no name by itself: without a mark a name of the type of
  the official name counts, else a Common Alternative Name (wiki page
  Creator_Names), else another name, of several the one of the lowest id
  (issue #1240), and a pen name only if the official name is one (wiki
  page Name_Type), so a mark is always the choice of an editor and counts
  as any other field.
The forms are sent as the pages render them, with only what a user types
or ticks; the official name is ticked by hand in every POST.
"""

import html
import re

import pytest

from django.core.management import call_command
from django.urls import reverse

from apps.gcd.models import Creator, CreatorNameDetail, NameType
from apps.gcd.models.creator import NAME_TYPES
from apps.gcd.tests.test_creator_script_names import _credit, _story
from apps.oi import states
from apps.oi.models import (Changeset, CreatorNameDetailRevision,
                            CreatorRevision, CTYPES)
from apps.oi.tests.test_add_official_name import form_errors, rendered_form
from apps.oi.tests.test_compare_added_row import (
    _approve, _compare, _reserve)
from apps.stddata.models import Date, Script

LABEL = 'Official Name for Script'
HELP_TEXT = ("The name shown for the creator in this script, when the "
             "official name is in another script. At most one name per "
             "script. Without a mark, a name of the type of the official "
             "name counts, else a Common Alternative Name, else another "
             "name; if several fit, the site takes one of them, so mark "
             "the right one. A pen name without a mark counts only if the "
             "official name is a pen name. Not for ghost, house, joint, "
             "studio and misspelled names, unless the official name has "
             "the same type.")
SAME_SCRIPT = ("'Official Name for Script' cannot be marked on a name in "
               "the script of the official name.")
ONE_PER_SCRIPT = ("Only one name per script can be marked with 'Official "
                  "Name for Script'.")
OTHER_NAME = ("'Official Name for Script' cannot be marked on a ghost, "
              "house, joint, studio or misspelled name, unless the official "
              "name has the same type.")
BOX = 'is_script_official_name'

pytestmark = pytest.mark.django_db

OFFICIAL = 'Some Writer'
CYRILLIC = 'Некий Автор'
CYRILLIC_OTHER = 'Другой Автор'
JAPANESE = '漫画家'


@pytest.fixture
def logged_in_indexer(client, any_indexer):
    """
    The indexer, logged in, who adds and edits the creators; as superuser
    it passes the permission checks of the OI views (as the fixture of
    test_compare_added_row.py).
    """
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture
def scripts():
    """The scripts of the site, with the ids its fixture gives them
    (Latn 37, Cyrl 14, Jpan 31), so the script selects offer them."""
    call_command('loaddata', 'script', verbosity=0)


def _script(code):
    """Return the script with the ISO 15924 code."""
    return Script.objects.get(code=code)


def _prefix(data):
    """Return the prefix of the names formset in the data of a page."""
    names = [name for name in data
             if name.endswith('-0-name') and 'external_link' not in name]
    assert len(names) == 1, names
    return names[0][:-len('-0-name')]


def _blank_row(data, prefix):
    """Return the fields of the last row of the names formset, the empty
    row the page renders for one more name, without its row number."""
    row = '%s-%d-' % (prefix, int(data['%s-TOTAL_FORMS' % prefix]) - 1)
    return {name[len(row):]: value for name, value in data.items()
            if name.startswith(row)}


def _add_row(data, prefix, blank, name, script, marked=False):
    """Add a name row as 'Add Another' does, from the empty row blank,
    with the name typed, its script picked and the box as given."""
    total = '%s-TOTAL_FORMS' % prefix
    row = int(data[total])
    data[total] = str(row + 1)
    for field, value in blank.items():
        if field not in ('id', 'DELETE', 'is_official_name', BOX):
            data['%s-%d-%s' % (prefix, row, field)] = value
    data['%s-%d-id' % (prefix, row)] = ''
    data['%s-%d-name' % (prefix, row)] = name
    data['%s-%d-sort_name' % (prefix, row)] = name
    data['%s-%d-in_script' % (prefix, row)] = str(_script(script).id)
    if marked:
        data['%s-%d-%s' % (prefix, row, BOX)] = 'on'


def _row_of(data, prefix, name):
    """Return the row number of the name in the names formset."""
    rows = [int(field.split('-')[-2]) for field, value in data.items()
            if field.startswith(prefix + '-') and field.endswith('-name')
            and value == name]
    assert len(rows) == 1, rows
    return rows[0]


def _tick(data, prefix, name, field=BOX):
    """Tick the box field of the row of the name."""
    data['%s-%d-%s' % (prefix, _row_of(data, prefix, name), field)] = 'on'


def _add_page(client, names):
    """
    Return the POST of the add creator page as rendered, with the
    official name OFFICIAL typed in the first row and ticked by hand, and
    the other names in rows added with 'Add Another', each a tuple
    (name, script code, box ticked).
    """
    data = rendered_form(client.get(reverse('add_creator')))
    prefix = _prefix(data)
    blank = _blank_row(data, prefix)
    data['%s-0-name' % prefix] = OFFICIAL
    data['%s-0-sort_name' % prefix] = 'Writer, Some'
    data['%s-0-in_script' % prefix] = str(_script('Latn').id)
    data['%s-0-is_official_name' % prefix] = 'on'
    data.pop('%s-0-%s' % (prefix, BOX), None)
    for name, script, marked in names:
        _add_row(data, prefix, blank, name, script, marked)
    data['add'] = 'Submit'
    return data, prefix


def _added_names():
    """Return the box of each name revision, by name."""
    return {revision.name: revision.is_script_official_name
            for revision in CreatorNameDetailRevision.objects.all()}


def _non_form_errors(response):
    """Return the errors of the names formset as a whole, as shown."""
    return list(response.context['creator_names_formset'].non_form_errors())


def test_the_box_follows_the_script_select_on_the_add_page(
        scripts, client, logged_in_indexer):
    """The row of a name has the box, with its label and help text, right
    after the script select, and the box is not ticked on the page."""
    response = client.get(reverse('add_creator'))
    content = response.content.decode()
    prefix = _prefix(rendered_form(response))

    select = content.index('name="%s-0-in_script"' % prefix)
    assert 'name="%s-0-%s"' % (prefix, BOX) in content
    box = content.index('name="%s-0-%s"' % (prefix, BOX))
    assert select < box
    assert 'name="%s-0-' % prefix not in content[
        content.index('</select>', select):box]
    label = re.search(r'<label for="id_%s-0-%s"[^>]*>(.*?)</label>'
                      % (prefix, BOX), content, re.S)
    assert label and LABEL in label.group(1)
    assert HELP_TEXT in html.unescape(content)
    # the types that names_creator_itself leaves out
    assert all(name_type in HELP_TEXT for name_type in NAME_TYPES)
    assert '%s-0-%s' % (prefix, BOX) not in rendered_form(response)


@pytest.mark.parametrize('names, ticked, message', [
    ([('Pen Example', 'Latn', True)], (), SAME_SCRIPT),
    ([], (OFFICIAL,), SAME_SCRIPT),
    ([(CYRILLIC, 'Cyrl', True), (CYRILLIC_OTHER, 'Cyrl', True)], (),
     ONE_PER_SCRIPT),
])
def test_a_wrong_box_refuses_the_new_creator(
        scripts, client, logged_in_indexer, names, ticked, message):
    """
    A box on a name in the script of the official name (another Latin
    name, or the official name itself), or on two names of one script,
    is refused with its message, and nothing is saved.
    """
    data, prefix = _add_page(client, names)
    for name in ticked:
        _tick(data, prefix, name)

    response = client.post(reverse('add_creator'), data)

    assert response.status_code == 200
    assert _non_form_errors(response) == [message]
    assert message in html.unescape(response.content.decode())
    assert not CreatorRevision.objects.exists()
    assert not CreatorNameDetailRevision.objects.exists()


def _row_errors(response):
    """Return the errors of the rows of the names formset that have one."""
    return [errors for errors in response.context[
        'creator_names_formset'].errors if errors]


@pytest.mark.parametrize('row, field', [
    (0, 'in_script'), (1, 'in_script'), (1, 'name')])
def test_a_row_without_its_script_or_name_shows_its_own_error_alone(
        scripts, client, logged_in_indexer, row, field):
    """
    A creator sent with the official name (row 0) or a ticked Cyrillic
    name (row 1) without its script, or that name without its text, is
    shown again with "This field is required." on that row and nothing on
    the boxes, though another Cyrillic name is ticked too; nothing is
    saved.
    """
    data, prefix = _add_page(client, [(CYRILLIC, 'Cyrl', True),
                                      (CYRILLIC_OTHER, 'Cyrl', True)])
    if row == 0:
        # one ticked name, so that the row alone is wrong
        data.pop('%s-%d-%s' % (prefix, _row_of(data, prefix,
                                               CYRILLIC_OTHER), BOX))
        data['%s-0-%s' % (prefix, field)] = ''
    else:
        data['%s-%d-%s' % (prefix, _row_of(data, prefix, CYRILLIC),
                           field)] = ''

    response = client.post(reverse('add_creator'), data)

    assert response.status_code == 200
    assert _row_errors(response) == [{field: ['This field is required.']}]
    assert _non_form_errors(response) == []
    assert not CreatorRevision.objects.exists()


def test_the_only_added_name_of_each_script_is_not_marked(
        scripts, client, logged_in_indexer):
    """A new creator with one Cyrillic and one Japanese name, neither
    ticked, is saved with no mark, and after approval each is the official
    name of its script all the same."""
    data, _ = _add_page(client, [(CYRILLIC, 'Cyrl', False),
                                 (JAPANESE, 'Jpan', False)])

    response = client.post(reverse('add_creator'), data)

    assert response.status_code == 302, form_errors(response)
    assert _added_names() == {OFFICIAL: False, CYRILLIC: False,
                              JAPANESE: False}
    # the page submitted the change
    changeset = Changeset.objects.get()
    changeset.assign(approver=logged_in_indexer, notes='')
    Changeset.objects.get(id=changeset.id).approve(notes='')
    creator = Creator.objects.get(gcd_official_name=OFFICIAL)
    for code, name in (('Cyrl', CYRILLIC), ('Jpan', JAPANESE)):
        assert creator.script_official_name(_script(code).id).name == name


def _set_type(data, prefix, name, name_type):
    """Pick the type, a key of NAME_TYPES, in the row of the name."""
    type_id = NAME_TYPES[name_type]
    NameType.objects.get_or_create(id=type_id,
                                   defaults={'type': name_type})
    data['%s-%d-type' % (prefix, _row_of(data, prefix, name))] = str(type_id)


@pytest.mark.parametrize('name_type', NAME_TYPES)
@pytest.mark.parametrize('same_type', [False, True])
def test_a_box_on_the_name_of_somebody_else_refuses_the_new_creator(
        scripts, client, logged_in_indexer, name_type, same_type):
    """
    The box on a ghost, house, joint, studio or misspelled Cyrillic name
    is refused with its message and nothing is saved; beside an official
    name of the same type it is saved marked. Source: the wiki page
    Name_Type, a studio name is the "name of shop or studio worked for",
    a ghost name the "name of a creator ghosted for".
    """
    data, prefix = _add_page(client, [(CYRILLIC, 'Cyrl', True)])
    _set_type(data, prefix, CYRILLIC, name_type)
    if same_type:
        _set_type(data, prefix, OFFICIAL, name_type)

    response = client.post(reverse('add_creator'), data)

    if same_type:
        assert response.status_code == 302, form_errors(response)
        assert _added_names() == {OFFICIAL: False, CYRILLIC: True}
    else:
        assert response.status_code == 200
        assert _non_form_errors(response) == [OTHER_NAME]
        assert OTHER_NAME in html.unescape(response.content.decode())
        assert not CreatorNameDetailRevision.objects.exists()


@pytest.mark.parametrize('official_type', [None, 'joint'])
def test_a_marked_name_in_an_edit_cannot_become_one_of_somebody_else(
        scripts, client, logged_in_indexer, official_type):
    """A creator whose Cyrillic name is marked, edited so that this name
    is a studio name and the official name has no type or another one:
    refused with the message, no revision altered."""
    creator = _approved_creator(logged_in_indexer,
                                [(CYRILLIC, 'Cyrl', True)])
    changeset, data = _edit_page(client, creator)
    prefix = _prefix(data)
    _set_type(data, prefix, CYRILLIC, 'studio')
    if official_type:
        _set_type(data, prefix, OFFICIAL, official_type)

    response = _save(client, changeset, data)

    assert response.status_code == 200
    assert _non_form_errors(response) == [OTHER_NAME]
    assert not changeset.creatornamedetailrevisions.exclude(
        type=None).exists()


def _shown_credit(client, story):
    """Return the pencils credit of the issue page of the story, as HTML,
    to a reader of English."""
    response = client.get(reverse('show_issue', args=[story.issue.pk]),
                          HTTP_ACCEPT_LANGUAGE='en')
    [credit] = re.findall(r'Pencils:.*?<td><div[^>]*><div>(.*?)</div>',
                          response.content.decode(), re.S)
    return credit


def test_a_second_name_changes_no_credit(scripts, client,
                                         logged_in_indexer):
    """The credit set to the only Cyrillic name of a creator reads the same
    on the issue page before and after an editor adds a second Cyrillic
    name, without the box, through the queue."""
    creator = _approved_creator(logged_in_indexer,
                                [(CYRILLIC, 'Cyrl', False)])
    story = _story()
    _credit(creator.creator_names.get(name=CYRILLIC), story)
    before = _shown_credit(client, story)
    assert '%s [%s]</a>' % (CYRILLIC, OFFICIAL) in before
    changeset, data = _edit_page(client, creator)
    prefix = _prefix(data)
    _add_row(data, prefix, _blank_row(data, prefix), CYRILLIC_OTHER, 'Cyrl')

    response = _save(client, changeset, data)
    assert response.status_code == 302, form_errors(response)
    _approve(Changeset.objects.get(id=changeset.id))

    assert creator.active_names().count() == 3
    assert _shown_credit(client, story) == before


def test_several_names_of_a_script_none_ticked_are_saved_so(
        scripts, client, logged_in_indexer):
    """Two Cyrillic names, neither ticked: the creator is saved, with no
    error, and neither is marked (never the first of them)."""
    data, _ = _add_page(client, [(CYRILLIC, 'Cyrl', False),
                                 (CYRILLIC_OTHER, 'Cyrl', False)])

    response = client.post(reverse('add_creator'), data)

    assert response.status_code == 302, form_errors(response)
    assert _added_names() == {OFFICIAL: False, CYRILLIC: False,
                              CYRILLIC_OTHER: False}


def test_the_ticked_one_of_several_names_is_saved_marked(scripts, client,
                                                         logged_in_indexer):
    """Of two Cyrillic names, the second one ticked is saved marked and
    the first one is not."""
    data, _ = _add_page(client, [(CYRILLIC, 'Cyrl', False),
                                 (CYRILLIC_OTHER, 'Cyrl', True)])

    response = client.post(reverse('add_creator'), data)

    assert response.status_code == 302, form_errors(response)
    assert _added_names() == {OFFICIAL: False, CYRILLIC: False,
                              CYRILLIC_OTHER: True}


def _approved_creator(indexer, names):
    """
    Add a creator with the official name OFFICIAL in Latin script and the
    other names, each a tuple (name, script code, marked), through the
    queue, approved; return it.
    """
    changeset = Changeset.objects.create(indexer=indexer,
                                         state=states.OPEN,
                                         change_type=CTYPES['creator'])
    revision = CreatorRevision.objects.create(
      changeset=changeset, gcd_official_name=OFFICIAL,
      birth_date=Date.objects.create(year='1940'),
      death_date=Date.objects.create())
    CreatorNameDetailRevision.objects.create(
      changeset=changeset, creator_revision=revision, name=OFFICIAL,
      sort_name='Writer, Some', is_official_name=True,
      in_script=_script('Latn'))
    for name, script, marked in names:
        extra = {BOX: True} if marked else {}
        CreatorNameDetailRevision.objects.create(
          changeset=changeset, creator_revision=revision, name=name,
          sort_name=name, in_script=_script(script), **extra)
    _approve(changeset)
    return Creator.objects.get(gcd_official_name=OFFICIAL)


def _edit_page(client, creator):
    """
    Reserve the creator and return its open changeset and the POST of
    its edit page as rendered, with the official name ticked by hand.
    """
    changeset = _reserve(client, 'creator', creator)
    revision = changeset.creatorrevisions.get()
    data = rendered_form(client.get(reverse(
      'edit_revision', kwargs={'model_name': 'creator',
                               'id': revision.id})))
    _tick(data, _prefix(data), OFFICIAL, field='is_official_name')
    data['save'] = 'Save'
    return changeset, data


def _save(client, changeset, data):
    """Send the edit page of the creator of the changeset."""
    revision = changeset.creatorrevisions.get()
    return client.post(reverse('process_revision', kwargs={
      'model_name': 'creator', 'id': revision.id}), data)


def _edited_names(changeset):
    """Return the box of each name revision of the changeset, by name."""
    return {revision.name: revision.is_script_official_name
            for revision in changeset.creatornamedetailrevisions.all()}


def test_an_existing_only_name_stays_unmarked_in_an_unrelated_edit(
        scripts, client, logged_in_indexer):
    """An edit of the notes of a creator whose only Cyrillic name is not
    marked leaves it unmarked: no stored change the editor did not make."""
    creator = _approved_creator(logged_in_indexer,
                                [(CYRILLIC, 'Cyrl', False)])
    changeset, data = _edit_page(client, creator)
    data['notes'] = 'Changed note'

    response = _save(client, changeset, data)

    assert response.status_code == 302, form_errors(response)
    assert changeset.creatorrevisions.get().notes == 'Changed note'
    assert _edited_names(changeset) == {OFFICIAL: False, CYRILLIC: False}


def _compare_rows(content):
    """Return the texts of the cells of each row of the compare page."""
    rows = []
    for row in content.split('<tr')[1:]:
        row = row.split('</tr>', 1)[0]
        rows.append([re.sub(r'<[^>]+>', '', cell).strip()
                     for cell in re.findall(r'<td[^>]*>(.*?)</td>', row,
                                            re.S)])
    return rows


def _rows_of_name(content, name):
    """Return the rows of the compare page from the row of the name to
    the row of the next name."""
    rows = _compare_rows(content)
    start = [number for number, cells in enumerate(rows)
             if cells[:1] == ['Name'] and cells[-1] == name]
    assert len(start) == 1, start
    end = start[0] + 1
    while end < len(rows) and rows[end][:1] != ['Name']:
        end += 1
    return rows[start[0]:end]


def test_a_marked_name_added_in_an_edit_is_compared_and_approved(
        scripts, client, logged_in_indexer):
    """
    A Cyrillic name added and ticked, to a creator with only Latin names:
    the compare page lists the box with its label under the added name; on
    approval the mark reaches the creator's name.
    """
    creator = _approved_creator(logged_in_indexer, [])
    changeset, data = _edit_page(client, creator)
    prefix = _prefix(data)
    _add_row(data, prefix, _blank_row(data, prefix), CYRILLIC, 'Cyrl',
             marked=True)

    response = _save(client, changeset, data)

    assert response.status_code == 302, form_errors(response)
    assert _edited_names(changeset) == {OFFICIAL: False, CYRILLIC: True}
    rows = _rows_of_name(_compare(client, changeset), CYRILLIC)
    values = [cells[-1] for cells in rows if cells[:1] == [LABEL]]
    assert values in (['True'], ['Yes'])
    _approve(Changeset.objects.get(id=changeset.id))
    assert CreatorNameDetail.objects.get(
      name=CYRILLIC).is_script_official_name


def _highlighted_fields(content, name):
    """Return {field label: highlighted} of the rows of the compare page
    under the added name, up to the next name; a highlighted row (class
    added) is a field the approver sees as changed."""
    rows = re.findall(r'<tr class="border ?(\w*)">(.*?)</tr>', content,
                      re.S)
    fields = {}
    inside = False
    for css, row in rows:
        cells = [re.sub(r'<[^>]+>', '', cell).strip()
                 for cell in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
        if cells[:1] == ['Name']:
            inside = cells[-1] == name
        if inside and cells:
            fields[cells[0]] = css == 'added'
    return fields


def test_an_added_name_with_the_box_not_ticked_shows_no_change_of_it(
        scripts, client, logged_in_indexer):
    """
    Two Cyrillic names added in an edit, neither ticked, are saved
    unmarked. On the compare page the script of each added name is
    highlighted as changed, the box "Official Name for Script" is not:
    a box not ticked on a new name is no change for the approver, as for
    "Is Official Name".
    """
    creator = _approved_creator(logged_in_indexer, [])
    changeset, data = _edit_page(client, creator)
    prefix = _prefix(data)
    blank = _blank_row(data, prefix)
    _add_row(data, prefix, blank, CYRILLIC, 'Cyrl')
    _add_row(data, prefix, blank, CYRILLIC_OTHER, 'Cyrl')

    response = _save(client, changeset, data)

    assert response.status_code == 302, form_errors(response)
    assert _edited_names(changeset) == {OFFICIAL: False, CYRILLIC: False,
                                        CYRILLIC_OTHER: False}
    content = _compare(client, changeset)
    for name in (CYRILLIC, CYRILLIC_OTHER):
        fields = _highlighted_fields(content, name)
        assert fields['In Script'] is True, fields
        assert fields['Is Official Name'] is False, fields
        assert fields[LABEL] is False, fields


def test_a_box_ticked_in_an_edit_reaches_the_name_on_approval(
        scripts, client, logged_in_indexer):
    """Of two existing Cyrillic names, the one ticked in an edit is marked
    on the creator's names after approval, the other one is not."""
    creator = _approved_creator(logged_in_indexer,
                                [(CYRILLIC, 'Cyrl', False),
                                 (CYRILLIC_OTHER, 'Cyrl', False)])
    changeset, data = _edit_page(client, creator)
    _tick(data, _prefix(data), CYRILLIC_OTHER)

    response = _save(client, changeset, data)
    assert response.status_code == 302, form_errors(response)
    _approve(Changeset.objects.get(id=changeset.id))

    marked = {name.name: name.is_script_official_name
              for name in CreatorNameDetail.objects.filter(creator=creator)}
    assert marked == {OFFICIAL: False, CYRILLIC: False,
                      CYRILLIC_OTHER: True}


def test_a_removed_name_does_not_count(
        scripts, client, logged_in_indexer):
    """The marked Cyrillic name removed and another Cyrillic name added and
    ticked in the same edit: no error for two marked names, and the added
    name is marked."""
    creator = _approved_creator(logged_in_indexer,
                                [(CYRILLIC, 'Cyrl', True)])
    changeset, data = _edit_page(client, creator)
    prefix = _prefix(data)
    _tick(data, prefix, CYRILLIC, field='DELETE')
    _add_row(data, prefix, _blank_row(data, prefix), CYRILLIC_OTHER, 'Cyrl',
             marked=True)

    response = _save(client, changeset, data)

    assert response.status_code == 302, form_errors(response)
    added = changeset.creatornamedetailrevisions.get(name=CYRILLIC_OTHER)
    assert added.is_script_official_name
    assert changeset.creatornamedetailrevisions.get(name=CYRILLIC).deleted


@pytest.mark.parametrize('ticked, message', [
    ((OFFICIAL,), SAME_SCRIPT),
    ((CYRILLIC, CYRILLIC_OTHER), ONE_PER_SCRIPT),
])
def test_a_wrong_box_in_an_edit_changes_no_record(
        scripts, client, logged_in_indexer, ticked, message):
    """
    The official name ticked, or two Cyrillic names ticked, in an edit
    that also changes the notes: the page comes back with the message
    and no revision of the change is altered.
    """
    creator = _approved_creator(logged_in_indexer,
                                [(CYRILLIC, 'Cyrl', False),
                                 (CYRILLIC_OTHER, 'Cyrl', False)])
    changeset, data = _edit_page(client, creator)
    for name in ticked:
        _tick(data, _prefix(data), name)
    data['notes'] = 'Changed note'

    response = _save(client, changeset, data)

    assert response.status_code == 200
    assert _non_form_errors(response) == [message]
    assert message in html.unescape(response.content.decode())
    assert changeset.creatorrevisions.get().notes == ''
    assert _edited_names(changeset) == {OFFICIAL: False, CYRILLIC: False,
                                        CYRILLIC_OTHER: False}


def test_a_box_ticked_by_the_editor_gives_one_imp(scripts, client,
                                                  logged_in_indexer):
    """
    An added Cyrillic name gives the IMPs of its name and its script, 2;
    ticked, one more, as any other field the editor fills; the box ticked
    on an existing name gives 1.
    """
    creator = _approved_creator(logged_in_indexer,
                                [(JAPANESE, 'Jpan', False)])
    changeset, data = _edit_page(client, creator)
    prefix = _prefix(data)
    blank = _blank_row(data, prefix)
    _add_row(data, prefix, blank, CYRILLIC, 'Cyrl')
    _add_row(data, prefix, blank, CYRILLIC_OTHER, 'Cyrl', marked=True)
    _tick(data, prefix, JAPANESE)

    response = _save(client, changeset, data)

    assert response.status_code == 302, form_errors(response)
    names = changeset.creatornamedetailrevisions
    assert names.get(name=CYRILLIC).calculate_imps() == 2
    assert names.get(name=CYRILLIC_OTHER).calculate_imps() == 3
    assert names.get(name=JAPANESE).calculate_imps() == 1
