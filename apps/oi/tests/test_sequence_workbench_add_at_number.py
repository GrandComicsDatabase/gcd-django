# -*- coding: utf-8 -*-
"""The At Number field of the band above the sequence table.

On the issue change page, next to "+ Quick Add Sequence" and "Add
Sequence & Edit", the band shows the label "At Number", a field with
the number of the new sequence and the sentence "(1.5 will go between
1 & 2; -1 will go before 0)". The field starts at the next sequence
number and follows the sequences until the user types a number; both
add buttons put the new sequence at the number typed. After + Quick Add
Sequence at a typed number the field shows the number after the new row,
so that several adds in a row stay in the order of the adds.

Sources: the request for this page, point 8 (the "at number" field
with the text "(1.5 will go between 1 & 2; -1 will go before 0)",
prefilled with next_sequence_number; it applies to both buttons; on the
base it is a hidden field and must become visible); the design of the
buttons (label "At Number" in title case, field
name="added_sequence_number" with data-next-sequence,
inputmode="decimal", class w-16, the sentence in text-gray-600 with no
text size class, so that sizes stay as on the site; the number follows
the sequences only until the user has typed it; Quick Add moves the
added row with placeSequence); the wiki page Sequence_Number for
decimals and negatives.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import resolve, reverse

from apps.oi.models import CTYPES, StoryRevision
from apps.oi.sequence_workbench import (add_sequence, sequence_version,
                                        workbench_context)
from apps.oi.tests.test_sequence_workbench_add_buttons import (  # noqa: F401
    _Tree, _add_and_edit, _add_story_form, _only, _page, _quick_add,
    reference_types, workbench)

SENTENCE = '(1.5 will go between 1 & 2; -1 will go before 0)'
FIELD_NAME = 'added_sequence_number'
# the visible field of the number of the new sequence
NUMBER_FIELD = '[data-next-sequence]'
# the font size classes of Tailwind; sizes stay as on the site
TEXT_SIZE = re.compile(r'^text-(xs|sm|base|lg|[2-9]?xl)$')

SEQUENCE_WORKBENCH_JS = Path(settings.STATICFILES_DIRS[0], 'js',
                             'sequence_workbench.js')
PAGE_JS = Path(__file__).with_name('sequence_workbench_page.js')
NODE = shutil.which('node')
COMIC_STORY = 19


def _words(text):
    """The text with its runs of spaces and line breaks as one space."""
    return ' '.join(text.split())


def _classes(element):
    """The class names of the element."""
    return element.attrs.get('class', '').split()


def _number_field(tree, changeset, issue):
    """The field of the add_story form that holds the new number."""
    form = _add_story_form(tree, changeset, issue)
    return _only(form.find_all(
        lambda e: 'data-next-sequence' in e.attrs),
        'field %s in the form of add_story' % NUMBER_FIELD)


def _is_shown(element):
    """Whether the element is visible: not hidden by type or class.

    An input of type hidden, the hidden attribute, or a class hidden or
    sr-only on the element or on one of its parents hide it.
    """
    if element.tag == 'input' and element.attrs.get('type') == 'hidden':
        return False
    while element is not None:
        if 'hidden' in element.attrs or \
           {'hidden', 'sr-only'} & set(_classes(element)):
            return False
        element = element.parent
    return True


def _sentence(tree):
    """The innermost element whose text is the sentence of the field."""
    found = tree.root.find_all(lambda e: _words(e.text()) == SENTENCE)
    innermost = [e for e in found
                 if not any(other is not e and e.contains(other)
                            for other in found)]
    return _only(innermost, 'element with the sentence')


def _label(tree):
    """The label whose text is At Number."""
    return _only(tree.root.find_all(
        lambda e: e.tag == 'label' and _words(e.text()) == 'At Number'),
        'label At Number')


def test_number_field_is_shown_with_the_next_number(workbench):  # noqa: F811
    """The number of the new sequence is a visible field, prefilled.

    The request, point 8: prefilled with next_sequence_number; on the
    base it is a hidden field and must become visible; the design: the
    field is name="added_sequence_number" with data-next-sequence.
    """
    changeset, issue, user = workbench
    tree = _Tree(_page(changeset, user))
    field = _number_field(tree, changeset, issue)

    assert field.tag == 'input'
    assert _is_shown(field), 'the field %s is hidden' % FIELD_NAME
    assert 'data-next-sequence' in field.attrs
    assert field.attrs.get('value') == str(issue.next_sequence_number())


def test_number_field_opens_the_decimal_keypad(workbench):  # noqa: F811
    """The field takes decimals on phones and has the width w-16.

    The design: inputmode="decimal", class w-16; the wiki page
    Sequence_Number and the sentence of the request use decimals (1.5).
    """
    changeset, issue, user = workbench
    tree = _Tree(_page(changeset, user))
    field = _number_field(tree, changeset, issue)

    assert field.attrs.get('inputmode') == 'decimal'
    assert 'w-16' in _classes(field)


def test_number_field_has_the_label_at_number(workbench):  # noqa: F811
    """A label "At Number", in title case, names the field.

    The request, point 8: the field "at number"; the design: label "At
    Number" (labels in title case). The label is tied to the field, by
    its for attribute or by holding it.
    """
    changeset, issue, user = workbench
    tree = _Tree(_page(changeset, user))
    field = _number_field(tree, changeset, issue)
    label = _label(tree)

    assert label.contains(field) or (
        field.attrs.get('id')
        and label.attrs.get('for') == field.attrs['id']), \
        'the label At Number is not tied to the field'


def test_sentence_of_the_field_in_gray_without_text_size(
        workbench):  # noqa: F811
    """The sentence of the request, word for word, in text-gray-600.

    The request, point 8: the text "(1.5 will go between 1 & 2; -1 will
    go before 0)"; the design: the sentence in text-gray-600, with no
    class of text size (sizes stay as on the site).
    """
    changeset, issue, user = workbench
    tree = _Tree(_page(changeset, user))
    sentence = _sentence(tree)

    assert 'text-gray-600' in _classes(sentence)
    assert not [name for name in _classes(sentence)
                if TEXT_SIZE.match(name)]


def test_field_follows_the_add_buttons_and_comes_before_copy(
        workbench):  # noqa: F811
    """Quick Add, Add Sequence & Edit, At Number, field, sentence, Copy.

    The request, point 8: in this order, + Quick Add Sequence, Add
    Sequence & Edit, the "at number" field with its text; then, in the
    same band, Copy Sequences From Other Issues.
    """
    changeset, issue, user = workbench
    tree = _Tree(_page(changeset, user))
    form = _add_story_form(tree, changeset, issue)
    order = [
        ('+ Quick Add Sequence', _quick_add(tree)),
        ('Add Sequence & Edit', _add_and_edit(tree, form)),
        ('At Number', _label(tree)),
        ('the field', _number_field(tree, changeset, issue)),
        ('the sentence', _sentence(tree)),
        ('Copy Sequences From Other Issues', _only(tree.root.find_all(
            lambda e: e.attrs.get('name') == 'copy'), 'Copy')),
    ]

    places = [element.order for name, element in order]
    assert places == sorted(places), \
        'not in this order: %s' % ', '.join(name for name, _ in order)


@pytest.fixture
def four_sequences(workbench):  # noqa: F811
    """An issue change with four comic stories numbered 0 to 3.

    No cover, so that the script keeps no row first by its type. The
    user holds the change and may reserve, as + Quick Add Sequence
    needs. Gives the changeset, the issue revision, the user and the
    ids of the sequences in their order.
    """
    changeset, issue, user = workbench
    assert changeset.indexer == user
    user.user_permissions.add(Permission.objects.get(codename='can_reserve'))
    story = issue.ordered_story_revisions().first()
    StoryRevision.clone_revision(story, changeset, issue)
    StoryRevision.clone_revision(story, changeset, issue)
    stories = list(issue.ordered_story_revisions())
    assert len(stories) == 4
    for number, revision in enumerate(stories):
        revision.sequence_number = number
        revision.type_id = COMIC_STORY
        revision.save()
    # a fresh user, with no permissions cached before the one added
    return (changeset, issue, User.objects.get(pk=user.pk),
            [revision.id for revision in stories])


def _json_tree(element):
    """The children of an element of _Tree, as JSON for the Node page."""
    return [child if isinstance(child, str) else {
        'tag': child.tag,
        'attrs': {name: '' if value is None else value
                  for name, value in child.attrs.items()},
        'children': _json_tree(child)} for child in element.children]


def _rendered_page(changeset, user):
    """The issue change page as a browser gets it, with its CSRF token."""
    request = RequestFactory().get(reverse('edit',
                                           kwargs={'id': changeset.id}))
    request.user = user
    return render_to_string('oi/edit/issue_changeset.html', {
        'changeset': changeset, 'user': user, 'CTYPES': CTYPES,
        **workbench_context(changeset)}, request=request)


def _quick_add_reply(changeset, issue, user):
    """What the server answers to + Quick Add Sequence, for real.

    Calls the view add_sequence as the script does (issue and version
    of the page), so that the sequence is added to the database; gives
    the address of the view and its reply.
    """
    url = reverse('add_changeset_sequence', kwargs={'id': changeset.id})
    request = RequestFactory().post(url, data=json.dumps({
        'issue': issue.id, 'version': sequence_version(changeset)}),
        content_type='application/json')
    request.user = user
    response = add_sequence(request, changeset.id)
    assert response.status_code == 200, response.content
    return url, json.loads(response.content)


def _run_page(page, steps, report=(), replies=None, wait=()):
    """Run sequence_workbench.js in Node on the rendered page.

    steps: what the user does (see sequence_workbench_page.js); report:
    the selectors whose value is printed; replies: the server's answers
    by address, as (status, body), or a list of them for the requests
    to that address in order; wait: the addresses whose answer comes
    only at the step "answer". Returns the rows of the table, as
    [id, value of its number field] in their order, the values of
    report, the error line of the page and the requests of the script.
    """
    fragments = {}
    answers = {}
    for url, given in (replies or {}).items():
        several = isinstance(given, list)
        answers[url] = []
        for status, body in given if several else [given]:
            answers[url].append({'status': status, 'body': body,
                                 'wait': url in wait})
            if 'row_html' in body:
                fragments[body['row_html']] = _json_tree(
                    _Tree(body['row_html']).root)
        if not several:
            answers[url] = answers[url][0]
    payload = {
        'page': _json_tree(_Tree(page).root), 'fragments': fragments,
        'replies': answers, 'steps': steps,
        'report': list(report)}
    result = subprocess.run(
        [NODE, str(PAGE_JS), str(SEQUENCE_WORKBENCH_JS)],
        input=json.dumps(payload), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _run_with_server(page, steps, user, report=(), wait=()):
    """Run the page as _run_page, with the views as the server.

    Each run gives one more request that has no answer yet; its view
    answers it for real, on what the requests before it saved. The run
    where every request has its answer is the one returned.
    """
    replies = {}
    answered = 0
    while True:
        result = _run_page(page, steps, report, replies, wait)
        if len(result['requests']) == answered:
            return result
        sent = result['requests'][answered]
        request = RequestFactory().post(
            sent['url'], data=sent['body'], content_type='application/json')
        request.user = user
        view = resolve(sent['url'])
        response = view.func(request, *view.args, **view.kwargs)
        replies.setdefault(sent['url'], []).append(
            (response.status_code, json.loads(response.content)))
        answered += 1


def _added_rows(changeset, ids):
    """The ids of the sequences added to ids, in the order of the adds."""
    return list(changeset.storyrevisions.exclude(id__in=ids)
                .order_by('id').values_list('id', flat=True))


def _numbered(ids):
    """The rows in the order of ids, numbered again from 0, as on the page.
    """
    return [[row_id, str(number)] for number, row_id in enumerate(ids)]


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('typed, place', [
    # 1.5 goes between 1 and 2
    ('1.5', 2),
    # -1 goes before 0
    ('-1', 0),
])
def test_quick_add_puts_the_new_row_at_the_number_typed(four_sequences,
                                                        typed, place):
    """+ Quick Add Sequence puts the new row at the number typed.

    The request, point 8: the field applies to both buttons, with the
    sentence "(1.5 will go between 1 & 2; -1 will go before 0)"; the
    design: Quick Add moves the added row with placeSequence, so 1.5
    puts the new row between 1 and 2; wiki Sequence_Number for decimals
    and negatives. Then the rows are numbered again from 0.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    url, reply = _quick_add_reply(changeset, issue, user)
    steps = [
        {'type': 'type', 'selector': NUMBER_FIELD, 'value': typed},
        {'type': 'click', 'selector': '[data-add-sequence]'},
    ]

    result = _run_page(page, steps, replies={url: (200, reply)})

    order = ids[:place] + [reply['row_id']] + ids[place:]
    assert result['rows'] == _numbered(order), result['error']


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_quick_add_adds_at_the_end_with_the_number_proposed(four_sequences):
    """+ Quick Add Sequence adds at the end when no number is typed.

    At Number opens with the next number, so one click adds the row
    after the last one, from the band above the table; then the field
    shows the next number again.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    url, reply = _quick_add_reply(changeset, issue, user)

    result = _run_page(
        page, [{'type': 'click', 'selector': '[data-add-sequence]'}],
        report=[NUMBER_FIELD], replies={url: (200, reply)})

    assert result['rows'] == _numbered(ids + [reply['row_id']])
    assert result['error'] == ''
    assert result['values'][NUMBER_FIELD] == '5'


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_number_typed_is_not_rewritten_by_the_page(four_sequences):
    """The field follows the sequences only until a number is typed.

    The design: the number follows the sequences only until the user
    has typed it; so a value typed in the field does not change after
    calculate(). Moving a row runs calculate(): untouched, the field
    shows the next number (4 after four rows); typed, it keeps what was
    typed.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    field = NUMBER_FIELD
    move = {'type': 'type', 'value': '0',
            'selector': '[data-row="%d"] [data-sequence]' % ids[3]}

    untouched = _run_page(page, [move], report=[field])
    typed = _run_page(
        page, [{'type': 'type', 'selector': field, 'value': '2.5'}, move],
        report=[field])

    moved = _numbered([ids[3]] + ids[:3])
    assert untouched['rows'] == moved
    assert untouched['values'][field] == '4'
    assert typed['rows'] == moved
    assert typed['values'][field] == '2.5'


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_three_quick_adds_in_the_middle_stay_in_their_order(four_sequences):
    """Adds in a row after one typed number stay in the order of the adds.

    An editor types 2 and adds three sequences: the first goes to 2, and
    At Number then shows the number after the new row, so the next one
    goes just after it.
    """
    changeset, issue, user, ids = four_sequences
    add = {'type': 'click', 'selector': '[data-add-sequence]'}

    result = _run_with_server(
        _rendered_page(changeset, user),
        [{'type': 'type', 'selector': NUMBER_FIELD, 'value': '2'},
         add, add, add], user, report=[NUMBER_FIELD])

    added = _added_rows(changeset, ids)
    assert len(added) == 3, result['error']
    assert result['rows'] == _numbered(ids[:2] + added + ids[2:])
    assert result['error'] == ''
    assert result['values'][NUMBER_FIELD] == '5'


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('typed, after', [('1.5', '3'), ('-1', '1')])
def test_quick_add_shows_the_number_after_the_new_row(four_sequences, typed,
                                                      after):
    """At Number counts from the place of the new row, not from the text.

    1.5 puts the row between 1 and 2, where it gets the number 2; -1
    puts it first, with the number 0.
    """
    changeset, issue, user, ids = four_sequences

    result = _run_with_server(
        _rendered_page(changeset, user),
        [{'type': 'type', 'selector': NUMBER_FIELD, 'value': typed},
         {'type': 'click', 'selector': '[data-add-sequence]'}],
        user, report=[NUMBER_FIELD])

    assert result['error'] == ''
    assert result['values'][NUMBER_FIELD] == after


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
def test_refused_quick_add_keeps_the_number_typed(four_sequences):
    """An add that the server refuses changes nothing in At Number.

    The sequences changed after the page was opened, so the server
    refuses the add: no row, the error on the page, the same number.
    """
    changeset, issue, user, ids = four_sequences
    page = _rendered_page(changeset, user)
    story = StoryRevision.objects.get(pk=ids[0])
    story.title = 'Changed in another tab'
    story.save()

    result = _run_with_server(
        page, [{'type': 'type', 'selector': NUMBER_FIELD, 'value': '2'},
               {'type': 'click', 'selector': '[data-add-sequence]'}],
        user, report=[NUMBER_FIELD])

    assert len(result['requests']) == 1
    assert result['error'] != ''
    assert result['rows'] == _numbered(ids)
    assert _added_rows(changeset, ids) == []
    assert result['values'][NUMBER_FIELD] == '2'


@pytest.mark.skipif(NODE is None, reason='the script runs in Node.js')
@pytest.mark.parametrize('later', ['3', '1'])
def test_number_typed_during_a_quick_add_is_kept(four_sequences, later):
    """A number typed while the add is on its way stays in At Number.

    The click saves a pending title first; meanwhile the user types a
    number for the next add, also the same one again. The row goes to
    the number shown at the click.
    """
    changeset, issue, user, ids = four_sequences
    save = reverse('save_changeset_sequences', kwargs={'id': changeset.id})

    result = _run_with_server(
        _rendered_page(changeset, user),
        [{'type': 'type', 'selector': NUMBER_FIELD, 'value': '1'},
         {'type': 'type', 'value': 'A new title',
          'selector': '[data-row="%d"] [data-field="title"]' % ids[0]},
         {'type': 'click', 'selector': '[data-add-sequence]'},
         {'type': 'edit', 'selector': NUMBER_FIELD, 'value': later},
         {'type': 'answer'}],
        user, report=[NUMBER_FIELD], wait=[save])

    added = _added_rows(changeset, ids)
    assert result['error'] == ''
    assert result['rows'] == _numbered(ids[:1] + added + ids[1:])
    assert result['values'][NUMBER_FIELD] == later
