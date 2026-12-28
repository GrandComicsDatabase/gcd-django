"""
On www.comics.org the pages of collections and reading lists go to
my.comics.org, and the links of www.comics.org lead straight to them.
"""
import importlib
from html.parser import HTMLParser

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import clear_url_caches, reverse
from django.utils import timezone

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import CollectionItem, Collector, \
                                 ConditionGradeScale, ReadingOrder, \
                                 ReadingOrderItem, Subscription
from apps.stddata.models import Country, Language

MY_COMICS = 'https://my.comics.org'

# The pages of my.comics.org that www.comics.org routes too.
PAGES = ('view_collection', 'subscriptions_collection', 'view_item',
         'edit_item', 'view_reading_order', 'view_reading_order_item')


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


def _get_on_my_comics(client, path):
    """Opens `path` with the url patterns of my.comics.org."""
    try:
        with override_settings(MYCOMICS=True):
            _reload_urls()
            return client.get(path)
    finally:
        _reload_urls()


class _Targets(HTMLParser):
    """Collects the addresses of the links, buttons and forms of a page."""

    def __init__(self):
        """Starts with no addresses."""
        super().__init__()
        self.targets = []

    def handle_starttag(self, tag, attrs):
        """Keeps the address that a link, a button or a form leads to."""
        self.targets += [value for name, value in attrs
                         if name in ('href', 'formaction', 'action')]


def _targets(response):
    """The addresses of the links, buttons and forms of the page."""
    assert response.status_code == 200
    parser = _Targets()
    parser.feed(response.content.decode())
    return parser.targets


@pytest.fixture
def lists(db):
    """
    A public collection and a public reading list of the same issue, and
    another collector.
    """
    country = Country.objects.get_or_create(
      id=948, defaults={'code': 'w8', 'name': 'Testland W'})[0]
    language = Language.objects.get_or_create(
      id=948, defaults={'code': 'w8', 'name': 'Testish W'})[0]
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990),
      publication_dates='1990')
    issue = Issue.objects.create(
      number='1', series=series, sort_code=1, publication_date='1990',
      key_date='1990-01-00')
    scale = ConditionGradeScale.objects.create(name='Some Scale')
    for name in ('owner', 'visitor'):
        user = User.objects.create_user(name)
        Indexer.objects.create(user=user, country=country)
        Collector.objects.create_collector(user, grade_system=scale,
                                           default_language=language)
    collector = User.objects.get(username='owner').collector
    collection = collector.default_have_collection
    collection.public = True
    collection.save()
    CollectionItem.objects.create(issue=issue).collections.add(collection)
    reading_order = ReadingOrder.objects.create(
      collector=collector, name='Some List', public=True)
    ReadingOrderItem.objects.create(reading_order=reading_order,
                                    issue=issue, sequence_number=1)
    return {'collection': collection, 'reading_order': reading_order}


def _path(page, lists):
    """The path of `page` for the collection or the reading list."""
    collection = lists['collection']
    reading_order = lists['reading_order']
    kwargs = {
      'view_collection': {'collection_id': collection.id},
      'subscriptions_collection': {'collection_id': collection.id},
      'view_item': {'collection_id': collection.id,
                    'item_id': collection.items.get().id},
      'edit_item': {'collection_id': collection.id,
                    'item_id': collection.items.get().id},
      'view_reading_order': {'reading_order_id': reading_order.id},
      'view_reading_order_item': {'reading_order_id': reading_order.id,
                                  'item_id': reading_order.items.get().id},
    }[page]
    return reverse(page, kwargs=kwargs)


@pytest.mark.parametrize('username', ['owner', 'visitor', None],
                         ids=['owner', 'other collector', 'anonymous'])
@pytest.mark.parametrize('page', PAGES)
def test_page_on_www_goes_to_my_comics(client, lists, page, username):
    """Every visitor gets the same address and query on my.comics.org."""
    if username:
        client.force_login(User.objects.get(username=username))
    path = _path(page, lists) + '?page=2'

    response = client.get(path)

    assert response.status_code == 302
    assert response['Location'] == MY_COMICS + path


@pytest.mark.parametrize('page', PAGES)
def test_link_of_www_opens_the_page_on_my_comics(client, lists, page):
    """The address that www.comics.org links is the page on my.comics.org."""
    path = _path(page, lists)
    client.force_login(User.objects.get(username='owner'))

    response = _get_on_my_comics(client, path)

    assert response.status_code == 200
    assert response.resolver_match.url_name == page


@pytest.mark.parametrize('username', ['owner', 'visitor', None],
                         ids=['owner', 'other collector', 'anonymous'])
def test_old_reading_list_address_opens_on_my_comics(client, lists,
                                                     username):
    """
    The address www.comics.org gave a reading list before goes to its page
    on my.comics.org, which shows a public list to every visitor.
    """
    if username:
        client.force_login(User.objects.get(username=username))
    reading_order_id = lists['reading_order'].id

    response = client.get('/reading_order/%d/?page=2' % reading_order_id)

    assert response.status_code == 302
    path = '/reading_list/%d/?page=2' % reading_order_id
    assert response['Location'] == MY_COMICS + path
    response = _get_on_my_comics(client, path)
    assert response.status_code == 200
    assert response.resolver_match.url_name == 'view_reading_order'


def _item_path(lists):
    """The path of the page of the item in the collection."""
    collection = lists['collection']
    return reverse('view_item',
                   kwargs={'item_id': collection.items.get().id,
                           'collection_id': collection.id})


def _issue_page(lists):
    """The path of the page of the issue in the collection."""
    issue = lists['collection'].items.get().issue
    return reverse('show_issue', kwargs={'issue_id': issue.id})


def test_issue_page_of_www_links_the_item_on_my_comics(client, lists):
    """
    On the issue page of www.comics.org the collection of the item and its
    Change button lead straight to the item page on my.comics.org.
    """
    client.force_login(User.objects.get(username='owner'))
    path = _item_path(lists)

    targets = _targets(client.get(_issue_page(lists)))

    assert MY_COMICS + path in targets
    assert MY_COMICS + path + '#edit-item' in targets
    response = _get_on_my_comics(client, path)
    assert response.status_code == 200
    assert response.resolver_match.url_name == 'view_item'


def test_issue_page_of_my_comics_links_the_item_on_the_site(client, lists):
    """On my.comics.org the same links keep the path on the site."""
    client.force_login(User.objects.get(username='owner'))
    path = _item_path(lists)

    targets = _targets(_get_on_my_comics(client, _issue_page(lists)))

    assert path in targets
    assert path + '#edit-item' in targets


def test_series_page_of_www_links_the_subscriptions_on_my_comics(client,
                                                                 lists):
    """
    On the series page of www.comics.org the collection that subscribes the
    series leads straight to its subscriptions page on my.comics.org.
    """
    collection = lists['collection']
    series = collection.items.get().issue.series
    Series.objects.filter(id=series.id).update(is_current=True)
    Subscription.objects.create(collection=collection, series=series,
                                last_pulled=timezone.now())
    client.force_login(User.objects.get(username='owner'))
    path = reverse('subscriptions_collection',
                   kwargs={'collection_id': collection.id})

    targets = _targets(client.get(
      reverse('show_series', kwargs={'series_id': series.id})))

    assert MY_COMICS + path in targets
    response = _get_on_my_comics(client, path)
    assert response.status_code == 200
    assert response.resolver_match.url_name == 'subscriptions_collection'


def test_series_page_of_www_selects_the_issues_on_my_comics(client, lists):
    """
    On the series page of www.comics.org the form to select issues of the
    series leads straight to the selection on my.comics.org.
    """
    series = lists['collection'].items.get().issue.series
    client.force_login(User.objects.get(username='owner'))
    path = reverse('my_series_issues', kwargs={'series_id': series.id})

    targets = _targets(client.get(
      reverse('show_series', kwargs={'series_id': series.id})))

    assert MY_COMICS + path in targets
    response = _get_on_my_comics(client, path)
    assert response.resolver_match.url_name == 'my_series_issues'
