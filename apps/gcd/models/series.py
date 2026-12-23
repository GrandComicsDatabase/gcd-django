# -*- coding: utf-8 -*-

from django.db import models
from django.contrib.contenttypes.fields import GenericRelation
import django.urls as urlresolvers
from django.db.models import Count, Case, When, F, Q, OuterRef, Subquery
from django.db.models.functions import Cast, Coalesce, Substr
from django.template.defaultfilters import pluralize
from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc
from django.utils.functional import cached_property
import django_tables2 as tables

from taggit.managers import TaggableManager

from apps.stddata.models import Country, Language
from .gcddata import GcdData
from .publisher import Publisher, Brand, IndiciaPublisher
from .story import Story, AD_TYPES
from .issue import Issue, INDEXED
from .cover import Cover
from .seriesbond import SeriesRelativeBond
from .award import ReceivedAward
from .support_tables import render_publisher, TW_COLUMN_ALIGN_RIGHT, \
                            DailyChangesTable
from .datasource import ExternalLink


class SeriesPublicationType(models.Model):
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_series_publication_type'
        ordering = ['name']

    name = models.CharField(max_length=255, db_index=True)
    notes = models.TextField()

    def __str__(self):
        return self.name


class Series(GcdData):
    class Meta:
        app_label = 'gcd'
        ordering = ['sort_name', 'year_began']
        indexes = [
            models.Index(
                fields=['deleted', 'sort_name', 'year_began', 'id'],
                name='gcd_series_v2_browse_idx',
            ),
        ]

    # Core series fields.
    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, db_index=True)

    # The "format" field is a legacy field that is being split into
    # color, dimensions, paper_stock, binding, and publishing_format
    format = models.CharField(max_length=255, default='')
    color = models.CharField(max_length=255, default='')
    dimensions = models.CharField(max_length=255, default='')
    paper_stock = models.CharField(max_length=255, default='')
    binding = models.CharField(max_length=255, default='')
    publishing_format = models.CharField(max_length=255, default='')

    publication_type = models.ForeignKey(SeriesPublicationType,
                                         on_delete=models.CASCADE,
                                         null=True,
                                         blank=True)
    notes = models.TextField()
    external_link = models.ManyToManyField(ExternalLink)
    keywords = TaggableManager()

    year_began = models.IntegerField(db_index=True)
    year_ended = models.IntegerField(null=True)
    year_began_uncertain = models.BooleanField(default=False)
    year_ended_uncertain = models.BooleanField(default=False)
    is_current = models.BooleanField(default=False, db_index=True)
    publication_dates = models.CharField(max_length=255)

    first_issue = models.ForeignKey('Issue',
                                    on_delete=models.CASCADE,
                                    null=True,
                                    related_name='first_issue_series_set')
    last_issue = models.ForeignKey('Issue',
                                   on_delete=models.CASCADE,
                                   null=True,
                                   related_name='last_issue_series_set')
    issue_count = models.IntegerField(default=0)

    # Fields for tracking relationships between series.
    tracking_notes = models.TextField()

    awards = GenericRelation(ReceivedAward)

    # Fields for handling the presence of certain issue fields
    has_barcode = models.BooleanField(default=False)
    has_indicia_frequency = models.BooleanField(default=False)
    has_indicia_printer = models.BooleanField(default=False)
    has_isbn = models.BooleanField(default=False)
    has_issue_title = models.BooleanField(default=False)
    has_volume = models.BooleanField(default=False)
    has_rating = models.BooleanField(default=False)
    has_about_comics = models.BooleanField(default=False)
    has_publisher_code_number = models.BooleanField(default=False)

    is_comics_publication = models.BooleanField(default=False)
    is_singleton = models.BooleanField(default=False)

    # Fields related to cover image galleries.
    has_gallery = models.BooleanField(default=False, db_index=True)

    # Country and Language info.
    country = models.ForeignKey(Country, on_delete=models.CASCADE)
    language = models.ForeignKey(Language, on_delete=models.CASCADE)

    # Fields related to the publishers table.
    publisher = models.ForeignKey(Publisher, on_delete=models.CASCADE)

    def has_tracking(self):
        return self.tracking_notes or self.has_series_bonds()

    def has_series_bonds(self):
        return self.to_series_bond.exists() or self.from_series_bond.exists()

    def series_relative_bonds(self, **filter_args):
        """
        Returns an unsorted list (not queryset!) of SeriesRelativeBond objects.

        SeriesRelativeBonds are not database objects, but can be sorted
        uniformly and provide access to the underlying SeriesBond.

        Does *not* automatically call has_series_bonds.

        The rows come with what the sorting and the Tracking box of
        show_series_tracking read of them: bond type, series, issues and
        default issues with their series and publishers. Two queries for
        any number of bonds.
        """
        related = ('bond_type', 'origin__publisher', 'target__publisher',
                   'origin_issue__series__publisher',
                   'target_issue__series__publisher',
                   'origin__last_issue__series__publisher',
                   'target__first_issue__series__publisher')
        to_bonds = self.to_series_bond.filter(**filter_args)
        from_bonds = self.from_series_bond.filter(**filter_args)
        bonds = [SeriesRelativeBond(self, b)
                 for b in to_bonds.select_related(*related)]
        bonds.extend([SeriesRelativeBond(self, b)
                      for b in from_bonds.select_related(*related)])
        return bonds

    def has_dependents(self):
        # use active_issues() rather than issue_count to include variants.
        # TODO allow deletes of singletons with the issues, including
        #      all variants ?
        # return ((not self.is_singleton and self.active_issues().exists()) or
        return (self.active_issues().exists() or
                self.issue_revisions.active_set().exists() or
                self.has_series_bonds())

    def active_issues(self):
        return self.issue_set.exclude(deleted=True)

    def active_base_issues(self):
        """
        All base issues, plus variants whose base is not in this series.

        For the purpose of ensuring that each logical issue has
        a representative in a list, logical issues that do not have
        a base issue in this series need to be represented by a variant.
        """
        # TODO:  What happens if there are two variants in this series
        #        of the same logical issue that has its base in a
        #        different series?
        return self.active_issues().exclude(variant_of__series=self)

    def active_base_issues_variant_count(self):
        issues = self.active_base_issues().order_by('sort_code')
        issues = issues.annotate(
          variant_count=Count(Case(When(variant_set__deleted=False, then=1))))
        return issues

    def active_non_base_variants(self):
        """
        All non-base variants, including those with a base in another series.

        We want to be able to count all variant records related to this series,
        so we leave in the variants with bases in other series, as they can
        be further filtered out in cases where they are not desirable.
        """
        return self.active_issues().exclude(variant_of=None)

    def active_indexed_issues(self):
        return self.active_issues().filter(is_indexed__gt=INDEXED['some_data'])

    def set_first_last_issues(self):
        issues = self.active_issues().order_by('sort_code')
        if issues.count() == 0:
            self.first_issue = None
            self.last_issue = None
        else:
            self.first_issue = issues[0]
            self.last_issue = issues[len(issues) - 1]
        self.save(update_fields=['first_issue', 'last_issue', 'modified'])

    _update_stats = True

    def active_awards(self):
        return self.awards.exclude(deleted=True)

    def stat_counts(self):
        """
        Returns all count values relevant to this series.

        Includes a count for the series itself.

        Non-comics publications do not return series and issue
        counts as they do not contribute those types of statistics.
        Story and cover statistics are tracked for all publications.
        """
        if self.deleted:
            return {}

        counts = {
            'covers': self.scan_count,
            'stories': Story.objects.filter(issue__series=self)
                                    .exclude(deleted=True).count(),
        }
        if self.is_comics_publication:
            counts['series'] = 1
            # Need to filter out variants of bases in other series, which
            # are considered "base issues" with respect to this series.
            counts['issues'] = self.active_base_issues() \
                                   .filter(variant_of=None).count()
            counts['variant issues'] = self.active_non_base_variants().count()
            counts['issue indexes'] = self.active_indexed_issues().count()
        else:
            # Non comics publications do not count for global stats, but
            # for publisher series counts. But not for issue counts.
            # TODO correctly process this
            counts['publisher series'] = 1
        return counts

    def update_cached_counts(self, deltas, negate=False):
        """
        Updates the database fields that cache child object counts.

        Expects a deltas object in the form returned by stat_counts()
        methods, and also expected by CountStats.update_all_counts().

        In the case of series, there is only one local count (for issues).
        Note that we use 'series issues' rather than 'issues' for this
        count, because the series issue count tracks all non-variant issues,
        while all other issue counts ignore issues that are part of
        series that are not comics publications.
        """
        if negate:
            deltas = deltas.copy()
            for k, v in deltas.items():
                deltas[k] = -v

        # Don't apply F() if delta is 0, because we don't want
        # a lazy evaluation F-object result in a count field
        # if we don't absolutely need it.
        if deltas.get('series issues', 0):
            self.issue_count = F('issue_count') + deltas['series issues']

    def ordered_brands(self):
        """
        Provide information on publisher's brands in the order they first
        appear within the series.  Returned as a list so that the UI can check
        the length of the list and the contents with only one DB call.
        """
        return list(
          Brand.objects.filter(issue__series=self, issue__deleted=False)
          .annotate(first_by_brand=models.Min('issue__sort_code'),
                    used_issue_count=models.Count('issue'))
          .order_by('first_by_brand'))

    def brand_info_counts(self):
        """
        Simple method for the UI to use, as the UI can't pass parameters.
        """

        # There really should be a way to do this in one annotate clause, but I
        # can't figure it out and the ORM may just not do it. The SQL would be:
        # SELECT (brand_id IS NULL AND no_brand = 0) AS unknown, COUNT(*)
        #   FROM gcd_issue WHERE series_id=x GROUP BY unknown;
        # replacing x with the series id of course.
        return {
            'no_brand': self.active_issues().filter(no_brand=True).count(),
            'unknown': self.active_issues().filter(no_brand=False,
                                                   brand_emblem__isnull=True)
                                           .count(),
        }

    def ordered_indicia_publishers(self):
        """
        Provide information on indicia publishers in the order they first
        appear within the series.  Returned as a list so that the UI can check
        the length of the list and the contents with only one DB call.
        """
        return list(
          IndiciaPublisher.objects.filter(issue__series=self,
                                          issue__deleted=False)
          .annotate(first_by_ind_pub=models.Min('issue__sort_code'),
                    used_issue_count=models.Count('issue'))
          .order_by('first_by_ind_pub'))

    def indicia_publisher_info_counts(self):
        """
        Simple method for the UI to use.  Called _counts (plural) for symmetry
        with brand_info_counts which actually does return two counts.
        """
        return {
            'unknown': self.active_issues()
                           .filter(indicia_publisher__isnull=True).count(),
        }

    def get_ongoing_reservation(self):
        """
        TODO: Rethink usage of 1-1 relation.
        """
        try:
            return self.ongoing_reservation
        except models.ObjectDoesNotExist:
            return None

    def get_absolute_url(self):
        if self.id:
            return urlresolvers.reverse(
                'show_series',
                kwargs={'series_id': self.id})
        else:
            return ''

    def marked_scans_count(self):
        return Cover.objects.filter(issue__series=self, marked=True).count()

    @cached_property
    def scan_count(self):
        return Cover.objects.filter(issue__series=self, deleted=False).count()

    def issues_without_covers(self):
        issues = Issue.objects.filter(series=self).exclude(deleted=True)
        return issues.exclude(cover__isnull=False, cover__deleted=False)\
                     .distinct()

    @cached_property
    def scan_needed_count(self):
        return self.issues_without_covers().count() + self.marked_scans_count()

    @cached_property
    def issue_indexed_count(self):
        return self.active_base_issues()\
                   .filter(is_indexed__gt=INDEXED['some_data']).count()

    @cached_property
    def issues_to_migrate(self):
        stories = Story.objects.exclude(Q(script='')
                                        | Q(script__startswith='?')
                                        | Q(script__startswith='various'),
                                        Q(pencils='')
                                        | Q(pencils__startswith='?')
                                        | Q(pencils__startswith='various'),
                                        Q(inks='') | Q(inks__startswith='?')
                                        | Q(inks__startswith='various'),
                                        Q(colors='')
                                        | Q(colors__startswith='?')
                                        | Q(colors__startswith='various'),)\
                                        .filter(issue__series__id=self.id)\
                                        .exclude(type__in=AD_TYPES)\
                                        .filter(deleted=False)
        issues = self.active_issues().filter(id__in=set(stories.values_list(
                                                        'issue', flat=True)))
        issue_edits = self.active_issues().exclude(Q(editing='') |
                                                   Q(editing__startswith='?'))
        return issues | issue_edits

    @staticmethod
    def read_dated_ends(series_list):
        """
        Find the publication dates that start and end each of the series.

        They are those of the first and the last issue, unless a base
        issue has a key date from an earlier or a later year, within the
        years of the series. Such an issue can only exist if the series
        begins before the year of its first issue or ends after the year
        of its last one; one query reads the issues of all the series
        where this holds, so a list page costs one query at most. A
        current series ends at present: its end is None and its last
        issue is not read. Series that have their dates already are
        skipped; a series with fewer than two issues gets None, as its
        dates come from its only issue.
        """
        found = {}
        before, after = [], []
        for series in series_list:
            if hasattr(series, '_publication_ends'):
                continue
            if series.issue_count < 2:
                series._publication_ends = None
                continue
            start = series.first_issue
            end = None if series.is_current else series.last_issue
            found[series.pk] = series
            series._publication_ends = (
              start.publication_date, end.publication_date if end else None)
            first_year = start.key_date[:4]
            last_year = end.key_date[:4] if end else ''
            if str(series.year_began) < first_year:
                before.append(series.pk)
            if last_year and (not series.year_ended or
                              last_year < str(series.year_ended)):
                after.append(series.pk)
        if not before and not after:
            return

        def year(key_date):
            """The year of a key date, as a number."""
            return Cast(Substr(key_date, 1, 4), models.IntegerField())

        issues = Issue.objects.annotate(year=year('key_date')).filter(
          series=OuterRef('pk'), deleted=False, variant_of=None,
          year__gte=OuterRef('year_began'), year__lte=OuterRef('upper'))
        earliest = issues.filter(year__lt=OuterRef('first_year')).order_by(
          'key_date', 'sort_code').values('publication_date')[:1]
        latest = issues.filter(year__gt=OuterRef('last_year')).order_by(
          '-key_date', '-sort_code').values('publication_date')[:1]
        dates = Series.objects.filter(pk__in=before + after).annotate(
          upper=Coalesce('year_ended', 9999),
          first_year=year('first_issue__key_date'),
          last_year=year('last_issue__key_date'),
        ).annotate(
          start=Case(When(pk__in=before, then=Subquery(earliest))),
          end=Case(When(pk__in=after, then=Subquery(latest))),
        ).values_list('pk', 'start', 'end')
        for pk, start, end in dates:
            old_start, old_end = found[pk]._publication_ends
            found[pk]._publication_ends = (
              old_start if start is None else start,
              old_end if end is None else end)

    def _dated_ends(self):
        """
        Return the publication dates that start and end the series, read
        by read_dated_ends for this series alone if no list read them.
        """
        if not hasattr(self, '_publication_ends'):
            Series.read_dated_ends([self])
        return self._publication_ends

    def _date_uncertain(self, flag):
        return ' ?' if flag else ''

    def display_publication_dates(self):
        if not self.issue_count:
            return '%s%s' % (str(self.year_began),
                             self._date_uncertain(self.year_began_uncertain))
        elif self.issue_count == 1:
            if self.first_issue.publication_date:
                return self.first_issue.publication_date
            else:
                return '%s%s' % (str(self.year_began),
                                 self._date_uncertain(
                                   self.year_began_uncertain))
        else:
            start, end = self._dated_ends()
            if start:
                date = '%s - ' % start
            else:
                date = '%s%s - ' % (self.year_began,
                                    self._date_uncertain(
                                      self.year_began_uncertain))
            if self.is_current:
                date += 'present'
            elif end:
                date += end
            elif self.year_ended:
                date += '%s%s' % (str(self.year_ended),
                                  self._date_uncertain(
                                    self.year_ended_uncertain))
            else:
                date += '?'
            return date

    def search_result_name(self):
        if self.issue_count <= 1 and not self.is_current:
            date = '%s%s' % (str(self.year_began),
                             self._date_uncertain(self.year_began_uncertain))
        else:
            date = '%s%s - ' % (self.year_began,
                                self._date_uncertain(
                                  self.year_began_uncertain))
            if self.is_current:
                date += 'Present'
            elif self.year_ended:
                date += '%s%s' % (str(self.year_ended),
                                  self._date_uncertain(
                                    self.year_ended_uncertain))
            else:
                date += '?'

        if self.is_singleton:
            issues = ''
        else:
            issues = '%d issue%s in' % (self.issue_count,
                                        pluralize(self.issue_count))

        return '%s %s (%s) %s %s' % (self.name, self.short_pub_type(),
                                     self.publisher, issues, date)

    def short_pub_type(self):
        if self.publication_type:
            return '[' + self.publication_type.name[0] + ']'
        else:
            return ''

    def full_name(self):
        return '%s (%s, %s%s series)' % (self.name, self.publisher,
                                         self.year_began,
                                         self._date_uncertain(
                                           self.year_began_uncertain))

    def full_name_with_link(self, publisher=False):
        if publisher:
            name_link = '<a href="%s">%s</a> (<a href="%s">%s</a>,' \
                        ' %s%s series)' \
              % (self.get_absolute_url(), esc(self.name),
                 self.publisher.get_absolute_url(), self.publisher,
                 self.year_began,
                 self._date_uncertain(self.year_began_uncertain))
        else:
            name_link = '<a href="%s">%s</a>' % (self.get_absolute_url(),
                                                 esc(self.full_name()))
        return mark_safe(name_link)

    def cover_status_info(self):
        if not self.issue_count or not self.is_comics_publication:
            return "No Covers"
        else:
            gallery_url = urlresolvers.reverse("series_covers",
                                               kwargs={'series_id': self.id})
            table_url = urlresolvers.reverse("series_scan_table",
                                             kwargs={'series_id': self.id})
            if not self.scan_needed_count:
                return mark_safe('<a href="%s">Gallery (%d)</a>' % (
                  gallery_url, self.scan_count))
            elif self.has_gallery:
                return mark_safe(
                  '<a href="%s">Have %d</a> (<a href="%s">Need %d</a>)'
                  % (gallery_url,
                     self.scan_count,
                     table_url,
                     self.scan_needed_count))
            else:
                return mark_safe('<a href="%s">Add</a>' % (table_url))

    def object_markdown_name(self):
        return self.full_name()

    def __str__(self):
        return '%s (%s%s series)' % (self.name, self.year_began,
                                     self._date_uncertain(
                                       self.year_began_uncertain))


class CoversColumn(tables.Column):
    def render(self, record):
        return record.cover_status_info()

    def value(self, record):
        return record.scan_count


class PublishedColumn(tables.Column):
    def render(self, record, table):
        """
        Show the publication dates. The first row reads those of all the
        rows of its page, or of the whole table when it is exported.
        """
        if not hasattr(record, '_publication_ends'):
            records = [row.record for row in table.paginated_rows]
            if not any(other is record for other in records):
                records = [row.record for row in table.rows]
            Series.read_dated_ends(records)
        return record.display_publication_dates()


class SeriesTable(tables.Table):
    name = tables.Column(verbose_name='Series')
    year_began = tables.Column(accessor='year_began', verbose_name='Year')
    issue_count = tables.Column(verbose_name='Issues',
                                initial_sort_descending=True,
                                attrs={'td': {'class':
                                              TW_COLUMN_ALIGN_RIGHT}})
    covers = CoversColumn(accessor='scan_count',
                          initial_sort_descending=True,
                          attrs={'td': {'class':
                                        TW_COLUMN_ALIGN_RIGHT}})
    published = PublishedColumn(accessor='year_began',
                                orderable=False,
                                verbose_name='Published',
                                attrs={'td': {'class':
                                              TW_COLUMN_ALIGN_RIGHT}})

    class Meta:
        model = Series
        fields = ('name', 'year_began', 'issue_count', 'covers', 'published')

    def order_covers(self, query_set, is_descending):
        """
        Order the series by their covers that are not deleted.

        A subquery counts the covers of each series, so the series rows
        are not joined with their issues and covers and then grouped.
        It counts all the covers of a series, as the Covers column shows
        them, also when a search has filtered the issues. Equal counts
        follow the sort name, the year and the id, so that the order is
        unique and each series stays on one page of the list.
        """
        covers = (Cover.objects.filter(issue__series=OuterRef('pk'),
                                       deleted=False)
                  .order_by().values('issue__series')
                  .annotate(count=Count('pk')).values('count'))
        query_set = query_set.annotate(
          covers=Coalesce(Subquery(covers), 0))
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'covers',
                                       'sort_name',
                                       'year_began',
                                       'id')
        return (query_set, True)

    def order_name(self, QuerySet, is_descending):
        """
        Order the series of the Series column by their sort name; equal
        names follow the year and the id, so that the order is unique.
        """
        QuerySet = QuerySet.order_by(('-' if is_descending else '')
                                     + 'sort_name', 'year_began', 'id')
        return (QuerySet, True)

    def order_year_began(self, QuerySet, is_descending):
        """
        Order the series of the Year column by their first year; equal
        years follow the sort name and the id.
        """
        QuerySet = QuerySet.order_by(('-' if is_descending else '')
                                     + 'year_began', 'sort_name', 'id')
        return (QuerySet, True)

    def order_issue_count(self, QuerySet, is_descending):
        """
        Order the series of the Issues column by their issue count;
        equal counts follow the sort name, the year and the id.
        """
        QuerySet = QuerySet.order_by(('-' if is_descending else '')
                                     + 'issue_count', 'sort_name',
                                     'year_began', 'id')
        return (QuerySet, True)

    def render_issue_count(self, record):
        return '%d issues (%d indexed)' % (record.issue_count,
                                           record.issue_indexed_count)

    def render_name(self, record):
        name_link = '<a href="%s">%s</a> %s' % (record.get_absolute_url(),
                                                esc(record.name),
                                                record.short_pub_type())
        return mark_safe(name_link)

    def value_name(self, value):
        return str(value)

    # The series of one read of the counts (read_counts), far below the
    # about 13,000 ids that the range optimizer of MySQL holds by
    # default: a longer list of ids is read by a scan of the table.
    counts_chunk = 1000

    def before_render(self, request):
        """
        Read the counts that the Issues and Covers columns show for the
        rows of the page (read_counts). A download does not render the
        table: as_values reads them for its rows.
        """
        super().before_render(request)
        if hasattr(self, 'page'):
            # The rows of the page, after sorting and pagination.
            self.read_counts(self.paginated_rows, cover_status=True)

    def as_values(self, exclude_columns=None):
        """
        Give the rows of a download (?_export, TableExport) after the
        counts of the Issues and Covers columns of all its rows are read
        (read_counts). A download writes the covers as a number
        (CoversColumn.value), so the status of the covers is not read.
        """
        self.read_counts(self.rows, cover_status=False)
        yield from super().as_values(exclude_columns)

    def read_counts(self, rows, cover_status):
        """
        Read the counts that the Issues and Covers columns show for
        rows, those of a page or of a download, in three queries
        (two without cover_status) for each counts_chunk records,
        whatever the number of rows, and keep them on the rows, where
        scan_count, scan_needed_count and issue_indexed_count would read
        them one row at a time.

        Tables without these columns read nothing, not even the rows.
        """
        if 'covers' not in self.columns and 'issue_count' not in \
                self.columns:
            return
        records = [row.record for row in rows]
        for start in range(0, len(records), self.counts_chunk):
            self._read_chunk_counts(
              records[start:start + self.counts_chunk], cover_status)

    def _read_chunk_counts(self, records, cover_status):
        """
        Read the counts of read_counts for the records of one chunk; the
        cover status, scan_needed_count, only with cover_status, for the
        comics publications with issues, as cover_status_info shows it.
        """
        series_ids = [record.pk for record in records]
        cover_status_ids = {record.pk for record in records
                            if cover_status and record.issue_count and
                            record.is_comics_publication}
        database = records[0]._state.db

        # As scan_count and marked_scans_count: a deleted cover is not
        # counted as a scan, a marked cover is counted as marked.
        covers = (Cover.objects.using(database)
                  .filter(issue__series_id__in=series_ids).order_by()
                  .values('issue__series_id')
                  .annotate(scans=Count('pk', filter=Q(deleted=False)),
                            marked=Count('pk', filter=Q(marked=True))))
        cover_counts = {series_id: (scans, marked)
                        for series_id, scans, marked in
                        covers.values_list('issue__series_id', 'scans',
                                           'marked')}
        issues = (Issue.objects.using(database).filter(deleted=False)
                  .order_by())
        # An empty cover_status_ids sends no query: Django answers an
        # empty __in filter with no rows.
        missing_counts = dict(
            issues.filter(series_id__in=cover_status_ids)
            .exclude(cover__isnull=False, cover__deleted=False)
            .values('series_id').annotate(total=Count('pk', distinct=True))
            .values_list('series_id', 'total')
        )
        indexed_counts = dict(
            issues.filter(series_id__in=series_ids,
                          is_indexed__gt=INDEXED['some_data'])
            # An issue is a base for this Series if it is not a variant or
            # if its base issue belongs to a different Series.
            .exclude(variant_of__series_id=F('series_id'))
            .values('series_id').annotate(total=Count('pk'))
            .values_list('series_id', 'total')
        )

        # Seed the cached properties of the rows of this page only.
        for record in records:
            record.scan_count, marked = cover_counts.get(record.pk, (0, 0))
            if record.pk in cover_status_ids:
                record.scan_needed_count = (
                  missing_counts.get(record.pk, 0) + marked)
            record.issue_indexed_count = indexed_counts.get(record.pk, 0)


class SeriesPublisherTable(SeriesTable):
    publisher = tables.Column(accessor='publisher',
                              verbose_name='Publisher')

    class Meta:
        model = Series
        fields = ('name', 'year_began', 'publisher', 'issue_count', 'covers',
                  'published')

    def order_publisher(self, query_set, is_descending):
        query_set = query_set.annotate(publisher_name=F('publisher__name'))
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'publisher_name',
                                       'sort_name', 'id')
        return (query_set, True)

    def render_publisher(self, value):
        return render_publisher(value)

    def value_publisher(self, value):
        return str(value)


class TypedSeriesPublisherTable(SeriesPublisherTable):
    """
    Batch the counts used when rendering a typed Series search page and
    the series of a keyword, which shows them without the publisher.
    """

    class Meta(SeriesPublisherTable.Meta):
        pass


class CharacterSeriesTable(SeriesPublisherTable):
    appearances_count = tables.Column(accessor='appearances_count',
                                      verbose_name='Issues',
                                      initial_sort_descending=True)
    covers = None
    published = None
    first_appearance = tables.Column(verbose_name='First Appearance')
    issue_count = None

    def __init__(self, *args, **kwargs):
        self.character = kwargs.pop('character')
        self.universe_id = kwargs.pop('universe_id', None)
        self.resolve_name = 'character'
        super(SeriesTable, self).__init__(*args, **kwargs)

    class Meta:
        model = Series
        fields = ('name', 'year_began', 'publisher', 'first_appearance')

    def order_appearances_count(self, QuerySet, is_descending):
        if is_descending:
            QuerySet = QuerySet.order_by('-appearances_count', 'sort_name',
                                         'year_began', 'id')
        else:
            QuerySet = QuerySet.order_by('appearances_count', 'sort_name',
                                         'year_began', 'id')
        return (QuerySet, True)

    def render_first_appearance(self, value):
        return value[:4]

    def render_appearances_count(self, record):
        if (self.resolve_name in ('character', 'group') and
                self.universe_id is not None):
            url = urlresolvers.reverse(
              '%s_origin_universe_issues_per_series' % self.resolve_name,
              kwargs={'series_id': record.id,
                      '%s_id' % self.resolve_name:
                      getattr(self, self.resolve_name).id,
                      'universe_id': self.universe_id})
        else:
            url = urlresolvers.reverse(
              '%s_issues_per_series' % self.resolve_name,
              kwargs={'series_id': record.id,
                      '%s_id' % self.resolve_name:
                      getattr(self, self.resolve_name).id})
        return mark_safe('<a href="%s">%s</a>' % (url,
                                                  record.appearances_count))

    def value_appearances_count(self, record):
        return record.appearances_count


class GroupSeriesTable(CharacterSeriesTable):
    def __init__(self, *args, **kwargs):
        self.group = kwargs.pop('group')
        self.universe_id = kwargs.pop('universe_id', None)
        self.resolve_name = 'group'
        super(SeriesTable, self).__init__(*args, **kwargs)


class CreatorSeriesTable(SeriesPublisherTable):
    credits_count = tables.Column(accessor='issue_credits_count',
                                  verbose_name='Issues',
                                  initial_sort_descending=True)
    covers = None
    published = None
    first_credit = tables.Column(verbose_name='First Credit')
    issue_count = None
    role = tables.Column(accessor='script', orderable=False)

    def __init__(self, *args, **kwargs):
        self.creator = kwargs.pop('creator')
        self.resolve_name = 'creator'
        super(SeriesTable, self).__init__(*args, **kwargs)

    class Meta:
        model = Series
        fields = ('name', 'year_began', 'publisher', 'first_credit')

    def order_credits_count(self, QuerySet, is_descending):
        if is_descending:
            QuerySet = QuerySet.order_by('-issue_credits_count', 'sort_name',
                                         'year_began', 'id')
        else:
            QuerySet = QuerySet.order_by('issue_credits_count', 'sort_name',
                                         'year_began', 'id')
        return (QuerySet, True)

    def render_first_credit(self, value):
        return value[:4]

    def render_credits_count(self, record):
        url = urlresolvers.reverse(
                'creator_series_issues',
                kwargs={'series_id': record.id,
                        '%s_id' % self.resolve_name:
                        getattr(self, self.resolve_name).id})
        return mark_safe('<a href="%s">%s</a>' % (url,
                                                  record.issue_credits_count))

    def value_credits_count(self, record):
        return record.issue_credits_count

    def render_role(self, record):
        role = ''
        if record.script:
            role = 'script (%d); ' % record.script
        if record.pencils:
            role += 'pencils (%d); ' % record.pencils
        if record.inks:
            role += 'inks (%d); ' % record.inks
        if record.colors:
            role += 'colors (%d); ' % record.colors
        if record.letters:
            role += 'letters (%d); ' % record.letters
        return role[:-2]


class DailyChangesSeriesTable(SeriesPublisherTable, DailyChangesTable):
    class Meta:
        model = Series
        fields = ('name', 'year_began', 'publisher', 'issue_count', 'covers',
                  'published', 'change_history')
