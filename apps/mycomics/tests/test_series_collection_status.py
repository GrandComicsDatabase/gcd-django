"""Collection Status on the series page of my.comics.org."""
import importlib
import re

import polib
import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches, reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.mycomics.templatetags.collecting import collection_status
from apps.stddata.models import Country, Language

TITLE = 'Collection Status'

OWNED, WANTED, BOTH, LISTED, ABSENT = (
  'bg-green-600', 'bg-red-400', 'bg-yellow-400', 'bg-indigo-200', '')

# The color of an issue and its items, oldest first: whose collection
# holds the item ('have' and 'want' of the reader, 'other' of another
# collector) and the "own" answer of the item (None: no answer).
CASES = (
  (ABSENT, ()),
  (OWNED, (('have', True),)),
  (WANTED, (('want', False),)),
  (LISTED, (('have', None),)),
  (BOTH, (('have', True), ('want', False))),
  (ABSENT, (('other', True),)),
  # with one answer among the items, the oldest item gives the color
  (LISTED, (('have', None), ('have', True))),
  (OWNED, (('have', True), ('have', None))),
  (WANTED, (('want', False), ('want', False))),
  # one item in two collections of the reader counts once
  (OWNED, (('have want', True),)),
  (OWNED, (('have', True), ('other', False))),
  (BOTH, (('have', None), ('have', True), ('want', False))),
)


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def mycomics_site():
    """All the pages of My Comics exist only with MYCOMICS = True."""
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield
    _reload_urls()


def _collector(name, country, language):
    """A user with an indexer account and the two default collections."""
    user = User.objects.create_user(name)
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
      user, default_language=language,
      grade_system=ConditionGradeScale.objects.create(
        name='Scale of %s' % name))
    return user


def _series(name, issue_count, country, language, publisher):
    """A comics series with `issue_count` issues numbered from 1."""
    series = Series.objects.create(
      name=name, sort_name=name, year_began=1990, country=country,
      language=language, publisher=publisher, is_comics_publication=True,
      publication_dates='1990')
    Issue.objects.bulk_create(
      Issue(series=series, number=str(number), sort_code=number)
      for number in range(1, issue_count + 1))
    return series


@pytest.fixture
def site(db, client, mycomics_site):
    """
    The logged-in reader, a series of 2 issues and one of 12.

    The 12 issues are the cases of CASES in their order, and the last
    one has a publisher code. In the short series the reader owns the
    second issue.
    """
    country = Country.objects.get_or_create(
      id=933, defaults={'code': 'n3', 'name': 'Testland S'})[0]
    language = Language.objects.get_or_create(
      id=933, defaults={'code': 'n3', 'name': 'Testish S'})[0]
    publisher = Publisher.objects.create(
      name='Test Publisher', country=country, year_began=1990)
    reader = _collector('some.reader', country, language)
    other = _collector('some.collector', country, language)
    collections = {
      'have': reader.collector.default_have_collection,
      'want': reader.collector.default_want_collection,
      'other': other.collector.default_have_collection}
    small = _series('Short Series', 2, country, language, publisher)
    large = _series('Long Series', len(CASES), country, language, publisher)

    def add(issue, names, own):
        """Put one item of the issue in the collections with these names."""
        item = CollectionItem.objects.create(issue=issue, own=own)
        item.collections.add(*(collections[name] for name in names.split()))

    add(small.active_issues().get(number='2'), 'have', True)
    issues = list(large.active_issues().order_by('sort_code'))
    for issue, (color, items) in zip(issues, CASES):
        for names, own in items:
            add(issue, names, own)
    PublisherCodeNumber.objects.create(
      issue=issues[-1], number='Some Code',
      number_type=CodeNumberType.objects.get_or_create(
        pk=1, defaults={'name': 'Publisher code'})[0])
    client.force_login(reader)
    return {'reader': reader, 'small': small, 'large': large}


@pytest.fixture
def german_title(settings, tmp_path):
    """
    A German message file with a test translation of the title.

    A page asked with ?lang=de takes its texts from this file.
    """
    messages = polib.POFile()
    messages.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    messages.append(polib.POEntry(msgid=TITLE, msgstr='[de] ' + TITLE))
    folder = tmp_path / 'de' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    messages.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


def _collection_status(client, series):
    """
    Return the series page and the cells of its Collection Status grid.

    A cell is the color class, the address and the label of an issue.
    """
    response = client.get(reverse('show_series',
                                  kwargs={'series_id': series.id}))
    page = response.content.decode()
    grid = page[page.index('Collection Status'):
                page.index('name="index_status"')]
    return response, re.findall(
      r'<div class="border ([\w-]*) basis-24 text-center [^>]*>\s*'
      r'<a [^>]*href="([^"]*)">([^<]*)</a>', grid)


def test_collection_status_queries_do_not_grow_with_the_issues(client,
                                                               site):
    """
    Collection Status runs as many queries for 12 issues as for 2.

    The series page of my.comics.org colors each issue by the items in
    the collections of the reader and labels it with its number and its
    publisher code. One query reads the items of all the issues: queries
    for each issue would make a long series slow, and each request must
    stay within 1 s. The colors and the labels stay those of CASES.
    """
    _collection_status(client, site['small'])

    with CaptureQueriesContext(connection) as small_queries:
        _collection_status(client, site['small'])
    with CaptureQueriesContext(connection) as large_queries:
        response, cells = _collection_status(client, site['large'])

    issues = site['large'].active_issues().order_by('sort_code')
    labels = [str(number) for number in range(1, len(CASES))]
    labels.append('%d (Some Code)' % len(CASES))
    assert response.status_code == 200
    assert cells == [
      (color, reverse('show_issue', kwargs={'issue_id': issue.id}), label)
      for (color, items), issue, label in zip(CASES, issues, labels)]
    assert len(large_queries) == len(small_queries)


def test_collection_status_colors_an_issue_read_outside_the_page(site):
    """
    The collection_status filter colors an issue that no page prepared.

    The series page gives each of its issues the items of the reader.
    An issue from another read has no such items: the filter then reads
    them for that issue and gives the same color.
    """
    issues = site['large'].active_issues().order_by('sort_code')

    assert [collection_status(issue, site['reader']) for issue in issues] \
        == [color for color, items in CASES]


def test_collection_status_title_is_in_the_language_of_the_page(
        client, site, german_title):
    """
    The title of Collection Status is in the language of the page.

    The series page of my.comics.org shows the title above the grid to a
    reader who is logged in. In German the page takes it from the German
    message file, in English it stays as written.
    """
    address = reverse('show_series', kwargs={'series_id': site['small'].id})

    german = client.get(address + '?lang=de').content.decode()
    english = client.get(address).content.decode()

    assert '<h3 class="my-1"> [de] %s </h3>' % TITLE in german
    assert '<h3 class="my-1"> %s </h3>' % TITLE in english
