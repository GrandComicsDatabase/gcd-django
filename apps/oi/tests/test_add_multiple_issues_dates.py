"""The dates of the issues added several at a time, and their list."""
import re
from decimal import Decimal
from html import unescape
from html.parser import HTMLParser

import polib
import pytest

from django import forms
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.html import parse_html
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from apps.gcd.models import CreditType, Issue
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.forms import get_bulk_issue_revision_form, IssueDateRowForm
from apps.oi.forms import issue as issue_forms
from apps.oi.models import CTYPES, Changeset, IssueRevision
from apps.stddata import gcddates
from apps.stddata.models import Date, Language, Script

METHODS = ['number', 'volume', 'year', 'year_volume']

# The fields of each add form at 53568040, in their order, for a series
# without an end year (issue.py, the ordering lists and
# _shared_key_order).
SHARED_FIELDS = [
  'indicia_publisher', 'indicia_pub_not_printed',
  'brand_emblem', 'no_brand',
  'indicia_frequency', 'no_indicia_frequency',
  'price', 'page_count', 'page_count_uncertain',
  'editing', 'no_editing',
  'indicia_printer', 'indicia_printer_not_printed',
  'indicia_printer_sourced_by',
  'no_isbn', 'no_barcode',
  'rating', 'no_rating', 'comments',
  'publisher_id', 'year_began']
FIELDS_OF_TODAY = {
  'number': ['after', 'number_of_issues', 'first_number',
             'volume', 'display_volume_with_number', 'no_volume'],
  'volume': ['after', 'number_of_issues', 'first_number',
             'first_volume', 'issues_per_volume'],
  'year': ['after', 'number_of_issues',
           'first_number', 'first_year', 'issues_per_year',
           'volume', 'display_volume_with_number', 'no_volume'],
  'year_volume': ['after', 'number_of_issues',
                  'first_number', 'first_year', 'first_volume',
                  'issues_per_cycle', 'display_volume_with_number'],
}

DATE_KEYS = ['dates_help', 'first_date', 'first_on_sale_date',
             'on_sale_date_uncertain', 'date_interval', 'date_unit',
             'date_weekdays', 'date_pattern', 'date_month_names',
             'date_names_proposed']

# The plain values of a revision compared field by field.
REVISION_FIELDS = [
  'number', 'title', 'no_title', 'volume', 'no_volume',
  'volume_not_printed', 'display_volume_with_number', 'variant_name',
  'publication_date', 'key_date', 'year_on_sale', 'month_on_sale',
  'day_on_sale', 'on_sale_date_uncertain', 'indicia_frequency',
  'no_indicia_frequency', 'price', 'page_count', 'page_count_uncertain',
  'editing', 'no_editing', 'notes', 'keywords', 'indicia_pub_not_printed',
  'no_brand', 'indicia_printer_not_printed', 'indicia_printer_sourced_by',
  'isbn', 'no_isbn', 'barcode', 'no_barcode', 'rating', 'no_rating',
  'revision_sort_code', 'date_inferred']

# What an add of 3 issues without dates saved at 53568040, besides the
# numbering of NUMBERED.
SAVED_OF_TODAY = {
  'title': '', 'no_title': False, 'volume_not_printed': False,
  'variant_name': '', 'publication_date': '', 'key_date': '',
  'year_on_sale': None, 'month_on_sale': None, 'day_on_sale': None,
  'on_sale_date_uncertain': False, 'indicia_frequency': 'monthly',
  'no_indicia_frequency': False, 'price': '1.00 USD',
  'page_count': Decimal('36.000'), 'page_count_uncertain': False,
  'editing': '', 'no_editing': False, 'notes': '', 'keywords': '',
  'indicia_pub_not_printed': False, 'no_brand': False,
  'indicia_printer_not_printed': False, 'indicia_printer_sourced_by': '',
  'isbn': '', 'no_isbn': False, 'barcode': '', 'no_barcode': False,
  'rating': 'all ages', 'no_rating': False, 'date_inferred': False,
  'indicia_publisher': 'Test Indicia Publisher',
  'brand_emblem': ['Test Brand '], 'indicia_printer': [], 'credits': [],
  'after': None}
# number, volume, no_volume, display_volume_with_number of the 3 issues.
NUMBERED = {
  'number': [('1', '', False, False), ('2', '', False, False),
             ('3', '', False, False)],
  'volume': [('1', '1', False, True), ('2', '1', False, True),
             ('3', '1', False, True)],
  'year': [('1/1990', '', False, False), ('2/1990', '', False, False),
           ('3/1990', '', False, False)],
  'year_volume': [('1/1990', '1', False, False), ('2/1990', '1', False, False),
                  ('3/1990', '1', False, False)],
}
# Wrong values left in the block of the dates with its first date empty:
# the block is empty, so none of them is looked at.
EMPTY_BLOCK_ERRORS = {'date_interval': '0', 'date_unit': 'years',
                      'date_weekdays': ['7'], 'date_pattern': '{year} ' * 20,
                      'date_month_names': 'x' * 401}


@pytest.fixture
def any_added_series(any_added_series):
    """The series of the other tests, in a language with month names."""
    any_added_series.language = Language.objects.get_or_create(
      code='en', defaults={'name': 'English'})[0]
    any_added_series.save()
    return any_added_series


@pytest.fixture
def adding_client(client, any_indexer):
    """A client logged in as an indexer who can reserve."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    return client


@pytest.fixture
def add_values(any_added_indicia_publisher, any_added_brand):
    """Values typed in the add forms besides the numbering."""
    return {
      'number_of_issues': '3',
      'indicia_publisher': str(any_added_indicia_publisher.id),
      'brand_emblem': str(any_added_brand.id),
      'indicia_frequency': 'monthly',
      'price': '1.00 USD',
      'page_count': '36',
      'rating': 'all ages',
      'comments': 'test',
    }


def _url(series, method='number'):
    """Return the address of an add form."""
    return reverse('add_multiple_issues',
                   kwargs={'series_id': series.id, 'method': method})


def _numbering(method):
    """Return what each add form needs besides the number of issues."""
    return {'number': {},
            'volume': {'issues_per_volume': '12'},
            'year': {'first_year': '1990', 'issues_per_year': '12'},
            'year_volume': {'first_year': '1990',
                            'issues_per_cycle': '12'}}[method]


class _FormReader(HTMLParser):
    """Read what a browser posts from the form sent to an address."""

    def __init__(self, action):
        """Read the form whose action, without its anchor, is action."""
        super().__init__(convert_charrefs=True)
        self.action = action
        self.inside = False
        self.values = {}
        self.select = None
        self.multiple = False
        self.first_option = None
        self.textarea = None

    def handle_starttag(self, tag, attrs):
        """Take the value of a control, as the browser would send it."""
        attrs = dict(attrs)
        if tag == 'form':
            self.inside = (attrs.get('action', '').split('#')[0] ==
                           self.action)
        if not self.inside or 'disabled' in attrs:
            return
        name = attrs.get('name')
        if tag == 'input' and name:
            kind = attrs.get('type', 'text')
            if kind in ('submit', 'button', 'image', 'reset', 'file'):
                return
            if kind in ('checkbox', 'radio') and 'checked' not in attrs:
                return
            default = 'on' if kind in ('checkbox', 'radio') else ''
            self.values.setdefault(name, []).append(
              attrs.get('value', default))
        elif tag == 'select' and name:
            self.select = name
            self.multiple = 'multiple' in attrs
            self.first_option = None
            self.values.setdefault(name, [])
        elif tag == 'option' and self.select:
            if self.first_option is None:
                self.first_option = attrs.get('value', '')
            if 'selected' in attrs:
                self.values[self.select].append(attrs.get('value', ''))
        elif tag == 'textarea' and name:
            self.textarea = name
            self.values[name] = ['']

    def handle_endtag(self, tag):
        """Close a form, a list or a text box."""
        if tag == 'form':
            self.inside = False
        elif tag == 'select' and self.select:
            # A single list with nothing selected sends its first choice.
            if (not self.values[self.select] and not self.multiple and
                    self.first_option is not None):
                self.values[self.select] = [self.first_option]
            self.select = None
        elif tag == 'textarea' and self.textarea:
            # The browser drops the line break that opens a text box.
            text = self.values[self.textarea][0]
            if text.startswith('\n'):
                self.values[self.textarea] = [text[1:]]
            self.textarea = None

    def handle_data(self, data):
        """Take the text of a text box."""
        if self.textarea:
            self.values[self.textarea][0] += data


def _rendered(response, action):
    """Return the values the form of a page sends, name by name."""
    reader = _FormReader(action)
    reader.feed(response.content.decode())
    return reader.values


def _post(client, response, action, changes, button='add'):
    """Post the form of a page as rendered, with some values changed."""
    data = _rendered(response, action)
    for name, value in changes.items():
        data[name] = value if isinstance(value, list) else [value]
    data[button] = ['']
    return client.post(action, data)


def _shape_of_850(series, method, add_values):
    """Return a post without the date keys, as the tests of #850 send."""
    data = dict(add_values, **_numbering(method))
    data.update({
      'publisher_id': series.publisher.id,
      'year_began': series.year_began,
      'issue_credit_revisions-TOTAL_FORMS': 0,
      'issue_credit_revisions-INITIAL_FORMS': 0,
    })
    return data


def _saved(revision):
    """Return the values of a new issue revision, field by field."""
    values = {name: getattr(revision, name) for name in REVISION_FIELDS}
    values['indicia_publisher'] = (revision.indicia_publisher.name
                                   if revision.indicia_publisher else None)
    values['brand_emblem'] = sorted(
      revision.brand_emblem.values_list('name', flat=True))
    values['indicia_printer'] = sorted(
      revision.indicia_printer.values_list('name', flat=True))
    values['credits'] = list(revision.issue_credit_revisions.values_list(
      'creator__name', 'credit_type__name'))
    values['after'] = revision.after
    return values


def _new_revisions(series):
    """Return the issue revisions added to a series, in their order."""
    return list(IssueRevision.objects.filter(series=series, issue=None)
                .order_by('revision_sort_code'))


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
def test_add_forms_keep_the_fields_of_today(
      adding_client, any_added_series, method):
    """V1: the fields of today stay, in the order of today, and so does the
    credits row, right before the field "editing"."""
    response = adding_client.get(_url(any_added_series, method))

    fields = list(response.context['form'].fields)
    assert ([name for name in fields if name not in DATE_KEYS] ==
            FIELDS_OF_TODAY[method] + SHARED_FIELDS)
    assert fields == FIELDS_OF_TODAY[method] + DATE_KEYS + SHARED_FIELDS
    names = re.findall(r' name="([^"]+)"', response.content.decode())
    credits_row = names[names.index('page_count_uncertain') + 1:
                        names.index('editing')]
    assert 'issue_credit_revisions-0-creator' in credits_row
    assert all(name.startswith('issue_credit_revisions-')
               for name in credits_row)


@pytest.mark.django_db
@pytest.mark.parametrize('shape', ['rendered', '850', 'wrong block'])
@pytest.mark.parametrize('method', METHODS)
def test_add_without_dates_saves_what_it_saved_before(
      adding_client, any_added_series, add_values, method, shape):
    """V3: with the first date empty the add saves what it saved before."""
    series = any_added_series
    action = _url(series, method)
    if shape == '850':
        response = adding_client.post(
          action, _shape_of_850(series, method, add_values))
    else:
        values = dict(add_values, **_numbering(method))
        if shape == 'wrong block':
            values.update(EMPTY_BLOCK_ERRORS)
        response = _post(adding_client, adding_client.get(action), action,
                         values)

    assert response.status_code == 302
    assert response['Location'] == reverse('editing')
    changeset = Changeset.objects.get(change_type=CTYPES['issue_add'],
                                      issuerevisions__series=series,
                                      issuerevisions__revision_sort_code=0)
    assert changeset.state == states.PENDING
    revisions = _new_revisions(series)
    assert [revision.changeset_id for revision in revisions] == \
        [changeset.id] * 3
    for position, revision in enumerate(revisions):
        number, volume, no_volume, with_number = NUMBERED[method][position]
        assert _saved(revision) == dict(
          SAVED_OF_TODAY, number=number, volume=volume, no_volume=no_volume,
          display_volume_with_number=with_number,
          revision_sort_code=position)
        assert (revision.publication_date, revision.key_date) == ('', '')


# The fields of the bulk edit form at 53568040, in their order.
BULK_EDIT_FIELDS_OF_TODAY = (
  ['no_title', 'volume', 'display_volume_with_number', 'no_volume',
   'volume_not_printed'] + SHARED_FIELDS[:6] +
  ['publication_date', 'key_date'] + SHARED_FIELDS[6:])

ENGLISH = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
           'August', 'September', 'October', 'November', 'December']
# The texts of twelve monthlies from 1990-01-15, written as
# '{month} {year}'.
MONTHLY = [('%s 1990' % name, '1990-%02d-00' % month)
           for month, name in enumerate(ENGLISH, 1)]

DATES_DO_NOT_FIT = ('The dates do not fit: they go past the year 2099 or '
                    'too many dates are left out.')
FIRST_DATE_NEEDED = ('Enter a first publication date or a first on-sale date '
                     'to preview the dates.')
KEY_DATE_EMPTY = (
  'The key date is empty: the page writes it only from a publication date '
  'that it can read. Enter the key date as YYYY-MM-DD, with 00 for an '
  'unknown month or day.')
KEY_DATE_FOR_ON_SALE = (
  'The key date is empty, but there is an on-sale date. Enter the key date '
  'as YYYY-MM-DD, with 00 for an unknown month or day.')
FIRST_DATE_WRONG = (
  'The date "%s" is not valid: the month and the day must exist. Enter it '
  'as YYYY-MM-DD or YYYY-MM.')
KEY_DATE_WRONG = (
  'The key date "%s" is not valid: the day must exist, in a year from 1700 '
  'to 2099. Enter it as YYYY-MM-DD, with 00 for an unknown month or day.')
ON_SALE_WRONG = (
  'The on-sale date "%s" is not valid: the day must exist, in a year from '
  '1800 to 2099. Enter it as YYYY-MM-DD or YYYY-MM or YYYY.')
NO_DAY_NOTE = ('These dates have no day: issues of the same month, or of '
               'the same year, get the same text, and the same key date '
               'unless an on-sale date gives the day.')
NOT_A_CHOICE = 'Select a valid choice. %s is not one of the available choices.'


def _dated(add_values, method='number', **changes):
    """Return the values of V4: 12 issues, monthly from 1990-01-15."""
    values = dict(add_values, number_of_issues='12', first_date='1990-01-15',
                  **_numbering(method))
    values.update(changes)
    return values


def _list(client, series, add_values, method='number', **changes):
    """Fill in the block of the dates and select Submit: the list."""
    action = _url(series, method)
    return _post(client, client.get(action), action,
                 _dated(add_values, method, **changes))


def _rows(response, action):
    """Return the rows of the list of a page as the page sends them."""
    values = _rendered(response, action)
    return [{'day': values['dates-%d-day' % row][0],
             'publication_date': values['dates-%d-publication_date' % row][0],
             'key_date': values['dates-%d-key_date' % row][0],
             'skip': 'dates-%d-skip' % row in values}
            for row in range(int(values['dates-TOTAL_FORMS'][0]))]


def _texts(rows):
    """Return the publication date and key date of each row."""
    return [(row['publication_date'], row['key_date']) for row in rows]


def _words(response):
    """Return the text of a page with its runs of spaces made one."""
    return ' '.join(response.content.decode().split())


def _form_action(response, action):
    """Return the address, anchor included, of the form sent to action."""
    return [address for address in re.findall(
              r'<form action="([^"]*)"', response.content.decode())
            if address.split('#')[0] == action][0]


def _saved_dates(series):
    """Return the two dates of each new issue revision, in order."""
    return [(revision.publication_date, revision.key_date)
            for revision in _new_revisions(series)]


def _counts():
    """Return the number of changes and of issue revisions."""
    return Changeset.objects.count(), IssueRevision.objects.count()


def _compare_page(client, series):
    """Return the compare page of the add, with plain line breaks."""
    changeset = _new_revisions(series)[0].changeset
    response = client.get(reverse('compare', kwargs={'id': changeset.id}))
    return response.content.decode().replace('\r\n', '\n')


@pytest.mark.django_db
def test_bulk_edit_has_no_date_fields(any_added_series):
    """V2: the bulk edit keeps its fields; the date fields are not there."""
    bulk_edit = get_bulk_issue_revision_form(any_added_series, 'bulk_edit')
    add = get_bulk_issue_revision_form(any_added_series, 'number')

    assert list(bulk_edit().fields) == BULK_EDIT_FIELDS_OF_TODAY
    assert set(DATE_KEYS) <= set(add().fields)


def test_bulk_edit_class_carries_no_date_block():
    """
    The block of the dates belongs to the add forms only: the bulk edit
    form neither declares its fields nor has its checks.
    """
    add_forms = [issue_forms.WholeNumberIssueRevisionForm,
                 issue_forms.PerVolumeIssueRevisionForm,
                 issue_forms.PerYearIssueRevisionForm,
                 issue_forms.PerYearVolumeIssueRevisionForm]
    bulk_edit = issue_forms.BulkEditIssueRevisionForm
    date_methods = ['_ignore_empty_dates', '_clean_dates']

    # The class has the uncertain tick from the model; the form of the bulk
    # edit does not show it.
    own_keys = set(DATE_KEYS) - {'on_sale_date_uncertain'}
    assert not own_keys & set(bulk_edit.base_fields)
    assert not [name for name in date_methods if hasattr(bulk_edit, name)]
    for form in add_forms:
        assert set(DATE_KEYS) <= set(form.base_fields)
        assert all(hasattr(form, name) for name in date_methods)


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
def test_first_submit_with_dates_shows_the_list(
      adding_client, any_added_series, add_values, method):
    """V4, V6: the first Submit with a first date shows the list only."""
    before = _counts()

    response = _list(adding_client, any_added_series, add_values, method)

    assert response.status_code == 200
    rows = _rows(response, _url(any_added_series, method))
    assert [row['day'] for row in rows] == ['1990-%02d-15' % month
                                            for month in range(1, 13)]
    assert _texts(rows) == MONTHLY
    assert not any(row['skip'] for row in rows)
    assert '12 issues, from 1990-01 to 1990-12.' in _words(response)
    assert _counts() == before


class _LabelReader(HTMLParser):
    """Read the labels of a page and the ids of its controls."""

    def __init__(self):
        """Start with no label and no control."""
        super().__init__(convert_charrefs=True)
        self.labels = {}
        self.ids = {}
        self.label = None

    def handle_starttag(self, tag, attrs):
        """Note a control by name, or open a label."""
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('name'):
            self.ids[attrs['name']] = attrs.get('id')
        elif tag == 'label':
            self.label = attrs.get('for')
            self.labels[self.label] = ''

    def handle_endtag(self, tag):
        """Close a label."""
        if tag == 'label':
            self.label = None

    def handle_data(self, data):
        """Take the text of a label."""
        if self.label is not None:
            self.labels[self.label] += data


@pytest.mark.django_db
def test_each_control_of_the_list_has_a_label(
      adding_client, any_added_series, add_values):
    """Each box and tick of the list has a label with its purpose and day,
    for a screen reader."""
    page = _list(adding_client, any_added_series, add_values)
    reader = _LabelReader()
    reader.feed(page.content.decode())

    for row, month in enumerate(range(1, 13)):
        day = '1990-%02d' % month
        for name, words in [('publication_date', 'Publication date of'),
                            ('key_date', 'Keydate of'),
                            ('skip', 'No issue on')]:
            control = reader.ids['dates-%d-%s' % (row, name)]
            assert control
            assert ' '.join(reader.labels.get(control, '').split()) == \
                '%s %s' % (words, day)


def _names_on_a_narrow_screen(page):
    """Return the names that the cells of each row of the list show only on
    a narrow screen, where the headings are hidden: the name and whether a
    screen reader skips it."""
    listed = page.content.decode().split('No issue</td>')
    assert listed[0].count('<thead class="max-sm:hidden">') == 1
    rows = re.findall('<tr>.*?</tr>', listed[1], re.S)
    return [[(' '.join(name.split()), 'aria-hidden="true"' in attributes)
             for attributes, name in re.findall(
               r'<span class="sm:hidden"([^>]*)>(.*?)</span>', row, re.S)]
            for row in rows]


@pytest.mark.django_db
@pytest.mark.parametrize('method, volume', [
  ('number', []), ('volume', [('Volume', False)])])
def test_each_cell_of_the_list_has_a_name_on_a_narrow_screen(
      adding_client, any_added_series, add_values, method, volume):
    """Under 640 pixels the cells stand one under the other, so that no
    heading is above them: each one shows its own name. A box has a label
    for screen readers, so its name is not read a second time. A date
    without an issue has text, not boxes: the name is read."""
    action = _url(any_added_series, method)
    page = _list(adding_client, any_added_series, add_values, method,
                 number_of_issues='2', first_on_sale_date='1989-11',
                 on_sale_date_uncertain='on')

    page = _post(adding_client, page, action, {'dates-1-skip': 'on'},
                 button='preview')

    dates = ['Publication date', 'Keydate', 'On-sale date (uncertain)']
    with_issue = (volume + [('Number', False)] +
                  [(name, True) for name in dates + ['No issue']])
    without = [(name, False) for name in dates] + [('No issue', True)]
    assert _names_on_a_narrow_screen(page) == [
      with_issue, without, with_issue]


@pytest.mark.django_db
def test_date_not_uncertain_has_its_plain_name_on_a_narrow_screen(
      adding_client, any_added_series, add_values):
    """Without the tick the name of the on-sale date says no "uncertain".
    A date without an issue and without an on-sale date names no such
    date."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='1')

    page = _post(adding_client, page, action, {'dates-0-skip': 'on'},
                 button='preview')

    without, with_issue = _names_on_a_narrow_screen(page)
    assert ('On-sale date', True) in with_issue
    assert without == [('Publication date', False), ('Keydate', False),
                       ('No issue', True)]


@pytest.mark.django_db
def test_boxes_of_the_ten_character_dates_leave_room_for_the_text(
      adding_client, any_added_series, add_values):
    """From 640 to 1023 pixels the key date and the on-sale date are no
    wider than their ten characters need, and the publication date has at
    least the room of a text such as 30 September 1996."""
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='1')

    boxes = {re.search('name="dates-0-([^"]*)"', box)[1]:
             re.findall('class="([^"]*)"', box)
             for box in re.findall('<input type="text" name="dates-0-.*?>',
                                   page.content.decode(), re.S)}
    assert boxes == {'publication_date': ['w-full sm:min-w-44'],
                     'key_date': ['sm:w-36 lg:w-auto'],
                     'on_sale_date': ['sm:w-36 lg:w-auto']}


@pytest.mark.django_db
def test_list_wider_than_the_screen_scrolls_in_a_box(
      adding_client, any_added_series, add_values):
    """From 640 pixels the list is a table, which a phone held sideways is
    too narrow for: it scrolls in a box, and the page does not. The column
    of the grid lets the box be narrower than the table; relative keeps the
    labels for screen readers, which are out of the flow, in the box."""
    content = _words(_list(adding_client, any_added_series, add_values,
                           number_of_issues='2'))

    box = ('<div class="grid grid-cols-[minmax(0,1fr)_auto]"> '
           '<div class="relative overflow-y-auto">')
    assert content.count(box) == 1
    listed = content.split(box)[1].split('</div>')[0].strip()
    assert listed.startswith('<table class="w-full">')
    assert listed.endswith('</table>')
    assert listed.count('type="checkbox"') == 2


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
def test_issue_to_add_after_is_not_wider_than_the_screen(
      adding_client, any_added_series, method):
    """The names in the list "Add these issues after" are long: the list
    does not push the form out of a narrow screen."""
    content = adding_client.get(
      _url(any_added_series, method)).content.decode()

    box = re.search('<select name="after"[^>]*>', content)[0]
    assert 'max-w-[calc(100vw-0.5rem)]' in re.search(
      'class="([^"]*)"', box)[1].split()


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
def test_list_posted_as_rendered_saves_its_dates(
      adding_client, any_added_series, add_values, method):
    """V5, V6: the list posted as shown saves its dates, in order."""
    action = _url(any_added_series, method)
    page = _list(adding_client, any_added_series, add_values, method)

    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_dates(any_added_series) == MONTHLY
    revisions = _new_revisions(any_added_series)
    assert revisions[0].changeset.state == states.PENDING


@pytest.mark.django_db
def test_preview_dates_shows_the_list_and_saves_nothing(
      adding_client, any_added_series, add_values):
    """V7: Preview Dates shows the list, pressed twice too, saving nothing."""
    action = _url(any_added_series)
    before = _counts()

    first = _post(adding_client, adding_client.get(action), action,
                  _dated(add_values), button='preview')
    second = _post(adding_client, first, action, {}, button='preview')

    for page in (first, second):
        assert page.status_code == 200
        assert _texts(_rows(page, action)) == MONTHLY
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['preview', 'add'])
@pytest.mark.parametrize('method', METHODS)
def test_first_list_opens_in_sight(
      adding_client, any_added_series, add_values, method, button):
    """The list is far below the top of the page. The address of the form
    ends in #dates-preview from the empty page on, so that the first list
    opens in sight too. An answer without a list has no such place and
    opens at its top, where its error is."""
    action = _url(any_added_series, method)
    empty = adding_client.get(action)

    with_error = _post(adding_client, empty, action,
                       _dated(add_values, method, number_of_issues='abc'),
                       button=button)
    with_list = _post(adding_client, empty, action,
                      _dated(add_values, method), button=button)

    for page in (empty, with_error, with_list):
        assert _form_action(page, action) == action + '#dates-preview'
    assert 'id="dates-preview"' not in empty.content.decode()
    assert with_error.context['form'].errors
    assert 'id="dates-preview"' not in with_error.content.decode()
    assert 'dates-TOTAL_FORMS' in _rendered(with_list, action)
    assert 'id="dates-preview"' in with_list.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('weekdays', [[], ['2']])
def test_weekly_dates_of_a_year(adding_client, any_added_series, add_values,
                                weekdays):
    """V8: 52 weeklies from Wednesday 1990-01-03, ticked or not."""
    action = _url(any_added_series)

    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='52', first_date='1990-01-03',
                 date_unit='weeks', date_weekdays=weekdays,
                 date_pattern='{day} {month} {year}')

    rows = _rows(page, action)
    assert len(rows) == 52
    assert rows[-1] == {'day': '1990-12-26',
                        'publication_date': '26 December 1990',
                        'key_date': '1990-12-26', 'skip': False}


@pytest.mark.django_db
@pytest.mark.parametrize('interval, note', [
  ('1', True), ('3', True), ('12', False)])
def test_note_of_a_monthly_written_with_its_year_only(
      adding_client, any_added_series, add_values, interval, note):
    """Every month or every 3 months written {year}: the issues of a year
    get the same text, which the note says. One issue a year gets none."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='5', date_interval=interval,
                 date_pattern='{year}')

    texts = _texts(_rows(page, action))
    assert texts[0] == ('1990', '1990-00-00')
    assert (len(set(texts)) < 5) == note
    assert (NO_DAY_NOTE in _words(page)) == note
    page = _post(adding_client, page, action, {'page_count': 'abc'})
    assert (NO_DAY_NOTE in _words(page)) == note


@pytest.mark.django_db
def test_note_counts_the_dates_with_an_issue_only(
      adding_client, any_added_series, add_values):
    """December 1990 has no issue, January and February 1991 written {year}
    have the same key date: the note says it."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='2', first_date='1990-12',
                 date_pattern='{year}')
    assert NO_DAY_NOTE not in _words(page)

    page = _post(adding_client, page, action, {'dates-0-skip': 'on'},
                 button='preview')

    assert [row['key_date'] for row in _rows(page, action)] == [
      '1990-00-00', '1991-00-00', '1991-00-00']
    assert NO_DAY_NOTE in _words(page)


@pytest.mark.django_db
def test_equal_days_typed_by_hand_have_no_note(
      adding_client, any_added_series, add_values):
    """Two issues with the same on-sale day typed by hand have the same
    key date, but a day: the note about dates without a day would be
    wrong."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='2', first_date='',
                 first_on_sale_date='1990-01-20')

    page = _post(adding_client, page, action,
                 {'dates-1-on_sale_date': '1990-01-20',
                  'dates-1-key_date': '1990-01-20'}, button='preview')

    assert [row['key_date'] for row in _rows(page, action)] == [
      '1990-01-20', '1990-01-20']
    assert NO_DAY_NOTE not in _words(page)


NEW_LIST = ('Nothing is saved yet. This list is new: check it, then select '
            'Submit new Issues again.')
ROW_ERROR = 'Nothing is saved yet. The row of %s has an error: correct it.'


@pytest.mark.django_db
@pytest.mark.parametrize('button, said', [('add', True), ('preview', False)])
def test_submit_that_shows_a_new_list_says_so(
      adding_client, any_added_series, add_values, button, said):
    """A Submit without a list, or with another rule than that of the
    list, saves nothing: a sentence above the list says it. Preview Dates,
    which never saves, does not need it."""
    action = _url(any_added_series)
    before = _counts()

    page = _post(adding_client, adding_client.get(action), action,
                 _dated(add_values), button)
    assert (NEW_LIST in _words(page)) == said
    page = _post(adding_client, page, action, {'date_interval': '2'}, button)

    words = _words(page)
    assert (NEW_LIST in words) == said
    if said:
        assert words.index(NEW_LIST) < words.index('Keydate')
    assert 'has an error: correct it' not in words
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['add', 'preview'])
@pytest.mark.parametrize('change', [{}, {'date_interval': '2'},
                                    {'page_count': 'abc'}])
def test_first_row_with_an_error_is_named_above_the_list(
      adding_client, any_added_series, add_values, change, button):
    """Wrong key dates in the rows of May and July: the sentence above
    the list names May, also in a new list and beside an error of the
    form."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action, dict(change, **{
      'dates-4-key_date': 'abc', 'dates-6-key_date': 'abc'}), button)

    words = _words(page)
    assert ROW_ERROR % '1990-05' in words
    assert words.count('has an error: correct it') == 1
    assert words.index('has an error: correct it') < words.index('Keydate')
    assert NEW_LIST not in words
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('dates, wrong', [
  ({'first_date': '1990-01-03'}, 'first_date'),
  ({'first_date': '1990-01-03', 'first_on_sale_date': '1990-01-01'},
   'first_date'),
  ({'first_date': '', 'first_on_sale_date': '1990-01-03'},
   'first_on_sale_date')])
def test_first_date_on_a_weekday_not_ticked_is_refused(
      adding_client, any_added_series, add_values, dates, wrong):
    """A Wednesday with only Monday ticked is not the date of the first
    issue: no other day is guessed, the page asks for it. For months the
    ticks count for nothing."""
    action = _url(any_added_series)
    before = _counts()

    page = _list(adding_client, any_added_series, add_values,
                 date_unit='weeks', date_interval='2', date_weekdays=['0'],
                 **dates)

    assert page.context['form'].errors == {wrong: [
      'The weekday of this date (Wed) is not ticked in On weekdays.']}
    assert 'dates-TOTAL_FORMS' not in _rendered(page, action)
    assert _counts() == before
    page = _post(adding_client, page, action, {'date_unit': 'months'},
                 button='preview')
    assert page.context['form'].errors == {}


@pytest.mark.django_db
@pytest.mark.parametrize('unit', ['weeks', 'days'])
def test_dates_without_a_day_get_a_note(adding_client, any_added_series,
                                        add_values, unit):
    """Days or weeks written without {day}: a note above the list, which
    is saved as before."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='5', first_date='1990-01-03',
                 date_unit=unit)

    words = _words(page)
    assert NO_DAY_NOTE in words
    assert words.index(NO_DAY_NOTE) < words.index('Keydate')
    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_dates(any_added_series) == \
        [('January 1990', '1990-01-00')] * 5


@pytest.mark.django_db
@pytest.mark.parametrize('changes', [
  {},
  {'date_unit': 'weeks', 'date_pattern': '{day} {month} {year}'},
  {'date_unit': 'days', 'date_pattern': '{day} {month} {year}'}])
def test_dates_with_a_day_or_monthly_have_no_note(
      adding_client, any_added_series, add_values, changes):
    """Months, or days and weeks written with {day}: the list, no note."""
    page = _list(adding_client, any_added_series, add_values, **changes)

    assert len(_rows(page, _url(any_added_series))) == 12
    assert NO_DAY_NOTE not in _words(page)


@pytest.mark.django_db
def test_corrected_date_is_saved_as_typed(adding_client, any_added_series,
                                          add_values):
    """V9: a corrected date stays through Preview Dates and is saved."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action,
                 {'dates-1-publication_date': 'February-March 1990'},
                 button='preview')
    assert _rows(page, action)[1]['publication_date'] == \
        'February-March 1990'
    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_dates(any_added_series)[:3] == [
      ('January 1990', '1990-01-00'),
      ('February-March 1990', '1990-02-00'),
      ('March 1990', '1990-03-00')]


@pytest.mark.django_db
def test_date_ticked_no_issue_moves_the_issues_on(
      adding_client, any_added_series, add_values):
    """V10: a date ticked No issue moves the next issues to later dates.
    It is not counted as an issue on a page with an error either."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action, {'dates-1-skip': 'on'})

    assert page.status_code == 200
    assert _counts() == before
    rows = _rows(page, action)
    assert len(rows) == 13
    assert [row['skip'] for row in rows] == [False, True] + [False] * 11
    issues = [(day, revision.number)
              for row, day, revision in page.context['dates_rows']
              if revision is not None]
    assert (issues[1][0].isoformat(), str(issues[1][1])) == \
        ('1990-03-15', '2')
    assert _texts(rows)[-1] == ('January 1991', '1991-01-00')
    assert '12 issues, from 1990-01 to 1991-01.' in _words(page)

    page = _post(adding_client, page, action, {'page_count': 'abc'})

    assert page.context['form'].errors['page_count'] == ['Enter a number.']
    assert '12 issues, from 1990-01 to 1991-01.' in _words(page)

    response = _post(adding_client, page, action, {'page_count': ''})

    assert response.status_code == 302
    assert _saved_dates(any_added_series) == \
        MONTHLY[:1] + MONTHLY[2:] + [('January 1991', '1991-01-00')]


@pytest.mark.django_db
def test_tick_sent_as_zero_reads_the_same_everywhere(
      adding_client, any_added_series, add_values):
    """A tick sent as '0' is a tick both where the list is compared and
    where its dates are taken: the list comes back with the tick, nothing
    is saved, and posted as shown the issues leave that date out."""
    row = IssueDateRowForm({'day': '1990-02-15', 'skip': '0'})
    assert row.is_valid()
    assert (row['skip'].value(), row.cleaned_data['skip']) == (True, True)
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action, {'dates-1-skip': '0'})

    assert page.status_code == 200
    assert _counts() == before
    assert [row['skip'] for row in _rows(page, action)] == \
        [False, True] + [False] * 11
    response = _post(adding_client, page, action, {'dates-1-skip': '0'})
    assert response.status_code == 302
    assert _saved_dates(any_added_series) == \
        MONTHLY[:1] + MONTHLY[2:] + [('January 1991', '1991-01-00')]


@pytest.mark.django_db
@pytest.mark.parametrize('written, change, texts', [
  ('{month} {year}', {'number_of_issues': '10'}, MONTHLY[:10]),
  ('{month} {year}', {'date_pattern': '{day} {month} {year}'},
   [('15 %s 1990' % name, '1990-%02d-15' % month)
    for month, name in enumerate(ENGLISH, 1)]),
  # The sign between the texts of the rule, in a text itself.
  ('{month} | {year}', {'date_pattern': '{month} {year}'}, MONTHLY)])
def test_changed_form_shows_the_list_again(
      adding_client, any_added_series, add_values, written, change, texts):
    """V11: a form changed after its list shows a new list, saves nothing."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 date_pattern=written)
    before = _counts()

    response = _post(adding_client, page, action, change)

    assert response.status_code == 200
    assert _texts(_rows(response, action)) == texts
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('change, field, error', [
  ({'dates-0-key_date': 'abc'}, 'key_date', KEY_DATE_WRONG % 'abc'),
  ({'dates-0-key_date': '1990-19-00'}, 'key_date',
   KEY_DATE_WRONG % '1990-19-00'),
  ({'dates-0-key_date': '1990-02-31'}, 'key_date',
   KEY_DATE_WRONG % '1990-02-31'),
  ({'dates-0-key_date': ''}, 'key_date', KEY_DATE_EMPTY)])
def test_wrong_row_is_shown_with_its_error(
      adding_client, any_added_series, add_values, change, field, error):
    """V12: a row with a wrong date is shown again with its error, at the
    box and in the sentence above the list; once corrected, it is saved."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    response = _post(adding_client, page, action, change)

    assert response.status_code == 200
    assert response.context['dates_formset'][0].errors[field] == [error]
    words = unescape(_words(response))
    assert '%s %s' % (ROW_ERROR % '1990-01', error) in words
    assert words.count(error) == 2
    assert error in ' '.join(unescape(_row_of(
      response.content.decode(), 'dates-0-key_date')).split())
    assert _rows(response, action)[0]['key_date'] == change['dates-0-key_date']
    assert _counts() == before
    response = _post(adding_client, response, action,
                     {'dates-0-key_date': '1990-01-00'})
    assert response.status_code == 302


@pytest.mark.django_db
def test_ticked_row_is_not_checked(adding_client, any_added_series,
                                   add_values):
    """V12: the texts of a row ticked No issue are kept, not checked."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    page = _post(adding_client, page, action,
                 {'dates-0-key_date': 'abc', 'dates-0-skip': 'on'})
    assert _rows(page, action)[0] == {
      'day': '1990-01-15', 'publication_date': 'January 1990',
      'key_date': 'abc', 'skip': True}

    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_dates(any_added_series) == \
        MONTHLY[1:] + [('January 1991', '1991-01-00')]


@pytest.mark.django_db
def test_rows_without_publication_date_are_accepted(
      adding_client, any_added_series, add_values):
    """V13: a key date alone, no dates, and dots in a key date."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    response = _post(adding_client, page, action, {
      'dates-0-publication_date': '',
      'dates-1-publication_date': '', 'dates-1-key_date': '',
      'dates-2-key_date': '1990.01.00'})

    assert response.status_code == 302
    assert _saved_dates(any_added_series)[:3] == [
      ('', '1990-01-00'), ('', ''), ('March 1990', '1990-01-00')]


@pytest.mark.django_db
def test_date_block_errors_are_on_their_fields(any_added_series):
    """V14: the checks of the block put their errors on their fields."""
    form_class = get_bulk_issue_revision_form(any_added_series, 'number')
    data = {'number_of_issues': '401',
            'publisher_id': any_added_series.publisher.id,
            'first_date': '1690-01-01', 'date_interval': '1',
            'date_unit': 'months', 'date_pattern': '{month}',
            'date_month_names': ', '.join(ENGLISH[:11])}

    form = form_class(data)

    assert not form.is_valid()
    assert form.errors['first_date'] == [
      'The first publication date must be in the years 1700 to 2099.']
    assert form.errors['date_pattern'] == ['Include {year}.']
    assert form.errors['date_month_names'] == [
      'Enter the twelve month names, separated by commas.']
    assert form.errors['number_of_issues'] == [
      'With dates, at most 400 issues can be added at a time.']
    form = form_class(dict(data, number_of_issues='12',
                           first_date='1990-01-01', date_interval='',
                           date_unit='', date_pattern='{month} {year}',
                           date_month_names=', '.join(ENGLISH)))
    assert not form.is_valid()
    assert form.errors['date_interval'] == ['This field is required.']
    assert form.errors['date_unit'] == ['This field is required.']
    assert form_class(dict(data, first_date='')).is_valid()


@pytest.mark.django_db
@pytest.mark.parametrize('name', ['', '  '])
def test_an_empty_month_name_among_twelve_is_refused(any_added_series, name):
    """V14: twelve names are not enough when one of them is empty."""
    data = {'number_of_issues': '12',
            'publisher_id': any_added_series.publisher.id,
            'first_date': '1990-01-01', 'date_interval': '1',
            'date_unit': 'months', 'date_pattern': '{month} {year}',
            'date_month_names': ','.join(ENGLISH[:4] + [name] + ENGLISH[5:])}

    form = get_bulk_issue_revision_form(any_added_series, 'number')(data)

    assert not form.is_valid()
    assert form.errors['date_month_names'] == [
      'Enter the twelve month names, separated by commas.']


def _row_of(html, name):
    """Return the table row of a page that holds the field name."""
    field = html.index('name="%s"' % name)
    start = html.rindex('<tr', 0, field)
    return html[start:html.index('</tr>', field)]


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
def test_interval_and_unit_share_one_row(adding_client, any_added_series,
                                         method):
    """The number and the unit of "Repeat every" are side by side, the
    help text of the unit under them."""
    html = adding_client.get(_url(any_added_series, method)).content.decode()

    row = _row_of(html, 'date_interval')
    assert 'Repeat every' in row
    assert 'name="date_unit"' in row
    assert row.index('name="date_interval"') < row.index('name="date_unit"')
    assert html.count('name="date_unit"') == 1
    assert 'For weeks, tick the weekdays below.' in row
    unit = re.search('<select[^>]*name="date_unit"[^>]*>', row).group()
    assert 'aria-label="Unit of the interval"' in unit


@pytest.mark.django_db
def test_errors_of_interval_and_unit_show_in_their_row(
      adding_client, any_added_series, add_values):
    """A missing number and a missing unit both show in that row."""
    response = _list(adding_client, any_added_series, add_values,
                     date_interval='', date_unit='')

    row = _row_of(response.content.decode(), 'date_interval')
    assert row.count('This field is required.') == 2


@pytest.mark.django_db
def test_preview_without_first_date_asks_for_it(
      adding_client, any_added_series, add_values):
    """V15: Preview Dates without a first date asks for it."""
    action = _url(any_added_series)
    before = _counts()

    response = _post(adding_client, adding_client.get(action), action,
                     add_values, button='preview')

    assert response.status_code == 200
    assert response.context['form'].errors['first_date'] == [
      FIRST_DATE_NEEDED]
    assert _counts() == before


def _proposed_month_names(client, series, code):
    """Return the month names in the form for a series in a language."""
    series.language = Language.objects.get_or_create(
      code=code, defaults={'name': code})[0]
    series.save()
    action = _url(series)
    return _rendered(client.get(action), action)['date_month_names'][0]


@pytest.mark.django_db
@pytest.mark.parametrize('code, first, last', [
  ('en', 'January', 'December'), ('it', 'gennaio', 'dicembre'),
  ('no', 'januar', 'desember'), ('zh', '一月', '十二月'),
  ('in', 'Januari', 'Desember'), ('iw', 'ינואר', 'דצמבר'),
  ('sr', 'јануар', 'децембар'), ('sh', 'januar', 'decembar'),
  ('hr', 'siječanj', 'prosinac')])
def test_month_names_follow_the_language_of_the_series(
      adding_client, any_added_series, code, first, last):
    """V16: the month names are proposed in the language of the series."""
    names = _proposed_month_names(
      adding_client, any_added_series, code).split(', ')

    assert len(names) == 12
    assert (names[0], names[-1]) == (first, last)


@pytest.mark.django_db
@pytest.mark.parametrize('code', ['XZZ', 'zxx', 'la'])
def test_month_names_without_a_known_language_are_left_to_the_editor(
      adding_client, any_added_series, code):
    """Without month names of the language the box is empty: never the
    English ones."""
    assert _proposed_month_names(
      adding_client, any_added_series, code) == ''


def _names_to_read(page, field):
    """Return the month names that a page gives its script on a field."""
    tag = re.search(r'<input[^>]* id="id_%s"[^>]*>' % field,
                    page.content.decode()).group()
    return re.search(r'data-month-names="([^"]*)"', tag).group(1)


@pytest.mark.django_db
def test_forms_give_the_script_the_month_names_to_read(
      adding_client, any_added_series, add_values):
    """The add form, the form of a new issue and that of an edited one
    have the month names of the language of the series, alone and after a
    day, for the key date that the script writes."""
    _croatian(any_added_series)
    names = gcddates.month_names_read('hr')
    assert 'listopad,listopada' in names
    pages = [(adding_client.get(_url(any_added_series, method)),
              'date_month_names')
             for method in ('number', 'volume', 'year', 'year_volume')]
    pages.append((adding_client.get(reverse('add_issue', kwargs={
      'series_id': any_added_series.id})), 'publication_date'))
    page = _list(adding_client, any_added_series, add_values)
    _post(adding_client, page, _url(any_added_series), {})
    revision = _new_revisions(any_added_series)[0]
    pages.append((adding_client.get(reverse('edit_revision', kwargs={
      'model_name': 'issue', 'id': revision.id})), 'publication_date'))

    for page, field in pages:
        assert _names_to_read(page, field) == names, page.request['PATH_INFO']


def _croatian(series):
    """Give a series Croatian, whose month names change after a day."""
    series.language = Language.objects.get_or_create(
      code='hr', defaults={'name': 'Croatian'})[0]
    series.save()


WITH_DAY = {'date_pattern': '{day}. {month} {year}.',
            'first_date': '1990-01-15'}


@pytest.mark.django_db
def test_month_names_follow_the_written_form(
      adding_client, any_added_series, add_values):
    """Croatian writes "siječanj 1990" but "15. siječnja 1990": names that
    the editor did not change follow the day in the written form, both
    ways, and the box shows them."""
    _croatian(any_added_series)
    action = _url(any_added_series)

    page = _list(adding_client, any_added_series, add_values, **WITH_DAY)
    assert _texts(_rows(page, action))[0] == (
      '15. siječnja 1990.', '1990-01-15')
    assert _rendered(page, action)['date_month_names'][0].startswith(
      'siječnja, veljače, ')

    page = _post(adding_client, page, action,
                 {'date_pattern': '{month} {year}'})
    assert _texts(_rows(page, action))[0] == ('siječanj 1990', '1990-01-00')
    assert _rendered(page, action)['date_month_names'][0].startswith(
      'siječanj, veljača, ')

    page = _post(adding_client, page, action, WITH_DAY)
    response = _post(adding_client, page, action, {})
    assert response.status_code == 302
    assert _saved_dates(any_added_series)[0] == (
      '15. siječnja 1990.', '1990-01-15')


@pytest.mark.django_db
@pytest.mark.parametrize('typed', [
  ', '.join(name.upper() for name in ENGLISH),
  # The names of the form without a day, typed under a form with it.
  'siječanj, veljača, ožujak, travanj, svibanj, lipanj, srpanj, kolovoz, '
  'rujan, listopad, studeni, prosinac'])
def test_month_names_typed_by_the_editor_stay(
      adding_client, any_added_series, add_values, typed):
    """Names that the editor changed stay when the written form changes,
    also after several lists."""
    _croatian(any_added_series)
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values, **WITH_DAY)

    for changes in ({'date_month_names': typed}, {'price': '2.00 USD'},
                    {'date_pattern': '{day} {month} {year}'}):
        page = _post(adding_client, page, action, changes, button='preview')
        assert page.context['form'].errors == {}
        assert _rendered(page, action)['date_month_names'] == [typed]

    assert _texts(_rows(page, action))[0] == (
      '15 %s 1990' % typed.split(', ')[0], '1990-01-15')


@pytest.mark.django_db
@pytest.mark.parametrize('field, value', [
  ('date_pattern', '{month} {year}' + ' ' * 5 + 'x' * 100),
  ('number_of_issues', ''), ('number_of_issues', '0'),
  ('number_of_issues', 'abc')])
@pytest.mark.parametrize('button', ['add', 'preview'])
def test_wrong_field_under_a_list_has_its_error(
      adding_client, any_added_series, add_values, field, value, button):
    """A field that fails its own check has its error; the list stays and
    nothing is saved."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    shown = _texts(_rows(page, action))
    before = _counts()

    page = _post(adding_client, page, action, {field: value}, button=button)

    assert page.status_code == 200
    assert field in page.context['form'].errors
    assert _counts() == before
    assert _texts(_rows(page, action)) == shown


@pytest.mark.django_db
@pytest.mark.parametrize('names', ['', 'only, two'])
def test_month_names_are_asked_only_when_they_are_written(
      adding_client, any_added_series, add_values, names):
    """A date written with the year alone needs no month names."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 date_month_names=names)
    assert page.context['form'].errors['date_month_names'] == [
      'Enter the twelve month names, separated by commas.']

    page = _post(adding_client, page, action, {'date_pattern': '{year}'})

    assert page.context['form'].errors == {}
    assert _texts(_rows(page, action))[0] == ('1990', '1990-00-00')


@pytest.mark.django_db
def test_dates_past_2099_are_refused(adding_client, any_added_series,
                                     add_values):
    """V17: dates that go past 2099 give an error and save nothing."""
    before = _counts()

    response = _list(adding_client, any_added_series, add_values,
                     first_date='2099-06-01')

    assert response.status_code == 200
    assert response.context['form'].errors['first_date'] == [
      DATES_DO_NOT_FIT]
    assert 'dates-TOTAL_FORMS' not in _rendered(
      response, _url(any_added_series))
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('change', [
  {'dates-%d-day' % row: '1990-%02d-16' % (row + 1) for row in range(12)}])
def test_tampered_list_is_shown_again(adding_client, any_added_series,
                                      add_values, change):
    """V18: a list that is not the list of the form is made again."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    response = _post(adding_client, page, action, change)

    assert response.status_code == 200
    assert [row['day'] for row in _rows(response, action)] == \
        ['1990-%02d-15' % month for month in range(1, 13)]
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('field, value, error', [
  ('date_weekdays', '7', NOT_A_CHOICE % '7'),
  ('date_weekdays', '-1', NOT_A_CHOICE % '-1'),
  ('date_weekdays', 'x', NOT_A_CHOICE % 'x'),
  ('date_interval', '0', 'Ensure this value is greater than or equal to 1.'),
  ('date_interval', '1.5', 'Enter a whole number.')])
def test_tampered_rule_is_refused_on_its_field(
      adding_client, any_added_series, add_values, field, value, error):
    """A weekday or an interval that the form does not offer is refused
    on its field before any date is made; nothing is saved."""
    before = _counts()

    response = _list(adding_client, any_added_series, add_values,
                     date_unit='weeks', **{field: value})

    assert response.status_code == 200
    assert response.context['form'].errors[field] == [error]
    assert 'dates-TOTAL_FORMS' not in _rendered(
      response, _url(any_added_series))
    assert _counts() == before


@pytest.mark.django_db
def test_compare_page_shows_the_dates(adding_client, any_added_series,
                                      add_values):
    """V19: the approver sees the two dates of each new issue."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    _post(adding_client, page, action, {})

    content = _compare_page(adding_client, any_added_series)

    assert '<th> Publication Date </th>\n  <th> Key Date </th>' in content
    for publication_date, key_date in MONTHLY:
        assert '<td> %s\n  <td> %s\n' % (publication_date, key_date) \
            in content
    assert 'publication date, key date and notes' not in content
    assert 'Keep in mind that notes will always be blank.' in content


@pytest.mark.django_db
def test_compare_page_of_an_add_without_dates(
      adding_client, any_added_series, add_values):
    """V20: the compare page of an add without dates is that of today."""
    adding_client.post(_url(any_added_series), _shape_of_850(
      any_added_series, 'number', add_values))

    content = _compare_page(adding_client, any_added_series)

    assert 'Publication Date' not in content
    assert '<tr>\n  <th> Volume </th>' in content
    assert '<th> Display Number </th>\n  <th> Preview </th>' in content
    assert ('Keep in mind that publication date, key date and notes will '
            'always be blank.\n</p>') in content


@pytest.mark.django_db
def test_compare_page_spaces_the_cells_of_the_dated_issues(
      adding_client, any_added_series, add_values):
    """The cells of the table of the dated issues on the compare page are
    spaced apart, as on the other tables of the change pages."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    _post(adding_client, page, action, {})

    content = _compare_page(adding_client, any_added_series)

    assert '<tr class="[&>th]:px-1.5">\n  <th> Volume </th>' in content
    assert content.count('<tr class="[&>td]:px-1.5">\n  <td> ') == 12


@pytest.mark.django_db
def test_compare_page_keeps_a_wide_table_in_a_box_that_scrolls(
      adding_client, any_added_series, add_values):
    """On a narrow screen the table of the new issues with their dates is
    wider than the screen: it scrolls in its box, and the page does not."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    _post(adding_client, page, action, {})

    content = _compare_page(adding_client, any_added_series)

    assert content.count('<div class="overflow-y-auto">') == 1
    box = content.split('<div class="overflow-y-auto">')[1].split('</div>')[0]
    assert box.strip().startswith('<table>')
    assert box.strip().endswith('</table>')
    assert '<th> On-sale Date </th>' in box
    assert box.count('<tr class="[&>td]:px-1.5">') == 12


# What the credits row of the add form shows when it is checked with
# nothing in it: no creator, no credit description, and the credit type
# taken away by its form.
EMPTY_CREDIT_ERRORS = ['This field is required.',
                       'This field cannot be null.']
CREDIT_ROW = 'issue_credit_revisions-0-'


@pytest.fixture
def editing_credit_type():
    """The credit type of the credits of an issue: the only choice of the
    list of the credits row, which a browser posts."""
    return CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': CREDIT_TYPES['editing']})[0]


def _creator_name(name):
    """Return a creator name to credit, of a creator of its own."""
    return CreatorNameDetail.objects.create(
      name=name, in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0],
      creator=Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create()))


@pytest.mark.django_db
@pytest.mark.parametrize('button, dated, shown', [
  ('preview', True, '12 issues, from 1990-01 to 1990-12.'),
  ('add', True, '12 issues, from 1990-01 to 1990-12.'),
  ('preview', False, FIRST_DATE_NEEDED)])
def test_untouched_credits_row_shows_no_errors(
      adding_client, any_added_series, add_values, editing_credit_type,
      button, dated, shown):
    """The page shown again by the dates has no error on the credits row
    the person left untouched, though its credit type is posted."""
    action = _url(any_added_series)
    page = adding_client.get(action)
    assert _rendered(page, action)[CREDIT_ROW + 'credit_type'] == \
        [str(editing_credit_type.id)]

    response = _post(adding_client, page, action,
                     _dated(add_values) if dated else add_values,
                     button=button)

    assert response.status_code == 200
    assert shown in _words(response)
    for error in EMPTY_CREDIT_ERRORS:
        assert error not in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('credit, field, error', [
  ({}, 'credit_name', 'This field is required.'),
  ({'credit_name': 'associate editor', 'credited_as': 'Some Name'},
   '__all__',
   'Is credited needs to be selected when entering a name as credited.')])
def test_filled_credit_is_checked_when_the_issues_are_submitted(
      adding_client, any_added_series, add_values, editing_credit_type,
      credit, field, error):
    """A credit filled in on the page of the list is checked when the
    issues are submitted: its error is shown and nothing is saved."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()
    credit = dict(credit, creator=str(_creator_name('Some Editor').id))

    response = _post(adding_client, page, action, {
      CREDIT_ROW + name: value for name, value in credit.items()})

    assert response.status_code == 200
    assert response.context['credits_formset'][0].errors[field] == [error]
    assert error in response.content.decode()
    assert _counts() == before


# What an editor types in the list of the twelve monthlies: February with
# another text, March with another key date, "No issue" on April.
TYPED = {'dates-1-publication_date': 'February-March 1990',
         'dates-2-key_date': '1990-03-15', 'dates-3-skip': 'on'}
FEBRUARY = ('February-March 1990', '1990-02-00')
MARCH = ('March 1990', '1990-03-15')
# The list as typed, and the dates of its twelve issues.
TYPED_LIST = MONTHLY[:1] + [FEBRUARY, MARCH] + MONTHLY[3:]
TYPED_DATES = (MONTHLY[:1] + [FEBRUARY, MARCH] + MONTHLY[4:] +
               [('January 1991', '1991-01-00')])
NOT_IN_LIST = ('The new list does not have these dates. What you typed '
               'for them:')


def _ticked(rows):
    """Return the days of the rows ticked No issue."""
    return [row['day'] for row in rows if row['skip']]


def _numbers(response):
    """Return the volume and number cells of the list, row by row, without
    the names that they show on a narrow screen."""
    listed = re.sub('<span class="sm:hidden">[^<]*</span>', '',
                    response.content.decode().split('Keydate</td>')[1])
    return [tuple(' '.join(re.sub('<[^>]*>', '', cell).split())
                  for cell in re.findall('<td.*?</td>', row, re.S)[1:3])
            for row in re.findall('<tr>.*?</tr>', listed, re.S)][:12]


def _left_out(response):
    """Return the lines about typed dates that the new list lacks."""
    words = _words(response)
    if NOT_IN_LIST not in words:
        return []
    lines = words.split(NOT_IN_LIST)[1].split('</ul>')[0]
    return [line.strip() for line in re.findall('<li>(.*?)</li>', lines)]


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
def test_error_of_the_form_keeps_the_list_as_typed(
      adding_client, any_added_series, add_values, method):
    """An error in the form above the list shows the error and the list
    as typed, with the numbers of its issues; once it is corrected, the
    issues are saved with the typed dates."""
    action = _url(any_added_series, method)
    page = _list(adding_client, any_added_series, add_values, method)
    numbers = _numbers(page)
    assert all(number for volume, number in numbers)
    before = _counts()

    page = _post(adding_client, page, action,
                 dict(TYPED, number_of_issues=''))

    assert page.context['form'].errors['number_of_issues'] == [
      'This field is required.']
    assert 'dates-TOTAL_FORMS' in _rendered(page, action)
    assert _texts(_rows(page, action)) == TYPED_LIST
    assert _ticked(_rows(page, action)) == ['1990-04-15']
    assert _numbers(page) == numbers
    assert '12 issues, from 1990-01 to 1990-12.' in _words(page)
    page = _post(adding_client, page, action, {'number_of_issues': '12'})
    assert _ticked(_rows(page, action)) == ['1990-04-15']
    assert _counts() == before
    response = _post(adding_client, page, action, {})
    assert response.status_code == 302
    assert _saved_dates(any_added_series) == TYPED_DATES


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['add', 'preview'])
@pytest.mark.parametrize('change, field, error', [
  ({'page_count': 'abc'}, 'page_count', 'Enter a number.'),
  ({'date_interval': '0'}, 'date_interval',
   'Ensure this value is greater than or equal to 1.'),
  ({'date_pattern': '{month}'}, 'date_pattern', 'Include {year}.'),
  ({'first_date': 'abc'}, 'first_date', FIRST_DATE_WRONG % 'abc'),
  ({'first_date': '2099-06-01'}, 'first_date', DATES_DO_NOT_FIT)])
def test_each_error_of_the_form_keeps_the_list(
      adding_client, any_added_series, add_values, button, change, field,
      error):
    """An error of any part of the form, the block of the dates included,
    is shown with the list as typed, for both buttons."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action, dict(TYPED, **change),
                 button=button)

    assert page.context['form'].errors[field] == [error]
    assert error in unescape(page.content.decode())
    assert 'dates-TOTAL_FORMS' in _rendered(page, action)
    assert _texts(_rows(page, action)) == TYPED_LIST
    assert _ticked(_rows(page, action)) == ['1990-04-15']
    assert _counts() == before


@pytest.mark.django_db
def test_preview_with_the_first_date_deleted_keeps_the_list(
      adding_client, any_added_series, add_values):
    """Preview Dates asks for a first date above the list as typed."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action, dict(TYPED, first_date=''),
                 button='preview')

    assert page.context['form'].errors['first_date'] == [
      FIRST_DATE_NEEDED]
    assert 'dates-TOTAL_FORMS' in _rendered(page, action)
    assert _texts(_rows(page, action)) == TYPED_LIST


@pytest.mark.django_db
def test_error_of_a_credit_keeps_the_list(
      adding_client, any_added_series, add_values, editing_credit_type):
    """A credit with an error is shown with the list as typed."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action, dict(TYPED, **{
      CREDIT_ROW + 'creator': str(_creator_name('Some Editor').id)}))

    assert page.context['credits_formset'][0].errors['credit_name'] == [
      'This field is required.']
    assert 'dates-TOTAL_FORMS' in _rendered(page, action)
    assert _texts(_rows(page, action)) == TYPED_LIST


@pytest.mark.django_db
def test_errors_of_the_form_and_of_a_date_show_together(
      adding_client, any_added_series, add_values):
    """A wrong date in the list shows its error beside that of the form."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action,
                 {'page_count': 'abc', 'dates-0-key_date': 'xyz'})

    assert page.context['form'].errors['page_count'] == ['Enter a number.']
    assert 'dates-0-key_date' in _rendered(page, action)
    assert _rows(page, action)[0]['key_date'] == 'xyz'
    assert KEY_DATE_WRONG % 'xyz' in \
        unescape(_row_of(page.content.decode(), 'dates-0-key_date'))


@pytest.mark.django_db
def test_page_with_an_error_of_the_form_opens_at_its_top(
      adding_client, any_added_series, add_values):
    """A post from the list opens the next page at the list. When the
    form above the list has an error, the page opens at its top, where
    the error is; an error in the list still opens the list."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    form_error = _post(adding_client, page, action, {'page_count': 'abc'})
    row_error = _post(adding_client, page, action,
                      {'dates-0-key_date': 'abc'})

    assert 'dates-TOTAL_FORMS' in _rendered(form_error, action)
    assert 'id="dates-preview"' not in form_error.content.decode()
    assert 'id="dates-preview"' in row_error.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['add', 'preview'])
@pytest.mark.parametrize('change, texts', [
  ({'number_of_issues': '10'}, TYPED_DATES[:3] + MONTHLY[3:11]),
  ({'date_pattern': '{day} {month} {year}'},
   [('15 January 1990', '1990-01-15'), (FEBRUARY[0], '1990-02-15'),
    ('15 March 1990', MARCH[1])] +
   [('15 %s 1990' % name, '1990-%02d-15' % month)
    for month, name in enumerate(ENGLISH[3:], 4)] +
   [('15 January 1991', '1991-01-15')])])
def test_changed_form_keeps_the_typed_dates(
      adding_client, any_added_series, add_values, button, change, texts):
    """A form changed after its list makes a new list: the dates typed by
    hand and the ticks stay on their days, the others are written anew."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    # Typed, then seen in a second list: still known as typed by hand.
    page = _post(adding_client, page, action, TYPED, button='preview')
    before = _counts()

    page = _post(adding_client, page, action, change, button=button)

    assert _texts(_rows(page, action)) == texts
    assert _ticked(_rows(page, action)) == ['1990-04-15']
    assert _left_out(page) == []
    assert _counts() == before


@pytest.mark.django_db
def test_typed_dates_that_the_new_list_lacks_are_named(
      adding_client, any_added_series, add_values):
    """Typed dates and ticks on days that the new list does not have are
    written above it, so that nothing typed goes away unseen."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action,
                 dict(TYPED, first_date='1990-03-15'))

    assert _texts(_rows(page, action))[:3] == [MARCH] + MONTHLY[3:5]
    assert _ticked(_rows(page, action)) == ['1990-04-15']
    assert _left_out(page) == ['1990-02-15: February-March 1990']
    page = _post(adding_client, page, action, {'first_date': '1990-06-15'})
    assert _left_out(page) == ['1990-03-15: Keydate 1990-03-15',
                               '1990-04-15: No issue']
    page = _post(adding_client, page, action, {}, button='preview')
    assert _left_out(page) == []


# February ticked "No issue" in the list of the twelve monthlies, then
# April: with February as well, or in its place.
FEBRUARY_AND_APRIL = {'dates-3-skip': 'on'}
APRIL_FOR_FEBRUARY = {'dates-1-skip': [], 'dates-3-skip': 'on'}


@pytest.mark.django_db
@pytest.mark.parametrize('error_between', [False, True])
@pytest.mark.parametrize('ticks, numbers', [
  (FEBRUARY_AND_APRIL, ['1', '', '2', '', '3']),
  (APRIL_FOR_FEBRUARY, ['1', '2', '3', '', '4'])])
def test_ticks_changed_with_submit_show_the_numbers_first(
      adding_client, any_added_series, add_values, ticks, numbers,
      error_between):
    """Ticks give the issues other dates: Submit shows the list with the
    new numbers before it saves them, also after an error in the form."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    page = _post(adding_client, page, action, {'dates-1-skip': 'on'})
    assert [number for volume, number in _numbers(page)[:5]] == [
      '1', '', '2', '3', '4']
    before = _counts()

    if error_between:
        page = _post(adding_client, page, action,
                     dict(ticks, page_count='abc'))
        assert page.context['form'].errors['page_count'] == [
          'Enter a number.']
        ticks = {'page_count': '36'}
    page = _post(adding_client, page, action, ticks)

    assert page.status_code == 200
    assert _counts() == before
    assert [number for volume, number in _numbers(page)[:5]] == numbers
    shown = [(number, text) for (volume, number), text in zip(
      _numbers(page), _texts(_rows(page, action))) if number]
    response = _post(adding_client, page, action, {})
    assert response.status_code == 302
    assert [(revision.number, (revision.publication_date, revision.key_date))
            for revision in _new_revisions(any_added_series)
            ][:len(shown)] == shown


@pytest.mark.django_db
@pytest.mark.parametrize('method, old, new, numbers', [
  ('number', ('', '10'), ('', '20'), [('', '21'), ('', '22')]),
  ('volume', ('1', '4'), ('1', '6'), [('1', '7'), ('1', '8')]),
  ('volume', ('1', '4'), ('2', '4'), [('2', '5'), ('2', '6')]),
  ('year', ('', '4/1990'), ('', '6/1990'),
   [('', '7/1990'), ('', '8/1990')]),
  ('year_volume', ('1', '4/1990'), ('2', '4/1990'),
   [('2', '5/1990'), ('2', '6/1990')])])
def test_last_issue_changed_after_the_list_shows_the_numbers_first(
      adding_client, any_added_series, add_values, method, old, new,
      numbers):
    """The numbers go on from the last issue of the series. When it gets
    another number or volume after the list was made, Submit shows the new
    numbers before it saves them."""
    last_issue = Issue.objects.create(
      series=any_added_series, volume=old[0], number=old[1], sort_code=1)
    action = _url(any_added_series, method)
    first_year = {'first_year': ''} if 'year' in method else {}
    page = _list(adding_client, any_added_series, add_values, method,
                 number_of_issues='2', **first_year)
    assert _numbers(page) != numbers
    before = _counts()
    last_issue.volume, last_issue.number = new
    last_issue.save()

    page = _post(adding_client, page, action, {})

    assert page.status_code == 200
    assert _counts() == before
    assert _numbers(page) == numbers
    response = _post(adding_client, page, action, {})
    assert response.status_code == 302
    assert [(revision.volume, revision.number)
            for revision in _new_revisions(any_added_series)] == numbers


@pytest.mark.django_db
@pytest.mark.parametrize('step_between', [
  {}, {'button': 'preview'}, {'changes': {'page_count': 'abc'}}])
@pytest.mark.parametrize('method', METHODS)
def test_first_dates_emptied_after_the_list_say_so_before_saving(
      adding_client, any_added_series, add_values, method, step_between):
    """The list says that its dates are saved. When both first dates are
    emptied above it, Submit says that the issues get no dates, names what
    was typed in the list and saves nothing; the next Submit adds the
    issues without dates."""
    action = _url(any_added_series, method)
    page = _list(adding_client, any_added_series, add_values, method,
                 first_on_sale_date='1990-01-20')
    before = _counts()
    emptied = {'first_date': '', 'first_on_sale_date': '',
               'dates-1-key_date': '1990-02-19', 'dates-3-skip': 'on'}
    if step_between:
        page = _post(adding_client, page, action,
                     dict(emptied, **step_between.get('changes', {})),
                     button=step_between.get('button', 'add'))
        assert page.context['form'].errors
        assert 'dates-TOTAL_FORMS' in _rendered(page, action)

    page = _post(adding_client, page, action, dict(emptied, page_count='36'))

    assert page.status_code == 200
    assert _counts() == before
    assert page.context['form'].errors == {}
    assert _form_action(page, action) == action + '#dates-preview'
    assert 'id="dates-preview"' in page.content.decode()
    words = _words(page)
    assert '<td class="px-1">Volume</td>' not in words
    assert ('There is no first date now: the issues get no dates. Nothing '
            'is saved yet. To add them without dates, select Submit new '
            'Issues again.') in words
    assert re.findall('<li>(.*?)</li>', words.split(
      'What you typed in the list:')[1].split('</ul>')[0]) == [
        '1990-02-15: Keydate 1990-02-19', '1990-04-15: No issue']
    assert 'dates-TOTAL_FORMS' not in _rendered(page, action)
    response = _post(adding_client, page, action, {})
    assert response.status_code == 302
    assert _saved_dates(any_added_series) == [('', '')] * 12
    assert _saved_on_sale(any_added_series) == [(None, None, None)] * 12


@pytest.mark.django_db
def test_first_dates_emptied_under_an_untouched_list(
      adding_client, any_added_series, add_values):
    """With nothing typed in the list, no line names anything."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action, {'first_date': ''})

    assert 'There is no first date now' in _words(page)
    assert 'What you typed' not in _words(page)


@pytest.mark.django_db
@pytest.mark.parametrize('change, field, error', [
  ({'dates-0-key_date': 'xyz'}, 'key_date', KEY_DATE_WRONG % 'xyz'),
  ({'dates-0-key_date': ''}, 'key_date', KEY_DATE_EMPTY),
  ({'dates-0-on_sale_date': '1799'}, 'on_sale_date',
   ON_SALE_WRONG % '1799')])
@pytest.mark.parametrize('button, form_change', [
  ('preview', {}), ('add', {'number_of_issues': '10'})])
def test_new_list_shows_the_error_of_a_typed_date(
      adding_client, any_added_series, add_values, change, field, error,
      button, form_change):
    """A wrong date typed in a row has its error in each list that shows
    it, not only after Submit."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action, dict(change, **form_change),
                 button=button)

    assert page.context['dates_formset'][0].errors[field] == [error]
    assert error in unescape(page.content.decode())
    assert page.context['dates_formset'].total_error_count() == 1


@pytest.mark.django_db
def test_date_without_an_issue_has_no_boxes(
      adding_client, any_added_series, add_values):
    """Nothing can be typed on a date shown as No issue, where it would
    not be saved. Its texts stay, and the boxes are back with the issue."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    page = _post(adding_client, page, action, {
      'dates-1-skip': 'on', 'dates-1-key_date': '1990-02-20'})

    def kinds(page):
        """Return the type of each control of the dates of two rows."""
        return [re.search('<input type="([a-z]+)" name="dates-%d-%s"' % (
                  row, name), page.content.decode())[1]
                for row in (0, 1) for name in IssueDateRowForm.DATES]

    assert kinds(page) == ['text'] * 3 + ['hidden'] * 3
    row = re.findall('<tr>.*?</tr>', page.content.decode().split(
      'Keydate</td>')[1], re.S)[1]
    # The names of the cells, which only a narrow screen shows.
    row = re.sub('<span class="sm:hidden".*?</span>', '', row, flags=re.S)
    assert ' '.join(re.sub('<[^>]*>', ' ', row).split()) == (
      '1990-02 February 1990 1990-02-20 No issue on 1990-02')
    assert 'None' not in row
    page = _post(adding_client, page, action, {'page_count': 'abc'})
    assert kinds(page) == ['text'] * 3 + ['hidden'] * 3
    page = _post(adding_client, page, action,
                 {'page_count': '36', 'dates-1-skip': []})

    assert kinds(page) == ['text'] * 6
    assert _texts(_rows(page, action))[1] == ('February 1990', '1990-02-20')


@pytest.mark.django_db
@pytest.mark.parametrize('error', [False, True])
@pytest.mark.parametrize('change', [
  {'dates-1-day': 'abc'}, {'dates-1-day': []}, {'dates-TOTAL_FORMS': '0'},
  {'dates-TOTAL_FORMS': 'abc'}, {'dates-TOTAL_FORMS': '13'},
  {'dates-0-by_rule': []}, {'dates-0-by_rule': '|'},
  {'dates-%d-number' % row: '' for row in range(12)}])
def test_list_not_as_the_page_wrote_it_saves_nothing(
      adding_client, any_added_series, add_values, change, error):
    """A posted list that lacks a part, which no page sends, is answered
    with a page: the error of the form, then the list made again."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    listed = _texts(_rows(page, action))
    before = _counts()
    if error:
        change = dict(change, page_count='abc')

    page = _post(adding_client, page, action, change)

    assert page.status_code == 200
    assert _counts() == before
    if error:
        assert 'page_count' in page.context['form'].errors
        page = _post(adding_client, page, action, {'page_count': '36'})
        assert page.status_code == 200
        assert _counts() == before
    assert _texts(_rows(page, action)) == listed


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['add', 'preview'])
@pytest.mark.parametrize('typed', [
  {'publication_date': '15 February 1990', 'key_date': '1990-02-15'},
  {'on_sale_date': '1990-02-20'},
  {'publication_date': '15 February 1990', 'key_date': '1990-02-15',
   'on_sale_date': '1990-02-20'}])
def test_typed_date_equal_to_a_middle_rule_stays(
      adding_client, any_added_series, add_values, typed, button):
    """A date typed by hand stays on its day also when the form was, for
    one list, such that it writes the same date; the others go back."""
    action = _url(any_added_series)
    first = _list(adding_client, any_added_series, add_values,
                  first_on_sale_date='1990-01')
    middle = {'date_pattern': '{day} {month} {year}',
              'first_on_sale_date': '1990-01-20'}
    back = {'date_pattern': '{month} {year}', 'first_on_sale_date': '1990-01'}
    boxes = {'dates-1-%s' % name: text for name, text in typed.items()}
    page = _post(adding_client, first, action, boxes, button='preview')

    page = _post(adding_client, page, action, middle, button=button)
    # Shown again as it is, and with an error in the form.
    page = _post(adding_client, page, action, {}, button='preview')
    page = _post(adding_client, page, action, {'page_count': 'abc'})
    page = _post(adding_client, page, action, dict(back, page_count='36'),
                 button=button)

    expected = _rendered(first, action)
    expected.update((name, [text]) for name, text in boxes.items())
    values = _rendered(page, action)
    for row in range(12):
        for name in IssueDateRowForm.DATES:
            box = 'dates-%d-%s' % (row, name)
            assert values[box] == expected[box], box


@pytest.mark.django_db
@pytest.mark.parametrize('change', [{}, {'number_of_issues': '10'}])
def test_typed_date_put_back_follows_the_rule_again(
      adding_client, any_added_series, add_values, change):
    """A box typed back to the date of the frequency is not a correction:
    it follows the next change of the form, also when the typed date went
    into a new list before."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    page = _post(adding_client, page, action,
                 dict(change, **{'dates-1-key_date': '1990-02-15'}),
                 button='preview')
    assert _texts(_rows(page, action))[1][1] == '1990-02-15'
    page = _post(adding_client, page, action,
                 {'dates-1-key_date': '1990-02-00'}, button='preview')

    page = _post(adding_client, page, action,
                 {'date_pattern': '{day} {month} {year}'})

    assert _texts(_rows(page, action))[1] == (
      '15 February 1990', '1990-02-15')


@pytest.mark.django_db
def test_error_page_does_not_save_the_list_of_before(
      adding_client, any_added_series, add_values):
    """A form changed together with an error does not save the list of
    before the change: once the error is corrected, a new list is shown."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action, {
      'page_count': 'abc', 'date_pattern': '{day} {month} {year}'})
    assert 'dates-TOTAL_FORMS' in _rendered(page, action)
    assert _texts(_rows(page, action)) == MONTHLY
    page = _post(adding_client, page, action, {'page_count': '36'})

    assert page.status_code == 200
    assert _texts(_rows(page, action))[0] == ('15 January 1990', '1990-01-15')
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('change', [
  {'page_count': 'abc'}, {'date_pattern': '{month}'}])
def test_note_of_dates_without_a_day_stays_with_an_error(
      adding_client, any_added_series, add_values, change):
    """The note about dates without a day stays above the list of a page
    with an error, also when the written form itself is wrong: the list
    still has these dates."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 date_unit='weeks')

    page = _post(adding_client, page, action, change)

    assert 'dates-TOTAL_FORMS' in _rendered(page, action)
    assert len(_rows(page, action)) == 12
    assert NO_DAY_NOTE in _words(page)


# A first date without its day, for a series that comes out by months.
DAY_NEEDED = 'Enter the day too, as YYYY-MM-DD: the dates need it.'


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
@pytest.mark.parametrize('interval, pattern', [
  ('1', '{month} {year}'), ('3', '{year}')])
def test_month_as_first_date_gives_the_list_of_its_first_day(
      adding_client, any_added_series, add_values, method, interval, pattern):
    """1990-01 with months is the same rule as 1990-01-01: the same rows,
    days and texts, on each of the four forms."""
    action = _url(any_added_series, method)
    changes = {'date_interval': interval, 'date_pattern': pattern}

    by_month, by_day = [
      _list(adding_client, any_added_series, add_values, method,
            first_date=first_date, **changes)
      for first_date in ('1990-01', '1990-01-01')]

    assert by_month.context['form'].errors == {}
    assert len(_rows(by_month, action)) == 12
    assert _rows(by_month, action) == _rows(by_day, action)


@pytest.mark.django_db
def test_month_as_first_date_saves_the_dates_of_its_list(
      adding_client, any_added_series, add_values):
    """The list made from 1990-01 is saved as it is shown."""
    page = _list(adding_client, any_added_series, add_values,
                 first_date='1990-01')

    response = _post(adding_client, page, _url(any_added_series), {})

    assert response.status_code == 302
    assert _saved_dates(any_added_series) == MONTHLY


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['add', 'preview'])
@pytest.mark.parametrize('changes', [
  {'date_unit': 'days'}, {'date_unit': 'weeks'},
  {'date_unit': 'weeks', 'date_weekdays': ['2']},
  {'date_pattern': '{day} {month} {year}'}])
def test_month_as_first_date_is_refused_where_a_day_is_needed(
      adding_client, any_added_series, add_values, changes, button):
    """Days, weeks and a date written with its day cannot start from a
    month: no day is guessed, the page asks for it and saves nothing."""
    action = _url(any_added_series)
    before = _counts()

    page = _post(adding_client, adding_client.get(action), action,
                 _dated(add_values, first_date='1990-01', **changes), button)

    assert page.status_code == 200
    assert page.context['form'].errors['first_date'] == [DAY_NEEDED]
    assert _rendered(page, action)['first_date'] == ['1990-01']
    assert 'dates-TOTAL_FORMS' not in _rendered(page, action)
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('name', ['first_date', 'first_on_sale_date'])
@pytest.mark.parametrize('typed', [
  '1990', '1990-13', '01-1990', '1990-02-31'])
def test_first_date_that_is_no_month_and_no_day_is_refused(
      adding_client, any_added_series, add_values, name, typed):
    """Only YYYY-MM-DD and YYYY-MM are a first date; the error names the
    wrong date, says why it is wrong and how to enter it."""
    page = _list(adding_client, any_added_series, add_values,
                 **{name: typed})

    assert page.context['form'].errors[name] == [FIRST_DATE_WRONG % typed]
    assert FIRST_DATE_WRONG % typed in unescape(page.content.decode())


def _days_shown(response):
    """Return the text of the first cell of each row of the list."""
    listed = response.content.decode().split('No issue</td>')[1]
    cells = re.findall(r'<tr>\s*<td.*?</td>', listed, re.S)
    return [' '.join(re.sub('<[^>]*>', '', cell).split()) for cell in cells]


@pytest.mark.django_db
def test_day_of_the_first_date_changes_no_text_of_a_monthly(
      adding_client, any_added_series, add_values):
    """1990-01-15 and 1990-01 give a monthly the same texts."""
    by_day, by_month = [
      _texts(_rows(_list(adding_client, any_added_series, add_values,
                         first_date=first_date), _url(any_added_series)))
      for first_date in ('1990-01-15', '1990-01')]

    assert by_day == by_month == MONTHLY


@pytest.mark.django_db
def test_first_date_changed_to_its_month_names_the_typed_dates(
      adding_client, any_added_series, add_values):
    """From 1990-01-15 to 1990-01 the days are others: the typed dates
    and the ticks are named above the new list."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action,
                 dict(TYPED, first_date='1990-01'))

    assert _texts(_rows(page, action)) == MONTHLY
    assert _left_out(page) == [
      '1990-02-15: February-March 1990',
      '1990-03-15: Keydate 1990-03-15',
      '1990-04-15: No issue']


@pytest.mark.django_db
@pytest.mark.parametrize('change', [{}, {'page_count': 'abc'}])
@pytest.mark.parametrize('rule, days, last', [
  ({}, ['1990-01', '1990-02'], '1990-12'),
  ({'date_pattern': '{day} {month} {year}'},
   ['Mon 1990-01-15', 'Thu 1990-02-15'], '1990-12-15'),
  ({'date_unit': 'weeks'}, ['Mon 1990-01-15', 'Mon 1990-01-22'],
   '1990-04-02')])
def test_list_shows_the_day_only_when_it_is_used(
      adding_client, any_added_series, add_values, rule, days, last, change):
    """A monthly whose dates have no day is listed by its months: no day
    that nobody needs is shown, in the rows, the labels and the summary. The
    same on a page with an error of the form."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values, **rule)
    page = _post(adding_client, page, action, change, button='preview')

    first = days[0].split()[-1]
    assert _days_shown(page)[:2] == days
    assert '12 issues, from %s to %s.' % (first, last) in _words(page)
    assert 'Publication date of %s</label>' % first in _words(page)


@pytest.mark.django_db
def test_month_as_first_date_then_a_day_in_the_written_form(
      adding_client, any_added_series, add_values):
    """A list made from 1990-01, then {day} in "Written as": the page asks
    for the day and keeps the list as typed."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_date='1990-01')

    page = _post(adding_client, page, action,
                 dict(TYPED, date_pattern='{day} {month} {year}'))

    assert page.context['form'].errors['first_date'] == [DAY_NEEDED]
    assert _texts(_rows(page, action)) == TYPED_LIST
    assert _ticked(_rows(page, action)) == ['1990-04-01']
    assert _days_shown(page)[0] == '1990-01'


@pytest.mark.django_db
def test_help_of_the_first_date_says_when_its_day_is_used(
      adding_client, any_added_series):
    """The form says that months need no day, and when the day counts."""
    row = _row_of(adding_client.get(_url(any_added_series))
                  .content.decode(), 'first_date')

    assert ('For months, YYYY-MM is enough: the day is used only when the '
            'date is written with {day}.') in ' '.join(row.split())


# The first on-sale date, alone or with the first publication date.
WEEKLY = {'date_unit': 'weeks', 'date_pattern': '{day} {month} {year}',
          'number_of_issues': '4'}


def _on_sale(response, action):
    """Return the on-sale date of each row of the list, as sent."""
    values = _rendered(response, action)
    return [values['dates-%d-on_sale_date' % row][0]
            for row in range(int(values['dates-TOTAL_FORMS'][0]))]


def _saved_on_sale(series):
    """Return the on-sale date of each new issue as saved, in numbers."""
    return [(revision.year_on_sale, revision.month_on_sale,
             revision.day_on_sale) for revision in _new_revisions(series)]


@pytest.mark.django_db
@pytest.mark.parametrize(
  'first_date, weekdays, first_on_sale, days, on_sale', [
    # Six days before, each week.
    ('1996-10-22', [], '1996-10-16',
     ['1996-10-22', '1996-10-29', '1996-11-05', '1996-11-12'],
     ['1996-10-16', '1996-10-23', '1996-10-30', '1996-11-06']),
    # Out on Tuesdays and Fridays, on sale the day before.
    ('1996-10-22', ['1', '4'], '1996-10-21',
     ['1996-10-22', '1996-10-25', '1996-10-29', '1996-11-01'],
     ['1996-10-21', '1996-10-24', '1996-10-28', '1996-10-31'])])
def test_weekly_on_sale_dates_keep_their_distance(
      adding_client, any_added_series, add_values, first_date, weekdays,
      first_on_sale, days, on_sale):
    """The on-sale date is as many days from the publication date as for
    the first issue; it is saved as a year, a month and a day."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_date=first_date, first_on_sale_date=first_on_sale,
                 date_weekdays=weekdays, **WEEKLY)

    assert [row['day'] for row in _rows(page, action)] == days
    assert [row['key_date'] for row in _rows(page, action)] == days
    assert _on_sale(page, action) == on_sale
    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_on_sale(any_added_series) == [
      tuple(int(part) for part in day.split('-')) for day in on_sale]
    assert [dates[1] for dates in _saved_dates(any_added_series)] == days


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
@pytest.mark.parametrize('first_on_sale, on_sale', [
  ('1989-11', ['1989-11', '1989-12', '1990-01', '1990-02']),
  ('1989-11-30', ['1989-11-30', '1989-12-30', '1990-01-30', '1990-02-28'])])
def test_monthly_on_sale_dates_follow_the_months(
      adding_client, any_added_series, add_values, method, first_on_sale,
      on_sale):
    """A monthly dated January 1990 and on sale in November 1989: each
    issue is on sale two months before; a month alone saves no day. The
    same on each of the four forms."""
    action = _url(any_added_series, method)
    page = _list(adding_client, any_added_series, add_values, method,
                 first_date='1990-01', first_on_sale_date=first_on_sale)

    assert _texts(_rows(page, action)) == MONTHLY
    assert _on_sale(page, action)[:4] == on_sale
    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_dates(any_added_series) == MONTHLY
    assert _saved_on_sale(any_added_series)[:4] == [
      tuple([int(part) for part in day.split('-')] + [None])[:3]
      for day in on_sale]


@pytest.mark.django_db
@pytest.mark.parametrize('first_on_sale, rule, on_sale, key_dates', [
  ('1996-10-16', {'date_unit': 'weeks'}, ['1996-10-16', '1996-10-23'],
   ['1996-10-16', '1996-10-23']),
  # A Friday, with Friday ticked.
  ('1996-10-18', {'date_unit': 'weeks', 'date_weekdays': ['4']},
   ['1996-10-18', '1996-10-25'], ['1996-10-18', '1996-10-25']),
  ('1989-11', {}, ['1989-11', '1989-12'], ['1989-11-00', '1989-12-00']),
  ('1989-11-30', {}, ['1989-11-30', '1989-12-30'],
   ['1989-11-30', '1989-12-30'])])
def test_on_sale_dates_alone_make_the_key_dates(
      adding_client, any_added_series, add_values, first_on_sale, rule,
      on_sale, key_dates):
    """Without a first publication date the publication dates are empty
    and the key dates are the on-sale dates. How the publication date is
    written is not looked at."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_date='', first_on_sale_date=first_on_sale,
                 number_of_issues='2', date_pattern='{month}',
                 date_month_names='x' * 401, **rule)

    assert page.context['form'].errors == {}
    assert _texts(_rows(page, action)) == [('', key) for key in key_dates]
    assert _on_sale(page, action) == on_sale
    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_dates(any_added_series) == [('', key) for key in key_dates]
    assert _saved_on_sale(any_added_series) == [
      tuple([int(part) for part in day.split('-')] + [None])[:3]
      for day in on_sale]


@pytest.mark.django_db
@pytest.mark.parametrize('first_date', ['', '1996-10-22'])
@pytest.mark.parametrize('first_on_sale, unit, error', [
  ('1996-10', 'weeks', DAY_NEEDED), ('1996-10', 'days', DAY_NEEDED),
  ('1799-12-31', 'months',
   'The first on-sale date must be in the years 1800 to 2099.'),
  ('2100-01', 'months',
   'The first on-sale date must be in the years 1800 to 2099.'),
  ('1996', 'months', FIRST_DATE_WRONG % '1996')])
def test_wrong_first_on_sale_date_is_refused(
      adding_client, any_added_series, add_values, first_date, first_on_sale,
      unit, error):
    """An on-sale date that the rule cannot use has its error on its own
    field, and nothing is saved."""
    before = _counts()

    page = _list(adding_client, any_added_series, add_values,
                 first_date=first_date, first_on_sale_date=first_on_sale,
                 date_unit=unit)

    assert page.context['form'].errors['first_on_sale_date'] == [error]
    assert 'dates-TOTAL_FORMS' not in _rendered(page, _url(any_added_series))
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('first_date, first_on_sale, field', [
  ('2099-12-08', '2099-12-20', 'first_on_sale_date'),
  ('2099-12-20', '2099-12-08', 'first_date'),
  ('', '2099-12-20', 'first_on_sale_date')])
def test_on_sale_dates_past_2099_are_refused(
      adding_client, any_added_series, add_values, first_date, first_on_sale,
      field):
    """Dates that go past 2099, by their distance too, are an error on
    the first date that is the later one: its dates end first."""
    page = _list(adding_client, any_added_series, add_values,
                 first_date=first_date, first_on_sale_date=first_on_sale,
                 **dict(WEEKLY, number_of_issues='3'))

    assert page.status_code == 200
    assert page.context['form'].errors == {field: [DATES_DO_NOT_FIT]}


@pytest.mark.django_db
def test_on_sale_boxes_take_a_day_a_month_or_a_year(
      adding_client, any_added_series, add_values):
    """With a first publication date alone, the on-sale boxes are there
    and empty; what is typed in them is saved as it was typed."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='4')
    assert _on_sale(page, action) == [''] * 4

    response = _post(adding_client, page, action, {
      'dates-0-on_sale_date': '1989-11-14', 'dates-1-on_sale_date': '1989-12',
      'dates-2-on_sale_date': '1990'})

    assert response.status_code == 302
    assert _saved_on_sale(any_added_series) == [
      (1989, 11, 14), (1989, 12, None), (1990, None, None),
      (None, None, None)]


@pytest.mark.django_db
@pytest.mark.parametrize('change, field, error', [
  ({'dates-0-on_sale_date': '1990-02-31'}, 'on_sale_date',
   ON_SALE_WRONG % '1990-02-31'),
  ({'dates-0-on_sale_date': '1990-13'}, 'on_sale_date',
   ON_SALE_WRONG % '1990-13'),
  ({'dates-0-on_sale_date': 'May'}, 'on_sale_date', ON_SALE_WRONG % 'May'),
  ({'dates-0-on_sale_date': '1799'}, 'on_sale_date', ON_SALE_WRONG % '1799'),
  ({'dates-0-on_sale_date': '2100-01-01'}, 'on_sale_date',
   ON_SALE_WRONG % '2100-01-01'),
  ({'dates-0-on_sale_date': '1989-11', 'dates-0-publication_date': '',
    'dates-0-key_date': ''}, 'key_date', KEY_DATE_FOR_ON_SALE)])
def test_wrong_on_sale_box_is_refused_but_on_a_ticked_row(
      adding_client, any_added_series, add_values, change, field, error):
    """A wrong on-sale date in the list is shown with its error; on a row
    ticked No issue it is not checked."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action, change)

    assert page.context['dates_formset'][0].errors[field] == [error]
    assert error in unescape(
      _row_of(page.content.decode(), 'dates-0-on_sale_date'))
    assert _on_sale(page, action)[0] == change['dates-0-on_sale_date']
    assert _counts() == before
    page = _post(adding_client, page, action, {'dates-0-skip': 'on'})
    response = _post(adding_client, page, action, {})
    assert response.status_code == 302
    assert _saved_on_sale(any_added_series)[0] == (None, None, None)


@pytest.mark.django_db
def test_no_issue_leaves_the_on_sale_date_out_too(
      adding_client, any_added_series, add_values):
    """A day ticked No issue takes its on-sale date with it."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_on_sale_date='1989-11', number_of_issues='3')

    page = _post(adding_client, page, action, {'dates-1-skip': 'on'})
    _post(adding_client, page, action, {})

    assert _saved_dates(any_added_series) == [MONTHLY[0]] + MONTHLY[2:4]
    assert _saved_on_sale(any_added_series) == [
      (1989, 11, None), (1990, 1, None), (1990, 2, None)]


@pytest.mark.django_db
def test_corrected_publication_date_takes_a_later_on_sale_date(
      adding_client, any_added_series, add_values):
    """A row whose publication date was corrected still gets its on-sale
    date when the first on-sale date is typed after it."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post(adding_client, page, action,
                 dict(TYPED, first_on_sale_date='1989-11'))

    assert _texts(_rows(page, action))[:4] == TYPED_LIST[:4]
    assert _on_sale(page, action)[:3] == ['1989-11', '1989-12', '1990-01']


@pytest.mark.django_db
def test_first_on_sale_date_typed_after_the_list_shows_a_new_list(
      adding_client, any_added_series, add_values):
    """Submit with a first on-sale date that the list was not made from
    shows the list with its on-sale dates and saves nothing."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action,
                 {'first_on_sale_date': '1989-11'})

    assert page.status_code == 200
    assert _on_sale(page, action)[:3] == ['1989-11', '1989-12', '1990-01']
    assert _counts() == before


@pytest.mark.django_db
def test_corrected_on_sale_date_keeps_no_other_date(
      adding_client, any_added_series, add_values):
    """A corrected on-sale date stays on its day; the publication date and
    the key date of the row follow a changed "Written as"."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_on_sale_date='1989-11')

    page = _post(adding_client, page, action, {
      'dates-1-on_sale_date': '1989-12-19', 'dates-2-on_sale_date': '',
      'date_pattern': '{day} {month} {year}'})

    assert _texts(_rows(page, action))[1] == ('15 February 1990', '1990-02-15')
    assert _on_sale(page, action)[:4] == [
      '1989-11', '1989-12-19', '', '1990-02']


@pytest.mark.django_db
def test_corrected_on_sale_dates_that_are_gone_are_named(
      adding_client, any_added_series, add_values):
    """What was typed on days that the new list lacks is named with what
    it is, an emptied date too."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_on_sale_date='1989-11')

    page = _post(adding_client, page, action, {
      'dates-0-on_sale_date': '1989-11-14',
      'dates-1-publication_date': '', 'dates-1-key_date': '',
      'dates-1-on_sale_date': '', 'dates-2-publication_date': 'Spring 1990',
      'dates-2-on_sale_date': '1990', 'dates-2-skip': 'on',
      'first_date': '1990-04-15'})

    assert _left_out(page) == [
      '1990-01-15: On-sale date 1989-11-14',
      '1990-02-15: No publication date, No keydate, No on-sale date',
      '1990-03-15: Spring 1990, On-sale date 1990, No issue']


@pytest.mark.django_db
def test_error_of_the_form_keeps_the_on_sale_dates(
      adding_client, any_added_series, add_values):
    """An error above the list keeps the on-sale dates, the first one and
    the uncertain tick as typed."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_on_sale_date='1989-11', on_sale_date_uncertain='on')

    page = _post(adding_client, page, action, {
      'page_count': 'abc', 'dates-1-on_sale_date': '1989-12-19'})

    assert page.context['form'].errors['page_count'] == ['Enter a number.']
    values = _rendered(page, action)
    assert values['first_on_sale_date'] == ['1989-11']
    assert 'on_sale_date_uncertain' in values
    assert _on_sale(page, action)[:3] == ['1989-11', '1989-12-19', '1990-01']


@pytest.mark.django_db
@pytest.mark.parametrize('uncertain', [{}, {'on_sale_date_uncertain': 'on'}])
def test_uncertain_is_saved_with_an_on_sale_date_only(
      adding_client, any_added_series, add_values, uncertain):
    """The uncertain tick goes to each issue with an on-sale date, and not
    to one whose on-sale date was emptied. The compare page shows it."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_on_sale_date='1989-11', number_of_issues='3',
                 **uncertain)

    _post(adding_client, page, action, {'dates-1-on_sale_date': ''})

    ticked = bool(uncertain)
    assert [revision.on_sale_date_uncertain
            for revision in _new_revisions(any_added_series)] == [
      ticked, False, ticked]
    content = _compare_page(adding_client, any_added_series)
    assert '<th> Key Date </th>\n  <th> On-sale Date </th>\n' in content
    mark = ' ?' if ticked else ''
    for key_date, on_sale in [('1990-01-00', '1989-11' + mark),
                              ('1990-02-00', ''),
                              ('1990-03-00', '1990-01' + mark)]:
        assert '<td> %s\n  <td> %s\n' % (key_date, on_sale) in content


def _on_sale_heading(page):
    """Return the heading of the on-sale dates in the list of a page,
    and check that those of the other two dates stay the same."""
    headings = re.findall('<td class="px-1">([^<]*)</td>',
                          page.content.decode())
    start = headings.index('Publication date')
    assert headings[start + 1] == 'Keydate'
    return headings[start + 2]


def _key_dates(response, action):
    """Return the key date of each row of the list."""
    return [row['key_date'] for row in _rows(response, action)]


@pytest.mark.django_db
@pytest.mark.parametrize('pattern, on_sale, key_dates', [
  ('{year}', '1990-01-20', ['1990-00-00'] * 3),
  ('{month} {year}', '1990-01-20',
   ['1990-01-00', '1990-02-00', '1990-03-00']),
  ('{day} {month} {year}', '1989-11-20',
   ['1990-01-15', '1990-02-15', '1990-03-15'])])
def test_server_writes_the_key_date_of_the_publication_date(
      adding_client, any_added_series, add_values, pattern, on_sale,
      key_dates):
    """The server gives the key date of the publication date alone. The
    script of the page adds the detail of the on-sale date. The note is
    about dates of the rule that are the same."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='3', first_on_sale_date=on_sale,
                 date_pattern=pattern)

    assert _key_dates(page, action) == key_dates
    assert (NO_DAY_NOTE in _words(page)) == (len(set(key_dates)) < 3)
    assert _post(adding_client, page, action, {}).status_code == 302
    assert [key for text, key in _saved_dates(any_added_series)] == key_dates


def _by_page(page, action, row, mark, **dates):
    """Return the boxes of a row as the script of the page leaves them.

    mark is what it writes at the end of by_rule: filled for a key date
    that it wrote, key_date for one that the editor typed.
    """
    name = 'dates-%d-by_rule' % row
    by_rule = _rendered(page, action)[name][0].rsplit('|', 1)[0]
    boxes = {'dates-%d-%s' % (row, key): text for key, text in dates.items()}
    return dict(boxes, **{name: '%s|%s' % (by_rule, mark)})


@pytest.mark.django_db
@pytest.mark.parametrize('dates, boxes, on_sale', [
  ({}, {'on_sale_date': '1990-02-18', 'key_date': '1990-02-18'},
   (1990, 2, 18)),
  ({}, {'publication_date': 'May 1990', 'key_date': '1990-05-00'},
   (None, None, None)),
  ({}, {'publication_date': '', 'key_date': ''}, (None, None, None)),
  ({'first_date': '', 'first_on_sale_date': '1990-01-20'},
   {'on_sale_date': '', 'key_date': ''}, (None, None, None))])
def test_key_date_filled_by_the_page_is_saved_at_once(
      adding_client, any_added_series, add_values, dates, boxes, on_sale):
    """The key date that the page wrote beside the typed dates was on the
    screen: Submit saves it, an empty one too. An error of the form and
    Preview Dates keep it in its box."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='2', **dates)
    text = _rows(page, action)[1]['publication_date']
    filled = _by_page(page, action, 1, 'filled', **boxes)

    page = _post(adding_client, page, action, dict(filled, page_count='abc'))
    assert _key_dates(page, action)[1] == boxes['key_date']
    page = _post(adding_client, page, action, {'page_count': '36'},
                 button='preview')
    assert _key_dates(page, action)[1] == boxes['key_date']
    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_dates(any_added_series)[1] == (
      boxes.get('publication_date', text), boxes['key_date'])
    assert _saved_on_sale(any_added_series)[1] == on_sale


@pytest.mark.django_db
@pytest.mark.parametrize('mark, boxes, key_date, left_out', [
  ('filled', {'on_sale_date': '1990-02-18', 'key_date': '1990-02-18'},
   '1990-02-15', 'On-sale date 1990-02-18'),
  ('key_date', {}, '1990-02-00', 'Keydate 1990-02-00'),
  ('key_date', {'on_sale_date': '1990-02-18', 'key_date': '1990-02-19'},
   '1990-02-19', 'Keydate 1990-02-19, On-sale date 1990-02-18')])
def test_only_a_typed_key_date_stays_in_a_new_list(
      adding_client, any_added_series, add_values, mark, boxes, key_date,
      left_out):
    """A key date typed by hand stays on its day when the form changes,
    also one that is the same as that of the rule. One that the page wrote
    is written anew, and is not named among the typed dates."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    page = _post(adding_client, page, action,
                 _by_page(page, action, 1, mark, **boxes), button='preview')

    page = _post(adding_client, page, action,
                 {'date_pattern': '{day} {month} {year}'})
    assert _texts(_rows(page, action))[1] == ('15 February 1990', key_date)
    if mark == 'filled':
        # The script fills it again.
        page = _post(adding_client, page, action,
                     _by_page(page, action, 1, mark, **boxes),
                     button='preview')
    page = _post(adding_client, page, action, {'first_date': '1990-06-15'})

    assert _left_out(page) == ['1990-02-15: ' + left_out]


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['add', 'preview'])
@pytest.mark.parametrize('boxes, field, error', [
  ({'on_sale_date': 'abc'}, 'on_sale_date', ON_SALE_WRONG % 'abc'),
  ({'publication_date': 'Year 1990', 'key_date': '19x0-00-00'}, 'key_date',
   KEY_DATE_WRONG % '19x0-00-00')])
def test_wrong_row_filled_by_the_page_has_its_error(
      adding_client, any_added_series, add_values, boxes, field, error,
      button):
    """A wrong date in a row whose key date the page wrote has its error
    there, a wrong key date too: nothing is saved without a word."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action,
                 _by_page(page, action, 1, 'filled', **boxes), button=button)

    assert page.context['dates_formset'][1].errors == {field: [error]}
    assert ROW_ERROR % '1990-02' in _words(page)
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['add', 'preview'])
def test_text_that_the_page_does_not_understand_asks_for_its_key_date(
      adding_client, any_added_series, add_values, button):
    """The page empties the key date beside a text that it does not read
    whole. The row says it, nothing is saved, and the box is not one that
    the editor typed: a new list writes its key date again."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)
    before = _counts()

    page = _post(adding_client, page, action, _by_page(
      page, action, 1, 'filled', publication_date='Winter 1990',
      key_date=''), button=button)

    assert page.context['dates_formset'][1].errors == {
      'key_date': [KEY_DATE_EMPTY]}
    assert ROW_ERROR % '1990-02' in _words(page)
    assert _texts(_rows(page, action))[1] == ('Winter 1990', '')
    assert _rendered(page, action)['dates-1-by_rule'][0].endswith('|filled')
    assert _counts() == before
    page = _post(adding_client, page, action,
                 {'date_pattern': '{day} {month} {year}'})
    assert _texts(_rows(page, action))[1] == ('Winter 1990', '1990-02-15')


@pytest.mark.django_db
def test_boxes_are_saved_as_typed_without_the_script(
      adding_client, any_added_series, add_values):
    """Without JavaScript the key date stays that of the rule beside a
    typed on-sale date: what the boxes show is saved."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='2')

    response = _post(adding_client, page, action,
                     {'dates-1-on_sale_date': '1990-2-18'})

    assert response.status_code == 302
    assert _saved_dates(any_added_series)[1] == (
      'February 1990', '1990-02-00')
    assert _saved_on_sale(any_added_series)[1] == (1990, 2, 18)


@pytest.mark.django_db
def test_key_date_typed_by_hand_stays_beside_a_typed_on_sale_date(
      adding_client, any_added_series, add_values):
    """Both dates typed in a row are saved as typed, at once: the page
    has no other date to show."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='2', first_on_sale_date='1990-01-20')

    response = _post(adding_client, page, action, {
      'dates-0-key_date': '1990-01-05',
      'dates-0-on_sale_date': '1990-01-18',
      'dates-1-on_sale_date': '1990-02-18',
      'dates-1-key_date': '1990-02-18'})

    assert response.status_code == 302
    assert _saved_dates(any_added_series) == [
      ('January 1990', '1990-01-05'), ('February 1990', '1990-02-18')]


@pytest.mark.django_db
def test_help_of_the_written_form_names_the_on_sale_date(
      adding_client, any_added_series):
    """The help text says when the key date ends in 00."""
    row = _row_of(adding_client.get(_url(any_added_series))
                  .content.decode(), 'date_pattern')

    assert ('Without {day} the key date ends in 00, unless an on-sale date '
            'of the same month or year has the day.') in \
        ' '.join(row.split())


@pytest.mark.django_db
@pytest.mark.parametrize('ticks, headings', [
  (['', 'on'], ['On-sale date', 'On-sale date (uncertain)']),
  (['on', ''], ['On-sale date (uncertain)', 'On-sale date'])])
def test_uncertain_is_shown_in_the_list_before_it_is_saved(
      adding_client, any_added_series, add_values, ticks, headings):
    """The heading of the on-sale dates says that they are uncertain. A
    tick changed under a list is not saved unseen: a new list shows it.
    An error of the form keeps the list, and its heading, as it was."""
    action = _url(any_added_series)
    before, after = [{'on_sale_date_uncertain': [tick] if tick else []}
                     for tick in ticks]
    page = _list(adding_client, any_added_series, add_values,
                 first_on_sale_date='1989-11', number_of_issues='2', **before)
    assert _on_sale_heading(page) == headings[0]
    counts = _counts()

    page = _post(adding_client, page, action,
                 dict(after, page_count='abc'))
    assert _on_sale_heading(page) == headings[0]
    page = _post(adding_client, page, action, {'page_count': '36'})

    assert _counts() == counts
    assert _on_sale_heading(page) == headings[1]
    assert _post(adding_client, page, action, {}).status_code == 302
    assert [revision.on_sale_date_uncertain for revision
            in _new_revisions(any_added_series)] == [bool(ticks[1])] * 2


@pytest.mark.django_db
def test_uncertain_without_an_on_sale_date_is_not_saved(
      adding_client, any_added_series, add_values):
    """The uncertain tick alone, without any date, saves what an add
    without dates saves."""
    action = _url(any_added_series)

    response = _post(adding_client, adding_client.get(action), action,
                     dict(add_values, on_sale_date_uncertain='on'))

    assert response.status_code == 302
    assert not any(revision.on_sale_date_uncertain
                   for revision in _new_revisions(any_added_series))


@pytest.mark.django_db
def test_compare_page_of_one_issue_shows_its_on_sale_date(
      adding_client, any_added_series, add_values):
    """An add of one issue shows the on-sale date among its fields, and on
    its preview."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_on_sale_date='1989-11-14', number_of_issues='1')
    _post(adding_client, page, action, {})

    revision = _new_revisions(any_added_series)[0]
    preview = adding_client.get(reverse('preview_revision', kwargs={
      'model_name': 'issue', 'id': revision.id})).content.decode()
    fields = _compare_page(adding_client, any_added_series)

    assert '1989-11-14' in preview
    for name, value in [('Year on sale', '1989'), ('Month on sale', '11'),
                        ('Day on sale', '14')]:
        assert re.search(r'%s.{0,300}?%s' % (name, value), fields, re.S | re.I)


@pytest.mark.django_db
def test_approved_issue_has_the_on_sale_date(
      adding_client, any_added_series, add_values, any_indexer):
    """Once approved, the issue has the on-sale date of its row."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 first_on_sale_date='1989-11', number_of_issues='2')
    _post(adding_client, page, action, {})
    changeset = _new_revisions(any_added_series)[0].changeset

    changeset.assign(approver=any_indexer, notes='')
    changeset.approve(notes='')

    assert list(any_added_series.active_issues().order_by('sort_code')
                .values_list('on_sale_date', 'key_date')) == [
      ('1989-11', '1990-01-00'), ('1989-12', '1990-02-00')]


@pytest.mark.django_db
def test_on_sale_dates_add_no_query(
      adding_client, any_added_series, add_values,
      django_assert_num_queries):
    """The list needs as many queries with the on-sale dates as without
    them, for 3 issues and for 12."""
    action = _url(any_added_series)
    _list(adding_client, any_added_series, add_values)
    posts = []
    for changes in [{'number_of_issues': '3'},
                    {'number_of_issues': '3', 'first_on_sale_date': '1989-11'},
                    {'first_on_sale_date': '1989-11'}]:
        data = {name: value for name, value in _rendered(
                  adding_client.get(action), action).items()}
        data.update(_dated(add_values, **changes), preview='')
        posts.append(data)
    with CaptureQueriesContext(connection) as queries:
        adding_client.post(action, posts[0])

    for data in posts[1:]:
        with django_assert_num_queries(len(queries)):
            page = adding_client.post(action, data)
        assert _on_sale(page, action)[0] == '1989-11'


@pytest.mark.django_db
@pytest.mark.parametrize('ticked', [False, True])
@pytest.mark.parametrize('changes', [{}, {'page_count': 'abc'}])
def test_signs_of_html_typed_in_the_list_stay_text(
      adding_client, any_added_series, add_values, changes, ticked):
    """A quote and an angle bracket typed in a date come back as typed, in
    the box and in the hidden field of a day without an issue, in a new
    list and in the one under an error of the form."""
    typed = '"><b id=x>May & June</b> \'90'
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='3')
    changes = dict(changes, **{'dates-1-publication_date': typed})
    if ticked:
        changes['dates-1-skip'] = 'on'

    page = _post(adding_client, page, action, changes, 'preview')

    assert page.status_code == 200
    assert _rows(page, action)[1] == {
      'day': '1990-02-15', 'publication_date': typed,
      'key_date': '1990-02-00', 'skip': ticked}
    assert '<b id=x>' not in page.content.decode()


@pytest.mark.django_db
def test_hidden_texts_of_a_posted_list_stay_text(
      adding_client, any_added_series, add_values):
    """What a post sends as the volume, the number and the dates of the
    rule comes back as text in the list under an error of the form."""
    sent = '"><b id=x>\'&</b>'
    names = ['dates-1-%s' % name for name in ('volume', 'number', 'by_rule')]
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='3')

    page = _post(adding_client, page, action, dict(
      dict.fromkeys(names, sent), page_count='abc'))

    values = _rendered(page, action)
    assert [values[name] for name in names] == [[sent]] * 3
    assert '<b id=x>' not in page.content.decode()


@pytest.mark.parametrize('key_date', [None, '', '1990-02-00', '"<b>&', 'abc'])
def test_box_of_the_list_is_the_text_input_of_django(key_date):
    """The boxes of a row, which are written without the template of their
    widget, are the HTML that Django writes for a text input: also for a
    field that the post lacks, a length limit and a wrong date."""
    data = {'dates-1-day': '1990-02-15',
            'dates-1-publication_date': 'May 1990'}
    if key_date is not None:
        data['dates-1-key_date'] = key_date
    row = IssueDateRowForm(data, prefix='dates-1')
    for field in row.date_fields():
        attrs = field.field.widget.attrs

        assert parse_html(str(field)) == parse_html(
          field.as_widget(forms.TextInput(attrs=attrs)))


@pytest.mark.django_db
def test_longest_list_can_be_posted(adding_client, any_added_series,
                                    add_values):
    """400 issues with every second day left out make a list that a post
    can still hold (DATA_UPLOAD_MAX_NUMBER_FIELDS)."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values,
                 number_of_issues='400', first_date='1990-01-01',
                 first_on_sale_date='1989-12-01', date_unit='days')
    while len(_rows(page, action)) < 799:
        page = _post(adding_client, page, action, {
          'dates-%d-skip' % row: 'on'
          for row in range(1, len(_rows(page, action)), 2)})

    response = _post(adding_client, page, action, {})

    assert response.status_code == 302
    assert _saved_on_sale(any_added_series)[-1] == (1992, 2, 7)


def _german(text):
    """Return the test translation: capitals, the placeholders as they are."""
    return re.sub(r'%\(\w+\)[sd]|%[sd]|\{\w+\}|[^%{]+',
                  lambda part: part[0] if part[0][0] in '%{'
                  else part[0].upper(), text)


# The texts of the dates of new issues: those of the form, ...
FORM_TEXTS = [
  'Dates',
  'Optional. To give each new issue its dates, enter the first publication '
  'date, the first on-sale date or both, and how often the series comes out. '
  'Leave both empty to add the issues without dates.',
  'First publication date',
  'The date of the first new issue, as YYYY-MM-DD. For months, YYYY-MM is '
  'enough: the day is used only when the date is written with {day}.',
  'First on-sale date',
  'The day the first new issue went on sale, as YYYY-MM-DD, or YYYY-MM for '
  'months. For months a day is repeated in every month: enter YYYY-MM when '
  'it changes, and add the days you know in the list. Without a publication '
  'date, the key date is made from this date.',
  'Repeat every', 'days', 'weeks', 'months', 'Unit of the interval',
  'For weeks, tick the weekdays below.', 'On weekdays',
  'Only for weeks. With none ticked, the weekday of the first date is used. '
  'The on-sale dates keep their distance from these days.',
  'Written as',
  'How the publication date is printed. {day}, {month} and {year} are '
  'replaced, the rest is kept: {month} {year}, {day} {month} {year}, '
  '{month} {day}, {year}. Without {day} the key date ends in 00, unless an '
  'on-sale date of the same month or year has the day.',
  'Month names',
  'The twelve month names as printed, January first, separated by commas.',
  'Preview Dates']
# ... those of the list, with an error in a row, ...
LIST_ISSUES = '%(count)s issues, from %(first)s to %(last)s.'
LIST_TEXTS = [
  'Nothing is saved yet. The row of %(day)s has an error: correct it.',
  'Check the dates: they are saved as shown here. Correct a date in its box. '
  'Tick No issue for a date without an issue, then select Preview Dates '
  'again.',
  NO_DAY_NOTE, 'Date', 'Volume', 'Number', 'Publication date', 'Keydate',
  'On-sale date', '(uncertain)', 'No issue', '%(label)s of %(day)s',
  'No issue on %(day)s',
  'The on-sale date "%(value)s" is not valid: the day must exist, in a year '
  'from %(first)d to %(last)d.',
  'The date "%(value)s" is not valid: the month and the day must exist.',
  'Enter it as %(formats)s.', 'or']
# The capitals of _german do not change these, so their translation is real.
FORMAT_TEXTS = {'YYYY-MM-DD': 'JJJJ-MM-TT', 'YYYY-MM': 'JJJJ-MM',
                'YYYY': 'JJJJ'}
# ... those above another list, ...
LEFT_OUT_TEXTS = [
  'Nothing is saved yet. This list is new: check it, then select Submit new '
  'Issues again.',
  'The new list does not have these dates. What you typed for them:',
  'No publication date', 'No keydate', 'No on-sale date']
DROPPED_TEXTS = [
  'There is no first date now: the issues get no dates. Nothing is saved '
  'yet. To add them without dates, select Submit new Issues again. For '
  'dates, enter a first date.',
  'What you typed in the list:']
# ... those of the compare page ...
COMPARE_TEXTS = [
  'Volume', 'Issue Number', 'Display Number', 'Publication Date', 'Key Date',
  'On-sale Date', 'Preview', 'Next Change',
  'The following fields are set for all issues in the issue range.',
  'Keep in mind that notes will always be blank.']
ADDED_ISSUE = (
  'This change adds to %(series)s published by %(publisher)s after issue '
  '<span class="changed p-1">%(after)s</span> the following issue:')
ADDED_ISSUES = (
  'This change adds to %(series)s published by %(publisher)s after issue '
  '<span class="changed p-1">%(after)s</span> the following issues (links '
  'open in new windows):')
UNDATED_TEXT = ('Keep in mind that publication date, key date and notes will '
                'always be blank.')
# ... and the errors, each with what is typed to get it.
ENTER_KEY_DATE = ('Enter the key date as YYYY-MM-DD, with 00 for an unknown '
                  'month or day.')
FORM_ERRORS = [
  ({'first_date': '', 'button': 'preview'},
   'Enter a first publication date or a first on-sale date to preview the '
   'dates.', ()),
  ({'first_date': '2099-06-01'},
   'The dates do not fit: they go past the year 2099 or too many dates are '
   'left out.', ()),
  ({'number_of_issues': '401'},
   'With dates, at most %d issues can be added at a time.', 400),
  ({'date_month_names': 'a, b'},
   'Enter the twelve month names, separated by commas.', ()),
  ({'first_date': '1990-01', 'date_pattern': '{day} {month} {year}'},
   'Enter the day too, as YYYY-MM-DD: the dates need it.', ()),
  ({'date_unit': 'weeks', 'date_weekdays': '1'},
   'The weekday of this date (%s) is not ticked in On weekdays.', 'Mo'),
  ({'first_date': '1650-01-01'},
   'The first publication date must be in the years %(first)d to %(last)d.',
   {'first': 1700, 'last': 2099}),
  ({'first_date': '', 'first_on_sale_date': '1750-01-01'},
   'The first on-sale date must be in the years %(first)d to %(last)d.',
   {'first': 1800, 'last': 2099}),
  ({'date_pattern': '{month}'}, 'Include {year}.', ()),
  ({'date_pattern': '{day} {year}'},
   'Include {month} when {day} is used.', ()),
  ({'date_pattern': '{year} {x}'},
   'Only {day}, {month} and {year} can be written in braces.', ())]
ROW_ERRORS = [
  ({'dates-0-key_date': 'abc'},
   ['The key date "%(value)s" is not valid: the day must exist, in a year '
    'from 1700 to 2099. Enter it as YYYY-MM-DD, with 00 for an unknown month '
    'or day.'], {'value': 'abc'}),
  ({'dates-0-key_date': ''},
   ['The key date is empty: the page writes it only from a publication date '
    'that it can read.', ENTER_KEY_DATE], {}),
  ({'dates-0-key_date': '', 'dates-0-publication_date': '',
    'dates-0-on_sale_date': '1990'},
   ['The key date is empty, but there is an on-sale date.',
    ENTER_KEY_DATE], {})]
ON_SALE_YEAR_WRONG = (
  'The on-sale year "%(value)s" is not valid. Enter a year from %(first)d '
  'to %(last)d, or its first three digits for a decade.')


@pytest.fixture
def german(settings, tmp_path):
    """The German message file holds the test translation of each text; a
    page asked with ?lang=de uses it."""
    texts = (FORM_TEXTS + LIST_TEXTS + LEFT_OUT_TEXTS + DROPPED_TEXTS +
             COMPARE_TEXTS + [UNDATED_TEXT, ON_SALE_YEAR_WRONG] +
             [text for _, text, _ in FORM_ERRORS] +
             [text for _, row_texts, _ in ROW_ERRORS for text in row_texts])
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                        'Plural-Forms': 'nplurals=2; plural=(n != 1);'}
    for text in sorted(set(texts)):
        catalog.append(polib.POEntry(msgid=text, msgstr=_german(text)))
    for text, translated in FORMAT_TEXTS.items():
        catalog.append(polib.POEntry(msgid=text, msgstr=translated))
    for one, many in [(LIST_ISSUES.replace('issues', 'issue'), LIST_ISSUES),
                      (ADDED_ISSUE, ADDED_ISSUES)]:
        catalog.append(polib.POEntry(
          msgid=one, msgid_plural=many,
          msgstr_plural={0: _german(one), 1: _german(many)}))
    folder = tmp_path / 'de' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


def _post_german(client, page, action, changes, button='add'):
    """Post the form of a page as _post, and ask for the page in German."""
    data = _rendered(page, action)
    data.update({name: [value] for name, value in changes.items()})
    data[button] = ['']
    return client.post(action + '?lang=de', data)


def _shown_dates(page):
    """Return the text of the last row of the form, the list of the dates."""
    row = _words(page).split('id="dates-preview"')[1].split('</form>')[0]
    row = row.split('<div class="sticky-action-bar')[0]
    return ' '.join(unescape(re.sub('<[^>]*>', ' ', '<' + row)).split())


@pytest.mark.django_db
def test_form_of_the_dates_is_translated(
      adding_client, any_added_series, german):
    """Each label, help text, unit and button of the dates is translated,
    and the weekdays are those of Django."""
    page = adding_client.get(_url(any_added_series) + '?lang=de')

    words = _words(page)
    assert [text for text in FORM_TEXTS
            if not re.search('[>"] ?%s:? ?[<"]' % re.escape(_german(text)),
                             words)] == []
    assert [str(name) for _, name
            in page.context['form'].fields['date_weekdays'].choices] == [
              'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']


@pytest.mark.django_db
@pytest.mark.parametrize('name', ['first_date', 'first_on_sale_date'])
def test_wrong_first_date_is_translated(
      adding_client, any_added_series, add_values, german, name):
    """The error of a first date has no English text left."""
    action = _url(any_added_series)
    page = _post_german(
      adding_client, adding_client.get(action), action,
      dict(add_values, number_of_issues='2', **{name: '1990-02-31'}))

    assert page.context['form'].errors[name] == [
      _german(FIRST_DATE_WRONG).replace(
        'YYYY-MM-DD OR YYYY-MM', 'JJJJ-MM-TT OR JJJJ-MM') % '1990-02-31']


@pytest.mark.django_db
def test_list_of_the_dates_is_translated(
      adding_client, any_added_series, add_values, german):
    """No English text is left in the list, with an error in a row, a date
    without an issue and uncertain on-sale dates. The dates stay as they
    are saved."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, dict(add_values, volume='4'),
                 number_of_issues='3', date_unit='weeks',
                 first_on_sale_date='1990-01-10',
                 on_sale_date_uncertain='on')

    page = _post_german(adding_client, page, action, {
      'dates-0-on_sale_date': '1799', 'dates-1-skip': 'on'})

    shown = _shown_dates(page)
    assert _german(LIST_ISSUES) % {
      'count': 3, 'first': '1990-01-15', 'last': '1990-02-05'} in shown
    assert _german(LIST_TEXTS[0]) % {'day': '1990-01-15'} in shown
    assert _german(ON_SALE_WRONG).replace(
      'YYYY-MM-DD OR YYYY-MM OR YYYY',
      'JJJJ-MM-TT OR JJJJ-MM OR JJJJ') % '1799' in shown
    assert _german(NO_DAY_NOTE) in shown
    assert 'KEYDATE OF 1990-02-05' in shown
    assert 'NO ISSUE ON 1990-01-22' in shown
    # The date without an issue shows its saved text, not a box.
    assert set(re.findall('[A-Za-z]*[a-z][A-Za-z]*', shown)) == {
      'January', 'Mo'}
    assert _rows(page, action)[2]['publication_date'] == 'January 1990'


@pytest.mark.django_db
def test_list_of_one_issue_is_translated_in_the_singular(
      adding_client, any_added_series, add_values, german):
    """One new issue uses the singular of the sentence."""
    action = _url(any_added_series)
    page = adding_client.get(action)

    page = _post_german(adding_client, page, action, _dated(
      add_values, number_of_issues='1'), button='preview')

    assert '1 ISSUE, FROM 1990-01 TO 1990-01.' in _shown_dates(page)


@pytest.mark.django_db
def test_what_was_typed_for_other_dates_is_translated(
      adding_client, any_added_series, add_values, german):
    """The lines above a new list, and those without a list, are
    translated: a date that was emptied, one that was typed, a tick."""
    action = _url(any_added_series)
    first = _list(adding_client, any_added_series, add_values,
                  first_on_sale_date='1990-01-20')
    typed = {'dates-0-publication_date': '', 'dates-0-key_date': '',
             'dates-0-on_sale_date': '', 'dates-1-key_date': '1990-02-19',
             'dates-2-skip': 'on'}
    lines = ('1990-01-15: NO PUBLICATION DATE, NO KEYDATE, NO ON-SALE DATE '
             '1990-02-15: KEYDATE 1990-02-19 1990-03-15: NO ISSUE')

    page = _post_german(adding_client, first, action, dict(
      typed, first_date='1995-01-15', first_on_sale_date='1995-01-20'))

    shown = _shown_dates(page)
    assert _german(LEFT_OUT_TEXTS[0]) in shown
    assert '%s %s' % (_german(LEFT_OUT_TEXTS[1]), lines) in shown

    page = _post_german(adding_client, first, action, dict(
      typed, first_date='', first_on_sale_date=''))

    assert _shown_dates(page) == ' '.join(
      [_german(text) for text in DROPPED_TEXTS] + [lines])


@pytest.mark.django_db
@pytest.mark.parametrize('changes, text, values', FORM_ERRORS)
def test_errors_of_the_first_dates_are_translated(
      adding_client, any_added_series, add_values, german, changes, text,
      values):
    """Each error of the form is translated at its field."""
    action = _url(any_added_series)
    changes = dict(changes)
    button = changes.pop('button', 'add')

    page = _post_german(adding_client, adding_client.get(action), action,
                        _dated(add_values, **changes), button)

    errors = page.context['form'].errors.values()
    assert _german(text) % values in [error for field in errors
                                      for error in field]


@pytest.mark.django_db
@pytest.mark.parametrize('changes, texts, values', ROW_ERRORS)
def test_errors_of_a_row_are_translated(
      adding_client, any_added_series, add_values, german, changes, texts,
      values):
    """Each error of the dates of an issue is translated in its row."""
    action = _url(any_added_series)
    page = _list(adding_client, any_added_series, add_values)

    page = _post_german(adding_client, page, action, changes)

    error = ' '.join(_german(text) for text in texts) % values
    assert page.context['dates_formset'][0].errors['key_date'] == [error]


@pytest.mark.django_db
def test_year_on_sale_error_is_translated(any_added_series, any_indexer,
                                          german):
    """The form of one issue has its error of the year on sale in the
    language of the page."""
    form = issue_forms.get_issue_revision_form(
      any_added_series.publisher, series=any_added_series,
      user=any_indexer)({'year_on_sale': '5'})

    with translation.override('de'):
        assert form.errors['year_on_sale'] == [_german(ON_SALE_YEAR_WRONG) % {
          'value': '5', 'first': 1800, 'last': 2099}]


@pytest.mark.django_db
@pytest.mark.parametrize('dated', [True, False])
def test_compare_page_of_the_dates_is_translated(
      adding_client, any_added_series, add_values, german, dated):
    """The approver reads the new headings and what is always blank in the
    language of the page."""
    action = _url(any_added_series)
    values = {} if dated else {'first_date': ''}
    page = _list(adding_client, any_added_series, add_values, **values)
    if dated:
        _post(adding_client, page, action, {})
    changeset = _new_revisions(any_added_series)[0].changeset

    content = adding_client.get(
      reverse('compare', kwargs={'id': changeset.id}) +
      '?lang=de').content.decode().replace('\r\n', '\n')

    assert _german(COMPARE_TEXTS[8]) in content
    dates = ['PUBLICATION DATE', 'KEY DATE', 'ON-SALE DATE'] if dated else []
    assert [heading.strip() for heading
            in re.findall('<th>(.*?)</th>', content)][:len(dates) + 4] == [
              'VOLUME', 'ISSUE NUMBER', 'DISPLAY NUMBER', *dates, 'PREVIEW']
    assert (_german(COMPARE_TEXTS[9]) in content) == dated
    assert (_german(UNDATED_TEXT) in content) == (not dated)


@pytest.mark.django_db
@pytest.mark.parametrize('number, text', [('1', ADDED_ISSUE),
                                          ('3', ADDED_ISSUES)])
def test_what_the_change_adds_is_translated(
      adding_client, any_added_series, any_added_issue, add_values, german,
      number, text):
    """The sentence above the new issues and the links to their previews
    are in the language of the page; the English page reads as before."""
    series = any_added_series
    any_added_issue.series = series
    any_added_issue.save()
    action = _url(series)
    page = _list(adding_client, series, add_values,
                 number_of_issues=number, after=str(any_added_issue.id))
    _post(adding_client, page, action, {})
    changeset = _new_revisions(series)[0].changeset
    publisher = series.publisher
    values = {
      'series': '<a href="%s">%s</a>' % (series.get_absolute_url(), series),
      'publisher': '<a href="%s">%s</a>' % (publisher.get_absolute_url(),
                                            publisher),
      'after': any_added_issue}
    address = reverse('compare', kwargs={'id': changeset.id})

    english = _words(adding_client.get(address))
    translated = _words(adding_client.get(address + '?lang=de'))

    assert text % values in english
    assert _german(text) % values in translated
    for words, link in [(english, 'Preview</a>'), (translated, 'PREVIEW</a>')]:
        assert words.count('target=_blank>' + link) == int(number)


@pytest.mark.django_db
def test_next_change_is_translated(
      adding_client, any_added_series, any_indexer, add_values, german):
    """Once the issues are added, the table has a column more: its heading
    is translated, and so is the link to a later change of an issue."""
    page = _list(adding_client, any_added_series, add_values)
    _post(adding_client, page, _url(any_added_series), {})
    changeset = _new_revisions(any_added_series)[0].changeset
    changeset.assign(approver=any_indexer, notes='')
    changeset.approve(notes='')
    later = Changeset.objects.create(
      state=states.OPEN, indexer=any_indexer,
      change_type=CTYPES['issue'])
    IssueRevision.clone(
      data_object=any_added_series.active_issues().latest('sort_code'),
      changeset=later)

    content = _words(adding_client.get(
      reverse('compare', kwargs={'id': changeset.id}) + '?lang=de'))

    assert '<th> NEXT CHANGE </th>' in content
    assert re.findall(
      r'<a href="([^"]*)"> NEXT CHANGE \(\d{4}-\d\d-\d\d\)</a>',
      content) == [reverse('compare', kwargs={'id': later.id}) + '?collapse=1']


@pytest.mark.django_db
@pytest.mark.parametrize('method', METHODS)
def test_add_forms_load_the_function_of_their_button_first(
      adding_client, any_added_series, settings, method):
    """The script of the form finds submitOnce, which turns off the button
    that adds the issues, already loaded."""
    settings.COMPRESS_ENABLED = False

    page = adding_client.get(_url(any_added_series, method)).content.decode()

    scripts = re.findall(r"<script[^>]* src='[^']*/js/oi/(\w+)\.js'", page)
    assert scripts == ['submit_once', 'issuerevision_form_utils']
