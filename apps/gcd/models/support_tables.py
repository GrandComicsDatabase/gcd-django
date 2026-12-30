from django.utils.safestring import mark_safe

import django_tables2 as tables

TW_COLUMN_ALIGN_RIGHT = 'px-2 sm:text-right text-left'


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
    adds the counts of the rows it reads, so a list is found, counted and
    sorted without them.
    """

    def __init__(self, query_set, ids=None):
        """
        Keep the sorted rows, or the rows and the list of their ids.

        The id ends the sort, so equal rows do not change their page.
        """
        self.query_set = query_set.order_by(*query_set.query.order_by, 'id')
        self.ids = ids

    def order_by(self, *fields):
        """Return the rows in a new order, for the next sort."""
        return self.query_set.order_by(*fields)

    def annotate(self, **values):
        """Return the rows with these values, for the next sort."""
        return self.query_set.annotate(**values)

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
