"""The name of the collection in the help text of Edit Shown Items."""
import importlib

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.stddata.models import Country, Language

MARKUP_NAME = 'Some <b>Bold</b> & <i>Co</i>'


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def owned(db):
    """
    A collection of one issue, its owner logged in, on the urls of
    my.comics.org, where the form of the shown items is.
    """
    country = Country.objects.get_or_create(
      id=951, defaults={'code': 'v1', 'name': 'Testland V'})[0]
    language = Language.objects.get_or_create(
      id=951, defaults={'code': 'v1', 'name': 'Testish V'})[0]
    user = User.objects.create_user('some.owner')
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='A Scale'),
      default_language=language)
    collection = user.collector.default_have_collection
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990),
      publication_dates='1990')
    CollectionItem.objects.create(issue=Issue.objects.create(
      number='1', series=series, sort_code=1, publication_date='1990',
      key_date='1990-01-00')).collections.add(collection)
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield collection, user
    _reload_urls()


def _help_text(client, collection, user, htmx):
    """The help text above the form, on the page or in the modal."""
    client.force_login(user)
    headers = {'HX-Request': 'true'} if htmx else {}
    response = client.get(reverse('edit_collection_items',
                                  kwargs={'collection_id': collection.id}),
                          headers=headers)
    assert response.status_code == 200
    page = response.content.decode()
    start = page.index('<h3>This is new functionality')
    return page[start:page.index('<form', start)]


@pytest.mark.parametrize('htmx', [False, True], ids=['page', 'modal'])
def test_markup_in_the_name_is_shown_as_text(client, owned, htmx):
    """The name is escaped, the markup of the help text itself is kept."""
    collection, user = owned
    collection.name = MARKUP_NAME
    collection.save()

    text = _help_text(client, collection, user, htmx)

    assert 'from the collection Some &lt;b&gt;Bold&lt;/b&gt; &amp; ' \
           '&lt;i&gt;Co&lt;/i&gt;. ' in text
    assert '<b>Bold</b>' not in text
    assert '<i>Co</i>' not in text
    assert 'being <b>TESTED</b>.</h3>' in text


@pytest.mark.parametrize('htmx', [False, True], ids=['page', 'modal'])
def test_plain_name_is_shown_as_before(client, owned, htmx):
    """A name without markup shows as it is, after the number of items."""
    collection, user = owned

    text = _help_text(client, collection, user, htmx)

    assert 'You can edit the selected 1 items from the collection ' \
           'Default have collection. ' in text
