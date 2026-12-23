# -*- coding: utf-8 -*-
"""
View methods related to displaying search and search results pages.
"""

from re import match, split, sub
from urllib.parse import urlencode, parse_qsl
from decimal import Decimal
from haystack.backends import SQ
from stdnum import isbn as stdisbn
from random import randint

from django.db.models import Q, Count, Min, Case, When, Value, F, Exists, \
                             OuterRef, Prefetch, prefetch_related_objects, \
                             CharField, TextField, Lookup, QuerySet
from django.conf import settings
from django.core.exceptions import EmptyResultSet
from django.db import connections
from django.http import HttpResponse, HttpResponseRedirect
import django.urls as urlresolvers
from django.shortcuts import render
from django.utils.safestring import mark_safe
from urllib.parse import quote, unquote_plus

from django_tables2.data import TableQuerysetData
from django_tables2.utils import segment
from haystack.query import SearchQuerySet

from apps.gcd.views.search_haystack import GcdNameQuery, \
                                           SEARCH_DEFAULTS_COOKIE, \
                                           default_filters

from apps.stddata.models import Country, Language

from apps.indexer.models import Indexer
from apps.indexer.views import ViewTerminationError, render_error

from apps.gcd.models import Publisher, Series, Issue, IssueCredit, Cover, \
                            Story, StoryCredit, StoryType, \
                            STORY_TYPES, CREDIT_TYPES, \
                            BrandGroup, Brand, IndiciaPublisher, Feature, \
                            Creator, CreatorMembership, \
                            CreatorArtInfluence, CreatorNonComicWork, \
                            CreatorNameDetail, SeriesPublicationType, \
                            Award, ReceivedAward, Character, Group, Universe, \
                            Printer, StoryArc, Reprint
from apps.gcd.models.character import CharacterSearchTable
from apps.gcd.models.cover import CoverIssuePublisherEditTable
from apps.gcd.models.creator import CreatorSearchTable
from apps.gcd.models.feature import FeatureNameDetail, FeatureSearchTable
from apps.gcd.models.issue import INDEXED, IssuePublisherTable, \
                                  BarcodePublisherIssueTable, \
                                  ISBNPublisherIssueTable, \
                                  PublisherCodeNumber
from apps.gcd.models.publisher import PublisherSearchTable, \
                                      BrandGroupSearchTable, \
                                      BrandEmblemSearchTable, \
                                      IndiciaPublisherSearchTable, \
                                      PrinterSearchTable
from apps.gcd.models.story import StoryTable, MatchedSearchStoryTable, \
                                  HaystackMatchedStoryTable, HaystackStoryTable
from apps.gcd.models.series import SeriesPublisherTable, TypedSeriesPublisherTable
from apps.gcd.views import (paginate_response, ORDER_ALPHA, ORDER_CHRONO,
                            search_preview)
from apps.gcd.forms.search import AdvancedSearch, \
                                  PAGE_RANGE_REGEXP, COUNT_RANGE_REGEXP
from apps.gcd.views.details import issue, IS_EMPTY, \
                                   IS_NONE, generic_sortable_list, \
                                   raw_export_response, \
                                   TW_SORT_TABLE_TEMPLATE, \
                                   TW_SORT_GRID_TEMPLATE

from apps.select.views import filter_sequences, filter_issues, \
                              filter_haystack, filter_publisher, \
                              filter_series, FilterForLanguage
# Should not be importing anything from oi, but we're doing this
# in several places.
# TODO: states should probably live somewhere else.
from apps.oi import states
from functools import reduce


class SearchError(Exception):
    pass


@CharField.register_lookup
@TextField.register_lookup
class CaseSensitiveExact(Lookup):
    """
    Exact match that respects case and accents.

    The collation of the database makes 'exact' ignore both, so the
    value is compared as bytes, as 'LIKE BINARY' does for 'contains'.
    """
    lookup_name = 'case_sensitive_exact'

    def as_sql(self, compiler, connection):
        lhs, lhs_params = self.process_lhs(compiler, connection)
        rhs, rhs_params = self.process_rhs(compiler, connection)
        return ('%s = CAST(%s AS BINARY)' % (lhs, rhs),
                (*lhs_params, *rhs_params))


def generic_by_name(request, name, q_obj, sort,
                    class_=Story,
                    template='gcd/search/content_list.html',
                    include_template='',
                    credit=None,
                    related=[],
                    sqs=None,
                    things=None,
                    selected=None,
                    table_inline=False):
    """
    Helper function for the most common search cases.
    """
    base_name = 'unknown'
    plural_suffix = 's'
    query_val = {'method': 'icontains', 'logic': True}
    if name:
        heading = "matching your query for '%s'" % (name,)
    else:
        heading = ""
    display_name = class_.__name__
    base_name = display_name.lower()
    item_name = display_name.lower()
    if (class_ in (Series, BrandGroup, Brand, IndiciaPublisher, Publisher,
                   Printer)):
        if class_ is Brand:
            display_name = "Publisher's Brand Emblem"
            base_name = 'brand_emblem'
        elif class_ is BrandGroup:
            display_name = "Publisher's Brand Group"
            base_name = 'brand_group'
        elif class_ is IndiciaPublisher:
            base_name = 'indicia_publisher'
            display_name = 'Indicia / Colophon Publisher'
        else:
            display_name = class_.__name__
            base_name = display_name.lower()
        item_name = display_name.lower()

        if class_ is Brand:
            selected = 'brand'
        else:
            selected = base_name

        plural_suffix = '' if class_ is Series else 's'
        sort_name = "sort_name" if class_ is Series else "name"
        if sqs is None:
            context = {'item_name': item_name,
                       'plural_suffix': plural_suffix,
                       'selected': base_name,
                       'search_term': name,
                       'heading': heading}

            if things is None:
                things = class_.objects.exclude(deleted=True).filter(q_obj)
            if related:
                things = things.select_related(*related)
            things = things.distinct()

            if sort == ORDER_CHRONO:
                order_by = 'year_began'
            else:
                order_by = 'name'

            # the search loads the countries and parents that the rows show
            if class_ is Publisher:
                table_format = PublisherSearchTable
                things = things.select_related('country')
            elif class_ is Brand:
                table_format = BrandEmblemSearchTable
                context['selected'] = 'brand'
            elif class_ is BrandGroup:
                table_format = BrandGroupSearchTable
                things = things.select_related('parent__country')
            elif class_ is IndiciaPublisher:
                table_format = IndiciaPublisherSearchTable
                things = things.select_related('country', 'parent__country')
            elif class_ is Series:
                table_format = TypedSeriesPublisherTable
                # Check for filter choices without fetching every Series row.
                if things.exists():
                    filter = filter_series(request, things)
                    things = filter.qs
                    context['filter_form'] = filter.form
            elif class_ is Printer:
                table_format = PrinterSearchTable
                things = things.select_related('country')

            if class_ in [Publisher, IndiciaPublisher, Printer]:
                # Check for matches without reading and joining them all.
                if things.exists():
                    filter = filter_publisher(request, things)
                    things = filter.qs
                    context['filter_form'] = filter.form

            table = table_format(
              things,
              template_name='gcd/bits/tw_sortable_table.html',
              order_by=(order_by))
            template = 'gcd/search/tw_list_sortable.html'
            if table_inline:
                template = 'gcd/bits/tw_render_table.html'
                table.no_export = True
                table.orderable = False

            return generic_sortable_list(request, things, table, template,
                                         context)

        else:
            things = sqs
            if sort == ORDER_CHRONO:
                things = things.order_by('year',
                                         'sort_name')
            else:
                things = things.order_by('sort_name',
                                         'year')

        # query_string for the link to the advanced search
        query_val['target'] = base_name
        if class_ is Publisher:
            query_val['pub_name'] = name
        else:
            query_val[base_name] = name

    elif class_ in [Award, StoryArc]:
        if sqs is None:
            if things is None:
                things = class_.objects.exclude(deleted=True).filter(q_obj)
            if class_ == Award:
                things = things.order_by("name")
            else:
                things = things.order_by("sort_name")
            things = things.distinct()
        else:
            things = sqs
            things = things.order_by('sort_name')
        if class_ is StoryArc:
            item_name = 'story arc'
        selected = base_name

    elif class_ in [Creator, Character, Group, Feature]:
        context = {'item_name': item_name,
                   'plural_suffix': plural_suffix,
                   'selected': base_name,
                   'search_term': name,
                   'heading': heading}
        if things is None:
            things = class_.objects.exclude(deleted=True).filter(q_obj)
        if related:
            things = things.select_related(*related)
        things = things.distinct()
        # the search loads the languages, types, birth dates and countries
        # that the rows show
        if class_ == Feature:
            things = things.select_related('language', 'feature_type')
            things = things.annotate(issue_count=Count(
                    'story__issue',
                    filter=Q(story__deleted=False),
                    distinct=True))
            order_by = 'name'
            if sort == ORDER_CHRONO:
                order_by = 'year_first_published'
            filter = FilterForLanguage(request.GET, things,
                                       language='language')
            things = filter.qs
            context['filter_form'] = filter.form

            table = FeatureSearchTable(
                things,
                template_name='gcd/bits/tw_sortable_table.html',
                order_by=(order_by))
        elif class_ == Character:
            things = things.select_related('language')
            order_by = 'name'
            if (sort == ORDER_CHRONO):
                order_by = 'year_first_published'
            things = things.distinct()
            things = things.annotate(issue_count=Count(
                'character_names__storycharacter__story__issue',
                filter=Q(character_names__storycharacter__deleted=False),
                distinct=True))
            filter = FilterForLanguage(request.GET, things,
                                       language='language')
            things = filter.qs
            context['filter_form'] = filter.form
            table = CharacterSearchTable(
                things,
                template_name='gcd/bits/tw_sortable_table.html',
                order_by=(order_by))
        elif class_ == Group:
            things = things.select_related('language')
            order_by = 'name'
            if (sort == ORDER_CHRONO):
                order_by = 'year_first_published'
            things = things.distinct()
            things = things.annotate(issue_count=Count(
                'group_names__storycharacter__story__issue', distinct=True))
            filter = FilterForLanguage(request.GET, things,
                                       language='language')
            things = filter.qs
            context['filter_form'] = filter.form

            table = CharacterSearchTable(
                things,
                template_name='gcd/bits/tw_sortable_table.html',
                order_by=(order_by),
                group=True)
        elif class_ == Creator:
            things = things.select_related('birth_date', 'birth_country')
            order_by = 'creator'
            if (sort == ORDER_CHRONO):
                order_by = 'date_of_birth'
            things = things.distinct()
            things = things.annotate(
                first_credit=Min(Case(When(
                  creator_names__storycredit__story__issue__key_date='',
                  then=Value('9999-99-99'),
                ),
                  default=F(
                    'creator_names__storycredit__story__issue__key_date'))))
            things = things.annotate(issue_count=Count(
                'creator_names__storycredit__story__issue',
                distinct=True))
            table = CreatorSearchTable(
                things,
                template_name='gcd/bits/tw_sortable_table.html',
                order_by=(order_by))
        template = 'gcd/search/tw_list_sortable.html'
        if table_inline:
            template = 'gcd/bits/tw_render_table.html'
            table.no_export = True
            table.orderable = False
        return generic_sortable_list(request, things, table, template,
                                     context)
    elif class_ in [Universe,]:
        if sqs is None:
            sort_name = "name"
            sort_year = "year_first_published"
            if things is None:
                things = class_.objects.exclude(deleted=True).filter(q_obj)
            if related:
                things = things.select_related(*related)
            if sort == ORDER_CHRONO:
                things = things.order_by(sort_year, sort_name)
            else:
                things = things.order_by(sort_name, sort_year)
            things = things.distinct()
        else:
            sort_year = "year"
            things = sqs
            if sort == ORDER_CHRONO:
                things = things.order_by(sort_year,
                                         'sort_name')
            else:
                things = things.order_by('sort_name',
                                         sort_year)

        display_name = class_.__name__
        base_name = display_name.lower()
        item_name = display_name.lower()
        selected = base_name

    elif (class_ in (CreatorMembership, ReceivedAward, CreatorArtInfluence,
                     CreatorNonComicWork)):
        if sqs is None:
            sort_year = "creator__birth_date__year"

            if class_ is CreatorMembership:
                sort_name = "organization_name"
            elif class_ is ReceivedAward:
                sort_name = "award_name"
            elif class_ is CreatorArtInfluence:
                sort_name = "influence_name"
            elif class_ is CreatorNonComicWork:
                sort_name = "publication_title"

            things = class_.objects.exclude(deleted=True).filter(q_obj)
            if related:
                things = things.select_related(*related)
            if (sort == ORDER_CHRONO):
                things = things.order_by(sort_year, sort_name)
            else:
                things = things.order_by(sort_name, sort_year)
            things = things.distinct()
        else:
            sort_name = "name"
            things = sqs
            if class_ != ReceivedAward:
                things = things.order_by('sort_name')
            else:
                sort_year = 'year'
                if sort == ORDER_CHRONO:
                    things = things.order_by(sort_year,
                                             sort_name)
                else:
                    things = things.order_by(sort_name,
                                             sort_year)

        display_name = class_.__name__
        base_name = display_name.lower()
        item_name = display_name.lower()

        heading = '%s Search Results' % display_name
        # query_string for the link to the advanced search
        query_val['target'] = base_name
        query_val[base_name] = name

    elif class_ is Issue:
        item_name = 'issue'
        if things is None:
            things = Issue.objects.exclude(deleted=True).filter(q_obj) \
                          .select_related('series__publisher')
        heading = "matching your query for '%s' in %s" % (name, credit)
        # query_string for the link to the advanced search
        query_val['target'] = 'issue'
        if credit == 'isbn':
            query_val['isbn'] = name
            selected = 'isbn'
            table_format = ISBNPublisherIssueTable
        elif credit == 'barcode':
            query_val['barcode'] = name
            selected = 'barcode'
            table_format = BarcodePublisherIssueTable
        else:
            table_format = IssuePublisherTable
        if sort == ORDER_CHRONO:
            order_by = 'publication_date'
        else:
            order_by = 'issue'
        if things:
            filter, things = filter_issues(request, things)
            filter_form = filter.form
        else:
            filter_form = None
        table = table_format(
          things,
          template_name='gcd/bits/tw_sortable_table.html',
          order_by=(order_by))
        template = 'gcd/search/tw_list_sortable.html'
        context = {'item_name': item_name,
                   'plural_suffix': plural_suffix,
                   'filter_form': filter_form,
                   'search_term': name,
                   'selected': selected,
                   'heading': heading}

        return generic_sortable_list(request, things, table, template,
                                     context)

    elif (class_ is Story):
        template = 'gcd/search/tw_list_sortable.html'
        item_name = 'stor'
        plural_suffix = 'y,ies'
        heading = "matching your query for '%s' in %s" % (name, credit)
        query_val['target'] = 'sequence'
        # build the query_string for the link to the advanced search
        if credit in ['script', 'pencils', 'inks', 'colors', 'letters',
                      'job_number']:
            query_val[credit] = name
        elif credit.startswith('editing_search'):
            query_val['story_editing'] = name
            query_val['issue_editing'] = name
            query_val['logic'] = True
            heading = "matching your query for '%s' in editing" % (name)
        elif credit.startswith('any'):
            heading = "matching your query for '%s' in any credit" % (name)
            query_val['logic'] = True
            for credit_type in ['script', 'pencils', 'inks', 'colors',
                                'letters', 'story_editing', 'issue_editing']:
                query_val[credit_type] = name
        elif credit.startswith('characters'):
            heading = "matching your query for '%s' in characters" % (name)

        if sqs is None:
            if credit in ['script', 'pencils', 'inks', 'colors', 'letters']:
                creators = list(CreatorNameDetail.objects
                                .filter(name__icontains=name)
                                .values_list('id', flat=True))
                if settings.DEBUG:
                    q_obj = Q(credits__creator__id__in=creators,
                              credits__credit_type__id=CREDIT_TYPES[credit],
                              credits__deleted=False)
                else:
                    q_obj |= Q(credits__creator__id__in=creators,
                               credits__credit_type__id=CREDIT_TYPES[credit],
                               credits__deleted=False)
            q_obj &= Q(deleted=False)
            things = class_.objects.filter(q_obj)
            things = things.select_related('issue__series',
                                           'type')
            if sort == ORDER_CHRONO:
                order_by = 'publication_date'
            else:
                order_by = 'issue'
            # build the query_string for the link to the advanced search
            # remove the ones which are not matched in display of results
            if credit in ['title', 'feature']:
                query_val[credit] = name
                credit = None
                things = things.prefetch_related('feature_object')
                filter, things = filter_sequences(request, things)
                table = StoryTable(
                  things,
                  template_name='gcd/bits/tw_sortable_table.html',
                  order_by=(order_by))
                context = {'item_name': item_name,
                           'plural_suffix': plural_suffix,
                           'filter_form': filter.form,
                           'heading': heading}

                return generic_sortable_list(request, things, table, template,
                                             context)
            elif credit.startswith('characters'):
                target = 'characters:' + name
                query_val['characters'] = name
            elif credit.startswith('any'):
                target = 'any:' + name
                query_val['logic'] = True
            else:
                target = credit
            filter, things = filter_sequences(request, things)

            table = MatchedSearchStoryTable(
                things, attrs={'class': 'sortable_listing'},
                template_name='gcd/bits/tw_sortable_table.html',
                target=target,
                order_by=(order_by))
            context = {'item_name': item_name,
                       'plural_suffix': plural_suffix,
                       'filter_form': filter.form,
                       'heading': heading}

            return generic_sortable_list(request, things, table, template,
                                         context)
            # OR-logic only applies to credits, so we cannot use it
            # to mimic the double search for characters and features here
            # query_val['feature'] = name
            # query_val['logic'] = True
        else:
            things, filter_form = filter_haystack(request, sqs)

            if credit == 'title':
                table = HaystackStoryTable(
                  things, attrs={'class': 'sortable_listing'},
                  template_name='gcd/bits/tw_sortable_table.html',)
            else:
                table = HaystackMatchedStoryTable(
                  things, attrs={'class': 'sortable_listing'},
                  template_name='gcd/bits/tw_sortable_table.html',
                  target=unquote_plus(credit))

            if not request.GET.get('sort', None):
                if sort == ORDER_CHRONO:
                    table.order_by = 'publication_date'
                else:
                    table.order_by = 'issue'

            context = {'item_name': item_name,
                       'plural_suffix': plural_suffix,
                       'filter_form': filter_form,
                       'selected': selected,
                       'search_term': name,
                       'heading': heading}
            table.no_raw_export = True
            return generic_sortable_list(request, things, table, template,
                                         context)
    else:
        raise TypeError("Unsupported search target!")

    if not selected:
        selected = credit

    if (sort == ORDER_ALPHA):
        change_order = request.path.replace('alpha', 'chrono')
    elif (sort == ORDER_CHRONO):
        change_order = request.path.replace('chrono', 'alpha')
    else:
        change_order = ''
    if change_order == request.path:
        change_order = change_order + 'sort/chrono/'
    vars = {'item_name': item_name,
            'plural_suffix': plural_suffix,
            'heading': heading,
            'search_term': name,
            'query_string': urlencode(query_val),
            'change_order': change_order,
            'which_credit': credit,
            'include_template': include_template,
            'selected': selected}
    return paginate_response(request, things, template, vars)


def award_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Award',
                       'object_type': 'award'})
    award_name = request.POST['search']
    return award_by_name(request, award_name,
                         template='gcd/search/award_base_list.html')


def award_by_name(request, award_name='', sort=ORDER_ALPHA,
                  template='gcd/search/generic_include_list.html'):
    include_template = 'gcd/search/award_base_list.html'
    if settings.USE_ELASTICSEARCH and not award_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(award_name)) \
                              .models(Award)
        return generic_by_name(request, award_name, None, sort, Award,
                               template, sqs=sqs,
                               include_template=include_template)
    else:
        q_obj = Q(name__icontains=award_name)
        return generic_by_name(request, award_name, q_obj, sort,
                               Award, template,
                               include_template=include_template)


def publisher_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Publishers',
                       'object_type': 'publisher'})
    publisher_name = request.POST['search']
    return publisher_by_name(request, publisher_name, table_inline=True)


def publisher_by_name(request, publisher_name='', sort=ORDER_ALPHA,
                      table_inline=False):
    if settings.USE_ELASTICSEARCH and not publisher_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(publisher_name)) \
                              .models(Publisher)
        publisher_ids = sqs.values_list('pk', flat=True)
        things = Publisher.objects.filter(id__in=publisher_ids)
        return generic_by_name(request, publisher_name, None, sort, Publisher,
                               things=things, table_inline=table_inline)
    else:
        q_obj = Q(name__icontains=publisher_name)
        return generic_by_name(request, publisher_name, q_obj, sort,
                               Publisher, table_inline=table_inline)


def brand_group_by_name(request, brand_group_name='', sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH and not brand_group_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(brand_group_name)) \
                              .models(BrandGroup)
        brand_group_ids = sqs.values_list('pk', flat=True)
        things = BrandGroup.objects.filter(id__in=brand_group_ids)
        return generic_by_name(request, brand_group_name, None, sort,
                               BrandGroup, things=things)
    else:
        q_obj = Q(name__icontains=brand_group_name)
        return generic_by_name(request, brand_group_name, q_obj, sort,
                               BrandGroup)


def brand_by_name(request, brand_name='', sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH and not brand_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(brand_name)) \
                              .models(Brand)
        brand_ids = sqs.values_list('pk', flat=True)
        things = Brand.objects.filter(id__in=brand_ids)
        return generic_by_name(request, brand_name, None, sort, Brand,
                               things=things)
    else:
        q_obj = Q(name__icontains=brand_name)
        return generic_by_name(request, brand_name, q_obj, sort, Brand)


def indicia_publisher_by_name(request, ind_pub_name='', sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH and not ind_pub_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(ind_pub_name)) \
                            .models(IndiciaPublisher)
        ind_pub_ids = sqs.values_list('pk', flat=True)
        things = IndiciaPublisher.objects.filter(id__in=ind_pub_ids)
        return generic_by_name(request, ind_pub_name, None, sort,
                               IndiciaPublisher, things=things)
    else:
        q_obj = Q(name__icontains=ind_pub_name)
        return generic_by_name(request, ind_pub_name, q_obj, sort,
                               IndiciaPublisher)


def name_search_hx(request):
    return render(request, 'gcd/search/active_search.html',
                  {'object_name': 'Creators',
                   'object_type': 'creator'})


def printer_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Printers',
                       'object_type': 'printer'})
    printer_name = request.POST['search']
    return printer_by_name(request, printer_name, table_inline=True)


def printer_by_name(request, printer_name='', sort=ORDER_ALPHA,
                    table_inline=False):
    if settings.USE_ELASTICSEARCH and not printer_name == '':
        sqs = SearchQuerySet().filter(
          name=GcdNameQuery(printer_name)).models(Printer)
        printer_ids = sqs.values_list('pk', flat=True)
        things = Printer.objects.filter(id__in=printer_ids)
        return generic_by_name(request, printer_name, None, sort, Printer,
                               things=things, table_inline=table_inline)
    else:
        q_obj = Q(name__icontains=printer_name)
        return generic_by_name(
          request, printer_name, q_obj, sort, Printer,
          table_inline=table_inline)


def creator_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Creators',
                       'object_type': 'creator'})
    creator_name = request.POST['search']
    return creator_by_name(request, creator_name, table_inline=True)


def creator_by_name(request, creator_name='', sort=ORDER_ALPHA,
                    template='gcd/search/creator_list.html',
                    table_inline=False):
    if settings.USE_ELASTICSEARCH and not creator_name == '':
        # TODO use name instead ?
        sqs = SearchQuerySet().filter(
          gcd_official_name=GcdNameQuery(creator_name)).models(Creator)
        creator_ids = sqs.values_list('pk', flat=True)
        things = Creator.objects.filter(id__in=creator_ids)
        return generic_by_name(request, creator_name, None, sort, Creator,
                               things=things, template=template,
                               table_inline=table_inline)
    else:
        q_obj = Q(creator_names__name__icontains=creator_name) | Q(
            gcd_official_name__icontains=creator_name)
        return generic_by_name(request, creator_name, q_obj, sort,
                               Creator, template, table_inline=table_inline)


def creator_membership_by_name(request, creator_membership_name,
                               sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(
            name=GcdNameQuery(creator_membership_name)) \
            .models(CreatorMembership)
        return generic_by_name(request, creator_membership_name, None, sort,
                               CreatorMembership,
                               'gcd/search/creator_membership_list.html',
                               sqs=sqs)
    else:
        q_obj = Q(organization_name__icontains=creator_membership_name)
        return generic_by_name(request, creator_membership_name, q_obj, sort,
                               CreatorMembership,
                               'gcd/search/creator_membership_list.html',
                               related=['creator__birth_date',
                                        'membership_type'])


def received_award_by_name(request, received_award_name, sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(name=GcdNameQuery(received_award_name)) \
            .models(ReceivedAward)
        return generic_by_name(request, received_award_name, None, sort,
                               ReceivedAward,
                               'gcd/search/received_award_list.html',
                               sqs=sqs)
    else:
        q_obj = Q(award_name__icontains=received_award_name)
        return generic_by_name(request, received_award_name, q_obj, sort,
                               ReceivedAward,
                               'gcd/search/received_award_list.html')


def creator_art_influence_by_name(request, creator_art_influence_name,
                                  sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(
            name=GcdNameQuery(creator_art_influence_name)) \
            .models(CreatorArtInfluence)
        return generic_by_name(request, creator_art_influence_name, None, sort,
                               CreatorArtInfluence,
                               'gcd/search/creator_art_influence_list.html',
                               sqs=sqs)
    else:
        q_obj = Q(influence_name__icontains=creator_art_influence_name) | \
                Q(influence_link__gcd_official_name__icontains=
                  creator_art_influence_name)
        return generic_by_name(request, creator_art_influence_name, q_obj,
                               sort, CreatorArtInfluence,
                               'gcd/search/creator_art_influence_list.html',
                               related=['creator__birth_date',
                                        'influence_link'])


def creator_non_comic_work_by_name(request, creator_non_comic_work_name,
                                   sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(
            name=GcdNameQuery(creator_non_comic_work_name)) \
            .models(CreatorNonComicWork)
        return generic_by_name(request, creator_non_comic_work_name, None,
                               sort, CreatorNonComicWork,
                               'gcd/search/creator_non_comic_work_list.html',
                               sqs=sqs)
    else:
        q_obj = Q(publication_title__icontains=creator_non_comic_work_name)
        return generic_by_name(request, creator_non_comic_work_name, q_obj,
                               sort, CreatorNonComicWork,
                               'gcd/search/creator_non_comic_work_list.html',
                               related=['creator__birth_date', 'work_type',
                                        'work_role'])


def story_by_character(request, character, sort=ORDER_ALPHA):
    """Find stories based on characters.  Since characters for whom a feature
    is named are often not also listed under character appearances, this
    search looks at both the feature and characters fields."""

    if len(character) < 4:
        return render_error(
          request,
          'A search for characters must use more than 3 letters.',
          redirect=False)

    if settings.USE_ELASTICSEARCH:
        query_part = GcdNameQuery(character)
        sq = SQ(**{'characters': query_part})
        sq |= SQ(**{'feature': query_part})
        sqs = SearchQuerySet().filter(sq) \
                              .models(Story)
        return generic_by_name(request, character, None, sort,
                               credit="characters:" + character,
                               selected="by_character", sqs=sqs)
    else:
        q_obj = Q(appearing_characters__character__name__icontains=character)
        if not settings.DEBUG:
            q_obj |= Q(characters__icontains=character) | \
                     Q(feature__icontains=character) | \
                     Q(feature_object__name__icontains=character)
        return generic_by_name(request, character, q_obj, sort,
                               credit="characters:" + character,
                               selected="by_character")


def character_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Characters',
                       'object_type': 'character'})
    character_name = request.POST['search']
    return character_by_name(request, character_name, table_inline=True)


def character_by_name(request, character_name='', sort=ORDER_ALPHA,
                      table_inline=False):
    if settings.USE_ELASTICSEARCH and not character_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(character_name)) \
                              .models(Character)
        character_ids = sqs.values_list('pk', flat=True)
        things = Character.objects.filter(id__in=character_ids)
        return generic_by_name(request, character_name, None, sort, Character,
                               things=things, table_inline=table_inline)
    else:
        q_obj = Q(name__icontains=character_name)
        return generic_by_name(request, character_name, q_obj, sort, Character,
                               table_inline=table_inline)


def group_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Groups',
                       'object_type': 'group'})
    group_name = request.POST['search']
    return group_by_name(request, group_name, table_inline=True)


def group_by_name(request, group_name='', sort=ORDER_ALPHA,
                  table_inline=False):
    if settings.USE_ELASTICSEARCH and not group_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(group_name)) \
                              .models(Group)
        group_ids = sqs.values_list('pk', flat=True)
        things = Group.objects.filter(id__in=group_ids)
        return generic_by_name(request, group_name, None, sort, Group,
                               things=things, table_inline=table_inline)
    else:
        q_obj = Q(name__icontains=group_name)
        return generic_by_name(request, group_name, q_obj, sort, Group,
                               table_inline=table_inline)


def universe_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Universe',
                       'object_type': 'universe'})
    universe_name = request.POST['search']
    return universe_by_name(request, universe_name,
                            template='gcd/search/character_base_list.html')


def universe_by_name(request, universe_name='', sort=ORDER_ALPHA,
                     template='gcd/search/generic_include_list.html'):
    include_template = 'gcd/search/character_base_list.html'
    if settings.USE_ELASTICSEARCH and not universe_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(universe_name)) \
                              .models(Universe)
        return generic_by_name(request, universe_name, None, sort, Universe,
                               template, sqs=sqs,
                               include_template=include_template)
    else:
        q_obj = Q(name__icontains=universe_name) | \
                Q(designation__icontains=universe_name)
        return generic_by_name(request, universe_name, q_obj, sort,
                               Universe, template,
                               include_template=include_template,
                               related=['verse'])


def feature_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Feature',
                       'object_type': 'feature'})
    feature_name = request.POST['search']
    return feature_by_name(request, feature_name, table_inline=True)


def feature_by_name(request, feature_name='', sort=ORDER_ALPHA,
                    table_inline=False):
    if settings.USE_ELASTICSEARCH and not feature_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(feature_name)) \
                              .models(Feature)
        feature_ids = sqs.values_list('pk', flat=True)
        things = Feature.objects.filter(id__in=feature_ids)
        return generic_by_name(request, feature_name, None, sort, Feature,
                               things=things, table_inline=table_inline)
    else:
        q_obj = Q(name__icontains=feature_name)
        return generic_by_name(request, feature_name, q_obj, sort, Feature,
                               table_inline=table_inline)


def story_arc_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Story Arcs',
                       'object_type': 'story_arc'})
    story_arc_name = request.POST['search']
    return story_arc_by_name(
      request, story_arc_name,
      template='gcd/search/generic_named_base_list.html')


def story_arc_by_name(request, story_arc_name='', sort=ORDER_ALPHA,
                      template='gcd/search/generic_include_list.html'):
    include_template = 'gcd/search/generic_named_base_list.html'
    if settings.USE_ELASTICSEARCH and not story_arc_name == '':
        sqs = SearchQuerySet().filter(name=GcdNameQuery(story_arc_name)) \
                              .models(StoryArc)
        story_arc_ids = sqs.values_list('pk', flat=True)
        things = StoryArc.objects.filter(id__in=story_arc_ids)
        return generic_by_name(request, story_arc_name, None, sort, StoryArc,
                               template=template, things=things,
                               include_template=include_template)
    else:
        q_obj = Q(name__icontains=story_arc_name)
        return generic_by_name(request, story_arc_name, q_obj, sort, StoryArc,
                               template=template,
                               include_template=include_template)


def writer_by_name(request, writer, sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(script=GcdNameQuery(writer)) \
                              .models(Story)
        return generic_by_name(request, writer, None, sort, credit="script",
                               selected="writer", sqs=sqs)
    else:
        q_obj = Q(script__icontains=writer)
        return generic_by_name(request, writer, q_obj, sort, credit="script",
                               selected="writer")


def penciller_by_name(request, penciller, sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(pencils=GcdNameQuery(penciller)) \
                              .models(Story)
        return generic_by_name(request, penciller, None, sort,
                               credit="pencils", selected="penciller", sqs=sqs)
    else:
        q_obj = Q(pencils__icontains=penciller)
        return generic_by_name(request, penciller, q_obj, sort,
                               credit="pencils", selected="penciller")


def inker_by_name(request, inker, sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(inks=GcdNameQuery(inker)) \
                              .models(Story)
        return generic_by_name(request, inker, None, sort, credit="inks",
                               selected="inker", sqs=sqs)
    else:
        q_obj = Q(inks__icontains=inker)
        return generic_by_name(request, inker, q_obj, sort, credit="inks",
                               selected="inker")


def colorist_by_name(request, colorist, sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(colors=GcdNameQuery(colorist)) \
                              .models(Story)
        return generic_by_name(request, colorist, None, sort, credit="colors",
                               selected="colorist", sqs=sqs)
    else:
        q_obj = Q(colors__icontains=colorist)
        return generic_by_name(request, colorist, q_obj, sort, credit="colors",
                               selected="colorist")


def letterer_by_name(request, letterer, sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(letters=GcdNameQuery(letterer)) \
                              .models(Story)
        return generic_by_name(request, letterer, None, sort, credit="letters",
                               selected="letterer", sqs=sqs)
    else:
        q_obj = Q(letters__icontains=letterer)
        return generic_by_name(request, letterer, q_obj, sort,
                               credit="letters", selected="letterer")


def editor_by_name(request, editor, sort=ORDER_ALPHA):
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(editing=GcdNameQuery(editor)) \
                              .models(Story)
        return generic_by_name(request, editor, None, sort,
                               credit="editing_search:"+editor,
                               selected="editor", sqs=sqs)
    else:
        q_obj = Q(editing__icontains=editor) | \
                Q(issue__editing__icontains=editor)
        return generic_by_name(request, editor, q_obj, sort,
                               credit="editing_search:"+editor,
                               selected="editor")


def story_by_credit(request, name, sort=ORDER_ALPHA):
    """Implements the 'Any Credit' story search."""
    if settings.USE_ELASTICSEARCH:
        query_part = GcdNameQuery(name)
        sq = SQ(**{'script': query_part})
        for field in ['pencils', 'inks', 'colors', 'letters', 'editing']:
            sq |= SQ(**{field: query_part})
        sqs = SearchQuerySet().filter(sq).models(Story)
        return generic_by_name(request, name, None, sort, credit=('any:'+name),
                               selected="credit", sqs=sqs)

    else:
        q_obj = Q(script__icontains=name) | \
                Q(pencils__icontains=name) | \
                Q(inks__icontains=name) | \
                Q(colors__icontains=name) | \
                Q(letters__icontains=name) | \
                Q(editing__icontains=name) | \
                Q(issue__editing__icontains=name)
        return generic_by_name(request, name, q_obj, sort,
                               credit=('any:'+name), selected="credit")


def story_by_job_number(request, number, sort=ORDER_ALPHA):
    q_obj = Q(job_number__icontains=number)
    return generic_by_name(request, number, q_obj, sort, credit="job_number")


def story_by_job_number_name(request, number, sort=ORDER_ALPHA):
    """Handle the form-style URL from the basic search form by mapping
    it into the by-name lookup URLs the system already knows how to handle."""

    return HttpResponseRedirect(
      urlresolvers.reverse(story_by_job_number,
                           kwargs={'number': number, 'sort': sort}))


def story_by_title(request, title, sort=ORDER_ALPHA):
    """Looks up story by story (not issue or series) title."""
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(title=GcdNameQuery(title)) \
                              .models(Story)
        return generic_by_name(request, title, None, sort, credit="title",
                               selected="story", sqs=sqs)
    else:
        q_obj = Q(title__icontains=title)
        return generic_by_name(request, title, q_obj, sort, credit="title",
                               selected="story")


def story_by_feature(request, feature, sort=ORDER_ALPHA):
    """Looks up story by feature."""
    if settings.USE_ELASTICSEARCH:
        sqs = SearchQuerySet().filter(feature=GcdNameQuery(feature)) \
                              .models(Story)
        return generic_by_name(request, feature, None, sort, credit="feature",
                               selected="by_feature", sqs=sqs)
    else:
        if settings.DEBUG:
            q_obj = Q(feature_object__name__icontains=feature)
        else:
            q_obj = Q(feature__icontains=feature) | \
                Q(feature_object__name__icontains=feature)
        return generic_by_name(request, feature, q_obj, sort, credit="feature",
                               selected="by_feature")


def series_search_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Series',
                       'object_type': 'series'})
    series_name = request.POST['search']
    return series_by_name(request, series_name, table_inline=True)


_SERIES_SEARCH_ID_BATCH_SIZE = 500


def _series_search_ids(series_name):
    """Read matching IDs in batches; SQL still filters and sorts the table."""
    matches = SearchQuerySet().filter(name=GcdNameQuery(series_name)) \
                              .models(Series).values_list('pk', flat=True)
    batch_size = _SERIES_SEARCH_ID_BATCH_SIZE
    ids = matches[0:batch_size]
    # The first slice also loads the backend's hit count. Bound the last
    # slice by it rather than asking Elasticsearch past its result window.
    total = matches.count()
    for start in range(batch_size, total, batch_size):
        ids.extend(matches[start:min(start + batch_size, total)])
    return ids


def _series_table_relations(request, things):
    """
    Read with the series the related rows that the series tables show:
    the publication type in the Series column, the country of the
    publisher in the Publisher column, the first and the last issue in
    the Published column. Used by series_by_name and by the series
    results of process_advanced.

    A page prefetches these rows for its 100 series: a join would read
    them for every match before the LIMIT. A download reads every row,
    and a prefetch of thousands of issue ids makes MySQL scan gcd_issue,
    so it joins the publisher and the two issues: only what the
    download writes, so that it reads no row it does not use.
    """
    if request.GET.get('_export'):
        # Of the first and the last issue, the download shows only the
        # dates that Series.read_dated_ends and display_publication_dates
        # read; the other columns, the long notes among them, stay unread.
        kept = {'id', 'publication_date', 'key_date'}
        unread = [prefix + field.name
                  for prefix in ('first_issue__', 'last_issue__')
                  for field in Issue._meta.concrete_fields
                  if field.name not in kept]
        return things.select_related('publisher', 'first_issue',
                                     'last_issue').defer(*unread)
    return things.prefetch_related('publisher__country', 'publication_type',
                                   'first_issue', 'last_issue')


def series_by_name(request, series_name='', sort=ORDER_ALPHA,
                   template='gcd/search/series_list.html', table_inline=False):
    if settings.USE_ELASTICSEARCH and series_name:
        things = Series.objects.filter(id__in=_series_search_ids(series_name))
    else:
        things = Series.objects.exclude(deleted=True)
        if series_name:
            # Resolve the text search once per request by fetching matching IDs
            # separately.
            # This avoids a slow OR query with a subquery in MySQL.
            series_ids_by_name = things.filter(name__icontains=series_name)\
                                       .values_list('pk', flat=True)
            series_ids_by_issue = Issue.objects\
                                       .filter(title__icontains=series_name)\
                                       .values_list('series_id', flat=True)\
                                       .distinct()
            matching_ids = set(series_ids_by_name) | set(series_ids_by_issue)
            things = things.filter(pk__in=matching_ids)
    things = _series_table_relations(request, things)
    return generic_by_name(request, series_name, None, sort, Series,
                           template=template, things=things,
                           table_inline=table_inline)


def series_and_issue(request, series_name, issue_nr, sort=ORDER_ALPHA):
    """ Looks for issue_nr in series with series_name """
    if settings.USE_ELASTICSEARCH:
        search_term = '"' + series_name + ' ' + issue_nr + '"'
        sqs = SearchQuerySet().filter(title=GcdNameQuery(search_term)) \
                              .models(Issue)
        issue_ids = sqs.values_list('pk', flat=True)
        things = Issue.objects.filter(id__in=issue_ids)
    else:
        things = Issue.objects.exclude(deleted=True) \
                    .filter(series__name__exact=series_name) \
                    .filter(number__exact=issue_nr)

    if things.count() == 1:  # if one display the issue
        return HttpResponseRedirect(urlresolvers.reverse(issue,
                                    kwargs={'issue_id': things[0].id}))
    else:  # if more use generic routine
        return generic_by_name(request, series_name + ' ' + issue_nr, None,
                               sort, Issue, selected='series_and_issue',
                               things=things, credit="series and issue")


def compute_isbn_qobj(isbn, prefix, op):
    if stdisbn.is_valid(isbn):
        isbn_compact = stdisbn.compact(isbn)
        q_obj = Q(**{'%svalid_isbn' % prefix: isbn_compact})
        # need to search for both ISBNs to be safe
        if stdisbn.isbn_type(isbn_compact) == 'ISBN13' and \
           isbn_compact.startswith('978'):
            isbn10 = isbn_compact[3:-1]
            isbn10 += stdisbn._calc_isbn10_check_digit(isbn10)
            q_obj |= Q(**{'%svalid_isbn' % prefix: isbn10})
        elif stdisbn.isbn_type(isbn_compact) == 'ISBN10':
            q_obj |= Q(**{'%svalid_isbn' % prefix:
                          stdisbn.to_isbn13(isbn_compact)})
    else:
        isbn = isbn.replace('-', '')
        q_obj = Q(**{'%svalid_isbn__%s' % (prefix, op): isbn})
    return q_obj


def issue_by_isbn_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'ISBN',
                       'object_type': 'isbn'})
    isbn = request.POST['search']
    return issue_by_isbn(request, isbn,
                         template='gcd/search/issue_base_list.html')


def issue_by_isbn(request, isbn, sort=ORDER_ALPHA):
    q_obj = compute_isbn_qobj(isbn, '', 'icontains')
    return generic_by_name(request, isbn, q_obj, sort, class_=Issue,
                           credit="isbn")


def issue_by_isbn_name(request, isbn, sort=ORDER_ALPHA):
    """Handle the form-style URL from the basic search form by mapping
    it into the by-name lookup URLs the system already knows how to handle."""

    return HttpResponseRedirect(
      urlresolvers.reverse(issue_by_isbn,
                           kwargs={'isbn': isbn, 'sort': sort}))


def issue_by_barcode_hx(request):
    if request.method == 'GET':
        return render(request, 'gcd/bits/active_search.html',
                      {'object_name': 'Barcode',
                       'object_type': 'barcode'})
    barcode = request.POST['search']
    return issue_by_barcode(request, barcode,
                            template='gcd/search/issue_base_list.html')


def issue_by_barcode(request, barcode, sort=ORDER_ALPHA):
    q_obj = Q(barcode__icontains=barcode)
    return generic_by_name(request, barcode, q_obj, sort, class_=Issue,
                           credit="barcode")


def issue_by_barcode_name(request, barcode, sort=ORDER_ALPHA):
    """Handle the form-style URL from the basic search form by mapping
    it into the by-name lookup URLs the system already knows how to handle."""

    return HttpResponseRedirect(
      urlresolvers.reverse(issue_by_barcode,
                           kwargs={'barcode': barcode, 'sort': sort}))


def search(request):
    """
    Handle the form-style URL from the basic search form by mapping
    it into the by-name lookup URLs the system already knows how to handle.
    """

    # redirect if url starts with '/search/' but the rest is of no use
    if 'search_type' not in request.GET:
        return HttpResponseRedirect(urlresolvers.reverse(advanced_search))

    if 'query' not in request.GET or not request.GET['query'] or \
       request.GET['query'].isspace():
        if request.GET['search_type'] in ['publisher', 'creator', 'series',
                                          'keyword', 'brand', 'brand_group',
                                          'indicia_publisher', 'award',
                                          'character', 'group', 'feature']:
            view = '%s_by_name' % request.GET['search_type']
            return HttpResponseRedirect(urlresolvers.reverse(view))
        else:
            # if no query, but a referer page
            if 'referer' in request.headers:
                return HttpResponseRedirect(request.headers['referer'])
            else:  # rare, but possible
                return HttpResponseRedirect(urlresolvers.reverse(
                  advanced_search))

    if 'sort' in request.GET:
        sort = request.GET['sort']
    else:
        sort = ORDER_ALPHA

    if request.GET['search_type'].find("haystack") >= 0:
        quoted_query = quote(request.GET['query'])

    if request.GET['search_type'] == "mycomics_haystack":
        if sort == ORDER_CHRONO:
            return HttpResponseRedirect(
              urlresolvers.reverse("mycomics_search") + "?q=%s&sort=year" %
              quoted_query)
        else:
            return HttpResponseRedirect(
              urlresolvers.reverse("mycomics_search") + "?q=%s" % quoted_query)

    if request.GET['search_type'] == "haystack":
        url = urlresolvers.reverse("haystack_search") + "?q=%s" % quoted_query
        if sort == ORDER_CHRONO:
            url += "&sort=year"
        kept = default_filters(request.COOKIES.get(SEARCH_DEFAULTS_COOKIE))
        if kept:
            url += "&" + urlencode(kept)
        return HttpResponseRedirect(url)

    if request.GET['search_type'] == "series_and_issue":
        issue_pos = request.GET['query'].rstrip().rfind(' ')
        if issue_pos > 0:
            series = request.GET['query'][:issue_pos]
            issue = request.GET['query'][issue_pos+1:]
            if issue.startswith('#'):
                issue = issue[1:]
            return HttpResponseRedirect(urlresolvers.reverse(
                                        "series_and_issue",
                                        kwargs={'series_name': series,
                                                'issue_nr': issue,
                                                'sort': sort}))
        else:
            return HttpResponseRedirect(urlresolvers.reverse("series_by_name",
                                        kwargs={'series_name':
                                                request.GET['query'],
                                                'sort': sort}))

    # TODO: Redesign this- the current setup is a quick hack to adjust
    # a design that was elegant when it was written, but things have changed.
    object_type = str(request.GET['search_type'])
    param_type = object_type
    view_type = object_type

    if view_type == 'publisher':
        param_type = 'publisher_name'
    elif view_type == 'brand_group':
        param_type = 'brand_group_name'
    elif view_type == 'brand':
        param_type = 'brand_name'
    elif view_type == 'indicia_publisher':
        param_type = 'ind_pub_name'
    elif view_type == 'award':
        param_type = 'award_name'
    elif view_type == 'character':
        param_type = 'character_name'
    elif view_type == 'by_character':
        param_type = 'character'
    elif view_type == 'group':
        param_type = 'group_name'
    elif view_type == 'by_group':
        param_type = 'group'
    elif view_type == 'feature':
        param_type = 'feature_name'
    elif view_type == 'by_feature':
        param_type = 'feature'
    elif view_type == 'creator':
        param_type = 'creator_name'
    elif view_type == 'creator_membership':
        param_type = 'creator_membership_name'
    elif view_type == 'creator_award':
        param_type = 'creator_award_name'
    elif view_type == 'creator_art_influence':
        param_type = 'creator_art_influence_name'
    elif view_type == 'creator_non_comic_work':
        param_type = 'creator_non_comic_work_name'

    if object_type == 'story':
        param_type = 'title'
        view = story_by_title
    elif object_type in ('credit', 'job_number'):
        view = 'story_by_%s' % object_type
    elif object_type in ('barcode', 'isbn'):
        view = 'issue_by_%s' % object_type
    elif object_type in ('by_character', 'by_feature'):
        view = 'story_%s' % object_type
    else:
        view = '%s_by_name' % view_type

    if object_type == 'credit':
        param_type = 'name'
    elif object_type in ('series',):
        param_type = object_type + '_name'
    elif object_type == 'job_number':
        param_type = 'number'

    param_type_value = request.GET['query'].strip()

    if object_type == 'keyword':
        return HttpResponseRedirect(
          urlresolvers.reverse(view,
                               kwargs={param_type: param_type_value}))
    return HttpResponseRedirect(
      urlresolvers.reverse(view,
                           kwargs={param_type: param_type_value,
                                   'sort': sort}))


def advanced_search(request):
    """Displays the advanced search form."""

    if ('target' not in request.GET):
        return render(request, 'gcd/search/advanced.html',
                      {'form': AdvancedSearch(user=request.user)})
    else:
        search_values = request.GET.copy()
        # convert a bit since MultipleChoiceField takes a list of IDs
        search_values['type'] = search_values.getlist('type')
        search_values['indexer'] = search_values.getlist('indexer')
        search_values['country'] = search_values.getlist('country')
        search_values['language'] = search_values.getlist('language')
        search_values['genre'] = search_values.getlist('genre')
        return render(request, 'gcd/search/advanced.html',
                      {'form': AdvancedSearch(user=request.user,
                                              initial=search_values)})


def do_advanced_search(request, *, form_renderer=None, issue_preview=False):
    """Return the queryset and target for callers that don't paginate here."""
    items, target, _ = _build_advanced_search(
        request, form_renderer=form_renderer, issue_preview=issue_preview)
    return items, target


def _build_advanced_search(request, *, form_renderer=None,
                           issue_preview=False):
    """Build the result queryset and a count if the preview already has one."""
    form = AdvancedSearch(request.GET, user=request.user)

    def invalid_search(error_text=None):
        if form_renderer is not None:
            response = form_renderer(request, form, error_text=error_text)
        else:
            context = {'form': form}
            if error_text is not None:
                context['error_text'] = error_text
            response = render(request, 'gcd/search/advanced.html', context)
        raise ViewTerminationError(response=response)

    if not form.is_valid():
        invalid_search()

    data = form.cleaned_data
    op = str(data['method'] or 'iregex')
    if op == 'exact':
        op = CaseSensitiveExact.lookup_name
    use_story_ids = issue_preview and search_preview.use_story_ids(
        request, data, op)

    try:
        stq_obj, linked_credits_q_objs, other_stq_obj, matching_stories = (
            search_stories(data, op, issue_preview=issue_preview,
                           use_story_ids=use_story_ids))
        iq_obj = search_issues(data, op)
        sq_obj = search_series(data, op)
        ipq_obj = search_indicia_publishers(data, op)
        bq_obj = search_brands(data, op)
        bgq_obj = search_brand_groups(data, op)
        pq_obj = search_publishers(data, op)

        # if there are sequence searches limit to type cover
        if data['target'] == 'cover' and stq_obj is not None:
            cq_obj = Q(**{'issue__story__type': StoryType.objects
                                                         .get(name='cover')})
        else:
            cq_obj = None
        query = combine_q(data, stq_obj, iq_obj, sq_obj, pq_obj,
                          bq_obj, bgq_obj, ipq_obj, cq_obj)
        if linked_credits_q_objs:
            # With only credits searched, the linked half has no other
            # term (the target's deleted rows are excluded below): Q()
            # then adds no condition.
            query_linked = combine_q(data, other_stq_obj, iq_obj, sq_obj,
                                     pq_obj, bq_obj, bgq_obj, ipq_obj,
                                     cq_obj) or Q()
        terms = compute_order(data)
    except search_preview.CandidateLimitExceeded:
        invalid_search(search_preview.REFINE_SEARCH)
    except SearchError as se:
        invalid_search(str(se))

    if not query and matching_stories is None and not data['keywords']:
        invalid_search("Please enter at least one search term ")

    items = []
    if data['target'] == 'publisher':
        filter = Publisher.objects.exclude(deleted=True)
        if query:
            filter = filter.filter(query)
        items = filter.order_by(*terms).select_related('country').distinct()

    elif data['target'] == 'brand_group':
        filter = BrandGroup.objects.exclude(deleted=True)
        if query:
            filter = filter.filter(query)
        items = filter.order_by(*terms).select_related(
          'parent__country').distinct()

    elif data['target'] == 'brand_emblem':
        filter = Brand.objects.exclude(deleted=True)
        if query:
            filter = filter.filter(query)
        items = filter.order_by(*terms).prefetch_related(
          'group__parent__country', Brand.emblem_prefetch()).distinct()

    elif data['target'] == 'indicia_publisher':
        filter = IndiciaPublisher.objects.exclude(deleted=True)
        if query:
            filter = filter.filter(query)
        items = filter.order_by(*terms).select_related(
          'country', 'parent__country').distinct()

    elif data['target'] == 'series':
        filter = Series.objects.exclude(deleted=True)
        if query:
            filter = filter.filter(query)
        items = filter.order_by(*terms).select_related('publisher').distinct()

    elif data['target'] == 'issue':
        filter = Issue.objects.exclude(deleted=True)
        if query:
            text_filter = filter.filter(query)
            if linked_credits_q_objs and data['credit_is_linked'] is not False:
                linked_filter = filter.filter(query_linked)
                for credit_obj in linked_credits_q_objs:
                    linked_filter = linked_filter.filter(credit_obj)
                if data['credit_is_linked'] is None:
                    text_filter = linked_filter
                else:
                    text_filter = text_filter | linked_filter
            filter = text_filter

        items = filter.order_by(*terms).select_related(
          'series__publisher').distinct()

    elif data['target'] in ['cover', 'issue_cover']:
        filter = Cover.objects.exclude(deleted=True)
        if query:
            text_filter = filter.filter(query)
            if linked_credits_q_objs and data['credit_is_linked'] is not False:
                linked_filter = filter.filter(query_linked)
                for credit_obj in linked_credits_q_objs:
                    linked_filter = linked_filter.filter(credit_obj)
                if data['credit_is_linked'] is None:
                    text_filter = linked_filter
                else:
                    text_filter = text_filter | linked_filter
            filter = text_filter

        items = filter.order_by(*terms).select_related(
          'issue__series__publisher').distinct()

    elif data['target'] == 'sequence':
        filter = Story.objects.exclude(deleted=True)
        if query:
            text_filter = filter.filter(query)
            if linked_credits_q_objs and data['credit_is_linked'] is not False:
                linked_filter = filter.filter(query_linked)
                for credit_obj in linked_credits_q_objs:
                    linked_filter = linked_filter.filter(credit_obj)
                if data['credit_is_linked'] is None:
                    text_filter = linked_filter
                else:
                    text_filter = text_filter | linked_filter
            filter = text_filter

        items = filter.order_by(*terms).select_related(
          'issue__series__publisher', 'type').distinct()

    if data['keywords']:
        for keyword in data['keywords'].split(';'):
            if data['target'] == 'cover':
                items = items.filter(Q(**{'issue__story__keywords__name__%s'
                                          % (op): keyword.strip(),
                                          'issue__story__type':
                                          STORY_TYPES['cover']}))
            elif data['target'] == 'issue_cover':
                items = items.filter(Q(**{'issue__story__keywords__name__%s'
                                          % (op): keyword.strip()}))
            else:
                items = items.filter(Q(**{'keywords__name__%s'
                                          % (op): keyword.strip()}))

    if data.get('updated_since'):
        d = data['updated_since']
        items = items.filter(modified__gte='%04d-%02d-%02d' % (d.year,
                                                               d.month,
                                                               d.day))

    known_count = None
    if matching_stories is not None:
        items, known_count = search_preview.project_issues(
            items, matching_stories)
    return items, data['target'], known_count


def used_search(search_values):
    try:
        del search_values['order1']
        del search_values['order2']
        del search_values['order3']
    except KeyError:
        pass
    if search_values['target'] == 'sequence':
        target = 'Stories'
    elif search_values['target'] == 'indicia_publisher':
        target = 'Indicia Publishers'
    elif search_values['target'] == 'brand':
        target = "Publisher's Brands"
    elif search_values['target'] == 'issue_cover':
        target = "Covers"
    else:
        target = search_values['target'].capitalize()
        if target[-1] != 's':
            target += 's'

    del search_values['target']

    if search_values['method'] == 'iexact':
        method = 'Matches Exactly'
    elif search_values['method'] == 'exact':
        method = 'Matches Exactly (case sensitive)'
    elif search_values['method'] == 'istartswith':
        method = 'Starts With'
    elif search_values['method'] == 'startswith':
        method = 'Starts With (case sensitive)'
    elif search_values['method'] == 'contains':
        method = 'Contains (case sensitive)'
    else:
        method = 'Contains'
    del search_values['method']

    if 'logic' in search_values and search_values['logic'] == 'True':
        logic = 'OR credits, AND other fields'
    else:
        logic = 'AND all fields'
    if 'logic' in search_values:
        del search_values['logic']

    used_search_terms = []
    if 'type' in search_values:
        types = StoryType.objects.filter(
          id__in=search_values.getlist('type')).values_list('name', flat=True)
        text = types[0]
        for storytype in types[1:]:
            text += ', %s' % storytype
        used_search_terms.append(('type', text))
        del search_values['type']
    if 'publication_type' in search_values:
        types = SeriesPublicationType.objects.filter(
          id__in=search_values.getlist('publication_type'))\
                              .values_list('name', flat=True)
        text = types[0]
        for publication_type in types[1:]:
            text += ', %s' % publication_type
        used_search_terms.append(('publication_type', text))
        del search_values['publication_type']
    if 'country' in search_values:
        countries = Country.objects.filter(
          code__in=search_values.getlist('country')).values_list('name',
                                                                 flat=True)
        text = countries[0]
        for country in countries[1:]:
            text += ', %s' % country
        used_search_terms.append(('country', text))
        del search_values['country']
    if 'language' in search_values:
        languages = Language.objects.filter(
          code__in=search_values.getlist('language')).values_list('name',
                                                                  flat=True)
        text = languages[0]
        for language in languages[1:]:
            text += ', %s' % language
        used_search_terms.append(('language', text))
        del search_values['language']
    if 'indexer' in search_values:
        indexers = Indexer.objects.filter(
          id__in=search_values.getlist('indexer'))
        text = str(indexers[0])
        for indexer in indexers[1:]:
            text += ', %s' % str(indexer)
        used_search_terms.append(('indexer', text))
        del search_values['indexer']
    if 'credit_is_linked' in search_values:
        if search_values['credit_is_linked'] == 'True':
            used_search_terms.append(('credit_is_linked',
                                      'both linked and text credits'))
        elif search_values['credit_is_linked'] == 'False':
            used_search_terms.append(('credit_is_linked',
                                      'text credits only'))
        else:
            used_search_terms.append(('credit_is_linked',
                                      'linked credits only'))
        del search_values['credit_is_linked']
    if 'genre' in search_values:
        genres = ''
        for genre in search_values.getlist('genre'):
            genres += '%s, ' % genre
        genres = genres[:-2]
        used_search_terms.append(('genre', genres))
        del search_values['genre']
    for i in search_values:
        if search_values[i] and search_values[i] != 'None':
            used_search_terms.append((i, search_values[i]))
    return target, method, logic, used_search_terms


def _advanced_result_count(items):
    """
    Return the number of results of an Advanced Query for its header
    and its paginator: the distinct ids of the target rows.

    Related rows can repeat a row, and every counted column belongs to
    the row, so its id counts it once. A DISTINCT over all the columns
    of the rows, the long notes among them, made MySQL build and sort a
    temporary table of wide rows. The order is cleared for the count;
    items keeps it for the page.
    """
    return items.order_by().values('pk').distinct().count()


class _AdvancedQueryTableData(TableQuerysetData):
    """
    The rows of every results table of process_advanced.

    compute_order ends the order with the id, so that no two rows tie
    (#873). The id is no column of the table, so django-tables2 found
    no column order in it: the headers lost their sort arrows and their
    links sorted up again. This reads the order without the id, and
    keeps the id last after the table sorts the rows by its columns.
    """

    @property
    def ordering(self):
        """Return the column order of the rows, without the final id."""
        order = self.data.query.order_by
        if order and order[-1] == 'id':
            order = order[:-1]
        aliases = {column.order_by_alias: column.order_by
                   for column in self.table.columns}
        return next(segment(order, aliases), None)

    def order_by(self, aliases):
        """Sort the rows by the columns of aliases, then by the id."""
        super().order_by(aliases)
        order = self.data.query.order_by
        if order and order[-1] != 'id':
            self.data = self.data.order_by(*order, 'id')


# The memory of the range optimizer of MySQL for the reads of an
# Advanced Query that hold a long list of ids: the ids of a page among
# the listed matching ids, the rows of a download by those ids, and the
# ids of the issues found by a story term, whose filter holds the ids
# of the stories of a credit: 64 MB.
ID_LIST_RANGE_MEMORY = 64 * 1024 * 1024


def _range_memory_for_id_lists(execute, sql, params, many, context):
    """
    Give the range optimizer of MySQL ID_LIST_RANGE_MEMORY for the one
    statement of sql; an execute_wrapper of _AdvancedPageData.__getitem__
    (the ids of a page), of _MatchingRows (the rows of a download) and
    of _advanced_matching_ids (the ids of the issues found by a story
    term).

    The page of an Advanced Query is read among the ids of its matches
    (process_advanced for stories, search_preview.project_issues for
    issues), at most ISSUE_RESULT_LIMIT + 1 of them. The default 8 MB of
    the range optimizer holds a list of about 13,000 ids; with a longer
    list MySQL gives up the read by id (warning 3170) and reads the
    whole table again: for the stories found by a title, a second scan
    of the story table. 64 MB holds the 50,001 ids of the limit. MySQL
    reads the hint only right after the first SELECT. MariaDB has no
    such limit and no such variable: its SQL stays as it is.

    The issues found by a story term have their ids read once and their
    page read among those ids too (process_advanced). The read of their
    ids holds a list of the same kind when a credit is searched: the
    ids of the credited stories, which the credit puts in the filter.
    MySQL applies the hint of the first SELECT to the whole statement,
    the derived table of that read included.
    """
    if (not context['connection'].mysql_is_mariadb
            and sql.startswith('SELECT ')):
        sql = 'SELECT /*+ SET_VAR(range_optimizer_max_mem_size=%d) */ %s' % (
            ID_LIST_RANGE_MEMORY, sql[len('SELECT '):])
    return execute(sql, params, many, context)


def _filter_reads_stories(items):
    """
    Say whether the filter of items joins the story table, as a search
    by a feature, a title, a genre or a credit of a story does.

    No index serves a text condition on a story, so each statement with
    such a filter reads the whole story table.
    """
    return Story._meta.db_table in items.query.alias_map


def _advanced_matching_ids(items, limit):
    """
    Return the ids of the rows that items matches, each once and at most
    limit + 1 of them: the ids that _advanced_result_count counts, read
    by one statement.

    The ids come from a derived table and the limit stands after it.
    With the limit inside, MySQL walked the story table through its
    index on deleted, which matches almost every row. The statement
    runs under _range_memory_for_id_lists for the list of ids that a
    credit puts in the filter. A filter that can match nothing (an
    empty list of names: EmptyResultSet) has no SQL to send; the count
    gave 0 for it, so it gives no ids.
    """
    ids = items.order_by().values('pk').distinct()
    try:
        sql, params = ids.query.get_compiler(items.db).as_sql()
    except EmptyResultSet:
        return []
    # sql holds the %s of its parameters: it is joined, never formatted.
    outside = ') matching LIMIT %d' % (limit + 1)
    database = connections[items.db]
    with database.execute_wrapper(_range_memory_for_id_lists):
        with database.cursor() as cursor:
            cursor.execute('SELECT * FROM (' + sql + outside, params)
            return [row[0] for row in cursor.fetchall()]


class _MatchingRows(QuerySet):
    """
    The rows of a download of process_advanced, read by the ids of its
    matches (_matching_rows): each read of them runs under
    _range_memory_for_id_lists, also after the view has returned, when
    the streamed CSV file reads them as it is sent.
    """

    def _fetch_all(self):
        """Read the rows under _range_memory_for_id_lists."""
        with connections[self.db].execute_wrapper(
                _range_memory_for_id_lists):
            super()._fetch_all()


def _matching_rows(items, ids):
    """
    Return the rows of items for a download of process_advanced (the
    CSV route, the raw downloads and the download of the shown table):
    the rows whose ids are ids, every id that items matches, in the
    order of items and with its related rows.

    The filter of items, which reads the story table with a text
    condition that no index serves, is not read again: with it and
    the list of ids outside _range_memory_for_id_lists, the read of
    the rows of the CSV of the Issues with Script "Stan Lee" (15,654
    issues) took 17 to 19 s on a copy of the catalog.
    """
    rows = _MatchingRows(items.model, using=items.db).filter(
        pk__in=ids).order_by(*items.query.order_by).distinct()
    rows.query.select_related = items.query.select_related
    return rows


class _AdvancedPageData(_AdvancedQueryTableData):
    """
    The rows of an issue, series or story results page of
    process_advanced, read in two queries: the ids of the rows of the
    page, then the rows by id from rows, a queryset of the target model
    with the relations that its table shows, so that a row reads
    nothing more for its display (publisher code, variant, country,
    feature names).

    The paginated query then selects only the ids and the sort columns:
    a DISTINCT over every column of the rows and of their related rows
    (the long notes and story texts among them) made MySQL sort wide
    rows in a temporary table for each page.
    """

    def __init__(self, data, rows):
        """Keep the result rows (data) and the read of a page (rows)."""
        super().__init__(data)
        self.rows = rows

    def __getitem__(self, key):
        """Return the rows of the slice key, in the order of the rows."""
        items = self.data
        # Keep the default 100-row page plus one lookahead row bounded.
        # Larger custom pages and non-page access keep the original fetch.
        if (not isinstance(key, slice) or key.step is not None
                or key.stop is None
                or not 0 < key.stop - (key.start or 0) <= 101
                or not items.ordered):
            return super().__getitem__(key)

        # The table has already applied its sort. DISTINCT keeps any
        # additional sort columns, so the same row can appear twice.
        with connections[items.db].execute_wrapper(
                _range_memory_for_id_lists):
            row_ids = list(items.select_related(None).values_list(
                'pk', flat=True)[key])
        rows = self.rows.using(items.db).order_by().in_bulk(row_ids)
        if len(rows) != len(set(row_ids)):
            # A row disappeared between the two queries. Refetch the
            # original page rather than returning it with missing rows.
            return super().__getitem__(key)
        return [rows[row_id] for row_id in row_ids]


class AdvancedSearchIssueTable(IssuePublisherTable):
    """Prepare display relations only for the visible HTML results."""

    class Meta(IssuePublisherTable.Meta):
        pass

    def before_render(self, request):
        super().before_render(request)
        if hasattr(self, 'page'):
            # The paginator has already materialized the visible Issue rows.
            # Load countries without widening the DISTINCT search query.
            prefetch_related_objects(
                [row.record for row in self.paginated_rows],
                'series__publisher__country',
            )


def process_advanced_preview(request):
    response = search_preview.submission_response(request)
    if response is not None:
        return response
    return process_advanced(request, preview=True)


def process_advanced(request, export_csv=False, *, preview=False):
    """
    Runs advanced searches.
    """
    if export_csv and not request.user.is_authenticated:
        return HttpResponse(
          "Login required to download the search results as CSV file.",
          status=403)

    known_count = None
    try:
        if preview:
            items, target, known_count = _build_advanced_search(
                request, form_renderer=search_preview.render_form,
                issue_preview=True)
        else:
            items, target = do_advanced_search(request)
    except ViewTerminationError as response:
        return response.response

    if 'random_search' in request.GET:
        if items.count():
            # using DB random via order_by('?') is rather expensive
            select = randint(0, items.count()-1)
            # nullify imposed ordering, use db one
            item = items.order_by()[select]
            return HttpResponseRedirect(item.get_absolute_url())

    # Store the URL minus the page setting so that we can use
    # it to build the URLs for the links to other pages.
    get_copy = request.GET.copy()
    get_copy.pop('page', None)
    query_string = get_copy.urlencode()
    display_target, method, logic, used_search_terms = used_search(get_copy)
    query_string = urlencode(parse_qsl(query_string))

    matching_ids = None
    if target == 'sequence' and known_count is None:
        # No index serves a story text condition such as a title that
        # contains a word: the count and the page ids each scanned the
        # whole story table. Read the matching ids once, one past the
        # limit, as search_preview.project_issues does; the count is
        # their number and the page is read among them.
        limit = search_preview.ISSUE_RESULT_LIMIT
        story_ids = list(items.order_by().values_list(
            'pk', flat=True).distinct()[:limit + 1])
        known_count = len(story_ids)
        if known_count <= limit:
            items = items.filter(pk__in=story_ids)
            matching_ids = story_ids
    elif (target == 'issue' and known_count is None
            and _filter_reads_stories(items)):
        # The issues found by a story term had the same two scans. Read
        # their ids once, one past the limit, with the limit outside the
        # read (_advanced_matching_ids); the count is their number and
        # the page is read among them. An Issues search with no story
        # term keeps its count: to read and send back the ids of a long
        # list costs more than to count it.
        limit = search_preview.ISSUE_RESULT_LIMIT
        issue_ids = _advanced_matching_ids(items, limit)
        known_count = len(issue_ids)
        if known_count <= limit:
            items = items.filter(pk__in=issue_ids)
            matching_ids = issue_ids

    total_results = (_advanced_result_count(items)
                     if known_count is None else known_count)
    if total_results > search_preview.ISSUE_RESULT_LIMIT:
        if preview:
            return_url = urlresolvers.reverse('advanced_search_preview')
            return_label = 'Query Preview'
        else:
            return_url = urlresolvers.reverse(advanced_search)
            return_label = 'Advanced Query'
        return render_error(
          request,
          'More than 50,000 results, please limit the search range. '
          '<a href="%s?%s">Return to %s</a>' % (
            return_url, query_string, return_label),
          redirect=False, is_safe=True)

    if matching_ids is not None and (export_csv or '_export' in request.GET):
        # A download reads every matching row: by the ids already read.
        items = _matching_rows(items, matching_ids)

    if export_csv:
        return raw_export_response(items, 'db_csv')

    heading = mark_safe('matching your <a href="#search_terms">query</a>')

    context = {'object': target,
               'target': display_target,
               'heading': heading,
               'plural_suffix': 's',
               'query_string': query_string,
               'used_search_terms': used_search_terms,
               'method': method,
               'logic': logic,
               'advanced_search': True,
               }

    template = 'gcd/search/tw_generic_list_sortable.html'
    if preview:
        template = 'gcd/search/advanced_preview_results.html'
        context.update(
            search_preview.results_context(request, used_search_terms))

    if target in ['cover', 'issue_cover']:
        context['item_name'] = 'cover'
        if target == 'issue_cover':
            context['item_name'] = 'covers for issue'
        table = CoverIssuePublisherEditTable(
          _AdvancedQueryTableData(items),
          template_name=TW_SORT_GRID_TEMPLATE)
        return generic_sortable_list(request, items, table, template, context,
                                     50, known_count=total_results)

    # The issue, series and story pages read the ids of their rows, then
    # the rows by id; a download reads every row of items.
    by_id = ('_export' not in request.GET
             and 'random_search' not in request.GET)
    # The issue name shows its publisher code number: only active type-1
    # codes count toward the exactly-one rule (Issue._descriptor_addon).
    publisher_codes = PublisherCodeNumber.objects.filter(
        number_type_id=1, deleted=False).only('issue_id', 'number')

    if target == 'sequence':
        table_items = _AdvancedQueryTableData(items)
        if by_id:
            table_items = _AdvancedPageData(
                items, Story.objects.filter(deleted=False).select_related(
                    'issue__series__publisher__country',
                    'issue__variant_of', 'type')
                .prefetch_related('feature_name', Prefetch(
                    'issue__code_number', queryset=publisher_codes,
                    to_attr='_story_search_publisher_codes')))
        table = StoryTable(table_items, template_name=TW_SORT_TABLE_TEMPLATE)
        if preview:
            context.update(item_name='stor', plural_suffix='y,ies')
        else:
            context['item_name'] = 'sequence'

    if target == 'issue':
        table_items = _AdvancedQueryTableData(items)
        if by_id:
            table_items = _AdvancedPageData(
                items, Issue.objects.filter(deleted=False).select_related(
                    'series__publisher', 'variant_of')
                .prefetch_related(Prefetch(
                    'code_number', queryset=publisher_codes,
                    to_attr='_story_search_publisher_codes')))
        table = AdvancedSearchIssueTable(table_items,
                                         template_name=TW_SORT_TABLE_TEMPLATE)
        context['item_name'] = 'issue'
        # The bulk-edit view reruns Classic matching, not preview matching.
        if (not preview and request.user.has_perm('indexer.can_reserve')
                and not settings.MYCOMICS):
            context['bulk_edit'] = urlresolvers.reverse('edit_issues_in_bulk')

    if target == 'series':
        items = _series_table_relations(request, items)
        table_items = _AdvancedQueryTableData(items)
        if by_id:
            table_items = _AdvancedPageData(items, _series_table_relations(
                request, Series.objects.filter(deleted=False)
                .select_related('publisher')))
        table = SeriesPublisherTable(table_items,
                                     template_name=TW_SORT_TABLE_TEMPLATE)
        context['item_name'] = 'series'
        context['plural_suffix'] = ''

    if target == 'publisher':
        table = PublisherSearchTable(_AdvancedQueryTableData(items),
                                     template_name=TW_SORT_TABLE_TEMPLATE)
        context['item_name'] = 'publisher'

    if target == 'indicia_publisher':
        table = IndiciaPublisherSearchTable(
          _AdvancedQueryTableData(items),
          template_name=TW_SORT_TABLE_TEMPLATE)
        context['item_name'] = 'indicia publisher'

    if target == 'brand_group':
        table = BrandGroupSearchTable(
          _AdvancedQueryTableData(items),
          template_name=TW_SORT_TABLE_TEMPLATE)
        context['item_name'] = 'brand group'

    if target == 'brand_emblem':
        table = BrandEmblemSearchTable(
          _AdvancedQueryTableData(items),
          template_name=TW_SORT_TABLE_TEMPLATE)
        context['item_name'] = 'brand emblem'

    return generic_sortable_list(request, items, table, template, context,
                                 known_count=total_results)


def combine_q(data, *qobjs):
    """
    The queries against each table must be anded as they will be run using
    JOINs in a single query.  The method compute_prefix adjusted the query
    terms to work with the JOIN as they were added in each of the
    search_* methods.
    """
    filtered = [x for x in qobjs if x is not None]
    if filtered:
        return reduce(lambda x, y: x & y, filtered)
    return None


# The model of the rows of each target of an Advanced Query.
_ADVANCED_TARGET_MODELS = {
    'publisher': Publisher, 'brand_group': BrandGroup,
    'brand_emblem': Brand, 'indicia_publisher': IndiciaPublisher,
    'series': Series, 'issue': Issue, 'cover': Cover,
    'issue_cover': Cover, 'sequence': Story,
}


def _not_deleted_terms(target, prefix):
    """
    Return the term that keeps out the deleted rows of a searched table,
    as a list of at most one Q, for the q_and_only of the search_*
    functions of an Advanced Query; prefix leads from the target rows
    to the searched table, as compute_prefix returns it.

    - No prefix: the searched table is the target's own table, whose
      deleted rows _build_advanced_search already excludes. A second
      "deleted = False" on it made MySQL read the table through its
      index on deleted, which matches almost every row, so no term.
    - A prefix of required ForeignKeys only (the series of an issue,
      the publisher of a series): each target row has exactly one row
      there, so "not deleted" keeps the same rows as "deleted = False"
      and lets MySQL read the table without its index on deleted.
    - Any other prefix (a reverse relation, a ManyToManyField or a
      ForeignKey that may be empty): "deleted < True", which there
      means that a row matches that is not deleted; its negation would
      mean that no matching row is deleted. deleted is never NULL, so
      it keeps the rows of "deleted = False", for which MySQL read the
      table through its index on deleted (an issue search by story
      title, a series search by issue notes).
    """
    if not prefix:
        return []
    model = _ADVANCED_TARGET_MODELS[target]
    for name in prefix[:-2].split('__'):
        field = model._meta.get_field(name)
        if not field.many_to_one or field.null:
            return [Q(**{'%sdeleted__lt' % prefix: True})]
        model = field.related_model
    return [~Q(**{'%sdeleted' % prefix: True})]


def search_dates(data, formatter=lambda d, start_end: d.year,
                 start_name='year_began', end_name='year_ended'):
    """
    Add query terms for date ranges, which may have either or both
    endpoints, or may be absent.  Note that strftime cannot handle
    years before 1900, hence the formatter callable.
    """

    # TODO: Could probably use __range operator if end dates were more
    #       reliable / structured.
    # TODO: If start and end name are the same, this could be done better.
    q_and_only = []
    if data['start_date']:
        begin_after_start = \
          {'%s__gte' % start_name: formatter(data['start_date'], True)}
        end_after_start = {'%s__gte' % end_name: formatter(data['start_date'],
                                                           True)}

        if data['end_date']:
            q_and_only.append(Q(**begin_after_start) & Q(**end_after_start))
        else:
            q_and_only.append(Q(**begin_after_start))

    if data['end_date']:
        begin_before_end = \
          {'%s__lte' % start_name: formatter(data['end_date'], False)}
        end_before_end = {'%s__lte' % end_name: formatter(data['end_date'],
                                                          False)}

        if data['start_date']:
            q_and_only.append(Q(**begin_before_end) & Q(**end_before_end))
        else:
            q_and_only.append(Q(**begin_before_end))

    return q_and_only


def search_publishers(data, op):
    """
    Handle publisher fields.
    """
    target = data['target']
    prefix = compute_prefix(target, 'publisher')

    q_and_only = []
    if data['country']:
        q_and_only.append(Q(**{'%scountry__code__in' % prefix:
                               data['country']}))
    if target == 'publisher':
        q_and_only.extend(search_dates(data,
                                       start_name='%syear_began' % prefix,
                                       end_name='%syear_ended' % prefix))

    q_objs = []
    if data['pub_name']:
        pub_name_q = Q(**{'%sname__%s' % (prefix, op): data['pub_name']})
        q_objs.append(pub_name_q)
    # one more like this and we should refactor the code :-)
    if data['pub_notes']:
        pub_notes_q = Q(**{'%snotes__%s' % (prefix, op):
                           data['pub_notes']})
        q_objs.append(pub_notes_q)

    if q_and_only or q_objs:
        q_and_only.extend(_not_deleted_terms(target, prefix))
    return compute_qobj(data, q_and_only, q_objs)


def search_brand_groups(data, op):
    """
    Handle brand group fields.
    """
    target = data['target']
    if data['brand_group'] or data['brand_notes'] or target == 'brand_group':
        prefix = compute_prefix(target, 'brand_group')
    else:
        return None

    q_and_only = []
    q_objs = []
    if target == 'brand_group':
        q_and_only.extend(search_dates(data,
                                       start_name='%syear_began' % prefix,
                                       end_name='%syear_ended' % prefix))
    if data['brand_group']:
        q_objs.append(
          Q(**{'%sname__%s' % (prefix, op): data['brand_group']}))
    if data['brand_notes']:
        q_objs.append(
          Q(**{'%snotes__%s' % (prefix, op): data['brand_notes']}))

    if q_and_only or q_objs:
        q_and_only.extend(_not_deleted_terms(target, prefix))
    return compute_qobj(data, q_and_only, q_objs)


def search_brands(data, op):
    """
    Handle brand emblem fields.
    """
    target = data['target']
    if data['brand_emblem'] or data['brand_notes'] or target == 'brand_emblem':
        prefix = compute_prefix(target, 'brand_emblem')
    else:
        return None

    q_and_only = []
    q_objs = []
    if target == 'brand_emblem':
        q_and_only.extend(search_dates(data,
                                       start_name='%syear_began' % prefix,
                                       end_name='%syear_ended' % prefix))
    if data['brand_emblem']:
        if data['brand_emblem'] == IS_EMPTY and target == 'issue':
            return Q(**{'%sisnull' % prefix: True}) & Q(**{'no_brand': False})
        if data['brand_emblem'] == IS_NONE and target == 'issue':
            return Q(**{'no_brand': True})
        q_objs.append(
          Q(**{'%sname__%s' % (prefix, op): data['brand_emblem']}))
    if data['brand_notes']:
        q_objs.append(
          Q(**{'%snotes__%s' % (prefix, op): data['brand_notes']}))

    if q_and_only or q_objs:
        q_and_only.extend(_not_deleted_terms(target, prefix))
    return compute_qobj(data, q_and_only, q_objs)


def search_indicia_publishers(data, op):
    """
    Handle indicia_publisher fields.
    """
    target = data['target']
    if data['indicia_publisher'] or data['ind_pub_notes'] or \
       data['is_surrogate'] is not None or target == 'indicia_publisher':
        prefix = compute_prefix(target, 'indicia_publisher')
    else:
        return None

    q_and_only = []
    q_objs = []
    if target == 'indicia_publisher':
        q_and_only.extend(search_dates(data,
                                       start_name='%syear_began' % prefix,
                                       end_name='%syear_ended' % prefix))
    if data['indicia_publisher']:
        if data['indicia_publisher'] == IS_EMPTY and target == 'issue':
            return Q(**{'%sisnull' % prefix: True})
        q_objs.append(
          Q(**{'%sname__%s' % (prefix, op): data['indicia_publisher']}))
    if data['ind_pub_notes']:
        q_objs.append(
          Q(**{'%snotes__%s' % (prefix, op): data['ind_pub_notes']}))
    if data['is_surrogate'] is not None:
        if data['is_surrogate'] is True:
            q_objs.append(Q(**{'%sis_surrogate' % prefix: True}))
        else:
            q_objs.append(Q(**{'%sis_surrogate' % prefix: False}))

    if q_and_only or q_objs:
        q_and_only.extend(_not_deleted_terms(target, prefix))
    return compute_qobj(data, q_and_only, q_objs)


def search_series(data, op):
    """
    Handle series fields.
    """
    target = data['target']
    prefix = compute_prefix(target, 'series')

    q_and_only = []
    if target == 'series':
        q_and_only.extend(search_dates(data,
                                       start_name='%syear_began' % prefix,
                                       end_name='%syear_ended' % prefix))

    if data['publication_type']:
        publication_type_qargs = {'%spublication_type__in' % prefix:
                                  data['publication_type']}
        q_and_only.append(Q(**publication_type_qargs))

    if data['language']:
        language_qargs = {'%slanguage__code__in' % prefix: data['language']}
        q_and_only.append(Q(**language_qargs))

    q_objs = []
    if data['series']:
        q_objs.append(Q(**{'%sname__%s' % (prefix, op): data['series']}))
    if 'series_year_began' in data and data['series_year_began']:
        q_and_only.append(Q(**{'%syear_began' % prefix:
                            int(data['series_year_began'])}))
    if data['series_notes']:
        q_objs.append(Q(**{'%snotes__%s' % (prefix, op):
                           data['series_notes']}))
    if data['tracking_notes']:
        q_objs.append(Q(**{'%stracking_notes__%s' % (prefix, op):
                           data['tracking_notes']}))
    if data['not_reserved']:
        q_objs.append(Q(**{'%songoing_reservation__isnull' % prefix: True}) &
                      Q(**{'%sis_current' % prefix: True}))
    if data['is_current']:
        q_objs.append(Q(**{'%sis_current' % prefix: True}))
    if data['is_comics'] is not None:
        if data['is_comics'] is True:
            q_objs.append(Q(**{'%sis_comics_publication' % prefix: True}))
        else:
            q_objs.append(Q(**{'%sis_comics_publication' % prefix: False}))

    # Format fields
    if data['color']:
        q_objs.append(Q(**{'%scolor__%s' % (prefix, op): data['color']}))
    if data['dimensions']:
        q_objs.append(Q(**{'%sdimensions__%s' % (prefix, op):
                           data['dimensions']}))
    if data['paper_stock']:
        q_objs.append(Q(**{'%spaper_stock__%s' % (prefix, op):
                           data['paper_stock']}))
    if data['binding']:
        q_objs.append(Q(**{'%sbinding__%s' % (prefix, op): data['binding']}))
    if data['publishing_format']:
        q_objs.append(Q(**{'%spublishing_format__%s' % (prefix, op):
                           data['publishing_format']}))

    try:
        if data['issue_count'] is not None and data['issue_count'] != '':
            range_match = match(COUNT_RANGE_REGEXP, data['issue_count'])
            if range_match:
                if not range_match.group('min'):
                    q_objs.append(Q(**{'%sissue_count__lte' % prefix:
                                       int(range_match.group('max'))}))
                elif not range_match.group('max'):
                    q_objs.append(Q(**{'%sissue_count__gte' % prefix:
                                       int(range_match.group('min'))}))
                else:
                    q_objs.append(Q(**{'%sissue_count__range' % prefix:
                                       (int(range_match.group('min')),
                                        int(range_match.group('max')))}))
            else:
                q_objs.append(Q(**{'%sissue_count__exact' % prefix:
                                   int(data['issue_count'])}))
    except ValueError:
        raise SearchError("Issue count must be an integer or an integer "
                          "range reparated by a hyphen (e.g. 100-200, "
                          "100-, -200).")

    if q_and_only or q_objs:
        q_and_only.extend(_not_deleted_terms(target, prefix))

    return compute_qobj(data, q_and_only, q_objs)


def issue_date_formatter(date, start_end):
    month = date.month
    if start_end and date.day == 1:
        day = 0
        if month == 1:
            month = 0
    else:
        day = date.day
    return '%04d-%02d-%02d' % (date.year, month, day)


def search_issues(data, op, stories_q=None):
    """
    Handle issue fields.
    """
    target = data['target']
    prefix = compute_prefix(target, 'issue')

    q_and_only = []
    if target in ['issue', 'cover', 'issue_cover', 'feature', 'sequence']:
        if data['use_on_sale_date']:
            q_and_only.extend(search_dates(data, issue_date_formatter,
                                           '%son_sale_date' % prefix,
                                           '%son_sale_date' % prefix))
        else:
            q_and_only.extend(search_dates(data, issue_date_formatter,
                                           '%skey_date' % prefix,
                                           '%skey_date' % prefix))

    if data['price']:
        q_and_only.append(Q(**{'%sprice__%s' % (prefix, op): data['price']}))

    q_objs = []
    if data['issues']:
        q_objs.append(handle_numbers('issues', data, prefix))
    if data['volume']:
        q_objs.append(handle_numbers('volume', data, prefix))
    if data['issue_title']:
        q_objs.append(Q(**{'%stitle__%s' % (prefix, op):
                        data['issue_title']}) &
                      Q(**{'%sseries__has_issue_title' % prefix: True}))
    if data['variant_name']:
        q_objs.append(Q(**{'%svariant_name__%s' % (prefix, op):
                        data['variant_name']}))
    if data['is_variant'] is not None:
        if data['is_variant'] is True:
            q_objs.append(~Q(**{'%svariant_of' % prefix: None}))
        else:
            q_objs.append(Q(**{'%svariant_of' % prefix: None}))
    if data['has_variant_name'] is not None:
        # a negated exact through a join to several issues would reject the
        # whole publisher as soon as one of its issues has no name
        lookup = 'gt' if data['has_variant_name'] else 'exact'
        q_objs.append(Q(**{'%svariant_name__%s' % (prefix, lookup): ''}))
    if data['has_variants'] is not None:
        variants = Exists(Issue.objects.filter(
          variant_of=OuterRef('%sid' % prefix), deleted=False))
        q_objs.append(variants if data['has_variants'] else ~variants)
    if data['issue_date']:
        q_objs.append(
          Q(**{'%spublication_date__%s' % (prefix, op): data['issue_date']}))
    if data['cover_needed']:
        # an issue needs a cover if it has no active cover, or an active
        # cover marked for replacement; deleted covers do not count
        active_covers = Cover.objects.filter(
          issue_id=OuterRef('%sid' % prefix), deleted=False)
        q_objs.append(~Exists(active_covers) |
                      Exists(active_covers.filter(marked=True)))
    if data['is_indexed'] is not None:
        if data['is_indexed'] is True:
            q_objs.append(Q(**{'%sis_indexed' % prefix: INDEXED['full']}) &
                          Q(**{'%svariant_of' % prefix: None}))
        else:
            q_objs.append(~Q(**{'%sis_indexed' % prefix: INDEXED['full']}) &
                          Q(**{'%svariant_of' % prefix: None}))
    if data['image_resources'] is not None:
        if 'has_soo' in data['image_resources']:
            q_objs.append(Q(**{'%simage_resources__type__name' % prefix:
                               'SoOScan'}))
        if 'needs_soo' in data['image_resources']:
            q_objs.append(
              ((~Q(**{'%simage_resources__type__name' % prefix: 'SoOScan'}))
               & Q(**{'%sstory__type' % prefix: STORY_TYPES['soo']}))
              | Q(**{'%simage_resources__marked' % prefix: True}))
        if 'has_indicia' in data['image_resources']:
            q_objs.append(
              Q(**{'%simage_resources__type__name' % prefix: 'IndiciaScan'}))
        if 'needs_indicia' in data['image_resources']:
            q_objs.append(
              (~Q(**{'%simage_resources__type__name' % prefix: 'IndiciaScan'}))
              | Q(**{'%simage_resources__marked' % prefix: True}))
    if data['indexer']:
        q_objs.append(
          Q(**{'%srevisions__changeset__indexer__indexer__in' % prefix:
               data['indexer']}) &
          Q(**{'%srevisions__changeset__state' % prefix: states.APPROVED}))
    if data['isbn']:
        q_objs.append(compute_isbn_qobj(data['isbn'], prefix, op) &
                      Q(**{'%sseries__has_isbn' % prefix: True}))
    if data['barcode']:
        q_objs.append(Q(**{'%sbarcode__%s' % (prefix, op): data['barcode']}) &
                      Q(**{'%sseries__has_barcode' % prefix: True}))
    if data['indicia_frequency']:
        q_objs.append(Q(**{'%sindicia_frequency__%s' % (prefix, op):
                           data['indicia_frequency']}) &
                      Q(**{'%sseries__has_indicia_frequency' % prefix: True}))
    if data['rating']:
        q_objs.append(Q(**{'%srating__%s' % (prefix, op): data['rating']}) &
                      Q(**{'%sseries__has_rating' % prefix: True}))
    if data['issue_notes']:
        q_objs.append(Q(**{'%snotes__%s' % (prefix, op): data['issue_notes']}))

    if data['issue_reprinted'] is not None:
        if data['issue_reprinted'] == 'has_reprints':
            q_objs.append(Q(**{'%sfrom_all_reprints__isnull' % prefix: False}))
        elif data['issue_reprinted'] == 'is_reprinted':
            q_objs.append(Q(**{'%sto_all_reprints__isnull' % prefix: False}))
        elif data['issue_reprinted'] == 'issue_level_reprints':
            q_objs.append(Q(**{'%sfrom_all_reprints__target__isnull' % prefix:
                               True}) &
                          ~Q(**{'%sfrom_all_reprints__origin__isnull' % prefix:
                                True}))
        elif data['issue_reprinted'] == 'issue_level_reprinted':
            q_objs.append(Q(**{'%sto_all_reprints__origin__isnull' % prefix:
                               True}) &
                          ~Q(**{'%sto_all_reprints__target__isnull' % prefix:
                                True}))

    if 'in_collection' in data and data['in_collection']:
        if data['in_selected_collection']:
            q_objs.append(Q(**{'%scollectionitem__collections__in' % prefix:
                               data['in_collection']}))
        else:
            q_objs.append(~Q(**{'%scollectionitem__collections__in' % prefix:
                                data['in_collection']}))

    try:
        if data['issue_pages'] is not None and data['issue_pages'] != '':
            range_match = match(PAGE_RANGE_REGEXP, data['issue_pages'])
            if range_match:
                page_start = Decimal(range_match.group('begin'))
                page_end = Decimal(range_match.group('end'))
                q_objs.append(Q(**{'%spage_count__range' % prefix:
                                   (page_start, page_end)}))
            else:
                q_objs.append(Q(**{'%spage_count' % prefix:
                                   Decimal(data['issue_pages'])}))
    except ValueError:
        raise SearchError("Page count must be a decimal number or a pair of "
                          "decimal numbers separated by a hyphen.")
    if data['issue_pages_uncertain'] is not None:
        q_objs.append(Q(**{'%spage_count_uncertain' %
                           prefix: data['issue_pages_uncertain']}))

    # issue_editing is handled in search_stories since it is a credit
    # need to account for that here
    if q_and_only or q_objs or data['issue_editing']:
        q_and_only.extend(_not_deleted_terms(target, prefix))

    return compute_qobj(data, q_and_only, q_objs)


def handle_numbers(field, data, prefix):
    """
    The issue and volume number fields accepts issues, hyphenated issue ranges,
    and comma-separated lists of either form.  Large numeric ranges
    result in large lists passed to the IN clause due to issue numbers
    not really being numeric in our data set.
    """
    # Commas can be backslash-escaped, and a literal backslash before
    # a comma can itself be escaped.  Backslashes elsewhere must not
    # be escaped.  This could be handled more consistently and intuitively.
    q_or_only = []
    issue_nums = split(r'\s*(?<!\\),\s*', data[field])
    nums_in = []
    for num in issue_nums:
        esc = sub(r'\\,', ',', num)
        range_match = match(r'(?P<begin>\d+)\s*-\s*(?P<end>\d+)$', esc)
        if range_match:
            # Sadly, issues are not really numbers all the time and
            # therefore the "between" operator (__range) does not
            # function properly on them, nor do numeric comparisions
            # as provided by __gte and __lte.  This is true even
            # when they *are* numbers because the database thinks
            # they are strings.
            num_range = list(range(int(range_match.group('begin')),
                                   int(range_match.group('end')) + 1))
            nums_in.extend(num_range)
        else:
            nums_in.append(esc)

    if nums_in:
        if field == 'issues':
            q_or_only.append(Q(**{'%snumber__in' % prefix: nums_in}))
        else:
            q_or_only.append(Q(**{'%svolume__in' % prefix: nums_in}) &
                             Q(**{'%sseries__has_volume' % prefix: True}))

    # add verbatim search when nothing processed (e.g. 100-1) or actual range
    if len(nums_in) != 1:
        if field == 'issues':
            q_or_only.append(Q(**{'%snumber' % prefix: data[field]}))
        else:
            q_or_only.append(Q(**{'%svolume' % prefix: data[field]}) &
                             Q(**{'%sseries__has_volume' % prefix: True}))

    return reduce(lambda x, y: x | y, q_or_only)


def _linked_story_ids(creator, credit_field, op):
    """
    Return the ids of the stories with a linked credit of credit_field
    for a creator name that matches creator by op, for the id IN list
    of a credit term of an Advanced Query (_linked_story_credit_filters).

    Neither read is sorted: an IN list needs no order, and the default
    order of the creator names (sort name, then birth year) made the
    read of the names for Script "Stan Lee" about twice as slow on a
    copy of the catalog.
    """
    creator_q_obj = Q(**{'name__%s' % op: creator})
    creator_q_obj |= Q(**{
        'creator__gcd_official_name__%s' % op: creator,
    })
    # Materialize the ids; MySQL optimizes IN (subquery) poorly. See
    # https://docs.djangoproject.com/en/5.2/ref/models/querysets/#nested-queries-performance
    creators = list(CreatorNameDetail.objects.filter(creator_q_obj)
                    .order_by().values_list('id', flat=True))
    return list(Story.objects.filter(
        credits__creator__id__in=creators,
        credits__deleted=False,
        credits__credit_type__id=CREDIT_TYPES[credit_field])
        .order_by().values_list('id', flat=True))


def _linked_feature_name_ids(feature, op):
    """
    Return the ids of the feature names that the Feature field of an
    Advanced Query finds as linked features (search_stories).

    A sequence links to a name of a feature (Story.feature_name), so a
    name matches by its own text, such as a second name of the feature,
    or by the name of its feature, as the older link to the feature
    did. The ids are read first, as _linked_story_ids does, so that the
    query of the sequences holds no search over the names.
    """
    return list(FeatureNameDetail.objects.filter(
        Q(**{'name__%s' % op: feature}) |
        Q(**{'feature__name__%s' % op: feature}))
        .values_list('id', flat=True))


def _linked_story_credit_filters(search_value, credit_field, prefix, op):
    creator_names = [creator.strip()
                     for creator in search_value.split(';')
                     if creator.strip()]
    if not creator_names:
        return [Q(**{'%sid__in' % prefix: [-1]})]

    filters = []
    for creator in creator_names:
        # Keep unmatched terms represented so AND searches cannot drop them.
        stories = _linked_story_ids(creator, credit_field, op) or [-1]
        filters.append(Q(**{'%sid__in' % prefix: stories}))
    return filters


def _issue_preview_credit_q(data, value, field, op, *, issue_level=False,
                           use_story_ids=False):
    """Match one role on the Story, or on its Issue for Issue editing."""
    text_lookup = 'issue__editing' if issue_level else field
    text = Q(**{f'{text_lookup}__{op}': value})
    source = data['credit_is_linked']
    if source is False:
        return text

    if use_story_ids:
        linked = search_preview.linked_story_id_predicate(value, field, op)
        return linked if source is None else text | linked

    if issue_level:
        credits = IssueCredit.objects.filter(issue_id=OuterRef('issue_id'))
        names = [value]
    else:
        credits = StoryCredit.objects.filter(story_id=OuterRef('pk'))
        names = [name.strip() for name in value.split(';') if name.strip()]
    credits = credits.filter(deleted=False, credit_type_id=CREDIT_TYPES[field])
    linked_conditions = [Q(Exists(credits.filter(
        Q(**{f'creator__name__{op}': name}) |
        Q(**{f'creator__creator__gcd_official_name__{op}': name}),
    ))) for name in names]
    # Keep the existing semicolon rules for linked names. In both-source
    # mode the choice is per role, not per name within a role.
    linked = compute_qobj(data, [], linked_conditions) or Q(pk__in=[])
    return linked if source is None else text | linked


def search_stories(data, op, *, issue_preview=False, use_story_ids=False):
    """Build Story predicates, or a standalone queryset for the ID path."""
    target = data['target']
    story_credit_fields = {
        'script': 'script',
        'pencils': 'pencils',
        'inks': 'inks',
        'colors': 'colors',
        'letters': 'letters',
        'story_editing': 'editing',
    }
    same_story = (issue_preview and target == 'issue' and
                  any(data[field] for field in story_credit_fields))
    prefix = '' if same_story else compute_prefix(target, 'sequence')

    q_objs = []
    text_credits_q_objs = []
    linked_credits_q_objs = []
    q_and_only = []

    for search_field, credit_field in story_credit_fields.items():
        search_value = data[search_field]
        if not search_value:
            continue

        if same_story:
            q_objs.append(_issue_preview_credit_q(
                data, search_value, credit_field, op,
                use_story_ids=use_story_ids))
            continue

        text_credits_q_objs.append(
            Q(**{'%s%s__%s' % (prefix, credit_field, op): search_value}))
        linked_credits_q_objs.extend(_linked_story_credit_filters(
            search_value, credit_field, prefix, op))

    for field in ('title', 'first_line', 'job_number', 'characters',
                  'synopsis', 'reprint_notes', 'notes'):
        if data[field]:
            q_and_only.append(Q(**{'%s%s__%s' % (prefix, field, op):
                                data[field]}))

    if data['reprint_link_notes']:
        # two subqueries instead of a list of ids: a common word can match
        # a large part of the 1.5 million links, whose notes have no index
        links = Reprint.objects.filter(
            **{'notes__%s' % op: data['reprint_link_notes']})
        q_and_only.append(Q(**{'%sid__in' % prefix: links.values('origin')}) |
                          Q(**{'%sid__in' % prefix: links.values('target')}))

    if data['feature']:
        text_feature = Q(**{'%sfeature__%s' % (prefix, op): data['feature']})
        if data['feature_is_linked'] is False:
            q_and_only.append(text_feature)
        else:
            names = _linked_feature_name_ids(data['feature'], op)
            # The sequences of the names as a subquery: a join of the
            # links under the OR with the text made MySQL look up the
            # links of every sequence that it read.
            linked = Story.feature_name.through.objects.filter(
                featurenamedetail_id__in=names).values('story_id')
            linked_feature = Q(**{'%sid__in' % prefix: linked})
            if data['feature_is_linked'] is None:
                q_and_only.append(linked_feature | text_feature)
            else:
                q_and_only.append(linked_feature)

    if data['type']:
        q_and_only.append(Q(**{'%stype__in' % prefix: data['type']}))

    if data['genre']:
        for genre in data['genre']:
            q_and_only.append(Q(**{'%sgenre__icontains' % prefix: genre}) |
                              Q(**{'%sfeature_name__feature__genre__icontains'
                                   % prefix: genre}))

    if data['story_reprinted'] != '':
        if data['story_reprinted'] == 'from':
            q_and_only.append(Q(**{'%sfrom_all_reprints__isnull' % prefix:
                                   False}))
        elif data['story_reprinted'] == 'in':
            q_and_only.append(Q(**{'%sto_all_reprints__isnull' % prefix:
                                   False}))
        elif data['story_reprinted'] == 'not':
            q_and_only.append(Q(**{'%sfrom_all_reprints__isnull' % prefix:
                                   True}))
    try:
        if data['pages'] is not None and data['pages'] != '':
            range_match = match(PAGE_RANGE_REGEXP, data['pages'])
            if range_match:
                page_start = Decimal(range_match.group('begin'))
                page_end = Decimal(range_match.group('end'))
                q_and_only.append(Q(**{'%spage_count__range' % prefix:
                                       (page_start, page_end)}))
            else:
                q_and_only.append(Q(**{'%spage_count' % prefix:
                                       Decimal(data['pages'])}))
    except ValueError:
        raise SearchError("Page count must be a decimal number or a pair of "
                          "decimal numbers separated by a hyphen.")

    if data['pages_uncertain'] is not None:
        q_objs.append(Q(**{'%spage_count_uncertain' %
                           prefix: data['pages_uncertain']}))

    if same_story:
        if data['issue_editing']:
            # Issue editing belongs to the parent, not the candidate Story.
            q_objs.append(_issue_preview_credit_q(
                data, data['issue_editing'], 'editing', op, issue_level=True))
        # Correlate all Story criteria to one non-deleted row instead of
        # joining a separate set of Stories for each linked credit.
        matching_stories = Story.objects.filter(
            compute_qobj(data, q_and_only, q_objs), deleted=False)
        if use_story_ids:
            return None, None, None, matching_stories
        story_exists = Exists(matching_stories.filter(issue_id=OuterRef('pk')))
        return Q(story_exists), None, None, None

    if q_and_only or q_objs or text_credits_q_objs or linked_credits_q_objs:
        q_and_only.extend(_not_deleted_terms(target, prefix))

    # since issue_editing is credit use it here to allow correct 'OR' behavior
    if data['issue_editing']:
        creator_q_obj = Q(**{'name__%s' % (op): data['issue_editing']})
        creator_q_obj |= Q(**{'creator__gcd_official_name__%s' % (op):
                              data['issue_editing']})
        creators = list(CreatorNameDetail.objects.filter(creator_q_obj)
                                                 .values_list('id', flat=True))
        issues = list(Issue.objects.filter(
            credits__creator__id__in=creators,
            credits__deleted=False,
            credits__credit_type__id=CREDIT_TYPES['editing'])
            .values_list('id', flat=True))
        # if linked credits only is selected and if there is no issue matching,
        # the search should return no match.
        if not issues and data['credit_is_linked'] is None:
            issues = [-1]  # force no match
        if issues:
            if target == 'sequence':  # no prefix in this case
                linked_credits_q_objs.append((Q(**{'issue__id__in': issues})))
            else:  # cut off 'story__'
                linked_credits_q_objs.append((Q(**{'%sid__in' % (prefix[:-7]):
                                                issues})))

        if target == 'sequence':  # no prefix in this case
            text_credits_q_objs.append(Q(**{'issue__editing__%s' % op:
                                       data['issue_editing']}))
        else:  # cut off 'story__'
            text_credits_q_objs.append(Q(**{'%sediting__%s' % (prefix[:-7],
                                                               op):
                                       data['issue_editing']}))

    text_credits_q_objs.extend(q_objs)
    # None, "linked credits only"
    # True, "both linked and text credits"
    # False, "text credits only"
    if data['logic'] is True:  # OR credits
        if data['credit_is_linked'] is None:
            linked_credits_q_objs.extend(q_objs)
            return compute_qobj(data, q_and_only, linked_credits_q_objs), \
                None, None, None
        elif data['credit_is_linked'] is True:
            text_credits_q_objs.extend(linked_credits_q_objs)
        return (compute_qobj(data, q_and_only, text_credits_q_objs),
                None, None, None)
    else:  # AND credits
        return compute_qobj(data, q_and_only, text_credits_q_objs), \
          linked_credits_q_objs, compute_qobj(data, q_and_only, q_objs), None


def compute_prefix(target, current):
    """
    Advanced search allows searching on any of six tables in a
    hierarchy using fields from any of those tables.  Depending on
    the relative positioning of the table you're searching in to
    the table that has the field you're searching with, you may need
    to follow relationships to reach the table that contains the field.

    This function works out the realtionship-following prefixes, where
    'current' is the table whose fields are being processed, and 'target'
    is the table the search will ultimately run against.
    """
    if current == 'publisher':
        if target == 'series':
            return 'publisher__'
        if target in ('brand_group', 'indicia_publisher'):
            return 'parent__'
        if target in ('brand_emblem'):
            return 'group__parent__'
        if target == 'issue':
            return 'series__publisher__'
        if target in ('sequence', 'feature', 'cover', 'issue_cover'):
            return 'issue__series__publisher__'
    elif current == 'brand_group':
        if target == 'indicia_publisher':
            raise SearchError("Cannot search for Indicia Publishers by "
                              "Publisher's Brand attributes, as they are not "
                              "directly related")
        if target == 'publisher':
            return 'brandgroup__'
        if target == 'issue':
            return 'brand_emblem__group__'
        if target in ('series', 'sequence', 'feature', 'cover', 'issue_cover'):
            return 'issue__brand_emblem__group__'
    elif current == 'brand_emblem':
        if target == 'indicia_publisher':
            raise SearchError("Cannot search for Indicia Publishers by "
                              "Publisher's Brand attributes, as they are not "
                              "directly related")
        if target == 'publisher':
            return 'brandgroup__brand__'
        if target == 'issue':
            return 'brand_emblem__'
        if target in ('series', 'sequence', 'feature', 'cover', 'issue_cover'):
            return 'issue__brand_emblem__'
    elif current == 'indicia_publisher':
        if target in ('brand_group', 'brand_emblem'):
            raise SearchError('Cannot search for Publisher Brands by '
                              'Indicia Publisher attributes, as they are '
                              'not directly related')
        if target == 'publisher':
            return 'indiciapublisher__'
        if target == 'issue':
            return 'indicia_publisher__'
        if target in ('series', 'sequence', 'feature', 'cover', 'issue_cover'):
            return 'issue__indicia_publisher__'
    elif current == 'series':
        if target in ('issue', 'publisher'):
            return 'series__'
        if target in ('sequence', 'feature', 'cover', 'issue_cover',
                      'brand_emblem', 'indicia_publisher'):
            return 'issue__series__'
        if target == 'brand_group':
            return 'brand__issue__series__'
    elif current == 'issue':
        if target in ('sequence', 'feature', 'cover', 'issue_cover', 'series',
                      'brand_emblem', 'indicia_publisher'):
            return 'issue__'
        if target == 'publisher':
            return 'series__issue__'
        if target == 'brand_group':
            return 'brand__issue__'
    elif current == 'sequence':
        if target == 'issue':
            return 'story__'
        if target in ('series', 'cover', 'issue_cover', 'brand_emblem',
                      'indicia_publisher'):
            return 'issue__story__'
        if target == 'publisher':
            return 'series__issue__story__'
        if target == 'brand_group':
            return 'brand__issue__story__'
    return ''


def compute_qobj(data, q_and_only, q_objs):
    """
    Combines the various sorts of query objects in a standard way.
    """
    q_combined = None
    if q_objs:
        # Should be bool, but is string.  TODO: Find out why.
        if data['logic'] is True:
            q_combined = reduce(lambda x, y: x | y, q_objs)
        else:
            q_combined = reduce(lambda x, y: x & y, q_objs)

    if q_combined:
        return reduce(lambda x, y: x & y, q_and_only, q_combined)
    if q_and_only:
        return reduce(lambda x, y: x & y, q_and_only)
    return None


def compute_order(data):
    """
    Figures out how to apply the ordering terms to the table the
    final query will run against.  Unlike the 'compute' methods for
    searching, compute_order will ignore orderings that don't apply
    to the primary search table.  This is arguably a bug, or at least
    unduly confusing.  The computation is also an inelegant application
    of brute force.

    The id comes last for every target, so that the order is unique
    (#873): rows equal on the chosen terms, such as series of the same
    name and year, keep one place on the pages and in the downloads of
    do_advanced_search, also when a query reads them with other joins.
    """

    target = data['target']
    terms = []
    for order in (data['order1'], data['order2'], data['order3']):
        if not order:
            continue

        if order == target:
            if target != 'series':
                terms.append('name')
            else:
                terms.append('sort_name')

        elif target == 'publisher':
            if order == 'date':
                terms.append('year_began')
            elif order == 'country':
                terms.append('country__name')

        elif target == 'brand_group':
            if order == 'date':
                terms.append('year_began')
            elif order == 'publisher':
                terms.append('parent')
            elif order == 'country':
                terms.append('parent__country__name')

        elif target == 'brand_emblem':
            if order == 'date':
                terms.append('year_began')

        elif target == 'indicia_publisher':
            if order == 'date':
                terms.append('year_began')
            elif order == 'publisher':
                terms.append('parent')
            elif order == 'country':
                # TODO: Should we allow indicia publisher country?
                # We do not currently search it, so no ordering either for now.
                terms.append('parent__country__name')

        elif target == 'series':
            if order == 'date':
                terms.append('year_began')
            elif order == 'publisher':
                terms.append('publisher')
            elif order == 'country':
                terms.append('country__name')
            elif order == 'language':
                terms.append('language__name')

        elif target == 'issue':
            if order == 'date':
                if data['use_on_sale_date']:
                    terms.append('on_sale_date')
                else:
                    terms.append('key_date')
            elif order == 'series':
                terms.append('series')
            elif order == 'indicia_publisher':
                terms.append('indicia_publisher')
            elif order == 'brand':
                terms.append('brand_emblem')
            elif order == 'publisher':
                terms.append('series__publisher')
            elif order == 'country':
                terms.append('series__country__name')
            elif order == 'language':
                terms.append('series__language__name')

        elif target in ('sequence', 'feature', 'cover', 'issue_cover'):
            if order == 'publisher':
                terms.append('issue__series__publisher')
            elif order == 'indicia_publisher':
                terms.append('issue__indicia_publisher')
            elif order == 'brand':
                terms.append('issue__brand_emblem')
            elif order == 'series':
                terms.append('issue__series')
            elif order == 'date':
                if data['use_on_sale_date']:
                    terms.append('issue__on_sale_date')
                else:
                    terms.append('issue__key_date')
            elif order == 'country':
                terms.append('issue__series__country__name')
            elif order == 'language':
                terms.append('issue__series__language__name')
            elif target not in ['cover', 'issue_cover']:
                terms.append(order)
        else:
            raise ValueError
        if target == 'issue':
            terms.append('sort_code')

    terms.append('id')
    return terms
