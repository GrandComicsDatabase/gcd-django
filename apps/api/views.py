# -*- coding: utf-8 -*-
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404

from rest_framework import viewsets, mixins, generics
from apps.api.serializers import SeriesSerializer, PublisherSerializer, \
                                 IssueSerializer, IssueOnlySerializer, \
                                 SeriesOverviewItemSerializer

from apps.gcd.models import Series, Publisher, Issue, Cover
from apps.gcd.models.issue import issues_for_iso_week
from apps.gcd.models.story import Story
from apps.gcd.models.issue import PublisherCodeNumber


def _with_issue_descriptor(issues):
    """
    Load with the issues what Issue.full_descriptor reads of each one: the
    base issue of a variant and the active publisher codes.

    Used for the issues of a series answer and for the answers of the issue
    search and of the on-sale week.
    """
    codes = PublisherCodeNumber.objects.filter(
      number_type_id=1, deleted=False).only('issue_id', 'number')
    return issues.select_related('variant_of').prefetch_related(
      Prefetch('code_number', queryset=codes,
               to_attr='_story_search_publisher_codes'))


def _series_for_api(series):
    """
    Load with the series what SeriesSerializer reads of each one: country,
    language and, as active_issue_list, the issues of
    Series.active_issues().

    Used for the answers of one series, of the list of all series and of
    the search of series by name.
    """
    return series.select_related('country', 'language').prefetch_related(
      Prefetch('issue_set',
               queryset=_with_issue_descriptor(
                 Issue.objects.exclude(deleted=True)),
               to_attr='active_issue_list'))


def _has_non_bmp_characters(value):
    """
    Return True if value contains characters outside the Basic Multilingual
    Plane (e.g. emoji). Those need 4 bytes in UTF-8 and cannot be stored in, or
    compared against, the utf8mb3 name columns; MySQL raises error 1267
    ("Illegal mix of collations") for such a LIKE. Since no stored name can
    contain them, a search including them can never match anything.
    """
    return any(ord(char) > 0xFFFF for char in value)


class ReadOnlyModelView(mixins.RetrieveModelMixin,
                        viewsets.GenericViewSet):
    """
    A viewset that provides default `retrieve()` actions.
    """
    pass


class SeriesViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API endpoint that allows series to be viewed.
    """
    queryset = _series_for_api(Series.objects.filter(deleted=False))
    serializer_class = SeriesSerializer


class SeriesList(generics.ListAPIView):
    """
    API endpoint that allows series to be searched by name.
    """
    serializer_class = SeriesSerializer

    def get_queryset(self):
        name = self.kwargs['name']
        if _has_non_bmp_characters(name):
            return Series.objects.none()
        if 'year' in self.kwargs:
            year = self.kwargs['year']

            return _series_for_api(
              Series.objects.filter(name__icontains=name,
                                    year_began=year,
                                    deleted=False))
        return _series_for_api(
          Series.objects.filter(name__icontains=name,
                                deleted=False))


class IssueViewSet(ReadOnlyModelView):
    """
    API endpoint that allows Issue to be viewed.
    """
    queryset = Issue.objects.filter(deleted=False)
    serializer_class = IssueSerializer


class IssuesList(generics.ListAPIView):
    """
    API endpoint that allows an issue to be searched by series name, number,
    and year.
    """
    serializer_class = IssueOnlySerializer

    def get_queryset(self):
        name = self.kwargs['name']
        number = self.kwargs['number']
        if _has_non_bmp_characters(name) or _has_non_bmp_characters(number):
            return Issue.objects.none()
        if 'year' in self.kwargs:
            year = self.kwargs['year']

            return _with_issue_descriptor(
              Issue.objects.filter(series__name__icontains=name,
                                   number=number,
                                   key_date__startswith=year,
                                   deleted=False)).select_related('series')
        return _with_issue_descriptor(
          Issue.objects.filter(series__name__icontains=name,
                               number=number,
                               deleted=False)).select_related('series')


class IssuesByOnSaleWeek(generics.ListAPIView):
    """
    API endpoint that returns all issues on sale in a given ISO week.
    """
    serializer_class = IssueOnlySerializer

    def get_queryset(self):
        qs, _monday, _sunday = issues_for_iso_week(
            int(self.kwargs['year']), int(self.kwargs['week']))
        return _with_issue_descriptor(qs).select_related('series')


class SeriesOverviewList(generics.ListAPIView):
    """
    Returns the cover URL and longest comic story for each non-variant issue
    in a series, mirroring the data shown at /series/<id>/overview/.
    """
    serializer_class = SeriesOverviewItemSerializer

    def get_queryset(self):
        series_id = self.kwargs['series_id']
        series = get_object_or_404(Series, id=series_id, deleted=False)
        return (
            series.active_issues()
            .filter(variant_of=None)
            .prefetch_related(
                Prefetch(
                    'cover_set',
                    queryset=Cover.objects.filter(deleted=False)
                                          .order_by('position', 'id'),
                    to_attr='active_covers_list'
                ),
                Prefetch(
                    'story_set',
                    queryset=Story.objects.filter(type_id=19, deleted=False)
                    .order_by('-page_count', 'sequence_number')
                    .prefetch_related('credits__creator__creator'),
                    to_attr='longest_story_list'
                )
            )
            .select_related('series__publisher')
        )


class PublisherViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API endpoint that allows Publishers to be viewed.
    """
    queryset = Publisher.objects.filter(
      deleted=False).select_related('country')
    serializer_class = PublisherSerializer


# class BrandViewSet(viewsets.ReadOnlyModelViewSet):
#     """
#     API endpoint that allows Brands to be viewed.
#     """
#     queryset = Brand.objects.filter(deleted=False)
#     serializer_class = BrandSerializer


# class BrandGroupViewSet(viewsets.ReadOnlyModelViewSet):
#     """
#     API endpoint that allows BrandGroup to be viewed.
#     """
#     queryset = BrandGroup.objects.filter(deleted=False)
#     serializer_class = BrandGroupSerializer


# class IndiciaPublisherViewSet(viewsets.ReadOnlyModelViewSet):
#     """
#     API endpoint that allows IndiciaPublisher to be viewed.
#     """
#     queryset = IndiciaPublisher.objects.filter(deleted=False)
#     serializer_class = IndiciaPublisherSerializer
