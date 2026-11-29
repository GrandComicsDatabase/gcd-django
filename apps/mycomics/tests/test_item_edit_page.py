"""The page to edit an item of a My Comics collection."""
import re
from html.parser import HTMLParser
from runpy import run_path

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import override_settings
from django.urls import include, path, reverse
from django.utils.html import escape

from apps.gcd.models import Issue
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem, Collector
from apps.stddata.models import Currency

# apps.mycomics.urls has the views of the page only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]


@pytest.fixture
def item(client, db, settings):
    """An item of the seeded owner, in a collection with no date field."""
    settings.ROOT_URLCONF = __name__
    call_command('seed_development_data', verbosity=0)
    Collection.objects.filter(pk=1).update(acquisition_date_used=False)
    item = CollectionItem.objects.create(issue=Issue.objects.first())
    item.collections.add(1)
    client.force_login(Collection.objects.get(pk=1).collector.user)
    return item


def _url(name, item, collection_id=1):
    """The url of a view of the item, in a collection."""
    return reverse(name, kwargs={'item_id': item.id,
                                 'collection_id': collection_id})


def _edit_page(client, item):
    """The edit page of the item, as rendered for the current user."""
    response = client.get(_url('edit_item', item))
    assert response.status_code == 200
    return response


def _page(client, item):
    """The text of the edit page of the item."""
    return _edit_page(client, item).content.decode()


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


def _targets(page):
    """The ids of the date fields filled by the Today buttons of the page."""
    return re.findall(r'<button type="button" class="btn-blue-editing inline"'
                      r"\s+onclick=\"set_today\('([^']+)'\);\""
                      r'(?:\s+aria-label="[^"]*")?>\s*Today\s*</button>', page)


def test_edit_page_is_a_tailwind_page(client, item):
    """The page is built on the Tailwind base of My Comics."""
    names = {template.name for template in _edit_page(client, item).templates}
    assert 'mycomics/tw_collection_item_edit.html' in names
    assert 'mycomics/tw_base_view.html' in names
    assert 'gcd/tw_base.html' in names
    assert 'mycomics/base.html' not in names


@pytest.mark.parametrize('field', [
    'keywords', 'own', 'for_sale', 'price_paid', 'price_paid_currency',
    'rating', 'acquisition_date-date', 'sell_date-date'])
def test_label_and_field_are_side_by_side(client, item, field):
    """Each field is in a row of the form table, its label on its left."""
    Collection.objects.filter(pk=1).update(
      acquisition_date_used=True, sell_date_used=True, own_used=True,
      rating_used=True)
    page = _page(client, item)
    table = page[page.index('<table class="editing">'):page.index('</table>')]
    assert re.search(r'<th><label for="id_%s">[^<]*</label></th>\s*<td>'
                     % field, table)


@pytest.mark.parametrize('dates, targets', [
    ({}, []),
    ({'acquisition_date_used': True}, ['id_acquisition_date-date']),
    ({'sell_date_used': True}, ['id_sell_date-date']),
    ({'acquisition_date_used': True, 'sell_date_used': True},
     ['id_acquisition_date-date', 'id_sell_date-date']),
])
def test_each_date_field_in_use_has_a_button(client, item, dates, targets):
    """The page has a plain button per date field in use."""
    Collection.objects.filter(pk=1).update(**dates)
    page = _page(client, item)
    assert 'function set_today(' in page
    assert _targets(page) == targets
    assert all('id="%s"' % target in page for target in targets)


def test_each_button_names_its_date_field(client, item):
    """A screen reader tells the two Today buttons apart by their names."""
    Collection.objects.filter(pk=1).update(acquisition_date_used=True,
                                           sell_date_used=True)
    names = re.findall(r"onclick=\"set_today\('[^']+'\);\"\s+"
                       r'aria-label="([^"]+)">\s*Today\s*</button>',
                       _page(client, item))
    assert names == ['Today (acquisition date)', 'Today (sell date)']


def test_button_for_a_date_of_another_collection(client, item):
    """The date fields follow all the collections of the item."""
    item.collections.add(101)
    Collection.objects.filter(pk=101).update(sell_date_used=True)
    assert _targets(_page(client, item)) == ['id_sell_date-date']


def test_default_currency_is_offered(client, item):
    """An item without a currency gets the owner's default currency."""
    currency = Currency.objects.get_or_create(
      code='XTS', defaults={'name': 'Test Currency'})[0]
    Collector.objects.filter(pk=item.collections.get().collector.pk).update(
      default_currency=currency)
    page = _page(client, item)
    select = page[page.index('name="price_paid_currency"'):]
    select = select[:select.index('</select>')]
    assert '<option value="%d" selected>' % currency.id in select


def test_page_names_the_issue_and_the_collection(client, item):
    """The page names the issue and links back to the item."""
    page = _page(client, item)
    name = escape(Collection.objects.get(pk=1).name)
    assert '<h1>%s</h1>' % escape(item.issue.full_name()) in page
    assert re.search(r'Editing item in collection\s*<a href="%s">\s*%s</a>'
                     % (_url('view_item', item), re.escape(name)), page)


def test_item_page_links_to_the_edit_page(client, item):
    """The Edit button of the item page opens the edit page."""
    response = client.get(_url('view_item', item))
    page = response.content.decode()
    names = {template.name for template in response.templates}
    assert 'mycomics/collection_item.html' in names
    assert re.search(r'<a class="btn-blue-editing"\s+href="%s">Edit</a>'
                     % _url('edit_item', item), page)
    assert 'id="edit-item"' not in page and 'set_today(' not in page


def test_visitor_of_a_public_collection_has_no_edit_link(client, item):
    """The Edit button of the item page is for the owner of the collection."""
    Collection.objects.filter(pk=1).update(public=True)
    client.logout()
    response = client.get(_url('view_item', item))
    page = response.content.decode()
    assert response.status_code == 200
    # Built by hand: the old site has no such address to reverse.
    assert _url('view_item', item).replace('/view/', '/edit/') not in page
    assert 'href="#edit-item"' not in page


def test_edit_page_is_for_the_owner(client, item):
    """A visitor goes to the login, another user is refused."""
    Collection.objects.filter(pk=1).update(public=True)
    client.logout()
    response = client.get(_url('edit_item', item))
    assert response.status_code == 302 and '/login/' in response.url
    client.force_login(User.objects.get(pk=2))
    assert client.get(_url('edit_item', item)).status_code == 403


def test_edit_page_of_an_item_not_in_the_collection(client, item):
    """The page answers only for a collection that holds the item."""
    page = client.get(_url('edit_item', item, 101)).content.decode()
    assert 'belong to given collection.' in page
    assert 'name="submit"' not in page


def test_change_on_the_issue_page_opens_the_edit_page(client, item,
                                                      settings):
    """On www the Change button of an item leads to its edit page."""
    settings.ROOT_URLCONF = 'urls'
    page = client.get(reverse('show_issue', kwargs={
      'issue_id': item.issue.id})).content.decode()
    edit = reverse('edit_item', kwargs={'item_id': item.id,
                                        'collection_id': 1})
    assert re.search(r'<form class="inline-block"\s+'
                     r"action='https://my\.comics\.org%s'>\s*"
                     r'<button class="m-0 mb-0.5 btn btn-blue-editing">'
                     r'Change</button>' % edit, page)
    assert '#edit-item' not in page


def test_edit_address_on_www_leads_to_my_comics(client, item, settings):
    """On www the address of the edit page leads to it on my.comics.org."""
    settings.ROOT_URLCONF = 'urls'
    edit = reverse('edit_item', kwargs={'item_id': item.id,
                                        'collection_id': 1})
    response = client.get(edit)
    assert response.status_code == 302
    assert response.url == 'https://my.comics.org' + edit


def test_form_posts_to_the_edit_page(client, item):
    """The form posts to the address of the edit page itself."""
    assert '<form action="%s" method="POST">' % _url('edit_item', item) \
        in _page(client, item)


def test_enter_in_a_field_saves(client, item):
    """Enter in a field sends the first submit button of the form: Submit
    comes before Cancel, which saves nothing."""
    parser = _Forms()
    parser.feed(_page(client, item))
    assert [names for names in parser.forms if 'cancel' in names] == [
      ['submit', 'cancel']]


def test_save_address_takes_only_a_post(client, item):
    """The save address of the old dialog has no page; a POST saves."""
    assert client.get(_url('save_item', item)).status_code == 404
    response = client.post(_url('save_item', item), {'notes': 'Some notes'})
    item.refresh_from_db()
    assert response.status_code == 302
    assert response.url == _url('view_item', item)
    assert item.notes == 'Some notes'


def test_date_as_year_month_day_is_saved(client, item):
    """A date written as YYYY-MM-DD is saved, then the item page shows."""
    Collection.objects.filter(pk=1).update(acquisition_date_used=True)
    page = _page(client, item)
    name = re.search(r'name="([^"]+)"[^>]*id="%s"' % _targets(page)[0], page)
    response = client.post(_url('edit_item', item),
                           {name.group(1): '2026-11-09'})
    item.refresh_from_db()
    assert response.status_code == 302
    assert response.url == _url('view_item', item)
    assert str(item.acquisition_date) == '2026-11-09'


def test_cancel_saves_nothing(client, item):
    """Cancel goes back to the item page and leaves the item as it was."""
    response = client.post(_url('edit_item', item),
                           {'notes': 'Some notes', 'cancel': 'Cancel'})
    item.refresh_from_db()
    assert response.status_code == 302
    assert response.url == _url('view_item', item)
    assert item.notes == ''


@pytest.mark.parametrize('data, message', [
    ({'acquisition_date-date': '26-11-09'},
     'Date was entered in wrong format.'),
    ({'price_paid': 'many'}, 'Some data was entered incorrectly.'),
])
def test_wrong_data_shows_the_edit_page_again(client, item, data, message):
    """Wrong data shows the edit page again, with the error, unsaved."""
    Collection.objects.filter(pk=1).update(acquisition_date_used=True)
    response = client.post(_url('edit_item', item),
                           dict(data, notes='Some notes'))
    page = response.content.decode()
    names = {template.name for template in response.templates}
    item.refresh_from_db()
    assert response.status_code == 200
    assert 'mycomics/tw_collection_item_edit.html' in names
    assert '<li>%s</li>' % message in page
    assert 'class="errorlist"' in page
    assert item.notes == '' and item.acquisition_date is None
