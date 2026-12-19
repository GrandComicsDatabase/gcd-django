from django.core.cache import cache
from django.db.models import Count, Sum
from django.db.models import Exists, F, OuterRef
from django.utils.html import format_html

import django_tables2 as tables

# from apps.stddata.models import Country, Language
from apps.gcd.models import Publisher, Issue, StoryType, Series, Story, Creator
from apps.gcd.models.series import TypedSeriesPublisherTable
from apps.gcd.templatetags.credits import get_country_flag
from apps.gcd.views import paginate_response
from apps.gcd.views.details import generic_sortable_list, \
                                   TW_SORT_TABLE_TEMPLATE
from apps.projects.forms import IssuesWithCoversForm
from apps.select.views import filter_series

# The ids of the series of series_with_other_country, kept for a day: an
# editor sees a new such series in the list on the next day at the latest.
OTHER_COUNTRY_CACHE_KEY = 'projects_series_with_other_country_ids'
OTHER_COUNTRY_CACHE_SECONDS = 24 * 60 * 60


def issues_with_several_covers(request):
    """
    This project is geared towards moving variant covers into variant issues.
    For this we need a list of such issues that can be filtered and sorted
    by a few basic attributes.
    """

    issues=Issue.objects.annotate(covers=Count('cover'))
    issues=issues.annotate(covers_deleted=Sum('cover__deleted'))
    issues=issues.filter(covers__gt=1+F('covers_deleted'), deleted=False)

    qargs = {'deleted': False}
    qorder = ['series__name', 'series__year_began', 'number']

    vars = {
        'heading': 'Issues',
        'search_item': 'with several covers',
        'item_name': 'issue',
        'plural_suffix': 's',
    }

    if (request.GET):
        form = IssuesWithCoversForm(request.GET)
        form.is_valid()
        if form.is_valid():
            data = form.cleaned_data

            # Extra filters
            if data['publisher']:
                qargs['series__publisher__id'] = data['publisher']

        get_copy = request.GET.copy()
        get_copy.pop('page', None)
        vars['query_string'] = get_copy.urlencode()
    else:
        form = IssuesWithCoversForm()
        issues = issues.filter(series__publisher__id=709) #need to keep #issues smaller
        # for the pagination bar and select box
        vars['query_string'] = 'publisher=709'
        get_copy = request.GET.copy()
        get_copy['items'] = [('publisher', 709),]
        request.GET = get_copy
    issues = issues.filter(**qargs).order_by(*qorder)
    vars['form'] = form
    vars['advanced_search'] = True

    return paginate_response(request, issues,
                             'projects/issues_with_several_covers.html', vars, per_page=50)


class CountryColumn(tables.Column):
    """A country shown with its flag and its name."""

    def render(self, value):
        """Return the flag and the name of the country."""
        return format_html('{} {}', get_country_flag(value), value.name)

    def value(self, value):
        """Return the name of the country for the downloads."""
        return value.name


class SeriesWithOtherCountryTable(TypedSeriesPublisherTable):
    """
    Series with their country next to the country of their publisher. The
    base counts the indexed issues of the rows of a page, and of all rows
    of a download, in one query.
    """
    country = CountryColumn(verbose_name='Country',
                            order_by=('country__name', 'sort_name'))
    publisher_country = CountryColumn(
      accessor='publisher__country', verbose_name="Publisher's Country",
      order_by=('publisher__country__name', 'sort_name'))
    covers = None
    published = None

    class Meta:
        """The columns of the list and the downloads, in this order."""
        model = Series
        fields = ('name', 'year_began', 'country', 'publisher',
                  'publisher_country', 'issue_count')
        sequence = fields


def _series_with_other_country():
    """
    The series not deleted whose country is not the country of their
    publisher, for the list of series_with_other_country.

    No index serves this condition, so finding these series reads every
    series. Their ids stay in the cache for OTHER_COUNTRY_CACHE_SECONDS,
    and each call checks the condition again on those ids only: a series
    corrected or deleted since then leaves the list at once, a series
    that has become such a series joins it when the cache expires.

    The condition is a NOT EXISTS on the publishers: MySQL reads the ids
    and countries of the publishers once and checks each series against
    them, where a join looks up the publisher of each series. The read of
    every series has no condition on deleted: with it, MySQL reads every
    series through the index on deleted, which is slower than reading the
    table in order; the read on the cached ids drops the deleted series.
    On the catalog of 2026-12-01 (234,689 series) the read of every
    series took 0.17 to 0.25 s, the join through the deleted index 0.83
    to 0.88 s.
    """
    same_country = Publisher.objects.filter(pk=OuterRef('publisher_id'),
                                            country=OuterRef('country_id'))
    other_country = Series.objects.filter(~Exists(same_country))
    ids = cache.get(OTHER_COUNTRY_CACHE_KEY)
    if ids is None:
        ids = list(other_country.order_by().values_list('id', flat=True))
        cache.set(OTHER_COUNTRY_CACHE_KEY, ids, OTHER_COUNTRY_CACHE_SECONDS)
    return other_country.filter(deleted=False, id__in=ids)


def series_with_other_country(request):
    """
    Clean-up list of the series whose country is not the country of their
    publisher, sortable and filtered by country, language and publisher.
    """
    series = _series_with_other_country()\
        .select_related('country', 'publisher__country', 'publication_type')
    series_filter = filter_series(request, series)
    series = series_filter.qs
    context = {
        'item_name': 'series',
        'plural_suffix': '',
        'heading': 'whose country is not the country of their publisher',
        'filter_form': series_filter.form,
    }
    table = SeriesWithOtherCountryTable(series,
                                        template_name=TW_SORT_TABLE_TEMPLATE,
                                        order_by='name')
    return generic_sortable_list(request, series, table,
                                 'gcd/search/tw_list_sortable.html', context)
