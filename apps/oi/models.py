# -*- coding: utf-8 -*-
import itertools
import operator
import re
import calendar
import os
import glob
from stdnum import isbn
from datetime import timedelta

from django import forms
from django.conf import settings
from django.db import connection, models, transaction, IntegrityError
from django.db.models import F, Manager, prefetch_related_objects
from django.db.models.fields import Field, related
from django.contrib.auth.models import User
from django.urls import reverse
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey, \
                                               GenericRelation
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc
from django.core.validators import RegexValidator, URLValidator
from django.core.exceptions import ValidationError, FieldDoesNotExist

from imagekit.cachefiles.backends import CacheFileState
from imagekit.models import ImageSpecField
from imagekit.processors import ResizeToFit
from taggit.managers import TaggableManager

from apps.oi import states, relpath

from apps.stddata.models import Country, Language, Date, Script
from apps.stats.models import RecentIndexedIssue, CountStats

from apps.gcd.models import (
    Publisher, IndiciaPublisher, BrandGroup, Brand, BrandUse, Series,
    SeriesBond, Cover, Image, Issue, IssueCredit, PublisherCodeNumber,
    CodeNumberType, Story, StoryCredit, StoryCharacter, CharacterRole,
    StoryGroup, StoryArc, StoryArcRelation, Universe, Multiverse,
    CharacterOrderType, CharacterOrder,
    BiblioEntry, Reprint,
    SeriesPublicationType, SeriesBondType, StoryType, CreditType, FeatureType,
    Feature, FeatureLogo, FeatureRelation, FeatureNameDetail,
    Character, CharacterRelation, CharacterNameDetail,
    Group, GroupNameDetail, GroupRelation, GroupMembership,
    ImageType, Printer, IndiciaPrinter,
    Creator, CreatorArtInfluence, CreatorDegree, CreatorMembership,
    CreatorNameDetail, CreatorNonComicWork, CreatorSchool, CreatorRelation,
    CreatorSignature, NonComicWorkYear, Award, ReceivedAward, DataSource,
    ExternalLink, STORY_TYPES, CREDIT_TYPES, VCS_Codes)

from apps.gcd.models.gcddata import GcdData, GcdLink

from apps.gcd.models.issue import issue_descriptor
from apps.gcd.models.reprint import validate_reprint_issue_ids
from apps.gcd.models.story import show_feature, show_feature_as_text, \
                                  show_characters, show_title, \
                                  _build_character_identity_cache, \
                                  AD_TYPES, CharacterThroughOrder
from apps.gcd.models.support_tables import _display_year
from apps.gcd.models.image import CropToFace
from apps.indexer.views import ErrorWithMessage

from functools import reduce

LANGUAGE_STATS = ['de']

MONTH_CHOICES = [(i, calendar.month_name[i]) for i in range(1, 13)]

# Changeset type "constants"
CTYPES = {
    'unknown': 0,
    'publisher': 1,
    'brand': 2,
    'indicia_publisher': 3,
    'series': 4,
    'issue_add': 5,
    'issue': 6,
    'cover': 7,
    'issue_bulk': 8,
    'variant_add': 9,
    'two_issues': 10,
    'reprint': 11,
    'image': 12,
    'brand_group': 13,
    'brand_use': 14,
    'series_bond': 15,
    'creator': 16,
    'creator_art_influence': 17,
    'received_award': 18,
    'creator_degree': 19,
    'creator_membership': 20,
    'creator_non_comic_work': 21,
    'creator_relation': 22,
    'creator_school': 23,
    'award': 24,
    'feature': 25,
    'feature_logo': 26,
    'feature_relation': 27,
    'printer': 28,
    'indicia_printer': 29,
    'creator_signature': 30,
    'character': 31,
    'group': 32,
    'group_membership': 33,
    'character_relation': 34,
    'group_relation': 35,
    'universe': 36,
    'story_arc': 37,
    'story_arc_relation': 38
}

CTYPES_INLINE = frozenset((CTYPES['publisher'],
                           CTYPES['brand'],
                           CTYPES['brand_group'],
                           CTYPES['brand_use'],
                           CTYPES['indicia_publisher'],
                           CTYPES['printer'],
                           CTYPES['indicia_printer'],
                           CTYPES['series'],
                           CTYPES['story_arc'],
                           CTYPES['story_arc_relation'],
                           CTYPES['feature'],
                           CTYPES['feature_logo'],
                           CTYPES['feature_relation'],
                           CTYPES['universe'],
                           CTYPES['character'],
                           CTYPES['character_relation'],
                           CTYPES['group'],
                           CTYPES['group_relation'],
                           CTYPES['group_membership'],
                           CTYPES['cover'],
                           CTYPES['reprint'],
                           CTYPES['image'],
                           CTYPES['series_bond'],
                           CTYPES['award'],
                           CTYPES['creator'],
                           CTYPES['creator_art_influence'],
                           CTYPES['received_award'],
                           CTYPES['creator_degree'],
                           CTYPES['creator_membership'],
                           CTYPES['creator_non_comic_work'],
                           CTYPES['creator_relation'],
                           CTYPES['creator_school'],
                           CTYPES['creator_signature'],
                           ))

# Change types that *might* be bulk changes.  But might just have one revision.
CTYPES_BULK = frozenset((CTYPES['issue_bulk'],
                         CTYPES['issue_add']))

ACTION_ADD = 'bg-green-400'
ACTION_DELETE = 'bg-red-400'
ACTION_MODIFY = 'bg-yellow-400'

IMP_BONUS_ADD = 10
IMP_COVER_VALUE = 5
IMP_IMAGE_VALUE = 5
IMP_APPROVER_VALUE = 3
IMP_DELETE = 1


def update_count(field, delta, language=None, country=None):
    '''
    updates statistics, for all, per language, and per country
    CountStats with language=None is for all languages
    '''
    stat = CountStats.objects.get(name=field, language=None, country=None)
    stat.count = F('count') + delta
    stat.save()

    if language:
        stat = CountStats.objects.filter(name=field, language=language)
        if stat.count():
            stat = stat[0]
            stat.count = F('count') + delta
            stat.save()
        else:
            CountStats.objects.init_stats(language=language)

    if country:
        stat = CountStats.objects.filter(name=field, country=country)
        if stat.count():
            stat = stat[0]
            stat.count = F('count') + delta
            stat.save()
        else:
            CountStats.objects.init_stats(country=country)


def set_series_first_last(series):
    '''
    set first_issue and last_issue for given series
    '''
    issues = series.active_issues().order_by('sort_code')
    if issues.count() == 0:
        series.first_issue = None
        series.last_issue = None
    else:
        series.first_issue = issues[0]
        series.last_issue = issues[len(issues) - 1]
    series.save(update_fields=['first_issue', 'last_issue', 'modified'])


def validated_isbn(entered_isbn):
    '''
    returns ISBN10 or ISBN13 if valid ISBN, empty string otherwiese
    '''
    isbns = entered_isbn.split(';')
    valid_isbns = True
    for num in isbns:
        valid_isbns &= isbn.is_valid(num)
    if valid_isbns and len(isbns) == 1:
        return isbn.compact(isbns[0])
    elif valid_isbns and len(isbns) == 2:
        compacted_isbns = [isbn.compact(isbn.to_isbn13(i)) for i in isbns]
        # if two ISBNs it must be corresponding ISBN10 and ISBN13
        if compacted_isbns[0] == compacted_isbns[1]:
            # always store ISBN13 if both exist
            return compacted_isbns[0]
    return ''


def remove_leading_article(name):
    '''
    returns the name with the leading article (separated by "'"
    or whitespace) removed; a name with nothing after the article
    has no leading article and is returned unchanged
    '''
    article_match = re.match(r"\S?\w+['\s]\s*(.*)$", name, re.UNICODE)
    if article_match and article_match.group(1):
        return article_match.group(1)
    else:
        return name


def on_sale_date_as_string(issue):
    date = ''
    if issue.year_on_sale:
        date += '{0:?<4d}'.format(issue.year_on_sale)
    elif issue.day_on_sale or issue.month_on_sale:
        date += '????'
    if issue.month_on_sale:
        date += '-{0:02d}'.format(issue.month_on_sale)
    elif issue.day_on_sale:
        date += '-??'
    if issue.day_on_sale:
        date += '-{0:02d}'.format(issue.day_on_sale)
    return date


def on_sale_date_fields(on_sale_date):
    year_string = on_sale_date[:4].strip('?')
    if year_string:
        year = int(year_string)
    else:
        year = None
    month = None
    day = None
    if len(on_sale_date) > 4:
        month_string = on_sale_date[5:7].strip('?')
        if month_string:
            month = int(month_string)
        if len(on_sale_date) > 7:
            day = int(on_sale_date[8:10].strip('?'))
    return year, month, day


def get_keywords(source):
    return '; '.join(str(i) for i in source.keywords.all()
                                           .order_by('name'))


def save_keywords(revision, source):
    if revision.keywords:
        source.keywords.set([x.strip() for x in revision.keywords.split(';')])
        revision.keywords = '; '.join(
            str(i) for i in source.keywords.all().order_by('name'))
        revision.save()
    else:
        source.keywords.set([])


def _check_year(year):
    year = year.strip().strip('?')
    year_number = int(year)
    if len(year) != 4 or year_number < 0:
        raise forms.ValidationError('Enter valid years.')
    return year_number


def _imps_for_years(revision, field_name, year_began, year_ended):
    if field_name in (year_began, year_began + '_uncertain'):
        if not revision._seen_year_began and revision.__dict__[year_began]:
            revision._seen_year_began = True
            return True, 1
        return True, 0
    elif field_name in (year_ended, year_ended + '_uncertain'):
        if not revision._seen_year_ended and revision.__dict__[year_ended]:
            revision._seen_year_ended = True
            return True, 1
        return True, 0
    return False, None


def _prefetched(instance, field_name):
    """
    Whether the rows of the many-to-many field field_name of instance came
    with the list of a page, so that walking .all() reads nothing.
    """
    return field_name in getattr(instance, '_prefetched_objects_cache', {})


def _many_to_many_ids(instance, field_name):
    """
    The ids of the many-to-many field field_name of instance: from its rows
    when they came with the list of a page, else from a query of the ids.
    """
    related = getattr(instance, field_name)
    if _prefetched(instance, field_name):
        return [item.id for item in related.all()]
    return related.all().values_list('id', flat=True)


class Changeset(models.Model):

    state = models.IntegerField(db_index=True)

    indexer = models.ForeignKey('auth.User', on_delete=models.CASCADE,
                                db_index=True,
                                related_name='changesets')
    along_with = models.ManyToManyField(User,
                                        related_name='changesets_assisting')
    on_behalf_of = models.ManyToManyField(User,
                                          related_name='changesets_source')

    # Changesets don't get an approver until late in the workflow,
    # and for legacy cases we don't know who they were.
    approver = models.ForeignKey('auth.User', on_delete=models.CASCADE,
                                 db_index=True,
                                 related_name='approved_%(class)s', null=True)

    # In production, change_type is a tinyint(2) due to the small value set.
    change_type = models.IntegerField(db_index=True)
    migrated = models.BooleanField(default=False, db_index=True)
    date_inferred = models.BooleanField(default=False)

    imps = models.IntegerField(default=0)

    created = models.DateTimeField(auto_now_add=True, db_index=True)
    modified = models.DateTimeField(auto_now=True, db_index=True)

    def __init__(self, *args, **kwargs):
        models.Model.__init__(self, *args, **kwargs)
        self._inline_revision = None

    def _revision_sets(self):
        if self.change_type in [CTYPES['issue'], CTYPES['variant_add'],
                                CTYPES['two_issues']]:
            return (self.issuerevisions.all(),
                    self.issuecreditrevisions.all(),
                    self.storyrevisions.all(),
                    self.storycreditrevisions.all(),
                    self.storycharacterrevisions.all(),
                    self.storygrouprevisions.all(),
                    self.coverrevisions.all(),
                    self.reprintrevisions.all(),
                    self.publishercodenumberrevisions.all(),
                    self.externallinkrevisions.all(),
                    self.characterorderrevisions.all(),)

        if self.change_type in [CTYPES['issue_add'], CTYPES['issue_bulk']]:
            if self.issuerevisions.all().count() == 1 and \
               self.issuerevisions.get().variant_of:
                return (self.issuerevisions.all(),
                        self.issuecreditrevisions.all(),
                        self.storyrevisions.all(),
                        self.storycreditrevisions.all(),
                        self.storycharacterrevisions.all(),
                        self.storygrouprevisions.all(),
                        self.coverrevisions.all(),
                        self.reprintrevisions.all(),
                        self.publishercodenumberrevisions.all(),
                        self.externallinkrevisions.all(),
                        self.characterorderrevisions.all(),)
            elif self.issuerevisions.all().count() == 1:
                return (self.issuerevisions.all(),
                        self.issuecreditrevisions.all(),
                        self.publishercodenumberrevisions.all())
            else:
                return (self.issuerevisions.all().select_related('issue',
                                                                 'series'),
                        self.issuecreditrevisions.all(),)
        if self.change_type == CTYPES['cover']:
            return (self.coverrevisions.all(),
                    self.issuerevisions.all(),
                    self.storyrevisions.all())

        if self.change_type == CTYPES['story_arc']:
            return (self.storyarcrevisions.all(),)

        if self.change_type == CTYPES['story_arc_relation']:
            return (self.storyarcrelationrevisions.all(),)

        if self.change_type == CTYPES['feature']:
            return (self.featurerevisions.all(),
                    self.featurenamedetailrevisions.all(),
                    self.featurerelationrevisions.all(),
                    self.externallinkrevisions.all(),)

        if self.change_type == CTYPES['feature_logo']:
            return (self.featurelogorevisions.all(),
                    self.imagerevisions.all(),)

        if self.change_type == CTYPES['feature_relation']:
            return (self.featurerelationrevisions.all(),)

        if self.change_type == CTYPES['universe']:
            return (self.universerevisions.all(),)

        if self.change_type == CTYPES['character']:
            return (self.characterrevisions.all(),
                    self.characternamedetailrevisions.all(),
                    self.characterrelationrevisions.all(),
                    self.groupmembershiprevisions.all(),
                    self.externallinkrevisions.all())

        if self.change_type == CTYPES['character_relation']:
            return (self.characterrelationrevisions.all(),)

        if self.change_type == CTYPES['group']:
            return (self.grouprevisions.all(),
                    self.groupnamedetailrevisions.all(),)

        if self.change_type == CTYPES['group_relation']:
            return (self.grouprelationrevisions.all(),)

        if self.change_type == CTYPES['group_membership']:
            return (self.groupmembershiprevisions.all(),)

        if self.change_type == CTYPES['series']:
            return (self.seriesrevisions.all(),
                    self.issuerevisions.all().select_related('issue'),
                    self.issuecreditrevisions.all(),
                    self.storyrevisions.all(),
                    self.storycreditrevisions.all(),
                    self.storycharacterrevisions.all(),
                    self.storygrouprevisions.all(),
                    self.publishercodenumberrevisions.all(),
                    self.externallinkrevisions.all())

        if self.change_type == CTYPES['series_bond']:
            return (self.seriesbondrevisions.all()
                        .select_related('series_bond'),)

        if self.change_type == CTYPES['publisher']:
            return (self.publisherrevisions.all(), self.brandrevisions.all(),
                    self.indiciapublisherrevisions.all(),
                    self.externallinkrevisions.all())

        if self.change_type == CTYPES['brand']:
            return (self.brandrevisions.all(), self.branduserevisions.all(),
                    self.imagerevisions.all(),)

        if self.change_type == CTYPES['brand_group']:
            return (self.brandgrouprevisions.all(), self.brandrevisions.all(),
                    self.branduserevisions.all())

        if self.change_type == CTYPES['brand_use']:
            return (self.branduserevisions.all(),)

        if self.change_type == CTYPES['indicia_publisher']:
            return (self.indiciapublisherrevisions.all(),)

        if self.change_type == CTYPES['printer']:
            return (self.printerrevisions.all(),
                    self.indiciaprinterrevisions.all())

        if self.change_type == CTYPES['indicia_printer']:
            return (self.indiciaprinterrevisions.all(),)

        if self.change_type == CTYPES['reprint']:
            return (self.reprintrevisions.all(),)

        if self.change_type == CTYPES['image']:
            return (self.imagerevisions.all(),)

        if self.change_type == CTYPES['award']:
            return (self.awardrevisions.all(),)

        if self.change_type == CTYPES['creator']:
            return (self.creatorrevisions.all(),
                    self.datasourcerevisions.all(),
                    self.creatornamedetailrevisions.all(),
                    self.creatorartinfluencerevisions.all(),
                    self.receivedawardrevisions.all(),
                    self.creatordegreerevisions.all(),
                    self.creatormembershiprevisions.all(),
                    self.creatornoncomicworkrevisions.all(),
                    self.creatorrelationrevisions.all(),
                    self.creatorschoolrevisions.all(),
                    self.externallinkrevisions.all(),
                    )

        if self.change_type == CTYPES['creator_art_influence']:
            return (self.creatorartinfluencerevisions.all(),
                    self.datasourcerevisions.all())

        if self.change_type == CTYPES['received_award']:
            return (self.receivedawardrevisions.all(),
                    self.datasourcerevisions.all())

        if self.change_type == CTYPES['creator_degree']:
            return (self.creatordegreerevisions.all(),
                    self.datasourcerevisions.all())

        if self.change_type == CTYPES['creator_membership']:
            return (self.creatormembershiprevisions.all(),
                    self.datasourcerevisions.all())

        if self.change_type == CTYPES['creator_non_comic_work']:
            return (self.creatornoncomicworkrevisions.all(),
                    self.datasourcerevisions.all())

        if self.change_type == CTYPES['creator_relation']:
            return (self.creatorrelationrevisions.all(),
                    self.datasourcerevisions.all())

        if self.change_type == CTYPES['creator_school']:
            return (self.creatorschoolrevisions.all(),
                    self.datasourcerevisions.all())

        if self.change_type == CTYPES['creator_signature']:
            return (self.creatorsignaturerevisions.all(),
                    self.imagerevisions.all(),
                    self.datasourcerevisions.all())

    @property
    def revisions(self):
        """
        Fake up an iterable (not actually a list) of all revisions,
        in canonical order.
        This also iterates over freshly created revisions in one of the
        existing ones, if done in the correct order.
        """
        return itertools.chain(*self._revision_sets())

    def revisions_for_comparison(self):
        """Read credits together, using fresh revisions for each pass."""
        for revisions in self._revision_sets():
            if revisions.model is StoryRevision:
                revisions = revisions.prefetch_related(
                  *StoryRevision.credit_prefetches())
            elif revisions.model is StoryCreditRevision:
                # Credits also occur as revisions in their own right.
                revisions = revisions.select_related(
                  'creator', 'credit_type', 'signature',
                  'previous_revision__creator',
                  'previous_revision__credit_type',
                  'previous_revision__signature')
            yield from revisions

    @property
    def cached_revisions(self):
        """
        Fake up an iterable (not actually a list) of all revisions,
        in canonical order.
        Revisions are cached, this is for the queue view speed-up.
        """
        if not hasattr(self, '_save_revisions'):
            self._save_revisions = self._revision_sets()
        return itertools.chain(*self._save_revisions)

    def revision_count(self):
        return reduce(operator.add,
                      [rs.count() for rs in self._revision_sets()])

    def inline(self):
        """
        If true, edit the revisions of the changeset inline in the changeset
        page.  Otherwise, render a page for the changeset that links to a
        separate edit page for each revision.
        """
        return self.change_type in CTYPES_INLINE

    def inline_revision(self, cache_safe=False):
        if self.inline():
            if self._inline_revision is None:
                if self.change_type == CTYPES['publisher']:
                    # to filter out all the imprints in a publisher deletion
                    # changeset, probably still need this for correct handling
                    # of old revisions in change history, approved, editor_log
                    if self.publisherrevisions.count() > 1:
                        self._inline_revision = \
                            self.publisherrevisions.filter(is_master=True)[0]
                    else:
                        self._inline_revision = \
                            self.publisherrevisions.get()
                if self.change_type == CTYPES['cover']:
                    self._inline_revision = self.coverrevisions.filter()\
                                                .select_related(
                                                  'issue__series')[0]
                else:
                    if cache_safe is True:
                        return next(self.cached_revisions)
                    else:
                        self._inline_revision = next(self.revisions)
        return self._inline_revision

    def deleted(self):
        if self.inline():
            # everything but issues
            return self.inline_revision().deleted
        elif self.change_type == CTYPES['issue']:
            # single issue deletions
            return self.issuerevisions.get().deleted
        else:
            # bulk issue deletions not supported
            return False

    def editable(self):
        """
        Used for conditionals in templates, as bulk issue adds and edits as
        well as deletes cannot be edited after submission.
        """
        return (
            # TODO check creators re inline
            self.inline() or
            self.change_type in [CTYPES['issue'],
                                 CTYPES['variant_add'],
                                 CTYPES['two_issues'],
                                 CTYPES['series_bond'],
                                 CTYPES['creator'],
                                 CTYPES['creator_membership'],
                                 CTYPES['received_award'],
                                 CTYPES['creator_art_influence'],
                                 CTYPES['creator_non_comic_work']] or
            (
                self.change_type == CTYPES['issue_add'] and
                self.issuerevisions.count() == 1
            )
        ) and not self.deleted()

    def ordered_issue_revisions(self):
        """
        Used in the display.  Natural revision order must be by timestamp.
        """
        return self.issuerevisions.order_by('revision_sort_code', 'id')

    def queue_name(self):
        if self.change_type in CTYPES_BULK:
            ir_count = self.issuerevisions.count()
            if self.change_type == CTYPES['issue_bulk']:
                return str('%s and %d other issues' %
                           (self.issuerevisions.all()[0], ir_count - 1))
            if self.change_type == CTYPES['issue_add']:
                if ir_count == 1:
                    return str(self.issuerevisions.all()[0])
                elif ir_count > 1:
                    first = self.issuerevisions \
                                .order_by('revision_sort_code')[0]
                    last = self.issuerevisions \
                               .order_by('-revision_sort_code')[0]
                    return '%s %s - %s' % (first.series,
                                           first.display_number,
                                           last.display_number)
            return 'Unknown State'
        elif self.change_type == CTYPES['issue']:
            return next(self.cached_revisions).queue_name()
        elif self.change_type == CTYPES['two_issues']:
            issuerevisions = self.issuerevisions.all()
            name = issuerevisions[0].queue_name() + " and "
            if issuerevisions[0].variant_of == issuerevisions[1].issue:
                name += "base issue"
            else:
                name += issuerevisions[1].queue_name()
            return name
        elif self.change_type == CTYPES['variant_add']:
            return self.issuerevisions \
                       .get(variant_of__isnull=False).queue_name()
        elif self.change_type == CTYPES['image']:
            return self.imagerevisions.get().queue_name()
        elif self.change_type == CTYPES['series_bond']:
            return self.seriesbondrevisions.get().queue_name()
        elif self.change_type == CTYPES['creator']:
            return self.creatorrevisions.get().queue_name()
        else:
            return self.inline_revision(cache_safe=True).queue_name()

    def queue_descriptor(self):
        if self.change_type == CTYPES['issue_add']:
            return '[ADDED]'
        elif self.change_type == CTYPES['variant_add']:
            return '[VARIANT + BASE]'
        return next(self.cached_revisions).queue_descriptor()

    def changeset_action(self):
        """
        Produce a color representation of whether we're adding, removing
        or modifying data with this changeset.
        """
        if self.change_type in [CTYPES['issue_add'], CTYPES['variant_add']]:
            return ACTION_ADD
        elif self.change_type == CTYPES['issue_bulk']:
            return ACTION_MODIFY
        revision = next(self.cached_revisions)
        if revision.deleted:
            return ACTION_DELETE
        if not revision.previous_revision:
            return ACTION_ADD
        return ACTION_MODIFY

    def display_state(self):
        """
        Return the display text for the state.
        Makes it much easier to display state information in templates.
        """
        return states.DISPLAY_NAME[self.state]

    def _check_approver(self):
        """
        Check for a mentor, set to approver if necessary, and return the
        appropriate state for a submitted change.

        Set last issue even if we are part of a current series, because
        the is_current flag denotes that already and we may want to use the
        last issue to date sometimes.

        A change for an editor who is away goes to the general queue, unless
        its indexer is being mentored.
        """
        if self.approver is None and (
                self.indexer.indexer.is_mentored() and
                self.change_type != CTYPES['cover'] and
                self.change_type != CTYPES['image']):
            self.approver = self.indexer.indexer.mentor

        editor = getattr(self.approver, 'indexer', None)
        if editor is not None and editor.is_away:
            editor.release_changes([self])

        new_state = states.PENDING
        if self.approver is not None:
            new_state = states.REVIEWING
        return new_state

    def submit(self, notes='', delete=False, *, imps_calculated=False):
        """
        Submit changes for approval.
        If this is the first such submission or if the prior approver released
        the changes back to the general queue, by hand or by going away, then
        the changes go into the general approval queue.  If it is an edit in
        reply to a disapproval, then the changes go directly back into the
        approver's queue, unless the approver is away.  _check_approver has
        what differs for an indexer who is being mentored.
        """

        if (self.state != states.OPEN) and \
           not (delete and self.state == states.UNRESERVED):
            raise ErrorWithMessage(
                  "Only OPEN changes can be submitted for approval.")

        new_state = self._check_approver()

        self.comments.create(commenter=self.indexer,
                             text=notes,
                             old_state=self.state,
                             new_state=new_state)
        self.state = new_state

        # The empty-change check may have just calculated the points on
        # this locked changeset. A fresh total of zero is valid too.
        if not imps_calculated:
            self.calculate_imps()
        self.save()

    def retract(self, notes=''):
        """
        Retract a submitted change.

        This can only be done if the change is not being examined.  Users
        should contact the examiner if they would like to further edit
        a change that is under examination.
        """

        if self.state != states.PENDING:
            raise ErrorWithMessage("Only PENDING changes my be retracted.")
        if self.approver is not None:
            raise ErrorWithMessage(
                  "Only changes with no approver may be retracted.")

        self.comments.create(commenter=self.indexer,
                             text=notes,
                             old_state=self.state,
                             new_state=states.OPEN)
        self.state = states.OPEN
        self.save()

    def discard(self, discarder, notes=''):
        """
        Discard a change without comitting it back to the data tables.

        This may be done either by the indexer, effectively releasign the
        reservation, or by an approver, effectively canceling it.
        """
        if self.state not in states.ACTIVE:
            raise ErrorWithMessage("Only OPEN, PENDING, DISCUSSED, or "
                                   "REVIEWING changes may be discarded.")

        self.comments.create(commenter=discarder,
                             text=notes,
                             old_state=self.state,
                             new_state=states.DISCARDED)

        self.state = states.DISCARDED
        self.save()
        # The same statements whatever the size of the change: one for the
        # locks it holds, two for each kind of revision.
        self.revision_locks.all().delete()
        now = timezone.now()
        for revision_set in self._revision_sets():
            # an instance, as source_name is a property on some classes
            source = revision_set.model().source_name
            revision_set.filter(**{source + '__isnull': False}).update(
              previous_revision=None, committed=False, modified=now)
            revision_set.filter(**{source + '__isnull': True}).update(
              committed=False, modified=now)

        if self.approver:
            self.approver.indexer.add_imps(IMP_APPROVER_VALUE)

    def assign(self, approver, notes=''):
        """
        Set an approver who will examine the changes in this pending revision.

        This causes the revision to move out of the general queue and into
        the examiner's approval queue.
        """
        if self.state != states.PENDING:
            if self.state != states.REVIEWING or \
              (self.state == states.REVIEWING
               and not self.review_is_overdue()):
                raise ErrorWithMessage("Only PENDING changes can be reviewed.")

        # TODO: check that the approver has approval priviliges.
        if not isinstance(approver, User):
            raise TypeError("Please supply a valid approver.")

        self.comments.create(commenter=approver,
                             text=notes,
                             old_state=self.state,
                             new_state=states.REVIEWING)
        self.approver = approver
        self.state = states.REVIEWING
        self.save()

    def release(self, notes=''):
        """Take this change from its approver, who comments with notes."""
        if self.state not in states.ACTIVE or \
           self.approver is None:
            raise ErrorWithMessage(
                  "Only changes with an approver may be unassigned.")
        self.release_all([self], notes)

    @classmethod
    def release_all(cls, changes, notes):
        """
        Take these active changes from their approvers, with notes as the
        comment of each approver. A change under review goes back to the
        general queue, one that its indexer is editing stays with them. The
        queries are the same for any number of changes.
        """
        comments = []
        for change in changes:
            old_state = change.state
            if old_state in [states.DISCUSSED, states.REVIEWING]:
                change.state = states.PENDING
            comments.append(ChangesetComment(
              changeset=change, commenter_id=change.approver_id, text=notes,
              old_state=old_state, new_state=change.state))
            change.approver = None
            change.modified = timezone.now()
        ChangesetComment.objects.bulk_create(comments)
        cls.objects.bulk_update(changes, ['state', 'approver', 'modified'])

    def discuss(self, commenter, notes=''):
        if self.state not in [states.OPEN, states.REVIEWING] or \
           self.approver is None:
            raise ErrorWithMessage(
                  "Only changes with an approver may be discussed.")

        self.comments.create(commenter=commenter,
                             text=notes,
                             old_state=self.state,
                             new_state=states.DISCUSSED)
        self.state = states.DISCUSSED
        self.save()

    def approve(self, notes=''):
        """
        Approve a pending index from an approver's queue into production.

        This moves the revision to approved and copies its data back to the
        production display table.
        """

        # TODO Save handling of double approvals.
        # Although we have the following check here and in the view-code, we
        # got rare double approvals, which for adds resulted in two created
        # objects. With the below if on revision.source we do have another
        # check, which will avoid double saves of objects due to the call of
        # _free_revision_lock. It is to be seen if this is now safe for adds,
        # they will get a source on the first save, but maybe the second one
        # is fast enough ? We might be able to use RevisionLock on a revision
        # for add ?
        if self.state not in [states.DISCUSSED, states.REVIEWING] or \
           self.approver is None:
            raise ErrorWithMessage(
                  "Only REVIEWING changes with an approver can be approved.")

        for revision in self.revisions:
            # TODO rethink the depency handling during committing
            #
            # We might have saved other revision due to dependencies.
            # Other types, later in the itertools.chain, are fresh,
            # but revision of the same type can became stale
            # in self.revisions, so refresh_from_db. Could do a
            # check for type, i.e. same as before, to reduce db calls.
            # save the source status before the refresh for locks ?
            source = revision.source

            revision.refresh_from_db()

            # For adds we might generate additional revisions, and call
            # commit_to_display when generating these approvals. Check
            # committed status to avoid double adds.
            # TODO check regarding stats
            # TODO revision generated later in the chain will be
            #      picked by up self.revisions anyway, so maybe not needed
            #      for purpose of avoiding double adds.
            #      But check shouldn't hurt anyway ?
            if revision.committed is not True:
                # adds have a (created) source only after commit_to_display
                if source:
                    _free_revision_lock(source)
                # first free the lock, commit_to_display might delete source
                revision.commit_to_display()

        self.comments.create(commenter=self.approver,
                             text=notes,
                             old_state=self.state,
                             new_state=states.APPROVED)

        self.state = states.APPROVED
        self.save()
        self.indexer.indexer.add_imps(self.total_imps())
        self.approver.indexer.add_imps(IMP_APPROVER_VALUE)

        # TODO remove once all type of revisions are re-factored
        for revision in self.revisions:
            revision.committed = True
            revision.save()

    def disapprove(self, notes=''):
        """
        Send the change back to the indexer for more work.
        """
        # TODO: Should we validate that a non-empty reason is supplied
        # through the approver_notes field here or in the view layer?
        # Where should validation go in general?

        if self.state not in [states.DISCUSSED, states.REVIEWING] or \
           self.approver is None:
            raise ErrorWithMessage(
              "Only REVIEWING changes with an approver can be disapproved.")
        self.comments.create(commenter=self.approver,
                             text=notes,
                             old_state=self.state,
                             new_state=states.OPEN)
        self.state = states.OPEN
        self.save()

    def review_is_overdue(self):
        if timezone.now() - timedelta(weeks=1) > self.modified:
            return True
        elif (self.indexer.indexer.is_new and
              timezone.now() - timedelta(days=3) > self.modified and
              self.imps <= 20):
            return True
        else:
            return False

    def calculate_imps(self):
        """
        Go through and add up the imps from the revisions, but don't commit
        to the database.
        """
        self.imps = 0
        if self.change_type in CTYPES_BULK and self.issuerevisions.count() > 1:
            # Currently, bulk changes are only allowed when the changes
            # are uniform across all revisions in the change.  When we
            # allow non-uniform changes we may need to calculate all of
            # the imp revisions and take the maximum value or something.
            self.imps += next(self.revisions).calculate_imps()
        else:
            if self.change_type == CTYPES['cover']:
                # coverrevisions can have issuerevisions and storyrevisions
                # for variant uploads, but one shouldn't get imps for them
                revisions = self.coverrevisions.all()
            elif self.change_type == CTYPES['series']:
                # the issuerevisions of a series change come from moving the
                # series, which re-sets the brands and indicia publishers of
                # the issues automatically, one shouldn't get imps for them
                revisions = (revision for revision in
                             self.revisions_for_comparison()
                             if not isinstance(revision, IssueRevision))
            else:
                revisions = self.revisions_for_comparison()

            for revision in revisions:
                # Deletions are a bit strange.  Essentially, you get one
                # point per button you press, however many objects that
                # button deletes.  Similar to bulk adds counting the same
                # as a single add.  Story objects are deleted one at a time,
                # and multiple of them can be deleted in a single changeset
                # without deleting the entire issue.  Issue and other objects,
                # however, are only deleted when the entire action of the
                # changeset is a deletion.  So they get one IMP_DELETE no
                # matter what else was in the changeset.

                if revision.deleted:
                    if isinstance(revision, StoryRevision) or \
                       isinstance(revision, StoryCreditRevision) or \
                       isinstance(revision, IssueCreditRevision) or \
                       isinstance(revision, ReprintRevision) or \
                       isinstance(revision, CharacterNameDetailRevision) or \
                       isinstance(revision, CreatorNameDetailRevision) or \
                       isinstance(revision, DataSourceRevision) or \
                       isinstance(revision, StoryCharacterRevision) or \
                       isinstance(revision, StoryGroupRevision):
                        self.imps += IMP_DELETE
                    else:
                        self.imps = IMP_DELETE
                        return
                else:
                    self.imps += revision.calculate_imps()

    def magnitude(self):
        """
        A rough guide to the size of the change.  Currently implemented by
        examining the calculated imps, but may be switched to a changed field
        count of some sort if we change how imps work or decide that a
        different metric will work better as a size estimate.  For instance
        number of characters (as in letters, not the characters field) changed.
        """
        return self.imps

    def total_imps(self):
        """
        The total number of imps awarded for this changeset, including both
        field-calculated imps and bonuses such as the add bonus.
        """
        calculated = self.imps
        if self.change_type != CTYPES['cover'] and \
           self.change_type != CTYPES['image'] and \
           self.changeset_action() == ACTION_ADD:
            return calculated + IMP_BONUS_ADD
        return calculated

    def __str__(self):
        if self.inline():
            return str(self.inline_revision())
        if self.change_type in CTYPES_BULK:
            return self.queue_name()
        if self.change_type == CTYPES['issue']:
            return str(self.issuerevisions.all()[0])
        if self.change_type == CTYPES['two_issues']:
            return self.queue_name()
        if self.change_type == CTYPES['variant_add']:
            return self.queue_name() + ' [Variant]'
        if self.id:
            return 'Changeset: %d' % self.id
        return "Changeset"


class ChangesetComment(models.Model):
    """
    Comment class for revision management.

    We are not using Django's comments contrib package for several reasons:

    1.  Additional fields- we want to associate comments with state
        transitions, which also tells us who made the comment (since
        currently comments can only be made by the person changing the
        revision state, or by the indexer when saving intermediate edits.

        TODO: The whole bit where the indexer can end up tacking on a bunch
        of comments rather than having just one that they build up and edit
        and send in with the submission is not quite right.  Needs work still.

    2.  We don't need the anti-spam measures as these will not be accessible
        by the general public.  If we get a spammer with an account we'll have
        bigger problems than comments, and other ways to deal with them.

    3.  Unneeded fields.  This isn't really an obstacle to use, but the
        django comments system copies over a number of fields that we would
        not want copied in case they change (email, for instance).
    """
    class Meta:
        db_table = 'oi_changeset_comment'
        ordering = ['created']
        get_latest_by = "created"

    commenter = models.ForeignKey(User, on_delete=models.CASCADE)
    text = models.TextField(db_collation='utf8mb4_unicode_ci')

    changeset = models.ForeignKey(Changeset, on_delete=models.CASCADE,
                                  related_name='comments')

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE,
                                     null=True)
    revision_id = models.IntegerField(db_index=True, null=True)
    revision = GenericForeignKey('content_type', 'revision_id')

    old_state = models.IntegerField()
    new_state = models.IntegerField()
    created = models.DateTimeField(auto_now_add=True, editable=False)

    def display_old_state(self):
        return states.DISPLAY_NAME[self.old_state]

    def display_new_state(self):
        return states.DISPLAY_NAME[self.new_state]


def _get_revision_lock(object, changeset=None):
    try:
        with transaction.atomic():
            revision_lock = RevisionLock.objects.create(locked_object=object,
                                                        changeset=changeset)
    except IntegrityError:
        revision_lock = None
    return revision_lock


def _get_revision_locks(objects, changeset):
    """
    Take the locks of all the objects for the changeset with one INSERT, as
    _get_revision_lock does for one. Used for the dependent objects of a
    reservation (Revision._create_dependent_revisions and
    IssueRevision._do_create_dependent_revisions), so that its statements
    stay constant in the items (speed rule). The rows go in the order of
    content type and object, so that two reservations take them in one
    order. Return the locks, or None when another changeset holds one of
    them: the database refuses the whole INSERT and no lock is kept.
    """
    locks = sorted(
      (RevisionLock(content_type=ContentType.objects.get_for_model(item),
                    object_id=item.id, changeset=changeset)
       for item in objects),
      key=lambda lock: (lock.content_type_id, lock.object_id))
    if not locks:
        return locks
    try:
        with transaction.atomic():
            RevisionLock.objects.bulk_create(locks)
    except IntegrityError:
        return None
    return locks


def _free_revision_lock(object):
    with transaction.atomic():
        revision_lock = RevisionLock.objects.get(
          object_id=object.id,
          content_type=ContentType.objects.get_for_model(object))
        revision_lock.delete()


class RevisionLock(models.Model):
    """
    Indicates that a particular Changeset has a particular row locked.

    In order to have an active Revision for a given row, a Changeset
    must hold a lock on it.  Rows in this table represent locks,
    and the unique_together constraint on the content type and object id
    ensure that only one Changeset can hold an object's lock at a time.
    Locks are released by deleting the row.

    A lock with a NULL changeset is used to check that the object can
    be locked before creating a Changeset that would not be used
    if the lock fails.

    TODO: cron job to periodically scan for stale locks?
    """
    class Meta:
        db_table = 'oi_revision_lock'
        unique_together = ('content_type', 'object_id')

    changeset = models.ForeignKey(Changeset, on_delete=models.CASCADE,
                                  null=True,
                                  related_name='revision_locks')

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.IntegerField(db_index=True)
    locked_object = GenericForeignKey('content_type', 'object_id')


class RevisionManager(models.Manager):
    """
    Custom manager base class for revisions.
    """
    # We want to use these methods on reverse relation sets.
    use_for_related_fields = True

    def get_queryset(self):
        return RevisionQuerySet(self.model, using=self._db)

    def active(self):
        """
        Get the active revision, assuming that there is one.

        Throws the DoesNotExist or MultipleObjectsReturned exceptions on
        the appropriate Revision subclass, as it calls get() underneath.
        """
        return self.active_set().get()

    def active_set(self):
        """
        Get the active revision as a query set, which might be empty.

        Currently we do not expect multiple active revisions.
        """
        return self.filter(changeset__state__in=states.ACTIVE)

    def pending_deletions(self):
        """
        Filter to active revisions that are deleting their object.
        """
        return self.active_set().filter(deleted=True)

    def filter_pending_deletions(self, data_queryset):
        """
        Filter pending deletions out of a queryset of GcdBase-derived objects.

        Since this does not operate on Revision querysets, it should not be
        copied to the RevisionQuerySet class.
        """
        return data_queryset.exclude(
            revisions__deleted=True,
            revisions__changeset__state__in=states.ACTIVE).distinct()

    # H. TODO deprecated
    def _clone_revision(self, instance, instance_class,
                        changeset, check=True, **kwargs):
        """
        Given an existing instance, create a new revision based on it.

        This new revision will be where the edits are made.
        If there are no revisions, first save a baseline so that the pre-edit
        values are preserved.
        Entirely new publishers should be started by simply instantiating
        a new PublisherRevision directly.
        """
        if not isinstance(instance, instance_class):
            raise TypeError("Please supply a valid %s." % instance_class)

        revision = self._do_create_revision(instance,
                                            changeset=changeset,
                                            **kwargs)

        # Link to the previous revision for the data object.
        # It is an error not to have a previous revision for
        # a pre-existing data object.
        previous_revision = type(revision).objects.get(
                            next_revision=None,
                            changeset__state=states.APPROVED,
                            committed=True,
                            **{revision.source_name: instance})
        revision.previous_revision = previous_revision
        revision.save()

        return revision


class RevisionQuerySet(models.QuerySet):
    """
    Propagates the RevisionManager methods to further querysets.
    """
    def active(self):
        return self.get(changeset__state__in=states.ACTIVE)

    def active_set(self):
        return self.filter(changeset__state__in=states.ACTIVE)

    def pending_deletions(self):
        return self.active_set().filter(deleted=True)


class Revision(models.Model):
    """
    Abstract base class implementing the workflow of a revisable object.

    This holds the data while it is being edited, and remains in the table
    as a history of each given edit, including those that are discarded.

    A state column trackes the progress of the revision, which should
    eventually end in either the APPROVED or DISCARDED state.

    Various classmethods exist to get information about the revision fields
    so that they can be handled generically.  All of these method names
    start with _get and end with a suffix indicating the return value:

    fields:       a dictionary mapping field attribute names to field objects
    field_names:  a set of field attribute names
    field_tuples: a set of tuples of attribute names that may cross relations
    """
    class Meta:
        abstract = True

    objects = RevisionManager()

    changeset = models.ForeignKey(Changeset, on_delete=models.CASCADE,
                                  related_name='%(class)ss')
    previous_revision = models.OneToOneField('self', on_delete=models.CASCADE,
                                             null=True,
                                             related_name='next_revision')

    # If True, this revision deletes the object in question.  Other fields
    # should not contain changes but should instead be a record of the object
    # at the time of deletion and therefore match the previous revision.
    # If changes are present, then they were never actually published and
    # should be ignored in terms of history.
    deleted = models.BooleanField(default=False, db_index=True)

    # If True, this revision has been committed back to the display tables.
    # If False, this revision will never be committed.
    # If None, this revision is still active, and may or may not be committed
    # at some point in the future.
    committed = models.BooleanField(default=None, null=True, db_index=True)

    comments = GenericRelation(ChangesetComment,
                               content_type_field='content_type',
                               object_id_field='revision_id')

    created = models.DateTimeField(auto_now_add=True, db_index=True)
    modified = models.DateTimeField(auto_now=True, db_index=True)

    is_changed = False

    # These are initialized on first use- see the corresponding classmethods.
    # Set to None as an empty iterable is a valid possible value.
    _regular_fields = None
    _irregular_fields = None
    _single_value_fields = None
    _multi_value_fields = None
    _meta_fields = None

    # Child classes must set these properly.  Unlike source, they cannot be
    # instance properties because they are needed during revision construction.
    # H.TODO source_name = NotImplementedError
    source_class = NotImplementedError
    # H.TODO no separate _get_source

    @property
    def source(self):
        """
        The thing of which this is a revision.
        Since this is different for each revision,
        the subclass must override this.
        """
        # Call separate method for polymorphism
        return self._get_source()

    def _get_source(self):
        raise NotImplementedError

    @property
    def source_name(self):
        """
        Used to key lookups in various shared view methods.
        """
        # Call separate method for polymorphism
        return self._get_source_name()

    def _get_source_name(self):
        raise NotImplementedError

    @source.setter
    def source(self, value):
        """
        Used with source_class by base revision code to create new objects.
        """
        raise NotImplementedError

    # #####################################################################
    # Properties indicating the type of action this Revision is performing.
    @property
    def added(self):
        """
        True if this is an open or committed add.
        """
        return not self.previous_revision and not self.discarded

    @property
    def edited(self):
        """
        True if this open or committed and neither an add nor a delete.
        NOTE: This does not necessarily mean there have been any edits.
        """
        return bool(self.previous_revision and not
                    (self.deleted or self.discarded))

    @property
    def discarded(self):
        """
        For symmetry with committed and open.
        """
        return self.committed is False

    @property
    def open(self):
        """
        For symmetry with committed and discarded.
        """
        return self.committed is None

    # #####################################################################
    # Field declarations and classification.

    @classmethod
    def _classify_fields(cls):
        """
        Populates the regular and irregular field dictionaries.

        This should be called at most once during the life of the class.
        It relies on the excluded field set to filter out irrelevant fields.
        """
        if cls._regular_fields is not None:
            # Already classified.
            return

        # NOTE: As of Django 1.9, reverse relations show up in the list
        #       of fields, but are not actually Field instances.  Since
        #       we don't want them anyway, use this to filter them out.
        #
        #       In a future release of Django this will change, but should
        #       be covered in the release notes.  And presumably there
        #       will be a different reliable way to filter them out.
        excluded_names = cls._get_excluded_field_names()
        meta_names = cls._get_meta_field_names()
        # TODO: use OrderedDict after update to python 3, that should allow
        # an automatic way to generate an ordered field_list per model
        data_fields = {
            f.get_attname(): f
            for f in cls.source_class._meta.get_fields()
            if isinstance(f, Field) and f.get_attname() not in excluded_names
        }
        rev_fields = {
            f.get_attname(): f
            for f in cls._meta.get_fields()
            if isinstance(f, Field) and f.get_attname() not in excluded_names
        }
        cls._regular_fields = {}
        cls._irregular_fields = {}
        cls._single_value_fields = {}
        cls._multi_value_fields = {}
        cls._meta_fields = {}

        for name, data_field in data_fields.items():
            # Currently we do not have relations that are meta fields,
            # so just handle those here and move on to the next field.
            if name in meta_names:
                cls._meta_fields[name] = data_field
                continue

            # Note that ForeignKeys and OneToOneFields show up under the
            # attribute name for the actual key ('parent_id' instead of
            # 'parent'), so strip the _id off for more convenient use.
            # You can still pass the 'parent' form to _meta.get_field().
            # TODO: Is there a more reliable way to do this?  Cannot
            #       seem to find anything in the Django 1.9 API.
            key_name = name
            if ((data_field.many_to_one or data_field.one_to_one) and
                    name.endswith('_id')):
                # If these aren't the same we have no idea what's going
                # on, so an AssertionError is appropriate.
                assert cls.source_class._meta.get_field(key_name) == data_field
                key_name = name[:-len('_id')]

            if name not in rev_fields:
                # No corresponding revision field, so it can't be regular.
                cls._irregular_fields[key_name] = data_field
                continue

            # The internal type is the field type i.e. CharField or ForeignKey.
            rev_field = rev_fields[name]
            rev_ftype = rev_field.get_internal_type()
            data_ftype = data_field.get_internal_type()
            rev_target = (rev_field.target_field.get_attname()
                          if isinstance(rev_field, related.RelatedField)
                          else None)
            data_target = (data_field.target_field.get_attname()
                           if isinstance(data_field, related.RelatedField)
                           else None)

            if rev_ftype == data_ftype and rev_target == data_target:
                # Non-relational fields have a .rel of None.  While we should
                # never have identically named foreign keys that point to
                # different things, it's better to check than assume.
                #
                # Most of these fields can be copied, including ManyToMany
                # fields, although ManyToMany fields may need to be treated
                # differently in other ways, so we track them separately
                # as well.
                cls._regular_fields[key_name] = data_field

                if data_field.many_to_many or data_field.one_to_many:
                    cls._multi_value_fields[key_name] = data_field
                else:
                    cls._single_value_fields[key_name] = data_field

            elif isinstance(data_field,
                            TaggableManager) and name == 'keywords':
                # Keywords are regular but not assignable in the same way
                # as single- or multi-value fields as the keywords are
                # stored as a single string in revisions.
                cls._regular_fields[key_name] = data_field

            else:
                # There's some mismatch, so we don't know how to handle this.
                cls._irregular_fields[key_name] = data_field

    @classmethod
    def _get_excluded_field_names(cls):
        """
        Field names that appear to be regular fields but should be ignored.

        Any data object field that has a matching (name, type, and if
        relevant related type) field on the revision that should *NOT*
        be copied back and forth should be included here.

        It is not necessary to include non-matching fields here, whether
        they affect revision field values or not.

        Fields listed here may or may not be present on any given data object,
        but if they are present they should be omitted from automatic
        classification.

        Subclasses may add to this set, but should never remove fields from it.

        Deprecated fields should NOT be included, as they should continue
        to be copied back and forth until the data is all removed, at
        which point the field should be dropped from the data object.
        """
        # Not all data objects have all of these, but since this
        # is just used in set subtractions, that is safe to do.
        # All of these fields are common to multiple revision types.
        #
        # id, created, and modified are automatic columns
        # tagged_items is the reverse relation for 'keywords'
        # image_resources are handled through their own ImageRevisions
        return frozenset({
            'id',
            'created',
            'modified',
            'deleted',
            'tagged_items',
            'image_resources',
        })

    @classmethod
    def _get_deprecated_field_names(cls):
        """
        The set of field names that should not be allowed in new objects.

        These fields are still present in both the data object and revision
        tables, and should therefore be copied out of the data objects in
        case old values are still present and need to be preserved until
        they can be migrated.  But new values should not be allowed.
        """
        return frozenset()

    @classmethod
    def _get_meta_field_names(cls):
        """
        Fields that are about other fields, and only copied from rev to data.

        These fields are not included in either the regular or irregular
        field sets, nor the single value or multi value sets.  They are
        handled completely separately.

        See also _get_meta_fields() for more information.
        """
        return frozenset()

    @classmethod
    def _get_regular_fields(cls):
        """
        Data fields that can be predictably transferred to and from revisions.

        For most fields, this just means copying the value.  For a few
        such as keywords, there is a different but standard way of transferring
        the values.  For ManyToManyFields, the add/remove/set/clear methods
        can be used.
        """
        cls._classify_fields()
        return cls._regular_fields

    @classmethod
    def _get_irregular_fields(cls):
        """
        Data object fields that cannot be handled by generic revision code.

        These fields either don't exist on the revision, or they do not
        match types and we do not understand the mismatch as a well-known
        special case (i.e. keywords as CharField vs TaggableManager).
        """
        cls._classify_fields()
        return cls._irregular_fields

    @classmethod
    def _get_single_value_fields(cls):
        """
        The subset of regular fields that have a single value.
        """
        cls._classify_fields()
        return cls._single_value_fields

    @classmethod
    def _get_multi_value_fields(cls):
        """
        The subset of regular fields that have a queryset value.
        """
        cls._classify_fields()
        return cls._multi_value_fields

    @classmethod
    def _get_meta_fields(cls):
        """
        Fields that are not managed as primary data.

        These fields are usually meta-data of some sort, such as flags
        indicating data that needs revisiting.  Alternatively, they
        may be additional information calculated from primary data
        but cached in database fields.

        These field values may be changed in the data object without
        using a Revision, and Revisions should not attempt to keep
        them in sync.

        When committing a revision, the field must be activley set
        correctly as it is not copied *from* the data object, but
        will be copied back *to* it.

        Note that fields that are calculated either entirely within
        the revision, or entirely within the data object, but are
        never copied in either direction should *not* be included
        here.  This classification is essentially for fields that
        are only copied from revision to data object.
        """
        cls._classify_fields()
        return cls._meta_fields

    @classmethod
    def _get_conditional_field_tuple_mapping(cls):
        """
        A dictionary of field names mapped to their conditions.

        The conditions are stored as a tuple of field names that can
        be applied to an instance to get the value.
        For example, ('series', 'has_isbn') would mean that you
        could get the value by looking at revision.series.has_isbn
        """
        return {}

    @classmethod
    def _get_parent_field_tuples(cls):
        """
        The set of parent-ish objects that this revision may need to update.

        This should include parent chains up to the root data object(s) that
        need updating, for instance an issue should include its publisher
        by way of the series foreign key (as opposed to publishers found
        through other links, which are either duplicate or should be
        ignored.

        Elements of the set are tuples to allow for multiple parent levels.
        ForeignKey, ManyToManyField, and OneToOneField are all valid
        field types for this method.

        Note that if multiple parents along a path require updating, then
        each level of parent must be included.  In the issue example,
        ('series',) and ('series', 'publisher') must both be included.

        This allows for the case where an intermediate object does not
        require updating.
        """
        return frozenset()

    @classmethod
    def _get_major_flag_field_tuples(cls):
        """
        The set of flags that require further processing upon commit.

        These are stored as tuples in the same way as
        _get_parent_field_tuples().
        """
        return frozenset()

    @classmethod
    def _get_stats_category_field_tuples(cls):
        """
        These fields, when present, determine CountStats categories to update.

        This implementation works for any class that does not have to get
        these fields from a parent object.
        """
        stats_tuples = set()
        for name in ('country', 'language'):
            try:
                # We just call get_field to see if it raises, so we
                # ignore the return value.
                cls._meta.get_field(name)
                stats_tuples.add((name,))
            except FieldDoesNotExist:
                pass

        return stats_tuples

    # #####################################################################
    # Methods for creating (cloning) a Revision from a data object,
    # including hook methods for use in customizing the cloning process.

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        """
        Called just before saving to the database to handle unusual fields.

        Note that if there is a source data object, it will already be set.

        See clone() for usage of fork, fork_source, and exclude.
        """
        pass

    def _post_m2m_add(self, fork=False, fork_source=None, exclude=frozenset()):
        """
        Called after initial save to database and m2m population.

        This is for handling unusual fields that require the revision to
        already exist in the database.

        See clone() for usage of fork, fork_source, and exclude.
        """
        pass

    @classmethod
    def clone(cls, data_object, changeset, fork=False, exclude=frozenset(),
              **kwargs):
        """
        Given an existing data object, create a new revision based on it.

        This new revision will be where the edits are made.

        'fork' may be set to true to create a revision for a new data
        object based on an existing data object.  The source and
        previous_revision fields will be left null in this case.  Due to
        this, the source will be passed separately to the customization
        methods as 'fork_source'.

        Entirely new data objects should be started by simply instantiating
        a new revision of the appropriate type directly.

        A set (or set-like object) of field names to exclude from copying
        may be passed.  This is particularly useful for forking.
        """
        # We start with all assignable fields, since we want to copy
        # old values even for deprecated fields.
        rev_kwargs = {field: getattr(data_object, field)
                      for field
                      in set(cls._get_single_value_fields()) - exclude}

        # Keywords are not assignable but behave the same way whenever
        # they are present, so handle them here.
        if 'keywords' in set(cls._get_regular_fields()) - exclude:
            rev_kwargs['keywords'] = get_keywords(data_object)

        # Instantiate the revision.  Since we do not know the exact
        # field name for the data_object, set it through the source property.
        revision = cls(changeset=changeset, **rev_kwargs)

        if data_object and not fork:
            revision.source = data_object

            # Link to the previous revision for this data object.
            # It is an error not to have a previous revision for
            # a pre-existing data object.
            previous_revision = type(revision).objects.get(
                next_revision=None,
                changeset__state=states.APPROVED,
                **{revision.source_name: data_object})
            revision.previous_revision = previous_revision

        revision._pre_initial_save(fork=fork, fork_source=data_object,
                                   exclude=exclude, **kwargs)
        revision.save()

        # Populate all of the many to many relations that don't use
        # their own separate revision classes.
        for m2m in set(revision._get_multi_value_fields()) - exclude:
            getattr(revision, m2m).add(*list(getattr(data_object, m2m).all()))
        revision._post_m2m_add(fork=fork, fork_source=data_object,
                               exclude=exclude)

        return revision

    @classmethod
    def clone_forks(cls, data_objects, changeset, exclude=frozenset(),
                    fork=True, deleted=False, object_kwargs=None, **kwargs):
        """
        Create the revisions of new data objects based on existing ones, as
        clone() with fork=True does for one, but with one INSERT for all.

        Used for the credits, characters and groups of copied sequences
        (StoryRevision.copied_revisions and clone_revision), so that the
        statements of the copy do not grow with the items. The sources can
        be data objects or revisions: their field names are the same.

        Only the single value fields not in exclude are copied, by their
        stored value, so no foreign key is read; keywords with one read.
        With fork, many to many values are copied by the revision type that
        has them, in its override, and _post_m2m_add is not handled; MySQL
        does not return the ids of the new revisions.

        With fork False it does for all what clone() does for one existing
        data object, for the reservation of an issue and of the external
        links of an object (IssueRevision._do_create_dependent_revisions,
        _create_dependent_revisions): each revision gets its source and the
        approved revision before it, read once for all, and deleted as its
        value; after the INSERT the ids are read by the sources, and the
        many to many values of the sources are copied with one read and one
        INSERT per field.

        object_kwargs, one dict per data object, adds to kwargs what
        _pre_initial_save takes for that object alone, such as the story
        revision of a credit when several sequences are copied together, or
        the revision of its sequence in a reservation. Returns the new
        revisions.
        """
        data_objects = list(data_objects)
        if not data_objects:
            return []
        ids = [data_object.id for data_object in data_objects]
        fields = [field.get_attname() for name, field
                  in cls._get_single_value_fields().items()
                  if name not in exclude]
        if object_kwargs is None:
            object_kwargs = [{}] * len(data_objects)
        keywords = cls._keywords_of(ids, exclude)
        if not fork:
            source = cls._meta.get_field(cls.source_name).get_attname()
            previous = cls._previous_revisions(source, ids)
        revisions = []
        for data_object, own_kwargs in zip(data_objects, object_kwargs,
                                           strict=True):
            revision = cls(changeset=changeset, deleted=deleted,
                           **{field: getattr(data_object, field)
                              for field in fields})
            if keywords is not None:
                revision.keywords = keywords.get(data_object.id, '')
            if not fork:
                setattr(revision, cls.source_name, data_object)
                revision.previous_revision_id = previous[data_object.id]
            revision._pre_initial_save(fork=fork, fork_source=data_object,
                                       exclude=exclude,
                                       **{**kwargs, **own_kwargs})
            revisions.append(revision)
        cls.objects.bulk_create(revisions)
        if fork:
            return revisions

        # the lock of each source, taken in this transaction, keeps any
        # other changeset from holding a revision of it
        created = dict(cls.objects.filter(changeset=changeset,
                                          **{source + '__in': ids})
                                  .values_list(source, 'id'))
        for revision, data_object in zip(revisions, data_objects):
            revision.id = created[data_object.id]
        for name in sorted(set(cls._get_multi_value_fields()) - exclude):
            source_field = cls.source_class._meta.get_field(name)
            field = cls._meta.get_field(name)
            link = field.remote_field.through
            from_name = source_field.m2m_field_name() + '_id'
            to_name = source_field.m2m_reverse_field_name() + '_id'
            link.objects.bulk_create([
              link(**{field.m2m_field_name() + '_id': created[source_id],
                      field.m2m_reverse_field_name() + '_id': target_id})
              for source_id, target_id
              in source_field.remote_field.through.objects
                             .filter(**{from_name + '__in': ids})
                             .order_by('id')
                             .values_list(from_name, to_name)])
        return revisions

    @classmethod
    def copied_matches(cls, sources, existing, exclude=frozenset()):
        """
        Match the sources of a copy to the existing revisions, with one
        SELECT of the existing revisions, for Compare & Copy
        (compare_stories_copy). A source matches an existing revision when
        their single value fields are equal; a field in exclude matches
        the blank value. When more existing revisions match a source, the
        first in the default order is used. Sources with equal values that
        match no existing revision give one new revision. The values are
        compared in Python, as compare_changes does for the page: text that
        is different only in case or accents does not match, thus the copy
        replaces it with the text of the source.

        Returns the pairs of id and source id of the existing revisions, a
        dict from the id of each matched revision to the last source that
        matches it, and a list of the pairs of the first and the last
        source of each new revision.
        """
        names = list(cls._get_single_value_fields().items())
        blank = cls()._get_blank_values() if exclude else {}
        rows = list(existing.values_list(
          'id', cls.source_name + '_id',
          *[field.get_attname() for name, field in names]))
        found = {}
        for row in rows:
            found.setdefault(tuple(row[2:]), row[0])
        kept = {}
        new = {}
        for source in sources:
            key = tuple(blank[name] if name in exclude
                        else getattr(source, field.get_attname())
                        for name, field in names)
            if key in found:
                kept[found[key]] = source
            elif key in new:
                new[key][1] = source
            else:
                new[key] = [source, source]
        return [row[:2] for row in rows], kept, list(new.values())

    @classmethod
    def copy_into(cls, sources, existing, changeset, exclude=frozenset(),
                  remove=True, **kwargs):
        """
        Copy the sources into the existing revisions of a Compare & Copy
        (compare_stories_copy) with a constant number of statements: match
        them with copied_matches, create the revisions of the sources that
        match no existing revision with clone_forks, give the matched
        revisions the links of their sources with copy_matched_links, and
        when remove is True, remove the existing revisions that match no
        source with remove_uncopied. Returns the new revisions.
        """
        rows, kept, new = cls.copied_matches(sources, existing, exclude)
        revisions = cls.clone_forks([first for first, last in new],
                                    changeset, exclude=exclude,
                                    **cls.copied_link_values(new), **kwargs)
        cls.copy_matched_links(kept)
        if remove:
            cls.remove_uncopied(rows, kept)
        return revisions

    @classmethod
    def copied_link_values(cls, new):
        """
        Return the extra arguments of clone_forks for the new revisions of
        copy_into, from new, the pairs of the first and the last source of
        each new revision. A revision with links that the copy takes from
        the last source overrides it; here there are none.
        """
        return {}

    @classmethod
    def copy_matched_links(cls, kept):
        """
        Give the matched revisions of copy_into the links of their sources;
        kept is a dict from the revision id to its last matching source. A
        revision with such links overrides it; here there are none.
        """

    @classmethod
    def remove_uncopied(cls, rows, kept=frozenset()):
        """
        Remove the existing revisions of a copy that are not in kept, with
        a number of statements that does not grow with them; rows holds
        pairs of id and source id. A revision of an existing data object
        is marked deleted with one UPDATE, thus the approval deletes the
        data object; the added revisions are deleted by _delete_added.
        """
        marked = [id for id, source_id in rows
                  if id not in kept and source_id is not None]
        added = [id for id, source_id in rows
                 if id not in kept and source_id is None]
        if marked:
            # update() does not set the auto_now field as save() does
            cls.objects.filter(id__in=marked).update(
              deleted=True, modified=timezone.now())
        if added:
            cls._delete_added(added)

    @classmethod
    def _delete_added(cls, ids):
        """
        Delete the added revisions with these ids for remove_uncopied, in
        Compare & Copy (compare_stories_copy): one DELETE for the links of
        each many to many field, then one DELETE of the revisions, whatever
        their number. delete() of Django reads each revision and deletes
        them 100 at a time. An added revision has no source, so it was
        never approved: no next revision and no comment point to it, and
        no receiver listens to its deletion. A row that still points to
        one of them makes the DELETE fail, so nothing is left behind.
        """
        for field in cls._meta.many_to_many:
            field.remote_field.through.objects.filter(
              **{field.m2m_field_name() + '_id__in': ids}).delete()
        quote = connection.ops.quote_name
        with connection.cursor() as cursor:
            cursor.execute('DELETE FROM %s WHERE %s IN (%s)' % (
              quote(cls._meta.db_table), quote(cls._meta.pk.column),
              ', '.join(['%s'] * len(ids))), ids)

    @classmethod
    def _keywords_of(cls, ids, exclude=frozenset()):
        """
        The keywords of the data objects with these ids, as get_keywords
        gives them for one, read for all at once by clone_forks; None when
        the type has no keywords or they are excluded.
        """
        if 'keywords' not in set(cls._get_regular_fields()) - exclude:
            return None
        tagged = cls.source_class._meta.get_field('keywords').through
        names = {}
        for object_id, name in tagged.objects.filter(
              content_type=ContentType.objects.get_for_model(
                cls.source_class),
              object_id__in=ids).order_by('tag__name', 'tag_id') \
                                .values_list('object_id', 'tag__name'):
            names.setdefault(object_id, []).append(name)
        return {object_id: '; '.join(found)
                for object_id, found in names.items()}

    @classmethod
    def _previous_revisions(cls, source, ids):
        """
        The id of the approved revision of each source id, read for all at
        once by clone_forks; it raises as clone() does when a source has
        none or more than one.
        """
        rows = list(cls.objects.filter(next_revision=None,
                                       changeset__state=states.APPROVED,
                                       **{source + '__in': ids})
                               .values_list(source, 'id'))
        previous = dict(rows)
        if len(previous) < len(rows):
            raise cls.MultipleObjectsReturned(
              'more than one approved revision of a source')
        if len(previous) < len(set(ids)):
            raise cls.DoesNotExist('no approved revision of a source')
        return previous

    # ##################################################################
    # Methods for inventorying significant changes to the fields,
    # an handling those changes and the resulting updates to cached
    # values and statistics.

    def _reset_values(self):
        pass

    def _check_major_change(self, attrs):
        """
        Fill out the changes structure for a single attribute tuple.
        """
        old, new = self.source, self
        changes = {}

        # The name of the last foreign key is the name used for
        # tracking changes.  Except 'parent' is tracked as 'publisher'
        # for historical reasons.  Eventually we will likely switch
        # the 'parent' database fields to 'publisher'.
        name = 'publisher' if attrs[-1] == 'parent' else attrs[-1]

        if attrs == ('brand_emblem', 'group'):
            # Special case: a two-hop m2m path that RelPath below cannot
            # follow. If more m2m-related objects need stats updating,
            # we may need a more general mechanism.
            def brand_groups(issue_or_revision):
                groups = set()
                for emblem in issue_or_revision.brand_emblem.prefetch_related(
                        'group'):
                    groups.update(emblem.group.all())
                return groups

            # As in the generic path: an add has no old value and a
            # delete has no new value.
            old_value = brand_groups(old) if old and not self.added else set()
            new_value = brand_groups(new) if not self.deleted else set()
            multi_valued = True
            boolean_valued = False
        else:
            old_rp = relpath.RelPath(self.source_class, *attrs)
            new_rp = relpath.RelPath(type(self), *attrs)

            old_value = old_rp.get_value(old, empty=self.added)
            new_value = new_rp.get_value(new, empty=self.deleted)
            multi_valued = old_rp.multi_valued
            boolean_valued = old_rp.boolean_valued

        changed = '%s changed' % name
        if self.added or self.deleted:
            changes[changed] = True
        elif multi_valued:
            # Different QuerySet objects are never equal, even if they
            # express the same queries and have the same evaluation state.
            # So use sets for determining changes.
            changes[changed] = set(old_value) != set(new_value)
        else:
            changes[changed] = old_value != new_value

        if boolean_valued:
            # We only care about the direction of change for booleans.
            # At this time, it is sufficient to treat None for a NullBoolean
            # as False.  This can produce a "changed" (False to or from None)
            # in which both "to" and "from" are False.  Strange but OK.
            #
            # Without the bool(), if old_value (for from) or new_value
            # (for to) are None, then the changes would be set to None
            # instead of True or False.
            changes['to %s' % name] = bool((not old_value) and new_value)
            changes['from %s' % name] = bool(old_value and (not new_value))
        else:
            changes['old %s' % name] = old_value
            changes['new %s' % name] = new_value

        return changes

    def _get_major_changes(self, extra_field_tuples=frozenset()):
        """
        Returns a dictionary for deciding what additional actions are needed.

        Major changes are generally ones that require updating statistics
        and/or cached counts in the display tables.  They may also require
        other actions.

        This method bundles up all of the flags and old vs new values
        needed for easy conditionals and easy calls to update_all_counts().

        extra_field_tuples is a way for child classes to put additional fields
        into the changes dictionary through a super() call without having
        to put them in any of the sets that trigger special handling.
        This is useful for oddball fields that trigger custom code when
        changed, but don't fall into any of the usual patterns.
        """
        changes = {}
        for name_tuple in (self._get_parent_field_tuples() |
                           self._get_major_flag_field_tuples() |
                           self._get_stats_category_field_tuples() |
                           extra_field_tuples):
            changes.update(self._check_major_change(name_tuple))
        return changes

    def _adjust_stats(self, changes, old_counts, new_counts):
        """
        Handles universal statistics updating.

        Child classes should call this with super() before proceeding
        to adjust counts stored in their display objects.
        """
        if self.source_class._update_stats and (old_counts != new_counts or
                                                changes.get('country changed',
                                                            False) or
                                                changes.get('language changed',
                                                            False)):
            CountStats.objects.update_all_counts(
                old_counts,
                country=changes.get('old country', None),
                language=changes.get('old language', None),
                negate=True)
            CountStats.objects.update_all_counts(
                new_counts,
                country=changes.get('new country', None),
                language=changes.get('new language', None))

        deltas = {
            k: new_counts.get(k, 0) - old_counts.get(k, 0)
            for k in set(old_counts) | set(new_counts)
        }
        if any(deltas.values()) or True in list(changes.values()):
            for parent_tuple in self._get_parent_field_tuples():
                self._adjust_parent_counts(parent_tuple, changes, deltas,
                                           old_counts, new_counts)

            self.source.update_cached_counts(deltas)
            self.source.save()

    def _adjust_parent_counts(self, parent_tuple, changes, deltas,
                              old_counts, new_counts):
        """
        Handles the counts adjustment for a single parent.
        """
        # Always use the last attribute name for the parent name.
        # But switch 'parent' to 'publisher' (historical reasons).
        parent = (
            'publisher' if parent_tuple[-1] == 'parent' else parent_tuple[-1])

        changed = changes['%s changed' % parent]
        old_value = changes['old %s' % parent]
        new_value = changes['new %s' % parent]

        if parent_tuple == ('brand_emblem', 'group'):
            # Handle the special case of brand_emblem and group.
            # If we have more m2m-related objects that need stats
            # updating, we may need a more general mechanism.
            multi = True
        else:
            multi = relpath.RelPath(type(self), *parent_tuple).multi_valued

        if changed:
            if old_value:
                if multi:
                    for v in old_value:
                        v.update_cached_counts(old_counts, negate=True)
                        self._save_counts(v)
                else:
                    old_value.update_cached_counts(old_counts, negate=True)
                    self._save_counts(old_value)
            if new_value:
                if multi:
                    for v in new_value:
                        v.update_cached_counts(new_counts)
                        self._save_counts(v)
                else:
                    new_value.update_cached_counts(new_counts)
                    self._save_counts(new_value)

        elif old_counts != new_counts:
            # Doesn't matter whether we use old or new as they are the same.
            if multi:
                for v in new_value:
                    v.update_cached_counts(deltas)
                    self._save_counts(v)
            elif new_value:
                new_value.update_cached_counts(deltas)
                self._save_counts(new_value)

    @staticmethod
    def _save_counts(parent):
        """
        Saves only the counts that update_cached_counts() set on parent,
        and the time of the change.

        The parent was read at the start of the commit, so saving all of
        its row would put back older values that another request may
        have committed in the meantime.
        """
        # update_cached_counts() sets each count that it changes to an F()
        # expression, such as F('issue_count') + 1, and touches no other
        # field: the others keep the plain values read from the database.
        # So the fields that hold an expression are the counts to write.
        counts = [field.name for field in parent._meta.concrete_fields
                  if hasattr(getattr(parent, field.attname),
                             'resolve_expression')]
        parent.save(update_fields=counts + ['modified'])

    # #####################################################################
    # Methods for processing the indexer edits, in particular involving
    # several forms.

    def extra_forms(self, request):
        """
        Fetch additional forms of other/related objects for editing.
        """
        return {}

    def edit_scans(self):
        """
        Return the scans that the edit page shows above the form, as pairs
        of a label and an image.

        None by default; a revision whose data is read from a scan
        overrides it.
        """
        return []

    @classmethod
    def extra_forms_errors(cls, request, form, extra_forms):
        """
        Process additional forms for errors when validation failed.
        """
        pass

    def process_extra_forms(self, extra_forms):
        """
        Process additional forms of other/related objects on save.
        """
        pass

    def post_form_save(self):
        """
        Runs just after the revision and extra forms are saved.

        Handles connection between forms and between fields.
        """
        pass

    def edit_heading(self):
        """
        Return the heading that the tabbed edit form shows above its tabs.

        Empty by default; a revision whose form needs one overrides it.
        """
        return ''

    # #####################################################################
    # Methods for saving the Revision back to the data object, including
    # hook methods for customizing that process.

    def _pre_commit_check(self):
        """
        Runs sanity checks before anything else in commit_to_display.

        This method must not attempt to change anything, and should raise
        an exception if the check fails.  For conditions that can be
        fixed, use _handle_prerequisites.
        """
        pass

    def _handle_prerequisites(self, changes):
        """
        Creates/commits related revisions before committing this revision.

        This is where a revision subclass should look for other revisions
        that must be committed before the commit of this revision can
        proceed.  It should create and/or commit those prerequisite
        revisions as needed, updating this revision with the results
        if appropriate.

        This method should take into account the possibility that multiple
        revisions in a given changeset may have the same prerequisites, and
        either only perform actions that can be safely repeated or verify
        that prior revisions have not already handled things.

        This runs before the old stat counts are collected so that any
        changes from the prerequisites are accounted for in the stats,
        any any count updates are not double-counted.

        Note that prerequisite revisions may attempt to handle this
        revision as a dependent revision, so care must be taken to
        avoid loops.
        """
        pass

    def _pre_delete(self, changes):
        """
        Runs just before the data object is deleted in a deletion revision.
        """
        # for models of type GcdLink we need to clear the source info in
        # all revisions since the link object gets deleted
        #
        # TODO many models of this type have this routine as well, likely
        # not needed but an oversight during re-factor of these models ?
        # These models set directly to None the field that is referred
        # to as source, which seems to be doing the same thing as setting
        # self.source to None here. Double check.
        if GcdLink in type(self.source).mro():
            for revision in self.source.revisions.all():
                setattr(revision, 'source', None)
                revision.save()
            self.source = None
        pass

    def _post_create_for_add(self, changes):
        """
        Runs after a new object is created during an add.

        This is where things like adding many-to-many objects can be done.
        """
        pass

    def _post_assign_fields(self, changes):
        """
        Runs once the added or edited display object is set up.

        Fields that can't be copied directly are handled here.
        Not run for deletions.
        """
        pass

    def _pre_save_object(self, changes):
        """
        Runs just before the display object is saved.

        This is where additional processing related to the major changes,
        such as conditional field adjustments, can be done.
        """
        pass

    def _post_save_object(self, changes):
        """
        Runs just after the display object is saved.

        Typically used to handle many-to-many fields.
        """
        pass

    def _handle_dependents(self, changes):
        """
        Creates/commits related revisions after committing this revision.

        This is where a revision subclass should ensure that any revisions
        that depend on this revision get handled created and/or committed
        appropriately.

        This runs at the very end of commit_to_display(), after the new
        stats have been collected and handled.  Otherwise any counts
        adjusted in the revisions handled here would be double-counted
        by this revision's stats code as well.

        Note that dependent revisions may attempt to handle this revision
        as a prerequisite, so care must be taken to avoid loops.
        To help with this, self.committed will be set to True and this
        revision will be saved to the database by the time this method
        is called.
        """
        pass

    def _handle_dependent_image_revision(self):
        """
        align image from ModelRevision to Model
        """
        if self.changeset.imagerevisions.count():
            image_revision = self.changeset.imagerevisions.get()
            content_type = ContentType.objects.get_for_model(self.source)
            image_revision.object_id = self.source.id
            image_revision.content_type = content_type
            image_revision.save()

    def _copy_fields_to(self, target):
        """
        Used to copy fields from a revision to a display object.

        At the time when this is called, the revision may not yet have
        the display object set as self.source (in the case of a newly
        added object), so the target of the copy is given as a parameter.
        """
        fields_to_copy = self._get_single_value_fields().copy()
        fields_to_copy.update(self._get_meta_fields())
        c = self._get_conditional_field_tuple_mapping()
        for name in fields_to_copy:
            # If conditional, apply getattr until we produce the flag
            # value and only assign the field if that flag is True.
            if (name not in c or reduce(getattr, c[name], self)):
                setattr(target, name, getattr(self, name))

    def commit_to_display(self, clear_reservation=True):
        """
        Writes the changes from the revision back to the display object.

        Revisions should handle their own dependencies on other revisions.
        """
        self._pre_commit_check()
        changes = self._get_major_changes()

        self._handle_prerequisites(changes)
        old_stats = {} if self.added else self.source.stat_counts()

        if self.deleted:
            deleted_source = self.source
            self._pre_delete(changes)
            self._reset_values()
        else:
            if self.added:
                self.source = self.source_class()
                self._post_create_for_add(changes)

            self._copy_fields_to(self.source)
            self._post_assign_fields(changes)

        self._pre_save_object(changes)
        # Deletes of links are 'real', the source_id is reset in _pre_delete.
        # Some deletes therefore do not have self.source anymore.
        # It might be fine to just check self.deleted, but some sources
        # might need to be saved on a delete ?
        if not self.deleted or self.source:
            self.source.save()

        if self.added:
            # Reset the source because now it has a database id,
            # which we must save.  Just saving the added source while
            # it is attached does not update the revision with the newly
            # created source id from the database.
            #
            # We do this because it is easier for all other code if it
            # only works with self.source, no matter whether it is
            # an add, edit, or delete.
            # TODO refresh_from_db instead ?
            self.source = self.source

        self.committed = True
        self.save()

        # Keywords must be handled post-save for added objects, and
        # are safe to handle here for other types of revisions.
        # Deleted objects lose their keywords, the revision keeps them
        # as text for the change history.
        if 'keywords' in self._get_regular_fields():
            if self.deleted:
                self.source.keywords.clear()
            else:
                save_keywords(self, self.source)

        for multi in self._get_multi_value_fields():
            old_rp = relpath.RelPath(type(self), multi)
            new_rp = relpath.RelPath(type(self.source), multi)
            new_rp.set_value(self.source, old_rp.get_value(self))

        self._post_save_object(changes)
        if self.deleted:
            deleted_source.delete()
        # some source objects get deleted, but these do not have stats
        if self.source:
            new_stats = self.source.stat_counts()
            self._adjust_stats(changes, old_stats, new_stats)
        self._handle_dependents(changes)

    # #####################################################################
    # Methods not involved in the Revision lifecycle.

    def __str__(self):
        """
        String representation for debugging purposes only.

        No UI should rely on this representation being suitable for end users.
        """
        # It's possible to add and delete something at the same time,
        # although we don't currently allow it.  In theory one could
        # edit and delete, although we don't even have any way to indicate
        # that currently.
        action = []
        if self.added:
            action.append('adding')
        if self.edited:
            action.append('editing')
        if self.deleted:
            action.append('deleting')

        return '%r %s %s %r (%r) change %r' % (
            self.id,
            ' & '.join(action),
            self.source_class.__name__,
            self.source,
            None if self.source is None else self.source.id,
            None if self.changeset_id is None else self.changeset_id,
        )

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    def _changed(self):
        """
        The dictionary of change information between this revision and the
        previous revision of the same source object.
        """
        pass

    def field_list(self):
        """
        Public field list interface, in case we ever decide we want
        to process child class field lists before returning them.
        """
        return self._field_list()

    def _field_list(self):
        """
        Default implementation for objects that have no fields (like covers).
        """
        return []

    def _get_blank_values(self):
        """
        Create a dictionary with the "blank" values for all of the fields
        of this type of revision.  This is used to determine the change
        value of newly added objects.  Blank values are often not allowed
        in the database (i.e. NOT NULL columns) so this cannot be done
        with a revision instance.  Blank values should be set.
        """
        raise NotImplementedError

    def previous(self):
        # We never spontaneously gain a previous revision during normal
        # operation, so it's safe to cache this.
        if hasattr(self, '_prev_rev'):
            return self._prev_rev

        self._prev_rev = self.previous_revision

        # prev_rev is self.previous_revision, unless it is a variant issue add
        if self.added and type(self) is IssueRevision and self.variant_of:
            # for variant adds compare against base issue
            self._prev_rev = self.variant_of.revisions \
                                 .filter(committed=True,
                                         created__lt=self.created) \
                                 .latest('created')
        # edits which are not comitted do not have a stored previous revision
        elif self.committed is False and self.source:
            self._prev_rev = self.source.revisions \
                                 .filter(committed=True,
                                         created__lte=self.created) \
                                 .latest('created')
        return self._prev_rev

    def posterior(self):
        # This would be in the db cache anyway, but this way we
        # save db-calls in some cases.
        # During normal operation we cannot gain a new revision, so it's safe
        if hasattr(self, '_post_rev'):
            return self._post_rev

        self._post_rev = None
        if hasattr(self, 'next_revision'):
            self._post_rev = self.next_revision
        return self._post_rev

    def compare_changes(self, compare_revision=None):
        """
        Set up the 'changed' property so that it can be accessed conveniently
        from a template.  Template calling limitations prevent just
        using a parameter to compare one field at a time.
        """
        self.changed = {}
        self.is_changed = False

        if self.deleted:
            # deletion counts as changed to ease conditional for
            # collapsing sequences in bits/compare.html
            self.is_changed = True
            return

        # if we want to compare to some other revision, call with it
        if compare_revision:
            prev_rev = compare_revision
        else:
            prev_rev = self.previous()

        if prev_rev is None:
            self.is_changed = True
            prev_values = self._get_blank_values()
            get_prev_value = lambda field: prev_values[field]  # noqa: E731
        else:
            get_prev_value = lambda field: getattr(prev_rev,  # noqa: E731
                                                   field)
        for field_name in self.field_list():
            old = get_prev_value(field_name)
            new = getattr(self, field_name)
            if type(new) is str:
                field_changed = old.strip() != new.strip()
            elif isinstance(old, Manager):
                old = _many_to_many_ids(prev_rev, field_name)
                new = _many_to_many_ids(self, field_name)
                field_changed = set(old) != set(new)
            elif isinstance(new, Date):
                old = str(old)
                new = str(new)
                field_changed = old != new
            elif isinstance(new, Manager):
                new = _many_to_many_ids(self, field_name)
                if new:
                    field_changed = True
                else:
                    field_changed = False
            else:
                field_changed = old != new
            self.changed[field_name] = field_changed
            self.is_changed |= field_changed
        if not self.is_changed and type(self) in [IssueRevision,
                                                  StoryRevision]:
            self.is_changed = self.has_reprint_revisions()

    def _start_imp_sum(self):
        """
        Hook for subclasses to initialize state for an IMP calculation.
        For instance, if a subclass is keeping track of whether either of a
        pair of fields that together represent an IMP have been seen, this
        hook can be used to clear that state before a new calculation begins.
        """
        pass

    def _imps_for(self, field_name):
        """
        Each revision subclass should override this and have it return the
        number of IMPs that a field should add to the total.  Note that this
        may be stateful as a change in one field may have already been
        accounted for due to a change in a related field.  Child classes may
        maintain state for this sort of tracking, and the _start_imp_sum hook
        should be overridden to clear any such state.
        """
        raise NotImplementedError

    def calculate_imps(self):
        """
        Calculate and return the number of Index Measurement Points that this
        revision is worth.  Relies on self.changed being set.
        """
        imps = 0
        self.compare_changes()
        if self.deleted or not self.is_changed:
            return imps

        other_imp = self._start_imp_sum()
        if other_imp:
            imps += other_imp
        for field_name in self.field_list():
            if field_name in self.changed and self.changed[field_name]:
                imps += self._imps_for(field_name)
        return imps

    def queue_name(self):
        """
        Long name form to display in queues.
        This allows revision objects to use their linked object's __str__
        method for compatibility in preview pages, but display a more
        verbose form in places like queues that need them.

        Derived classes should override _queue_name to supply a base string
        other than the standard unicode representation.
        """
        return self._queue_name()

    def _queue_name(self):
        return str(self)

    def queue_descriptor(self):
        """
        Display descriptor for queue name
        """
        if self.source is None:
            return '[ADDED]'
        if self.deleted:
            return '[DELETED]'
        return ''

    def save_added_revision(self, changeset, **kwargs):
        """
        Add the remaining arguments and many to many relations for an unsaved
        added revision produced by a model form.  The general workflow
        should be:

        revision = form.save(commit=False)
        revision.save_added_revision() # optionally with kwargs

        Since this prevents the form from adding any many to many
        relationships, the _do_save_added_revision method on each concrete
        revision class needs be certain to save any such relations that come
        from the form.
        """
        self.changeset = changeset
        self._do_complete_added_revision(**kwargs)
        self.save()

    def _do_complete_added_revision(self, **kwargs):
        """
        Hook for individual revisions to process additional parameters
        necessary to create a new revision representing an added record.
        By default no additional processing is done, so subclasses are
        free to override this method without calling it on the parent class.
        """
        pass

    def _create_dependent_revisions(self, delete=False, **kwargs):
        """
        Some Revisions have dependent objects, this locks the objects and
        creates the corresponding revisions.
        """
        if hasattr(self.source, 'external_link'):
            external_links = list(self.source.external_link.all())
            if _get_revision_locks(external_links, self.changeset) is None:
                raise IntegrityError("needed External Link lock not possible")
            ExternalLinkRevision.clone_forks(
              external_links, self.changeset, fork=False,
              deleted=delete and self.deleted, object_revision=self)
        self._do_create_dependent_revisions(delete, **kwargs)

    def _create_external_link_formset(self, request):
        from apps.oi.forms import ExternalLinkRevisionFormSet

        return (ExternalLinkRevisionFormSet(
          request.POST or None,
          instance=self,
          queryset=self.external_link_revisions.filter(deleted=False)))

    def _process_external_link_formset(self, extra_forms):
        external_link_formset = extra_forms['external_link_formset']
        _process_formset(self, external_link_formset, generic=True)
        removed_external_links = external_link_formset.deleted_forms
        if removed_external_links:
            _removed_related_objects(removed_external_links, 'external_link')

    def _do_create_dependent_revisions(self, delete=False, **kwargs):
        """
        Some Revisions have dependent objects, this locks the objects and
        creates the corresponding revisions.
        """
        pass

    def has_keywords(self):
        return self.keywords != ''

    def objects_to_compare(self):
        """
        Objects that the compare page lists next to this revision, so that
        the approver can check the change against them, such as the
        possible duplicates of an added object: a heading and rows of
        (url, name, image, note). Derived classes override it; by default
        there is nothing to list.
        """
        return '', []

    def queued_compare_row(self):
        """
        The row of this revision in the queue for objects_to_compare: a
        link to its compare page, named with the state of its changeset.
        """
        return (reverse('compare', kwargs={'id': self.changeset_id}),
                '%s, %s' % (self, self.changeset.display_state()), None, '')


class OngoingReservation(models.Model):
    """
    Represents the ongoing revision on all new issues in a series.

    Whenever an issue is added to a series, if there is an ongoing reservation
    for that series the issue is immediately reserved to the ongoing
    reservation holder.
    """
    class Meta:
        db_table = 'oi_ongoing_reservation'

    indexer = models.ForeignKey(User, on_delete=models.CASCADE,
                                related_name='ongoing_reservations')
    series = models.OneToOneField(Series, on_delete=models.CASCADE,
                                  related_name='ongoing_reservation')
    along_with = models.ManyToManyField(User, related_name='ongoing_assisting')
    on_behalf_of = models.ManyToManyField(User, related_name='ongoing_source')

    """
    The creation timestamp for this reservation.
    """
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return '%s reserved by %s' % (self.series, self.indexer.indexer)


class ExternalLinkRevision(Revision):
    """
    Revision for recording the links for a data object.
    """

    class Meta:
        db_table = 'oi_external_link_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'External Link Revisions'

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE,
                                     null=True)
    object_id = models.IntegerField(db_index=True, null=True)
    object_revision = GenericForeignKey('content_type', 'object_id')

    external_link = models.ForeignKey('gcd.ExternalLink',
                                      on_delete=models.CASCADE,
                                      related_name='revisions',
                                      null=True)
    site = models.ForeignKey(
      'gcd.ExternalSite', on_delete=models.CASCADE,
      help_text='External site, links to its pages that are directly related'
                ' to this record can be added.')
    link = models.URLField(max_length=2000)

    source_name = 'external_link'
    source_class = ExternalLink

    @property
    def source(self):
        return self.external_link

    @source.setter
    def source(self, value):
        self.external_link = value

    def _field_list(self):
        return ['site', 'link']

    def _get_blank_values(self):
        return {
            'site': '',
            'link': '',
        }

    def _imps_for(self, field_name):
        return 1

    def _do_complete_added_revision(self, content_type, object_id):
        self.content_type = content_type
        self.object_id = object_id

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        self.object_revision = kwargs['object_revision']

    def _post_save_object(self, changes):
        source_object = self.object_revision.source
        source_object.external_link.add(self.source)

    def __str__(self):
        return '%s - %s' % (str(self.site),
                            self.link)


class PublisherRevisionBase(Revision):
    class Meta:
        abstract = True

    name = models.CharField(max_length=255)

    year_began = models.IntegerField(null=True, blank=True)
    year_ended = models.IntegerField(null=True, blank=True)
    year_began_uncertain = models.BooleanField(default=False)
    year_ended_uncertain = models.BooleanField(default=False)
    year_overall_began = models.IntegerField(null=True, blank=True)
    year_overall_ended = models.IntegerField(null=True, blank=True)
    year_overall_began_uncertain = models.BooleanField(default=False)
    year_overall_ended_uncertain = models.BooleanField(default=False)

    notes = models.TextField(blank=True)
    keywords = models.TextField(blank=True, default='')
    url = models.URLField(blank=True)

    def __str__(self):
        if self.source is None:
            return self.name
        return str(self.source)

    ######################################
    # TODO old methods, t.b.c

    # order exactly as desired in compare page
    # use list instead of set to control order
    _base_field_list = ['name',
                        'year_began',
                        'year_began_uncertain',
                        'year_ended',
                        'year_ended_uncertain',
                        'year_overall_began',
                        'year_overall_began_uncertain',
                        'year_overall_ended',
                        'year_overall_ended_uncertain',
                        'url',
                        'notes',
                        'keywords']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'name': '',
            'year_began': None,
            'year_ended': None,
            'year_began_uncertain': None,
            'year_ended_uncertain': None,
            'year_overall_began': None,
            'year_overall_ended': None,
            'year_overall_began_uncertain': None,
            'year_overall_ended_uncertain': None,
            'url': '',
            'notes': '',
            'keywords': '',
        }

    def _start_imp_sum(self):
        self._seen_year_began = False
        self._seen_year_ended = False

    def _imps_for(self, field_name):
        years_found, value = _imps_for_years(self, field_name,
                                             'year_began', 'year_ended')
        if years_found:
            return value
        overall_years_found, value = _imps_for_years(self, field_name,
                                                     'year_overall_began',
                                                     'year_overall_ended')
        if overall_years_found:
            return value
        elif field_name in self._base_field_list:
            return 1
        return 0


class PublisherRevision(PublisherRevisionBase):
    class Meta:
        db_table = 'oi_publisher_revision'
        ordering = ['-created', '-id']

    publisher = models.ForeignKey('gcd.Publisher', on_delete=models.CASCADE,
                                  null=True, related_name='revisions')
    leading_article = models.BooleanField(default=False)

    country = models.ForeignKey('stddata.Country', on_delete=models.CASCADE,
                                db_index=True)

    # Deprecated fields about relating publishers/imprints to each other
    # TODO can these be removed, or does it make problems for the
    # change history of publishers ? Should not need to worry
    # about change history of old imprints
    is_master = models.BooleanField(default=True, db_index=True)
    parent = models.ForeignKey('gcd.Publisher', on_delete=models.CASCADE,
                               default=None, null=True, blank=True,
                               db_index=True, related_name='imprint_revisions')
    external_link_revisions = GenericRelation(ExternalLinkRevision)

    date_inferred = models.BooleanField(default=False)

    source_name = 'publisher'
    source_class = Publisher

    @property
    def source(self):
        return self.publisher

    @source.setter
    def source(self, value):
        self.publisher = value

    _update_stats = True

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        """
        Tick the box when the publisher sorts by another name.  A publisher
        saved outside a change, which has no sort name, gets no tick.
        """
        if fork is False:
            sort_name = self.publisher.sort_name
            self.leading_article = bool(sort_name) and (
                sort_name != self.publisher.name)

    def _post_assign_fields(self, changes):
        """Set the name to sort by, without the leading article if any."""
        if self.leading_article:
            self.publisher.sort_name = remove_leading_article(self.name)
        else:
            self.publisher.sort_name = self.name

    def _do_create_dependent_revisions(self, delete=False):
        if delete:
            for indicia_publisher in self.publisher\
                                         .active_indicia_publishers():
                # indicia_publisher is deletable if publisher is deletable
                indicia_publishers_lock = _get_revision_lock(
                                          indicia_publisher,
                                          changeset=self.changeset)
                if indicia_publishers_lock is None:
                    raise IntegrityError("needed IndiciaPublisher lock not"
                                         " possible")
                indicia_publisher_revision = IndiciaPublisherRevision.clone(
                                                indicia_publisher,
                                                self.changeset)
                indicia_publisher_revision.deleted = True
                indicia_publisher_revision.save()
            for brand_use in self.publisher.branduse_set.all():
                brand_use_lock = _get_revision_lock(brand_use,
                                                    changeset=self.changeset)
                if brand_use_lock is None:
                    raise IntegrityError("needed BrandUse lock not possible")
                brand_use_revision = BrandUseRevision.clone(brand_use,
                                                            self.changeset)
                brand_use_revision.deleted = True
                brand_use_revision.save()

    def extra_forms(self, request):
        external_link_formset = self._create_external_link_formset(request)
        return {'external_link_formset': external_link_formset}

    def process_extra_forms(self, extra_forms):
        self._process_external_link_formset(extra_forms)

    def get_absolute_url(self):
        if self.publisher is None:
            return "/publisher/revision/%i/preview" % self.id
        return self.publisher.get_absolute_url()

    ######################################
    # TODO old methods, t.b.c

    def _queue_name(self):
        year = _display_year(self.year_began,
                             self.year_began_uncertain)
        return '%s (%s, %s)' % (self.name, year,
                                self.country.code.upper())

    def _field_list(self):
        fields = []
        fields.extend(PublisherRevisionBase._field_list(self))
        fields.insert(fields.index('name') + 1, 'leading_article')
        fields.insert(fields.index('url'), 'country')
        fields.extend(('is_master', 'parent'))
        return fields

    def _get_blank_values(self):
        blank_values = PublisherRevisionBase._get_blank_values(self)
        blank_values['leading_article'] = False
        blank_values['country'] = None
        blank_values['is_master'] = True
        blank_values['parent'] = None
        return blank_values

    def _imps_for(self, field_name):
        # We don't actually ever change parent and is_master since imprint
        # objects are hidden from direct access by the indexer.
        if field_name in ['country', 'leading_article']:
            return 1
        return PublisherRevisionBase._imps_for(self, field_name)

    def has_keywords(self):
        return self.keywords

    def display_keywords(self):
        return self.keywords


class IndiciaPublisherRevision(PublisherRevisionBase):
    class Meta:
        db_table = 'oi_indicia_publisher_revision'
        ordering = ['-created', '-id']

    indicia_publisher = models.ForeignKey('gcd.IndiciaPublisher',
                                          on_delete=models.CASCADE, null=True,
                                          related_name='revisions')

    is_surrogate = models.BooleanField(default=False)

    country = models.ForeignKey('stddata.Country', on_delete=models.CASCADE,
                                db_index=True,
                                related_name='indicia_publishers_revisions')

    parent = models.ForeignKey('gcd.Publisher', on_delete=models.CASCADE,
                               null=True, blank=True, db_index=True,
                               related_name='indicia_publisher_revisions')

    source_name = 'indicia_publisher'
    source_class = IndiciaPublisher

    @property
    def source(self):
        return self.indicia_publisher

    @source.setter
    def source(self, value):
        self.indicia_publisher = value

    @classmethod
    def _get_parent_field_tuples(cls):
        return frozenset({('parent',)})

    def _do_complete_added_revision(self, parent):
        self.parent = parent

    def _pre_commit_check(self):
        """
        Refuse to delete an indicia publisher that issues, or changes of
        issues, use now: they may have come since the deletion was asked
        for.  The row is locked first, so that a change writing a link to
        it ends before it is read again.
        """
        if self.deleted:
            indicia_publisher = IndiciaPublisher.objects \
              .select_for_update().get(id=self.indicia_publisher_id)
            if indicia_publisher.has_dependents():
                raise ErrorWithMessage(
                  'This indicia publisher cannot be deleted while issues, '
                  'or changes of issues, use it; please discard this '
                  'change.')

    def get_absolute_url(self):
        if self.indicia_publisher is None:
            return "/indicia_publisher/revision/%i/preview" % self.id
        return self.indicia_publisher.get_absolute_url()

    ######################################
    # TODO old methods, t.b.c

    def _field_list(self):
        fields = []
        fields.extend(PublisherRevisionBase._field_list(self))
        fields.insert(fields.index('url'), 'is_surrogate')
        fields.insert(fields.index('url'), 'country')
        fields.append(('parent'))
        return fields

    def _get_blank_values(self):
        blank_values = PublisherRevisionBase._get_blank_values(self)
        blank_values['country'] = None
        blank_values['is_surrogate'] = True
        blank_values['parent'] = None
        return blank_values

    def _imps_for(self, field_name):
        if field_name in ['is_surrogate', 'parent', 'country']:
            return 1
        return PublisherRevisionBase._imps_for(self, field_name)

    def _queue_name(self):
        year = _display_year(self.year_began,
                             self.year_began_uncertain)
        return '%s: %s (%s, %s)' % (self.parent.name,
                                    self.name,
                                    year,
                                    self.country.code.upper())


class BrandGroupRevision(PublisherRevisionBase):
    class Meta:
        db_table = 'oi_brand_group_revision'
        ordering = ['-created', '-id']

    brand_group = models.ForeignKey('gcd.BrandGroup', on_delete=models.CASCADE,
                                    null=True, related_name='revisions')

    parent = models.ForeignKey('gcd.Publisher', on_delete=models.CASCADE,
                               null=True, blank=True, db_index=True,
                               related_name='brand_group_revisions')

    source_name = 'brand_group'
    source_class = BrandGroup

    @property
    def source(self):
        return self.brand_group

    @source.setter
    def source(self, value):
        self.brand_group = value

    @classmethod
    def _get_parent_field_tuples(cls):
        return frozenset({('parent',)})

    def _handle_dependents(self, changes):
        if self.added:
            brand_revision = BrandRevision(
                changeset=self.changeset,
                name=self.name,
                year_began=self.year_began,
                year_ended=self.year_ended,
                year_began_uncertain=self.year_began_uncertain,
                year_ended_uncertain=self.year_ended_uncertain)
            brand_revision.save()
            brand_revision.group.add(self.brand_group)
            brand_revision.commit_to_display()

    def _do_complete_added_revision(self, parent):
        self.parent = parent

    def get_absolute_url(self):
        if self.brand_group is None:
            return "/brand_group/revision/%i/preview" % self.id
        return self.brand_group.get_absolute_url()

    ######################################
    # TODO old methods, t.b.c

    def _field_list(self):
        fields = []
        fields.extend(PublisherRevisionBase._field_list(self))
        fields.append('parent')
        return fields

    def _get_blank_values(self):
        blank_values = PublisherRevisionBase._get_blank_values(self)
        blank_values['parent'] = None
        return blank_values

    def _imps_for(self, field_name):
        if field_name == 'parent':
            return 1
        return PublisherRevisionBase._imps_for(self, field_name)

    def _queue_name(self):
        year = _display_year(self.year_began,
                             self.year_began_uncertain)
        return '%s: %s (%s)' % (self.parent.name, self.name, year)


class BrandRevision(PublisherRevisionBase):
    class Meta:
        db_table = 'oi_brand_revision'
        ordering = ['-created', '-id']

    brand = models.ForeignKey('gcd.Brand', on_delete=models.CASCADE,
                              null=True, related_name='revisions')
    # parent needs to be kept for old revisions
    parent = models.ForeignKey('gcd.Publisher', on_delete=models.CASCADE,
                               null=True, blank=True, db_index=True,
                               related_name='brand_revisions')
    group = models.ManyToManyField('gcd.BrandGroup', blank=False,
                                   related_name='brand_revisions')
    generic = models.BooleanField(default=False)

    image_revision = models.ForeignKey('oi.ImageRevision',
                                       on_delete=models.CASCADE,
                                       null=True,
                                       related_name='brand_emblem_revisions')

    source_name = 'brand'
    source_class = Brand

    @property
    def source(self):
        return self.brand

    @source.setter
    def source(self, value):
        self.brand = value

    @classmethod
    def _get_parent_field_tuples(cls):
        return frozenset({('group',)})

    def _do_create_dependent_revisions(self, delete=False):
        if delete:
            for brand_use in self.brand.in_use.all():
                # TODO check if transaction rollback works
                brand_use_lock = _get_revision_lock(
                                brand_use,
                                changeset=self.changeset)
                if brand_use_lock is None:
                    raise IntegrityError("needed BrandUse lock not possible")

                use_revision = BrandUseRevision.clone(brand_use,
                                                      self.changeset)
                use_revision.deleted = True
                use_revision.save()

    def _handle_dependents(self, changes):
        if self.added:
            parent_ids = set(self.brand.group.values_list('parent_id',
                                                          flat=True))
            for parent_id in parent_ids:
                use = BrandUseRevision(
                    changeset=self.changeset,
                    emblem=self.brand,
                    publisher_id=parent_id,
                    year_began=self.year_began,
                    year_began_uncertain=self.year_began_uncertain,
                    year_ended=self.year_ended,
                    year_ended_uncertain=self.year_ended_uncertain)
                use.save()
                use.commit_to_display()
        self._handle_dependent_image_revision()

    def get_absolute_url(self):
        if self.brand is None:
            return "/brand/revision/%i/preview" % self.id
        return self.brand.get_absolute_url()

    ######################################
    # TODO old methods, t.b.c

    def _field_list(self):
        fields = []
        fields.extend(PublisherRevisionBase._field_list(self))
        fields.append('parent')
        fields.insert(fields.index('url'), 'group')
        fields.insert(fields.index('year_began'), 'generic')
        return fields

    def _get_blank_values(self):
        blank_values = PublisherRevisionBase._get_blank_values(self)
        blank_values['parent'] = None
        blank_values['group'] = True
        blank_values['generic'] = False
        return blank_values

    def _imps_for(self, field_name):
        if field_name in ['group', 'generic']:
            return 1
        return PublisherRevisionBase._imps_for(self, field_name)

    def _queue_name(self):
        year = _display_year(self.year_began,
                             self.year_began_uncertain)
        return '%s: %s (%s)' % (self.group.all()[0].name, self.name,
                                year)

    def full_name(self):
        return self.__str__()


class PreviewBrand(Brand):
    class Meta:
        proxy = True

    @property
    def TODOgroup(self):
        return self._group.all()


def get_brand_use_field_list():
    return ['year_began', 'year_began_uncertain',
            'year_ended', 'year_ended_uncertain', 'notes']


class BrandUseRevision(Revision):
    class Meta:
        db_table = 'oi_brand_use_revision'
        ordering = ['-created', '-id']

    brand_use = models.ForeignKey('gcd.BrandUse', on_delete=models.CASCADE,
                                  null=True, related_name='revisions')

    emblem = models.ForeignKey('gcd.Brand', on_delete=models.CASCADE,
                               null=True, related_name='use_revisions')

    publisher = models.ForeignKey('gcd.Publisher', on_delete=models.CASCADE,
                                  null=True, db_index=True,
                                  related_name='brand_use_revisions')

    year_began = models.IntegerField(db_index=True, null=True)
    year_ended = models.IntegerField(null=True)
    year_began_uncertain = models.BooleanField(default=False)
    year_ended_uncertain = models.BooleanField(default=False)
    notes = models.TextField(max_length=255, blank=True)

    source_name = 'brand_use'
    source_class = BrandUse

    @property
    def source(self):
        return self.brand_use

    @source.setter
    def source(self, value):
        self.brand_use = value

    def _pre_delete(self, changes):
        for revision in self.source.revisions.all():
            setattr(revision, 'brand_use_id', None)
            revision.save()
        self.brand_use_id = None

    def _do_complete_added_revision(self, emblem, publisher):
        """
        Do the necessary processing to complete the fields of a new
        BrandUse revision for adding a record before it can be saved.
        """
        self.publisher = publisher
        self.emblem = emblem

    def __str__(self):
        return 'brand emblem %s used by %s.' % (self.emblem, self.publisher)

    ######################################
    # TODO old methods, t.b.c

    def _field_list(self):
        fields = get_brand_use_field_list()
        return fields

    def _get_blank_values(self):
        return {
            'publisher': None,
            'year_began': None,
            'year_ended': None,
            'year_began_uncertain': None,
            'year_ended_uncertain': None,
            'notes': ''
        }

    def _start_imp_sum(self):
        self._seen_year_began = False
        self._seen_year_ended = False

    def _imps_for(self, field_name):
        if field_name in ('year_began', 'year_began_uncertain'):
            if not self._seen_year_began:
                self._seen_year_began = True
                return 1
        elif field_name in ('year_ended', 'year_ended_uncertain'):
            if not self._seen_year_ended:
                self._seen_year_ended = True
                return 1
        else:
            return 1
        return 0

    def _queue_name(self):
        year = _display_year(self.year_began,
                             self.year_began_uncertain)
        return '%s at %s (%s)' % (self.emblem.name, self.publisher.name,
                                  year)


class PrinterRevision(PublisherRevisionBase):
    class Meta:
        db_table = 'oi_printer_revision'
        ordering = ['-created', '-id']

    printer = models.ForeignKey('gcd.Printer', on_delete=models.CASCADE,
                                null=True, related_name='revisions')

    country = models.ForeignKey('stddata.Country', on_delete=models.CASCADE,
                                db_index=True)

    source_name = 'printer'
    source_class = Printer

    @property
    def source(self):
        return self.printer

    @source.setter
    def source(self, value):
        self.printer = value

    _update_stats = True

    def _do_create_dependent_revisions(self, delete=False):
        if delete:
            for indicia_printer in self.printer\
                                       .active_indicia_printers():
                # indicia_printer is deletable if printer is deletable
                indicia_printers_lock = _get_revision_lock(
                                        indicia_printer,
                                        changeset=self.changeset)
                if indicia_printers_lock is None:
                    raise IntegrityError("needed IndiciaPrinter lock not"
                                         " possible")
                indicia_printer_revision = IndiciaPrinterRevision.clone(
                                             indicia_printer,
                                             self.changeset)
                indicia_printer_revision.deleted = True
                indicia_printer_revision.save()

    def get_absolute_url(self):
        if self.printer is None:
            return "/printer/revision/%i/preview" % self.id
        return self.printer.get_absolute_url()

    ######################################
    # TODO old methods, t.b.c

    def _queue_name(self):
        year = _display_year(self.year_began,
                             self.year_began_uncertain)
        return '%s (%s, %s)' % (self.name, year,
                                self.country.code.upper())

    def _field_list(self):
        fields = []
        fields.extend(PublisherRevisionBase._field_list(self))
        fields.insert(fields.index('url'), 'country')
        return fields

    def _get_blank_values(self):
        blank_values = PublisherRevisionBase._get_blank_values(self)
        blank_values['country'] = None
        return blank_values

    def _imps_for(self, field_name):
        if field_name == 'country':
            return 1
        return PublisherRevisionBase._imps_for(self, field_name)


class IndiciaPrinterRevision(PublisherRevisionBase):
    class Meta:
        db_table = 'oi_indicia_printer_revision'
        ordering = ['-created', '-id']

    indicia_printer = models.ForeignKey('gcd.IndiciaPrinter',
                                        on_delete=models.CASCADE, null=True,
                                        related_name='revisions')

    country = models.ForeignKey('stddata.Country', on_delete=models.CASCADE,
                                db_index=True,
                                related_name='indicia_printers_revisions')

    parent = models.ForeignKey('gcd.Printer', on_delete=models.CASCADE,
                               null=True, blank=True, db_index=True,
                               related_name='indicia_printer_revisions')

    source_name = 'indicia_printer'
    source_class = IndiciaPrinter

    @property
    def source(self):
        return self.indicia_printer

    @source.setter
    def source(self, value):
        self.indicia_printer = value

    @classmethod
    def _get_parent_field_tuples(cls):
        return frozenset({('parent',)})

    def _do_complete_added_revision(self, parent):
        self.parent = parent

    def get_absolute_url(self):
        if self.indicia_printer is None:
            return "/indicia_printer/revision/%i/preview" % self.id
        return self.indicia_printer.get_absolute_url()

    ######################################
    # TODO old methods, t.b.c

    def _field_list(self):
        fields = []
        fields.extend(PublisherRevisionBase._field_list(self))
        fields.insert(fields.index('url'), 'country')
        fields.append(('parent'))
        return fields

    def _get_blank_values(self):
        blank_values = PublisherRevisionBase._get_blank_values(self)
        blank_values['country'] = None
        blank_values['parent'] = None
        return blank_values

    def _imps_for(self, field_name):
        if field_name in ['parent', 'country']:
            return 1
        return PublisherRevisionBase._imps_for(self, field_name)

    def _queue_name(self):
        year = _display_year(self.year_began,
                             self.year_began_uncertain)
        return '%s: %s (%s, %s)' % (self.parent.name,
                                    self.name,
                                    year,
                                    self.country.code.upper())


class CoverRevisionManager(RevisionManager):
    """
    Custom manager allowing the cloning of revisions from existing rows.
    """

    def clone_revision(self, cover, changeset):
        """
        Given an existing Cover instance, create a new revision based on it.

        This new revision will be where the replacement is stored.
        """
        return RevisionManager._clone_revision(self,
                                               instance=cover,
                                               instance_class=Cover,
                                               changeset=changeset)

    def _do_create_revision(self, cover, changeset, **ignore):
        """
        Helper delegate to do the class-specific work of clone_revision.
        """
        revision = CoverRevision(
            # revision-specific fields:
            cover=cover,
            changeset=changeset,

            # copied fields:
            issue=cover.issue)

        revision.save()
        return revision


class CoverRevision(Revision):
    class Meta:
        db_table = 'oi_cover_revision'
        ordering = ['-created', '-id']

    objects = CoverRevisionManager()

    cover = models.ForeignKey(Cover, on_delete=models.CASCADE,
                              null=True, related_name='revisions')
    issue = models.ForeignKey(Issue, on_delete=models.CASCADE,
                              related_name='cover_revisions')

    marked = models.BooleanField(default=False)
    is_replacement = models.BooleanField(default=False)
    is_wraparound = models.BooleanField(default=False)
    front_left = models.IntegerField(default=0, null=True)
    front_right = models.IntegerField(default=0, null=True)
    front_bottom = models.IntegerField(default=0, null=True)
    front_top = models.IntegerField(default=0, null=True)

    file_source = models.CharField(max_length=255, null=True)

    def _get_source(self):
        return self.cover

    def _get_source_name(self):
        return 'cover'

    def _get_blank_values(self):
        """
        Covers don't do field comparisons, so just return an empty
        dictionary so we don't throw an exception if code calls this.
        """
        return {}

    def calculate_imps(self, prev_rev=None):
        if self.changeset.change_type != CTYPES['cover']:
            return 1
        return IMP_COVER_VALUE

    def _imps_for(self, field_name):
        """
        Covers are done purely on a flat point model and don't really have
        fields.  We shouldn't get here, but just in case, return 0 to be safe.
        """
        return 0

    def commit_to_display(self):
        # the file handling is in the view/covers code
        cover = self.cover

        if cover is None:
            # check for variants having added issue records
            issue_revisions = self.changeset.issuerevisions.all()
            if len(issue_revisions) == 0:
                cover = Cover(issue=self.issue)
            elif len(issue_revisions) == 1:
                if not issue_revisions[0].issue:
                    issue_revisions[0].commit_to_display()
                cover = Cover(issue=issue_revisions[0].issue)
                self.issue = cover.issue
            else:
                raise NotImplementedError
            cover.save()
        elif self.deleted:
            cover.delete()
            cover.save()
            update_count('covers', -1,
                         language=cover.issue.series.language,
                         country=cover.issue.series.country)
            if cover.issue.series.scan_count == 0:
                series = cover.issue.series
                series.has_gallery = False
                series.save(update_fields=['has_gallery', 'modified'])
            return

        if self.cover and self.is_replacement is False:
            # this is a move of a cover
            if self.changeset.change_type in [CTYPES['variant_add'],
                                              CTYPES['two_issues']]:
                old_issue = cover.issue
                issue_rev = self.changeset.issuerevisions\
                                          .exclude(issue=old_issue).get()
                cover.issue = issue_rev.issue
                # a cover shown first in the old issue comes as uploaded
                # among the covers of the new one
                cover.position = 0
                cover.save()
                if issue_rev.series != old_issue.series:
                    if (issue_rev.series.language !=
                        old_issue.series.language) \
                       or (issue_rev.series.country !=
                           old_issue.series.country):
                        update_count('covers', -1,
                                     language=old_issue.series.language,
                                     country=old_issue.series.country)
                        update_count('covers', 1,
                                     language=issue_rev.series.language,
                                     country=issue_rev.series.country)
                    if not issue_rev.series.has_gallery:
                        issue_rev.series.has_gallery = True
                        issue_rev.series.save(
                            update_fields=['has_gallery', 'modified'])
                    if old_issue.series.scan_count == 0:
                        old_issue.series.has_gallery = False
                        old_issue.series.save(
                            update_fields=['has_gallery', 'modified'])
            else:
                # implement in case we do different kind if cover moves
                raise NotImplementedError
        else:
            from apps.oi.covers import copy_approved_cover
            if self.cover is None:
                self.cover = cover
                self.save()
                update_count('covers', 1,
                             language=cover.issue.series.language,
                             country=cover.issue.series.country)
                if not cover.issue.series.has_gallery:
                    series = cover.issue.series
                    series.has_gallery = True
                    series.save(update_fields=['has_gallery', 'modified'])
            copy_approved_cover(self)
            cover.marked = self.marked
            cover.last_upload = self.changeset.comments \
                                    .latest('created').created
            cover.is_wraparound = self.is_wraparound
            cover.front_left = self.front_left
            cover.front_right = self.front_right
            cover.front_top = self.front_top
            cover.front_bottom = self.front_bottom
            cover.save()

    def base_dir(self):
        return (settings.MEDIA_ROOT + settings.NEW_COVERS_DIR +
                self.changeset.created.strftime('%B_%Y/').lower())

    def approved_file(self):
        if not settings.BETA:
            if (self.created > settings.NEW_SITE_COVER_CREATION_DATE and
                not (self.deleted and
                     (self.previous().created <
                      settings.NEW_SITE_COVER_CREATION_DATE))):
                if self.changeset.state == states.APPROVED or self.deleted:
                    if self.deleted:
                        suffix = "/uploads/%d_%s" % (
                            self.cover.id,
                            self.previous().changeset
                                           .created.strftime('%Y%m%d_%H%M%S'))
                    else:
                        suffix = "/uploads/%d_%s" % (
                            self.cover.id,
                            self.changeset.created.strftime('%Y%m%d_%H%M%S'))
                    return "%s%s%d%s%s" % (
                        settings.IMAGE_SERVER_URL,
                        settings.COVERS_DIR,
                        int(self.cover.id / 1000),
                        suffix,
                        os.path.splitext(glob.glob(self.cover.base_dir() +
                                                   suffix + '*')[0])[1])
                else:
                    filename = "%s/%d" % (self.base_dir(), self.id)
                    return "%s%s%s%d%s" % (
                        settings.IMAGE_SERVER_URL,
                        settings.NEW_COVERS_DIR,
                        self.changeset.created.strftime('%B_%Y/').lower(),
                        self.id,
                        os.path.splitext(glob.glob(filename + '*')[0])[1])
            else:
                return "not supported for covers from the old site"
        else:
            return "not supported on BETA"

    def get_absolute_url(self):
        if self.cover is None:
            return "/cover/revision/%i/preview" % self.id
        return self.cover.get_absolute_url()

    def __str__(self):
        return str(self.issue)


def get_series_field_list():
    return ['name', 'leading_article', 'imprint', 'format', 'color',
            'dimensions', 'paper_stock', 'binding', 'publishing_format',
            'publication_type', 'is_singleton', 'year_began',
            'year_began_uncertain', 'year_ended', 'year_ended_uncertain',
            'is_current', 'country', 'language', 'has_barcode',
            'has_indicia_frequency', 'has_indicia_printer', 'has_isbn',
            'has_issue_title', 'has_volume', 'has_rating',
            'has_publisher_code_number', 'is_comics_publication',
            'has_about_comics', 'tracking_notes', 'notes', 'keywords']


class SeriesRevision(Revision):
    class Meta:
        db_table = 'oi_series_revision'
        ordering = ['-created', '-id']

    series = models.ForeignKey(Series, on_delete=models.CASCADE,
                               null=True, related_name='revisions')

    # When adding a series, this requests the ongoing reservation upon
    # approval of the new series.  The request will be granted unless the
    # indexer has reached their maximum number of ongoing reservations
    # at the time of approval.
    reservation_requested = models.BooleanField(default=False)

    name = models.CharField(max_length=255)
    leading_article = models.BooleanField(default=False)

    # The "format" field is a legacy field that is being split into
    # color, dimensions, paper_stock, binding, and publishing_format
    format = models.CharField(max_length=255, blank=True)
    color = models.CharField(max_length=255, blank=True)
    dimensions = models.CharField(max_length=255, blank=True)
    paper_stock = models.CharField(max_length=255, blank=True)
    binding = models.CharField(max_length=255, blank=True)
    publishing_format = models.CharField(max_length=255, blank=True)
    publication_type = models.ForeignKey(SeriesPublicationType,
                                         on_delete=models.CASCADE,
                                         null=True, blank=True)

    year_began = models.IntegerField()
    year_ended = models.IntegerField(null=True, blank=True)
    year_began_uncertain = models.BooleanField(default=False)
    year_ended_uncertain = models.BooleanField(default=False)
    is_current = models.BooleanField(default=False)

    publication_notes = models.TextField(blank=True)

    # Fields for tracking relationships between series.
    tracking_notes = models.TextField(blank=True)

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

    notes = models.TextField(blank=True)
    external_link_revisions = GenericRelation(ExternalLinkRevision)
    keywords = models.TextField(blank=True, default='')

    # Country and Language info.
    country = models.ForeignKey(Country, on_delete=models.CASCADE,
                                related_name='series_revisions')
    language = models.ForeignKey(Language, on_delete=models.CASCADE,
                                 related_name='series_revisions')

    # Fields related to the publishers table.
    publisher = models.ForeignKey(Publisher, on_delete=models.CASCADE,
                                  related_name='series_revisions')
    # Imprint is removed from Series, but here we keep it around for the
    # change history of old revisions.
    imprint = models.ForeignKey(Publisher, on_delete=models.CASCADE,
                                null=True, blank=True, default=None,
                                related_name='imprint_series_revisions')
    date_inferred = models.BooleanField(default=False)

    source_name = 'series'
    source_class = Series

    @property
    def source(self):
        return self.series

    @source.setter
    def source(self, value):
        self.series = value

    @classmethod
    def _get_excluded_field_names(cls):
        return frozenset(
            super(SeriesRevision, cls)._get_excluded_field_names() |
            {'open_reserve', 'publication_dates'}
        )

    @classmethod
    def _get_parent_field_tuples(cls):
        return frozenset({('publisher',)})

    @classmethod
    def _get_major_flag_field_tuples(self):
        return frozenset({
            ('is_comics_publication',),
            ('is_current',),
            ('is_singleton',),
        })

    @classmethod
    def _get_deprecated_field_names(cls):
        return frozenset({'format'})

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        if fork is False:
            self.leading_article = self.series.name != self.series.sort_name

    def _do_complete_added_revision(self, publisher):
        """
        Do the necessary processing to complete the fields of a new
        series revision for adding a record before it can be saved.
        """
        self.publisher = publisher
        if self.is_singleton:
            self.year_ended = self.year_began
            self.year_ended_uncertain = self.year_began_uncertain

    def _TODO_handle_prerequisites(self, changes):
        # Handle deletion of the singleton issue before getting the
        # series stat counts to avoid double-counting the deletion.
        # TODO currently never used, has_dependents does not handle
        # singletons separately, so active_issues.count prevents joint delete
        if self.deleted and self.series.is_singleton:
            issue_revision = IssueRevision.clone(
                instance=self.series.issue_set[0], changeset=self.changeset)
            issue_revision.deleted = True
            issue_revision.save()
            # TODO if joint delete changed, check here in regard to counting
            issue_revision.commit_to_display()

    def _post_assign_fields(self, changes):
        if self.leading_article:
            self.series.sort_name = remove_leading_article(self.name)
        else:
            self.series.sort_name = self.name

    def _pre_save_object(self, changes):
        if changes['from is_current']:
            reservation = self.series.get_ongoing_reservation()
            if reservation:
                reservation.delete()

        if changes['to is_comics_publication']:
            if not self.added:
                # TODO: But don't we count covers for some non-comics?
                self.series.has_gallery = bool(self.series.scan_count)

    def _handle_dependents(self, changes):
        # Handle adding the singleton issue last, to avoid double-counting
        # the addition in statistics.
        if changes['to is_singleton'] and self.series.issue_count == 0:
            issue_revision = IssueRevision(
              changeset=self.changeset,
              series=self.series,
              after=None,
              number='[nn]',
              publication_date=self.year_began,
              notes=self.notes,
              keywords=self.keywords,
              reservation_requested=self.reservation_requested)
            if self.notes:
                self.notes = ''
                self.save()
                self.series.notes = ''
                self.series.save()
            if self.keywords:
                self.keywords = ''
                self.save()
                self.series.keywords.clear()
            # We assume that a non-four-digit year is a typo of some
            # sort, and do not propagate it.  The approval process
            # should catch that sort of thing.
            if len(str(self.year_began)) == 4:
                issue_revision.key_date = '%d-00-00' % self.year_began
            issue_revision.save()

    def extra_forms(self, request):
        external_link_formset = self._create_external_link_formset(request)
        return {'external_link_formset': external_link_formset}

    def process_extra_forms(self, extra_forms):
        self._process_external_link_formset(extra_forms)

    def get_absolute_url(self):
        if self.series is None:
            return "/series/revision/%i/preview" % self.id
        return self.series.get_absolute_url()

    def __str__(self):
        if self.series is None:
            return '%s (%s series)' % (
              self.name,
              _display_year(self.year_began, self.year_began_uncertain))
        return str(self.series)

    def _queue_name(self):
        """
        The name of the series in the rows of the editing, pending and
        reviews queues (templates/oi/bits/standard_queues.html), with the
        tag of this revision's publication type after it, "Name [m] (2026
        series)": series of one name and year differ in their kind. Without
        a type it is str(self).
        """
        from apps.gcd.templatetags.display import short_pub_type
        tag = short_pub_type(self.publication_type)
        if not tag:
            return str(self)
        name, year_open, year = str(self).rpartition(' (')
        return '%s %s%s%s' % (name, tag, year_open, year)

    def _sort_name(self):
        """The sort name that this revision gives its series."""
        if self.leading_article:
            return remove_leading_article(self.name)
        return self.name

    def objects_to_compare(self):
        """
        For a new series in the queue, its possible duplicates: the series
        of the publisher with the sort name of this series, and the new
        series in the queue with that sort name.
        """
        if not self.added or self.changeset.state not in states.ACTIVE:
            return '', []
        name = self._sort_name()
        queued = (self.publisher.series_revisions
                  .filter(previous_revision=None,
                          changeset__state__in=states.ACTIVE)
                  .exclude(changeset=self.changeset_id)
                  .select_related('changeset'))
        return 'Series with the same name at this publisher', [
          (series.get_absolute_url(), str(series), None, '')
          for series in self.publisher.active_series().filter(sort_name=name)
        ] + [series.queued_compare_row() for series in queued
             if series._sort_name().casefold() == name.casefold()]

    ######################################
    # TODO old methods, t.b.c

    def _field_list(self):
        fields = get_series_field_list()
        if self.previous() and (self.previous().publisher != self.publisher):
            fields = fields[0:2] + ['publisher'] + fields[2:]
        return fields + ['publication_notes']

    def _get_blank_values(self):
        return {
            'name': '',
            'leading_article': False,
            'format': '',
            'color': '',
            'dimensions': '',
            'paper_stock': '',
            'binding': '',
            'publishing_format': '',
            'publication_type': None,
            'is_singleton': False,
            'notes': '',
            'keywords': '',
            'year_began': None,
            'year_ended': None,
            'year_began_uncertain': None,
            'year_ended_uncertain': None,
            'is_current': None,
            'publication_notes': '',
            'tracking_notes': '',
            'country': None,
            'language': None,
            'publisher': None,
            'imprint': None,
            'has_barcode': True,
            'has_indicia_frequency': False,
            'has_indicia_printer': False,
            'has_isbn': True,
            'has_issue_title': False,
            'has_volume': False,
            'has_rating': False,
            'has_publisher_code_number': False,
            'has_about_comics': False,
            'is_comics_publication': True,
        }

    def _start_imp_sum(self):
        self._seen_year_began = False
        self._seen_year_ended = False

    def _imps_for(self, field_name):
        years_found, value = _imps_for_years(self, field_name,
                                             'year_began', 'year_ended')
        if years_found:
            return value
        return 1


class SeriesBondRevisionManager(RevisionManager):

    def clone_revision(self, series_bond, changeset):
        """
        Create a new revision based on a SeriesBond instance.

        This new revision will be where the edits are made.
        """
        return RevisionManager._clone_revision(self,
                                               instance=series_bond,
                                               instance_class=SeriesBond,
                                               changeset=changeset)

    def _do_create_revision(self, series_bond, changeset):
        """
        Helper delegate to do the class-specific work of clone_revision.
        """
        revision = SeriesBondRevision(
            # revision-specific fields:
            series_bond=series_bond,
            changeset=changeset,

            # copied fields:
            origin=series_bond.origin,
            origin_issue=series_bond.origin_issue,
            target=series_bond.target,
            target_issue=series_bond.target_issue,
            bond_type=series_bond.bond_type,
            notes=series_bond.notes)

        revision.save()
        return revision


def get_series_bond_field_list():
    return ['bond_type', 'notes']


class SeriesBondRevision(Revision):
    class Meta:
        db_table = 'oi_series_bond_revision'
        ordering = ['-created', '-id']
        get_latest_by = "created"

    objects = SeriesBondRevisionManager()

    series_bond = models.ForeignKey(SeriesBond, on_delete=models.CASCADE,
                                    null=True, related_name='revisions')

    origin = models.ForeignKey(Series, on_delete=models.CASCADE,
                               null=True, related_name='origin_bond_revisions')
    origin_issue = models.ForeignKey(
      Issue, on_delete=models.CASCADE, null=True,
      related_name='origin_series_bond_revisions')
    target = models.ForeignKey(Series, on_delete=models.CASCADE, null=True,
                               related_name='target_bond_revisions')
    target_issue = models.ForeignKey(
      Issue, on_delete=models.CASCADE, null=True,
      related_name='target_series_bond_revisions')

    bond_type = models.ForeignKey(SeriesBondType, on_delete=models.CASCADE,
                                  null=True, related_name='bond_revisions')
    notes = models.TextField(max_length=255, default='', blank=True)

    def _field_list(self):
        return (['origin', 'origin_issue', 'target', 'target_issue'] +
                get_series_bond_field_list())

    def _get_blank_values(self):
        return {
            'origin': None,
            'origin_issue': None,
            'target': None,
            'target_issue': None,
            'bond_type': None,
            'notes': '',
        }

    def _start_imp_sum(self):
        self._seen_origin = False
        self._seen_target = False

    def _imps_for(self, field_name):
        """
        Only one point per origin/target change
        """
        if field_name in ('origin', 'origin_issue'):
            if not self._seen_origin:
                self._seen_origin = True
                return 1
        if field_name in ('target',
                          'target_issue'):
            if not self._seen_target:
                self._seen_target = True
                return 1
        if field_name in get_series_bond_field_list():
            return 1
        return 0

    def _get_source(self):
        return self.series_bond

    def _get_source_name(self):
        return 'series_bond'

    def _queue_name(self):
        return '%s continues at %s' % (self.origin, self.target)

    def commit_to_display(self):
        series_bond = self.series_bond
        if self.deleted:
            for revision in series_bond.revisions.all():
                setattr(revision, "series_bond_id", None)
                revision.save()
            series_bond.delete()
            return

        if series_bond is None:
            series_bond = SeriesBond()
        series_bond.origin = self.origin
        series_bond.origin_issue = self.origin_issue
        series_bond.target = self.target
        series_bond.target_issue = self.target_issue
        series_bond.notes = self.notes
        series_bond.bond_type = self.bond_type

        series_bond.save()
        if self.series_bond is None:
            self.series_bond = series_bond
            self.save()

    def __str__(self):
        if self.origin_issue:
            object_string = '%s' % self.origin_issue
        else:
            object_string = '%s' % self.origin
        if self.target_issue:
            object_string += ' continues at %s' % self.target_issue
        else:
            object_string += ' continues at %s' % self.target
        return object_string


def get_issue_field_list():
    return ['number', 'title', 'no_title', 'volume',
            'no_volume', 'volume_not_printed', 'display_volume_with_number',
            'indicia_publisher', 'indicia_pub_not_printed', 'brand_emblem',
            'no_brand', 'publication_date', 'year_on_sale',
            'month_on_sale', 'day_on_sale', 'on_sale_date_uncertain',
            'key_date', 'indicia_frequency', 'no_indicia_frequency', 'price',
            'page_count', 'page_count_uncertain', 'editing', 'no_editing',
            'indicia_printer', 'indicia_printer_not_printed',
            'indicia_printer_sourced_by',
            'isbn', 'no_isbn', 'barcode', 'no_barcode', 'rating', 'no_rating',
            'notes', 'keywords']


class PublisherCodeNumberRevision(Revision):
    class Meta:
        db_table = 'oi_issue_code_number_revision'

    publisher_code_number = models.ForeignKey(PublisherCodeNumber,
                                              on_delete=models.CASCADE,
                                              null=True,
                                              related_name='revisions')

    number = models.CharField(
      max_length=50, db_index=True,
      help_text='structured publisher code number, from cover or indicia')
    number_type = models.ForeignKey(CodeNumberType, on_delete=models.CASCADE)
    issue_revision = models.ForeignKey(
      'IssueRevision', on_delete=models.CASCADE,
      related_name='publisher_code_number_revisions')

    source_name = 'publisher_code_number'
    source_class = PublisherCodeNumber

    @property
    def source(self):
        return self.publisher_code_number

    @source.setter
    def source(self, value):
        self.publisher_code_number = value

    def _pre_save_object(self, changes):
        self.publisher_code_number.issue = self.issue_revision.issue

    def _do_complete_added_revision(self, issue_revision):
        self.issue_revision = issue_revision

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        self.issue_revision = kwargs['issue_revision']

    def __str__(self):
        return "%s: %s (%s)" % (self.issue_revision, self.number,
                                self.number_type)

    ######################################
    # TODO old methods, t.b.c

    _base_field_list = ['number', 'number_type']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'number': '',
            'number_type': None,
            'issue': None,
        }

    def _imps_for(self, field_name):
        return 1


class IssueCreditRevision(Revision):
    class Meta:
        db_table = 'oi_issue_credit_revision'
        ordering = ['credit_type__sort_code', 'id']

    issue_credit = models.ForeignKey(IssueCredit, on_delete=models.CASCADE,
                                     null=True, related_name='revisions')

    creator = models.ForeignKey(CreatorNameDetail, on_delete=models.CASCADE)
    credit_type = models.ForeignKey(CreditType, on_delete=models.CASCADE)
    issue_revision = models.ForeignKey('IssueRevision',
                                       on_delete=models.CASCADE,
                                       related_name='issue_credit_revisions')

    is_credited = models.BooleanField(default=False, db_index=True)

    uncertain = models.BooleanField(default=False, db_index=True)

    credited_as = models.CharField(max_length=255, blank=True)

    # record for a wider range of work types, or how it is credited
    credit_name = models.CharField(max_length=255)

    is_sourced = models.BooleanField(default=False, db_index=True, blank=True)
    sourced_by = models.CharField(max_length=255, blank=True)

    source_name = 'issue_credit'
    source_class = IssueCredit

    @property
    def source(self):
        return self.issue_credit

    @source.setter
    def source(self, value):
        self.issue_credit = value

    def _pre_save_object(self, changes):
        self.issue_credit.issue = self.issue_revision.issue

    def _do_complete_added_revision(self, issue_revision):
        self.issue_revision = issue_revision

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        self.issue_revision = kwargs['issue_revision']

    def __str__(self):
        return "%s: %s (%s)" % (self.issue_revision, self.creator,
                                self.credit_type)

    ######################################
    # TODO old methods, t.b.c

    _base_field_list = ['creator', 'credit_type', 'is_credited', 'uncertain',
                        'credited_as', 'credit_name',
                        'is_sourced', 'sourced_by']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'creator': None,
            'credit_type': None,
            'issue': None,
            'is_credited': False,
            'is_sourced': False,
            'uncertain': False,
            'credited_as': '',
            'sourced_by': '',
            'credit_name': '',
        }

    def _imps_for(self, field_name):
        # imps already come from IssueRevision, since is_changed is True there
        return 0


def _removed_related_objects(removed_objects, source_type):
    for removed_object in removed_objects:
        cd = removed_object.cleaned_data
        if 'id' in cd and cd['id']:
            if getattr(removed_object.cleaned_data['id'], source_type):
                removed_object.cleaned_data['id'].deleted = True
                removed_object.cleaned_data['id'].save()
            else:
                removed_object.cleaned_data['id'].delete()


def _read_as_name(remainder):
    """
    Return the name and the description that follow "(credited)" or
    "(signed)" in a text credit, for the migrate_credits of an issue and
    of a sequence.

    Only square brackets that start with the word "as" hold a name, as in
    "[as X] (description)"; the text around them is the description. Without
    them, or with them inside a parenthesis, all the text is the description.
    """
    for match in re.finditer(r' *\[ *as +([^]]+)\] *', remainder):
        before = remainder[:match.start()]
        if before.count('(') <= before.count(')'):
            after = remainder[match.end():]
            return match[1].strip(), ' '.join(filter(None, (before, after)))
    return '', remainder


def _process_formset(self, formset, revision_type=None, generic=False):
    for form in formset:
        if form.is_valid() and form.cleaned_data \
           and form not in formset.deleted_forms:
            cd = form.cleaned_data
            if 'id' in cd and cd['id']:
                form.save()
            else:
                revision = form.save(commit=False)
                kwargs = {}
                if generic:
                    content_type = ContentType.objects.get_for_model(self)
                    kwargs['content_type'] = content_type
                    kwargs['object_id'] = self.id
                else:
                    kwargs[revision_type] = self

                revision.save_added_revision(changeset=self.changeset,
                                             **kwargs)
        elif (not form.is_valid() and form not in formset.deleted_forms):
            raise ValueError


class IssueRevision(Revision):
    class Meta:
        db_table = 'oi_issue_revision'
        ordering = ['-created', '-id']

    issue = models.ForeignKey(Issue, on_delete=models.CASCADE,
                              null=True, related_name='revisions')

    # If not null, insert or move the issue after the given issue
    # when saving back the the DB. If null, place at the beginning of
    # the series.
    after = models.ForeignKey(
      Issue, on_delete=models.CASCADE, null=True, blank=True,
      related_name='after_revisions')

    # This is used *only* for multiple issues within the same changeset.
    # It does NOT correspond directly to gcd_issue.sort_code, which must be
    # calculated at the time the revision is committed.
    revision_sort_code = models.IntegerField(null=True)

    # When adding an issue, this requests the reservation upon approval of
    # the new issue.  The request will be granted unless an ongoing reservation
    # is in place at the time of approval.
    reservation_requested = models.BooleanField(default=False)

    number = models.CharField(max_length=50)

    title = models.CharField(max_length=255, default='', blank=True)
    no_title = models.BooleanField(default=False)

    volume = models.CharField(max_length=50, blank=True, default='')
    no_volume = models.BooleanField(default=False)
    volume_not_printed = models.BooleanField(default=False)
    display_volume_with_number = models.BooleanField(default=False)
    variant_of = models.ForeignKey(Issue, on_delete=models.CASCADE, null=True,
                                   related_name='variant_revisions')
    variant_name = models.CharField(max_length=255, blank=True, default='')
    variant_cover_status = models.IntegerField(choices=VCS_Codes.choices,
                                               default=3, db_index=True)

    publication_date = models.CharField(max_length=255, blank=True, default='')
    key_date = models.CharField(
        max_length=10, blank=True, default='',
        validators=[RegexValidator(
            r'^(17|18|19|20)\d{2}(\.|-)(0[0-9]|1[0-3])(\.|-)\d{2}$')])
    year_on_sale = models.IntegerField(db_index=True, null=True, blank=True)
    month_on_sale = models.IntegerField(db_index=True, null=True, blank=True)
    day_on_sale = models.IntegerField(db_index=True, null=True, blank=True)
    on_sale_date_uncertain = models.BooleanField(default=False)
    indicia_frequency = models.CharField(max_length=255, blank=True,
                                         default='')
    no_indicia_frequency = models.BooleanField(default=False)

    price = models.CharField(max_length=255, blank=True, default='')
    page_count = models.DecimalField(max_digits=10, decimal_places=3,
                                     null=True, blank=True, default=None)
    page_count_uncertain = models.BooleanField(default=False)

    editing = models.TextField(blank=True, default='')
    no_editing = models.BooleanField(default=False)
    notes = models.TextField(blank=True, default='')
    keywords = models.TextField(blank=True, default='')

    series = models.ForeignKey(Series, on_delete=models.CASCADE,
                               related_name='issue_revisions')
    indicia_publisher = models.ForeignKey(
      IndiciaPublisher, on_delete=models.CASCADE, null=True, blank=True,
      default=None, related_name='issue_revisions')
    indicia_pub_not_printed = models.BooleanField(default=False)
    brand_emblem = models.ManyToManyField(Brand, blank=True,
                                          related_name='issue_revisions')
    no_brand = models.BooleanField(default=False)
    indicia_printer = models.ManyToManyField(IndiciaPrinter, blank=True,
                                             related_name='issue_revisions')
    indicia_printer_not_printed = models.BooleanField(default=False)
    indicia_printer_sourced_by = models.CharField(max_length=255, blank=True)

    isbn = models.CharField(max_length=32, blank=True, default='')
    no_isbn = models.BooleanField(default=False)

    barcode = models.CharField(max_length=38, blank=True, default='')
    no_barcode = models.BooleanField(default=False)

    rating = models.CharField(max_length=255, blank=True, default='')
    no_rating = models.BooleanField(default=False)

    date_inferred = models.BooleanField(default=False)

    external_link_revisions = GenericRelation(ExternalLinkRevision)

    source_name = 'issue'
    source_class = Issue

    @property
    def source(self):
        return self.issue

    @source.setter
    def source(self, value):
        self.issue = value

    @property
    def series_changed(self):
        """ True if the series changed and this is neither add nor delete. """
        return ((not self.deleted) and
                (self.previous_revision is not None) and
                self.previous_revision.series != self.series)

    @classmethod
    def fork_variant(cls, issue, changeset,
                     variant_name, variant_cover_revision=None,
                     reservation_requested=False):
        current_variants = issue.variant_set.all().order_by('-sort_code')
        if current_variants:
            add_after = current_variants[0]
        else:
            add_after = issue

        variant_revision = IssueRevision.clone(
            issue, changeset, fork=True, exclude={
                'publication_date',
                'key_date',
                'on_sale_date',
                'on_sale_date_uncertain',
                'price',
                'brand_emblem',
                'no_brand',
                'isbn',
                'no_isbn',
                'barcode',
                'no_barcode',
                'keywords',
            })
        variant_revision.add_after = add_after
        variant_revision.variant_of = issue
        variant_revision.variant_name = variant_name
        variant_revision.reservation_requested = reservation_requested
        variant_revision.save()

        if variant_cover_revision:
            cover_sequence_revision = StoryRevision(
                changeset=changeset,
                type=StoryType.objects.get(name='cover'),
                no_script=True,
                pencils='?',
                inks='?',
                colors='?',
                no_letters=True,
                no_editing=True,
                sequence_number=0,
                page_count=2 if variant_cover_revision.is_wraparound else 1)
            cover_sequence_revision.save()
        else:
            cover_sequence_revision = None

        return variant_revision, cover_sequence_revision

    @classmethod
    def _get_stats_category_field_tuples(cls):
        return frozenset({('series', 'country',), ('series', 'language',)})

    @classmethod
    def _get_conditional_field_tuple_mapping(cls):
        has_title = ('series', 'has_issue_title')
        has_barcode = ('series', 'has_barcode')
        has_isbn = ('series', 'has_isbn')
        has_volume = ('series', 'has_volume')
        has_ind_freq = ('series', 'has_indicia_frequency')
        has_ind_print = ('series', 'has_indicia_printer')
        has_rating = ('series', 'has_rating')
        return {
            'title': has_title,
            'no_title': has_title,
            'barcode': has_barcode,
            'no_barcode': has_barcode,
            'isbn': has_isbn,
            'no_isbn': has_isbn,
            'valid_isbn': has_isbn,
            'volume': has_volume,
            'no_volume': has_volume,
            'volume_not_printed': has_volume,
            'display_volume_with_number': has_volume,
            'indicia_frequency': has_ind_freq,
            'no_indicia_frequency': has_ind_freq,
            'indicia_printer': has_ind_print,
            'indicia_printer_not_printed': has_ind_print,
            'indicia_printer_sourced_by': has_ind_print,
            'rating': has_rating,
            'no_rating': has_rating,
        }

    @classmethod
    def _get_parent_field_tuples(cls):
        # There are several routes to a publisher object, but
        # if there are differences, it is the publisher of the series
        # that should get the count adjustments.
        return frozenset({
            ('series',),
            ('series', 'publisher'),
            ('indicia_publisher',),
            ('brand_emblem',),
            ('brand_emblem', 'group'),
            ('indicia_printer',),
        })

    def compare_changes(self, compare_revision=None):
        super(IssueRevision, self).compare_changes(
          compare_revision=compare_revision)
        if not self.deleted and not self.changed['editing']:
            if self.changeset.change_type == CTYPES['issue_bulk']:
                if not self.changeset.issuecreditrevisions.exists():
                    return
            credits = self.issue_credit_revisions.filter(
                           credit_type__id=6)
            if not compare_revision:
                compare_revision = self.previous()
            if not credits and compare_revision and \
               compare_revision.issue_credit_revisions.filter(
                  credit_type__id=6).exists():
                # compare against other issue, either we get it or we fetch it
                self.changed['editing'] = True
                self.is_changed = True
            elif credits:
                for credit in credits:
                    credit.compare_changes()
                    if credit.is_changed:
                        self.changed['editing'] = True
                        self.is_changed = True
                        break

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        source = fork_source if fork_source else self.issue
        if source.on_sale_date and 'on_sale_date' not in exclude:
            (self.year_on_sale,
             self.month_on_sale,
             self.day_on_sale) = on_sale_date_fields(source.on_sale_date)

    def _do_complete_added_revision(self, series, variant_of=None):
        """
        Do the necessary processing to complete the fields of a new
        issue revision for adding a record before it can be saved.
        """
        self.series = series
        if variant_of:
            self.variant_of = variant_of

    def _same_series_revisions(self):
        return self.changeset.issuerevisions.filter(series=self.series)

    def _same_series_open_with_after(self):
        # an 'after' in another series, e.g. of a new issue moved to another
        # series, does not place the issue
        return self._same_series_revisions().filter(after__series=self.series,
                                                    committed=None)

    def _open_prereq_revisions(self):
        # Adds and moves go first to last, deletes last to first.
        if self.deleted:
            return self._same_series_revisions()\
                       .exclude(id__lte=self.id) \
                       .filter(committed=None) \
                       .order_by('-revision_sort_code')
        else:
            return self._same_series_revisions().exclude(id__gte=self.id) \
                                                .filter(committed=None) \
                                                .filter(issue=None) \
                                                .order_by('revision_sort_code')

    def _committed_prereq_revisions(self):
        # We pop off of open prereqs and push onto committed, so reverse sort.
        sort = 'revision_sort_code' if self.deleted else '-revision_sort_code'
        return self._same_series_revisions().exclude(id=self.id) \
                                            .filter(committed=True) \
                                            .order_by(sort)

    def _pre_commit_check(self):
        # If any other issue from this series has been committed, we have
        # already gone through this logic, so skip it.
        if self._same_series_revisions().filter(committed=True).exists():
            return

        # Verify that we have at most one uncommitted revision with this
        # series that has a non-null 'after' field.  This means that for now
        # we can only support one contiguous run of added/moved issues per
        # series.
        #
        # TODO: This may need further tweaking for various cases of working
        #       with variants, moving covers, etc. but is sufficient for
        #       general single and bulk issue operations.
        after = self._same_series_open_with_after()
        if after.count() > 1:
            raise ValueError(
                ("%s, %s: Only one IssueRevision per series within a "
                 "changeset can have 'after' set.  All others are assumed "
                 "to follow it based on the 'revision_sort_code' field.") %
                (self.changeset, self))
        if after.exists() and (after.first() !=
                               self._same_series_revisions()
                                   .filter(issue=None)
                                   .order_by('revision_sort_code')
                                   .first()):
            raise ValueError(
                ("%s, %s: The IssueRevision that specifies an 'after' must "
                 "have the lowest revision_sort_code.") %
                (self.changeset, after.first()))

    def _ensure_sort_code_space(self):
        first_rev = self._same_series_open_with_after().first()
        after_code = -1 if first_rev is None else first_rev.after.sort_code

        # Include deleted issues due to unique constraint on sort_code.
        later_issues = Issue.objects.filter(
            series=self.series,
            sort_code__gt=after_code).order_by('-sort_code')

        if not later_issues.exists():
            # We're appending to the series, no space needed.
            return

        num_issues = self._same_series_revisions().count()
        if later_issues.last().sort_code - after_code > num_issues:
            # Someone else already made space here.
            return

        for later_issue in later_issues:
            later_issue.sort_code += num_issues
            later_issue.save(update_fields=['sort_code', 'modified'])

    def _handle_prerequisites(self, changes):
        if self.edited and not self.series_changed:
            # order of revision commit doesn't matter, as we do issue
            # sort_code reorderings separately from the main editing
            # workflow, at least for now.
            return

        if not self.deleted:
            self._ensure_sort_code_space()

        current_prereq_qs = self._open_prereq_revisions().all()
        current_prereq_count = current_prereq_qs.count()

        stats_changed = False
        while current_prereq_count:
            stats_changed = True
            current_prereq_qs.first().commit_to_display()
            # Always eval a new queryset as committing may cause other commits.
            # Calling all() produces an identical but unevaluated queryset.
            current_prereq_qs = current_prereq_qs.all()
            new_prereq_count = current_prereq_qs.count()

            if new_prereq_count >= current_prereq_count:
                # We should never *gain* revisions- even if we create
                # revisions during a commit, those newly created revisions
                # should themselves be committed before the other commit
                # completes.  Prevent infinite loops by raising.
                # TODO we can add revisions for later commit in some
                #      cases, e.g. when they are in a later part of
                #      the itertools.chain. Check on this assumption.
                raise RuntimeError("Committing revisions did not reduce the "
                                   "number of uncommitted revisions!")

            current_prereq_count = new_prereq_count

        # refresh the series, otherwise the updated issue_counts from the other
        # issues (i.e. current_prereq_qs) in a bulk-add are overwritten
        # TODO rethink this handling, rethink F
        # TODO what if series changes publisher
        if stats_changed:
            self.series.refresh_from_db()

    def _post_assign_fields(self, changes):
        self.issue.on_sale_date = on_sale_date_as_string(self)

        if self.series.has_isbn:
            self.issue.valid_isbn = validated_isbn(self.issue.isbn)

        # TODO: Support adding base + variant by adding a variant_of_rev
        #       field to IssueRevision and setting variant_of to the
        #       committed issue of the variant_of_rev field automatically,
        #       committing the variant_of_rev if necessary.
        #       Idea may be good for other new dependent object situations.
        if self.added or self.series_changed:
            if self.after and self.after.series_id != self.series_id:
                self.after = None
            if not self.after:
                # If we're handling a run of issues, this is the
                # previous issue in the run, if any.
                committed = self._committed_prereq_revisions().first()
                if committed:
                    self.after = committed.issue

            if self.after:
                self.issue.sort_code = self.after.sort_code + 1
            else:
                self.issue.sort_code = 0

    def _post_save_object(self, changes):
        self.series.set_first_last_issues()
        if self.series_changed:
            old_series = self.previous_revision.series
            old_series.set_first_last_issues()

            new_series = self.series

            # new series might have gallery after move
            if not new_series.has_gallery and \
               self.issue.active_covers().count():
                new_series.has_gallery = True
                new_series.save(update_fields=['has_gallery'])

            # old series might have lost gallery after move
            if old_series.scan_count == 0:
                old_series.has_gallery = False
                old_series.save(update_fields=['has_gallery'])

            # -------------------------------------------------------------------
            # Cross-Series Variant Stat Routing
            # -------------------------------------------------------------------
            # When a base issue moves to a new series, its variants do not
            # automatically follow it. This means a variant left behind in the
            # old series just became a "cross-series" variant (which
            # contributes +1 to its series issue_count), or vice-versa.
            # Adjust the cached counts of the affected series.

            variants = self.issue.variant_set.filter(deleted=False)
            for variant in variants:
                # 1. Variant left behind:
                # Goes from Standard -> Cross-Series (+1)
                if variant.series == old_series and \
                        variant.series != new_series:
                    variant.series.issue_count += 1
                    variant.series.save(update_fields=['issue_count'])

                # 2. Base issue returns:
                # Goes from Cross-Series -> Standard (-1)
                elif variant.series != old_series and \
                        variant.series == new_series:
                    if variant.series.issue_count > 0:
                        variant.series.issue_count -= 1
                        variant.series.save(update_fields=['issue_count'])

            # Need to update the changes dict so that the changes made here
            # persist in _adjust_stats.
            changes['old series'] = old_series

        if self.source.variant_of and self.added:
            self.source.is_indexed = self.source.variant_of.is_indexed
            self.source.save()

    def _do_create_dependent_revisions(self, delete=False):
        """
        Lock the credits, code numbers and sequences of the issue with the
        credits, character orders, characters and groups of the sequences,
        for a deletion also the covers, and create their revisions in the
        changeset. A few statements for each kind of object, never one for
        each object, so that reserving an issue stays quick for any size
        (speed rule). A lock held by another changeset raises IntegrityError
        and _do_reserve undoes the whole reservation.
        """
        issue_objects = [
          list(self.issue.active_credits.order_by('id')),
          list(self.issue.active_code_numbers().order_by('id'))]
        stories = list(self.issue.active_stories()
                                 .order_by('sequence_number', 'id'))
        # the new revisions rise as before: sequence by sequence, in the
        # order of the model (characters and groups by sort name), then by
        # the id of the source, which keeps the order of two credits of one
        # credit type. The page Reorder Characters lists the characters of
        # a sequence in the order of these ids.
        story_objects = [
          list(model.objects.filter(story__in=stories, **active)
                            .order_by('story__sequence_number', 'story_id',
                                      *model._meta.ordering, 'id'))
          for model, active in ((StoryCredit, {'deleted': False}),
                                (CharacterOrder, {}),
                                (StoryCharacter, {'deleted': False}),
                                (StoryGroup, {'deleted': False}))]
        # active_covers() gives the covers of the base issue for a
        # variant with the same image, and those stay.
        covers = list(self.issue._active_covers()) if delete else []
        if _get_revision_locks(
              [item for kind in issue_objects + [stories] + story_objects
               for item in kind] + covers, self.changeset) is None:
            raise IntegrityError("needed lock not possible")

        # deletions mark the dependent revisions as deleted, those of the
        # issue only when the issue revision is deleted, as before
        for revision_class, data_objects in zip(
              (IssueCreditRevision, PublisherCodeNumberRevision),
              issue_objects):
            revision_class.clone_forks(data_objects, self.changeset,
                                       fork=False,
                                       deleted=delete and self.deleted,
                                       issue_revision=self)
        story_revisions = {
          revision.story_id: revision for revision in
          StoryRevision.clone_forks(stories, self.changeset,
                                    deleted=delete)}
        created = {}
        for revision_class, data_objects in zip(
              (StoryCreditRevision, CharacterOrderRevision,
               StoryCharacterRevision, StoryGroupRevision), story_objects):
            created[revision_class] = {
              revision.source.id: revision.id for revision in
              revision_class.clone_forks(
                data_objects, self.changeset, fork=False, deleted=delete,
                object_kwargs=[
                  {'story_revision': story_revisions[item.story_id]}
                  for item in data_objects])}
        orders = created[CharacterOrderRevision]
        characters = created[StoryCharacterRevision]
        codes = CharacterThroughOrder.objects.filter(
          story_character_id__in=characters).order_by('id').values_list(
          'order_id', 'story_character_id', 'order_code')
        CharacterThroughOrderRevision.objects.bulk_create([
          CharacterThroughOrderRevision(
            order_id=orders[order_id],
            story_character_id=characters[character_id],
            order_code=order_code)
          for order_id, character_id, order_code in codes])

        # TODO change CoverRevision handling to normal one
        CoverRevision.objects.bulk_create([
          CoverRevision(changeset=self.changeset, issue_id=cover.issue_id,
                        cover=cover, deleted=True)
          for cover in covers])

    def _adjust_stats(self, changes, old_counts, new_counts):
        if self.deleted:
            # The story and cover revisions of this changeset are committed
            # after this one and remove their own counts. The last story
            # also removes the issue index count.
            old_counts = {k: v for k, v in old_counts.items()
                          if k not in ('stories', 'covers', 'issue indexes')}
        super()._adjust_stats(changes, old_counts, new_counts)

    def _handle_dependents(self, changes):
        # These story revisions will handle their own stats when committed.
        # They will also update the issue's is_indexed field.
        for story in self.changeset.storyrevisions.filter(issue=None):
            story.issue = self.issue
            story.save()

    def extra_forms(self, request):
        from apps.oi.forms import IssueRevisionFormSet, \
            PublisherCodeNumberFormSet
        credits_formset = IssueRevisionFormSet(
          request.POST or None,
          instance=self,
          queryset=self.issue_credit_revisions.filter(deleted=False))
        if self.series.has_publisher_code_number:
            code_number_formset = PublisherCodeNumberFormSet(
              request.POST or None,
              instance=self,
              queryset=self.publisher_code_number_revisions.filter(
                       deleted=False)
              )
        else:
            code_number_formset = None
        external_link_formset = self._create_external_link_formset(request)
        return {'credits_formset': credits_formset,
                'code_number_formset': code_number_formset,
                'external_link_formset': external_link_formset}

    def edit_scans(self):
        """
        Show the indicia scan of the issue above the form of its data.
        """
        if self.issue:
            image = self.issue.indicia_image
            if image:
                return [('Indicia Scan', image)]
        return []

    def process_extra_forms(self, extra_forms):
        credits_formset = extra_forms['credits_formset']
        _process_formset(self, credits_formset, revision_type='issue_revision')
        removed_credits = credits_formset.deleted_forms
        if removed_credits:
            _removed_related_objects(removed_credits, 'issue_credit')

        self._process_external_link_formset(extra_forms)

        if self.series.has_publisher_code_number:
            code_number_formset = extra_forms['code_number_formset']
            _process_formset(self, code_number_formset,
                             revision_type='issue_revision')
            removed_code_numbers = code_number_formset.deleted_forms
            if removed_code_numbers:
                _removed_related_objects(removed_code_numbers,
                                         'publisher_code_number')

    def migrate_credits(self):
        if self.editing and self.editing != '?':
            credits = self.editing.strip(';')
            credits = credits.split(';')
            old_credits = ''
            for credit in credits:
                credit = credit.strip()
                if not credit:
                    continue
                save_credit = credit
                credit = credit.replace('  ', ' ')
                if credit.strip()[-1] == '?':
                    credit = credit[:-1]
                    uncertain = True
                else:
                    uncertain = False
                is_credited = False
                credited_as = ''
                if credit.find('(') > 1:
                    note = credit[credit.find('(')+1:].strip()
                    end_note = note.find(')')
                    remainder_note = note[end_note+1:].strip()
                    note = note[:end_note].strip()
                    with_note = credit
                    credit = credit[:credit.find('(')-1]
                    if note in ['credited', 'kreditert']:
                        is_credited = True
                        credited_as, note = _read_as_name(remainder_note)
                    elif (note.startswith('credited as ')
                          and end_note != -1
                          and '(' not in note):
                        # "(credited as X)" is how the site shows a credit
                        is_credited = True
                        credited_as = note[len('credited as '):].strip()
                        note = remainder_note
                    else:
                        note = with_note[with_note.find('('):].strip()
                else:
                    note = ''
                if credit.find('[') > 1:
                    value = credit[credit.find('[')+1:]
                    value = value[value.find(' ')+1:]
                    value = value.strip().strip(']')
                    credit = value

                creator = CreatorNameDetail.objects.filter(name=credit,
                                                           deleted=False)
                # exclude ghost names
                creator = creator.exclude(type=12)

                if creator.count() == 1:
                    creator = creator.get()
                    # disallow crediting a creator before their birth year
                    if self.key_date[:4].isnumeric():
                        issue_year = self.key_date[:4]
                    else:
                        issue_year = None
                    if creator.creator.birth_date.year and issue_year and \
                       creator.creator.birth_date.year.isnumeric() and \
                       int(creator.creator.birth_date.year) > int(issue_year):
                        creator = None
                else:
                    creator = None
                if creator:
                    if uncertain and not creator.is_official_name:
                        if creator.in_script == creator.creator\
                           .active_names().get(is_official_name=True)\
                           .in_script:
                            creator = creator.creator.active_names().get(
                                                is_official_name=True)
                    if note and note[0] == '(' and note[-1] == ')':
                        note = note[1:-1]
                    if note == '':
                        note = 'editor'
                    if credited_as == creator.name:
                        # the credit form refuses the creator name here
                        credited_as = ''
                    credit_revision = IssueCreditRevision(
                        changeset=self.changeset,
                        issue_revision_id=self.id,
                        creator=creator,
                        credit_type_id=CREDIT_TYPES['editing'],
                        is_credited=is_credited,
                        credited_as=credited_as,
                        uncertain=uncertain,
                        credit_name=note)
                    credit_revision.save()
                else:
                    if old_credits:
                        old_credits += '; ' + save_credit
                    else:
                        old_credits = save_credit
            setattr(self, 'editing', old_credits)
            self.save()

    def old_credits(self):
        credit = self.editing
        if credit:
            for s in credit.split(";"):
                stripped = s.strip()
                if not stripped.startswith('?'):
                    return True
        return False

    def get_absolute_url(self):
        if self.issue is None:
            return "/issue/revision/%i/preview" % self.id
        return self.issue.get_absolute_url()

    def objects_to_compare(self):
        """
        For new issues in the queue, their possible duplicates: the base
        issues of the series with a number that the changeset adds, [nn]
        left out, and such new base issues in the queue.
        """
        if not self.added or self.changeset.state not in states.ACTIVE:
            return '', []
        numbers = list(self.changeset.issuerevisions.exclude(number='[nn]')
                       .values_list('number', flat=True))
        return 'Issues of this series with the same number', [
          (issue.get_absolute_url(), str(issue), None, '')
          for issue in self.series.active_issues().filter(
            variant_of=None, number__in=numbers).select_related('series')
        ] + [issue.queued_compare_row()
             for issue in self.series.issue_revisions.filter(
               previous_revision=None, variant_of=None,
               number__in=numbers, changeset__state__in=states.ACTIVE)
             .exclude(changeset=self.changeset_id)
             .select_related('changeset', 'series')]

    ######################################
    # TODO old methods, t.b.c

    @property
    def display_number(self):
        number = issue_descriptor(self)
        if number:
            return '#' + number
        else:
            return ''

    @property
    def other_issue_revision(self):
        if self.changeset.change_type in [CTYPES['variant_add'],
                                          CTYPES['two_issues']]:
            if not hasattr(self, '_saved_other_issue'):
                self._saved_other_issue_revision = self.changeset\
                    .issuerevisions.exclude(issue=self.issue)[0]
            return self._saved_other_issue_revision
        elif self.changeset.change_type == CTYPES['issue_add']:
            return None
        else:
            raise ValueError

    def can_add_reprints(self):
        if self.variant_of and self.ordered_story_revisions().count() > 0:
            return False
        return True

    # we need two checks if relevant reprint revisions exist:
    # 1) revisions which are active and link self.issue with a story/issue
    #    in the current direction under consideration
    # 2) existing reprints which are locked and which link self.issue
    #    with a story/issue in the current direction under consideration
    # if this is the case we return reprintrevisions and not reprint links
    # returned reprint links are three cases:
    # a) revisions in the current changeset which link self.issue with a
    #    story/issue in the current direction under consideration
    # b) newly added and active revisions in other changesets
    #    we do not need .exclude(changeset__id=self.changeset_id)\ the new
    #    ones from the current changeset we want anyway
    # c) for the current corresponding reprint links the latest revisions
    #    which are not in the current changeset, the latest can be fetched
    #    via next_revision=None, that way we get either approved or active ones

    def old_revisions_base(self):
        revs = ReprintRevision.objects \
                              .exclude(changeset__id=self.changeset_id)\
                              .exclude(changeset__state=states.DISCARDED)
        return revs

    def from_reprints_oi(self, preview=False):
        if self.issue is None:
            return Reprint.objects.none()
        from_reprints = self.issue.from_reprints.all()
        from_reprints_ids = from_reprints.values_list('id', flat=True)
        if self.issue.target_reprint_revisions.active_set().count() \
                or RevisionLock.objects.filter(
                  object_id__in=from_reprints_ids).exists():
            # reprint revisions of the story that are currently in
            # active changesets
            new_revisions = self.issue.target_reprint_revisions.active_set()\
                                .filter(target=None, target_revision=None)
            if preview:
                # new reprint revisions of story that are in other active
                # changesets are not shown in preview, neither are deleted ones
                new_revisions = new_revisions.exclude(deleted=True)\
                                .filter(changeset__id=self.changeset_id)
            new_revisions_ids = new_revisions.values_list('id', flat=True)
            if not preview:
                # reprint revisions of story that represent current state,
                # but which are not edited in this changeset,
                old_revisions = self.issue.target_reprint_revisions\
                                    .filter(next_revision=None)\
                                    .filter(target=None, target_revision=None)\
                                    .exclude(changeset__id=self.changeset_id)\
                                    .exclude(deleted=True)\
                                    .exclude(changeset__state=states.DISCARDED)
                # reprint revisions of story that are edited in
                # other active changesets
                next_revisions_ids = self.issue.target_reprint_revisions\
                    .exclude(next_revision=None)\
                    .filter(target=None, target_revision=None)\
                    .exclude(next_revision__changeset__id=self.changeset_id)\
                    .filter(next_revision__changeset__state__in=states.ACTIVE)\
                    .values_list('next_revision__id', flat=True)
            else:
                # revisions of story that are not currently not being edited
                old_revisions = self.issue.target_reprint_revisions\
                                    .filter(next_revision=None,
                                            target=None, target_revision=None,
                                            changeset__state=states.APPROVED)\
                                    .exclude(deleted=True)
                next_revisions_ids = []
            old_revisions_ids = old_revisions.values_list('id', flat=True)
            revisions_ids = set(new_revisions_ids) | set(old_revisions_ids) | \
                set(next_revisions_ids)
            return ReprintRevision.objects.filter(id__in=revisions_ids)
        else:
            return from_reprints

    def from_story_reprints_oi(self, preview=False):
        return self.from_reprints_oi(preview=preview).exclude(origin=None)

    def from_issue_reprints_oi(self, preview=False):
        return self.from_reprints_oi(preview=preview).filter(origin=None)

    def to_reprints_oi(self, preview=False):
        if self.issue is None:
            return Reprint.objects.none()
        to_reprints = self.issue.to_reprints.all()
        to_reprints_ids = to_reprints.values_list('id', flat=True)
        if self.issue.origin_reprint_revisions.active_set().count() \
                or RevisionLock.objects.filter(
                  object_id__in=to_reprints_ids).exists():
            # reprint revisions of the story that are currently in
            # active changesets
            new_revisions = self.issue.origin_reprint_revisions.active_set()\
                                .filter(origin=None, origin_revision=None)
            if preview:
                # new reprint revisions of story that are in other active
                # changesets are not shown in preview, neither are deleted ones
                new_revisions = new_revisions.exclude(deleted=True)\
                                .filter(changeset__id=self.changeset_id)
            new_revisions_ids = new_revisions.values_list('id', flat=True)
            if not preview:
                # reprint revisions of story that represent current state,
                # but which are not edited in this changeset,
                old_revisions = self.issue.origin_reprint_revisions\
                        .filter(next_revision=None)\
                        .filter(origin=None, origin_revision=None)\
                        .exclude(changeset__id=self.changeset_id)\
                        .exclude(changeset__state=states.DISCARDED)\
                        .exclude(deleted=True)
                # reprint revisions of story that are edited in
                # other active changesets
                next_revisions_ids = self.issue.origin_reprint_revisions\
                    .exclude(next_revision=None)\
                    .filter(origin=None, origin_revision=None)\
                    .exclude(next_revision__changeset__id=self.changeset_id)\
                    .filter(next_revision__changeset__state__in=states.ACTIVE)\
                    .values_list('next_revision__id', flat=True)
            else:
                # revisions of story that are not currently not being edited
                old_revisions = self.issue.origin_reprint_revisions\
                                    .filter(next_revision=None,
                                            origin=None, origin_revision=None,
                                            changeset__state=states.APPROVED)\
                                    .exclude(deleted=True)
                next_revisions_ids = []
            old_revisions_ids = old_revisions.values_list('id', flat=True)
            revisions_ids = set(new_revisions_ids) | set(old_revisions_ids) | \
                set(next_revisions_ids)
            return ReprintRevision.objects.filter(id__in=revisions_ids)
        else:
            return to_reprints

    def to_story_reprints_oi(self, preview=False):
        return self.to_reprints_oi(preview=preview).exclude(target=None)

    def to_issue_reprints_oi(self, preview=False):
        return self.to_reprints_oi(preview=preview).filter(target=None)

    def has_reprint_revisions(self):
        if self.issue is None:
            return False
        if self.issue.target_reprint_revisions\
               .filter(changeset__id=self.changeset_id)\
               .filter(target=None, target_revision=None).exists():
            return True
        elif self.issue.origin_reprint_revisions\
                 .filter(changeset__id=self.changeset_id)\
                 .filter(origin=None, origin_revision=None).exists():
            return True
        if self.issue.to_reprints\
               .filter(revisions__changeset=self.changeset)\
               .count():
            return True
        if self.issue.from_reprints\
               .filter(revisions__changeset=self.changeset)\
               .count():
            return True
        if self.changeset.state == states.APPROVED:
            active = ReprintRevision.objects.\
                filter(next_revision__in=self.changeset.reprintrevisions.all())
            if active.filter(origin_issue=self.issue):
                return True
            if active.filter(target_issue=self.issue):
                return True
        return False

    # IssueRevisions cannot have reprint links, need to fake for compare-view,
    def _empty_reprint_revisions(self):
        return ReprintRevision.objects.none()
    origin_reprint_revisions = property(_empty_reprint_revisions)
    target_reprint_revisions = property(_empty_reprint_revisions)

    # TODO what can be re-used/share with PreviewIssue
    def active_stories(self):
        return self.story_set.exclude(deleted=True)

    @property
    def story_set(self):
        return self.ordered_story_revisions()

    def _story_revisions(self):
        if self.source is None:
            return self.changeset.storyrevisions.filter(issue__isnull=True)\
                                 .select_related('changeset', 'type')
        return self.changeset.storyrevisions.filter(issue=self.source)\
                             .select_related('changeset', 'issue', 'type')

    def ordered_story_revisions(self):
        """
        The sequence revisions in order, with their credits; a slice of it
        reads the credits of the slice only, and a count or a sum none.
        """
        # a deleted sequence can keep the number of another one, the id
        # makes the order unique
        return self._story_revisions().order_by('sequence_number', 'id')\
                   .prefetch_related(*StoryRevision.credit_prefetches())

    def listed_story_revisions(self):
        """
        The sequence revisions in order, with their credits and the feature
        names that the edit page shows in its list of them.
        """
        return self.ordered_story_revisions().prefetch_related('feature_name')

    def code_number_revisions(self):
        return self.changeset.publishercodenumberrevisions.filter(
          issue_revision=self)

    def next_sequence_number(self):
        stories = self._story_revisions()
        if stories.count():
            return stories.order_by('-sequence_number')[0].sequence_number + 1
        return 0

    def _field_list(self):
        fields = get_issue_field_list()
        if self.changeset.change_type == CTYPES['issue_add'] or \
           self.changeset.change_type == CTYPES['variant_add'] and \
           self.variant_of:
            fields = ['after'] + fields
        if not self.series.has_barcode and \
           self.changeset.change_type != CTYPES['issue_bulk']:
            fields.remove('barcode')
            fields.remove('no_barcode')
        if not self.series.has_indicia_frequency and \
           self.changeset.change_type != CTYPES['issue_bulk']:
            fields.remove('indicia_frequency')
            fields.remove('no_indicia_frequency')
        if not self.series.has_indicia_printer and \
           self.changeset.change_type != CTYPES['issue_bulk']:
            fields.remove('indicia_printer')
            fields.remove('indicia_printer_not_printed')
            fields.remove('indicia_printer_sourced_by')
        if not self.series.has_isbn and \
           self.changeset.change_type != CTYPES['issue_bulk']:
            fields.remove('isbn')
            fields.remove('no_isbn')
        if not self.series.has_issue_title and \
           self.changeset.change_type != CTYPES['issue_bulk']:
            fields.remove('title')
            fields.remove('no_title')
        if not self.series.has_rating and \
           self.changeset.change_type != CTYPES['issue_bulk']:
            fields.remove('rating')
            fields.remove('no_rating')
        if not self.series.has_volume and \
           self.changeset.change_type != CTYPES['issue_bulk']:
            fields.remove('volume')
            fields.remove('no_volume')
            fields.remove('volume_not_printed')
            fields.remove('display_volume_with_number')
        if self.variant_of or (self.issue and self.issue.variant_set.count()) \
           or self.changeset.change_type == CTYPES['variant_add']:
            fields = fields[0:1] + ['variant_name'] + fields[1:]
            if self.variant_of:
                fields = fields[0:2] + ['variant_cover_status'] + fields[2:]

        if self.previous() and (self.previous().series != self.series):
            fields = ['series'] + fields
        return fields

    def _get_blank_values(self):
        return {
            'number': '',
            'title': '',
            'no_title': False,
            'volume': '',
            'no_volume': False,
            'volume_not_printed': False,
            'display_volume_with_number': None,
            'publication_date': '',
            'price': '',
            'key_date': '',
            'year_on_sale': None,
            'month_on_sale': None,
            'day_on_sale': None,
            'on_sale_date_uncertain': False,
            'indicia_frequency': '',
            'no_indicia_frequency': False,
            'indicia_printer': None,
            'indicia_printer_not_printed': False,
            'indicia_printer_sourced_by': '',
            'series': None,
            'indicia_publisher': None,
            'indicia_pub_not_printed': False,
            'brand_emblem': None,
            'no_brand': False,
            'page_count': None,
            'page_count_uncertain': False,
            'editing': '',
            'no_editing': False,
            'isbn': '',
            'no_isbn': False,
            'barcode': '',
            'no_barcode': False,
            'rating': '',
            'no_rating': False,
            'notes': '',
            'sort_code': None,
            'after': None,
            'variant_name': '',
            'variant_cover_status': 3,
            'keywords': ''
        }

    def _start_imp_sum(self):
        self._seen_volume = False
        self._seen_title = False
        self._seen_indicia_publisher = False
        self._seen_indicia_frequency = False
        self._seen_indicia_printer = False
        self._seen_brand_emblem = False
        self._seen_page_count = False
        self._seen_editing = False
        self._seen_isbn = False
        self._seen_barcode = False
        self._seen_rating = False
        self._seen_on_sale_date = False

    def _imps_for(self, field_name):
        if field_name in ('number', 'publication_date', 'key_date', 'series',
                          'price', 'notes', 'variant_name',
                          'variant_cover_status', 'keywords'):
            return 1
        if not self._seen_volume and \
           field_name in ('volume', 'no_volume', 'volume_not_printed',
                          'display_volume_with_number'):
            self._seen_volume = True
            return 1
        if not self._seen_title and field_name in ('title', 'no_title'):
            self._seen_title = True
            return 1
        if not self._seen_indicia_publisher and \
           field_name in ('indicia_publisher', 'indicia_pub_not_printed'):
            self._seen_indicia_publisher = True
            return 1
        if not self._seen_indicia_frequency and \
           field_name in ('indicia_frequency', 'no_indicia_frequency'):
            self._seen_indicia_frequency = True
            return 1
        if not self._seen_indicia_printer and \
           field_name in ('indicia_printer', 'indicia_printer_not_printed'):
            self._seen_indicia_printer = True
            return 1
        if not self._seen_brand_emblem and field_name in ('brand_emblem',
                                                          'no_brand'):
            self._seen_brand_emblem = True
            return 1
        if not self._seen_page_count and \
           field_name in ('page_count', 'page_count_uncertain'):
            self._seen_page_count = True
            if field_name == 'page_count':
                return 1

            # checking the 'uncertain' box  without also at least guessing
            # the page count itself doesn't count as IMP-worthy information.
            if field_name == 'page_count_uncertain' and \
               self.page_count is not None:
                return 1
        if not self._seen_editing and field_name in ('editing', 'no_editing'):
            self._seen_editing = True
            return 1
        if not self._seen_isbn and field_name in ('isbn', 'no_isbn'):
            self._seen_isbn = True
            return 1
        if not self._seen_barcode and field_name in ('barcode', 'no_barcode'):
            self._seen_barcode = True
            return 1
        if not self._seen_rating and field_name in ('rating', 'no_rating'):
            self._seen_rating = True
            return 1
        if not self._seen_on_sale_date and \
           field_name in ('year_on_sale', 'month_on_sale',
                          'day_on_sale', 'on_sale_date_uncertain'):
            self._seen_on_sale_date = True
            if field_name in ('year_on_sale', 'month_on_sale', 'day_on_sale'):
                return 1

            if field_name == 'on_sale_date_uncertain':
                if self.year_on_sale or self.month_on_sale or self.day_on_sale:
                    return 1
        # Note, the "after" field does not directly contribute IMPs.
        return 0

    def _check_first_last(self):
        set_series_first_last(self.series)

    def full_name(self):
        if self.variant_name:
            return '%s %s [%s]' % (self.series.full_name(),
                                   self.display_number,
                                   self.variant_name)
        else:
            return '%s %s' % (self.series.full_name(), self.display_number)

    def short_name(self):
        if self.variant_name:
            return '%s %s [%s]' % (self.series.name,
                                   self.display_number,
                                   self.variant_name)
        else:
            return '%s %s' % (self.series.name, self.display_number)

    def __str__(self):
        """
        Re-implement locally instead of using self.issue because it may change.
        """
        if self.variant_name:
            return '%s %s [%s]' % (self.series, self.display_number,
                                   self.variant_name)
        elif self.display_number:
            return '%s %s' % (self.series, self.display_number)
        else:
            return '%s' % self.series


class PreviewIssue(Issue):
    # TODO use PreviewIssue.init
    class Meta:
        proxy = True

    @classmethod
    def init(cls, issue_revision):
        preview_issue = PreviewIssue()
        issue_revision._copy_fields_to(preview_issue)
        preview_issue.keywords = issue_revision.keywords
        preview_issue.revision = issue_revision
        preview_issue.id = issue_revision.id
        return preview_issue

    def get_prev_next_issue(self):
        if self.id:
            return self._get_prev_next_issue()
        if self.after is not None:
            [p, n] = self.after.get_prev_next_issue()
            return [self.after, n]
        return [None, None]

    def active_variants(self):
        if self.id == 0:
            return Cover.objects.none()
        # TODO in case of variant add together with issue, would
        # need to do something like the following to be correct.
        # We can do something like this with other_variants, there
        # we have a list. Better to use that one in templates for checks
        # when displaying something which is preview-relevant.
        # maybe iterchain helps, but that does not provide a count
        # if self.revision.changeset.issuerevisions.filter(variant_of=self)\
        # .exists():
        # return (self._active_variants() | self.revision.changeset
        # .issuerevisions
        # .filter(variant_of=self))
        # else:
        return self._active_variants()

    def other_variants(self):
        if self.variant_of:
            variants = self.variant_of.active_variants()
            if self.id:
                variants = variants.exclude(id=self.id)
        else:
            variants = self.active_variants()
        variants = list(variants)

        # check for newly added variants
        if self.revision.changeset.issuerevisions.filter(variant_of=self,
                                                         issue=None)\
                                                 .exists():
            variants.extend(self.revision.changeset.issuerevisions
                                         .filter(variant_of=self,
                                                 issue=None))
        return variants

    def active_covers(self):
        if self.can_have_cover():
            if self.id != 0:
                return self._active_covers()
            elif self.variant_of and self.variant_cover_status == 1:
                return self.variant_of.active_covers()
        return Cover.objects.none()

    @property
    def brand_emblem(self):
        return self.revision.brand_emblem.all()

    @property
    def credits(self):
        return self.revision.issue_credit_revisions.exclude(deleted=True)

    @property
    def active_credits(self):
        return self.revision.issue_credit_revisions.exclude(deleted=True)

    def active_printers(self):
        return self.revision.indicia_printer.all()

    def active_stories(self, *prefetches):
        """
        The sequences of the change that are not deleted, as PreviewStory
        objects; what prefetches name is read for all of them together.
        """
        stories = self.revision.story_set.exclude(deleted=True)\
            .order_by('sequence_number').select_related('type')\
            .prefetch_related(*prefetches)
        active_stories = []
        for story in stories:
            preview_story = PreviewStory.init(story)
            preview_story.issue = self
            active_stories.append(preview_story)
        return active_stories

    def active_code_numbers(self):
        return self.revision.code_number_revisions()

    def shown_stories(self):
        # the fields that the preview shows, read for all its sequences
        shown = StoryRevision.many_to_many_prefetches(previous=False)
        if self.variant_of:
            if self.issuerevisions.filter(issue=self.variant_of).exists():
                # if base_issue is part of the changeset use the storyrevisions
                # TODO add and use PreviewIssue.init
                base_issue_revision = self.issuerevisions\
                                 .filter(issue=self.variant_of).get()
                base_issue = PreviewIssue(base_issue_revision.source)
                base_issue.storyrevisions = base_issue_revision.changeset\
                                                               .storyrevisions
                base_issue.id = base_issue_revision.source.id
                base_issue.revision = base_issue_revision
                base_issue.series = base_issue_revision.series
                stories = base_issue.active_stories(*shown)
            else:
                base_issue = self.variant_of
                stories = list(base_issue.active_stories())
        else:
            stories = self.active_stories(*shown)

        cover_story = None
        if self.series.is_comics_publication or \
           self.series.has_about_comics is True:
            if (len(stories) > 0) and stories[0].type_id == 6:
                cover_story = stories.pop(0)
                if self.variant_of:
                    if self.variant_cover_status == 3:
                        cover_story = None
                        # can have only one sequence, the variant cover
                        own_stories = self.active_stories()
                        if own_stories:
                            cover_story = own_stories[0]
            elif self.variant_of and len(self.active_stories()):
                cover_story = self.active_stories()[0]

        if not self.variant_of_id:
            PreviewStory.prepare_reprints(
                ([cover_story] if cover_story is not None else []) + stories)
        return cover_story, stories

    # we do not use ignore on preview, since target does not exist
    # for revision and property cannot be filtered on
    def has_reprints(self):
        """Simplifies UI checks for conditionals, notes and reprint fields"""
        return self.from_reprints.count() or \
            self.to_reprints.count() or \
            self.from_issue_reprints.count() or \
            self.to_issue_reprints.count()

    @property
    def from_reprints(self):
        return self.revision.from_reprints_oi(preview=True)

    @property
    def from_story_reprints(self):
        return self.revision.from_story_reprints_oi(preview=True)

    @property
    def from_issue_reprints(self):
        return self.revision.from_issue_reprints_oi(preview=True)

    @property
    def to_reprints(self):
        return self.revision.to_reprints_oi(preview=True)

    @property
    def to_story_reprints(self):
        return self.revision.to_story_reprints_oi(preview=True)

    @property
    def to_issue_reprints(self):
        return self.revision.to_issue_reprints_oi(preview=True)

    def has_keywords(self):
        return self.revision.has_keywords()


def get_story_field_list():
    return ['sequence_number', 'title', 'title_inferred', 'first_line', 'type',
            'feature', 'feature_name', 'feature_logo',
            'story_arc',
            'genre', 'job_number', 'page_count', 'page_count_uncertain',
            'script', 'no_script', 'pencils', 'no_pencils', 'inks', 'no_inks',
            'colors', 'no_colors', 'letters', 'no_letters',
            'editing', 'no_editing', 'characters', 'universe',
            'synopsis', 'reprint_notes', 'notes', 'keywords']


class StoryCreditRevision(Revision):
    class Meta:
        db_table = 'oi_story_credit_revision'
        ordering = ['credit_type__sort_code', 'id']

    story_credit = models.ForeignKey(StoryCredit, on_delete=models.CASCADE,
                                     null=True, related_name='revisions')

    creator = models.ForeignKey(CreatorNameDetail, on_delete=models.CASCADE)
    credit_type = models.ForeignKey(CreditType, on_delete=models.CASCADE)
    story_revision = models.ForeignKey('StoryRevision',
                                       on_delete=models.CASCADE,
                                       related_name='story_credit_revisions')

    is_credited = models.BooleanField(default=False, db_index=True)
    is_signed = models.BooleanField(default=False, db_index=True)
    signature = models.ForeignKey(CreatorSignature, on_delete=models.CASCADE,
                                  blank=True, null=True)

    uncertain = models.BooleanField(default=False, db_index=True)

    signed_as = models.CharField(max_length=255, blank=True)
    credited_as = models.CharField(max_length=255, blank=True)

    is_sourced = models.BooleanField(default=False, db_index=True, blank=True)
    sourced_by = models.CharField(max_length=255, blank=True)

    # record for a wider range of creative work types, or how it is credited
    credit_name = models.CharField(max_length=255, blank=True)

    source_name = 'story_credit'
    source_class = StoryCredit

    @property
    def source(self):
        return self.story_credit

    @source.setter
    def source(self, value):
        self.story_credit = value

    def _handle_prerequisites(self, changes):
        if self.signed_as:
            creator = self.creator.creator
            signature = CreatorSignature.objects.filter(name=self.signed_as,
                                                        creator=creator,
                                                        generic=True,
                                                        deleted=False)
            if signature.count() > 1:
                for sig in signature:
                    if sig.name == self.signed_as:
                        signature = signature.filter(id=sig.id)
                        break
            if signature.count() == 1:
                self.signed_as = ''
                self.signature = signature.get()
            else:
                signature = CreatorSignatureRevision.objects.create(
                                                     name=self.signed_as,
                                                     creator=creator,
                                                     generic=True,
                                                     changeset=self.changeset)
                signature.commit_to_display()
                self.signed_as = ''
                self.signature = signature.creator_signature

        if self.credited_as:
            creator = self.creator.creator
            creator_name = creator.creator_names.filter(name=self.credited_as,
                                                        deleted=False)\
                                                .exclude(type__id__in=[3, 4])
            if creator_name.count() == 1:
                # database does not care about accents, etc., but python does
                if self.credited_as == creator_name.get().name:
                    self.credited_as = ''
                    self.creator = creator_name.get()

    def _pre_save_object(self, changes):
        self.story_credit.story = self.story_revision.story

    def _do_complete_added_revision(self, story_revision):
        self.story_revision = story_revision

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        self.story_revision = kwargs['story_revision']

    def __str__(self):
        return "%s: %s (%s)" % (self.story_revision, self.creator,
                                self.credit_type)

    ######################################
    # TODO old methods, t.b.c

    _base_field_list = ['creator', 'credit_type', 'is_credited', 'is_signed',
                        'uncertain', 'signature', 'signed_as', 'credited_as',
                        'credit_name', 'is_sourced', 'sourced_by']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'creator': None,
            'credit_type': None,
            'story': None,
            'is_credited': False,
            'is_signed': False,
            'is_sourced': False,
            'uncertain': False,
            'signature': None,
            'signed_as': '',
            'credited_as': '',
            'sourced_by': '',
            'credit_name': '',
        }

    def _imps_for(self, field_name):
        # imps already come from StoryRevision, since is_changed is True there
        return 0


class StoryCharacterRevision(Revision):
    class Meta:
        db_table = 'oi_story_character_revision'
        ordering = ['character__sort_name']

    story_character = models.ForeignKey(StoryCharacter, null=True,
                                        on_delete=models.CASCADE,
                                        related_name='revisions')

    character = models.ForeignKey(CharacterNameDetail,
                                  on_delete=models.CASCADE,
                                  related_name='story_character_revisions')
    universe = models.ForeignKey(Universe, null=True, blank=True,
                                 on_delete=models.CASCADE)
    story_revision = models.ForeignKey(
      'StoryRevision', on_delete=models.CASCADE,
      related_name='story_character_revisions')
    group = models.ManyToManyField(Group, blank=True)
    group_name = models.ManyToManyField(GroupNameDetail, blank=True)
    group_universe = models.ForeignKey(
      Universe, null=True, on_delete=models.CASCADE,
      related_name='story_character_in_group_revision')
    role = models.ForeignKey(CharacterRole, null=True, blank=True,
                             on_delete=models.CASCADE)
    is_flashback = models.BooleanField(default=False)
    is_origin = models.BooleanField(default=False)
    is_death = models.BooleanField(default=False)

    notes = models.TextField(blank=True)

    source_name = 'story_character'
    source_class = StoryCharacter

    @property
    def source(self):
        return self.story_character

    @source.setter
    def source(self, value):
        self.story_character = value

    def _pre_save_object(self, changes):
        self.story_character.story = self.story_revision.story

    def _do_complete_added_revision(self, story_revision):
        self.story_revision = story_revision

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        self.story_revision = kwargs['story_revision']

    @classmethod
    def clone_forks(cls, data_objects, changeset, exclude=frozenset(),
                    group_names=None, fork=True, **kwargs):
        """
        Create the revisions of new appearances with Revision.clone_forks,
        then link them to the groups and group names of their sources with
        one INSERT for each, so the copy of a sequence does not grow with
        its characters. The sources come with group and group_name
        prefetched. group_names, one list per source, replaces the group
        names of the sources: the translated names of a copy to another
        language (StoryRevision.copied_revisions). The story revisions come
        in kwargs for all sources or in object_kwargs for each one.

        Without fork (reservation of an issue) Revision.clone_forks does
        all, links included.
        """
        if not fork:
            return super().clone_forks(data_objects, changeset,
                                       exclude=exclude, fork=False, **kwargs)
        data_objects = list(data_objects)
        revisions = super().clone_forks(data_objects, changeset,
                                        exclude=exclude, **kwargs)
        story_revision_ids = {revision.story_revision_id
                              for revision in revisions}
        no_links = [[] for data_object in data_objects]
        if group_names is None:
            group_names = no_links if 'group_name' in exclude else [
              list(data_object.group_name.all())
              for data_object in data_objects]
        groups = no_links if 'group' in exclude else [
          list(data_object.group.all()) for data_object in data_objects]
        if not any(group_names) and not any(groups):
            return revisions
        # MySQL returns no ids from bulk_create; within one INSERT they rise
        # in the order of the list, and only this copy writes to its new
        # story revisions
        ids = list(reversed(cls.objects.filter(
          story_revision_id__in=story_revision_ids).order_by('-id')
          .values_list('id', flat=True)[:len(revisions)]))
        name_link = cls.group_name.through
        name_link.objects.bulk_create([
          name_link(storycharacterrevision_id=revision_id,
                    groupnamedetail_id=name.id)
          for revision_id, names in zip(ids, group_names) for name in names])
        group_link = cls.group.through
        group_link.objects.bulk_create([
          group_link(storycharacterrevision_id=revision_id,
                     group_id=group.id)
          for revision_id, linked in zip(ids, groups) for group in linked])
        return revisions

    @classmethod
    def copied_link_values(cls, new):
        """
        For Revision.copy_into of the appearances, whose sources come with
        group and group_name prefetched: a new revision gets the group names
        of the last source with its values.
        """
        return {'group_names': [list(last.group_name.all())
                                for first, last in new]}

    @classmethod
    def _delete_added(cls, ids):
        """
        Delete the added appearances as Revision._delete_added does, after
        their places in the character orders of their sequence
        (CharacterThroughOrderRevision), which delete() removed with them,
        with one DELETE.
        """
        CharacterThroughOrderRevision.objects.filter(
          story_character_id__in=ids).delete()
        super()._delete_added(ids)

    @classmethod
    def copy_matched_links(cls, kept):
        """
        For Revision.copy_into of the appearances: give each revision in
        kept, a dict from the revision id to a source with group_name
        prefetched, the group names of its source, with one read of the
        links and at most one DELETE and one INSERT; its groups stay as they
        are.
        """
        if not kept:
            return
        wanted = {(revision_id, name.id)
                  for revision_id, source in kept.items()
                  for name in source.group_name.all()}
        link = cls.group_name.through
        present = set()
        unwanted = []
        for link_id, revision_id, name_id in link.objects.filter(
          storycharacterrevision_id__in=kept).values_list(
          'id', 'storycharacterrevision_id', 'groupnamedetail_id'):
            if (revision_id, name_id) in wanted:
                present.add((revision_id, name_id))
            else:
                unwanted.append(link_id)
        if unwanted:
            link.objects.filter(id__in=unwanted).delete()
        link.objects.bulk_create([
          link(storycharacterrevision_id=revision_id,
               groupnamedetail_id=name_id)
          for revision_id, name_id in sorted(wanted - present)])

    @classmethod
    def translated_names(cls, characters, language):
        """
        Return the official names in the language of the translations of
        the characters of the appearances and of their groups, read for all
        appearances at once; translated_appearance takes them as found. The
        appearances come with their character names and their group names
        prefetched.
        """
        characters = list(characters)
        return (
          Character.translated_names_of(
            {character.character.character_id for character in characters},
            language),
          Group.translated_names_of(
            {name.group_id for character in characters
             for name in character.group_name.all()}, language))

    @classmethod
    def translated_appearance(cls, character, found, kept=frozenset()):
        """
        Turn an existing character appearance, in memory, into the one of
        its translation, for a copy to another language; found holds the
        translated names that translated_names read for all appearances of
        the copy. Return the translated names of its groups, or None when
        the character has no translation or its translation is in kept, a
        set of pairs of character id and universe id; the appearance stays
        as it was then. A group name without a translation is left out and
        clears the group universe. Two names of one group give its
        translated name once, as clone_forks writes each name with one
        INSERT for all appearances. Used by StoryRevision.copied_revision
        and by Compare & Copy (compare_stories_copy) for all of a copy.
        """
        characters, groups = found
        translation = characters.get(character.character.character_id)
        if translation is None or \
           (translation.character_id, character.universe_id) in kept:
            return None
        group_names = [groups.get(name.group_id)
                       for name in character.group_name.all()]
        character.character = translation
        if None in group_names:
            character.group_universe = None
        return list({name.id: name for name in group_names
                     if name is not None}.values())

    def show_character_notes(self):
        from apps.gcd.models.story import character_notes
        return character_notes(self)

    def __str__(self):
        if hasattr(self, 'character'):
            return "%s: %s" % (self.story_revision, self.character)
        else:
            return "%s: None" % (self.story_revision,)
    ######################################
    # TODO old methods, t.b.c

    _base_field_list = ['character', 'role', 'universe',
                        'group_name', 'group_universe',
                        'is_flashback', 'is_origin', 'is_death', 'notes']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'character': None,
            'role': None,
            'group_name': None,
            'is_flashback': False,
            'is_origin': False,
            'is_death': False,
            'notes': '',
            'universe': None,
            'group_universe': None,
        }

    def show_notes(self):
        from apps.gcd.models.story import character_notes
        return character_notes(self, html=True)

    def _imps_for(self, field_name):
        # imps already come from StoryRevision, since is_changed is True there
        return 0


class CharacterOrderRevision(Revision):
    class Meta:
        app_label = 'oi'
        db_table = 'oi_character_order_revision'

    character_order = models.ForeignKey(CharacterOrder, null=True,
                                        on_delete=models.CASCADE,
                                        related_name='revisions')
    character_revisions = models.ManyToManyField(
      StoryCharacterRevision, through='CharacterThroughOrderRevision')
    story_revision = models.ForeignKey(
      'StoryRevision', on_delete=models.CASCADE,
      related_name='character_order_revisions')
    type = models.ForeignKey(CharacterOrderType,
                             on_delete=models.CASCADE)

    source_name = 'character_order'
    source_class = CharacterOrder

    @property
    def source(self):
        return self.character_order

    @source.setter
    def source(self, value):
        self.character_order = value

    def _pre_save_object(self, changes):
        self.character_order.story = self.story_revision.story

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        self.story_revision = kwargs['story_revision']

    def _post_save_object(self, changes):
        current_orders = {
            current_order.story_character_id: current_order
            for current_order in CharacterThroughOrder.objects.filter(
                order_id=self.character_order_id)
        }
        revision_orders = CharacterThroughOrderRevision.objects.filter(
            order=self).select_related('story_character')
        desired_orders = {}
        for revision_order in revision_orders:
            story_character_id = \
                revision_order.story_character.story_character_id
            if story_character_id is None:
                raise IntegrityError(
                    'Character order revision contains an uncommitted '
                    'story character revision.')
            desired_orders[story_character_id] = revision_order.order_code

        removed_ids = current_orders.keys() - desired_orders.keys()
        if removed_ids:
            CharacterThroughOrder.objects.filter(
                order_id=self.character_order_id,
                story_character_id__in=removed_ids).delete()

        changed_orders = []
        new_orders = []
        for story_character_id, order_code in desired_orders.items():
            if story_character_id in current_orders:
                current_order = current_orders[story_character_id]
                if current_order.order_code != order_code:
                    current_order.order_code = order_code
                    changed_orders.append(current_order)
            else:
                new_orders.append(CharacterThroughOrder(
                    order_id=self.character_order_id,
                    story_character_id=story_character_id,
                    order_code=order_code))

        if changed_orders:
            CharacterThroughOrder.objects.bulk_update(
                changed_orders, ['order_code'])
        if new_orders:
            CharacterThroughOrder.objects.bulk_create(new_orders)

    @property
    def ordered_characters(self):
        return self.character_revisions.order_by(
          'characterthroughorderrevision__order_code')

    def story_characters(self):
        # get existing characters in their order
        order = 0
        character_order_list = []
        for character in self.ordered_characters:
            character_order_list.append((character, order))
            order += 1
        character_order_list.append((None, order))
        order += 1
        # get all characters appearing in the story
        # user order by id, which could reflect creation order
        story_characters = self.story_revision.appearing_characters\
                               .order_by('id')
        # process characters to have civilians after their aliases
        character_list = _order_civilian_after_alias(story_characters)
        ordered_character_ids = set(
            self.character_revisions.values_list('id', flat=True))
        for character in character_list:
            character_id = character[0].id
            # add characters to the list if not already present in the order
            if character_id not in ordered_character_ids:
                character_order_list.append((character[0], order))
                order += 1
                # we do not add civilians if their alias is present, so
                # we ignore character[1] here
        return character_order_list

    def _get_blank_values(self):
        return {
            'story_revision': None,
            'type': None,
        }

    def process_ordered_appearing_characters(self):
        from apps.gcd.models.story import process_ordered_appearing_characters
        self.story = self.story_revision
        return process_ordered_appearing_characters(self)

    def __str__(self):
        return "%s: (order: %s)" % (self.story_revision, self.type)


class CharacterThroughOrderRevision(models.Model):
    class Meta:
        app_label = 'oi'
        db_table = 'oi_character_through_order'
        ordering = ['order_code']

    order = models.ForeignKey(CharacterOrderRevision,
                              on_delete=models.CASCADE)
    story_character = models.ForeignKey(StoryCharacterRevision,
                                        on_delete=models.CASCADE)
    order_code = models.IntegerField(default=0, db_index=True)


class StoryGroupRevision(Revision):
    class Meta:
        db_table = 'oi_story_group_revision'
        ordering = ['group_name__sort_name']

    story_group = models.ForeignKey(StoryGroup, null=True,
                                    on_delete=models.CASCADE,
                                    related_name='revisions')

    group = models.ForeignKey(Group, null=True, blank=True,
                              on_delete=models.CASCADE,
                              related_name='story_group_revisions')
    group_name = models.ForeignKey(GroupNameDetail, null=True,
                                   on_delete=models.CASCADE)
    universe = models.ForeignKey(Universe, null=True, blank=True,
                                 on_delete=models.CASCADE)
    story_revision = models.ForeignKey(
      'StoryRevision', on_delete=models.CASCADE,
      related_name='story_group_revisions')
    notes = models.TextField(blank=True)

    source_name = 'story_group'
    source_class = StoryGroup

    @property
    def source(self):
        return self.story_group

    @source.setter
    def source(self, value):
        self.story_group = value

    def _pre_save_object(self, changes):
        self.story_group.story = self.story_revision.story

    def _do_complete_added_revision(self, story_revision):
        self.story_revision = story_revision

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        self.story_revision = kwargs['story_revision']

    def __str__(self):
        return "%s: %s" % (self.story_revision, self.group)

    ######################################
    # TODO old methods, t.b.c

    _base_field_list = ['group_name', 'universe', 'notes']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'group_name': None,
            'universe': None,
            'notes': '',
        }

    def _imps_for(self, field_name):
        # imps already come from StoryRevision, since is_changed is True there
        return 0


class StoryArcRevision(Revision):
    class Meta:
        db_table = 'oi_story_arc_revision'
        ordering = ['-created', '-id']

    story_arc = models.ForeignKey(StoryArc, on_delete=models.CASCADE,
                                  null=True, related_name='revisions')
    name = models.CharField(max_length=255)
    leading_article = models.BooleanField(default=False)
    disambiguation = models.CharField(
      max_length=255, default='', db_index=True, blank=True,
      help_text='If needed a short phrase for the disambiguation of '
                'story arcs with a similar or identical name.')
    language = models.ForeignKey(Language, on_delete=models.CASCADE)
    year_first_published = models.IntegerField(db_index=True, blank=True,
                                               null=True)
    year_first_published_uncertain = models.BooleanField(default=False)
    description = models.TextField(blank=True)
    notes = models.TextField(blank=True)

    source_name = 'story_arc'
    source_class = StoryArc

    @property
    def source(self):
        return self.story_arc

    @source.setter
    def source(self, value):
        self.story_arc = value

    _base_field_list = ['name', 'leading_article', 'disambiguation',
                        'language', 'year_first_published',
                        'year_first_published_uncertain',
                        'description', 'notes',]

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'name': '',
            'leading_article': False,
            'disambiguation': '',
            'language': None,
            'year_first_published': None,
            'year_first_published_uncertain': False,
            'description': '',
            'notes': '',
        }

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        if fork is False:
            value = self.story_arc.name != self.story_arc.sort_name
            self.leading_article = value

    def _post_assign_fields(self, changes):
        if self.leading_article:
            self.story_arc.sort_name = remove_leading_article(self.name)
        else:
            self.story_arc.sort_name = self.name

    def _start_imp_sum(self):
        self._seen_year_first_published = False

    def _imps_for(self, field_name):
        if field_name in ('year_first_published',
                          'year_first_published_uncertain'):
            if not self._seen_year_first_published:
                self._seen_year_first_published = True
                return 1
        elif field_name in self._field_list():
            return 1
        return 0

    def get_absolute_url(self):
        if self.story_arc is None:
            return "/story_arc/revision/%i/preview" % self.id
        return self.story_arc.get_absolute_url()

    def _queue_name(self):
        return self.__str__()

    def __str__(self):
        return '%s (%s)' % (self.name, self.language.code.upper())


class StoryArcRelationRevision(Revision):
    """
    Relations between story arcs.
    """

    class Meta:
        db_table = 'oi_story_arc_relation_revision'
        ordering = ('to_story_arc', 'relation_type', 'from_story_arc')
        verbose_name_plural = 'Story Arc Relation Revisions'

    story_arc_relation = models.ForeignKey('gcd.StoryArcRelation',
                                           on_delete=models.CASCADE,
                                           null=True,
                                           related_name='revisions')

    to_story_arc = models.ForeignKey('gcd.StoryArc',
                                     on_delete=models.CASCADE,
                                     related_name='to_story_arc_revisions')
    relation_type = models.ForeignKey('gcd.StoryArcRelationType',
                                      on_delete=models.CASCADE,
                                      related_name='revisions')
    from_story_arc = models.ForeignKey('gcd.StoryArc',
                                       on_delete=models.CASCADE,
                                       related_name='from_story_arc_revisions')
    notes = models.TextField(blank=True)

    _base_field_list = ['from_story_arc', 'relation_type', 'to_story_arc',
                        'notes']

    def _field_list(self):
        field_list = self._base_field_list
        return field_list

    def _get_blank_values(self):
        return {
            'from_story_arc': None,
            'to_story_arc': None,
            'relation_type': None,
            'notes': ''
        }

    source_name = 'story_arc_relation'
    source_class = StoryArcRelation

    @property
    def source(self):
        return self.story_arc_relation

    @source.setter
    def source(self, value):
        self.story_arc_relation = value

    def _get_source(self):
        return self.story_arc_relation

    def _get_source_name(self):
        return 'story_arc_relation'

    def _imps_for(self, field_name):
        return 1

    def _pre_delete(self, changes):
        for revision in self.source.revisions.all():
            setattr(revision, 'story_arc_relation_id', None)
            revision.save()
        self.story_arc_relation_id = None

    def __str__(self):
        return '%s >%s< %s' % (str(self.from_story_arc),
                               str(self.relation_type),
                               str(self.to_story_arc)
                               )


def _order_civilian_after_alias(story_characters):
    civilian_identity_cache, has_alias = _build_character_identity_cache(
        story_characters)
    appearances_by_id = {item.id: item for item in story_characters}
    character_list = []
    for character in civilian_identity_cache:
        if has_alias.get(character, False):
            continue
        character_list.append([
            appearances_by_id[character],
            civilian_identity_cache.get(character, []),
        ])
    return character_list


# Data of a sequence that a copy can leave out, because it usually belongs
# to the original only. Credits, feature, characters, universe and type are
# not here: the universe stays, as it does for the characters.
STORY_DETAIL_FIELDS = frozenset({
    'first_line', 'job_number', 'story_arc', 'keywords', 'synopsis',
    'notes', 'reprint_notes'})


class StoryRevision(Revision):
    class Meta:
        db_table = 'oi_story_revision'
        ordering = ['-created', '-id']

    story = models.ForeignKey(Story, on_delete=models.CASCADE, null=True,
                              related_name='revisions')

    title = models.CharField(max_length=255, blank=True)
    title_inferred = models.BooleanField(default=False)
    first_line = models.CharField(max_length=255, blank=True)
    feature = models.CharField(max_length=255, blank=True)
    feature_object = models.ManyToManyField(Feature, blank=True)
    feature_name = models.ManyToManyField(FeatureNameDetail, blank=True)
    feature_logo = models.ManyToManyField(FeatureLogo, blank=True)
    story_arc = models.ManyToManyField(StoryArc, blank=True)
    universe = models.ManyToManyField(Universe, blank=True)
    type = models.ForeignKey(StoryType, on_delete=models.CASCADE)
    sequence_number = models.IntegerField()

    page_count = models.DecimalField(max_digits=10, decimal_places=3,
                                     null=True, blank=True)
    page_count_uncertain = models.BooleanField(default=False)

    script = models.TextField(blank=True)
    pencils = models.TextField(blank=True)
    inks = models.TextField(blank=True)
    colors = models.TextField(blank=True)
    letters = models.TextField(blank=True)
    editing = models.TextField(blank=True)

    no_script = models.BooleanField(default=False)
    no_pencils = models.BooleanField(default=False)
    no_inks = models.BooleanField(default=False)
    no_colors = models.BooleanField(default=False)
    no_letters = models.BooleanField(default=False)
    no_editing = models.BooleanField(default=False)

    job_number = models.CharField(max_length=25, blank=True)
    genre = models.CharField(max_length=255, blank=True)
    characters = models.TextField(blank=True)
    synopsis = models.TextField(blank=True)
    reprint_notes = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    keywords = models.TextField(blank=True, default='')

    issue = models.ForeignKey(Issue, on_delete=models.CASCADE, null=True,
                              related_name='story_revisions')
    date_inferred = models.BooleanField(default=False)

    source_name = 'story'
    source_class = Story

    @property
    def source(self):
        return self.story

    @source.setter
    def source(self, value):
        self.story = value

    @staticmethod
    def credit_prefetches():
        """
        The prefetches of the credits of sequence revisions and of their
        previous revisions, with the rows that comparing and showing a
        credit read, as Issue.shown_stories does for the sequences of an
        issue. The readers walk story_credit_revisions.all() to use them.
        """
        shown = StoryCreditRevision.objects.select_related(
          'creator__creator', 'creator__type', 'credit_type', 'signature')
        compared = shown.select_related('previous_revision__creator',
                                        'previous_revision__credit_type',
                                        'previous_revision__signature')
        return (models.Prefetch('story_credit_revisions', queryset=compared),
                models.Prefetch('previous_revision__story_credit_revisions',
                                queryset=shown))

    @staticmethod
    def many_to_many_prefetches(previous=True):
        """
        The prefetches of the feature names, feature logos, story arcs and
        universes of sequence revisions, and with previous of their previous
        revisions, with the feature, its type and the multiverse that
        comparing and showing them read. A page adds them to the list of the
        sequences it shows; the readers walk their .all() to use them.
        """
        shown = {'feature_name': FeatureNameDetail.objects.select_related(
                   'feature__feature_type'),
                 'feature_logo': FeatureLogo.objects.all(),
                 'story_arc': StoryArc.objects.all(),
                 'universe': Universe.objects.select_related('verse')}
        prefixes = ('', 'previous_revision__') if previous else ('',)
        return tuple(models.Prefetch(prefix + field, queryset=queryset)
                     for prefix in prefixes
                     for field, queryset in shown.items())

    @classmethod
    def _get_stats_category_field_tuples(cls):
        return frozenset({('issue', 'series', 'country',),
                          ('issue', 'series', 'language',)})

    def _pre_delete(self, changes):
        for related_name in ('story_credit_revisions',
                             'story_character_revisions',
                             'story_group_revisions'):
            for revision in getattr(self, related_name).all():
                if revision.added:
                    revision.delete()

    @classmethod
    def copied_revision(cls, story, changeset, issue_revision,
                        copy_credit_info=False,
                        copy_characters=False,
                        omit_story_details=False):
        """
        Given an existing story, create a new revision based on it for a
        new story with the copied data. 'fork' is set to true in such a case.
        With omit_story_details the STORY_DETAIL_FIELDS stay empty. The
        copy of one sequence by copied_revisions.
        """
        return cls.copied_revisions(
          [story], changeset, issue_revision,
          {story.id: {'copy_credit_info': copy_credit_info,
                      'copy_characters': copy_characters,
                      'omit_story_details': omit_story_details}})[0]

    @classmethod
    def copied_revisions(cls, stories, changeset, issue_revision,
                         options=None):
        """
        Create the revisions of new sequences of the issue of issue_revision
        copied from the stories, numbered after the sequences of the change
        in the order of the list, with a number of statements that does not
        grow with the stories or with their items. options maps a story id
        to the options of copied_revision for that story: copy_credit_info,
        copy_characters and omit_story_details, False when missing.

        As one copy per story did: a cover becomes a cover reprint when the
        change has a cover of the issue or an earlier story of the list is
        one; a copy into an issue in another language loses its title,
        first line, letters credits and feature logos, takes the
        translations of its feature names, story arcs, characters and
        groups, and names in its characters text the characters without
        a translation; without copy_characters that text stays empty.

        Returns the new revisions. Raises IntegrityError when fewer new
        sequence revisions are read back than were written, so that the
        transaction of the caller writes nothing.
        """
        stories = list(stories)
        if not stories:
            return []
        chosen = [{'copy_credit_info': False, 'copy_characters': False,
                   'omit_story_details': False,
                   **(options or {}).get(story.id, {})}
                  for story in stories]
        excluded = [STORY_DETAIL_FIELDS if own['omit_story_details']
                    else frozenset() for own in chosen]
        language = issue_revision.series.language
        foreign = {story_id for story_id, language_id
                   in Story.objects.filter(
                     id__in=[story.id for story in stories]).values_list(
                     'id', 'issue__series__language_id')
                   if language_id != language.id}

        revisions = [cls._copied_single_values(story, changeset, exclude)
                     for story, exclude in zip(stories, excluded)]
        cls._copy_keywords(stories, revisions, excluded)
        number = issue_revision.next_sequence_number()
        has_cover = None
        for story, revision, own in zip(stories, revisions, chosen):
            revision.issue_id = issue_revision.issue_id
            revision.sequence_number = number
            number += 1
            if revision.type_id == STORY_TYPES['cover']:
                if has_cover is None:
                    has_cover = changeset.storyrevisions.filter(
                      issue_id=issue_revision.issue_id,
                      type_id=STORY_TYPES['cover'], deleted=False).exists()
                if has_cover:
                    revision.type_id = STORY_TYPES[
                      'cover reprint (on interior page)']
                has_cover = True
            if story.id in foreign:
                if revision.letters:
                    revision.letters = '?'
                revision.title = ''
                revision.title_inferred = False
                revision.first_line = ''
            if not own['copy_characters']:
                revision.characters = ''
        appearances = cls._copied_appearances(stories, revisions, chosen,
                                              foreign, language)

        cls.objects.bulk_create(revisions)
        # MySQL returns no ids from bulk_create: the new sequence numbers
        # are above all others of the issue in the change, so they find
        # the new rows
        new_rows = cls.objects.filter(
          changeset=changeset, issue_id=issue_revision.issue_id,
          sequence_number__in=[revision.sequence_number
                               for revision in revisions])
        ids = dict(new_rows.values_list('sequence_number', 'id'))
        if len(ids) != len(revisions):
            raise IntegrityError(
              'Copied %d sequences, but found %d new sequence revisions.'
              % (len(revisions), len(ids)))
        for revision in revisions:
            revision.pk = ids[revision.sequence_number]

        cls._copy_many_to_many(stories, revisions, excluded, foreign,
                               language)
        cls._copy_credits(stories, revisions, chosen, foreign, changeset)
        for kind, pairs, kwargs in appearances:
            kind.clone_forks(
              [item for item, revision in pairs], changeset,
              object_kwargs=[{'story_revision': revision}
                             for item, revision in pairs], **kwargs)
        cls._copy_biblio_entries(stories, revisions)
        return revisions

    @classmethod
    def _copied_single_values(cls, story, changeset, exclude):
        """
        Return a new revision in memory, not saved, with the stored values
        of the single value fields of the story not in exclude, as clone()
        with fork=True takes them, so no foreign key is read.
        """
        return cls(changeset=changeset,
                   **{field.get_attname(): getattr(story, field.get_attname())
                      for name, field in cls._get_single_value_fields().items()
                      if name not in exclude})

    @classmethod
    def _copy_keywords(cls, stories, revisions, excluded):
        """
        Give each revision in memory the keywords of its story, as
        get_keywords() writes them, unless keywords is in its excluded
        fields; read in one query for all stories.
        """
        kept = [story.id for story, exclude in zip(stories, excluded)
                if 'keywords' not in exclude]
        if not kept:
            return
        names = {story_id: [] for story_id in kept}
        tagged = Story._meta.get_field('keywords').through
        for item in tagged.objects.filter(
              content_type=ContentType.objects.get_for_model(Story),
              object_id__in=kept).select_related('tag').order_by('tag__name'):
            names[item.object_id].append(str(item.tag))
        for story, revision in zip(stories, revisions):
            if story.id in names:
                revision.keywords = '; '.join(names[story.id])

    @classmethod
    def _copied_appearances(cls, stories, revisions, chosen, foreign,
                            language):
        """
        Read the characters and groups of the stories copied with their
        characters, one query per kind for all, and return the calls of
        clone_forks that copy them, as tuples of the revision type, the
        pairs of source and new sequence revision, and the other arguments
        of clone_forks. A copy into another language takes the
        translations, and its characters text gets, in front of its own,
        the names of the characters without one; so this runs before the
        sequence revisions are written.
        """
        story_of = {story.id: revision
                    for story, revision, own in zip(stories, revisions, chosen)
                    if own['copy_characters']}
        if not story_of:
            return []
        appearances = StoryCharacter.objects.filter(
          story_id__in=story_of).exclude(deleted=True).select_related(
          'character__character', 'role').prefetch_related('group',
                                                           'group_name')
        groups = StoryGroup.objects.filter(story_id__in=story_of).exclude(
          deleted=True).select_related('group_name')
        kept = [(item, story_of[item.story_id]) for item in appearances
                if item.story_id not in foreign]
        translated = [item for item in appearances
                      if item.story_id in foreign]
        found = StoryCharacterRevision.translated_names(translated,
                                                        language) \
            if translated else ({}, {})
        moved_groups = {group.group_name.group_id for group in groups
                        if group.story_id in foreign}
        found_groups = Group.translated_names_of(moved_groups, language) \
            if moved_groups else {}
        untranslated = {story_id: [] for story_id in story_of}
        moved, group_names = [], []
        for item in translated:
            names = StoryCharacterRevision.translated_appearance(item, found)
            if names is None:
                untranslated[item.story_id].append(
                  item.character.character.name)
                if item.role:
                    untranslated[item.story_id][-1] += ' (%s)' % \
                      item.role.name
            else:
                moved.append((item, story_of[item.story_id]))
                group_names.append(names)
        for story_id, names in untranslated.items():
            if names:
                revision = story_of[story_id]
                if revision.characters:
                    names.append(revision.characters)
                revision.characters = '; '.join(names)
        copied_groups = []
        for group in groups:
            if group.story_id in foreign:
                translation = found_groups.get(group.group_name.group_id)
                if translation is None:
                    continue
                group.group_name = translation
            copied_groups.append((group, story_of[group.story_id]))
        calls = [(StoryCharacterRevision, kept, {}),
                 (StoryCharacterRevision, moved,
                  {'exclude': {'group', 'group_name'},
                   'group_names': group_names}),
                 (StoryGroupRevision, copied_groups, {})]
        return [call for call in calls if call[1]]

    @classmethod
    def _copy_many_to_many(cls, stories, revisions, excluded, foreign,
                           language):
        """
        Link the saved revisions to the many to many values of their
        stories not in their excluded fields, with one INSERT per field for
        all; into another language without the feature logos, and with the
        translations of the feature names and story arcs, read once for all.
        """
        fields = list(cls._get_multi_value_fields())
        prefetch_related_objects(stories, *fields)
        moved = [story for story in stories if story.id in foreign]
        names = {name.feature_id for story in moved
                 for name in story.feature_name.all()}
        feature_names = Feature.translated_names_of(names, language) \
            if names else {}
        arcs = {arc.id for story in moved for arc in story.story_arc.all()}
        story_arcs = StoryArc.translations_of(arcs, language) \
            if arcs else {}
        for name in fields:
            field = cls._meta.get_field(name)
            through = field.remote_field.through
            own = through._meta.get_field(field.m2m_field_name()).attname
            other = through._meta.get_field(
              field.m2m_reverse_field_name()).attname
            rows = []
            for story, revision, exclude in zip(stories, revisions,
                                                excluded):
                if name in exclude:
                    continue
                values = getattr(story, name).all()
                if story.id in foreign:
                    if name == 'feature_logo':
                        values = []
                    elif name == 'feature_name':
                        values = [feature_names[value.feature_id]
                                  for value in values
                                  if value.feature_id in feature_names]
                    elif name == 'story_arc':
                        values = [story_arcs[value.id] for value in values
                                  if value.id in story_arcs]
                # a name or an arc translates several only once, as add()
                for value_id in dict.fromkeys(value.id for value in values):
                    rows.append(through(**{own: revision.id,
                                           other: value_id}))
            if rows:
                through.objects.bulk_create(rows)

    @classmethod
    def _copy_credits(cls, stories, revisions, chosen, foreign, changeset):
        """
        Copy the credits of the stories to the saved revisions, read in one
        query and written in one INSERT for each choice of copy_credit_info;
        into another language without the letters credits.
        """
        story_of = dict(zip((story.id for story in stories), revisions))
        info_of = {story.id: own['copy_credit_info']
                   for story, own in zip(stories, chosen)}
        credits = StoryCredit.objects.filter(story_id__in=story_of).exclude(
          deleted=True).order_by('id')
        with_info, without_info = [], []
        for credit in credits:
            if credit.story_id in foreign and \
               credit.credit_type_id == CREDIT_TYPES['letters']:
                continue
            (with_info if info_of[credit.story_id] else without_info).append(
              credit)
        for copied, exclude in (
              (with_info, {'is_sourced', 'sourced_by'}),
              (without_info, {'is_credited', 'credited_as', 'is_signed',
                              'signed_as', 'signature', 'is_sourced',
                              'sourced_by', 'credit_name'})):
            if copied:
                StoryCreditRevision.clone_forks(
                  copied, changeset, exclude=exclude,
                  object_kwargs=[{'story_revision': story_of[credit.story_id]}
                                 for credit in copied])

    @classmethod
    def _copy_biblio_entries(cls, stories, revisions):
        """
        Give the saved revisions of the about comics type the fields of the
        bibliographic entries of their stories with _insert_biblio_entries.
        """
        about = {story.id: revision
                 for story, revision in zip(stories, revisions)
                 if revision.type_id == STORY_TYPES['about comics']}
        if about:
            cls._insert_biblio_entries(about)

    @classmethod
    def _insert_biblio_entries(cls, about):
        """
        Write the bibliographic entries of new "about comics" sequence
        revisions, as _post_m2m_add does for one, with one read and one
        INSERT for all: used by the copy of sequences (copied_revisions,
        through _copy_biblio_entries) and by the reservation of an issue
        (clone_forks). about maps the id of each story to its new saved
        revision. Django writes no rows of a child model in bulk, so the
        INSERT goes to the child table directly. Raises
        BiblioEntry.DoesNotExist when a story has no entry.
        """
        fields = sorted(
          BiblioEntryRevision._get_single_value_fields().keys() -
          cls._get_single_value_fields().keys())
        entries = list(BiblioEntry.objects.filter(story_ptr_id__in=about)
                                          .values_list('story_ptr_id',
                                                       *fields))
        if len(entries) < len(about):
            raise BiblioEntry.DoesNotExist(
              'an "about comics" sequence has no bibliographic entry')
        meta = BiblioEntryRevision._meta
        columns = [meta.get_field('storyrevision_ptr').column] + [
          meta.get_field(field).column for field in fields]
        quote = connection.ops.quote_name
        with connection.cursor() as cursor:
            cursor.executemany(
              'INSERT INTO %s (%s) VALUES (%s)' % (
                quote(meta.db_table),
                ', '.join(quote(column) for column in columns),
                ', '.join(['%s'] * len(columns))),
              [(about[entry[0]].id,) + entry[1:] for entry in entries])

    @classmethod
    def clone_revision(cls, story_revision, changeset, issue_revision,
                       copy_credit_info=False,
                       copy_characters=False,
                       omit_story_details=False):
        """
        Given an existing story revision of the changeset, create a new
        revision based on it for a new story with the copied data.
        'fork' is set to true in such a case.
        With omit_story_details the STORY_DETAIL_FIELDS stay empty.
        """
        omitted = STORY_DETAIL_FIELDS if omit_story_details else {'keywords'}
        new_revision = StoryRevision.clone(story_revision, changeset,
                                           fork=True, exclude=omitted)
        new_revision.issue = issue_revision.issue
        new_revision.sequence_number = issue_revision.next_sequence_number()
        new_revision.save()
        credits = story_revision.story_credit_revisions.filter(deleted=False)
        if copy_credit_info:
            exclude = {'is_sourced', 'sourced_by'}
        else:
            exclude = {'is_credited', 'credited_as', 'is_signed', 'signed_as',
                       'signature', 'is_sourced', 'sourced_by', 'credit_name'}
        StoryCreditRevision.clone_forks(credits, changeset, exclude=exclude,
                                        story_revision=new_revision)
        if copy_characters:
            StoryCharacterRevision.clone_forks(
              story_revision.story_character_revisions.filter(deleted=False)
                            .prefetch_related('group', 'group_name'),
              changeset, story_revision=new_revision)
            StoryGroupRevision.clone_forks(
              story_revision.story_group_revisions.filter(deleted=False),
              changeset, story_revision=new_revision)
        else:
            new_revision.characters = ''
            new_revision.save()
        return new_revision

    def _get_major_changes(self, extra_field_tuples=frozenset()):
        # We need to look at issue for index status changes, but it does
        # not otherwise behave like a normal parent field, nor does it
        # fit into any of the other unusual field classifications.
        extras = {('issue',)}

        if extra_field_tuples:
            # extra_field_tuples might be a frozenset, so add to our new
            # set rather than the other way around.
            extras.add(extra_field_tuples)

        return super(StoryRevision, self)._get_major_changes(
            extra_field_tuples=extras)

    def compare_changes(self, compare_revision=None):
        super(StoryRevision, self).compare_changes(
          compare_revision=compare_revision)
        for credit_type in CREDIT_TYPES:
            if not self.deleted and not self.changed[credit_type]:
                # .all() uses the credits prefetched with the sequences
                credits = [credit for credit in
                           self.story_credit_revisions.all()
                           if credit.credit_type_id ==
                           CREDIT_TYPES[credit_type]]
                if not compare_revision:
                    compare_revision = self.previous()
                if not credits and compare_revision and \
                    any(credit.credit_type_id == CREDIT_TYPES[credit_type]
                        and not credit.deleted
                        for credit in
                        compare_revision.story_credit_revisions.all()):
                    self.changed[credit_type] = True
                    self.is_changed = True
                elif credits:
                    if compare_revision == self.previous():
                        for credit in credits:
                            credit.compare_changes()
                            if credit.is_changed:
                                self.changed[credit_type] = True
                                self.is_changed = True
                                break
                    else:
                        # fall back to text comparison since no
                        # credit_revisions correspond
                        from apps.gcd.templatetags.credits import \
                          show_creator_credit
                        self_story = PreviewStory.init(self)
                        self_credit_text = show_creator_credit(self_story,
                                                               credit_type,
                                                               url=False)
                        compare_story = PreviewStory.init(compare_revision)
                        compare_revision_credit_text = show_creator_credit(
                          compare_story, credit_type, url=False)
                        if self_credit_text != compare_revision_credit_text:
                            self.changed[credit_type] = True
                            self.is_changed = True

        if 'characters' not in self.changed or not self.changed['characters']:
            for story_character in self.story_character_revisions.all():
                story_character.compare_changes()
                if story_character.is_changed:
                    self.changed['characters'] = True
                    self.is_changed = True
                    break

        if 'characters' not in self.changed or not self.changed['characters']:
            for story_group in self.story_group_revisions.all():
                story_group.compare_changes()
                if story_group.is_changed:
                    self.changed['characters'] = True
                    self.is_changed = True
                    break

        if 'genre' in self.changed and self.changed['genre'] \
           and self.previous():
            if self.previous().genre.lower() == self.genre.lower():
                self.changed['genre'] = False

        if 'genre' not in self.changed or not self.changed['genre']:
            if 'feature_name' in self.changed and \
              self.changed['feature_name']:
                from apps.oi.templatetags.compare import _compare_string_genre
                if self.previous():
                    previous = _compare_string_genre(self.previous())
                else:
                    previous = ''
                current = _compare_string_genre(self)
                if previous != current:
                    self.changed['genre'] = True

    def _do_complete_added_revision(self, issue):
        """
        Do the necessary processing to complete the fields of a new
        story revision for adding a record before it can be saved.
        """
        self.issue = issue

    def _reset_values(self):
        if self.deleted:
            for related_name in ('story_credit_revisions',
                                 'story_character_revisions',
                                 'story_group_revisions'):
                for revision in getattr(self, related_name).all():
                    for field in revision._get_single_value_fields():
                        setattr(revision, field,
                                getattr(revision.source, field))
                    revision.deleted = True
                    revision.save()
                    for field in revision._get_multi_value_fields():
                        getattr(revision, field).set(
                          getattr(revision.source, field).all())

            # users can edit story revisions before deleting them.
            # ensure that the final deleted revision matches the
            # final state of the story.
            self.title = self.story.title
            self.title_inferred = self.story.title_inferred
            self.first_line = self.first_line
            self.feature = self.story.feature
            self.page_count = self.story.page_count
            self.page_count_uncertain = self.story.page_count_uncertain

            self.script = self.story.script
            self.pencils = self.story.pencils
            self.inks = self.story.inks
            self.colors = self.story.colors
            self.letters = self.story.letters
            self.editing = self.story.editing

            self.no_script = self.story.no_script
            self.no_pencils = self.story.no_pencils
            self.no_inks = self.story.no_inks
            self.no_colors = self.story.no_colors
            self.no_letters = self.story.no_letters
            self.no_editing = self.story.no_editing

            self.notes = self.story.notes
            self.synopsis = self.story.synopsis
            self.characters = self.story.characters
            self.reprint_notes = self.story.reprint_notes
            self.genre = self.story.genre
            self.type = self.story.type
            self.job_number = self.story.job_number
            self.sequence_number = self.story.sequence_number
            self.save()

    @classmethod
    def clone_forks(cls, data_objects, changeset, exclude=frozenset(),
                    **kwargs):
        """
        Create the revisions of existing sequences with Revision.clone_forks
        without fork, for the reservation of an issue
        (IssueRevision._do_create_dependent_revisions), the only caller; a
        copy of a sequence goes through copied_revision and clone_revision.
        It then writes the bibliographic entries of the "about comics"
        sequences with _insert_biblio_entries.
        """
        revisions = super().clone_forks(data_objects, changeset,
                                        exclude=exclude, fork=False,
                                        **kwargs)
        about = {revision.story_id: revision for revision in revisions
                 if revision.type_id == STORY_TYPES['about comics']}
        if about:
            cls._insert_biblio_entries(about)
        return revisions

    def _post_m2m_add(self, fork=False, fork_source=None, exclude=frozenset()):
        # fields of BiblioEntry need to be handled separately
        if self.type.id == STORY_TYPES['about comics']:
            biblio_revision = BiblioEntryRevision(storyrevision_ptr=self)
            # need to copy everything
            biblio_revision.__dict__.update(self.__dict__)
            source_story = biblio_revision.source
            if fork is True:
                source_story = fork_source
            # copy single value fields which are specific to biblio_entry
            keys = biblio_revision._get_single_value_fields().keys()
            subtract_keys = biblio_revision.storyrevision_ptr\
                                           ._get_single_value_fields().keys()
            for field in keys - subtract_keys:
                if hasattr(source_story, "biblioentry"):
                    value = getattr(source_story.biblioentry, field)
                else:
                    value = getattr(source_story.biblioentryrevision, field)
                setattr(biblio_revision, field, value)
            biblio_revision.save()

    def _handle_dependents(self, changes):
        # fields of BiblioEntry need to be handled separately
        if self.type.id == STORY_TYPES['about comics']:
            if not hasattr(self.source, 'biblioentry'):
                biblio_entry = BiblioEntry(story_ptr=self.source)
                biblio_entry.__dict__.update(self.source.__dict__)
                biblio_entry.save()
                self.biblioentryrevision.save()
            self.biblioentryrevision._copy_fields_to(
              self.biblioentryrevision.source.biblioentry)
            self.biblioentryrevision.source.biblioentry.save()
        elif hasattr(self.source, 'biblioentry'):
            # former BiblioEntry, delete add-on type
            super(GcdData, self.biblioentryrevision.source.biblioentry)\
                  .delete(keep_parents=True)

        # While committing an issue is a prerequisite for the story,
        # accounting for index status changes is dependent upon the
        # story commit.
        issues = [] if self.added else [changes['old issue']]
        if changes['issue changed'] and not self.deleted:
            issues.append(changes['new issue'])

        # import pytest
        for issue in issues:
            delta = issue.set_indexed_status()
            if delta:
                if self.edited:
                    assert issue.series.country is not None
                    assert issue.series.language is not None
                CountStats.objects.update_all_counts(
                    {'issue indexes': delta},
                    country=issue.series.country,
                    language=issue.series.language)
            # this is done for every story, but does not result in double
            # entries in RecentIndexedIssue, check is in update_recents
            #
            # maybe can be done using changes[] on the changeset level ?
            if issue.is_indexed and not issue.variant_of:
                RecentIndexedIssue.objects.update_recents(issue)

    def extra_forms(self, request):
        from apps.oi.forms.story import StoryRevisionFormSet, \
                                        StoryCharacterRevisionFormSet, \
                                        StoryGroupRevisionFormSet
        credits_formset = StoryRevisionFormSet(
          request.POST or None,
          instance=self,
          queryset=self.story_credit_revisions.filter(deleted=False))

        story_characters = self.story_character_revisions.filter(deleted=False)
        character_list = _order_civilian_after_alias(story_characters)
        order = 0
        # Create a dict to store order by character id
        order_map = {}
        for character in character_list:
            order_map[character[0].id] = order
            order += 1
            if character[1]:
                for ci in character[1]:
                    order_map[ci.id] = order
                    order += 1
        story_characters.order_map = order_map

        characters_formset = StoryCharacterRevisionFormSet(
          request.POST or None,
          instance=self,
          queryset=story_characters)

        groups_formset = StoryGroupRevisionFormSet(
          request.POST or None,
          instance=self,
          queryset=self.story_group_revisions.filter(deleted=False))
        return {'credits_formset': credits_formset,
                'characters_formset': characters_formset,
                'groups_formset': groups_formset}

    def edit_scans(self):
        """
        Show the statement of ownership scan of the issue above the form of
        a statement of ownership sequence.
        """
        if self.type_id == STORY_TYPES['soo'] and self.issue:
            image = self.issue.soo_image
            if image:
                return [('Statement of Ownership Scan', image)]
        return []

    @classmethod
    def extra_forms_errors(cls, request, form, extra_forms):
        credits_formset = extra_forms['credits_formset']
        if not credits_formset.is_valid() and request.user.indexer.use_tabs:
            form.add_error(None, "Changes needed on the Creators tab.")

        characters_formset = extra_forms['characters_formset']
        if not characters_formset.is_valid() and request.user.indexer.use_tabs:
            form.add_error(None, "Changes needed on the Characters tab.")

        groups_formset = extra_forms['groups_formset']
        if not groups_formset.is_valid() and request.user.indexer.use_tabs:
            form.add_error(None, "Changes needed on the Characters tab.")

    def process_extra_forms(self, extra_forms):
        credits_formset = extra_forms['credits_formset']
        # TODO use _process_formset, but need to handle additional logic
        for credit_form in credits_formset:
            if credit_form.is_valid() and credit_form.cleaned_data \
               and credit_form not in credits_formset.deleted_forms:
                cd = credit_form.cleaned_data
                if 'id' in cd and cd['id']:
                    credit_revision = credit_form.save()
                else:
                    credit_revision = credit_form.save(commit=False)
                    credit_revision.save_added_revision(
                      changeset=self.changeset, story_revision=self)
                if credit_revision.credit_type.id in [7, 8, 9, 10, 11,
                                                      12, 13, 14]:
                    if credit_revision.credit_type.id == 9:
                        credit_revision.credit_name = 'painting'
                    credit_revision.credit_type = CreditType.objects.get(id=2)
                    credit_revision.save()
                    credit_revision.id = None
                    credit_revision.previous_revision = None
                    credit_revision.source = None
                    credit_revision.credit_type = CreditType.objects.get(id=3)
                    credit_revision.save()
                    if cd['credit_type'].id in [8, 9, 11, 13]:
                        credit_revision.id = None
                        credit_revision.previous_revision = None
                        credit_revision.source = None
                        credit_revision.credit_type = CreditType.objects.get(
                          id=4)
                        credit_revision.save()
                    if cd['credit_type'].id in [10, 11, 12, 13]:
                        credit_revision.id = None
                        credit_revision.previous_revision = None
                        credit_revision.source = None
                        credit_revision.credit_type = CreditType.objects.get(
                          id=1)
                        credit_revision.save()
                    if cd['credit_type'].id in [12, 13, 14]:
                        credit_revision.id = None
                        credit_revision.previous_revision = None
                        credit_revision.source = None
                        credit_revision.credit_type = \
                            CreditType.objects.get(id=5)
                        credit_revision.save()
            elif (not credit_form.is_valid() and
                  credit_form not in credits_formset.deleted_forms):
                raise ValueError
        removed_credits = credits_formset.deleted_forms
        if removed_credits:
            _removed_related_objects(removed_credits, 'story_credit')
        characters_formset = extra_forms['characters_formset']
        # TODO use _process_formset, but need to handle additional logic
        for character_form in characters_formset:
            if character_form.is_valid() and character_form.cleaned_data \
               and character_form not in characters_formset.deleted_forms:
                cd = character_form.cleaned_data
                if 'id' in cd and cd['id']:
                    character_revision = character_form.save()
                else:
                    character_revision = character_form.save(commit=False)
                    character_revision.save_added_revision(
                      changeset=self.changeset, story_revision=self)
                    character_form.save_m2m()
                # Change this, if we ever edit character appearances elsewhere
                if character_revision.group_name.exists() and \
                   character_revision.universe and not \
                   character_revision.group_universe:
                    character_revision.group_universe = \
                      character_revision.universe
                    character_revision.save()
            elif (not character_form.is_valid() and
                  character_form not in characters_formset.deleted_forms):
                raise ValueError
        removed_characters = characters_formset.deleted_forms
        if removed_characters:
            _removed_related_objects(removed_characters, 'story_character')
        groups_formset = extra_forms['groups_formset']
        _process_formset(self, groups_formset, revision_type='story_revision')
        removed_groups = groups_formset.deleted_forms
        if removed_groups:
            _removed_related_objects(removed_groups, 'story_group')

    def post_form_save(self):
        if self.feature_logo.count():
            # stories for variants in variant-add next to issue have issue
            if self.issue:
                language = self.issue.series.language
            else:
                language = self.my_issue_revision.\
                                other_issue_revision.series.language
            for feature_logo in self.feature_logo.all():
                if feature_logo.feature_name.get(
                   feature__language=language) not in self.feature_name.all():
                    self.feature_name.add(feature_logo.feature_name.
                                          get(feature__language=language))
        if self.story_character_revisions.count():
            for story_character in self.story_character_revisions.all():
                # no processing for deleted appearances
                if story_character.deleted:
                    continue
                # make sure groups with the group universe exist for each
                # character appearance that has a group
                if story_character.group_name.count():
                    for group_name in story_character.group_name.all():
                        story_group = self.story_group_revisions.filter(
                          group_name=group_name,
                          universe=story_character.group_universe,
                          deleted=False)
                        if not story_group.exists():
                            story_group = StoryGroupRevision.objects.create(
                              group_name=group_name,
                              universe=story_character.group_universe,
                              story_revision=self,
                              changeset=self.changeset)
                # Check if a superhero has a unique civilian identity.
                if story_character.character.character.to_related_character\
                                  .filter(relation_type__id=2).count() == 1:
                    # Check if a superhero has a civilian identity entered.
                    # If not, add the official name of the civilian identity
                    character_identity = story_character.character.character\
                      .to_related_character.filter(relation_type__id=2).get()\
                      .to_character
                    if not self.story_character_revisions\
                               .filter(
                                 universe=story_character.universe,
                                 character__character=character_identity)\
                               .exists():
                        # civilian identities are not in a superhero group, so
                        # we don't need to copy this data via adds
                        # need to reset some fields not to be copied
                        story_character.pk = None
                        story_character._state.adding = True
                        story_character.previous_revision_id = None
                        story_character.source = None
                        story_character.character = character_identity\
                                       .character_names.get(
                                         is_official_name=True)
                        story_character.group_universe = None
                        story_character.notes = ''
                        story_character.save()
            # check for extra groups with same universe added
            for story_group in self.story_group_revisions\
                                   .filter(deleted=False,
                                           notes='',
                                           story_group_id=None):
                other_group_rev = self.story_group_revisions.filter(
                  group_name=story_group.group_name,
                  universe=story_group.universe,
                  deleted=False)\
                  .exclude(id=story_group.id)
                if other_group_rev.exists():
                    story_group.delete()

    def old_credits(self):
        for credit_type in ('script', 'pencils', 'inks', 'colors', 'letters',
                            'editing'):
            credit = getattr(self, credit_type)
            if credit:
                for s in credit.split(";"):
                    stripped = s.strip()
                    if not stripped.startswith('?') \
                       and stripped not in ['various', 'typeset', 'gesetzt',
                                            'tryckstil', 'formatadas',
                                            'typographie', 'Maschinenschrift',
                                            'composición tipográfica',
                                            'dattiloscritto']:
                        return True
        return False

    def migrate_credits(self):
        for credit_type in ('script', 'pencils', 'inks', 'colors', 'letters',
                            'editing'):
            if getattr(self, credit_type) and \
              getattr(self, credit_type) != '?':
                credits = getattr(self, credit_type).strip(';')
                credits = credits.split(';')
                old_credits = ''
                for credit in credits:
                    credit = credit.strip()
                    if not credit:
                        continue
                    if credit in ['Typeset', 'Computer']:
                        credit = 'typeset'
                    save_credit = credit
                    credit = credit.replace('  ', ' ')
                    if credit[-1] == '?':
                        credit = credit[:-1]
                        uncertain = True
                    else:
                        uncertain = False
                    is_credited = False
                    credited_as = ''
                    signed_as = ''
                    is_signed = False
                    ghost_possible = False
                    if credit.find('(') > 1:
                        note = credit[credit.find('(')+1:].strip()
                        end_note = note.find(')')
                        remainder_note = note[end_note+1:].strip()
                        note = note[:end_note].strip()
                        with_note = credit
                        credit = credit[:credit.find('(')-1].strip()
                        if credit[-1] == '?':
                            credit = credit[:-1].strip()
                            uncertain = True
                        if note in ['credited', 'kreditert']:
                            is_credited = True
                            credited_as, note = _read_as_name(remainder_note)
                        elif (note.startswith('credited as ')
                              and end_note != -1
                              and '(' not in note):
                            # "(credited as X)" is how the site shows a credit
                            is_credited = True
                            credited_as = note[len('credited as '):].strip()
                            note = remainder_note
                        elif note in ['signed', 'signert', 'signiert']:
                            is_signed = True
                            # a name in [as ...] before the note is the
                            # signature, a second one stays in the text
                            if '[' in credit:
                                note = remainder_note
                            else:
                                signed_as, note = _read_as_name(remainder_note)
                        elif (note.startswith('signed as ')
                              and end_note != -1
                              and '(' not in note
                              and '[' not in credit):
                            # "(signed as X)" is how the site shows a
                            # signature; a name in [as ...] would replace X
                            is_signed = True
                            signed_as = note[len('signed as '):].strip()
                            note = remainder_note
                        elif note == 'painted':
                            note = 'painting'
                        elif (note == 'signed, credited' or
                              note == 'credited, signed'):
                            is_signed = True
                            is_credited = True
                            note = ''
                        elif (note == 'signed, painted' or
                              note == 'painted, signed'):
                            is_signed = True
                            note = 'painting'
                        else:
                            note = with_note[with_note.find('('):].strip()
                    else:
                        note = ''
                    if credit.find('[') > 1:
                        value = credit[credit.find('[')+1:]
                        value = value[value.find(' ')+1:]
                        value = value.strip().strip(']')
                        if is_signed:
                            signed_as = value
                            credit = credit[:credit.find('[')-1]
                        else:
                            credit = value
                            ghost_possible = True

                    creator = CreatorNameDetail.objects.filter(name=credit,
                                                               deleted=False)
                    if not ghost_possible:
                        # exclude ghost names
                        creator = creator.exclude(type=12)

                    if creator.count() == 1:
                        creator = creator.get()
                        # disallow crediting a creator before their birth year
                        if self.issue and self.issue.key_date[:4].isnumeric():
                            issue_year = self.issue.key_date[:4]
                        else:
                            issue_year = None
                        if creator.creator.birth_date.year and issue_year and \
                           creator.creator.birth_date.year.isnumeric() and \
                           int(creator.creator.birth_date.year) > \
                           int(issue_year):
                            creator = None
                    else:
                        creator = None
                    if creator:
                        if uncertain and not creator.is_official_name:
                            if creator.in_script == creator.creator\
                               .active_names().get(is_official_name=True)\
                               .in_script:
                                creator = creator.creator.active_names().get(
                                                  is_official_name=True)
                        if note and note[0] == '(' and note[-1] == ')':
                            note = note[1:-1]
                        if credited_as == creator.name:
                            # the credit form refuses the creator name here
                            credited_as = ''
                        credit_revision = StoryCreditRevision(
                          changeset=self.changeset,
                          story_revision_id=self.id,
                          creator=creator,
                          credit_type_id=CREDIT_TYPES[credit_type],
                          is_credited=is_credited,
                          credited_as=credited_as,
                          is_signed=is_signed,
                          signed_as=signed_as,
                          uncertain=uncertain,
                          credit_name=note)
                        credit_revision.save()
                    else:
                        if old_credits:
                            old_credits += '; ' + save_credit
                        else:
                            old_credits = save_credit
                setattr(self, credit_type, old_credits)
                self.save()

    def migrate_single_feature(self, feature):
        from apps.select.views import FeatureNameAutocomplete
        if self.issue:
            series = self.issue.series
        else:
            series = self.changeset.issuerevisions.get(issue=None).series
        self.forwarded = {'language_code': series.language.code,
                          'type': self.type_id}
        self.q = feature
        feature_name = FeatureNameAutocomplete.get_queryset(
          self, interactive=False)
        if feature_name.count() > 1:
            feature_name = feature_name.filter(name=feature)
        if feature_name.count() == 1:
            self.feature_name.add(feature_name.get())
            return True
        if feature_name.count() == 0:
            self.forwarded = {'type': self.type_id}
            feature_name = FeatureNameAutocomplete.get_queryset(
              self, interactive=False)
            if feature_name.count() == 1:
                feature_other_language = feature_name.get().feature
                translation = feature_other_language.translation_in(
                  series.language)
                if translation is not None:
                    self.feature_name.add(translation.official_name())
                    return True
        return False

    def migrate_feature(self):
        if self.feature:
            features = self.feature.split(';')
            old_features = ''
            for feature in features:
                feature = feature.strip()
                save_feature = feature
                feature = feature.replace('  ', ' ')
                migrated = self.migrate_single_feature(feature)
                if not migrated and feature.find('[') > 1:
                    feature = feature[:feature.find('[')]
                    feature = feature.strip()
                    migrated = self.migrate_single_feature(feature)
                if not migrated:
                    if old_features:
                        old_features += '; ' + save_feature
                    else:
                        old_features = save_feature
            setattr(self, 'feature', old_features)
            self.save()

    def deletable(self):
        if self.changeset.reprintrevisions \
                         .filter(origin=self.story).count() \
                or self.changeset.reprintrevisions \
                                 .filter(target=self.story).count() \
                or (self.story and self.story.has_reprints(notes=False)):
            return False
        else:
            return True

    def toggle_deleted(self):
        """
        Mark this revision as deleted, meaning that instead of copying it
        back to the display table, the display table entry will be removed
        when the revision is committed.
        """
        self.deleted = not self.deleted
        for related_name in ('story_credit_revisions',
                             'story_character_revisions',
                             'story_group_revisions'):
            for revision in getattr(self, related_name).all():
                revision.deleted = self.deleted
                revision.save()
        self.save()

    def get_absolute_url(self):
        if self.story is None:
            return "/issue/revision/%i/preview/#%i" % (
                self.my_issue_revision.id, self.id)
        return self.story.get_absolute_url()

    def has_feature(self):
        """
        feature_logo entry automatically results in corresponding
        feature_name entry, therefore no check needed
        """
        return self.feature or self.feature_name.count()

    @property
    def appearing_characters(self):
        return self.story_character_revisions.exclude(deleted=True)

    @property
    def active_characters(self):
        return self.story_character_revisions.exclude(deleted=True)

    @property
    def active_groups(self):
        return self.story_group_revisions.exclude(deleted=True)

    def show_characters(self, url=True, css_style=True, compare=False):
        return show_characters(self, url=url, css_style=css_style,
                               compare=compare)

    def show_feature(self):
        return show_feature(self)

    def show_feature_as_text(self):
        return show_feature_as_text(self)

    def show_title(self, use_first_line=False):
        return show_title(self, use_first_line)

    def edit_heading(self):
        """
        Name the sequence above the tabs of its edit form, which do not
        show its number and title together.
        """
        return 'Sequence %s: %s' % (self.sequence_number, self.show_title())

    def __str__(self):
        """
        Re-implement locally instead of using self.story because it may change.
        """
        from apps.gcd.templatetags.display import show_story_short
        return show_story_short(self, no_number=True, markup=False)

    ######################################
    # TODO old methods, t.b.c.

    @property
    def my_issue_revision(self):
        # For a variant-add (inside an existing issue changeset or on its own)
        # we get the issue revision of the variant via None for self.issue.
        if not hasattr(self, '_saved_my_issue_revision'):
            self._saved_my_issue_revision = \
                self.changeset.issuerevisions.filter(issue=self.issue)[0]
        return self._saved_my_issue_revision

    @property
    def language(self):
        """
        The language of the series of this sequence.

        The sequence of a variant that is not approved yet has no issue, so
        the series comes from the issue revision of the variant.
        """
        issue = self.issue or self.my_issue_revision
        return issue.series.language

    def moveable(self):
        """
        A story revision is moveable
        a) if it is not currently attached to an issue and is a revision of a
           previously existing story. Therefore it is a story which was moved
           to the version issue, this way it can be moved back.
        b) an issue version of mine in this changeset has no story attached and
           it is a cover sequence. Therefore one cover sequence can be moved
           from the base to the version issue.

        These conditions work for our current only case of a story move: i.e.
        issue versions.
        """
        if self.changeset.change_type == CTYPES['variant_add'] or \
           self.changeset.change_type == CTYPES['two_issues']:
            if self.issue is None:
                if self.story is None:
                    return False
                return True

            if self.deleted:
                return False

            if self.my_issue_revision.other_issue_revision.variant_of \
               is not None:
                # variants can only have one sequence, and it needs to be cover
                if self.changeset.storyrevisions \
                                 .exclude(issue=self.issue).count() \
                        or self.type != StoryType.objects.get(name='Cover'):
                    return False
                else:
                    return True
            return True
        else:
            return False

    def _field_list(self):
        fields = get_story_field_list()
        if self.previous() and (self.previous().issue_id != self.issue_id):
            fields = ['issue'] + fields
        return fields

    def _get_blank_values(self):
        return {
            'title': '',
            'title_inferred': False,
            'first_line': '',
            'feature': '',
            'feature_object': None,
            'feature_name': None,
            'feature_logo': None,
            'story_arc': None,
            'page_count': None,
            'page_count_uncertain': False,
            'script': '',
            'pencils': '',
            'inks': '',
            'colors': '',
            'letters': '',
            'editing': '',
            'no_script': False,
            'no_pencils': False,
            'no_inks': False,
            'no_colors': False,
            'no_letters': False,
            'no_editing': True,
            'notes': '',
            'keywords': '',
            'synopsis': '',
            'universe': None,
            'characters': '',
            'reprint_notes': '',
            'genre': '',
            'type': None,
            'job_number': '',
            'sequence_number': None,
            'issue': None,
        }

    def calculate_imps(self):
        imps = super(StoryRevision, self).calculate_imps()
        if hasattr(self, 'biblioentryrevision'):
            imps += self.biblioentryrevision.calculate_imps()
        return imps

    def _start_imp_sum(self):
        self._seen_script = False
        self._seen_pencils = False
        self._seen_inks = False
        self._seen_colors = False
        self._seen_letters = False
        self._seen_editing = False
        self._seen_page_count = False
        self._seen_title = False
        self._seen_feature = False

    def _imps_for(self, field_name):
        if field_name in ('first_line', 'type', 'universe', 'story_arc',
                          'characters', 'synopsis', 'job_number',
                          'reprint_notes', 'notes', 'keywords', 'issue'):
            return 1
        if field_name == 'genre':
            if not self.story:
                return 1
            if self.story.genre.find(';') > 0:
                old_genre = self.story.genre.lower().split("; ")
                old_genre.sort()
                old_genre = "; ".join(old_genre)
            else:
                old_genre = self.story.genre.lower()
            if self.genre.lower() != old_genre:
                return 1
            else:
                return 0

        if not self._seen_feature and field_name in ('feature',
                                                     'feature_name',
                                                     'feature_logo'):
            self._seen_feature = True
            return 1

        if not self._seen_title and field_name in ('title', 'title_inferred'):
            self._seen_title = True
            return 1

        if not self._seen_page_count and \
           field_name in ('page_count', 'page_count_uncertain'):
            self._seen_page_count = True
            if field_name == 'page_count':
                return 1

            # checking the 'uncertain' box  without also at least guessing
            # the page count itself doesn't count as IMP-worthy information.
            if field_name == 'page_count_uncertain' and \
               self.page_count is not None:
                return 1

        for name in ('script', 'pencils', 'inks', 'colors',
                     'letters', 'editing'):
            attr = '_seen_%s' % name
            no_name = 'no_%s' % name
            if not getattr(self, attr) and field_name in (name, no_name):
                setattr(self, attr, True)

                # Just putting in a question mark isn't worth an IMP,
                # replacing a value with it is.
                # Note that the input data is already whitespace-stripped.
                # Changed StoryCredits give also positive is_changed and
                # therefore corresponding IMP here.
                if field_name == name and getattr(self, field_name) == '?':
                    previous = self.previous()
                    if not self.story_credit_revisions.exists() and \
                       not (previous and
                            getattr(previous, field_name) not in ('', '?')):
                        return 0
                return 1
        return 0

    # we need two checks if relevant reprint revisions exist:
    # 1) revisions which are active and link self.story with a story/issue
    #    in the current direction under consideration
    # 2) existing reprints which are locked and which link self.story
    #    with a story/issue in the current direction under consideration
    # if this is the case we return reprintrevisions and not reprint links
    # returned reprint links are three cases:
    # a) revisions in the current changeset which link self.story with a
    #    story/issue in the current direction under consideration
    # b) newly added and active revisions in other changesets
    #    we do not need .exclude(changeset__id=self.changeset_id)\ the new
    #    ones from the current changeset we want anyway
    # c) for the current corresponding reprint links the latest revisions
    #    which are not in the current changeset, the latest can be fetched
    #    via next_revision=None, that way we get either approved or
    #    active ones

    # for newly added stories it is easy, just show reprintrevision which
    # point to the new story in the right ways

    def old_revisions_base(self):
        revs = ReprintRevision.objects \
                              .exclude(changeset__id=self.changeset_id)\
                              .exclude(changeset__state=states.DISCARDED)
        return revs

    def from_reprints_oi(self, preview=False):
        if self.story is None:
            return self.target_reprint_revisions\
                       .filter(changeset__id=self.changeset_id)
        from_reprints = self.story.from_reprints.all()
        from_reprints_ids = from_reprints.values_list('id', flat=True)
        if self.story.target_reprint_revisions.active_set().count() \
                or RevisionLock.objects.filter(
                  changeset=self.changeset,
                  object_id__in=from_reprints_ids).exists():
            # reprint revisions of the story that are currently in
            # active changesets
            new_revisions = self.story.target_reprint_revisions.active_set()
            if preview:
                # new reprint revisions of story that are in other active
                # changesets are not shown in preview, neither are deleted ones
                new_revisions = new_revisions.exclude(deleted=True)\
                                .filter(changeset__id=self.changeset_id)

            new_revisions_ids = new_revisions.values_list('id', flat=True)
            if not preview:
                # reprint revisions of story that represent current state,
                # but which are not edited in this changeset,
                old_revisions = self.story.target_reprint_revisions\
                        .filter(next_revision=None)\
                        .exclude(changeset__id=self.changeset_id)\
                        .exclude(changeset__state=states.DISCARDED) \
                        .exclude(deleted=True)
                # reprint revisions of story that are edited in
                # other active changesets
                next_revisions_ids = self.story.target_reprint_revisions\
                    .exclude(next_revision=None)\
                    .exclude(next_revision__changeset__id=self.changeset_id)\
                    .filter(next_revision__changeset__state__in=states.ACTIVE)\
                    .values_list('next_revision__id', flat=True)
            else:
                # revisions of story that are not currently not being edited
                old_revisions = self.story.target_reprint_revisions\
                        .filter(next_revision=None,
                                changeset__state=states.APPROVED) \
                        .exclude(deleted=True)
                next_revisions_ids = []
            old_revisions_ids = old_revisions.values_list('id', flat=True)
            # a sequence moved into an existing issue in this changeset is
            # linked by target_revision only (target=None), see
            # move_story_revision
            moved_revisions = self.target_reprint_revisions.active_set()\
                                  .filter(changeset__id=self.changeset_id)
            if preview:
                moved_revisions = moved_revisions.exclude(deleted=True)
            revisions_ids = set(new_revisions_ids) | set(old_revisions_ids) | \
                set(next_revisions_ids) | \
                set(moved_revisions.values_list('id', flat=True))
            return ReprintRevision.objects.filter(id__in=revisions_ids)
        else:
            return from_reprints

    @property
    def from_all_reprints(self):
        return self.from_reprints_oi(preview=True)

    def from_story_reprints_oi(self, preview=False):
        return self.from_reprints_oi(preview=preview).exclude(origin=None)

    @property
    def from_story_reprints(self):
        return self.from_reprints_oi(preview=True)

    def from_issue_reprints_oi(self, preview=False):
        return self.from_reprints_oi(preview=preview).filter(origin=None)

    @property
    def from_issue_reprints(self):
        return self.from_issue_reprints_oi(preview=True)

    def to_reprints_oi(self, preview=False):
        if self.story is None:
            return self.origin_reprint_revisions\
                       .filter(changeset__id=self.changeset_id)
        to_reprints = self.story.to_reprints.all()
        to_reprints_ids = to_reprints.values_list('id', flat=True)
        if self.story.origin_reprint_revisions.active_set().count() \
                or RevisionLock.objects.filter(
                  changeset=self.changeset,
                  object_id__in=to_reprints_ids).exists():
            # reprint revisions of the story that are currently in
            # active changesets
            new_revisions = self.story.origin_reprint_revisions.active_set()
            if preview:
                # new reprint revisions of story that are in other active
                # changesets are not shown in preview, neither are deleted ones
                new_revisions = new_revisions.exclude(deleted=True)\
                                .filter(changeset__id=self.changeset_id)

            new_revisions_ids = new_revisions.values_list('id', flat=True)

            if not preview:
                # reprint revisions of story that represent current state,
                # but which are not edited in this changeset,
                old_revisions = self.story.origin_reprint_revisions\
                        .filter(next_revision=None)\
                        .exclude(changeset__id=self.changeset_id)\
                        .exclude(changeset__state=states.DISCARDED) \
                        .exclude(deleted=True)
                # reprint revisions of story that are edited in
                # other active changesets
                next_revisions_ids = self.story.origin_reprint_revisions\
                    .exclude(next_revision=None)\
                    .exclude(next_revision__changeset__id=self.changeset_id)\
                    .filter(next_revision__changeset__state__in=states.ACTIVE)\
                    .values_list('next_revision__id', flat=True)
            else:
                # revisions of story that are not currently not being edited
                old_revisions = self.story.origin_reprint_revisions\
                        .filter(next_revision=None,
                                changeset__state=states.APPROVED) \
                        .exclude(deleted=True)
                next_revisions_ids = []
            old_revisions_ids = old_revisions.values_list('id', flat=True)
            # a sequence moved into an existing issue in this changeset is
            # linked by origin_revision only (origin=None), see
            # move_story_revision
            moved_revisions = self.origin_reprint_revisions.active_set()\
                                  .filter(changeset__id=self.changeset_id)
            if preview:
                moved_revisions = moved_revisions.exclude(deleted=True)
            revisions_ids = set(new_revisions_ids) | set(old_revisions_ids) | \
                set(next_revisions_ids) | \
                set(moved_revisions.values_list('id', flat=True))
            return ReprintRevision.objects.filter(id__in=revisions_ids)
        else:
            return to_reprints

    @property
    def to_all_reprints(self):
        return self.to_reprints_oi(preview=True)

    def to_story_reprints_oi(self, preview=False):
        return self.to_reprints_oi(preview=preview).exclude(target=None)

    @property
    def to_story_reprints(self):
        return self.to_story_reprints_oi(preview=True)

    def to_issue_reprints_oi(self, preview=False):
        return self.to_reprints_oi(preview=preview).filter(target=None)

    @property
    def to_issue_reprints(self):
        return self.to_issue_reprints_oi(preview=True)

    def has_reprint_revisions(self):
        if self.story is None:
            if self.target_reprint_revisions\
                   .filter(changeset__id=self.changeset_id).count():
                return True
            elif self.origin_reprint_revisions\
                     .filter(changeset__id=self.changeset_id).count():
                return True
            else:
                return False
        if self.story.target_reprint_revisions\
               .filter(changeset__id=self.changeset_id).count():
            return True
        if self.story.origin_reprint_revisions\
               .filter(changeset__id=self.changeset_id).count():
            return True
        if self.story.to_reprints\
               .filter(revisions__changeset=self.changeset)\
               .count():
            return True
        if self.story.from_reprints\
               .filter(revisions__changeset=self.changeset)\
               .count():
            return True
        return False


class PreviewStory(Story):
    class Meta:
        proxy = True

    @classmethod
    def init(cls, story_revision):
        preview_story = PreviewStory()
        story_revision._copy_fields_to(preview_story)
        preview_story.keywords = story_revision.keywords
        preview_story.revision = story_revision
        preview_story.id = story_revision.id
        return preview_story

    @staticmethod
    def prepare_reprints(stories):
        """Batch direct published reprints for simple sequences in a Preview."""
        by_source = {}
        for story in stories:
            if isinstance(story, PreviewStory) and story.revision.story_id:
                by_source.setdefault(story.revision.story_id, []).append(story)
        candidates = {pk: rows[0] for pk, rows in by_source.items()
                      if len(rows) == 1 and rows[0].revision.issue_id}

        # Bound each query's IN lists on large issues.
        source_ids = list(candidates)
        for offset in range(0, len(source_ids), 250):
            batch = {pk: candidates[pk] for pk in source_ids[offset:offset + 250]}
            PreviewStory._prepare_reprint_batch(batch)

    @staticmethod
    def _prepare_reprint_batch(batch):
        source_issues = dict(Story.objects.filter(pk__in=batch, deleted=False)
                             .values_list('pk', 'issue_id'))
        batch = {pk: story for pk, story in batch.items()
                 if source_issues.get(pk) == story.revision.issue_id}
        by_revision = {story.revision.pk: pk for pk, story in batch.items()}

        # Active revisions in any changeset can affect Preview. Retain the
        # legacy path for those, including links to a moved sequence revision.
        active = ReprintRevision.objects.active_set().filter(
            models.Q(origin_id__in=batch) | models.Q(target_id__in=batch)
            | models.Q(origin_revision_id__in=by_revision)
            | models.Q(target_revision_id__in=by_revision)
        ).order_by().values_list(
            'origin_id', 'target_id', 'origin_revision_id', 'target_revision_id')
        for origin, target, origin_revision, target_revision in active:
            for pk in (origin, target, by_revision.get(origin_revision),
                       by_revision.get(target_revision)):
                batch.pop(pk, None)
        if not batch:
            return

        incoming = {}
        outgoing = {}
        for rows, source, other in ((incoming, 'target', 'origin'),
                                    (outgoing, 'origin', 'target')):
            edges = Reprint.objects.filter(**{source + '_id__in': batch})
            edges = edges.select_related(
                other, other + '_issue__series__publisher',
                other + '_issue__series__country')
            for edge in edges:
                rows.setdefault(getattr(edge, source + '_id'), []).append(edge)

        # Multiple links in one direction retain the original ordering and
        # grouping, including any ties in the database sort keys.
        simple = {pk: story for pk, story in batch.items()
                  if len(incoming.get(pk, ())) <= 1
                  and len(outgoing.get(pk, ())) <= 1}
        link_ids = {edge.pk for pk in simple for edges in (incoming, outgoing)
                    for edge in edges.get(pk, ())}
        # Match the legacy raw object-ID check, even when the lock has a
        # different content type.
        locked = set(RevisionLock.objects.filter(
            changeset_id__in={story.revision.changeset_id
                              for story in simple.values()},
            object_id__in=link_ids
        ).values_list('changeset_id', 'object_id'))
        for pk, story in simple.items():
            from_rows = incoming.get(pk, ())
            to_rows = outgoing.get(pk, ())
            if any((story.revision.changeset_id, edge.pk) in locked
                   for rows in (from_rows, to_rows) for edge in rows):
                continue
            story._preview_reprint_rows = (from_rows, to_rows)
            ignore = () if story.type_id in (
                STORY_TYPES['preview'], STORY_TYPES['comics-form ad']) else AD_TYPES
            story._preview_reprint_count = len(from_rows) + len({
                edge.target_issue_id for edge in to_rows
                if edge.target is None or edge.target.type_id not in ignore
            })

    def has_reprints(self, notes=True, ignore=STORY_TYPES['preview']):
        if hasattr(self, '_preview_reprint_count'):
            return (notes and self.reprint_notes) or self._preview_reprint_count > 0
        return super().has_reprints(notes=notes, ignore=ignore)

    def reprint_count(self):
        if hasattr(self, '_preview_reprint_count'):
            return self._preview_reprint_count
        return super().reprint_count()

    @property
    def feature_name(self):
        # the names that came with the list of the page, when none of them
        # is deleted
        names = self.revision.feature_name
        if _prefetched(self.revision, 'feature_name') and \
           not any(name.deleted for name in names.all()):
            return names
        return names.exclude(deleted=True)

    @property
    def story_arc(self):
        # the manager, whose .all() uses the prefetched story arcs
        return self.revision.story_arc

    @property
    def credits(self):
        """
        The credits of the sequence revision, read by the credit tags of
        apps/gcd/templatetags/credits.py: show_bare_creator_credits, when
        the preview of an issue change shows the credits of its sequences
        (gcd/bits/tw_single_credit.html), and show_creator_credit, when
        StoryRevision.compare_changes compares the credits of a sequence
        as text; also by has_credits.

        All of them, the deleted ones too, as Story.credits: the readers
        skip the deleted ones, and credits.all() uses the credits
        prefetched with the sequences.
        """
        return self.revision.story_credit_revisions

    @property
    def active_credits(self):
        return self.revision.story_credit_revisions.exclude(deleted=True)

    @property
    def active_characters(self):
        return self.revision.story_character_revisions.exclude(deleted=True)

    @property
    def active_groups(self):
        return self.revision.story_group_revisions.exclude(deleted=True)

    @property
    def character_orders(self):
        return self.revision.character_order_revisions.exclude(deleted=True)

    def has_credits(self):
        """
        Simplifies UI checks for conditionals.  Credit fields.
        """
        return (self.script or
                self.pencils or
                self.inks or
                self.colors or
                self.letters or
                self.editing or
                any(not credit.deleted for credit in self.credits.all()))

    def has_content(self):
        """
        Simplifies UI checks for conditionals.  Content fields
        """
        return self.job_number or \
            self.genre or \
            self.has_characters() or \
            self.first_line or \
            self.synopsis or \
            self.has_keywords() or \
            self.has_reprints() or \
            self.feature_name.exclude(feature__genre='')\
                .values('feature__genre').exists() or \
            self.revision.feature_logo.count() or \
            self.active_awards().count()

    @property
    def from_all_reprints(self):
        return self.revision.from_reprints_oi(preview=True)

    @property
    def from_issue_reprints(self):
        return self.revision.from_issue_reprints_oi(preview=True)

    @property
    def from_story_reprints(self):
        return self.revision.from_story_reprints_oi(preview=True)

    @property
    def to_all_reprints(self):
        return self.revision.to_reprints_oi(preview=True)

    @property
    def to_issue_reprints(self):
        return self.revision.to_issue_reprints_oi(preview=True)

    @property
    def to_story_reprints(self):
        return self.revision.to_story_reprints_oi(preview=True)

    def has_keywords(self):
        return self.revision.has_keywords()

    @property
    def appearing_characters(self):
        return self.revision.story_character_revisions.exclude(deleted=True)

    def has_characters(self):
        return self.revision.characters or \
          self.revision.story_character_revisions.exclude(deleted=True)

    def show_characters(self):
        return self._show_characters(self)

    @property
    def universe(self):
        # the manager, whose .all() uses the prefetched universes
        return self.revision.universe

    def has_feature(self):
        return self.revision.feature or self.revision.feature_name.count()

    def show_feature_logo(self):
        return self._show_feature_logo(self.revision)

    @property
    def biblioentry(self):
        if hasattr(self.revision, 'biblioentryrevision'):
            return self.revision.biblioentryrevision
        else:
            return None


class BiblioEntryRevision(StoryRevision):
    class Meta:
        db_table = 'oi_biblio_entry_revision'
        ordering = ['-created', '-id']

    objects = RevisionManager()

    page_began = models.IntegerField(null=True, blank=True)
    page_ended = models.IntegerField(null=True, blank=True)
    abstract = models.TextField(blank=True)
    doi = models.TextField(blank=True)

    source_name = 'biblio_entry'
    source_class = BiblioEntry

    _regular_fields = None

    # otherwise the StoryRevision-routine is called
    def extra_forms(self, request):
        return {}

    def process_extra_forms(self, extra_forms):
        pass

    def previous(self):
        previous = super(StoryRevision, self).previous()
        if previous and hasattr(previous, 'biblioentryrevision'):
            return previous.biblioentryrevision
        else:
            return None

    def _field_list(self):
        fields = ['page_began', 'page_ended', 'abstract', 'doi']
        # TODO after python 3 and OrderedDict, this might work
        # fields += list(self._get_single_value_fields()
        # .viewkeys() -
        # self.storyrevision_ptr._get_single_value_fields().viewkeys())
        return fields

    def _imps_for(self, field_name):
        return 1

    def calculate_imps(self):
        imps = super(StoryRevision, self).calculate_imps()
        return imps

    def _get_blank_values(self):
        return {
            'page_began': None,
            'page_ended': None,
            'abstract': '',
            'doi': '',
        }

    def compare_changes(self):
        if self.type.id != STORY_TYPES['about comics']:
            self.deleted = True

        return super(StoryRevision, self).compare_changes()


class FeatureRevision(Revision):
    class Meta:
        db_table = 'oi_feature_revision'
        ordering = ['-created', '-id']

    feature = models.ForeignKey(Feature, on_delete=models.CASCADE, null=True,
                                related_name='revisions')

    name = models.CharField(max_length=255)
    leading_article = models.BooleanField(default=False)
    disambiguation = models.CharField(
      max_length=255, default='', db_index=True, blank=True,
      help_text='If needed a short phrase for the disambiguation of features '
                'with a similar or identical name.')
    genre = models.CharField(max_length=255)
    language = models.ForeignKey(Language, on_delete=models.CASCADE)
    feature_type = models.ForeignKey(FeatureType, on_delete=models.CASCADE)
    year_first_published = models.IntegerField(db_index=True, blank=True,
                                               null=True)
    year_first_published_uncertain = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    description = models.TextField(
      blank=True,
      help_text='concise description, including background and premise')
    keywords = models.TextField(blank=True, default='')

    external_link_revisions = GenericRelation(ExternalLinkRevision)

    source_name = 'feature'
    source_class = Feature

    @property
    def source(self):
        return self.feature

    @source.setter
    def source(self, value):
        self.feature = value

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        if fork is False:
            self.leading_article = self.feature.name != self.feature.sort_name

    def _post_assign_fields(self, changes):
        if self.leading_article:
            self.feature.sort_name = remove_leading_article(self.name)
        else:
            self.feature.sort_name = self.name

    def _do_create_dependent_revisions(self, delete=False):
        name_details = self.feature.active_names()
        for name_detail in name_details:
            name_lock = _get_revision_lock(name_detail,
                                           changeset=self.changeset)
            if name_lock is None:
                raise IntegrityError("needed Name lock not possible")
            feature_name = FeatureNameDetailRevision.clone(name_detail,
                                                           self.changeset)
            feature_name.save_added_revision(changeset=self.changeset,
                                             feature_revision=self)
            if delete:
                feature_name.deleted = True
                feature_name.save()
        if delete:
            active_relations = self.feature.from_related_feature.all() | \
                               self.feature.to_related_feature.all()
            for feature_relation in active_relations:
                relation_lock = _get_revision_lock(feature_relation,
                                                   changeset=self.changeset)
                if relation_lock is None:
                    raise IntegrityError("needed FeatureRelation lock not "
                                         "possible")
                feature_relation_revision = \
                    FeatureRelationRevision.clone(feature_relation,
                                                  self.changeset)
                feature_relation_revision.deleted = True
                feature_relation_revision.save()

    def _pre_save_object(self, changes):
        name = self.changeset.featurenamedetailrevisions.get(
                              is_official_name=True)
        self.feature.name = name.name
        if name.leading_article:
            self.feature.sort_name = remove_leading_article(name.name)
        else:
            self.feature.sort_name = name.name

    def _handle_dependents(self, changes):
        # for new feature, we need to save the record_id in the name revisions
        if self.added:
            for name in self.changeset.featurenamedetailrevisions.all():
                name.feature = self.feature
                name.save()

    def extra_forms(self, request):
        from apps.oi.forms import FeatureRevisionFormSet

        feature_names_formset = FeatureRevisionFormSet(
          request.POST or None, instance=self,
          queryset=self.feature_name_revisions.filter(deleted=False))

        external_link_formset = self._create_external_link_formset(request)

        return {'feature_names_formset': feature_names_formset,
                'external_link_formset': external_link_formset
                }

    def process_extra_forms(self, extra_forms):
        feature_names_formset = extra_forms['feature_names_formset']
        # TODO use _process_formset, but needs to handle official name update
        removed_names = feature_names_formset.deleted_forms
        for feature_name_form in feature_names_formset:
            if feature_name_form.is_valid() and \
               feature_name_form.cleaned_data and \
               feature_name_form not in removed_names:
                cd = feature_name_form.cleaned_data
                if 'id' in cd and cd['id']:
                    feature_revision = feature_name_form.save()
                else:
                    feature_revision = feature_name_form.save(commit=False)
                    feature_revision.save_added_revision(
                      changeset=self.changeset, feature_revision=self)
                if cd['is_official_name']:
                    self.name = cd['name']
                    self.save()
            elif (
              not feature_name_form.is_valid() and
              feature_name_form not in feature_names_formset.deleted_forms
            ):
                raise ValueError

        if removed_names:
            _removed_related_objects(removed_names, 'feature_name_detail')

        self._process_external_link_formset(extra_forms)

    def get_absolute_url(self):
        if self.feature is None:
            return "/feature/revision/%i/preview" % self.id
        return self.feature.get_absolute_url()

    def __str__(self):
        return '%s' % (self.name)

    ######################################
    # TODO old methods, t.b.c

    _base_field_list = ['disambiguation',
                        'genre', 'language', 'feature_type',
                        'year_first_published',
                        'year_first_published_uncertain',
                        'description', 'notes', 'keywords']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'disambiguation': '',
            'genre': '',
            'language': None,
            'feature_type': None,
            'year_first_published': None,
            'year_first_published_uncertain': False,
            'description': '',
            'notes': '',
            'keywords': '',
        }

    def _start_imp_sum(self):
        self._seen_year_first_published = False

    def _imps_for(self, field_name):
        if field_name in ('year_first_published',
                          'year_first_published_uncertain'):
            if not self._seen_year_first_published:
                self._seen_year_first_published = True
                return 1
        elif field_name in self._field_list():
            return 1
        return 0

    def _queue_name(self):
        year = _display_year(self.year_first_published,
                             self.year_first_published_uncertain)
        return '%s (%s, %s)' % (self.name, year,
                                self.language.code.upper())


class PreviewFeature(Feature):
    class Meta:
        proxy = True

    @property
    def official_name(self):
        return self.revision.feature_name_revisions.get(
          is_official_name=True)

    def has_keywords(self):
        return self.revision.has_keywords()

    def display_keywords(self):
        return self.revision.keywords


class FeatureLogoRevision(Revision):
    class Meta:
        db_table = 'oi_feature_logo_revision'
        ordering = ['-created', '-id']

    feature = models.ManyToManyField(Feature, related_name='logo_revisions')
    feature_name = models.ManyToManyField(FeatureNameDetail,
                                          related_name='logo_revisions')
    feature_logo = models.ForeignKey(FeatureLogo, on_delete=models.CASCADE,
                                     null=True, related_name='revisions')

    name = models.CharField(max_length=255)
    leading_article = models.BooleanField(default=False)
    generic = models.BooleanField(default=False)
    year_began = models.IntegerField(db_index=True, null=True, blank=True)
    year_ended = models.IntegerField(null=True, blank=True)
    year_began_uncertain = models.BooleanField(default=False)
    year_ended_uncertain = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    image_revision = models.ForeignKey('oi.ImageRevision',
                                       on_delete=models.CASCADE,
                                       null=True,
                                       related_name='feature_logo_revisions')

    source_name = 'feature_logo'
    source_class = FeatureLogo

    @property
    def source(self):
        return self.feature_logo

    @source.setter
    def source(self, value):
        self.feature_logo = value

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        if fork is False:
            self.leading_article = (self.feature_logo.name !=
                                    self.feature_logo.sort_name)

    def _post_assign_fields(self, changes):
        if self.leading_article:
            self.feature_logo.sort_name = remove_leading_article(self.name)
        else:
            self.feature_logo.sort_name = self.name

    def _handle_dependents(self, changes):
        self._handle_dependent_image_revision()

    def get_absolute_url(self):
        if self.feature_logo is None:
            return "/feature_logo/revision/%i/preview" % self.id
        return self.feature_logo.get_absolute_url()

    def full_name(self):
        return self.__str__()

    def __str__(self):
        return '%s' % (self.name)

    ######################################
    # TODO old methods, t.b.c

    _base_field_list = ['name', 'leading_article', 'feature_name', 'generic',
                        'year_began', 'year_began_uncertain',
                        'year_ended', 'year_ended_uncertain', 'notes']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'feature': None,
            'feature_name': None,
            'name': '',
            'leading_article': False,
            'generic': False,
            'year_began': None,
            'year_ended': None,
            'year_began_uncertain': False,
            'year_ended_uncertain': False,
            'notes': '',
        }

    def _start_imp_sum(self):
        self._seen_year_began = False
        self._seen_year_ended = False

    def _imps_for(self, field_name):
        years_found, value = _imps_for_years(self, field_name,
                                             'year_began', 'year_ended')
        if years_found:
            return value
        elif field_name in self._base_field_list:
            return 1
        return 0

    def _queue_name(self):
        year = _display_year(self.year_began,
                             self.year_began_uncertain)
        return '%s (%s)' % (self.name, year)


class FeatureNameDetailRevision(Revision):
    """
    record of the feature's name
    """

    class Meta:
        db_table = 'oi_feature_name_detail_revision'
        ordering = ['-created', '-id']
        verbose_name_plural = 'Feature Name Detail Revisions'

    feature_name_detail = models.ForeignKey('gcd.FeatureNameDetail',
                                            on_delete=models.CASCADE,
                                            null=True,
                                            related_name='revisions')
    feature_revision = models.ForeignKey(
      FeatureRevision,
      on_delete=models.CASCADE,
      related_name='feature_name_revisions',
      null=True)
    feature = models.ForeignKey(Feature, on_delete=models.CASCADE,
                                related_name='name_revisions', null=True)
    name = models.CharField(max_length=255, db_index=True)
    leading_article = models.BooleanField(default=False)
    is_official_name = models.BooleanField(default=False)

    source_name = 'feature_name_detail'
    source_class = FeatureNameDetail

    @property
    def source(self):
        return self.feature_name_detail

    @source.setter
    def source(self, value):
        self.feature_name_detail = value

    def _do_complete_added_revision(self, feature_revision):
        self.feature_revision = feature_revision

    def _post_create_for_add(self, changes):
        self.feature = self.feature_revision.feature

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        if fork is False:
            self.leading_article = (self.feature_name_detail.name !=
                                    self.feature_name_detail.sort_name)

    def _post_assign_fields(self, changes):
        if self.leading_article:
            self.feature_name_detail.sort_name = remove_leading_article(
              self.name)
        else:
            self.feature_name_detail.sort_name = self.name

    def __str__(self):
        return '%s - %s' % (
            str(self.feature), str(self.name))

    _base_field_list = ['name', 'leading_article', 'is_official_name']

    def _field_list(self):
        return ['name', 'leading_article', 'is_official_name']

    def _get_blank_values(self):
        return {
            'name': '',
            'leading_article': False,
            'is_official_name': False,
        }

    def _imps_for(self, field_name):
        if field_name in self._field_list():
            return 1
        return 0


class FeatureRelationRevision(Revision):
    """
    Relations between features.
    """

    class Meta:
        db_table = 'oi_feature_relation_revision'
        ordering = ('to_feature', 'relation_type', 'from_feature')
        verbose_name_plural = 'Feature Relation Revisions'

    feature_relation = models.ForeignKey('gcd.FeatureRelation',
                                         on_delete=models.CASCADE,
                                         null=True,
                                         related_name='revisions')

    to_feature = models.ForeignKey('gcd.Feature',
                                   on_delete=models.CASCADE,
                                   related_name='to_feature_revisions')
    relation_type = models.ForeignKey('gcd.FeatureRelationType',
                                      on_delete=models.CASCADE,
                                      related_name='revisions')
    from_feature = models.ForeignKey('gcd.Feature',
                                     on_delete=models.CASCADE,
                                     related_name='from_feature_revisions')
    notes = models.TextField(blank=True)

    _base_field_list = ['from_feature', 'relation_type', 'to_feature', 'notes']

    def _field_list(self):
        field_list = self._base_field_list
        return field_list

    def _get_blank_values(self):
        return {
            'from_feature': None,
            'to_feature': None,
            'relation_type': None,
            'notes': ''
        }

    source_name = 'feature_relation'
    source_class = FeatureRelation

    @property
    def source(self):
        return self.feature_relation

    @source.setter
    def source(self, value):
        self.feature_relation = value

    def _get_source(self):
        return self.feature_relation

    def _get_source_name(self):
        return 'feature_relation'

    def _imps_for(self, field_name):
        return 1

    def _pre_delete(self, changes):
        for revision in self.source.revisions.all():
            setattr(revision, 'feature_relation_id', None)
            revision.save()
        self.feature_relation_id = None

    def __str__(self):
        return '%s >%s< %s' % (str(self.from_feature),
                               str(self.relation_type),
                               str(self.to_feature)
                               )


class UniverseRevision(Revision):
    class Meta:
        db_table = 'oi_universe_revision'
        ordering = ['created', '-id']

    universe = models.ForeignKey('gcd.Universe',
                                 on_delete=models.CASCADE,
                                 null=True,
                                 related_name='revisions')

    multiverse = models.CharField(max_length=255, db_index=True, blank=True)
    verse = models.ForeignKey(Multiverse, on_delete=models.CASCADE,
                              null=True)
    name = models.CharField(max_length=255, db_index=True, blank=True)
    designation = models.CharField(max_length=255, db_index=True, blank=True)

    year_first_published = models.IntegerField(db_index=True, null=True,
                                               blank=True)
    year_first_published_uncertain = models.BooleanField(default=False)
    description = models.TextField(blank=True)
    notes = models.TextField(blank=True)

    source_name = 'universe'
    source_class = Universe

    @property
    def source(self):
        return self.universe

    @source.setter
    def source(self, value):
        self.universe = value

    _base_field_list = ['multiverse', 'verse', 'name', 'designation',
                        'year_first_published',
                        'year_first_published_uncertain',
                        'description', 'notes']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'multiverse': '',
            'verse': None,
            'name': '',
            'designation': '',
            'year_first_published': None,
            'year_first_published_uncertain': False,
            'description': '',
            'notes': '',
        }

    def _start_imp_sum(self):
        self._seen_year_first_published = False

    def _imps_for(self, field_name):
        if field_name in ('year_first_published',
                          'year_first_published_uncertain'):
            if not self._seen_year_first_published:
                self._seen_year_first_published = True
                return 1
        elif field_name in self._field_list():
            return 1
        return 0

    def _queue_name(self):
        year = _display_year(self.year_first_published,
                             self.year_first_published_uncertain)
        return '%s: %s - %s (%s)' % (self.multiverse, self.name,
                                     self.designation,
                                     year)

    def get_absolute_url(self):
        if self.universe is None:
            return "/universe/revision/%i/preview" % self.id
        return self.universe.get_absolute_url()

    def __str__(self):
        return '%s: %s - %s' % (self.multiverse, self.name, self.designation)


class PreviewUniverse(Universe):
    class Meta:
        proxy = True


class CharacterGroupRevisionBase(Revision):
    class Meta:
        abstract = True

    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, default='')
    disambiguation = models.CharField(
      max_length=255, db_index=True, blank=True,
      help_text='if needed add a short phrase for disambiguation')

    year_first_published = models.IntegerField(db_index=True, null=True,
                                               blank=True)
    year_first_published_uncertain = models.BooleanField(default=False)
    language = models.ForeignKey(Language, on_delete=models.CASCADE)
    description = models.TextField(
      blank=True,
      help_text='concise description, including background and premise')
    notes = models.TextField(blank=True)
    keywords = models.TextField(blank=True, default='')

    def __str__(self):
        return '%s' % (self.name)

    ######################################
    # TODO old methods, t.b.c

    _base_field_list = ['disambiguation',
                        'year_first_published',
                        'year_first_published_uncertain', 'language',
                        'description', 'notes', 'keywords']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'name': '',
            'sort_name': '',
            'disambiguation': '',
            'language': None,
            'year_first_published': None,
            'year_first_published_uncertain': False,
            'universe': None,
            'description': '',
            'notes': '',
            'keywords': '',
        }

    def _start_imp_sum(self):
        self._seen_year_first_published = False

    def _imps_for(self, field_name):
        if field_name in ('year_first_published',
                          'year_first_published_uncertain'):
            if not self._seen_year_first_published:
                self._seen_year_first_published = True
                return 1
        elif field_name in self._field_list():
            return 1
        return 0

    def _queue_name(self):
        year = _display_year(self.year_first_published,
                             self.year_first_published_uncertain)
        return '%s (%s, %s)' % (self.name, year,
                                self.language.code.upper())


class CharacterRevision(CharacterGroupRevisionBase):
    class Meta:
        db_table = 'oi_character_revision'
        ordering = ['created', '-id']

    character = models.ForeignKey('gcd.Character',
                                  on_delete=models.CASCADE,
                                  null=True,
                                  related_name='revisions')
    universe = models.ForeignKey('gcd.Universe', on_delete=models.CASCADE,
                                 null=True, blank=True,
                                 related_name='character_revisions')
    external_link_revisions = GenericRelation(ExternalLinkRevision)

    source_name = 'character'
    source_class = Character

    _base_field_list = ['disambiguation',
                        'universe',
                        'year_first_published',
                        'year_first_published_uncertain', 'language',
                        'description', 'notes', 'keywords']

    @classmethod
    def _get_deprecated_field_names(cls):
        return frozenset({'universe'})

    @property
    def source(self):
        return self.character

    @source.setter
    def source(self, value):
        self.character = value

    def _do_create_dependent_revisions(self, delete=False):
        name_details = self.character.active_names()
        for name_detail in name_details:
            name_lock = _get_revision_lock(name_detail,
                                           changeset=self.changeset)
            if name_lock is None:
                raise IntegrityError("needed Name lock not possible")
            character_name = CharacterNameDetailRevision.clone(name_detail,
                                                               self.changeset)
            character_name.save_added_revision(changeset=self.changeset,
                                               character_revision=self)

            if delete:
                character_name.deleted = True
                character_name.save()
        if delete:
            for group_membership in self.character.active_memberships():
                membership_lock = _get_revision_lock(group_membership,
                                                     changeset=self.changeset)
                if membership_lock is None:
                    raise IntegrityError("needed GroupMembership lock not "
                                         "possible")
                group_membership_revision = \
                    GroupMembershipRevision.clone(group_membership,
                                                  self.changeset)
                group_membership_revision.deleted = True
                group_membership_revision.save()
            for character_relation in self.character.active_relations():
                relation_lock = _get_revision_lock(character_relation,
                                                   changeset=self.changeset)
                if relation_lock is None:
                    raise IntegrityError("needed CharacterRelation lock not "
                                         "possible")
                character_relation_revision = \
                    CharacterRelationRevision.clone(character_relation,
                                                    self.changeset)
                character_relation_revision.deleted = True
                character_relation_revision.save()

    def extra_forms(self, request):
        from apps.oi.forms import CharacterRevisionFormSet

        character_names_formset = CharacterRevisionFormSet(
          request.POST or None, instance=self,
          queryset=self.character_name_revisions.filter(deleted=False))

        external_link_formset = self._create_external_link_formset(request)

        return {'character_names_formset': character_names_formset,
                'external_link_formset': external_link_formset
                }

    def process_extra_forms(self, extra_forms):
        character_names_formset = extra_forms['character_names_formset']
        # TODO use _process_formset, but needs to handle official name update
        removed_names = character_names_formset.deleted_forms
        for character_name_form in character_names_formset:
            if character_name_form.is_valid() and \
               character_name_form.cleaned_data and \
               character_name_form not in removed_names:
                cd = character_name_form.cleaned_data
                if 'id' in cd and cd['id']:
                    character_revision = character_name_form.save()
                else:
                    character_revision = character_name_form.save(commit=False)
                    character_revision.save_added_revision(
                      changeset=self.changeset, character_revision=self)
                if cd['is_official_name']:
                    self.name = cd['name']
                    self.save()
            elif (
              not character_name_form.is_valid() and
              character_name_form not in character_names_formset.deleted_forms
            ):
                raise ValueError

        if removed_names:
            _removed_related_objects(removed_names, 'character_name_detail')

        self._process_external_link_formset(extra_forms)

    def _pre_save_object(self, changes):
        name = self.changeset.characternamedetailrevisions\
                             .get(is_official_name=True)
        self.character.name = name.name
        self.character.sort_name = name.sort_name

    def _handle_dependents(self, changes):
        # for new a character, we need to save the record_id in the
        # name revisions
        if self.added:
            for name in self.changeset.characternamedetailrevisions.all():
                name.creator = self.character
                name.save()

    def get_absolute_url(self):
        if self.character is None:
            return "/character/revision/%i/preview" % self.id
        return self.character.get_absolute_url()


class PreviewCharacter(Character):
    class Meta:
        proxy = True

    @property
    def official_name(self):
        return self.revision.character_name_revisions.get(
          is_official_name=True)

    def has_keywords(self):
        return self.revision.has_keywords()

    def display_keywords(self):
        return self.revision.keywords


class CharacterNameDetailRevision(Revision):
    """
    record of the character's name
    """

    class Meta:
        db_table = 'oi_character_name_detail_revision'
        ordering = ['sort_name', ]
        verbose_name_plural = 'Character Name Detail Revisions'

    character_name_detail = models.ForeignKey('gcd.CharacterNameDetail',
                                              on_delete=models.CASCADE,
                                              null=True,
                                              related_name='revisions')
    character_revision = models.ForeignKey(
      CharacterRevision,
      on_delete=models.CASCADE,
      related_name='character_name_revisions',
      null=True)
    character = models.ForeignKey(Character, on_delete=models.CASCADE,
                                  related_name='name_revisions', null=True)
    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, default='')
    is_official_name = models.BooleanField(default=False)

    source_name = 'character_name_detail'
    source_class = CharacterNameDetail

    @property
    def source(self):
        return self.character_name_detail

    @source.setter
    def source(self, value):
        self.character_name_detail = value

    def _do_complete_added_revision(self, character_revision):
        self.character_revision = character_revision

    def _post_create_for_add(self, changes):
        self.character = self.character_revision.character

    def __str__(self):
        return '%s - %s' % (
            str(self.character), str(self.name))

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['name', 'sort_name', 'is_official_name']

    def _field_list(self):
        # for some reason, if we use self._base_field_list an additional
        # field 'character_revision' gets added, but don't know where and why.
        return ['name', 'sort_name', 'is_official_name']

    def _get_blank_values(self):
        return {
            'name': '',
            'sort_name': '',
            'is_official_name': False,
        }

    def _imps_for(self, field_name):
        if field_name == 'sort_name':
            # A new name with a sort name equal to the name is not worth an
            # IMP, correcting the sort name of an existing name is.
            if self.added and self.sort_name == self.name:
                return 0
            else:
                return 1
        if field_name in self._field_list():
            return 1
        return 0


class CharacterRelationRevision(Revision):
    """
    Relations between characters.
    """

    class Meta:
        db_table = 'oi_character_relation_revision'
        ordering = ('to_character', 'relation_type', 'from_character')
        verbose_name_plural = 'Character Relation Revisions'

    character_relation = models.ForeignKey('gcd.CharacterRelation',
                                           on_delete=models.CASCADE,
                                           null=True,
                                           related_name='revisions')

    to_character = models.ForeignKey('gcd.Character', on_delete=models.CASCADE,
                                     related_name='to_character_revisions')
    relation_type = models.ForeignKey('gcd.CharacterRelationType',
                                      on_delete=models.CASCADE,
                                      related_name='revisions')
    from_character = models.ForeignKey('gcd.Character',
                                       on_delete=models.CASCADE,
                                       related_name='from_character_revisions')
    notes = models.TextField(blank=True)

    source_name = 'character_relation'
    source_class = CharacterRelation

    @property
    def source(self):
        return self.character_relation

    @source.setter
    def source(self, value):
        self.character_relation = value

    def _pre_delete(self, changes):
        for revision in self.source.revisions.all():
            setattr(revision, 'character_relation_id', None)
            revision.save()
        self.character_relation_id = None

    _base_field_list = ['from_character', 'relation_type', 'to_character',
                        'notes']

    def _field_list(self):
        field_list = self._base_field_list
        return field_list

    def _get_blank_values(self):
        return {
            'from_character': None,
            'to_character': None,
            'relation_type': None,
            'notes': ''
        }

    def _imps_for(self, field_name):
        return 1

    def __str__(self):
        return '%s >%s< %s' % (str(self.from_character),
                               str(self.relation_type),
                               str(self.to_character)
                               )


class GroupRevision(CharacterGroupRevisionBase):
    class Meta:
        db_table = 'oi_group_revision'
        ordering = ['created', '-id']

    _base_field_list = ['disambiguation', 'universe',
                        'year_first_published',
                        'year_first_published_uncertain', 'language',
                        'description', 'notes', 'keywords']

    group = models.ForeignKey('gcd.Group',
                              on_delete=models.CASCADE,
                              null=True,
                              related_name='revisions')
    universe = models.ForeignKey('gcd.Universe', on_delete=models.CASCADE,
                                 null=True, blank=True,
                                 related_name='group_revisions')

    source_name = 'group'
    source_class = Group

    @classmethod
    def _get_deprecated_field_names(cls):
        return frozenset({'universe'})

    @property
    def source(self):
        return self.group

    @source.setter
    def source(self, value):
        self.group = value

    def _do_create_dependent_revisions(self, delete=False):
        name_details = self.group.active_names()
        for name_detail in name_details:
            name_lock = _get_revision_lock(name_detail,
                                           changeset=self.changeset)
            if name_lock is None:
                raise IntegrityError("needed Name lock not possible")
            group_name = GroupNameDetailRevision.clone(name_detail,
                                                       self.changeset)
            group_name.save_added_revision(changeset=self.changeset,
                                           group_revision=self)

            if delete:
                group_name.deleted = True
                group_name.save()

    def extra_forms(self, request):
        from apps.oi.forms import GroupRevisionFormSet
        # from apps.oi.forms.support import CREATOR_HELP_LINKS

        group_names_formset = GroupRevisionFormSet(
          request.POST or None, instance=self,
          queryset=self.group_name_revisions.filter(deleted=False))

        return {'group_names_formset': group_names_formset,
                }

    def process_extra_forms(self, extra_forms):
        group_names_formset = extra_forms['group_names_formset']
        # TODO use _process_formset, but needs to handle official name update
        for group_name_form in group_names_formset:
            if group_name_form.is_valid() and \
               group_name_form.cleaned_data and \
               group_name_form not in group_names_formset.deleted_forms:
                cd = group_name_form.cleaned_data
                if 'id' in cd and cd['id']:
                    group_revision = group_name_form.save()
                else:
                    group_revision = group_name_form.save(commit=False)
                    group_revision.save_added_revision(
                      changeset=self.changeset, group_revision=self)
                if cd['is_official_name']:
                    self.name = cd['name']
                    self.save()
            elif (
              not group_name_form.is_valid() and
              group_name_form not in group_names_formset.deleted_forms
            ):
                raise ValueError

        removed_names = group_names_formset.deleted_forms
        if removed_names:
            _removed_related_objects(removed_names, 'group_name_detail')

    def _pre_save_object(self, changes):
        name = self.changeset.groupnamedetailrevisions\
                             .get(is_official_name=True)
        self.group.name = name.name
        self.group.sort_name = name.sort_name

    def _handle_dependents(self, changes):
        # for new group, we need to save the record_id in the name revisions
        if self.added:
            for name in self.changeset.groupnamedetailrevisions.all():
                name.group = self.group
                name.save()

    def get_absolute_url(self):
        if self.group is None:
            return "/group/revision/%i/preview" % self.id
        return self.group.get_absolute_url()


class GroupNameDetailRevision(Revision):
    """
    record of the group's name
    """

    class Meta:
        db_table = 'oi_group_name_detail_revision'
        ordering = ['sort_name', ]
        verbose_name_plural = 'Group Name Detail Revisions'

    group_name_detail = models.ForeignKey('gcd.GroupNameDetail',
                                          on_delete=models.CASCADE,
                                          null=True,
                                          related_name='revisions')
    group_revision = models.ForeignKey(
      GroupRevision,
      on_delete=models.CASCADE,
      related_name='group_name_revisions',
      null=True)
    group = models.ForeignKey(Group, on_delete=models.CASCADE,
                              related_name='name_revisions', null=True)
    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, default='')
    is_official_name = models.BooleanField(default=False)

    source_name = 'group_name_detail'
    source_class = GroupNameDetail

    @property
    def source(self):
        return self.group_name_detail

    @source.setter
    def source(self, value):
        self.group_name_detail = value

    def _do_complete_added_revision(self, group_revision):
        self.group_revision = group_revision

    def _post_create_for_add(self, changes):
        self.group = self.group_revision.group

    def __str__(self):
        return '%s - %s' % (
            str(self.group), str(self.name))

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['name', 'sort_name', 'is_official_name']

    def _field_list(self):
        # for some reason, if we use self._base_field_list an additional
        # field 'character_revision' gets added, but don't know where and why.
        return ['name', 'sort_name', 'is_official_name']

    def _get_blank_values(self):
        return {
            'name': '',
            'sort_name': '',
            'is_official_name': False,
        }

    def _imps_for(self, field_name):
        if field_name == 'sort_name':
            # A new name with a sort name equal to the name is not worth an
            # IMP, correcting the sort name of an existing name is.
            if self.added and self.sort_name == self.name:
                return 0
            else:
                return 1
        if field_name in self._field_list():
            return 1
        return 0


class GroupRelationRevision(Revision):
    """
    Relations between groups.
    """

    class Meta:
        db_table = 'oi_group_relation_revision'
        ordering = ('to_group', 'relation_type', 'from_group')
        verbose_name_plural = 'Group Relation Revisions'

    group_relation = models.ForeignKey('gcd.GroupRelation',
                                       on_delete=models.CASCADE,
                                       null=True,
                                       related_name='revisions')

    to_group = models.ForeignKey('gcd.Group', on_delete=models.CASCADE,
                                 related_name='to_group_revisions')
    relation_type = models.ForeignKey('gcd.GroupRelationType',
                                      on_delete=models.CASCADE,
                                      related_name='revisions')
    from_group = models.ForeignKey('gcd.Group', on_delete=models.CASCADE,
                                   related_name='from_group_revisions')
    notes = models.TextField(blank=True)

    source_name = 'group_relation'
    source_class = GroupRelation

    @property
    def source(self):
        return self.group_relation

    @source.setter
    def source(self, value):
        self.group_relation = value

    def _pre_delete(self, changes):
        for revision in self.source.revisions.all():
            setattr(revision, 'group_relation_id', None)
            revision.save()
        self.group_relation_id = None

    _base_field_list = ['from_group', 'relation_type', 'to_group',
                        'notes']

    def _field_list(self):
        field_list = self._base_field_list
        return field_list

    def _get_blank_values(self):
        return {
            'from_group': None,
            'to_group': None,
            'relation_type': None,
            'notes': ''
        }

    def _imps_for(self, field_name):
        return 1

    def __str__(self):
        return '%s >%s< %s' % (str(self.from_group),
                               str(self.relation_type),
                               str(self.to_group)
                               )


class GroupMembershipRevision(Revision):
    """
    record the group membership of character
    """

    class Meta:
        db_table = 'oi_group_membership_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Character Group Membership Revisions'

    group_membership = models.ForeignKey('gcd.GroupMembership',
                                         on_delete=models.CASCADE,
                                         null=True,
                                         related_name='revisions')
    character = models.ForeignKey('gcd.character', on_delete=models.CASCADE,
                                  related_name='membership_revisions')
    group = models.ForeignKey('gcd.group', on_delete=models.CASCADE,
                              related_name='membership_revisions')
    organization_name = models.CharField(max_length=200)
    membership_type = models.ForeignKey('gcd.GroupMembershipType',
                                        on_delete=models.CASCADE)
    year_joined = models.PositiveSmallIntegerField(null=True, blank=True)
    year_joined_uncertain = models.BooleanField(default=False)
    year_left = models.PositiveSmallIntegerField(null=True, blank=True)
    year_left_uncertain = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    source_name = 'group_membership'
    source_class = GroupMembership

    @property
    def source(self):
        return self.group_membership

    @source.setter
    def source(self, value):
        self.group_membership = value

    def _pre_delete(self, changes):
        for revision in self.source.revisions.all():
            setattr(revision, 'group_membership_id', None)
            revision.save()
        self.group_membership_id = None

    def get_absolute_url(self):
        if self.group_membership is None:
            return "/group_membership/revision/%i/preview" % self.id
        return self.group_membership.get_absolute_url()

    def __str__(self):
        return '%s - %s' % (self.character, self.group)

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['character',
                        'group',
                        'membership_type',
                        'year_joined',
                        'year_joined_uncertain',
                        'year_left',
                        'year_left_uncertain',
                        'notes',
                        ]

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'character': None,
            'group': None,
            'membership_type': None,
            'year_joined': None,
            'year_joined_uncertain': False,
            'year_left': None,
            'year_left_uncertain': False,
            'notes': '',
        }

    def _start_imp_sum(self):
        self._seen_year_joined = False
        self._seen_year_left = False

    def _imps_for(self, field_name):
        if field_name in ('year_joined',
                          'year_joined_uncertain'):
            if not self._seen_year_joined:
                self._seen_year_joined = True
                return 1
        elif field_name in ('year_left',
                            'year_left_uncertain'):
            if not self._seen_year_left:
                self._seen_year_left = True
                return 1
        elif field_name in self._base_field_list:
            return 1
        return 0


def get_reprint_field_list():
    return ['notes']


class ReprintRevision(Revision):
    class Meta:
        db_table = 'oi_reprint_revision'
        ordering = ['-created', '-id']
        get_latest_by = "created"

    reprint = models.ForeignKey(Reprint, on_delete=models.CASCADE, null=True,
                                related_name='revisions')

    origin = models.ForeignKey(Story, on_delete=models.CASCADE,
                               null=True,
                               related_name='origin_reprint_revisions')
    origin_revision = models.ForeignKey(
      StoryRevision, on_delete=models.CASCADE, null=True,
      related_name='origin_reprint_revisions')

    origin_issue = models.ForeignKey(
      Issue, on_delete=models.CASCADE, null=True,
      related_name='origin_reprint_revisions')

    @property
    def origin_sort(self):
        if self.origin_issue:
            if self.origin_issue.key_date:
                sort = self.origin_issue.key_date
            else:
                sort = '9999-99-99'
            return "%s-%d-%d" % (sort, self.origin_issue.series.year_began,
                                 self.origin_issue.sort_code)
        else:
            if self.origin.issue.key_date:
                sort = self.origin.issue.key_date
            else:
                sort = '9999-99-99'
            return "%s-%d-%d" % (sort, self.origin.issue.series.year_began,
                                 self.origin.issue.sort_code)

    target = models.ForeignKey(Story, on_delete=models.CASCADE,
                               null=True,
                               related_name='target_reprint_revisions')
    target_revision = models.ForeignKey(
      StoryRevision, on_delete=models.CASCADE, null=True,
      related_name='target_reprint_revisions')

    target_issue = models.ForeignKey(Issue, on_delete=models.CASCADE,
                                     null=True,
                                     related_name='target_reprint_revisions')

    @property
    def target_sort(self):
        if self.target_issue:
            if self.target_issue.key_date:
                sort = self.target_issue.key_date
            else:
                sort = '9999-99-99'
            return "%s-%d-%d" % (sort, self.target_issue.series.year_began,
                                 self.target_issue.sort_code)
        else:
            if self.target.issue.key_date:
                sort = self.target.issue.key_date
            else:
                sort = '9999-99-99'
            return "%s-%d-%d" % (sort, self.target.issue.series.year_began,
                                 self.target.issue.sort_code)

    notes = models.TextField(max_length=255, default='')

    source_name = 'reprint'
    source_class = Reprint

    @property
    def source(self):
        return self.reprint

    @source.setter
    def source(self, value):
        self.reprint = value

    def _field_list(self):
        return ['origin', 'origin_revision', 'origin_issue',
                'target', 'target_revision', 'target_issue',
                'notes']

    def _get_blank_values(self):
        return {
            'origin': None,
            'origin_revision': None,
            'origin_issue': None,
            'target': None,
            'target_revision': None,
            'target_issue': None,
            'notes': '',
        }

    def _pre_delete(self, changes):
        for revision in self.source.revisions.all():
            setattr(revision, 'reprint_id', None)
            # origin/target sequence might have moved to another issue
            # after this change was approved
            if revision.origin and (revision.origin.issue !=
                                    revision.origin_issue):
                revision.origin_issue = revision.origin.issue
            if revision.target and (revision.target.issue !=
                                    revision.target_issue):
                revision.target_issue = revision.target.issue
            revision.save()
        self.reprint_id = None

    def _start_imp_sum(self):
        self._seen_origin = False
        self._seen_target = False

    def _imps_for(self, field_name):
        """
        All current reprint fields are simple one point fields.
        Only one point for changing origin issue to origin story, etc.
        """
        if field_name in ('origin', 'origin_revision',
                          'origin_issue'):
            if not self._seen_origin:
                self._seen_origin = True
                return 1
        if field_name in ('target', 'target_revision',
                          'target_issue'):
            if not self._seen_target:
                self._seen_target = True
                return 1
        if field_name == 'notes':
            return 1
        return 0

    @staticmethod
    def _endpoint_issue_id(story_revision, story, issue_id):
        # Added stories only have revisions; existing stories use the display
        # object, and issue-only links fall back to their explicit issue ID.
        endpoint = story_revision or story
        return endpoint.issue_id if endpoint else issue_id

    def validate_reprint_link(self):
        """Validate the issues resolved from either kind of endpoint."""
        origin_issue_id = self._endpoint_issue_id(
          self.origin_revision, self.origin, self.origin_issue_id)
        target_issue_id = self._endpoint_issue_id(
          self.target_revision, self.target, self.target_issue_id)
        validate_reprint_issue_ids(origin_issue_id, target_issue_id)

    def save(self, *args, **kwargs):
        # Ensure that we can't create a nonsense link.
        # Check first revisions since for sequence moves things get
        # complicated in view of the checks.
        if self.origin_revision:
            if self.origin and self.origin_revision.story != self.origin:
                raise ValueError(
                    "Reprint origin story revision and origin story do not "
                    "agree.  Story from revision: '%s'; Story: '%s'" %
                    (self.origin_revision.story, self.origin))

            if (self.origin_issue and
                    self.origin_revision.issue != self.origin_issue):
                raise ValueError(
                    "Reprint origin story revision issue and origin issue "
                    "do not agree.  Issue from revision: '%s'; Issue: '%s'" %
                    (self.origin_revision.issue, self.origin_issue))

        if self.target_revision:
            if self.target and self.target_revision.story != self.target:
                raise ValueError(
                    "Reprint target story revision and target story do not "
                    "agree.  Story from revision: '%s'; Story: '%s'" %
                    (self.target_revision.story, self.target))

            if (self.target_issue and
                    self.target_revision.issue != self.target_issue):
                raise ValueError(
                    "Reprint target story revision issue and target issue "
                    "do not agree.  Issue from revision: '%s'; Issue: '%s'" %
                    (self.target_revision.issue, self.target_issue))

        if self.origin:
            if self.origin_issue and self.origin_issue != self.origin.issue:
                raise ValueError(
                    "Reprint origin story and issue do not match.  Story "
                    "issue: '%d: %s'; Issue: '%d: %s'" % (self.origin.issue.id,
                                                          self.origin.issue,
                                                          self.origin_issue.id,
                                                          self.origin_issue))
            if not self.origin_issue:
                self.origin_issue = self.origin.issue

        if self.target:
            if self.target_issue and self.target_issue != self.target.issue:
                raise ValueError(
                    "Reprint target story and issue do not match.  Story "
                    "issue: '%d: %s'; Issue: '%d: %s'" % (self.target.issue.id,
                                                          self.target.issue,
                                                          self.target_issue.id,
                                                          self.target_issue))
            if not self.target_issue:
                self.target_issue = self.target.issue

        if not self.deleted:
            self.validate_reprint_link()

        super(ReprintRevision, self).save(*args, **kwargs)

    def _pre_stats_measurement(self, changes):
        # If we have StoryRevisions instead of Stories, commit them
        # first and set our Story fields so that our own commit can
        # be handled generically after this point.
        if self.origin_revision:
            self.origin_revision.commit_to_display()
            self.origin = self.origin_revision.source
            self.origin_issue = self.origin.issue

        if self.target_revision:
            self.target_revision.commit_to_display()
            self.target = self.target_revision.source
            self.target_issue = self.target.issue

    def get_compare_string(self, base_issue, do_compare=False):
        moved = False
        if do_compare:
            self.compare_changes()
        if self.origin_issue == base_issue or \
           (self.origin_revision and self.origin_revision.issue == base_issue):
            direction = 'in'
            if do_compare and self.previous_revision:
                if 'origin_issue' in self.changed and \
                        self.changed['origin_issue']:
                    if self.origin_issue and \
                            self.origin_issue == \
                            self.previous_revision.target_issue:
                        moved = False
                    else:
                        moved = True
                elif 'origin' in self.changed and \
                        self.changed['origin']:
                    if self.origin and \
                            self.origin == \
                            self.previous_revision.target:
                        moved = False
                    else:
                        moved = True
            issue = self.target_issue
            if self.target:
                story = self.target
            elif self.target_revision:
                story = self.target_revision
            else:
                story = None
        else:
            direction = 'from'
            if do_compare and self.previous_revision:
                if 'target_issue' in self.changed and \
                        self.changed['target_issue']:
                    if self.target_issue and \
                            self.target_issue == \
                            self.previous_revision.origin_issue:
                        moved = False
                    else:
                        moved = True
                elif 'target' in self.changed and \
                        self.changed['target']:
                    if self.target and \
                            self.target == \
                            self.previous_revision.origin:
                        moved = False
                    else:
                        moved = True
            issue = self.origin_issue
            if self.origin:
                story = self.origin
            elif self.origin_revision:
                story = self.origin_revision
            else:
                story = None

        if story:
            reprint = '%s %s <br><i>sequence</i> ' \
                      '<a target="_blank" href="%s#%d">%s %s</a>' % \
                      (direction, esc(issue.full_name()),
                       issue.get_absolute_url(), story.id, esc(story),
                       show_title(story, True))
        else:
            reprint = '%s <a target="_blank" href="%s">%s</a>' % \
                      (direction, issue.get_absolute_url(),
                       esc(issue.full_name()))
        if self.notes:
            reprint = '%s [%s]' % (reprint, esc(self.notes))
        if moved:
            from apps.gcd.templatetags.display import show_story_short
            if self.previous_revision.target_issue == base_issue or \
               self.previous_revision.origin_issue == base_issue:
                reprint += '<br>reprint link was moved from issue'
            elif self.previous_revision.target and \
                    self.previous_revision.target.issue == base_issue:
                reprint += \
                    '<br>reprint link was moved from %s' % \
                    show_story_short(self.previous_revision.target)
            else:
                reprint += \
                    '<br>reprint link was moved from %s' % \
                    show_story_short(self.previous_revision.origin)
        return mark_safe(reprint)

    def _handle_prerequisites(self, changes):
        if self.origin_revision:
            self.origin = self.origin_revision.story
            self.origin_issue = self.origin.issue
        if self.target_revision:
            self.target = self.target_revision.story
            self.target_issue = self.target.issue

    def __str__(self):
        if self.origin or self.origin_revision:
            if self.origin:
                origin = self.origin
            else:
                origin = self.origin_revision
            reprint = '%s %s of %s ' % (
                origin, show_title(origin, True), origin.issue)
        else:
            reprint = '%s ' % (self.origin_issue)
        if self.target or self.target_revision:
            if self.target:
                target = self.target
            else:
                target = self.target_revision
            reprint += 'reprinted in %s %s of %s' % (
                target, show_title(target, True), target.issue)
        else:
            reprint += 'reprinted in %s' % (self.target_issue)
        if self.notes:
            reprint = '%s [%s]' % (reprint, esc(self.notes))
        if self.deleted:
            reprint += ' [DELETED]'
        return mark_safe(reprint)


class ImageRevisionManager(RevisionManager):

    def clone_revision(self, image, changeset):
        """
        Given an existing Image instance, create a new revision based on it.

        This new revision will be where the replacement is stored.
        """
        return RevisionManager._clone_revision(self,
                                               instance=image,
                                               instance_class=Image,
                                               changeset=changeset)

    def _do_create_revision(self, image, changeset, **ignore):
        """
        Helper delegate to do the class-specific work of clone_revision.
        """
        revision = ImageRevision(
            # revision-specific fields:
            image=image,
            changeset=changeset,

            # copied fields:
            content_type=image.content_type,
            object_id=image.object_id,
            type=image.type)

        revision.save()
        return revision


def _clear_image_cache(cached_image):
    cached_image.storage.delete(cached_image.path)
    cached_image.cachefile_backend.set_state(cached_image,
                                             CacheFileState.DOES_NOT_EXIST)


class ImageRevision(Revision):
    class Meta:
        db_table = 'oi_image_revision'
        ordering = ['created', '-id']

    objects = ImageRevisionManager()

    image = models.ForeignKey(Image, on_delete=models.CASCADE, null=True,
                              related_name='revisions')

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE,
                                     null=True)
    object_id = models.PositiveIntegerField(db_index=True, null=True)
    object = GenericForeignKey('content_type', 'object_id')

    type = models.ForeignKey(ImageType, on_delete=models.CASCADE)

    image_file = models.ImageField(upload_to='%s/%%m_%%Y' %
                                             settings.NEW_GENERIC_IMAGE_DIR)
    scaled_image = ImageSpecField([ResizeToFit(width=400)],
                                  source='image_file',
                                  format='JPEG', options={'quality': 90})
    cropped_face = ImageSpecField([CropToFace(), ],
                                  source='image_file',
                                  format='JPEG',
                                  options={'quality': 90})

    marked = models.BooleanField(default=False)
    is_replacement = models.BooleanField(default=False)

    def description(self):
        return '%s for %s' % (self.type.description,
                              str(self.object.full_name()))

    def _get_source(self):
        return self.image

    def _get_source_name(self):
        return 'image'

    def _get_blank_values(self):
        """
        Images don't do field comparisons, so just return an empty
        dictionary so we don't throw an exception if code calls this.
        """
        return {}

    def calculate_imps(self, prev_rev=None):
        return IMP_IMAGE_VALUE

    def _imps_for(self, field_name):
        """
        Images are done purely on a flat point model and don't really have
        fields.  We shouldn't get here, but just in case, return 0 to be safe.
        """
        return 0

    def commit_to_display(self):
        image = self.image
        if self.is_replacement:
            prev_rev = self.previous()
            # copy replaced image back to revision
            prev_rev.image_file.save(str(prev_rev.id) + '.jpg',
                                     content=image.image_file)
            image.image_file.delete()
        elif self.deleted:
            image.delete()
            return
        elif image is None:
            if self.type.unique and not self.is_replacement:
                if Image.objects.filter(
                        content_type=ContentType.objects
                                                .get_for_model(self.object),
                        object_id=self.object.id,
                        type=self.type,
                        deleted=False).count():
                    raise ErrorWithMessage(
                          '%s has an %s. Additional images cannot be uploaded,'
                          ' only replacements are possible.' %
                          (self.object, self.type.description))

            # first generate instance
            image = Image(content_type=self.content_type,
                          object_id=self.object_id,
                          type=self.type,
                          marked=self.marked)
            image.save()

        # then add the uploaded file
        image.image_file.save(str(image.id) + '.jpg', content=self.image_file)
        self.image_file.delete()
        self.image = image
        if self.is_replacement:
            _clear_image_cache(image.scaled_image)
            _clear_image_cache(image.thumbnail)
            _clear_image_cache(image.icon)
            _clear_image_cache(image.cropped_face)
        self.save()

    def __str__(self):
        return '%s for %s' % (self.type.description.capitalize(),
                              str(self.object))


class AwardRevision(Revision):
    """
    record the different comic awards
    """

    class Meta:
        db_table = 'oi_award_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Award Revisions'

    award = models.ForeignKey('gcd.Award', on_delete=models.CASCADE,
                              null=True, related_name='revisions')
    name = models.CharField(max_length=200)
    notes = models.TextField(blank=True)

    source_name = 'award'
    source_class = Award

    @property
    def source(self):
        return self.award

    @source.setter
    def source(self, value):
        self.award = value

    def get_absolute_url(self):
        if self.award is None:
            return "/award/revision/%i/preview" % self.id
        return self.award.get_absolute_url()

    def __str__(self):
        return self.name

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['name',
                        'notes',
                        ]

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'name': '',
            'notes': '',
        }

    def _imps_for(self, field_name):
        if field_name in self._base_field_list:
            return 1
        return 0


class ReceivedAwardRevision(Revision):
    class Meta:
        db_table = 'oi_received_award_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Received Award Revisions'

    received_award = models.ForeignKey('gcd.ReceivedAward',
                                       on_delete=models.CASCADE,
                                       null=True,
                                       related_name='revisions')
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE,
                                     null=True, blank=True)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    recipient = GenericForeignKey('content_type', 'object_id')

    award = models.ForeignKey(Award, on_delete=models.CASCADE,
                              null=True, blank=True)
    award_name = models.CharField(max_length=255, blank=True)
    no_award_name = models.BooleanField(default=False)
    award_year = models.PositiveSmallIntegerField(null=True, blank=True)
    award_year_uncertain = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    source_name = 'received_award'
    source_class = ReceivedAward

    @property
    def source(self):
        return self.received_award

    @source.setter
    def source(self, value):
        self.received_award = value

    def _do_complete_added_revision(self, recipient=None, award=None):
        self.recipient = recipient
        self.award = award

    def _do_create_dependent_revisions(self, delete=False):
        data_sources = self.received_award.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

    def get_absolute_url(self):
        if self.received_award is None:
            return "/received_award/revision/%i/preview" % self.id
        return self.received_award.get_absolute_url()

    def __str__(self):
        if self.award:
            name = '%s - %s' % (self.award.name, self.award_name)
        else:
            name = '%s' % (self.award_name)
        if self.award_year:
            return '%s: %s (%s)' % (
              self.recipient, name,
              _display_year(self.award_year, self.award_year_uncertain))
        else:
            return '%s: %s' % (self.recipient, name)

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['award',
                        'award_name',
                        'no_award_name',
                        'award_year',
                        'award_year_uncertain',
                        'notes',
                        ]

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'award': '',
            'award_name': '',
            'no_award_name': False,
            'award_year': None,
            'award_year_uncertain': False,
            'notes': '',
        }

    def _start_imp_sum(self):
        self._seen_year = False
        self._seen_award_name = False

    def _imps_for(self, field_name):
        if field_name in ('award_year',
                          'award_year_uncertain'):
            if not self._seen_year:
                self._seen_year = True
                return 1
        elif field_name in ('award_name',
                            'no_award_name'):
            if not self._seen_award_name:
                self._seen_award_name = True
                return 1
        elif field_name in self._base_field_list:
            return 1
        return 0


class PreviewReceivedAward(ReceivedAward):
    class Meta:
        proxy = True

    @property
    def data_source(self):
        # sources removed in this changeset are deleted on approval
        return DataSourceRevision.objects.filter(
          revision_id=self.revision.id,
          content_type=ContentType.objects.get_for_model(self.revision),
          deleted=False)


class DataSourceRevisionManager(RevisionManager):
    def clone_revision(self, data_source, changeset, sourced_revision):
        """
        Given an existing DataSource instance, create a new revision
        based on it.

        This new revision will be where the replacement is stored.
        """
        return RevisionManager._clone_revision(
                self,
                instance=data_source,
                instance_class=DataSource,
                changeset=changeset,
                sourced_revision=sourced_revision)

    def _do_create_revision(self, data_source, changeset,
                            sourced_revision, **ignore):
        """
        Helper delegate to do the class-specific work of c  lone_revision.
        """
        revision = DataSourceRevision(
                # revision-specific fields:
                data_source=data_source,
                changeset=changeset,
                # copied fields:
                sourced_revision=sourced_revision,
                source_description=data_source.source_description,
                source_type=data_source.source_type,
                field=data_source.field
        )

        revision.save()
        return revision


class DataSourceRevision(Revision):
    """
    Indicates the various sources of data
    """

    class Meta:
        db_table = 'oi_data_source_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Data Source Revisions'

    objects = DataSourceRevisionManager()
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE,
                                     null=True)
    revision_id = models.IntegerField(db_index=True, null=True)
    sourced_revision = GenericForeignKey('content_type', 'revision_id')

    data_source = models.ForeignKey('gcd.DataSource',
                                    on_delete=models.CASCADE,
                                    related_name='revisions',
                                    null=True)
    source_type = models.ForeignKey('gcd.SourceType',
                                    on_delete=models.CASCADE)
    source_description = models.TextField()
    field = models.CharField(max_length=256)

    def _get_blank_values(self):
        return {
            'data_source': None,
            'source_type': None,
            'source_description': '',
            'field': '',
        }

    def _get_source(self):
        return self.data_source

    def _get_source_name(self):
        return 'data_source'

    def _field_list(self):
        field_list = ['source_description', 'source_type']
        return field_list

    def _imps_for(self, field_name):
        return 1

    def commit_to_display(self):
        # TODO add delete (and other stuff ?)
        data_source = self.data_source

        if data_source is None:
            data_source = DataSource(field=self.field)
        elif self.deleted:
            source_object = self.sourced_revision.source
            source_object.data_source.remove(data_source)
            data_source.delete()
            return
        data_source.source_type = self.source_type
        data_source.source_description = self.source_description
        data_source.save()

        if self.data_source is None:
            source_object = self.sourced_revision.source
            source_object.data_source.add(data_source)
            self.data_source = data_source
            self.save()

    def __str__(self):
        return '%s - %s' % (
            str(self.field), str(self.source_type.type))


def process_data_source(creator_form, field_name, changeset=None,
                        revision=None, sourced_revision=None):
    data_source = creator_form.cleaned_data.get('%s_source_type' % field_name)
    data_source_description = creator_form.cleaned_data.get(
                                          '%s_source_description' % field_name)

    if revision:
        # existing revision, data removed
        if not data_source and not data_source_description:
            if revision.source:
                revision.deleted = True
            else:
                revision.delete()
                return
        # existing revision, only update data
        else:
            revision.source_type = data_source
            revision.source_description = data_source_description
            revision.deleted = False
        revision.save()
    elif data_source or data_source_description:
        # new revision, create and set meta data
        revision = DataSourceRevision.objects.create(
                                source_type=data_source,
                                source_description=data_source_description,
                                changeset=changeset,
                                sourced_revision=sourced_revision,
                                field=field_name)


def reserve_data_sources(data_sources, changeset, sourced_revision,
                         delete=False):
    for data_source in data_sources:
        data_source_lock = _get_revision_lock(data_source,
                                              changeset=changeset)
        if data_source_lock is None:
            raise IntegrityError("needed DataSource lock not possible")
        data_source = DataSourceRevision.objects.clone_revision(
          data_source, changeset=changeset, sourced_revision=sourced_revision)
        if delete:
            data_source.deleted = True
            data_source.save()


def _get_creator_sourced_fields():
    return {'birth_place': 'birth_city_uncertain',
            'death_place': 'death_city_uncertain',
            'bio': 'bio'}


def get_creator_field_list():
    return ['disambiguation',
            'birth_date', 'birth_country', 'birth_country_uncertain',
            'birth_province', 'birth_province_uncertain',
            'birth_city', 'birth_city_uncertain',
            'death_date', 'death_country', 'death_country_uncertain',
            'death_province', 'death_province_uncertain',
            'death_city', 'death_city_uncertain',
            'whos_who', 'bio', 'notes'
            ]


class CreatorRevision(Revision):
    class Meta:
        db_table = 'oi_creator_revision'
        ordering = ['created', '-id']

    creator = models.ForeignKey('gcd.Creator',
                                on_delete=models.CASCADE,
                                null=True,
                                related_name='revisions')

    gcd_official_name = models.CharField(max_length=255, db_index=True)
    disambiguation = models.CharField(max_length=255, default='',
                                      db_index=True, blank=True)

    # TODO change from null=True
    birth_date = models.ForeignKey(Date, on_delete=models.CASCADE,
                                   related_name='+', null=True, blank=True)
    death_date = models.ForeignKey(Date, on_delete=models.CASCADE,
                                   related_name='+', null=True, blank=True)

    birth_country = models.ForeignKey('stddata.Country',
                                      on_delete=models.CASCADE,
                                      related_name='cr_birth_country',
                                      null=True, blank=True)
    birth_country_uncertain = models.BooleanField(default=False)
    birth_province = models.CharField(max_length=50, blank=True)
    birth_province_uncertain = models.BooleanField(default=False)
    birth_city = models.CharField(max_length=200, blank=True)
    birth_city_uncertain = models.BooleanField(default=False)

    death_country = models.ForeignKey('stddata.Country',
                                      on_delete=models.CASCADE,
                                      related_name='cr_death_country',
                                      null=True, blank=True)
    death_country_uncertain = models.BooleanField(default=False)
    death_province = models.CharField(max_length=50, blank=True)
    death_province_uncertain = models.BooleanField(default=False)
    death_city = models.CharField(max_length=200, blank=True)
    death_city_uncertain = models.BooleanField(default=False)

    whos_who = models.URLField(blank=True, default='')
    bio = models.TextField(blank=True, default='')
    external_link_revisions = GenericRelation(ExternalLinkRevision)

    notes = models.TextField(blank=True, default='')

    source_name = 'creator'
    source_class = Creator

    @property
    def source(self):
        return self.creator

    @source.setter
    def source(self, value):
        self.creator = value

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        # clone date instances; a fork has no creator yet
        creator = fork_source if fork else self.creator
        birth_date = creator.birth_date
        birth_date.pk = None
        birth_date.save()
        self.birth_date = birth_date

        death_date = creator.death_date
        death_date.pk = None
        death_date.save()
        self.death_date = death_date

    def _do_create_dependent_revisions(self, delete=False):
        name_details = self.creator.active_names()
        for name_detail in name_details:
            name_lock = _get_revision_lock(name_detail,
                                           changeset=self.changeset)
            if name_lock is None:
                raise IntegrityError("needed Name lock not possible")
            creator_name = CreatorNameDetailRevision.clone(name_detail,
                                                           self.changeset)
            creator_name.save_added_revision(changeset=self.changeset,
                                             creator_revision=self)

            if delete:
                creator_name.deleted = True
                creator_name.save()

        data_sources = self.creator.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

        if delete:
            for creator_art_influence in self.creator.active_art_influences():
                influence_lock = _get_revision_lock(creator_art_influence,
                                                    changeset=self.changeset)
                if influence_lock is None:
                    raise IntegrityError("needed CreatorArtInfluence lock not"
                                         " possible")
                creator_art_influence_revision = \
                    CreatorArtInfluenceRevision.clone(creator_art_influence,
                                                      self.changeset)
                creator_art_influence_revision.deleted = True
                creator_art_influence_revision.save()

            for received_award in self.creator.active_awards():
                award_lock = _get_revision_lock(received_award,
                                                changeset=self.changeset)
                if award_lock is None:
                    raise IntegrityError("needed ReceivedAward lock not "
                                         "possible")
                received_award_revision = \
                    ReceivedAwardRevision.clone(received_award,
                                                self.changeset)
                received_award_revision.deleted = True
                received_award_revision.save()

            for creator_degree in self.creator.active_degrees():
                degree_lock = _get_revision_lock(creator_degree,
                                                 changeset=self.changeset)
                if degree_lock is None:
                    raise IntegrityError("needed CreatorDegree lock not "
                                         "possible")
                creator_degree_revision = \
                    CreatorDegreeRevision.clone(creator_degree,
                                                self.changeset)
                creator_degree_revision.deleted = True
                creator_degree_revision.save()

            for creator_membership in self.creator.active_memberships():
                membership_lock = _get_revision_lock(creator_membership,
                                                     changeset=self.changeset)
                if membership_lock is None:
                    raise IntegrityError("needed CreatorMembership lock not "
                                         "possible")
                creator_membership_revision = \
                    CreatorMembershipRevision.clone(creator_membership,
                                                    self.changeset)
                creator_membership_revision.deleted = True
                creator_membership_revision.save()

            for creator_non_comic_work in \
                    self.creator.active_non_comic_works():
                noncomicwork_lock = _get_revision_lock(
                  creator_non_comic_work, changeset=self.changeset)
                if noncomicwork_lock is None:
                    raise IntegrityError("needed CreatorNonComicWork lock not"
                                         " possible")
                creator_non_comic_work_revision = \
                    CreatorNonComicWorkRevision.clone(creator_non_comic_work,
                                                      self.changeset)
                creator_non_comic_work_revision.deleted = True
                creator_non_comic_work_revision.save()

            for creator_school in self.creator.active_schools():
                school_lock = _get_revision_lock(creator_school,
                                                 changeset=self.changeset)
                if school_lock is None:
                    raise IntegrityError("needed CreatorSchool lock not "
                                         "possible")
                creator_school_revision = \
                    CreatorSchoolRevision.clone(creator_school,
                                                self.changeset)
                creator_school_revision.deleted = True
                creator_school_revision.save()

    def extra_forms(self, request):
        from apps.oi.forms.creator import CreatorRevisionFormSet
        from apps.oi.forms.support import CREATOR_HELP_LINKS
        from apps.oi.forms import get_date_revision_form

        creator_names_formset = CreatorRevisionFormSet(
          request.POST or None, instance=self,
          queryset=self.cr_creator_names.filter(deleted=False))
        form_class = get_date_revision_form(self,
                                            user=request.user,
                                            date_help_links=CREATOR_HELP_LINKS)
        birth_date_form = form_class(request.POST or None,
                                     prefix='birth_date',
                                     instance=self.birth_date)
        death_date_form = form_class(request.POST or None,
                                     prefix='death_date',
                                     instance=self.death_date)
        birth_date_form.fields['date'].label = 'Birth date'
        death_date_form.fields['date'].label = 'Death date'

        external_link_formset = self._create_external_link_formset(request)

        return {'creator_names_formset': creator_names_formset,
                'birth_date_form': birth_date_form,
                'death_date_form': death_date_form,
                'external_link_formset': external_link_formset
                }

    def process_extra_forms(self, extra_forms):
        creator_names_formset = extra_forms['creator_names_formset']
        # TODO use _process_formset, but needs to handle official name update
        removed_names = creator_names_formset.deleted_forms
        for creator_name_form in creator_names_formset:
            if creator_name_form.is_valid() and creator_name_form.cleaned_data\
               and creator_name_form not in removed_names:
                cd = creator_name_form.cleaned_data
                if 'id' in cd and cd['id']:
                    creator_revision = creator_name_form.save()
                else:
                    creator_revision = creator_name_form.save(commit=False)
                    creator_revision.save_added_revision(
                      changeset=self.changeset, creator_revision=self)
                if cd['is_official_name']:
                    self.gcd_official_name = cd['name']
            elif (
              not creator_name_form.is_valid() and
              creator_name_form not in creator_names_formset.deleted_forms
            ):
                raise ValueError

        if removed_names:
            _removed_related_objects(removed_names, 'creator_name_detail')

        birth_date_form = extra_forms['birth_date_form']
        death_date_form = extra_forms['death_date_form']
        self.birth_date = birth_date_form.save()
        self.death_date = death_date_form.save()
        self.save()
        # TODO support more than one revision
        data_source_revision = self.changeset\
            .datasourcerevisions.filter(field='birth_date')
        if data_source_revision:
            data_source_revision = data_source_revision[0]
        process_data_source(birth_date_form, 'birth_date', self.changeset,
                            revision=data_source_revision,
                            sourced_revision=self)
        data_source_revision = self.changeset\
            .datasourcerevisions.filter(field='death_date')
        if data_source_revision:
            data_source_revision = data_source_revision[0]
        process_data_source(death_date_form, 'death_date', self.changeset,
                            revision=data_source_revision,
                            sourced_revision=self)

        self._process_external_link_formset(extra_forms)

    def _pre_save_object(self, changes):
        name = self.changeset.creatornamedetailrevisions.get(
                                                         is_official_name=True)
        self.creator.sort_name = name.sort_name

        if self.added:
            # clone date instances
            birth_date = self.birth_date
            birth_date.pk = None
            birth_date.save()
            self.creator.birth_date = birth_date

            death_date = self.death_date
            death_date.pk = None
            death_date.save()
            self.creator.death_date = death_date
        else:
            ctr = self.creator
            ctr.birth_date.set(year=self.birth_date.year,
                               month=self.birth_date.month,
                               day=self.birth_date.day,
                               year_uncertain=self.birth_date.year_uncertain,
                               month_uncertain=self.birth_date.month_uncertain,
                               day_uncertain=self.birth_date.day_uncertain,
                               empty=True)
            ctr.birth_date.save()
            ctr.death_date.set(year=self.death_date.year,
                               month=self.death_date.month,
                               day=self.death_date.day,
                               year_uncertain=self.death_date.year_uncertain,
                               month_uncertain=self.death_date.month_uncertain,
                               day_uncertain=self.death_date.day_uncertain,
                               empty=True)
            ctr.death_date.save()

    def _handle_dependents(self, changes):
        # for new creator, we need to save the record_id in the name revisions
        if self.added:
            for name in self.changeset.creatornamedetailrevisions.all():
                name.creator = self.creator
                name.save()

    def get_absolute_url(self):
        if self.creator is None:
            return "/creator/revision/%i/preview" % self.id
        return self.creator.get_absolute_url()

    def __str__(self):
        return '%s' % str(self.gcd_official_name)

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    def _field_list(self):
        return get_creator_field_list()

    def _get_blank_values(self):
        return {
            'gcd_official_name': '',
            'cr_creator_names': '',
            'disambiguation': '',
            'birth_date': '',
            'death_date': '',
            'whos_who': '',
            'birth_country': None,
            'birth_country_uncertain': False,
            'birth_province': '',
            'birth_province_uncertain': False,
            'birth_city': '',
            'birth_city_uncertain': False,
            'death_country': None,
            'death_country_uncertain': False,
            'death_province': '',
            'death_province_uncertain': False,
            'death_city': '',
            'death_city_uncertain': False,
            'bio': '',
            'notes': '',
        }

    def _start_imp_sum(self):
        self._seen_birth_country = False
        self._seen_birth_province = False
        self._seen_birth_city = False
        self._seen_death_country = False
        self._seen_death_province = False
        self._seen_death_city = False

    def _imps_for(self, field_name):
        if field_name in ('birth_country',
                          'birth_country_uncertain'):
            if not self._seen_birth_country:
                self._seen_birth_country = True
                return 1
        elif field_name in ('birth_province',
                            'birth_province_uncertain'):
            if not self._seen_birth_province:
                self._seen_birth_province = True
                return 1
        elif field_name in ('birth_city',
                            'birth_city_uncertain'):
            if not self._seen_birth_city:
                self._seen_birth_city = True
                return 1
        elif field_name in ('death_country',
                            'death_country_uncertain'):
            if not self._seen_death_country:
                self._seen_death_country = True
                return 1
        elif field_name in ('death_province',
                            'death_province_uncertain'):
            if not self._seen_death_province:
                self._seen_death_province = True
                return 1
        elif field_name in ('death_city',
                            'death_city_uncertain'):
            if not self._seen_death_city:
                self._seen_death_city = True
                return 1
        elif field_name in self._field_list():
            return 1
        return 0


class PreviewCreator(Creator):
    class Meta:
        proxy = True

    def active_names(self):
        return self.revision.changeset.creatornamedetailrevisions\
                                      .filter(deleted=False)

    @property
    def data_source(self):
        # sources removed in this changeset are deleted on approval
        return DataSourceRevision.objects.filter(
          revision_id=self.revision.id,
          content_type=ContentType.objects.get_for_model(self.revision),
          deleted=False)


class CreatorRelationRevision(Revision):
    """
    Relations between creators to relate any GCD Official name to any other
    name.
    """

    class Meta:
        db_table = 'oi_creator_relation_revision'
        ordering = ('to_creator', 'relation_type', 'from_creator')
        verbose_name_plural = 'Creator Relation Revisions'

    creator_relation = models.ForeignKey('gcd.CreatorRelation',
                                         on_delete=models.CASCADE,
                                         null=True,
                                         related_name='revisions')

    to_creator = models.ForeignKey('gcd.Creator', on_delete=models.CASCADE,
                                   related_name='to_creator_revisions')
    relation_type = models.ForeignKey('gcd.RelationType',
                                      on_delete=models.CASCADE,
                                      related_name='revisions')
    from_creator = models.ForeignKey('gcd.Creator', on_delete=models.CASCADE,
                                     related_name='from_creator_revisions')
    creator_name = models.ManyToManyField(
                          'gcd.CreatorNameDetail', blank=True,
                          related_name='creator_relation_revisions')
    notes = models.TextField(blank=True)

    source_name = 'creator_relation'
    source_class = CreatorRelation

    @property
    def source(self):
        return self.creator_relation

    @source.setter
    def source(self, value):
        self.creator_relation = value

    _base_field_list = ['from_creator', 'relation_type', 'to_creator',
                        'creator_name', 'notes']

    def _field_list(self):
        field_list = self._base_field_list
        return field_list

    def _get_blank_values(self):
        return {
            'from_creator': None,
            'to_creator': None,
            'relation_type': None,
            'creator_name': None,
            'notes': ''
        }

    def _get_source(self):
        return self.creator_relation

    def _get_source_name(self):
        return 'creator_relation'

    def _imps_for(self, field_name):
        return 1

    def _do_create_dependent_revisions(self, delete=False):
        data_sources = self.creator_relation.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

    def commit_to_display(self):
        creator_relation = self.creator_relation

        if creator_relation is None:
            creator_relation = CreatorRelation()
        elif self.deleted:
            creator_relation.delete()
            return

        creator_relation.to_creator = self.to_creator
        creator_relation.from_creator = self.from_creator
        creator_relation.relation_type = self.relation_type
        creator_relation.notes = self.notes
        creator_relation.save()
        creator_relation.creator_name.clear()
        if self.creator_name.count():
            creator_relation.creator_name.add(*list(self.creator_name.all().
                                                    values_list('id',
                                                                flat=True)))

        if self.creator_relation is None:
            self.creator_relation = creator_relation
            self.save()

    def __str__(self):
        return '%s >%s< %s' % (str(self.from_creator),
                               str(self.relation_type),
                               str(self.to_creator)
                               )


class CreatorNameDetailRevision(Revision):
    """
    record of the creator's name
    """

    class Meta:
        db_table = 'oi_creator_name_detail_revision'
        ordering = ['sort_name', '-creator__birth_date__year', 'type__id']
        verbose_name_plural = 'Creator Name Detail Revisions'

    creator_name_detail = models.ForeignKey('gcd.CreatorNameDetail',
                                            on_delete=models.CASCADE,
                                            null=True,
                                            related_name='revisions')
    creator_revision = models.ForeignKey(CreatorRevision,
                                         on_delete=models.CASCADE,
                                         related_name='cr_creator_names',
                                         null=True)
    creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                related_name='name_revisions', null=True)
    name = models.CharField(max_length=255, db_index=True)
    sort_name = models.CharField(max_length=255, default='')
    is_official_name = models.BooleanField(default=False)
    given_name = models.CharField(max_length=255, db_index=True, default='',
                                  blank=True)
    family_name = models.CharField(max_length=255, db_index=True, default='',
                                   blank=True)
    type = models.ForeignKey('gcd.NameType', on_delete=models.CASCADE,
                             related_name='revision_name_details',
                             null=True, blank=True)
    in_script = models.ForeignKey(Script, on_delete=models.CASCADE,
                                  default=Script.LATIN_PK)

    source_name = 'creator_name_detail'
    source_class = CreatorNameDetail

    @property
    def source(self):
        return self.creator_name_detail

    @source.setter
    def source(self, value):
        self.creator_name_detail = value

    def _do_complete_added_revision(self, creator_revision):
        self.creator_revision = creator_revision

    def _post_create_for_add(self, changes):
        self.creator = self.creator_revision.creator

    def __str__(self):
        if self.creator.disambiguation:
            extra = ' [%s]' % self.creator.disambiguation
        else:
            extra = ''
        if self.is_official_name:
            return '%s%s' % (str(self.creator), extra)
        else:
            return '%s%s - %s' % (str(self.creator), extra, str(self.name))

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    def _field_list(self):
        field_list = ['name', 'sort_name', 'is_official_name', 'given_name',
                      'family_name', 'type', 'in_script']
        return field_list

    def _get_blank_values(self):
        return {
            'name': '',
            'sort_name': '',
            'given_name': '',
            'family_name': '',
            'is_official_name': False,
            'type': None,
            'in_script': ''
        }

    def _imps_for(self, field_name):
        if field_name == 'sort_name':
            # A new name with a sort name equal to the name is not worth an
            # IMP, correcting the sort name of an existing name is.
            if self.added and self.sort_name == self.name:
                return 0
            else:
                return 1
        if field_name in self._field_list():
            return 1
        return 0


class CreatorSignatureRevision(Revision):
    """
    record of a creator's signature
    """

    class Meta:
        db_table = 'oi_creator_signature_revision'
        ordering = ['name', '-creator__sort_name',
                    '-creator__birth_date__year']
        verbose_name_plural = 'Creator Signature Revisions'

    creator_signature = models.ForeignKey('gcd.CreatorSignature',
                                          on_delete=models.CASCADE,
                                          null=True,
                                          related_name='revisions')
    creator = models.ForeignKey(Creator, on_delete=models.CASCADE,
                                related_name='signature_revisions')
    name = models.CharField(max_length=255)
    generic = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    image_revision = models.ForeignKey(ImageRevision,
                                       on_delete=models.CASCADE,
                                       null=True,
                                       related_name='signature_revisions')

    source_name = 'creator_signature'
    source_class = CreatorSignature

    @property
    def source(self):
        return self.creator_signature

    @source.setter
    def source(self, value):
        self.creator_signature = value

    def _do_complete_added_revision(self, creator):
        self.creator = creator

    def _do_create_dependent_revisions(self, delete=False):
        data_sources = self.creator_signature.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

    def _handle_dependents(self, changes):
        self._handle_dependent_image_revision()

    def objects_to_compare(self):
        """
        The other signatures of the creator that are not deleted, with
        their images, in two queries for any number of signatures.
        """
        signatures = list(CreatorSignature.objects.filter(
          creator_id=self.creator_id, deleted=False)
          .exclude(id=self.creator_signature_id).order_by('name'))
        images = {}
        if signatures and not settings.FAKE_IMAGES:
            images = {image.object_id: image for image in Image.objects.filter(
              content_type=ContentType.objects.get_for_model(CreatorSignature),
              object_id__in=[signature.id for signature in signatures],
              type__name='CreatorSignature', deleted=False)}
        return 'Other signatures of this creator', [
          (signature.get_absolute_url(), signature.name,
           images.get(signature.id),
           'generic' if signature.generic else '')
          for signature in signatures]

    def full_name(self):
        return str(self)

    def __str__(self):
        return '%s signature %s' % (str(self.creator),
                                    self.name)

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['name', 'generic', 'notes']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'name': '',
            'generic': False,
            'notes': ''
        }

    def _imps_for(self, field_name):
        if field_name in self._field_list():
            return 1
        return 0


class CreatorSchoolRevision(Revision):
    """
    record the schools creators attended
    """

    class Meta:
        db_table = 'oi_creator_school_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Creator School Revisions'

    creator_school = models.ForeignKey('gcd.CreatorSchool',
                                       on_delete=models.CASCADE,
                                       null=True,
                                       related_name='revisions')
    creator = models.ForeignKey('gcd.Creator', on_delete=models.CASCADE,
                                related_name='school_revisions')
    school = models.ForeignKey('gcd.School', on_delete=models.CASCADE,
                               related_name='cr_schools')
    school_year_began = models.PositiveSmallIntegerField(null=True, blank=True)
    school_year_began_uncertain = models.BooleanField(default=False)
    school_year_ended = models.PositiveSmallIntegerField(null=True, blank=True)
    school_year_ended_uncertain = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    source_name = 'creator_school'
    source_class = CreatorSchool

    @property
    def source(self):
        return self.creator_school

    @source.setter
    def source(self, value):
        self.creator_school = value

    def _do_complete_added_revision(self, creator):
        self.creator = creator

    def _do_create_dependent_revisions(self, delete=False):
        data_sources = self.creator_school.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

    def get_absolute_url(self):
        if self.creator_school is None:
            return "/creator_school/revision/%i/preview" % self.id
        return self.creator_school.get_absolute_url()

    def __str__(self):
        return '%s - %s' % (
            str(self.creator), str(self.school.school_name))

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['school',
                        'school_year_began', 'school_year_began_uncertain',
                        'school_year_ended', 'school_year_ended_uncertain',
                        'notes']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'school': None,
            'school_year_began': None,
            'school_year_began_uncertain': False,
            'school_year_ended': None,
            'school_year_ended_uncertain': False,
            'notes': ''
        }

    def _start_imp_sum(self):
        self._seen_year_began = False
        self._seen_year_ended = False

    def _imps_for(self, field_name):
        if field_name in ('school_year_began',
                          'school_year_began_uncertain'):
            if not self._seen_year_began:
                self._seen_year_began = True
                return 1
        elif field_name in ('school_year_ended',
                            'school_year_ended_uncertain'):
            if not self._seen_year_ended:
                self._seen_year_ended = True
                return 1
        elif field_name in self._base_field_list:
            return 1
        return 0


class PreviewCreatorSchool(CreatorSchool):
    class Meta:
        proxy = True

    @property
    def data_source(self):
        # sources removed in this changeset are deleted on approval
        return DataSourceRevision.objects.filter(
          revision_id=self.revision.id,
          content_type=ContentType.objects.get_for_model(self.revision),
          deleted=False)


class CreatorDegreeRevision(Revision):
    """
    record the degrees creators received
    """

    class Meta:
        db_table = 'oi_creator_degree_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Creator Degree Revisions'

    creator_degree = models.ForeignKey('gcd.CreatorDegree',
                                       on_delete=models.CASCADE,
                                       null=True,
                                       related_name='revisions')
    creator = models.ForeignKey('gcd.Creator', on_delete=models.CASCADE,
                                related_name='degree_revisions')
    school = models.ForeignKey('gcd.School', on_delete=models.CASCADE,
                               related_name='creator_degrees',
                               null=True)
    degree = models.ForeignKey('gcd.Degree', on_delete=models.CASCADE,
                               related_name='creator_degrees')
    degree_year = models.PositiveSmallIntegerField(null=True, blank=True)
    degree_year_uncertain = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    source_name = 'creator_degree'
    source_class = CreatorDegree

    @property
    def source(self):
        return self.creator_degree

    @source.setter
    def source(self, value):
        self.creator_degree = value

    def _do_complete_added_revision(self, creator):
        self.creator = creator

    def _do_create_dependent_revisions(self, delete=False):
        data_sources = self.creator_degree.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

    def get_absolute_url(self):
        if self.creator_degree is None:
            return "/creator_degree/revision/%i/preview" % self.id
        return self.creator_degree.get_absolute_url()

    def __str__(self):
        return '%s - %s' % (
            str(self.creator), str(self.degree.degree_name))

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['school', 'degree',
                        'degree_year', 'degree_year_uncertain', 'notes']

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'school': None,
            'degree': None,
            'degree_year': None,
            'degree_year_uncertain': False,
            'notes': ''
        }

    def _start_imp_sum(self):
        self._seen_year = False

    def _imps_for(self, field_name):
        if field_name in ('degree_year',
                          'degree_year_uncertain'):
            if not self._seen_year:
                self._seen_year = True
                return 1
        elif field_name in self._base_field_list:
            return 1
        return 0


class PreviewCreatorDegree(CreatorDegree):
    class Meta:
        proxy = True

    @property
    def data_source(self):
        # sources removed in this changeset are deleted on approval
        return DataSourceRevision.objects.filter(
          revision_id=self.revision.id,
          content_type=ContentType.objects.get_for_model(self.revision),
          deleted=False)


class CreatorMembershipRevision(Revision):
    """
    record the membership of creator
    """

    class Meta:
        db_table = 'oi_creator_membership_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Creator Membership Revisions'

    creator_membership = models.ForeignKey('gcd.CreatorMembership',
                                           on_delete=models.CASCADE,
                                           null=True,
                                           related_name='revisions')
    creator = models.ForeignKey('gcd.Creator', on_delete=models.CASCADE,
                                related_name='membership_revisions')
    organization_name = models.CharField(max_length=200)
    membership_type = models.ForeignKey('gcd.MembershipType',
                                        on_delete=models.CASCADE,
                                        related_name='cr_membershiptype',
                                        null=True,
                                        blank=True)
    membership_year_began = models.PositiveSmallIntegerField(null=True,
                                                             blank=True)
    membership_year_began_uncertain = models.BooleanField(default=False)
    membership_year_ended = models.PositiveSmallIntegerField(null=True,
                                                             blank=True)
    membership_year_ended_uncertain = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    source_name = 'creator_membership'
    source_class = CreatorMembership

    @property
    def source(self):
        return self.creator_membership

    @source.setter
    def source(self, value):
        self.creator_membership = value

    def _do_complete_added_revision(self, creator):
        self.creator = creator

    def _do_create_dependent_revisions(self, delete=False):
        data_sources = self.creator_membership.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

    def get_absolute_url(self):
        if self.creator_membership is None:
            return "/creator_membership/revision/%i/preview" % self.id
        return self.creator_membership.get_absolute_url()

    def __str__(self):
        return '%s: %s' % (self.creator, str(self.organization_name))

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['organization_name',
                        'membership_type',
                        'membership_year_began',
                        'membership_year_began_uncertain',
                        'membership_year_ended',
                        'membership_year_ended_uncertain',
                        'notes',
                        ]

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'organization_name': '',
            'membership_type': None,
            'membership_year_began': None,
            'membership_year_began_uncertain': False,
            'membership_year_ended': None,
            'membership_year_ended_uncertain': False,
            'notes': '',
        }

    def _start_imp_sum(self):
        self._seen_year_began = False
        self._seen_year_ended = False

    def _imps_for(self, field_name):
        if field_name in ('membership_year_began',
                          'membership_year_began_uncertain'):
            if not self._seen_year_began:
                self._seen_year_began = True
                return 1
        elif field_name in ('membership_year_ended',
                            'membership_year_ended_uncertain'):
            if not self._seen_year_ended:
                self._seen_year_ended = True
                return 1
        elif field_name in self._base_field_list:
            return 1
        return 0


class PreviewCreatorMembership(CreatorMembership):
    class Meta:
        proxy = True

    @property
    def data_source(self):
        # sources removed in this changeset are deleted on approval
        return DataSourceRevision.objects.filter(
          revision_id=self.revision.id,
          content_type=ContentType.objects.get_for_model(self.revision),
          deleted=False)


class CreatorArtInfluenceRevision(Revision):
    """
    record the art influences of creator
    """

    class Meta:
        db_table = 'oi_creator_art_influence_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Creator Art Influence Revisions'

    creator_art_influence = models.ForeignKey('gcd.CreatorArtInfluence',
                                              on_delete=models.CASCADE,
                                              null=True,
                                              related_name='revisions')
    creator = models.ForeignKey('gcd.Creator', on_delete=models.CASCADE,
                                related_name='art_influence_revisions')
    influence_name = models.CharField(max_length=200, blank=True)
    influence_link = models.ForeignKey('gcd.Creator',
                                       on_delete=models.CASCADE,
                                       null=True,
                                       blank=True,
                                       related_name='influenced_revisions')
    notes = models.TextField(blank=True)

    source_name = 'creator_art_influence'
    source_class = CreatorArtInfluence

    @property
    def source(self):
        return self.creator_art_influence

    @source.setter
    def source(self, value):
        self.creator_art_influence = value

    def _do_complete_added_revision(self, creator):
        self.creator = creator

    def _do_create_dependent_revisions(self, delete=False):
        data_sources = self.creator_art_influence.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

    def get_absolute_url(self):
        if self.creator_art_influence is None:
            return "/creator_art_influence/revision/%i/preview" % self.id
        return self.creator_art_influence.get_absolute_url()

    def __str__(self):
        if self.influence_name:
            influence = self.influence_name
        else:
            influence = self.influence_link

        return '%s: %s' % (self.creator, influence)

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['influence_name',
                        'influence_link',
                        'notes',
                        ]

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'influence_name': '',
            'influence_link': None,
            'notes': '',
        }

    def _imps_for(self, field_name):
        if field_name in self._base_field_list:
            return 1
        return 0


class PreviewCreatorArtInfluence(CreatorArtInfluence):
    class Meta:
        proxy = True

    @property
    def data_source(self):
        # sources removed in this changeset are deleted on approval
        return DataSourceRevision.objects.filter(
          revision_id=self.revision.id,
          content_type=ContentType.objects.get_for_model(self.revision),
          deleted=False)


class MultiURLValidator(URLValidator):
    def __call__(self, value):
        for url in value.split('\n'):
            try:
                super(URLValidator, self).__call__(url.strip())
            except ValidationError as e:
                if e.message != 'Enter a valid URL.':
                    raise
                else:
                    raise ValidationError('Enter one or more valid URLs, '
                                          'one per line.')


class CreatorNonComicWorkRevision(Revision):
    """
    record the non comic work of creator
    """

    class Meta:
        db_table = 'oi_creator_non_comic_work_revision'
        ordering = ['created', '-id']
        verbose_name_plural = 'Creator NonComicWork Revisions'

    creator_non_comic_work = models.ForeignKey('gcd.CreatorNonComicWork',
                                               on_delete=models.CASCADE,
                                               null=True,
                                               related_name='revisions')
    creator = models.ForeignKey('gcd.Creator', on_delete=models.CASCADE,
                                related_name='non_comic_work_revisions')
    work_type = models.ForeignKey('gcd.NonComicWorkType',
                                  on_delete=models.CASCADE,
                                  related_name='cr_worktype')
    publication_title = models.CharField(max_length=200)
    employer_name = models.CharField(max_length=200, blank=True)
    work_title = models.CharField(max_length=255, blank=True)
    work_role = models.ForeignKey('gcd.NonComicWorkRole',
                                  on_delete=models.CASCADE,
                                  null=True,
                                  blank=True,
                                  related_name='cr_workrole')
    work_years = models.TextField(blank=True)
    work_urls = models.TextField(blank=True, validators=[MultiURLValidator()])
    notes = models.TextField(blank=True)

    source_name = 'creator_non_comic_work'
    source_class = CreatorNonComicWork

    @property
    def source(self):
        return self.creator_non_comic_work

    @source.setter
    def source(self, value):
        self.creator_non_comic_work = value

    def _pre_initial_save(self, fork=False, fork_source=None,
                          exclude=frozenset(), **kwargs):
        self.work_years = self.creator_non_comic_work.display_years()

    def _do_complete_added_revision(self, creator):
        self.creator = creator

    def _do_create_dependent_revisions(self, delete=False):
        data_sources = self.creator_non_comic_work.data_source.all()
        reserve_data_sources(data_sources, self.changeset, self, delete)

    def _save_work_years(self, ncw, year, year_uncertain):
        ncw_year, created = NonComicWorkYear.objects\
          .get_or_create(non_comic_work=ncw, work_year=year)
        ncw_year.work_year_uncertain = year_uncertain
        ncw_year.save()
        if not created:
            self.existing_years.remove(ncw_year.id)

    def _post_save_object(self, changes):
        if self.work_years:
            ncw = self.creator_non_comic_work
            self.existing_years = list(NonComicWorkYear.objects
                                       .filter(non_comic_work=ncw)
                                       .values_list('id', flat=True))
            for year in self.work_years.split(';'):
                range_split = year.split('-')
                if len(range_split) == 2:
                    year_began = _check_year(range_split[0])
                    year_end = _check_year(range_split[1])
                    if year_began > year_end:
                        raise ValueError

                    self._save_work_years(ncw, year_began,
                                          '?' in range_split[0])
                    self._save_work_years(ncw, year_end,
                                          '?' in range_split[1])

                    if '?' in range_split[1] and '?' in range_split[0]:
                        years_uncertain = True
                    else:
                        years_uncertain = False
                    for i in range(year_began + 1, year_end):
                        self._save_work_years(ncw, i, years_uncertain)
                else:
                    year_number = _check_year(year)
                    self._save_work_years(ncw, year_number, '?' in year)

            # remove years which are not present in value anymore
            for i in self.existing_years:
                ncw_year = NonComicWorkYear.objects.get(id=i)
                ncw_year.delete()

    def get_absolute_url(self):
        if self.creator_non_comic_work is None:
            return "/creator_non_comic_work/revision/%i/preview" % self.id
        return self.creator_non_comic_work.get_absolute_url()

    def __str__(self):
        return '%s: %s' % (str(self.creator),
                           str(self.publication_title))

    # #####################################################################
    # Old methods. t.b.c, if deprecated.

    _base_field_list = ['work_type',
                        'publication_title',
                        'employer_name',
                        'work_title',
                        'work_role',
                        'work_years',
                        'work_urls',
                        'notes',
                        ]

    def _field_list(self):
        return self._base_field_list

    def _get_blank_values(self):
        return {
            'work_type': '',
            'publication_title': '',
            'employer_name': '',
            'work_title': '',
            'work_role': '',
            'work_years': '',
            'work_urls': '',
            'notes': '',
        }

    def _imps_for(self, field_name):
        if field_name in self._base_field_list:
            return 1
        return 0


class PreviewCreatorNonComicWork(CreatorNonComicWork):
    class Meta:
        proxy = True

    def display_years(self):
        return self.revision.work_years

    @property
    def data_source(self):
        # sources removed in this changeset are deleted on approval
        return DataSourceRevision.objects.filter(
          revision_id=self.revision.id,
          content_type=ContentType.objects.get_for_model(self.revision),
          deleted=False)
