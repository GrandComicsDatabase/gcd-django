"""My Comics tells the owner of a collection that variants were added to
the GCD for issues of the collection after they were added to it.

Source: architect decision S258 (2026-12-20), sections 2 and 4, for
issue #193 ("The least the system should do is notify the collector that
there has been a change of this sort in one of the issues in their
collection.").
"""
import html
import importlib
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches, reverse
from django.utils import timezone

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.stddata.models import Country, Language

COLLECTION_NOTICE = ('These issues of the collection have new variants in '
                     'the GCD:')
ITEM_NOTICE = ('Variants of this issue were added to the GCD after it was '
               'added to the collection:')
ITEM_HINT = 'Use Edit to choose the issue you have.'


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def site(db, client):
    """On My Comics, the logged-in owner has a public collection; another
    collector can visit it. The series has no issues yet."""
    country = Country.objects.get_or_create(
      id=943, defaults={'code': 'v3', 'name': 'Testland V'})[0]
    language = Language.objects.get_or_create(
      id=943, defaults={'code': 'v3', 'name': 'Testish V'})[0]
    publisher = Publisher.objects.create(
      name='Test Publisher', country=country, year_began=1990)
    series = Series.objects.create(
      name='Test Series', sort_name='Test Series', year_began=1990,
      country=country, language=language, publisher=publisher,
      is_comics_publication=True, publication_dates='1990')
    scale = ConditionGradeScale.objects.create(name='Some Scale')
    users = {}
    for name in ('some.collector', 'some.visitor'):
        user = User.objects.create_user(name)
        Indexer.objects.create(user=user, country=country)
        Collector.objects.create_collector(user, grade_system=scale,
                                           default_language=language)
        users[name] = user
    owner = users['some.collector']
    collection = Collection.objects.create(
      collector=owner.collector, name='Some Collection', own_used=True,
      public=True)
    client.force_login(owner)
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield SimpleNamespace(series=series, owner=owner,
                              visitor=users['some.visitor'],
                              collection=collection, sort_codes=[0])
    _reload_urls()


def _issue(site, number='1', **kwargs):
    """A new issue of the series, with the next free sort code."""
    site.sort_codes[0] += 1
    return Issue.objects.create(
      number=number, series=site.series, sort_code=site.sort_codes[0],
      publication_date='1990', key_date='1990-01-00', **kwargs)


def _variant(site, base, name, **kwargs):
    """A new variant of the base issue."""
    return _issue(site, number=base.number, variant_of=base,
                  variant_name=name, **kwargs)


def _add_item(site, issue):
    """Adds the issue to the collection; returns the item and a time
    after its creation."""
    item = CollectionItem.objects.create(issue=issue, notes='Some notes',
                                         own=False)
    item.collections.add(site.collection)
    return item, timezone.now()


def _clock_past(moment):
    """Waits until the clock is past the moment, and returns its time."""
    now = timezone.now()
    while now <= moment:
        now = timezone.now()
    return now


def _created_at(issue, moment):
    """Moves the time the issue was added to the GCD."""
    Issue.objects.filter(id=issue.id).update(created=moment)


def _created_after(issue, item_time):
    """The issue was added to the GCD just after the item was added to
    the collection; returns that time."""
    moment = _clock_past(item_time)
    _created_at(issue, moment)
    return moment


def _item_url(site, item, view='view_item'):
    """The address of a view of the item in the collection."""
    return reverse(view, kwargs={'item_id': item.id,
                                 'collection_id': site.collection.id})


def _get(client, url):
    """The page at the address, which must open."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _collection_page(client, site):
    """The collection page."""
    return _get(client, reverse('view_collection',
                                kwargs={'collection_id': site.collection.id}))


def _notice(page, text):
    """The notice block that starts with the text, up to its end."""
    assert text in page
    notice = page[page.index(text):]
    return notice[:notice.index('</div>')]


def test_collection_page_lists_an_item_with_a_new_variant(client, site):
    """An item on a base issue whose variant was added to the GCD after
    the item is listed by the collection page notice, linked to its item
    page; an item without new variants is not listed.
    Source: decision S258 section 4 test 1, issue #193."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    plain = _issue(site, number='2')
    item, item_time = _add_item(site, base)
    other, other_time = _add_item(site, plain)
    _created_after(variant, max(item_time, other_time))

    notice = _notice(_collection_page(client, site), COLLECTION_NOTICE)
    assert 'href="%s"' % _item_url(site, item) in notice
    assert 'href="%s"' % _item_url(site, other) not in notice


def test_item_page_names_the_new_variant(client, site):
    """The item page of an item on a base issue whose variant was added
    after the item says so, links the variant's issue page and tells the
    owner to use Edit.
    Source: decision S258 section 4 test 2, issue #193."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    item, item_time = _add_item(site, base)
    _created_after(variant, item_time)

    page = _get(client, _item_url(site, item))
    notice = _notice(page, ITEM_NOTICE)
    assert 'href="%s"' % variant.get_absolute_url() in notice
    assert ITEM_HINT in notice


def test_variant_added_before_the_item_gives_no_notice(client, site):
    """A variant already in the GCD when the item was added gives no
    notice on either page.
    Source: decision S258 section 4 test 3 (the created condition)."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    item = _add_item(site, base)[0]
    _created_at(variant, timezone.now() - timedelta(days=30))

    assert COLLECTION_NOTICE not in _collection_page(client, site)
    page = _get(client, _item_url(site, item))
    assert ITEM_NOTICE not in page
    assert ITEM_HINT not in page


def test_item_on_a_variant_learns_of_a_new_sibling(client, site):
    """An item on a variant learns of another variant of the same base
    issue added after the item, on both pages.
    Source: decision S258 section 4 test 4 (the base of the item's issue,
    not the issue itself)."""
    base = _issue(site)
    first = _variant(site, base, 'Newsstand')
    item, item_time = _add_item(site, first)
    sibling = _variant(site, base, 'Direct')
    _created_after(sibling, item_time)

    notice = _notice(_collection_page(client, site), COLLECTION_NOTICE)
    assert 'href="%s"' % _item_url(site, item) in notice
    notice = _notice(_get(client, _item_url(site, item)), ITEM_NOTICE)
    assert 'href="%s"' % sibling.get_absolute_url() in notice


def test_the_items_own_issue_is_no_new_variant(client, site):
    """An item on a variant whose own row was added after the item, with
    no other variant added since, gives no notice.
    Source: decision S258 section 4 test 5 (the item's issue excluded)."""
    base = _issue(site)
    own = _variant(site, base, 'Newsstand')
    item, item_time = _add_item(site, own)
    _created_at(base, timezone.now() - timedelta(days=30))
    _created_after(own, item_time)

    assert COLLECTION_NOTICE not in _collection_page(client, site)
    assert ITEM_NOTICE not in _get(client, _item_url(site, item))


def test_a_deleted_new_variant_gives_no_notice(client, site):
    """A variant added after the item and then deleted gives no notice.
    Source: decision S258 section 4 test 6 (deleted rows filtered out)."""
    base = _issue(site)
    variant = _variant(site, base, 'Recalled', deleted=True)
    item, item_time = _add_item(site, base)
    _created_after(variant, item_time)

    assert COLLECTION_NOTICE not in _collection_page(client, site)
    assert ITEM_NOTICE not in _get(client, _item_url(site, item))


def test_only_the_owner_sees_the_notice(client, site):
    """A visitor of the public collection sees no variants notice on
    either page, while the owner sees both.
    Source: decision S258 section 2 (owner only) and section 4 test 7."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    item, item_time = _add_item(site, base)
    _created_after(variant, item_time)

    client.force_login(site.visitor)
    assert COLLECTION_NOTICE not in _collection_page(client, site)
    page = _get(client, _item_url(site, item))
    assert ITEM_NOTICE not in page
    assert ITEM_HINT not in page

    client.force_login(site.owner)
    assert COLLECTION_NOTICE in _collection_page(client, site)
    assert ITEM_NOTICE in _get(client, _item_url(site, item))


def _save(client, site, item, issue):
    """Saves the Edit form of the item with the issue chosen."""
    response = client.post(_item_url(site, item, 'edit_item'),
                           {'issue': issue.id, 'notes': 'Some notes',
                            'own': 'False', 'submit': 'Submit'})
    assert response.status_code == 302
    item.refresh_from_db()
    assert item.issue == issue


def test_saving_the_item_with_its_issue_ends_the_notice(client, site):
    """The owner saves the Edit form with the issue unchanged, after the
    variant was added: both notices are gone.
    Source: decision S258 section 2 (clearing) and section 4 test 8."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    item, item_time = _add_item(site, base)
    added = _created_after(variant, item_time)
    assert COLLECTION_NOTICE in _collection_page(client, site)
    assert ITEM_NOTICE in _get(client, _item_url(site, item))

    _clock_past(added)
    _save(client, site, item, base)
    assert COLLECTION_NOTICE not in _collection_page(client, site)
    assert ITEM_NOTICE not in _get(client, _item_url(site, item))


def test_moving_the_item_to_the_new_variant_ends_the_notice(client, site):
    """The owner moves the item to one of two new variants with the Issue
    list of the Edit form: both notices are gone, the other new variant
    included.
    Source: decision S258 section 2 (clearing) and section 4 test 9."""
    base = _issue(site)
    chosen = _variant(site, base, 'Newsstand')
    other = _variant(site, base, 'Direct')
    item, item_time = _add_item(site, base)
    added = _created_after(chosen, item_time)
    _created_at(other, added)
    assert COLLECTION_NOTICE in _collection_page(client, site)

    _clock_past(added)
    _save(client, site, item, chosen)
    assert COLLECTION_NOTICE not in _collection_page(client, site)
    page = _get(client, _item_url(site, item))
    assert ITEM_NOTICE not in page
    assert 'href="%s"' % other.get_absolute_url() not in page


def _count(client, url):
    """The page at the address and the number of its queries."""
    with CaptureQueriesContext(connection) as queries:
        page = _get(client, url)
    return page, len(queries)


def test_collection_notice_queries_do_not_grow_with_the_items(client,
                                                              site):
    """The collection page sends as many queries when one of its five
    items has a new variant as when all five have one; a first request
    fills the caches and is not compared.
    Source: decision S258 section 2 (queries) and section 4 test 10."""
    pairs = []
    for number in range(1, 6):
        base = _issue(site, number=str(number))
        pairs.append((base, _variant(site, base, 'Newsstand')))
    times = [_add_item(site, base) for base, variant in pairs]
    last = max(item_time for item, item_time in times)
    url = reverse('view_collection',
                  kwargs={'collection_id': site.collection.id})
    _get(client, url)

    counts = []
    for new in (1, 5):
        for base, variant in pairs[:new]:
            _created_after(variant, last)
        page, count = _count(client, url)
        notice = _notice(page, COLLECTION_NOTICE)
        listed = [item for item, item_time in times
                  if 'href="%s"' % _item_url(site, item) in notice]
        assert len(listed) == new
        counts.append(count)
    assert counts[0] == counts[1], counts


def test_item_notice_queries_do_not_grow_with_the_variants(client, site):
    """The item page sends as many queries for one new variant as for
    three; a first request fills the caches and is not compared.
    Source: decision S258 section 2 (queries) and section 4 test 10."""
    base = _issue(site)
    variants = [_variant(site, base, 'Variant %d' % n) for n in range(3)]
    item, item_time = _add_item(site, base)
    url = _item_url(site, item)
    _get(client, url)

    counts = []
    for new in (1, 3):
        for variant in variants[:new]:
            _created_after(variant, item_time)
        page, count = _count(client, url)
        notice = _notice(page, ITEM_NOTICE)
        linked = [variant for variant in variants
                  if 'href="%s"' % variant.get_absolute_url() in notice]
        assert len(linked) == new
        counts.append(count)
    assert counts[0] == counts[1], counts


def test_item_notice_lists_the_variants_by_sort_code(client, site):
    """The item page lists the new variants in the order of their sort
    codes, also when one of them is in another series whose name sorts
    first; the series order of the issue lists would put it first.
    Source: CollectionItem.new_variants, order_by('sort_code', 'id'),
    unique as the maintainer asks (regole-maintainer D4)."""
    base = _issue(site)
    same_series = _variant(site, base, 'Newsstand')
    other_series = Series.objects.create(
      name='Another Series', sort_name='Another Series', year_began=1990,
      country=site.series.country, language=site.series.language,
      publisher=site.series.publisher, is_comics_publication=True,
      publication_dates='1990')
    in_other_series = Issue.objects.create(
      number=base.number, series=other_series,
      sort_code=same_series.sort_code + 10, publication_date='1990',
      key_date='1990-01-00', variant_of=base, variant_name='Direct')
    item, item_time = _add_item(site, base)
    added = _created_after(in_other_series, item_time)
    _created_at(same_series, added)

    notice = _notice(_get(client, _item_url(site, item)), ITEM_NOTICE)
    first = notice.index('href="%s"' % same_series.get_absolute_url())
    second = notice.index('href="%s"' % in_other_series.get_absolute_url())
    assert first < second


def test_item_notice_queries_do_not_grow_with_unnamed_variants(client,
                                                               site):
    """The item page sends as many queries for one new unnamed variant
    as for three; the name of an unnamed variant reads its base issue
    ("[unnamed variant]"). A first request fills the caches and is not
    compared.
    Source: decision S258 section 2 (queries) and section 4 test 10."""
    base = _issue(site)
    variants = [_variant(site, base, '') for _ in range(3)]
    item, item_time = _add_item(site, base)
    url = _item_url(site, item)
    _get(client, url)

    counts = []
    for new in (1, 3):
        for variant in variants[:new]:
            _created_after(variant, item_time)
        page, count = _count(client, url)
        notice = _notice(page, ITEM_NOTICE)
        assert notice.count('[unnamed variant]') == new
        counts.append(count)
    assert counts[0] == counts[1], counts


def test_an_invalid_save_keeps_the_notice(client, site):
    """The owner sends the Edit form with an issue that is not the base
    issue or one of its variants: the form is refused, and both notices
    stay, as only a valid save ends them.
    Source: decision S258 section 2 (clearing: "on a valid save")."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    stranger = _issue(site, number='2')
    item, item_time = _add_item(site, base)
    added = _created_after(variant, item_time)

    _clock_past(added)
    response = client.post(_item_url(site, item, 'edit_item'),
                           {'issue': stranger.id, 'notes': 'Some notes',
                            'own': 'False', 'submit': 'Submit'})
    assert response.status_code == 200
    item.refresh_from_db()
    assert item.issue == base
    assert COLLECTION_NOTICE in _collection_page(client, site)
    notice = _notice(_get(client, _item_url(site, item)), ITEM_NOTICE)
    assert 'href="%s"' % variant.get_absolute_url() in notice


def test_opening_the_edit_form_keeps_the_notice(client, site):
    """The owner opens the Edit form, as a page and as the dialog of the
    item page, and saves nothing: both notices stay.
    Source: decision S258 section 2 (clearing: "Nothing else resets
    it")."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    item, item_time = _add_item(site, base)
    added = _created_after(variant, item_time)

    _clock_past(added)
    edit_url = _item_url(site, item, 'edit_item')
    _get(client, edit_url)
    assert client.get(edit_url, HTTP_HX_REQUEST='true').status_code == 200
    assert COLLECTION_NOTICE in _collection_page(client, site)
    notice = _notice(_get(client, _item_url(site, item)), ITEM_NOTICE)
    assert 'href="%s"' % variant.get_absolute_url() in notice


def test_item_notice_lists_the_variants_of_a_series_in_issue_order(
      client, site):
    """In one series the item page lists the new variants in the order
    of the series' issues (their sort codes), not in the order they were
    entered: the later entered variant that comes first in the series is
    listed first, as in the Issue list of the Edit form.
    Source: regole-maintainer D4 (a unique order) and D5 (like cases
    alike: the issue order of the series and of the Edit form)."""
    base = _issue(site)
    site.sort_codes[0] += 5
    entered_first = _variant(site, base, 'Newsstand')
    entered_later = Issue.objects.create(
      number=base.number, series=site.series,
      sort_code=entered_first.sort_code - 2, publication_date='1990',
      key_date='1990-01-00', variant_of=base, variant_name='Direct')
    assert entered_first.id < entered_later.id
    item, item_time = _add_item(site, base)
    added = _created_after(entered_first, item_time)
    _created_at(entered_later, added)

    notice = _notice(_get(client, _item_url(site, item)), ITEM_NOTICE)
    first = notice.index('href="%s"' % entered_later.get_absolute_url())
    second = notice.index('href="%s"' % entered_first.get_absolute_url())
    assert first < second


def _code(issue, number_type, number, deleted=False):
    """Gives the issue a publisher code number."""
    PublisherCodeNumber.objects.create(issue=issue, number_type=number_type,
                                       number=number, deleted=deleted)


def test_the_notices_name_the_one_live_publisher_code(client, site):
    """The names in both notices carry the issue's publisher code when it
    has one live code of that type, as issue names do on the site; a
    deleted code and a code of another type are not counted or shown.
    Source: decision S258 section 2 (the notices name the issues by
    their full names), regole-maintainer D3 (deleted rows filtered
    out)."""
    publisher_code = CodeNumberType.objects.get_or_create(
      pk=1, defaults={'name': 'Publisher code'})[0]
    other_type = CodeNumberType.objects.create(name='Another code type')
    base = _issue(site)
    _code(base, publisher_code, 'TP-101')
    _code(base, publisher_code, 'TP-OLD-1', deleted=True)
    variant = _variant(site, base, 'Newsstand')
    _code(variant, publisher_code, 'TP-102')
    _code(variant, publisher_code, 'TP-OLD-2', deleted=True)
    _code(variant, other_type, 'XX-9')
    item, item_time = _add_item(site, base)
    _created_after(variant, item_time)

    notice = _notice(_collection_page(client, site), COLLECTION_NOTICE)
    assert '#1 (TP-101)</a>' in notice
    notice = _notice(_get(client, _item_url(site, item)), ITEM_NOTICE)
    assert '#1 [Newsstand] (TP-102)</a>' in notice
    assert 'TP-OLD' not in notice
    assert 'XX-9' not in notice


def test_collection_notice_queries_do_not_grow_with_unnamed_variants(
      client, site):
    """The collection page sends as many queries when one of its five
    items on unnamed variants has a new sibling as when all five have
    one; the name of an unnamed variant reads its base issue ("[unnamed
    variant]"). A first request fills the caches and is not compared.
    Source: decision S258 section 2 (queries) and section 4 test 10."""
    trios = []
    for number in range(1, 6):
        base = _issue(site, number=str(number))
        trios.append((_variant(site, base, ''),
                      _variant(site, base, 'Newsstand')))
    times = [_add_item(site, unnamed) for unnamed, sibling in trios]
    last = max(item_time for item, item_time in times)
    url = reverse('view_collection',
                  kwargs={'collection_id': site.collection.id})
    _get(client, url)

    counts = []
    for new in (1, 5):
        for unnamed, sibling in trios[:new]:
            _created_after(sibling, last)
        page, count = _count(client, url)
        notice = _notice(page, COLLECTION_NOTICE)
        assert notice.count('[unnamed variant]') == new
        counts.append(count)
    assert counts[0] == counts[1], counts


def _hidden_inputs(page):
    """The hidden inputs of the Edit form in the page, by name, as the
    browser sends them back with the form."""
    return {name: html.unescape(value) for name, value in re.findall(
      r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page)}


def _open_edit_form(client, site, item, dialog):
    """Opens the Edit form of the item, as a page or as the dialog of the
    item page; returns its address and the hidden inputs it holds."""
    edit_url = _item_url(site, item, 'edit_item')
    headers = {'HTTP_HX_REQUEST': 'true'} if dialog else {}
    response = client.get(edit_url, **headers)
    assert response.status_code == 200
    return edit_url, _hidden_inputs(response.content.decode())


def _send_edit_form(client, edit_url, hidden, issue):
    """Sends the opened Edit form back with the issue kept, as the
    browser does: its hidden inputs with the fields."""
    data = dict(hidden, issue=issue.id, notes='Some notes', own='False',
                submit='Submit')
    response = client.post(edit_url, data)
    assert response.status_code == 302


@pytest.mark.parametrize('dialog', [False, True])
def test_a_variant_added_while_the_edit_form_is_open_stays_named(
      client, site, dialog):
    """The owner opens the Edit form; a variant is added to the GCD while
    the form is open; the owner then saves the form. The Issue list of
    the form did not offer that variant, so both notices still name it,
    and not the variant the form offered.
    Source: decision S258 section 2 (clearing: saving the dialog is the
    collector's "checked") and review comment r4995080776 on #1004."""
    base = _issue(site)
    offered = _variant(site, base, 'Newsstand')
    item, item_time = _add_item(site, base)
    _created_after(offered, item_time)
    edit_url, hidden = _open_edit_form(client, site, item, dialog)
    late = _variant(site, base, 'Direct')
    added = _created_after(late, timezone.now())

    _clock_past(added)
    _send_edit_form(client, edit_url, hidden, base)
    assert COLLECTION_NOTICE in _collection_page(client, site)
    notice = _notice(_get(client, _item_url(site, item)), ITEM_NOTICE)
    assert 'href="%s"' % late.get_absolute_url() in notice
    assert 'href="%s"' % offered.get_absolute_url() not in notice


@pytest.mark.parametrize('dialog', [False, True])
def test_saving_the_edit_form_opened_after_the_variant_ends_the_notice(
      client, site, dialog):
    """The owner opens the Edit form after the variant was added, and
    saves it as the browser sends it: both notices are gone.
    Source: decision S258 section 2 (clearing) and section 4 test 8."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    item, item_time = _add_item(site, base)
    added = _created_after(variant, item_time)

    _clock_past(added)
    edit_url, hidden = _open_edit_form(client, site, item, dialog)
    _send_edit_form(client, edit_url, hidden, base)
    assert COLLECTION_NOTICE not in _collection_page(client, site)
    assert ITEM_NOTICE not in _get(client, _item_url(site, item))
