"""
Add to a collection more issues than one form of the site may have fields.

The site refuses a form with more than DATA_UPLOAD_MAX_NUMBER_FIELDS fields.
The tests lower that number below the number of the selected issues.
"""
from html.parser import HTMLParser

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics.models import CollectionItem, Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

ISSUES = 12
FIELDS = 10


@pytest.fixture
def series(db):
    """A series with more issues than a form may have fields."""
    country = Country.objects.get_or_create(
      code='zz', defaults={'name': 'Test Country'})[0]
    language = Language.objects.get_or_create(
      code='zz', defaults={'name': 'Test Language'})[0]
    series = Series.objects.create(
      name='Test Series', sort_name='Test Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990),
      publication_dates='1990')
    for number in range(1, ISSUES + 1):
        Issue.objects.create(number=str(number), series=series,
                             sort_code=number)
    return series


@pytest.fixture
def collector(client, series):
    """A logged in user with the collections that every account gets."""
    user = User.objects.create_user('some_collector')
    Indexer.objects.create(user=user, country=series.country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='A Scale'),
      default_language=series.language)
    client.force_login(user)
    return user.collector


class _ConfirmForm(HTMLParser):
    """The fields that the form with the button "Add" sends."""

    def __init__(self, page):
        """Read the fields from the text of the page."""
        super().__init__()
        self.forms = []
        self.in_form = False
        self.feed(page)
        self.fields = [form for form in self.forms
                       if 'confirm_selection' in form][0]

    def handle_starttag(self, tag, attrs):
        """Note a field with its value, for a choice its first option."""
        attrs = dict(attrs)
        if tag == 'form':
            self.forms.append({})
            self.in_form = True
        elif self.in_form and tag == 'select':
            self.choice = attrs['name']
        elif self.in_form and tag == 'option':
            self.forms[-1].setdefault(self.choice,
                                      [attrs.get('value', '')])
        elif self.in_form and tag in ('input', 'button') and 'name' in attrs:
            self.forms[-1].setdefault(attrs['name'], []).append(
              attrs.get('value', ''))

    def handle_endtag(self, tag):
        """Close the form: it does not send a field that comes after it."""
        if tag == 'form':
            self.in_form = False


def _selection_address(client, series):
    """Open the page to select issues; return where its form goes."""
    response = client.get(
      reverse('my_series_issues', kwargs={'series_id': series.id}),
      {'which_issues': 'base_issues'})
    return reverse('process_multiple_selects',
                   kwargs={'select_key': response.context['select_key']})


def _choices(issues):
    """The values of the checkboxes of these issues."""
    return ['issue_%d' % issue.id for issue in issues]


def _collected(collection_id):
    """The numbers of the issues in a collection, one for each item."""
    return sorted(
      int(item.issue.number) for item in
      CollectionItem.objects.filter(collections=collection_id))


def test_add_takes_more_issues_than_a_form_may_have_fields(
        client, settings, collector, series):
    """
    The step that picks a collection adds all the issues it lists, however
    many they are.
    """
    address = _selection_address(client, series)
    response = client.post(
      address, {'search_select': '',
                'object_choice': _choices(series.issue_set.all())})
    fields = _ConfirmForm(response.content.decode()).fields

    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = FIELDS
    response = client.post(address, fields)

    assert response.status_code == 302
    collection_id = int(fields['collection_id'][0])
    assert response['Location'] == reverse(
      'view_collection', kwargs={'collection_id': collection_id})
    assert _collected(collection_id) == list(range(1, ISSUES + 1))


def test_checked_issues_in_one_field_are_selected(client, settings,
                                                  collector, series):
    """
    The checked issues, which the page sends as one field, are the ones
    listed in the next step and added; one left unchecked is not.
    """
    address = _selection_address(client, series)
    checked = series.issue_set.exclude(number='5')

    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = FIELDS
    response = client.post(
      address, {'search_select': '',
                'object_choices': ' '.join(_choices(checked))})

    page = response.content.decode()
    assert 'No issues were selected.' not in page
    left = [number for number in range(1, ISSUES + 1) if number != 5]
    assert sorted(int(issue.number)
                  for issue in response.context['items']) == left
    fields = _ConfirmForm(page).fields
    assert client.post(address, fields).status_code == 302
    assert _collected(int(fields['collection_id'][0])) == left


def test_each_page_adds_the_issues_it_lists(client, collector, series):
    """
    Two pages to pick a collection, made from one selection page with other
    issues checked, add each the issues it lists.
    """
    address = _selection_address(client, series)
    pages = []
    for numbers in ((1, 2, 3), (10, 11, 12)):
        response = client.post(
          address, {'search_select': '', 'object_choices': ' '.join(
            _choices(series.issue_set.filter(number__in=numbers)))})
        pages.append(_ConfirmForm(response.content.decode()).fields)
    collection_id = int(pages[0]['collection_id'][0])

    assert client.post(address, pages[0]).status_code == 302
    assert _collected(collection_id) == [1, 2, 3]
    assert client.post(address, pages[1]).status_code == 302
    assert _collected(collection_id) == [1, 2, 3, 10, 11, 12]
