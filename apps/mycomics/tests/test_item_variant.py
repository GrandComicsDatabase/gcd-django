"""The issue of a collection item can be changed to another variant."""
import importlib
import re

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.forms import CollectionItemForm
from apps.mycomics.models import Collection, CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.stddata.models import Country, Language


@pytest.fixture
def issues(db):
    """A base issue, an active and a deleted variant, and another issue."""
    country = Country.objects.get_or_create(
      id=929, defaults={'code': 'm9', 'name': 'Testland M'})[0]
    language = Language.objects.get_or_create(
      id=929, defaults={'code': 'm9', 'name': 'Testish M'})[0]
    publisher = Publisher.objects.create(
      name='Some Publisher', country=country, year_began=1990)
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, publisher=publisher,
      is_comics_publication=True, publication_dates='1990')

    def issue(sort_code, number='1', **kwargs):
        return Issue.objects.create(
          number=number, series=series, sort_code=sort_code,
          publication_date='1990', key_date='1990-01-00', **kwargs)

    base = issue(1)
    return {'base': base,
            'variant': issue(2, variant_of=base, variant_name='Newsstand'),
            'deleted': issue(3, variant_of=base, variant_name='Recalled',
                             deleted=True),
            'other': issue(4, number='2')}


@pytest.fixture
def item(issues):
    collector = Collector.objects.create(
      user=User.objects.create_user('some.collector'),
      grade_system=ConditionGradeScale.objects.create(name='Some Scale'),
      default_language=issues['base'].series.language)
    collection = Collection.objects.create(
      collector=collector, name='Some Collection', own_used=True)
    item = CollectionItem.objects.create(
      issue=issues['base'], notes='Some notes', own=False)
    item.collections.add(collection)
    return item


def _form(item, data=None):
    return CollectionItemForm(item.collections.get().collector, data,
                              instance=item)


@pytest.mark.parametrize('current, choices', [
    ('base', ['base', 'variant']),
    ('variant', ['base', 'variant']),
    ('deleted', ['base', 'variant', 'deleted'])])
def test_item_offers_the_base_issue_and_its_variants(issues, item, current,
                                                     choices):
    item.issue = issues[current]
    field = _form(item).fields['issue']
    assert list(field.queryset) == [issues[name] for name in choices]
    assert field.empty_label is None


def test_item_of_an_issue_without_variants_has_no_issue_field(issues, item):
    item.issue = issues['other']
    assert 'issue' not in _form(item).fields


def test_item_refuses_an_issue_that_is_not_a_variant(issues, item):
    form = _form(item, {'issue': issues['other'].id, 'notes': 'Some notes',
                        'own': 'False'})
    assert not form.is_valid()
    assert list(form.errors) == ['issue']


def test_item_saved_as_a_variant_keeps_its_other_data(issues, item):
    form = _form(item, {'issue': issues['variant'].id, 'notes': 'Some notes',
                        'own': 'False'})
    assert form.is_valid(), form.errors
    form.save()
    item.refresh_from_db()
    assert item.issue == issues['variant']
    assert (item.notes, item.own) == ('Some notes', False)
    assert [c.name for c in item.collections.all()] == ['Some Collection']


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def owner(client, item):
    """On My Comics, the owner of the item is logged in."""
    user = item.collections.get().collector.user
    Indexer.objects.create(user=user, country=item.issue.series.country)
    client.force_login(user)
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield user
    _reload_urls()


def _url(name, item):
    """The address of a view of the item in its collection."""
    return reverse(name, kwargs={'item_id': item.id,
                                 'collection_id': item.collections.get().id})


@pytest.mark.parametrize('dialog', [True, False], ids=['dialog', 'page'])
def test_edit_form_starts_with_the_issue_list(client, issues, item, owner,
                                              dialog):
    """The Edit dialog of the item page, and the edit page, start their
    form table with the Issue list: the base issue, selected, and its
    active variant."""
    headers = {'HX-Request': 'true'} if dialog else {}
    page = client.get(_url('edit_item', item),
                      headers=headers).content.decode()
    table = page[page.index('<table class="editing">'):]
    table = table[:table.index('</table>')]
    first_row = table[:table.index('</tr>')]
    assert '<label for="id_issue">Issue:</label>' in first_row
    options = re.findall(r'<option value="(\d+)"( selected)?>', first_row)
    assert options == [(str(issues['base'].id), ' selected'),
                       (str(issues['variant'].id), '')]


def test_submit_of_the_edit_form_moves_the_item(client, issues, item, owner):
    """Submit with the variant chosen moves the item to it and keeps its
    data, then the item page shows."""
    response = client.post(_url('edit_item', item),
                           {'issue': issues['variant'].id,
                            'notes': 'Some notes', 'own': 'False',
                            'submit': 'Submit'})
    item.refresh_from_db()
    assert response.status_code == 302
    assert response.url == _url('view_item', item)
    assert item.issue == issues['variant']
    assert (item.notes, item.own) == ('Some notes', False)


def _options(page):
    """The value, selection and text of each option of the Issue list."""
    select = page[page.index('<select name="issue"'):]
    select = select[:select.index('</select>')]
    return re.findall(r'<option value="(\d+)"( selected)?>([^<]*)</option>',
                      select)


def _add_variants(base, count):
    """Gives the base issue active variants up to count, every other one
    without a variant name."""
    have = base.variant_set.filter(deleted=False).count()
    for n in range(have, count):
        Issue.objects.create(
          number='1', series=base.series, sort_code=10 + n,
          publication_date='1990', key_date='1990-01-00', variant_of=base,
          variant_name='Variant %d' % n if n % 2 else '')


@pytest.mark.parametrize('dialog', [True, False], ids=['dialog', 'page'])
def test_edit_form_queries_do_not_grow_with_the_variants(client, issues,
                                                         item, owner,
                                                         dialog):
    """The Edit dialog and the edit page send as many queries for an
    issue with twenty variants as for one with two; a first request
    fills the caches and is not compared."""
    headers = {'HX-Request': 'true'} if dialog else {}
    client.get(_url('edit_item', item), headers=headers)
    counts = []
    for total in (2, 20):
        _add_variants(issues['base'], total)
        with CaptureQueriesContext(connection) as queries:
            page = client.get(_url('edit_item', item), headers=headers)
        assert len(_options(page.content.decode())) == total + 1
        counts.append(len(queries))
    assert counts[0] == counts[1], counts


def test_issue_list_names_the_issues_without_their_series(client, issues,
                                                          item, owner):
    """The options of the Issue list name each issue by its number and
    variant name, as the issue page does after the series; the series,
    which the item page names in its header, is left out."""
    unnamed = Issue.objects.create(
      number='1', series=issues['base'].series, sort_code=5,
      publication_date='1990', key_date='1990-01-00',
      variant_of=issues['base'])
    page = client.get(_url('edit_item', item),
                      headers={'HX-Request': 'true'}).content.decode()
    assert _options(page) == [
      (str(issues['base'].id), ' selected', '#1'),
      (str(issues['variant'].id), '', '#1 [Newsstand]'),
      (str(unnamed.id), '', '#1 [unnamed variant]')]


def test_issue_list_names_a_singleton_base_by_its_series(issues, item):
    """In a singleton series an issue numbered [nn] shows no number, so
    the base issue without a variant name is named by its series."""
    series = issues['base'].series
    Series.objects.filter(id=series.id).update(is_singleton=True)
    Issue.objects.filter(series=series).update(number='[nn]')
    item = CollectionItem.objects.get(id=item.id)
    labels = [label for value, label in _form(item).fields['issue'].choices]
    assert labels == ['Some Series', '[Newsstand]']


def test_issue_list_names_the_series_of_a_variant_in_another_one(issues,
                                                                 item):
    """A variant kept in another series than its base issue starts with
    that series, so it stays apart from a variant with the same number and
    variant name in the series of the base issue."""
    series = issues['base'].series
    other = Series.objects.create(
      name='Other Series', sort_name='Other Series', year_began=1990,
      country=series.country, language=series.language,
      publisher=series.publisher, is_comics_publication=True,
      publication_dates='1990')
    moved = Issue.objects.create(
      number='1', series=other, sort_code=1, publication_date='1990',
      key_date='1990-01-00', variant_of=issues['base'],
      variant_name='Newsstand')
    item = CollectionItem.objects.get(id=item.id)
    labels = {str(value): label
              for value, label in _form(item).fields['issue'].choices}
    assert labels == {str(issues['base'].id): '#1',
                      str(issues['variant'].id): '#1 [Newsstand]',
                      str(moved.id): 'Other Series #1 [Newsstand]'}


def _variant_in_series(base, name, publisher, variant_name='Newsstand'):
    """A variant #1 of the base issue, kept in a new series of this name
    and publisher, which began in 1991."""
    series = Series.objects.create(
      name=name, sort_name=name, year_began=1991,
      country=base.series.country, language=base.series.language,
      publisher=publisher, is_comics_publication=True,
      publication_dates='1991')
    return Issue.objects.create(
      number='1', series=series, sort_code=1, publication_date='1991',
      key_date='1991-01-00', variant_of=base, variant_name=variant_name)


@pytest.fixture
def same_name_variants(issues):
    """Two variants #1 [Newsstand] of the base issue, each kept in a series
    named Other Series which began in 1991: one of Some Publisher, one of
    Other Publisher."""
    base = issues['base']
    publisher = Publisher.objects.create(
      name='Other Publisher', country=base.series.country, year_began=1990)
    return [_variant_in_series(base, 'Other Series', base.series.publisher),
            _variant_in_series(base, 'Other Series', publisher)]


def test_issue_list_tells_apart_variants_in_series_of_the_same_name(
        issues, item, same_name_variants):
    """Two variants in other series of the same name, with the same number
    and variant name, start with the full name of their series, with its
    publisher and the year it began, as the item page names its issue. A
    variant in such a series whose label no other option has keeps the
    name of its series alone."""
    first, second = same_name_variants
    direct = _variant_in_series(issues['base'], 'Other Series',
                                second.series.publisher, 'Direct')
    item = CollectionItem.objects.get(id=item.id)
    labels = {str(value): label
              for value, label in _form(item).fields['issue'].choices}
    full = 'Other Series (%s, 1991 series) #1 [Newsstand]'
    assert labels == {str(issues['base'].id): '#1',
                      str(issues['variant'].id): '#1 [Newsstand]',
                      str(first.id): full % 'Some Publisher',
                      str(second.id): full % 'Other Publisher',
                      str(direct.id): 'Other Series #1 [Direct]'}


@pytest.mark.parametrize('dialog', [True, False], ids=['dialog', 'page'])
def test_series_of_the_same_name_add_no_query(client, issues, item, owner,
                                              same_name_variants, dialog):
    """The Edit dialog and the edit page send as many queries when two
    variants are told apart by the full names of their series as when the
    names of their series differ; a first request fills the caches and is
    not compared."""
    headers = {'HX-Request': 'true'} if dialog else {}
    series_id = same_name_variants[1].series_id
    client.get(_url('edit_item', item), headers=headers)
    counts = []
    for name in ('Third Series', 'Other Series'):
        Series.objects.filter(id=series_id).update(name=name, sort_name=name)
        with CaptureQueriesContext(connection) as queries:
            page = client.get(_url('edit_item', item), headers=headers)
        counts.append(len(queries))
    labels = sorted(label for value, selected, label
                    in _options(page.content.decode()))
    full = 'Other Series (%s, 1991 series) #1 [Newsstand]'
    assert labels == ['#1', '#1 [Newsstand]', full % 'Other Publisher',
                      full % 'Some Publisher']
    assert counts[0] == counts[1], counts
