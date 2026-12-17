"""Cancel on the edit page of a reading list item leaves the item as it is."""
import importlib

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import override_settings
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collector, ConditionGradeScale, \
                                 ReadingOrder, ReadingOrderItem
from apps.stddata.models import Country, Language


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


@pytest.fixture
def item(db, client, mycomics_site):
    """Item number 1 of a reading list of the logged-in owner."""
    country = Country.objects.get_or_create(
      id=932, defaults={'code': 'n2', 'name': 'Testland R'})[0]
    language = Language.objects.get_or_create(
      id=932, defaults={'code': 'n2', 'name': 'Testish R'})[0]
    publisher = Publisher.objects.create(
      name='Some Publisher', country=country, year_began=1990)
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, publisher=publisher,
      is_comics_publication=True, publication_dates='1990')
    user = User.objects.create_user('some.reader')
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='Some Scale'),
      default_language=language)
    reading_order = ReadingOrder.objects.create(
      collector=user.collector, name='Some Reading List')
    issue = Issue.objects.create(
      number='1', series=series, sort_code=1, publication_date='1990',
      key_date='1990-01-00')
    client.force_login(user)
    return ReadingOrderItem.objects.create(
      reading_order=reading_order, issue=issue, sequence_number=1)


def _post_edit_form(client, item, **data):
    """Sends the edit form of the item with a story left empty."""
    url = reverse('edit_reading_order_item',
                  kwargs={'item_id': item.id,
                          'reading_order_id': item.reading_order.id})
    return client.post(url, {'story': '', **data})


def _reading_list_url(item):
    """The page of the reading list that holds the item."""
    return reverse('view_reading_order',
                   kwargs={'reading_order_id': item.reading_order.id})


@pytest.mark.parametrize('number', ['5', ''])
def test_cancel_leaves_the_item_unchanged(client, item, number):
    """Cancel saves nothing, even a value that is not valid."""
    response = _post_edit_form(client, item, sequence_number=number,
                               cancel='Cancel')

    assert response.status_code == 302
    assert response.url == _reading_list_url(item)
    item.refresh_from_db()
    assert item.sequence_number == 1
    assert list(get_messages(response.wsgi_request)) == []


def test_submit_saves_the_item(client, item):
    """Submit still saves the item and goes back to the reading list."""
    response = _post_edit_form(client, item, sequence_number='5',
                               submit='Submit')

    assert response.status_code == 302
    assert response.url == _reading_list_url(item)
    item.refresh_from_db()
    assert item.sequence_number == 5
