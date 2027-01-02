from django.db import connection
from django.db.models import Case, CharField, DecimalField, F, Func, \
                             Value, When
from django.db.models.functions import Cast, Coalesce, Length, LPad, \
                                       NullIf, Replace
from django.db.models.lookups import Regex
from django.utils.safestring import mark_safe

import django_tables2 as tables

from django_mysql.models.functions import RegexpReplace, RegexpSubstr

TW_COLUMN_ALIGN_RIGHT = 'px-2 sm:text-right text-left'

# (?-i): only capitals, also in a column that ignores the case
ROMAN_WORD = r'(?-i)\b[MDCLXVI]+\b'
ROMAN_VALID = (r'^M{0,3}(C[MD]|D?C{0,3})(X[CL]|L?X{0,3})'
               r'(I[XV]|V?I{0,3})$')
ROMAN_LETTERS = (('M', 1000), ('D', 500), ('C', 100), ('L', 50), ('X', 10),
                 ('V', 5), ('I', 1))
# in each pair the smaller letter was added instead of subtracted
ROMAN_PAIRS = (('CM', 100), ('CD', 100), ('XC', 10), ('XL', 10), ('IX', 1),
               ('IV', 1))

# How the marks in a price are written in one way, in this order
PRICE_MARKS = (
    # half pennies: "0.03 1/2 GBP", "0-0-4-5 GBP"
    (' 1/2|\xbd|(?<=-[0-9]-[0-9])-5', '.5'),
    # pounds, shillings and pence: "0.1.6" as "0-1-6"
    (r'[./](?=[0-9][./])|(?<=[./][0-9])[./]', '-'),
    # no mark for thousands: "9.900 ITL" as "9900 ITL". Three digits are
    # decimals after a lone 0, "0.125 USD", and in the currencies with
    # prices of three decimals, "9.990 BGN".
    (r'(?<=[1-9]|[0-9]{2})[., ](?=[0-9]{3}'
     r'(?! +(BGN|BR[BC]|DEM|DKK|MXN|NLG)))', ''),
    # the decimal mark: "3,50", "0:85", "2'50" and "2 95"
    (r"(?<=[0-9])[.,:' ]+(?=[0-9])", '.'),
    # a second decimal mark: "0.03.5" as "0.035"
    (r'(?<=[.][0-9]{2})[.]', ''))
# pounds-shillings-pence, else a number that is not the "5p" of
# "5p [0.05 GBP]"
PRICE_AMOUNT = (r'[0-9]+-[0-9]+-[0-9.]+'
                r'|[.]?[0-9][0-9.]*(?![0-9p])(?!.*-[0-9]+-[0-9])')


def first_match(field, pattern):
    """
    The first match of the pattern in the field, or NULL, to sort a table
    by a part of a text. Without a match MySQL gives NULL, MariaDB ''.
    """
    return NullIf(RegexpSubstr(field, pattern), Value(''))


def price_amount(field):
    """
    The amount of the first price in the field, 0.125 for "2/6 [0-2-6 GBP]"
    and 9900 for "9.900 ITL; 5 EUR", or NULL without an amount. For the
    order of the prices in SeriesDetailsIssueTable.
    """
    def cut(text, mark, count):
        """The text before the mark, or after the last one for -1."""
        return Func(text, Value(mark), Value(count),
                    function='SUBSTRING_INDEX', output_field=CharField())

    text = cut(F(field), ';', 1)
    for mark, written in PRICE_MARKS:
        text = RegexpReplace(text, mark, written)
    # "0-2-6" is 0 pounds, 2 shillings and 6 pence, "13.99" gets two more
    # parts of 0. Concat of Django would make '' of a NULL, thus Func.
    parts = Func(first_match(text, PRICE_AMOUNT), Value('-0-0'),
                 function='CONCAT', output_field=CharField())
    return sum(Cast(cut(cut(parts, '-', position), '-', -1),
                    DecimalField(max_digits=12, decimal_places=3)) / in_a_pound
               for position, in_a_pound in ((1, 1), (2, 20), (3, 240)))


def roman_number(field):
    """
    The value of the first word in capitals MDCLXVI of the field, 14 for
    "Vol. XIV", or NULL if it is no Roman numeral. For volume_number.
    """
    def letters_in(token):
        return Length(word) - Length(Replace(word, Value(token), Value('')))

    word = first_match(field, ROMAN_WORD)
    value = sum(letters_in(letter) * number
                for letter, number in ROMAN_LETTERS)
    for pair, smaller in ROMAN_PAIRS:
        # a pair has two letters, thus this subtracts the smaller one twice
        value -= letters_in(pair) * smaller
    return Case(When(Regex(word, Value(ROMAN_VALID)), then=value))


def volume_number(field):
    """
    The first number in the field that no number in brackets follows, 34
    for "24 [34]", else its first Roman numeral, else NULL. A text filled
    with zeros, since a number can be too long for an integer. For the
    order of the volumes in SeriesDetailsIssueTable.
    """
    number = first_match(field, r'\d+(?!\d| *\[\d)')
    return LPad(Coalesce(number, Cast(roman_number(field), CharField())),
                50, Value('0'))


def render_publisher(value, addon=''):
    from apps.gcd.templatetags.display import absolute_url
    from apps.gcd.templatetags.credits import show_country_info
    display_publisher = "<img class='pe-1 inline' %s>" % (
        show_country_info(value.country))
    return mark_safe(display_publisher) + absolute_url(value) + mark_safe(addon)


def uncertain_text(value, uncertain):
    """
    Return a year or date with its question mark: '1990 ?'. A missing one
    (none, empty or 0) is ''. Used by the tables, by _display_year and by
    the filter uncertain_year. Some templates write the same mark themselves.
    The births and deaths of creators and the years of their non-comic works
    keep '1990?'.
    """
    if not value:
        return ''
    if uncertain:
        return '%s ?' % value
    return str(value)


def _display_year(year, flag):
    """
    Return a year with its question mark, a missing one as '?'. Used by the
    pages and names of records with a year and by the names in the change
    queues.
    """
    return uncertain_text(year, flag) or '?'


class UncertainColumn(tables.Column):
    """
    A year or date with the question mark of its field <accessor>_uncertain,
    or the default of the table for a year 0. A download holds the plain
    value. Used by each list with such a column.
    """
    def render(self, value, record, bound_column):
        """Return the cell of the page."""
        flag = tables.A('%s_uncertain' % bound_column.accessor)
        return uncertain_text(value, flag.resolve(record)) or \
            bound_column.default

    def value(self, value):
        """Return the cell of a download."""
        return value


class SortedRows:
    """
    The rows of a table in the order of a sort, read when they are shown.

    A page reads the ids of its rows first and then only these rows, so
    the database does not sort every row in its whole width. A subclass
    adds the counts of the rows it reads, so a list is found, counted, and
    sorted by the other columns, without them.
    """

    def __init__(self, query_set):
        """
        Keep the sorted rows.

        The id ends the sort, so equal rows do not change their page.
        """
        self.query_set = query_set.order_by(*query_set.query.order_by, 'id')
        # the ids of all rows, if the sort of a subclass reads them
        self.ids = None

    def order_by(self, *fields):
        """Return the rows in a new order, for the next sort."""
        return self.query_set.order_by(*fields)

    def sorted_ids(self, rows):
        """Return the ids of a slice of the rows."""
        if self.ids is None:
            return list(self.query_set.values_list('pk', flat=True)[rows])
        return self.ids[rows]

    def read_rows(self, ids):
        """Return the rows with these ids, in their order."""
        found = self.query_set.in_bulk(ids)
        return [found[pk] for pk in ids if pk in found]

    def __getitem__(self, rows):
        """Return a slice of the rows."""
        return self.read_rows(self.sorted_ids(rows))

    def __iter__(self):
        """Go through all the rows."""
        return iter(self[:])


# A file or a page with more rows than this reads the tables of their
# credits or appearances whole: to look up each by its id takes longer.
MAX_ROWS_BY_ID = 10000


def read_whole_tables(*names):
    """
    Return the context for one query that reads its tables whole.

    Each name is a table that is read without its indexes, or a table and
    the index that is not used. MySQL then reads each table or index once
    and joins them by hash. The rows are the same.
    """
    hints = ' '.join('NO_INDEX(%s)' % name for name in names)

    def add_hints(execute, sql, params, many, context):
        return execute(sql.replace('SELECT', 'SELECT /*+ %s */' % hints, 1),
                       params, many, context)

    return connection.execute_wrapper(add_hints)


# A list offers a sort by its credits or appearances only if it has at
# most this number of them: the sort reads them all for each page.
MAX_READ_TO_SORT = 25000


class CostlySorts:
    """
    A table that offers some sorts in short lists only.

    These sorts read many records for each row of the list, not only for
    the rows of the page. To be put before the class of the table, which
    gives `read_to_sort(rows)`: a query with a row for each record that
    such a sort of these rows reads.
    """

    # the names of the columns with such a sort
    costly_sorts = ()
    # whether the list is too long for them
    sorts_left_out = False

    def __init__(self, data, order_by=None, offer_sorts=True, **kwargs):
        """
        Take the rows and the default sort, which is not a costly one.

        `offer_sorts` is False for a table whose headings do not sort, as
        in the search as you type: the length of its list is not read.
        """
        self.default_order = order_by
        super().__init__(data, order_by=order_by, **kwargs)
        if offer_sorts and self.read_to_sort(data)[
              MAX_READ_TO_SORT:MAX_READ_TO_SORT + 1].exists():
            self.sorts_left_out = True
            # the table has its own copy of the columns
            for name in self.costly_sorts:
                self.columns[name].column.orderable = False

    @property
    def order_by(self):
        """Return the sorts of the list, for the arrows in the headings."""
        return super().order_by

    @order_by.setter
    def order_by(self, value):
        """Sort the list, by default if none of the sorts is offered."""
        tables.Table.order_by.fset(self, value)
        if not self.order_by:
            tables.Table.order_by.fset(self, self.default_order)


class DailyChangesTable(tables.Table):
    change_history = tables.Column(accessor='id', orderable=False,
                                   verbose_name='Change History')

    def __init__(self, *args, **kwargs):
        data_source = None
        # Extract data source from args or kwargs before calling super
        if 'data' in kwargs:
            data_source = kwargs['data']
        elif args:
            # Assuming the first positional argument is the data source
            if len(args) > 0:
                data_source = args[0]
        if 'column_to_count' in kwargs:
            # Remove column_count from kwargs to avoid passing it to super
            name = kwargs['column_to_count']
            del kwargs['column_to_count']
        else:
            name = 'name'

        # Calculate count from the initial data source
        data_count = 0
        if data_source is not None:
            # Use count() method for querysets (if not already evaluated)
            if hasattr(data_source, 'count') and callable(data_source.count) \
               and not isinstance(data_source, (list, tuple)):
                data_count = data_source.count()
            # Use len() for lists, tuples, or evaluated querysets
            elif hasattr(data_source, '__len__'):
                data_count = len(data_source)

        super().__init__(*args, **kwargs)
        verbose_name = self.columns[name].verbose_name

        # Define the dynamic column to override the base 'name' column
        # We use at least two different types, now with a dynamic verbose_name
        if not hasattr(self.base_columns[name], 'template_name'):
            dynamic_name_column = tables.Column(
              verbose_name=f'{verbose_name} ({data_count})')
        else:
            dynamic_name_column = tables.TemplateColumn(
              accessor='id',
              verbose_name=f'{verbose_name} ({data_count})',
              template_name=self.base_columns[name].template_name,)
        dynamic_name_column.order = self.base_columns[name].order

        # Prepare extra_columns argument for super().__init__
        extra_columns = kwargs.get('extra_columns', [])
        # Ensure 'name' is replaced or added correctly
        found = False
        for i, (col_name, col_instance) in enumerate(extra_columns):
            if col_name == name:
                extra_columns[i] = (name, dynamic_name_column)
                found = True
                break
        if not found:
            extra_columns.append((name, dynamic_name_column))
        kwargs['extra_columns'] = extra_columns

        # Call super().__init__ with modified kwargs
        super().__init__(*args, **kwargs)

    def render_change_history(self, record):
        name_link = '<a href="%shistory">Change History</a>' % (
          record.get_absolute_url())
        return mark_safe(name_link)
