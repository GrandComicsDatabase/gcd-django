# -*- coding: utf-8 -*-
"""
The removal of an Appearance Order or an Importance Order of a sequence
from the Sequence form, for an order made by mistake.

The tests work as an editor does: they reserve the issue, press the
buttons of the Sequence form and of the page Reordering Characters,
submit, and read what the site holds afterwards.
"""
import html
import re

import pytest

from django.contrib.auth.models import Permission, User
from django.db import connection
from django.http import QueryDict
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import StoryType
from apps.gcd.models.character import Character, CharacterNameDetail
from apps.gcd.models.story import (CharacterOrder, CharacterOrderType,
                                   CharacterThroughOrder, Story)
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, CharacterOrderRevision,
                            CharacterThroughOrderRevision, RevisionLock,
                            StoryCharacterRevision, StoryRevision)
from apps.oi.views import _add_form_data, _add_formset_data

# The site tells the two orders apart by the ids of their types.
TYPES = {'appearance': 1, 'importance': 2}
APPEARANCE = TYPES['appearance']
IMPORTANCE = TYPES['importance']
NAMES = ('First Hero', 'Second Hero', 'Third Hero')
# The Importance Order of the tests leaves the third character out, so
# that this character is placed in the Appearance Order only.
IMPORTANT = ('Second Hero', 'First Hero')
ON_THE_SITE = {
  APPEARANCE: [('First Hero', 0), ('Second Hero', 1), ('Third Hero', 2)],
  IMPORTANCE: [('Second Hero', 0), ('First Hero', 1)]}
FORMSETS = ('credits_formset', 'characters_formset', 'groups_formset')
CREATE_BUTTONS = {
  'appearance': {
    'create_appearance_order': 'Save And Create Appearance Order'},
  'importance': {
    'create_importance_order': 'Save And Create Importance Order'}}
EDIT_AND_REMOVE_BUTTONS = {
  'appearance': {
    'edit_appearance_order': 'Save And Edit Appearance Order',
    'remove_appearance_order': 'Save And Remove Appearance Order'},
  'importance': {
    'edit_importance_order': 'Save And Edit Importance Order',
    'remove_importance_order': 'Save And Remove Importance Order'}}
RESTORE_BUTTONS = {
  'appearance': {
    'restore_appearance_order': 'Save And Restore Appearance Order'},
  'importance': {
    'restore_importance_order': 'Save And Restore Importance Order'}}
# The note of the form on the orders that can be edited.
ORDERS_NOTE = 'Character orders exist.'
REMOVED_LINE = '<span class="deleted">%s Order is removed</span>'
CLOSED_ERROR = 'This changeset is no longer open for editing.'
EMPTY_CHANGE_ERROR = ('A submission needs to consists of at least one '
                      'change to the data or have a comment.')
TAB = re.compile(r'data-character-tab-label>\s*(\w+)\s*</label>')
SEQUENCE_HEADING = re.compile(
  r'<details class="mb-2" (open="open")?>\s*<summary>\s*<h3[^>]*>\s*'
  r'There are (<u>no</u> )?changes\s+to this sequence')


def _account(name, country, language, *permissions):
    """
    Return a confirmed account with the permissions of these code names.
    """
    user = User.objects.create_user(name, email='noreply@comics.org',
                                    password=name)
    Indexer.objects.create(user=user, country=country, max_reservations=10)
    Collector.objects.create_collector(
      user,
      grade_system=ConditionGradeScale.objects.get_or_create(
        name='Test scale')[0],
      default_language=language)
    for codename in permissions:
        user.user_permissions.add(Permission.objects.get(
          codename=codename, content_type__app_label='indexer'))
    return user


@pytest.fixture
def site(any_country, any_language):
    """
    What the site has before any test: the two order types, and the
    account that approves a change of orders alone.
    """
    for name, type_id in TYPES.items():
        CharacterOrderType.objects.create(id=type_id, name=name)
    _account('anon', any_country, any_language)


@pytest.fixture
def editor(site, any_country, any_language):
    """An editor who may reserve issues, not approve changes."""
    return _account('some_editor', any_country, any_language, 'can_reserve')


@pytest.fixture
def editor_client(client, editor):
    """The browser of the editor."""
    client.force_login(editor)
    return client


@pytest.fixture
def approver_client(site, any_country, any_language):
    """The browser of another person, who approves changes."""
    approver = _account('some_approver', any_country, any_language,
                        'can_reserve', 'can_approve')
    client = Client()
    client.force_login(approver)
    return client


def _add_sequence(issue, indexer, language, number=0):
    """
    Return a sequence of the issue, on the site, with the three linked
    characters.
    """
    changeset = Changeset.objects.create(state=states.OPEN, indexer=indexer,
                                         change_type=CTYPES['issue'])
    revision = StoryRevision.objects.create(
      changeset=changeset, issue=issue, sequence_number=number,
      type=StoryType.objects.get(name='comic story'),
      title='Story %d' % number, page_count=8, script='Writer',
      pencils='Penciller', inks='Inker', no_colors=True,
      letters='Letterer', no_editing=True)
    revision.commit_to_display()
    for name in NAMES:
        character = Character.objects.get_or_create(
          name=name, sort_name=name, disambiguation='', language=language,
          description='', notes='')[0]
        name_detail = CharacterNameDetail.objects.get_or_create(
          name=name, sort_name=name, character=character,
          is_official_name=True)[0]
        StoryCharacterRevision.objects.create(
          changeset=changeset, story_revision=revision,
          character=name_detail, notes='').commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return revision.story


@pytest.fixture
def story(any_added_issue, any_indexer, any_language):
    """A sequence on the site with three linked characters, no order."""
    return _add_sequence(any_added_issue, any_indexer, any_language)


def _reserve(client, issue):
    """Reserve the issue and return the open change."""
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue', 'id': issue.id}))
    return Changeset.objects.get(issuerevisions__issue=issue,
                                 state=states.OPEN)


def _reserved(client, story):
    """
    Reserve the issue of the sequence; return the change and the
    revision of the sequence in it.
    """
    changeset = _reserve(client, story.issue)
    return changeset, changeset.storyrevisions.get(story=story)


def _form_url(revision):
    """Return the address of the Sequence form."""
    return reverse('edit_revision',
                   kwargs={'model_name': 'story', 'id': revision.id})


def _process_url(revision):
    """Return the address the Sequence form posts to."""
    return reverse('process_revision',
                   kwargs={'model_name': 'story', 'id': revision.id})


def _order_buttons(response):
    """Return the order buttons of a page as {name: text}."""
    buttons = {}
    for tag in re.findall(r'<input[^>]*>', response.content.decode()):
        name = re.search(r'name="(\w+_order)"', tag)
        if name and 'type="submit"' in tag:
            buttons[name.group(1)] = html.unescape(
              re.search(r'value="([^"]*)"', tag).group(1))
    return buttons


def _form_data(client, revision):
    """
    Return the Sequence form as the editor gets it, and what a browser
    posts for it as it is drawn.
    """
    page = client.get(_form_url(revision))
    assert page.status_code == 200
    data = QueryDict(mutable=True)
    _add_form_data(data, page.context['form'])
    for name in FORMSETS:
        _add_formset_data(data, page.context[name])
    return page, dict(data.lists())


def _press(client, revision, button, **values):
    """
    Press a button of the Sequence form, with some values typed in
    before, and return the answer.
    """
    page, data = _form_data(client, revision)
    data.update(values)
    data[button] = _order_buttons(page).get(button, 'Pressed')
    return client.post(_process_url(revision), data)


def _old_tab(client, revision):
    """
    Return the Sequence form as it is drawn now, for a tab that the
    editor leaves open while the change goes on: its order buttons and
    what a browser posts for it.
    """
    page, data = _form_data(client, revision)
    return _order_buttons(page), data


def _press_in_old_tab(client, revision, tab, button):
    """
    Press an order button of a Sequence form that was drawn earlier,
    and return the page that the editor gets.
    """
    buttons, data = tab
    return client.post(_process_url(revision),
                       dict(data, **{button: buttons[button]}), follow=True)


def _order_records():
    """
    Return the records of orders that the changes hold: the id of each
    and whether it removes its order.
    """
    return list(CharacterOrderRevision.objects.order_by('id')
                .values_list('id', 'deleted'))


def _new_order(client, revision, kind):
    """
    Press "Save And Create ... Order" and go where it leads; return the
    new order of the change, whose page Reordering Characters is open.
    """
    response = _press(client, revision, 'create_%s_order' % kind)
    assert response.status_code == 302
    page = client.get(response.url, follow=True)
    assert 'Reordering Characters' in page.content.decode()
    return revision.character_order_revisions.get(type_id=TYPES[kind])


def _reorder_url(order):
    """Return the address of the page Reordering Characters."""
    return reverse('reorder_characters',
                   kwargs={'character_order_id': order.id})


def _place(client, order, names):
    """
    Save the page Reordering Characters with these characters above the
    line, in this order, and the others below it.
    """
    data = {'order_code_boundary': str(len(names)),
            'commit': 'Reorder And Further Edit Sequence'}
    below = len(names)
    for character in order.story_revision.story_character_revisions.all():
        name = character.character.name
        if name in names:
            code = names.index(name)
        else:
            below += 1
            code = below
        data['order_code_%d' % character.id] = str(code)
    response = client.post(_reorder_url(order), data)
    assert response.status_code == 302
    placed = order.ordered_characters.values_list('character__name', flat=True)
    assert list(placed) == list(names)


def _cancel(client, order):
    """Press Cancel on the page Reordering Characters."""
    return client.post(_reorder_url(order), {'cancel': 'Cancel'})


def _submit(client, changeset):
    """Submit the change with no comment and return the answer."""
    return client.post(reverse('submit', kwargs={'id': changeset.id}),
                       {'comments': ''})


def _approve(client, changeset):
    """Take the change for review and approve it; return the answer."""
    client.post(reverse('assign', kwargs={'id': changeset.id}),
                {'comments': ''})
    changeset.refresh_from_db()
    assert changeset.state == states.REVIEWING
    return client.post(reverse('approve', kwargs={'id': changeset.id}),
                       {'comments': ''})


def _discard(client, changeset):
    """Discard the change as its author, with the confirmation."""
    response = client.post(reverse('discard', kwargs={'id': changeset.id}),
                           {'comments': ''})
    assert response.status_code == 302
    return client.post(response.url, {'discard': 'Discard'})


def _site_orders(*stories):
    """
    Return the orders the site holds for the sequences: for each type
    the placed characters with their codes.  With several sequences the
    keys are (sequence id, type).
    """
    orders = {}
    for order in CharacterOrder.objects.filter(story__in=stories):
        key = order.type_id if len(stories) == 1 else \
            (order.story_id, order.type_id)
        orders[key] = list(
          CharacterThroughOrder.objects.filter(order=order)
          .order_by('order_code')
          .values_list('story_character__character__name', 'order_code'))
    return orders


def _change_orders(revision):
    """
    Return the orders of the sequence in the change: type, whether it
    is marked for removal, whether it is an order of the site, and the
    placed characters.
    """
    return sorted(
      (order.type_id, order.deleted, order.character_order_id is not None,
       list(order.ordered_characters.values_list('character__name',
                                                 flat=True)))
      for order in revision.character_order_revisions.all())


def _orders_on_the_site(client, *stories, importance=IMPORTANT):
    """
    Make the two orders of each sequence as an editor does, and submit:
    a change of orders alone is approved at the submit.
    """
    changeset = _reserve(client, stories[0].issue)
    for story in stories:
        revision = changeset.storyrevisions.get(story=story)
        _place(client, _new_order(client, revision, 'appearance'), NAMES)
        _place(client, _new_order(client, revision, 'importance'),
               importance)
    _submit(client, changeset)
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    for story in stories:
        assert _site_orders(story) == {
          APPEARANCE: ON_THE_SITE[APPEARANCE],
          IMPORTANCE: list(zip(importance, range(len(importance))))}


def _sequence_values(story):
    """Return the fields of the sequence on the site, its dates aside."""
    values = Story.objects.filter(id=story.id).values().get()
    del values['modified']
    return values


def _characters(story):
    """Return the names of the characters linked to the sequence."""
    return list(story.appearing_characters.filter(deleted=False)
                .order_by('id').values_list('character__name', flat=True))


def _tabs(response):
    """Return the tabs "Ordered by" that a page shows."""
    assert response.status_code == 200
    return TAB.findall(response.content.decode())


def _issue_page(issue):
    """Return the page of the issue as a visitor gets it."""
    return Client().get(reverse('show_issue', kwargs={'issue_id': issue.id}))


def _compare(client, changeset, query=''):
    """Return the text of the page Compare Changes of the change."""
    response = client.get(
      reverse('compare', kwargs={'id': changeset.id}) + query)
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.django_db
def test_removal_alone_is_approved_at_the_submit(editor_client, story):
    """
    An order of the site is removed and nothing else changes: the change
    is approved at the submit with no points, the order and its
    placements go, the other order, the characters and the sequence stay.
    """
    _orders_on_the_site(editor_client, story)
    sequence = _sequence_values(story)
    assert _tabs(_issue_page(story.issue)) == ['Name', 'Appearance',
                                               'Importance']
    changeset, revision = _reserved(editor_client, story)

    response = _press(editor_client, revision, 'remove_appearance_order')

    assert response.status_code == 302
    assert response.url == _form_url(revision)
    # until the change is approved the order stays on the site
    assert _site_orders(story) == ON_THE_SITE
    _submit(editor_client, changeset)
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    assert changeset.imps == 0
    assert _site_orders(story) == {IMPORTANCE: ON_THE_SITE[IMPORTANCE]}
    assert CharacterThroughOrder.objects.count() == len(IMPORTANT)
    assert _characters(story) == list(NAMES)
    assert _sequence_values(story) == sequence
    assert _tabs(_issue_page(story.issue)) == ['Name', 'Importance']
    assert not RevisionLock.objects.exists()
    # the change history keeps its two records of the order that is gone
    history = CharacterOrderRevision.objects.filter(type_id=APPEARANCE)
    assert [order.character_order_id for order in history] == [None, None]


@pytest.mark.django_db
def test_new_order_is_removed_at_once(editor_client, approver_client, story):
    """
    An order made in the same change is removed at once: the form offers
    to create it again, and the site gets no order at the approval.
    """
    changeset, revision = _reserved(editor_client, story)
    _place(editor_client, _new_order(editor_client, revision, 'appearance'),
           NAMES)

    response = _press(editor_client, revision, 'remove_appearance_order')

    assert response.status_code == 302
    assert response.url == _form_url(revision)
    assert not CharacterOrderRevision.objects.exists()
    assert not CharacterThroughOrderRevision.objects.exists()
    assert _order_buttons(editor_client.get(_form_url(revision))) == {
      **CREATE_BUTTONS['appearance'], **CREATE_BUTTONS['importance']}
    # a second request, from a page loaded before, changes nothing
    again = _press(editor_client, revision, 'remove_appearance_order')
    assert again.status_code == 302
    assert again.url == _form_url(revision)
    assert not CharacterOrderRevision.objects.exists()
    # nothing is left in the change, so it cannot be submitted
    refused = _submit(editor_client, changeset)
    assert EMPTY_CHANGE_ERROR in refused.content.decode()
    _press(editor_client, revision, 'save', notes='A note of the test')
    _submit(editor_client, changeset)
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING
    _approve(approver_client, changeset)
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    story.refresh_from_db()
    assert story.notes == 'A note of the test'
    assert _site_orders(story) == {}


@pytest.mark.django_db
def test_restored_order_stays_on_the_site(editor_client, approver_client,
                                          story):
    """
    A removal taken back before the submit removes nothing: after the
    approval the order is on the site with the same codes.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'remove_appearance_order')

    response = _press(editor_client, revision, 'restore_appearance_order')

    assert response.status_code == 302
    assert response.url == _form_url(revision)
    _press(editor_client, revision, 'save', notes='A note of the test')
    _submit(editor_client, changeset)
    approved = _approve(approver_client, changeset)
    assert approved.status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    story.refresh_from_db()
    assert story.notes == 'A note of the test'
    assert _site_orders(story) == ON_THE_SITE


@pytest.mark.django_db
@pytest.mark.parametrize('kind, other', [('appearance', 'importance'),
                                         ('importance', 'appearance')])
def test_restore_takes_back_the_order_of_its_button(editor_client, story,
                                                    kind, other):
    """
    While both orders of the sequence are marked for removal, each
    Restore button takes back its own order, the one made first or the
    one made second.  The other order stays marked.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'remove_appearance_order')
    _press(editor_client, revision, 'remove_importance_order')
    assert _change_orders(revision) == [
      (APPEARANCE, True, True, list(NAMES)),
      (IMPORTANCE, True, True, list(IMPORTANT))]

    _press(editor_client, revision, 'restore_%s_order' % kind)

    assert _change_orders(revision) == [
      (APPEARANCE, kind != 'appearance', True, list(NAMES)),
      (IMPORTANCE, kind != 'importance', True, list(IMPORTANT))]
    assert _order_buttons(editor_client.get(_form_url(revision))) == {
      **EDIT_AND_REMOVE_BUTTONS[kind], **RESTORE_BUTTONS[other]}


@pytest.mark.django_db
def test_sent_back_change_still_offers_restore(editor_client,
                                               approver_client, story):
    """
    A change with a removal that the approver sends back is open again,
    and its form still offers to restore the order.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'remove_appearance_order')
    _press(editor_client, revision, 'save', notes='A note of the test')
    _submit(editor_client, changeset)
    approver_client.post(reverse('assign', kwargs={'id': changeset.id}),
                         {'comments': ''})

    approver_client.post(reverse('disapprove', kwargs={'id': changeset.id}),
                         {'comments': 'Please keep the order.'})

    changeset.refresh_from_db()
    assert changeset.state == states.OPEN
    assert _order_buttons(editor_client.get(_form_url(revision))) == {
      **RESTORE_BUTTONS['appearance'],
      **EDIT_AND_REMOVE_BUTTONS['importance']}
    assert _site_orders(story) == ON_THE_SITE


@pytest.mark.django_db
@pytest.mark.parametrize('kind, other', [('appearance', 'importance'),
                                         ('importance', 'appearance')])
def test_form_buttons_of_each_state(editor_client, story, kind, other):
    """
    The Sequence form offers for each order what can be done with it:
    create it; edit it or remove it; restore it while it is marked for
    removal.
    """
    changeset, revision = _reserved(editor_client, story)
    form = editor_client.get(_form_url(revision))
    assert _order_buttons(form) == {**CREATE_BUTTONS[kind],
                                    **CREATE_BUTTONS[other]}
    assert ORDERS_NOTE not in form.content.decode()

    # an order made in this change
    _place(editor_client, _new_order(editor_client, revision, kind), NAMES)
    form = editor_client.get(_form_url(revision))
    assert _order_buttons(form) == {**EDIT_AND_REMOVE_BUTTONS[kind],
                                    **CREATE_BUTTONS[other]}
    assert ORDERS_NOTE in form.content.decode()

    # the orders of the site
    _place(editor_client, _new_order(editor_client, revision, other),
           IMPORTANT)
    _submit(editor_client, changeset)
    changeset, revision = _reserved(editor_client, story)
    form = editor_client.get(_form_url(revision))
    assert _order_buttons(form) == {**EDIT_AND_REMOVE_BUTTONS[kind],
                                    **EDIT_AND_REMOVE_BUTTONS[other]}

    # an order of the site marked for removal
    _press(editor_client, revision, 'remove_%s_order' % kind)
    form = editor_client.get(_form_url(revision))
    assert _order_buttons(form) == {**RESTORE_BUTTONS[kind],
                                    **EDIT_AND_REMOVE_BUTTONS[other]}
    assert ORDERS_NOTE in form.content.decode()
    _press(editor_client, revision, 'remove_%s_order' % other)
    form = editor_client.get(_form_url(revision))
    assert _order_buttons(form) == {**RESTORE_BUTTONS[kind],
                                    **RESTORE_BUTTONS[other]}
    # no order is left to edit
    assert ORDERS_NOTE not in form.content.decode()

    _press(editor_client, revision, 'restore_%s_order' % kind)
    form = editor_client.get(_form_url(revision))
    assert _order_buttons(form) == {**EDIT_AND_REMOVE_BUTTONS[kind],
                                    **RESTORE_BUTTONS[other]}


@pytest.mark.django_db
def test_removal_keeps_the_points(editor_client, approver_client, story):
    """
    The removal of an order gives no point and takes none away: a change
    with the removal has the points of the same edits without it.
    """
    _orders_on_the_site(editor_client, story)
    # the twin: the same fields edited, no removal
    twin, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'save', title='Another Title',
           notes='A note of the test')
    _submit(editor_client, twin)
    twin.refresh_from_db()
    assert twin.state == states.PENDING
    assert twin.imps >= 2
    _approve(approver_client, twin)

    changeset, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'remove_importance_order')
    _press(editor_client, revision, 'save', title='A Third Title',
           notes='Another note of the test')
    _submit(editor_client, changeset)

    changeset.refresh_from_db()
    assert changeset.imps == twin.imps
    # with another edit the change waits for an approver
    assert changeset.state == states.PENDING
    assert _site_orders(story) == ON_THE_SITE
    _approve(approver_client, changeset)
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    assert _site_orders(story) == {APPEARANCE: ON_THE_SITE[APPEARANCE]}


@pytest.mark.django_db
def test_cancel_removes_only_a_new_empty_order(editor_client, story):
    """
    Cancel on the page Reordering Characters takes away an order just
    made with nothing placed in it.  It keeps a new order with saved
    placements and an order of the site, also an empty one.
    """
    changeset, revision = _reserved(editor_client, story)
    order = _new_order(editor_client, revision, 'appearance')

    response = _cancel(editor_client, order)

    assert response.status_code == 302
    assert response.url == _form_url(revision)
    assert _change_orders(revision) == []

    # a new order with placements saved before
    order = _new_order(editor_client, revision, 'appearance')
    _place(editor_client, order, NAMES)
    _press(editor_client, revision, 'edit_appearance_order')
    _cancel(editor_client, order)
    assert _change_orders(revision) == [
      (APPEARANCE, False, False, list(NAMES))]

    # the orders of the site: one with placements, one with none
    _place(editor_client, _new_order(editor_client, revision, 'importance'),
           ())
    _submit(editor_client, changeset)
    assert _site_orders(story) == {APPEARANCE: ON_THE_SITE[APPEARANCE],
                                   IMPORTANCE: []}
    changeset, revision = _reserved(editor_client, story)
    for kind in TYPES:
        _press(editor_client, revision, 'edit_%s_order' % kind)
        _cancel(editor_client,
                revision.character_order_revisions.get(type_id=TYPES[kind]))
    assert _change_orders(revision) == [
      (APPEARANCE, False, True, list(NAMES)), (IMPORTANCE, False, True, [])]


@pytest.mark.django_db
def test_compare_names_the_removed_order(editor_client, story):
    """
    Compare Changes says which order of the sequence is removed, open
    and collapsed, and nothing of the order that stays.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    for query in ('', '?collapse=1'):
        assert 'Order is removed' not in _compare(editor_client, changeset,
                                                  query)

    _press(editor_client, revision, 'remove_appearance_order')

    for query in ('', '?collapse=1'):
        content = _compare(editor_client, changeset, query)
        assert content.count(REMOVED_LINE % 'Appearance') == 1
        assert content.count('Order is removed') == 1
    _press(editor_client, revision, 'remove_importance_order')
    _press(editor_client, revision, 'restore_appearance_order')
    for query in ('', '?collapse=1'):
        content = _compare(editor_client, changeset, query)
        assert content.count(REMOVED_LINE % 'Importance') == 1
        assert content.count('Order is removed') == 1


def _sequence_headings(content):
    """
    Return, for each sequence of a page Compare Changes, whether its
    block is open and whether its heading says that it has changes.
    """
    return [(bool(is_open), not no_changes)
            for is_open, no_changes in SEQUENCE_HEADING.findall(content)]


@pytest.mark.django_db
@pytest.mark.parametrize('query, untouched', [
  ('', (True, False)),
  ('?collapse=1', (False, False))], ids=['open', 'collapsed'])
def test_compare_heading_of_a_sequence_with_a_removed_order(
        editor_client, story, any_indexer, any_language, query, untouched):
    """
    Compare Changes says "There are changes to this sequence" for a
    sequence with a removed order and keeps its block open, with
    collapse=1 too.  A sequence with no change and no removed order
    says "There are no changes", and so does the first sequence before
    the removal and after the order is restored.
    """
    other = _add_sequence(story.issue, any_indexer, any_language, 1)
    _orders_on_the_site(editor_client, story, other)
    changeset, revision = _reserved(editor_client, story)
    content = _compare(editor_client, changeset, query)
    assert _sequence_headings(content) == [untouched, untouched]

    _press(editor_client, revision, 'remove_importance_order')

    content = _compare(editor_client, changeset, query)
    assert content.count(REMOVED_LINE % 'Importance') == 1
    assert _sequence_headings(content) == [(True, True), untouched]
    _press(editor_client, revision, 'restore_importance_order')
    content = _compare(editor_client, changeset, query)
    assert _sequence_headings(content) == [untouched, untouched]


@pytest.mark.django_db
def test_compare_of_a_deleted_sequence_names_no_order(editor_client, story):
    """
    When the change deletes the sequence itself, Compare Changes shows
    the deletion of the sequence and no line of its orders.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'remove_appearance_order')
    assert 'Order is removed' in _compare(editor_client, changeset)

    editor_client.post(reverse('toggle_delete_story_revision',
                               kwargs={'id': revision.id}))

    revision.refresh_from_db()
    assert revision.deleted
    assert 'Order is removed' not in _compare(editor_client, changeset)


def _order_queries(client, changeset):
    """
    Return how many queries of the page Compare Changes read the orders
    of the change or the types of the orders.
    """
    tables = ['`%s`' % model._meta.db_table
              for model in (CharacterOrderRevision, CharacterOrderType)]
    _compare(client, changeset)
    with CaptureQueriesContext(connection) as queries:
        _compare(client, changeset)
    return len([query for query in queries
                if any(table in query['sql'] for table in tables)])


def _removal_queries(client, issue, sequences):
    """
    Remove the Appearance Order of every sequence of the issue in a new
    change, count the queries of its compare page that read the orders,
    and discard it.
    """
    changeset = _reserve(client, issue)
    for revision in changeset.storyrevisions.all():
        _press(client, revision, 'remove_appearance_order')
    content = _compare(client, changeset)
    assert content.count(REMOVED_LINE % 'Appearance') == sequences
    count = _order_queries(client, changeset)
    _discard(client, changeset)
    return count


@pytest.mark.django_db
def test_compare_queries_constant_in_sequences(editor_client, story,
                                               any_indexer, any_language):
    """
    Compare Changes reads the removed orders with the same number of
    queries for two sequences as for six.  The other queries of the
    page are not counted: they grow with the sequences without this
    change too.
    """
    issue = story.issue
    _orders_on_the_site(
      editor_client, story,
      _add_sequence(issue, any_indexer, any_language, 1))
    two = _removal_queries(editor_client, issue, 2)
    _orders_on_the_site(
      editor_client,
      *[_add_sequence(issue, any_indexer, any_language, number)
        for number in range(2, 6)])

    six = _removal_queries(editor_client, issue, 6)

    assert two > 0
    assert six == two


@pytest.mark.django_db
def test_character_of_a_removed_order_can_be_removed(
        editor_client, approver_client, story):
    """
    A character placed only in an order that is being removed can be
    removed from the sequence in the same change.  If the order is then
    restored it comes back without that character.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)

    def rows():
        """
        Return the Characters rows of the form: for each character its
        row, and whether the row can be deleted.
        """
        page = editor_client.get(_form_url(revision))
        return {form.instance.character.name:
                (form, not getattr(form, 'no_delete', False))
                for form in page.context['characters_formset'].forms
                if form.instance.pk}

    assert {name: free for name, (form, free) in rows().items()} == {
      'First Hero': False, 'Second Hero': False, 'Third Hero': False}

    _press(editor_client, revision, 'remove_appearance_order')

    assert {name: free for name, (form, free) in rows().items()} == {
      'First Hero': False, 'Second Hero': False, 'Third Hero': True}
    row = rows()['Third Hero'][0]
    _press(editor_client, revision, 'save',
           **{row.add_prefix('DELETE'): 'on'})
    assert sorted(rows()) == ['First Hero', 'Second Hero']
    _press(editor_client, revision, 'restore_appearance_order')
    assert _change_orders(revision) == [
      (APPEARANCE, False, True, ['First Hero', 'Second Hero']),
      (IMPORTANCE, False, True, list(IMPORTANT))]
    _submit(editor_client, changeset)
    approved = _approve(approver_client, changeset)
    assert approved.status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    assert _characters(story) == ['First Hero', 'Second Hero']
    assert _site_orders(story) == {
      APPEARANCE: [('First Hero', 0), ('Second Hero', 1)],
      IMPORTANCE: ON_THE_SITE[IMPORTANCE]}
    assert CharacterThroughOrder.objects.count() == 4


@pytest.mark.django_db
def test_issue_deletion_with_an_ordered_sequence(editor_client,
                                                 approver_client, story):
    """
    The deletion of an issue whose sequence has orders can be approved:
    the issue and the orders go.
    """
    _orders_on_the_site(editor_client, story)
    issue = story.issue
    editor_client.post(
      reverse('delete_revision',
              kwargs={'model_name': 'issue', 'id': issue.id}),
      {'comments': 'Made by mistake'})
    changeset = Changeset.objects.get(issuerevisions__issue=issue,
                                      state=states.PENDING)
    # an error of the site is an answer here, not an exception
    approver_client.raise_request_exception = False

    response = _approve(approver_client, changeset)

    assert response.status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    issue.refresh_from_db()
    assert issue.deleted
    assert not CharacterOrder.objects.exists()
    assert not CharacterThroughOrder.objects.exists()


@pytest.mark.django_db
def test_edit_of_a_removed_order_is_refused(editor_client, story):
    """
    An order marked for removal cannot be edited: a request to edit it,
    from a page loaded before, gets the error page.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'remove_appearance_order')

    response = _press(editor_client, revision, 'edit_appearance_order')
    page = editor_client.get(response.url, follow=True)

    assert 'A character order of type "appearance" does not exist' in \
        html.unescape(page.content.decode())
    assert 'Reordering Characters' not in page.content.decode()
    # the other order is still edited
    response = _press(editor_client, revision, 'edit_importance_order')
    page = editor_client.get(response.url, follow=True)
    assert 'Reordering Characters' in page.content.decode()


@pytest.mark.django_db
def test_repeated_requests_change_nothing(editor_client, story):
    """
    A second request to remove an order, and a request to restore an
    order that is not marked, open the form again and change nothing.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    in_the_change = [(APPEARANCE, False, True, list(NAMES)),
                     (IMPORTANCE, False, True, list(IMPORTANT))]
    marked = [(APPEARANCE, True, True, list(NAMES)), in_the_change[1]]
    assert _change_orders(revision) == in_the_change

    response = _press(editor_client, revision, 'restore_appearance_order')
    assert response.status_code == 302
    assert response.url == _form_url(revision)
    assert _change_orders(revision) == in_the_change

    _press(editor_client, revision, 'remove_appearance_order')
    assert _change_orders(revision) == marked
    response = _press(editor_client, revision, 'remove_appearance_order')
    assert response.status_code == 302
    assert response.url == _form_url(revision)
    assert _change_orders(revision) == marked


@pytest.mark.django_db
def test_remove_refused_for_others_and_get(editor_client, approver_client,
                                           story):
    """
    Only the editor who holds the change removes an order, and only
    from the form: another editor, a visitor and a typed address change
    nothing.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    in_the_change = _change_orders(revision)
    data = _form_data(editor_client, revision)[1]
    data['remove_appearance_order'] = 'Save And Remove Appearance Order'

    other = approver_client.post(_process_url(revision), data, follow=True)
    assert 'A revision may only be saved by its author.' in \
        other.content.decode()
    assert _change_orders(revision) == in_the_change

    visitor = Client().post(_process_url(revision), data)
    assert visitor.status_code == 302
    assert visitor.url.startswith(reverse('login'))
    assert _change_orders(revision) == in_the_change

    typed = editor_client.get(_process_url(revision),
                              {'remove_appearance_order': ''})
    assert 'This page may only be accessed through the proper form.' in \
        typed.content.decode()
    assert _change_orders(revision) == in_the_change

    # the same request from the editor of the change is taken
    editor_client.post(_process_url(revision), data)
    assert _change_orders(revision) == [
      (APPEARANCE, True, True, list(NAMES)), in_the_change[1]]


@pytest.mark.django_db
def test_old_tab_removes_no_record_of_closed_changes(editor_client, story):
    """
    An order is made in one change and removed in the next one, both
    approved.  The button to remove it, pressed on a form of the first
    change that stayed open in another tab, is refused: the two changes
    keep their records of the order.
    """
    changeset, revision = _reserved(editor_client, story)
    _place(editor_client, _new_order(editor_client, revision, 'appearance'),
           NAMES)
    tab = _old_tab(editor_client, revision)
    _submit(editor_client, changeset)
    later, removal = _reserved(editor_client, story)
    _press(editor_client, removal, 'remove_appearance_order')
    _submit(editor_client, later)
    later.refresh_from_db()
    assert later.state == states.APPROVED
    assert _site_orders(story) == {}
    records = [(revision.character_order_revisions.get().id, False),
               (removal.character_order_revisions.get().id, True)]
    assert _order_records() == records

    page = _press_in_old_tab(editor_client, revision, tab,
                             'remove_appearance_order')

    assert _order_records() == records
    assert CLOSED_ERROR in page.content.decode()


@pytest.mark.django_db
def test_old_tab_marks_no_order_of_a_closed_change(editor_client, story):
    """
    The button to remove an order, pressed on a form that stayed open
    after its change was approved, is refused: the record of the order
    in that change is not marked, and the order stays on the site.
    """
    changeset, revision = _reserved(editor_client, story)
    _place(editor_client, _new_order(editor_client, revision, 'appearance'),
           NAMES)
    tab = _old_tab(editor_client, revision)
    _submit(editor_client, changeset)
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    in_the_change = [(APPEARANCE, False, True, list(NAMES))]
    assert _change_orders(revision) == in_the_change

    page = _press_in_old_tab(editor_client, revision, tab,
                             'remove_appearance_order')

    assert _change_orders(revision) == in_the_change
    assert CLOSED_ERROR in page.content.decode()
    assert _site_orders(story) == {APPEARANCE: ON_THE_SITE[APPEARANCE]}


@pytest.mark.django_db
def test_old_tab_restores_no_order_of_a_closed_change(editor_client, story):
    """
    The button to restore an order, pressed on a form that stayed open
    after the removal was approved, is refused: the record of the
    removal stays as it was approved, and the order stays removed.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'remove_appearance_order')
    tab = _old_tab(editor_client, revision)
    _submit(editor_client, changeset)
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    removal = revision.character_order_revisions.get(type_id=APPEARANCE)
    assert removal.deleted

    page = _press_in_old_tab(editor_client, revision, tab,
                             'restore_appearance_order')

    removal.refresh_from_db()
    assert removal.deleted
    assert CLOSED_ERROR in page.content.decode()
    assert _site_orders(story) == {IMPORTANCE: ON_THE_SITE[IMPORTANCE]}


@pytest.mark.django_db
def test_cancel_on_a_closed_change_keeps_its_records(editor_client, story):
    """
    An order with nothing placed in it is made in one change and
    removed in the next one, both approved.  Cancel on a page Reordering
    Characters of the first change that stayed open in another tab
    opens the form and deletes nothing: the two changes keep their
    records of the order.
    """
    changeset, revision = _reserved(editor_client, story)
    _place(editor_client, _new_order(editor_client, revision, 'appearance'),
           NAMES)
    empty = _new_order(editor_client, revision, 'importance')
    _place(editor_client, empty, ())
    _submit(editor_client, changeset)
    assert _site_orders(story) == {APPEARANCE: ON_THE_SITE[APPEARANCE],
                                   IMPORTANCE: []}
    later, removal = _reserved(editor_client, story)
    _press(editor_client, removal, 'remove_importance_order')
    _submit(editor_client, later)
    later.refresh_from_db()
    assert later.state == states.APPROVED
    assert _site_orders(story) == {APPEARANCE: ON_THE_SITE[APPEARANCE]}
    records = _order_records()
    assert (empty.id, False) in records
    assert len(records) == 4

    response = _cancel(editor_client, empty)

    assert response.status_code == 302
    assert response.url == _form_url(revision)
    assert _order_records() == records


@pytest.mark.django_db
def test_discard_keeps_the_order(editor_client, story):
    """
    A discarded change removes nothing: the order marked in it stays on
    the site with its codes, and the issue can be reserved again.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    _press(editor_client, revision, 'remove_appearance_order')
    assert _order_buttons(editor_client.get(_form_url(revision))) == {
      **RESTORE_BUTTONS['appearance'],
      **EDIT_AND_REMOVE_BUTTONS['importance']}

    _discard(editor_client, changeset)

    changeset.refresh_from_db()
    assert changeset.state == states.DISCARDED
    assert _site_orders(story) == ON_THE_SITE
    assert not RevisionLock.objects.exists()
    assert _tabs(_issue_page(story.issue)) == ['Name', 'Appearance',
                                               'Importance']
    changeset, revision = _reserved(editor_client, story)
    assert _order_buttons(editor_client.get(_form_url(revision))) == {
      **EDIT_AND_REMOVE_BUTTONS['appearance'],
      **EDIT_AND_REMOVE_BUTTONS['importance']}


@pytest.mark.django_db
def test_preview_has_no_tab_of_a_removed_order(editor_client, story):
    """
    The preview of the issue, which is where the editor sees the
    sequence, shows no tab for an order marked for removal.
    """
    _orders_on_the_site(editor_client, story)
    changeset, revision = _reserved(editor_client, story)
    preview = reverse('preview_revision',
                      kwargs={'model_name': 'issue',
                              'id': changeset.issuerevisions.get().id})
    assert _tabs(editor_client.get(preview)) == ['Name', 'Appearance',
                                                 'Importance']

    _press(editor_client, revision, 'remove_appearance_order')

    assert _tabs(editor_client.get(preview)) == ['Name', 'Importance']
