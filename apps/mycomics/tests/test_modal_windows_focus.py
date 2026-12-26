"""The windows that open over a page take the keyboard focus.

The browser moves the focus into a <dialog> opened with showModal(), keeps
it there, closes it on Escape and gives the focus back. The tests read
that each window of the site is such a dialog.
"""
from html.parser import HTMLParser
from runpy import run_path

import pytest
from django.core.management import call_command
from django.template.loader import render_to_string
from django.test import override_settings
from django.urls import include, path

from apps.gcd.models import CreatorNameDetail, CreditType, Issue, StoryCredit
from apps.gcd.models.issue import IssueCredit
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem

# apps.mycomics.urls has the views of the pages only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]

VOID = {'area', 'br', 'col', 'hr', 'img', 'input', 'link', 'meta'}

# The address of each window, and whether its content can scroll.
WINDOWS = {
    'source of a sequence credit': ('/credit/{credit}/source/', False),
    'source of an issue credit': (
        '/issue_credit/{issue_credit}/source/', False),
    'history of a sequence credit': ('/story/{story}/script/history/', False),
    'history of an issue credit': ('/issue/{issue}/editing/history/', False),
    'preview of an issue': ('/issue/{issue}/modal/', False),
    'preview of a sequence': ('/story/{story}/modal/', False),
    'edit an item': ('/item/{item}/collection/1/edit/', True),
    'delete an item': ('/item/{item}/collection/1/delete/', False),
    'move an item': ('/item/{item}/collection/1/move/', True),
    'move the selected items': (
        '/collection/1/move_or_delete_items/?action=move&items={item}',
        True),
    'remove the selected items': (
        '/collection/1/move_or_delete_items/?action=delete&items={item}',
        True),
    'move without a selection': (
        '/collection/1/move_or_delete_items/?action=move', True),
    'edit a collection': ('/collection/edit/1/', True),
    'edit the shown items': ('/collection/1/edit_items/', True),
}


class _Tree(HTMLParser):
    """The elements of a page, each with its attributes and ancestors."""

    def __init__(self, text):
        """Reads the text of the page."""
        super().__init__()
        self.open, self.elements = [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        """Keeps an element with the ones that are open around it."""
        element = (tag, {name: ' '.join((value or '').split())
                         for name, value in attrs})
        self.elements.append((*element, list(self.open)))
        if tag not in VOID:
            self.open.append(element)

    def handle_endtag(self, tag):
        """Closes the last open element of the name."""
        for index in range(len(self.open) - 1, -1, -1):
            if self.open[index][0] == tag:
                del self.open[index:]
                break

    def only(self, tag, **wanted):
        """The one element of the name that has the attributes."""
        found = [(attrs, around) for name, attrs, around in self.elements
                 if name == tag and wanted.items() <= attrs.items()]
        assert len(found) == 1, f'{len(found)} <{tag}> with {wanted}'
        return found[0]


@pytest.fixture
def ids(client, db, settings):
    """The records behind each window, seen by the owner of collection 1."""
    settings.ROOT_URLCONF = __name__
    call_command('seed_development_data', verbosity=0)
    credit = StoryCredit.objects.first()
    credit.is_sourced, credit.sourced_by = True, 'Some source'
    credit.save()
    issue = credit.story.issue
    editing = CreditType.objects.get_or_create(
        name='editing', defaults={'sort_code': 6})[0]
    issue_credit = IssueCredit.objects.create(
        issue=issue, creator=CreatorNameDetail.objects.first(),
        credit_type=editing, is_sourced=True, sourced_by='Some source')
    item = CollectionItem.objects.create(issue=issue)
    item.collections.add(1)
    client.force_login(Collection.objects.get(pk=1).collector.user)
    return {'credit': credit.id, 'issue_credit': issue_credit.id,
            'story': credit.story_id, 'issue': issue.id, 'item': item.id}


def _check_window(text, scrolls):
    """The text is one window that the browser opens as a modal dialog."""
    tree = _Tree(text)
    dialog, _ = tree.only('dialog')
    assert dialog['hx-on::load'].startswith('this.showModal();'
                                            if scrolls else
                                            'this.showModal()')
    assert dialog['hx-on:close'] == 'this.remove()'
    window, around = tree.only('div', id='modal')
    # The window closes the element right around it.
    assert around == [('dialog', dialog)]
    assert window['_'] == ('on closeModal add .closing then wait for '
                           'animationend then call my.parentNode.close()')
    # Only the window shows, not the shade that the browser adds, and a
    # screen reader does not see an element that does not show.
    assert dialog['class'].split() == ['invisible']
    assert 'visible' in window['class'].split()
    assert (window['role'], window['aria-modal']) == ('dialog', 'true')
    # Chromium gives the focus first to a content that scrolls, so there
    # the first field is asked for by name.
    assert ('overflow-y-auto' in window['class'].split()) == scrolls
    assert (".focus()" in dialog['hx-on::load']) == scrolls
    closers = [attrs for tag, attrs, around in tree.elements
               if attrs.get('_') == 'on click trigger closeModal'
               and ('div', window) in around]
    assert len(closers) == 2  # outside of the content, and its button


@pytest.mark.parametrize('name', WINDOWS)
def test_window_is_a_modal_dialog(client, ids, name):
    """Asked by htmx, the address answers with a window that takes the
    focus, closes on Escape and gives the focus back."""
    address, scrolls = WINDOWS[name]
    response = client.get(address.format(**ids),
                          headers={'HX-Request': 'true'})
    assert response.status_code == 200
    _check_window(response.content.decode(), scrolls)


def test_unused_issue_window_is_the_same(ids):
    """The copy of the issue window that no page opens is a dialog too."""
    _check_window(render_to_string(
        'gcd/bits/tw_issue_modal.html',
        {'issue': Issue.objects.get(id=ids['issue'])}), False)


@pytest.mark.parametrize('address', [
    '/item/{item}/collection/1/view/', '/collection/1/'])
def test_page_moves_no_focus_itself(client, ids, address):
    """The page behind has no script of its own that moves the focus."""
    response = client.get(address.format(**ids))
    assert response.status_code == 200
    body, _ = _Tree(response.content.decode()).only('body')
    assert body == {}
