# -*- coding: utf-8 -*-
"""
Country and language filters kept in a cookie for the next "Everything"
searches started from the search bar.
"""
from html.parser import HTMLParser
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from django import forms
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.test import RequestFactory

COOKIE = 'search_defaults'
BAR_SEARCH = {'search_type': 'haystack', 'query': 'x'}


class FormsOfPage(HTMLParser):
    """
    The forms of a page: the classes of each and, in their order, its
    boxes of filters and its buttons, with the classes and the lines of
    the label of each button.
    """

    def __init__(self):
        super().__init__()
        self.forms = []
        self._form = None
        self._button = None

    def handle_starttag(self, tag, attrs):
        """Note a form, and a box or a button inside a form."""
        classes = (dict(attrs).get('class') or '').split()
        if tag == 'form':
            self._form = {'classes': classes, 'items': []}
            self.forms.append(self._form)
        elif self._form is None:
            return
        elif tag == 'details':
            self._form['items'].append({'tag': tag})
        elif tag == 'button':
            self._button = {'tag': tag, 'classes': classes, 'lines': ['']}
            self._form['items'].append(self._button)
        elif tag == 'br' and self._button:
            self._button['lines'].append('')

    def handle_data(self, data):
        """Add the text inside a button to the last line of its label."""
        if self._button:
            line = self._button['lines'][-1] + ' ' + ' '.join(data.split())
            self._button['lines'][-1] = line.strip()

    def handle_endtag(self, tag):
        """Text after a button, and boxes after a form, are not theirs."""
        if tag == 'button':
            self._button = None
        elif tag == 'form':
            self._form = None


class Facets(forms.Form):
    """The boxes of countries and languages of the filter panel."""
    country = forms.MultipleChoiceField(
      choices=[('Testland A', 'Testland A (1)')], required=False)
    language = forms.MultipleChoiceField(choices=[('q4', 'q4 (1)')],
                                         required=False)


def filter_form(keeps_filters, kept_filters=()):
    """
    The filter form on the left of a results page, rendered as for a
    search with one result, as a dict of its classes and its items.
    """
    request = RequestFactory().get('/searchNew/', {'q': 'x'})
    request.user = AnonymousUser()
    context = {'query': 'q=x', 'paginator': SimpleNamespace(count=1),
               'page': SimpleNamespace(object_list=[]), 'facets': {},
               'filter_form': Facets({}), 'selected': [], 'sort': '',
               'facet_page': '', 'keeps_filters': keeps_filters,
               'kept_filters': list(kept_filters)}
    page = FormsOfPage()
    page.feed(render_to_string('search/tw_search.html', context,
                               request=request))
    return next(form for form in page.forms if form['items'] and
                form['items'][0].get('lines') == ['Filter Results'])


def buttons(form):
    """The buttons of a form, in their order."""
    return [item for item in form['items'] if item['tag'] == 'button']


def bar_search(client, cookie=None, **fields):
    """Search from the bar with an optional kept-filters cookie and return
    the address it sends the browser to."""
    if cookie is not None:
        client.cookies[COOKIE] = cookie
    response = client.get('/search/', dict(BAR_SEARCH, **fields))
    assert response.status_code == 302
    return response['Location']


@pytest.mark.django_db
def test_a_kept_country_goes_with_the_next_search(client):
    """A country in the cookie is added to the next bar search."""
    location = bar_search(client, urlencode({'country': 'Testland A'}))
    assert location == '/searchNew/?q=x&country=Testland+A'


@pytest.mark.django_db
def test_without_the_cookie_the_address_is_unchanged(client):
    """Without the cookie the bar search goes where it went before."""
    assert bar_search(client) == '/searchNew/?q=x'


@pytest.mark.django_db
def test_other_keys_in_the_cookie_are_ignored(client):
    """Only country and language are read from the cookie."""
    cookie = urlencode([('q', 'y'), ('publisher', 'Test Publisher'),
                        ('selected_facets', 'facet_model_name_exact:issue'),
                        ('country', 'Testland A'), ('language', '')])
    location = bar_search(client, cookie)
    assert location == '/searchNew/?q=x&country=Testland+A'


@pytest.mark.django_db
def test_two_countries_and_a_language_are_all_kept(client):
    """Every kept country and language goes with the search."""
    cookie = urlencode([('country', 'Testland A'), ('country', 'Testland B'),
                        ('language', 'q4')])
    location = bar_search(client, cookie)
    assert location == ('/searchNew/?q=x&country=Testland+A'
                        '&country=Testland+B&language=q4')


@pytest.mark.django_db
def test_the_sort_stays(client):
    """The sort of the bar search is kept with the filters."""
    location = bar_search(client, urlencode({'language': 'q4'}),
                          sort='chrono')
    assert location == '/searchNew/?q=x&sort=year&language=q4'


def test_keep_writes_a_cookie_for_a_year():
    """Keep stores the filters in a cookie that lasts a year."""
    from apps.gcd.views.search_haystack import (default_filters,
                                                set_default_filters)
    kept = [('country', 'Testland A'), ('language', 'q4')]
    response = HttpResponse()
    set_default_filters(response, kept)
    cookie = response.cookies[COOKIE]
    assert default_filters(cookie.value) == kept
    assert cookie['max-age'] == 365 * 24 * 60 * 60
    assert cookie['httponly'] is True
    assert cookie['samesite'] == 'Lax'


def test_forget_deletes_the_cookie():
    """Forget deletes the cookie of the kept filters."""
    from apps.gcd.views.search_haystack import set_default_filters
    response = HttpResponse()
    set_default_filters(response, [])
    cookie = response.cookies[COOKIE]
    assert cookie.value == ''
    assert cookie['max-age'] == 0


@pytest.mark.django_db
def test_remember_and_forget_come_after_the_filters():
    """Remember and Forget, with labels naming countries and languages,
    follow the boxes of the filters; Filter Results stays above them."""
    form = filter_form(True, [('country', 'Testland A')])
    assert [item['tag'] for item in form['items']] == \
           ['button', 'details', 'details', 'button', 'button']
    assert [button['lines'] for button in buttons(form)] == [
      ['Filter Results'], ['Remember', 'Countries And Languages'],
      ['Forget', 'Countries And Languages']]


@pytest.mark.django_db
def test_the_buttons_of_the_filter_panel_share_one_width():
    """The buttons are a column as wide as the panel. Remember and Forget
    have the same classes and the same lines after the first, so they
    are of the same height; Filter Results, of one line, keeps h-8."""
    form = filter_form(True, [('country', 'Testland A')])
    assert {'flex', 'flex-col'} <= set(form['classes'])
    filter_results, remember, forget = buttons(form)
    assert remember['classes'] == forget['classes']
    assert remember['lines'][1:] == forget['lines'][1:]
    assert filter_results['classes'] == remember['classes'] + ['h-8']


@pytest.mark.django_db
def test_filter_results_alone_keeps_its_look():
    """In the searches that keep no filters, Filter Results is as wide as
    its label, as before."""
    form = filter_form(False)
    assert form['classes'] == ['flex-col']
    assert [button['classes'] for button in buttons(form)] == \
           [['btn', 'btn-blue', 'ml-1', 'mb-2', 'h-8']]
