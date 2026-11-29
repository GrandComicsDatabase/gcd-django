"""The My Comics collection page and its forms, on the Tailwind templates."""
import importlib
from html.parser import HTMLParser

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.stddata.models import Country, Language

OLD_FRAME = 'mycomics/base.html'
TAILWIND_FRAME = 'gcd/tw_base.html'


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


def _collector(name, country, language):
    """A user with an indexer account and the two default collections."""
    user = User.objects.create_user(name.lower().replace(' ', '.'),
                                    first_name=name.split()[0],
                                    last_name=name.split()[1])
    Indexer.objects.create(user=user, country=country, items_per_page=1)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='A Scale'),
      default_language=language)
    return user


@pytest.fixture
def site(db, mycomics_site):
    """
    A collection of two issues of two series, one page per item, and the
    owner of the collection and another collector.
    """
    country = Country.objects.get_or_create(
      id=932, defaults={'code': 'n2', 'name': 'Testland O'})[0]
    language = Language.objects.get_or_create(
      id=932, defaults={'code': 'n2', 'name': 'Testish O'})[0]
    publisher = Publisher.objects.create(
      name='Test Publisher', country=country, year_began=1990)
    owner = _collector('Some Owner', country, language)
    reader = _collector('Some Reader', country, language)
    collection = owner.collector.default_have_collection
    items = []
    for name in ('Alpha <i>Series</i> & Co', 'Beta Series'):
        series = Series.objects.create(
          name=name, sort_name=name, year_began=1990, country=country,
          language=language, publisher=publisher,
          is_comics_publication=True, publication_dates='1990')
        item = CollectionItem.objects.create(issue=Issue.objects.create(
          number='1', series=series, sort_code=1, publication_date='1990',
          key_date='1990-01-00'))
        item.collections.add(collection)
        items.append(item)
    return {'owner': owner, 'reader': reader, 'collection': collection,
            'items': items}


def _get(client, user, name, query='', **kwargs):
    """The response to a GET of the named page, logged in as the user."""
    if user:
        client.force_login(user)
    response = client.get(reverse(name, kwargs=kwargs) + query)
    assert response.status_code == 200
    return response


def _page(response):
    """The text of the page, with its white space collapsed."""
    return ' '.join(response.content.decode().split())


def _templates(response):
    """The names of the templates that built the response."""
    return {template.name for template in response.templates}


class _Buttons(HTMLParser):
    """Collects the attributes of the buttons that post with htmx."""
    def __init__(self):
        """Starts with no buttons."""
        super().__init__()
        self.buttons = []

    def handle_starttag(self, tag, attrs):
        """Keeps the attributes of an element that posts with htmx."""
        attrs = dict(attrs)
        if 'hx-post' in attrs:
            self.buttons.append(attrs)


def _htmx_buttons(response):
    """The attributes of the elements of the page that post with htmx."""
    parser = _Buttons()
    parser.feed(response.content.decode())
    return parser.buttons


class _Forms(HTMLParser):
    """Collects the names of the submit buttons of each form, in order."""
    def __init__(self):
        """Starts with no forms."""
        super().__init__()
        self.forms = []
        self.in_form = False

    def handle_starttag(self, tag, attrs):
        """Opens a form, or keeps the name of a submit button in it."""
        attrs = dict(attrs)
        if tag == 'form':
            self.forms.append([])
            self.in_form = True
        elif self.in_form and tag in ('input', 'button'):
            # A button without a type submits; an input without one is text.
            default = 'submit' if tag == 'button' else 'text'
            if attrs.get('type', default) == 'submit':
                self.forms[-1].append(attrs.get('name'))

    def handle_endtag(self, tag):
        """Closes the form."""
        if tag == 'form':
            self.in_form = False


def _view(client, site, user, query=''):
    """The response to the collection page, as the user gets it."""
    return _get(client, user, 'view_collection', query,
                collection_id=site['collection'].id)


def test_collection_page_is_on_tailwind(client, site):
    """The page is built on the My Comics frame of the Tailwind base."""
    names = _templates(_view(client, site, site['owner']))
    assert 'mycomics/tw_base_view.html' in names
    assert TAILWIND_FRAME in names
    assert OLD_FRAME not in names


def test_owner_gets_the_buttons_of_the_collection(client, site):
    """The owner gets the links to series, export, subscriptions, edit,
    the searches inside the collection and the list of collections."""
    collection = site['collection']
    page = _page(_view(client, site, site['owner']))
    for name in ('view_collection_series', 'export_collection',
                 'subscriptions_collection', 'edit_collection'):
        url = reverse(name, kwargs={'collection_id': collection.id})
        assert 'href="%s"' % url in page
    assert 'in_collection=%d' % collection.id in page
    assert '&amp;cover_needed=on&amp;in_collection=%d' % collection.id \
        in page
    assert '&amp;is_indexed=False&amp;in_collection=%d' % collection.id \
        in page
    want = site['owner'].collector.default_want_collection
    assert 'href="%s"' % reverse(
      'view_collection', kwargs={'collection_id': want.id}) in page
    assert 'Default want collection' in page
    assert ' / Some Owner' not in page


def test_owner_can_remove_each_shown_item(client, site):
    """Each shown item has a button that removes it after a question."""
    collection = site['collection']
    buttons = _htmx_buttons(_view(client, site, site['owner']))
    item = site['items'][0]
    assert [button['hx-post'] for button in buttons] == [reverse(
      'delete_item', kwargs={'item_id': item.id,
                             'collection_id': collection.id})]
    # The question is shown as HTML: the name of the issue stays text.
    assert buttons[0]['hx-confirm'] == (
      'Do you want to remove the issue <b>Alpha &lt;i&gt;Series&lt;/i&gt; '
      '&amp; Co (Test Publisher, 1990 series) #1</b> from the collection '
      '<b>Default have collection</b>?')


def test_reader_of_a_public_collection_gets_no_owner_buttons(client, site):
    """Another collector reads a public collection without its controls,
    and the title names its owner."""
    collection = site['collection']
    collection.public = True
    collection.save()
    response = _view(client, site, site['reader'])
    page = _page(response)
    assert _htmx_buttons(response) == []
    url = reverse('edit_collection', kwargs={'collection_id': collection.id})
    assert 'href="%s"' % url not in page
    url = reverse('edit_collection_items',
                  kwargs={'collection_id': collection.id})
    assert url not in page
    assert 'cover_needed=on' not in page
    assert 'Default want collection' not in page
    assert 'Collection Details: Default have collection / Some Owner' \
        in page


def test_cover_and_name_lead_to_the_item_page(client, site):
    """The cover and the name of each shown issue link to the item page."""
    collection = site['collection']
    page = _page(_view(client, site, site['owner']))
    item = site['items'][0]
    url = reverse('view_item', kwargs={'item_id': item.id,
                                       'collection_id': collection.id})
    assert page.count('<a href="%s">' % url) == 2
    assert '<a href="%s">Alpha &lt;i&gt;Series&lt;/i&gt; &amp; Co' % url \
        in page


def test_cover_with_a_limited_display_is_shown_small(client, site):
    """A cover that may only be shown small is shown small, not replaced
    by the image of a missing cover."""
    cover = Cover.objects.create(issue=site['items'][0].issue,
                                 limit_display=True)
    with override_settings(FAKE_IMAGES=False):
        page = _page(_view(client, site, site['owner']))
    assert '/w100/%d.jpg' % cover.id in page


def test_page_past_the_end_shows_the_last_page(client, site):
    """A page number past the end shows the covers of the last page."""
    collection = site['collection']
    page = _page(_view(client, site, site['owner'], '?page=99'))
    first, last = [reverse('view_item',
                           kwargs={'item_id': item.id,
                                   'collection_id': collection.id})
                   for item in site['items']]
    assert 'href="%s"' % last in page
    assert 'href="%s"' % first not in page


def test_filter_and_page_links_keep_the_filter(client, site):
    """A filter shows only its items; the page links, the letter links and
    Edit Shown Items keep it."""
    collection = site['collection']
    series = site['items'][1].issue.series
    response = _view(client, site, site['owner'],
                     '?series=%d' % series.id)
    assert [row.record for row in response.context['table'].paginated_rows
            ] == [site['items'][1]]
    response = _view(client, site, site['owner'])
    assert [row.record for row in response.context['table'].paginated_rows
            ] == [site['items'][0]]
    page = _page(_view(client, site, site['owner'],
                       '?publisher=%d' % series.publisher.id))
    query = 'publisher=%d' % series.publisher.id
    assert 'href="?%s&amp;page=2"' % query in page
    assert 'href="?page=a_2&amp;%s"' % query in page
    url = reverse('edit_collection_items',
                  kwargs={'collection_id': collection.id})
    assert 'href="%s?&amp;%s"' % (url, query) in page


def test_deleted_issues_are_listed(client, site):
    """An issue deleted from the GCD is named above the covers."""
    issue = site['items'][1].issue
    issue.deleted = True
    issue.save()
    page = _page(_view(client, site, site['owner']))
    assert 'These issues of the collection were deleted from the GCD:' \
        in page


def test_remove_by_htmx_loads_the_collection_page(client, site):
    """Removing from the page answers htmx with the page to load; the
    form of the item page still gets a plain redirect."""
    collection = site['collection']
    client.force_login(site['owner'])
    first, second = site['items']
    response = client.post(
      reverse('delete_item', kwargs={'item_id': first.id,
                                     'collection_id': collection.id}),
      HTTP_HX_REQUEST='true')
    assert response.status_code == 200
    assert response['HX-Redirect'] == reverse(
      'view_collection', kwargs={'collection_id': collection.id}) + \
        '?page=1'
    assert not CollectionItem.objects.filter(id=first.id).exists()
    response = client.post(
      reverse('delete_item', kwargs={'item_id': second.id,
                                     'collection_id': collection.id}))
    assert response.status_code == 302
    assert 'HX-Redirect' not in response


@pytest.mark.parametrize('name', ['add_collection', 'edit_collection',
                                  'edit_collection_items'])
def test_forms_are_on_tailwind(client, site, name):
    """The forms of the collection are the Tailwind form of My Comics,
    without the reordering script of the reading lists."""
    kwargs = {}
    if name != 'add_collection':
        kwargs['collection_id'] = site['collection'].id
    response = _get(client, site['owner'], name, **kwargs)
    names = _templates(response)
    assert 'mycomics/tw_generic_edit_form.html' in names
    assert OLD_FRAME not in names
    page = _page(response)
    assert 'name="cancel"' in page
    assert 'Sortable' not in page


@pytest.mark.parametrize('name', ['add_collection', 'edit_collection',
                                  'edit_collection_items',
                                  'add_reading_order'])
def test_enter_in_a_form_saves_it(client, site, name):
    """Enter in a field sends the first submit button of its form: Submit
    comes before Cancel, which saves nothing."""
    kwargs = {}
    if name in ('edit_collection', 'edit_collection_items'):
        kwargs['collection_id'] = site['collection'].id
    parser = _Forms()
    parser.feed(_get(client, site['owner'], name, **kwargs).content.decode())
    assert [names for names in parser.forms if 'cancel' in names] == [
      ['submit', 'cancel']]


def test_cancel_leaves_the_collection_as_it_was(client, site):
    """Cancel on the collection form saves nothing."""
    collection = site['collection']
    client.force_login(site['owner'])
    response = client.post(
      reverse('edit_collection', kwargs={'collection_id': collection.id}),
      {'name': 'Another Name', 'cancel': 'Cancel'})
    assert response.status_code == 302
    assert response['Location'] == reverse('collections_list')
    collection.refresh_from_db()
    assert collection.name == 'Default have collection'


def test_cancel_leaves_the_shown_items_as_they_were(client, site):
    """Cancel on the form of the shown items saves nothing."""
    collection = site['collection']
    client.force_login(site['owner'])
    response = client.post(
      reverse('edit_collection_items',
              kwargs={'collection_id': collection.id}) + '?series=0',
      {'notes': 'Some Note', 'cancel': 'Cancel'})
    assert response.status_code == 302
    assert response['Location'] == reverse(
      'view_collection', kwargs={'collection_id': collection.id}) + \
        '?page=1&series=0'
    assert not CollectionItem.objects.filter(notes='Some Note').exists()


def test_form_of_the_shown_items_shows_its_error(client, site):
    """A wrong value gives the form again, with the message."""
    collection = site['collection']
    client.force_login(site['owner'])
    response = client.post(
      reverse('edit_collection_items',
              kwargs={'collection_id': collection.id}),
      {'price_paid': 'not a price'})
    assert response.status_code == 200
    assert 'Some data was entered incorrectly.' in _page(response)
