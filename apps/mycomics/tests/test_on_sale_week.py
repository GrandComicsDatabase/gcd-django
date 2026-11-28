"""The My Comics list of the issues on sale in a week, a Tailwind list."""

from runpy import run_path

import pytest
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import include, path, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.mycomics import urls as mycomics_urls
from apps.stddata.models import Country, Language

# apps.mycomics.urls has the on-sale list only with MYCOMICS = True.
with override_settings(MYCOMICS=True):
    urlpatterns = run_path(mycomics_urls.__file__)['urlpatterns']
urlpatterns += [path('', include('urls'))]

# ISO week 11 of 2025 runs from Monday 10 March to Sunday 16 March.
WEEK = {'year': 2025, 'week': 11}

# The bar above and below the list: the count, the week and its days.
HEADING = ('<div class="flex-1 font-bold text-lg"> 1 to 2 of 2 issues '
           'on-sale in week 11/2025 from 2025-03-10 to 2025-03-16 </div>')

# The bar of the week chooser: empty on the left, the chooser on the right.
CHOOSER = ('<div class="flex-1 font-bold text-lg"></div> '
           '<div class="flex justify-end"> <div class="h-8 flex">')


@pytest.fixture
def week_response(client, db, settings):
    """The page of the week as my.comics.org shows it, with a variant."""
    settings.ROOT_URLCONF = __name__
    settings.MYCOMICS = True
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
    client.force_login(User.objects.create_user('some_collector'))
    response = client.get(reverse('on_sale_weekly', kwargs=WEEK))
    assert response.status_code == 200
    return response


@pytest.fixture
def week_page(week_response):
    """The text of the page, with its white space collapsed."""
    return ' '.join(week_response.content.decode().split())


def test_page_is_a_tailwind_list(week_response):
    """The page is built on the Tailwind base, with the list header."""
    names = {template.name for template in week_response.templates}
    assert 'gcd/tw_base_view.html' in names
    assert 'gcd/search/tw_list_header.html' in names
    assert 'gcd/base_view.html' not in names


def test_bars_give_the_week_and_its_days(week_page):
    """Above and below the list a bar names the week and its days."""
    assert week_page.count(HEADING) == 2


def test_week_chooser_has_its_own_bar(week_page):
    """Above and below the list the week chooser sits apart from them."""
    assert week_page.count(CHOOSER) == 2


def test_issues_come_selected(week_response, week_page):
    """Both issues come checked in the form that selects them."""
    select_key = week_response.context['select_key']
    action = reverse('process_multiple_selects',
                     kwargs={'select_key': select_key})
    assert '<form action="%s" method="POST"' % action in week_page
    for issue in Issue.objects.all():
        assert ('<input type="checkbox" name="object_choice" '
                'value="issue_%d" checked>' % issue.id in week_page)


def test_variant_listed_without_a_switch(week_page):
    """The variant is listed, and no button offers to add or drop it."""
    assert 'Some Variant' in week_page
    assert 'Show With Variants' not in week_page
    assert 'Show Without Variants' not in week_page
