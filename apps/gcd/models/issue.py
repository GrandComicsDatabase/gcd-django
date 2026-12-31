# -*- coding: utf-8 -*-
from datetime import date, timedelta
from calendar import monthrange
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericRelation
from django.db import models
from django.db.models import (
    Case, Prefetch, Q, Sum, Value, When, prefetch_related_objects)
from django.db.models.functions import Coalesce, NullIf
from django.utils.functional import cached_property
from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc
from django.utils.html import escape, format_html
from django.utils.translation import gettext as _
import django.urls as urlresolvers

import django_tables2 as tables

from django_mysql.models import GroupConcat

from taggit.managers import TaggableManager

from .gcddata import GcdData
from .publisher import IndiciaPublisher, Brand, IndiciaPrinter
from .image import Image
from .story import StoryType, STORY_TYPES, AD_TYPES, CreditType
from .creator import CreatorNameDetail
from .award import ReceivedAward
from .datasource import ExternalLink
from .support_tables import render_publisher, DailyChangesTable, \
                            TW_COLUMN_ALIGN_RIGHT, UncertainColumn

from apps.gcd.svg_icons import delete_icon_in_button, edit_icon_in_button

INDEXED = {
    'skeleton': 0,
    'some_data': 1,
    'partial': 2,
    'ten_percent': 3,
    'full': 10,
}

# 1: variant with cover artwork and cover image identical to base
# 2: variant with different scan, but cover artwork identical to base
# 3: variant with cover artwork different to base
VARIANT_COVER_STATUS = {
    1: 'No Difference',
    2: 'Only Scan Difference',
    3: 'Artwork Difference'
}


class VCS_Codes(models.IntegerChoices):
    NO_DIFFERENCE = 1
    ONLY_SCAN_DIFFERENCE = 2
    ARTWORK_DIFFERENCE = 3


class IssueRelationType(models.IntegerChoices):
    """
    The kind of the link of an issue to the issue in variant_of (#197).

    VARIANT: a variant of the issue. ALSO_KNOWN_AS: a record that names
    the issue in a second series (ballot 179); it holds only its series,
    number and place, the rest is read from the issue it links to.
    """
    VARIANT = 1, 'variant'
    ALSO_KNOWN_AS = 2, 'also known as'


def place_key_date():
    """
    Return the key date that places an issue in its series, as a query
    expression: its own, or for an also known as record, which holds
    none, the key date of the issue it names (#1179: the record sits at
    its place). An empty key date is NULL. Used by Details by Issue, its
    monthly timeline and the publication dates of a series; one join, no
    extra query.
    """
    return indexed_value('key_date')


def indexed_value(field, prefix=''):
    """
    Return a text field of an issue as a query expression: its own value,
    or for an also known as record, which holds none, the value of the
    issue it names. An empty value is NULL. The prefix leads to the issue
    from the model of the query, as in first_issue__ from a series.
    """
    return Coalesce(
        NullIf(prefix + field, Value('')),
        Case(When(**{
            prefix + 'relation_type': IssueRelationType.ALSO_KNOWN_AS},
            then=NullIf(prefix + 'variant_of__' + field, Value('')))))


def non_variants():
    """
    Return the condition for the issues that are not variants: those
    without a base issue and the also known as records, which have the
    issue they name in variant_of (#1179: these records are not variant
    issues). Used where the issues of a series are listed without their
    variants: the overview and its API, the dates of a series, the check
    for duplicate numbers and the import of my.comics.org.
    """
    return Q(variant_of=None) | Q(
        relation_type=IssueRelationType.ALSO_KNOWN_AS)


def issue_descriptor(issue):
    if issue.number == '[nn]' and issue.series.is_singleton:
        return ''
    if issue.title and issue.series.has_issue_title:
        title = ' - ' + issue.title
    else:
        title = ''
    if issue.display_volume_with_number:
        if issue.volume_not_printed:
            volume = '[v%s]' % issue.volume
        else:
            volume = 'v%s' % issue.volume
        return '%s#%s%s' % (volume, issue.number, title)
    return issue.number + title


class CodeNumberType(models.Model):
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_code_number_type'
        ordering = ['name']

    name = models.CharField(max_length=50, db_index=True, unique=True)

    def __str__(self):
        return self.name


class PublisherCodeNumber(GcdData):
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_issue_code_number'

    number = models.CharField(max_length=50, db_index=True)
    number_type = models.ForeignKey(CodeNumberType, on_delete=models.CASCADE)
    issue = models.ForeignKey('Issue', on_delete=models.CASCADE,
                              related_name='code_number')

    def __str__(self):
        return "%s: %s (%s)" % (self.issue, self.number,
                                self.number_type)


class IssueCredit(GcdData):
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_issue_credit'

    creator = models.ForeignKey(CreatorNameDetail, on_delete=models.CASCADE)
    credit_type = models.ForeignKey(CreditType, on_delete=models.CASCADE)
    issue = models.ForeignKey('Issue', on_delete=models.CASCADE,
                              related_name='credits')

    is_credited = models.BooleanField(default=False, db_index=True)

    uncertain = models.BooleanField(default=False, db_index=True)

    credited_as = models.CharField(max_length=255)

    # record for a wider range of work types, or how it is credited
    credit_name = models.CharField(max_length=255)

    is_sourced = models.BooleanField(default=False, db_index=True)
    sourced_by = models.CharField(max_length=255)

    def __str__(self):
        return "%s: %s (%s)" % (self.issue, self.creator, self.credit_type)


class Issue(GcdData):
    class Meta:
        app_label = 'gcd'
        indexes = [
            models.Index(
                fields=['deleted', 'series', 'sort_code', 'id'],
                name='gcd_issue_v2_browse_idx',
            ),
            models.Index(
                fields=['deleted', 'modified', 'id'],
                name='gcd_issue_v2_modified_idx',
            ),
            models.Index(
                fields=['deleted', 'variant_of', 'sort_code', 'id'],
                name='gcd_issue_v2_variant_idx',
            ),
            models.Index(
                fields=['relation_type', 'variant_of', 'deleted'],
                name='gcd_issue_relation_idx',
            ),
        ]
        ordering = ['series', 'sort_code']
        unique_together = ('series', 'sort_code')

    # Issue identification
    number = models.CharField(max_length=50, db_index=True)
    title = models.CharField(max_length=255, db_index=True)
    no_title = models.BooleanField(default=False, db_index=True)
    volume = models.CharField(max_length=50, db_index=True)
    no_volume = models.BooleanField(default=False, db_index=True)
    volume_not_printed = models.BooleanField(default=False)
    display_volume_with_number = models.BooleanField(default=False,
                                                     db_index=True)
    isbn = models.CharField(max_length=32, db_index=True)
    no_isbn = models.BooleanField(default=False, db_index=True)
    valid_isbn = models.CharField(max_length=13, db_index=True)
    variant_of = models.ForeignKey('self', on_delete=models.CASCADE, null=True,
                                   related_name='variant_set')
    variant_name = models.CharField(max_length=255)
    variant_cover_status = models.IntegerField(choices=VCS_Codes.choices,
                                               default=3, db_index=True)
    relation_type = models.IntegerField(choices=IssueRelationType.choices,
                                        default=IssueRelationType.VARIANT)
    barcode = models.CharField(max_length=38, db_index=True)
    no_barcode = models.BooleanField(default=False)
    rating = models.CharField(max_length=255, default='', db_index=True)
    no_rating = models.BooleanField(default=False, db_index=True)

    # Dates and sorting
    publication_date = models.CharField(max_length=255)
    key_date = models.CharField(max_length=10, db_index=True)
    on_sale_date = models.CharField(max_length=10, db_index=True)
    on_sale_date_uncertain = models.BooleanField(default=False)
    sort_code = models.IntegerField(db_index=True)
    indicia_frequency = models.CharField(max_length=255)
    no_indicia_frequency = models.BooleanField(default=False, db_index=True)

    # Price, page count and format fields
    price = models.CharField(max_length=255)
    page_count = models.DecimalField(max_digits=10, decimal_places=3,
                                     null=True)
    page_count_uncertain = models.BooleanField(default=False)

    editing = models.TextField()
    no_editing = models.BooleanField(default=False, db_index=True)
    notes = models.TextField()
    external_link = models.ManyToManyField(ExternalLink)

    keywords = TaggableManager()

    # Series and publisher links
    series = models.ForeignKey('Series', on_delete=models.CASCADE)
    indicia_publisher = models.ForeignKey(IndiciaPublisher,
                                          on_delete=models.CASCADE, null=True)
    indicia_pub_not_printed = models.BooleanField(default=False)
    brand_emblem = models.ManyToManyField(Brand)
    # brand = models.ForeignKey(Brand, on_delete=models.CASCADE, null=True,
    #                           related_name='issues_deprecated')
    no_brand = models.BooleanField(default=False, db_index=True)
    indicia_printer = models.ManyToManyField(IndiciaPrinter)
    indicia_printer_not_printed = models.BooleanField(default=False)
    indicia_printer_sourced_by = models.CharField(max_length=255)

    image_resources = GenericRelation(Image)

    awards = GenericRelation(ReceivedAward)

    # In production, this is a tinyint(1) because the set of numbers
    # is very small.  But syncdb produces an int(11).
    is_indexed = models.IntegerField(default=0, db_index=True)

    def delete(self):
        super().delete()
        # Revision statistics later save the cached parent instance.
        self.series.set_first_last_issues()

    @property
    def indicia_image(self):
        img = Image.objects.filter(
          object_id=self.id,
          deleted=False,
          content_type=ContentType.objects.get_for_model(self),
          type__id=1)
        if img:
            return img.get()
        else:
            return None

    @property
    def soo_image(self):
        img = Image.objects.filter(
          object_id=self.id,
          deleted=False,
          content_type=ContentType.objects.get_for_model(self),
          type__id=2)
        if img:
            return img.get()
        else:
            return None

    @property
    def from_reprints(self):
        return self.from_all_reprints.filter(target=None)

    @property
    def from_story_reprints(self):
        return self.from_reprints.exclude(origin=None)

    @property
    def from_issue_reprints(self):
        return self.from_reprints.filter(origin=None)

    @property
    def to_reprints(self):
        return self.to_all_reprints.filter(origin=None)

    @property
    def to_story_reprints(self):
        return self.to_reprints.exclude(target=None)

    @property
    def to_issue_reprints(self):
        return self.to_reprints.filter(target=None)

    @property
    def active_credits(self):
        return self.credits.exclude(deleted=True)

    def active_stories(self):
        return self.story_set.exclude(deleted=True)

    def _active_variants(self):
        return self.variant_set.exclude(deleted=True)

    def active_variants(self):
        return self._active_variants()

    def active_variant_issues(self):
        """
        The variants proper, without the also known as record; used where
        a variant is shown, counted or placed.
        """
        return self.active_variants().filter(
            relation_type=IssueRelationType.VARIANT)

    @property
    def is_also_known_as(self):
        """Whether this issue is the also known as record of another."""
        return self.relation_type == IssueRelationType.ALSO_KNOWN_AS

    @property
    def has_own_data(self):
        """
        Whether this issue holds issue data of its own. An also known as
        record holds only its series, number and place (#1179), so the
        rows of Details by Issue (gcd/bits/series_detail_row.html) leave
        its data cells empty, without the "?" of missing data.
        """
        return not self.is_also_known_as

    @property
    def indexed_issue(self):
        """
        The issue that holds the data: this one, or for an also known as
        record the issue it names (#1179: cover, sequences and issue data
        are shown from the indexed issue). Used where an issue is chosen,
        as for a cover, a reprint link, an award or a collection, and
        where the data of the issues of a series is shown.
        """
        return self.variant_of if self.is_also_known_as else self

    @cached_property
    def status_cover(self):
        """
        The cover that the cover status table of a series
        (gcd/bits/scan_tables.html) shows for this issue, which has no
        cover of its own: for an also known as record the first cover of
        the issue it names (#1179: the cover is shown from the indexed
        issue), else None, and the table offers the cover upload. Kept
        after the first read, as the table reads it for its colour and
        its link; the covers come from the prefetch of show_series.
        """
        if not self.is_also_known_as:
            return None
        return next(iter(self.variant_of.active_covers()), None)

    def active_awards(self):
        return self.awards.exclude(deleted=True)

    def active_printers(self):
        return self.indicia_printer.all()

    def active_code_numbers(self):
        return self.code_number.filter(deleted=False)

    def get_cover_sequence(self):
        """
        Return the first active cover sequence of the issue, for a variant
        without its own cover that of its base issue, or None. A table that
        prefetched the cover sequences as cover_sequence_list reads them
        from there.
        """
        if not self.variant_of or self.variant_cover_status == 3:
            issue = self
        else:
            issue = self.variant_of
        if hasattr(issue, 'cover_sequence_list'):
            cover = issue.cover_sequence_list
        else:
            cover = issue.active_stories()\
                         .filter(type=STORY_TYPES['cover'])\
                         .prefetch_related('credits__creator__creator')
        if cover:
            return cover[0]
        else:
            return None

    def shown_stories(self):
        """ returns cover sequence and story sequences """
        if self.variant_of:
            stories_from = self.variant_of
        else:
            stories_from = self
        stories = list(stories_from.active_stories()
                                   .order_by('sequence_number')
                                   .select_related('type', 'migration_status')
                                   .prefetch_related(
                                     'feature_name',
                                     'feature_logo__feature',
                                     'credits__creator__creator',
                                     'credits__creator__type'))
        cover_story = None
        if self.series.is_comics_publication or (
          self.series.has_about_comics is True and
          self.is_indexed == INDEXED['full']):
            if (len(stories) > 0) and stories[0].type_id == 6:
                cover_story = stories.pop(0)
            if self.variant_of:
                if self.variant_cover_status == 3:
                    if self.active_stories().count():
                        cover_story = self.active_stories()[0]
                    else:
                        cover_story = None
        return cover_story, stories

    def _active_covers(self):
        """
        Return the covers of the issue that are not deleted. A table that
        prefetched them as active_covers_list reads them from there.
        """
        if self.can_have_cover():
            if hasattr(self, 'active_covers_list'):
                return self.active_covers_list
            # 'issue' first, so the covers of variants joined to these
            # with | still come after them, as by the default ordering
            return self.cover_set.exclude(deleted=True) \
                                 .order_by('issue', 'position', 'id')
        else:
            return self.cover_set.none()

    def active_covers(self, stats=False):
        # check for variant with no image difference
        if self.variant_of and self.variant_cover_status == 1 and not stats:
            return self.variant_of.active_covers()
        return self._active_covers()

    def variant_covers(self):
        """ returns the images from the variant issues """
        from .cover import Cover
        if self.variant_of:
            # check for variant with no image difference
            if self.variant_cover_status == 1:
                return self.variant_of.variant_covers()
            else:
                variant_issues = list(self.variant_of.active_variants()
                                          .exclude(id=self.id)
                                          .values_list('id', flat=True))
        else:
            variant_issues = list(self.active_variants()
                                      .values_list('id', flat=True))
        variant_covers = Cover.objects.filter(issue__id__in=variant_issues)\
                                      .exclude(deleted=True)
        if self.variant_of:
            variant_covers |= self.variant_of.active_covers()
        return variant_covers

    def shown_covers(self):
        return self.active_covers(), self.variant_covers()

    def show_printer(self, url=True):
        first = True
        printers = ''
        for printer in self.active_printers():
            if first:
                first = False
            else:
                printers += '; '
            if url:
                printers += '<a href="%s">%s</a>' % (
                  printer.get_absolute_url(), esc(printer.name))
            else:
                printers += esc(printer.name)
        if self.indicia_printer_not_printed:
            printers += ' [not printed on item]'

        return mark_safe(printers)

    def show_brand_emblems(self):
        from apps.gcd.templatetags.display import absolute_url
        return mark_safe('; '.join(absolute_url(brand)
                                   for brand in self.brand_emblem.all()))

    def has_keywords(self):
        if self.series.is_singleton:
            return self.keywords.exists() or self.series.has_keywords()
        return self.keywords.exists()

    def has_content(self):
        """
        Simplifies UI checks for conditionals.  Content fields
        """
        return self.notes or \
            self.variant_of or \
            self.other_variants() or \
            self.has_keywords() or \
            self.has_reprints() or \
            self.active_awards().count()

    def has_covers(self):
        return self.can_have_cover() and self.active_covers().exists()

    def can_have_cover(self):
        if self.series.is_comics_publication:
            return True
        if self.is_indexed in [INDEXED['full'], INDEXED['ten_percent']]:
            return True
        else:
            return False

    def other_variants(self):
        if self.variant_of:
            variants = self.variant_of.active_variants().exclude(id=self.id)
        else:
            variants = self.active_variants()
        # an "also known as" record is the same issue, not a variant of it
        return list(variants.filter(relation_type=IssueRelationType.VARIANT))

    def also_known_as(self):
        """
        Return the record that names this issue in a second series, or None.

        Used by the issue page for its "Also known as" header line and by
        the editing page, which offers one such record per issue.
        """
        return self.variant_set.filter(
            deleted=False, relation_type=IssueRelationType.ALSO_KNOWN_AS) \
            .select_related('series__publisher').first()

    def _get_prev_next_issue(self):
        """
        Find the issues immediately before and after the given issue.
        """

        earlier_issues = self.series.active_base_issues()\
                             .filter(sort_code__lt=self.sort_code)\
                             .exclude(id=self.variant_of_id)
        earlier_issues = earlier_issues.order_by('-sort_code')
        prev_issue = earlier_issues.first()

        later_issues = self.series.active_base_issues()\
                           .filter(sort_code__gt=self.sort_code)
        later_issues = later_issues.order_by('sort_code')
        next_issue = later_issues.first()

        return [prev_issue, next_issue]

    def get_prev_next_issue(self):
        return self._get_prev_next_issue()

    def has_reprints(self, ignore=STORY_TYPES['preview']):
        """Simplifies UI checks for conditionals, notes and reprint fields"""
        return self.from_reprints.count() or \
            self.to_reprints.exclude(target__type__id=ignore).count()

    def has_variants(self):
        return self.active_variants().exists()

    def has_dependents(self):
        # what about award_revisions ?
        has_non_story_deps = (
            self.has_variants() or
            self.has_reprints(ignore=None) or
            self.cover_revisions.active_set().exists() or
            self.variant_revisions.active_set().exists() or
            self.origin_reprint_revisions.active_set().exists() or
            self.target_reprint_revisions.active_set().exists())
        if has_non_story_deps:
            return True

        for story in self.active_stories():
            has_story_deps = (
                story.has_reprints(notes=False) or
                story.origin_reprint_revisions.active_set().exists() or
                story.target_reprint_revisions.active_set().exists())
            if has_story_deps:
                return True

        return False

    def can_upload_variants(self):
        if self.has_covers():
            currently_deleting = self.revisions.active_set() \
                                               .filter(deleted=True).exists()
            return not currently_deleting
        else:
            return False

    def set_indexed_status(self):
        """
        Sets the index status and returns the resulting stat change value.

        The return value of this method is intended for use in adjusting
        the "issue indexes" stat count.  GCD model modules cannot import
        CountStats and set them directly due to circular dependencies.
        """
        was_indexed = self.is_indexed

        if not self.variant_of:
            is_indexed = INDEXED['skeleton']
            if Decimal(self.page_count or 0) > 0:
                # ads and blank
                FILTER_TYPES = AD_TYPES + [24]
                total_count = self.active_stories()\
                                  .exclude(type__id__in=FILTER_TYPES)\
                                  .aggregate(Sum('page_count'))[
                                    'page_count__sum']
                if total_count is None:
                    total_count = 0
                ad_count = self.active_stories()\
                               .filter(type__id__in=FILTER_TYPES)\
                               .aggregate(Sum('page_count'))['page_count__sum']
                if ad_count is None:
                    ad_count = 0
                if (total_count > 0 and
                        total_count >= Decimal('0.4') * self.page_count):
                    is_indexed = INDEXED['full']
                elif (total_count > 0 and
                      total_count >= Decimal('0.5') * (self.page_count
                                                       - ad_count)):
                    is_indexed = INDEXED['full']
                elif (total_count > 0 and
                        total_count >= Decimal('0.1') * (self.page_count
                                                         - ad_count)):
                    is_indexed = INDEXED['ten_percent']

            if is_indexed not in [INDEXED['full'], INDEXED['ten_percent']]:
                if self.active_stories()\
                       .filter(type=StoryType.objects.get(name='comic story'))\
                       .exists():
                    is_indexed = INDEXED['partial']
                elif self.active_stories()\
                         .exists():
                    is_indexed = INDEXED['some_data']
                elif self.has_reprints():
                    is_indexed = INDEXED['some_data']
            if is_indexed == INDEXED['full']:
                if self.page_count_uncertain or self.active_stories()\
                       .filter(page_count_uncertain=True).exists():
                    is_indexed = INDEXED['partial']

            if self.is_indexed != is_indexed:
                self.is_indexed = is_indexed
                self.save(update_fields=['is_indexed', 'modified'])
                if self.active_variants():
                    for variant in self.active_variants():
                        variant.is_indexed = is_indexed
                        variant.save(update_fields=['is_indexed', 'modified'])

        index_delta = 0
        if self.series.is_comics_publication:
            if not was_indexed and self.is_indexed:
                index_delta = 1
            elif was_indexed and not self.is_indexed:
                index_delta = -1
        return index_delta

    _update_stats = True

    def stat_counts(self):
        """
        Returns all count values relevant to this issue.

        Includes counts for the issue itself.

        Non-comics publications return statistics only for stories and covers,
        as non-comics issues do not count towards stats.

        Note that we have a special value "series issues", because non-variant
        issues are counted differently with respect to series than in general.
        A series always counts its own non-variant issues, even when the series
        is not a comics publication.
        """
        if self.deleted:
            return {}

        counts = {
            'stories': self.active_stories().count(),
            'covers': self.active_covers(stats=True).count(),
        }

        # Ensure the underlying Issue.stat_counts logic matches the bulk reset
        # script! Base issues always contribute +1 to their series count.
        # Standard variants return 0 to prevent inflating the base issue's
        # series count.
        # However, cross-series variants must return +1 to correctly populate
        # the isolated target series they reside in.
        if not self.variant_of_id or \
           self.series_id != self.variant_of.series_id:
            counts['series issues'] = 1

        if self.series.is_comics_publication:
            if self.variant_of_id:
                # an "also known as" record is not one more variant
                if self.relation_type == IssueRelationType.VARIANT:
                    counts['variant issues'] = 1
            else:
                counts['issues'] = 1
                if self.is_indexed > INDEXED['some_data']:
                    counts['issue indexes'] = 1
        return counts

    def get_absolute_url(self):
        return urlresolvers.reverse(
            'show_issue',
            kwargs={'issue_id': self.id})

    def _publisher_code_suffix(self):
        """Format the type-1 publisher code only when exactly one is active."""
        codes = getattr(self, '_series_detail_publisher_codes', None)
        if codes is None:
            codes = getattr(self, '_story_search_publisher_codes', None)
        if codes is not None:
            return "(%s)" % codes[0].number if len(codes) == 1 else ''

        active_codes = self.active_code_numbers().filter(number_type__id=1)
        if active_codes.count() == 1:
            return "(%s)" % active_codes.get().number
        return ''

    def _descriptor_addon(self, show_code=True):
        add_on = ''
        code_number = self._publisher_code_suffix() if show_code else ''
        if self.variant_name:
            add_on = "[%s]" % (self.variant_name)
        elif self.relation_type == IssueRelationType.VARIANT and \
                self.variant_of:
            add_on = "[unnamed variant]"
        if add_on and code_number:
            code_number = " " + code_number
        return "%s%s" % (add_on, code_number)

    @property
    def descriptor_addon(self):
        return self._descriptor_addon()

    @property
    def issue_page_descriptor(self):
        add_on = self._descriptor_addon(show_code=False)
        issue_descriptor = self.display_number
        if issue_descriptor and add_on:
            add_on = ' ' + add_on
        return "%s%s" % (issue_descriptor, add_on)

    @property
    def full_descriptor(self):
        add_on = self.descriptor_addon
        issue_descriptor = self.issue_descriptor
        if issue_descriptor and add_on:
            add_on = ' ' + add_on
        return "%s%s" % (issue_descriptor, add_on)

    @property
    def issue_descriptor(self):
        return issue_descriptor(self)

    @property
    def issue_descriptor_series_status(self):
        issue_descriptor = self.issue_descriptor
        code_number = self._publisher_code_suffix()
        if code_number:
            issue_descriptor += ' ' + code_number
        return issue_descriptor

    @property
    def display_full_descriptor(self):
        number = self.issue_descriptor
        if number:
            if self.descriptor_addon:
                return "#%s %s" % (number, self.descriptor_addon)
            else:
                return "#%s" % number
        else:
            return self.descriptor_addon

    @property
    def display_number(self):
        number = self.issue_descriptor
        if number:
            return '#' + number
        else:
            return ''

    def full_name(self, variant_name=True):
        if variant_name:
            number = self.display_full_descriptor
        else:
            number = self.display_number
        if number:
            number = ' ' + number
        return '%s%s' % (self.series.full_name(), number)

    def full_name_with_link(self, publisher=False, variant_name=False):
        name_link = self.series.full_name_with_link(publisher)
        if variant_name:
            number = self.display_full_descriptor
        else:
            number = self.display_number
        return mark_safe('%s <a href="%s">%s</a>' % (name_link,
                                                     self.get_absolute_url(),
                                                     esc(number)))

    @property
    def full_name_with_variant_link(self):
        return self.full_name_with_link(variant_name=True)

    def show_series_and_issue_link(self):
        issue_number = self.display_full_descriptor
        if issue_number:
            issue_number = '<a href="%s">%s</a>' % (self.get_absolute_url(),
                                                    issue_number)
        return mark_safe('<a href="%s">%s</a> (%s series) %s' %
                         (self.series.get_absolute_url(),
                          esc(self.series.name),
                          esc(self.series.display_year_began()),
                          issue_number))

    def short_name(self):
        if self.variant_name:
            return '%s %s [%s]' % (self.series.name,
                                   self.display_number,
                                   self.variant_name)
        else:
            return '%s %s' % (self.series.name, self.display_number)

    def object_page_name(self, issue_link=False):
        issue_number = self.issue_page_descriptor
        if self.series.is_singleton:
            return mark_safe('%s %s' % (self.series.name, issue_number))
        else:
            series = '<a href="%s">%s</a>' % (self.series.get_absolute_url(),
                                              self.series.name)
            if issue_link:
                return mark_safe('%s <a href="%s">%s</a>'
                                 % (series,
                                    self.get_absolute_url(),
                                    issue_number))
            else:
                return mark_safe('%s %s' % (series,
                                            issue_number))

    def object_page_name_with_issue_link(self):
        return self.object_page_name(issue_link=True)

    def __str__(self):
        if self.variant_name:
            return '%s %s [%s]' % (self.series, self.display_number,
                                   self.variant_name)
        else:
            return '%s %s' % (self.series, self.display_number)


def issues_for_iso_week(year, week):
    """
    Return a queryset of non-deleted Issues whose on_sale_date falls within
    the given ISO 8601 week (Monday–Sunday).

    Handles weeks that straddle a month boundary by splitting the filter
    into two ranges, avoiding partial on_sale_date strings being excluded.
    """
    # Gregorian calendar date of the first day of the given ISO year
    fourth_jan = date(year, 1, 4)
    year_start = fourth_jan - timedelta(fourth_jan.isoweekday() - 1)
    monday = year_start + timedelta(weeks=week - 1)
    sunday = monday + timedelta(days=6)
    if monday.month != sunday.month:
        endday = monday.replace(day=monthrange(monday.year, monday.month)[1])
        qs = Issue.objects.filter(on_sale_date__gte=monday.isoformat(),
                                  on_sale_date__lte=endday.isoformat())
        startday = sunday.replace(day=1)
        qs = qs | Issue.objects.filter(on_sale_date__gte=startday.isoformat(),
                                       on_sale_date__lte=sunday.isoformat())
    else:
        qs = Issue.objects.filter(on_sale_date__gte=monday.isoformat(),
                                  on_sale_date__lte=sunday.isoformat())
    return qs.filter(deleted=False), monday, sunday


##############################################################################
# Tables with Sorting
##############################################################################


class IssueColumn(tables.TemplateColumn):
    def value(self, record):
        return str(record)

    def order(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'series__sort_name',
                                       'series__year_began',
                                       'series__id',
                                       direction + 'sort_code')
        return (query_set, True)


class IssueTable(tables.Table):
    issue = IssueColumn(accessor='id', verbose_name='Issue',
                        template_name='gcd/bits/sortable_issue_entry.html',
                        )
    publication_date = tables.Column(verbose_name='Publication Date')
    on_sale_date = UncertainColumn(verbose_name='On-sale')

    class Meta:
        model = Issue
        fields = ('issue', 'publication_date', 'on_sale_date')

    def order_publication_date(self, query_set, is_descending):
        if is_descending:
            query_set = query_set.order_by(NullIf('key_date', Value(''))
                                           .desc(nulls_last=True),
                                           'series__sort_name',
                                           '-sort_code')
        else:
            query_set = query_set.order_by(NullIf('key_date', Value(''))
                                           .asc(nulls_last=True),
                                           'series__sort_name',
                                           'sort_code')
        return (query_set, True)

    def order_on_sale_date(self, query_set, is_descending):
        if is_descending:
            query_set = query_set.order_by(NullIf('on_sale_date', Value(''))
                                           .desc(nulls_last=True),
                                           NullIf('key_date', Value(''))
                                           .desc(nulls_last=True),
                                           'series__sort_name',
                                           '-sort_code')
        else:
            query_set = query_set.order_by(NullIf('on_sale_date', Value(''))
                                           .asc(nulls_last=True),
                                           NullIf('key_date', Value(''))
                                           .asc(nulls_last=True),
                                           'series__sort_name',
                                           'sort_code')
        return (query_set, True)


class IndexedIssueTable(IssueTable):
    """
    Issues that can hold an also known as record, which shows the dates of
    the issue it names and is sorted by them (#1179: issue data is shown
    from the indexed issue). In a table with several bases it is the last,
    whose columns count.
    """
    publication_date = tables.Column(
      accessor='indexed_issue__publication_date',
      verbose_name='Publication Date')
    on_sale_date = tables.Column(accessor='indexed_issue__on_sale_date',
                                 verbose_name='On-sale')

    @staticmethod
    def _order_by_dates(query_set, fields, is_descending):
        """
        Order by the dates of the indexed issues, those without last, then
        by series and place, and last by id: two series can have the same
        sort name, and an order is unique (#873).
        """
        dates = [indexed_value(field) for field in fields]
        if is_descending:
            order = [date.desc(nulls_last=True) for date in dates]
            order += ['series__sort_name', '-sort_code', '-id']
        else:
            order = [date.asc(nulls_last=True) for date in dates]
            order += ['series__sort_name', 'sort_code', 'id']
        return (query_set.order_by(*order), True)

    def order_publication_date(self, query_set, is_descending):
        """Order by the key date of the indexed issue."""
        return self._order_by_dates(query_set, ['key_date'], is_descending)

    def order_on_sale_date(self, query_set, is_descending):
        """Order by the on-sale date, then the key date."""
        return self._order_by_dates(query_set, ['on_sale_date', 'key_date'],
                                    is_descending)

    @staticmethod
    def _read_indexed_issues(rows):
        """Read the issues named by the records in `rows` at once."""
        # the rows of some tables are covers or items of a list
        prefetch_related_objects(
          [row.record for row in rows
           if getattr(row.record, 'is_also_known_as', False)],
          Prefetch('variant_of',
                   Issue.objects.select_related('series__publisher')))

    def before_render(self, request):
        """Read the issues named by the records of the page at once."""
        super().before_render(request)
        self._read_indexed_issues(self.paginated_rows)

    def as_values(self, exclude_columns=None):
        """Read those of all the rows for a download, which has no page."""
        self._read_indexed_issues(self.rows)
        return super().as_values(exclude_columns=exclude_columns)


class IssueCoverTable(IndexedIssueTable):
    cover = tables.Column(accessor='active_covers',
                          verbose_name='Cover', orderable=False)

    class Meta:
        model = Issue
        fields = ('cover', 'issue', 'publication_date', 'on_sale_date')
        row_attrs = {'class': 'w-[150px] md:w-[200px] shadow-md p-[2px]'}

    def render_cover(self, record):
        from apps.gcd.views.covers import get_image_tag
        issue = record.indexed_issue
        alt_text = 'Cover for %s' % issue.full_name()
        if issue.active_covers():
            cover = issue.active_covers()[0]
            cover_tag = '<a href="%s">%s</a>' % (issue.get_absolute_url(),
                                                 get_image_tag(cover,
                                                               zoom_level=2,
                                                 alt_text=alt_text))

        else:
            cover_tag = get_image_tag(cover=None, zoom_level=2,
                                      alt_text=alt_text,
                                      can_have_cover=issue.can_have_cover())
            cover_tag = '<a href="%s">%s</a>' % (issue.get_absolute_url(),
                                                 cover_tag)

        return mark_safe(cover_tag)


class ReadingOrderItemCoverTable(IssueCoverTable):
    issue = tables.Column(orderable=False)
    cover = tables.Column(accessor='issue__active_covers', orderable=False)
    story = tables.Column(orderable=False)
    publication_date = tables.Column(accessor='issue__publication_date',
                                     verbose_name='Publication Date',
                                     orderable=False)
    on_sale_date = UncertainColumn(accessor='issue__on_sale_date',
                                   verbose_name='On-sale', orderable=False)
    was_read = tables.Column(verbose_name='Read', orderable=False)
    edit_item = tables.Column(accessor='id',
                              attrs={"div": {"class": "mt-auto"}},
                              orderable=False)

    def __init__(self, *args, **kwargs):
        self.csrf_token = kwargs.pop('csrf_token')
        self.reading_order = kwargs.pop('reading_order')
        super().__init__(*args, **kwargs)
        if not self.reading_order.was_read_used or not self.csrf_token:
            self.columns.hide('was_read')
        if self.reading_order.items.filter(story__isnull=False).count() == 0:
            self.columns.hide('story')

    class Meta:
        fields = ('cover', 'issue', 'story', 'publication_date',
                  'on_sale_date')
        row_attrs = {'class': 'w-[154px] md:w-[204px] shadow-md p-[2px] '
                              'flex flex-col'}

    def render_cover(self, record):
        record = record.issue
        return super().render_cover(record)

    def render_edit_item(self, record):
        if self.csrf_token:
            delete_link = urlresolvers.reverse(
              "delete_reading_order_item",
              kwargs={'item_id': record.id,
                      'reading_order_id': self.reading_order.id})
            edit_link = urlresolvers.reverse(
              "edit_reading_order_item",
              kwargs={'item_id': record.id,
                      'reading_order_id': self.reading_order.id})
            confirm_text = "Remove <b>%s</b> from Reading List <b>%s</b> ??" %\
                           (esc(record.issue.full_name()),
                            esc(self.reading_order.name))
            return mark_safe('<btn class="btn-blue-editing inline-block w-24">'
                             '<a href="%s">%s Edit</a></btn>'
                             % (mark_safe(edit_link), edit_icon_in_button)) + \
                mark_safe('<btn class="btn-blue-editing inline-block w-24" '
                          'hx-headers=\'{"X-CSRFToken": "%s"}\' '
                          'hx-post="%s" '
                          'hx-confirm="%s">%s Remove</btn>'
                          % (self.csrf_token, mark_safe(delete_link),
                             mark_safe(confirm_text), delete_icon_in_button))
        else:
            return ''

    def render_story(self, record):
        from apps.gcd.templatetags.display import esc
        story = record.story
        if story:
            return mark_safe('<a href="%s">%s, %sp</a>' % (
              story.get_absolute_url(),
              esc(story.show_title()),
              esc(story.show_page_count())))
        else:
            return None

    def render_was_read(self, record):
        # check if user tracks read status and is reading list user
        if self.reading_order.was_read_used and self.csrf_token:
            if record.was_read:
                return 'was read'
            else:
                return 'was not read'
        return ''


class CollectionItemCoverTable(IssueCoverTable):
    """
    The items of a collection as a grid of covers. The cover and the name
    of an issue lead to the page of the item in the collection. The owner
    of the collection also gets a box that selects the item and a button
    that removes the item from it.
    """
    cover = tables.Column(accessor='issue__active_covers', orderable=False)
    issue = tables.Column(orderable=False)
    remove_item = tables.Column(accessor='id',
                                attrs={"div": {"class": "mt-auto"}},
                                orderable=False)

    def __init__(self, *args, **kwargs):
        """
        Takes the collection and the CSRF token of its owner; without the
        token the column of the boxes and remove buttons is hidden.
        """
        self.csrf_token = kwargs.pop('csrf_token')
        self.collection = kwargs.pop('collection')
        super().__init__(*args, **kwargs)
        if not self.csrf_token:
            self.columns.hide('remove_item')

    @staticmethod
    def name_lookups():
        """
        Returns the lookups that load for collection items what the full
        names of their issues read: publisher and base issue, and the
        active type 1 publisher codes as _publisher_code_suffix reads
        them. Used for the rows of this table and for the deleted issues
        that view_collection lists above it.
        """
        codes = PublisherCodeNumber.objects.filter(
          number_type_id=1, deleted=False).only('issue_id', 'number')
        return ['issue__series__publisher', 'issue__variant_of',
                models.Prefetch('issue__code_number', queryset=codes,
                                to_attr='_story_search_publisher_codes')]

    def paginate(self, *args, **kwargs):
        """
        Chooses the page as every table does, then loads what its rows
        show in a few queries, not per row: the names of the issues, and
        the covers of the issues and of their base issues. This is done
        on the rows, not with prefetch_related on the data: that makes a
        new queryset, which sorts and reads the items again when the view
        has already read them.
        """
        from apps.gcd.models.cover import Cover
        super().paginate(*args, **kwargs)
        covers = Cover.objects.filter(deleted=False).order_by(
          'position', 'id')
        # a variant can show the cover of its base issue
        models.prefetch_related_objects(
          [row.record for row in self.page.object_list],
          *self.name_lookups(), 'issue__variant_of__series',
          *[models.Prefetch(issue + 'cover_set', queryset=covers,
                            to_attr='active_covers_list')
            for issue in ['issue__', 'issue__variant_of__']])
        return self

    class Meta:
        fields = ('cover', 'issue')
        exclude = ('publication_date', 'on_sale_date')
        row_attrs = {'class': 'w-[154px] md:w-[204px] shadow-md p-[2px] '
                              'flex flex-col'}

    def item_url(self, record):
        """Returns the address of the page of the item in the collection."""
        return urlresolvers.reverse(
          'view_item', kwargs={'item_id': record.id,
                               'collection_id': self.collection.id})

    def render_cover(self, record):
        """
        Shows the first cover of the issue, linked to the item page. A cover
        with a limited display may only be shown small, so it is.
        """
        from apps.gcd.models.cover import ZOOM_SMALL, ZOOM_MEDIUM
        from apps.gcd.views.covers import get_image_tag
        issue = record.issue
        covers = issue.active_covers()
        cover = covers[0] if covers else None
        zoom_level = ZOOM_MEDIUM
        if cover and cover.limit_display:
            zoom_level = ZOOM_SMALL
        image = get_image_tag(cover, zoom_level=zoom_level,
                              alt_text='Cover for %s' % issue.full_name(),
                              can_have_cover=issue.can_have_cover())
        return format_html('<a href="{}">{}</a>', self.item_url(record),
                           image)

    def render_issue(self, record):
        """Shows the name of the issue, linked to the item page."""
        return format_html('<a href="{}">{}</a>', self.item_url(record),
                           record.issue.full_name())

    def render_remove_item(self, record):
        """
        Shows the box that selects the item for Move Selected and Remove
        Selected of the page, and the button that removes the item from
        the collection once the owner confirms it. The question goes in an
        attribute and is shown as HTML, so its markup is escaped once more
        for the attribute.
        """
        delete_link = urlresolvers.reverse(
          'delete_item', kwargs={'item_id': record.id,
                                 'collection_id': self.collection.id})
        question = format_html(
          _('Do you want to remove the issue <b>{issue}</b> from the '
            'collection <b>{collection}</b>?'),
          issue=record.issue.full_name(), collection=self.collection.name)
        return format_html(
          '<input type="checkbox" name="items" value="{}" aria-label="{}" '
          'class="h-4 w-4 border-gray-300 rounded"> '
          '<button type="button" class="btn-blue-editing inline-block w-24" '
          'hx-headers=\'{{"X-CSRFToken": "{}"}}\' hx-post="{}" '
          'hx-confirm="{}">{} {}</button>',
          record.id, record.issue.full_name(),
          self.csrf_token, delete_link, escape(question),
          mark_safe(delete_icon_in_button), _('Remove'))


class IssuePublisherTable(IndexedIssueTable):
    publisher = tables.Column(accessor='series__publisher',
                              verbose_name='Publisher')

    class Meta:
        model = Issue
        fields = ('publisher', 'issue', 'publication_date', 'on_sale_date')

    def order_publisher(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'series__publisher__name',
                                       direction + 'series__sort_name',
                                       direction + 'sort_code')
        return (query_set, True)

    def render_publisher(self, value):
        return render_publisher(value)

    def value_publisher(self, value):
        return str(value)


class DailyChangesIssueTable(IssuePublisherTable, DailyChangesTable):
    def __init__(self, *args, **kwargs):
        kwargs['column_to_count'] = 'issue'
        super().__init__(*args, **kwargs)

    class Meta:
        model = Issue
        fields = ('issue', 'publisher', 'publication_date', 'on_sale_date',
                  'change_history')


class IssueCoverPublisherTable(IssuePublisherTable, IssueCoverTable):
    class Meta(IssueCoverTable.Meta):
        fields = ('cover', 'publisher', 'issue', 'publication_date',
                  'on_sale_date')


class ISBNPublisherIssueTable(IssuePublisherTable):
    isbn = tables.Column(verbose_name="ISBN")

    class Meta:
        model = Issue
        fields = ('publisher', 'issue', 'isbn', 'publication_date',
                  'on_sale_date')


class BarcodePublisherIssueTable(IssuePublisherTable):
    barcode = tables.Column()

    class Meta:
        model = Issue
        fields = ('publisher', 'issue', 'barcode', 'publication_date',
                  'on_sale_date')


class IndiciaPublisherIssueTable(IssueTable):
    brand_emblem = tables.Column(accessor='brand_emblem',
                                 verbose_name="Publisher's Brand Emblem")

    class Meta:
        model = Issue
        fields = ('issue', 'publication_date', 'on_sale_date', 'brand_emblem')

    def order_brand_emblem(self, query_set, is_descending):
        direction = 'desc' if is_descending else 'asc'
        query_set = query_set.annotate(
            sorted_brand_emblem_name=GroupConcat('brand_emblem__name',
                                                 separator='; ',
                                                 ordering=direction))
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(
                direction + 'sorted_brand_emblem_name',
                direction + 'series__sort_name',
                direction + 'sort_code')
        return (query_set, True)

    def render_brand_emblem(self, value):
        from apps.gcd.templatetags.display import absolute_url
        return mark_safe('; '.join(absolute_url(brand_emblem)
                                   for brand_emblem in value.all()))

    def value_brand_emblem(self, value):
        return '; '.join(str(brand_emblem) for brand_emblem in value.all())


class IndiciaPublisherIssueCoverTable(IndiciaPublisherIssueTable,
                                      IssueCoverTable):
    class Meta:
        model = Issue
        fields = ('cover', 'issue', 'publication_date', 'on_sale_date',
                  'brand_emblem')
        row_attrs = {'class': 'w-[150px] md:w-[200px] shadow-md p-[2px]'}


class BrandEmblemIssueTable(IssueTable):
    indicia_publisher = tables.Column(accessor='indicia_publisher',
                                      verbose_name='Indicia Publisher',
                                      empty_values=())

    class Meta:
        model = Issue
        fields = ('issue', 'publication_date', 'on_sale_date',
                  'indicia_publisher')

    def order_indicia_publisher(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'indicia_publisher',
                                       direction + 'series__sort_name',
                                       direction + 'sort_code')
        return (query_set, True)

    def render_indicia_publisher(self, record):
        from apps.gcd.templatetags.display import absolute_url, \
                                                  show_indicia_pub
        from apps.gcd.templatetags.credits import get_country_flag
        return_val = show_indicia_pub(record)
        # TODO is this the right check?
        brand_groups = record.brand_emblem.all()\
                             .values_list('group__parent', flat=True)
        if record.series.publisher_id not in brand_groups:
            return_val += " (%s%s)" % (get_country_flag(record.series.publisher
                                                                     .country),
                                       absolute_url(record.series.publisher))
        return mark_safe(return_val)

    def value_indicia_publisher(self, value):
        return str(value)


class BrandEmblemIssueCoverTable(BrandEmblemIssueTable, IssueCoverTable):
    class Meta:
        model = Issue
        fields = ('cover', 'issue', 'publication_date', 'on_sale_date',
                  'indicia_publisher')
        row_attrs = {'class': 'w-[150px] md:w-[200px] shadow-md p-[2px]'}


class BrandGroupIssueTable(IndiciaPublisherIssueTable, BrandEmblemIssueTable):
    def __init__(self, *args, **kwargs):
        self.brand = kwargs.pop('brand')
        super().__init__(*args, **kwargs)

    def render_indicia_publisher(self, record):
        from apps.gcd.templatetags.display import absolute_url, \
                                                  show_indicia_pub
        from apps.gcd.templatetags.credits import get_country_flag
        return_val = show_indicia_pub(record)
        if record.series.publisher != self.brand.parent:
            return_val += " (%s%s)" % (get_country_flag(record.series.publisher
                                                                     .country),
                                       absolute_url(record.series.publisher))
        return mark_safe(return_val)


class BrandGroupIssueCoverTable(BrandGroupIssueTable, IssueCoverTable):
    class Meta:
        model = Issue
        fields = ('cover', 'issue', 'publication_date', 'on_sale_date',
                  'brand_emblem', 'indicia_publisher')
        row_attrs = {'class': 'w-[150px] md:w-[200px] shadow-md p-[2px]'}


class PublisherIssueTable(IndiciaPublisherIssueTable, BrandEmblemIssueTable,
                          IndexedIssueTable):
    def render_indicia_publisher(self, record):
        """An also known as record holds no indicia publisher: the
        default of the table, as its other empty cells."""
        if record.is_also_known_as:
            return self.default
        from apps.gcd.templatetags.display import show_indicia_pub
        return_val = show_indicia_pub(record)
        return mark_safe(return_val)

    def value_indicia_publisher(self, value):
        return str(value)


class PublisherIssueCoverTable(PublisherIssueTable, IssueCoverTable):
    class Meta:
        fields = ('cover', 'issue', 'publication_date', 'on_sale_date',
                  'brand_emblem', 'indicia_publisher')
        row_attrs = {'class': 'w-[150px] md:w-[200px] shadow-md p-[2px]'}


class SeriesDetailsIssueTable(PublisherIssueTable):
    # the cells of an also known as record stay empty here
    publication_date = tables.Column(verbose_name='Publication Date')
    on_sale_date = tables.Column(verbose_name='On-sale')
    indicia_frequency = tables.Column(verbose_name='Frequency')
    isbn = tables.Column(verbose_name='ISBN')
    key_date = tables.Column(verbose_name='Key Date')
    page_count = tables.Column(verbose_name='Pages')
    rating = tables.Column(verbose_name="Publisher's Age Guidelines")
    # empty_values=(): an indexed issue holds no variant_of, but its cell
    # names its record, read by render_also_known_as; the accessor is the
    # id, so that the row of a variant reads no issue of its own
    also_known_as = tables.Column(accessor='variant_of_id',
                                  verbose_name='Also Known As',
                                  orderable=False, empty_values=())

    def __init__(self, *args, **kwargs):
        exclude_columns = kwargs.pop('exclude_columns')
        super().__init__(*args, **kwargs)
        for column in exclude_columns:
            self.columns.hide(column)
            self.columns[column].column.exclude_from_export = True

    class Meta:
        model = Issue
        fields = ('key_date', 'publication_date', 'on_sale_date', 'volume',
                  'issue', 'title', 'indicia_publisher', 'brand_emblem',
                  'page_count', 'price', 'indicia_frequency', 'isbn',
                  'barcode', 'rating', 'also_known_as')

    def order_key_date(self, query_set, is_descending):
        """
        Order by key date; an also known as record, which holds no date,
        takes the key date of the issue it names (#1179: the record sits
        at its place in Details by Issue). One join, no extra query.
        """
        key_date = place_key_date()
        if is_descending:
            query_set = query_set.order_by(key_date.desc(nulls_last=True),
                                           'sort_code')
        else:
            query_set = query_set.order_by(key_date.asc(nulls_last=True),
                                           'sort_code')
        return (query_set, True)

    def render_isbn(self, value):
        from apps.gcd.templatetags.display import show_isbn
        return show_isbn(value)

    def render_issue(self, record):
        from apps.gcd.templatetags.display import absolute_url
        return absolute_url(record, descriptor=self.value_issue(record))

    def value_issue(self, record):
        number = "%s" % record.number
        if record.variant_name:
            number += ' [%s]' % record.variant_name
        return number

    def render_title(self, record):
        from apps.gcd.templatetags.display import absolute_url
        return absolute_url(record, descriptor=record.title)

    def render_page_count(self, record):
        from apps.gcd.templatetags.credits import show_page_count
        return show_page_count(record)

    @staticmethod
    def _known_as(record):
        """
        Return the "also known as" record of an indexed issue, or None.

        Read from `also_known_as_records`, which series_details prefetches
        for all the rows at once; a row without it has no record.
        """
        records = getattr(record, 'also_known_as_records', None)
        return records[0] if records else None

    def render_also_known_as(self, record):
        """
        Link the row of an "also known as" record to the issue it names,
        as series and number. The row of an indexed issue names its record
        as the issue page does: the series, linked, and the number. Other
        rows get the default of the tables.
        """
        if record.is_also_known_as:
            return format_html('<a href="{}">{}</a>',
                               record.variant_of.get_absolute_url(),
                               record.variant_of.full_name(
                                 variant_name=False))
        known_as = self._known_as(record)
        if known_as:
            return format_html('{} {}',
                               known_as.series.full_name_with_link(),
                               known_as.display_number)
        return self.default

    def value_also_known_as(self, record):
        """
        The issue named by an "also known as" record, or the record of an
        indexed issue, as series and number for the export.
        """
        if record.is_also_known_as:
            return record.variant_of.full_name(variant_name=False)
        known_as = self._known_as(record)
        if known_as:
            return known_as.full_name(variant_name=False)
        return ''


def _aligned_page_count(page_count, uncertain=None):
    """
    Return a page count whose decimal point lines up in a right-aligned
    column: invisible zeros fill it up to the three decimals a page count
    can have, and an invisible " ?" stands in for a missing uncertain mark
    where the column has such marks.
    """
    from apps.gcd.templatetags.credits import format_page_count
    number = format_page_count(page_count)
    if not number:
        return '?' if uncertain else ''
    _, point, decimals = number.partition('.')
    hidden = ('' if point else '.') + '0' * (3 - len(decimals))
    if uncertain is False:
        hidden += ' ?'
    shown = ' ?' if uncertain else ''
    if not hidden:
        return number + shown
    return format_html('{}<span class="invisible">{}</span>{}', number,
                       hidden, shown)


class SeriesIndexStatusTable(tables.Table):
    issue = tables.Column(accessor='number', order_by='sort_code',
                          verbose_name='Issue')
    page_count = tables.Column(verbose_name='Total Pages', empty_values=(),
                               attrs={'td': {'class': TW_COLUMN_ALIGN_RIGHT}})
    # the page sums of a variant are None: their render shows the default
    indexed_pages = tables.Column(verbose_name='Indexed Pages',
                                  empty_values=(),
                                  attrs={'td': {'class':
                                                TW_COLUMN_ALIGN_RIGHT}})
    comic_pages = tables.Column(verbose_name='Comic Pages', empty_values=(),
                                attrs={'td': {'class': TW_COLUMN_ALIGN_RIGHT}})
    ad_pages = tables.Column(verbose_name='Ad Pages', empty_values=(),
                             attrs={'td': {'class': TW_COLUMN_ALIGN_RIGHT}})
    unknown_credits = tables.Column(verbose_name='"?" Credits',
                                    attrs={'td': {'class':
                                                  TW_COLUMN_ALIGN_RIGHT}})
    cover_sequence = tables.BooleanColumn(verbose_name='Cover Sequence',
                                          yesno='Yes,No', null=True)
    cover_scan = tables.BooleanColumn(verbose_name='Cover Scan',
                                      yesno='Yes,No', null=True)
    other_scans = tables.Column(verbose_name='Other Scans')

    render_issue = SeriesDetailsIssueTable.render_issue
    value_issue = SeriesDetailsIssueTable.value_issue
    value_page_count = SeriesDetailsIssueTable.render_page_count

    def render_page_count(self, record):
        return _aligned_page_count(record.page_count,
                                   record.page_count_uncertain)

    def render_indexed_pages(self, value):
        if value is None:
            # the default of the tables, in line with the units digits
            return format_html('{}<span class="invisible">.000</span>',
                               self.default)
        return _aligned_page_count(value)

    def value_indexed_pages(self, value):
        from apps.gcd.templatetags.credits import format_page_count
        if value is None:
            return None
        return format_page_count(value)

    render_comic_pages = render_ad_pages = render_indexed_pages
    value_comic_pages = value_ad_pages = value_indexed_pages
