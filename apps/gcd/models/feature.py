from django.conf import settings
from django.db import models
from django.db.models import F
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericRelation
import django.urls as urlresolvers
from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc

from taggit.managers import TaggableManager

import django_tables2 as tables

from apps.stddata.models import Language
from .gcddata import GcdData, GcdLink
from .image import Image
from .support_tables import TW_COLUMN_ALIGN_RIGHT, DailyChangesTable
from .datasource import ExternalLink
from apps.oi import states


class FeatureRelationType(models.Model):
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_feature_relation_type'

    # technical name, not to be changed
    name = models.CharField(max_length=255, db_index=True)
    # short description, e.g. shown in selection boxes
    description = models.CharField(max_length=255)
    reverse_description = models.CharField(max_length=255)

    def __str__(self):
        return self.name


class FeatureType(models.Model):
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_feature_type'
        ordering = ('id',)

    name = models.CharField(max_length=255, db_index=True)

    def __str__(self):
        return self.name


class Feature(GcdData):
    class Meta:
        app_label = 'gcd'
        ordering = ('sort_name', 'language__name')
        db_table = 'gcd_feature'

    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, db_index=True)
    disambiguation = models.CharField(max_length=255, default='',
                                      db_index=True)
    genre = models.CharField(max_length=255)
    language = models.ForeignKey(Language, on_delete=models.CASCADE)
    feature_type = models.ForeignKey(FeatureType, on_delete=models.CASCADE)
    year_first_published = models.IntegerField(db_index=True, null=True)
    year_first_published_uncertain = models.BooleanField(default=False)
    description = models.TextField()
    notes = models.TextField()
    external_link = models.ManyToManyField(ExternalLink)
    keywords = TaggableManager()

    def has_dependents(self):
        if self.active_logos().exists() or self.active_stories().exists():
            return True
        if self.feature_names.filter(
           storyrevision__changeset__state__in=states.ACTIVE).exists():
            return True

        return False

    def active_logos(self):
        return FeatureLogo.objects.filter(feature_name__feature=self,
                                          deleted=False)

    def active_stories(self):
        from apps.gcd.models import Story
        return Story.objects.filter(deleted=False,
                                    feature_name__feature_id=self.id)

    def active_names(self):
        return self.feature_names.filter(deleted=False)

    def official_name(self):
        return self.active_names().get(is_official_name=True)

    def translated_from(self):
        try:
            relation = self.from_related_feature.get(relation_type__id=1)
        except self.from_related_feature.model.DoesNotExist:
            return None
        return relation.from_feature

    def other_translations(self):
        if self.from_related_feature.filter(relation_type__id=1).count() == 1:
            source = self.from_related_feature.get(relation_type__id=1)
            other_translations = source.from_feature.to_related_feature.filter(
              to_feature__language=self.language)
            return other_translations.exclude(to_feature=self)
        return None

    def translations(self):
        return self.to_related_feature.filter(relation_type__id=1)

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_feature',
                kwargs={'feature_id': self.id})

    def name_with_disambiguation(self):
        extra = ''
        if self.disambiguation:
            extra = ' [%s]' % self.disambiguation
        base_name = str('%s%s' % (self.name, extra))
        if self.feature_type.id != 1:
            base_name += ' [%s]' % self.feature_type.name[0]
        return base_name

    def object_page_name(self):
        base_name = str('%s (%s)' % (self.name, self.language.name))
        if self.feature_type.id != 1:
            base_name += ' [%s]' % self.feature_type.name[0]
        return base_name

    def __str__(self):
        extra = ''
        if self.disambiguation:
            extra = ' [%s]' % self.disambiguation
        base_name = str('%s%s (%s)' % (self.name, extra, self.language.name))
        if self.feature_type.id != 1:
            base_name += ' [%s]' % self.feature_type.name[0]
        return base_name


class FeatureNameDetail(GcdData):
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_feature_detail_name'
        ordering = ('sort_name', 'feature__year_first_published')

    feature = models.ForeignKey(Feature, on_delete=models.CASCADE,
                                related_name='feature_names')
    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, db_index=True,
                                 default='')
    is_official_name = models.BooleanField(default=False)

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_feature',
                kwargs={'feature_id': self.feature_id})

    def name_with_disambiguation(self):
        extra = ''
        if self.feature.disambiguation:
            extra = ' [%s]' % self.feature.disambiguation
        base_name = str('%s%s' % (self.name, extra))
        if self.feature.feature_type.id != 1:
            base_name += ' [%s]' % self.feature.feature_type.name[0]
        return base_name

    def __str__(self):
        if self.feature.name == self.name:
            return str(self.feature)
        else:
            return '%s - %s' % (str(self.feature), self.name)


class FeatureLogo(GcdData):
    """
    Logos of features.
    """

    class Meta:
        ordering = ('sort_name',)
        app_label = 'gcd'
        db_table = 'gcd_feature_logo'
        verbose_name_plural = 'Feature Logos'

    feature = models.ManyToManyField(Feature,
                                     db_table='gcd_feature_logo_2_feature')
    feature_name = models.ManyToManyField(
      FeatureNameDetail,
      db_table='gcd_feature_logo_2_feature_name')
    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, db_index=True)
    generic = models.BooleanField(default=False)
    year_began = models.IntegerField(db_index=True, null=True)
    year_ended = models.IntegerField(null=True)
    year_began_uncertain = models.BooleanField(default=False)
    year_ended_uncertain = models.BooleanField(default=False)
    notes = models.TextField()

    image_resources = GenericRelation(Image)

    @property
    def logo(self):
        img = Image.objects.filter(
          object_id=self.id, deleted=False,
          content_type=ContentType.objects.get_for_model(self), type__id=6)
        if img:
            return img.get()
        else:
            return None

    @staticmethod
    def names_prefetch():
        """
        The prefetch of the feature names of logos, for names_for_series: one
        query reads them with the feature and its language.
        """
        return models.Prefetch(
          'feature_name', queryset=FeatureNameDetail.objects.select_related(
            'feature__language'))

    def names_for_series(self, language_code):
        """
        Return the feature names that a sequence takes from this logo.

        Used by the sequence form and when a sequence is saved. A logo with
        one name gives it. A logo with names in several languages gives the
        one in the language of the series, none if it has no such name.
        """
        names = self.feature_name.all()
        if len(names) > 1:
            names = [name for name in names
                     if name.feature.language.code == language_code]
        return names

    def has_dependents(self):
        return bool(self.active_stories().exists())

    def active_stories(self):
        return self.story_set.filter(deleted=False)

    def display_years(self):
        if not self.year_began and not self.year_ended:
            return '?'

        if not self.year_began:
            years = '? - '
        else:
            years = '%d%s - ' % (self.year_began,
                                 '?' if self.year_began_uncertain else '')
        if not self.year_ended:
            years = '%s %s' % (years,
                               '?' if self.year_ended_uncertain else 'present')
        else:
            years = '%s%d%s' % (years, self.year_ended,
                                '?' if self.year_ended_uncertain else '')
        return years

    def get_absolute_url(self):
        return urlresolvers.reverse(
            'show_feature_logo',
            kwargs={'feature_logo_id': self.id})

    def full_name(self):
        return self.__str__()

    def __str__(self):
        return str(self.name)


class FeatureRelation(GcdLink):
    """
    Relations between features.
    """

    class Meta:
        db_table = 'gcd_feature_relation'
        app_label = 'gcd'
        ordering = ('to_feature', 'relation_type', 'from_feature')
        verbose_name_plural = 'Feature Relations'

    to_feature = models.ForeignKey(Feature, on_delete=models.CASCADE,
                                   related_name='from_related_feature')
    from_feature = models.ForeignKey(Feature, on_delete=models.CASCADE,
                                     related_name='to_related_feature')
    relation_type = models.ForeignKey(FeatureRelationType,
                                      on_delete=models.CASCADE,
                                      related_name='relation_type')
    notes = models.TextField()

    def object_page_name(self):
        return mark_safe('<a href="%s">%s</a> - <a href="%s">%s</a>' % (
          self.from_feature.get_absolute_url(),
          self.from_feature.name,
          self.to_feature.get_absolute_url(),
          self.to_feature.name))

    def __str__(self):
        return '%s >Relation< %s :: %s' % (str(self.from_feature),
                                           str(self.to_feature),
                                           str(self.relation_type)
                                           )


class FeatureTable(tables.Table):
    name = tables.Column(accessor='name',
                         verbose_name='Feature')
    year_first_published = tables.Column(verbose_name='First Published')

    def order_name(self, query_set, is_descending):
        from django.db.models import F
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(
          direction + 'sort_name',
          direction + 'disambiguation',
          F('year_first_published').asc(nulls_last=True),
          'language__code')
        return (query_set, True)

    def order_year_first_published(self, query_set, is_descending):
        if is_descending:
            query_set = query_set.order_by(F('year_first_published')
                                           .desc(nulls_last=True),
                                           'sort_name',
                                           'disambiguation',
                                           'language__code')
        else:
            query_set = query_set.order_by(F('year_first_published')
                                           .asc(nulls_last=True),
                                           'sort_name',
                                           'disambiguation',
                                           'language__code')
        return (query_set, True)

    def render_name(self, record):
        name_link = '<a href="%s">%s</a>' % (record.get_absolute_url(),
                                             esc(record))
        return mark_safe(name_link)

    def value_name(self, value):
        return value


class DailyChangesFeatureTable(FeatureTable, DailyChangesTable):
    pass


class FeatureSearchTable(FeatureTable):
    issue_count = tables.Column(verbose_name='Issues',
                                initial_sort_descending=True,
                                attrs={'td': {'class':
                                              TW_COLUMN_ALIGN_RIGHT}})

    def order_name(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(
          direction + 'sort_name',
          direction + 'disambiguation',
          F('year_first_published').asc(nulls_last=True),
          '-issue_count',
          'language__code')
        return (query_set, True)

    def order_year_first_published(self, query_set, is_descending):
        if is_descending:
            query_set = query_set.order_by(F('year_first_published')
                                           .desc(nulls_last=True),
                                           'sort_name',
                                           'disambiguation',
                                           '-issue_count',
                                           'language__code')
        else:
            query_set = query_set.order_by(F('year_first_published')
                                           .asc(nulls_last=True),
                                           'sort_name',
                                           'disambiguation',
                                           '-issue_count',
                                           'language__code')
        return (query_set, True)

    def order_issue_count(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(
          direction + 'issue_count',
          'sort_name',
          'disambiguation',
          F('year_first_published').asc(nulls_last=True),
          'language__code')
        return (query_set, True)

    def render_issue_count(self, record):
        url = urlresolvers.reverse('feature_issues',
                                   kwargs={'feature_id': record.id})
        return mark_safe('<a href="%s">%s</a>' % (url,
                                                  record.issue_count))

    def value_issue_count(self, value):
        return value


class FeatureLogoTable(tables.Table):
    logo = tables.Column(orderable=False)
    name = tables.Column(accessor='name')
    year_began = tables.Column()
    year_ended = tables.Column()
    issue_count = tables.Column(verbose_name='Issues',
                                initial_sort_descending=True,
                                attrs={'td': {'class':
                                              TW_COLUMN_ALIGN_RIGHT}})

    def __init__(self, *args, **kwargs):
        self.feature_id = kwargs.pop('feature_id')
        super(FeatureLogoTable, self).__init__(*args, **kwargs)

    def order_year_began(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'year_began',
                                       'sort_name')
        return (query_set, True)

    def order_year_ended(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'year_ended',
                                       'sort_name')
        return (query_set, True)

    def render_issue_count(self, record):
        url = urlresolvers.reverse(
            'feature_logo_feature_issues',
            kwargs={'feature_id': self.feature_id,
                    'feature_logo_id': record.id})
        return mark_safe('<a href="%s">%s</a>' % (url,
                                                  record.issue_count))

    def render_logo(self, record):
        if not settings.FAKE_IMAGES and record.logo:
            return mark_safe('<a href="%s"><img src="%s"></a>' %
                             (record.get_absolute_url(),
                              record.logo.thumbnail_url))

    def render_name(self, record):
        name_link = '<a href="%s">%s</a>' % (record.get_absolute_url(),
                                             esc(record.name))
        return mark_safe(name_link)

    def value_name(self, value):
        return value


class CharacterFeatureTable(FeatureSearchTable):
    first_appearance = tables.Column(verbose_name='First Appearance')

    class Meta:
        models = Feature
        fields = ('name', 'year_first_published', 'first_appearance',
                  'issue_count')

    def __init__(self, *args, **kwargs):
        self.character = kwargs.pop('character')
        self.universe_id = kwargs.pop('universe_id', None)
        self.resolve_name = 'character'
        super(CharacterFeatureTable, self).__init__(*args, **kwargs)

    # TODO: make the following a class mixin with CharacterTable and others
    def order_first_appearance(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'first_appearance',
                                       '-issue_count',
                                       'sort_name',
                                       'disambiguation',
                                       'language__code')
        return (query_set, True)

    def render_first_appearance(self, value):
        return value

    def render_issue_count(self, record):
        if (self.resolve_name in ('character', 'group') and
                self.universe_id is not None):
            url = urlresolvers.reverse(
              '%s_origin_universe_issues_per_feature' % self.resolve_name,
              kwargs={'feature_id': record.id,
                      '%s_id' % self.resolve_name:
                      getattr(self, self.resolve_name).id,
                      'universe_id': self.universe_id})
        else:
            url = urlresolvers.reverse(
              '%s_issues_per_feature' % self.resolve_name,
              kwargs={'feature_id': record.id,
                      '%s_id' % self.resolve_name:
                      getattr(self, self.resolve_name).id})
        return mark_safe('<a href="%s">%s</a>' % (url,
                                                  record.issue_count))


class GroupFeatureTable(CharacterFeatureTable):
    class Meta:
        models = Feature
        fields = ('name', 'year_first_published', 'first_appearance',
                  'issue_count')

    def __init__(self, *args, **kwargs):
        self.group = kwargs.pop('group')
        self.universe_id = kwargs.pop('universe_id', None)
        self.resolve_name = 'group'
        super(CharacterFeatureTable, self).__init__(*args, **kwargs)


class CreatorFeatureTable(FeatureSearchTable):
    first_credit = tables.Column(verbose_name='First Credit')
    role = tables.Column(accessor='script', orderable=False)

    class Meta:
        models = Feature
        fields = ('name', 'year_first_published', 'first_credit',
                  'issue_count', 'role')

    def __init__(self, *args, **kwargs):
        self.creator = kwargs.pop('creator')
        super(CreatorFeatureTable, self).__init__(*args, **kwargs)

    def order_first_credit(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'first_credit',
                                       'sort_name',
                                       'disambiguation',
                                       '-issue_count',
                                       'language__code')
        return (query_set, True)

    def render_first_credit(self, value):
        return value

    def render_issue_count(self, record):
        url = urlresolvers.reverse(
                'creator_feature_issues',
                kwargs={'creator_id': self.creator.id,
                        'feature_id': record.id})
        return mark_safe('<a href="%s">%s</a>' % (url,
                                                  record.issue_count))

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
