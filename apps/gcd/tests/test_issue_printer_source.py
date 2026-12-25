"""
The Issue page shows the source of a printer that is not printed on the
item, see issue #1316 and https://docs.comics.org/wiki/Indicia_Printer.
"""

import re
from html import unescape

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    CreditType, IndiciaPrinter, Issue, Printer, Publisher, Series, Story,
    StoryCredit, StoryType)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.issue import IssueCredit
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision
from apps.stddata.models import Country, Language, Script

SOURCE = 'Letter of the publisher, May 1935'
MARKUP = 'A <b>"note"</b> & more'
ESCAPED = 'A &lt;b&gt;&quot;note&quot;&lt;/b&gt; &amp; more'

pytestmark = pytest.mark.django_db


@pytest.fixture
def country():
    """A country for the publisher, the series and the printers."""
    return Country.objects.get_or_create(
        code='xq', defaults={'name': 'Printer Test Country'})[0]


@pytest.fixture
def series(country):
    """A series whose issues have the printer field."""
    language = Language.objects.get_or_create(
        code='xpq', defaults={'name': 'Printer Test Language'})[0]
    publisher = Publisher.objects.create(
        name='Printer Test Publisher', country=country, year_began=1935)
    return Series.objects.create(
        name='Printer Test Series', sort_name='Printer Test Series',
        year_began=1935, publisher=publisher, country=country,
        language=language, has_indicia_printer=True)


@pytest.fixture
def printers(country):
    """Two printers, in the order in which the site lists them."""
    parent = Printer.objects.create(
        name='Test Printing Group', country=country)
    return [IndiciaPrinter.objects.create(name=name, parent=parent,
                                          country=country)
            for name in ('First Test Press', 'Second Test Press')]


@pytest.fixture
def make_issue(series):
    """Make an issue with printers and the values of the printer fields."""
    def make(number, printers=(), source='', not_printed=True, **fields):
        issue = Issue.objects.create(
            series=series, number=str(number), sort_code=number,
            indicia_printer_not_printed=not_printed,
            indicia_printer_sourced_by=source, **fields)
        issue.indicia_printer.set(printers)
        return issue
    return make


@pytest.fixture
def editor(client, country):
    """A logged in editor, who can open the preview of a change."""
    user = get_user_model().objects.create_user('printer-source-editor')
    Indexer.objects.create(user=user, country=country)
    client.force_login(user)
    return user


def page(client, url):
    """The HTML of a page that must open."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def printer_row(html):
    """The list entry of the printer on the Issue page, on one line."""
    rows = re.findall(r'<li><span class="font-bold">Printer:</span>.*?</li>',
                      html, re.DOTALL)
    assert len(rows) == 1
    return ' '.join(rows[0].split())


def source_links(row):
    """The addresses of the "(sourced)" links of the printer row."""
    return [unescape(address) for address in re.findall(
        r'<a\b[^>]*\bhx-get="([^"]+)"[^>]*>\(sourced\)</a>', row)]


def source_window(client, issue):
    """The window that the only "(sourced)" link of the issue opens."""
    links = source_links(
        printer_row(page(client, issue.get_absolute_url())))
    assert len(links) == 1
    return page(client, links[0])


def all_sources_address(window):
    """The address of "Show All Sources" in the window of a source."""
    links = re.findall(r'<a\b[^>]*\bhref="([^"]+)"[^>]*>\s*<button[^>]*>'
                       r'Show All Sources</button>', window)
    assert len(links) == 1
    return unescape(links[0])


def preview_row(client, revision):
    """The printer row of the preview of a change."""
    return printer_row(page(client, reverse(
        'preview_revision',
        kwargs={'model_name': 'issue', 'id': revision.id})))


def make_change(editor, change_type, state=states.OPEN):
    """A change of the editor, open unless another state is given."""
    return Changeset.objects.create(
        state=state, indexer=editor, change_type=CTYPES[change_type])


def test_page_links_to_the_source_after_the_printer(
        client, make_issue, printers):
    issue = make_issue(1, printers[:1], SOURCE)

    html = page(client, issue.get_absolute_url())

    row = printer_row(html)
    assert re.search(r'First Test Press</a> \[not printed on item\] '
                     r'<a\b[^>]*>\(sourced\)</a> </li>$', row), row
    assert SOURCE not in html


def test_link_opens_the_window_with_the_source(client, make_issue, printers):
    issue = make_issue(1, printers[:1], SOURCE)

    window = source_window(client, issue)

    assert 'First Test Press' in window
    assert SOURCE in window
    link = re.search(r'<a\b[^>]*\bhref="([^"]+)"[^>]*>\s*<button[^>]*>'
                     r'Show All Sources</button>', window)
    path, _, query = unescape(link.group(1)).partition('?')
    assert path == issue.get_absolute_url()
    assert 'show_sources' in query.split('&')


def test_link_opened_alone_shows_the_page_with_the_source(
        client, make_issue, printers):
    issue = make_issue(1, printers, SOURCE)
    row = printer_row(page(client, issue.get_absolute_url()))

    address = re.search(
        r'<a\b[^>]*\bhref="([^"]+)"[^>]*>\(sourced\)</a>', row)

    assert address, row
    address = unescape(address.group(1))
    assert address == all_sources_address(source_window(client, issue))
    target = printer_row(page(client, address))
    assert target.endswith('(sourced: %s) </li>' % SOURCE)


def test_two_printers_share_one_link(client, make_issue, printers):
    issue = make_issue(1, printers, SOURCE)

    row = printer_row(page(client, issue.get_absolute_url()))

    assert row.count('(sourced)') == 1
    assert row.index('Second Test Press') < row.index('(sourced)')
    window = ' '.join(source_window(client, issue).split())
    assert '<b>First Test Press; Second Test Press</b>' in window
    assert window.count(SOURCE) == 1


def test_show_sources_writes_the_source_out(client, make_issue, printers):
    issue = make_issue(1, printers, SOURCE)

    row = printer_row(page(
        client, issue.get_absolute_url() + '?show_sources'))

    assert row.endswith('[not printed on item] (sourced: %s) </li>' % SOURCE)
    assert row.count(SOURCE) == 1
    assert source_links(row) == []


def test_source_is_escaped_on_the_page(client, make_issue, printers):
    issue = make_issue(1, printers[:1], MARKUP)

    row = printer_row(page(
        client, issue.get_absolute_url() + '?show_sources'))

    assert '(sourced: %s)' % ESCAPED in row


def test_source_is_escaped_in_the_window(client, make_issue, printers):
    issue = make_issue(1, printers[:1], MARKUP)

    window = source_window(client, issue)

    assert ESCAPED in window
    assert MARKUP not in window


def test_preview_of_a_change_shows_the_new_source(
        client, editor, make_issue, printers):
    issue = make_issue(1, printers[:1], SOURCE)
    IssueRevision.objects.create(
        issue=issue, series=issue.series, number=issue.number,
        changeset=make_change(editor, 'issue_add', states.APPROVED))
    revision = IssueRevision.clone(
        issue, changeset=make_change(editor, 'issue'))
    revision.indicia_printer_sourced_by = MARKUP
    revision.save()

    row = preview_row(client, revision)

    assert '(sourced: %s)' % ESCAPED in row
    assert SOURCE not in row
    assert source_links(row) == []


def test_preview_of_a_new_issue_shows_the_source(
        client, editor, series, printers):
    revision = IssueRevision.objects.create(
        changeset=make_change(editor, 'issue_add'), series=series,
        number='1', indicia_printer_not_printed=True,
        indicia_printer_sourced_by=SOURCE)
    revision.indicia_printer.set(printers[:1])

    row = preview_row(client, revision)

    assert '(sourced: %s)' % SOURCE in row
    assert source_links(row) == []


def test_variant_links_to_its_own_source(client, make_issue, printers):
    base = make_issue(1, printers[:1], 'Source of the base issue')
    variant = make_issue(2, printers[1:], 'Source of the variant',
                         variant_of=base, variant_name='Test Variant')

    window = source_window(client, variant)

    assert 'Source of the variant' in window
    assert 'Second Test Press' in window
    assert 'Source of the base issue' not in window


@pytest.mark.parametrize('with_printer, not_printed, shown', [
    (True, True, '[not printed on item]'),
    (False, True, '[none printed]'),
    (True, False, 'First Test Press'),
    (False, False, '?'),
], ids=['no source', 'none printed', 'printed', 'unknown'])
@pytest.mark.parametrize('query', ['', '?show_sources'])
def test_row_without_a_source_names_none(
        client, make_issue, printers, with_printer, not_printed, shown,
        query):
    issue = make_issue(1, printers[:1] if with_printer else (),
                       not_printed=not_printed)

    row = printer_row(page(client, issue.get_absolute_url() + query))

    assert shown in row
    assert 'sourced' not in row


@pytest.fixture
def credit_values(series):
    """The creator name and the credit type of a sourced credit."""
    script = Script.objects.get_or_create(
        pk=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name='Test Person', sort_name='Person, Test')
    return {
        'creator': CreatorNameDetail.objects.create(
            name='Test Person', creator=creator, in_script=script),
        'credit_type': CreditType.objects.get_or_create(
            name='printer test type', defaults={'sort_code': 99016})[0],
        'is_sourced': True, 'sourced_by': SOURCE}


@pytest.mark.parametrize('kind', ['sequence', 'issue'])
def test_window_of_a_credit_names_type_creator_and_source(
        client, make_issue, credit_values, kind):
    issue = make_issue(1)
    if kind == 'sequence':
        story_type = StoryType.objects.get_or_create(
            name='printer test story', defaults={'sort_code': 99016})[0]
        story = Story.objects.create(
            issue=issue, type=story_type, sequence_number=1)
        credit = StoryCredit.objects.create(story=story, **credit_values)
        name = 'credit_source'
    else:
        credit = IssueCredit.objects.create(issue=issue, **credit_values)
        name = 'issue_credit_source'

    window = ' '.join(page(client, reverse(
        name, kwargs={'credit_id': credit.id})).split())

    assert ('<p>The source of the <b>printer test type</b> credit for '
            '<b>Test Person</b> is: <br> %s </p>' % SOURCE) in window


@pytest.mark.parametrize('source, deleted', [('', False), (SOURCE, True)],
                         ids=['no source', 'deleted issue'])
def test_window_is_empty_without_a_source_to_show(
        client, make_issue, printers, source, deleted):
    issue = make_issue(1, printers[:1], source, deleted=deleted)

    window = page(client, reverse('issue_printer_source',
                                  kwargs={'issue_id': issue.id}))

    assert window == ''


def test_window_of_an_unknown_issue_is_not_found(client, make_issue):
    issue = make_issue(1)
    unknown = issue.id + 1

    response = client.get(reverse('issue_printer_source',
                                  kwargs={'issue_id': unknown}))

    assert response.status_code == 404


def test_window_reads_two_tables_for_any_number_of_printers(
        client, make_issue, printers):
    one = make_issue(1, printers[:1], SOURCE)
    two = make_issue(2, printers, SOURCE)

    for issue in (one, two):
        # The savepoint around each request is a query too, but no read.
        with CaptureQueriesContext(connection) as queries:
            page(client, reverse('issue_printer_source',
                                 kwargs={'issue_id': issue.id}))
        reads = [query['sql'] for query in queries
                 if query['sql'].startswith('SELECT')]
        assert len(reads) == 2, reads
