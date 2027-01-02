# -*- coding: utf-8 -*-
"""Tests of the ISBN and Barcode searches: the tabs and the top bar.

The page /search/name/ has tabs that search while the user types. The
ISBN and Barcode tabs send each keystroke to /isbn/search/ and
/barcode/search/, which put the table of the issues found into the page.
The top search bar, with ISBN or Barcode selected, opens /isbn/<text>/
or /barcode/<text>/, a whole page with the same table. Both match a
valid ISBN whole, in its ISBN-10 and ISBN-13 forms. For any other text
each has its own rule:

- a tab asks while the user types. It looks for the text, hyphens and
  spaces removed, at the start of the ISBN or barcode, and only from 8
  characters; a shorter text reads no issue.
- the top search bar finds the text as typed, of any length, at any
  place in the ISBN or barcode.
"""

import re

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from stdnum import isbn as stdisbn

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.stddata.models import Country, Language

# A valid ISBN-13, as a user types it, and as the issue stores it.
ISBN = '978-0-306-40615-7'
VALID_ISBN = '9780306406157'
BARCODE = '761941234567'
TABLE = 'gcd/bits/tw_render_table.html'
PAGE = 'gcd/search/tw_list_sortable.html'


@pytest.fixture
def series(db):
    """Return a series for the issues of the tests."""
    country, _ = Country.objects.get_or_create(
        code='xs', defaults={'name': 'Tab Test Country'})
    language, _ = Language.objects.get_or_create(
        code='zxs', defaults={'name': 'Tab Test Language'})
    publisher = Publisher.objects.create(
        country=country, name='Test Publisher', year_began=1991)
    return Series.objects.create(
        name='Tab Test Series', sort_name='Tab Test Series',
        year_began=1991, publisher=publisher, country=country,
        language=language)


def _issue(series, number, isbn='', barcode=''):
    """Add an issue of `series` with the ISBN and the barcode."""
    return Issue.objects.create(
        series=series, number=str(number), sort_code=number,
        isbn=isbn, valid_isbn=isbn.replace('-', ''), barcode=barcode)


def _post(path, text):
    """Send `text` to the tab as a keystroke does; return the response."""
    client = Client(raise_request_exception=False)
    return client.post(path, {'search': text})


def _templates(response):
    """Return the names of the templates of the response."""
    return [template.name for template in response.templates]


def test_isbn_tab_finds_the_issue_of_a_valid_isbn(series):
    """A valid ISBN lists its issue in the table of the tab."""
    issue = _issue(series, 1, isbn=ISBN)
    _issue(series, 2, isbn='978-1-86197-876-9')

    response = _post('/isbn/search/', ISBN)

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert '978-1-86197-876-9' not in body
    assert TABLE in _templates(response)
    # the tab shows the table only, not a whole page in the page
    assert PAGE not in _templates(response)


def test_isbn_tab_finds_the_issue_by_the_start_of_its_isbn(series):
    """The first 8 characters of an ISBN list its issue."""
    issue = _issue(series, 1, isbn=VALID_ISBN)

    response = _post('/isbn/search/', VALID_ISBN[:8])

    assert response.status_code == 200
    assert 'href="%s"' % issue.get_absolute_url() in \
        response.content.decode()
    assert TABLE in _templates(response)


@pytest.mark.parametrize(('isbn', 'text'), (
  ('978-0-7851-9000-4', '978-0-7851-9'),
  ('978-0-7851-3200-4', '978-0-7851-32'),
  ('0-7851-0902-1', '0-7851-090-2'),
), ids=('sbn', 'isbn10', 'sbn_in_isbn10'))
@pytest.mark.parametrize('route', ('tab', 'top_bar'))
def test_the_start_of_an_isbn_can_be_a_valid_shorter_number(series, route,
                                                            isbn, text):
    """The start of an ISBN lists its issue when it is itself valid.

    1 of 11 texts of 9 or 10 digits has by chance the check digit of an
    old SBN or of an ISBN-10. Such a text can be a whole number or the
    start of a longer one, so the issues of both are listed.
    """
    issue = _issue(series, 1, isbn=isbn)
    whole = _issue(series, 2, isbn=stdisbn.compact(text))
    other = _issue(series, 3, isbn=ISBN)

    if route == 'tab':
        response = _post('/isbn/search/', text)
    else:
        response, _ = _top_bar('/isbn/%s/' % text)

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert 'href="%s"' % whole.get_absolute_url() in body
    assert 'href="%s"' % other.get_absolute_url() not in body


@pytest.mark.parametrize('route', ('tab', 'top_bar'))
def test_a_valid_number_inside_an_isbn_does_not_list_it(series, route):
    """A valid SBN in the middle of an ISBN does not list its issue."""
    issue = _issue(series, 1, isbn='978-978-078-519-2')
    start = _issue(series, 2, isbn='978-0-7851-9000-4')

    if route == 'tab':
        response = _post('/isbn/search/', '978-0-7851-9')
    else:
        response, _ = _top_bar('/isbn/978-0-7851-9/')

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % start.get_absolute_url() in body
    assert 'href="%s"' % issue.get_absolute_url() not in body


def test_isbn_tab_does_not_look_inside_the_isbn(series):
    """8 characters from the middle of an ISBN do not list its issue."""
    issue = _issue(series, 1, isbn=VALID_ISBN)

    response = _post('/isbn/search/', VALID_ISBN[3:11])

    assert response.status_code == 200
    assert issue.get_absolute_url() not in response.content.decode()


def test_barcode_tab_finds_the_issue_by_the_start_of_its_barcode(series):
    """The first 8 characters of a barcode list its issue."""
    issue = _issue(series, 1, barcode=BARCODE)
    _issue(series, 2, barcode='123456789012')

    response = _post('/barcode/search/', BARCODE[:8])

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert '123456789012' not in body
    assert TABLE in _templates(response)
    assert PAGE not in _templates(response)


def test_barcode_tab_does_not_look_inside_the_barcode(series):
    """8 characters from the middle of a barcode do not list its issue."""
    issue = _issue(series, 1, barcode=BARCODE)

    response = _post('/barcode/search/', BARCODE[2:10])

    assert response.status_code == 200
    assert issue.get_absolute_url() not in response.content.decode()


@pytest.mark.parametrize(('path', 'text'), (
  ('/isbn/search/', VALID_ISBN[:7]),
  # 9 characters, 7 without the hyphens
  ('/isbn/search/', '978-0-306'),
  ('/barcode/search/', BARCODE[:7]),
), ids=('isbn', 'isbn_with_hyphens', 'barcode'))
def test_a_short_text_reads_no_issue(series, path, text):
    """Fewer than 8 characters give the empty table with no issue query."""
    issue = _issue(series, 1, isbn=VALID_ISBN, barcode=BARCODE)

    with CaptureQueriesContext(connection) as context:
        response = _post(path, text)

    assert response.status_code == 200
    assert issue.get_absolute_url() not in response.content.decode()
    assert TABLE in _templates(response)
    issue_queries = [query['sql'] for query in context.captured_queries
                     if 'gcd_issue' in query['sql']]
    assert issue_queries == []


def _queries(path, text, issues):
    """Return the number of queries of the tab that lists the issues."""
    with CaptureQueriesContext(connection) as context:
        response = _post(path, text)
    assert response.status_code == 200
    body = response.content.decode()
    for issue in issues:
        assert 'href="%s"' % issue.get_absolute_url() in body
    return len(context.captured_queries)


@pytest.mark.parametrize(('path', 'field'), (
  ('/isbn/search/', 'isbn'),
  ('/barcode/search/', 'barcode'),
), ids=('isbn', 'barcode'))
def test_queries_do_not_grow_with_the_issues(series, path, field):
    """A prefix of 30 issues runs the queries of a prefix of 1 issue."""
    one = [_issue(series, 1, **{field: '978111122220'})]
    thirty = [_issue(series, number, **{field: '97833334444%02d' % number})
              for number in range(2, 32)]

    assert _queries(path, '97811112', one) == \
        _queries(path, '97833334', thirty)


def _variant(series, base, number, field, value):
    """Add an unnamed variant of `base` with a publisher code number."""
    variant = _issue(series, number, **{field: value})
    variant.variant_of = base
    variant.save()
    PublisherCodeNumber.objects.create(
        issue=variant, number='C-%d' % number,
        number_type=CodeNumberType.objects.get_or_create(
            id=1, defaults={'name': 'Test Code'})[0])
    return variant


def _get_queries(url, issues):
    """Return the number of queries of the page that lists the issues."""
    with CaptureQueriesContext(connection) as context:
        response = Client().get(url)
    assert response.status_code == 200
    body = response.content.decode()
    for issue in issues:
        assert 'href="%s"' % issue.get_absolute_url() in body
    return len(context.captured_queries)


@pytest.mark.parametrize('field', ('isbn', 'barcode'))
@pytest.mark.parametrize('route', ('tab', 'top_bar'))
def test_variants_and_codes_do_not_add_queries(series, field, route):
    """The variants and publisher codes of 30 rows add no query per row.

    The rows show the flag of the publisher, '[unnamed variant]' and the
    publisher code number of each issue; the top search bar lists the
    issues of an ISBN or a barcode in the same table as the tabs.
    """
    base = _issue(series, 1, **{field: '978111122220'})
    one = [_variant(series, base, 2, field, '978777788880')]
    thirty = [_variant(series, base, number, field,
                       '97855556666%02d' % number)
              for number in range(3, 33)]

    if route == 'tab':
        path = '/%s/search/' % field
        counts = [_queries(path, '97877778', one),
                  _queries(path, '97855556', thirty)]
    else:
        counts = [_get_queries('/%s/97877778/' % field, one),
                  _get_queries('/%s/97855556/' % field, thirty)]

    assert counts[0] == counts[1]
    page = Client().get('/%s/97877778/' % field).content.decode()
    assert '[unnamed variant] (C-2)' in page


LONG_TEXT_COLUMNS = ('`gcd_issue`.`notes`', '`gcd_issue`.`editing`',
                     '`gcd_series`.`notes`', '`gcd_series`.`tracking_notes`',
                     '`gcd_publisher`.`notes`')


@pytest.mark.parametrize('field', ('isbn', 'barcode'))
@pytest.mark.parametrize('route', ('tab', 'top_bar'))
def test_the_page_query_leaves_out_the_long_texts(series, field, route):
    """The page query of the list reads no notes and no editing text.

    The page query sorts all the matches before its LIMIT, and MySQL
    copies every selected column of every match first; the long notes and
    editing texts, which the table does not show, make the page query of
    a text with many issues slower. The series and the publisher still
    come in the same query, so there is no query per row.
    """
    issue = _issue(series, 1, **{field: '97833334444'})

    if route == 'top_bar':
        response, issue_sql = _top_bar('/%s/97833334/' % field)
        assert response.status_code == 200
        assert 'href="%s"' % issue.get_absolute_url() in \
            response.content.decode()
    else:
        with CaptureQueriesContext(connection) as context:
            _queries('/%s/search/' % field, '97833334', [issue])
        issue_sql = [query['sql'] for query in context.captured_queries]

    page_sql = [sql for sql in issue_sql
                if sql.startswith('SELECT `gcd_issue`.`id`')
                and "97833334%'" in sql and ' LIMIT ' in sql]
    assert page_sql
    for sql in page_sql:
        for column in LONG_TEXT_COLUMNS:
            assert column not in sql
        assert '`gcd_series`.`name`' in sql
        assert '`gcd_publisher`.`name`' in sql


@pytest.mark.parametrize('field', ('isbn', 'barcode'))
def test_the_tab_reads_the_issue_rows_of_its_page_only(series, field):
    """The tab reads the rows of the issues found for its page only.

    Whether there are matches is asked without reading them; the issue
    rows of the search are read only for the page, with a LIMIT.
    """
    issues = [_issue(series, number, **{field: '97833334444%02d' % number})
              for number in range(1, 4)]

    with CaptureQueriesContext(connection) as context:
        _queries('/%s/search/' % field, '97833334', issues)

    row_reads = [query['sql'] for query in context.captured_queries
                 if query['sql'].startswith('SELECT `gcd_issue`.`id`')
                 and "LIKE '97833334%'" in query['sql']]
    assert row_reads
    assert all(' LIMIT ' in sql for sql in row_reads)


@pytest.mark.parametrize('field', ('isbn', 'barcode'))
def test_the_tab_table_has_no_download_and_no_sort_links(series, field):
    """The table of a tab has no download text and no sort links.

    The tab puts its table into /search/name/, as the other tabs of that
    page do (generic_by_name sets no_export and orderable off for every
    table_inline table). A download or sort link of the tab would go to
    /isbn/search/ or /barcode/search/ by GET, which gives no file and
    no sorted table.
    """
    issue = _issue(series, 1, **{field: '978111122220'})

    response = _post('/%s/search/' % field, '97811112')

    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert 'download' not in body.lower()
    assert 'sort=' not in body


@pytest.mark.parametrize('field', ('isbn', 'barcode'))
def test_the_tab_needs_all_typed_characters_at_the_start(series, field):
    """An issue whose number starts with only some typed characters is out.

    The tab looks for the issues whose ISBN or barcode starts with all
    the characters typed; an issue that shares only the first characters
    is not listed.
    """
    issue = _issue(series, 1, **{field: '978111122220'})
    other = _issue(series, 2, **{field: '978199999990'})

    response = _post('/%s/search/' % field, '97811112')

    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert 'href="%s"' % other.get_absolute_url() not in body


@pytest.mark.parametrize('field', ('isbn', 'barcode'))
@pytest.mark.parametrize('route', ('tab', 'top_bar'))
def test_a_deleted_issue_is_not_listed(series, field, route):
    """A deleted issue with a matching ISBN or barcode is not listed.

    Deleted rows are filtered out (the maintainer: "filter for
    deleted=False in all relevant places", #1112 r4759430289).
    """
    issue = _issue(series, 1, **{field: '978111122220'})
    deleted = _issue(series, 2, **{field: '978111122221'})
    deleted.deleted = True
    deleted.save()

    if route == 'tab':
        response = _post('/%s/search/' % field, '97811112')
    else:
        response = Client().get('/%s/97811112/' % field)

    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert 'href="%s"' % deleted.get_absolute_url() not in body


def _code(issue, number, type_id, deleted=False):
    """Add a publisher code number of the type `type_id` to `issue`."""
    PublisherCodeNumber.objects.create(
        issue=issue, number=number, deleted=deleted,
        number_type=CodeNumberType.objects.get_or_create(
            id=type_id, defaults={'name': 'Test Code %d' % type_id})[0])


@pytest.mark.parametrize('field', ('isbn', 'barcode'))
@pytest.mark.parametrize('route', ('tab', 'top_bar'))
def test_the_row_shows_the_one_active_publisher_code(series, field, route):
    """The row shows the publisher code when one active type-1 code is set.

    Issue._publisher_code_suffix: "Format the type-1 publisher code only
    when exactly one is active." A deleted type-1 code and a code of
    another type do not count, so the active type-1 code is shown.
    """
    base = _issue(series, 1, **{field: '978111122220'})
    variant = _variant(series, base, 2, field, '978777788880')
    _code(variant, 'GONE-2', 1, deleted=True)
    _code(variant, 'OTHER-2', 2)

    if route == 'tab':
        response = _post('/%s/search/' % field, '97877778')
    else:
        response = Client().get('/%s/97877778/' % field)

    body = response.content.decode()
    assert 'href="%s"' % variant.get_absolute_url() in body
    assert '[unnamed variant] (C-2)' in body


@pytest.mark.parametrize(('field', 'text'), (
  ('isbn', '0306406'),
  ('barcode', '1941234'),
))
def test_the_top_bar_finds_short_text_inside_the_number(
        series, field, text):
    """The top search bar lists 7 characters from inside the number.

    The top bar finds the text at any place in the ISBN or barcode,
    also a text that is too short for the tabs.
    """
    value = VALID_ISBN if field == 'isbn' else BARCODE
    issue = _issue(series, 1, **{field: value})

    response = Client().get('/%s/%s/' % (field, text))

    assert response.status_code == 200
    assert 'href="%s"' % issue.get_absolute_url() in \
        response.content.decode()
    assert PAGE in _templates(response)


@pytest.mark.parametrize('field', ('isbn', 'barcode'))
def test_the_top_bar_shows_no_filter_without_issues(series, field):
    """A top-bar search with no issue found shows no filter form.

    The filter form is built only when there are matches, as in the
    other branches of generic_by_name (`if things.exists():`).
    """
    _issue(series, 1, **{field: '978111122220'})

    response = Client().get('/%s/55555555/' % field)

    assert response.status_code == 200
    body = response.content.decode()
    assert 'No issues found.' in body
    assert 'Filter Results' not in body


def _top_bar(url):
    """Open `url` of the top search bar; return the response and the SQL.

    The SQL is the list of the statements that name the table gcd_issue.
    """
    with CaptureQueriesContext(connection) as context:
        response = Client().get(url, follow=True)
    issue_sql = [query['sql'] for query in context.captured_queries
                 if 'gcd_issue' in query['sql']]
    return response, issue_sql


def test_top_bar_barcode_looks_at_any_place(series):
    """The top bar lists the barcodes that hold the text.

    One barcode starts with the 8 digits, one has them in its middle; a
    barcode without them is not listed.
    """
    inside = _issue(series, 1, barcode='123476194123')
    start = _issue(series, 2, barcode='761941234567')
    other = _issue(series, 3, barcode='761941299999')

    response, _ = _top_bar('/barcode/76194123/')

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % start.get_absolute_url() in body
    assert 'href="%s"' % inside.get_absolute_url() in body
    assert 'href="%s"' % other.get_absolute_url() not in body


def test_top_bar_isbn_looks_inside_the_isbn(series):
    """8 characters from the middle of an ISBN list its issue."""
    issue = _issue(series, 1, isbn=VALID_ISBN)
    other = _issue(series, 2, isbn='978-1-86197-876-9')

    response, _ = _top_bar('/isbn/%s/' % VALID_ISBN[3:11])

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert 'href="%s"' % other.get_absolute_url() not in body


@pytest.mark.parametrize(('url', 'column', 'text'), (
  ('/barcode/76194123/', 'barcode', '76194123'),
  ('/isbn/97803064/', 'valid_isbn', '97803064'),
), ids=('barcode', 'isbn'))
def test_top_bar_looks_for_the_text_in_the_index(series, url, column, text):
    """The text is looked for in a subquery that its index answers.

    A LIKE with a leading % on the issues of the list reads the whole
    issue table. The subquery names only the id and the column, which
    the index of the column holds, and only the issues with a number.
    """
    _issue(series, 1, isbn=VALID_ISBN, barcode=BARCODE)

    response, issue_sql = _top_bar(url)

    assert response.status_code == 200
    like_sql = [sql for sql in issue_sql if ' LIKE ' in sql]
    assert like_sql
    subquery = re.compile(
      r"`gcd_issue`\.`id` IN \(SELECT (\w+)\.`id`[^()]* "
      r"FROM `gcd_issue` \1 WHERE "
      r"\((?=[^()]*\1\.`%s` > '')(?=[^()]*\1\.`%s` LIKE '%%%s%%')"
      r"[^()]*\)\)" % (column, column, text))
    for sql in like_sql:
        assert subquery.search(sql), sql
        assert ' LIKE ' not in subquery.sub('', sql), sql


@pytest.mark.parametrize('url', (
  '/barcode/7619412/',
  # 10 characters, 7 without the hyphens
  '/isbn/978-0-306/',
), ids=('barcode', 'isbn_with_hyphens'))
def test_top_bar_short_text_lists_the_issue(series, url):
    """Fewer than 8 characters list the issue in the top bar page."""
    issue = _issue(series, 1, isbn=VALID_ISBN, barcode=BARCODE)

    response, _ = _top_bar(url)

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % issue.get_absolute_url() in body
    assert 'Type at least 8 digits.' not in body


@pytest.mark.parametrize(('field', 'value', 'text'), (
  ('barcode', '071486024622', '0 71486 02462 2'),
  ('isbn', VALID_ISBN, '978 0 306 4'),
), ids=('barcode', 'isbn'))
def test_tab_ignores_spaces_in_the_number(series, field, value, text):
    """A number typed in a tab with spaces, as printed, lists its issue.

    The stored barcode and ISBN have no spaces (wiki Barcode: "enter
    them together with no spaces"); the spaces of the text are removed.
    """
    issue = _issue(series, 1, **{field: value})

    response = _post('/%s/search/' % field, text)

    assert response.status_code == 200
    assert 'href="%s"' % issue.get_absolute_url() in \
        response.content.decode()


def test_top_bar_looks_for_an_isbn_with_its_spaces(series):
    """The top bar looks for the start of an ISBN with its spaces.

    valid_isbn holds no spaces, so '978 0 306' lists no issue. The same
    text with hyphens lists the issue: only the hyphens are removed.
    """
    issue = _issue(series, 1, isbn=VALID_ISBN)
    link = 'href="%s"' % issue.get_absolute_url()

    spaces, _ = _top_bar('/isbn/978%200%20306/')
    hyphens, _ = _top_bar('/isbn/978-0-306/')

    assert spaces.status_code == 200
    assert 'No issues found.' in spaces.content.decode()
    assert link not in spaces.content.decode()
    assert link in hyphens.content.decode()


def test_top_bar_finds_a_barcode_stored_with_a_space(series):
    """The top bar looks for the text as typed, with its spaces.

    Some barcodes are stored with a space before the add-on, as
    '7388029705506 62'. The top bar lists the barcode with the space of
    the text, and not the same digits stored without it.
    """
    spaced = _issue(series, 1, barcode='7388029705506 62')
    joined = _issue(series, 2, barcode='738802970550662')

    response, _ = _top_bar('/barcode/7388029705506%2062/')

    assert response.status_code == 200
    body = response.content.decode()
    assert 'href="%s"' % spaced.get_absolute_url() in body
    assert 'href="%s"' % joined.get_absolute_url() not in body


def test_top_bar_finds_the_second_barcode(series):
    """The top bar lists an issue by its second barcode.

    Wiki Barcode: an issue with two barcodes has both in the field,
    after a semicolon.
    """
    issue = _issue(series, 1, barcode='03714500599757742; 9780812577426')

    response, _ = _top_bar('/barcode/9780812577426/')

    assert response.status_code == 200
    assert 'href="%s"' % issue.get_absolute_url() in \
        response.content.decode()


def test_top_bar_valid_isbn10_finds_the_isbn13(series):
    """A valid ISBN-10 lists the issue stored with its ISBN-13 (T6)."""
    issue = _issue(series, 1, isbn=VALID_ISBN)

    response, _ = _top_bar('/isbn/0-306-40615-2/')

    assert response.status_code == 200
    assert 'href="%s"' % issue.get_absolute_url() in \
        response.content.decode()


def test_top_bar_search_form_lists_the_barcode(series):
    """The search form of the top bar leads to the barcode found (T6)."""
    issue = _issue(series, 1, barcode='761941234567')

    response, _ = _top_bar('/search/?search_type=barcode&query=76194123')

    assert response.status_code == 200
    assert 'href="%s"' % issue.get_absolute_url() in \
        response.content.decode()


def test_top_bar_full_barcode_finds_its_add_on(series):
    """A full barcode lists the issue stored with its add-on after it (T6).

    Wiki Barcode: a long barcode and a short one (2 or 5 digits) in the
    same box are entered "together with no spaces".
    """
    issue = _issue(series, 1, barcode='76194120410900111')

    response, _ = _top_bar('/barcode/761941204109/')

    assert response.status_code == 200
    assert 'href="%s"' % issue.get_absolute_url() in \
        response.content.decode()
