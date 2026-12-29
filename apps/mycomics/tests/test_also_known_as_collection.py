"""My Comics keeps the indexed issue, not its "also known as" record.

Source: #1179: "The record holds only the second series, the number
printed for it and its place in that series. Its other fields stay
empty: cover, sequences and issue data are shown from the indexed issue"
and "the page of the record leads to the page of the indexed issue". A
copy is one of the indexed issue, whichever series it is added from, so
its page has the cover and the data, and both series show it as owned.
"""

import importlib
import io
from datetime import date, datetime

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Cover, Issue, Series
from apps.gcd.tests.test_also_known_as_pages import _path, _read
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem, Collector, \
                                 ReadingOrder, Subscription
from apps.mycomics.templatetags.collecting import collection_status, \
                                                  item_collections, \
                                                  show_series_cover_tag
from apps.mycomics.tests.test_also_known_as_items import (  # noqa: F401
    ALSO_KNOWN_AS, VARIANT, collector, issues)


def _load_urls():
    """Read the addresses again, for the present value of MYCOMICS."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def my_comics():
    """The addresses of my.comics.org, which the import and the new
    issues of the subscriptions need."""
    with override_settings(MYCOMICS=True):
        _load_urls()
        yield
    _load_urls()


@pytest.fixture
def collection(client, collector):  # noqa: F811
    """The collection of a collector who is logged in, next to the
    default ones that each account has."""
    owner = collector[0]
    owner.default_have_collection = Collection.objects.create(
        collector=owner, name='Default have collection')
    owner.default_want_collection = Collection.objects.create(
        collector=owner, name='Default want collection')
    owner.save()
    client.force_login(owner.user)
    return collector[1]


def _held(collection):
    """Return the issues of the items of the collection, in order."""
    return [item.issue for item in collection.items.order_by('id')]


def _select(client, response, collection, chosen):
    """Choose the issues `chosen` on the page of a preselection and add
    them to the collection, as its two forms do."""
    select_key = response.context['select_key']
    url = reverse('process_multiple_selects',
                  kwargs={'select_key': select_key})
    ids = ['issue_%d' % issue.id for issue in chosen]
    data = {'object_choice': ids, 'search_select': ''}
    held = _held(collection)
    confirm = client.post(url, data)
    # the first form keeps the choice and asks to confirm it, listing
    # the chosen issues; the collection is not changed yet
    assert confirm.status_code == 200
    assert confirm.context['confirm_selection'] is True
    assert set(confirm.context['items']) == set(chosen)
    assert _held(collection) == held
    return client.post(url, dict(data, confirm_selection='',
                                 collection_id=collection.id))


@pytest.mark.django_db
def test_single_record_is_collected_as_its_issue(client, issues,  # noqa: F811
                                                 collection):
    """The record added by itself gives an item of the indexed issue,
    and the message names that issue."""
    response = client.post(
        reverse('my_issue', kwargs={'issue_id': issues['record'].id}),
        {'collection_id': collection.id}, follow=True)

    assert _held(collection) == [issues['base']]
    assert 'Test Series (1990 series) #1' in \
        [str(message) for message in response.context['messages']][0]


@pytest.mark.django_db
def test_all_issues_of_a_series_collect_the_indexed_issue(
        client, issues, collection):  # noqa: F811
    """All the issues of the second series: 12 and the indexed issue of
    the record."""
    client.post(reverse('my_series_issues',
                        kwargs={'series_id': issues['second'].id}),
                {'confirm_selection': '', 'collection_id': collection.id})

    assert _held(collection) == [issues['own'], issues['base']]


@pytest.mark.django_db
def test_chosen_record_and_its_issue_are_one_copy(client, issues,  # noqa: F811
                                                  collection):
    """The two names of one issue in the same selection add one copy."""
    response = client.get(
        reverse('my_series_issues',
                kwargs={'series_id': issues['second'].id}),
        {'which_issues': 'base_issues'})

    response = _select(client, response, collection,
                       [issues['own'], issues['record'], issues['base']])

    assert response.url == reverse('view_collection',
                                   kwargs={'collection_id': collection.id})

    held = _held(collection)
    assert len(held) == 2
    assert set(held) == {issues['own'], issues['base']}


@pytest.mark.django_db
def test_a_record_costs_no_query_more_than_an_issue(
        client, issues, collection):  # noqa: F811
    """A series is added with as many queries when it holds the record
    as when an ordinary issue stands there."""
    url = reverse('my_series_issues',
                  kwargs={'series_id': issues['second'].id})
    data = {'confirm_selection': '', 'collection_id': collection.id}
    client.post(url, data)
    assert _held(collection) == [issues['own'], issues['base']]
    CollectionItem.objects.all().delete()

    with CaptureQueriesContext(connection) as with_record:
        client.post(url, data)

    assert len(_held(collection)) == 2
    CollectionItem.objects.all().delete()
    Issue.objects.filter(id=issues['record'].id).update(
        variant_of=None, relation_type=VARIANT)
    with CaptureQueriesContext(connection) as without_record:
        client.post(url, data)
    assert _held(collection) == [issues['own'], issues['record']]
    assert len(with_record) == len(without_record)


@pytest.mark.django_db
def test_import_of_base_issues_finds_the_record(
        client, issues, collection, my_comics):  # noqa: F811
    """A file that names the issue by the number in its second series
    finds it, also when the variants are left out."""
    file = io.BytesIO(b'Series,Number\nSecond Series,34\nSecond Series,12\n')
    file.name = 'issues.csv'

    response = client.post(reverse('import_items'), {
        'import_my_issues': file, 'import_my_issues_base_only': 'on'})

    links = [_path(href) for href, _ in _read(response).links]
    assert issues['record'].get_absolute_url() in links
    assert issues['own'].get_absolute_url() in links
    assert issues['own_variant'].get_absolute_url() not in links


# Subscriptions


@pytest.fixture
def subscription(issues, collection):  # noqa: F811
    """A subscription of Second Series, last read before its issues."""
    return Subscription.objects.create(
        series=issues['second'], collection=collection,
        last_pulled=datetime(2000, 1, 1))


def _new_issues(client, collection):
    """Return the response of the new issues page of a collection."""
    return client.get(reverse('subscribed_into_collection',
                              kwargs={'collection_id': collection.id}))


@pytest.mark.django_db
def test_new_record_of_a_subscribed_series_is_collected(
        client, issues, collection, subscription, my_comics):  # noqa: F811
    """The record is offered as a new issue of the subscribed series;
    chosen, it adds the indexed issue, brings the subscription up to date
    and is not offered again."""
    response = _new_issues(client, collection)
    assert response.status_code == 200

    response = _select(client, response, collection, [issues['record']])

    assert response.status_code == 302
    assert _held(collection) == [issues['base']]
    subscription.refresh_from_db()
    assert subscription.last_pulled.date() == date.today()
    Subscription.objects.filter(id=subscription.id).update(
        last_pulled=datetime(2000, 1, 1))
    links = [_path(href) for href, _ in
             _read(_new_issues(client, collection)).links]
    assert issues['own'].get_absolute_url() in links
    assert issues['record'].get_absolute_url() not in links


@pytest.mark.django_db
@override_settings(FAKE_IMAGES=False)
def test_subscription_shows_the_cover_of_a_first_record(
        client, issues, collection, subscription, my_comics):  # noqa: F811
    """The subscriptions show the cover of the first issue of the series:
    for a record, the one of its indexed issue."""
    cover = Cover.objects.create(issue=issues['base'])
    Issue.objects.filter(id=issues['record'].id).update(sort_code=1)
    issues['second'].set_first_last_issues()

    response = client.get(reverse('subscriptions_collection',
                                  kwargs={'collection_id': collection.id}))

    assert '/%d.jpg' % cover.id in response.content.decode()


# What the pages of the second series show


@pytest.mark.django_db
def test_status_of_a_record_is_the_one_of_its_issue(issues,  # noqa: F811
                                                    collector):  # noqa: F811
    """The square of the record in the grid has the colour of the copies
    of the indexed issue, with no query more than another square."""
    user = collector[0].user
    item = CollectionItem.objects.create(issue=issues['base'], own=True)
    item.collections.add(collector[1])
    item = CollectionItem.objects.create(issue=issues['own'], own=True)
    item.collections.add(collector[1])
    record = Issue.objects.get(id=issues['record'].id)
    own = Issue.objects.get(id=issues['own'].id)

    with CaptureQueriesContext(connection) as queries_own:
        assert collection_status(own, user) == 'bg-green-600'
    with CaptureQueriesContext(connection) as queries_record:
        assert collection_status(record, user) == 'bg-green-600'

    assert len(queries_record) == len(queries_own)
    assert collection_status(issues['own_variant'], user) == ''


@pytest.mark.django_db
def test_status_of_a_record_is_of_the_copies_of_the_user(
        issues, collector):  # noqa: F811
    """A copy in two collections of the user is one copy; the copy of
    another collector does not count."""
    owner, collection = collector
    wanted = Collection.objects.create(collector=owner, name='Wanted')
    item = CollectionItem.objects.create(issue=issues['base'], own=True)
    item.collections.add(collection, wanted)
    other = Collector.objects.create(
        user=User.objects.create_user('other.collector'),
        grade_system=owner.grade_system,
        default_language=owner.default_language)
    foreign = CollectionItem.objects.create(issue=issues['base'], own=True)
    foreign.collections.add(Collection.objects.create(collector=other,
                                                      name='Other'))

    assert list(item_collections(issues['record'], owner.user)) == [item]
    assert list(item_collections(issues['record'], other.user)) == [foreign]


@pytest.mark.django_db
@override_settings(FAKE_IMAGES=False)
def test_series_cover_of_a_first_record_is_the_one_of_its_issue(
        issues):  # noqa: F811
    """The picture of a series that starts with a record is the cover of
    the indexed issue, not the one of a later issue."""
    cover = Cover.objects.create(issue=issues['base'])
    Cover.objects.create(issue=issues['own'])
    Issue.objects.filter(id=issues['record'].id).update(sort_code=1)
    series = issues['second']
    series.set_first_last_issues()
    series.refresh_from_db()

    assert '/%d.jpg' % cover.id in str(show_series_cover_tag(series))


@pytest.mark.django_db
@override_settings(FAKE_IMAGES=False)
def test_series_cover_falls_back_to_the_issue_of_a_later_record(
        issues):  # noqa: F811
    """A series whose own issues have no cover shows the cover of the
    issue that a later record names, as its series page does."""
    cover = Cover.objects.create(issue=issues['base'])
    series = issues['second']
    series.set_first_last_issues()
    series.refresh_from_db()

    assert '/%d.jpg' % cover.id in str(show_series_cover_tag(series))


def _series_cover(series):
    """Return the picture tag of a series read anew, as the grid of a
    collection does, and the number of its queries."""
    series = Series.objects.get(id=series.id)
    with CaptureQueriesContext(connection) as queries:
        tag = str(show_series_cover_tag(series))
    return tag, len(queries)


@pytest.mark.django_db
@override_settings(FAKE_IMAGES=False)
def test_series_cover_of_a_first_record_searches_no_other_issue(
        issues):  # noqa: F811
    """A series that starts with a record costs one query more than one
    that starts with an ordinary issue: the issue that the record names.
    The other issues are not searched for a cover."""
    covers = {name: Cover.objects.create(issue=issues[name])
              for name in ('base', 'own')}
    series = issues['second']
    series.set_first_last_issues()
    ordinary, ordinary_queries = _series_cover(series)
    assert '/%d.jpg' % covers['own'].id in ordinary
    Issue.objects.filter(id=issues['record'].id).update(sort_code=1)
    series.refresh_from_db()
    series.set_first_last_issues()

    tag, queries = _series_cover(series)

    assert '/%d.jpg' % covers['base'].id in tag
    assert queries == ordinary_queries + 1


@pytest.mark.django_db
@pytest.mark.parametrize('deleted_cover', (False, True))
@override_settings(FAKE_IMAGES=False)
def test_series_cover_passes_over_a_record_without_a_cover(
        issues, deleted_cover):  # noqa: F811
    """A record whose issue has no cover, or only a deleted one, is
    passed over: the cover of a later issue shows."""
    if deleted_cover:
        Cover.objects.create(issue=issues['base'], deleted=True)
    series = issues['second']
    later = Issue.objects.create(series=series, number='35', sort_code=15)
    cover = Cover.objects.create(issue=later)
    series.set_first_last_issues()

    assert '/%d.jpg' % cover.id in _series_cover(series)[0]


@pytest.mark.django_db
@override_settings(FAKE_IMAGES=False)
def test_series_cover_of_a_later_record_costs_one_query_more(
        issues):  # noqa: F811
    """The search for the first cover reads a record together with the
    issue it names: one query more than for a later ordinary issue, the
    series of that issue, which the text of the picture names."""
    series = issues['second']
    series.set_first_last_issues()
    cover = Cover.objects.create(issue=issues['base'])
    tag, queries = _series_cover(series)
    assert '/%d.jpg' % cover.id in tag
    cover.delete()
    later = Issue.objects.create(series=series, number='35', sort_code=15)
    cover = Cover.objects.create(issue=later)

    ordinary, ordinary_queries = _series_cover(series)

    assert '/%d.jpg' % cover.id in ordinary
    assert queries == ordinary_queries + 1


# Reading orders


@pytest.mark.django_db
def test_record_enters_a_reading_order_as_its_issue(client,
                                                    issues,  # noqa: F811
                                                    collector):  # noqa: F811
    """The record added to a reading order gives its indexed issue."""
    client.force_login(collector[0].user)
    order = ReadingOrder.objects.create(collector=collector[0],
                                        name='Test Order')

    client.post(reverse('add_to_reading_order',
                        kwargs={'issue_id': issues['record'].id}),
                {'reading_order_id': order.id})

    assert [item.issue for item in order.items.all()] == [issues['base']]
