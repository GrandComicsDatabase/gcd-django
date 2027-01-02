import calendar
import unicodedata
import django.urls as urlresolvers
from django.db import models
from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.db.models import Prefetch
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericRelation
from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc

import django_tables2 as tables

from .gcddata import GcdData
from .award import ReceivedAward
from .datasource import DataSource, ExternalLink
from .image import Image
from apps.stddata.models import Country, Date, Script
from .support_tables import TW_COLUMN_ALIGN_RIGHT, _display_year
from apps.oi import states

MONTH_CHOICES = [(i, calendar.month_name[i]) for i in range(1, 13)]

NAME_TYPES = {
    'house': 5,
    'studio': 8,
    'ghost': 12,
    'joint': 13,
    'misspelled': 14,
}


# Letters that NFKD does not split into a base letter and an accent, with
# the letters that the collation utf8mb4_0900_ai_ci finds equal to them:
# o and l with a stroke, d and h with a bar, eth, the ligatures ae and
# oe, and katakana, equal to hiragana. Names in the GCD data differ in o
# and l with a stroke, ae, oe, katakana and the mark. The collation finds
# d and h with a bar and eth equal to d and h, but no such pair is in the
# data.
_BASE_LETTERS = str.maketrans(
  {'\u00f8': 'o', '\u0142': 'l', '\u0111': 'd', '\u0127': 'h',
   '\u00f0': 'd', '\u00e6': 'ae', '\u0153': 'oe',
   **{chr(code): chr(code - 0x60) for code in range(0x30a1, 0x30f7)}})


def _folded_name(name):
    """
    Return name in lower case, without accents, format marks (such as a
    left to right mark) and the letters of _BASE_LETTERS. display_credit
    uses it to find the name of the creator behind a house name that
    matches the house name. A database query found that name before,
    with the collation of the name column (utf8mb4_0900_ai_ci). On the
    GCD names the fold finds equal the same names as the collation, but
    it does not copy every rule of the collation: it ignores the
    Devanagari virama, which the collation keeps.
    """
    return ''.join(char for char in unicodedata.normalize('NFKD', name)
                   if not unicodedata.combining(char)
                   and unicodedata.category(char) != 'Cf')\
        .casefold().translate(_BASE_LETTERS)


def _display_day(date, table=False):
    if date.year:
        display = '%s ' % _display_date_year(date)
    else:
        if table:
            return mark_safe('&mdash;')
        display = 'year? '

    if date.month:
        display = '%s%s%s ' % (
          display, calendar.month_name[int(date.month)],
          '?' if date.month_uncertain else '')
    else:
        if table:
            return display
        display += 'month? '

    if date.day:
        display = '%s%s%s ' % (display, date.day.lstrip('0'),
                               '?' if date.day_uncertain else '')
    else:
        if table:
            return display
        display += 'day? '

    return display


def _display_date_year(date):
    """
    The year of a Date, '1978?' when it is a guess. A year with an unknown
    digit, '19??', holds its mark already. Used in the birth and death
    dates of a creator and in the name of the creator. No space comes before
    the mark, unlike _display_year: year, month and day each have a mark of
    their own, and a space would hide which of them it belongs to.
    """
    guess = date.year_uncertain and '?' not in date.year
    return '%s?' % date.year if guess else date.year


def _display_place(self, type, table=False):
    city = '%s_city' % type
    if getattr(self, city):
        display = '%s%s' % (getattr(self, city),
                            '?' if getattr(self, city + '_uncertain') else '')
    else:
        display = ''

    province = '%s_province' % type
    if getattr(self, province):
        if display:
            display += ', '
        display = '%s%s%s' % (display, getattr(self, province),
                              '?' if getattr(self,
                                             province + '_uncertain') else '')

    country = '%s_country' % type
    if getattr(self, country):
        if display:
            display += ', '
        display = '%s%s%s' % (display, getattr(self, country),
                              '?' if getattr(self,
                                             country + '_uncertain') else '')

    if display == '':
        if table:
            return mark_safe('&mdash;')
        else:
            return '?'
    return display


class NameType(models.Model):
    """
    Indicates the various types of names
    Multiple Name types could be checked per name.
    """

    class Meta:
        db_table = 'gcd_name_type'
        app_label = 'gcd'
        ordering = ('type',)
        verbose_name_plural = 'Name Types'

    description = models.TextField(default='', blank=True)
    type = models.CharField(max_length=50)

    def __str__(self):
        return '%s' % str(self.type)


class CreatorNameDetail(GcdData):
    """
    Indicates the various names of creator
    Multiple Name could be checked per creator.
    """

    class Meta:
        db_table = 'gcd_creator_name_detail'
        app_label = 'gcd'
        ordering = ['sort_name', '-creator__birth_date__year', 'type_id']
        verbose_name_plural = 'CreatorName Details'

    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, db_index=True, default='')
    is_official_name = models.BooleanField(default=False)
    given_name = models.CharField(max_length=255, db_index=True, default='')
    family_name = models.CharField(max_length=255, db_index=True, default='')
    creator = models.ForeignKey('Creator', on_delete=models.CASCADE,
                                related_name='creator_names')
    type = models.ForeignKey('NameType', on_delete=models.CASCADE,
                             related_name='creator_name_details', null=True)
    in_script = models.ForeignKey(Script, on_delete=models.CASCADE,
                                  default=Script.LATIN_PK)

    def display_credit(self, credit, url=True, compare=False, search=False,
                       show_sources=False):
        """
        Return the credit with this name as HTML, or as text without url.
        The credit itself is not changed, as the same credit object can be
        shown more than once, for example in rows that share a sequence.
        """
        co_name = ''
        as_name = ''
        extra_name = ''
        compare_info = ''
        relation = None
        credit_name = credit.credit_name
        if search:
            url = False
        if self.is_official_name:
            name = self.name
            if compare and self.creator.disambiguation:
                name += ' [%s]' % self.creator.disambiguation
            if self.type and self.type_id == NAME_TYPES['house']:
                if credit_name:
                    credit_name += ', house name'
                else:
                    credit_name = 'house name'
            elif self.type and self.type_id == NAME_TYPES['joint']:
                if credit_name:
                    credit_name += ', joint name'
                else:
                    credit_name = 'joint name'
        else:
            name = self.creator.gcd_official_name
            if compare and self.creator.disambiguation:
                name += ' [%s]' % self.creator.disambiguation
            if (credit.is_credited and not credit.credited_as) \
               or (self.type and self.type_id == NAME_TYPES['studio']) \
               or (self.in_script_id !=
                   self.creator.official_creator_detail.in_script_id):
                as_name = self
            if self.type and self.type_id == NAME_TYPES['ghost']:
                relation = self._active_relation()
                if relation:
                    as_name = relation.to_creator
                else:
                    as_name = self
            elif self.type and self.type_id == NAME_TYPES['house']:
                relation = self._active_relation()
                if relation:
                    # point to both, creator and house name
                    names = relation.to_creator.active_name_list
                    [as_name] = [detail for detail in names
                                 if detail.is_official_name]
                    if as_name != self.name:
                        folded = _folded_name(self.name)
                        matching_name = next((detail for detail in names
                                              if _folded_name(detail.name)
                                              == folded), None)
                        if matching_name:
                            as_name = matching_name
                else:
                    # handles case of house name with different spellings,
                    # show only the name as entered, not also official name
                    as_name = ""
                    name = self.name
                    if credit_name:
                        credit_name += ', house name'
                    else:
                        credit_name = 'house name'
            elif self.type and self.type_id == NAME_TYPES['joint']:
                relation = self._active_relation()
                if relation:
                    [as_name] = [detail for detail
                                 in relation.to_creator.active_name_list
                                 if detail.is_official_name]
                else:
                    as_name = self
            elif compare or search:
                # for compare and search use uncredited non-official-name
                as_name = self
            if self.type and self.type_id == NAME_TYPES['studio']:
                relation = self._active_relation()
                if relation:
                    co_name = relation.to_creator

        if credit.uncertain:
            name += ' ?'

        # no credited_as, signed_as
        if hasattr(credit, 'is_signed') and (
          credit.is_signed and not credit.signed_as) and (
          credit.is_signed and not credit.signature) and (
          credit.is_credited and not credit.credited_as) and (
          credit.is_credited and credit.creator.is_official_name):
            credit_attribute = 'credited, signed'
        elif hasattr(credit, 'is_signed') and (
          credit.is_signed and not credit.signed_as) and (
          credit.is_signed and not credit.signature):
            credit_attribute = 'signed'
        elif (credit.is_credited and not credit.credited_as and
              credit.creator.is_official_name):
            credit_attribute = 'credited'
        else:
            credit_attribute = ''

        if url:
            credit_text = '<a href="%s">%s</a>' % \
                          (self.creator.get_absolute_url(),
                           esc(name))
        else:
            credit_text = name
        if co_name:
            if self.type_id == NAME_TYPES['studio']:
                if url:
                    credit_text += ' of <a href="%s">%s</a>' % \
                                    (co_name.get_absolute_url(),
                                     esc(co_name.gcd_official_name))
                else:
                    credit_text += ' of %s' % co_name.gcd_official_name
            else:
                raise ValueError
        if as_name:
            if self.type_id == NAME_TYPES['ghost']:
                attribute = 'ghosted for '
                if relation:
                    display_as_name = as_name.gcd_official_name
                    if self.name != display_as_name:
                        extra_name = self.name
                else:
                    display_as_name = as_name.name
            elif self.type_id == NAME_TYPES['house']:
                attribute = 'under house name '
                display_as_name = as_name.name
            elif self.type_id == NAME_TYPES['joint']:
                attribute = 'under joint name '
                display_as_name = as_name.name
            elif (self.type_id == NAME_TYPES['misspelled'] and
                  credit.is_credited):
                attribute = 'misspelled as '
                display_as_name = as_name.name
            elif credit.is_credited and not credit.credited_as:
                attribute = 'credited as '
                display_as_name = as_name.name
            elif self.in_script_id != \
                    self.creator.official_creator_detail.in_script_id:
                attribute = ''
                display_as_name = as_name.name
            else:
                attribute = 'as '
                display_as_name = as_name.name
                if compare and self.type_id not in [NAME_TYPES['studio'], ]:
                    compare_info = '<br> Note: Non-official name '\
                                    'selected without credited-flag.'
            if url:
                credit_text += ' (%s<a href="%s">%s</a>)' % \
                                (attribute,
                                 as_name.get_absolute_url(),
                                 esc(display_as_name))
            else:
                credit_text += ' (%s%s)' % \
                                (attribute,
                                 display_as_name)
            if extra_name:
                credit_text = credit_text[:-1] + ' as %s)' % extra_name
        if credit.credited_as and not (getattr(credit, 'signed_as', None) and
                                       (credit.credited_as == credit.signed_as)
                                       ):
            if url:
                credit_text += ' (credited as %s)' % esc(credit.credited_as)
            else:
                credit_text += ' (credited as %s)' % credit.credited_as

        if credit_attribute:
            credit_text += ' (%s)' % credit_attribute
        if hasattr(credit, 'signature') and credit.signature:
            if url:
                from apps.gcd.templatetags.display import absolute_url
                credit_text += ' (signed as %s)' % \
                               absolute_url(credit.signature,
                                            credit.signature.signature,
                                            esc(credit.signature.name))
            else:
                credit_text += ' (signed as %s)' % credit.signature.name

        if credit.credited_as and getattr(credit, 'signed_as', None) and \
           (credit.credited_as == credit.signed_as):
            if url:
                credit_text += ' (credited, signed as %s)' % \
                                esc(credit.credited_as)
            else:
                credit_text += ' (credited, signed as %s)' % \
                                credit.credited_as
        else:
            if hasattr(credit, 'is_signed') and credit.signed_as:
                if url:
                    credit_text += ' (signed as %s)' % esc(credit.signed_as)
                else:
                    credit_text += ' (signed as %s)' % credit.signed_as

        if credit.is_sourced:
            if show_sources:
                credit_text += ' (sourced: %s)' % esc(credit.sourced_by)
            else:
                if url:
                    credit_text += ' <a hx-get="/credit/%d/source/"' % \
                      credit.id
                    credit_text += ' hx-target="body" hx-swap="beforeend"' +\
                                   ' style="cursor: pointer; color: #00e;">' +\
                                   '(sourced)</a>'
                else:
                    credit_text += ' (sourced)'

        if credit_name:
            if url:
                credit_text += ' (%s)' % esc(credit_name)
            else:
                credit_text += ' (%s)' % credit_name

        if compare_info:
            credit_text += compare_info

        return mark_safe(credit_text)

    @staticmethod
    def relations_for_credit():
        """
        Return the relations that are not deleted, with the creator each
        leads to and the names of that creator that are not deleted, as
        display_credit shows them for a ghost, house, joint or studio
        name. CoverIssueStoryTable loads them with the credits of its rows.
        """
        return CreatorRelation.objects.filter(deleted=False)\
            .select_related('to_creator')\
            .prefetch_related(Prefetch(
              'to_creator__creator_names',
              queryset=CreatorNameDetail.objects.filter(deleted=False),
              to_attr='active_name_list'))

    @classmethod
    def credit_name_prefetches(cls, path=''):
        """
        Return the prefetches, for a queryset of story or issue credits,
        of what display_credit reads for a credit under a name that is
        not the official one: the official name of the creator, to
        compare its script, as official_names, and the relation of a
        ghost, house, joint or studio name as active_relations.
        CoverIssueStoryTable._credits uses them for the credits of the
        sequences (issue page, on-sale lists), the issue view for the
        credits of the issue, Compare Changes and the Preview for the
        credits of a change. For a queryset of rows that have credits,
        path is the lookup from a row to its credits, with the two
        underscores that end it.
        """
        official_names = Prefetch(
          path + 'creator__creator__creator_names',
          queryset=cls.objects.filter(is_official_name=True).order_by(),
          to_attr='official_names')
        relations = Prefetch(
          path + 'creator__creator_relation',
          queryset=cls.relations_for_credit(),
          to_attr='active_relations')
        return [official_names, relations]

    def _active_relation(self):
        """
        Return the relation of this name that is not deleted, or None, for
        display_credit. A table that prefetched the relations as
        active_relations reads it from there.
        """
        if hasattr(self, 'active_relations'):
            return next(iter(self.active_relations), None)
        return self.relations_for_credit().filter(creator_name=self).first()

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_creator',
                kwargs={'creator_id': self.creator.id})

    def __str__(self):
        if self.creator.disambiguation:
            extra = ' [%s]' % self.creator.disambiguation
        else:
            extra = ''
        if self.is_official_name:
            return '%s%s' % (str(self.creator), extra)
        else:
            return '%s%s - %s' % (str(self.creator), extra, str(self.name))


class RelationType(models.Model):
    """
    The type of relation between two creators.
    """

    class Meta:
        db_table = 'gcd_relation_type'
        app_label = 'gcd'
        ordering = ('type',)
        verbose_name_plural = 'Relation Types'

    type = models.CharField(max_length=50)
    reverse_type = models.CharField(max_length=50)

    def __str__(self):
        return str(self.type)


class CreatorManager(models.Manager):
    """
    need to be manage creator model
    with this custom manager in future
    """
    pass


class Creator(GcdData):
    class Meta:
        app_label = 'gcd'
        ordering = ('sort_name', 'created',)
        verbose_name_plural = 'Creators'

    objects = CreatorManager()

    gcd_official_name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, db_index=True, default='')
    disambiguation = models.CharField(max_length=255, default='',
                                      db_index=True)

    birth_date = models.ForeignKey(Date, on_delete=models.CASCADE,
                                   related_name='+', null=True)
    death_date = models.ForeignKey(Date, on_delete=models.CASCADE,
                                   related_name='+', null=True)

    whos_who = models.URLField(null=True)
    external_link = models.ManyToManyField(ExternalLink)

    birth_country = models.ForeignKey(Country, on_delete=models.CASCADE,
                                      related_name='birth_country',
                                      null=True)
    birth_country_uncertain = models.BooleanField(default=False)
    birth_province = models.CharField(max_length=50)
    birth_province_uncertain = models.BooleanField(default=False)
    birth_city = models.CharField(max_length=200)
    birth_city_uncertain = models.BooleanField(default=False)

    death_country = models.ForeignKey(Country, on_delete=models.CASCADE,
                                      related_name='death_country',
                                      null=True)
    death_country_uncertain = models.BooleanField(default=False)
    death_province = models.CharField(max_length=50)
    death_province_uncertain = models.BooleanField(default=False)
    death_city = models.CharField(max_length=200)
    death_city_uncertain = models.BooleanField(default=False)

    portrait = GenericRelation(Image)
    awards = GenericRelation(ReceivedAward)

    bio = models.TextField()
    sample_scan = GenericRelation(Image)
    notes = models.TextField()

    data_source = models.ManyToManyField(DataSource)

    def _portrait(self):
        content_type = ContentType.objects.get_for_model(self)
        img = Image.objects.filter(object_id=self.id, deleted=False,
                                   content_type=content_type, type_id=4)
        if img:
            return img.get()
        else:
            return None

    portrait = property(_portrait)

    def _samplescan(self):
        content_type = ContentType.objects.get_for_model(self)
        img = Image.objects.filter(object_id=self.id, deleted=False,
                                   content_type=content_type, type_id=5)
        if img:
            return img.get()
        else:
            return None

    samplescan = property(_samplescan)

    def full_name(self):
        return str(self)

    def display_birthday(self):
        return _display_day(self.birth_date)

    def display_birthday_table(self):
        return _display_day(self.birth_date, table=True)

    def display_birthplace(self):
        return _display_place(self, 'birth')

    def display_birthplace_table(self):
        return _display_place(self, 'birth', table=True)

    def display_deathday(self):
        return _display_day(self.death_date)

    def display_deathplace(self):
        return _display_place(self, 'death')

    def linked_issues_count(self):
        from .issue import Issue
        return Issue.objects.filter(story__credits__creator__creator=self,
                                    story__credits__deleted=False)\
                            .distinct().count()

    def has_death_info(self):
        if str(self.death_date) != '':
            return True
        else:
            return False

    def has_dependents(self):
        if self.creator_names.filter(storycredit__deleted=False).exists():
            return True
        if self.creator_names.filter(issuecredit__deleted=False).exists():
            return True
        if self.creator_names.filter(
          storycreditrevision__changeset__state__in=states.ACTIVE).exists():
            return True
        if self.creator_names.filter(
          issuecreditrevision__changeset__state__in=states.ACTIVE).exists():
            return True
        if self.art_influence_revisions.active_set().exists():
            return True
        # TODO how to handle GenericRelation for ReceivedAward
        # if self.award_revisions.filter.active_set().count():
            # return True
        if self.degree_revisions.active_set().exists():
            return True
        if self.membership_revisions.active_set().exists():
            return True
        if self.non_comic_work_revisions.active_set().exists():
            return True
        if self.school_revisions.active_set().exists():
            return True
        if self.active_relations().exists():
            return True
        if self.active_influenced_creators().exists():
            return True

        return False

    def active_names(self):
        return self.creator_names.exclude(deleted=True)

    def _official_creator_detail(self):
        """
        Return the official name of the creator. A table that prefetched
        it as official_names reads it from there.
        """
        if hasattr(self, 'official_names'):
            # one official name, as get() below expects
            [official_name] = self.official_names
            return official_name
        return self.creator_names.get(is_official_name=True)

    official_creator_detail = property(_official_creator_detail)

    def active_art_influences(self):
        """
        Return the art influences the creator states, for the Art
        Influences list of the creator page. A linked influence comes
        with its creator and birth date, which its name shows.
        """
        return self.art_influences.exclude(deleted=True)\
                   .select_related('influence_link__birth_date')\
                   .order_by('influence_link__sort_name', 'influence_name')

    def active_influenced_creators(self):
        """
        Return the art influences that name the creator, for the Art
        Influences list of the creator page. Each comes with the creator
        that states it and its birth date, which its name shows.
        """
        return self.influenced_creators.exclude(deleted=True)\
                   .select_related('creator__birth_date')\
                   .order_by('creator__sort_name')

    def active_awards(self):
        """
        Return the awards of the creator, for the creator page, which
        shows each with its award.
        """
        return self.awards.exclude(deleted=True).select_related('award')

    def active_awards_for_issues(self):
        """
        Return the awards of the issues with a story the creator worked
        on, for the creator page, which shows each with its award and its
        issue, named with its series.
        """
        from .issue import Issue
        issues = Issue.objects.filter(story__credits__creator__creator=self,
                                      story__type_id__in=[10, 19, 20, 21, 27],
                                      awards__isnull=False).distinct()
        content_type = ContentType.objects.get(model='Issue')
        awards = ReceivedAward.objects.filter(content_type=content_type,
                                              object_id__in=issues,
                                              deleted=False)\
                                      .select_related('award')\
                                      .prefetch_related(GenericPrefetch(
                                        'recipient',
                                        [Issue.objects.select_related(
                                          'series')]))
        return awards

    def active_awards_for_stories(self):
        """
        Return the awards of the stories the creator worked on, for the
        creator page, which shows each with its award and its story,
        named with its type and features.
        """
        from .story import Story
        stories = Story.objects.filter(credits__creator__creator=self,
                                       awards__isnull=False).distinct()
        content_type = ContentType.objects.get(model='Story')
        awards = ReceivedAward.objects.filter(content_type=content_type,
                                              object_id__in=stories,
                                              deleted=False)\
                                      .select_related('award')\
                                      .prefetch_related(GenericPrefetch(
                                        'recipient',
                                        [Story.objects.select_related('type')
                                         .prefetch_related('feature_name')]))
        return awards

    def active_degrees(self):
        """
        Return the degrees of the creator, for the creator page, which
        shows each with its degree and school.
        """
        return self.degree_set.exclude(deleted=True)\
                   .select_related('degree', 'school')

    def active_memberships(self):
        """
        Return the memberships of the creator, for the creator page, which
        shows each with its type.
        """
        return self.membership_set.exclude(deleted=True)\
                   .select_related('membership_type')

    def active_non_comic_works(self):
        """
        Return the non-comic works of the creator that are not deleted.
        The creator page lists them with their type, role and years, so
        they come with these, in a number of queries that does not grow
        with the works.
        """
        return self.non_comic_work_set.exclude(deleted=True)\
                   .select_related('work_type', 'work_role')\
                   .prefetch_related('noncomicworkyears')

    def active_relations(self):
        """
        Return the relations of the creator with other creators. The
        creator page shows each with its type, the other creator and its
        birth date, and for a studio the names used, so they come with
        the relations.
        """
        return (self.from_related_creator.exclude(deleted=True) |
                self.to_related_creator.exclude(deleted=True))\
            .select_related('relation_type', 'from_creator__birth_date',
                            'to_creator__birth_date')\
            .prefetch_related('creator_name')

    def active_schools(self):
        """
        Return the schools of the creator, for the creator page, which
        shows each with its school.
        """
        return self.school_set.exclude(deleted=True).select_related('school')

    def active_signatures(self):
        """
        Return the signatures of the creator, for the creator page. Each
        comes with its scan as signature_images, which the signature
        property of CreatorSignature reads.
        """
        # type 7 is the scan of a signature
        return self.signatures.exclude(deleted=True).prefetch_related(
          Prefetch('image_resources',
                   queryset=Image.objects.filter(deleted=False, type_id=7),
                   to_attr='signature_images'))

    _update_stats = True

    def stat_counts(self):
        """
        Returns all count values relevant to this creator.
        """
        if self.deleted:
            return {}

        return {'creators': 1}

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_creator',
                kwargs={'creator_id': self.id})

    def get_portrait_url(self):
        if self.portrait:
            return self.portrait.cropped_face_url
        else:
            from django.templatetags.static import static
            return f"{static('img/avatar.png')}"

    def search_result_name(self):
        if self.disambiguation:
            extra = ' [%s]' % self.disambiguation
        else:
            extra = ''
        return self.__str__(extra)

    def __str__(self, extra=''):
        if self.birth_date.year:
            extra += ' (b. %s)' % _display_date_year(self.birth_date)
        return '%s%s' % (str(self.gcd_official_name), extra)


class CreatorSignature(GcdData):
    """
    Various signatures of a creator.
    """

    class Meta:
        db_table = 'gcd_creator_signature'
        app_label = 'gcd'
        ordering = ['name', '-creator__sort_name',
                    '-creator__birth_date__year']
        verbose_name_plural = 'Creator Signatures'

    name = models.CharField(max_length=255, db_index=True)
    creator = models.ForeignKey('Creator', on_delete=models.CASCADE,
                                related_name='signatures')
    notes = models.TextField()
    generic = models.BooleanField(default=False)
    data_source = models.ManyToManyField(DataSource)
    image_resources = GenericRelation(Image)

    def _signature(self):
        """
        Return the image of the signature, or None. A table that prefetched
        the images of the signatures as signature_images reads it there.
        """
        if hasattr(self, 'signature_images'):
            if not self.signature_images:
                return None
            # one image at most, as get() below expects
            [image] = self.signature_images
            return image
        content_type = ContentType.objects.get_for_model(self)
        img = Image.objects.filter(object_id=self.id, deleted=False,
                                   content_type=content_type, type_id=7)
        if img:
            return img.get()
        else:
            return None

    signature = property(_signature)

    @staticmethod
    def scan_prefetch(path=''):
        """
        Return the prefetch, for a queryset of story credits, of the scan
        of the signature of each credit as signature_images, which the
        signature property reads when display_credit shows a signed
        credit. CoverIssueStoryTable._credits uses it for the credits of
        the sequences, Compare Changes and the Preview for those of a
        change. For a queryset of rows that have credits, path is the
        lookup from a row to its credits, with the two underscores that
        end it.
        """
        # type 7 is the scan of a signature
        return Prefetch(
          path + 'signature__image_resources',
          queryset=Image.objects.filter(deleted=False, type_id=7),
          to_attr='signature_images')

    def has_dependents(self):
        if self.credits.filter(deleted=False).exists():
            return True
        if self.storycreditrevision_set.active_set().exists():
            return True

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_creator_signature',
                kwargs={'creator_signature_id': self.id})

    def full_name(self):
        return str(self)

    def object_page_name(self):
        return mark_safe("<a href='%s'>%s</a> - Signature" % (
          self.creator.get_absolute_url(), self.creator))

    def __str__(self):
        return '%s signature %s' % (str(self.creator),
                                    self.name)


class CreatorRelation(GcdData):
    """
    Relations between creators to relate any GCD Official name to any other
    name.
    """

    class Meta:
        db_table = 'gcd_creator_relation'
        app_label = 'gcd'
        ordering = ('to_creator', 'relation_type', 'from_creator')
        verbose_name_plural = 'Creator Relations'

    to_creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                   related_name='from_related_creator')
    from_creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                     related_name='to_related_creator')
    relation_type = models.ForeignKey(RelationType, on_delete=models.CASCADE,
                                      related_name='relation_type')
    creator_name = models.ManyToManyField(CreatorNameDetail,
                                          related_name='creator_relation')
    notes = models.TextField()
    data_source = models.ManyToManyField(DataSource)

    def pre_process_relation(self, creator):
        if self.from_creator == creator:
            return [self.to_creator, self.relation_type.type]
        if self.to_creator == creator:
            return [self.from_creator, self.relation_type.reverse_type]

    def object_page_name(self):
        return mark_safe("<a href='%s'>%s</a> : <a href='%s'>%s</a>" % (
          self.from_creator.get_absolute_url(), self.from_creator,
          self.to_creator.get_absolute_url(), self.to_creator))

    def __str__(self):
        return '%s >Relation< %s :: %s' % (str(self.from_creator),
                                           str(self.to_creator),
                                           str(self.relation_type)
                                           )


class School(models.Model):
    """
    record of schools
    """

    class Meta:
        app_label = 'gcd'
        ordering = ('school_name',)
        verbose_name_plural = 'Schools'

    school_name = models.CharField(max_length=200)

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_school',
                kwargs={'school_id': self.id})

    def object_page_name(self):
        return self

    def __str__(self):
        return str(self.school_name)


class CreatorSchool(GcdData):
    """
    record the schools creators attended
    """

    class Meta:
        db_table = 'gcd_creator_school'
        app_label = 'gcd'
        ordering = ('creator__sort_name',
                    'school_year_began', 'school_year_ended')
        verbose_name_plural = 'Creator Schools'

    creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                related_name='school_set')
    school = models.ForeignKey(School, on_delete=models.CASCADE,
                               related_name='creator')
    school_year_began = models.PositiveSmallIntegerField(null=True)
    school_year_began_uncertain = models.BooleanField(default=False)
    school_year_ended = models.PositiveSmallIntegerField(null=True)
    school_year_ended_uncertain = models.BooleanField(default=False)
    notes = models.TextField()
    data_source = models.ManyToManyField(DataSource)

    def has_dependents(self):
        return self.creator.pending_deletion()

    def display_years(self):
        """The years at the school for the page of the school."""
        if not self.school_year_began and not self.school_year_ended:
            return '?'

        return '%s - %s' % (
          _display_year(self.school_year_began,
                        self.school_year_began_uncertain),
          _display_year(self.school_year_ended,
                        self.school_year_ended_uncertain))

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_creator_school',
                kwargs={'creator_school_id': self.id})

    def object_page_name(self):
        return mark_safe("<a href='%s'>%s</a> - School" % (
          self.creator.get_absolute_url(), self.creator))

    def __str__(self):
        return '%s - %s' % (str(self.creator),
                            str(self.school.school_name))


class Degree(models.Model):
    """
    record of degrees
    """

    class Meta:
        app_label = 'gcd'
        ordering = ('degree_name',)
        verbose_name_plural = 'Degrees'

    degree_name = models.CharField(max_length=200)

    def __str__(self):
        return str(self.degree_name)


class CreatorDegree(GcdData):
    """
    record the degrees creators received
    """

    class Meta:
        db_table = 'gcd_creator_degree'
        app_label = 'gcd'
        ordering = ('degree_year',)
        verbose_name_plural = 'Creator Degrees'

    creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                related_name='degree_set')
    school = models.ForeignKey(School, on_delete=models.CASCADE,
                               related_name='degree', null=True)
    degree = models.ForeignKey(Degree, on_delete=models.CASCADE,
                               related_name='creator')
    degree_year = models.PositiveSmallIntegerField(null=True)
    degree_year_uncertain = models.BooleanField(default=False)
    notes = models.TextField()
    data_source = models.ManyToManyField(DataSource)

    def has_dependents(self):
        return self.creator.pending_deletion()

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_creator_degree',
                kwargs={'creator_degree_id': self.id})

    def object_page_name(self):
        return mark_safe("<a href='%s'>%s</a> - Degree" % (
          self.creator.get_absolute_url(), self.creator))

    def __str__(self):
        return '%s - %s' % (str(self.creator),
                            str(self.degree.degree_name))


class CreatorArtInfluence(GcdData):
    """
    record the Name of artistic influences for creators
    """

    class Meta:
        db_table = 'gcd_creator_art_influence'
        app_label = 'gcd'
        verbose_name_plural = 'Creator Art Influences'

    creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                related_name='art_influences')
    influence_name = models.CharField(max_length=200)
    influence_link = models.ForeignKey(Creator,
                                       on_delete=models.CASCADE,
                                       null=True,
                                       related_name='influenced_creators')
    notes = models.TextField()
    data_source = models.ManyToManyField(DataSource)

    # only one of the two will be set
    def influence(self):
        if self.influence_link:
            return self.influence_link.gcd_official_name
        else:
            return self.influence_name

    def has_dependents(self):
        return self.creator.pending_deletion()

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_creator_art_influence',
                kwargs={'creator_art_influence_id': self.id})

    def object_page_name(self):
        return mark_safe("<a href='%s'>%s</a> - Influence: %s" % (
          self.creator.get_absolute_url(), self.creator,
          self.influence()))

    def __str__(self):
        return '%s > %s' % (self.influence(), self.creator.gcd_official_name)


class MembershipType(models.Model):
    """
    type of Membership
    """

    class Meta:
        db_table = 'gcd_membership_type'
        app_label = 'gcd'
        verbose_name_plural = 'Membership Types'

    type = models.CharField(max_length=100)

    def __str__(self):
        return str(self.type)


class CreatorMembership(GcdData):
    """
    record societies and other organizations related to their
    artistic profession that creators held memberships in
    """

    class Meta:
        db_table = 'gcd_creator_membership'
        app_label = 'gcd'
        ordering = ('membership_type', 'organization_name')
        verbose_name_plural = 'Creator Memberships'

    creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                related_name='membership_set')
    organization_name = models.CharField(max_length=200)
    membership_type = models.ForeignKey(MembershipType,
                                        on_delete=models.CASCADE,
                                        null=True)
    membership_year_began = models.PositiveSmallIntegerField(null=True)
    membership_year_began_uncertain = models.BooleanField(default=False)
    membership_year_ended = models.PositiveSmallIntegerField(null=True)
    membership_year_ended_uncertain = models.BooleanField(default=False)
    notes = models.TextField()
    data_source = models.ManyToManyField(DataSource)

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_creator_membership',
                kwargs={'creator_membership_id': self.id})

    def display_years(self):
        """The years of the membership for the page of the creator."""
        if not self.membership_year_began and not self.membership_year_ended:
            return ''

        return '%s - %s' % (
          _display_year(self.membership_year_began,
                        self.membership_year_began_uncertain),
          _display_year(self.membership_year_ended,
                        self.membership_year_ended_uncertain))

    def has_dependents(self):
        return self.creator.pending_deletion()

    def object_page_name(self):
        return mark_safe("<a href='%s'>%s</a> - Membership" % (
          self.creator.get_absolute_url(), self.creator))

    def __str__(self):
        return '%s' % str(self.organization_name)


class NonComicWorkType(models.Model):
    """
    record the type of work performed
    """

    class Meta:
        db_table = 'gcd_non_comic_work_type'
        app_label = 'gcd'
        verbose_name_plural = 'NonComic Work Types'

    type = models.CharField(max_length=100)

    def __str__(self):
        return str(self.type)


class NonComicWorkRole(models.Model):
    """
    record the type of work performed
    """

    class Meta:
        db_table = 'gcd_non_comic_work_role'
        app_label = 'gcd'
        verbose_name_plural = 'NonComic Work Roles'

    role_name = models.CharField(max_length=200)

    def __str__(self):
        return str(self.role_name)


class CreatorNonComicWork(GcdData):
    """
    record the non-comics work of comics creators
    """

    class Meta:
        db_table = 'gcd_creator_non_comic_work'
        app_label = 'gcd'
        ordering = ('publication_title', 'employer_name', 'work_type')
        verbose_name_plural = 'Creator Non Comic Works'

    creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                related_name='non_comic_work_set')
    work_type = models.ForeignKey(NonComicWorkType, on_delete=models.CASCADE)
    publication_title = models.CharField(max_length=200)
    employer_name = models.CharField(max_length=200)
    work_title = models.CharField(max_length=255)
    work_role = models.ForeignKey(NonComicWorkRole, on_delete=models.CASCADE,
                                  null=True)
    work_urls = models.TextField()
    data_source = models.ManyToManyField(DataSource)
    notes = models.TextField()

    def has_dependents(self):
        return self.creator.pending_deletion()

    def display_years(self):
        """
        Return the years of the work as text, for the creator page and the
        page of the work. The years come in work_year order, the ordering
        of NonComicWorkYear, so years prefetched with the work are read
        without a query.
        """
        years = self.noncomicworkyears.all()
        if not years:
            return ''
        year_string = '%d' % years[0].work_year
        if years[0].work_year_uncertain:
            year_string += '?'
        year_before = years[0]
        year_range = False
        for year in years[1:]:
            if year_before.work_year+1 == year.work_year and \
              not year_before.work_year_uncertain and \
              not year.work_year_uncertain:
                year_range = True
            else:
                if year_range:
                    year_string += ' - %d; %d' % (year_before.work_year,
                                                  year.work_year)
                    if year.work_year_uncertain:
                        year_string += '?'
                else:
                    year_string += '; %d' % (year.work_year)
                    if year.work_year_uncertain:
                        year_string += '?'
                year_range = False
            year_before = year
        if year_range:
            year_string += ' - %d' % (year.work_year)
            if year.work_year_uncertain:
                year_string += '?'
        return year_string

    def get_absolute_url(self):
        return urlresolvers.reverse(
                'show_creator_non_comic_work',
                kwargs={'creator_non_comic_work_id': self.id})

    def object_page_name(self):
        return mark_safe("<a href='%s'>%s</a> - Other Work" % (
          self.creator.get_absolute_url(), self.creator))

    def __str__(self):
        return '%s' % (str(self.publication_title))


class NonComicWorkYear(models.Model):
    """
    record the year of the work
    There may be multiple years recorded
    """

    class Meta:
        db_table = 'gcd_non_comic_work_year'
        app_label = 'gcd'
        ordering = ('work_year',)
        verbose_name_plural = 'NonComic Work Years'

    non_comic_work = models.ForeignKey(CreatorNonComicWork,
                                       on_delete=models.CASCADE,
                                       related_name='noncomicworkyears')
    work_year = models.PositiveSmallIntegerField(null=True)
    work_year_uncertain = models.BooleanField(default=False)

    def __str__(self):
        return '%s - %s' % (str(self.non_comic_work),
                            str(self.work_year))


class CreatorBaseTable(tables.Table):
    creator = tables.Column(accessor='gcd_official_name',
                            verbose_name='Creator Name')
    issue_count = tables.Column(verbose_name='Issues',
                                initial_sort_descending=True,
                                attrs={'td': {'class':
                                              TW_COLUMN_ALIGN_RIGHT}})
    first_credit = tables.Column(verbose_name='First Credit',
                                 empty_values=('9999-99-99', None))

    def order_creator(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'sort_name')
        return (query_set, True)

    def order_first_credit(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'first_credit',
                                       'sort_name',)
        return (query_set, True)

    def render_creator(self, record):
        from apps.gcd.templatetags.display import absolute_url
        from apps.gcd.templatetags.credits import show_country_info
        display_country = "<img class='pe-1 inline' %s>" % (
          show_country_info(record.birth_country))
        return mark_safe(display_country) + absolute_url(record)

    def render_first_credit(self, value):
        return value

    def render_issue_count(self, record):
        url = urlresolvers.reverse(
                'creator_issues',
                kwargs={'creator_id': record.id})
        return mark_safe('<a href="%s">%s</a>' % (url, record.issue_count))

    def value_issue_count(self, value):
        return value


class CreatorSearchTable(CreatorBaseTable):
    date_of_birth = tables.Column(accessor='birth_date',
                                  verbose_name='Date of Birth')
    place_of_birth = tables.Column(accessor='pk',
                                   verbose_name='Place of Birth',
                                   orderable=False)

    class Meta:
        model = Creator
        fields = ('creator', 'date_of_birth', 'place_of_birth', 'first_credit',
                  'issue_count',)

    def order_date_of_birth(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'birth_date',
                                       'sort_name',)
        return (query_set, True)

    def render_date_of_birth(self, value):
        return _display_day(value, table=True)

    def value_date_of_birth(self, value):
        """A download holds the text of the page, '' for a missing one."""
        return _display_day(value, table=True).strip() if value.year else ''

    def value_place_of_birth(self, record):
        """A download holds the text of the page, '' for a missing one."""
        shown = _display_place(record, 'birth', table=True)
        return '' if shown == '&mdash;' else shown

    def render_place_of_birth(self, record):
        return _display_place(record, 'birth', table=True)


class CreatorTable(CreatorBaseTable):
    role = tables.Column(accessor='script', orderable=False)

    def __init__(self, *args, **kwargs):
        self.resolve_name = kwargs.pop('resolve_name', None)
        obj = kwargs.pop('object', None)
        if self.resolve_name and obj:
            setattr(self, self.resolve_name, obj)
        self.universe_id = kwargs.pop('universe_id', None)
        super().__init__(*args, **kwargs)

    def render_issue_count(self, record):
        if (self.resolve_name in ('character', 'group') and
                self.universe_id is not None):
            url = urlresolvers.reverse(
                '%s_origin_universe_creator_issues' % self.resolve_name,
                kwargs={'creator_id': record.id,
                        '%s_id' % self.resolve_name:
                        getattr(self, self.resolve_name).id,
                        'universe_id': self.universe_id})
        else:
            url = urlresolvers.reverse(
                    '%s_creator_issues' % self.resolve_name,
                    kwargs={'creator_id': record.id,
                            '%s_id' % self.resolve_name:
                            getattr(self, self.resolve_name).id})
        return mark_safe('<a href="%s">%s</a>' % (url, record.issue_count))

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


class CreatorPortraitTable(CreatorTable):
    class Meta:
        model = Creator
        fields = ('creator', 'first_credit', 'issue_count', 'role')
        row_attrs = {'class': 'w-[154px] shadow-md p-[2px]'}

    def render_creator(self, record):
        from apps.gcd.templatetags.display import absolute_url
        from apps.gcd.templatetags.credits import show_country_info
        # from apps.oi.models import _clear_image_cache
        # if record.portrait:
        # _clear_image_cache(record.portrait.cropped_face)
        # _clear_image_cache(record.portrait.face_portrait)
        display_face = "<a href='%s'>" \
                       "<img class='border-2 rounded-full' "\
                       "src='%s'></a>" % (record.get_absolute_url(),
                                          record.get_portrait_url())
        display_country = "<img class='pe-1 inline' %s>" % (
          show_country_info(record.birth_country))
        display_creator = absolute_url(record)
        return mark_safe(display_face + display_country + display_creator)


class CreatorNameTable(CreatorTable):
    creator = tables.Column(accessor='creator__gcd_official_name',
                            verbose_name='Creator Name')
    detail_name = tables.Column(accessor='name', verbose_name='Used Name')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.resolve_name:
            self.resolve_name = 'creator_name'

    def order_creator(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'creator__sort_name')
        return (query_set, True)

    def order_detail_name(self, query_set, is_descending):
        direction = '-' if is_descending else ''
        query_set = query_set.order_by(direction + 'sort_name')
        return (query_set, True)

    def render_issue_count(self, record):
        if (self.resolve_name in ('character', 'group') and
                self.universe_id is not None):
            url = urlresolvers.reverse(
                '%s_origin_universe_creator_name_issues' % self.resolve_name,
                kwargs={'creator_name_id': record.id,
                        '%s_id' % self.resolve_name:
                        getattr(self, self.resolve_name).id,
                        'universe_id': self.universe_id})
        else:
            url = urlresolvers.reverse(
                    '%s_creator_name_issues' % self.resolve_name,
                    kwargs={'creator_name_id': record.id,
                            '%s_id' % self.resolve_name:
                            getattr(self, self.resolve_name).id})
        return mark_safe('<a href="%s">%s</a>' % (url, record.issue_count))

    def render_creator(self, record):
        from apps.gcd.templatetags.display import absolute_url
        return absolute_url(record.creator)

    def value_creator(self, record):
        return str(record.creator)


class GenericCreatorTable(CreatorTable):
    class Meta:
        model = Creator
        fields = ('creator', 'first_credit', 'issue_count', 'role')


class GenericCreatorNameTable(CreatorNameTable):
    class Meta:
        model = CreatorNameDetail
        fields = ('creator', 'detail_name', 'first_credit', 'issue_count',
                  'role')
