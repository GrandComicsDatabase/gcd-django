# -*- coding: utf-8 -*-
from django.conf import settings
from django.contrib.auth.models import User
from django.db import models
from django.db.models import Exists, OuterRef, Prefetch, \
                             prefetch_related_objects
from django.db.models.functions import Coalesce
from django.forms import DateInput
import django.urls as urlresolvers
from django.utils.html import conditional_escape as esc
from django.utils.html import escape, format_html, format_html_join
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _, gettext_lazy

import django_filters
import django_tables2 as tables

from model_utils import Choices

from apps.gcd.models import Issue, Series, Publisher, Story
from apps.gcd.models.issue import IssueCoverTable, PublisherCodeNumber
from apps.gcd.models.support_tables import UncertainColumn
from apps.gcd.svg_icons import delete_icon_in_button, edit_icon_in_button
from apps.stddata.models import Currency, Date, Language
from taggit.managers import TaggableManager

# Create your models here.


class CollectorManager(models.Manager):
    def create_collector(self, user, grade_system=None, default_language=None):
        """Creates and saves Collector instances."""
        if not user:
            raise ValueError('User must be given.')
        collector = self.model(user=user)
        if grade_system is None:
            collector.grade_system = ConditionGradeScale.objects.get(pk=1)
        else:
            collector.grade_system = grade_system
        if default_language is None:
            collector.default_language = Language.objects.get(code='en')
        else:
            collector.default_language = default_language
        collector.save()
        default_have_collection = Collection(collector=collector,
                                             name='Default have collection',
                                             condition_used=True,
                                             acquisition_date_used=True,
                                             location_used=True,
                                             purchase_location_used=True,
                                             was_read_used=True,
                                             for_sale_used=True,
                                             signed_used=True,
                                             price_paid_used=True)
        default_have_collection.save()
        default_want_collection = Collection(collector=collector,
                                             name='Default want collection',
                                             market_value_used=True)
        default_want_collection.save()
        collector.default_have_collection = default_have_collection
        collector.default_want_collection = default_want_collection
        collector.save()


class Collector(models.Model):
    """Class representing a collector side of the user."""
    user = models.OneToOneField(User, on_delete=models.CASCADE)

    grade_system = models.ForeignKey('ConditionGradeScale',
                                     on_delete=models.CASCADE,
                                     related_name='+')

    # defaults
    default_have_collection = models.ForeignKey('Collection',
                                                on_delete=models.CASCADE,
                                                related_name='+',
                                                null=True)
    default_want_collection = models.ForeignKey('Collection',
                                                on_delete=models.CASCADE,
                                                related_name='+',
                                                null=True)
    default_language = models.ForeignKey(Language, on_delete=models.CASCADE,
                                         related_name='+')

    default_currency = models.ForeignKey(Currency, on_delete=models.CASCADE,
                                         related_name='+',
                                         null=True, blank=True)
    objects = CollectorManager()

    def ordered_collections(self):
        """
        Default collections come first, the rest in alphabetical order.
        """
        collections_list = [self.default_have_collection,
                            self.default_want_collection]
        other = self.collections.exclude(id=self.default_have_collection.id)\
                                .exclude(id=self.default_want_collection.id)\
                                .order_by('name')
        collections_list.extend(list(other))
        return collections_list


class Collection(models.Model):
    """Class for keeping info about particular collections together with
    configuration of item fields used in each collection."""
    collector = models.ForeignKey(Collector, on_delete=models.CASCADE,
                                  related_name='collections')

    name = models.CharField(blank=False, max_length=255, db_index=True)
    description = models.TextField(blank=True)
    keywords = TaggableManager(blank=True)

    public = models.BooleanField(
      default=False,
      verbose_name="collection is public and can be viewed by all")
    # Key of the secret link that lets anyone with it view the collection,
    # empty without a link. The collection form creates and drops it.
    share_key = models.CharField(max_length=64, blank=True, default='',
                                 editable=False)

    # Configuration of fields used - notes and keywords are assumed to be
    # always 'on'.
    condition_used = models.BooleanField(default=False,
                                         verbose_name="show condition")
    acquisition_date_used = models.BooleanField(
      default=False,
      verbose_name="show acquisition date")
    sell_date_used = models.BooleanField(default=False,
                                         verbose_name="show sell data")
    location_used = models.BooleanField(default=False,
                                        verbose_name="show location")
    location_default = models.ForeignKey(
      'Location', on_delete=models.CASCADE, related_name='+',
      null=True, blank=True, verbose_name="default location when "
      "adding items to this collection")
    purchase_location_used = models.BooleanField(
      default=False,
      verbose_name="show purchase location")
    purchase_location_default = models.ForeignKey(
      'PurchaseLocation', on_delete=models.CASCADE, related_name='+',
      null=True, blank=True, verbose_name="default purchase location when "
      "adding items to this collection")
    own_used = models.BooleanField(default=False,
                                   verbose_name="show own/want status")
    own_default = models.BooleanField(
      default=None, null=True,
      verbose_name="default ownership status when "
                   "adding items to this collection")
    was_read_used = models.BooleanField(default=False,
                                        verbose_name="show read status")
    for_sale_used = models.BooleanField(default=False,
                                        verbose_name="show for sale status")
    for_sale_default = models.BooleanField(
      default=False,
      verbose_name="default for sale status when "
                   "adding items to this collection")
    signed_used = models.BooleanField(default=False,
                                      verbose_name="show signed status")
    price_paid_used = models.BooleanField(default=False,
                                          verbose_name="show price paid")
    market_value_used = models.BooleanField(
      default=False,
      verbose_name="show entered market value")
    sell_price_used = models.BooleanField(default=False,
                                          verbose_name="show sell price")
    digital_used = models.BooleanField(default=False,
                                       verbose_name="track digital versions")
    rating_used = models.BooleanField(default=False,
                                      verbose_name="rate comics")

    def get_absolute_url(self):
        return urlresolvers.reverse('view_collection',
                                    kwargs={'collection_id': self.id})

    def __str__(self):
        return str(self.name)


class Subscription(models.Model):
    """Class to record the subscription of a particular series in user's
    collection."""

    class Meta:
        db_table = 'mycomics_subscription'

    collection = models.ForeignKey(Collection, on_delete=models.CASCADE,
                                   related_name="subscriptions")
    series = models.ForeignKey(Series, on_delete=models.CASCADE)
    last_pulled = models.DateTimeField()


class Location(models.Model):
    """Class for keeping information about locations of user's collection's
    items."""
    user = models.ForeignKey(Collector, on_delete=models.CASCADE)
    name = models.CharField(blank=True, max_length=255)
    description = models.TextField(blank=True)

    def __str__(self):
        return str(self.name)


class PurchaseLocation(models.Model):
    """Class for keeping information about locations where users purchased
    theirs collection's items."""
    class Meta:
        db_table = 'mycomics_purchase_location'
    user = models.ForeignKey(Collector, on_delete=models.CASCADE)
    name = models.CharField(blank=True, max_length=255)
    description = models.TextField(blank=True)

    def __str__(self):
        return str(self.name)


def variant_label(issue):
    """
    Return what tells the issue apart from the others of the list: its
    number and variant name, as its own page writes them after the
    series; the series name for an issue that shows neither. A variant
    kept in another series than its base issue also starts with its
    series, so variants with the same number and variant name in two
    series stay apart.
    """
    descriptor = issue.issue_page_descriptor
    if not descriptor:
        return issue.series.name
    if issue.variant_of_id and issue.variant_of.series_id != issue.series_id:
        return '%s %s' % (issue.series.name, descriptor)
    return descriptor


class CollectionItem(models.Model):
    """Class for keeping record of particular item in user's collection."""

    class Meta:
        db_table = 'mycomics_collection_item'
        ordering = ['issue__series__sort_name', 'issue__series__year_began',
                    'issue__series__id', 'issue__sort_code', 'id']

    RATINGS = Choices(
        (1, 'poor', '1 - Poor'),
        (2, 'fair', '2 - Fair'),
        (3, 'good', '3 - Good'),
        (4, 'very_good ', '4 - Very Good'),
        (5, 'excellent', '5 - Excellent'),
    )

    collections = models.ManyToManyField(
      Collection, related_name="items",
      db_table="mycomics_collection_item_collections")
    issue = models.ForeignKey(Issue, on_delete=models.CASCADE)

    location = models.ForeignKey(Location,
                                 null=True, blank=True,
                                 related_name="items",
                                 on_delete=models.SET_NULL)
    purchase_location = models.ForeignKey(PurchaseLocation,
                                          null=True, blank=True,
                                          related_name="items",
                                          on_delete=models.SET_NULL)

    notes = models.TextField(blank=True)
    keywords = TaggableManager(blank=True)

    grade = models.ForeignKey('ConditionGrade', on_delete=models.CASCADE,
                              related_name='+', null=True, blank=True)

    acquisition_date = models.ForeignKey(Date, on_delete=models.CASCADE,
                                         related_name='+',
                                         null=True, blank=True)
    sell_date = models.ForeignKey(Date, on_delete=models.CASCADE,
                                  related_name='+', null=True, blank=True)

    own = models.BooleanField(default=None, null=True,
                              verbose_name="ownership")
    was_read = models.BooleanField(default=None, null=True)
    for_sale = models.BooleanField(default=False)
    signed = models.BooleanField(default=False)

    # price fields
    price_paid = models.DecimalField(max_digits=10, decimal_places=2,
                                     blank=True, null=True)
    price_paid_currency = models.ForeignKey(Currency, on_delete=models.CASCADE,
                                            related_name='+',
                                            null=True, blank=True)
    market_value = models.DecimalField(max_digits=10, decimal_places=2,
                                       blank=True, null=True)
    market_value_currency = models.ForeignKey(Currency,
                                              on_delete=models.CASCADE,
                                              related_name='+',
                                              null=True, blank=True)
    sell_price = models.DecimalField(max_digits=10, decimal_places=2,
                                     blank=True, null=True)
    sell_price_currency = models.ForeignKey(Currency, on_delete=models.CASCADE,
                                            related_name='+',
                                            null=True, blank=True)
    rating = models.IntegerField(choices=RATINGS, blank=True, null=True)
    is_digital = models.BooleanField(default=False)

    def show_rating(self):
        if self.rating:
            return CollectionItem.RATINGS[self.rating]
        else:
            return '-'

    def get_absolute_url(self, collection):
        return urlresolvers.reverse('view_item', kwargs={'item_id': self.id,
                                    'collection_id': collection.id})

    def added_variants(self):
        """The variants that the "Variants Added Since" filter of the
        collection page found for the issue of the item, each with its
        label; none on a page without that filter, and never a query."""
        if not hasattr(self.issue, 'added_variants'):
            return []
        base_issue = self.issue.variant_of or self.issue
        return [(variant, variant_label(variant))
                for variant in base_issue.added_variants]


class ReadingOrder(models.Model):
    """Class for keeping info about particular reading orders together with
    configuration of item fields used in each reading order."""
    class Meta:
        ordering = ['name']

    collector = models.ForeignKey(Collector, on_delete=models.CASCADE,
                                  related_name='reading_orders')

    name = models.CharField(blank=False, max_length=255, db_index=True)
    description = models.TextField(blank=True)

    public = models.BooleanField(
      default=False,
      verbose_name="reading list is public",
      help_text="If checked, other users will be able to view "
                "this reading list.")

    was_read_used = models.BooleanField(default=False,
                                        verbose_name="show read status")

    def get_absolute_url(self):
        link = urlresolvers.reverse('view_reading_order',
                                    kwargs={'reading_order_id': self.id})
        if not settings.MYCOMICS:
            link = 'https://my.comics.org' + link
        return link

    def __str__(self):
        return str(self.name)


class ReadingOrderItem(models.Model):
    """Class for keeping record of particular item in a reading order."""

    class Meta:
        db_table = 'mycomics_reading_order_item'
        ordering = ['sequence_number', ]

    reading_order = models.ForeignKey(
      ReadingOrder, related_name="items", on_delete=models.CASCADE)
    issue = models.ForeignKey(Issue, on_delete=models.CASCADE)
    story = models.ForeignKey(Story, on_delete=models.CASCADE, null=True,
                              blank=True)
    sequence_number = models.IntegerField()

    was_read = models.BooleanField(default=None, null=True)

    def get_absolute_url(self, reading_order):
        return urlresolvers.reverse('view_reading_order_item',
                                    kwargs={'item_id': self.id,
                                            'reading_order_id':
                                            reading_order.id})


OWN_CHOICES = (
    (True, 'I own'),
    (False, 'I want'),
)

YES_NO_CHOICES = (
    (True, 'Yes'),
    (False, 'No'),
)


class CollectionItemFilter(django_filters.FilterSet):
    price_paid = django_filters.RangeFilter()
    sell_price = django_filters.RangeFilter()
    market_value = django_filters.RangeFilter()
    rating = django_filters.RangeFilter()
    location = django_filters.ModelChoiceFilter(
      queryset=Location.objects.all())
    purchase_location = django_filters.ModelChoiceFilter(
      queryset=PurchaseLocation.objects.all())
    year_acquired = django_filters.RangeFilter(
      field_name='acquisition_date__year',
      label="Year Acquired")
    publication_date = django_filters.DateTimeFromToRangeFilter(
      field_name='issue__key_date',
      label="Publication Date")
    variants_since = django_filters.DateFilter(
      method='filter_variants_since',
      label=gettext_lazy("Variants Added Since"),
      help_text=gettext_lazy("YYYY-MM-DD"),
      input_formats=['%Y-%m-%d'],
      # the browser's list of earlier dates would cover the Submit button
      widget=DateInput(attrs={'autocomplete': 'off'}))
    own = django_filters.ChoiceFilter(choices=OWN_CHOICES)
    signed = django_filters.ChoiceFilter(choices=YES_NO_CHOICES)
    is_digital = django_filters.ChoiceFilter(choices=YES_NO_CHOICES)
    for_sale = django_filters.ChoiceFilter(choices=YES_NO_CHOICES)
    was_read = django_filters.ChoiceFilter(choices=YES_NO_CHOICES)
    publisher = django_filters.ModelChoiceFilter(
      field_name='issue__series__publisher',
      label='Publisher',
      queryset=Publisher.objects.all())
    series = django_filters.ModelChoiceFilter(
      field_name='issue__series',
      label='Series',
      queryset=Series.objects.all())

    def __init__(self, *args, **kwargs):
        collection = self.collection = kwargs.pop('collection')
        if 'publishers' in kwargs:
            publishers = kwargs.pop('publishers')
        else:
            publishers = None
        if 'series' in kwargs:
            series = kwargs.pop('series')
        else:
            series = None
        if 'locations' in kwargs:
            locations = kwargs.pop('locations')
        else:
            locations = None
        if 'purchase_locations' in kwargs:
            purchase_locations = kwargs.pop('purchase_locations')
        else:
            purchase_locations = None
        super().__init__(*args, **kwargs)
        if not collection.acquisition_date_used:
            self.filters.pop('year_acquired')
        if not collection.price_paid_used:
            self.filters.pop('price_paid')
        if not collection.sell_price_used:
            self.filters.pop('sell_price')
        if not collection.location_used:
            self.filters.pop('location')
        if not collection.purchase_location_used:
            self.filters.pop('purchase_location')
        if not collection.market_value_used:
            self.filters.pop('market_value')
        if not collection.rating_used:
            self.filters.pop('rating')
        if not collection.signed_used:
            self.filters.pop('signed')
        if not collection.was_read_used:
            self.filters.pop('was_read')
        if not collection.for_sale_used:
            self.filters.pop('for_sale')
        if not collection.own_used:
            self.filters.pop('own')
        if not collection.digital_used:
            self.filters.pop('is_digital')
        if publishers is not None:
            qs = Publisher.objects.filter(
              id__in=[*publishers, *self.requested_id('publisher')])
            self.filters['publisher'].queryset = qs
        if series is not None:
            qs = Series.objects.filter(
              id__in=[*series, *self.requested_id('series')])
            self.filters['series'].queryset = qs
        if locations is not None and 'location' in self.filters:
            qs = Location.objects.filter(id__in=locations)
            self.filters['location'].queryset = qs
        if purchase_locations is not None and \
           'purchase_location' in self.filters:
            qs = PurchaseLocation.objects.filter(id__in=purchase_locations)
            self.filters['purchase_location'].queryset = qs

    def requested_id(self, name):
        """
        The id that the request filters by, in a list. It stays a choice of
        the filter when the last item with it left the collection, so that
        the page shows no items instead of all of them with an error.
        """
        try:
            return [int(self.data.get(name) or '')]
        except ValueError:
            return []

    def used_values(self):
        """
        The values of the request that filter the items, by their names in
        the address; without those that are empty, refused or of no filter.
        """
        fields = self.form.fields
        used = [name for name in fields if self.form.cleaned_data.get(name)]
        return {key: value for key, value in self.data.items()
                if value and any(
                  not fields[name].widget.value_omitted_from_data(
                    {key: value}, {}, name) for name in used)}

    def variants_added_since(self, day):
        """The live variants added to the GCD on or after the day, without
        those that the collection holds."""
        return Issue.objects.filter(
          deleted=False, created__date__gte=day).exclude(
          id__in=self.collection.items.values('issue_id'))

    def filter_variants_since(self, queryset, name, value):
        """The items whose issue has a variant that variants_added_since
        gives; the variants of an issue are those of its base issue.
        load_added_variants reads the variants for the cards."""
        variants = self.variants_added_since(value)
        base_id = Coalesce(OuterRef('issue__variant_of_id'),
                           OuterRef('issue_id'))
        return queryset.filter(
          Exists(variants.filter(variant_of_id=base_id)))

    def load_added_variants(self, items):
        """Loads the variants that the date of the filter finds for these
        items, the rows of one page, for CollectionItem.added_variants;
        nothing without a date."""
        day = self.form.cleaned_data.get('variants_since')
        if not day:
            return
        shown = self.variants_added_since(day).select_related(
          'series').order_by('sort_code', 'id')
        prefetch_related_objects(
          items,
          Prefetch('issue__variant_set', queryset=shown,
                   to_attr='added_variants'),
          Prefetch('issue__variant_of__variant_set', queryset=shown,
                   to_attr='added_variants'))

    class Meta:
        model = CollectionItem
        fields = ['publisher',
                  'series',
                  'own',
                  'was_read',
                  'signed',
                  'is_digital',
                  'for_sale',
                  'rating',
                  'price_paid',
                  'market_value',
                  'sell_price']


class ConditionGradeScale(models.Model):
    """Class representing condition grade scale for use by collectors."""
    class Meta:
        db_table = 'mycomics_condition_grade_scale'

    name = models.CharField(blank=False, max_length=255)
    description = models.CharField(max_length=2000, blank=True)

    def __str__(self):
        return str(self.name)


class ConditionGrade(models.Model):
    """Class representing single grade in a condition grade scale."""
    class Meta:
        db_table = 'mycomics_condition_grade'

    scale = models.ForeignKey(ConditionGradeScale, on_delete=models.CASCADE,
                              related_name='grades', null=False)
    code = models.CharField(blank=False, max_length=20)
    name = models.CharField(blank=False, max_length=255)
    value = models.FloatField(blank=False)

    def __cmp__(self, other):
        return self.value.__cmp__(other.value)

    def __str__(self):
        return "%s - %s" % (self.code, self.name)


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
    that removes the item from it. The items can be sorted by issue and by
    when they were added to the collection.
    """
    cover = tables.Column(accessor='issue__active_covers', orderable=False)
    issue = tables.Column(verbose_name=gettext_lazy('Issue'))
    added = tables.Column(accessor='id', verbose_name=gettext_lazy('Added'),
                          initial_sort_descending=True)
    remove_item = tables.Column(accessor='id',
                                attrs={"div": {"class": "mt-auto"}},
                                orderable=False)

    def __init__(self, *args, **kwargs):
        """
        Takes the collection, the CSRF token of its owner and the query of
        the links to the items; without the token the column of the boxes
        and remove buttons is hidden.
        """
        self.item_query = kwargs.pop('item_query')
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

    def order_issue(self, query_set, is_descending):
        """
        Sorts by the order that the items have without a sort: series and
        number of their issue.
        """
        if is_descending:
            query_set = query_set.reverse()
        return (query_set, True)

    def order_added(self, query_set, is_descending):
        """
        Sorts by the row that links the item to the shown collection. Each
        add, move, copy and import makes a new row, so its id grows with
        the time; the id of the item stays the same in a move or a copy.
        """
        links = query_set.model.collections.through.objects.filter(
          collection_id=self.collection.id,
          collectionitem_id=models.OuterRef('pk'))
        link_id = models.Subquery(links.values('id')[:1])
        return (query_set.order_by(link_id.desc() if is_descending
                                   else link_id.asc()), True)

    def item_url(self, record):
        """
        Returns the address of the page of the item in the collection, with
        the sort and the filters of the shown list, which that page follows,
        and the key of a reader with the secret link.
        """
        return urlresolvers.reverse(
          'view_item', kwargs={'item_id': record.id,
                               'collection_id': self.collection.id}) + \
            self.item_query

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
        """
        Shows the name of the issue, linked to the item page. Below it come
        the variants that the "Variants Added Since" filter of the page
        found, each linked to its own page.
        """
        name = format_html('<a href="{}">{}</a>', self.item_url(record),
                           record.issue.full_name())
        variants = record.added_variants()
        if not variants:
            return name
        links = format_html_join(
          '', '<br><a href="{}">{}</a>',
          ((variant.get_absolute_url(), label)
           for variant, label in variants))
        return format_html('<div>{}<br>{}{}</div>', name,
                           _('New variants:'), links)

    def render_added(self):
        """
        Shows nothing: the column only offers the sort, since no date is
        stored for the row that it sorts by.
        """
        return ''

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
