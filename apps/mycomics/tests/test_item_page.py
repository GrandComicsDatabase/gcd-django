"""The page of an item of a My Comics collection."""
import re
from runpy import run_path

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.urls import include, path, reverse
from django.utils.html import escape

from apps.gcd.models import Issue
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem

# apps.mycomics.urls has the views of the page only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]

# The texts of the item fields, once each collection field is in use.
FIELD_TEXTS = [
    'I own this comic.', 'Issue is in digital form.', 'Notes: Some notes',
    'Location: -', 'Purchase location: -', 'Grade: -', 'Was read: yes',
    'For sale: no', 'Signed: no', 'Price paid: -', 'Market value: -',
    'Sell price: -', 'Acquisition date: -', 'Sell date: -',
    'My rating: -']


@pytest.fixture
def items(client, db, settings):
    """The seeded issue and its variant, as items of collection 1."""
    settings.ROOT_URLCONF = __name__
    call_command('seed_development_data', verbosity=0)
    variant = Issue.objects.exclude(variant_of=None).get()
    items = []
    for issue in (variant.variant_of, variant):
        item = CollectionItem.objects.create(issue=issue)
        item.collections.add(1)
        items.append(item)
    client.force_login(Collection.objects.get(pk=1).collector.user)
    return items


def _url(name, item, collection_id=1):
    """The url of a view of the item, in a collection."""
    return reverse(name, kwargs={'item_id': item.id,
                                 'collection_id': collection_id})


def _response(client, item):
    """The page of the item, as rendered for the current user."""
    response = client.get(_url('view_item', item))
    assert response.status_code == 200
    return response


def _page(client, item):
    """The text of the page of the item."""
    return _response(client, item).content.decode()


def _form(page, action):
    """The text of the form of the page that posts to the given url."""
    start = page.index('<form method="POST" action="%s"' % action)
    return page[start:page.index('</form>', start)]


def test_item_page_is_a_tailwind_page(client, items):
    """The page is built on the Tailwind base of My Comics."""
    names = {template.name
             for template in _response(client, items[0]).templates}
    assert 'mycomics/collection_item.html' in names
    assert 'mycomics/tw_base_view.html' in names
    assert 'gcd/tw_base.html' in names
    assert 'mycomics/user_base.html' not in names
    assert 'mycomics/base.html' not in names


def test_page_needs_no_bootstrap_dialog(client, items):
    """Delete and Move are plain forms, without the Bootstrap dialogs."""
    page = _page(client, items[0])
    assert 'BootstrapDialog' not in page
    assert 'data-toggle' not in page


def test_header_names_the_issue_and_its_neighbours(client, items):
    """The header bar names the issue, with arrows to the next items."""
    first, second = items
    page = _page(client, first)
    assert first.issue.full_name_with_variant_link in page
    assert re.search(r'<a class="navigation-bar-box-link[^"]*"\s+'
                     r'href="%s"\s+aria-label="Next item">&#5171;</a>'
                     % _url('view_item', second), page)
    assert 'aria-label="Previous item"' not in page
    page = _page(client, second)
    assert re.search(r'<a class="navigation-bar-box-link[^"]*"\s+'
                     r'href="%s"\s+aria-label="Previous item">&#5176;</a>'
                     % _url('view_item', first), page)
    assert 'aria-label="Next item"' not in page


def test_page_links_to_its_collections(client, items):
    """In: links to the collection, Also in: to the other collections."""
    items[0].collections.add(101)
    page = _page(client, items[0])
    names = {pk: re.escape(escape(Collection.objects.get(pk=pk).name))
             for pk in (1, 101)}
    collection = reverse('view_collection', kwargs={'collection_id': 1})
    assert re.search(r'In: <a href="%s\?page=1"\s*>%s</a>'
                     % (collection, names[1]), page)
    assert re.search(r'Also in:\s*<a href="%s"\s*>%s</a>'
                     % (_url('view_item', items[0], 101), names[101]), page)


def test_cover_links_to_the_issue(client, items):
    """The cover of the issue leads to the issue page."""
    assert re.search(r'<a href="%s"\s*><img '
                     % items[0].issue.get_absolute_url(),
                     _page(client, items[0]))


def test_delete_asks_first(client, items):
    """Delete posts its form after the browser asked for a confirmation."""
    Collection.objects.filter(pk=1).update(name='Tom & "Jerry"')
    form = _form(_page(client, items[0]), _url('delete_item', items[0]))
    question = 'Do you want to remove the issue %s from the collection %s?' \
               % (escape(items[0].issue.full_name()),
                  'Tom &amp; &quot;Jerry&quot;')
    assert 'data-question="%s"' % question in form
    assert 'onsubmit="return confirm(this.dataset.question);"' in form
    assert 'name="csrfmiddlewaretoken"' in form
    assert re.search(r'<button class="btn-blue-editing" type="submit"\s*>'
                     r'Delete from collection</button>', form)


def test_move_offers_the_other_collections(client, items):
    """Copy and Move post the chosen collection, without the current one."""
    form = _form(_page(client, items[0]), _url('move_item', items[0]))
    assert '<label for="id_collection">To other collection:</label>' in form
    assert '<option value="101">' in form
    assert '<option value="1">' not in form
    assert 'name="csrfmiddlewaretoken"' in form
    assert re.search(r'type="submit" name="copy"\s+value="Copy"', form)
    assert re.search(r'type="submit" name="move"\s+value="Move"', form)


def test_no_move_without_another_collection(client, items):
    """An item in all the collections of its owner has no Move form."""
    items[0].collections.add(101)
    page = _page(client, items[0])
    assert _url('move_item', items[0]) not in page
    assert 'To other collection:' not in page


@pytest.mark.parametrize('name, data, target, message', [
    ('move_item', {'collection': 101, 'move': 'Move'}, 101,
     'Item moved between collections'),
    ('move_item', {'collection': 101, 'copy': 'Copy'}, 1,
     'Item copied between collections'),
    ('delete_item', {}, 101, 'Item <b>%(issue)s</b> removed from %(name)s'),
])
def test_page_shows_the_messages(client, items, name, data, target,
                                 message):
    """After Move, Copy or Delete the item page shows the message."""
    if name == 'delete_item':
        items[0].collections.add(101)
    response = client.post(_url(name, items[0]), data, follow=True)
    message %= {'issue': escape(items[0].issue.full_name()),
                'name': escape(Collection.objects.get(pk=1).name)}
    assert response.redirect_chain[-1][0] == _url('view_item', items[0],
                                                  target)
    assert '<li>%s</li>' % message in response.content.decode()


def test_the_fields_in_use_are_shown(client, items):
    """Each field the collection uses shows on the page, - when empty."""
    Collection.objects.filter(pk=1).update(**{
      field: True for field in (
        'own_used', 'digital_used', 'location_used',
        'purchase_location_used', 'condition_used', 'was_read_used',
        'for_sale_used', 'signed_used', 'price_paid_used',
        'market_value_used', 'sell_price_used', 'acquisition_date_used',
        'sell_date_used', 'rating_used')})
    CollectionItem.objects.filter(pk=items[0].pk).update(
      own=True, is_digital=True, notes='Some notes', was_read=True)
    text = ' '.join(_page(client, items[0]).split())
    for field_text in FIELD_TEXTS:
        assert field_text in text


def test_visitor_sees_the_owner_and_no_actions(client, items):
    """A visitor of a public collection reads its owner, no buttons."""
    Collection.objects.filter(pk=1).update(public=True, own_used=True)
    CollectionItem.objects.filter(pk=items[0].pk).update(own=True)
    client.logout()
    page = _page(client, items[0])
    owner = Collection.objects.get(pk=1).collector.user.indexer
    assert re.search(r'</a>\s*/ %s\s' % re.escape(escape(str(owner))), page)
    assert 'I own this comic.' not in page
    for name in ('edit_item', 'delete_item', 'move_item'):
        assert _url(name, items[0]) not in page
