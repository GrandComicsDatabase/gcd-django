"""The windows that open over a page take the keyboard focus.

The browser moves the focus into a <dialog> opened with showModal(), keeps
it there, closes it on Escape and gives the focus back. The tests read
that each window of the site is such a dialog.
"""
from html.parser import HTMLParser
from runpy import run_path
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.template.loader import render_to_string
from django.test import RequestFactory, override_settings
from django.urls import include, path

from apps.gcd.models import (
    CreatorNameDetail, CreditType, StoryCredit, StoryType)
from apps.gcd.models.issue import IssueCredit
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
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
# first. Chromium gives the focus first to a content that scrolls, so a
# window with a form asks by name for the first field that a person sees.
READER = 'this.open = false; this.showModal()'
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
    'delete an item': ('/item/{item}/collection/1/delete/', FIELDS),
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
    """The records behind each window, seen by the owner of collection 1.
    The types have the numbers by which the pages find them."""
    settings.ROOT_URLCONF = __name__
    script, editing = [CreditType.objects.get_or_create(
        pk=CREDIT_TYPES[name], defaults={
            'name': name, 'sort_code': CREDIT_TYPES[name]})[0]
        for name in ('script', 'editing')]
    call_command('seed_development_data', verbosity=0)
    credit = StoryCredit.objects.first()
    credit.is_sourced, credit.sourced_by = True, 'Some source'
    credit.credit_type = script
    credit.save()
    story, issue = credit.story, credit.story.issue
    story.type = StoryType.objects.get_or_create(
        pk=STORY_TYPES['comic story'],
        defaults={'name': 'comic story', 'sort_code': 19})[0]
    story.save()
    issue_credit = IssueCredit.objects.create(
        issue=issue, creator=CreatorNameDetail.objects.first(),
        credit_type=editing, is_sourced=True, sourced_by='Some source')
    item = CollectionItem.objects.create(issue=issue)
    item.collections.add(1)
    client.force_login(Collection.objects.get(pk=1).collector.user)
    return {'credit': credit.id, 'issue_credit': issue_credit.id,
            'story': credit.story_id, 'issue': issue.id, 'item': item.id,
            'creator': credit.creator.creator_id, 'series': issue.series_id}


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
    [content] = [attrs['class'].split() for tag, attrs, around
                 in tree.elements if around[-1:] == [('div', window)]
                 and 'modal-content' in attrs.get('class', '')]
    # On a small screen every part of the content can be reached. It scrolls
    # by itself: the dark area around it stays, and a click there closes.
    assert 'overflow-y-auto' in content
    assert 'overflow-y-auto' not in window['class'].split()
    # Before its stylesheet is there, the page does not show through.
    assert 'bg-white' in content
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
    a table and has two stylesheets more, which modal.css follows. htmx and
    the stylesheet of the site are in a head, which htmx leaves out: the
    page has them already, and must not load htmx a second time."""
    response = client.get(WINDOWS[name][0].format(**ids),
                          headers={'HX-Request': 'true'})
    elements = _Tree(response.content.decode()).elements
    htmx, hyperscript = [
        (attrs['src'], ('head', {}) in around)
        for tag, attrs, around in elements
        if tag == 'script' and 'src' in attrs]
    assert (htmx[0].endswith('js/htmx.min.js'), htmx[1]) == (True, True)
    assert ('hyperscript' in hyperscript[0], hyperscript[1]) == (True, False)
    table = ['listing.css', 'edit.css'] if 'history' in name else []
    links = [(attrs['href'].rsplit('/', 1)[-1], ('head', {}) in around)
             for tag, attrs, around in elements if tag == 'link']
    assert links == [('output.css', True)] + [
        (name, False) for name in table + ['modal.css']]


@pytest.mark.parametrize('name', [
    name for name, (_, opening) in WINDOWS.items() if opening == READER])
def test_address_opened_without_htmx_shows_the_window(client, ids, name):
    """A browser that opens the address of a window for a reader, not from a
    page that has htmx, shows the content: a closed dialog would hide it.
    The styles of the site hide the frame that a browser draws around a
    dialog. The windows that the content opens need htmx in the head."""
    response = client.get(WINDOWS[name][0].format(**ids))
    assert response.status_code == 200
    text = response.content.decode()
    tree = _Tree(text)
    _, around = tree.only('div', id='modal')
    assert [tag for tag, attrs in around if 'open' not in attrs] == []
    assert [attrs['href'].rsplit('/', 1)[-1]
            for tag, attrs, around in tree.elements
            if tag == 'link' and ('head', {}) in around] == ['output.css']
    windows = opened_windows(text)
    if name == 'preview of a sequence':
        assert windows == {
            WINDOWS[opened][0].format(**ids) for opened in (
                'source of a sequence credit', 'history of a sequence credit')}
    assert [attrs['src'].rsplit('/', 1)[-1]
            for tag, attrs, around in tree.elements
            if tag == 'script' and ('head', {}) in around] == ['htmx.min.js']


def opened_windows(text, whole_page=True):
    """The addresses of the windows that the page opens. Tab reaches each
    element that opens one: a button, or a link with an address. Without
    htmx, which a page loads once, a click there would do nothing."""
    elements = _Tree(text).elements
    openers = [(tag, attrs) for tag, attrs, _ in elements
               if (attrs.get('hx-target'), attrs.get('hx-swap')) == (
                   'body', 'beforeend')]
    assert [(tag, attrs) for tag, attrs in openers
            if not (tag == 'button' and attrs.get('type') == 'button'
                    or tag == 'a' and attrs.get('href'))] == []
    if openers and whole_page:
        assert [tag for tag, attrs, _ in elements
                if attrs.get('src', '').endswith('js/htmx.min.js')] == [
                    'script']
    return {attrs['hx-get'] for _, attrs in openers}


@pytest.mark.parametrize('page, windows', [
    ('/issue/{issue}/', ['source of a sequence credit',
                         'source of an issue credit',
                         'history of a sequence credit',
                         'history of an issue credit']),
    ('/creator/{creator}/issues/', ['preview of an issue']),
    ('/creator/{creator}/sequences/', ['preview of a sequence']),
    ('/series/{series}/overview/', ['preview of an issue',
                                    'preview of a sequence']),
])
def test_keyboard_reaches_what_opens_a_window(client, ids, page, windows):
    """On each kind of page, Tab stops on what opens a window, and the
    browser can give the focus back to it."""
    response = client.get(page.format(**ids))
    assert response.status_code == 200
    assert {WINDOWS[name][0].format(**ids) for name in windows} <= (
        opened_windows(response.content.decode()))


def shown_by_a_search(story):
    """The results of a search that found the story and its issue, and the
    entry of the issue in the table of the sequences that a search found."""
    request = RequestFactory().get('/searchNew/', {'q': 'x'})
    request.user = AnonymousUser()
    results = [SimpleNamespace(model_name='issue', object=story.issue),
               SimpleNamespace(model_name='story', object=story)]
    page = SimpleNamespace(object_list=results)
    story_row = {'record': SimpleNamespace(
        object=SimpleNamespace(issue=story.issue))}
    return (
        render_to_string('search/tw_search.html', {
            'query': 'q=x', 'paginator': SimpleNamespace(count=2),
            'page': page, 'facets': {}, 'selected': [], 'sort': '',
            'facet_page': ''}, request=request),
        render_to_string('gcd/bits/hs_sortable_issue_entry.html', story_row,
                         request=request))


def test_keyboard_reaches_the_previews_of_a_search(ids):
    """The same for "[ISSUE]" and "[STORY]" in the results of a search, and
    for the preview in the table of the sequences that a search found."""
    issue, sequence = [
        WINDOWS[name][0].format(**ids)
        for name in ('preview of an issue', 'preview of a sequence')]
    results, entry = shown_by_a_search(
        StoryCredit.objects.get(pk=ids['credit']).story)
    assert opened_windows(results) == {issue, sequence}
    assert opened_windows(entry, whole_page=False) == {issue}


@pytest.mark.parametrize('address', [
    '/item/{item}/collection/1/view/', '/collection/1/'])
def test_page_moves_no_focus_itself(client, ids, address):
    """The page behind has no script of its own that moves the focus."""
    response = client.get(address.format(**ids))
    assert response.status_code == 200
    body, _ = _Tree(response.content.decode()).only('body')
    assert body == {}
