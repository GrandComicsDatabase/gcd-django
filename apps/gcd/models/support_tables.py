from django.db.models import Case, IntegerField, Value, When
from django.db.models.functions import Cast, Coalesce, Length, NullIf, Replace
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

# A mark before three digits is for thousands if one more mark follows, as
# in "1,500.00 USD", or in a currency with prices of thousands. In all the
# others the three digits are decimals: "0.125 USD" or "2,210 NLG".
THOUSANDS_MARK = (r'[., ](?=[0-9]{3}([., ][0-9]| +'
                  r'(ARA|ESP|HRD|ITL|JPN|JPY|LIR|LIT|TRY|VND|YUM)))')


def first_match(field, pattern):
    """
    The first match of the pattern in the field, or NULL, to sort a table
    by a part of a text. Without a match MySQL gives NULL, MariaDB ''.
    """
    return NullIf(RegexpSubstr(field, pattern), Value(''))


def without_thousands_marks(price):
    """
    The price without its marks for thousands, "9900 ITL" for "9.900 ITL",
    to read its amount in the order of SeriesDetailsIssueTable.
    """
    return RegexpReplace(price, THOUSANDS_MARK, '')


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
    The first number in the field, else its first Roman numeral, else
    NULL. For the order of the volumes in SeriesDetailsIssueTable.
    """
    return Coalesce(Cast(first_match(field, '[0-9]+'), IntegerField()),
                    roman_number(field))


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
