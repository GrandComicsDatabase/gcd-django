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

# What a window does when htmx has put it in the page. The answer for a
# reader also shows when a browser opens its address without htmx: its
# dialog is open, and showModal() refuses an open dialog, so it closes
# first. Chromium gives the focus first to a content that scrolls, so there
# the first field that a person sees is asked for by name.
READER = 'this.open = false; this.showModal()'
BUTTONS = 'this.showModal()'
FIELDS = ("this.showModal(); htmx.find(this, 'select, textarea, "
          "input:not([type=hidden])') ?.focus()")

# The address of each window, and how it opens.
WINDOWS = {
    'source of a sequence credit': ('/credit/{credit}/source/', READER),
    'source of an issue credit': (
        '/issue_credit/{issue_credit}/source/', READER),
    'history of a sequence credit': ('/story/{story}/script/history/', READER),
    'history of an issue credit': ('/issue/{issue}/editing/history/', READER),
    'preview of an issue': ('/issue/{issue}/modal/', READER),
    'preview of a sequence': ('/story/{story}/modal/', READER),
    'edit an item': ('/item/{item}/collection/1/edit/', FIELDS),
    'delete an item': ('/item/{item}/collection/1/delete/', BUTTONS),
    'move an item': ('/item/{item}/collection/1/move/', FIELDS),
    'move the selected items': (
        '/collection/1/move_or_delete_items/?action=move&items={item}',
        FIELDS),
    'remove the selected items': (
        '/collection/1/move_or_delete_items/?action=delete&items={item}',
        FIELDS),
    'move without a selection': (
        '/collection/1/move_or_delete_items/?action=move', FIELDS),
    'edit a collection': ('/collection/edit/1/', FIELDS),
    'edit the shown items': ('/collection/1/edit_items/', FIELDS),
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


def _check_window(text, opening):
    """The text is one window that the browser opens as a modal dialog."""
    tree = _Tree(text)
    dialog, _ = tree.only('dialog')
    assert dialog['hx-on::load'] == opening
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
    assert ('overflow-y-auto' in window['class'].split()) == (
        opening == FIELDS)
    closers = [attrs for tag, attrs, around in tree.elements
               if attrs.get('_') == 'on click trigger closeModal'
               and ('div', window) in around]
    assert len(closers) == 2  # outside of the content, and its button


@pytest.mark.parametrize('name', WINDOWS)
def test_window_is_a_modal_dialog(client, ids, name):
    """Asked by htmx, the address answers with a window that takes the
    focus, closes on Escape and gives the focus back."""
    address, opening = WINDOWS[name]
    response = client.get(address.format(**ids),
                          headers={'HX-Request': 'true'})
    assert response.status_code == 200
    _check_window(response.content.decode(), opening)


@pytest.mark.parametrize('name', WINDOWS)
def test_window_brings_its_script_and_styles(client, ids, name):
    """The buttons of a window need the script, its look the stylesheet: a
    page that opens a window need not have them. The history of a credit is
    a table and has two stylesheets more, which modal.css follows."""
    response = client.get(WINDOWS[name][0].format(**ids),
                          headers={'HX-Request': 'true'})
    elements = _Tree(response.content.decode()).elements
    [script] = [attrs['src'] for tag, attrs, _ in elements
                if tag == 'script' and 'src' in attrs]
    assert 'hyperscript' in script
    table = ['listing.css', 'edit.css'] if 'history' in name else []
    assert [attrs['href'].rsplit('/', 1)[-1] for tag, attrs, _ in elements
            if tag == 'link'] == table + ['modal.css']


@pytest.mark.parametrize('name', [
    name for name, (_, opening) in WINDOWS.items() if opening == READER])
def test_address_opened_without_htmx_shows_the_window(client, ids, name):
    """A browser that opens the address of a window for a reader, without
    htmx, shows the content: a closed dialog would hide it."""
    response = client.get(WINDOWS[name][0].format(**ids))
    assert response.status_code == 200
    _, around = _Tree(response.content.decode()).only('div', id='modal')
    assert [tag for tag, attrs in around if 'open' not in attrs] == []


def test_unused_issue_window_is_the_same(ids):
    """The copy of the issue window that no page opens is a dialog too."""
    _check_window(render_to_string(
        'gcd/bits/tw_issue_modal.html',
        {'issue': Issue.objects.get(id=ids['issue'])}), READER)


@pytest.mark.parametrize('address', [
    '/item/{item}/collection/1/view/', '/collection/1/'])
def test_page_moves_no_focus_itself(client, ids, address):
    """The page behind has no script of its own that moves the focus."""
    response = client.get(address.format(**ids))
    assert response.status_code == 200
    body, _ = _Tree(response.content.decode()).only('body')
    assert body == {}
