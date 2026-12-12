# -*- coding: utf-8 -*-
"""
The Go form of the page bar of the Tailwind lists.

A page number typed in the Go form keeps the query of the list: every
value of a filter with several values selected, not only the last one,
as the numbered page links already do.
"""

import re
from datetime import datetime, timezone

import pytest
from django.test import Client

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.stddata.models import Country, Language

DAY = '/daily_covers/2020-05-04/'
UPLOADED = datetime(2020, 5, 4, 12, 0, tzinfo=timezone.utc)


def _covers(tag, count):
    """`count` covers uploaded on DAY, of one series of country `tag`."""
    country = Country.objects.create(code='q%s' % tag,
                                     name='Testland %s' % tag)
    language = Language.objects.create(code='q%s' % tag,
                                       name='Testish %s' % tag)
    publisher = Publisher.objects.create(
        name='Test Publisher %s' % tag, country=country, year_began=1990)
    series = Series.objects.create(
        name='Series %s' % tag, sort_name='Series %s' % tag,
        year_began=1990, country=country, language=language,
        publisher=publisher, is_comics_publication=True,
        has_gallery=True, publication_dates='1990')
    for number in range(1, count + 1):
        issue = Issue.objects.create(
            number=str(number), series=series, sort_code=number,
            publication_date='1990', key_date='1990-01-00')
        Cover.objects.create(issue=issue, last_upload=UPLOADED)
    return country


def _go_forms(page):
    """The forms of the page bar that ask for a page number."""
    return [form for form in re.findall(r'<form method="GET".*?</form>',
                                        page, re.S)
            if 'name="page"' in form]


@pytest.mark.django_db
def test_go_form_keeps_every_value_of_a_filter(client):
    """
    With two countries selected and a list longer than one page, each Go
    form of the page bar holds both countries.
    """
    first = _covers('1', 30)
    second = _covers('2', 30)
    response = client.get(DAY, {'country': [first.id, second.id]})
    assert response.status_code == 200
    forms = _go_forms(response.content.decode())
    assert forms, 'no Go form on a list of two pages'
    for form in forms:
        kept = re.findall(
            r'<input type="hidden" name="country" value="(\d+)"', form)
        assert sorted(kept) == sorted([str(first.id), str(second.id)])


@pytest.mark.django_db
@pytest.mark.parametrize('name', ['lists', 'items'])
def test_go_form_keeps_a_key_named_like_a_query_method(name):
    """
    A query key with the name of a method of the query data, such as
    `lists` or `items`, is kept in the Go form like any other key and
    does not break the page.
    """
    first = _covers('1', 30)
    second = _covers('2', 30)
    client = Client(raise_request_exception=False)
    response = client.get(DAY, {'country': [first.id, second.id],
                                name: 'x'})
    assert response.status_code == 200
    forms = _go_forms(response.content.decode())
    assert forms, 'no Go form on a list of two pages'
    for form in forms:
        kept = re.findall(
            r'<input type="hidden" name="country" value="(\d+)"', form)
        assert sorted(kept) == sorted([str(first.id), str(second.id)])
        assert re.findall(
            r'<input type="hidden" name="%s" value="([^"]*)"' % name,
            form) == ['x']


@pytest.mark.django_db
def test_go_form_leaves_out_page_and_submit(client):
    """
    The page number and the submit button of the request are not kept in
    the Go form: the page typed there is the one the browser sends.
    """
    first = _covers('1', 30)
    second = _covers('2', 30)
    response = client.get(DAY, {'country': [first.id, second.id],
                                'page': '1', 'submit': 'Go'})
    assert response.status_code == 200
    forms = _go_forms(response.content.decode())
    assert forms, 'no Go form on a list of two pages'
    for form in forms:
        hidden = re.findall(r'<input type="hidden" name="([^"]*)"', form)
        assert sorted(hidden) == ['country', 'country']
