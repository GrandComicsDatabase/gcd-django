"""The page of a reading list: its dates and the cells of each item."""
import html
import re
from html.parser import HTMLParser

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Story, StoryType
from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ReadingOrderItem
from apps.mycomics.tests.test_reading_order_item_cancel import (  # noqa: F401
    _reading_list_url, item, mycomics_site)


@pytest.mark.parametrize('flag, on_sale', ((False, '1990-02-03'),
                                           (True, '1990-02-03 ?')))
def test_dates_of_a_reading_list(client, item, flag, on_sale):  # noqa: F811
    """
    A guessed day on sale has its question mark, and the publication date is
    the printed one, not the date that sorts the issues.

    Source: wiki, "A question mark will appear next the Year Began", and
    the column heading Publication Date.
    """
    issue = item.issue
    issue.publication_date = 'Spring 1990'
    issue.key_date = '1990-04-00'
    issue.on_sale_date = '1990-02-03'
    issue.on_sale_date_uncertain = flag
    issue.save()

    response = client.get(_reading_list_url(item))

    cells = [' '.join(html.unescape(cell).split()) for cell
             in re.findall(r'<div[^>]*>([^<]*)</div>',
                           response.content.decode())]
    assert on_sale in cells
    assert 'Spring 1990' in cells
    assert '1990-04-00' not in cells


class _Items(HTMLParser):
    """The items of the grid, each one the list of what its cells show."""

    def __init__(self):
        super().__init__()
        self.items, self.depth = [], 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'div':
            if self.depth:
                self.depth += 1
                if self.depth == 2:
                    self.items[-1].append(
                      {'text': '', 'links': [], 'images': [], 'posts': []})
            elif 'w-[154px]' in attrs.get('class', ''):
                self.depth = 1
                self.items.append([])
        if self.depth < 2:
            return
        cell = self.items[-1][-1]
        if tag == 'a':
            cell['links'].append(attrs['href'])
        if tag == 'img':
            cell['images'].append((attrs['src'], attrs.get('alt')))
        if 'hx-post' in attrs:
            cell['posts'].append((attrs['hx-post'], attrs['hx-confirm']))

    def handle_data(self, data):
        if self.depth > 1:
            self.items[-1][-1]['text'] += data

    def handle_endtag(self, tag):
        if tag == 'div' and self.depth:
            self.depth -= 1


def _items(client, reading_order):
    """The cells of every item on the page of the reading list."""
    response = client.get(reverse(
      'view_reading_order',
      kwargs={'reading_order_id': reading_order.id}))
    assert response.status_code == 200
    page = _Items()
    page.feed(response.content.decode())
    for cells in page.items:
        for cell in cells:
            cell['text'] = ' '.join(cell['text'].split())
    return page.items


def _cell(text='', links=(), images=(), posts=()):
    """What one cell of an item shows."""
    return {'text': text, 'links': list(links), 'images': list(images),
            'posts': list(posts)}


def _two_items(item):  # noqa: F811
    """
    A public reading list with a story of an issue with a cover, read, and
    an issue with neither, not read.
    """
    reading_order = item.reading_order
    reading_order.public = True
    reading_order.was_read_used = True
    reading_order.save()
    Cover.objects.create(issue=item.issue)
    item.story = Story.objects.create(
      issue=item.issue, title='Some Story', page_count=8, sequence_number=1,
      type=StoryType.objects.get_or_create(
        name='comic story', defaults={'sort_code': 19})[0])
    item.was_read = True
    item.save()
    second = Issue.objects.create(
      number='2', series=item.issue.series, sort_code=2,
      publication_date='1991', key_date='1991-00-00')
    return item, ReadingOrderItem.objects.create(
      reading_order=reading_order, issue=second, sequence_number=2,
      was_read=False)


def _issue_cells(record, cover):
    """
    The cover and the name of the issue of an item: the cover, or the image
    that says there is none yet, leads to the issue.
    """
    issue = record.issue
    alt = 'No image yet'
    if issue.active_covers():
        alt = 'Cover for %s' % issue.full_name()
    return [_cell(links=[issue.get_absolute_url()], images=[(cover, alt)]),
            _cell(str(issue))]


def _date_cells(record):
    """The publication date and the day on sale, here not known."""
    return [_cell(record.issue.publication_date), _cell('\u2014')]


def _buttons(record):
    """The Edit and Remove buttons that the owner has on an item."""
    ids = {'item_id': record.id,
           'reading_order_id': record.reading_order.id}
    confirm = 'Remove <b>%s</b> from Reading List <b>%s</b> ??' % (
      record.issue.full_name(), record.reading_order.name)
    return _cell(
      'Edit Remove',
      links=[reverse('edit_reading_order_item', kwargs=ids)],
      posts=[(reverse('delete_reading_order_item', kwargs=ids), confirm)])


def _covers(items):
    """The address of the image of each cover cell, as the page has it."""
    return [cells[0]['images'][0][0] for cells in items]


def _expected(records, items, story, read, buttons):
    """The two items as the page is expected to show them."""
    rows = []
    for number, record in enumerate(records):
        row = _issue_cells(record, _covers(items)[number])
        if story:
            row.append(story[number])
        row += _date_cells(record)
        if read:
            row.append(_cell(read[number]))
        row.append(_buttons(record) if buttons else _cell())
        rows.append(row)
    return rows


def _story_cells(record):
    """The link of the story of the first item, none for the second."""
    return [_cell('Some Story, 8p',
                  links=[record.story.get_absolute_url()]),
            _cell('\u2014')]


def _assert_cover_images(items):
    """The first issue shows its cover, the second the missing one."""
    first, second = _covers(items)
    assert 'nocover' not in first
    assert 'nocover' in second


def _other_reader(client, record):
    """Logs in a collector who does not own the reading list."""
    user = User.objects.create_user('other.reader')
    owner = record.reading_order.collector
    Collector.objects.create_collector(
      user, grade_system=owner.grade_system,
      default_language=owner.default_language)
    Indexer.objects.create(user=user, country=owner.user.indexer.country)
    client.force_login(user)


def test_owner_sees_read_status_story_and_buttons(client, item):  # noqa: F811
    """The owner sees what is read, and can edit and remove each item."""
    records = _two_items(item)
    first = records[0]

    items = _items(client, first.reading_order)

    assert items == _expected(
      records, items, _story_cells(first), ('was read', 'was not read'),
      buttons=True)
    _assert_cover_images(items)


@pytest.mark.parametrize('visitor', ('collector', 'anonymous'))
def test_other_reader_sees_no_read_status_and_no_buttons(
      client, item, visitor):  # noqa: F811
    """Only the owner has the Read column and the buttons."""
    records = _two_items(item)
    first = records[0]
    if visitor == 'collector':
        _other_reader(client, first)
    else:
        client.logout()

    items = _items(client, first.reading_order)

    assert items == _expected(
      records, items, _story_cells(first), read=None, buttons=False)
    _assert_cover_images(items)


def test_no_read_column_when_the_list_does_not_track_it(
      client, item):  # noqa: F811
    """A list without the read status has no Read column, for its owner."""
    records = _two_items(item)
    first = records[0]
    first.reading_order.was_read_used = False
    first.reading_order.save()

    items = _items(client, first.reading_order)

    assert items == _expected(
      records, items, _story_cells(first), read=None, buttons=True)


def test_no_story_column_when_no_item_has_a_story(client, item):  # noqa: F811
    """The Story column is there only when some item is a story."""
    records = _two_items(item)
    first = records[0]
    first.story = None
    first.save()

    items = _items(client, first.reading_order)

    assert items == _expected(
      records, items, story=None, read=('was read', 'was not read'),
      buttons=True)
