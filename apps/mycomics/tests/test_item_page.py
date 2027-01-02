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
    form = re.search(r'<form[^>]*action="%s".*?</form>' % re.escape(action),
                     page, re.S)
    assert form, 'no form posts to %s' % action
    return form.group(0)


def _attributes(page, text):
    """The attributes of the one link or button of the page with the text."""
    tags = re.findall(r'<(?:a|button) ([^>]*)>\s*%s\s*</' % text, page)
    assert len(tags) == 1, tags
    return dict(re.findall(r'([\w-]+)="([^"]*)"', tags[0]))


def _dialog(client, item, name='move_item'):
    """The dialog that copies or moves the item, or the one of the given
    view, as htmx asks for it."""
    response = client.get(_url(name, item), headers={'HX-Request': 'true'})
    assert response.status_code == 200
    return response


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
    """Delete is a plain form, and the dialogs are not Bootstrap ones."""
    page = _page(client, items[0])
    assert 'BootstrapDialog' not in page
    assert 'data-toggle' not in page


def test_header_names_the_issue_and_its_neighbours(client, items):
    """The header names the issue and leads to the items before and after
    it in the collection."""
    first, second = items
    for item, neighbour in ((first, second), (second, first)):
        page = _page(client, item)
        assert item.issue.full_name_with_variant_link in page
        links = re.findall(r'href="(/item/\d+/collection/1/view/)"', page)
        assert links == [_url('view_item', neighbour)]


def test_issue_is_the_heading_of_the_page(client, items):
    """The issue is the h1 heading of the page, as on the old page."""
    page = _page(client, items[0])
    heading = re.search(r'<h1[^>]*>(.*?)</h1>', page, re.S)
    assert heading
    assert items[0].issue.full_name_with_variant_link in heading.group(1)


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
    links = re.findall(r'<a href="%s"\s*>(.*?)</a>'
                       % re.escape(items[0].issue.get_absolute_url()),
                       _page(client, items[0]), re.S)
    assert any('<img ' in link for link in links)


def test_cover_has_a_border(client, items):
    """The cover sits in a box with a border, as on the old page."""
    assert re.search(r'<div class="border border-gray-200 rounded p-1">\s*'
                     r'<a href="%s"'
                     % re.escape(items[0].issue.get_absolute_url()),
                     _page(client, items[0]))


def _widths(html):
    """The width classes of each button of a part of a page."""
    return [' '.join(name for name in names.split() if name.startswith('w-'))
            for names in re.findall(r'class="([^"]*btn-blue-editing[^"]*)"',
                                    html)]


def test_buttons_of_the_page_share_one_width(client, items):
    """Edit, Delete from collection and To other collection are as wide as
    each other."""
    assert _widths(_page(client, items[0])) == ['w-48'] * 3


def test_buttons_of_the_dialog_share_one_width(client, items):
    """Copy, Move and Cancel of the dialog are as wide as each other."""
    assert _widths(_dialog(client, items[0]).content.decode()) == \
        ['w-24'] * 3


def test_delete_opens_a_dialog(client, items):
    """Delete from collection asks the delete address with htmx and adds
    the dialog to the page; the browser asks nothing."""
    page = _page(client, items[0])
    delete = _url('delete_item', items[0])
    attributes = _attributes(page, 'Delete from collection')
    assert attributes['type'] == 'button'
    assert attributes['hx-get'] == delete
    assert attributes['hx-target'] == 'body'
    assert attributes['hx-swap'] == 'beforeend'
    assert 'confirm(' not in page
    assert 'action="%s"' % delete not in page


def test_delete_dialog_asks_first(client, items):
    """The dialog asks before the item is removed: Delete posts its form,
    Cancel closes the dialog; both are as wide as each other."""
    Collection.objects.filter(pk=1).update(name='Tom & "Jerry"')
    response = _dialog(client, items[0], 'delete_item')
    page = response.content.decode()
    names = {template.name for template in response.templates}
    assert 'mycomics/bits/tw_collection_item_delete_modal.html' in names
    assert 'gcd/tw_base.html' not in names
    assert '<div id="modal"' in page
    assert 'HX-Request' in response.get('Vary', '')
    heading = ' '.join(re.search(r'<h2[^>]*>(.*?)</h2>', page, re.S)
                       .group(1).split())
    assert heading == 'Do you want to remove the issue %s from the ' \
        'collection %s?' % (escape(items[0].issue.full_name()),
                            'Tom &amp; &quot;Jerry&quot;')
    form = _form(page, _url('delete_item', items[0]))
    assert 'method="POST"' in form
    assert 'name="csrfmiddlewaretoken"' in form
    assert re.search(r'type="submit"\s+value="Delete"', form)
    cancel = _attributes(form, 'Cancel')
    assert cancel['type'] == 'button'
    assert cancel['_'] == 'on click trigger closeModal'
    assert _widths(page) == ['w-24'] * 2
    assert items[0].collections.filter(pk=1).exists()


def test_delete_address_has_no_page(client, items):
    """Without htmx the delete address answers only to its form, as
    before, and removes nothing."""
    page = client.get(_url('delete_item', items[0])).content.decode()
    assert 'This page may only be accessed through the proper form.' in page
    assert items[0].collections.filter(pk=1).exists()


def test_delete_dialog_of_an_item_not_in_the_collection(client, items):
    """The dialog answers only for a collection that holds the item."""
    response = client.get(_url('delete_item', items[0], 101),
                          headers={'HX-Request': 'true'})
    page = response.content.decode()
    assert 'belong to given collection.' in page
    assert '<div id="modal"' not in page


def test_to_other_collection_opens_a_dialog(client, items):
    """To other collection asks the move address with htmx and adds the
    dialog to the page, which has no list of collections of its own."""
    page = _page(client, items[0])
    move = _url('move_item', items[0])
    attributes = _attributes(page, 'To other collection')
    assert 'js/htmx.min.js' in page
    assert attributes['type'] == 'button'
    assert attributes['hx-get'] == move
    assert attributes['hx-target'] == 'body'
    assert attributes['hx-swap'] == 'beforeend'
    assert 'name="collection"' not in page
    assert 'action="%s"' % move not in page


def test_dialog_offers_the_other_collections(client, items):
    """Copy and Move of the dialog post the chosen collection, without the
    current one; Cancel closes the dialog."""
    response = _dialog(client, items[0])
    page = response.content.decode()
    names = {template.name for template in response.templates}
    assert 'mycomics/bits/tw_collection_item_move_modal.html' in names
    assert 'gcd/tw_base.html' not in names
    assert '<div id="modal"' in page
    assert 'HX-Request' in response.get('Vary', '')
    heading = ' '.join(re.search(r'<h2[^>]*>(.*?)</h2>', page, re.S)
                       .group(1).split())
    assert heading == 'Copy or move %s to another collection' \
        % escape(items[0].issue.full_name())
    form = _form(page, _url('move_item', items[0]))
    assert '<option value="101">' in form
    assert '<option value="1">' not in form
    assert 'name="csrfmiddlewaretoken"' in form
    for name, value in (('copy', 'Copy'), ('move', 'Move')):
        assert re.search(r'type="submit"[^>]*name="%s"\s+value="%s"'
                         % (name, value), form)
    # Copy and Move follow the list they act on, on its line.
    assert re.search(r'</select>\s*<input [^>]*name="copy"', form)
    cancel = _attributes(form, 'Cancel')
    assert cancel['type'] == 'button'
    assert cancel['_'] == 'on click trigger closeModal'


def test_move_address_has_no_page(client, items):
    """Without htmx the move address answers only to its form, as before."""
    page = client.get(_url('move_item', items[0])).content.decode()
    assert 'This page may only be accessed through the proper form.' in page


def test_no_move_without_another_collection(client, items):
    """An item in all the collections of its owner has no Move button."""
    items[0].collections.add(101)
    page = _page(client, items[0])
    assert _url('move_item', items[0]) not in page
    assert 'To other collection' not in page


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
    assert message in response.content.decode()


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
    for name in ('delete_item', 'move_item'):
        assert _url(name, items[0]) not in page
    # Built by hand: the old site has no such address to reverse.
    edit = _url('view_item', items[0]).replace('/view/', '/edit/')
    assert edit not in page and 'href="#edit-item"' not in page


def test_tags_are_sorted_by_name(client, items):
    """The tags of the item read in name order, not in the order they were
    added: 'zeta tag', added first and older, comes after 'alpha tag'
    (show_keywords_comma on the keywords of the item, as in beta)."""
    items[0].keywords.add('zeta tag')
    items[0].keywords.add('alpha tag')
    text = ' '.join(_page(client, items[0]).split())
    assert ('Tags: <a href="/keyword/alpha%20tag/story/">alpha tag</a>, '
            '<a href="/keyword/zeta%20tag/story/">zeta tag</a>') in text
