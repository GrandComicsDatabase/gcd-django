# -*- coding: utf-8 -*-
import re
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc
from django.utils.translation import gettext_lazy as _

from django import template

from apps.gcd.templatetags.display import absolute_url, show_story_short
from apps.oi.models import RevisionLock, CTYPES, StoryRevision
from apps.oi.coordinators import issue_revision_modified

register = template.Library()

DOC_URL = 'https://docs.comics.org/wiki/'


# The title and the submit button of the page that adds a record, by the
# name of the record that the view gives to the page.
ADDING_TEXTS = {
    'Publisher': (_('Adding Publisher'), _('Submit New Publisher')),
    'Indicia / Colophon Publisher': (
        _('Adding Indicia / Colophon Publisher'),
        _('Submit New Indicia / Colophon Publisher')),
    'Brand Group': (_('Adding Brand Group'), _('Submit New Brand Group')),
    'Brand Emblem': (_('Adding Brand Emblem'), _('Submit New Brand Emblem')),
    'Printer': (_('Adding Printer'), _('Submit New Printer')),
    'Indicia Printer': (_('Adding Indicia Printer'),
                        _('Submit New Indicia Printer')),
    'Series': (_('Adding Series'), _('Submit New Series')),
    'Issue': (_('Adding Issue'), _('Submit New Issue')),
    'Issues': (_('Adding Issues'), _('Submit New Issues')),
    'Variant Issue': (_('Adding Variant Issue'),
                      _('Submit New Variant Issue')),
    'Story': (_('Adding Story'), _('Submit New Story')),
    'Feature': (_('Adding Feature'), _('Submit New Feature')),
    'Feature Logo': (_('Adding Feature Logo'), _('Submit New Feature Logo')),
    'Relation with Feature': (_('Adding Relation with Feature'),
                              _('Submit New Relation with Feature')),
    'StoryArc': (_('Adding StoryArc'), _('Submit New StoryArc')),
    'Relation with Story Arc': (_('Adding Relation with Story Arc'),
                                _('Submit New Relation with Story Arc')),
    'Universe': (_('Adding Universe'), _('Submit New Universe')),
    'Character': (_('Adding Character'), _('Submit New Character')),
    'Relation with Character': (_('Adding Relation with Character'),
                                _('Submit New Relation with Character')),
    'Group': (_('Adding Group'), _('Submit New Group')),
    'Relation with Group': (_('Adding Relation with Group'),
                            _('Submit New Relation with Group')),
    'Group Membership for a Character': (
        _('Adding Group Membership for a Character'),
        _('Submit New Group Membership for a Character')),
    'Group Member': (_('Adding Group Member'), _('Submit New Group Member')),
    'Award': (_('Adding Award'), _('Submit New Award')),
    'Award of a Creator': (_('Adding Award of a Creator'),
                           _('Submit New Award of a Creator')),
    'Creator': (_('Adding Creator'), _('Submit New Creator')),
    'Signature of a Creator': (_('Adding Signature of a Creator'),
                               _('Submit New Signature of a Creator')),
    'Relation with Creator': (_('Adding Relation with Creator'),
                              _('Submit New Relation with Creator')),
    'School of a Creator': (_('Adding School of a Creator'),
                            _('Submit New School of a Creator')),
    'School Degree of a Creator': (
        _('Adding School Degree of a Creator'),
        _('Submit New School Degree of a Creator')),
    'Membership of a Creator': (_('Adding Membership of a Creator'),
                                _('Submit New Membership of a Creator')),
    'Art Influence of a Creator': (
        _('Adding Art Influence of a Creator'),
        _('Submit New Art Influence of a Creator')),
    'Non Comic Work of a Creator': (
        _('Adding Non Comic Work of a Creator'),
        _('Submit New Non Comic Work of a Creator')),
}

# The name that the view gives to the page that adds the use of a brand
# emblem at a publisher, and its title and submit button.
BRAND_USE_NAME = re.compile(r'^BrandUse for (?P<brand>.*) at '
                            r'(?P<publisher>.*)$', re.DOTALL)
BRAND_USE_TEXTS = (_('Adding BrandUse for %(brand)s at %(publisher)s'),
                   _('Submit New BrandUse for %(brand)s at %(publisher)s'))

# The headings of the pages that add a record with more information, by
# the form of the information that the view gives and the name of the
# record; the first form that fits is used.
ADDING_HEADINGS = (
    (re.compile(r'^to (?P<series>.*)$', re.DOTALL),
     {'Issue': _('Adding Issue to %(series)s'),
      'Issues': _('Adding Issues to %(series)s')}),
    (re.compile(r'^of (?P<issue>.*) and edit both$', re.DOTALL),
     {'Variant Issue': _('Adding Variant Issue of %(issue)s and edit '
                         'both')}),
    (re.compile(r'^of (?P<issue>.*)$', re.DOTALL),
     {'Variant Issue': _('Adding Variant Issue of %(issue)s')}),
)

# The information that the view gives to the page that adds a received
# award, and the kinds of record that receive an award.
RECEIVED_AWARD_INFO = re.compile(
  r'^the Award: (?P<award>.*?) for (?P<kind>Story|Issue|Series): '
  r'(?P<recipient>.*)$', re.DOTALL)
RECEIVED_AWARD_KINDS = {
    'Story': _('Story'),
    'Issue': _('Issue'),
    'Series': _('Series'),
}

# The submit buttons whose label is not "Submit New" and the name of the
# record, by the label and the name that the view gives.
ADDING_BUTTONS = {
    ('Save New', 'Variant Issue'): _('Save New Variant Issue'),
    ('Save', 'Story'): _('Save Story'),
    ('Submit new received award', ''): _('Submit new received award'),
    ('Submit bulk change', 'Issues'): _('Submit bulk change Issues'),
}

# The labels of the second submit button of the page that adds an issue.
COPY_FROM_PREDECESSOR = 'Submit New Issue And Copy From Predecessor'
EDIT_WITH_BASE = re.compile(r'^Save New Variant Issue For \*(?P<issue>.*)\* '
                            r'And Edit Both$', re.DOTALL)

# The labels of the scans of an issue on the page that edits it, by the
# label of the model.
SCAN_LABELS = {
    'Indicia Scan': _('Indicia Scan'),
    'Statement of Ownership Scan': _('Statement of Ownership Scan'),
}


def _adding_texts(object_name):
    """
    Return the title and the submit button of the page that adds the record
    named object_name, or None for a name that no table has.
    """
    if object_name in ADDING_TEXTS:
        return ADDING_TEXTS[object_name]
    match = BRAND_USE_NAME.match(object_name or '')
    if match:
        return tuple(text % match.groupdict() for text in BRAND_USE_TEXTS)
    return None


@register.simple_tag
def adding_title(object_name):
    """
    Return the title of the page that adds the record named object_name,
    in the language of the page.
    """
    texts = _adding_texts(object_name)
    if texts:
        return texts[0]
    return 'Adding %s' % object_name


@register.simple_tag
def adding_heading(object_name, extra_adding_info):
    """
    Return the heading of the page that adds the record named object_name,
    with the extra information that the view gives, in the language of
    the page.
    """
    extra_adding_info = str(extra_adding_info or '')
    if not extra_adding_info:
        return adding_title(object_name)
    match = RECEIVED_AWARD_INFO.match(extra_adding_info)
    if not object_name and match:
        values = match.groupdict()
        values['kind'] = RECEIVED_AWARD_KINDS[values['kind']]
        return _('Adding the Award: %(award)s for %(kind)s: '
                 '%(recipient)s') % values
    for form, headings in ADDING_HEADINGS:
        match = form.match(extra_adding_info)
        if match and object_name in headings:
            return headings[object_name] % match.groupdict()
    return 'Adding %s %s' % (object_name, extra_adding_info)


@register.simple_tag
def adding_button(action_label, object_name):
    """
    Return the label of the submit button of the page that adds or changes
    the records named object_name, in the language of the page.
    """
    if (action_label, object_name or '') in ADDING_BUTTONS:
        return ADDING_BUTTONS[(action_label, object_name or '')]
    texts = _adding_texts(object_name)
    if texts and action_label in ('Submit new', 'Submit New'):
        return texts[1]
    return '%s %s' % (action_label, object_name)


@register.simple_tag
def adding_alternative(alternative_label):
    """
    Return the label of the second submit button of the page that adds an
    issue, in the language of the page.
    """
    if alternative_label == COPY_FROM_PREDECESSOR:
        return _('Submit New Issue And Copy From Predecessor')
    match = EDIT_WITH_BASE.match(alternative_label or '')
    if match:
        return _('Save New Variant Issue For *%(issue)s* And Edit '
                 'Both') % match.groupdict()
    return alternative_label


@register.simple_tag
def scan_label(label):
    """Return the label of a scan of an issue in the language of the page."""
    return SCAN_LABELS.get(str(label), label)


@register.simple_tag
def queue_section_count(section):
    if 'pending_count' in section:
        return section['pending_count']
    return section['changesets'].count()


@register.filter
def header_link(changeset):
    if changeset.inline():
        revision = changeset.inline_revision()
    else:
        if changeset.issuerevisions.count():
            revision = changeset.issuerevisions.all()[0]
        elif changeset.change_type == CTYPES['series_bond']:
            revision = changeset.seriesbondrevisions.get()
        else:
            raise NotImplementedError

    if changeset.change_type in [CTYPES['publisher'], CTYPES['printer'],
                                 CTYPES['award'], CTYPES['character'],
                                 CTYPES['group'], CTYPES['creator'],
                                 CTYPES['universe'], CTYPES['story_arc']]:
        return absolute_url(revision)
    elif changeset.change_type in [CTYPES['brand_group'],
                                   CTYPES['indicia_publisher'],
                                   CTYPES['indicia_printer']]:
        return mark_safe('%s : %s' % (absolute_url(revision.parent),
                                      absolute_url(revision)))
    elif changeset.change_type == CTYPES['brand']:
        header_link = ''
        if revision.parent:
            return mark_safe('%s : %s' % (absolute_url(revision.parent),
                                          absolute_url(revision)))
        for group in revision.group.all():
            header_link += absolute_url(group) + '; '
        header_link = header_link[:-2]
        return mark_safe('%s : %s' % (header_link, absolute_url(revision)))
    elif changeset.change_type == CTYPES['brand_use']:
        return mark_safe(_('%(emblem)s at %(publisher)s (%(year)s)') % {
          'emblem': absolute_url(revision.emblem),
          'publisher': absolute_url(revision.publisher),
          'year': revision.year_began})
    elif changeset.change_type == CTYPES['series']:
        if revision.previous() and (revision.previous().publisher !=
                                    revision.publisher):
            publisher_string = '<span class="comparison_highlight">%s</span>'\
              % absolute_url(revision.publisher)
        else:
            publisher_string = absolute_url(revision.publisher)
        return mark_safe('%s (%s)' %
                         (absolute_url(revision), publisher_string))
    elif changeset.change_type in [CTYPES['cover'],
                                   CTYPES['issue'],
                                   CTYPES['variant_add'],
                                   CTYPES['two_issues']]:
        if changeset.change_type == CTYPES['variant_add']:
            # second issue revision is base issue and does exist in any case
            revision = changeset.issuerevisions.all()[1]
        if changeset.change_type == CTYPES['two_issues']:
            revision = changeset.issuerevisions.all()[0]
        series_url = absolute_url(revision.issue.series)
        pub_url = absolute_url(revision.issue.series.publisher)
        issue_url = revision.issue.get_absolute_url()
        issue_num = revision.issue.display_number
        header_link = mark_safe('%s (%s) <a href="%s">%s</a>' % (series_url,
                                                                 pub_url,
                                                                 issue_url,
                                                                 issue_num))
        if changeset.change_type == CTYPES['two_issues']:
            revision = changeset.issuerevisions.all()[1]
            series_url = absolute_url(revision.issue.series)
            pub_url = absolute_url(revision.issue.series.publisher)
            issue_url = revision.issue.get_absolute_url()
            issue_num = revision.issue.display_number
            second_link = '%s (%s) <a href="%s">%s</a>' % (
              series_url, pub_url, issue_url, issue_num)
            header_link = mark_safe(_('%(first)s and %(second)s') % {
              'first': header_link, 'second': second_link})
        if changeset.change_type == CTYPES['cover']:
            if revision.issue.variant_name:
                header_link += mark_safe(' [%s]' %
                                         esc(revision.issue.variant_name))
        if changeset.change_type == CTYPES['issue']:
            if revision.variant_name:
                header_link += mark_safe(' [%s]' % esc(revision.variant_name))
        return header_link

    elif changeset.change_type == CTYPES['issue_add']:
        series_url = absolute_url(revision.series)
        pub_url = absolute_url(revision.series.publisher)

        # get first skeleton's display num
        revision = changeset.issuerevisions.order_by('revision_sort_code')[0]
        issue_num = revision.display_number
        if revision.issue:
            # if it's been approved, make it a link to real issue
            issue_num = '<a href="%s">%s</a>' % \
                        (revision.issue.get_absolute_url(), issue_num)

        if changeset.issuerevisions.count() > 1:
            # if it was a bulk skeleton, do same for last issue number
            last_revision = \
              changeset.issuerevisions.order_by('-revision_sort_code')[0]
            last_issue_num = last_revision.display_number
            if last_revision.issue:
                last_issue_num = '<a href="%s">%s</a>' % \
                  (last_revision.issue.get_absolute_url(), last_issue_num)
            issue_num = '%s - %s' % (issue_num, last_issue_num)

        return mark_safe('%s (%s) %s' % (series_url, pub_url, issue_num))
    elif changeset.change_type in [CTYPES['feature'], CTYPES['feature_logo']]:
        return mark_safe('%s' % (absolute_url(revision)))
    elif changeset.change_type == CTYPES['image']:
        return absolute_url(revision.object)
    elif changeset.change_type == CTYPES['creator_signature']:
        return mark_safe('%s' % (absolute_url(revision.creator)))
    elif changeset.change_type == CTYPES['creator_art_influence']:
        return mark_safe('%s : %s' %
                         (absolute_url(revision.creator),
                          absolute_url(revision)))
    elif changeset.change_type == CTYPES['received_award']:
        return mark_safe('%s : %s' %
                         (absolute_url(revision.recipient),
                          absolute_url(revision)))
    elif changeset.change_type == CTYPES['creator_membership']:
        return mark_safe('%s : %s' %
                         (absolute_url(revision.creator),
                          absolute_url(revision)))
    elif changeset.change_type == CTYPES['creator_non_comic_work']:
        return mark_safe('%s : %s' %
                         (absolute_url(revision.creator),
                          absolute_url(revision)))
    elif changeset.change_type == CTYPES['creator_relation']:
        return mark_safe('%s : %s' %
                         (absolute_url(revision.from_creator),
                          absolute_url(revision.to_creator)))
    elif changeset.change_type == CTYPES['creator_school']:
        return mark_safe('%s : %s' %
                         (absolute_url(revision.creator),
                          absolute_url(revision)))
    elif changeset.change_type == CTYPES['creator_degree']:
        return mark_safe('%s : %s' %
                         (absolute_url(revision.creator),
                          absolute_url(revision)))
    else:
        return ''


def check_for_modified(changeset, clearing_weeks):
    # at least another week to go
    if datetime.now(timezone.utc) - changeset.created < \
       timedelta(weeks=clearing_weeks-1):
        changeset.expires = changeset.created + \
          timedelta(weeks=clearing_weeks)
        return False
    # at max three weeks extensions
    if datetime.now(timezone.utc) - changeset.created > \
       timedelta(weeks=clearing_weeks+2):
        changeset.expires = changeset.created + \
          timedelta(weeks=clearing_weeks+3)
        return True
    # was there an edit to the issue in the last week
    modified = issue_revision_modified(changeset)
    if modified > changeset.created + \
       timedelta(weeks=clearing_weeks-1):
        changeset.expires = modified + timedelta(weeks=1)
    else:
        # in last week with no recent changes
        changeset.expires = changeset.created + \
            timedelta(weeks=clearing_weeks)
    return True


@register.filter
def is_overdue(changeset):
    # TODO touch this after the changeset refactor
    if changeset.change_type in [CTYPES['publisher'],
                                 CTYPES['brand'],
                                 CTYPES['indicia_publisher'],
                                 CTYPES['series']]:
        changeset.expires = changeset.created + \
          timedelta(days=settings.RESERVE_NON_ISSUE_DAYS)
        if (datetime.now(timezone.utc) - changeset.created >
                timedelta(days=settings.RESERVE_NON_ISSUE_DAYS/2)):
            return mark_safe("class='text-red-700'")
    # TODO these likely should be treated as above
    elif changeset.change_type not in [CTYPES['issue'],
                                       CTYPES['two_issues'],
                                       CTYPES['variant_add']]:
        changeset.expires = changeset.created + \
          timedelta(weeks=settings.RESERVE_ISSUE_WEEKS)
        if datetime.now(timezone.utc) - changeset.created > \
                timedelta(weeks=settings.RESERVE_ISSUE_WEEKS-1):
            return mark_safe("class='text-red-700'")
    elif changeset.issuerevisions.earliest('created').issue and \
        changeset.issuerevisions.earliest('created').issue.revisions.count() \
            > 2:
        if check_for_modified(changeset, settings.RESERVE_ISSUE_WEEKS):
            return mark_safe("class='text-red-700'")
    else:
        if check_for_modified(changeset, settings.RESERVE_ISSUE_INITIAL_WEEKS):
            return mark_safe("class='text-red-700'")
    return ""


@register.filter
def is_locked(object):
    return RevisionLock.objects.filter(
           object_id=object.id,
           content_type=ContentType.objects.get_for_model(object)).first()


@register.filter
def show_doc_link(doc_links, field):
    if field in doc_links:
        return mark_safe(
          ' <a href="%s%s" target=_blank>[?]</a>' % (DOC_URL,
                                                     doc_links[field]))
    else:
        return ""


@register.filter
def show_revision_short(revision, markup=True):
    if revision is None:
        return ''
    if isinstance(revision, StoryRevision):
        return show_story_short(revision, markup=markup)
    return str(revision)


@register.filter
def link_other_reprint(reprint, is_source):
    if is_source:
        if reprint.target:
            text = _('%(story)s <br> of %(issue)s') % {
              'story': '<a href="%s">%s</a>' % (
                reprint.target.get_absolute_url(),
                show_story_short(reprint.target)),
              'issue': reprint.target.issue.full_name()}
        elif reprint.target_issue:
            text = '<a href="%s">%s</a>' % \
                     (reprint.target_issue.get_absolute_url(),
                      reprint.target_issue.full_name())
        else:
            text = '%s' % reprint
    else:
        if reprint.origin:
            text = _('%(story)s <br> of %(issue)s') % {
              'story': '<a href="%s">%s</a>' % (
                reprint.origin.get_absolute_url(),
                show_story_short(reprint.origin)),
              'issue': reprint.origin.issue.full_name()}
        elif reprint.origin_issue:
            text = '<a href="%s">%s</a>' % \
                     (reprint.origin_issue.get_absolute_url(),
                      reprint.origin_issue.full_name())
        else:
            text = '%s' % reprint
    return mark_safe(text)
