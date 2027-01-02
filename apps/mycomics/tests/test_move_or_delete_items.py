"""My Comics moves or deletes the selected items of a collection at once."""
import importlib
import re
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches, reverse
from taggit.models import TaggedItem

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import CollectionItem, Collector, ConditionGradeScale
from apps.stddata.models import Country, Date, Language


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def data(db, client):
    """On My Comics the logged-in owner has 3 items, another collector 1."""
    country = Country.objects.get_or_create(
      id=936, defaults={'code': 'n6', 'name': 'Testland M'})[0]
    language = Language.objects.get_or_create(
      id=936, defaults={'code': 'n6', 'name': 'Testish M'})[0]
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      publisher=Publisher.objects.create(
        name='Some Publisher', country=country, year_began=1990),
      publication_dates='1990')
    scale = ConditionGradeScale.objects.create(name='Some Scale')
    data = SimpleNamespace()
    for prefix in ('', 'other_'):
        user = User.objects.create_user(prefix + 'collector')
        Indexer.objects.create(user=user, country=country)
        Collector.objects.create_collector(user, grade_system=scale,
                                           default_language=language)
        setattr(data, prefix + 'have', user.collector.default_have_collection)
        setattr(data, prefix + 'want', user.collector.default_want_collection)
    for number, name in enumerate(('first', 'second', 'third', 'foreign')):
        item = CollectionItem.objects.create(
          own=True, issue=Issue.objects.create(
            number=str(number), series=series, sort_code=number,
            publication_date='1990', key_date='1990-01-00'))
        item.collections.add(data.other_have if number == 3 else data.have)
        setattr(data, name, item)
    client.force_login(data.have.collector.user)
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield data
    _reload_urls()


def _url(view, collection):
    """The address of the view for the collection."""
    return reverse(view, kwargs={'collection_id': collection.id})


def _ids(items):
    """The ids of the items, and the values that stand for wrong ids."""
    return [getattr(i, 'id', i) for i in items]


def _post(client, source, action, items, method='post', **fields):
    """Sends the selection as the dialog posts it, from the second page."""
    return getattr(client, method)(
      _url('move_or_delete_items', source) + '?page=2',
      {'action': action, 'items': _ids(items), **fields})


def _dialog(client, source, action, items):
    """The dialog of Move Selected or Remove Selected of the second page,
    as htmx asks for it with the ticked boxes."""
    return client.get(_url('move_or_delete_items', source),
                      {'page': 2, 'action': action, 'items': _ids(items)},
                      headers={'HX-Request': 'true'})


def _heading(page):
    """The heading of the dialog, with its white space collapsed."""
    return ' '.join(re.search(r'<h2[^>]*>(.*?)</h2>', page, re.S)
                    .group(1).split())


def _widths(html):
    """The width classes of each button of a part of a page."""
    return [' '.join(name for name in names.split() if name.startswith('w-'))
            for names in re.findall(r'class="([^"]*btn-blue-editing[^"]*)"',
                                    html)]


def test_collection_page_offers_the_selection_to_its_owner(client, data):
    """Each cover has a box; Select all on this page, Move Selected and
    Remove Selected are grouped above the covers, as wide as each other,
    and ask with htmx for their dialog with the ticked boxes and the page
    shown. A visitor of the public collection gets none of them."""
    have = data.have
    page = client.get(_url('view_collection', have) + '?page=1')
    page = page.content.decode()
    for item in have.items.all():
        assert re.search(r'<input type="checkbox" name="items" value="%d" '
                         r'aria-label="[^"]+"' % item.id, page)
    group = re.search(r'<div class="flex flex-wrap items-center border '
                      r'rounded px-1 mb-1">(.*?)</div>', page, re.S).group(1)
    assert re.search(r'<input type="checkbox"[^>]*getElementsByName'
                     r'.*Select all on this page', group, re.S)
    for action, text in (('move', 'Move Selected'),
                         ('delete', 'Remove Selected')):
        button = re.search(r'<button ([^>]*)>%s</button>' % text, group)
        assert button, text
        attributes = ' '.join(button.group(1).split())
        assert 'hx-get="%s?page=1"' % _url('move_or_delete_items', have) \
            in attributes
        assert '''hx-vals='{"action": "%s"}' ''' % action in attributes
        assert '''hx-include="[name='items']"''' in attributes
        assert 'hx-target="body" hx-swap="beforeend"' in attributes
    parts = group.split('<div class="grid grid-cols-2">')
    assert len(parts) == 2
    assert re.findall(r'>([^<>]*)</button>', parts[1]) == [
      'Move Selected', 'Remove Selected']
    assert _widths(group) == [''] * 2

    have.public = True
    have.save()
    client.force_login(data.other_have.collector.user)
    page = client.get(_url('view_collection', have)).content.decode()
    assert 'name="items"' not in page
    assert 'Move Selected' not in page
    assert 'Remove Selected' not in page


def test_selected_items_move_or_leave_the_collection(client, data):
    """Moved items take the own/want default of the target and the page
    comes back; a removed item stays in its other collection, if any, and
    is deleted otherwise."""
    data.want.own_used, data.want.own_default = True, False
    data.want.save()
    response = _post(client, data.have, 'move', [data.first, data.second],
                     collection=data.want.id)
    assert response.url == _url('view_collection', data.have) + '?page=2'
    assert list(data.have.items.all()) == [data.third]
    assert [(i, i.own) for i in data.want.items.all()] == [
      (data.first, False), (data.second, False)]

    data.first.collections.add(data.have)
    _post(client, data.want, 'delete', [data.first, data.second])
    assert list(data.have.items.all()) == [data.first, data.third]
    assert not data.want.items.exists()
    assert not CollectionItem.objects.filter(id=data.second.id).exists()


@pytest.mark.parametrize('method, source, action, items, target, status', [
  ('post', 'have', 'move', ['first', 'foreign'], 'other_want', 302),
  ('post', 'have', 'move', ['first'], 'have', 302),
  ('post', 'have', 'delete', ['foreign'], 'want', 302),
  ('post', 'have', 'delete', [], 'want', 302),
  ('post', 'have', 'delete', ['x', chr(178)], 'want', 302),
  ('post', 'other_have', 'delete', ['foreign'], 'want', 404),
  ('get', 'have', 'delete', ['first'], 'want', 200)])
def test_refused_requests_change_nothing(client, data, method, source,
                                         action, items, target, status):
    """Items or collections of another collector, the current collection
    as the target, no or wrong ids and a GET without htmx change nothing."""
    response = _post(client, getattr(data, source), action,
                     [getattr(data, i, i) for i in items], method,
                     collection=getattr(data, target).id)
    assert response.status_code == status
    assert data.have.items.count() == 3
    assert list(data.other_have.items.all()) == [data.foreign]
    assert not data.other_want.items.exists()


def _new_items(data, count):
    """New items of the owner's have collection, each with a keyword and
    its acquisition and sell dates."""
    series = data.first.issue.series
    items = []
    for _ in range(count):
        sort_code = Issue.objects.filter(series=series).count() + 10
        item = CollectionItem.objects.create(
          issue=Issue.objects.create(
            number=str(sort_code), series=series, sort_code=sort_code,
            publication_date='1990', key_date='1990-01-00'),
          acquisition_date=Date.objects.create(year='1990'),
          sell_date=Date.objects.create(year='1991'))
        item.collections.add(data.have)
        item.keywords.add('some tag')
        items.append(item)
    return items


@pytest.mark.parametrize('action', ['move', 'delete'])
def test_queries_do_not_grow_with_the_selection(client, data, action):
    """Move Selected and Remove Selected send as many queries for five
    items as for two; the first request, which fills the caches, is not
    compared. Removed items go with their dates and keywords."""
    counts = []
    for count in (1, 2, 5):
        items = _new_items(data, count)
        ids = [item.id for item in items]
        dates = [date for item in items
                 for date in (item.acquisition_date_id, item.sell_date_id)]
        with CaptureQueriesContext(connection) as queries:
            _post(client, data.have, action, items, collection=data.want.id)
        counts.append(len(queries))
        assert not data.have.items.filter(id__in=ids).exists()
        if action == 'move':
            assert data.want.items.filter(id__in=ids).count() == count
            continue
        assert not CollectionItem.objects.filter(id__in=ids).exists()
        assert not Date.objects.filter(id__in=dates).exists()
        assert not TaggedItem.objects.filter(
          content_type=ContentType.objects.get_for_model(CollectionItem),
          object_id__in=ids).exists()
    assert counts[1] == counts[2], counts


def _form(page, source):
    """The form of the dialog, which posts back with the second page."""
    action = '%s?page=2' % _url('move_or_delete_items', source)
    form = re.search(r'<form method="POST"\s+action="%s">(.*?)</form>'
                     % re.escape(action), page, re.S)
    assert form, 'no form posts to %s' % action
    return form.group(1)


def test_move_dialog_posts_the_selection(client, data):
    """Move Selected gets a dialog with the number of selected items of the
    collection and the other collections; Move posts them, Cancel closes
    the dialog, and both are as wide as each other."""
    response = _dialog(client, data.have, 'move',
                       [data.first, data.foreign, 'x'])
    assert response.status_code == 200
    page = response.content.decode()
    names = {template.name for template in response.templates}
    assert 'mycomics/bits/tw_collection_items_modal.html' in names
    assert 'gcd/tw_base.html' not in names
    assert '<div id="modal"' in page
    assert 'HX-Request' in response.get('Vary', '')
    assert _heading(page) == 'Move the selected items to another collection'
    assert 'Selected items: 1' in page
    form = _form(page, data.have)
    assert 'name="csrfmiddlewaretoken"' in form
    assert 'name="action" value="move"' in form
    assert re.findall(r'name="items" value="(\d+)"', form) == [
      str(data.first.id)]
    assert '<option value="%d">' % data.want.id in form
    assert '<option value="%d">' % data.have.id not in form
    assert re.search(r'type="submit"\s+value="Move"', form)
    assert re.search(r'_="on click trigger closeModal">Cancel</button>', form)
    assert _widths(page) == ['w-24'] * 2
    assert data.have.items.count() == 3


def test_remove_dialog_asks_first(client, data):
    """Remove Selected gets a dialog that asks before the selected items
    leave the collection, which it names."""
    data.have.name = 'Comics & "Strips"'
    data.have.save()
    response = _dialog(client, data.have, 'delete', [data.first, data.second])
    assert response.status_code == 200
    page = response.content.decode()
    assert _heading(page) == 'Do you want to remove the selected items ' \
        'from the collection Comics &amp; &quot;Strips&quot;?'
    assert 'Selected items: 2' in page
    form = _form(page, data.have)
    assert 'name="action" value="delete"' in form
    assert re.findall(r'name="items" value="(\d+)"', form) == [
      str(data.first.id), str(data.second.id)]
    assert 'name="collection"' not in form
    assert re.search(r'type="submit"\s+value="Remove"', form)
    assert _widths(page) == ['w-24'] * 2
    assert data.have.items.count() == 3


def test_dialog_without_a_selection_asks_for_one(client, data):
    """Without a ticked box the dialog asks for one and has only Cancel."""
    response = _dialog(client, data.have, 'move', [data.foreign])
    page = response.content.decode()
    assert _heading(page) == 'Please select some items first.'
    assert '<form' not in page
    assert _widths(page) == ['w-24']


@pytest.mark.parametrize('source, action, status', [
  ('have', 'copy', 200), ('other_have', 'move', 404)])
def test_refused_dialogs(client, data, source, action, status):
    """An unknown action gets the error page, a collection of another
    collector is not found; neither gets a dialog."""
    response = _dialog(client, getattr(data, source), action, [data.first])
    assert response.status_code == status
    page = response.content.decode()
    assert '<div id="modal"' not in page
    if status == 200:
        assert 'This page may only be accessed through the proper form.' \
            in page
