"""A My Comics collection is read by whoever has its secret link."""
import importlib
import re
import secrets
from html import unescape
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.forms import CollectionForm
from apps.mycomics.models import CollectionItem, Collector, \
                                 ConditionGradeScale, Location, \
                                 PurchaseLocation
from apps.stddata.models import Country, Language


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def data(db):
    """On My Comics an owner has a private want list with 2 items and a
    private have collection; another user has a collection of his own."""
    country = Country.objects.get_or_create(
      id=937, defaults={'code': 'n7', 'name': 'Testland S'})[0]
    language = Language.objects.get_or_create(
      id=937, defaults={'code': 'n7', 'name': 'Testish S'})[0]
    series = Series.objects.create(
      name='Shared Series', sort_name='Shared Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      publisher=Publisher.objects.create(
        name='Some Publisher', country=country, year_began=1990),
      publication_dates='1990')
    scale = ConditionGradeScale.objects.create(name='Some Scale')
    data = SimpleNamespace()
    for name in ('owner', 'reader'):
        user = User.objects.create_user(name)
        Indexer.objects.create(user=user, country=country)
        Collector.objects.create_collector(user, grade_system=scale,
                                           default_language=language)
        setattr(data, name, user)
    data.want = data.owner.collector.default_want_collection
    data.have = data.owner.collector.default_have_collection
    data.items = []
    for number in (1, 2):
        item = CollectionItem.objects.create(
          own=False, issue=Issue.objects.create(
            number=str(number), series=series, sort_code=number,
            publication_date='1990', key_date='1990-01-00'))
        item.collections.add(data.want)
        data.items.append(item)
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield data
    _reload_urls()


def _share(collection):
    """Gives the collection a key, as the collection form does."""
    collection.share_key = secrets.token_urlsafe(32)
    collection.save()
    return collection.share_key


def _collection_url(collection, key=None):
    """The address of the collection page, with the key if given."""
    url = reverse('view_collection', kwargs={'collection_id': collection.id})
    return url if key is None else '%s?key=%s' % (url, key)


def _item_url(item, collection, key=None):
    """The address of the item page, with the key if given."""
    url = reverse('view_item', kwargs={'item_id': item.id,
                                       'collection_id': collection.id})
    return url if key is None else '%s?key=%s' % (url, key)


def _save_form(client, collection, shared, **fields):
    """Saves the form of the collection, with its secret link box checked
    or not."""
    post = {'name': collection.name, **fields}
    if shared:
        post['shared'] = 'on'
    response = client.post(
      reverse('edit_collection', kwargs={'collection_id': collection.id}),
      post)
    assert response.status_code == 302
    collection.refresh_from_db()
    return collection.share_key


def test_owner_creates_and_withdraws_the_secret_link(client, data):
    """The box of the form creates a key, keeps it while checked and drops
    it when unchecked; the old link then gives 404, a new one works."""
    want = data.want
    client.force_login(data.owner)
    edit_url = reverse('edit_collection', kwargs={'collection_id': want.id})
    box = re.compile(r'<input type="checkbox" name="shared"[^>]*>')
    assert box.findall(client.get(edit_url).content.decode()) == [
      '<input type="checkbox" name="shared" '
      'aria-describedby="id_shared_helptext" id="id_shared">']
    assert 'id="share-url"' not in client.get(
      _collection_url(want)).content.decode()

    key = _save_form(client, want, True, share_key='chosen')
    assert len(key) == 43
    page = client.get(_collection_url(want)).content.decode()
    assert 'id="share-url"' in page
    assert 'value="http://testserver%s"' % _collection_url(want, key) in page
    assert box.findall(client.get(edit_url).content.decode())[0].endswith(
      ' checked>')
    assert _save_form(client, want, True) == key

    assert _save_form(client, want, False) == ''
    assert 'id="share-url"' not in client.get(
      _collection_url(want)).content.decode()
    client.logout()
    assert client.get(_collection_url(want, key)).status_code == 404
    assert client.get(
      _item_url(data.items[0], want, key)).status_code == 404

    client.force_login(data.owner)
    new_key = _save_form(client, want, True)
    assert len(new_key) == 43 and new_key != key


def test_the_secret_link_stands_at_the_bottom_of_the_page(client, data):
    """The page of the owner has the secret link once, below the
    buttons that follow the covers; with no item in the collection too.
    Source: the maintainer on #1004, "The secret link on top reduced
    vertical screen space. Should be a different place, bottom ?"."""
    client.force_login(data.owner)
    for collection in (data.want, data.have):
        _share(collection)
        page = client.get(_collection_url(collection)).content.decode()
        assert page.count('id="share-url"') == 1
        link = page.index('for="share-url"')
        assert page.index('Filters') < page.index('Needed Covers') < link
        assert link < page.index('id="share-url"')


def test_the_help_page_names_the_box_of_the_secret_link(client, data):
    """The help page tells how to make the secret link, with the name that
    its box has in the form of the collection."""
    client.force_login(data.owner)
    label = CollectionForm(instance=data.want).fields['shared'].label
    page = client.get(reverse('mycomics_help')).content.decode()
    assert 'tick "%s"' % label in unescape(page)
    assert 'Untick the box to withdraw the link.' in page


@pytest.mark.parametrize('reader', [None, 'reader'])
def test_the_link_reads_the_collection_without_owner_controls(
  client, data, reader):
    """With the link a visitor, or another user, reads the collection and
    its items, the links keep the key, and no owner control shows."""
    want = data.want
    key = _share(want)
    if reader:
        client.force_login(getattr(data, reader))
    response = client.get(_collection_url(want, key))
    assert response.status_code == 200
    page = response.content.decode()
    for item in data.items:
        assert 'href="%s"' % _item_url(item, want, key) in page
    assert '<input type="hidden" name="key" value="%s">' % key in page
    for control in ('id="share-url"', 'Edit Shown Items', 'hx-post=',
                    reverse('edit_collection',
                            kwargs={'collection_id': want.id}),
                    reverse('export_collection',
                            kwargs={'collection_id': want.id}),
                    reverse('edit_collection_items',
                            kwargs={'collection_id': want.id})):
        assert control not in page

    first, second = data.items
    response = client.get(_item_url(first, want, key))
    assert response.status_code == 200
    page = response.content.decode()
    assert 'href="%s"' % _item_url(second, want, key) in page
    assert 'href="%s?page=1&amp;key=%s"' % (_collection_url(want), key) \
        in page
    item_kwargs = {'item_id': first.id, 'collection_id': want.id}
    for control in ('Delete from collection', 'To other collection',
                    'I want this comic.',
                    reverse('edit_item', kwargs=item_kwargs),
                    reverse('move_item', kwargs=item_kwargs),
                    reverse('delete_item', kwargs=item_kwargs)):
        assert control not in page


def test_the_arrow_to_the_previous_item_keeps_the_key(client, data):
    """With the link, the arrow of the second item back to the first one
    keeps the key."""
    want = data.want
    key = _share(want)
    first, second = data.items
    page = client.get(_item_url(second, want, key)).content.decode()
    arrow = re.search(r'<a [^>]*aria-label="Previous item"', page).group()
    assert 'href="%s"' % _item_url(first, want, key) in arrow


def test_the_deleted_issues_notice_keeps_the_key(client, data):
    """With the link, the notice of the deleted issues links their items
    with the key, as the list of the items does."""
    want = data.want
    key = _share(want)
    first = data.items[0]
    Issue.objects.filter(id=first.issue_id).update(deleted=True)
    page = client.get(_collection_url(want, key)).content.decode()
    notice = re.search(r'were deleted from the GCD:(.*?)</div>',
                       page, re.S).group(1)
    assert 'href="%s"' % _item_url(first, want, key) in notice


def _record_locations(data):
    """The want list shows both locations: the owner and the other user
    have some, and the first item is at one of each kind of the owner.
    Returns the locations of the item by their field."""
    data.want.location_used = data.want.purchase_location_used = True
    data.want.save()
    of_item = {}
    for model, field in ((Location, 'location'),
                         (PurchaseLocation, 'purchase_location')):
        of_item[field], _, _ = [
          model.objects.create(user=user.collector,
                               name='%s %s' % (field, name))
          for user, name in ((data.owner, 'Shelf Of The Item'),
                             (data.owner, 'Other Shelf Of The Owner'),
                             (data.reader, 'Shelf Of The Reader'))]
    CollectionItem.objects.filter(id=data.items[0].id).update(**of_item)
    return of_item


def _choices(page, field):
    """The texts of the choices of a filter of the collection page."""
    select = re.search(r'<select name="%s".*?</select>' % field, page, re.S)
    return re.findall(r'<option[^>]*>([^<]*)</option>', select.group())


@pytest.mark.parametrize('way', ['link', 'public'])
@pytest.mark.parametrize('reader', [None, 'reader'])
def test_only_the_owner_sees_locations(client, data, reader, way):
    """A reader who is not the owner, with the link or on a public
    collection, sees no location: the filters have none to choose, one in
    the address leaves the list whole, and the item page has none.
    Source: the maintainer on #1004, "the intention was to show no
    locations at all to non-owners"."""
    want = data.want
    of_item = _record_locations(data)
    key = None
    if way == 'link':
        key = _share(want)
    else:
        want.public = True
        want.save()
    if reader:
        client.force_login(getattr(data, reader))
    url = _collection_url(want, key)
    page = client.get(url).content.decode()
    assert 'Shelf Of The' not in page
    for field, location in of_item.items():
        assert _choices(page, field) == ['---------']
        filtered = client.get('%s%s%s=%d' % (
          url, '&' if key else '?', field, location.id)).content.decode()
        assert 'Shelf Of The' not in filtered
        for item in data.items:
            assert 'href="%s' % _item_url(item, want, key) in filtered
    response = client.get(_item_url(data.items[0], want, key))
    assert response.status_code == 200
    page = response.content.decode()
    assert 'Shelf Of The' not in page
    assert 'ocation: ' not in page


def test_the_owner_sees_the_own_locations(client, data):
    """The owner filters by any own location, and by none of another user;
    the item page shows both locations of the item."""
    want = data.want
    of_item = _record_locations(data)
    client.force_login(data.owner)
    first, second = data.items
    page = client.get(_collection_url(want)).content.decode()
    for field, location in of_item.items():
        assert sorted(_choices(page, field)) == [
          '---------', field + ' Other Shelf Of The Owner',
          field + ' Shelf Of The Item']
        filtered = client.get('%s?%s=%d' % (
          _collection_url(want), field, location.id)).content.decode()
        assert 'href="%s?' % _item_url(first, want) in filtered
        assert 'href="%s' % _item_url(second, want) not in filtered
    page = ' '.join(client.get(
      _item_url(first, want)).content.decode().split())
    assert 'Location: location Shelf Of The Item' in page
    assert 'Purchase location: purchase_location Shelf Of The Item' in page


def _record_own_want_status(data):
    """The want list shows the own/want status: the first item is owned,
    the second one is wanted."""
    data.want.own_used = True
    data.want.save()
    CollectionItem.objects.filter(id=data.items[0].id).update(own=True)


@pytest.mark.parametrize('reader', [None, 'reader'])
def test_the_link_does_not_tell_the_own_want_status(client, data, reader):
    """With the link the own/want status is on no item page and is no
    filter: a value for it in the address leaves the list whole."""
    want = data.want
    _record_own_want_status(data)
    key = _share(want)
    if reader:
        client.force_login(getattr(data, reader))
    for item in data.items:
        response = client.get(_item_url(item, want, key))
        assert response.status_code == 200
        page = response.content.decode()
        assert 'I own this comic.' not in page
        assert 'I want this comic.' not in page
    for query in ('', '&own=True', '&own=False'):
        page = client.get(_collection_url(want, key) + query).content.decode()
        assert 'name="publisher"' in page
        assert 'name="own"' not in page
        for item in data.items:
            assert 'href="%s' % _item_url(item, want, key) in page


def test_the_owner_filters_a_shared_collection_by_own_want(client, data):
    """The owner keeps the own/want filter on a collection with a secret
    link, also with the key in the address, and Edit Shown Items takes
    only the items that it shows."""
    want = data.want
    _record_own_want_status(data)
    key = _share(want)
    client.force_login(data.owner)
    owned, wanted = data.items
    for own, shown, other in (('True', owned, wanted),
                              ('False', wanted, owned)):
        for start in ('?', '?key=%s&' % key):
            query = '%sown=%s' % (start, own)
            page = client.get(_collection_url(want) + query,
                              follow=True).content.decode()
            assert 'name="own"' in page
            assert 'href="%s?own=%s"' % (_item_url(shown, want), own) in page
            assert 'href="%s' % _item_url(other, want) not in page
        response = client.get(reverse(
          'edit_collection_items', kwargs={'collection_id': want.id}) + query)
        assert 'edit the selected 1 items' in response.content.decode()


@pytest.mark.parametrize('key', [
  'wrong', '', chr(233), 'withdrawn', 'of the have collection',
  'of the other collector'])
def test_a_wrong_or_withdrawn_key_gives_404(client, data, key):
    """Any key but the current one of the collection gives 404."""
    want = data.want
    if key == 'withdrawn':
        key = _share(want)
        want.share_key = ''
        want.save()
    else:
        _share(want)
    if key == 'of the have collection':
        key = _share(data.have)
    if key == 'of the other collector':
        key = _share(data.reader.collector.default_want_collection)
    for user in (None, data.reader):
        if user:
            client.force_login(user)
        assert client.get(_collection_url(want, key)).status_code == 404
        assert client.get(
          _item_url(data.items[0], want, key)).status_code == 404


def test_an_empty_key_gives_404_when_there_was_never_a_link(client, data):
    """An empty key gives 404 on the page of a private collection that
    never had a link and on its item pages."""
    want = data.want
    assert want.share_key == ''
    for user in (None, data.reader):
        if user:
            client.force_login(user)
        assert client.get(_collection_url(want, '')).status_code == 404
        assert client.get(
          _item_url(data.items[0], want, '')).status_code == 404


def test_without_the_link_the_collection_reads_as_before(client, data):
    """Without the key a private collection still sends visitors to the
    login and refuses other users; a public one is read as before and its
    pages do not show the key."""
    want = data.want
    key = _share(want)
    response = client.get(_collection_url(want))
    assert response.status_code == 302
    assert response.url.startswith(settings.LOGIN_URL)
    client.force_login(data.reader)
    assert client.get(_collection_url(want)).status_code == 403
    assert client.get(_item_url(data.items[0], want)).status_code == 403

    want.public = True
    want.save()
    for user in (None, data.reader):
        client.logout()
        if user:
            client.force_login(user)
        for url in (_collection_url(want), _collection_url(want, key),
                    _collection_url(want, 'wrong'),
                    _item_url(data.items[0], want),
                    _item_url(data.items[0], want, key)):
            response = client.get(url, follow=True)
            assert response.status_code == 200
            assert key not in response.content.decode()
    client.force_login(data.owner)
    page = client.get(_collection_url(want)).content.decode()
    assert 'value="http://testserver%s"' % _collection_url(want, key) in page


def _addresses(page):
    """Every address of the page that a click, a form or htmx opens."""
    return [unescape(url) for url in re.findall(
      r'(?:href|action|hx-get|hx-post)="([^"]*)"', page)]


@pytest.mark.parametrize('reader', [None, 'reader'])
def test_only_the_links_in_the_collection_carry_the_key(client, data, reader):
    """With the link, the sort and a filter, every link of the collection
    page and of the item page that stays in the collection has the key
    once, and no other link has it. The arrow and the name of the
    collection keep the sort and the filter too.
    Source: the secret link opens its own collection only."""
    want = data.want
    key = _share(want)
    if reader:
        client.force_login(getattr(data, reader))
    first, second = data.items
    Issue.objects.filter(id=second.issue_id).update(deleted=True)
    query = '&sort=-added&series=%d' % first.issue.series_id
    own = {_collection_url(want), _item_url(first, want),
           _item_url(second, want)}
    for url in (_collection_url(want, key) + query,
                _item_url(second, want, key) + query):
        response = client.get(url)
        assert response.status_code == 200
        kept = set()
        for address in _addresses(response.content.decode()):
            parts = urlsplit(address)
            values = parse_qs(parts.query)
            if parts.path in own or address.startswith('?'):
                assert values['key'] == [key], address
                kept.add(parts.path)
                if parts.path:
                    assert values['sort'] == ['-added']
                    assert values['series'] == [str(first.issue.series_id)]
            else:
                assert key not in address
        assert kept == ({'', *own} - {_collection_url(want)}
                        if url.startswith(_collection_url(want))
                        else own - {_item_url(second, want)})


@pytest.mark.parametrize('way', ['owner', 'reader', None])
def test_who_needs_no_key_is_sent_to_the_address_without_it(client, data,
                                                            way):
    """The owner, and every reader of a public collection, who open the
    secret link go to the same address without the key, with its sort and
    its filter; the key is then only in the field that shows the link to
    the owner."""
    want = data.want
    key = _share(want)
    if way != 'owner':
        want.public = True
        want.save()
    if way:
        client.force_login(getattr(data, way))
    for url in (_collection_url(want), _item_url(data.items[0], want)):
        for query in ('', 'sort=-added&publisher='):
            response = client.get('%s?key=%s&%s' % (url, key, query))
            assert response.status_code == 302
            assert response.url == url + ('?' + query if query else '')
            page = client.get(response.url).content.decode()
            shown = way == 'owner' and url == _collection_url(want)
            assert page.count(key) == int(shown)
            assert not [a for a in _addresses(page) if key in a]


@pytest.mark.parametrize('reader', [None, 'reader'])
def test_item_pages_have_no_own_want_filter_with_the_link(client, data,
                                                          reader):
    """With the link, the page of an item has no own/want filter, like the
    page of the collection: the arrows and the name of the collection
    follow the whole list."""
    want = data.want
    _record_own_want_status(data)
    key = _share(want)
    if reader:
        client.force_login(getattr(data, reader))
    first, second = data.items
    for own in ('True', 'False'):
        for item, other in ((first, second), (second, first)):
            page = client.get(_item_url(item, want, key) +
                              '&own=' + own).content.decode()
            assert 'href="%s' % _item_url(other, want, key) in page
            assert 'href="%s?page=1&amp;key=%s"' % (_collection_url(want),
                                                    key) in page


@pytest.mark.parametrize('reader', [None, 'reader'])
def test_readers_of_a_public_collection_filter_by_own_want(client, data,
                                                           reader):
    """A public collection offers the own/want filter to every reader, and
    the page of an item follows it too: the item that the filter leaves
    out is no neighbor, and the name of the collection keeps the filter.
    Source: #1004, "A public collection reads as before"."""
    want = data.want
    want.public = True
    want.save()
    _record_own_want_status(data)
    owned, wanted = data.items
    if reader:
        client.force_login(getattr(data, reader))
    for own, shown, other in (('True', owned, wanted),
                              ('False', wanted, owned)):
        page = client.get('%s?own=%s' % (_collection_url(want),
                                         own)).content.decode()
        assert 'name="own"' in page
        assert 'href="%s?own=%s"' % (_item_url(shown, want), own) in page
        assert 'href="%s' % _item_url(other, want) not in page
        page = client.get('%s?own=%s' % (_item_url(shown, want),
                                         own)).content.decode()
        assert 'href="%s' % _item_url(other, want) not in page
        assert 'href="%s?own=%s&amp;page=1"' % (_collection_url(want),
                                                own) in page


@pytest.mark.parametrize('way', ['link', 'public'])
@pytest.mark.parametrize('reader', [None, 'reader'])
def test_only_the_owner_has_a_location_filter_on_item_pages(client, data,
                                                            reader, way):
    """For a reader who is not the owner, with the link or on a public
    collection, the page of an item has no location filter, like the page
    of the collection: the arrows follow the whole list.
    Source: the maintainer on #1004, "the intention was to show no
    locations at all to non-owners"."""
    want = data.want
    of_item = _record_locations(data)
    key = None
    if way == 'link':
        key = _share(want)
    else:
        want.public = True
        want.save()
    if reader:
        client.force_login(getattr(data, reader))
    first, second = data.items
    for field, location in of_item.items():
        page = client.get('%s%s%s=%d' % (
          _item_url(first, want, key), '&' if key else '?', field,
          location.id)).content.decode()
        assert 'href="%s' % _item_url(second, want, key) in page
        back = [urlsplit(address) for address in _addresses(page)
                if urlsplit(address).path == _collection_url(want)]
        assert len(back) == 1
        assert field not in parse_qs(back[0].query)


def _reported_addresses(page):
    """The addresses that the links to report an error send: the one of
    the page footer first, then the one of the "Page not found" page."""
    addresses = []
    for href in re.findall(r'href="(https://[^"]*)"', page):
        url = urlsplit(unescape(href))
        query = parse_qs(url.query)
        if url.netloc == 'errors.comics.org':
            addresses.insert(0, query['bug_file_loc'][0])
        elif url.path.endswith('/gcd-django/issues/new'):
            start = 'Occurred at '
            body = query['body'][0]
            assert body.startswith(start)
            addresses.append(body[len(start):])
    return addresses


def test_the_links_to_report_an_error_name_the_page(client, data):
    """The links to report an error give the address of the page, with its
    filters and without the parameter key. This holds for the collection,
    an item, an item that is not in the collection, and a removed item."""
    want = data.want
    key = _share(want)
    first, second = data.items
    second.collections.set([data.have])
    wanted = 'http://testserver' + _collection_url(want)

    page = client.get(_collection_url(want, key) +
                      '&variants_since=2026-10-10').content.decode()
    assert _reported_addresses(page) == [
      wanted + '?variants_since=2026-10-10']

    for item in (first, second):
        response = client.get(_item_url(item, want, key))
        assert response.status_code == 200
        assert _reported_addresses(response.content.decode()) == [
          'http://testserver' + _item_url(item, want)]

    address = _item_url(first, want)
    first.delete()
    response = client.get('%s?key=%s' % (address, key))
    assert response.status_code == 404
    assert _reported_addresses(response.content.decode()) == [
      'http://testserver' + address] * 2
