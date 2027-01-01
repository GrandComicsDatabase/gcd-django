"""The items of a My Comics collection sorted by when they were added."""
import importlib
import re
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import polib
import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches, reverse
from django.utils.functional import Promise
from django.utils.html import escape

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem, Collector, \
                                 ConditionGradeScale, Location, \
                                 PurchaseLocation
from apps.stddata.models import Country, Language

# The series of the issues, in the order in which the issues are created, in
# which their items are created in the want collection, and in which all but
# Foxtrot move on to the have collection. No order follows from another, nor
# from the names.
ISSUES = ['Delta', 'Alpha', 'Echo', 'Foxtrot', 'Bravo', 'Charlie']
ITEMS = ['Foxtrot', 'Echo', 'Bravo', 'Delta', 'Alpha', 'Charlie']
OLDEST_FIRST = ['Charlie', 'Echo', 'Alpha', 'Delta', 'Bravo']
NEWEST_FIRST = ['Bravo', 'Delta', 'Alpha', 'Echo', 'Charlie']
BY_NAME = ['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo']
# The series of the other publisher.
OTHERS = ['Alpha', 'Bravo', 'Echo']

# The signs of the grid after the name of the sorted column, and of the links
# to the next page or item and to the previous item.
ARROWS = ' \u25bc\u25b2'
NEXT = chr(5171)
PREVIOUS = chr(5176)

# The start of the message of a filter for a value that is not offered.
INVALID = 'Select a valid choice'

# The queries of the default page of the have collection for its owner, with
# two of the five items on the page, measured on beta before the sort.
BETA_QUERIES = 21


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def mycomics_site():
    """All the pages of My Comics exist only with MYCOMICS = True."""
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield
    _reload_urls()


def _collector(name, country, language):
    """A user with an indexer account and the two default collections."""
    user = User.objects.create_user(name.lower().replace(' ', '.'),
                                    first_name=name.split()[0],
                                    last_name=name.split()[1])
    Indexer.objects.create(user=user, country=country, items_per_page=50)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='A Scale'),
      default_language=language)
    return user


@pytest.fixture
def site(db, client, mycomics_site):
    """
    The logged-in owner of a have collection of five items, which moved
    there one by one from the want collection, where one item stays; and
    another collector.
    """
    country = Country.objects.get_or_create(
      id=967, defaults={'code': 'r7', 'name': 'Testland R'})[0]
    language = Language.objects.get_or_create(
      id=967, defaults={'code': 'r7', 'name': 'Testish R'})[0]
    site = SimpleNamespace(country=country, language=language)
    site.publisher, site.other_publisher = [
      Publisher.objects.create(name=name, country=country, year_began=1990)
      for name in ('Test Publisher', 'Other Publisher')]
    site.owner = _collector('Some Owner', country, language)
    site.reader = _collector('Some Reader', country, language)
    site.have = site.owner.collector.default_have_collection
    site.want = site.owner.collector.default_want_collection
    client.force_login(site.owner)
    issues = {name: _issue(site, name) for name in ISSUES}
    site.items = {name: _add(client, issues[name], site.want)
                  for name in ITEMS}
    for name in OLDEST_FIRST:
        response = client.post(
          _item_url('move_item', site.items[name], site.want),
          {'collection': site.have.id, 'move': 'Move'})
        assert response.status_code == 302
    assert site.have.items.count() == 5
    assert list(site.want.items.all()) == [site.items['Foxtrot']]
    return site


def _issue(site, name, number=1, series=None):
    """A new issue, of a new series of the name unless one is given."""
    if series is None:
        publisher = site.other_publisher if name in OTHERS else \
            site.publisher
        series = Series.objects.create(
          name=name, sort_name=name, year_began=1990, country=site.country,
          language=site.language, publisher=publisher,
          is_comics_publication=True, publication_dates='1990')
    return Issue.objects.create(
      number=str(number), series=series, sort_code=number,
      publication_date='1990', key_date='1990-01-00')


def _add(client, issue, collection):
    """Adds the issue to the collection as the page of the issue does, and
    returns the one new item, which is of the issue and only there."""
    before = list(CollectionItem.objects.values_list('id', flat=True))
    response = client.post(
      reverse('my_issue', kwargs={'issue_id': issue.id}),
      {'confirm_selection': 'Add This Issue To Collection',
       'collection_id': collection.id})
    assert response.status_code == 302
    added = list(CollectionItem.objects.exclude(id__in=before))
    assert [item.issue for item in added] == [issue]
    assert list(added[0].collections.all()) == [collection]
    return added[0]


def _item_url(name, item, collection):
    """The address of the named page of the item in the collection."""
    return reverse(name, kwargs={'item_id': item.id,
                                 'collection_id': collection.id})


class _Page(HTMLParser):
    """
    Reads what a reader can use of a page: the links with their text, those
    of the head of the grid, of the cards and those with htmx apart; the
    buttons that ask something with htmx; the forms with the values that
    they send; the values that each list offers; the text of the cards.
    """
    def __init__(self, response):
        """Reads the page of the response."""
        super().__init__()
        self.links = []
        self.head_links = []
        self.card_links = []
        self.htmx_links = []
        self.buttons = []
        self.forms = []
        self.choices = {}
        self.cards = []
        self.in_head = False
        self.form = None
        self.options = None
        self.element = None
        self.card_depth = 0
        self.feed(response.content.decode())
        self.close()

    def handle_starttag(self, tag, attrs):
        """Opens a link, a button, a form, a list of options or a card, or
        keeps the value of a field."""
        attrs = dict(attrs)
        if tag == 'thead':
            self.in_head = True
        elif tag in ('a', 'button'):
            self.element = [tag, attrs, '']
        elif tag == 'form':
            self.form = SimpleNamespace(attrs=attrs, fields=[])
            self.forms.append(self.form)
        elif tag == 'div' and (self.card_depth or 'shadow-md' in
                               attrs.get('class', '').split()):
            if not self.card_depth:
                self.cards.append('')
            self.card_depth += 1
        elif self.form:
            self._field(tag, attrs)

    def _field(self, tag, attrs):
        """Keeps the value that a field of the open form sends as it is."""
        if tag == 'select':
            self.options = [attrs.get('name'), []]
        elif tag == 'option' and self.options:
            self.options[1].append((attrs.get('value', ''),
                                    'selected' in attrs))
        elif tag == 'input' and attrs.get('name'):
            kind = attrs.get('type', 'text')
            if kind in ('checkbox', 'radio'):
                if 'checked' in attrs:
                    self.form.fields.append((attrs['name'],
                                             attrs.get('value', 'on')))
            elif kind not in ('submit', 'button', 'file', 'image'):
                self.form.fields.append((attrs['name'],
                                         attrs.get('value') or ''))

    def handle_data(self, data):
        """Adds the text to the open link, button and card."""
        if self.element:
            self.element[2] += data
        if self.card_depth:
            self.cards[-1] += data

    def handle_endtag(self, tag):
        """Closes what the tag opened."""
        if tag == 'thead':
            self.in_head = False
        elif self.element and tag == self.element[0]:
            _, attrs, text = self.element
            text = ' '.join(text.split())
            if tag == 'button':
                self.buttons.append((text, attrs))
            else:
                self.links.append((text, attrs.get('href', '')))
                if 'hx-get' in attrs:
                    self.htmx_links.append((text, attrs))
                if self.in_head:
                    self.head_links.append(self.links[-1])
                if self.card_depth:
                    self.card_links.append(self.links[-1])
            self.element = None
        elif tag == 'form':
            self.form = None
        elif tag == 'select' and self.options:
            name, options = self.options
            self.choices[name] = [value for value, _ in options]
            if options:
                # Without a selected option the first one is sent.
                chosen = [value for value, selected in options if selected]
                self.form.fields.append((name, (chosen or
                                                [options[0][0]])[0]))
            self.options = None
        elif tag == 'div' and self.card_depth:
            self.card_depth -= 1
            if not self.card_depth:
                self.cards[-1] = ' '.join(self.cards[-1].split())


def _address(response):
    """The address of the page, with its query."""
    request = response.request
    query = request.get('QUERY_STRING', '')
    return request['PATH_INFO'] + ('?' + query if query else '')


def _get(client, url, **headers):
    """The page of the address."""
    response = client.get(url, **headers)
    assert response.status_code == 200
    return response


def _view(client, collection):
    """The page of the collection as the links to it open it."""
    return _get(client, reverse('view_collection',
                                kwargs={'collection_id': collection.id}))


def _click(client, response, column):
    """The page that the name of the column above the covers leads to."""
    found = [href for text, href in _Page(response).head_links
             if text.strip(ARROWS) == column]
    assert len(found) == 1, 'links "%s" above the covers: %s' % (column,
                                                                 found)
    return _get(client, urljoin(_address(response), found[0]))


def _sorted(client, collection, column='Added', clicks=1):
    """The page of the collection after the clicks on the column."""
    response = _view(client, collection)
    for _ in range(clicks):
        response = _click(client, response, column)
    return response


def _next(client, response, arrow=NEXT):
    """The page that the link to the next page or item leads to, or the one
    with the given arrow; None where the arrow is missing."""
    found = {href for text, href in _Page(response).links if text == arrow}
    assert len(found) < 2
    return _get(client, urljoin(_address(response), found.pop())) \
        if found else None


def _query(response):
    """The values of the address of the page, those left empty too."""
    return parse_qs(response.request.get('QUERY_STRING', ''),
                    keep_blank_values=True)


def _press(client, response, text, **values):
    """The dialog that the button of the page asks with htmx."""
    found = [attrs for name, attrs in _Page(response).buttons
             if name == text]
    assert len(found) == 1, 'buttons "%s": %s' % (text, found)
    url = urljoin(_address(response), found[0]['hx-get'])
    if values:
        url += ('&' if '?' in url else '?') + urlencode(values, doseq=True)
    return _get(client, url, HTTP_HX_REQUEST='true')


def _submit(client, response, field, button=None, **values):
    """
    The page after the submit of the form that has the field. The form is
    sent as it is rendered, but for the given values; the name of the
    pressed button goes with it.
    """
    found = [form for form in _Page(response).forms
             if field in [name for name, _ in form.fields]]
    assert len(found) == 1, 'forms with "%s": %d' % (field, len(found))
    form = found[0]
    data = {}
    for name, value in form.fields:
        data.setdefault(name, []).append(value)
    data.update({name: [value] for name, value in values.items()})
    if button:
        data[button] = ['pressed']
    url = urljoin(_address(response), form.attrs.get('action') or '')
    if form.attrs.get('method', 'get').lower() == 'get':
        return _get(client, '%s?%s' % (url.split('?')[0],
                                       urlencode(data, doseq=True)))
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    return response


def _shown_ids(response):
    """The ids of the items of the page, in the order of their covers. The
    links in the messages above the covers are not items of the page."""
    ids = []
    for _, href in _Page(response).card_links:
        parts = href.split('?')[0].strip('/').split('/')
        if parts[0] == 'item' and parts[-1] == 'view' and \
           int(parts[1]) not in ids:
            ids.append(int(parts[1]))
    return ids


def _names(ids):
    """The names of the series of the items."""
    names = dict(CollectionItem.objects.values_list(
      'id', 'issue__series__name'))
    return [names[item_id] for item_id in ids]


def _shown(response):
    """The names of the series of the items of the page, in order."""
    return _names(_shown_ids(response))


def _letter_links(response):
    """The addresses of the letter bar of the page. The links of the head
    of the grid are not letters."""
    page = _Page(response)
    return [link[1] for link in page.links if link not in page.head_links
            and parse_qs(link[1].split('?')[-1]).get(
              'page', [''])[0].startswith('a_')]


def _per_page(user, number):
    """Sets the number of items that the user sees on a page."""
    user.indexer.items_per_page = number
    user.indexer.save()


def _send_to(client, item, source, target, button):
    """Copies or moves the item to the target with the dialog of its page."""
    response = _get(client, _item_url('view_item', item, source))
    dialog = _press(client, response, 'To other collection')
    _submit(client, dialog, 'collection', button, collection=target.id)
    assert item in target.items.all()


def _remove(client, response, item, collection, current=None):
    """
    The address that the Remove button on the card of the item loads. As
    htmx does, the request names the address of the shown page, or the
    given one.
    """
    url = _item_url('delete_item', item, collection)
    assert [text for text, attrs in _Page(response).buttons
            if attrs.get('hx-post') == url] == ['Remove']
    answer = client.post(
      url, HTTP_HX_REQUEST='true',
      HTTP_HX_CURRENT_URL=current or 'http://testserver' +
      _address(response))
    assert answer.status_code == 200
    assert item not in collection.items.all()
    return answer['HX-Redirect']


def _remove_and_load(client, response, item, collection, current=None):
    """The page after the Remove button on the card of the item, which is
    a page of the same collection on this site."""
    target = urlsplit(_remove(client, response, item, collection, current))
    assert (target.scheme, target.netloc) == ('', '')
    assert target.path == reverse('view_collection', kwargs={
                                    'collection_id': collection.id})
    return _get(client, target.geturl())


def _values(response):
    """The values of the address of the page that are not empty."""
    return parse_qs(response.request.get('QUERY_STRING', ''))


def _place(response):
    """The path of the page with its sort, filters and page; the first page
    is the same place with and without its number."""
    return response.request['PATH_INFO'], {'page': ['1'], **_values(response)}


def _single(site):
    """An issue of a new series, the only one of a new publisher."""
    publisher = Publisher.objects.create(
      name='Third Publisher', country=site.country, year_began=1990)
    series = Series.objects.create(
      name='Golf', sort_name='Golf', year_began=1990, country=site.country,
      language=site.language, publisher=publisher,
      is_comics_publication=True, publication_dates='1990')
    return _issue(site, 'Golf', series=series)


def _id_of(kind, issue):
    """The id of the series or of the publisher of the issue."""
    return {'series': issue.series_id,
            'publisher': issue.series.publisher_id}[kind]


def _filter(client, collection, kind, value):
    """The page of the collection after the choice in the filter form."""
    return _submit(client, _view(client, collection), 'publisher',
                   **{kind: value})


def _chosen(response, kind):
    """The value that the filter form of the page has selected."""
    form, = [dict(form.fields) for form in _Page(response).forms
             if 'publisher' in dict(form.fields)]
    return form[kind]


def _assert_emptied(response, site, kind, value):
    """The page shows no card and no error, its filter is still selected,
    and the collection has its five other items."""
    assert _shown(response) == []
    assert _Page(response).cards == []
    assert INVALID not in response.content.decode()
    assert _chosen(response, kind) == str(value)
    assert set(site.have.items.all()) == {site.items[name]
                                          for name in BY_NAME}


def _confirm(client, response, collection):
    """Sends on the issues checked in the list, then adds them to the
    collection."""
    response = _submit(client, response, 'object_choice', 'search_select')
    return _submit(client, response, 'collection_id', 'confirm_selection',
                   collection_id=collection.id)


def test_default_order_is_by_name(client, site):
    """The page opens in the order of the names, as it always did."""
    assert _shown(_view(client, site.have)) == BY_NAME


def test_arrow_shows_the_order_of_the_page(client, site):
    """One arrow stands above the covers, at the sorted column: up for the
    names from A to Z, which the page opens with, and for the oldest item
    first, down for the reverse. A click on the column with the arrow
    reverses the order."""
    response = _view(client, site.have)
    pages = [response]
    for column in ('Issue', 'Added', 'Added'):
        pages.append(_click(client, pages[-1], column))
    assert [([text for text, _ in _Page(page).head_links], _shown(page))
            for page in pages] == [
      (['Issue \u25b2', 'Added'], BY_NAME),
      (['Issue \u25bc', 'Added'], BY_NAME[::-1]),
      (['Issue', 'Added \u25bc'], NEWEST_FIRST),
      (['Issue', 'Added \u25b2'], OLDEST_FIRST)]


def test_added_shows_the_newest_first_then_the_oldest(client, site):
    """The first click on Added shows the item added last first, the
    second click the item added first."""
    response = _click(client, _view(client, site.have), 'Added')
    assert _query(response) == {'sort': ['-added']}
    assert _shown(response) == NEWEST_FIRST
    response = _click(client, response, 'Added')
    assert _query(response) == {'sort': ['added']}
    assert _shown(response) == OLDEST_FIRST


def test_issue_goes_back_to_the_names_and_reverses_them(client, site):
    """From the items sorted by Added, a click on Issue shows them by
    name, a second click in the reverse order."""
    response = _click(client, _sorted(client, site.have), 'Issue')
    assert _query(response) == {'sort': ['issue']}
    assert _shown(response) == BY_NAME
    response = _click(client, response, 'Issue')
    assert _query(response) == {'sort': ['-issue']}
    assert _shown(response) == BY_NAME[::-1]


def test_issue_has_the_default_order_for_equal_names(client, site):
    """Two series of one name and year, each with two copies of its issue,
    come by Issue in the reverse order of the default page, or in its
    order."""
    twins = [_issue(site, 'Baker') for _ in range(2)]
    for issue in twins * 2:
        _add(client, issue, site.have)
    response = _view(client, site.have)
    default = _shown_ids(response)
    assert _names(default) == ['Alpha'] + ['Baker'] * 4 + BY_NAME[1:]
    response = _click(client, response, 'Issue')
    assert _shown_ids(response) == default[::-1]
    response = _click(client, response, 'Issue')
    assert _shown_ids(response) == default


def test_item_moved_in_from_its_page_comes_first(client, site):
    """The oldest item of all, moved into the collection last, is the
    newest there."""
    _send_to(client, site.items['Foxtrot'], site.want, site.have, 'move')
    assert not site.want.items.exists()
    assert _shown(_sorted(client, site.have)) == ['Foxtrot'] + NEWEST_FIRST
    assert _shown(_sorted(client, site.have, clicks=2)) == \
        OLDEST_FIRST + ['Foxtrot']


def test_items_of_move_selected_come_first(client, site):
    """Items moved in together with Move Selected come before the others,
    also one that was in the collection before and left it."""
    _send_to(client, site.items['Echo'], site.have, site.want, 'move')
    moved = [site.items[name] for name in ('Echo', 'Foxtrot')]
    dialog = _press(client, _view(client, site.want), 'Move Selected',
                    action='move', items=[item.id for item in moved])
    _submit(client, dialog, 'items', collection=site.have.id)
    assert not site.want.items.exists()
    assert _shown(_sorted(client, site.have)) == [
      'Echo', 'Foxtrot', 'Bravo', 'Delta', 'Alpha', 'Charlie']


def test_items_moved_together_keep_their_order(client, site):
    """Items moved with Move Selected stand in the second collection in
    the order in which they came into the first one, which is neither the
    order of their ids nor the one in which they are selected."""
    items = [site.items[name].id for name in BY_NAME]
    assert _names(sorted(items)) != OLDEST_FIRST
    dialog = _press(client, _view(client, site.have), 'Move Selected',
                    action='move', items=items)
    _submit(client, dialog, 'items', collection=site.want.id)
    assert not site.have.items.exists()
    assert _shown(_sorted(client, site.want, clicks=2)) == \
        ['Foxtrot'] + OLDEST_FIRST


def test_move_selected_keeps_the_place_where_the_item_is(client, site):
    """An item moved with Move Selected to a collection that already holds
    it leaves the first collection and keeps its place in the second."""
    for name in ('Alpha', 'Delta'):
        _send_to(client, site.items[name], site.have, site.want, 'copy')
    dialog = _press(client, _view(client, site.have), 'Move Selected',
                    action='move', items=[site.items['Alpha'].id])
    _submit(client, dialog, 'items', collection=site.want.id)
    assert _shown(_sorted(client, site.have)) == ['Bravo', 'Delta', 'Echo',
                                                  'Charlie']
    assert _shown(_sorted(client, site.want)) == ['Delta', 'Alpha',
                                                  'Foxtrot']


@pytest.mark.parametrize('button', ['move', 'copy'])
def test_item_is_not_sent_where_it_already_is(client, site, button):
    """The dialog of a page does not offer a collection that holds the
    item, but a page opened before a copy can still send one: both
    buttons are refused and the item stays where it was."""
    item = site.items['Alpha']
    _send_to(client, item, site.have, site.want, 'copy')
    response = client.post(_item_url('move_item', item, site.have),
                           {'collection': site.want.id, button: 'pressed'})
    assert 'This item already does belong' in response.content.decode()
    assert set(item.collections.all()) == {site.have, site.want}


def test_copied_item_comes_first_only_where_it_is_copied(client, site):
    """An item copied to another collection is the newest there and keeps
    its place in the first one."""
    for name in ('Alpha', 'Delta'):
        _send_to(client, site.items[name], site.have, site.want, 'copy')
    assert _shown(_sorted(client, site.want)) == ['Delta', 'Alpha',
                                                  'Foxtrot']
    assert _shown(_sorted(client, site.have)) == NEWEST_FIRST
    assert _shown(_sorted(client, site.have, clicks=2)) == OLDEST_FIRST


def test_place_comes_from_the_shown_collection(client, site):
    """Two items that came into two collections in opposite orders are
    shown in each collection in the order of that one."""
    for name in ('Bravo', 'Echo'):
        _send_to(client, site.items[name], site.have, site.want, 'copy')
    pair = ('Bravo', 'Echo')
    for clicks, have, want in ((1, ['Bravo', 'Echo'], ['Echo', 'Bravo']),
                               (2, ['Echo', 'Bravo'], ['Bravo', 'Echo'])):
        for collection, expected in ((site.have, have), (site.want, want)):
            names = _shown(_sorted(client, collection, clicks=clicks))
            assert [name for name in names if name in pair] == expected


def test_issues_added_one_at_a_time_come_first(client, site):
    """Each issue added from its page comes before those added earlier."""
    for name in ('Dog', 'Able', 'Baker'):
        _add(client, _issue(site, name), site.have)
    assert _shown(_sorted(client, site.have)) == ['Baker', 'Able', 'Dog'] + \
        NEWEST_FIRST


def test_issues_added_by_selection_come_first(client, site):
    """The issues selected from the list of a series come first."""
    first = _issue(site, 'Dog')
    _issue(site, 'Dog', 2, first.series)
    response = _get(client, reverse(
      'my_series_issues', kwargs={'series_id': first.series.id}) +
      '?which_issues=base_issues')
    _confirm(client, response, site.have)
    assert _shown(_sorted(client, site.have)) == ['Dog', 'Dog'] + \
        NEWEST_FIRST


def test_imported_issues_come_first(client, site):
    """The issues of an imported file come first. The first line of the
    file has the names of its columns."""
    for name in ('Dog', 'Able', 'Baker'):
        _issue(site, name)
    response = client.post(reverse('import_items'), {
      'import_my_issues': SimpleUploadedFile(
        'issues.csv', b'Series,Number\nDog,1\nBaker,1\nAble,1\n')})
    assert response.status_code == 200
    _confirm(client, response, site.have)
    names = _shown(_sorted(client, site.have))
    assert set(names[:3]) == {'Dog', 'Able', 'Baker'}
    assert names[3:] == NEWEST_FIRST


@pytest.mark.parametrize('column, clicks, expected', [
  ('Added', 1, NEWEST_FIRST), ('Added', 2, OLDEST_FIRST),
  ('Issue', 1, BY_NAME[::-1]), ('Issue', 2, BY_NAME)])
def test_pages_show_each_item_once_in_one_order(client, site, column,
                                                clicks, expected):
    """The links to the next page lead through all the items in the order
    of the first page, each item once."""
    _per_page(site.owner, 2)
    response = _sorted(client, site.have, column, clicks)
    pages = []
    while response and len(pages) < 10:
        pages.append(_shown(response))
        response = _next(client, response)
    assert pages == [expected[:2], expected[2:4], expected[4:]]


def test_filter_keeps_the_sort(client, site):
    """The filters sent from a sorted page show their items in the same
    order; a click on Added then keeps the filters."""
    response = _submit(client, _sorted(client, site.have), 'publisher')
    assert _query(response).get('sort') == ['-added']
    assert _shown(response) == NEWEST_FIRST
    response = _submit(client, response, 'publisher',
                       publisher=site.other_publisher.id)
    assert _query(response).get('sort') == ['-added']
    assert _shown(response) == ['Bravo', 'Alpha', 'Echo']
    response = _click(client, response, 'Added')
    assert _shown(response) == ['Echo', 'Alpha', 'Bravo']
    response = _submit(client, response, 'publisher')
    assert _query(response).get('sort') == ['added']
    assert _shown(response) == ['Echo', 'Alpha', 'Bravo']


def test_filter_without_a_sort_sends_none(client, site):
    """The filters sent from the default page name no sort, not even an
    empty one, and the items stay in the order of the names."""
    response = _submit(client, _view(client, site.have), 'publisher',
                       publisher=site.other_publisher.id)
    assert 'sort' not in _query(response)
    assert _shown(response) == ['Alpha', 'Bravo', 'Echo']


def test_default_page_has_the_letter_bar(client, site):
    """The letters of the default page lead to their items."""
    _per_page(site.owner, 2)
    response = _view(client, site.have)
    links = [href for href in _letter_links(response)
             if parse_qs(href.split('?')[-1])['page'] == ['a_2']]
    assert links
    response = _get(client, urljoin(_address(response), links[0]))
    assert _shown(response) == ['Charlie', 'Delta']


def test_letters_of_the_order_by_issue_keep_the_sort(client, site):
    """The order by Issue is the default one, so its page has the same
    letters; they keep the sort and lead to their items."""
    _per_page(site.owner, 2)
    default = _view(client, site.have)
    response = _click(client, _click(client, default, 'Issue'), 'Issue')
    letters = dict.fromkeys(_letter_links(response))
    assert [parse_qs(href.split('?')[-1])['page'] for href in letters] == \
        [parse_qs(href.split('?')[-1])['page']
         for href in dict.fromkeys(_letter_links(default))]
    pages = [_get(client, urljoin(_address(response), href))
             for href in letters]
    assert [_values(page)['sort'] for page in pages] == [['issue']] * 3
    assert [_shown(page) for page in pages] == [
      BY_NAME[:2], BY_NAME[2:4], BY_NAME[4:]]


@pytest.mark.parametrize('column, clicks, expected', [
  ('Added', 1, NEWEST_FIRST), ('Added', 2, OLDEST_FIRST),
  ('Issue', 1, BY_NAME[::-1])])
def test_sorted_page_has_no_letter_bar(client, site, column, clicks,
                                       expected):
    """The letters go with the order of the names alone: a page in another
    order does not have them, also when the sort is clicked on the page of
    a letter; that click leads to the first page of the sorted order."""
    _per_page(site.owner, 2)
    assert _letter_links(_sorted(client, site.have, column, clicks)) == []
    response = _get(client, _address(_view(client, site.have)) +
                    '?page=a_2')
    assert _letter_links(response)
    for _ in range(clicks):
        response = _click(client, response, column)
    assert _letter_links(response) == []
    assert _shown(response) == expected[:2]


@pytest.mark.parametrize('page', ['2', 'a_2'])
def test_new_order_starts_at_its_first_page(client, site, page):
    """A click on Added or Issue on a later page, reached by its number or
    by its letter, opens the first page of the new order."""
    _per_page(site.owner, 2)
    response = _get(client, _address(_view(client, site.have)) +
                    '?page=' + page)
    assert _shown(response) == BY_NAME[2:4]
    response = _click(client, response, 'Added')
    assert _query(response) == {'sort': ['-added']}
    assert _shown(response) == NEWEST_FIRST[:2]
    response = _next(client, response)
    assert _shown(response) == NEWEST_FIRST[2:4]
    response = _click(client, response, 'Issue')
    assert _query(response) == {'sort': ['issue']}
    assert _shown(response) == BY_NAME[:2]


def test_new_order_on_a_later_page_keeps_the_filter(client, site):
    """A click on Added on a later page of a filter opens the first page of
    the new order of the same filter."""
    _per_page(site.owner, 1)
    response = _next(client, _filter(client, site.have, 'publisher',
                                     site.other_publisher.id))
    assert _shown(response) == ['Bravo']
    response = _click(client, response, 'Added')
    assert _values(response) == {
      'sort': ['-added'], 'publisher': [str(site.other_publisher.id)]}
    assert _shown(response) == ['Bravo']
    response = _click(client, _next(client, response), 'Added')
    assert _values(response) == {
      'sort': ['added'], 'publisher': [str(site.other_publisher.id)]}
    assert _shown(response) == ['Echo']


def test_remove_keeps_the_sort_the_filter_and_the_page(client, site):
    """Remove on the second page of filtered and sorted items comes back to
    that page, where the next item has moved up."""
    _per_page(site.owner, 1)
    response = _submit(client, _sorted(client, site.have), 'publisher',
                       publisher=site.other_publisher.id)
    response = _next(client, response)
    assert _shown(response) == ['Alpha']
    before = _values(response)
    assert before == {'sort': ['-added'], 'page': ['2'],
                      'publisher': [str(site.other_publisher.id)]}
    response = _remove_and_load(client, response, site.items['Alpha'],
                                site.have)
    assert _values(response) == before
    assert _shown(response) == ['Echo']
    assert not CollectionItem.objects.filter(
      id=site.items['Alpha'].id).exists()


def test_remove_of_the_last_page_shows_the_new_last_page(client, site):
    """Remove of the only item of the last sorted page leads to the page
    before it, which is the last one now."""
    _per_page(site.owner, 2)
    response = _next(client, _next(client, _sorted(client, site.have)))
    assert _shown(response) == ['Charlie']
    response = _remove_and_load(client, response, site.items['Charlie'],
                                site.have)
    assert _values(response)['sort'] == ['-added']
    assert _shown(response) == ['Alpha', 'Echo']
    assert _next(client, response) is None


def test_remove_of_an_item_of_two_collections_keeps_the_page(client, site):
    """An item that stays in another collection is removed from the sorted
    page in the same way: the page of the item is not opened."""
    _per_page(site.owner, 2)
    _send_to(client, site.items['Alpha'], site.have, site.want, 'copy')
    response = _next(client, _sorted(client, site.have))
    assert _shown(response) == ['Alpha', 'Echo']
    before = _values(response)
    response = _remove_and_load(client, response, site.items['Alpha'],
                                site.have)
    assert _values(response) == before
    assert _shown(response) == ['Echo', 'Charlie']
    assert site.items['Alpha'] in site.want.items.all()


def test_remove_never_leads_to_another_site(client, site):
    """Of an address on another host only the path and the query are used,
    on this site."""
    response = _sorted(client, site.have)
    response = _remove_and_load(
      client, response, site.items['Alpha'], site.have,
      current='https://example.com' + _address(response))
    assert _values(response) == {'sort': ['-added']}
    assert _shown(response) == ['Bravo', 'Delta', 'Echo', 'Charlie']


def test_remove_leaves_out_the_fragment_of_the_address(client, site):
    """The address that comes back has no "#...": with it the browser only
    moves inside the shown page, where the removed item still stands."""
    response = _sorted(client, site.have)
    address = _address(response)
    assert _remove(client, response, site.items['Alpha'], site.have,
                   'http://testserver%s#top' % address) == address


@pytest.mark.parametrize('query, name, expected', [
  ('', 'Alpha', ['Bravo', 'Charlie']),
  ('?page=2', 'Charlie', ['Delta', 'Echo']),
  ('?page=a_2', 'Charlie', ['Delta', 'Echo'])])
def test_remove_without_a_sort_keeps_the_page(client, site, query, name,
                                              expected):
    """Remove on a page in the default order comes back to the address of
    that page: the first one, a page by number and one by letter."""
    _per_page(site.owner, 2)
    address = _address(_view(client, site.have)) + query
    response = _get(client, address)
    assert name in _shown(response)
    target = _remove(client, response, site.items[name], site.have)
    assert target == address
    assert _shown(_get(client, target)) == expected


@pytest.mark.parametrize('place, lists', [('card', 0), ('item', 1)])
def test_remove_reads_the_list_only_for_the_item_page(client, site, place,
                                                      lists):
    """Remove on a card comes back to the shown page, so it does not read
    the ids of the items to find a page. Remove on the page of the item
    reads them once and leads to the page where the item was."""
    _per_page(site.owner, 2)
    item = site.items['Delta']
    response = _get(client, _address(_view(client, site.have)) + '?page=2')
    current = {'card': None, 'item': 'http://testserver' + _item_url(
      'view_item', item, site.have)}[place]
    with CaptureQueriesContext(connection) as queries:
        target = _remove(client, response, item, site.have, current)
    ids = r'SELECT `%s`\.`id`( AS `\w+`)? FROM' % (
      CollectionItem._meta.db_table)
    assert len([q for q in queries if re.match(ids, q['sql'])]) == lists
    assert target == _address(response)


def test_remove_on_the_item_page_leads_to_its_place_in_the_series(client,
                                                                  site):
    """Only the issues before the removed one count for the page that comes:
    not the later issues of its series, nor a later series of its name."""
    first = _issue(site, 'Golf')
    later = _issue(site, 'Golf')
    Series.objects.filter(id=later.series_id).update(year_began=1995)
    issues = [first] + [_issue(site, 'Golf', number, first.series)
                        for number in (2, 3)] + [later]
    item = [_add(client, issue, site.want) for issue in issues][0]
    _per_page(site.owner, 1)
    collection = _address(_view(client, site.want))
    response = _get(client, collection + '?page=2')
    assert _shown_ids(response) == [item.id]
    assert _remove(client, response, item, site.want,
                   'http://testserver' + _item_url(
                     'view_item', item, site.want)) == collection + '?page=2'


def _digits(client, site, *names):
    """Adds issues of series whose names start with a digit, which no
    letter leads to, to the want collection, on pages of two items."""
    _per_page(site.owner, 2)
    for name in names:
        _add(client, _issue(site, name), site.want)


@pytest.mark.parametrize('button', ['Remove', 'Remove Selected',
                                    'Move Selected'])
def test_page_after_the_last_item_with_a_letter_goes(client, site, button):
    """When the last item with a letter leaves the collection from the page
    of its letter, the last page of the other items comes."""
    _digits(client, site, '1 Test', '2 Test')
    item = site.items['Foxtrot']
    response = _view(client, site.want)
    link, = dict.fromkeys(_letter_links(response))
    response = _get(client, urljoin(_address(response), link))
    assert _shown(response) == ['Foxtrot']
    before = _values(response)
    if button == 'Remove':
        response = _remove_and_load(client, response, item, site.want)
    else:
        dialog = _press(client, response, button, items=[item.id],
                        action=button.split()[0].lower().replace(
                          'remove', 'delete'))
        response = _submit(client, dialog, 'items', collection=site.have.id)
        assert item not in site.want.items.all()
    assert _values(response) == before == {'page': ['a_1']}
    assert _shown(response) == ['1 Test', '2 Test']


@pytest.mark.parametrize('page', ['a_1', 'a_99', 'a_0', '99'])
@pytest.mark.parametrize('query', ['', '&sort=issue', '&publisher=%d'])
def test_page_out_of_range_shows_the_last_page(client, site, query, page):
    """A page that the collection no longer has, by letter or by number,
    shows its last page; so does a filtered or sorted one."""
    _digits(client, site, '1 Test', '2 Test', '3 Test', '4 Test')
    site.want.items.remove(site.items['Foxtrot'])
    if '%d' in query:
        query = query % site.publisher.id
    response = _get(client, '%s?page=%s%s' % (
      _address(_view(client, site.want)), page, query))
    assert _shown(response) == ['3 Test', '4 Test']


@pytest.mark.parametrize('page', ['0', '-5'])
def test_page_under_one_shows_the_first_page(client, site, page):
    """A number under 1 in the address shows the first page."""
    _per_page(site.owner, 2)
    response = _get(client, '%s?page=%s' % (
      _address(_view(client, site.have)), page))
    assert _shown(response) == BY_NAME[:2]


@pytest.mark.parametrize('page', ['a_1', '99'])
def test_page_of_the_emptied_collection_is_empty(client, site, page):
    """A page of a collection that has lost its last item shows no card."""
    site.want.items.remove(site.items['Foxtrot'])
    response = _get(client, '%s?page=%s' % (
      _address(_view(client, site.want)), page))
    assert _shown(response) == []


@pytest.mark.parametrize('page', ['a_1', '99'])
def test_series_page_out_of_range_shows_the_last_page(client, site, page):
    """The list of the series of a collection has the same letters."""
    _digits(client, site, '1 Test', '2 Test', '3 Test', '4 Test')
    site.want.items.remove(site.items['Foxtrot'])
    response = _get(client, reverse('view_collection_series', kwargs={
      'collection_id': site.want.id}) + '?page=' + page)
    assert [series.name for series in response.context['items']] == [
      '3 Test', '4 Test']


def test_remove_without_a_sort_keeps_the_filter(client, site):
    """Remove on the second page of filtered items in the default order
    comes back to that page, where the next item has moved up."""
    _per_page(site.owner, 1)
    response = _submit(client, _view(client, site.have), 'publisher',
                       publisher=site.other_publisher.id)
    response = _next(client, response)
    assert _shown(response) == ['Bravo']
    before = _values(response)
    assert before == {'page': ['2'],
                      'publisher': [str(site.other_publisher.id)]}
    response = _remove_and_load(client, response, site.items['Bravo'],
                                site.have)
    assert _values(response) == before
    assert _shown(response) == ['Echo']


def test_remove_without_a_sort_stays_on_the_collection(client, site):
    """An item that stays in another collection is removed from a page in
    the default order in the same way: its own page is not opened."""
    _per_page(site.owner, 2)
    _send_to(client, site.items['Charlie'], site.have, site.want, 'copy')
    response = _next(client, _view(client, site.have))
    assert _shown(response) == ['Charlie', 'Delta']
    before = _values(response)
    response = _remove_and_load(client, response, site.items['Charlie'],
                                site.have)
    assert _values(response) == before == {'page': ['2']}
    assert _shown(response) == ['Delta', 'Echo']
    assert site.items['Charlie'] in site.want.items.all()


@pytest.mark.parametrize('place', ['item', 'want'])
def test_remove_elsewhere_leads_to_the_page_by_name(client, site, place):
    """With the address of the page of the item, opened from the default
    page, or of another collection, Remove leads to the page of the default
    order where the item was."""
    _per_page(site.owner, 2)
    collection = _address(_view(client, site.have))
    item = site.items['Delta']
    current = {
      'item': _item_url('view_item', item, site.have),
      'want': _address(_view(client, site.want)) + '?sort=-added'}[place]
    response = _get(client, collection + '?page=2')
    assert _shown(response) == ['Charlie', 'Delta']
    assert _remove(client, response, item, site.have,
                   'http://testserver' + current) == collection + '?page=2'


def _to_item(client, response, item, link=0):
    """The page of the item that a link of its card leads to: the cover is
    the first link, the name of the issue the second one."""
    found = [href for _, href in _Page(response).card_links
             if '/item/%d/' % item.id in href]
    assert len(found) == 2
    return _get(client, urljoin(_address(response), found[link]))


def _link_to(client, response, path):
    """The page that the one link of the page to the path leads to."""
    found = [href for _, href in _Page(response).links
             if urlsplit(href).path == path]
    assert len(found) == 1, 'links to %s: %s' % (path, found)
    return _get(client, urljoin(_address(response), found[0]))


def _back(client, response, collection):
    """The page that the name of the collection on an item page opens."""
    return _link_to(client, response, reverse(
      'view_collection', kwargs={'collection_id': collection.id}))


def _second_sorted_page(client, site):
    """The second page, of one item, of the items of the other publisher,
    the newest first."""
    _per_page(site.owner, 1)
    _per_page(site.reader, 1)
    response = _next(client, _submit(
      client, _sorted(client, site.have), 'publisher',
      publisher=site.other_publisher.id))
    assert _shown(response) == ['Alpha']
    assert _values(response) == {
      'sort': ['-added'], 'page': ['2'],
      'publisher': [str(site.other_publisher.id)]}
    return response


def _delete_on_item_page(client, response):
    """The page after Delete from collection on the page of the item."""
    dialog = _press(client, response, 'Delete from collection')
    return _submit(client, dialog, 'csrfmiddlewaretoken')


def _edit_dialog(client, response):
    """The dialog that the Edit link of the item page asks with htmx."""
    found = [attrs for text, attrs in _Page(response).htmx_links
             if text == 'Edit']
    assert len(found) == 1
    return _get(client, urljoin(_address(response), found[0]['hx-get']),
                HTTP_HX_REQUEST='true')


@pytest.mark.parametrize('link', [0, 1])
@pytest.mark.parametrize('reader', ['owner', 'reader'])
def test_item_page_leads_back_to_the_sorted_page(client, site, reader, link):
    """From the cover and from the name of a card, the name of the
    collection on the item page opens the page that the reader left, where
    the item is, with its sort and filter; for every reader of the
    collection."""
    site.have.public = True
    site.have.save()
    client.force_login(getattr(site, reader))
    response = _second_sorted_page(client, site)
    item = _to_item(client, response, site.items['Alpha'], link)
    assert 'page' not in _query(item)
    assert _place(_back(client, item, site.have)) == _place(response)


@pytest.mark.parametrize('kind', ['sort', 'publisher'])
def test_item_page_leads_back_to_a_page_with_one_of_them(client, site, kind):
    """A sort without a filter comes back, and a filter without a sort."""
    if kind == 'sort':
        response = _sorted(client, site.have)
    else:
        response = _filter(client, site.have, kind, site.other_publisher.id)
    assert list(_values(response)) == [kind]
    item = _to_item(client, response, site.items['Alpha'])
    assert _place(_back(client, item, site.have)) == _place(response)


def test_item_page_of_the_default_page_leads_to_the_item(client, site):
    """Without a sort and a filter the links to an item have no query, and
    the name of the collection opens the page where the shown item is, also
    after a step to the next item."""
    _per_page(site.owner, 2)
    response = _next(client, _view(client, site.have))
    assert _shown(response) == ['Charlie', 'Delta']
    delta = _to_item(client, response, site.items['Delta'])
    echo = _item_url('view_item', site.items['Echo'], site.have)
    assert _address(delta) == _item_url('view_item', site.items['Delta'],
                                        site.have)
    assert _values(_back(client, delta, site.have)) == {'page': ['2']}
    echo = _link_to(client, delta, echo)
    assert _values(_back(client, echo, site.have)) == {'page': ['3']}


def _walk(client, page, collection, arrow):
    """
    Clicks the arrow of the page of an item until it is missing. Returns
    the ids of the items and the last page. The name of the collection
    opens at each step a page that shows the item, in the same list.
    """
    ids = []
    chosen = _values(page)
    while len(ids) < 20:
        ids.append(int(page.request['PATH_INFO'].split('/')[2]))
        back = _back(client, page, collection)
        assert ids[-1] in _shown_ids(back)
        values = _values(back)
        del values['page']
        assert values == chosen
        following = _next(client, page, arrow)
        if following is None:
            break
        page = following
    return ids, page


@pytest.mark.parametrize('publisher, column, clicks, expected', [
  (False, None, 0, BY_NAME), (False, 'Added', 1, NEWEST_FIRST),
  (False, 'Added', 2, OLDEST_FIRST), (False, 'Issue', 1, BY_NAME[::-1]),
  (True, None, 0, ['Alpha', 'Bravo', 'Echo']),
  (True, 'Added', 1, ['Bravo', 'Alpha', 'Echo'])])
def test_arrows_step_through_the_list_of_the_reader(
  client, site, publisher, column, clicks, expected):
    """The arrows of the item page go through the items that the reader
    came from, with their filter and sort, up to the last one and back to
    the first, and not further."""
    _per_page(site.owner, 2)
    response = _view(client, site.have)
    if publisher:
        response = _filter(client, site.have, 'publisher',
                           site.other_publisher.id)
    for _ in range(clicks):
        response = _click(client, response, column)
    page = _to_item(client, response, site.items[expected[0]])
    ids, page = _walk(client, page, site.have, NEXT)
    assert _names(ids) == expected
    ids, page = _walk(client, page, site.have, PREVIOUS)
    assert _names(ids) == expected[::-1]


def test_arrows_step_through_series_of_one_name(client, site):
    """Two series of one name and year, each with two copies of its issue,
    keep the arrows and the page of each item in the order of the list."""
    twins = [_issue(site, 'Baker') for _ in range(2)]
    for issue in twins * 2:
        _add(client, issue, site.have)
    response = _view(client, site.have)
    listed = _shown_ids(response)
    assert _names(listed) == ['Alpha'] + ['Baker'] * 4 + BY_NAME[1:]
    _per_page(site.owner, 1)
    page = _to_item(client, response, site.items['Alpha'])
    ids, page = _walk(client, page, site.have, NEXT)
    assert ids == listed
    assert _walk(client, page, site.have, PREVIOUS)[0] == listed[::-1]


def test_item_that_leaves_the_filter_keeps_its_place(client, site):
    """An item of the filter "I want" that an edit sets to "I own" still
    has its neighbors in the filter on the page after the edit; they step
    past it."""
    site.have.own_used = True
    site.have.save()
    CollectionItem.objects.filter(collections=site.have).exclude(
      id=site.items['Echo'].id).update(own=False)
    response = _filter(client, site.have, 'own', 'False')
    assert _shown(response) == [name for name in BY_NAME if name != 'Echo']
    page = _to_item(client, response, site.items['Charlie'])
    page = _submit(client, _edit_dialog(client, page), 'keywords',
                   own='True')
    site.items['Charlie'].refresh_from_db()
    assert site.items['Charlie'].own is True
    for arrow, name in ((PREVIOUS, 'Bravo'), (NEXT, 'Delta')):
        neighbor = _next(client, page, arrow)
        assert neighbor.request['PATH_INFO'] == _item_url(
          'view_item', site.items[name], site.have)
    before = _next(client, neighbor, PREVIOUS)
    assert before.request['PATH_INFO'] == _item_url(
      'view_item', site.items['Bravo'], site.have)


def test_unknown_value_in_the_address_keeps_the_page(client, site):
    """A value that a shared link brings along, and that is neither a sort
    nor a filter, leaves the way back to the page of the item."""
    _per_page(site.owner, 2)
    page = _get(client, _item_url('view_item', site.items['Delta'],
                                  site.have) + '?fbclid=x')
    response = _back(client, page, site.have)
    assert _values(response)['page'] == ['2']
    assert _shown(response) == ['Charlie', 'Delta']


def test_items_per_page_in_the_address_keep_the_way_back(client, site):
    """From a list with its own number of items per page in the address, the
    name of the collection on the item page opens a page with the item."""
    _per_page(site.owner, 2)
    response = _get(client, _address(_view(client, site.have)) +
                    '?per_page=3')
    assert _shown(response) == ['Alpha', 'Bravo', 'Charlie']
    page = _to_item(client, response, site.items['Charlie'])
    assert 'Charlie' in _shown(_back(client, page, site.have))


def _located(site, field, user):
    """Gives the first and the last item by name a new location of the user
    in the field, which the have collection uses, and returns its id."""
    model = {'location': Location, 'purchase_location': PurchaseLocation}
    location = model[field].objects.create(user=user.collector, name='Shelf')
    setattr(site.have, field + '_used', True)
    site.have.save()
    for name in ('Alpha', 'Echo'):
        setattr(site.items[name], field, location)
        site.items[name].save()
    return location.id


@pytest.mark.parametrize('field', ['location', 'purchase_location'])
@pytest.mark.parametrize('reader', ['owner', 'reader'])
def test_arrows_step_through_the_items_of_a_location(client, site, reader,
                                                     field):
    """The items of a location of the owner are a list like those of any
    other filter, for every reader of the collection."""
    site.have.public = True
    location = _located(site, field, site.owner)
    client.force_login(getattr(site, reader))
    _per_page(getattr(site, reader), 1)
    response = _filter(client, site.have, field, location)
    assert _shown(response) == ['Alpha']
    page = _to_item(client, response, site.items['Alpha'])
    ids, _ = _walk(client, page, site.have, NEXT)
    assert _names(ids) == ['Alpha', 'Echo']


@pytest.mark.parametrize('field', ['location', 'purchase_location'])
def test_refused_location_leaves_the_whole_list(client, site, field):
    """The list of the owner refuses a location of another collector and
    shows all items; the page of an item of that list steps through the same
    items and leads back to its page."""
    _per_page(site.owner, 2)
    location = _located(site, field, site.reader)
    response = _get(client, '%s?%s=%d&page=2' % (
      _address(_view(client, site.have)), field, location))
    assert INVALID in response.content.decode()
    assert _shown(response) == ['Charlie', 'Delta']
    page = _to_item(client, response, site.items['Charlie'])
    assert _shown(_back(client, page, site.have)) == ['Charlie', 'Delta']
    for arrow, name in ((PREVIOUS, 'Bravo'), (NEXT, 'Delta')):
        neighbor = _next(client, page, arrow)
        assert neighbor.request['PATH_INFO'] == _item_url(
          'view_item', site.items[name], site.have)


@pytest.mark.parametrize('way', ['dialog', 'page', 'cancel', 'name'])
def test_edit_of_an_item_leads_back_to_the_sorted_page(client, site, way):
    """The item page that comes after its edit, in the dialog or on the edit
    page, still opens the collection as the reader left it."""
    response = _second_sorted_page(client, site)
    item = site.items['Alpha']
    page = _to_item(client, response, item)
    if way == 'dialog':
        page = _submit(client, _edit_dialog(client, page), 'keywords')
    else:
        page = _link_to(client, page, _item_url('edit_item', item,
                                                site.have))
        if way == 'name':
            page = _link_to(client, page, _item_url('view_item', item,
                                                    site.have))
        else:
            page = _submit(client, page, 'keywords',
                           way if way == 'cancel' else None)
    assert ('Item saved.' in page.content.decode()) == (
      way in ('dialog', 'page'))
    assert page.request['PATH_INFO'] == _item_url('view_item', item,
                                                  site.have)
    assert _place(_back(client, page, site.have)) == _place(response)


@pytest.mark.parametrize('button, message', [
  ('copy', 'Item copied between collections'), (None, 'Item unchanged')])
def test_copy_of_an_item_leads_back_to_the_sorted_page(client, site, button,
                                                       message):
    """An item copied to another collection, or left as it is, stays on its
    page, which still opens the collection as the reader left it."""
    response = _second_sorted_page(client, site)
    page = _to_item(client, response, site.items['Alpha'])
    page = _submit(client, _press(client, page, 'To other collection'),
                   'collection', button, collection=site.want.id)
    assert message in page.content.decode()
    assert _place(_back(client, page, site.have)) == _place(response)


def test_move_of_an_item_leaves_the_sorted_page(client, site):
    """A moved item is shown in its new collection, which opens in the
    default order: the sort and the filter were those of the first one."""
    response = _second_sorted_page(client, site)
    item = site.items['Alpha']
    page = _submit(client, _press(client, _to_item(client, response, item),
                                  'To other collection'),
                   'collection', 'move', collection=site.want.id)
    assert _address(page) == _item_url('view_item', item, site.want)
    assert _values(_back(client, page, site.want)) == {'page': ['1']}


@pytest.mark.parametrize('copied', [False, True])
def test_delete_on_the_item_page_leads_back_to_the_sorted_page(client, site,
                                                               copied):
    """Delete from collection comes back to the page that the reader left,
    where the next item has moved up; also when the item stays in another
    collection."""
    if copied:
        _send_to(client, site.items['Alpha'], site.have, site.want, 'copy')
    response = _second_sorted_page(client, site)
    page = _delete_on_item_page(
      client, _to_item(client, response, site.items['Alpha']))
    assert _place(page) == _place(response)
    assert _shown(page) == ['Echo']
    assert site.items['Alpha'] not in site.have.items.all()
    assert site.want.items.filter(id=site.items['Alpha'].id).exists() == \
        copied


def test_delete_after_a_step_opens_the_page_of_the_item(client, site):
    """After a step to the first item of the next page, Delete from
    collection opens that page, not the one that the reader left."""
    _per_page(site.owner, 2)
    response = _sorted(client, site.have)
    assert _shown(response) == ['Bravo', 'Delta']
    page = _next(client, _to_item(client, response, site.items['Delta']))
    page = _delete_on_item_page(client, page)
    assert _values(page) == {'sort': ['-added'], 'page': ['2']}
    assert _shown(page) == ['Echo', 'Charlie']
    assert site.items['Alpha'] not in site.have.items.all()


def test_delete_on_the_item_page_of_the_default_page(client, site):
    """Without a sort Delete from collection opens the page of the default
    order where the item was, and the page of the item in the collection
    where it stays."""
    _per_page(site.owner, 2)
    _send_to(client, site.items['Alpha'], site.have, site.want, 'copy')
    collection = _view(client, site.have)
    page = _delete_on_item_page(client, _to_item(
      client, _next(client, collection), site.items['Delta']))
    assert _address(page) == _address(collection) + '?page=2'
    page = _delete_on_item_page(client, _to_item(
      client, collection, site.items['Alpha']))
    assert _address(page) == _item_url('view_item', site.items['Alpha'],
                                       site.want)


def _delete_copied(client, site, query):
    """The page after Delete from collection on the page of an item that is
    also in the want collection, opened with the query."""
    site.have.price_paid_used = True
    site.have.save()
    CollectionItem.objects.filter(collections=site.have).update(price_paid=5)
    _send_to(client, site.items['Alpha'], site.have, site.want, 'copy')
    page = _get(client, _item_url('view_item', site.items['Alpha'],
                                  site.have) + '?' + query)
    return _delete_on_item_page(client, page)


@pytest.mark.parametrize('query', [
  'fbclid=x', 'per_page=3', 'page=2', 'sort=', 'sort=price', 'publisher=',
  'publisher=x', 'price_paid_min=x', 'own=True'])
def test_delete_ignores_what_the_list_does_not_take(client, site, query):
    """A value that neither sorts nor filters the list is as none: Delete
    from collection opens the item in the collection where it stays."""
    assert _address(_delete_copied(client, site, query)) == _item_url(
      'view_item', site.items['Alpha'], site.want)


@pytest.mark.parametrize('query', [
  'sort=-added', 'sort=issue', 'price_paid_min=4', 'price_paid_max=6',
  'price_paid_min=4&price_paid_max=',
  'price_paid_max=6&publication_date_before=2100-01-01'])
def test_delete_in_a_list_leads_back_to_it(client, site, query):
    """One sort or one filter is enough for Delete from collection to come
    back to that list, though the item stays in another collection; what the
    address holds besides is left behind."""
    page = _delete_copied(client, site, query + '&fbclid=x')
    assert page.request['PATH_INFO'] == _address(_view(client, site.have))
    assert parse_qs(page.request['QUERY_STRING'], keep_blank_values=True) == {
      'page': ['1'], **parse_qs(query)}


def test_deleted_issue_leads_back_to_its_place(client, site):
    """The links above the covers to the items of deleted issues keep the
    sort and the filter too; the way back opens the page of the item."""
    item = site.items['Bravo']
    Issue.objects.filter(id=item.issue_id).update(deleted=True)
    response = _second_sorted_page(client, site)
    found = [href for _, href in _Page(response).links
             if '/item/%d/' % item.id in href]
    assert len(found) == 1
    page = _get(client, urljoin(_address(response), found[0]))
    back = _back(client, page, site.have)
    assert _shown(back) == ['Bravo']
    assert _place(back) == (_place(response)[0],
                            {**_values(response), 'page': ['1']})


@pytest.mark.parametrize('kind', ['series', 'publisher'])
@pytest.mark.parametrize('page', ['default', 'sorted', 'letter'])
def test_remove_of_the_only_filtered_item_keeps_the_filter(client, site,
                                                           page, kind):
    """Remove of the only item of a series or publisher comes back to the
    page with that filter, which is empty now."""
    item = _add(client, _single(site), site.have)
    value = _id_of(kind, item.issue)
    response = _filter(client, site.have, kind, value)
    if page == 'sorted':
        response = _click(client, response, 'Added')
        assert _values(response)['sort'] == ['-added']
    elif page == 'letter':
        # The address stays when the other items of the letter are removed;
        # a filter with one page shows no letters to click.
        response = _get(client, _address(response) + '&page=a_1')
        assert _values(response)['page'] == ['a_1']
    assert _shown(response) == ['Golf']
    before = _values(response)
    assert before[kind] == [str(value)]
    response = _remove_and_load(client, response, item, site.have)
    assert _values(response) == before
    _assert_emptied(response, site, kind, value)


@pytest.mark.parametrize('kind', ['series', 'publisher'])
def test_remove_selected_of_the_only_filtered_item(client, site, kind):
    """Remove Selected of the only item of a series or publisher comes
    back to the page with that filter too."""
    item = _add(client, _single(site), site.have)
    value = _id_of(kind, item.issue)
    response = _filter(client, site.have, kind, value)
    assert _shown(response) == ['Golf']
    before = _values(response)
    dialog = _press(client, response, 'Remove Selected', action='delete',
                    items=[item.id])
    response = _submit(client, dialog, 'items')
    assert _values(response) == before
    _assert_emptied(response, site, kind, value)


@pytest.mark.parametrize('kind', ['series', 'publisher'])
def test_filter_for_what_was_never_there_finds_nothing(client, site, kind):
    """A filter for a series or publisher that never had an item in the
    collection is right, but finds nothing: the page is empty."""
    value = _id_of(kind, _single(site))
    response = _get(client, '%s?%s=%d' % (
      _address(_view(client, site.have)), kind, value))
    _assert_emptied(response, site, kind, value)


@pytest.mark.parametrize('kind', ['series', 'publisher'])
@pytest.mark.parametrize('value', [
  'no record', 'abc', pytest.param('9' * 5000, id='5000 digits')])
def test_filter_for_no_record_is_an_error(client, site, value, kind):
    """A filter for an id that does not exist, for a text or for a number
    too long to read shows an error and the whole collection."""
    if value == 'no record':
        model = {'series': Series, 'publisher': Publisher}[kind]
        value = model.objects.order_by('-id')[0].id + 1
        assert not model.objects.filter(id=value).exists()
    address = _address(_view(client, site.have))
    assert INVALID not in _get(client, address).content.decode()
    response = _get(client, '%s?%s=%s' % (address, kind, value))
    assert INVALID in response.content.decode()
    assert _shown(response) == BY_NAME


@pytest.mark.parametrize('kind', ['series', 'publisher'])
def test_filter_offers_only_what_the_collection_has(client, site, kind):
    """The page without a filter offers the series and publishers of the
    items of the collection, not those of an item of another one."""
    other = _add(client, _single(site), site.want)
    offered = _Page(_view(client, site.have)).choices[kind]
    assert str(_id_of(kind, other.issue)) not in offered
    assert offered[0] == ''
    assert sorted(offered[1:]) == sorted({
      str(_id_of(kind, site.items[name].issue)) for name in BY_NAME})


@pytest.mark.parametrize('reader', ['reader', None])
def test_readers_of_a_public_collection_can_sort_it(client, site, reader):
    """Another collector, and a reader who is not logged in, get the same
    order as the owner on a public collection."""
    site.have.public = True
    site.have.save()
    client.logout()
    if reader:
        client.force_login(getattr(site, reader))
    response = _sorted(client, site.have)
    assert _shown(response) == NEWEST_FIRST
    assert _shown(_click(client, response, 'Added')) == OLDEST_FIRST


def _count_queries(client, url):
    """The number of queries of the page, once the caches are filled."""
    _get(client, url)
    with CaptureQueriesContext(connection) as queries:
        _get(client, url)
    return len(queries)


def test_default_page_sends_the_queries_of_beta(client, site):
    """The page without a sort sends as many queries as before the sort
    existed."""
    _per_page(site.owner, 2)
    default = _view(client, site.have)
    assert _shown(default) == BY_NAME[:2]
    assert _count_queries(client, _address(default)) == BETA_QUERIES


@pytest.mark.parametrize('column, clicks, first_page', [
  ('Added', 1, ['Golf 5', 'Golf 4']), ('Added', 2, OLDEST_FIRST[:2]),
  ('Issue', 2, BY_NAME[:2])])
def test_queries_do_not_grow_with_the_collection(client, site, column,
                                                 clicks, first_page):
    """The page sorted by Added, in both directions, or by Issue sends as
    many queries for eleven items as for five, when it shows two."""
    _per_page(site.owner, 2)
    response = _sorted(client, site.have, column, clicks)
    assert len(_shown(response)) == 2
    url = _address(response)
    before = _count_queries(client, url)
    for number in range(6):
        _add(client, _issue(site, 'Golf %d' % number), site.have)
    assert _shown(_get(client, url)) == first_page
    assert _count_queries(client, url) == before


@pytest.mark.parametrize('kind', ['series', 'publisher'])
def test_queries_of_a_filtered_page_are_constant(client, site, kind):
    """The page of a series or publisher sends as many queries for six
    items of it as for one, when it shows one of them."""
    _per_page(site.owner, 1)
    issue = _single(site)
    _add(client, issue, site.have)
    url = _address(_filter(client, site.have, kind, _id_of(kind, issue)))
    assert _shown(_get(client, url)) == ['Golf']
    before = _count_queries(client, url)
    for number in range(2, 7):
        _add(client, _issue(site, 'Golf', number, issue.series), site.have)
    response = _get(client, url)
    assert _shown(response) == ['Golf']
    assert _next(client, response) is not None
    assert _count_queries(client, url) == before


@pytest.mark.parametrize('clicks', [0, 1])
def test_queries_of_the_item_page_are_constant(client, site, clicks):
    """The page of an item, by name and by Added, sends as many queries in
    a collection of eleven items as in one of five, and reads whole items
    only by their id."""
    response = _sorted(client, site.have, clicks=clicks)
    url = _address(_to_item(client, response, site.items['Bravo']))
    before = _count_queries(client, url)
    for number in range(6):
        _add(client, _issue(site, 'Golf %d' % number), site.have)
    assert _count_queries(client, url) == before
    with CaptureQueriesContext(connection) as queries:
        _get(client, url)
    table = '`%s`.' % CollectionItem._meta.db_table
    whole = [q['sql'] for q in queries if table + '`notes`' in q['sql']]
    assert whole
    for sql in whole:
        assert re.search(re.escape(table) + r'`id` = \d+', sql), sql


def test_cards_show_no_text_for_the_sort(client, site):
    """The card of an item has the name of its issue and the Remove button
    of its owner, and nothing else: no date is stored, so none is shown."""
    expected = ['%s (%s Publisher, 1990 series) #1 Remove' % (
                  name, 'Other' if name in OTHERS else 'Test')
                for name in BY_NAME]
    default = _view(client, site.have)
    assert _Page(default).cards == expected
    assert sorted(_Page(_click(client, default, 'Added')).cards) == expected


def _open_as(client, site, reader):
    """Logs in the owner, the other collector or nobody, and opens the have
    collection, which is public, for this reader."""
    site.have.public = True
    site.have.save()
    client.logout()
    if reader:
        client.force_login(getattr(site, reader))
    return _view(client, site.have)


@pytest.mark.parametrize('reader', ['owner', 'reader', None])
def test_heading_has_the_color_of_my_comics(client, site, reader):
    """The links that sort the covers stand on the light red of the bars of
    My Comics, not on the blue of the pages of the GCD."""
    page = _open_as(client, site, reader).content.decode()
    heads = re.findall(r'<thead class="([^"]*)"', page)
    assert [names.split() for names in heads] == [['bg-red-100']]


@pytest.mark.parametrize('name, text', [('issue', 'Issue'),
                                        ('added', 'Added')])
def test_sort_links_have_translatable_names(client, site, name, text):
    """The name of a link that sorts the covers is looked up in the
    language of each reader, not once for all."""
    table = _view(client, site.have).context['table']
    header = table.columns[name].header
    assert isinstance(header, Promise)
    assert str(header) == text


@pytest.mark.parametrize('reader', ['owner', 'reader', None])
def test_heading_has_no_margin_on_a_phone(client, site, reader):
    """The links that sort the covers start at the left on a phone too, so
    they leave more room to what stands in the same row."""
    page = _open_as(client, site, reader).content.decode()
    rows = re.findall(r'<thead[^>]*>\s*<tr class="([^"]*)"', page)
    assert [names.split() for names in rows] == [['flex', 'flex-row']]


def _selected_box(response):
    """The boxes of the page with the button Move Selected, each read as a
    page of its own. The buttons can have a part of the box to themselves."""
    text = r'(?:(?!</?div).)*'
    boxes = re.findall(r'<div class="[^"]*\bborder\b[^"]*">(%s'
                       r'(?:<div[^>]*>%s</div>\s*)?)</div>' % (text, text),
                       response.content.decode(), re.S)
    return [_Page(SimpleNamespace(content=box.encode())) for box in boxes
            if 'Move Selected' in box]


def test_sort_links_stand_with_the_selected_buttons(client, site):
    """The owner gets the links that sort the covers in the box of Move
    Selected and Remove Selected, before the buttons, and nowhere else;
    also on a sorted page."""
    response = _open_as(client, site, 'owner')
    for page in (response, _click(client, response, 'Added')):
        box, = _selected_box(page)
        names = [text.strip(ARROWS) for text, _ in box.head_links]
        assert names == ['Issue', 'Added']
        assert [text for text, _ in box.buttons] == ['Move Selected',
                                                     'Remove Selected']
        assert _Page(page).head_links == box.head_links
        html = page.content.decode()
        assert html.index('<thead') < html.index('Select all on this page')


@pytest.mark.parametrize('reader', ['reader', None])
def test_reader_gets_the_sort_links_alone(client, site, reader):
    """A reader of a public collection gets the two links once, and neither
    the box nor its buttons."""
    response = _open_as(client, site, reader)
    page = _Page(response)
    assert [text.strip(ARROWS) for text, _ in page.head_links] == [
      'Issue', 'Added']
    assert _selected_box(response) == []
    html = response.content.decode()
    for text in ('Move Selected', 'Remove Selected', 'Select all on this'):
        assert text not in html


# who reads, the collections that the item is also in, the sentence as its
# msgid, a translation that puts its parts in another order, and that
# translation on the page
SENTENCES = [
  ('owner', (), 'In: %(collection_link)s',
   'Dentro %(collection_link)s', 'Dentro {have}'),
  ('owner', ('Box <2>', 'A & B'),
   'In: %(collection_link)s Also in: %(other_links)s',
   'Anche %(other_links)s; qui %(collection_link)s',
   'Anche {others}; qui {have}'),
  ('reader', ('Box <2>',), 'In: %(collection_link)s / %(indexer)s',
   'Di %(indexer)s: %(collection_link)s',
   'Di Some &lt;&amp;&gt; Owner: {have}')]


@pytest.mark.parametrize('reader, others, msgid, msgstr, shown', SENTENCES)
def test_item_page_names_its_collections_in_italian(
  client, site, settings, tmp_path, reader, others, msgid, msgstr, shown):
    """The page of an item says where the item is in one sentence of the
    language of the page, which orders its parts as it needs: the shown
    collection, then for its owner the other collections of the item, and
    for another reader the owner. All names are escaped. The Italian file
    writes the sentences as English does, so the test reads words of its
    own."""
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    catalog.append(polib.POEntry(msgid=msgid, msgstr=msgstr))
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    site.have.name = 'Box & <Shelf>'
    site.have.public = True
    site.have.save()
    site.owner.first_name = 'Some <&>'
    site.owner.save()
    item = site.items['Alpha']
    other_links = []
    for name in others:
        other = Collection.objects.create(collector=site.owner.collector,
                                          name=name)
        item.collections.add(other)
        other_links.append('<a href="%s">%s</a>' % (
          _item_url('view_item', item, other), escape(name)))
    client.force_login(getattr(site, reader))
    url = _item_url('view_item', item, site.have)
    page = client.get(url + '?lang=it').content.decode()
    # the other collections have no order of their own, and only the owner
    # is told of them
    for link in other_links:
        assert (link in page) == (reader == 'owner')
    for link in other_links:
        page = page.replace(link, '{other}')
    shown = shown.replace('{others}', ' / '.join(['{other}'] * len(others)))
    start, end = shown.split('{have}')
    assert re.search(re.escape(start)
                     + r'<a href="[^"]*">Box &amp; &lt;Shelf&gt;</a>'
                     + re.escape(end) + r'\s*</div>', page)


def test_item_pages_in_italian_read_the_italian_file(
  client, site, settings, tmp_path):
    """The sentences of the pages of an item are Italian with the entries
    of the Italian file of the site, whose names are escaped."""
    source = Path(__file__).resolve().parents[3] / 'locale' / 'it'
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog = polib.pofile(str(source / 'LC_MESSAGES' / 'django.po'))
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    site.have.name = 'Box & <Shelf>'
    site.have.save()
    item = site.items['Alpha']
    other = Collection.objects.create(collector=site.owner.collector,
                                      name='A & B')
    item.collections.add(other)
    client.force_login(site.owner)
    url = _item_url('view_item', item, site.have)
    page = client.get(url + '?lang=it').content.decode()
    assert re.search(r'In: <a href="[^"]*">[^<]*</a> Anche in: <a href=',
                     page)
    url = _item_url('edit_item', item, site.have)
    page = client.get(url + '?lang=it').content.decode()
    assert re.search(
      r'Modifica elemento nella collezione <a href="%s">'
      r'Box &amp; &lt;Shelf&gt;</a>\s*</p>'
      % re.escape(_item_url('view_item', item, site.have) + '?lang=it'), page)


def test_edit_views_say_their_sentence_in_the_order_of_the_language(
  client, site, settings, tmp_path):
    """The edit page of an item and the dialog of the Edit button say
    which collection it is edited in with one and the same sentence, so
    a language can put the escaped name, on the page a link, where it
    needs it. The Italian file writes the words in the English order, so
    the test reads words of its own."""
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    catalog.append(polib.POEntry(
      msgid='Editing item in collection %(collection_link)s',
      msgstr='In %(collection_link)s si modifica'))
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    site.have.name = 'Box & <Shelf>'
    site.have.save()
    client.force_login(site.owner)
    url = _item_url('edit_item', site.items['Alpha'], site.have)
    dialog = client.get(url + '?lang=it',
                        HTTP_HX_REQUEST='true').content.decode()
    assert re.search(r'In Box &amp; &lt;Shelf&gt; si modifica\s*</h2>',
                     dialog)
    page = client.get(url + '?lang=it').content.decode()
    assert re.search(r'In <a href="[^"]*">Box &amp; &lt;Shelf&gt;</a> '
                     r'si modifica\s*</p>', page)
