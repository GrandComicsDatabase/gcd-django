# -*- coding: utf-8 -*-

"""View methods for pages displaying entity details."""

import re
from collections import defaultdict
from functools import partial
from math import ceil
from urllib.parse import urlencode, quote
from datetime import date, datetime, time, timedelta
from operator import attrgetter
from random import randint, choice

from django.db.models import F, Q, Min, Count, Sum, Case, When, Value, \
                             Exists, OuterRef, Subquery, Prefetch, \
                             ExpressionWrapper, BooleanField, FloatField, \
                             prefetch_related_objects
from django.db.models.functions import Cast, Coalesce
from django.conf import settings
import django.urls as urlresolvers
from django.shortcuts import get_object_or_404, \
                             render
from django.http import HttpResponseRedirect, Http404, JsonResponse, \
                        HttpResponse
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.template.defaultfilters import pluralize
from django.template.loader import render_to_string
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation.trans_real import parse_accept_lang_header

from django_tables2 import RequestConfig
from django_tables2.paginators import LazyPaginator
from django_tables2.export.export import TableExport
import django_tables2 as tables

from djqscsv import render_to_csv_response
from django_mysql.models import GroupConcat

from taggit.models import Tag, TaggedItem

from apps.indexer.views import ViewTerminationError
from apps.indexer.models import Indexer

from apps.stddata.models import Country, Language
from apps.stats.models import CountStats
from apps.mycomics.models import Collection, CollectionItem

from apps.gcd.models import Publisher, Series, Issue, StoryType, Image, \
                            IndiciaPublisher, Brand, BrandGroup, BrandUse, \
                            Cover, Reprint, \
                            SeriesBond, Award, Creator, CreatorMembership, \
                            ReceivedAward, CreatorDegree, \
                            CreatorArtInfluence, CreatorRelation, \
                            CreatorSchool, CreatorNameDetail, \
                            CreatorNonComicWork, CreatorSignature, \
                            Feature, FeatureNameDetail, FeatureLogo, \
                            FeatureRelation, \
                            Printer, IndiciaPrinter, School, Story, \
                            Character, CharacterNameDetail, Group, \
                            GroupNameDetail, Universe, Multiverse, \
                            IssueCredit, \
                            StoryCharacter, StoryGroup, StoryCredit, \
                            StoryArc, StoryArcRelation, \
                            CharacterRelation, GroupRelation, GroupMembership
from apps.gcd.models.creator import GenericCreatorTable, \
                                    GenericCreatorNameTable, \
                                    CreatorPortraitTable, \
                                    NAME_TYPES
from apps.gcd.models.character import CharacterTable, CreatorCharacterTable, \
                                      UniverseCharacterTable, \
                                      UniverseGroupTable, \
                                      SeriesCharacterTable, \
                                      FeatureCharacterTable, \
                                      StoryArcCharacterTable, \
                                      CharacterCharacterTable, \
                                      CharacterGroupTable, \
                                      GroupCharacterTable, \
                                      DailyChangesCharacterTable
from apps.gcd.models.feature import FeatureTable, CreatorFeatureTable, \
                                    CharacterFeatureTable, \
                                    GroupFeatureTable, FeatureLogoTable, \
                                    DailyChangesFeatureTable
from apps.gcd.models.issue import IssueTable, BrandGroupIssueTable, \
                                  BrandGroupIssueCoverTable, \
                                  BrandEmblemIssueTable, \
                                  BrandEmblemIssueCoverTable, \
                                  IndiciaPublisherIssueTable, \
                                  IndiciaPublisherIssueCoverTable, \
                                  IssuePublisherTable, PublisherIssueTable, \
                                  SeriesDetailsIssueTable, \
                                  SeriesIndexStatusTable, VCS_Codes, \
                                  IssueCoverTable, \
                                  IssueCoverPublisherTable, \
                                  PublisherIssueCoverTable, \
                                  DailyChangesIssueTable, PublisherCodeNumber
from apps.gcd.models.publisher import BrandEmblemPublisherTable, \
                                      BrandGroupPublisherTable, \
                                      IndiciaPublisherPublisherTable, \
                                      BrandEmblemGroupTable, \
                                      BrandGroupEmblemTable, \
                                      DailyChangesPublisherTable
from apps.gcd.models.series import SeriesTable, CreatorSeriesTable, \
                                   CharacterSeriesTable, GroupSeriesTable, \
                                   DailyChangesSeriesTable, \
                                   TypedSeriesPublisherTable
from apps.gcd.models.story import CREDIT_TYPES, CORE_TYPES, AD_TYPES, \
                                  STORY_TYPES, StoryTable
from apps.gcd.views import paginate_response, ORDER_CHRONO, \
                           ResponsePaginator
from apps.gcd.views.covers import get_image_tag, get_generic_image_tag, \
                                  get_image_tags_per_issue
from apps.gcd.models.cover import CoverIssuePublisherTable, \
                                  CoverIssueStoryTable, \
                                  CoverIssueStoryPublisherTable, \
                                  CoverIssuePublisherEditTable, \
                                  OnSaleCoverIssueTable, \
                                  CoverSeriesTable, CoverToReplaceTable, \
                                  ZOOM_SMALL, ZOOM_MEDIUM, ZOOM_LARGE
from apps.gcd.forms import get_generic_select_form
from apps.gcd.templatetags.display import sum_page_counts
from apps.oi import states
from apps.oi.models import IssueRevision, SeriesRevision, PublisherRevision, \
                           BrandGroupRevision, BrandRevision, CoverRevision, \
                           IndiciaPublisherRevision, ImageRevision, \
                           Changeset, SeriesBondRevision, CreatorRevision, \
                           FeatureRevision, CharacterRevision, GroupRevision, \
                           RevisionLock, CTYPES
from apps.select.views import KeywordUsedFilter, filter_series, \
                              filter_issues, filter_covers, filter_sequences, \
                              FilterForLanguage, \
                              process_story_type_filter_from_request, \
                              store_select_data

KEY_DATE_REGEXP = \
  re.compile(r'^(?P<year>\d{4})\-(?P<month>\d{2})\-(?P<day>\d{2})$')

# TODO: Pull this from the DB somehow, but not on every page load.
MIN_GCD_YEAR = 1800

COVERS_PER_GALLERY_PAGE = 50

# the most sequences a publisher can have for the lists of a creator to
# ask the publisher in their query of the sequences; used by
# _stories_for_publisher, which says why
PUBLISHER_SEQUENCES_LIMIT = 10000

IS_EMPTY = '[IS_EMPTY]'
IS_NONE = '[IS_NONE]'

ISSUE_CHECKLIST_DISCLAIMER = 'Results for stories, covers, '\
                             'and cartoons are shown.'
OVERVIEW_DISCLAIMER = 'In the overview only comic stories are shown.'
COVER_CHECKLIST_DISCLAIMER = 'Results for covers are shown.'
MIGRATE_DISCLAIMER = ' Text credits are currently being migrated to '\
                     'links. Therefore not all credits in our '\
                     'database are shown here.'
CHAR_MIGRATE_DISCLAIMER = ' Text character appearances are currently being ' \
                          'migrated to links. Therefore not all appearances ' \
                          ' in our database are shown here.'
FEATURE_MIGRATE_DISCLAIMER = ' Text features are currently being migrated ' \
                             'to links. Therefore not all occurrences ' \
                             ' in our database are shown here.'

WITHOUT_UNIVERSE_NAME = 'without a universe'

SORT_TABLE_TEMPLATE = 'gcd/bits/sortable_table.html'
TW_SORT_TABLE_TEMPLATE = 'gcd/bits/tw_sortable_table.html'
TW_SORT_GRID_TEMPLATE = 'gcd/bits/tw_sortable_grid.html'

# For ad purposes, we need to be able to identify adult cover images,
# right now we do it by publisher.
PUB_WITH_ADULT_IMAGES = [
  3729,  # Amryl Entertainment
  1052,  # Avatar Press
  4810,  # Dolmen Editorial
  4117,  # Ediciones La Cúpula
  1078,  # Edifumetto
  8484,  # Editorial Toukan
  4562,  # Ediperiodici
  445,   # Fantagraphics
  8415,  # Hustler Magazine, Inc.
  351,   # Last Gasp
  3287,  # Penthouse
  4829,  # Weissblech Comics
  3197,  # Zenescope Entertainment
]


# to set flag for choice of ad providers
def _publisher_image_content(publisher_id):
    if publisher_id in PUB_WITH_ADULT_IMAGES:
        return 2

    return 1


def get_gcd_object(model, object_id, model_name=None):
    object = get_object_or_404(model, id=object_id)
    if hasattr(object, 'deleted') and object.deleted:
        if not model_name:
            model_name = model._meta.model_name
        raise ViewTerminationError(
          response=HttpResponseRedirect(
            urlresolvers.reverse('change_history',
                                 kwargs={'model_name': model_name,
                                         'id': object_id})))
    return object


def configure_table(request, table, page):
    """
    Orders the table from the request and shows the rows of the page that
    the paginator of the view chose.

    That paginator moves a page past the end to the last page, while
    RequestConfig would take ?page as is, and the LazyPaginator serves the
    first page for an empty one. A per_page in the address still sets the
    rows of the table, as with RequestConfig; past the last page of the
    table at that size, the table shows its last page. A per_page under 1,
    or one that is not a number, keeps the per_page of the view.
    """
    RequestConfig(request, paginate=False).configure(table)
    try:
        per_page = int(request.GET[table.prefixed_per_page_field])
    except (KeyError, ValueError):
        per_page = 0
    if per_page < 1:
        per_page = page.paginator.per_page
    last_page = max(1, ceil(page.paginator.count / per_page))
    table.paginate(paginator_class=LazyPaginator, per_page=per_page,
                   page=min(page.number, last_page))


def generic_sortable_list(request, items, table, template, context,
                          per_page=100, *, known_count=None):
    paginator = ResponsePaginator(items, per_page=per_page, vars=context,
                                  known_count=known_count)
    page = paginator.paginate(request)
    request_get = request.GET.copy()
    request_get.pop('page', None)
    query_string = request_get.urlencode()
    configure_table(request, table, page)
    export_format = request.GET.get("_export", None)
    if TableExport.is_valid_format(export_format):
        if request.user.is_authenticated:
            exporter = TableExport(export_format, table)
            return exporter.response("table.{}".format(export_format))
        else:
            return HttpResponse(
                "Login required to download the shown data as JSON/YAML file.",
                status=403
            )
    if export_format and export_format in ['db_csv', 'db_json']:
        if not request.user.is_authenticated:
            return HttpResponse(
                "Login required to download the shown data as JSON/YAML file.",
                status=403
            )
        fields = [f.name for f in items.model._meta.get_fields()
                  if f.auto_created is False]
        fields = [f for f in fields if f not in {'created', 'modified',
                                                 'deleted', 'keywords',
                                                 'tagged_items', 'awards',
                                                 'portrait', 'sample_scan'}]
        fields.insert(0, 'id')
        if export_format == 'db_csv':
            return render_to_csv_response(items.values(*fields),
                                          append_datestamp=True)
        if export_format == 'db_json':
            data = list(items.values(*fields))
            return JsonResponse(data, safe=False)

    context['table'] = table
    context['query_string'] = query_string
    return render(request, template, context)


def _handle_date_picker(request, url_reverse,
                        show_date=None, monthly=False, kwargs={}):
    try:
        daily = not monthly
        if 'year' in request.GET:
            year = int(request.GET['year'])
            month = int(request.GET['month'])
            if 'sort' in request.GET:
                sort = '?sort=' + request.GET['sort']
            else:
                sort = ''
            if daily:
                day = int(request.GET['day'])
                # Do a redirect, otherwise pagination links point to today
                requested_date = date(year, month, day)
                show_date = requested_date.strftime('%Y-%m-%d')
                return HttpResponseRedirect(
                  urlresolvers.reverse(
                    url_reverse,
                    kwargs={'show_date': show_date})), False
            elif monthly:
                kwargs['year'] = int(year)
                kwargs['month'] = int(month)
                return HttpResponseRedirect(
                  urlresolvers.reverse(
                    url_reverse,
                    kwargs=kwargs) + sort), False
        elif show_date:
            year = int(show_date[0:4])
            month = int(show_date[5:7])
            day = int(show_date[8:10])
            requested_date = date(year, month, day)
        else:
            # Don't redirect, as this is a proper default.
            if daily:
                requested_date = date.today()
                show_date = requested_date.strftime('%Y-%m-%d')
            elif monthly:
                year = date.today().year
                month = date.today().month
    except (TypeError, ValueError):
        if monthly:
            kwargs = {}
            kwargs['year'] = date.today().year
            kwargs['month'] = date.today().month
            return HttpResponseRedirect(
              urlresolvers.reverse(
                url_reverse,
                kwargs=kwargs)), False
        else:
            # Redirect so the user sees the date in the URL that matches
            # the output, instead of seeing the erroneous date.
            return HttpResponseRedirect(
              urlresolvers.reverse(
                url_reverse,
                kwargs={'show_date': date.today().strftime('%Y-%m-%d')})), \
              False

    if daily:
        return requested_date, show_date
    elif monthly:
        return (year, month), True


def _get_random_cover_image(request, object, object_filter, object_name):
    """
    Retrieve a random cover image for a given object.

    This function selects a random cover image associated with the specified
    object (such as a series or publisher) and generates an image tag for
    display. The random selection only occurs on the first page of results.

    Args:
        request: The HTTP request object containing GET parameters.
        object: The database object (e.g., Series, Publisher) to filter
                covers by.
        object_filter: String specifying the filter field name to use when
                       querying covers (e.g., 'series', 'publisher').
        object_name: Human-readable name of the object type for use in alt
                     text.

    Returns:
        tuple: A tuple containing:
            - image_tag (str): HTML image tag for the selected cover, or
                               empty string if no cover is found or not on
                               first page.
            - selected_issue (Issue or None): The Issue object associated
                                              with the selected cover, or
                                              None if no cover was selected.

    Note:
        - Random cover selection occurs when page parameter is None or '1'
        - Uses ZOOM_MEDIUM zoom level for the generated image tag
    """
    page = request.GET.get('page', None)
    image_tag = ''
    selected_issue = None
    if not page or page == '1':
        pks = Cover.objects.filter(
          **{'issue__%s' % object_filter: object},
          deleted=False).values_list('pk', flat=True)
        if pks:
            random_pk = choice(pks)
            selected_cover = Cover.objects.get(pk=random_pk)
            selected_issue = selected_cover.issue
            image_tag = get_image_tag(cover=selected_cover,
                                      zoom_level=ZOOM_MEDIUM,
                                      alt_text='Random Cover from %s'
                                               % object_name)
    return image_tag, selected_issue


def creator(request, creator_id):
    creator = get_gcd_object(Creator, creator_id)
    return show_creator(request, creator)


def show_creator(request, creator, preview=False):
    gcd_name = creator.active_names().get(is_official_name=True)
    # the page shows the type of each other name
    other_names = creator.active_names().filter(is_official_name=False)\
                         .select_related('type')
    vars = {'creator': creator,
            'gcd_name': gcd_name,
            'other_names': other_names,
            'error_subject': creator,
            'preview': preview,
            'studio_types': [2, 3]}
    return render(request, 'gcd/details/tw_creator.html', vars)


def creator_sequences(request, creator_id, series_id=None,
                      country=None, language=None,
                      creator_name=False, signature=False):
    if creator_name:
        creator = get_gcd_object(CreatorNameDetail, creator_id)
        creator_names = CreatorNameDetail.objects.filter(id=creator_id)
    elif signature:
        signature = get_gcd_object(CreatorSignature, creator_id)
        creator = signature.creator
        creator_names = creator.creator_names.filter(deleted=False)
    else:
        creator = get_gcd_object(Creator, creator_id)
        creator_names = _get_creator_names_for_checklist(creator)

    stories = Story.objects.filter(credits__creator__in=creator_names,
                                   credits__deleted=False).distinct()\
                           .select_related('issue__series__publisher')
    if country:
        country = get_object_or_404(Country, code=country)
        stories = stories.filter(issue__series__country=country)
    if language:
        language = get_object_or_404(Language, code=language)
        stories = stories.filter(issue__series__language=language)
    if series_id:
        series = get_gcd_object(Series, series_id)
        stories = stories.filter(issue__series__id=series_id)
        heading = 'for creator %s in series %s' % (creator,
                                                   series)
    elif creator_name:
        heading = 'for Name %s of creator %s' % (creator,
                                                 creator.creator)
    elif signature:
        stories = stories.filter(credits__signature=signature,
                                 credits__deleted=False)
        heading = 'for signature %s of creator %s' % (signature,
                                                      creator)
    else:
        heading = 'for creator %s' % (creator)

    if not series_id:
        filter, stories = filter_sequences(request, stories)
    else:
        filter = None

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'sequence',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form if filter else None
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = StoryTable(stories, attrs={'class': 'sortable_listing'},
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('issue'))
    return generic_sortable_list(request, stories, table, template, context)


def creator_characters(request, creator_id, country=None):
    """
    The Character List of a creator: the characters in sequences with a
    credit of the creator, with the number of their issues.

    Used by the Character List button of the creator page. Each number
    opens the list of the creator with the character (checklist_by_id),
    so both ask an active credit of a type under 6, not an editing
    credit, and an active appearance, in the same sequence.
    """
    creator = get_gcd_object(Creator, creator_id)
    names = _get_creator_names_for_checklist(creator)

    credit = 'character_names__storycharacter__story__credits__'
    characters = Character.objects.filter(**{
      credit + 'creator__in': names,
      credit + 'deleted': False,
      credit + 'credit_type__id__lt': 6,
      'character_names__storycharacter__deleted': False,
      'character_names__storycharacter__story__type__id__in': CORE_TYPES})\
        .distinct()

    characters = characters.annotate(issue_count=Count(
      'character_names__storycharacter__story__issue', distinct=True))
    characters = characters.annotate(first_credit=Min(
      Case(When(character_names__storycharacter__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('character_names__storycharacter__story__issue__key_date')
           )))
    target = 'character_names__storycharacter__story__credits__credit_type__id'
    script = Count('character_names__storycharacter__story__issue',
                   filter=Q(**{target: 1}),
                   distinct=True)
    pencils = Count('character_names__storycharacter__story__issue',
                    filter=Q(**{target: 2}),
                    distinct=True)
    inks = Count('character_names__storycharacter__story__issue',
                 filter=Q(**{target: 3}),
                 distinct=True)
    colors = Count('character_names__storycharacter__story__issue',
                   filter=Q(**{target: 4}),
                   distinct=True)
    letters = Count('character_names__storycharacter__story__issue',
                    filter=Q(**{target: 5}),
                    distinct=True)

    characters = characters.annotate(
      script=script,
      pencils=pencils,
      inks=inks,
      colors=colors,
      letters=letters)

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER + CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'character',
        'plural_suffix': 's',
        'heading': 'for creator %s' % (creator)
    }
    template = 'gcd/search/tw_list_sortable.html'
    filter = FilterForLanguage(request.GET, characters,
                               language='language')
    characters = filter.qs
    context['filter_form'] = filter.form
    table = CreatorCharacterTable(characters,
                                  attrs={'class': 'sortable_listing'},
                                  creator=creator,
                                  template_name=TW_SORT_TABLE_TEMPLATE,
                                  order_by=('name'))
    return generic_sortable_list(request, characters, table, template, context)


def creator_creators(request, creator_id):
    # list of creators the creator creator_id worked with
    creator = get_gcd_object(Creator, creator_id)
    names = _get_creator_names_for_checklist(creator)

    story_types = process_story_type_filter_from_request(request)

    stories = Story.objects.filter(credits__creator__in=names,
                                   type__id__in=story_types,
                                   credits__credit_type__id__lt=6,
                                   credits__deleted=False).distinct()
    filter, stories = filter_sequences(request, stories)
    stories_ids = stories.values_list('id', flat=True)

    creators = Creator.objects.filter(
      creator_names__storycredit__story__id__in=stories_ids,
      creator_names__storycredit__deleted=False,
      creator_names__storycredit__credit_type__id__lt=6).exclude(id=creator.id)
    creators = creators.annotate(
      issue_count=Count("creator_names__storycredit__story__issue",
                        distinct=True))
    creators = creators.annotate(first_credit=Min(
      Case(When(creator_names__storycredit__story__issue__key_date="",
                then=Value("9999-99-99"),
                ),
           default=F("creator_names__storycredit__story__issue__key_date"),
           )))

    target = 'creator_names__storycredit__credit_type__id'
    script = Count('creator_names__storycredit__story__issue',
                   filter=Q(**{target: 1}),
                   distinct=True)
    pencils = Count('creator_names__storycredit__story__issue',
                    filter=Q(**{target: 2}),
                    distinct=True)
    inks = Count('creator_names__storycredit__story__issue',
                 filter=Q(**{target: 3}),
                 distinct=True)
    colors = Count('creator_names__storycredit__story__issue',
                   filter=Q(**{target: 4}),
                   distinct=True)
    letters = Count('creator_names__storycredit__story__issue',
                    filter=Q(**{target: 5}),
                    distinct=True)

    creators = creators.annotate(
      script=script,
      pencils=pencils,
      inks=inks,
      colors=colors,
      letters=letters)

    context = {
        'result_disclaimer': ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER,
        'item_name': 'creator',
        'plural_suffix': 's',
        'heading': 'that worked with creator %s' % (creator),
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_creators_list_or_grid(request, creators, context,
                                         resolve_name='co_creator',
                                         object=creator)
    return generic_sortable_list(request, creators, table, template, context)


def creator_features(request, creator_id, country=None, language=None):
    # list of features the creator creator_id worked on
    creator = get_gcd_object(Creator, creator_id)
    names = _get_creator_names_for_checklist(creator)

    features = Feature.objects.filter(story__credits__creator__in=names,
                                      story__credits__deleted=False).distinct()
    if language:
        language = get_object_or_404(Language, code=language)
        features = features.filter(language=language)

    features = features.annotate(issue_count=Count('story__issue',
                                                   distinct=True))
    features = features.annotate(first_credit=Min(
                                 Case(When(story__issue__key_date='',
                                           then=Value('9999-99-99'),
                                           ),
                                      default=F('story__issue__key_date'))))
    script = Count('story__issue',
                   filter=Q(story__credits__credit_type__id=1),
                   distinct=True)
    pencils = Count('story__issue',
                    filter=Q(story__credits__credit_type__id=2),
                    distinct=True)
    inks = Count('story__issue',
                 filter=Q(story__credits__credit_type__id=3),
                 distinct=True)
    colors = Count('story__issue',
                   filter=Q(story__credits__credit_type__id=4),
                   distinct=True)
    letters = Count('story__issue',
                    filter=Q(story__credits__credit_type__id=5),
                    distinct=True)

    features = features.annotate(
      script=script,
      pencils=pencils,
      inks=inks,
      colors=colors,
      letters=letters)

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'feature',
        'plural_suffix': 's',
        'heading': 'for creator %s' % (creator),
    }
    template = 'gcd/search/tw_list_sortable.html'
    filter = FilterForLanguage(request.GET, features,
                               language='language')
    features = filter.qs
    context['filter_form'] = filter.form
    table = CreatorFeatureTable(features, attrs={'class': 'sortable_listing'},
                                creator=creator,
                                template_name=TW_SORT_TABLE_TEMPLATE,
                                order_by=('name'))
    return generic_sortable_list(request, features, table, template, context)


def creator_overview(request, creator_id):
    creator = get_gcd_object(Creator, creator_id)
    creator_names = _get_creator_names_for_checklist(creator)
    filter = None

    issues = Issue.objects.filter(story__credits__creator__in=creator_names,
                                  story__type__id=19,
                                  story__credits__deleted=False,
                                  story__credits__credit_type__id__lt=6)\
                  .distinct().select_related('series__publisher')
    issues = issues.annotate(
      longest_story_id=Subquery(Story.objects.filter(
                                credits__creator__in=creator_names,
                                issue_id=OuterRef('pk'),
                                type_id=19, deleted=False)
                                .values('pk')
                                .order_by('-page_count')[:1]))
    filter, issues = filter_issues(request, issues)

    context = {
        'item_name': 'issue',
        'plural_suffix': 's',
        'publisher': True,
        'filter_form': filter.form,
        'heading': 'overview for creator %s' % (creator)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CoverIssueStoryTable(issues, attrs={'class': 'sortable_listing'},
                                 template_name=TW_SORT_TABLE_TEMPLATE,
                                 order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context, 50)


def creator_issues(request, creator_id, series_id=None, feature_id=None,
                   character_id=None, group_id=None, publisher_id=None,
                   country=None, language=None, universe_id=None,
                   story_arc_id=None):
    """
    The issue list that a publisher, a series, a story arc, a feature, a
    character or a group opens for one of its creators.

    The Creator List of these pages counts the issues under the names of
    the creator itself, so the list keeps to these names too; the lists
    the page of the creator opens use checklist_by_id, with the names of
    the members of a house name, a joint name or a studio.
    """
    return checklist_by_id(request, creator_id, series_id=series_id,
                           feature_id=feature_id, character_id=character_id,
                           group_id=group_id, publisher_id=publisher_id,
                           country=country, language=language,
                           universe_id=universe_id, story_arc_id=story_arc_id,
                           own_names=True)


def creator_edited_issues(request, creator_id, series_id=None,
                          country=None, language=None):
    return checklist_by_id(request, creator_id, series_id=series_id,
                           country=country, language=language, edits=True)


def _get_creator_names_for_checklist(creator):
    """
    Return the ids of the names whose credits the pages of a creator
    count: its own names; for a house or a joint name also the names that
    used it; for a studio also those of its employees.

    Used by the character, creator, feature and series lists of a creator
    and by checklist_by_id. The names that used the name are read in a
    query of their own: joined to the names of the creator by an OR,
    MySQL reads all the names of the database.
    """
    creator_names = list(creator.creator_names.filter(deleted=False)
                                .values_list('id', flat=True))
    if creator.official_creator_detail.type_id in [NAME_TYPES['house'],
                                                   NAME_TYPES['joint']]:
        creator_names.extend(creator.from_related_creator.filter(
          relation_type_id=4, creator_name__isnull=False)
          .values_list('creator_name', flat=True))
    if creator.official_creator_detail.type_id == NAME_TYPES['studio']:
        employees = []
        for rel in creator.active_relations()\
                          .filter(relation_type_id__in=[2, 3]):
            if rel.creator_name.all():
                for name in rel.creator_name.all():
                    employees.append(name.id)
        creator_names.extend(employees)
    return creator_names


def creator_series(request, creator_id, country=None, language=None):
    if '_export' in request.GET:
        if request.GET['_export'] in ['db_csv', 'db_json']:
            return render(request, 'indexer/error.html',
                          {'error_text':
                           'There is no raw export for these objects.'})
    creator = get_gcd_object(Creator, creator_id)
    names = _get_creator_names_for_checklist(creator)

    series = Series.objects.filter(
      issue__story__credits__creator__in=names,
      issue__story__type__id__in=CORE_TYPES,
      issue__story__credits__deleted=False,
      issue__story__credits__credit_type__id__lt=6).distinct()
    if country:
        country = get_object_or_404(Country, code=country)
        series = series.filter(country=country)
    if language:
        language = get_object_or_404(Language, code=language)
        series = series.filter(language=language)

    series = series.annotate(issue_credits_count=Count('issue', distinct=True))
    series = series.annotate(first_credit=Min('issue__key_date'))
    script = Count('issue',
                   filter=Q(issue__story__credits__credit_type__id=1),
                   distinct=True)
    pencils = Count('issue',
                    filter=Q(issue__story__credits__credit_type__id=2),
                    distinct=True)
    inks = Count('issue',
                 filter=Q(issue__story__credits__credit_type__id=3),
                 distinct=True)
    colors = Count('issue',
                   filter=Q(issue__story__credits__credit_type__id=4),
                   distinct=True)
    letters = Count('issue',
                    filter=Q(issue__story__credits__credit_type__id=5),
                    distinct=True)
    filter = filter_series(request, series)
    series = filter.qs
    series = series.annotate(
      script=script,
      pencils=pencils,
      inks=inks,
      colors=colors,
      letters=letters)

    context = {
        'result_disclaimer': ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER,
        'item_name': 'series',
        'plural_suffix': '',
        'heading': 'for creator %s' % (creator),
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CreatorSeriesTable(series,
                               creator=creator,
                               template_name=TW_SORT_TABLE_TEMPLATE,
                               order_by=('name'))
    return generic_sortable_list(request, series, table, template, context)


def checklist_by_id(request, creator_id, series_id=None, character_id=None,
                    feature_id=None, co_creator_id=None, group_id=None,
                    publisher_id=None, edits=False, country=None,
                    language=None, universe_id=None, story_arc_id=None,
                    own_names=False):
    """
    Provides checklists for a Creator. These include results for all
    CreatorNames and for the overall House Name all uses of that House Name.

    Each number of issues opens a list with this number of issues, so
    the list uses the names its number counts: those of
    _get_creator_names_for_checklist for the lists the page of the
    creator opens and, with own_names, only the names of the creator
    itself for those another page opens (creator_issues). With a
    co-creator, whose page has the number, the co-creator has the names
    of its page and the creator only its own.

    With a character, a group, a feature or a story arc, the list holds
    the issues where a sequence of it has an active credit of the creator
    of a type under 6. With a character, a group, a story arc or a
    feature of type 1 (a story) that sequence is of the chosen story
    types, by default the core types. The other types of a feature
    (letter column, ad, in-house column) are only on letters pages, ads
    and in-house columns, never of a core type: so by default no story
    type is asked, and the list holds the issues that the Creator List of
    the feature counts. Chosen story types are asked of any sequence of
    the issue, as in feature_issues.
    """
    creator = get_gcd_object(Creator, creator_id)
    if own_names or co_creator_id:
        creator_names = list(creator.creator_names.filter(deleted=False)
                                    .values_list('id', flat=True))
    else:
        creator_names = _get_creator_names_for_checklist(creator)
    feature = get_gcd_object(Feature, feature_id) if feature_id else None
    filter = None

    if edits:
        issues = Issue.objects.filter(credits__creator__in=creator_names,
                                      credits__deleted=False)\
                              .distinct().select_related('series__publisher')
    else:
        story_types = process_story_type_filter_from_request(
          request, [] if feature and feature.feature_type_id != 1
          else CORE_TYPES)
        stories = _stories_credited_to(creator_names)
        if not feature or feature.feature_type_id == 1:
            stories = stories.filter(type__id__in=story_types)
    if series_id:
        series = get_gcd_object(Series, series_id)
        if edits:
            issues = issues.filter(series__id=series_id)
        else:
            stories = stories.filter(issue__series=series)
        heading = 'for creator %s in series %s' % (creator,
                                                   series)
    elif publisher_id:
        publisher = get_gcd_object(Publisher, publisher_id)
        if not edits:
            stories = _stories_for_publisher(stories, publisher)
        heading = 'for creator %s for publisher %s' % (creator,
                                                       publisher)
    elif character_id or group_id or feature_id or story_arc_id:
        # the credit is of the same sequence as the character, the
        # group, the feature or the story arc
        if character_id:
            character = get_gcd_object(Character, character_id)
            filter_character, universe_id, link_universe_id = \
                _resolve_character_universe(character, universe_id)

            query = {
                'appearing_characters__character__in': _name_ids(
                  filter_character.character_names),
                'appearing_characters__deleted': False
            }

            heading = _build_universe_filter_and_heading(
              universe_id, link_universe_id, query,
              'appearing_characters__',
              'for creator %s for character %s with origin %s',
              'for creator %s for character %s',
              (creator, character))
            stories = stories.filter(**query)
        elif group_id:
            group = get_gcd_object(Group, group_id)
            filter_group, universe_id, link_universe_id = \
                _resolve_group_universe(group, universe_id)

            query = {
                'appearing_groups__group_name__in': _name_ids(
                  filter_group.group_names),
                'appearing_groups__deleted': False
            }

            heading = _build_universe_filter_and_heading(
              universe_id, link_universe_id, query,
              'appearing_groups__',
              'for creator %s for group %s with origin %s',
              'for creator %s for group %s',
              (creator, group))
            stories = stories.filter(**query)
        elif feature_id:
            stories = stories.filter(
              feature_name__in=_name_ids(feature.feature_names))
            if feature.feature_type_id != 1 and story_types:
                # as feature_issues: the story types on any sequence of
                # the issue, which needs no credit of the creator
                stories = stories.filter(
                  issue__story__type__id__in=story_types)
            heading = 'for creator %s on feature %s' % (creator, feature)
        else:
            story_arc = get_gcd_object(StoryArc, story_arc_id)
            stories = stories.filter(story_arc=story_arc)
            heading = 'for creator %s on story arc %s' % (creator,
                                                          story_arc)
    elif edits:
        heading = 'edited by creator %s' % (creator)
    elif co_creator_id:
        co_creator = get_gcd_object(Creator, co_creator_id)
        # the page of the co-creator (creator_creators) has the number:
        # it counts with the names of _get_creator_names_for_checklist
        co_names = _get_creator_names_for_checklist(co_creator)
        stories = _stories_credited_to(co_names, stories)
        heading = 'for creator %s with creator %s' % (creator,
                                                      co_creator)
    else:
        heading = 'for creator %s' % (creator)
    if not edits:
        issues = _issues_of_stories(stories)
    if publisher_id:
        issues = issues.filter(series__publisher__id=publisher_id)
    if country:
        country = get_object_or_404(Country, code=country)
        issues = issues.filter(series__country=country)
    if language:
        language = get_object_or_404(Language, code=language)
        issues = issues.filter(series__language=language)
    if edits:
        filter, issues = filter_issues(request, issues)
    else:
        filter, issues = filter_issues(request, issues, story_type_filter=True)
    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form if filter else None
    }
    if edits:
        context['result_disclaimer'] = MIGRATE_DISCLAIMER
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def _prefetch_issue_rows(issues, covers=False, relations=()):
    """
    Return the issues with what the rows of an issue list show, read
    after the page in a few queries for all its rows, not per row;
    relations names what the columns of a table read beyond these, as
    the emblems of the Publisher's Brand Emblem column.

    The Publisher column shows the country of the publisher; the issue
    name shows the base issue of an unnamed variant and the publisher
    code number when exactly one active type-1 code number exists; with
    covers, the cover column of the grid shows the active covers of the
    issue, or of its base issue for a variant without an image of its
    own, and the series of the base issue says if it can have a cover.
    Used by _table_issues_list_or_grid for the issue lists of creators,
    characters, groups, features and series, by the issue page of a
    keyword, by the issue list of a feature name (feature_name_issues),
    and by the issue lists of the pages of an indicia
    publisher, a brand group, a brand emblem and a brand use. Read after
    the page, not joined to its query: joined, the columns make its
    sorting of all the rows slower.
    """
    publisher_codes = PublisherCodeNumber.objects.filter(
      number_type_id=1, deleted=False).only('issue_id', 'number')
    lookups = ['series__publisher__country', 'variant_of',
               Prefetch('code_number', queryset=publisher_codes,
                        to_attr='_story_search_publisher_codes')]
    lookups += relations
    if covers:
        active_covers = Cover.objects.filter(deleted=False)\
                                     .order_by('position', 'id')
        lookups += ['variant_of__series',
                    Prefetch('cover_set', queryset=active_covers,
                             to_attr='active_covers_list'),
                    Prefetch('variant_of__cover_set',
                             queryset=active_covers,
                             to_attr='active_covers_list')]
    return issues.prefetch_related(*lookups)


def _read_issue_rows(ids, covers=False, relations=()):
    """
    Return the issues with these ids and what their rows show, with the
    covers for the grid and the relations that the columns of the table
    read (_prefetch_issue_rows).

    Used by the tables of _table_issues_list_or_grid, of the issue list
    of a feature name (feature_name_issues) and of the pages of
    an indicia publisher, a brand group, a brand emblem and a brand use
    as read_page_rows, for the issues of one page only. A plain query by
    primary key and without a sort: the query of the list, with its
    joins, already chose and sorted these ids, and the table puts the
    rows in their order.
    """
    return _prefetch_issue_rows(
      Issue.objects.filter(pk__in=ids).select_related('series__publisher')
                   .order_by(),
      covers=covers, relations=relations)


def _stories_credited_to(creator_names, stories=None):
    """
    Return the sequences with an active credit of one of these names of a
    type under 6 (not editing), of all the sequences or of these stories.

    Used by checklist_by_id and creator_name_checklist for the sequences
    they give to _issues_of_stories.
    The deleted credits are excluded rather than asked as deleted=False:
    for one name MySQL would else read its index of all the credits that
    are not deleted, nearly the whole table.
    """
    credits = StoryCredit.objects.filter(creator__in=creator_names,
                                         credit_type__id__lt=6)\
                                 .exclude(deleted=True)
    if stories is None:
        stories = Story.objects.filter(deleted=False)
    return stories.filter(id__in=credits.values('story_id'))


def _stories_for_publisher(stories, publisher):
    """
    Return these sequences of a creator or of a creator name, narrowed to
    the series of the publisher when the publisher has at most
    PUBLISHER_SEQUENCES_LIMIT sequences, else as they are.

    Used by checklist_by_id and creator_name_checklist before
    _issues_of_stories for the lists for a publisher. Both views then
    ask the publisher of the issues, so the choice changes the time of
    the list and never its rows.
    With few sequences of the publisher MySQL starts the query from the
    series of the publisher, which is fast also for a creator with many
    credits (creator 12304: 46048 credits). With many sequences that way
    reads every sequence of the publisher (publisher 71: 199989
    sequences), so the query of the creator alone is used. The catalog
    stores no number of sequences of a publisher, and its issue_count
    does not give it, so one query counts them and stops after the
    limit. The count has no order: with the default order of Story it
    sorts all the sequences of the publisher before it stops.
    """
    of_publisher = Story.objects.filter(issue__series__publisher=publisher)
    counted = of_publisher.order_by()[:PUBLISHER_SEQUENCES_LIMIT + 1].count()
    if counted <= PUBLISHER_SEQUENCES_LIMIT:
        return stories.filter(issue__series__publisher=publisher)
    return stories


def _name_ids(names):
    """
    Return the ids of the names of a character, a group or a feature.

    Used by checklist_by_id and creator_name_checklist: with the ids in
    the query MySQL knows how many sequences the names have, and starts
    from the names of the creator when these have fewer.
    """
    return list(names.values_list('id', flat=True))


def _issues_of_stories(stories):
    """
    Return the issues of these sequences, each once, with their series
    and publishers.

    Used by character_issues, character_issues_story_arc,
    feature_issues, feature_name_issues, checklist_by_id (the list of
    a creator, also in a country, a language or a series, for a
    publisher, with another creator, a character, a group, a feature or
    a story arc) and
    creator_name_checklist (the list of a name of a creator) for the
    issues they give to filter_issues and _table_issues_list_or_grid
    (feature_name_issues to its own table, creator_name_checklist without
    filter_issues).
    The ids of the issues are read once, in one query of the sequences
    and their appearances, feature names or credits; the issues are then
    read by these ids. So no
    query of the list joins the sequences or de-duplicates all the
    columns of the issues: the filter, the count and the sort of the list
    read the issues by their primary key.
    For a publisher, the list of a creator or of one of its names
    narrows the sequences with _stories_for_publisher and then asks the
    publisher of the issues.
    """
    issue_ids = list(stories.order_by()
                            .values_list('issue_id', flat=True)
                            .distinct())
    return Issue.objects.filter(id__in=issue_ids)\
                        .select_related('series__publisher')


def _table_issues_list_or_grid(request, issues, context, publisher=True):
    """
    Return the table of an issue list, as a list or, with display=grid
    in the address, as a grid of covers; with publisher, the table has
    the Publisher column. The table sorts the ids of the issues and
    reads the rows of its page by these ids (read_page_rows), with what
    the rows show (_prefetch_issue_rows), so a page runs the same
    queries for any number of rows; the callers keep the plain issues
    for the downloads of generic_sortable_list, and for its count when
    they do not pass the issue_count of filter_issues as known_count.
    """
    context['list_grid'] = True

    if 'display' not in request.GET or request.GET['display'] == 'list':
        issues = _prefetch_issue_rows(issues)
        read_page_rows = partial(_read_issue_rows, covers=False)
        if publisher:
            table = IssuePublisherTable(issues,
                                        read_page_rows=read_page_rows,
                                        template_name=TW_SORT_TABLE_TEMPLATE,
                                        order_by=('publication_date'))
        else:
            table = IssueTable(issues,
                               read_page_rows=read_page_rows,
                               template_name=TW_SORT_TABLE_TEMPLATE,
                               order_by=('publication_date'))
    else:
        issues = _prefetch_issue_rows(issues, covers=True)
        read_page_rows = partial(_read_issue_rows, covers=True)
        if publisher:
            table = IssueCoverPublisherTable(
              issues,
              read_page_rows=read_page_rows,
              template_name=TW_SORT_GRID_TEMPLATE,
              order_by=('publication_date'))
        else:
            table = IssueCoverTable(
              issues,
              read_page_rows=read_page_rows,
              template_name=TW_SORT_GRID_TEMPLATE,
              order_by=('publication_date'))

    return table


def _table_creators_list_or_grid(request, creators, context, resolve_name,
                                 object, universe_id=None):
    context['list_grid'] = True
    if 'display' not in request.GET or request.GET['display'] == 'list':
        table = GenericCreatorTable(
          creators,
          resolve_name=resolve_name,
          object=object,
          template_name=TW_SORT_TABLE_TEMPLATE,
          order_by=('creator'),
          universe_id=universe_id)
    else:
        table = CreatorPortraitTable(
          creators,
          resolve_name=resolve_name,
          object=object,
          template_name=TW_SORT_GRID_TEMPLATE,
          order_by=('creator'),
          universe_id=universe_id)
    return table


def _resolve_character_universe(character, universe_id):
    """
    Helper to resolve filter_character and universe_id with character
    generalisations.

    Returns tuple: (filter_character, universe_id, link_universe_id)
    where link_universe_id is the original universe_id passed in.
    """
    filter_character = character
    link_universe_id = universe_id

    if universe_id is None and character.universe and \
            character.active_generalisations():
        universe_id = character.universe.id
        filter_character = character.active_generalisations().get()\
                                    .from_character

    return filter_character, universe_id, link_universe_id


def _resolve_group_universe(group, universe_id):
    """
    Helper to resolve filter_group and universe_id with group
    generalisations.

    Returns tuple: (filter_group, universe_id, link_universe_id)
    where link_universe_id is the original universe_id passed in.
    """
    filter_group = group
    link_universe_id = universe_id

    if universe_id is None and group.universe and \
            group.active_generalisations():
        universe_id = group.universe.id
        filter_group = group.active_generalisations().get()\
                            .from_group

    return filter_group, universe_id, link_universe_id


def _build_universe_filter_and_heading(universe_id, link_universe_id, query,
                                       universe_key_prefix,
                                       heading_with_fmt, heading_without_fmt,
                                       fmt_args):
    """
    Helper to add universe filtering to query dict and build heading string.

    Args:
        universe_id: The resolved universe ID (may be '-1' for without)
        link_universe_id: The original universe ID from URL
        query: Dict to mutate in-place with universe filter
        universe_key_prefix: Query prefix (e.g., 'story__app_characters__')
        heading_with_fmt: Format string for heading when universe is specified
        heading_without_fmt: Format string for heading when no origin universe
        fmt_args: Tuple of arguments for format string (character, etc.)

    Returns:
        heading: The formatted heading string
    """
    universe_name = None

    if universe_id:
        if universe_id == '-1':
            universe_name = WITHOUT_UNIVERSE_NAME
            query[universe_key_prefix + 'universe_id__isnull'] = True
        else:
            universe_obj = get_gcd_object(Universe, universe_id)
            universe_name = universe_obj.universe_name()
            query[universe_key_prefix + 'universe_id'] = universe_id

    if link_universe_id:
        # Add universe_name to the format args tuple
        heading = heading_with_fmt % (fmt_args + (universe_name,))
    else:
        heading = heading_without_fmt % fmt_args

    return heading


def cover_checklist_by_id(request, creator_id, series_id=None,
                          country=None, language=None):
    creator = get_gcd_object(Creator, creator_id)
    creator_names = _get_creator_names_for_checklist(creator)
    issues = Issue.objects.filter(story__credits__creator__in=creator_names,
                                  story__type__id=6,
                                  story__credits__deleted=False,
                                  story__credits__credit_type__id__lt=6)\
                          .distinct().select_related('series__publisher')
    if country:
        country = get_object_or_404(Country, code=country)
        issues = issues.filter(series__country=country)
    if language:
        language = get_object_or_404(Language, code=language)
        issues = issues.filter(series__language=language)
    if series_id:
        series = get_gcd_object(Series, series_id)
        issues = issues.filter(series__id=series_id)
        heading = 'from creator %s in series %s' % (creator,
                                                    series)
    else:
        heading = 'for creator %s' % (creator)
        filter, issues = filter_issues(request, issues)

    context = {
        'result_disclaimer': COVER_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER,
        'item_name': 'cover',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form,
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CoverIssuePublisherTable(issues,
                                     attrs={'class': 'sortable_listing'},
                                     template_name=TW_SORT_TABLE_TEMPLATE,
                                     order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


@login_required
def checklist_by_name(request, creator, country=None, language=None,
                      to_be_migrated=False):
    """
    Lists the issues with `creator` in the text of their story credits.

    The checklist also adds the linked credits of a creator of that name.
    The text search runs over the credits of all sequences, so only
    signed-in users get it.

    The text credits are read in one query of the sequences whose
    condition holds only the text of the six credits. A condition on the
    deleted flag or on the type lets MySQL read the sequences one by one
    through the index of that column, millions of rows on the catalog;
    without it the table is read in sequence. So the deleted flag and,
    except on the route of the sequences to be migrated, the core type
    are checked here on the few sequences found.
    """
    creator = creator.replace('+', ' ').title()
    context = {
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': 'for creator ' + creator,
    }
    prefix = 'story__'

    q_objs_text = Q()
    for field in ('script', 'pencils', 'inks', 'colors', 'letters', 'editing'):
        q_objs_text |= Q(**{'%s__icontains' % field: creator})
    text_stories = Story.objects.filter(q_objs_text).order_by() \
                                .values_list('issue_id', 'type_id', 'deleted')
    text_issue_ids = set()
    for issue_id, type_id, deleted in text_stories:
        if not deleted and (to_be_migrated or type_id in CORE_TYPES):
            text_issue_ids.add(issue_id)
    issues = Issue.objects.filter(id__in=text_issue_ids)
    creator = Creator.objects.filter(gcd_official_name__iexact=creator)
    if creator and not to_be_migrated:
        q_objs_credits = Q(**{
          '%scredits__creator__creator__in' % (prefix): creator,
          '%stype__id__in' % (prefix): CORE_TYPES,
          '%scredits__credit_type__id__lt' % (prefix): 6,
          '%scredits__deleted' % (prefix): False})
        items2 = Issue.objects.filter(q_objs_credits).distinct()
    if country:
        country = get_object_or_404(Country, code=country)
        issues = issues.filter(series__country=country)
        if creator and not to_be_migrated:
            items2 = items2.filter(series__country=country)
    if language:
        language = get_object_or_404(Language, code=language)
        issues = issues.filter(series__language=language)
        if creator and not to_be_migrated:
            items2 = items2.filter(series__language=language)
    if creator and not to_be_migrated:
        # an OR query is very expensive, so use IDs and make
        # a separate query after merging both ID-lists
        id1 = list(issues.values_list('id', flat=True))
        id1.extend(items2.values_list('id', flat=True))
        issues = Issue.objects.filter(id__in=id1)
        filter = None
        known_count = len(set(id1))
    else:
        filter, issues = filter_issues(request, issues)
        known_count = filter.issue_count
        context['heading'] = 'to be migrated ' + context['heading']

    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)

    if not to_be_migrated:
        context['result_disclaimer'] = ISSUE_CHECKLIST_DISCLAIMER
    else:
        context['filter_form'] = filter.form

    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=known_count)


def creator_name_issues(request, creator_name_id, character_id=None,
                        group_id=None, feature_id=None, series_id=None,
                        country=None, language=None, universe_id=None,
                        publisher_id=None):
    return creator_name_checklist(request=request,
                                  creator_name_id=creator_name_id,
                                  character_id=character_id,
                                  group_id=group_id,
                                  feature_id=feature_id,
                                  series_id=series_id,
                                  country=country,
                                  language=language,
                                  universe_id=universe_id,
                                  publisher_id=publisher_id
                                  )


def creator_name_checklist(request, creator_name_id, character_id=None,
                           group_id=None, feature_id=None, series_id=None,
                           country=None, language=None, universe_id=None,
                           publisher_id=None):
    """
    Provides checklists for a CreatorNameDetail.

    The list holds the issues where a sequence of a core type has an
    active credit of the name of a type under 6; the character, the group
    or the feature is in the same sequence, as in the Creator Name List
    whose number opens the list. A feature that is not of type 1 (a story)
    is a letter column, an ad or an in-house column, only on letters
    pages, ads and in-house columns, never of a core type: so with such a
    feature no story type is asked, as in checklist_by_id.
    """
    creator = get_gcd_object(CreatorNameDetail, creator_name_id)
    stories = _stories_credited_to([creator.id])
    feature = get_gcd_object(Feature, feature_id) if feature_id else None
    if feature is None or feature.feature_type_id == 1:
        stories = stories.filter(type__id__in=CORE_TYPES)
    if character_id:
        character = get_gcd_object(Character, character_id)
        filter_character, universe_id, link_universe_id = \
            _resolve_character_universe(character, universe_id)

        query = {
            'appearing_characters__character__in': _name_ids(
              filter_character.character_names),
            'appearing_characters__deleted': False
        }

        heading_addon = _build_universe_filter_and_heading(
          universe_id, link_universe_id, query,
          'appearing_characters__',
          'with character %s with origin %s',
          'with character %s',
          (character,))

        stories = stories.filter(**query)
    if group_id:
        group = get_gcd_object(Group, group_id)
        filter_group, universe_id, link_universe_id = \
            _resolve_group_universe(group, universe_id)

        query = {
            'appearing_groups__group_name__in': _name_ids(
              filter_group.group_names),
            'appearing_groups__deleted': False
        }

        heading_addon = _build_universe_filter_and_heading(
          universe_id, link_universe_id, query,
          'appearing_groups__',
          'with group %s with origin %s',
          'with group %s',
          (group,))

        stories = stories.filter(**query)
    if feature:
        stories = stories.filter(
          feature_name__in=_name_ids(feature.feature_names))
        heading_addon = 'on feature %s' % (feature)
    if series_id:
        series = get_gcd_object(Series, series_id)
        stories = stories.filter(issue__series=series)
        heading_addon = 'on series %s' % (series)
    if publisher_id:
        publisher = get_gcd_object(Publisher, publisher_id)
        stories = _stories_for_publisher(stories, publisher)
        heading_addon = 'for publisher %s' % (publisher)
    issues = _issues_of_stories(stories)
    if publisher_id:
        issues = issues.filter(series__publisher__id=publisher_id)
    if country:
        country = get_object_or_404(Country, code=country)
        issues = issues.filter(series__country=country)
    if language:
        language = get_object_or_404(Language, code=language)
        issues = issues.filter(series__language=language)

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': 'for creator %s %s' % (creator, heading_addon)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context)


def creator_membership(request, creator_membership_id):
    creator_membership = get_gcd_object(CreatorMembership,
                                        creator_membership_id,
                                        model_name='creator_membership')
    return show_creator_membership(request, creator_membership)


def show_creator_membership(request, creator_membership, preview=False):
    vars = {'creator_membership': creator_membership,
            'error_subject': creator_membership,
            'preview': preview}
    return render(request, 'gcd/details/tw_creator_membership.html', vars)


def creator_art_influence(request, creator_art_influence_id):
    creator_art_influence = get_gcd_object(CreatorArtInfluence,
                                           creator_art_influence_id,
                                           model_name='creator_art_influence')
    return show_creator_art_influence(request, creator_art_influence)


def show_creator_art_influence(request, creator_art_influence, preview=False):
    vars = {'creator_art_influence': creator_art_influence,
            'error_subject': creator_art_influence,
            'preview': preview}
    return render(request, 'gcd/details/tw_creator_art_influence.html', vars)


def creator_degree(request, creator_degree_id):
    creator_degree = get_gcd_object(CreatorDegree, creator_degree_id,
                                    model_name='creator_degree')
    return show_creator_degree(request, creator_degree)


def show_creator_degree(request, creator_degree, preview=False):
    vars = {'creator': creator_degree.creator,
            'creator_degree': creator_degree,
            'error_subject': creator_degree,
            'preview': preview}
    return render(request, 'gcd/details/tw_creator_degree.html', vars)


def creator_non_comic_work(request, creator_non_comic_work_id):
    creator_non_comic_work = get_gcd_object(
      CreatorNonComicWork,
      creator_non_comic_work_id,
      model_name='creator_non_comic_work')
    return show_creator_non_comic_work(request, creator_non_comic_work)


def show_creator_non_comic_work(request, creator_non_comic_work,
                                preview=False):
    vars = {'creator_non_comic_work': creator_non_comic_work,
            'error_subject': creator_non_comic_work,
            'preview': preview}
    return render(request, 'gcd/details/tw_creator_non_comic_work.html', vars)


def creator_relation(request, creator_relation_id):
    creator_relation = get_gcd_object(CreatorRelation,
                                      creator_relation_id,
                                      model_name='creator_relation')
    return show_creator_relation(request, creator_relation)


def show_creator_relation(request, creator_relation, preview=False):
    vars = {'creator_relation': creator_relation,
            'error_subject': creator_relation,
            'preview': preview}
    return render(request, 'gcd/details/tw_creator_relation.html', vars)


def creator_school(request, creator_school_id):
    creator_school = get_gcd_object(CreatorSchool, creator_school_id,
                                    model_name='creator_school')
    return show_creator_school(request, creator_school)


def show_creator_school(request, creator_school, preview=False):
    vars = {'creator': creator_school.creator,
            'creator_school': creator_school,
            'error_subject': creator_school,
            'preview': preview}
    return render(request, 'gcd/details/tw_creator_school.html', vars)


def creator_signature(request, creator_signature_id):
    creator_signature = get_gcd_object(CreatorSignature,
                                       creator_signature_id,
                                       model_name='creator_signature')
    return show_creator_signature(request, creator_signature)


def show_creator_signature(request, creator_signature, preview=False):
    vars = {'creator_signature': creator_signature,
            'error_subject': creator_signature,
            'preview': preview}
    return render(request, 'gcd/details/tw_creator_signature.html', vars)


def award(request, award_id):
    """
    Display the details page for an Award.
    """
    award = get_gcd_object(Award, award_id)
    return show_award(request, award)


def show_award(request, award, preview=False):
    awards = award.active_awards().order_by(
      'award_year', 'award_name')

    vars = {'award': award,
            'error_subject': '%s' % award,
            'preview': preview}
    return paginate_response(request,
                             awards,
                             'gcd/details/tw_award.html',
                             vars)


def received_award(request, received_award_id):
    received_award = get_gcd_object(ReceivedAward, received_award_id,
                                    model_name='received_award')
    return show_received_award(request, received_award)


def show_received_award(request, received_award, preview=False):
    vars = {'received_award': received_award,
            'error_subject': received_award,
            'preview': preview}
    return render(request, 'gcd/details/tw_received_award.html', vars)


def school(request, school_id):
    """
    Display the details page for a School.
    """
    school = get_object_or_404(School, id=school_id)
    return show_school(request, school)


def show_school(request, school, preview=False):
    degrees = school.degree.all()
    students = school.creator.all()

    vars = {'school': school,
            'degrees': degrees,
            'error_subject': '%s' % school,
            'preview': preview}
    return paginate_response(request,
                             students,
                             'gcd/details/tw_school.html',
                             vars)


def publisher(request, publisher_id):
    """
    Display the details page for a Publisher.
    """
    publisher = get_gcd_object(Publisher, publisher_id)
    return show_publisher(request, publisher)


def show_publisher(request, publisher, preview=False):
    publisher_series = publisher.active_series()
    image_tag, selected_issue = _get_random_cover_image(request,
                                                        publisher,
                                                        'series__publisher',
                                                        'Publisher')

    context = {'publisher': publisher,
               'current': publisher.series_set.filter(deleted=False,
                                                      is_current=True),
               'error_subject': publisher,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'preview': preview}
    paginator = ResponsePaginator(publisher_series, per_page=100, vars=context,
                                  alpha=True)
    page_number = paginator.paginate(request).number
    # doing select_related above looks like a more costly query for
    # ResponsePaginator
    publisher_series = publisher.active_series().select_related('first_issue',
                                                                'last_issue')
    if 'sort' in request.GET:
        extra_string = 'sort=%s' % (request.GET['sort'])
        if request.GET['sort'] != 'name' and \
           paginator.vars['pagination_type'] == 'alpha':
            args = request.GET.copy()
            args['page'] = 1
            return HttpResponseRedirect(quote(request.path.encode('UTF-8')) +
                                        '?' + args.urlencode())
    else:
        extra_string = ''

    table = SeriesTable(publisher_series,
                        template_name=TW_SORT_TABLE_TEMPLATE,
                        order_by=('name'))
    RequestConfig(request, paginate={'per_page': 100,
                                     'page': page_number}).configure(table)
    context['table'] = table
    context['extra_string'] = extra_string

    return generic_sortable_list(request, publisher_series, table,
                                 'gcd/details/tw_publisher.html', context)


def show_publisher_issues(request, publisher_id):
    """
    Show the issues of a publisher as a list or as a grid of covers. What
    the rows show is read for all the rows of the page at once, not per
    row: the name of an issue reads its publisher code number and, for an
    unnamed variant, its base issue; a grid cell reads the covers of the
    issue or, for a variant without its own cover, of its base issue.
    """
    publisher = get_gcd_object(Publisher, publisher_id)
    # read after the page: joined to the query of the page, the columns
    # make its sorting of all the issues of the publisher slower
    issues = Issue.objects.filter(series__publisher=publisher,
                                  deleted=False).order_by(
      'series__sort_name', 'sort_code').prefetch_related(
        'series', 'brand_emblem', 'indicia_publisher', 'variant_of',
        Prefetch('code_number',
                 queryset=PublisherCodeNumber.objects.filter(
                   number_type_id=1, deleted=False)
                 .only('issue_id', 'number'),
                 to_attr='_story_search_publisher_codes'))
    context = {'heading': 'of publisher %s' % publisher,
               'item_name': 'issue',
               'plural_suffix': 's',
               'description': 'showing all issues'
               }
    context['list_grid'] = True

    if 'display' not in request.GET or request.GET['display'] == 'list':
        table = PublisherIssueTable(issues,
                                    template_name=TW_SORT_TABLE_TEMPLATE,
                                    order_by=('issue'))
    else:
        # the active covers of the issue and of its base issue; the alt
        # text of a cover names the publisher of the series
        covers = Cover.objects.filter(deleted=False).order_by('position',
                                                              'id')
        issues = issues.prefetch_related(
          'series__publisher', 'variant_of__series',
          Prefetch('cover_set', queryset=covers,
                   to_attr='active_covers_list'),
          Prefetch('variant_of__cover_set', queryset=covers,
                   to_attr='active_covers_list'))
        table = PublisherIssueCoverTable(
          issues,
          template_name=TW_SORT_GRID_TEMPLATE,
          order_by=('issue'))

    return generic_sortable_list(request, issues, table,
                                 'gcd/search/tw_list_sortable.html', context)


def show_publisher_current_series(request, publisher_id):
    publisher = get_gcd_object(Publisher, publisher_id)
    current_series = publisher.active_series().filter(deleted=False,
                                                      is_current=True)

    context = {'object': publisher,
               'description': 'showing current series',
               'plural_suffix': '',
               'heading': 'of current series for %s' % publisher
               }
    table = SeriesTable(current_series,
                        template_name=TW_SORT_TABLE_TEMPLATE,
                        order_by=('name'))
    return generic_sortable_list(request, current_series, table,
                                 'gcd/search/tw_list_sortable.html', context)


def _filter_issues_year_month(objects, year, month,
                              use_on_sale=False, cover=False, yearly=False):
    day = 99
    if yearly:
        month = 1
    if month == 1:
        # to get issues with month not set, start from end of year before
        year_start = year-1
        month_start = 14
    else:
        # start from month before
        year_start = year
        month_start = month-1

    # key_date can have valid entry of 13, catch these for December
    if month == 12 or yearly:
        month_end = 14
    else:
        month_end = month

    if use_on_sale:
        date_field = 'on_sale_date'
    else:
        date_field = 'key_date'

    if cover:
        date_field = 'issue__' + date_field
        order_series = 'issue__series'
    else:
        order_series = 'series'

    objects = objects.filter(**{date_field + '__gte': '%d-%02d-%d' % (
        year_start, month_start, day),
                            date_field + '__lte': '%d-%02d-32' % (
        year, month_end)}).order_by(date_field, order_series)

    return objects


def publisher_monthly_covers(request,
                             publisher_id,
                             year=None,
                             month=None,
                             use_on_sale=True,
                             overview=False):
    """
    Display the covers for the monthly publications of a publisher.
    """
    publisher = get_gcd_object(Publisher, publisher_id)
    yearly = False

    if overview:
        if use_on_sale:
            date_type = 'publisher_monthly_issues_on_sale'
        else:
            date_type = 'publisher_monthly_issues_pub_date'
    else:
        if use_on_sale:
            date_type = 'publisher_monthly_covers_on_sale'
        else:
            date_type = 'publisher_monthly_covers_pub_date'

    if use_on_sale:
        url_name = date_type[:-7] + 'pub_date'
        ordering = 'on_sale_date'
    else:
        url_name = date_type[:-8] + 'on_sale'
        ordering = 'publication_date'

    if year and 'month' not in request.GET:
        year = int(year)
        month = int(month)
    else:
        return_val, show_date = _handle_date_picker(
          request, date_type, monthly=True, kwargs={'publisher_id':
                                                    publisher_id})
        if show_date is False:
            return return_val
        elif show_date is True:
            year = return_val[0]
            month = return_val[1]

    switch_date_link = "Show %s by <a href='%s'>%s</a>." % (
      'issues' if overview else 'covers',
      urlresolvers.reverse(url_name,
                           kwargs={'publisher_id': publisher_id,
                                   'year': year,
                                   'month': month}),
      'on-sale date' if not use_on_sale else 'publication date')

    start_date = datetime(year, month, 1)
    date_before = start_date + timedelta(-1)
    date_after = start_date + timedelta(31)
    choose_url = urlresolvers.reverse(date_type,
                                      kwargs={'publisher_id': publisher_id,
                                              'year': year,
                                              'month': month})
    choose_url_before = urlresolvers.reverse(date_type,
                                             kwargs={
                                               'publisher_id': publisher_id,
                                               'year': date_before.year,
                                               'month': date_before.month})
    choose_url_after = urlresolvers.reverse(date_type,
                                            kwargs={
                                              'publisher_id': publisher_id,
                                              'year': date_after.year,
                                              'month': date_after.month})
    # TODO remove backward/forward links if overall less then 50

    if overview:
        heading = ''
        issues = Issue.objects.filter(series__publisher=publisher,
                                      variant_of=None, deleted=False)\
                              .select_related('series')\
                              .prefetch_related('cover_set')
        continue_processing = False
        # overall more than 50
        if issues.count() > 50:
            if use_on_sale:
                heading += 'on-sale in '
            else:
                heading += 'with a publication date of '
            issues = _filter_issues_year_month(issues, year, month,
                                               use_on_sale, yearly=True)
            continue_processing = True
        # in this year more than 50
        if issues.count() > 50:
            issues = _filter_issues_year_month(issues, year, month,
                                               use_on_sale)
        # otherwise we have less 50 for this year, modify links, etc.
        elif continue_processing:
            yearly = True
            if month == 1:
                year_before = date_before.year
            else:
                year_before = date_before.year - 1
            if month == 12:
                year_after = date_after.year
            else:
                year_after = date_after.year + 1
            choose_url_before = urlresolvers.reverse(
              date_type, kwargs={'publisher_id': publisher_id,
                                 'year': year_before,
                                 'month': 12})
            choose_url_after = urlresolvers.reverse(
              date_type, kwargs={'publisher_id': publisher_id,
                                 'year': year_after,
                                 'month': 1})
            heading += '%d ' % year
            continue_processing = False
        # there are none in the current month, redirect
        if not issues.exists() and year == date.today().year and \
           month == date.today().month:
            issues = Issue.objects.filter(series__publisher=publisher,
                                          variant_of=None, deleted=False)
            if use_on_sale:
                issues = issues.exclude(on_sale_date__contains='?')
            if issues.exists():
                if use_on_sale:
                    latest_issues_date = issues.latest('on_sale_date')\
                                               .on_sale_date
                else:
                    latest_issues_date = issues.latest('key_date').key_date
                year = latest_issues_date[:4]
                month = latest_issues_date[5:7]
                if not month or month == '00':
                    month = '01'
                if month == '13':
                    month = '12'
                kwargs = {}
                kwargs['publisher_id'] = publisher_id
                kwargs['year'] = year
                kwargs['month'] = month
            else:
                year = None
            if year:
                return HttpResponseRedirect(urlresolvers.reverse(
                  date_type, kwargs=kwargs))
            else:
                issues = Issue.objects.none()
        if continue_processing:
            if month == 1:
                heading += '%d or ' % year
            heading += '%s ' % date(year, month, 1).strftime('%B %Y')
        issues = issues.annotate(
          longest_story_id=Subquery(Story.objects.filter(
                                    issue_id=OuterRef('pk'),
                                    type_id=19, deleted=False)
                                    .values('pk')
                                    .order_by('-page_count')[:1]))
        heading += 'from %s' % publisher

        if 'sort' in request.GET:
            sort = request.GET['sort']
            choose_url_after += '?sort=%s' % request.GET['sort']
            choose_url_before += '?sort=%s' % request.GET['sort']
        else:
            sort = ''

        context = {
          'item_name': 'issue',
          'plural_suffix': 's',
          'heading': heading,
          'years': range(date.today().year,
                         (publisher.year_began or 1900) - 1,
                         -1),
          'sort': sort,
          'yearly': yearly,
          'choose_url': choose_url,
          'choose_url_after': choose_url_after,
          'choose_url_before': choose_url_before,
          'choose_date': True,
          'result_disclaimer': mark_safe(switch_date_link),
        }
        template = 'gcd/search/tw_list_sortable.html'
        context['list_grid'] = True
        if 'display' not in request.GET or request.GET['display'] == 'list':
            table = CoverIssueStoryTable(issues,
                                         template_name=TW_SORT_TABLE_TEMPLATE,
                                         order_by=(ordering))
        else:
            table = IssueCoverPublisherTable(
              issues,
              template_name=TW_SORT_GRID_TEMPLATE,
              order_by=(ordering))

        return generic_sortable_list(request, issues, table, template,
                                     context, 50)
    else:
        heading = 'for comics '
        covers = Cover.objects.filter(issue__series__publisher=publisher,
                                      deleted=False).select_related('issue')
        continue_processing = False
        if covers.count() > 50:
            if use_on_sale:
                heading += 'on-sale in '
            else:
                heading += 'with a publication date of '
            covers = _filter_issues_year_month(covers, year, month,
                                               use_on_sale, cover=True,
                                               yearly=True)
            continue_processing = True
        if covers.count() > 50:
            covers = _filter_issues_year_month(covers, year, month,
                                               use_on_sale, cover=True)
        elif continue_processing:
            yearly = True
            if month == 1:
                year_before = date_before.year
            else:
                year_before = date_before.year - 1
            if month == 12:
                year_after = date_after.year
            else:
                year_after = date_after.year + 1
            choose_url_before = urlresolvers.reverse(
              date_type, kwargs={'publisher_id': publisher_id,
                                 'year': year_before,
                                 'month': 12})
            choose_url_after = urlresolvers.reverse(
              date_type, kwargs={'publisher_id': publisher_id,
                                 'year': year_after,
                                 'month': 1})
            heading += '%d ' % year
            continue_processing = False
        if not covers.exists() and year == date.today().year and \
           month == date.today().month:
            covers = Cover.objects.filter(
              issue__series__publisher=publisher, deleted=False)
            if use_on_sale:
                covers = covers.exclude(issue__on_sale_date__contains='?')
            if covers.exists():
                if use_on_sale:
                    latest_issues_date = covers.latest('issue__on_sale_date')\
                                               .issue.on_sale_date
                else:
                    latest_issues_date = covers.latest('issue__key_date')\
                                               .issue.key_date
                year = latest_issues_date[:4]
                month = latest_issues_date[5:7]
                if not month or month == '00':
                    month = '01'
                if month == '13':
                    month = '12'
                kwargs = {}
                kwargs['publisher_id'] = publisher_id
                kwargs['year'] = year
                kwargs['month'] = month
            else:
                year = None
            if year:
                return HttpResponseRedirect(urlresolvers.reverse(
                  date_type, kwargs=kwargs))
            else:
                covers = Cover.objects.none()
        if continue_processing:
            if month == 1:
                heading += '%d or ' % year
            heading += '%s ' % date(year, month, 1).strftime('%B %Y')
        heading += 'from %s' % publisher
        context = {
          'item_name': 'cover',
          'plural_suffix': 's',
          'publisher': publisher,
          'date': start_date,
          'monthly': True,
          'years': range(date.today().year,
                         (publisher.year_began or 1900) - 1,
                         -1),
          'yearly': yearly,
          'choose_url': choose_url,
          'choose_url_after': choose_url_after,
          'choose_url_before': choose_url_before,
          'choose_date': True,
          'use_on_sale': use_on_sale,
          'heading': heading,
          'result_disclaimer': mark_safe(switch_date_link),
          'RANDOM_IMAGE': _publisher_image_content(publisher.id)
        }

        template = 'gcd/search/tw_list_sortable.html'
        table = OnSaleCoverIssueTable(
          covers,
          template_name=TW_SORT_GRID_TEMPLATE,
          order_by=(ordering))
        return generic_sortable_list(request, covers, table, template,
                                     context, 50)


def indicia_publisher(request, indicia_publisher_id):
    """
    Display the details page for an Indicia Publisher.
    """
    indicia_publisher = get_gcd_object(IndiciaPublisher, indicia_publisher_id,
                                       model_name='indicia_publisher')
    return show_indicia_publisher(request, indicia_publisher)


def show_indicia_publisher(request, indicia_publisher, preview=False):
    """
    Show an indicia publisher with its issues as a list or as a grid of
    covers. The table sorts the ids of the issues and reads the rows of
    its page by these ids (read_page_rows), with what the rows show read
    for all the rows of the page at once, not per row
    (_prefetch_issue_rows): the name of an issue reads its publisher code
    number and, for an unnamed variant, its base issue; a grid cell reads
    the covers of the issue or, for a variant without its own cover, of
    its base issue.
    """
    issues = indicia_publisher.active_issues()
    image_tag, selected_issue = _get_random_cover_image(request,
                                                        indicia_publisher,
                                                        'indicia_publisher',
                                                        'Indicia Publisher')

    context = {'indicia_publisher': indicia_publisher,
               'error_subject': '%s' % indicia_publisher,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'preview': preview}
    context['list_grid'] = True

    covers = 'display' in request.GET and request.GET['display'] != 'list'
    # the Publisher's Brand Emblem column reads the emblems of the issue
    relations = ('brand_emblem',)
    indicia_publisher_issues = _prefetch_issue_rows(issues, covers=covers,
                                                    relations=relations)
    read_page_rows = partial(_read_issue_rows, covers=covers,
                             relations=relations)
    if not covers:
        table = IndiciaPublisherIssueTable(
          indicia_publisher_issues,
          read_page_rows=read_page_rows,
          template_name=TW_SORT_TABLE_TEMPLATE,
          order_by=('issue'))
    else:
        table = IndiciaPublisherIssueCoverTable(
          indicia_publisher_issues,
          read_page_rows=read_page_rows,
          template_name=TW_SORT_GRID_TEMPLATE,
          order_by=('issue'))

    return generic_sortable_list(request, indicia_publisher_issues, table,
                                 'gcd/details/tw_indicia_publisher.html',
                                 context)


def brand_group(request, brand_group_id):
    """
    Display the details page for a BrandGroup.
    """
    brand_group = get_gcd_object(BrandGroup, brand_group_id)
    return show_brand_group(request, brand_group)


def show_brand_group(request, brand_group, preview=False):
    """
    Show a brand group with its issues as a list or as a grid of covers.
    The table sorts the ids of the issues and reads the rows of its page
    by these ids (read_page_rows), with what the rows show read for all
    the rows of the page at once, not per row (_prefetch_issue_rows): the
    name of an issue reads its publisher code number and, for an unnamed
    variant, its base issue; the Indicia Publisher column reads the
    publisher of the series and its country; a grid cell reads the covers
    of the issue or, for a variant without its own cover, of its base
    issue. The table of the emblems reads their images in one query.
    """
    issues = brand_group.active_issues().order_by('series__sort_name',
                                                  'sort_code')
    image_tag, selected_issue = _get_random_cover_image(request,
                                                        brand_group,
                                                        'brand_emblem__group',
                                                        'Brand')

    brand_emblems = brand_group.active_emblems().prefetch_related(
      Brand.emblem_prefetch())
    brand_emblems_table = BrandEmblemGroupTable(
      brand_emblems,
      template_name=TW_SORT_TABLE_TEMPLATE,
      order_by=('name'),
      orderable=False)
    brand_emblems_table.no_export = True

    context = {'brand': brand_group,
               'brand_emblems_table': brand_emblems_table,
               'error_subject': '%s' % brand_group,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'preview': preview
               }
    context['list_grid'] = True

    covers = 'display' in request.GET and request.GET['display'] != 'list'
    # the columns of the emblems and of the indicia publisher
    relations = ('brand_emblem', 'indicia_publisher')
    brand_issues = _prefetch_issue_rows(issues, covers=covers,
                                        relations=relations)
    read_page_rows = partial(_read_issue_rows, covers=covers,
                             relations=relations)
    if not covers:
        table = BrandGroupIssueTable(brand_issues,
                                     brand=brand_group,
                                     read_page_rows=read_page_rows,
                                     template_name=TW_SORT_TABLE_TEMPLATE,
                                     order_by=('issue'))
    else:
        table = BrandGroupIssueCoverTable(
          brand_issues,
          brand=brand_group,
          read_page_rows=read_page_rows,
          template_name=TW_SORT_GRID_TEMPLATE,
          order_by=('issue'))

    return generic_sortable_list(request, brand_issues, table,
                                 'gcd/details/tw_brand_group.html', context)


def brand(request, brand_id):
    """
    Display the details page for a Brand.
    """
    brand = get_gcd_object(Brand, brand_id)
    return show_brand(request, brand)


def _count_issues_of_uses(brand, uses):
    """
    Set on each use of the brand emblem the number of its active issues,
    as issue_count, and return the number of all the active issues of
    the emblem.

    An issue counts for a use when the publisher of its series is the
    publisher of the use and its key date falls in the years of the use;
    a use without a first year starts at 0 and one without a last year
    ends at 9999, so a year 0 stays 0. One grouped query for all the
    uses, not one count per use: the key dates are compared as numbers,
    as MySQL compares the varchar key date with the year in a filter, so
    '1982-03-08' counts as 1982 and an empty key date as 0. The sum over
    all the groups is the count of the issue list of the page.
    """
    groups = (brand.active_issues()
              .annotate(key_year=Cast('key_date', FloatField()))
              .values('series__publisher_id', 'key_year')
              .annotate(issues=Count('id')).order_by())
    totals = defaultdict(list)
    issues_count = 0
    for group in groups:
        totals[group['series__publisher_id']].append((group['key_year'],
                                                      group['issues']))
        issues_count += group['issues']
    for use in uses:
        first = 0 if use.year_began is None else use.year_began
        last = 9999 if use.year_ended is None else use.year_ended
        use.issue_count = sum(issues for key_year, issues
                              in totals[use.publisher_id]
                              if first <= key_year <= last)
    return issues_count


def _brand_emblem_issue_table(request, issues, context):
    """
    Return the issues of a brand emblem or of one of its uses with what
    their rows show, and their table as a list or, with display=grid in
    the address, as a grid of covers.

    The table sorts the ids of the issues and reads the rows of its page
    by these ids (read_page_rows), with the rows of _prefetch_issue_rows
    and the indicia publisher and the emblems with their groups that the
    Indicia Publisher column reads. Used by show_brand and
    show_brand_use, which give the same table.
    """
    context['list_grid'] = True
    covers = 'display' in request.GET and request.GET['display'] != 'list'
    relations = ('indicia_publisher', 'brand_emblem__group')
    brand_issues = _prefetch_issue_rows(issues, covers=covers,
                                        relations=relations)
    read_page_rows = partial(_read_issue_rows, covers=covers,
                             relations=relations)
    if not covers:
        table = BrandEmblemIssueTable(brand_issues,
                                      read_page_rows=read_page_rows,
                                      template_name=TW_SORT_TABLE_TEMPLATE,
                                      order_by=('issue'))
    else:
        table = BrandEmblemIssueCoverTable(
          brand_issues,
          read_page_rows=read_page_rows,
          template_name=TW_SORT_GRID_TEMPLATE,
          order_by=('issue'))
    return brand_issues, table


def show_brand(request, brand, preview=False):
    """
    Show a brand emblem with its issues as a list or as a grid of covers.
    The table sorts the ids of the issues and reads the rows of its page
    by these ids (read_page_rows), with what the rows show read for all
    the rows of the page at once, not per row (_prefetch_issue_rows): the
    name of an issue reads its publisher code number and, for an unnamed
    variant, its base issue; the Indicia Publisher column reads the brand
    groups of the emblems of the issue and the publisher of the series
    with its country; a grid cell reads the covers of the issue or, for a
    variant without its own cover, of its base issue. The tables of the
    groups and of the uses read their publishers, their issue counts and,
    for a user who is signed in, their reservations in a few queries for
    all their rows (_count_issues_of_uses).
    """
    issues = brand.active_issues().order_by('series__sort_name',
                                            'sort_code')
    image_tag, selected_issue = _get_random_cover_image(request,
                                                        brand,
                                                        'brand_emblem',
                                                        'Brand Emblem')

    groups_table = BrandGroupEmblemTable(
      brand.group.select_related('parent__country'),
      template_name=TW_SORT_TABLE_TEMPLATE,
      order_by=('name'))
    groups_table.no_export = True

    uses = list(brand.in_use.select_related('publisher')
                .order_by('publisher__name', 'year_began', 'id'))
    issues_count = _count_issues_of_uses(brand, uses)
    if request.user.is_authenticated:
        # the condition of the is_locked filter, for all the uses at once
        locked = set(RevisionLock.objects.filter(
          object_id__in=[use.id for use in uses],
          content_type=ContentType.objects.get_for_model(BrandUse))
          .values_list('object_id', flat=True))
        for use in uses:
            use.locked = use.id in locked

    context = {'brand': brand,
               'groups_table': groups_table,
               'uses': uses,
               'error_subject': '%s' % brand,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'preview': preview
               }
    brand_issues, table = _brand_emblem_issue_table(request, issues, context)
    return generic_sortable_list(request, brand_issues, table,
                                 'gcd/details/tw_brand_emblem.html', context,
                                 known_count=issues_count)


def show_brand_use(request, brand_use_id):
    """
    Display the details page for a Brand Usage. Its issues show as for a
    brand emblem (show_brand), in the same table
    (_brand_emblem_issue_table). The issues are counted once, for the
    page and for its pages, and the random cover is picked among the ids
    of the issues with a cover, not among their full rows.
    """
    brand_use = get_gcd_object(BrandUse, brand_use_id)

    issues = brand_use.emblem.active_issues().filter(Q(
                                series__publisher=brand_use.publisher,
                                key_date__gte=Coalesce(
                                  brand_use.year_began, 0),
                                key_date__lte=Coalesce(
                                  brand_use.year_ended, 9999))).order_by(
      'series__sort_name', 'sort_code')
    issues_with_cover = issues.filter(cover__isnull=False)

    image_tag = ''
    selected_issue = None
    covered_count = issues_with_cover.count()
    if covered_count > 0:
        selected_pk = issues_with_cover.values_list('pk', flat=True)[
          randint(0, covered_count-1)]
        # with what its name reads, as a row of the list
        selected_issue = _read_issue_rows([selected_pk]).get()
        selected_cover = selected_issue.cover_set.first()
        image_tag = get_image_tag(cover=selected_cover,
                                  zoom_level=ZOOM_MEDIUM,
                                  alt_text='Random Cover from %s' % brand_use)

    issues_count = issues.count()
    context = {'brand_use': brand_use,
               'error_subject': '%s' % brand_use,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'issues_count': issues_count
               }
    brand_issues, table = _brand_emblem_issue_table(request, issues, context)
    return generic_sortable_list(request, brand_issues, table,
                                 'gcd/details/tw_brand_use.html', context,
                                 known_count=issues_count)


def imprint(request, imprint_id):
    """
    Redirect to the change history page for an Imprint, which all are deleted.
    """
    get_object_or_404(Publisher, id=imprint_id, deleted=True)

    return HttpResponseRedirect(
      urlresolvers.reverse('change_history',
                           kwargs={'model_name': 'imprint', 'id': imprint_id}))


def publisher_brands(request, publisher_id):
    """
    Finds brands of a publisher and presents them as a paginated list.
    """

    publisher = get_object_or_404(Publisher, id=publisher_id)
    if publisher.deleted:
        return HttpResponseRedirect(
          urlresolvers.reverse('change_history',
                               kwargs={'model_name': 'publisher',
                                       'id': publisher_id}))

    brands = publisher.active_brands()

    brands = brands.annotate(brand_emblem_count=Count(
      'brand', filter=Q(brand__deleted=False)))

    sort = request.GET.get('sort', None)
    if (sort == ORDER_CHRONO):
        order_by = 'year_began'
    else:
        order_by = 'name'

    context = {'item_name': "publisher's brand group",
               'plural_suffix': 's',
               'heading': mark_safe('used at <a href="%s">%s</a>' % (
                                    publisher.get_absolute_url(), publisher))}

    table = BrandGroupPublisherTable(
      brands,
      template_name='gcd/bits/tw_sortable_table.html',
      order_by=(order_by))
    template = 'gcd/search/tw_list_sortable.html'
    return generic_sortable_list(request, brands, table, template,
                                 context)


def publisher_brand_uses(request, publisher_id):
    """
    Finds brand emblems used at a publisher and presents them as a
    paginated list.
    """

    publisher = get_object_or_404(Publisher, id=publisher_id)
    if publisher.deleted:
        return HttpResponseRedirect(
          urlresolvers.reverse('change_history',
                               kwargs={'model_name': 'publisher',
                                       'id': publisher_id}))

    brand_uses = publisher.branduse_set.all()

    sort = request.GET.get('sort', None)
    if (sort == ORDER_CHRONO):
        order_by = 'year_began'
    else:
        order_by = 'name'

    brand_uses = brand_uses.annotate(issue_count=Count(
      'emblem__issue', filter=Q(emblem__issue__deleted=False,
                                emblem__issue__series__publisher=publisher,
                                emblem__issue__key_date__gte=Coalesce(
                                  F('year_began'), 0),
                                emblem__issue__key_date__lte=Coalesce(
                                  F('year_ended'), 9999))))

    context = {'item_name': "publisher's brand emblem",
               'plural_suffix': 's',
               'heading': mark_safe('used at <a href="%s">%s</a>' % (
                                    publisher.get_absolute_url(), publisher))}

    table = BrandEmblemPublisherTable(
      brand_uses,
      template_name='gcd/bits/tw_sortable_table.html',
      order_by=(order_by))
    template = 'gcd/search/tw_list_sortable.html'
    return generic_sortable_list(request, brand_uses, table, template,
                                 context)


def publisher_indicia_publishers(request, publisher_id):
    """
    Finds indicia publishers of a publisher and presents them as
    a paginated list.
    """
    publisher = get_object_or_404(Publisher, id=publisher_id)
    if publisher.deleted:
        return HttpResponseRedirect(
          urlresolvers.reverse('change_history',
                               kwargs={'model_name': 'publisher',
                                       'id': publisher_id}))

    indicia_publishers = publisher.active_indicia_publishers()

    sort = request.GET.get('sort', None)
    if (sort == ORDER_CHRONO):
        order_by = 'year_began'
    else:
        order_by = 'name'

    context = {'item_name': "indicia / colophon publisher",
               'plural_suffix': 's',
               'heading': mark_safe('used at <a href="%s">%s</a>' % (
                                    publisher.get_absolute_url(), publisher))}

    table = IndiciaPublisherPublisherTable(
      indicia_publishers,
      template_name='gcd/bits/tw_sortable_table.html',
      order_by=(order_by))
    template = 'gcd/search/tw_list_sortable.html'
    return generic_sortable_list(request, indicia_publishers, table, template,
                                 context)


def printer(request, printer_id):
    """
    Display the details page for a Printer.
    """
    printer = get_gcd_object(Printer, printer_id)
    return show_printer(request, printer)


def show_printer(request, printer, preview=False):
    if preview:
        if hasattr(printer, 'printer'):
            indicia_printers = printer.printer.active_indicia_printers()
        else:
            indicia_printers = None
    else:
        indicia_printers = printer.active_indicia_printers()

    vars = {'printer': printer,
            'indicia_printers': indicia_printers,
            'error_subject': printer,
            'preview': preview}
    return render(request, 'gcd/details/tw_printer.html', vars)


def printer_issues(request, printer_id):
    printer = get_gcd_object(Printer, printer_id)

    issues = Issue.objects.filter(indicia_printer__parent=printer,
                                  deleted=False).distinct()\
                          .select_related('series__publisher')
    filter, issues = filter_issues(request, issues)

    context = {
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': 'for printer %s' % (printer),
        'filter_form': filter.form,
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = IssuePublisherTable(issues,
                                template_name=TW_SORT_TABLE_TEMPLATE,
                                order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


def indicia_printer(request, indicia_printer_id):
    """
    Display the details page for an Indicia Printer.
    """
    indicia_printer = get_gcd_object(IndiciaPrinter, indicia_printer_id)
    return show_indicia_printer(request, indicia_printer)


def show_indicia_printer(request, indicia_printer, preview=False):
    context = {'indicia_printer': indicia_printer,
               'error_subject': '%s' % indicia_printer,
               'preview': preview}
    return render(request, 'gcd/details/tw_indicia_printer.html', context)


def indicia_printer_issues(request, indicia_printer_id):
    indicia_printer = get_gcd_object(IndiciaPrinter, indicia_printer_id)

    issues = Issue.objects.filter(indicia_printer=indicia_printer,
                                  deleted=False).distinct()\
                          .select_related('series__publisher')
    filter, issues = filter_issues(request, issues)

    context = {
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': 'for indicia printer %s' % (indicia_printer),
        'filter_form': filter.form,
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = IssuePublisherTable(issues,
                                attrs={'class': 'sortable_listing'},
                                template_name=TW_SORT_TABLE_TEMPLATE,
                                order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


def series(request, series_id):
    """
    Display the details page for a series.
    """

    series = get_object_or_404(Series.objects.select_related('publisher'),
                               id=series_id)
    if series.deleted:
        return HttpResponseRedirect(
          urlresolvers.reverse('change_history',
                               kwargs={'model_name': 'series',
                                       'id': series_id}))
    if series.is_singleton and series.issue_count:
        return HttpResponseRedirect(
          urlresolvers.reverse(issue,
                               kwargs={'issue_id':
                                       int(series.active_issues()[0].id)}))

    return show_series(request, series)


def _load_series_index_reservations(issues):
    """Load reservation states for the issues rendered in Index Status."""
    if not issues:
        return

    active_revisions = IssueRevision.objects.active_set().filter(
        issue_id=OuterRef('object_id'),
    )
    locks = RevisionLock.objects.filter(
        content_type=ContentType.objects.get_for_model(Issue),
        object_id__in=[issue.pk for issue in issues],
    ).annotate(
        owns_revision=Exists(active_revisions.filter(
            changeset_id=OuterRef('changeset_id'),
        )),
        has_extra_revision=Exists(active_revisions[1:]),
    ).values_list(
        'object_id', 'changeset__state', 'owns_revision', 'has_extra_revision',
    )
    lock_states = {
        issue_id: state if owns_revision and not has_extra else None
        for issue_id, state, owns_revision, has_extra in locks
    }

    for issue in issues:
        state = lock_states.get(issue.pk)
        # Leave the legacy lookup in place for inconsistent locks.
        if state is not None or issue.pk not in lock_states:
            issue._series_detail_active_revision_state = state


def show_series(request, series, preview=False):
    """
    Helper function to handle the main work of displaying a series.
    Also used by OI previews.
    """
    scans, image_tag, issue = _get_scan_table(series)

    if series.has_issue_title:
        issue_status_width = "basis-96"
    else:
        issue_status_width = "basis-24"

    if series.has_issue_title:
        cover_status_width = "basis-96"
    elif series.active_issues().exclude(variant_name='').count():
        cover_status_width = "basis-48"
    else:
        cover_status_width = "basis-24"

    images = series.active_issues().filter(variant_of=None)\
                   .annotate(sum_scans_code=Sum('image_resources__type__id',
                             filter=Q(image_resources__deleted=False)))\
                   .order_by('sort_code')

    index_status_issues = series.active_base_issues()
    if not preview:
        index_status_issues = list(index_status_issues)
        _load_series_index_reservations(index_status_issues)
        scan_issues = []
        variants = []
        for entry in scans:
            is_cover = isinstance(entry, Cover)
            scan_issue = entry.issue if is_cover else entry
            scan_issues.append(scan_issue)
            # Coverless rows check their parent for inherited scans. Covered
            # rows only read it when rendering the unnamed variant label.
            if (scan_issue.variant_of_id is not None
                    and (not is_cover or not scan_issue.variant_name)):
                variants.append(scan_issue)
        prefetch_related_objects(variants, 'variant_of')

        # Keep every model instance: the same Issue can appear as a
        # separate instance in each of the three status tables.
        issue_rows = index_status_issues + list(images) + scan_issues
        publisher_codes = PublisherCodeNumber.objects.filter(
            number_type_id=1, deleted=False,
        ).only('issue_id', 'number')
        prefetch_related_objects(
            issue_rows,
            Prefetch('code_number', queryset=publisher_codes,
                     to_attr='_series_detail_publisher_codes'),
        )

    return render(
      request, 'gcd/details/tw_series.html',
      {
        'series': series,
        'scans': scans,
        'index_status_issues': index_status_issues,
        'image_resources': images,
        'image_tag': image_tag,
        'image_issue': issue,
        'country': series.country,
        'language': series.language,
        'issue_status_width': issue_status_width,
        'cover_status_width': cover_status_width,
        'error_subject': '%s' % series,
        'preview': preview,
        'is_empty': IS_EMPTY,
        'is_none': IS_NONE,
        'RANDOM_IMAGE': _publisher_image_content(series.publisher_id)
      })


def series_covers(request, series_id):
    """
    Display the cover gallery for a series.
    """

    series = get_gcd_object(Series, series_id)
    covers = Cover.objects.filter(issue__series=series, deleted=False) \
                          .select_related('issue')
    if series.is_singleton:
        series_status_info = ''
    else:
        series_status_info = '<a href="%sstatus"> Index Status</a> / ' \
                             '<a href="%sscans">Cover Scan Status</a>' % (
                              series.get_absolute_url(),
                              series.get_absolute_url(),)
    series_status_info += ' (%s %s for %s %s available).' % (
                           series.scan_count,
                           pluralize(series.scan_count, 'cover,covers'),
                           series.issue_count,
                           pluralize(series.issue_count, 'issue,issues'),
                         )

    context = {
        'item_name': 'cover',
        'plural_suffix': 's',
        'publisher': publisher,
        'heading': mark_safe("for %s" %
                             series.full_name_with_link(publisher=True)),
        'result_disclaimer': mark_safe(series_status_info),
    }

    template = 'gcd/search/tw_list_sortable.html'
    table = CoverSeriesTable(
      covers,
      template_name=TW_SORT_GRID_TEMPLATE,
      order_by=('issue'))
    return generic_sortable_list(request, covers, table, template,
                                 context, 50)


def series_overview(request, series_id):
    """
    Display the cover gallery for a series with core sequence info.
    """

    series = get_gcd_object(Series, series_id)

    issues = series.active_issues().filter(variant_of=None)\
                   .annotate(longest_story_id=Subquery(Story.objects.filter(
                                              issue_id=OuterRef('pk'),
                                              type_id=19, deleted=False)
                                              .values('pk')
                                              .order_by('-page_count',
                                                        'sequence_number')[:1])
                             )

    heading = 'with covers and longest comic story for series %s' % (series)

    context = {
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'json_download_url': urlresolvers.reverse(
            'series-overview-list', kwargs={'series_id': series_id}
        ) + '?format=json',
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CoverIssueStoryTable(issues,
                                 attrs={'class': 'sortable_listing'},
                                 template_name=TW_SORT_TABLE_TEMPLATE,
                                 order_by=('issues'))
    return generic_sortable_list(request, issues, table, template, context, 50)


def series_details(request, series_id, by_date=False):
    """
    Displays a non-paginated list of all issues in a series along with
    certain issue-level data fields.

    Works in two forms- one which is a straight ordered listing, and the
    other which attempts to graphically represent the issues in a timeline,
    with special handling for issues whose date cannot be resolved.
    """
    series = get_gcd_object(Series, series_id)
    brand_present = (series.active_issues().filter(no_brand=False)
                           .exclude(brand_emblem__isnull=True).exists())
    # Each row shows the indicia publisher of its issue and, when the brand
    # column is shown, its emblems: load them once for all the rows. A join
    # would change the order of the rows that a sort leaves equal.
    issues = series.active_issues().prefetch_related('indicia_publisher')
    if brand_present:
        issues = issues.prefetch_related('brand_emblem')
    issues_by_date = []
    issues_left_over = []
    bad_key_dates = []
    if by_date:
        no_key_date_q = Q(key_date__isnull=True) | Q(key_date='')
        with_key_dates = issues.exclude(no_key_date_q)

        prev_year = None
        prev_month = None
        for issue in with_key_dates.order_by('key_date', 'sort_code'):
            m = re.search(KEY_DATE_REGEXP, issue.key_date)
            if m is None:
                bad_key_dates.append(issue.id)
                continue

            year, month, day = m.groups()
            month = int(month)
            if month < 1:
                month = 1
            elif month > 12:
                month = 12

            # Note that we ignore the key_date's day field as it rarely
            # indicates an actual day and we are not arranging the grid
            # at the weekly level anyway.
            try:
                grid_date = date(int(year), month, 1)
            except ValueError:
                bad_key_dates.append(issue.id)
                continue

            if (grid_date.year > (date.today().year + 1) or
               grid_date.year < MIN_GCD_YEAR):
                bad_key_dates.append(issue.id)
                continue

            _handle_key_date(issue, grid_date,
                             prev_year, prev_month,
                             issues_by_date)

            prev_year = grid_date.year
            prev_month = grid_date.month

        issues_left_over = issues.filter(
          no_key_date_q | Q(id__in=bad_key_dates))

    volume_present = (series.has_volume and
                      series.active_issues().filter(no_volume=False)
                                            .exclude(volume='').exists())
    frequency_present = (series.has_indicia_frequency and
                         series.active_issues()
                               .filter(no_indicia_frequency=False)
                               .exclude(indicia_frequency='').exists())
    isbn_present = (series.has_isbn and
                    series.active_issues().filter(no_isbn=False)
                                          .exclude(isbn='').exists())
    barcode_present = (series.has_barcode and
                       series.active_issues().filter(no_barcode=False)
                                             .exclude(barcode='').exists())
    title_present = (series.has_issue_title and
                     series.active_issues().filter(no_title=False)
                                           .exclude(title='').exists())
    on_sale_date_present = (series.active_issues()
                                  .exclude(on_sale_date='').exists())
    rating_present = (series.has_rating and
                      series.active_issues().filter(no_rating=False)
                                            .exclude(rating='').exists())

    if not by_date:
        exclude_columns = []
        if not volume_present:
            exclude_columns.append('volume')
        if not brand_present:
            exclude_columns.append('brand_emblem')
        if not frequency_present:
            exclude_columns.append('indicia_frequency')
        if not isbn_present:
            exclude_columns.append('isbn')
        if not barcode_present:
            exclude_columns.append('barcode')
        if not title_present:
            exclude_columns.append('title')
        if not on_sale_date_present:
            exclude_columns.append('on_sale_date')
        if not rating_present:
            exclude_columns.append('rating')

        context = {
            'series': series,
            'by_date': by_date,
        }
        template = 'gcd/details/series_details_sortable.html'
        table = SeriesDetailsIssueTable(issues,
                                        template_name=TW_SORT_TABLE_TEMPLATE,
                                        order_by=('key_date'),
                                        exclude_columns=exclude_columns)
        return generic_sortable_list(request, issues, table, template,
                                     context, 500)

    return render(
      request, 'gcd/details/series_timeline.html',
      {
        'series': series,
        'by_date': by_date,
        'rows': issues_by_date,
        'no_date_rows': issues_left_over,
        'volume_present': volume_present,
        'brand_present': brand_present,
        'frequency_present': frequency_present,
        'isbn_present': isbn_present,
        'barcode_present': barcode_present,
        'title_present': title_present,
        'on_sale_date_present': on_sale_date_present,
        'rating_present': rating_present,
        'bad_dates': len(bad_key_dates),
      })


def _annotate_creator_list(creators):
    creators = creators.annotate(
      first_credit=Min(Case(When(
        creator_names__storycredit__story__issue__key_date='',
        then=Value('9999-99-99'),),
                            default=F(
        'creator_names__storycredit__story__issue__key_date'))))
    script = Count('creator_names__storycredit__story__issue',
                   filter=Q(creator_names__storycredit__credit_type__id=1),
                   distinct=True)
    pencils = Count('creator_names__storycredit__story__issue',
                    filter=Q(creator_names__storycredit__credit_type__id=2),
                    distinct=True)
    inks = Count('creator_names__storycredit__story__issue',
                 filter=Q(creator_names__storycredit__credit_type__id=3),
                 distinct=True)
    colors = Count('creator_names__storycredit__story__issue',
                   filter=Q(creator_names__storycredit__credit_type__id=4),
                   distinct=True)
    letters = Count('creator_names__storycredit__story__issue',
                    filter=Q(creator_names__storycredit__credit_type__id=5),
                    distinct=True)
    creators = creators.annotate(
      issue_count=Count('creator_names__storycredit__story__issue',
                        distinct=True),
      script=script,
      pencils=pencils,
      inks=inks,
      colors=colors,
      letters=letters)
    return creators


def _annotate_creator_name_detail_list(creator_names):
    creators = creator_names.annotate(
      first_credit=Min(Case(When(storycredit__story__issue__key_date='',
                       then=Value('9999-99-99'),
                                 ),
                            default=F('storycredit__story__issue__key_date'))))
    script = Count('storycredit__story__issue',
                   filter=Q(storycredit__credit_type__id=1), distinct=True)
    pencils = Count('storycredit__story__issue',
                    filter=Q(storycredit__credit_type__id=2), distinct=True)
    inks = Count('storycredit__story__issue',
                 filter=Q(storycredit__credit_type__id=3), distinct=True)
    colors = Count('storycredit__story__issue',
                   filter=Q(storycredit__credit_type__id=4), distinct=True)
    letters = Count('storycredit__story__issue',
                    filter=Q(storycredit__credit_type__id=5), distinct=True)
    creators = creators.annotate(
      issue_count=Count('storycredit__story__issue', distinct=True),
      script=script,
      pencils=pencils,
      inks=inks,
      colors=colors,
      letters=letters)
    return creators


def publisher_creators(request, publisher_id, creator_names=False):
    publisher = get_gcd_object(Publisher, publisher_id)

    if creator_names:
        creators = CreatorNameDetail.objects.all()
        creators = creators.filter(
          storycredit__story__issue__series__publisher=publisher,
          storycredit__story__type__id__in=CORE_TYPES,
          storycredit__deleted=False,
          storycredit__credit_type__id__lt=6).distinct()\
                                             .select_related('creator')
        creators = _annotate_creator_name_detail_list(creators)
    else:
        creators = Creator.objects.all()
        creators = creators.filter(
          creator_names__storycredit__story__issue__series__publisher=publisher,  # noqa: E501
          creator_names__storycredit__story__type__id__in=CORE_TYPES,
          creator_names__storycredit__deleted=False,
          creator_names__storycredit__credit_type__id__lt=6).distinct()
        creators = _annotate_creator_list(creators)

    context = {
        'result_disclaimer': ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER,
        'item_name': 'creator',
        'plural_suffix': 's',
        'heading': 'working for %s' % (publisher)
    }
    template = 'gcd/search/tw_list_sortable.html'
    if creator_names:
        table = GenericCreatorNameTable(creators,
                                        resolve_name='publisher',
                                        object=publisher,
                                        template_name=TW_SORT_TABLE_TEMPLATE,
                                        order_by=('name'))
    else:
        table = _table_creators_list_or_grid(request, creators, context,
                                             resolve_name='publisher',
                                             object=publisher)
    return generic_sortable_list(request, creators, table, template, context)


def series_creators(request, series_id, creator_names=False):
    series = get_gcd_object(Series, series_id)

    if creator_names:
        creators = CreatorNameDetail.objects.all()
        creators = creators.filter(storycredit__story__issue__series=series,
                                   storycredit__story__type__id__in=CORE_TYPES,
                                   storycredit__deleted=False,
                                   storycredit__credit_type__id__lt=6)\
                           .distinct().select_related('creator')
        creators = _annotate_creator_name_detail_list(creators)
    else:
        creators = Creator.objects.all()
        creators = creators.filter(
          creator_names__storycredit__story__issue__series=series,
          creator_names__storycredit__story__type__id__in=CORE_TYPES,
          creator_names__storycredit__deleted=False,
          creator_names__storycredit__credit_type__id__lt=6).distinct()
        creators = _annotate_creator_list(creators)
    context = {
        'result_disclaimer': ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER,
        'item_name': 'creator',
        'plural_suffix': 's',
        'heading': 'working on %s' % (series)
    }
    template = 'gcd/search/tw_list_sortable.html'
    if creator_names:
        table = GenericCreatorNameTable(creators,
                                        object=series,
                                        resolve_name='series',
                                        template_name=TW_SORT_TABLE_TEMPLATE,
                                        order_by=('creator'))
    else:
        table = _table_creators_list_or_grid(request, creators, context,
                                             resolve_name='series',
                                             object=series)
    return generic_sortable_list(request, creators, table, template, context)


def series_characters(request, series_id):
    series = get_gcd_object(Series, series_id)
    characters = Character.objects.filter(
      character_names__storycharacter__story__issue__series=series,
      character_names__storycharacter__story__type__id__in=CORE_TYPES,
      character_names__storycharacter__deleted=False,
      deleted=False).distinct()

    characters = characters.annotate(issue_count=Count(
      'character_names__storycharacter__story__issue', distinct=True))
    characters = characters.annotate(first_appearance=Min(
      Case(When(character_names__storycharacter__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('character_names__storycharacter__story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'character',
        'plural_suffix': 's',
        'heading': 'in series %s' % (series)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = SeriesCharacterTable(characters,
                                 series=series,
                                 template_name=TW_SORT_TABLE_TEMPLATE,
                                 order_by=('name'))
    return generic_sortable_list(request, characters, table, template, context)


def series_issues_to_migrate(request, series_id):
    series = get_gcd_object(Series, series_id)
    issues = series.issues_to_migrate

    context = {
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': 'with text credits to migrate for %s' % (series)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context,
                                       publisher=False)
    return generic_sortable_list(request, issues, table, template, context)


class KeywordsTable(tables.Table):
    keyword = tables.Column(accessor='name')
    objects_count = tables.Column(verbose_name='# Usages')

    def render_keyword(self, record):
        url = urlresolvers.reverse(
                'show_keyword',
                kwargs={'keyword': record.name})
        return mark_safe('<a href="%s">%s</a>' % (url,
                                                  record.name))


def _private_content_types():
    """
    Return the content types of the collections of my.comics.org and of
    their items, whose keywords are not shown on the keyword pages.
    """
    return list(ContentType.objects.get_for_models(
      Collection, CollectionItem).values())


def keywords(request, keyword=''):
    """
    List all keywords
    """
    if keyword:
        keywords = Tag.objects.filter(name__icontains=keyword)
    else:
        keywords = Tag.objects.all()
    private_types = _private_content_types()
    keywords = keywords.annotate(
      objects_count=Count(
        'taggit_taggeditem_items',
        filter=~Q(taggit_taggeditem_items__content_type__in=private_types)))\
        .order_by('-objects_count').filter(objects_count__gt=0)
    template = 'gcd/search/tw_list_sortable.html'
    context = {
        'item_name': 'keyword',
        'plural_suffix': 's',
        'selected': 'keyword',
        'search_term': keyword,
        'heading': 'containing "%s"' % keyword
    }
    if not keyword:
        context['heading'] = ''
    table = KeywordsTable(keywords,
                          attrs={'class': 'sortable_listing'},
                          template_name=TW_SORT_TABLE_TEMPLATE,
                          order_by=('keywords'))
    return generic_sortable_list(request, keywords, table, template, context)


class KeywordTable(tables.Table):
    item = tables.Column(accessor='content_object',
                         verbose_name='Tagged Objects',
                         orderable=False)

    def render_item(self, record):
        url = record.content_object.get_absolute_url()
        return mark_safe('<a href="%s">%s</a>' % (url,
                                                  record.content_object))


def keyword(request, keyword, model_name=''):
    """
    Display the objects associated to a keyword.

    Each table gets its rows together with the records that it shows of
    them, so the queries of a page do not grow with its rows.
    """
    if 'content_type' in request.GET:
        table_types = ContentType.objects.get_for_models(
          Series, Story, Issue, Feature, Character, Group)
        for model, content_type in table_types.items():
            if request.GET['content_type'] == str(content_type.id):
                model_name = model._meta.model_name

    if model_name:
        from apps.oi.views import DISPLAY_CLASSES
        objs = DISPLAY_CLASSES[model_name].objects.filter(
          keywords__name=keyword, deleted=False)
        filter = None

    # the name of an issue shows its publisher code number
    publisher_codes = PublisherCodeNumber.objects.filter(
      number_type_id=1, deleted=False).only('issue_id', 'number')
    plural_suffix = 's'
    if model_name == 'story':
        # the issues are read after the page: joined to the query of the
        # page, their columns make its sorting of all the rows slower
        objs = objs.select_related('type').prefetch_related(
          'feature_name', 'issue__series__publisher__country',
          'issue__variant_of', Prefetch(
            'issue__code_number', queryset=publisher_codes,
            to_attr='_story_search_publisher_codes'))
        table = StoryTable(objs,
                           template_name=TW_SORT_TABLE_TEMPLATE,
                           order_by=('issue'))
        object_type = 'sequence'
    elif model_name == 'issue':
        objs = _prefetch_issue_rows(objs)
        table = IssuePublisherTable(objs,
                                    template_name=TW_SORT_TABLE_TEMPLATE,
                                    order_by=('issue'))
        object_type = 'issue'
    elif model_name == 'series':
        objs = objs.select_related('publication_type').prefetch_related(
          'first_issue', 'last_issue')
        # this table counts the covers and indexed issues of all the rows
        # of the page at once; the page has no publisher column
        table = TypedSeriesPublisherTable(objs,
                                          template_name=TW_SORT_TABLE_TEMPLATE,
                                          order_by=('name'),
                                          exclude=('publisher',))
        object_type = 'series'
        plural_suffix = ''
    elif model_name == 'character':
        objs = objs.select_related('language')
        table = CharacterTable(objs,
                               template_name=TW_SORT_TABLE_TEMPLATE,
                               order_by=('name'))
        object_type = 'character'
    elif model_name == 'group':
        objs = objs.select_related('language')
        table = CharacterTable(objs,
                               template_name=TW_SORT_TABLE_TEMPLATE,
                               order_by=('name'), group=True)
        object_type = 'group'
    elif model_name == 'feature':
        objs = objs.select_related('language', 'feature_type')
        table = FeatureTable(objs,
                             template_name=TW_SORT_TABLE_TEMPLATE,
                             order_by=('name'))
        object_type = 'feature'
    else:
        objs = TaggedItem.objects.filter(tag__name=keyword).exclude(
          content_type__in=_private_content_types())
        content_types = set(objs.values_list('content_type', flat=True))
        filter = KeywordUsedFilter(request.GET,
                                   queryset=objs,
                                   content_type=content_types)
        # one query for each kind of object, with what its name shows
        objs = filter.qs.prefetch_related(GenericPrefetch(
          'content_object', [
            Issue.objects.select_related('series'),
            Story.objects.select_related('type')
                         .prefetch_related('feature_name'),
            Character.objects.select_related('language', 'universe'),
            Group.objects.select_related('language', 'universe'),
            Feature.objects.select_related('language', 'feature_type')]))
        table = KeywordTable(objs,
                             attrs={'class': 'sortable_listing'},
                             template_name=TW_SORT_TABLE_TEMPLATE,
                             order_by=('name'))
        object_type = 'object'

    description = 'with the keyword "%s" (case insensitive)' % (
      keyword)

    context = {'object': keyword,
               'heading': description,
               'item_name': object_type,
               'plural_suffix': plural_suffix,
               }
    if filter:
        context['filter'] = filter

    return generic_sortable_list(request, objs, table,
                                 'gcd/search/tw_list_sortable.html', context)


def change_history(request, model_name, id):
    """
    Displays the change history of the given object of the type
    specified by model_name.
    """
    from apps.oi.views import DISPLAY_CLASSES, REVISION_CLASSES
    if model_name not in ['publisher', 'brand_group', 'brand',
                          'indicia_printer', 'printer', 'story_arc',
                          'indicia_publisher', 'series', 'issue', 'cover',
                          'image', 'series_bond', 'award', 'creator_degree',
                          'creator', 'creator_membership', 'received_award',
                          'creator_art_influence', 'creator_non_comic_work',
                          'creator_relation', 'creator_school',
                          'creator_signature', 'feature', 'feature_logo',
                          'character', 'group', 'character_relation',
                          'group_relation', 'group_membership', 'universe']:
        if not (model_name == 'imprint' and
           get_object_or_404(Publisher, id=id).deleted):
            return render(
              request, 'indexer/error.html',
              {'error_text':
               'There is no change history for this type of object.'})
    if model_name == 'cover' and not request.user.has_perm('indexer.can_vote'):
        return render(
          request, 'indexer/error.html',
          {'error_text':
           'Only members can access the change history for covers.'})

    template = 'gcd/details/change_history.html'
    prev_issue = None
    next_issue = None

    if model_name == 'imprint':
        object = get_object_or_404(Publisher, id=id)
        filter_string = 'publisherrevisions__publisher'

    else:
        object = get_object_or_404(DISPLAY_CLASSES[model_name], id=id)

        # filter is publisherrevisions__publisher, seriesrevisions__series, etc
        filter_string = '%ss__%s' % (
          REVISION_CLASSES[model_name].__name__.lower(), model_name)

    kwargs = {str(filter_string): object, 'state': states.APPROVED}
    changesets = Changeset.objects.filter(**kwargs).order_by('-modified',
                                                             '-id')

    if model_name == 'issue':
        [prev_issue, next_issue] = object.get_prev_next_issue()

    return render(
      request, template,
      {
        'description': model_name.replace('_', ' ').title(),
        'object': object,
        'changesets': changesets,
        'prev_issue': prev_issue,
        'next_issue': next_issue,
      })


def _handle_key_date(issue, grid_date, prev_year, prev_month, issues_by_date):
    """
    Helper function for building timelines of issues by key_date.
    """
    if prev_year is None:
        issues_by_date.append({'date': grid_date, 'issues': [issue]})

    elif prev_year == grid_date.year:
        last_date_issues = issues_by_date[len(issues_by_date) - 1]
        if prev_month == grid_date.month:
            if grid_date == last_date_issues['date']:
                # Add the issue to the list for the current date.
                last_date_issues['issues'].append(issue)
            else:
                # Add a new row for the issue.
                issues_by_date.append(
                  {'date': grid_date, 'issues': [issue]})
        else:
            # Add rows for the skipped months.
            for month in range(prev_month + 1, grid_date.month):
                issues_by_date.append({'date': date(prev_year, month, 1),
                                       'issues': []})

            # Add the next issue.
            issues_by_date.append({'date': grid_date, 'issues': [issue]})
    else:
        # Add rows for the rest of the months in the current year.
        for month in range(prev_month + 1, 13):
            issues_by_date.append({'date': date(prev_year, month, 1),
                                   'issues': []})

        # Add twelve rows for each empty year.
        for year in range(prev_year + 1, grid_date.year):
            for month in range(1, 13):
                issues_by_date.append({'date': date(year, month, 1),
                                       'issues': []})

        # Add the skipped months in the year of the next issue.
        for month in range(1, grid_date.month):
            issues_by_date.append({'date': date(grid_date.year, month, 1),
                                   'issues': []})

        # Add the next issue.
        issues_by_date.append({'date': grid_date, 'issues': [issue]})


def status(request, series_id):
    """
    Display the index status matrix for a series.
    """
    return HttpResponseRedirect(
      urlresolvers.reverse('show_series',
                           kwargs={'series_id': series_id}) + '#index_status')


def series_index_status(request, series_id):
    """
    Display a table with the indexing state of each issue of a series.
    """
    series = get_gcd_object(Series, series_id)
    stories = Q(story__deleted=False)

    def pages(*types):
        story_types = Q(story__type__in=types) if types else Q()
        return Sum('story__page_count', filter=stories & story_types,
                   default=0)

    scans = Image.objects.filter(
      object_id=OuterRef('pk'), deleted=False,
      content_type__app_label='gcd', content_type__model='issue')\
        .values('object_id')\
        .annotate(types=GroupConcat('type__description', separator=', ',
                                    ordering='asc'))
    uncertain_credits = Coalesce(Subquery(StoryCredit.objects.filter(
      story__issue=OuterRef('pk'), story__deleted=False, deleted=False,
      uncertain=True).values('story__issue').annotate(count=Count('pk'))
      .values('count')), 0)

    # A variant shares the sequences of its base issue and has at most its
    # own cover sequence and cover scan, as its variant cover status allows;
    # a value that does not apply to a variant is left empty.
    base = Q(variant_of=None)
    own_cover = base | Q(variant_cover_status=VCS_Codes.ARTWORK_DIFFERENCE)
    own_scan = base | ~Q(variant_cover_status=VCS_Codes.NO_DIFFERENCE)

    def only(condition, value):
        return Case(When(condition, then=value), default=None)

    show_variants = request.GET.get('variants') == '1'
    issues = series.active_issues()
    if not show_variants:
        issues = issues.filter(base)
    issues = issues.order_by('sort_code').annotate(
      indexed_pages=only(base, pages()),
      comic_pages=only(base, pages(STORY_TYPES['comic story'])),
      ad_pages=only(base, pages(*AD_TYPES)),
      unknown_credits=only(own_cover, sum((Count('story', filter=stories & Q(
        **{'story__%s__startswith' % credit: '?'}))
        for credit in CREDIT_TYPES), uncertain_credits)),
      cover_sequence=only(own_cover, Count('story', filter=stories & Q(
        story__type=STORY_TYPES['cover']))),
      cover_scan=only(own_scan, Exists(Cover.objects.filter(
        issue=OuterRef('pk'), deleted=False))),
      other_scans=Subquery(scans.values('types')))

    switch = request.GET.copy()
    switch.pop('page', None)
    if show_variants:
        switch.pop('variants')
    else:
        switch['variants'] = '1'
    context = {
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': mark_safe('with their indexing state for %s' %
                             series.full_name_with_link(publisher=True)),
        'result_disclaimer': format_html(
          'Indexed pages add up the page counts of all sequences; "?" '
          'credits count the credit fields that start with "?" and the '
          'uncertain credits.<div class="mt-1"><a href="?{}"><button '
          'class="btn btn-blue">{}</button></a></div>', switch.urlencode(),
          'Show Without Variants' if show_variants
          else 'Show With Variants'),
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = SeriesIndexStatusTable(issues,
                                   template_name=TW_SORT_TABLE_TEMPLATE,
                                   order_by=('issue'))
    return generic_sortable_list(request, issues, table, template, context,
                                 500)


def _get_scan_table(series, show_cover=True):
    # freshly added series have no scans on preview page
    if series is None:
        return None, None, None

    if not series.is_comics_publication:
        return Cover.objects.none(), \
          get_image_tag(cover=None, zoom_level=ZOOM_MEDIUM,
                        alt_text='First Issue Cover',
                        can_have_cover=series.is_comics_publication), None
    # all a series' covers + all issues with no covers
    covers = Cover.objects.filter(issue__series=series, deleted=False) \
                          .select_related()
    issues = series.issues_without_covers()

    list_covers = list(covers)
    scans = list(issues)
    scans.extend(list_covers)
    scans.sort(key=attrgetter('sort_code'))

    if covers and show_cover:
        selected_cover = covers[randint(0, covers.count()-1)]
        image_tag = get_image_tag(cover=selected_cover,
                                  zoom_level=ZOOM_MEDIUM,
                                  alt_text='Random Cover from Series')
        issue = selected_cover.issue
    else:
        image_tag = None
        issue = None

    return scans, image_tag, issue


def scans(request, series_id):
    """
    Display the cover scan status matrix for a series.
    """
    return HttpResponseRedirect(
      urlresolvers.reverse('show_series',
                           kwargs={'series_id': series_id}) + '#cover_status')


def covers_to_replace(request, starts_with=None):
    """
    Display the covers that are marked for replacement.

    The covers can be filtered by the country, language and publisher of
    their series, as on the page of the covers uploaded on a day.
    """

    covers = Cover.objects.filter(marked=True)
    heading = 'marked for replacement'
    if starts_with:
        covers = covers.filter(issue__series__name__startswith=starts_with)
        heading += ' for series starting with %s' % starts_with
    covers = covers.order_by("issue__series__name",
                             "issue__series__year_began",
                             "issue__key_date")
    covers = covers.select_related('issue__series__publisher__country')

    filter, covers = filter_covers(request, covers)

    context = {
        'item_name': 'cover',
        'plural_suffix': 's',
        'heading': heading,
        'starts_with': starts_with,
        'filter_form': filter.form,
        'result_disclaimer': 'A click on the cover leads to the large cover '
                             'view, a click on the issue name to the issue '
                             'data, or one can replace the cover directly.',
        'RANDOM_IMAGE': 2,
    }
    table = CoverToReplaceTable(covers, template_name=TW_SORT_GRID_TEMPLATE)
    return generic_sortable_list(request, covers, table,
                                 'gcd/status/covers_to_replace.html',
                                 context, COVERS_PER_GALLERY_PAGE)


def daily_covers(request, show_date=None, user=False):
    """
    Produce a page displaying the covers uploaded on a given day.
    """
    url_reverse = '%scovers_by_date' % ('my_' if user else '')
    requested_date, show_date = _handle_date_picker(request,
                                                    url_reverse,
                                                    show_date=show_date)
    if show_date is False:
        return requested_date

    date_before = requested_date + timedelta(-1)
    if requested_date < date.today():
        date_after = requested_date + timedelta(1)
    else:
        date_after = None

    covers = Cover.objects.filter(last_upload__range=(
                                  datetime.combine(requested_date, time.min),
                                  datetime.combine(requested_date, time.max)),
                                  deleted=False)
    if user and request.user.is_authenticated:
        revisions = CoverRevision.objects.filter(
          changeset__comments__created__range=(datetime.combine(requested_date,
                                                                time.min),
                                               datetime.combine(requested_date,
                                                                time.max)),
          changeset__indexer=request.user, changeset__comments__new_state=5)
        covers = covers.filter(revisions__in=revisions)

    covers = covers.order_by("issue__series__publisher__name",
                             "issue__series__sort_name",
                             "issue__series__year_began",
                             "issue__sort_code")

    filter, covers = filter_covers(request, covers)

    if request.user.is_authenticated and request.user.indexer.imps > 0:
        link_name = 'all uploaded covers' if user else 'my uploaded covers'
        other_url = urlresolvers.reverse(
          '%scovers_by_date' % ('my_' if user is False else ''),
          kwargs={'show_date': requested_date})

        result_disclaimer = mark_safe('Switch to <a href="%s">%s</a>.' % (
          other_url, link_name))
    else:
        result_disclaimer = ''

    if date_after is not None:
        choose_url_after = urlresolvers.reverse(
          '%scovers_by_date' % ('my_' if user else ''),
          kwargs={'show_date': date_after})
    else:
        choose_url_after = ""

    context = {
        'item_name': 'cover',
        'plural_suffix': 's',
        'publisher': publisher,
        'heading': 'uploaded on %s' % show_date,
        'years': range(date.today().year, 2003, -1),
        'daily': True,
        'choose_url_before': urlresolvers.reverse(
          '%scovers_by_date' % ('my_' if user else ''),
          kwargs={'show_date': date_before}),
        'choose_url_after': choose_url_after,
        'choose_date': True,
        'result_disclaimer': result_disclaimer,
        'filter_form': filter.form,
    }

    template = 'gcd/search/tw_list_sortable.html'
    table = CoverIssuePublisherEditTable(
      covers,
      template_name=TW_SORT_GRID_TEMPLATE,
      order_by=('publisher'))
    return generic_sortable_list(request, covers, table, template,
                                 context, 50)


def _get_daily_revisions(model, args, model_name, change_type=None,
                         user=None):
    anon = User.objects.get(username=settings.ANON_USER_NAME)
    if change_type is None:
        change_type = model_name
    revisions = model.objects.filter(
      changeset__change_type=CTYPES[change_type], **args)\
        .exclude(changeset__indexer=anon).values_list(model_name,
                                                      flat=True)
    if user is None:
        return revisions
    else:
        return revisions.filter(changeset__indexer=user)


def daily_changes(request, show_date=None, user=False):
    """
    Produce a page displaying the changes on a given day.
    """

    url_reverse = '%schanges_by_date' % ('my_' if user else '')
    requested_date, show_date = _handle_date_picker(request,
                                                    url_reverse,
                                                    show_date=show_date)
    if show_date is False:
        return requested_date

    date_before = requested_date + timedelta(-1)
    if requested_date < date.today():
        date_after = requested_date + timedelta(1)
    else:
        date_after = None

    args = {'changeset__modified__range':
            (datetime.combine(requested_date, time.min),
             datetime.combine(requested_date, time.max)),
            'deleted': False,
            'changeset__state': states.APPROVED}

    if user and request.user.is_authenticated:
        user = request.user
    else:
        user = None

    data = []
    # TODO what about awards, memberships, etc. Display separately,
    # or display the affected creator for such changes as well.
    creator_revisions = list(_get_daily_revisions(CreatorRevision, args,
                                                  'creator', user=user))
    creators = Creator.objects.filter(id__in=creator_revisions).distinct()
    creators.object_name = 'Creators'
    data.append(creators)

    publisher_revisions = list(_get_daily_revisions(PublisherRevision, args,
                                                    'publisher', user=user))
    publishers = Publisher.objects.filter(id__in=publisher_revisions)\
                                  .distinct().select_related('country')
    publisher_table = DailyChangesPublisherTable(
      publishers, template_name=TW_SORT_TABLE_TEMPLATE, order_by=('name'))
    publisher_table.no_export = True
    publisher_table.count = publishers.count()
    publisher_table.object_name = 'Publishers'
    RequestConfig(request, paginate=False).configure(publisher_table)
    data.append(publisher_table)

    brand_group_revisions = list(_get_daily_revisions(BrandGroupRevision,
                                                      args, 'brand_group',
                                                      user=user))
    brand_groups = BrandGroup.objects.filter(id__in=brand_group_revisions)\
                             .distinct().select_related('parent__country')
    brand_groups.object_name = 'Brand Groups'
    data.append(brand_groups)

    brand_revisions = list(_get_daily_revisions(BrandRevision, args, 'brand',
                                                user=user))
    brands = Brand.objects.filter(id__in=brand_revisions).distinct()\
                          .prefetch_related('group__parent__country')
    brands.object_name = 'Brand Emblems'
    data.append(brands)

    ind_pub_revisions = list(_get_daily_revisions(IndiciaPublisherRevision,
                                                  args, 'indicia_publisher',
                                                  user=user))
    indicia_publishers = IndiciaPublisher.objects.filter(
      id__in=ind_pub_revisions).distinct()\
                               .select_related('parent__country')
    indicia_publishers.object_name = 'Indicia Publishers'
    data.append(indicia_publishers)

    series_revisions = list(_get_daily_revisions(SeriesRevision, args,
                                                 'series', user=user))
    series = Series.objects.filter(id__in=series_revisions).distinct()\
                   .select_related('publisher', 'country',
                                   'first_issue', 'last_issue')
    series_table = DailyChangesSeriesTable(
      series, template_name=TW_SORT_TABLE_TEMPLATE, order_by=('name'))
    series_table.no_export = True
    series_table.count = series.count()
    series_table.object_name = 'Series'
    RequestConfig(request, paginate=False).configure(series_table)
    data.append(series_table)

    series_bond_revisions = list(_get_daily_revisions(SeriesBondRevision,
                                                      args, 'series_bond',
                                                      user=user))
    series_bonds = SeriesBond.objects.filter(id__in=series_bond_revisions)\
                             .distinct().select_related('origin', 'target')
    series_bonds.object_name = 'Series Bonds'
    data.append(series_bonds)

    feature_revisions = list(_get_daily_revisions(FeatureRevision, args,
                                                  'feature', user=user))
    features = Feature.objects.filter(id__in=feature_revisions).distinct()\
                      .select_related('language',)
    feature_table = DailyChangesFeatureTable(
      features, template_name=TW_SORT_TABLE_TEMPLATE, order_by=('name'))
    feature_table.no_export = True
    feature_table.count = features.count()
    feature_table.object_name = 'Features'
    RequestConfig(request, paginate=False).configure(feature_table)
    data.append(feature_table)

    character_revisions = list(_get_daily_revisions(CharacterRevision, args,
                                                    'character', user=user))
    characters = Character.objects.filter(id__in=character_revisions)\
                          .distinct().select_related('language',)
    character_table = DailyChangesCharacterTable(
      characters, template_name=TW_SORT_TABLE_TEMPLATE, order_by=('name'))
    character_table.no_export = True
    character_table.count = characters.count()
    character_table.object_name = 'Characters'
    RequestConfig(request, paginate=False).configure(character_table)
    data.append(character_table)

    group_revisions = list(_get_daily_revisions(GroupRevision, args,
                                                'group', user=user))
    groups = Group.objects.filter(id__in=group_revisions).distinct()\
                          .select_related('language',)
    group_table = DailyChangesCharacterTable(
      groups, template_name=TW_SORT_TABLE_TEMPLATE, order_by=('name'),
      group=True)
    group_table.no_export = True
    group_table.count = groups.count()
    group_table.object_name = 'Groups'
    RequestConfig(request, paginate=False).configure(group_table)
    data.append(group_table)

    issue_revisions = list(_get_daily_revisions(IssueRevision, args, 'issue',
                                                user=user))
    issue_revisions.extend(list(_get_daily_revisions(IssueRevision, args,
                                                     'issue', 'variant_add',
                                                     user=user)))
    issues = Issue.objects.filter(id__in=issue_revisions).distinct()\
                  .select_related('series__publisher', 'series__country')
    issue_table = DailyChangesIssueTable(
      issues, template_name=TW_SORT_TABLE_TEMPLATE)
    issue_table.no_export = True
    issue_table.count = issues.count()
    issue_table.object_name = 'Issues'
    RequestConfig(request, paginate=False).configure(issue_table)
    data.append(issue_table)

    images = []
    image_revisions = _get_daily_revisions(ImageRevision, args, 'image',
                                           user=user)

    brand_revisions = list(image_revisions.filter(type__name='BrandScan'))
    brand_images = Brand.objects.filter(
      image_resources__id__in=brand_revisions).distinct()
    if brand_images:
        images.append((brand_images, '', 'Brand emblem', 'brand'))

    indicia_revisions = list(image_revisions.filter(type__name='IndiciaScan'))
    indicia_issues = Issue.objects.filter(
      image_resources__id__in=indicia_revisions)
    if indicia_issues:
        images.append((indicia_issues, 'image/', 'Indicia Scan', 'issue'))

    soo_revisions = list(image_revisions.filter(type__name='SoOScan'))
    soo_issues = Issue.objects.filter(image_resources__id__in=soo_revisions)
    if soo_issues:
        images.append((soo_issues, 'image/', 'Statement of ownership',
                       'issue'))
    if date_after is not None:
        choose_url_after = urlresolvers.reverse(
          '%schanges_by_date' % ('my_' if user else ''),
          kwargs={'show_date': date_after})
    else:
        choose_url_after = ""

    return render(
      request, 'gcd/status/daily_changes.html',
      {
        'date': show_date,
        'years': range(date.today().year, 2009, -1),
        'daily': True,
        'choose_url_before': urlresolvers.reverse(
          '%schanges_by_date' % ('my_' if user else ''),
          kwargs={'show_date': date_before}),
        'choose_url_after': choose_url_after,
        'other_url': urlresolvers.reverse(
          '%schanges_by_date' % ('my_' if user is None else ''),
          kwargs={'show_date': requested_date}),
        'creators': creators,
        'publisher_table': publisher_table,
        'brand_groups': brand_groups,
        'brands': brands,
        'indicia_publishers': indicia_publishers,
        'series_table': series_table,
        'series_bonds': series_bonds,
        'feature_table': feature_table,
        'character_table': character_table,
        'group_table': group_table,
        'issue_table': issue_table,
        'all_images': images,
        'data': data
      })


def _other_site_link(request, list_name):
    """Return the box that opens the same list on the other site."""
    if settings.MYCOMICS:
        site, color = 'www.comics.org', 'bg-gcd'
    else:
        site, color = 'my.comics.org', 'bg-my-comics'
    return format_html(
      '<div class="{} mt-1 ml-1 font-bold px-2 py-1 text-center rounded">'
      '<a class="text-white visited:text-white" href="https://{}{}">'
      '{} at {}</a></div>', color, site, request.path, list_name, site)


def _select_on_sale_issues(request, context):
    """
    On my.comics.org a logged in user checks the issues of the list to add
    them to a collection.
    """
    if not (settings.MYCOMICS and request.user.is_authenticated):
        return
    data = {'issue': True,
            'allowed_selects': ['issue'],
            'return': 'add_selected_issues_to_collection'}
    context.update({'select_key': store_select_data(request, None, data),
                    'select_target': 'issue',
                    'multiple_selects': True,
                    'all_pre_selected': True})


def do_on_sale_weekly(request, year=None, week=None):
    """
    Produce a page displaying the comics on-sale in a given week.
    """
    try:
        if 'week' in request.GET:
            year = int(request.GET['year'])
            week = int(request.GET['week'])
            # Do a redirect, otherwise pagination links point to today
            return HttpResponseRedirect(
              urlresolvers.reverse('on_sale_weekly',
                                   kwargs={'year': year,
                                           'week': week})), None
        if year:
            year = int(year)
        if week:
            week = int(week)
    except ValueError:
        year = None

    if year is None:
        year, week = date.today().isocalendar()[0:2]
    from apps.gcd.models.issue import issues_for_iso_week
    issues_on_sale, monday, sunday = issues_for_iso_week(int(year), int(week))
    previous_week = (monday - timedelta(weeks=1)).isocalendar()[0:2]
    if monday + timedelta(weeks=1) <= date.today():
        next_week = (monday + timedelta(weeks=1)).isocalendar()[0:2]
    else:
        next_week = None
    dates = "%s to %s" % (monday.isoformat(), sunday.isoformat())
    heading = "on-sale in week %s/%s from %s" % (week, year, dates)
    query_val = {'target': 'issue',
                 'method': 'icontains'}
    query_val['start_date'] = monday.isoformat()
    query_val['end_date'] = sunday.isoformat()
    query_val['use_on_sale_date'] = True
    choose_url = urlresolvers.reverse("on_sale_this_week")
    choose_url_before = urlresolvers.reverse("on_sale_weekly",
                                             kwargs={
                                               'year': previous_week[0],
                                               'week': previous_week[1]})
    if next_week:
        choose_url_after = urlresolvers.reverse("on_sale_weekly",
                                                kwargs={
                                                  'year': next_week[0],
                                                  'week': next_week[1]})
    else:
        choose_url_after = ""

    cross_link = urlresolvers.reverse("on_sale_monthly",
                                      kwargs={'year': monday.year,
                                              'month': monday.month})

    vars = {
        'items': issues_on_sale,
        'heading': heading,
        'choose_week': True,
        'choose_url': choose_url,
        'choose_url_after': choose_url_after,
        'choose_url_before': choose_url_before,
        'query_string': urlencode(query_val),
        'cross_link': cross_link,
    }
    return issues_on_sale, vars


def on_sale_weekly(request, year=None, week=None, variant=True):
    issues_on_sale, context = do_on_sale_weekly(request, year, week)
    if context is None:
        # MYCOMICS
        return issues_on_sale

    issues_on_sale = issues_on_sale.annotate(
      longest_story_id=Subquery(Story.objects.filter(
                                issue_id=OuterRef('pk'),
                                type_id=19, deleted=False)
                                .values('pk')
                                .order_by('-page_count',
                                          'sequence_number')[:1]))

    if not variant:
        issues_on_sale = issues_on_sale.filter(variant_of=None)
    filter, issues_on_sale = filter_issues(request, issues_on_sale)
    table = CoverIssueStoryPublisherTable(issues_on_sale,
                                          template_name=TW_SORT_TABLE_TEMPLATE,
                                          order_by=('issues'))

    if variant:
        if year:
            switch_url = urlresolvers.reverse("on_sale_weekly_no_variant",
                                              kwargs={'year': year,
                                                      'week': week})
        else:
            switch_url = urlresolvers.reverse("on_sale_this_week_no_variant")
        switch_name = 'Show Without Variants'
    else:
        if year:
            switch_url = urlresolvers.reverse("on_sale_weekly",
                                              kwargs={'year': year,
                                                      'week': week})
        else:
            switch_url = urlresolvers.reverse("on_sale_this_week")
        switch_name = 'Show With Variants'

    switch_link = '<div class="flex"><div class="mt-1 flex-1"><a href="%s">' \
                  '<button class="btn btn-blue">%s</button></a></div>' % (
                    switch_url, switch_name)
    cross_link = '<div class="mt-1"><a href="%s">' \
                 '<button class="btn btn-blue">Switch to Monthly</button>' \
                 '</a></div>%s</div>' % (
                   context['cross_link'],
                   _other_site_link(request, 'Weekly on-sale list'))
    context['result_disclaimer'] = mark_safe(switch_link + cross_link)
    context['item_name'] = 'issue'
    context['plural_suffix'] = 's'
    context['filter_form'] = filter.form
    context['variant'] = variant
    _select_on_sale_issues(request, context)
    return generic_sortable_list(request, issues_on_sale, table,
                                 'gcd/search/tw_list_sortable.html',
                                 context, 50)


def do_on_sale_monthly(request, year=None, month=None):
    """
    Produce a page displaying the comics on-sale in a given month.
    """
    if year and 'month' not in request.GET:
        year = int(year)
        month = int(month)
    else:
        return_val, show_date = _handle_date_picker(request,
                                                    'on_sale_monthly',
                                                    monthly=True)
        if show_date is False:
            return return_val, None
        elif show_date is True:
            year = int(return_val[0])
            month = int(return_val[1])

    issues_on_sale = Issue.objects.filter(
      on_sale_date__gte='%d-%02d-50' % (year, month-1),
      on_sale_date__lte='%d-%02d-32' % (year, month))

    start_date = datetime(year, month, 1)
    heading = "on-sale in %s" % (start_date.strftime('%B %Y'))
    query_val = {'target': 'issue',
                 'method': 'icontains'}
    query_val['use_on_sale_date'] = True
    query_val['start_date'] = '%d-%02d-32' % (year, month-1)
    query_val['end_date'] = '%d-%02d-32' % (year, month)
    issues_on_sale = issues_on_sale.filter(deleted=False)
    date_before = start_date + timedelta(-1)
    date_after = start_date + timedelta(31)
    choose_url = urlresolvers.reverse("on_sale_monthly",
                                      kwargs={'year': year,
                                              'month': month})
    choose_url_before = urlresolvers.reverse("on_sale_monthly",
                                             kwargs={
                                               'year': date_before.year,
                                               'month': date_before.month})
    choose_url_after = urlresolvers.reverse("on_sale_monthly",
                                            kwargs={
                                              'year': date_after.year,
                                              'month': date_after.month})
    # Leave out the dates with a '?', as the publisher pages do for the
    # latest on-sale date: their year can be unknown or partial.
    oldest = Issue.objects.exclude(on_sale_date='') \
                          .exclude(on_sale_date__contains='?') \
                          .order_by('on_sale_date')[0]

    cross_link = urlresolvers.reverse("on_sale_weekly",
                                      kwargs={'year': start_date.year,
                                              'week': start_date.isocalendar()
                                                                .week+1})

    vars = {
        'items': issues_on_sale,
        'years': range(date.today().year,
                       int(oldest.on_sale_date[:4]) - 1,
                       -1),
        'heading': heading,
        'choose_url': choose_url,
        'choose_url_after': choose_url_after,
        'choose_url_before': choose_url_before,
        'choose_date': True,
        'query_string': urlencode(query_val),
        'date': start_date,
        'cross_link': cross_link,
    }
    return issues_on_sale, vars


def on_sale_monthly(request, year=None, month=None, variant=True):
    issues_on_sale, context = do_on_sale_monthly(request, year, month)
    if context is None:
        return issues_on_sale
    issues_on_sale = issues_on_sale.annotate(
      longest_story_id=Subquery(Story.objects.filter(
                                issue_id=OuterRef('pk'),
                                type_id=19, deleted=False)
                                .values('pk')
                                .order_by('-page_count',
                                          'sequence_number')[:1]))
    if not variant:
        issues_on_sale = issues_on_sale.filter(variant_of=None)
    filter, issues_on_sale = filter_issues(request, issues_on_sale)

    if variant:
        if year:
            switch_url = urlresolvers.reverse("on_sale_monthly_no_variant",
                                              kwargs={'year': year,
                                                      'month': month})
        else:
            switch_url = urlresolvers.reverse(
              "on_sale_this_month_no_variant")
        switch_name = 'Show Without Variants'
    else:
        if year:
            switch_url = urlresolvers.reverse("on_sale_monthly",
                                              kwargs={'year': year,
                                                      'month': month})
        else:
            switch_url = urlresolvers.reverse("on_sale_this_month")
        switch_name = 'Show With Variants'

    switch_link = '<div class="flex"><div class="mt-1 flex-1"><a href="%s">' \
                  '<button class="btn btn-blue">%s</button></a></div>' % (
                    switch_url, switch_name)
    cross_link = '<div class="mt-1"><a href="%s">' \
                 '<button class="btn btn-blue">Switch to Weekly</button>' \
                 '</a></div>%s</div>' % (
                   context['cross_link'],
                   _other_site_link(request, 'Monthly on-sale list'))

    context['result_disclaimer'] = mark_safe(switch_link + cross_link)
    context['item_name'] = 'issue'
    context['plural_suffix'] = 's'
    context['filter_form'] = filter.form
    context['variant'] = variant
    _select_on_sale_issues(request, context)
    table = CoverIssueStoryPublisherTable(issues_on_sale,
                                          template_name=TW_SORT_TABLE_TEMPLATE,
                                          order_by=('issues'))
    return generic_sortable_list(request, issues_on_sale, table,
                                 'gcd/search/tw_list_sortable.html',
                                 context, 50)


def int_stats_language(request):
    """
    Display the international stats by language
    """
    choices = [("series", "series"),
               ("issues", "issues"),
               ("variant issues", "variant issues"),
               ("issue indexes", "issues indexed"),
               ("covers", "covers"),
               ("stories", "stories")]
    return int_stats(request, Language, choices)


def int_stats_country(request):
    """
    Display the international stats by country
    """
    choices = [("publishers", "publishers"),
               ("indicia publishers", "indicia publishers"),
               ("series", "series"),
               ("issues", "issues"),
               ("variant issues", "variant issues"),
               ("issue indexes", "issues indexed"),
               ("covers", "covers"),
               ("stories", "stories")]
    return int_stats(request, Country, choices)


def int_stats(request, object_type, choices):
    """
    Display the international stats
    """
    f = get_generic_select_form(choices)
    if 'submit' in request.GET:
        form = f(request.GET)
        order_by = form.data['object_choice']
    else:
        form = f(initial={'object_choice': 'issue indexes'})
        order_by = 'issue indexes'

    objects = object_type.objects.filter(countstats__name=order_by) \
                                 .order_by('-countstats__count', 'name')
    object_name = (object_type.__name__).lower()
    stats = []
    for obj in objects:
        kwargs = {object_name: obj}
        stats.append((obj, CountStats.objects.filter(**kwargs)))

    return render(
      request, 'gcd/status/international_stats.html',
      {
        'stats': stats,
        'type': object_name,
        'form': form
      })


##############################################################################
# Find original stories, and their issues, with or without a reprint in a
# language.

# For example the stories of a series that never appeared in German:

#     stories = original_stories()
#     stories = in_scope(stories, series_id=12345)
#     stories = annotate_reprinted(stories, language='de')
#     stories_by_reprint(stories, reprinted=False)

# Only reprints recorded in the GCD count. Where reprint links are missing, a
# story counts as not reprinted although it was.
##############################################################################

def original_stories(country=None):
    """
    Comic stories, optionally only those published in series of the given
    country.

    Stories that are themselves a reprint are left out, so that a story and
    its reprints are listed once. A reprint that is only linked to its source
    issue stays in, as the link does not say which sequence it reprints.
    For example the sequences of a collection of issues that are not indexed.
    """
    is_a_reprint = Reprint.objects.filter(target=OuterRef('pk')).filter(
      origin__isnull=False)

    stories = Story.objects.filter(
        deleted=False,
        type_id=STORY_TYPES['comic story'],
        issue__deleted=False,
        issue__series__deleted=False,
    ).exclude(Exists(is_a_reprint))
    if country:
        stories = stories.filter(issue__series__country__code=country)
    return stories


def in_scope(stories, publisher_id=None, series_id=None, feature_id=None):
    """Restrict the stories to a publisher, a series and/or a feature."""
    if publisher_id:
        stories = stories.filter(issue__series__publisher_id=publisher_id)
    if series_id:
        stories = stories.filter(issue__series_id=series_id)
    if feature_id:
        feature_links = Story.feature_name.through.objects.filter(
            story_id=OuterRef('pk'),
            featurenamedetail__feature_id=feature_id)
        stories = stories.filter(Exists(feature_links))
    return stories


def reprinted_in(language, hops=1):
    """
    Condition for stories with a reprint in a series of the language.

    Only reprint links from the story itself count. With hops=1, a reprint
    of a reprint counts as well, for example a US story reprinted in a
    US collection, with the German edition linked to the collection.
    """
    in_language = {'target_issue__deleted': False,
                   'target_issue__series__language__code': language}

    condition = Q()
    for hop in range(hops + 1):
        path = 'target__to_all_reprints__' * hop
        reprints = Reprint.objects.filter(
            origin=OuterRef('pk'),
            **{path + lookup: value for lookup, value in in_language.items()})
        condition |= Q(Exists(reprints))
    return condition


def annotate_reprinted(stories, language, hops=1):
    """Add ``reprinted``: whether the story has a reprint in the language."""
    return stories.annotate(reprinted=ExpressionWrapper(
        reprinted_in(language, hops), output_field=BooleanField()))


def stories_by_reprint(stories, reprinted=False):
    """
    The stories with, or without, a reprint, in publication order.

    ``stories`` needs the ``reprinted`` annotation.
    """
    return stories.filter(reprinted=reprinted).select_related(
        'issue__series__publisher').order_by(
        'issue__series__sort_name', 'issue__series__year_began',
        'issue__series_id', 'issue__sort_code', 'sequence_number')


def issue_counts(stories, reprinted=False, partial=False):
    """
    The issues all of whose stories have, or have not, a reprint, in
    publication order.

    With ``partial``, also the issues where only some of the stories do.
    Each row has the number of ``stories`` of the issue in question and
    how many of them ``match``.

    ``stories`` needs the ``reprinted`` annotation.
    """
    issues = stories.values(
        'issue_id', 'issue__series__publisher__name', 'issue__series__name',
        'issue__series__year_began', 'issue__number',
    ).annotate(
        stories=Count('id'),
        match=Count('id', filter=Q(reprinted=reprinted)),
    ).filter(match__gt=0)
    if not partial:
        issues = issues.filter(match=F('stories'))
    return issues.order_by(
        'issue__series__sort_name', 'issue__series__year_began',
        'issue__series_id', 'issue__sort_code')


def issues_by_reprint(stories, reprinted=False, partial=False):
    """
    Like ``issue_counts``, but as an ``Issue`` queryset, without the
    counts, for the issue tables.
    """
    def stories_of_issue(reprinted):
        return stories.filter(reprinted=reprinted, issue_id=OuterRef('pk'))

    issues = Issue.objects.filter(
        id__in=stories.values('issue_id'),
    ).filter(Exists(stories_of_issue(reprinted)))
    if not partial:
        issues = issues.exclude(Exists(stories_of_issue(not reprinted)))
    return issues


REPRINT_LISTS = {
    'sequences': 'sequences',
    'issues': 'issues with all sequences',
    'partial': 'issues with some sequences',
}

REPRINT_STATES = {
    'not_reprinted': 'not reprinted',
    'reprinted': 'reprinted',
}


def browser_languages(request):
    """The GCD languages from the browser's Accept-Language header,
    preferred first."""
    codes = []
    header = request.META.get('HTTP_ACCEPT_LANGUAGE', '')
    for tag, quality in parse_accept_lang_header(header):  # sorted by quality
        code = tag.split('-')[0]                            # 'de-at' -> 'de'
        if code != '*' and code not in codes:
            codes.append(code)
    languages = {language.code: language
                 for language in Language.objects.filter(code__in=codes)}
    return [languages[code] for code in codes if code in languages]


def _default_reprint_language(request, origin_language):
    """Use a user (if unique) or browser language (quality ranked) that is
    not the language of the series or feature."""
    if request.user.is_authenticated and hasattr(request.user, 'indexer'):
        user_languages = request.user.indexer.languages.exclude(
          code=origin_language.code)
        if user_languages.count() == 1:
            return user_languages.first()
    # Browsers send preferred languages in the Accept-Language header.
    languages = browser_languages(request)
    for language in languages:
        if language != origin_language:
            return language
    if len(languages) == 1:
        return languages[0]
    raise Http404


def _reprints_in_language_list(request, stories, scope, origin_language,
                               publisher, issues_selectable=False):
    """
    The original comic stories, or their issues, with or without a reprint
    in the language given by the ``language`` parameter.
    """
    if 'target_language' in request.GET:
        language = get_object_or_404(Language,
                                     code=request.GET['target_language'])
    else:
        language = _default_reprint_language(request, origin_language)

    list_type = request.GET.get('list', 'sequences')
    if list_type not in REPRINT_LISTS:
        list_type = 'sequences'
    if not issues_selectable and list_type != 'sequences':
        list_type = 'sequences'
    state = request.GET.get('status', 'not_reprinted')
    if state not in REPRINT_STATES:
        state = 'not_reprinted'
    reprinted = (state == 'reprinted')
    context = {
        'plural_suffix': 's',
    }
    if list_type == 'sequences':
        qualifier = ''
        context['item_name'] = 'sequence'
    else:
        qualifier = REPRINT_LISTS[list_type][len('issues '):] + ' '
        context['item_name'] = 'issue'
    selection_lists = REPRINT_LISTS.items()
    if not issues_selectable:
        selection_lists = list(REPRINT_LISTS.items())[:1]

    own_parameters = ('target_language', 'list', 'status', 'page')
    other_parameters = [(key, value) for key, values in request.GET.lists()
                        for value in values if key not in own_parameters]
    context['hidden_parameters'] = [('target_language', language.code),
                                    ('list', list_type),
                                    ('status', state)]
    context['result_disclaimer'] = render_to_string(
      'gcd/bits/reprints_in_language_options.html',
      {'target_language': language,
       'languages': Language.objects.order_by('name'),
       'list_type': list_type,
       'lists': selection_lists,
       'state': state,
       'states': REPRINT_STATES.items(),
       'other_parameters': other_parameters})

    if language:
        stories = annotate_reprinted(stories, language.code)
        context['heading'] = '%s %s%s in %s' % (scope, qualifier,
                                                REPRINT_STATES[state],
                                                language.name)

        if list_type == 'sequences':
            items = stories.filter(reprinted=reprinted)\
                           .select_related('issue__series__publisher')
            if publisher:
                filter, items = filter_sequences(request, items,
                                                 language_filter=False)
                # only comic stories are considered
                filter.form.fields.pop('story_type', None)
                context['filter_form'] = filter.form
            table = StoryTable(items, template_name=TW_SORT_TABLE_TEMPLATE,
                               order_by=('issue'))
        else:
            items = issues_by_reprint(stories, reprinted=reprinted,
                                      partial=(list_type == 'partial'))\
                                     .select_related('series__publisher')
            if publisher:
                filter, items = filter_issues(request, items,
                                              language_filter=False)
                context['filter_form'] = filter.form
            table = _table_issues_list_or_grid(request, items, context,
                                               publisher=publisher)

    else:
        context['heading'] = '%s %s%s: Select a target language' % (
          scope, qualifier, REPRINT_STATES[state])

        items = Issue.objects.none()
        table = _table_issues_list_or_grid(request, items, context,
                                           publisher=publisher)

    return generic_sortable_list(request, items, table,
                                 'gcd/search/tw_list_sortable.html', context)


def series_reprints_in_language(request, series_id):
    series = get_gcd_object(Series, series_id)
    stories = in_scope(original_stories(), series_id=series.id)
    return _reprints_in_language_list(request, stories,
                                      'of series %s' % series,
                                      series.language, publisher=False,
                                      issues_selectable=True)


def feature_reprints_in_language(request, feature_id):
    feature = get_gcd_object(Feature, feature_id)
    stories = in_scope(original_stories(), feature_id=feature.id)
    return _reprints_in_language_list(request, stories,
                                      'of feature %s' % feature,
                                      feature.language, publisher=True)


def story_arc(request, story_arc_id):
    """
    Display the details page for a Story Arc.
    """
    story_arc = get_gcd_object(StoryArc, story_arc_id)
    return show_story_arc(request, story_arc)


def show_story_arc(request, story_arc, preview=False):
    """
    Display the page of a story arc, with its stories and its reprints.
    """
    query = {'story__story_arc': story_arc,
             'story__deleted': False,
             'cover__isnull': False,
             'cover__deleted': False}

    cover_issues = Issue.objects.filter(Q(**query)).distinct()\
                                .select_related('series__publisher')
    if cover_issues:
        selected_issue = cover_issues[randint(0, cover_issues.count()-1)]
        image_tag = get_image_tag(cover=selected_issue.cover_set.first(),
                                  zoom_level=ZOOM_MEDIUM,
                                  alt_text='Random Cover from Story Arc')
    else:
        image_tag = ''
        selected_issue = None

    # the name of a story shows its type and its feature names: read them
    # with the two lists, not story by story
    stories, reprinted_stories = [
      arc_stories.select_related('type').prefetch_related('feature_name')
      for arc_stories in story_arc.stories()]

    context = {'story_arc': story_arc,
               'error_subject': '%s' % story_arc,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'arc_stories': stories,
               'arc_stories_reprinted': reprinted_stories,
               'preview': preview}
    return render(request, 'gcd/details/tw_story_arc.html', context)


def story_arc_creators(request, story_arc_id):
    """
    List the creators with a linked credit in the stories of a story arc.
    """
    story_arc = get_gcd_object(StoryArc, story_arc_id)
    creators = Creator.objects.filter(
      creator_names__storycredit__story__story_arc=story_arc,
      creator_names__storycredit__story__type__id__in=CORE_TYPES,
      creator_names__storycredit__deleted=False,
      creator_names__storycredit__credit_type__id__lt=6).distinct()
    creators = _annotate_creator_list(creators)

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'creator',
        'plural_suffix': 's',
        'heading': 'working on Story Arc %s' % (story_arc)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_creators_list_or_grid(request, creators, context,
                                         resolve_name='story_arc',
                                         object=story_arc)
    return generic_sortable_list(request, creators, table, template, context)


def story_arc_characters(request, story_arc_id):
    """
    List the characters appearing in the stories of a story arc, for its
    Character List page, as feature_characters does for a feature.
    """
    story_arc = get_gcd_object(StoryArc, story_arc_id)
    characters = Character.objects.filter(
      character_names__storycharacter__story__story_arc=story_arc,
      character_names__storycharacter__story__type__id__in=CORE_TYPES,
      character_names__storycharacter__story__deleted=False,
      character_names__storycharacter__deleted=False,
      deleted=False).distinct().select_related('language')
    # an order only for the paginator of the view, which warns on an
    # unordered list; the rows shown follow the sort columns of the table
    characters = characters.order_by('sort_name', 'id')

    characters = characters.annotate(issue_count=Count(
      'character_names__storycharacter__story__issue', distinct=True))
    characters = characters.annotate(first_appearance=Min(
      Case(When(character_names__storycharacter__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('character_names__storycharacter__story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'character',
        'plural_suffix': 's',
        'heading': 'in story arc %s' % (story_arc)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = StoryArcCharacterTable(characters,
                                   attrs={'class': 'sortable_listing'},
                                   story_arc=story_arc,
                                   template_name=TW_SORT_TABLE_TEMPLATE,
                                   order_by=('name'))
    return generic_sortable_list(request, characters, table, template, context)


def story_arc_relation(request, story_arc_relation_id):
    story_arc_relation = get_object_or_404(StoryArcRelation,
                                           id=story_arc_relation_id)
    return show_story_arc_relation(request, story_arc_relation)


def show_story_arc_relation(request, story_arc_relation, preview=False):
    vars = {'story_arc_relation': story_arc_relation,
            'error_subject': story_arc_relation,
            'preview': preview}
    return render(request, 'gcd/details/tw_story_arc_relation.html', vars)


def feature(request, feature_id):
    """
    Display the details page for a Feature.
    """
    feature = get_gcd_object(Feature, feature_id)
    return show_feature(request, feature)


def show_feature(request, feature, preview=False):
    logos = feature.active_logos().annotate(
      issue_count=Count('story__issue',
                        filter=Q(story__issue__deleted=False,
                                 story__feature_name__feature=feature),
                        distinct=True))

    table = FeatureLogoTable(logos,
                             template_name=TW_SORT_TABLE_TEMPLATE,
                             order_by=('year_began'),
                             feature_id=feature.id)
    table.no_export = True
    table.not_sticky = True

    issues = Issue.objects.filter(story__feature_name__feature=feature,
                                  story__type__id=6,
                                  story__credits__deleted=False,
                                  cover__isnull=False,
                                  cover__deleted=False).distinct()

    if issues:
        selected_issue = issues[randint(0, issues.count()-1)]
        image_tag = get_image_tag(cover=selected_issue.cover_set.first(),
                                  zoom_level=ZOOM_MEDIUM,
                                  alt_text='Random Cover from Feature')
    else:
        image_tag = ''
        selected_issue = None

    context = {'feature': feature,
               'additional_names': feature.active_names()
                                          .filter(is_official_name=False),
               'table': table,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'error_subject': '%s' % feature,
               'preview': preview}
    return generic_sortable_list(request, logos, table,
                                 'gcd/details/tw_feature.html', context)


def feature_genres(request, feature_id):
    feature_name = get_gcd_object(FeatureNameDetail, feature_id)
    genres = feature_name.feature.genre
    return HttpResponse(genres,
                        content_type='text/plain')


def feature_sequences(request, feature_id, country=None):
    feature = get_gcd_object(Feature, feature_id)
    stories = Story.objects.filter(feature_name__feature=feature,
                                   deleted=False).distinct()\
                           .select_related('issue__series__publisher')
    if country:
        country = get_object_or_404(Country, code=country)
        stories = stories.filter(issue__series__country=country)
    heading = 'for feature %s' % (feature)

    filter, stories = filter_sequences(request, stories, language_filter=False)

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'sequence',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = StoryTable(stories,
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('issue'))
    return generic_sortable_list(request, stories, table, template, context)


def feature_issues(request, feature_id, to_be_migrated=False):
    feature = get_gcd_object(Feature, feature_id)
    heading = 'for feature %s' % (feature)

    story_types = process_story_type_filter_from_request(request)

    if to_be_migrated:
        name = feature.name
        # the story types on any sequence of the issue: an issue with
        # any sequence of these types, as the Story Type filter of
        # IssueFilter gave these two lists before
        issues = _issues_of_stories(Story.objects.filter(
          feature__icontains=name, issue__deleted=False,
          issue__story__type__id__in=story_types))
        result_disclaimer = ''
        heading = 'to be migrated for feature %s' % (feature)
    elif feature.feature_type.id == 1:
        issues = _issues_of_stories(Story.objects.filter(
          feature_name__feature=feature, type__id__in=story_types,
          deleted=False))
        result_disclaimer = FEATURE_MIGRATE_DISCLAIMER
    else:
        # as above: the story types on any sequence of the issue
        issues = _issues_of_stories(Story.objects.filter(
          feature_name__feature=feature, deleted=False,
          issue__story__type__id__in=story_types))
        result_disclaimer = FEATURE_MIGRATE_DISCLAIMER

    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def feature_name_issues(request, feature_name_id, universe_id=None):
    """
    Show the issues with a sequence that has this name of a feature;
    the page of /feature_name/<id>/issues/, linked from the names on
    the page of the feature.

    As in feature_issues, the chosen story types, by default the core
    types, depend on the type of the feature. For a feature of type 1
    (a story) they are asked of the sequence of the name. The other
    types (letter column, ad, in-house column) are only on letters
    pages, ads and in-house columns, never of a core type: so the story
    types are asked of any sequence of the issue, and the list of each
    name holds the issues that the list of the feature shows for it.

    The ids of the issues are read once from the sequences
    (_issues_of_stories), with the name, the type and deleted in one
    filter() call; the table sorts these ids and
    reads the rows of its page by them (read_page_rows), and the count
    is the one of the filter (known_count). The table stays a plain
    list without the Publisher column or the grid.
    """
    feature_name = get_gcd_object(FeatureNameDetail, feature_name_id)
    feature = feature_name.feature
    heading = 'for name %s of feature %s' % (feature_name.name, feature)

    story_types = process_story_type_filter_from_request(request)

    if feature.feature_type_id == 1:
        issues = _issues_of_stories(Story.objects.filter(
          feature_name=feature_name, type__id__in=story_types,
          deleted=False))
        result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER
    else:
        # as feature_issues: the story types on any sequence of the issue
        issues = _issues_of_stories(Story.objects.filter(
          feature_name=feature_name, deleted=False,
          issue__story__type__id__in=story_types))
        result_disclaimer = FEATURE_MIGRATE_DISCLAIMER

    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = IssueTable(_prefetch_issue_rows(issues),
                       read_page_rows=partial(_read_issue_rows,
                                              covers=False),
                       attrs={'class': 'sortable_listing'},
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def feature_overview(request, feature_id):
    feature = get_gcd_object(Feature, feature_id)

    if feature.feature_type.id == 1:
        issues = Issue.objects.filter(story__feature_name__feature=feature,
                                      story__type__id=19,
                                      story__deleted=False).distinct()\
                              .select_related('series__publisher')
        issues = issues.annotate(
          longest_story_id=Subquery(Story.objects.filter(
                                    feature_name__feature=feature,
                                    issue_id=OuterRef('pk'),
                                    type_id=19, deleted=False)
                                    .values('pk')
                                    .order_by('-page_count')[:1]))
        result_disclaimer = OVERVIEW_DISCLAIMER
    else:
        issues = Issue.objects.none()
        result_disclaimer = 'not supported for this feature type'

    filter, issues = filter_issues(request, issues, language_filter=False)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'publisher': True,
        'filter_form': filter.form,
        'heading': 'overview for feature %s' % (feature)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CoverIssueStoryTable(issues,
                                 attrs={'class': 'sortable_listing'},
                                 template_name=TW_SORT_TABLE_TEMPLATE,
                                 order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context, 50)


def feature_characters(request, feature_id):
    feature = get_gcd_object(Feature, feature_id)
    characters = Character.objects.filter(
      character_names__storycharacter__story__feature_name__feature=feature,
      character_names__storycharacter__story__type__id__in=CORE_TYPES,
      character_names__storycharacter__deleted=False,
      deleted=False).distinct()

    characters = characters.annotate(issue_count=Count(
      'character_names__storycharacter__story__issue', distinct=True))
    characters = characters.annotate(first_appearance=Min(
      Case(When(character_names__storycharacter__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('character_names__storycharacter__story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'character',
        'plural_suffix': 's',
        'heading': 'in feature %s' % (feature)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = FeatureCharacterTable(characters,
                                  attrs={'class': 'sortable_listing'},
                                  feature=feature,
                                  template_name=TW_SORT_TABLE_TEMPLATE,
                                  order_by=('name'))
    return generic_sortable_list(request, characters, table, template, context)


def feature_creators(request, feature_id, creator_names=False):
    # list of creators that worked on feature feature_id
    feature = get_gcd_object(Feature, feature_id)
    if creator_names:
        creators = CreatorNameDetail.objects.all()
        if feature.feature_type.id == 1:
            creators = creators.filter(
              storycredit__story__feature_name__feature=feature,
              storycredit__story__type__id__in=CORE_TYPES,
              storycredit__deleted=False,
              storycredit__credit_type__id__lt=6)\
              .distinct().select_related('creator')
            result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER
        else:
            creators = creators.filter(
              storycredit__story__feature_name__feature=feature,
              storycredit__deleted=False,
              storycredit__credit_type__id__lt=6)\
              .distinct().select_related('creator')
            result_disclaimer = MIGRATE_DISCLAIMER
        creators = _annotate_creator_name_detail_list(creators)
    else:
        creators = Creator.objects.all()
        if feature.feature_type.id == 1:
            creators = creators.filter(
              creator_names__storycredit__story__feature_name__feature=feature,
              creator_names__storycredit__story__type__id__in=CORE_TYPES,
              creator_names__storycredit__deleted=False,
              creator_names__storycredit__credit_type__id__lt=6).distinct()
            result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER
        else:
            creators = creators.filter(
              creator_names__storycredit__story__feature_name__feature=feature,
              creator_names__storycredit__deleted=False,
              creator_names__storycredit__credit_type__id__lt=6).distinct()
            result_disclaimer = MIGRATE_DISCLAIMER
        creators = _annotate_creator_list(creators)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'creator',
        'plural_suffix': 's',
        'heading': 'working on Feature %s' % (feature)
    }
    template = 'gcd/search/tw_list_sortable.html'
    if creator_names:
        table = GenericCreatorNameTable(creators,
                                        resolve_name='feature',
                                        object=feature,
                                        template_name=TW_SORT_TABLE_TEMPLATE,
                                        order_by=('name'))
    else:
        table = _table_creators_list_or_grid(request, creators, context,
                                             resolve_name='feature',
                                             object=feature)
    return generic_sortable_list(request, creators, table, template, context)


def feature_covers(request, feature_id):
    feature = get_gcd_object(Feature, feature_id)
    issues = Issue.objects.filter(story__feature_name__feature=feature,
                                  story__type__id=6,
                                  story__deleted=False).distinct()\
                          .select_related('series__publisher')

    heading = 'with feature %s' % feature

    filter, issues = filter_issues(request, issues, language_filter=False)

    context = {
        'result_disclaimer': COVER_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER,
        'item_name': 'cover',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CoverIssuePublisherTable(issues,
                                     attrs={'class': 'sortable_listing'},
                                     template_name=TW_SORT_TABLE_TEMPLATE,
                                     order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


def feature_logo(request, feature_logo_id):
    """
    Display the details page for a Feature.
    """
    feature_logo = get_gcd_object(FeatureLogo,
                                  object_id=feature_logo_id,
                                  model_name='feature_logo')
    return show_feature_logo(request, feature_logo)


def show_feature_logo(request, feature_logo, preview=False):
    vars = {'feature_logo': feature_logo,
            'error_subject': '%s' % feature_logo,
            'preview': preview}
    return render(request, 'gcd/details/tw_feature_logo.html', vars)


def feature_logo_sequences(request, feature_logo_id, country=None):
    feature_logo = get_gcd_object(FeatureLogo, feature_logo_id)
    stories = Story.objects.filter(feature_logo=feature_logo,
                                   deleted=False).distinct()\
                           .select_related('issue__series__publisher')
    if country:
        country = get_object_or_404(Country, code=country)
        stories = stories.filter(issue__series__country=country)
    heading = 'for feature logo %s' % (feature_logo)

    filter, stories = filter_sequences(request, stories, language_filter=False)

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'sequence',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = StoryTable(stories,
                       attrs={'class': 'sortable_listing'},
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('issue'))
    return generic_sortable_list(request, stories, table, template, context)


def feature_logo_issues(request, feature_logo_id):
    feature_logo = get_gcd_object(FeatureLogo, feature_logo_id)

    if feature_logo.feature_name.all()[0].feature.feature_type.id == 1:
        issues = Issue.objects.filter(story__feature_logo=feature_logo,
                                      story__type__id__in=CORE_TYPES,
                                      story__deleted=False).distinct()\
                              .select_related('series__publisher')
        result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER
    else:
        issues = Issue.objects.filter(story__feature_logo=feature_logo,
                                      story__deleted=False).distinct()\
                              .select_related('series__publisher')
        result_disclaimer = MIGRATE_DISCLAIMER

    filter, issues = filter_issues(request, issues, language_filter=False)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'filter_form': filter.form,
        'heading': 'for feature logo %s' % (feature_logo)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def feature_logo_feature_issues(request, feature_logo_id, feature_id):
    feature_logo = get_gcd_object(FeatureLogo, feature_logo_id)
    feature = get_gcd_object(Feature, feature_id)

    if feature.feature_type.id == 1:
        issues = Issue.objects.filter(story__feature_logo=feature_logo,
                                      story__feature_name__feature=feature,
                                      story__type__id__in=CORE_TYPES,
                                      story__deleted=False).distinct()\
                              .select_related('series__publisher')
        result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER
    else:
        issues = Issue.objects.filter(story__feature_logo=feature_logo,
                                      story__feature_name__feature=feature,
                                      story__deleted=False).distinct()\
                              .select_related('series__publisher')
        result_disclaimer = MIGRATE_DISCLAIMER

    filter, issues = filter_issues(request, issues, language_filter=False)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'filter_form': filter.form,
        'heading': 'for feature logo %s and feature %s' % (feature_logo,
                                                           feature)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def feature_relation(request, feature_relation_id):
    feature_relation = get_object_or_404(FeatureRelation,
                                         id=feature_relation_id)
    return show_feature_relation(request, feature_relation)


def show_feature_relation(request, feature_relation, preview=False):
    vars = {'feature_relation': feature_relation,
            'error_subject': feature_relation,
            'preview': preview}
    return render(request, 'gcd/details/tw_feature_relation.html', vars)


def multiverse(request, multiverse_id):
    """
    Display the details page for a Universe.
    """
    multiverse = get_gcd_object(Multiverse, multiverse_id)
    return show_multiverse(request, multiverse)


def show_multiverse(request, multiverse, preview=False):
    vars = {'multiverse': multiverse,
            'error_subject': '%s' % multiverse,
            'preview': preview}
    return render(request, 'gcd/details/tw_multiverse.html', vars)


def universe(request, universe_id):
    """
    Display the details page for a Universe.
    """
    universe = get_gcd_object(Universe, universe_id)
    return show_universe(request, universe)


def show_universe(request, universe, preview=False):
    vars = {'universe': universe,
            'error_subject': '%s' % universe,
            'preview': preview}
    return render(request, 'gcd/details/tw_universe.html', vars)


def universe_sequences(request, universe_id):
    universe = get_gcd_object(Universe, universe_id)
    heading = 'in universe %s' % (universe)

    stories = Story.objects.filter(universe=universe, deleted=False)\
                   .distinct().select_related('issue__series__publisher')

    filter, stories = filter_sequences(request, stories)

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'sequence',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form,
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = StoryTable(stories,
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    return generic_sortable_list(request, stories, table, template, context)


def universe_issues(request, universe_id):
    universe = get_gcd_object(Universe, universe_id)
    heading = 'in universe %s' % (universe)

    issues = Issue.objects.filter(
      story__universe=universe,
      story__deleted=False,
      deleted=False).distinct().select_related('series__publisher')

    filter, issues = filter_issues(request, issues, language_filter=False)

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form,
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = IssueTable(issues,
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


def universe_characters(request, universe_id):
    universe = get_gcd_object(Universe, universe_id)
    characters = Character.objects.filter(
      character_names__storycharacter__universe=universe,
      character_names__storycharacter__story__type__id__in=CORE_TYPES,
      character_names__storycharacter__deleted=False,
      deleted=False).distinct()

    characters = characters.annotate(issue_count=Count(
      'character_names__storycharacter__story__issue', distinct=True))
    characters = characters.annotate(first_appearance=Min(
      Case(When(character_names__storycharacter__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('character_names__storycharacter__story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'character',
        'plural_suffix': 's',
        'heading': 'from Universe %s' % (universe)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = UniverseCharacterTable(characters,
                                   universe=universe,
                                   template_name=TW_SORT_TABLE_TEMPLATE,
                                   order_by=('name'))
    return generic_sortable_list(request, characters, table, template, context)


def universe_groups(request, universe_id):
    universe = get_gcd_object(Universe, universe_id)
    groups = Group.objects.filter(
      group_names__storygroup__universe=universe,
      group_names__storygroup__story__type__id__in=CORE_TYPES,
      group_names__storygroup__deleted=False,
      deleted=False).distinct()

    groups = groups.annotate(issue_count=Count(
      'group_names__storygroup__story__issue', distinct=True))
    groups = groups.annotate(first_appearance=Min(
      Case(When(group_names__storygroup__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('group_names__storygroup__story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'group',
        'plural_suffix': 's',
        'heading': 'from Universe %s' % (universe)
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = UniverseGroupTable(groups,
                               universe=universe,
                               template_name=TW_SORT_TABLE_TEMPLATE,
                               order_by=('name'))
    return generic_sortable_list(request, groups, table, template, context)


def character(request, character_id):
    """
    Display the details page for a Character.
    """
    character = get_gcd_object(Character, character_id)
    return show_character(request, character)


def show_character(request, character, preview=False):
    if character.universe:
        universe_id = character.universe.id
        if character.active_generalisations():
            filter_character = character.active_generalisations().get()\
                                        .from_character
        else:
            filter_character = character
            universe_id = None
    else:
        filter_character = character
        universe_id = None

    query = {'story__appearing_characters__character__character':
             filter_character,
             'story__appearing_characters__deleted': False,
             'story__type__id': 6,
             'story__deleted': False,
             'cover__isnull': False,
             'cover__deleted': False}

    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')
    if universe_id:
        query['story__appearing_characters__universe_id'] = universe_id
    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')

    if issues:
        selected_issue = issues[randint(0, issues.count()-1)]
        image_tag = get_image_tag(cover=selected_issue.cover_set.first(),
                                  zoom_level=ZOOM_MEDIUM,
                                  alt_text='Random Cover from Character')
    else:
        image_tag = ''
        selected_issue = None

    context = {'character': character,
               'additional_names': character.active_names()
                                            .filter(is_official_name=False),
               'error_subject': '%s' % character,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'preview': preview}
    return render(request, 'gcd/details/tw_character.html', context)


def character_characters(request, character_id, universe_id=None):
    character = get_gcd_object(Character, character_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    query = {'character_names__storycharacter__story__'
             'appearing_characters__character__character':
             filter_character,
             'character_names__storycharacter__deleted': False,
             'character_names__storycharacter__story__type__id__in':
             CORE_TYPES}

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'character_names__storycharacter__story__appearing_characters__',
      'appearing together with %s with origin %s',
      'appearing together with %s',
      (character,))
    characters = Character.objects.filter(Q(**query))\
                          .exclude(id=filter_character.id).distinct()

    characters = characters.annotate(issue_count=Count(
      'character_names__storycharacter__story__issue', distinct=True))
    characters = characters.annotate(first_appearance=Min(
      Case(When(character_names__storycharacter__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('character_names__storycharacter__story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'character',
        'plural_suffix': 's',
        'heading': heading
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CharacterCharacterTable(characters,
                                    character=character,
                                    universe_id=link_universe_id,
                                    template_name=TW_SORT_TABLE_TEMPLATE,
                                    order_by=('name'))
    return generic_sortable_list(request, characters, table, template, context)


def character_groups(request, character_id, universe_id=None):
    character = get_gcd_object(Character, character_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    query = {'group_names__storycharacter__'
             'character__character':
             filter_character,
             'group_names__storycharacter__deleted': False,
             'group_names__storycharacter__story__type__id__in':
             CORE_TYPES}

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'group_names__storycharacter__story__appearing_characters__',
      'with appearances of %s with origin %s',
      'with appearances of %s',
      (character,))
    groups = Group.objects.filter(Q(**query)).distinct()

    groups = groups.annotate(issue_count=Count(
      'group_names__storycharacter__story__issue', distinct=True))
    groups = groups.annotate(first_appearance=Min(
      Case(When(group_names__storycharacter__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('group_names__storycharacter__story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'group',
        'plural_suffix': 's',
        'heading': heading
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CharacterGroupTable(groups,
                                character=character,
                                universe_id=link_universe_id,
                                template_name=TW_SORT_TABLE_TEMPLATE,
                                order_by=('name'))
    return generic_sortable_list(request, groups, table, template, context)


def character_features(request, character_id, universe_id=None):
    character = get_gcd_object(Character, character_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    query = {
        'story__appearing_characters__character__character':
            filter_character,
        'story__type__id__in': CORE_TYPES,
        'story__deleted': False,
        'deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_characters__',
      'with an appearance of %s with origin %s',
      'with an appearance of %s',
      (character,))

    features = Feature.objects.filter(**query).distinct()

    features = features.annotate(issue_count=Count(
      'story__issue', distinct=True))
    features = features.annotate(first_appearance=Min(
      Case(When(story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'feature',
        'plural_suffix': 's',
        'heading': heading
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CharacterFeatureTable(features,
                                  character=character,
                                  universe_id=link_universe_id,
                                  template_name=TW_SORT_TABLE_TEMPLATE,
                                  order_by=('name'))
    return generic_sortable_list(request, features, table, template, context)


def character_issues(request, character_id, layer=None, universe_id=None,
                     story_universe_id=None):
    character = get_gcd_object(Character, character_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    story_types = process_story_type_filter_from_request(request)

    query = {'appearing_characters__character__character':
             filter_character,
             'appearing_characters__deleted': False,
             'type__id__in': story_types,
             'deleted': False}

    story_universe_heading = ''
    universe_name = None
    characters = []
    if layer == -1 and character.active_specifications().exists():
        characters = list(character.active_specifications()
                          .values_list('to_character_id', flat=True))
    elif layer == 1 and character.active_generalisations().exists():
        characters = list(character.active_generalisations()
                          .values_list('from_character_id', flat=True))
    else:
        if universe_id:
            if universe_id == '-1':
                universe_name = WITHOUT_UNIVERSE_NAME
                query['appearing_characters__universe_id__isnull'] = True
            else:
                universe_obj = get_gcd_object(Universe, universe_id)
                universe_name = universe_obj.universe_name()
                query['appearing_characters__universe_id'] = universe_id
        if story_universe_id:
            if story_universe_id == '-1':
                query['universe__isnull'] = True
                story_universe_heading = (
                  ' appearing %s' % WITHOUT_UNIVERSE_NAME)
            else:
                story_universe_obj = get_gcd_object(Universe,
                                                    story_universe_id)
                story_universe_name = story_universe_obj.universe_name()
                query['universe__in'] = [story_universe_id,]
                story_universe_heading = (
                  ' appearing in %s' % story_universe_name)
    if characters:
        # the layers down and up: the issues of the character and of its
        # specifications or generalisations
        del query['appearing_characters__character__character']
        query['appearing_characters__character__character_id__in'] = [
          filter_character.id, *characters]
    issues = _issues_of_stories(Story.objects.filter(Q(**query)))

    result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + CHAR_MIGRATE_DISCLAIMER
    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    if link_universe_id:
        heading = 'for character %s with origin %s%s' % (
          character, universe_name, story_universe_heading)
    else:
        heading = 'for character %s%s' % (character, story_universe_heading)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def character_origin_universe(request, character_id, universe_id):
    """
    Display the Character Universe Origin Page showing links to various
    filtered views for a character when originating from a specific universe.
    """
    character = get_gcd_object(Character, character_id)

    cover_query = {
        'story__appearing_characters__character__character': character,
        'story__appearing_characters__deleted': False,
        'story__type__id': 6,
        'story__deleted': False,
        'cover__isnull': False,
        'cover__deleted': False}

    if universe_id == '-1':
        cover_query['story__appearing_characters__universe_id__isnull'] = True
        universe = None
        universe_name = WITHOUT_UNIVERSE_NAME.title()
    else:
        universe = get_gcd_object(Universe, universe_id)
        universe_name = universe.universe_name()
        cover_query['story__appearing_characters__universe_id'] = universe_id

    issues = Issue.objects.filter(Q(**cover_query)).distinct()\
                          .select_related('series__publisher')

    issues_count = issues.count()
    if issues_count:
        selected_issue = issues[randint(0, issues_count - 1)]
        image_tag = get_image_tag(
          cover=selected_issue.cover_set.first(),
          zoom_level=ZOOM_MEDIUM,
          alt_text='Random Cover from Character with origin Universe')
    else:
        image_tag = ''
        selected_issue = None

    context = {
        'character': character,
        'additional_names': character.active_names()
                                     .filter(is_official_name=False),
        'universe': universe,
        'universe_id': universe_id,
        'universe_name': universe_name,
        'image_tag': image_tag,
        'image_issue': selected_issue,
        'active_universe_appearances':
            character.active_universe_appearances_with_origin(universe),
        'error_subject': '%s - %s' % (character, universe_name)
    }
    return render(request, 'gcd/details/tw_character_origin_universe.html',
                  context)


def character_issues_character(request, character_id, character_with_id,
                               universe_id=None):
    character = get_gcd_object(Character, character_id)
    character_with = get_gcd_object(Character, character_with_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    story_types = process_story_type_filter_from_request(request)

    query = {'appearing_characters__character__character':
             filter_character,
             'appearing_characters__deleted': False,
             'type__id__in': story_types,
             'deleted': False}

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'appearing_characters__',
      'for %s with %s with origin %s',
      'for %s with %s',
      (character, character_with))

    stories = Story.objects.filter(Q(**query))

    filter_character_with = character_with
    if character_with.universe:
        if character_with.active_generalisations():
            filter_character_with = character_with.active_generalisations()\
                                                  .get().from_character

    query_with = {'story__appearing_characters__character__character':
                  filter_character_with,
                  'story__appearing_characters__deleted': False,
                  'story__type__id__in': story_types,
                  'story__deleted': False,
                  'story__id__in': stories}

    issues = Issue.objects.filter(Q(**query_with)).distinct()\
                          .select_related('series__publisher')
    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    result_disclaimer = CHAR_MIGRATE_DISCLAIMER

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def character_issues_group(request, character_id, group_id,
                           universe_id=None):
    character = get_gcd_object(Character, character_id)
    group = get_gcd_object(Group, group_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    story_types = process_story_type_filter_from_request(request)

    query = {'story__appearing_characters__character__character':
             filter_character,
             'story__appearing_characters__group_name__group':
             group,
             'story__appearing_characters__deleted': False,
             'story__type__id__in': story_types,
             'story__deleted': False}

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_characters__',
      'for %s with %s with origin %s',
      'for %s with %s',
      (character, group))

    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')
    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    result_disclaimer = CHAR_MIGRATE_DISCLAIMER

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def character_issues_feature(request, character_id, feature_id,
                             universe_id=None):
    character = get_gcd_object(Character, character_id)
    feature = get_gcd_object(Feature, feature_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    story_types = process_story_type_filter_from_request(request)

    query = {
        'story__appearing_characters__character__character':
            filter_character,
        'story__appearing_characters__deleted': False,
        'story__type__id__in': story_types,
        'story__feature_name__feature__id': feature_id,
        'story__deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_characters__',
      'for %s in %s with origin %s',
      'for %s in %s',
      (character, feature))

    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')
    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)
    result_disclaimer = CHAR_MIGRATE_DISCLAIMER

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def character_issues_story_arc(request, character_id, story_arc_id):
    """
    List the issues where a character appears in a story of a story arc,
    opened from the issue count of the arc's Character List.
    """
    character = get_gcd_object(Character, character_id)
    story_arc = get_gcd_object(StoryArc, story_arc_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, None)

    story_types = process_story_type_filter_from_request(request)

    query = {
        'appearing_characters__character__character': filter_character,
        'appearing_characters__deleted': False,
        'type__id__in': story_types,
        'story_arc': story_arc,
        'deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'appearing_characters__',
      'for %s in %s with origin %s',
      'for %s in %s',
      (character, story_arc))

    issues = _issues_of_stories(Story.objects.filter(Q(**query)))
    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def character_issues_series(request, character_id, series_id,
                            universe_id=None):
    character = get_gcd_object(Character, character_id)
    series = get_gcd_object(Series, series_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    query = {'story__appearing_characters__character__character':
             filter_character,
             'story__appearing_characters__deleted': False,
             'story__type__id__in': CORE_TYPES,
             'series__id': series_id,
             'story__deleted': False}

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_characters__',
      'for character %s in %s with origin %s',
      'for character %s in %s',
      (character, series))

    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')

    result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + CHAR_MIGRATE_DISCLAIMER

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = IssueTable(issues,
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    context['list_grid'] = True

    if 'display' not in request.GET or request.GET['display'] == 'list':
        table = IssueTable(issues,
                           template_name=TW_SORT_TABLE_TEMPLATE,
                           order_by=('publication_date'))
    else:
        table = IssueCoverTable(
          issues,
          template_name=TW_SORT_GRID_TEMPLATE,
          order_by=('publication_date'))

    return generic_sortable_list(request, issues, table, template, context)


def character_series(request, character_id, universe_id=None):
    character = get_gcd_object(Character, character_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    query = {
        'issue__story__appearing_characters__character__character':
            filter_character,
        'issue__story__appearing_characters__deleted': False,
        'issue__story__type__id__in': CORE_TYPES,
        'deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'issue__story__appearing_characters__',
      'with character %s with origin %s',
      'with character %s',
      (character,))

    series = Series.objects.filter(**query).distinct()\
        .select_related('publisher')
    filter = filter_series(request, series)
    filter.filters.pop('language')
    series = filter.qs

    series = series.annotate(appearances_count=Count('issue', distinct=True))
    series = series.annotate(first_appearance=Min('issue__key_date'))

    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'series',
        'plural_suffix': '',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CharacterSeriesTable(series,
                                 character=character,
                                 universe_id=link_universe_id,
                                 template_name=TW_SORT_TABLE_TEMPLATE,
                                 order_by=('year'))
    return generic_sortable_list(request, series, table, template, context)


def character_creators(request, character_id, creator_names=False,
                       universe_id=None):
    character = get_gcd_object(Character, character_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    query = {
        'appearing_characters__character__character': filter_character,
        'appearing_characters__deleted': False,
        'type__id__in': CORE_TYPES
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'appearing_characters__',
      'working on character %s with origin %s',
      'working on character %s',
      (character,))
    stories = Story.objects.filter(**query).distinct()
    story_types = process_story_type_filter_from_request(request)
    filter, stories = filter_sequences(request, stories, language_filter=False)
    stories_ids = stories.values_list('id', flat=True)
    if creator_names:
        creators = CreatorNameDetail.objects.filter(
          storycredit__story__id__in=stories_ids,
          storycredit__story__type__id__in=story_types,
          storycredit__deleted=False,
          storycredit__credit_type__id__lt=6)
        creators = _annotate_creator_name_detail_list(creators)
    else:
        creators = Creator.objects.filter(
          creator_names__storycredit__story__id__in=stories_ids,
          creator_names__storycredit__story__type__id__in=story_types,
          creator_names__storycredit__deleted=False,
          creator_names__storycredit__credit_type__id__lt=6)
        creators = _annotate_creator_list(creators)

    result_disclaimer = MIGRATE_DISCLAIMER + CHAR_MIGRATE_DISCLAIMER

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'creator',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    if creator_names:
        table = GenericCreatorNameTable(
          creators,
          object=character,
          resolve_name='character',
          template_name=TW_SORT_TABLE_TEMPLATE,
          order_by=('name'),
          universe_id=link_universe_id)
    else:
        table = _table_creators_list_or_grid(
          request, creators, context,
          resolve_name='character',
          object=character,
          universe_id=link_universe_id)
    # TODO: pass filter through to links to combined lists
    return generic_sortable_list(request, creators, table, template, context)


def character_sequences(request, character_id, universe_id=None):
    character = get_gcd_object(Character, character_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    query = {'appearing_characters__character__character': filter_character,
             'appearing_characters__deleted': False,
             'deleted': False}

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'appearing_characters__',
      'with character %s with origin %s',
      'for character %s',
      (character,))
    stories = Story.objects.filter(**query).distinct()\
                           .select_related('issue__series__publisher')
    filter, stories = filter_sequences(request, stories, language_filter=False)

    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'sequence',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form,
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = StoryTable(stories,
                       attrs={'class': 'sortable_listing'},
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    return generic_sortable_list(request, stories, table, template, context)


def character_covers(request, character_id, universe_id=None):
    character = get_gcd_object(Character, character_id)
    filter_character, universe_id, link_universe_id = \
        _resolve_character_universe(character, universe_id)

    query = {
        'story__appearing_characters__character__character':
            filter_character,
        'story__appearing_characters__deleted': False,
        'story__type__id': 6,
        'story__deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_characters__',
      'with character %s with origin %s',
      'with character %s',
      (character,))
    issues = Issue.objects.filter(**query).distinct()\
                          .select_related('series__publisher')

    filter, issues = filter_issues(request, issues, language_filter=False)

    context = {
        'result_disclaimer': (COVER_CHECKLIST_DISCLAIMER +
                              CHAR_MIGRATE_DISCLAIMER),
        'item_name': 'cover',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CoverIssuePublisherTable(issues,
                                     template_name=TW_SORT_TABLE_TEMPLATE,
                                     order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


def character_name_issues(request, character_name_id, universe_id=None):
    character_name = get_gcd_object(CharacterNameDetail, character_name_id)
    character = character_name.character
    link_universe_id = universe_id

    # look for name at generalization
    if not universe_id and character.universe:
        universe_id = character.universe.id
        if character.active_generalisations().filter(
           from_character__character_names__name=character_name.name):
            filter_character = character.active_generalisations().get()\
                                                .from_character
            try:
                filter_character_name = \
                  filter_character.character_names.get(
                    name=character_name.name,
                    deleted=False)
            except CharacterNameDetail.MultipleObjectsReturned:
                # This can happen due to diacritics, so we try to find the
                # exact match.
                found = False
                for name in filter_character.character_names\
                                            .filter(name=character_name.name,
                                                    deleted=False):
                    if name.name == character_name.name:
                        filter_character_name = name
                        found = True
                        break
                if not found:
                    # more a CharacterNameDetail.DoesNotExist exception here ?
                    raise
        else:
            return render(request, 'indexer/error.html',
                          {'error_text':
                           'Name does not exist at character generalization.'})
    else:
        filter_character_name = character_name

    story_types = process_story_type_filter_from_request(request)

    query = {
        'story__appearing_characters__character': filter_character_name,
        'story__appearing_characters__deleted': False,
        'story__type__id__in': story_types,
        'story__deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_characters__',
      'for name %s of character %s with origin %s',
      'for name %s of character %s',
      (character_name, character))
    issues = Issue.objects.filter(**query).distinct()\
                          .select_related('series__publisher')

    result_disclaimer = CHAR_MIGRATE_DISCLAIMER
    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = IssueTable(issues,
                       attrs={'class': 'sortable_listing'},
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


def character_relation(request, character_relation_id):
    character_relation = get_gcd_object(CharacterRelation,
                                        character_relation_id,
                                        model_name='character_relation')
    return show_character_relation(request, character_relation)


def show_character_relation(request, character_relation, preview=False):
    vars = {'character_relation': character_relation,
            'error_subject': character_relation,
            'preview': preview}
    return render(request, 'gcd/details/tw_character_relation.html', vars)


def group(request, group_id):
    """
    Display the details page for a Group.
    """
    group = get_gcd_object(Group, group_id)
    return show_group(request, group)


def show_group(request, group, preview=False):
    if group.universe:
        universe_id = group.universe.id
        if group.active_generalisations():
            filter_group = group.active_generalisations().get()\
                                        .from_group
        else:
            filter_group = group
            universe_id = None
    else:
        filter_group = group
        universe_id = None

    query = {'story__appearing_groups__group_name__group':
             filter_group,
             'story__appearing_groups__deleted': False,
             'story__type__id': 6,
             'story__deleted': False,
             'cover__isnull': False,
             'cover__deleted': False}

    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')

    if universe_id:
        query['story__appearing_groups__universe_id'] = universe_id
    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')

    if issues:
        selected_issue = issues[randint(0, issues.count()-1)]
        image_tag = get_image_tag(cover=selected_issue.cover_set.first(),
                                  zoom_level=ZOOM_MEDIUM,
                                  alt_text='Random Cover from Group')
    else:
        image_tag = ''
        selected_issue = None

    context = {'group': group,
               'additional_names': group.active_names()
                                        .filter(is_official_name=False),
               'error_subject': '%s' % group,
               'image_tag': image_tag,
               'image_issue': selected_issue,
               'preview': preview}
    return render(request, 'gcd/details/tw_group.html', context)


def group_origin_universe(request, group_id, universe_id):
    """
    Display the Group Universe Origin Page showing links to various
    filtered views for a group when originating from a specific universe.
    """
    group = get_gcd_object(Group, group_id)

    cover_query = {
        'story__appearing_groups__group_name__group': group,
        'story__appearing_groups__deleted': False,
        'story__type__id': 6,
        'story__deleted': False,
        'cover__isnull': False,
        'cover__deleted': False}

    if universe_id == '-1':
        cover_query['story__appearing_groups__universe_id__isnull'] = True
        universe = None
        universe_name = WITHOUT_UNIVERSE_NAME.title()
    else:
        universe = get_gcd_object(Universe, universe_id)
        universe_name = universe.universe_name()
        cover_query['story__appearing_groups__universe_id'] = universe_id

    issues = Issue.objects.filter(Q(**cover_query)).distinct()\
                          .select_related('series__publisher')

    issues_count = issues.count()
    if issues_count:
        selected_issue = issues[randint(0, issues_count - 1)]
        image_tag = get_image_tag(
          cover=selected_issue.cover_set.first(),
          zoom_level=ZOOM_MEDIUM,
          alt_text='Random Cover from Group with origin Universe')
    else:
        image_tag = ''
        selected_issue = None

    context = {
        'group': group,
        'additional_names': group.active_names()
                                 .filter(is_official_name=False),
        'universe': universe,
        'universe_id': universe_id,
        'universe_name': universe_name,
        'image_tag': image_tag,
        'image_issue': selected_issue,
        'active_universe_appearances':
            group.active_universe_appearances_with_origin(universe),
        'error_subject': '%s - %s' % (group, universe_name)
    }
    return render(request, 'gcd/details/tw_group_origin_universe.html',
                  context)


def group_characters(request, group_id):
    group = get_gcd_object(Group, group_id)

    query = {'character_names__storycharacter__group_name__group': group,
             'character_names__storycharacter__deleted': False,
             'character_names__storycharacter__story__type__id__in':
             CORE_TYPES}

    heading = 'appearing as members of %s' % group
    characters = Character.objects.filter(Q(**query)).distinct()

    characters = characters.annotate(issue_count=Count(
      'character_names__storycharacter__story__issue', distinct=True))
    characters = characters.annotate(first_appearance=Min(
      Case(When(character_names__storycharacter__story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('character_names__storycharacter__story__issue__key_date')
           )))
    context = {
        'result_disclaimer': CHAR_MIGRATE_DISCLAIMER,
        'item_name': 'character',
        'plural_suffix': 's',
        'heading': heading
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = GroupCharacterTable(characters,
                                group=group,
                                template_name=TW_SORT_TABLE_TEMPLATE,
                                order_by=('name'))
    return generic_sortable_list(request, characters, table, template, context)


def group_features(request, group_id, universe_id=None):
    group = get_gcd_object(Group, group_id)
    filter_group, universe_id, link_universe_id = \
        _resolve_group_universe(group, universe_id)

    query = {
        'story__appearing_groups__group_name__group': filter_group,
        'story__type__id__in': CORE_TYPES,
        'story__deleted': False,
        'deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_groups__',
      'with an appearance of %s with origin %s',
      'with an appearance of %s',
      (group,))

    features = Feature.objects.filter(**query).distinct()

    features = features.annotate(issue_count=Count(
      'story__issue', distinct=True))
    features = features.annotate(first_appearance=Min(
      Case(When(story__issue__key_date='',
                then=Value('9999-99-99'),
                ),
           default=F('story__issue__key_date')
           )))
    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'feature',
        'plural_suffix': 's',
        'heading': heading
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = GroupFeatureTable(features,
                              group=group,
                              universe_id=link_universe_id,
                              template_name=TW_SORT_TABLE_TEMPLATE,
                              order_by=('name'))
    return generic_sortable_list(request, features, table, template, context)


def group_issues(request, group_id, universe_id=None, story_universe_id=None):
    group = get_gcd_object(Group, group_id)

    filter_group, universe_id, link_universe_id = \
        _resolve_group_universe(group, universe_id)

    story_types = process_story_type_filter_from_request(request)

    query = {'story__appearing_groups__group_name__group': filter_group,
             'story__appearing_groups__deleted': False,
             'story__type__id__in': story_types,
             'story__deleted': False}

    story_universe_heading = ''
    universe_name = None
    if universe_id:
        if universe_id == '-1':
            universe_name = WITHOUT_UNIVERSE_NAME
            query['story__appearing_groups__universe_id__isnull'] = \
                True
        else:
            universe_obj = get_gcd_object(Universe, universe_id)
            universe_name = universe_obj.universe_name()
            query['story__appearing_groups__universe_id'] = universe_id
    if story_universe_id:
        if story_universe_id == '-1':
            story_universe_heading = (
              ' appearing %s' % WITHOUT_UNIVERSE_NAME)
            query['story__universe__isnull'] = True
        else:
            story_universe_obj = get_gcd_object(Universe, story_universe_id)
            story_universe_name = story_universe_obj.universe_name()
            story_universe_heading = (
              ' appearing in %s' % story_universe_name)
            query['story__universe__in'] = [story_universe_id,]
    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')

    result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER

    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    if link_universe_id:
        heading = 'for group %s with origin %s%s' % (
          group, universe_name, story_universe_heading)
    else:
        heading = 'for group %s%s' % (group, story_universe_heading)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def group_name_issues(request, group_name_id, universe_id=None):
    group_name = get_gcd_object(GroupNameDetail, group_name_id)
    group = group_name.group
    link_universe_id = universe_id

    # look for name at generalization
    if not universe_id and group.universe:
        universe_id = group.universe.id
        if group.active_generalisations().filter(
           from_group__group_names__name=group_name.name):
            filter_group = group.active_generalisations().get()\
                                                .from_group
            try:
                filter_group_name = \
                  filter_group.group_names.get(
                    name=group_name.name,
                    deleted=False)
            except GroupNameDetail.MultipleObjectsReturned:
                # This can happen due to diacritics, so we try to find the
                # exact match.
                found = False
                for name in filter_group.group_names\
                                        .filter(name=group_name.name,
                                                deleted=False):
                    if name.name == group_name.name:
                        filter_group_name = name
                        found = True
                        break
                if not found:
                    # more a GroupNameDetail.DoesNotExist exception here ?
                    raise
        else:
            return render(request, 'indexer/error.html',
                          {'error_text':
                           'Name does not exist at group generalization.'})
    else:
        filter_group_name = group_name

    story_types = process_story_type_filter_from_request(request)

    query = {
        'story__appearing_groups__group_name': filter_group_name,
        'story__appearing_groups__deleted': False,
        'story__type__id__in': story_types,
        'story__deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_groups__',
      'for name %s of group %s with origin %s',
      'for name %s of group %s',
      (group_name, group))
    issues = Issue.objects.filter(**query).distinct()\
                          .select_related('series__publisher')

    result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER
    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = IssueTable(issues,
                       attrs={'class': 'sortable_listing'},
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


def group_issues_feature(request, group_id, feature_id, universe_id=None):
    group = get_gcd_object(Group, group_id)
    feature = get_gcd_object(Feature, feature_id)
    filter_group, universe_id, link_universe_id = \
        _resolve_group_universe(group, universe_id)

    story_types = process_story_type_filter_from_request(request)

    query = {'story__appearing_groups__group_name__group':
             filter_group,
             'story__appearing_groups__deleted': False,
             'story__type__id__in': story_types,
             'story__feature_name__feature__id': feature_id,
             'story__deleted': False}

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_groups__',
      'for %s in %s with origin %s',
      'for %s in %s',
      (group, feature))

    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')
    filter, issues = filter_issues(request, issues, story_type_filter=True,
                                   language_filter=False)
    result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = _table_issues_list_or_grid(request, issues, context)
    return generic_sortable_list(request, issues, table, template, context,
                                 known_count=filter.issue_count)


def group_issues_series(request, group_id, series_id, universe_id=None):
    group = get_gcd_object(Group, group_id)
    series = get_gcd_object(Series, series_id)
    filter_group, universe_id, link_universe_id = \
        _resolve_group_universe(group, universe_id)

    query = {'story__appearing_groups__group_name__group':
             filter_group,
             'story__appearing_groups__deleted': False,
             'story__type__id__in': CORE_TYPES,
             'series__id': series_id,
             'story__deleted': False}

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_groups__',
      'for group %s in %s with origin %s',
      'for group %s in %s',
      (group, series))

    issues = Issue.objects.filter(Q(**query)).distinct()\
                          .select_related('series__publisher')

    result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'issue',
        'plural_suffix': 's',
        'heading': heading,
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = IssueTable(issues,
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    context['list_grid'] = True

    if 'display' not in request.GET or request.GET['display'] == 'list':
        table = IssueTable(issues,
                           template_name=TW_SORT_TABLE_TEMPLATE,
                           order_by=('publication_date'))
    else:
        table = IssueCoverTable(
          issues,
          template_name=TW_SORT_GRID_TEMPLATE,
          order_by=('publication_date'))

    return generic_sortable_list(request, issues, table, template, context)


def group_series(request, group_id, universe_id=None):
    group = get_gcd_object(Group, group_id)
    filter_group, universe_id, link_universe_id = \
        _resolve_group_universe(group, universe_id)

    query = {
        'issue__story__appearing_groups__group_name__group': filter_group,
        'issue__story__appearing_groups__deleted': False,
        'issue__story__type__id__in': CORE_TYPES,
        'deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'issue__story__appearing_groups__',
      'with group %s with origin %s',
      'with group %s',
      (group,))

    series = Series.objects.filter(**query).distinct()\
        .select_related('publisher')
    filter = filter_series(request, series)
    filter.filters.pop('language')
    series = filter.qs

    series = series.annotate(appearances_count=Count('issue', distinct=True))
    series = series.annotate(first_appearance=Min('issue__key_date'))

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'series',
        'plural_suffix': '',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = GroupSeriesTable(series,
                             group=group,
                             universe_id=link_universe_id,
                             template_name=TW_SORT_TABLE_TEMPLATE,
                             order_by=('year'))
    return generic_sortable_list(request, series, table, template, context)


def group_creators(request, group_id, creator_names=False, universe_id=None):
    group = get_gcd_object(Group, group_id)
    filter_group, universe_id, link_universe_id = \
        _resolve_group_universe(group, universe_id)

    query = {
        'appearing_groups__group_name__group': filter_group,
        'appearing_groups__deleted': False,
        'type__id__in': CORE_TYPES
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'appearing_groups__',
      'working on group %s with origin %s',
      'working on group %s',
      (group,))

    stories = Story.objects.filter(**query).distinct()
    stories_ids = stories.values_list('id', flat=True)

    if creator_names:
        creators = CreatorNameDetail.objects.filter(
          storycredit__story__id__in=stories_ids,
          storycredit__story__type__id__in=CORE_TYPES,
          storycredit__deleted=False,
          storycredit__credit_type__id__lt=6)
        creators = _annotate_creator_name_detail_list(creators)
    else:
        creators = Creator.objects.filter(
          creator_names__storycredit__story__id__in=stories_ids,
          creator_names__storycredit__story__type__id__in=CORE_TYPES,
          creator_names__storycredit__deleted=False,
          creator_names__storycredit__credit_type__id__lt=6)
        creators = _annotate_creator_list(creators)

    result_disclaimer = ISSUE_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER

    context = {
        'result_disclaimer': result_disclaimer,
        'item_name': 'creator',
        'plural_suffix': 's',
        'heading': heading
    }
    template = 'gcd/search/tw_list_sortable.html'
    if creator_names:
        table = GenericCreatorNameTable(creators,
                                        attrs={'class': 'sortable_listing'},
                                        object=group,
                                        resolve_name='group',
                                        template_name=TW_SORT_TABLE_TEMPLATE,
                                        order_by=('name'),
                                        universe_id=link_universe_id)
    else:
        table = GenericCreatorTable(creators,
                                    attrs={'class': 'sortable_listing'},
                                    object=group,
                                    resolve_name='group',
                                    template_name=TW_SORT_TABLE_TEMPLATE,
                                    order_by=('name'),
                                    universe_id=link_universe_id)
    return generic_sortable_list(request, creators, table, template, context)


def group_sequences(request, group_id, country=None, universe_id=None):
    group = get_gcd_object(Group, group_id)

    filter_group, universe_id, link_universe_id = \
        _resolve_group_universe(group, universe_id)

    query = {'appearing_groups__group_name__group': filter_group,
             'appearing_groups__deleted': False,
             'deleted': False}

    if country:
        country = get_object_or_404(Country, code=country)
        query['issue__series__country'] = country

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'appearing_groups__',
      'for Group %s with origin %s',
      'for Group %s',
      (group,))

    stories = Story.objects.filter(**query).distinct()\
                   .select_related('issue__series__publisher')

    context = {
        'result_disclaimer': MIGRATE_DISCLAIMER,
        'item_name': 'sequence',
        'plural_suffix': 's',
        'heading': heading
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = StoryTable(stories, attrs={'class': 'sortable_listing'},
                       template_name=TW_SORT_TABLE_TEMPLATE,
                       order_by=('publication_date'))
    return generic_sortable_list(request, stories, table, template, context)


def group_covers(request, group_id, universe_id=None):
    group = get_gcd_object(Group, group_id)

    filter_group, universe_id, link_universe_id = \
        _resolve_group_universe(group, universe_id)

    heading = 'with group %s' % group

    query = {
        'story__appearing_groups__group_name__group': filter_group,
        'story__appearing_groups__deleted': False,
        'story__type__id': 6,
        'story__deleted': False
    }

    heading = _build_universe_filter_and_heading(
      universe_id, link_universe_id, query,
      'story__appearing_groups__',
      'with group %s with origin %s',
      'with group %s',
      (group,))
    issues = Issue.objects.filter(**query).distinct()\
                          .select_related('series__publisher')

    filter, issues = filter_issues(request, issues, language_filter=False)

    context = {
        'result_disclaimer': COVER_CHECKLIST_DISCLAIMER + MIGRATE_DISCLAIMER,
        'item_name': 'cover',
        'plural_suffix': 's',
        'heading': heading,
        'filter_form': filter.form
    }
    template = 'gcd/search/tw_list_sortable.html'
    table = CoverIssuePublisherTable(issues,
                                     template_name=TW_SORT_TABLE_TEMPLATE,
                                     order_by=('publication_date'))
    return generic_sortable_list(request, issues, table, template, context)


def group_relation(request, group_relation_id):
    group_relation = get_gcd_object(GroupRelation,
                                    group_relation_id,
                                    model_name='group_relation')
    return show_group_relation(request, group_relation)


def show_group_relation(request, group_relation, preview=False):
    vars = {'group_relation': group_relation,
            'error_subject': group_relation,
            'preview': preview}
    return render(request, 'gcd/details/tw_group_relation.html', vars)


def group_membership(request, group_membership_id):
    group_membership = get_gcd_object(GroupMembership,
                                      group_membership_id,
                                      model_name='group_membership')
    return show_group_membership(request, group_membership)


def show_group_membership(request, group_membership, preview=False):
    vars = {'group_membership': group_membership,
            'error_subject': group_membership,
            'preview': preview}
    return render(request, 'gcd/details/tw_group_membership.html', vars)


def cover(request, issue_id, size):
    """
    Display the cover for a single issue on its own page.
    """

    size = int(size)
    if size not in [ZOOM_SMALL, ZOOM_MEDIUM, ZOOM_LARGE]:
        raise Http404

    issue = get_object_or_404(Issue, id=issue_id)

    if issue.deleted:
        return HttpResponseRedirect(
          urlresolvers.reverse('change_history',
                               kwargs={'model_name': 'issue', 'id': issue_id}))

    [prev_issue, next_issue] = issue.get_prev_next_issue()

    cover_tag = get_image_tags_per_issue(issue, "Cover for %s" %
                                                str(issue.full_name()),
                                         size, variants=True, as_list=True)
    extra = 'cover/%d/' % size  # TODO: remove abstraction-breaking hack.

    covers = Cover.objects.filter(issue__series=issue.series,
                                  issue__sort_code__lt=issue.sort_code,
                                  deleted=False)
    cover_page = int(covers.count()/COVERS_PER_GALLERY_PAGE) + 1
    return render(
      request, 'gcd/details/tw_cover.html',
      {
        'issue': issue,
        'prev_issue': prev_issue,
        'next_issue': next_issue,
        'cover_tag': cover_tag,
        'cover_page': cover_page,
        'extra': extra,
        'error_subject': '%s cover' % issue,
        'RANDOM_IMAGE': _publisher_image_content(issue.series.publisher_id)
      })


def issue_images(request, issue_id):
    """
    Display the images for a single issue on its own page.
    """

    issue = get_gcd_object(Issue, issue_id)
    [prev_issue, next_issue] = issue.get_prev_next_issue()

    indicia_image = issue.indicia_image
    if indicia_image:
        indicia_tag = get_generic_image_tag(indicia_image, 'indicia scan')
    else:
        indicia_tag = None

    soo_image = issue.soo_image
    if soo_image:
        soo_tag = get_generic_image_tag(soo_image,
                                        'statement of ownership scan')
    else:
        soo_tag = None

    return render(request, 'gcd/details/issue_images.html',
                  {'issue': issue,
                   'prev_issue': prev_issue,
                   'next_issue': next_issue,
                   'indicia_tag': indicia_tag,
                   'indicia_image': indicia_image,
                   'soo_tag': soo_tag,
                   'soo_image': soo_image,
                   'extra': 'image/'
                   })


def issue_form(request):
    """
    Redirect form-style URL used by the drop-down menu on the series
    details page into a standard issue details URL.
    """
    params = request.GET.copy()
    if 'id' not in params:
        raise Http404

    id = params['id']
    del params['id']
    if 'extra' in params:
        extra = params['extra']
        del params['extra']
    else:
        extra = ''
    if params:
        extra += '?' + params.urlencode()
    try:
        return HttpResponseRedirect(
          urlresolvers.reverse(issue, kwargs={'issue_id': int(id)}) + extra)
    except ValueError:
        raise Http404


def _mark_empty_public_character_panels(request, cover_story, stories,
                                        not_shown_types):
    """Mark published Name panels with text but no structured links."""
    candidates = [story for story in stories if story.characters]
    if cover_story and cover_story.characters:
        candidates.append(cover_story)
    # Two bulk queries aren't worthwhile for a handful of candidates.
    min_candidates = 16
    if len(candidates) < min_candidates:
        return

    hidden_types = set(not_shown_types)
    if hidden_types:
        indexer = getattr(request.user, 'indexer', None)
        hidden_interior_types = set(indexer.no_show_sequences.values_list(
            'id', flat=True)) if indexer is not None else set()
        candidates = [story for story in candidates
                      if story.type_id not in hidden_types and
                      (story is cover_story or
                       story.type_id not in hidden_interior_types)]
    story_ids = list(dict.fromkeys(story.pk for story in candidates))
    if len(story_ids) < min_candidates:
        return

    linked_story_ids = set()
    for offset in range(0, len(story_ids), 250):
        batch = story_ids[offset:offset + 250]
        for model in (StoryCharacter, StoryGroup):
            linked_story_ids.update(
                model.objects.filter(story_id__in=batch, deleted=False)
                .order_by().values_list('story_id', flat=True).distinct()
            )
    for story in candidates:
        if story.pk not in linked_story_ids:
            story._public_empty_character_panel = True


def issue(request, issue_id):
    """
    Display the issue details page, including story details.
    """
    issue = get_object_or_404(
              Issue.objects.select_related('series__publisher'),
              id=issue_id)

    if issue.deleted:
        return HttpResponseRedirect(
          urlresolvers.reverse('change_history',
                               kwargs={'model_name': 'issue', 'id': issue_id}))

    return show_issue(request, issue)


def _ordered_public_reprints(rows, issue_field):
    """Use the old lookup when the database sort could contain a tie."""
    keys = set()
    for reprint in rows:
        issue = getattr(reprint, issue_field)
        # Ignore text keys here: Python can't reproduce MySQL's collation
        # for the issue date and series name.
        key = (issue.series.year_began, issue.sort_code)
        if key in keys:
            return None
        keys.add(key)
    return rows


def _load_public_story_reprints(stories):
    """Load the direct reprints of the Stories displayed on a public Issue."""
    story_ids = list(dict.fromkeys(story.pk for story in stories))
    incoming, outgoing = {}, {}
    # Bound the IN lists for issues with many sequences.
    for offset in range(0, len(story_ids), 250):
        batch = story_ids[offset:offset + 250]
        for source, other, grouped in (
            ('target', 'origin', incoming),
            ('origin', 'target', outgoing),
        ):
            issue_field = f'{other}_issue'
            rows = Reprint.objects.filter(**{f'{source}_id__in': batch})
            rows = rows.select_related(
                other, f'{issue_field}__series__publisher',
                f'{issue_field}__series__country',
            ).order_by(
                f'{source}_id', f'{issue_field}__key_date',
                f'{issue_field}__series', f'{issue_field}__sort_code',
            )
            for reprint in rows:
                pk = getattr(reprint, f'{source}_id')
                grouped.setdefault(pk, []).append(reprint)

    for story in stories:
        from_rows = incoming.get(story.pk, ())
        to_rows = outgoing.get(story.pk, ())
        ignore = () if story.type_id in (
            STORY_TYPES['preview'], STORY_TYPES['comics-form ad'],
        ) else AD_TYPES
        story._public_reprint_count = len(from_rows) + len({
            row.target_issue_id for row in to_rows
            if row.target is None or row.target.type_id not in ignore
        })
        story._public_reprint_rows = (
            _ordered_public_reprints(from_rows, 'origin_issue'),
            _ordered_public_reprints(to_rows, 'target_issue'),
        )


def _load_public_story_arcs(stories):
    """Share the ordered arcs between the content check and display."""
    for offset in range(0, len(stories), 250):
        prefetch_related_objects(stories[offset:offset + 250], 'story_arc')


def _load_public_story_universes(stories):
    """Share Story universes and the multiverses used in their labels."""
    universes = Prefetch('universe',
                         queryset=Universe.objects.select_related('verse'))
    for offset in range(0, len(stories), 250):
        prefetch_related_objects(stories[offset:offset + 250], universes)


def show_issue(request, issue, preview=False):
    """
    Helper function to handle the main work of displaying an issue.
    Also used by OI previews.
    """
    alt_text = 'Cover Thumbnail for %s' % issue.full_name()
    zoom_level = ZOOM_MEDIUM

    if 'show_all' in request.GET:
        issue_detail = 2
    elif 'issue_detail' in request.GET:
        try:
            issue_detail = int(request.GET['issue_detail'])
        except ValueError:
            issue_detail = 1
    elif request.user.is_authenticated:
        issue_detail = request.user.indexer.issue_detail
    else:
        issue_detail = 1
    if issue_detail == 0:
        not_shown_types = StoryType.objects.exclude(id__in=CORE_TYPES)\
                            .values_list('id', flat=True)
    elif issue_detail == 1:
        not_shown_types = AD_TYPES
    else:
        not_shown_types = []
    if 'show_sources' in request.GET:
        show_sources = True
    else:
        show_sources = False
    image_tag = get_image_tags_per_issue(issue=issue,
                                         zoom_level=zoom_level,
                                         alt_text=alt_text)
    images_count = Image.objects.filter(
      object_id=issue.id, deleted=False,
      content_type=ContentType.objects.get_for_model(issue)).count()

    if preview:
        cover_page = 0
    else:
        covers = Cover.objects.filter(issue__series=issue.series,
                                      issue__sort_code__lt=issue.sort_code,
                                      deleted=False)
        cover_page = int(covers.count()/COVERS_PER_GALLERY_PAGE) + 1

    variant_image_tags = []
    for variant_cover in issue.variant_covers():
        variant_image_tags.append(
          [variant_cover.issue,
           get_image_tag(variant_cover, zoom_level=ZOOM_SMALL,
                         alt_text='Cover Thumbnail for %s' %
                                  str(variant_cover.issue),
                         title=variant_cover.issue.display_full_descriptor)])

    series = issue.series
    [prev_issue, next_issue] = issue.get_prev_next_issue()

    # TODO: Since the number of stories per issue is typically fairly small,
    # it seems more efficient to grab the whole list and only do one database
    # query rather than separately select the cover story and the interior
    # stories.  But we should measure this.  Note that we definitely want
    # to send the cover and interior stories to the UI separately, as the
    # UI should not be concerned with the designation of story 0 as the cover.
    cover_story, stories = issue.shown_stories()
    displayed_stories = [cover_story] + stories if cover_story else stories
    indexed_pages = sum_page_counts(displayed_stories)
    if not preview:
        hidden_types = set(not_shown_types)
        public_stories = [
            story for story in displayed_stories
            if story.type_id not in hidden_types
        ]
        _load_public_story_reprints(public_stories)
        _load_public_story_arcs(public_stories)
        _load_public_story_universes(public_stories)

    # get reservations which got approved and make unique for indexers
    oi_indexers = []
    if not preview:
        res = issue.reservation_set.filter(status=3)
        for i in res:
            oi_indexers.append(i.indexer.id)

    revs = issue.revisions.filter(changeset__state=states.APPROVED)\
                .exclude(changeset__indexer__username=settings.ANON_USER_NAME)\
                .select_related('changeset')
    oi_indexers.extend(revs.values_list('changeset__indexer_id', flat=True))
    revs = issue.cover_revisions.filter(changeset__state=states.APPROVED)\
                .exclude(changeset__indexer__username=settings.ANON_USER_NAME)\
                .select_related('changeset')
    oi_indexers.extend(revs.values_list('changeset__indexer_id', flat=True))
    oi_indexers = list(set(oi_indexers))
    oi_indexers = Indexer.objects.filter(user__id__in=oi_indexers)

    if series.is_singleton:
        country = series.country
        language = series.language
    else:
        country = None
        language = None

    if 'display' in request.GET:
        list_or_face = request.GET['display']
    else:
        list_or_face = 'list'

    if not preview:
        _mark_empty_public_character_panels(request, cover_story, stories,
                                            not_shown_types)

    return render(
      request, 'gcd/details/tw_issue.html',
      {'issue': issue,
       'prev_issue': prev_issue,
       'next_issue': next_issue,
       'cover_story': cover_story,
       'stories': stories,
       'indexed_pages': indexed_pages,
       'oi_indexers': oi_indexers,
       'image_tag': image_tag,
       'variant_image_tags': variant_image_tags,
       'images_count': images_count,
       'cover_page': cover_page,
       'country': country,
       'language': language,
       'error_subject': '%s' % issue,
       'preview': preview,
       'list_or_face': list_or_face,
       'not_shown_types': not_shown_types,
       'show_sources': show_sources,
       'absolute': 'absolute',  # for small screen
       'among_others': issue.created and issue.created.year <=
                        settings.NEW_SITE_CREATION_DATE.year,
       'RANDOM_IMAGE': _publisher_image_content(issue.series.publisher_id)
       })


def show_issue_modal(request, issue_id):
    """
    Show short info and cover of an issue in a modal.
    """
    issue = get_object_or_404(
              Issue.objects.select_related('series__publisher'),
              id=issue_id)

    if issue.deleted:
        return HttpResponse("")

    alt_text = 'Cover Thumbnail for %s' % issue.full_name()
    image_tag = get_image_tags_per_issue(issue=issue,
                                         zoom_level=ZOOM_MEDIUM,
                                         alt_text=alt_text)
    cover_story, stories = issue.shown_stories()
    not_shown_types = StoryType.objects.exclude(id__in=CORE_TYPES)\
                               .values_list('id', flat=True)

    return render(request, 'gcd/bits/issue_modal.html',
                  {'issue': issue,
                   'cover_story': cover_story,
                   'stories': stories,
                   'not_shown_types': not_shown_types,
                   'image_tag': image_tag})


def show_story_modal(request, story_id):
    """
    Show a single story in a modal.
    """
    story = get_object_or_404(Story.objects.prefetch_related(
                              'feature_name',
                              'feature_logo__feature',
                              'credits__creator__creator',
                              'credits__creator__type'),
                              id=story_id)

    if story.deleted:
        return HttpResponse("")

    if story.type.name == 'cover':
        alt_text = 'Cover Thumbnail for %s' % story.issue.full_name()
        image_tag = get_image_tags_per_issue(issue=story.issue,
                                             zoom_level=ZOOM_MEDIUM,
                                             alt_text=alt_text)
    else:
        image_tag = ''
    return render(request, 'gcd/bits/single_story_modal.html',
                  {'story': story, 'image_tag': image_tag})


def credit_source(request, credit_id):
    """
    Show the source of a sequence credit for use in a modal.
    """
    credit = get_object_or_404(StoryCredit.objects.select_related(
      'creator', 'credit_type', 'story__issue'), id=credit_id)

    if credit.deleted or not credit.is_sourced:
        return HttpResponse("")

    issue_url = credit.story.issue.get_absolute_url()
    issue_url += '?show_all&show_sources#%d' % credit.story.id

    return render(request, 'gcd/bits/credit_source.html',
                  {'credit': credit, 'issue_url': issue_url})


def issue_credit_source(request, credit_id):
    """
    Show the source of an issue credit for use in a modal.
    """
    credit = get_object_or_404(IssueCredit.objects.select_related(
      'creator', 'credit_type', 'issue'), id=credit_id)

    if credit.deleted or not credit.is_sourced:
        return HttpResponse("")

    issue_url = credit.issue.get_absolute_url()
    issue_url += '?show_all&show_sources'

    return render(request, 'gcd/bits/credit_source.html',
                  {'credit': credit, 'issue_url': issue_url})


def credit_type_history(request, story_id, credit_type):
    from apps.oi.templatetags.compare import diff_list
    from apps.oi.models import PreviewStory

    if credit_type not in CREDIT_TYPES:
        raise ValueError

    story = get_object_or_404(Story, id=story_id)
    storyrevisions = story.revisions.filter(changeset__state=states.APPROVED)\
                                    .order_by('modified', 'id')\
                                    .select_related('changeset__indexer')
    old = getattr(storyrevisions[0], credit_type)
    old_rev = storyrevisions[0]
    changes = []
    for storyrev in storyrevisions[1:]:
        new = getattr(storyrev, credit_type)
        changed = old.strip() != new.strip()
        if not changed:
            credits = storyrev.story_credit_revisions.filter(
                               credit_type__name=credit_type)
            if credits:
                for credit in credits:
                    credit.compare_changes()
                    if credit.is_changed:
                        changed = True
                        break
        if changed:
            changes.append((old_rev, storyrev))
        old = new
        old_rev = storyrev
    change_data = []
    for change in changes:
        change_data.append((change[1].changeset, diff_list(change[0],
                                                           change[1],
                                                           credit_type)))

    return render(request, 'gcd/bits/credit_type_history.html',
                  {'changes': change_data,
                   'first': PreviewStory.init(storyrevisions[0]),
                   'credit_type': credit_type})


def issue_credit_type_history(request, issue_id, credit_type):
    from apps.oi.templatetags.compare import diff_list
    from apps.oi.models import PreviewIssue

    if credit_type != 'editing':
        raise ValueError

    issue = get_object_or_404(Issue, id=issue_id)
    issuerevisions = issue.revisions.filter(changeset__state=states.APPROVED)\
                                    .order_by('modified', 'id')\
                                    .select_related('changeset__indexer')
    old = getattr(issuerevisions[0], credit_type)
    old_rev = issuerevisions[0]
    changes = []
    for issuerev in issuerevisions[1:]:
        new = getattr(issuerev, credit_type)
        changed = old.strip() != new.strip()
        if not changed:
            credits = issuerev.issue_credit_revisions.filter(
                               credit_type__name=credit_type)
            if credits:
                for credit in credits:
                    credit.compare_changes()
                    if credit.is_changed:
                        changed = True
                        break
        if changed:
            changes.append((old_rev, issuerev))
        old = new
        old_rev = issuerev
    change_data = []
    for change in changes:
        change_data.append((change[1].changeset, diff_list(change[0],
                                                           change[1],
                                                           credit_type)))

    return render(request, 'gcd/bits/credit_type_history.html',
                  {'changes': change_data,
                   'first': PreviewIssue.init(issuerevisions[0]),
                   'credit_type': credit_type})


@xframe_options_sameorigin
def daily_creators(request, offset=0):
    today = datetime.today()
    if offset:
        fetched_day = datetime.today() + timedelta(int(offset))
        day = '%0.2d' % (fetched_day).day
        month = '%0.2d' % (fetched_day).month
        creators = Creator.objects.filter(birth_date__day=day,
                                          birth_date__month=month,
                                          deleted=False)
        return render(
          request,
          'gcd/bits/_daily_creators.html',
          {'creators': creators,
           'day': fetched_day,
           })

    day = '%0.2d' % (today).day
    month = '%0.2d' % (today).month
    creators_today = Creator.objects.filter(birth_date__day=day,
                                            birth_date__month=month,
                                            deleted=False)
    yesterday = datetime.today() - timedelta(1)
    day = '%0.2d' % (yesterday).day
    month = '%0.2d' % (yesterday).month
    creators_yesterday = Creator.objects.filter(birth_date__day=day,
                                                birth_date__month=month,
                                                deleted=False)
    tomorrow = datetime.today() + timedelta(1)
    day = '%0.2d' % (tomorrow).day
    month = '%0.2d' % (tomorrow).month
    creators_tomorrow = Creator.objects.filter(birth_date__day=day,
                                               birth_date__month=month,
                                               deleted=False)

    return render(
      request,
      'gcd/bits/daily_creators.html',
      {'creators_today': creators_today,
       'creators_yesterday': creators_yesterday,
       'creators_tomorrow': creators_tomorrow,
       'today': today,
       'yesterday': yesterday,
       'tomorrow': tomorrow
       })
