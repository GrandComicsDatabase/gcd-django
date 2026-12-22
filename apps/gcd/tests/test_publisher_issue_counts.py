"""
The stored numbers of issues of publishers, brands and printers.

They leave out the variants and the issues of non-comics publications, so
each page and table that prints one says so.  They may be 0 for a record
that is in use, so they do not decide alone whether it can be deleted.
"""

import re
from html import unescape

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
WORDS = '(not counting variants or non-comics publications)'
HEADER = 'Issues ' + WORDS
# The publisher page has its counts in two balanced columns: the words
# follow the list in a sentence, so the columns stay as they are.
SENTENCE = ('The number of issues does not count variants or non-comics '
            'publications.')


def _says(kind):
    """Return the text that follows the number of issues of a page."""
    return SENTENCE if kind == 'publisher' else WORDS


class _Records:
    """
    A record of each kind, all with the same three issues: one issue, its
    variant and an issue of a non-comics publication.
    """

    def __init__(self):
        """Add the records; each stored number of issues is 1."""
        country = Country.objects.get_or_create(
            code='zz-count', defaults={'name': 'Countland'})[0]
        self.country = country
        named = {'name': NAME, 'year_began': 1965}
        self.publisher = Publisher.objects.create(
            country=country, issue_count=1, series_count=2, **named)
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
        self.series = self._series(NAME)
        self.issue = self._issue(self.series)
        self.variant = self._issue(self.series, variant_of=self.issue)
        self.series.set_first_last_issues()
        self.other_series = self._series(NAME + ' Magazine',
                                         is_comics_publication=False)
        self.non_comics = self._issue(self.other_series)
        self.other_series.set_first_last_issues()

    def _series(self, name, is_comics_publication=True):
        """Add a series of the publisher."""
        return Series.objects.create(
            name=name, sort_name=name, year_began=1965, country=self.country,
            language=Language.objects.get_or_create(
                code='zz', defaults={'name': 'Countish'})[0],
            publisher=self.publisher, has_gallery=False, issue_count=1,
            is_comics_publication=is_comics_publication)

    def _issue(self, series, **kwargs):
        """Add an issue that uses all the records."""
        issue = Issue.objects.create(
            number='1', series=series, sort_code=Issue.objects.count(),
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
    """
    The words follow the number of issues of the page of a record; on the
    page of a publisher, the sentence follows the list of its counts.
    """
    record = getattr(records, kind)

    text = _text(_page(client, record.get_absolute_url()))

    assert 'Number of Issues: 1 ' + _says(kind) in text


def test_the_publisher_line_of_the_number_of_issues_keeps_its_length(
        client, records):
    """
    The line of the number of issues of a publisher has no words after the
    number: a longer line would move the counts between the two columns.
    """
    html = _page(client, records.publisher.get_absolute_url())

    lines = [_text(line) for line in re.findall(r'<li>(.*?)</li>', html,
                                                re.DOTALL)
             if 'Number of Issues:' in line]
    assert lines == ['Number of Issues: 1']


@pytest.mark.parametrize(('kind', 'path'), (
    ('publisher', 'issues/'), ('indicia_publisher', ''),
    ('brand_group', ''), ('brand', ''), ('printer', 'issues/'),
    ('indicia_printer', 'issues/')))
def test_the_list_has_the_issues_that_the_words_name(client, records, kind,
                                                     path):
    """
    The list of a record with the number 1 has three issues: the variant
    and the issue of the non-comics publication are the two others.
    """
    url = getattr(records, kind).get_absolute_url() + path

    html = _page(client, url)

    assert set(re.findall(r'href="/issue/(\d+)/"', html)) == {
        str(issue.id) for issue in (records.issue, records.variant,
                                    records.non_comics)}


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

    assert 'Number of Issues: 1 ' + _says(kind) in text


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
def test_a_count_of_all_the_issues_does_not_get_the_words(client, records,
                                                          page):
    """
    The uses of an emblem count all the issues live: 3 here, under the
    header "Issues".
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
        assert re.search(r'<a href="[^"]*">3</a>', html)
    else:
        assert '<a href="%s">3</a>' % use.get_absolute_url() in html


@pytest.mark.parametrize('user_of_the_record', ('variant', 'non_comics'))
@pytest.mark.parametrize('kind', (
    'indicia_publisher', 'printer', 'indicia_printer'))
def test_a_record_in_use_with_the_count_0_cannot_be_deleted(
        records, kind, user_of_the_record):
    """
    The count is 0 when only a variant or only an issue of a non-comics
    publication uses the record.
    """
    user = getattr(records, user_of_the_record)
    for issue in Issue.objects.exclude(pk=user.pk):
        issue.indicia_printer.clear()
    Issue.objects.exclude(pk=user.pk).update(indicia_publisher=None)
    record = getattr(records, kind)
    type(record).objects.update(issue_count=0)
    record.refresh_from_db()

    assert list(record.active_issues()) == [user]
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


def _publisher_with_counts_0(records, kept=None):
    """
    Return the publisher of `records` with its three stored counts 0, its
    brand group deleted and only the series named `kept` not deleted, as
    the publishers whose series approvals did not add to the counts.
    """
    BrandGroup.objects.update(deleted=True)
    kept_pk = getattr(records, kept).pk if kept else None
    Series.objects.exclude(pk=kept_pk).update(deleted=True)
    Publisher.objects.update(series_count=0, issue_count=0, brand_count=0)
    records.publisher.refresh_from_db()
    return records.publisher


@pytest.mark.parametrize('kept', ('series', 'other_series'))
def test_a_publisher_with_series_and_the_counts_0_cannot_be_deleted(
        records, kept):
    """
    The stored counts can be 0 for a publisher with a series of comics or
    of a non-comics publication; the series keeps it from deletion.
    """
    publisher = _publisher_with_counts_0(records, kept)

    assert list(publisher.active_series()) == [getattr(records, kept)]
    assert not publisher.deletable()


def test_a_publisher_with_only_deleted_series_can_be_deleted(records):
    """A deleted series does not keep its publisher from deletion."""
    publisher = _publisher_with_counts_0(records)

    assert not publisher.active_series().exists()
    assert publisher.deletable()


def test_the_delete_page_refuses_a_publisher_with_series_and_the_counts_0(
        client, records, indexer):
    """
    The delete page of a publisher with a series and the counts 0 refuses
    it, and a sent deletion makes no change.
    """
    publisher = _publisher_with_counts_0(records, 'series')
    url = reverse('delete_revision', kwargs={'model_name': 'publisher',
                                             'id': publisher.id})
    client.force_login(indexer)

    shown = unescape(_text(_page(client, url)))

    assert '"%s" cannot be deleted.' % publisher in shown

    sent = _text(client.post(url, {'comments': 'Not in use'},
                             follow=True).content.decode())

    assert 'This object fails the requirements for deletion.' in sent
    assert not PublisherRevision.objects.filter(deleted=True).exists()


def test_the_page_of_a_publisher_with_series_and_the_counts_0_has_delete_off(
        client, records, indexer):
    """
    An editor sees the Delete button of a publisher with a series and the
    counts 0 greyed out, with no link to the delete page.
    """
    publisher = _publisher_with_counts_0(records, 'series')
    client.force_login(indexer)

    page = _page(client, publisher.get_absolute_url())

    assert reverse('delete_revision', kwargs={
        'model_name': 'publisher', 'id': publisher.id}) not in page
    assert re.search(r'btn-blue-disabled">Delete\b', page)


def test_a_printer_counts_each_of_its_issues_once(records):
    """
    show_issue_count() of a printer counts an issue with two indicia
    printers of that printer once, as the list of its issues shows it.
    """
    second = IndiciaPrinter.objects.create(
        country=records.country, parent=records.printer, issue_count=0,
        name=NAME + ' Two', year_began=1965)
    records.issue.indicia_printer.add(second)

    assert records.printer.show_issue_count() == 3


def _rows(html):
    """Return the rows of the body of the table of `html`."""
    body = re.search(r'<tbody\b.*?</tbody>', html, re.DOTALL).group()
    return re.findall(r'<tr\b.*?</tr>', body, re.DOTALL)


def test_the_list_of_a_printer_shows_each_of_its_issues_once(client,
                                                             records):
    """
    The list /printer/N/issues/ shows an issue with two indicia printers
    of that printer in one row, as show_issue_count() counts it.
    """
    second = IndiciaPrinter.objects.create(
        country=records.country, parent=records.printer, issue_count=0,
        name=NAME + ' Two', year_began=1965)
    records.issue.indicia_printer.add(second)

    html = _page(client, records.printer.get_absolute_url() + 'issues/')

    rows = _rows(html)
    assert len(rows) == 3
    assert len([row for row in rows
                if 'href="/issue/%d/"' % records.issue.id in row]) == 1


def _other_printer(records, name):
    """
    Add a printer with its own indicia printer and one issue of its own in
    the series of the records; return the printer and that issue.
    """
    printer = Printer.objects.create(
        country=records.country, issue_count=1, name=name, year_began=1965)
    indicia_printer = IndiciaPrinter.objects.create(
        country=records.country, parent=printer, issue_count=1, name=name,
        year_began=1965)
    issue = Issue.objects.create(
        number='2', series=records.series,
        sort_code=Issue.objects.count(), key_date='1970-02-00')
    issue.indicia_printer.add(indicia_printer)
    return printer, issue


def test_the_list_of_a_printer_shows_only_its_own_issues(client, records):
    """
    The list /printer/N/issues/ of a printer leaves out the issue of
    another printer, and the list of that printer shows only that issue.
    """
    other, other_issue = _other_printer(records, NAME + ' Other')
    link = 'href="/issue/%d/"' % other_issue.id

    rows = _rows(_page(client,
                       records.printer.get_absolute_url() + 'issues/'))
    other_rows = _rows(_page(client, other.get_absolute_url() + 'issues/'))

    assert len(rows) == 3
    assert not [row for row in rows if link in row]
    assert len(other_rows) == 1
    assert link in other_rows[0]


def test_a_printer_counts_only_its_own_issues(records):
    """
    show_issue_count() of a printer leaves out the issue of another
    printer, and that printer counts only that issue.
    """
    other = _other_printer(records, NAME + ' Other')[0]

    assert records.printer.show_issue_count() == 3
    assert other.show_issue_count() == 1


def test_a_printer_without_issues_can_be_deleted(records):
    """
    A printer with no issue, no stored count and no pending change can be
    deleted while other printers have issues.
    """
    _other_printer(records, NAME + ' Other')
    unused = Printer.objects.create(
        country=records.country, issue_count=0, name=NAME + ' Unused',
        year_began=1965)

    assert unused.deletable()
    assert not records.printer.deletable()


def test_the_list_of_a_printer_counts_its_rows(client, records):
    """
    The count line of /printer/N/issues/ counts an issue with two indicia
    printers of the printer once, and with a filter of the publisher it
    counts only the rows that the filter leaves.
    """
    second = IndiciaPrinter.objects.create(
        country=records.country, parent=records.printer, issue_count=0,
        name=NAME + ' Two', year_began=1965)
    records.issue.indicia_printer.add(second)
    other_publisher = Publisher.objects.create(
        country=records.country, name=NAME + ' Other', year_began=1965)
    other_series = records._series(NAME + ' Other')
    Series.objects.filter(pk=other_series.pk).update(
        publisher=other_publisher)
    other_series.refresh_from_db()
    records._issue(other_series)
    url = records.printer.get_absolute_url() + 'issues/'

    all_rows = _text(_page(client, url))
    filtered = _text(_page(client, url, publisher=records.publisher.id))

    assert '1 to 4 of 4 issues' in all_rows
    assert '1 to 3 of 3 issues' in filtered
