"""
The lists of the issues on sale in a week or a month. On my.comics.org they
are the Tailwind tables of www.comics.org, with their filters, and a logged
in collector checks the issues in them to add them to a collection.
"""

from runpy import run_path

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import include, path, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

# apps.mycomics.urls has the pages of my.comics.org only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]

# ISO week 11 of 2025 runs from Monday 10 March to Sunday 16 March.
WEEK = {'year': 2025, 'week': 11}
MONTH = {'year': 2025, 'month': 3}

# The lists with and without the variants, and the name of each list.
LISTS = [('on_sale_weekly', WEEK, 'Weekly on-sale list'),
         ('on_sale_weekly_no_variant', WEEK, 'Weekly on-sale list'),
         ('on_sale_monthly', MONTH, 'Monthly on-sale list'),
         ('on_sale_monthly_no_variant', MONTH, 'Monthly on-sale list')]


@pytest.fixture
def issue(db):
    """An issue and its variant, on sale on Wednesday 12 March 2025."""
    country = Country.objects.get_or_create(
        code='zz', defaults={'name': 'Test Country'})[0]
    language = Language.objects.get_or_create(
        code='zz', defaults={'name': 'Test Language'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=2025)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', publisher=publisher,
        country=country, language=language, year_began=2025)
    issue = Issue.objects.create(series=series, number='1', sort_code=1,
                                 on_sale_date='2025-03-12')
    Issue.objects.create(series=series, number='1', sort_code=2,
                         variant_of=issue, variant_name='Some Variant',
                         on_sale_date='2025-03-12')
    return issue


@pytest.fixture
def collector(client, issue):
    """A logged in user with the two default collections, who cannot reserve
    as an indexer can."""
    user = User.objects.create_user('some_collector')
    Indexer.objects.create(user=user, country=issue.series.country)
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(name='A Scale'),
        default_language=issue.series.language)
    client.force_login(user)
    return user


@pytest.fixture
def my_site(settings):
    """The pages as my.comics.org serves them."""
    settings.ROOT_URLCONF = __name__
    settings.MYCOMICS = True


def _page(response):
    """Return the text of the page, with its white space collapsed."""
    assert response.status_code == 200
    return ' '.join(response.content.decode().split())


def _select_form(response):
    """Return the form that sends the checked issues on, from the page."""
    action = reverse('process_multiple_selects',
                     kwargs={'select_key': response.context['select_key']})
    page = _page(response)
    form = page[page.index('<form action="%s" method="POST">' % action):]
    return form[:form.index('</form>')]


def _checkbox(issue, name):
    """Return the checked checkbox of an issue, with the name it is read by."""
    return ('<input type="checkbox" name="object_choice" value="issue_%d" '
            'aria-label="%s" checked>' % (issue.id, name))


@pytest.mark.parametrize('route, kwargs, name', LISTS)
def test_my_lists_are_the_www_tables_with_checkboxes(
        client, my_site, collector, issue, route, kwargs, name):
    """The issues come checked in the table and the filters of www."""
    response = client.get(reverse(route, kwargs=kwargs))
    names = {template.name for template in response.templates}
    assert 'gcd/search/tw_list_sortable.html' in names
    assert 'gcd/bits/tw_sortable_table.html' in names
    assert response.context['filter_form'] is not None
    form = _select_form(response)
    assert 'Select Checked </button>' in form
    assert _checkbox(issue, 'Test Series (2025 series) #1') in form
    variant = Issue.objects.get(variant_of=issue)
    assert (_checkbox(variant, 'Test Series (2025 series) #1 [Some Variant]')
            in form) == ('no_variant' not in route)


def test_each_checkbox_is_named_after_its_issue(client, my_site, collector,
                                                issue):
    """
    A screen reader reads each checkbox by the series and number of its
    issue: a variant without a name says so, and the quotes of a name stay
    inside the attribute.
    """
    unnamed = Issue.objects.create(series=issue.series, number='1',
                                   sort_code=3, variant_of=issue,
                                   on_sale_date='2025-03-12')
    quoted = Issue.objects.create(series=issue.series, number='1',
                                  sort_code=4, variant_of=issue,
                                  variant_name='Cover "B"',
                                  on_sale_date='2025-03-12')
    form = _select_form(client.get(reverse('on_sale_weekly', kwargs=WEEK)))
    assert _checkbox(issue, 'Test Series (2025 series) #1') in form
    assert _checkbox(unnamed,
                     'Test Series (2025 series) #1 [unnamed variant]') in form
    assert _checkbox(quoted,
                     'Test Series (2025 series) #1 [Cover &quot;B&quot;]') \
        in form


@pytest.mark.parametrize('route, kwargs, name', LISTS)
def test_www_lists_have_no_checkboxes(client, collector, route, kwargs,
                                      name):
    """On www.comics.org the same lists offer nothing to select."""
    page = _page(client.get(reverse(route, kwargs=kwargs)))
    assert 'Test Series' in page
    assert 'name="object_choice"' not in page


def test_visitor_not_logged_in_gets_no_checkboxes(client, my_site, issue):
    """Without a login there is no collection to add the issues to."""
    page = _page(client.get(reverse('on_sale_weekly', kwargs=WEEK)))
    assert 'Test Series' in page
    assert 'name="object_choice"' not in page


def test_visitor_not_logged_in_cannot_post_a_selection(client, settings,
                                                       my_site, issue):
    """A selection posted without a login goes to the login page."""
    action = reverse('process_multiple_selects', kwargs={'select_key': 'a'})
    response = client.post(action, {'object_choice': ['issue_%d' % issue.id]})
    assert response.status_code == 302
    assert response['Location'].startswith(settings.LOGIN_URL)


def test_checked_issues_go_on_to_the_choice_of_a_collection(
        client, my_site, collector, issue):
    """The issues left checked come to the step that picks a collection."""
    response = client.get(reverse('on_sale_weekly', kwargs=WEEK))
    action = reverse('process_multiple_selects',
                     kwargs={'select_key': response.context['select_key']})
    page = _page(client.post(action,
                             {'object_choice': ['issue_%d' % issue.id]}))
    assert 'the selected issues to your <select name="collection_id">' in page
    assert ('<input type="hidden" name="object_choice" value="issue_%d">'
            % issue.id) in page
    variant = Issue.objects.get(variant_of=issue)
    assert 'value="issue_%d"' % variant.id not in page


@pytest.mark.parametrize('route, kwargs, name', LISTS)
@pytest.mark.parametrize('mycomics, other_site', [
    (True, 'www.comics.org'), (False, 'my.comics.org')])
def test_list_links_to_the_same_list_on_the_other_site(
        client, settings, collector, route, kwargs, name, mycomics,
        other_site):
    """Next to the buttons of the list a box opens it on the other site."""
    if mycomics:
        settings.ROOT_URLCONF = __name__
    settings.MYCOMICS = mycomics
    url = reverse(route, kwargs=kwargs)
    page = _page(client.get(url))
    assert ('<a class="text-white visited:text-white" href="https://%s%s">'
            '%s at %s</a>' % (other_site, url, name, other_site)) in page


def _queries_added_on_my(client, settings, route, kwargs):
    """Return how many queries more the list takes on my.comics.org."""
    counts = []
    for urlconf, mycomics in (('urls', False), (__name__, True)):
        settings.ROOT_URLCONF = urlconf
        settings.MYCOMICS = mycomics
        url = reverse(route, kwargs=kwargs)
        # the first request fills the caches
        client.get(url)
        with CaptureQueriesContext(connection) as queries:
            assert client.get(url).status_code == 200
        counts.append(len(queries))
    return counts[1] - counts[0]


@pytest.mark.parametrize('route, kwargs, name', LISTS)
def test_checkboxes_take_no_query_per_issue(client, settings, collector,
                                            issue, route, kwargs, name):
    """
    The checkboxes and their names take no query more when four issues more
    are on sale, among them variants with and without a name.
    """
    added = _queries_added_on_my(client, settings, route, kwargs)
    for number, variant_name in ((2, 'Other Variant'), (3, '')):
        base = Issue.objects.create(series=issue.series, number=str(number),
                                    sort_code=number * 3,
                                    on_sale_date='2025-03-13')
        Issue.objects.create(series=issue.series, number=str(number),
                             sort_code=number * 3 + 1, variant_of=base,
                             variant_name=variant_name,
                             on_sale_date='2025-03-13')
    assert _queries_added_on_my(client, settings, route, kwargs) == added
