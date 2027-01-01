"""
A date of a My Comics item stays saved while no collection of the item
shows its field, as the other fields of the item do.
"""
from html.parser import HTMLParser
from runpy import run_path

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.urls import include, path, reverse

from apps.gcd.models import Issue
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem

# apps.mycomics.urls has the views of the page only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]

# The setting of the collection that shows each date field of the item.
SETTINGS = {'acquisition_date': 'acquisition_date_used',
            'sell_date': 'sell_date_used'}
DATES = {'acquisition_date': '2026-11-09', 'sell_date': '2026-12-01'}


class _FormData(HTMLParser):
    """
    Collects the data that the browser sends with the form of the edit
    page: the value of each named field, without the buttons.
    """

    def __init__(self):
        """Starts with no fields."""
        super().__init__()
        self.data = {}
        self.textarea = None
        self.select = None

    def handle_starttag(self, tag, attrs):
        """Keeps the value of a field, or opens a text area or a list."""
        attrs = dict(attrs)
        name = attrs.get('name')
        if tag == 'input' and name and attrs.get('type') not in (
          'submit', 'button', 'checkbox', 'radio'):
            self.data[name] = attrs.get('value') or ''
        elif tag == 'input' and name and 'checked' in attrs:
            self.data[name] = attrs.get('value', 'on')
        elif tag == 'textarea' and name:
            self.textarea = name
            self.data[name] = ''
        elif tag == 'select' and name:
            self.select = name
            self.data.setdefault(name, '')
        elif tag == 'option' and self.select and 'selected' in attrs:
            self.data[self.select] = attrs.get('value') or ''

    def handle_endtag(self, tag):
        """Closes a text area or a list."""
        if tag == 'textarea':
            self.textarea = None
        elif tag == 'select':
            self.select = None

    def handle_data(self, data):
        """Keeps the text of an open text area."""
        if self.textarea:
            self.data[self.textarea] += data


@pytest.fixture
def item(client, db, settings):
    """
    An item of the seeded owner in a collection that shows both date
    fields, with both dates saved through the edit page.
    """
    settings.ROOT_URLCONF = __name__
    call_command('seed_development_data', verbosity=0)
    Collection.objects.filter(pk=1).update(acquisition_date_used=True,
                                           sell_date_used=True)
    item = CollectionItem.objects.create(issue=Issue.objects.first())
    item.collections.add(1)
    client.force_login(Collection.objects.get(pk=1).collector.user)
    data = _rendered_form(client, item)
    for field, date in DATES.items():
        data['%s-date' % field] = date
    _submit(client, item, data)
    item.refresh_from_db()
    assert {field: str(getattr(item, field)) for field in DATES} == DATES
    return item


def _url(name, item):
    """The url of a view of the item in its collection."""
    return reverse(name, kwargs={'item_id': item.id, 'collection_id': 1})


def _rendered_form(client, item):
    """The data of the edit form of the item, as the page renders it."""
    response = client.get(_url('edit_item', item))
    assert response.status_code == 200
    parser = _FormData()
    parser.feed(response.content.decode())
    return parser.data


def _submit(client, item, data):
    """Sends the edit form with Submit; the item page follows."""
    response = client.post(_url('edit_item', item),
                           dict(data, submit='Submit'))
    assert response.status_code == 302
    assert response.url == _url('view_item', item)


@pytest.mark.parametrize('hidden', ['acquisition_date', 'sell_date'])
def test_date_of_a_hidden_field_is_kept(client, item, hidden):
    """
    The owner turns off one date field of the collection, then saves the
    item for its notes: the date of the hidden field stays as it was, and
    the date of the shown field too.
    """
    Collection.objects.filter(pk=1).update(**{SETTINGS[hidden]: False})
    data = _rendered_form(client, item)
    assert '%s-date' % hidden not in data
    data['notes'] = 'Some notes'
    _submit(client, item, data)
    item.refresh_from_db()
    assert item.notes == 'Some notes'
    assert {field: str(getattr(item, field)) for field in DATES} == DATES


def test_dates_come_back_with_their_fields(client, item):
    """
    A save with both date fields off keeps both dates; when the fields
    are on again, the edit page shows the dates saved before.
    """
    Collection.objects.filter(pk=1).update(acquisition_date_used=False,
                                           sell_date_used=False)
    data = _rendered_form(client, item)
    data['notes'] = 'Some notes'
    _submit(client, item, data)
    Collection.objects.filter(pk=1).update(acquisition_date_used=True,
                                           sell_date_used=True)
    data = _rendered_form(client, item)
    assert {field: data['%s-date' % field] for field in DATES} == DATES


def test_shown_date_can_still_be_emptied(client, item):
    """An empty date field of a shown field still empties the date."""
    data = _rendered_form(client, item)
    data['sell_date-date'] = ''
    _submit(client, item, data)
    item.refresh_from_db()
    assert str(item.acquisition_date) == DATES['acquisition_date']
    assert not str(item.sell_date or '')


def test_shown_acquisition_date_can_still_be_emptied(client, item):
    """An empty acquisition date field of a shown field empties the date."""
    data = _rendered_form(client, item)
    data['acquisition_date-date'] = ''
    _submit(client, item, data)
    item.refresh_from_db()
    assert not str(item.acquisition_date or '')
    assert str(item.sell_date) == DATES['sell_date']


@pytest.mark.parametrize('hidden', ['acquisition_date', 'sell_date'])
def test_shown_date_changes_while_other_is_hidden(client, item, hidden):
    """
    With one date field of the collection off, the owner changes the date
    of the shown field: the new date is saved and the hidden date stays.
    """
    Collection.objects.filter(pk=1).update(**{SETTINGS[hidden]: False})
    shown, = set(DATES) - {hidden}
    data = _rendered_form(client, item)
    assert '%s-date' % hidden not in data
    data['%s-date' % shown] = '2026-12-15'
    _submit(client, item, data)
    item.refresh_from_db()
    assert str(getattr(item, shown)) == '2026-12-15'
    assert str(getattr(item, hidden)) == DATES[hidden]
