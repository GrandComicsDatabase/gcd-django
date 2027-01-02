# -*- coding: utf-8 -*-
from django.conf import settings
from django.db import models
from django.utils.html import format_html
from django.db.models import F, OuterRef, Prefetch, Q, Subquery
from django.utils.safestring import mark_safe
import django.urls as urlresolvers
from django.template import engines

import django_tables2 as tables

from .gcddata import GcdLink
from .story import StoryCharacter
from .issue import (Issue, IssueTable, IssuePublisherTable, IssueColumn,
                    PublisherCodeNumber, VCS_Codes)

# TODO: should not be importing oi app into gcd app, dependency should be
# the other way around.  Probably.
from apps.oi import states
from .support_tables import UncertainColumn

ZOOM_SMALL = 1
ZOOM_MEDIUM = 2
ZOOM_LARGE = 4


class Cover(models.Model):
    class Meta:
        app_label = 'gcd'
        ordering = ['issue']
        get_latest_by = "id"
        permissions = (
            ('can_upload_cover', 'can upload cover'),
        )

    # Cover belongs to an issue
    issue = models.ForeignKey(Issue, on_delete=models.CASCADE)

    # Fields directly related to cover images
    marked = models.BooleanField(default=False)
    limit_display = models.BooleanField(default=False)
    is_wraparound = models.BooleanField(default=False)
    front_left = models.IntegerField(null=True, blank=True, default=0)
    front_right = models.IntegerField(null=True, blank=True, default=0)
    front_bottom = models.IntegerField(null=True, blank=True, default=0)
    front_top = models.IntegerField(null=True, blank=True, default=0)

    # Fields related to change management.
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True, db_index=True)
    last_upload = models.DateTimeField(null=True, db_index=True)

    reserved = models.BooleanField(default=False, db_index=True)
    deleted = models.BooleanField(default=False, db_index=True)

    # The pages of an issue and the API show its covers by position, lowest
    # first, then as uploaded; galleries over many issues keep the plain
    # order. Every cover starts at 0. Show first sets the position of the
    # chosen cover to one less than the lowest of the issue, so once set
    # the values are negative, unlike the other sort fields, and a cover
    # uploaded later, at 0, still comes last.
    position = models.SmallIntegerField(default=0)

    @property
    def sort_code(self):
        return self.issue.sort_code

    def base_dir(self):
        return settings.MEDIA_ROOT + settings.COVERS_DIR + \
          str(int(self.id/1000))

    def get_absolute_url(self):
        return urlresolvers.reverse(
          'issue_cover_view',
          kwargs={'issue_id': self.issue.id, 'size': ZOOM_LARGE})

    def get_base_url(self, image_server_url=settings.IMAGE_SERVER_URL):
        return image_server_url + settings.COVERS_DIR + \
          str(int(self.id/1000))

    def get_status_url(self):
        if self.marked and not settings.NO_OI and not settings.MYCOMICS:
            return urlresolvers.reverse(
                'replace_cover',
                kwargs={'cover_id': self.id})
        else:
            return urlresolvers.reverse(
                'issue_cover_view',
                kwargs={'issue_id': self.issue.id, 'size': ZOOM_LARGE})

    def get_cover_color(self):
        if self.marked:
            return 'bg-green-300'
        return 'bg-green-600'

    def delete(self):
        self.deleted = True
        self.marked = False
        self.reserved = False
        self.save()

    def deletable(self):
        return self.revisions.filter(changeset__state__in=states.ACTIVE)\
                             .count() == 0

    def approved_changesets(self):
        from apps.oi.models import Changeset
        revision_ids = self.revisions.values_list('changeset__id', flat=True)
        return Changeset.objects.filter(id__in=revision_ids, state=5)\
                                .order_by('-modified')

    def __str__(self):
        return '%s %s cover' % (self.issue.series, self.issue.display_number)


def box_covers(issue):
    """
    The covers on which the characters of the cover sequence of an issue
    can be marked: those of the issue and those of its variants with only a
    scan difference, which show the same art and use its cover sequence.
    """
    return Cover.objects.filter(
      Q(issue=issue)
      | Q(issue__variant_of=issue,
          issue__variant_cover_status=VCS_Codes.ONLY_SCAN_DIFFERENCE),
      deleted=False)


def with_issue_names(queryset, *covers):
    """
    The queryset with what the full names of the issues of its covers show,
    their publisher code numbers included, read at once for all of them.
    Each of covers is the path to a cover, '' for a queryset of covers.
    """
    codes = PublisherCodeNumber.objects.filter(
      number_type_id=1, deleted=False).only('issue_id', 'number')
    for cover in covers:
        issue = cover + 'issue__'
        queryset = queryset.select_related(
          issue + 'series__publisher', issue + 'variant_of')\
          .prefetch_related(Prefetch(
            issue + 'code_number', queryset=codes,
            to_attr='_story_search_publisher_codes'))
    return queryset


# Boxes on a cover of box_covers for the issue of their sequence.
VALID_BOX_COVER = Q(cover__deleted=False) & (
  Q(cover__issue=F('story_character__story__issue'))
  | Q(cover__issue__variant_of=F('story_character__story__issue'),
      cover__issue__variant_cover_status=VCS_Codes.ONLY_SCAN_DIFFERENCE))


class CoverCharacterBox(GcdLink):
    """
    The rectangle on the front of a cover that shows a character appearance.

    The box belongs to the appearance of the character in the cover
    sequence, so it follows its universe, deletions and locks.

    Points are in affine coordinates of the front as the cover is scanned,
    with the origin in the top left corner: x in 1/10000 of the width of
    the front, y in 1/10000 of its height.  The character can be printed at
    any angle, so the rectangle can be turned on the front and is stored by
    three of its corners, named as on the upright cut-out (top is the side
    of the head); the fourth corner is top_right + bottom_left - top_left.
    A corner can lie outside the front for a character near its edge, and
    that part of the cut-out stays empty; the centre is on the front and
    both sides are at least 1.  The proportions of the scan the box was
    drawn on are kept in scan_aspect, to show the cut-out undistorted and
    to find the angle again.
    """
    class Meta:
        """One box for an appearance on a cover."""
        app_label = 'gcd'
        db_table = 'gcd_cover_character_box'
        unique_together = ('story_character', 'cover')

    story_character = models.ForeignKey(StoryCharacter,
                                        on_delete=models.CASCADE,
                                        related_name='cover_boxes')
    cover = models.ForeignKey(Cover, on_delete=models.CASCADE,
                              related_name='character_boxes')
    top_left_x = models.SmallIntegerField(
      help_text='x of the top left corner, in 1/10000 of the width of the '
                'front.')
    top_left_y = models.SmallIntegerField(
      help_text='y of the top left corner, in 1/10000 of the height of the '
                'front.')
    top_right_x = models.SmallIntegerField(
      help_text='x of the top right corner, in 1/10000 of the width of the '
                'front.')
    top_right_y = models.SmallIntegerField(
      help_text='y of the top right corner, in 1/10000 of the height of '
                'the front.')
    bottom_left_x = models.SmallIntegerField(
      help_text='x of the bottom left corner, in 1/10000 of the width of '
                'the front.')
    bottom_left_y = models.SmallIntegerField(
      help_text='y of the bottom left corner, in 1/10000 of the height of '
                'the front.')
    scan_date = models.DateTimeField(
      null=True,
      help_text='The last upload of the cover scan the box was drawn on.')
    scan_aspect = models.PositiveIntegerField(
      help_text='Height / width of the scan the box was drawn on, times '
                '10000 (400 x 615 pixels gives 15375).')

    def __str__(self):
        """The character of the box and its cover."""
        return '%s on %s' % (self.story_character.character, self.cover)


# Width and height in pixels of the frame a cut-out fills: the size of a cover
# on the character page, and a size of the same proportions that fits two of
# them side by side with a small gap in it.
BOX_SIZE_LARGE = (200, 304)
BOX_SIZE_SMALL = (98, 149)


def calculate_row_class(**kwargs):
    """ callables will be called with optional keyword arguments record
        and table
    https://django-tables2.readthedocs.io/en/stable/pages/
            column-attributes.html?highlight=row_attrs#row-attributes
    """
    row_attrs = 'w-[154px] md:w-[204px] shadow-md p-[2px] flex flex-col'
    record = kwargs.get("record", None)
    if record and record.marked:
        row_attrs += ' cover-is-marked'

    return row_attrs


class CoverColumn(tables.Column):
    def value(self, value):
        for cover in value:
            return cover

    def render(self, value):
        from apps.gcd.views.covers import get_image_tag
        cover_tag = ''
        for cover in value:
            cover_tag += '<a href="%s">%s</a>' % (cover.get_absolute_url(),
                                                  get_image_tag(cover,
                                                                '', 1.5))
        return mark_safe(cover_tag)


class CoverIssuePublisherTable(IssuePublisherTable):
    cover = CoverColumn(accessor='active_covers',
                        verbose_name='Cover', orderable=False)
    issue = IssueColumn(accessor='id', verbose_name='Issue',
                        template_name='gcd/bits/sortable_issue_overview.html',
                        )

    class Meta:
        model = Issue
        fields = ('cover', 'publisher', 'issue', 'publication_date',
                  'on_sale_date')


class CoverIssuePublisherEditTable(IssuePublisherTable):
    cover = tables.Column(accessor='id',
                          verbose_name='', orderable=False)
    issue = IssueColumn(accessor='issue', verbose_name='Issue',
                        template_name='gcd/bits/sortable_issue_entry.html',
                        )
    on_sale_date = UncertainColumn(accessor='issue__on_sale_date',
                                   verbose_name='On-sale')
    publication_date = tables.Column(accessor='issue__publication_date',
                                     verbose_name='Publication Date')
    edit_cover = tables.Column(accessor='issue', attrs={"div":{"class": "mt-auto"}},
                               verbose_name='', orderable=False)
    publisher = tables.Column(accessor='issue__series__publisher')

    class Meta:
        model = Cover
        fields = ('cover', 'issue', 'publisher', 'publication_date',
                  'on_sale_date', 'edit_cover')
        row_attrs = {'class': calculate_row_class}

    def render_cover(self, record):
        from apps.gcd.views.covers import get_image_tag
        cover_tag = '<a href="%s">%s</a>' % (record.get_absolute_url(),
                                             get_image_tag(record,
                                                           '', 2))
        return mark_safe(cover_tag)

    def render_edit_cover(self, value):
        link = urlresolvers.reverse("edit_covers",
                                    kwargs={'issue_id': value.id})
        return mark_safe('<btn class="btn-blue-editing">'
                         '<a href="%s">%s</a></btn>' % (link,
                                                        'Add / Replace Cover'))

    def render_issue(self, value):
        return mark_safe('<a href="%s">%s (%s series)</a>' % (
          value.get_absolute_url(),
          value.short_name(),
          value.series.display_year_began()))

    def order_issue(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'issue__series__sort_name',
                                       'issue__series__year_began',
                                       'issue__series__id',
                                       direction + 'issue__sort_code')
        return (query_set, True)

    def order_publisher(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(
          direction + 'issue__series__publisher__name',
          direction + 'issue__series__sort_name',
          direction + 'issue__sort_code')
        return (query_set, True)

    def order_publication_date(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'issue__key_date',
                                       direction + 'issue__series__sort_name',
                                       direction + 'issue__sort_code')
        return (query_set, True)

    def order_on_sale_date(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'issue__on_sale_date',
                                       direction + 'issue__series__sort_name',
                                       direction + 'issue__sort_code')
        return (query_set, True)


class OnSaleCoverIssueTable(CoverIssuePublisherEditTable):
    publisher = None

    class Meta:
        model = Cover
        fields = ('cover', 'issue', 'publication_date', 'on_sale_date',
                  'edit_cover')
        row_attrs = {'class': calculate_row_class}

    def render_issue(self, value):
        return mark_safe('<a href="%s">%s</a>' % (value.get_absolute_url(),
                                                  value.full_name()))


class CoverSeriesTable(CoverIssuePublisherEditTable):
    publisher = None

    class Meta:
        model = Cover
        fields = ('cover', 'issue', 'publication_date', 'on_sale_date',
                  'edit_cover')
        row_attrs = {'class': calculate_row_class}

    def render_issue(self, value):
        return mark_safe('<a href="%s">%s</a>' % (value.get_absolute_url(),
                                                  value.full_descriptor))


class CoverToReplaceTable(CoverIssuePublisherEditTable):
    """The grid of the covers marked for replacement."""

    class Meta(CoverIssuePublisherEditTable.Meta):
        pass

    def render_edit_cover(self, record):
        """A button that uploads the replacement of this cover."""
        return format_html('<a class="btn-blue-editing" href="{}">{}</a>',
                           record.get_status_url(),
                           'Upload Replacement Cover')


class CoverIssueStoryTable(IssueTable):
    cover = CoverColumn(accessor='active_covers',
                        verbose_name='Cover', orderable=False)
    issue = IssueColumn(accessor='id', verbose_name='Issue',
                        template_name='gcd/bits/sortable_issue_overview.html',
                        )
    longest_story = tables.Column(
      accessor='longest_story_id', verbose_name='Longest Story',
      orderable=False, empty_values=[])

    class Meta:
        model = Issue
        fields = ('cover', 'issue', 'longest_story', 'publication_date',
                  'on_sale_date')

    def __init__(self, data, *args, **kwargs):
        """
        Take issues with the id of their longest comic story as
        longest_story_id, and load what the rows show in a few queries,
        not per row: series, publisher and base issue with the issue, then
        the code numbers, and the covers and the cover sequence of the
        issues and of their base issues, with the credits of the cover
        sequences and what these show. A page reads its rows as a slice
        of data, so these queries read the rows of that page only.
        """
        from .story import Story, STORY_TYPES
        covers = Cover.objects.filter(deleted=False).order_by(
          'position', 'id')
        cover_sequences = Story.objects.filter(
          deleted=False, type_id=STORY_TYPES['cover'])\
          .select_related('type').prefetch_related(self._credits())
        # the issue name reads its publisher code number from this list,
        # as on the story search pages
        lookups = [Prefetch('code_number',
                            queryset=PublisherCodeNumber.objects.filter(
                              number_type_id=1, deleted=False)
                            .only('issue_id', 'number'),
                            to_attr='_story_search_publisher_codes')]
        # a variant can show the cover and cover sequence of its base
        for issue in ['', 'variant_of__']:
            lookups += [
              Prefetch(issue + 'cover_set', queryset=covers,
                       to_attr='active_covers_list'),
              Prefetch(issue + 'story_set', queryset=cover_sequences,
                       to_attr='cover_sequence_list')]
        data = data.select_related('series__publisher__country',
                                   'variant_of__series')\
                   .prefetch_related(*lookups)
        super().__init__(data, *args, **kwargs)
        # the longest comic story of each row read so far, by issue id
        self._longest_stories = {}

    @staticmethod
    def _credits():
        """
        Return the prefetch of the credits of sequences, with what the
        credits show: creator names, signatures with their scans and the
        official names of the creators.
        """
        from .creator import CreatorNameDetail
        from .image import Image
        from .story import StoryCredit
        # type 7 is the scan of a signature
        signature_images = Prefetch(
          'signature__image_resources',
          queryset=Image.objects.filter(deleted=False, type_id=7),
          to_attr='signature_images')
        # a credit under another name compares it with the official one
        official_names = Prefetch(
          'creator__creator__creator_names',
          queryset=CreatorNameDetail.objects.filter(is_official_name=True)
                                            .order_by(),
          to_attr='official_names')
        return Prefetch('credits', queryset=StoryCredit.objects
                        .select_related('creator__creator', 'creator__type',
                                        'signature')
                        .prefetch_related(signature_images, official_names))

    def _longest_story(self, record, rows):
        """
        Return the longest comic story of the row of record, for a variant
        without one that of its base issue, or None. If the row has none
        read yet, read those of all the rows first.
        """
        if record.id not in self._longest_stories:
            self._read_longest_stories([row.record for row in rows])
        return self._longest_stories[record.id]

    def _read_longest_stories(self, records):
        """
        Read in a few queries the longest comic story of each record, with
        its credits and features: only the story that the row shows, not
        all the comic stories of its issue.
        """
        from .story import Story, STORY_TYPES
        story_ids = {record.id: record.longest_story_id
                     for record in records}
        bases = {record.variant_of_id for record in records
                 if record.variant_of_id and not record.longest_story_id}
        if bases:
            longest = Story.objects.filter(
              issue_id=OuterRef('pk'), deleted=False,
              type_id=STORY_TYPES['comic story'])\
              .order_by('-page_count', 'sequence_number').values('pk')[:1]
            base_story_ids = dict(Issue.objects.filter(id__in=bases)
                                  .annotate(story_id=Subquery(longest))
                                  .values_list('id', 'story_id'))
            for record in records:
                if record.variant_of_id and not record.longest_story_id:
                    story_ids[record.id] = \
                      base_story_ids[record.variant_of_id]
        stories = Story.objects.select_related('type')\
                               .prefetch_related('feature_name',
                                                 self._credits())\
                               .in_bulk(set(story_ids.values()) - {None})
        for issue_id, story_id in story_ids.items():
            self._longest_stories[issue_id] = stories.get(story_id)

    def value_longest_story(self, record):
        """Return the longest comic story of the row, for an export."""
        return self._longest_story(record, self.rows)

    def render_longest_story(self, record):
        """Render the longest comic story of the row with its credits."""
        template_name = 'gcd/bits/story_overview.html'
        story = self._longest_story(record, self.paginated_rows)
        if not story:
            return '—'

        request_context = self.context
        context = {'story': story,
                   'ICON_SET_SYMBOLIC': request_context['ICON_SET_SYMBOLIC']}

        django_engine = engines['django']
        template = django_engine.get_template(template_name)
        rendered_output = template.render(context)

        return rendered_output


class CoverIssueStoryPublisherTable(IssuePublisherTable, CoverIssueStoryTable):
    publication_date = None

    class Meta:
        model = Issue
        fields = ('cover', 'publisher', 'issue', 'longest_story',
                  'on_sale_date')
