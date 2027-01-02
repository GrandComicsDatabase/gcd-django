"""The filter "Variants Added Since" of a My Comics collection page shows
the issues that received a variant in the GCD on or after a date, with the
names of these variants; without a date the page names no variant.

Source: the maintainer on pull request #1004 (comment 8218313324): "showing
all added variants for all item by default is too much. Either make it on
user request or make it user optional, likely the first."; issue #193.
"""
import importlib
import re
from datetime import datetime, timedelta, timezone
from html import unescape
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.db.models.signals import post_init
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.stddata.models import Country, Language

DAY = '2026-10-12'
BEFORE = datetime(2026, 10, 11, 23, 59, 59, tzinfo=timezone.utc)
START = datetime(2026, 10, 12, tzinfo=timezone.utc)
LATER = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
VARIANTS = 'New variants:'


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


def _series(site, name):
    """A new series of the publisher."""
    return Series.objects.create(
      name=name, sort_name=name, year_began=1990, country=site.country,
      language=site.language, publisher=site.publisher,
      is_comics_publication=True, publication_dates='1990')


@pytest.fixture
def site(db, client):
    """On My Comics, the logged-in owner has a private collection; another
    collector can visit it once it is public. The series has no issues
    yet."""
    country = Country.objects.get_or_create(
      id=943, defaults={'code': 'v3', 'name': 'Testland V'})[0]
    language = Language.objects.get_or_create(
      id=943, defaults={'code': 'v3', 'name': 'Testish V'})[0]
    site = SimpleNamespace(
      country=country, language=language, sort_codes=[0],
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990))
    site.series = _series(site, 'Test Series')
    scale = ConditionGradeScale.objects.create(name='Some Scale')
    for name in ('owner', 'visitor'):
        user = User.objects.create_user('some.' + name)
        Indexer.objects.create(user=user, country=country)
        Collector.objects.create_collector(user, grade_system=scale,
                                           default_language=language)
        setattr(site, name, user)
    site.collection = Collection.objects.create(
      collector=site.owner.collector, name='Some Collection', own_used=True)
    client.force_login(site.owner)
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield site
    _reload_urls()


def _issue(site, number='1', created=BEFORE, **kwargs):
    """A new issue with the next free sort code, in the GCD since the
    time created."""
    site.sort_codes[0] += 1
    values = {'series': site.series, 'sort_code': site.sort_codes[0],
              'publication_date': '1990', 'key_date': '1990-01-00'}
    values.update(kwargs)
    issue = Issue.objects.create(number=number, **values)
    _created(issue, created)
    return issue


def _variant(site, base, name, created=LATER, **kwargs):
    """A new variant of the base issue, in the GCD since the time
    created."""
    return _issue(site, number=base.number, created=created,
                  variant_of=base, variant_name=name, **kwargs)


def _created(issue, moment):
    """Sets the time the issue was added to the GCD."""
    Issue.objects.filter(id=issue.id).update(created=moment)


def _item(site, issue):
    """Adds the issue to the collection."""
    item = CollectionItem.objects.create(issue=issue)
    item.collections.add(site.collection)
    return item


def _url(site, view='view_collection', **query):
    """The address of a view of the collection."""
    return reverse(view, kwargs={'collection_id': site.collection.id},
                   query=query or None)


def _item_url(site, item):
    """The address of the item page, without a query."""
    return reverse('view_item', kwargs={'item_id': item.id,
                                        'collection_id': site.collection.id})


def _get(client, url, **kwargs):
    """The page at the address, which must open."""
    response = client.get(url, **kwargs)
    assert response.status_code == 200
    return response.content.decode()


def _since(client, site, date=DAY, **query):
    """The collection page with the date in the filter."""
    return _get(client, _url(site, variants_since=date, **query))


def _shown(page, site, items):
    """Those of the items that have a cover card on the page."""
    return [item for item in items if 'href="%s' % _item_url(site, item)
            in page]


def _named(page, site, item):
    """The variants that the card of the item names under the name of its
    issue: their addresses and texts, in order."""
    card = page[page.rindex('href="%s' % _item_url(site, item)):]
    card = card[:card.index('</div>')]
    if VARIANTS not in card:
        return []
    return re.findall(r'<a href="([^"]*)">([^<]*)</a>',
                      card[card.index(VARIANTS):])


def _links(*variants):
    """What _named gives for these variants and their texts."""
    return [(variant.get_absolute_url(), text) for variant, text in variants]


def test_without_a_date_the_page_names_no_variant(client, site):
    """The collection page as it opens shows all the items and names no
    new variant; the filters have an empty text field, below Publication
    Date, that says how to write the date.
    Source: the maintainer, "showing all added variants for all item by
    default is too much", and "the date selector doesn't work for me. ...
    On firefox" (comment 8230358040): the page asks for no calendar of
    the browser. It asks for no list of the dates typed before either: in
    Firefox that list covers Submit, and the first click only closes it."""
    base = _issue(site)
    items = [_item(site, base), _item(site, _issue(site, number='2'))]
    _variant(site, base, 'Newsstand',
             created=datetime.now(timezone.utc) + timedelta(minutes=1))

    for url in (_url(site), _url(site, variants_since='')):
        page = _get(client, url)
        assert _shown(page, site, items) == items
        assert VARIANTS not in page
        assert 'Newsstand' not in page
        assert page.index('Publication Date') < page.index(
          'Variants Added Since')
        field = re.search(r'<input[^>]*name="variants_since"[^>]*>', page)
        assert 'type="text"' in field.group()
        assert 'autocomplete="off"' in field.group()
        hint = re.search(r'aria-describedby="([^"]*)"', field.group())
        assert re.search(r'id="%s"[^>]*>YYYY-MM-DD<' % hint.group(1), page)
        assert not re.search(r'value="[^"]', field.group())


def test_the_item_page_names_no_new_variant(client, site):
    """The item page names no new variant, for the owner too.
    Source: the maintainer, "make it on user request"."""
    base = _issue(site)
    item = _item(site, base)
    _variant(site, base, 'Newsstand',
             created=datetime.now(timezone.utc) + timedelta(minutes=1))

    page = _get(client, _item_url(site, item))
    assert 'Newsstand' not in page


def test_a_date_shows_the_issues_with_a_variant_since_then(client, site):
    """With a date the page shows the item whose issue received a variant
    since then, and names the variant with a link to its issue page; an
    item without such a variant is not shown. The field keeps the date.
    Source: issue #193, on request as the maintainer asks."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    old = _issue(site, number='2')
    _variant(site, old, 'Direct', created=BEFORE)
    item = _item(site, base)
    others = [_item(site, old), _item(site, _issue(site, number='3'))]

    page = _since(client, site)
    assert _shown(page, site, [item] + others) == [item]
    assert _named(page, site, item) == _links((variant, '#1 [Newsstand]'))
    field = re.search(r'<input[^>]*name="variants_since"[^>]*>', page)
    assert 'value="%s"' % DAY in field.group()


def test_the_day_itself_counts(client, site):
    """A variant added at the start of the day of the filter counts, one
    added in the last second of the day before does not.
    Source: the label "Variants Added Since", a day included."""
    base = _issue(site)
    _variant(site, base, 'Day Before', created=BEFORE)
    item = _item(site, base)
    assert _shown(_since(client, site), site, [item]) == []

    first = _variant(site, base, 'First Second', created=START)
    assert _named(_since(client, site), site, item) == _links(
      (first, '#1 [First Second]'))


def test_an_item_on_a_variant_shows_its_new_siblings(client, site):
    """An item on a variant is shown for another variant of the same base
    issue, which its card names; its own issue is not named.
    Source: issue #193: the copy can be any variant of the base issue."""
    base = _issue(site)
    own = _variant(site, base, 'Newsstand')
    sibling = _variant(site, base, 'Direct')
    item = _item(site, own)

    assert _named(_since(client, site), site, item) == _links(
      (sibling, '#1 [Direct]'))


def test_the_items_own_issue_is_no_new_variant(client, site):
    """An item on a variant added since the date, with no other variant
    added since then, is not shown: its collector has that variant."""
    base = _issue(site)
    item = _item(site, _variant(site, base, 'Newsstand'))
    _variant(site, base, 'Direct', created=BEFORE)

    assert _shown(_since(client, site), site, [item]) == []


def test_a_variant_in_the_collection_is_not_named(client, site):
    """A variant that another item of the collection holds shows no item
    and is not named; one that only another collection of the owner holds
    is.
    Source: issue #193: the collector looks for the variants that may be
    the copy at hand, and one in the collection is already chosen."""
    base = _issue(site)
    held = _variant(site, base, 'Newsstand')
    items = [_item(site, base), _item(site, held)]
    assert _shown(_since(client, site), site, items) == []

    new = _variant(site, base, 'Direct')
    page = _since(client, site)
    assert _shown(page, site, items) == items
    for item in items:
        assert _named(page, site, item) == _links((new, '#1 [Direct]'))

    items[1].collections.set(
      [site.owner.collector.default_have_collection])
    page = _since(client, site)
    assert _shown(page, site, items) == items[:1]
    assert _named(page, site, items[0]) == _links(
      (held, '#1 [Newsstand]'), (new, '#1 [Direct]'))


def test_a_variant_in_another_series_shows_its_series(client, site):
    """Two variants with the same number and name in two series have two
    texts: the one kept in another series than its base issue starts with
    the name of its series, as in the list of the edit page of an item.
    Source: the variants of one issue must be told apart (the same list
    on the edit page)."""
    base = _issue(site)
    near = _variant(site, base, 'Newsstand')
    far = _variant(site, base, 'Newsstand',
                   series=_series(site, 'Another Series'))
    item = _item(site, base)

    assert _named(_since(client, site), site, item) == _links(
      (near, '#1 [Newsstand]'), (far, 'Another Series #1 [Newsstand]'))


def test_a_deleted_variant_does_not_count(client, site):
    """A variant added since the date and then deleted shows no item, and
    is not named beside a live one.
    Source: the maintainer on #1112, "filter for deleted=False in all
    relevant places"."""
    base = _issue(site)
    _variant(site, base, 'Recalled', deleted=True)
    item = _item(site, base)
    assert _shown(_since(client, site), site, [item]) == []

    live = _variant(site, base, 'Newsstand')
    assert _named(_since(client, site), site, item) == _links(
      (live, '#1 [Newsstand]'))


def test_the_variants_come_in_issue_order(client, site):
    """A card names the variants by their sort codes, not in the order
    they were entered, also when one is in another series whose name
    sorts first.
    Source: the order of the variants on the issue page and D4 of the
    maintainer's rules (a unique order)."""
    base = _issue(site)
    last = _variant(site, base, 'Entered First', sort_code=30)
    middle = _variant(site, base, 'Another Series', sort_code=20,
                      series=_series(site, 'Another Series'))
    first = _variant(site, base, 'Entered Last', sort_code=10)
    item = _item(site, base)

    assert _named(_since(client, site), site, item) == _links(
      (first, '#1 [Entered Last]'),
      (middle, 'Another Series #1 [Another Series]'),
      (last, '#1 [Entered First]'))


def test_markup_in_a_variant_name_is_shown_as_text(client, site):
    """A variant name typed by an editor is escaped on the card."""
    base = _issue(site)
    _variant(site, base, '<b>Bold</b> & Co')
    _item(site, base)

    page = _since(client, site)
    assert '#1 [&lt;b&gt;Bold&lt;/b&gt; &amp; Co]</a>' in page
    assert '<b>Bold</b>' not in page


@pytest.mark.parametrize('reader', [None, 'visitor'])
def test_readers_of_a_public_collection_have_the_filter(client, site,
                                                        reader):
    """A visitor of a public collection, logged in or not, filters by the
    date as the owner does: the filter reads the catalog only."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    items = [_item(site, base), _item(site, _issue(site, number='2'))]
    Collection.objects.filter(id=site.collection.id).update(public=True)
    client.logout()
    if reader:
        client.force_login(getattr(site, reader))

    assert VARIANTS not in _get(client, _url(site))
    page = _since(client, site)
    assert _shown(page, site, items) == items[:1]
    assert _named(page, site, items[0]) == _links(
      (variant, '#1 [Newsstand]'))


def test_the_secret_link_keeps_its_key_with_a_date(client, site):
    """A reader with the secret link filters by the date; the links to
    the items, the other pages and the filter form keep the key."""
    items = []
    for number in ('1', '2'):
        base = _issue(site, number=number)
        _variant(site, base, 'Newsstand')
        items.append(_item(site, base))
    Collection.objects.filter(id=site.collection.id).update(
      share_key='some-key')
    Indexer.objects.filter(user=site.visitor).update(items_per_page=1)
    client.force_login(site.visitor)

    page = _since(client, site, key='some-key')
    assert _shown(page, site, items) == items[:1]
    link, = set(re.findall(r'href="%s\?([^"]*)"' % _item_url(site, items[0]),
                           page))
    assert parse_qs(unescape(link)) == {'key': ['some-key'],
                                        'variants_since': [DAY]}
    assert '<input type="hidden" name="key" value="some-key">' in page
    links = re.findall(r'href="([^"]*page=2[^"]*)"', page)
    assert links
    for link in links:
        assert 'key=some-key' in link and 'variants_since=' + DAY in link

    page = client.get('%s?key=some-key&variants_since=%s' % (
      _item_url(site, items[1]), DAY)).content.decode()
    back, = re.findall(r'href="%s\?([^"]*)"' % _url(site), page)
    assert parse_qs(unescape(back)) == {
      'key': ['some-key'], 'variants_since': [DAY], 'page': ['2']}


def test_the_date_goes_with_the_other_filters_and_pages(client, site):
    """The date and the other filters hold together, and the links to the
    next page keep the date."""
    other = _series(site, 'Zebra Series')
    items = []
    for number, series, own in (('1', site.series, True),
                                ('2', site.series, False),
                                ('3', other, True)):
        base = _issue(site, number=number, series=series)
        _variant(site, base, 'Newsstand', series=series)
        items.append(_item(site, base))
        CollectionItem.objects.filter(id=items[-1].id).update(own=own)
    items.append(_item(site, _issue(site, number='4')))

    assert _shown(_since(client, site), site, items) == items[:3]
    for query, expected in (
      ({'series': site.series.id}, items[:2]),
      ({'publisher': site.publisher.id}, items[:3]),
      ({'own': 'True'}, [items[0], items[2]]),
      ({'own': 'True', 'series': other.id}, [items[2]])):
        assert _shown(_since(client, site, **query), site,
                      items) == expected

    Indexer.objects.filter(user=site.owner).update(items_per_page=1)
    page = _since(client, site)
    assert _shown(page, site, items) == items[:1]
    links = re.findall(r'href="([^"]*page=2[^"]*)"', page)
    assert links
    assert all('variants_since=' + DAY in link for link in links)
    page = _since(client, site, page=2)
    assert _shown(page, site, items) == [items[1]]
    assert len(_named(page, site, items[1])) == 1


@pytest.mark.parametrize('blanks', ['  %s', '%s  ', ' %s '])
def test_blanks_around_the_date_do_not_count(client, site, blanks):
    """A date typed or pasted with blanks around it finds the same items
    as the date alone."""
    base = _issue(site)
    variant = _variant(site, base, 'Newsstand')
    items = [_item(site, base), _item(site, _issue(site, number='2'))]

    page = _since(client, site, date=blanks % DAY)
    assert _shown(page, site, items) == items[:1]
    assert _named(page, site, items[0]) == _links(
      (variant, '#1 [Newsstand]'))


@pytest.mark.parametrize('date', [
  'abc', '2026-06-31', '2026-10', '10/01/2026', '10/01/26', 'Oct 1 2026'])
def test_a_wrong_date_gives_an_error_and_the_whole_list(client, site, date):
    """A value that is no date (a word, 31 June, a month without a day) is
    reported at the field, which keeps what was typed, and the page shows
    the whole collection, as with the other filters. So is a date in a form
    other than YYYY-MM-DD: 10/01/2026 is 1 October for one reader and 10
    January for another."""
    base = _issue(site)
    _variant(site, base, 'Newsstand')
    items = [_item(site, base), _item(site, _issue(site, number='2'))]

    page = _since(client, site, date=date)
    assert 'Enter a valid date.' in page
    field = re.search(r'<input[^>]*name="variants_since"[^>]*>', page)
    assert 'value="%s"' % date in field.group()
    assert _shown(page, site, items) == items
    assert VARIANTS not in page


def test_a_translated_page_reads_the_same_form_of_date(client, site):
    """The page in German takes the date as YYYY-MM-DD too, and no German
    form of it, which the field does not show."""
    base = _issue(site)
    _variant(site, base, 'Newsstand')
    items = [_item(site, base), _item(site, _issue(site, number='2'))]

    page = _since(client, site, lang='de')
    assert _shown(page, site, items) == items[:1]
    page = _since(client, site, date='12.10.2026', lang='de')
    assert _shown(page, site, items) == items


def test_edit_shown_items_changes_only_the_items_shown(client, site):
    """Edit Shown Items of a page with a date opens its form for the items
    shown, saves only these, and comes back to the same page."""
    base = _issue(site)
    _variant(site, base, 'Newsstand')
    shown = _item(site, base)
    other = _item(site, _issue(site, number='2'))
    page = _since(client, site)
    url = _url(site, view='edit_collection_items')
    link = unescape(re.search(r'hx-get="(%s[^"]*)"' % url, page).group(1))

    for headers in ({}, {'HX-Request': 'true'}):
        assert 'edit the selected 1 items' in _get(client, link,
                                                   headers=headers)
    response = client.post(link, {'notes': 'Checked', 'submit': 'Submit'})
    assert response.status_code == 302
    shown.refresh_from_db()
    other.refresh_from_db()
    assert (shown.notes, other.notes) == ('Checked', '')
    page = _get(client, response.url)
    assert _shown(page, site, [shown, other]) == [shown]


@pytest.mark.parametrize('action', ['move', 'delete'])
def test_move_and_remove_selected_keep_the_date(client, site, action):
    """Move Selected and Remove Selected of a page with a date act on the
    ticked item and come back to the page with the date."""
    items = []
    for number in ('1', '2'):
        base = _issue(site, number=number)
        _variant(site, base, 'Newsstand')
        items.append(_item(site, base))
    items.append(_item(site, _issue(site, number='3')))
    page = _since(client, site)
    url = _url(site, view='move_or_delete_items')
    link = re.search(r'hx-get="(%s[^"]*)"' % url, page).group(1)
    data = {'action': action, 'items': items[0].id}
    dialog = _get(client, '%s&%s' % (unescape(link), urlencode(data)),
                  headers={'HX-Request': 'true'})
    target = re.search(r'action="(%s[^"]*)"' % url, dialog).group(1)
    data['collection'] = site.owner.collector.default_have_collection.id

    response = client.post(unescape(target), data)
    assert response.status_code == 302
    page = _get(client, response.url)
    assert _shown(page, site, items) == [items[1]]
    assert len(_named(page, site, items[1])) == 1


def _count(client, url):
    """The page at the address and the number of its queries."""
    with CaptureQueriesContext(connection) as queries:
        page = _get(client, url)
    return page, len(queries)


def test_the_plain_page_has_no_query_for_the_variants(client, site):
    """Without a date the page sends the same queries whether its issues
    have variants or not, and none that looks for variants."""
    bases = [_issue(site, number=str(number)) for number in range(1, 4)]
    for base in bases:
        _item(site, base)
    _get(client, _url(site))
    before = _count(client, _url(site))[1]
    for base in bases:
        _variant(site, base, 'Newsstand')
    with CaptureQueriesContext(connection) as queries:
        _get(client, _url(site))
    assert len(queries) == before
    assert not [query['sql'] for query in queries
                if re.search(r'variant_of_id` (=|IN)', query['sql'])]


@pytest.mark.parametrize('name', ['Newsstand', ''],
                         ids=['named', 'unnamed'])
def test_the_queries_of_a_date_are_the_same_whatever_it_finds(
  client, site, name):
    """A date adds two queries to those of the same page without a date:
    the variants of the issues, and the variants of the base issues of the
    items on variants. The page itself loads these base issues, with a
    date or not (#1312). The number stays the same for one variant of each
    issue and for three; the name of an unnamed variant reads its base
    issue ("[unnamed variant]")."""
    bases = [_issue(site, number=str(number)) for number in range(1, 5)]
    items = [_item(site, base) for base in bases[:2]]
    items += [_item(site, _variant(site, base, 'Own', created=BEFORE))
              for base in bases[2:]]
    urls = (_url(site), _url(site, variants_since=DAY))
    text = '[%s]' % (name or 'unnamed variant')
    for new in (1, 3):
        while Issue.objects.filter(variant_name=name,
                                   variant_of=bases[0]).count() < new:
            for base in bases:
                _variant(site, base, name)
        for url in urls:
            _get(client, url)
        plain = _count(client, urls[0])[1]
        page, count = _count(client, urls[1])
        assert _shown(page, site, items) == items
        for item in items:
            assert [text in label for _, label in _named(
              page, site, item)] == [True] * new
        assert count == plain + 2


def test_the_queries_do_not_grow_with_the_items(client, site):
    """The variants of five items take as many queries as those of one;
    the cards themselves send their own queries, with a date or not."""
    def added():
        """How many queries the date adds to the plain page."""
        return _count(client, _url(site, variants_since=DAY))[1] - \
            _count(client, _url(site))[1]

    counts = []
    for number in range(1, 6):
        base = _issue(site, number=str(number))
        _variant(site, base, 'Newsstand')
        _item(site, base)
        _get(client, _url(site, variants_since=DAY))
        counts.append(added())
    assert counts == [1] * 5


def _new_variants_made(client, url):
    """The page at the address and the ids of the variants since the day
    that were read from the database to show it."""
    made = []

    def note_variant(sender, instance, **kwargs):
        """Notes each issue made that is a variant since the day."""
        if instance.variant_of_id and instance.created >= START:
            made.append(instance.id)

    post_init.connect(note_variant, sender=Issue)
    try:
        page = _get(client, url)
    finally:
        post_init.disconnect(note_variant, sender=Issue)
    return page, made


def test_only_the_variants_of_the_page_are_loaded(client, site):
    """A date finds four items, two on a base issue and two on a variant.
    A page of one item reads only the new variant that its card names; a
    page of two items, set with per_page in the address, reads two.
    Source: a page opens within 1 second, and it shows one page of the
    items."""
    Indexer.objects.filter(user=site.owner).update(items_per_page=1)
    bases = [_issue(site, number=str(number)) for number in range(1, 5)]
    items = [_item(site, base) for base in bases[:2]]
    items += [_item(site, _variant(site, base, 'Own', created=BEFORE))
              for base in bases[2:]]
    new = [_variant(site, base, 'Newsstand') for base in bases]

    for query, shown in (({'page': 1}, [0]), ({'page': 3}, [2]),
                         ({'page': 2, 'per_page': 2}, [2, 3])):
        page, made = _new_variants_made(
          client, _url(site, variants_since=DAY, **query))
        assert _shown(page, site, items) == [items[i] for i in shown]
        for i in shown:
            assert _named(page, site, items[i]) == _links(
              (new[i], '#%s [Newsstand]' % bases[i].number))
        assert sorted(made) == [new[i].id for i in shown]
