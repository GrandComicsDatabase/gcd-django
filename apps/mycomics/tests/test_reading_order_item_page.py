"""The page of an item of a My Comics reading list, and its dialogs."""
import html
import re

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Story, StoryType
from apps.mycomics.models import ReadingOrder, ReadingOrderItem
from apps.mycomics.tests.test_reading_order_item_cancel import (  # noqa: F401
    _reading_list_url, item, mycomics_site)
from apps.oi.models import STORY_TYPES

HTMX = {'HX-Request': 'true'}


def _url(name, item):  # noqa: F811
    """The address of a view of the item, in its reading list."""
    return reverse(name, kwargs={'item_id': item.id,
                                 'reading_order_id': item.reading_order_id})


def _page(client, item):  # noqa: F811
    """The page of the item, as the current user sees it."""
    response = client.get(_url('view_reading_order_item', item))
    assert response.status_code == 200
    return response.content.decode()


def _tags(page, text):
    """The attributes of each link or button of the page with the text."""
    return [dict(re.findall(r'([\w-]+)="([^"]*)"', tag)) for tag in
            re.findall(r'<(?:a|button) ([^>]*)>\s*%s\s*</' % text, page)]


def _add_item(item, number, sequence_number):  # noqa: F811
    """Another issue of the series, in the reading list of the item."""
    issue = Issue.objects.create(
      number=number, series=item.issue.series, sort_code=int(number),
      publication_date='1990', key_date='1990-02-00')
    return ReadingOrderItem.objects.create(
      reading_order=item.reading_order, issue=issue,
      sequence_number=sequence_number)


def _other_reader(owner):
    """Another user with a collector, as the owner of the list has."""
    reader = User.objects.create_user('other.reader')
    type(owner.indexer).objects.create(
      user=reader, country=owner.indexer.country)
    type(owner.collector).objects.create_collector(
      reader, grade_system=owner.collector.grade_system,
      default_language=owner.collector.default_language)
    return reader


def test_page_is_a_tailwind_page(client, item):  # noqa: F811
    """The page is built on the Tailwind page of a collection item and has
    nothing of Bootstrap."""
    response = client.get(_url('view_reading_order_item', item))

    names = {template.name for template in response.templates}
    assert 'mycomics/collection_item.html' in names
    assert 'gcd/tw_base.html' in names
    assert 'mycomics/base.html' not in names
    page = response.content.decode()
    assert 'BootstrapDialog' not in page
    assert 'data-toggle' not in page


def test_heading_and_cover_lead_to_the_issue(client, item):  # noqa: F811
    """The issue is the heading of the page; its cover links to it."""
    page = _page(client, item)

    heading = re.search(r'<h1[^>]*>(.*?)</h1>', page, re.S).group(1)
    assert item.issue.full_name_with_variant_link in heading
    links = re.findall(r'<a href="%s"\s*>(.*?)</a>'
                       % re.escape(item.issue.get_absolute_url()), page, re.S)
    assert any('<img ' in link for link in links)


def test_page_leads_to_the_items_beside_it(client, item):  # noqa: F811
    """Previous and next follow the order of the list; the first item has
    no previous one and the last no next one."""
    last = _add_item(item, '2', 3)
    middle = _add_item(item, '3', 2)

    def beside(shown):
        """The previous and the next address on the page of the item."""
        page = _page(client, shown)
        return [re.findall(r'href="([^"]*)"\s*aria-label="%s item"' % name,
                           page) for name in ('Previous', 'Next')]

    addresses = [_url('view_reading_order_item', shown)
                 for shown in (item, middle, last)]
    assert beside(item) == [[], [addresses[1]]]
    assert beside(middle) == [[addresses[0]], [addresses[2]]]
    assert beside(last) == [[addresses[1]], []]


def test_other_lists_take_no_query_each(client, item):  # noqa: F811
    """The line "Also in:" names every other list of the owner that holds
    the issue, with the same queries for one list and for several, and no
    list of another reader."""
    def also_in(number):
        """Adds the issue to a new list; its link on the page."""
        other = ReadingOrderItem.objects.create(
          issue=item.issue, sequence_number=number,
          reading_order=ReadingOrder.objects.create(
            collector=item.reading_order.collector, name='List %d' % number))
        return '<a href="%s">List %d</a>' % (
          _url('view_reading_order_item', other), number)

    def queries():
        """How many queries the page takes, and its line of lists."""
        with CaptureQueriesContext(connection) as context:
            page = _page(client, item)
        return len(context), re.search('Also in: (.*)', page).group(1).strip()

    foreign = ReadingOrder.objects.create(
      name='List of another reader',
      collector=_other_reader(item.reading_order.collector.user).collector)
    ReadingOrderItem.objects.create(reading_order=foreign, issue=item.issue,
                                    sequence_number=1)
    links = [also_in(1)]
    _page(client, item)
    one_list, line = queries()
    assert line == links[0]

    links += [also_in(number) for number in (2, 3, 4)]
    assert queries() == (one_list, ' / '.join(links))


def test_story_and_read_status_are_shown(client, item):  # noqa: F811
    """The page names the story of the item, and says if it was read only
    when the reading list shows the read status."""
    page = _page(client, item)
    assert 'Story:' not in page
    assert 'Was read:' not in page

    item.story = Story.objects.create(
      issue=item.issue, title='Tom & Jerry', sequence_number=1,
      type=StoryType.objects.get(id=STORY_TYPES['comic story']))
    item.was_read = True
    item.save()
    ReadingOrder.objects.filter(id=item.reading_order_id).update(
      was_read_used=True)

    text = ' '.join(_page(client, item).split())
    assert 'Story: Tom &amp; Jerry<' in text
    assert 'Was read: yes<' in text


def test_deleted_issue_is_told(client, item):  # noqa: F811
    """The page says when the issue was deleted from the GCD, as the page
    of a collection item does."""
    notice = 'This issue was deleted from the GCD.'
    assert notice not in _page(client, item)

    Issue.objects.filter(id=item.issue_id).update(deleted=True)

    assert notice in _page(client, item)


@pytest.mark.parametrize('text, name', [
    ('Edit', 'edit_reading_order_item'),
    ('Delete from reading order', 'delete_reading_order_item')])
def test_button_opens_its_dialog(client, item, text, name):  # noqa: F811
    """Edit and Delete ask their address with htmx and add the dialog to
    the page."""
    page = _page(client, item)

    assert 'js/htmx.min.js' in page
    button, = _tags(page, text)
    assert button['hx-get'] == _url(name, item)
    assert button['hx-target'] == 'body'
    assert button['hx-swap'] == 'beforeend'


def test_address_with_edit_item_opens_the_dialog(client, item):  # noqa: F811
    """An address that ends with #edit-item opens the edit dialog, and
    without JavaScript Edit leads to the edit page."""
    button, = _tags(_page(client, item), 'Edit')

    assert button['hx-trigger'] == \
        "click, load[location.hash == '#edit-item']"
    assert button['href'] == _url('edit_reading_order_item', item)


def test_edit_dialog_saves_the_item(client, item):  # noqa: F811
    """The form of the dialog, sent as the page shows it with another
    number, saves the item; Cancel closes the dialog."""
    response = client.get(_url('edit_reading_order_item', item),
                          headers=HTMX)

    dialog = response.content.decode()
    assert dialog.count('<div id="modal"') == 1
    assert '<html' not in dialog
    assert 'HX-Request' in response['Vary']
    assert 'Editing Reading List Item: %s' % item.issue.full_name() in \
        html.unescape(dialog)
    cancel, = _tags(dialog, 'Cancel')
    assert cancel['type'] == 'button'
    assert cancel['_'] == 'on click trigger closeModal'
    action = re.search(r'<form action="([^"]*)" method="POST">', dialog)
    number = re.search(r'name="sequence_number" value="(\d+)"', dialog)
    assert number.group(1) == '1'

    response = client.post(html.unescape(action.group(1)),
                           {'sequence_number': 7, 'story': '',
                            'was_read': 'unknown', 'submit': 'Submit'})

    assert response.status_code == 302
    assert response.url == _reading_list_url(item)
    item.refresh_from_db()
    assert item.sequence_number == 7


def test_edit_address_without_htmx_is_a_page(client, item):  # noqa: F811
    """The Edit link of the reading list still opens the edit page."""
    page = client.get(
      _url('edit_reading_order_item', item)).content.decode()

    assert '<html' in page
    assert '<div id="modal"' not in page


def test_wrong_number_shows_the_form_again(client, item):  # noqa: F811
    """A value that is not valid is not saved: the edit page comes back
    with the message, the error and the value."""
    response = client.post(_url('edit_reading_order_item', item),
                           {'sequence_number': 'x', 'story': ''})

    assert response.status_code == 200
    page = response.content.decode()
    assert 'Some data was entered incorrectly.' in page
    assert 'Enter a whole number.' in page
    assert re.search(r'name="sequence_number" value="x"', page)
    item.refresh_from_db()
    assert item.sequence_number == 1


def test_delete_dialog_asks_then_deletes(client, item):  # noqa: F811
    """The dialog asks before the item is removed; its form removes it and
    leads to the reading list, which shows the message."""
    ReadingOrder.objects.filter(id=item.reading_order_id).update(
      name='Tom & "Jerry"')
    url = _url('delete_reading_order_item', item)

    response = client.get(url, headers=HTMX)

    dialog = response.content.decode()
    assert dialog.count('<div id="modal"') == 1
    assert 'HX-Request' in response['Vary']
    heading = re.search(r'<h2[^>]*>(.*?)</h2>', dialog, re.S).group(1)
    assert ' '.join(heading.split()) == (
      'Do you want to remove the issue %s from the reading list '
      'Tom &amp; &quot;Jerry&quot;?' % html.escape(item.issue.full_name()))
    assert ReadingOrderItem.objects.filter(id=item.id).exists()
    form = re.search(r'<form method="POST" action="([^"]*)">', dialog)
    assert 'name="csrfmiddlewaretoken"' in dialog
    assert len(_tags(dialog, 'Cancel')) == 1

    response = client.post(html.unescape(form.group(1)), follow=True)

    assert response.redirect_chain == [(_reading_list_url(item), 302)]
    assert 'removed from Reading List Tom &amp; &quot;Jerry&quot;' in \
        response.content.decode()
    assert not ReadingOrderItem.objects.filter(id=item.id).exists()


def test_remove_in_the_list_reloads_the_list(client, item):  # noqa: F811
    """Remove of the reading list page, sent by htmx, still has the page
    loaded again."""
    response = client.post(_url('delete_reading_order_item', item),
                           headers=HTMX)

    assert response.status_code == 200
    assert response['HX-Refresh'] == 'true'
    assert not ReadingOrderItem.objects.filter(id=item.id).exists()


def test_delete_address_has_no_page(client, item):  # noqa: F811
    """Without htmx the delete address answers only to its form, as
    before, and removes nothing."""
    page = client.get(
      _url('delete_reading_order_item', item)).content.decode()

    assert 'This page may only be accessed through the proper form.' in page
    assert ReadingOrderItem.objects.filter(id=item.id).exists()


@pytest.mark.parametrize('logged_in', [True, False])
def test_reader_of_a_public_list_has_no_actions(client, item,  # noqa: F811
                                                logged_in):
    """Another reader and a visitor see the item, no Edit and no Delete;
    the dialogs are refused to another reader."""
    ReadingOrder.objects.filter(id=item.reading_order_id).update(public=True)
    owner = item.reading_order.collector.user
    client.logout()
    names = ('edit_reading_order_item', 'delete_reading_order_item')
    if logged_in:
        client.force_login(_other_reader(owner))
        for name in names:
            dialog = client.get(_url(name, item), headers=HTMX)
            assert '<div id="modal"' not in dialog.content.decode()

    page = _page(client, item)

    assert item.issue.full_name_with_variant_link in page
    for name in names:
        assert _url(name, item) not in page
    for text in ('Edit', 'Delete from reading order'):
        assert _tags(page, text) == []
