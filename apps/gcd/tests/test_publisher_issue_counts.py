"""
The stored numbers of issues of publishers, brands and printers.

They leave the variants out, so each page and table that prints one says
so.  They may be 0 for a record that is in use, so they do not decide
alone whether it can be deleted.
"""

import re

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils.html import strip_tags

from apps.gcd.models import (
    Brand, BrandGroup, BrandUse, IndiciaPublisher, Issue, Publisher, Series)
from apps.gcd.models.publisher import IndiciaPrinter, Printer
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (
    CTYPES, BrandGroupRevision, BrandRevision, Changeset,
    IndiciaPrinterRevision, IndiciaPublisherRevision, PrinterRevision,
    PublisherRevision)
from apps.stddata.models import Country, Language

NAME = 'Count Label Test'
WORDS = '(not counting variants)'
HEADER = 'Issues ' + WORDS


class _Records:
    """A record of each kind, all with one issue and its variant."""

    def __init__(self):
        """Add the records; each stored number is 1."""
        country = Country.objects.get_or_create(
            code='zz-count', defaults={'name': 'Countland'})[0]
        self.country = country
        named = {'name': NAME, 'year_began': 1965}
        self.publisher = Publisher.objects.create(
            country=country, issue_count=1, series_count=1, **named)
        self.indicia_publisher = IndiciaPublisher.objects.create(
            country=country, parent=self.publisher, issue_count=1, **named)
        self.brand_group = BrandGroup.objects.create(
            parent=self.publisher, issue_count=1, **named)
        self.brand = Brand.objects.create(issue_count=1, **named)
        self.brand.group.add(self.brand_group)
        BrandUse.objects.create(publisher=self.publisher, emblem=self.brand,
                                year_began=1965)
        self.printer = Printer.objects.create(
            country=country, issue_count=1, **named)
        self.indicia_printer = IndiciaPrinter.objects.create(
            country=country, parent=self.printer, issue_count=1, **named)
        self.series = Series.objects.create(
            name=NAME, sort_name=NAME, year_began=1965, country=country,
            language=Language.objects.get_or_create(
                code='zz', defaults={'name': 'Countish'})[0],
            publisher=self.publisher, is_comics_publication=True,
            has_gallery=False, issue_count=1)
        self.issue = self._issue()
        self.variant = self._issue(variant_of=self.issue)
        self.series.set_first_last_issues()

    def _issue(self, **kwargs):
        """Add an issue that uses all the records."""
        issue = Issue.objects.create(
            number='1', series=self.series, sort_code=Issue.objects.count(),
            key_date='1970-01-00', indicia_publisher=self.indicia_publisher,
            **kwargs)
        issue.brand_emblem.add(self.brand)
        issue.indicia_printer.add(self.indicia_printer)
        return issue


@pytest.fixture
def records(db):
    """The records of the tests; the search reads the database."""
    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    return _Records()


@pytest.fixture
def indexer(records):
    """An indexer who can reserve."""
    user = User.objects.create_user('count_indexer')
    Indexer.objects.create(user=user, country=records.country, imps=1)
    user.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    return user


def _approved_change(record, kind, revision_class, indexer):
    """Add the approved change that made `record`; return its revision."""
    changeset = Changeset.objects.create(
        state=states.APPROVED, indexer=indexer, change_type=CTYPES[kind])
    revision = revision_class.clone(record, changeset, fork=True)
    revision.source = record
    revision.save()
    return revision


def _page(client, url, **params):
    """Return the page at `url`."""
    response = client.get(url, params)
    assert response.status_code == 200
    return response.content.decode()


def _text(html):
    """Return the text of `html` as a browser shows it, on one line."""
    return ' '.join(strip_tags(html).replace('&nbsp;', ' ').split())


def _headers(html):
    """Return the texts of the column headers of `html`."""
    return [_text(header)
            for header in re.findall(r'<th\b.*?</th>', html, re.DOTALL)]


@pytest.mark.parametrize('kind', (
    'publisher', 'indicia_publisher', 'brand_group', 'brand', 'printer',
    'indicia_printer'))
def test_the_page_says_what_its_number_of_issues_counts(client, records,
                                                        kind):
    """The words follow the number of issues of the page of a record."""
    record = getattr(records, kind)

    text = _text(_page(client, record.get_absolute_url()))

    assert 'Number of Issues: 1 ' + WORDS in text


@pytest.mark.parametrize(('kind', 'revision_class'), (
    ('publisher', PublisherRevision),
    ('indicia_publisher', IndiciaPublisherRevision),
    ('brand_group', BrandGroupRevision), ('brand', BrandRevision),
    ('printer', PrinterRevision),
    ('indicia_printer', IndiciaPrinterRevision)))
def test_the_preview_says_what_its_number_of_issues_counts(
        client, records, indexer, kind, revision_class):
    """The preview of a change has the words of the page."""
    record = getattr(records, kind)
    _approved_change(record, kind, revision_class, indexer)
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, change_type=CTYPES[kind])
    revision = revision_class.clone(record, changeset)
    client.force_login(indexer)

    text = _text(_page(client, reverse(
        'preview_revision', kwargs={'model_name': kind, 'id': revision.id})))

    assert 'Number of Issues: 1 ' + WORDS in text


# The pages with a table of stored numbers, by a name for the test.
TABLES = {
    'publishers by name': lambda r: reverse(
        'publisher_by_name', kwargs={'publisher_name': NAME}),
    'indicia publishers by name': lambda r: reverse(
        'indicia_publisher_by_name', kwargs={'ind_pub_name': NAME}),
    'brand groups by name': lambda r: reverse(
        'brand_group_by_name', kwargs={'brand_group_name': NAME}),
    'brand emblems by name': lambda r: reverse(
        'brand_by_name', kwargs={'brand_name': NAME}),
    'printers by name': lambda r: reverse(
        'printer_by_name', kwargs={'printer_name': NAME}),
    'indicia publishers of a publisher': lambda r:
        r.publisher.get_absolute_url() + 'indicia_publishers/',
    'brand groups of a publisher': lambda r:
        r.publisher.get_absolute_url() + 'brands/',
    'emblems of a brand group': lambda r: r.brand_group.get_absolute_url(),
    'groups of a brand emblem': lambda r: r.brand.get_absolute_url(),
    'indicia printers of a printer': lambda r: r.printer.get_absolute_url(),
}


@pytest.mark.parametrize('table', TABLES)
def test_the_table_says_what_its_numbers_of_issues_count(
        client, settings, records, table):
    """The header of the column of stored numbers has the words."""
    settings.USE_ELASTICSEARCH = False

    html = _page(client, TABLES[table](records))

    assert HEADER in _headers(html)


@pytest.mark.parametrize('target', (
    'publisher', 'indicia_publisher', 'brand_group', 'brand_emblem'))
def test_the_advanced_search_says_what_its_numbers_count(client, records,
                                                         target):
    """The header of the results of the advanced search has the words."""
    field = 'pub_name' if target == 'publisher' else target

    html = _page(client, '/search/advanced/process/', target=target,
                 method='icontains', order1='date', **{field: NAME})

    assert HEADER in _headers(html)


def test_the_daily_changes_say_what_their_numbers_count(client, records,
                                                        indexer):
    """The four tables with stored numbers have the words."""
    for kind, revision_class in (
          ('publisher', PublisherRevision),
          ('indicia_publisher', IndiciaPublisherRevision),
          ('brand_group', BrandGroupRevision), ('brand', BrandRevision)):
        revision = _approved_change(getattr(records, kind), kind,
                                    revision_class, indexer)
    day = revision.changeset.modified.date()

    headers = _headers(_page(client, reverse(
        'changes_by_date', kwargs={'show_date': day.isoformat()})))

    assert headers.count(HEADER) + headers.count('# ' + HEADER) == 4


@pytest.mark.parametrize('page', ('publisher', 'brand'))
def test_a_count_with_the_variants_does_not_get_the_words(client, records,
                                                          page):
    """
    The uses of an emblem count the issues live, the variants too: 2 here,
    under the header "Issues".
    """
    if page == 'publisher':
        url = records.publisher.get_absolute_url() + 'brand_uses/'
    else:
        url = records.brand.get_absolute_url()

    html = _page(client, url)

    assert 'Issues' in _headers(html)
    use = records.brand.in_use.get()
    if page == 'publisher':
        assert HEADER not in _headers(html)
        assert re.search(r'<a href="[^"]*">2</a>', html)
    else:
        assert '<a href="%s">2</a>' % use.get_absolute_url() in html


@pytest.mark.parametrize('kind', (
    'indicia_publisher', 'printer', 'indicia_printer'))
def test_a_record_in_use_with_the_count_0_cannot_be_deleted(records, kind):
    """
    The count is 0 when all the issues are variants or are in non-comics
    publications, but the issues still use the record.
    """
    record = getattr(records, kind)
    type(record).objects.update(issue_count=0)
    record.refresh_from_db()

    assert not record.deletable()


@pytest.mark.parametrize('kind', (
    'indicia_publisher', 'printer', 'indicia_printer'))
def test_a_record_with_only_deleted_issues_can_be_deleted(records, kind):
    """A deleted issue does not use the record."""
    record = getattr(records, kind)
    type(record).objects.update(issue_count=0)
    Issue.objects.update(deleted=True)
    record.refresh_from_db()

    assert record.deletable()
