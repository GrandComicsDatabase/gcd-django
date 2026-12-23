# -*- coding: utf-8 -*-
from decimal import Decimal
from stdnum import ean as stdean
from stdnum import isbn as stdisbn

from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc
from django.conf import settings

from django import template
from django import urls as urlresolvers
from django.utils.http import url_has_allowed_host_and_scheme
from django.template.defaultfilters import title
from django.utils.translation import gettext, gettext_lazy, pgettext_lazy

from apps.oi import states
from apps.oi.models import CTYPES
from apps.gcd.templatetags.credits import show_page_count
from apps.gcd.models import Creator, CreatorMembership, ReceivedAward, \
                                    CreatorArtInfluence, CreatorNonComicWork, \
                                    CreatorDegree, CreatorRelation, \
                                    CreatorSchool, CreatorSignature, Award
from apps.gcd.models import Publisher, IndiciaPublisher, Brand, BrandGroup, \
                            Series, Issue, Cover, Image, \
                            Feature, FeatureLogo, \
                            StoryArc, Printer, IndiciaPrinter, \
                            Character, Group, CharacterRelation, \
                            GroupRelation, GroupMembership, Universe, \
                            INDEXED, SeriesBond, BOND_TRACKING, \
                            SUBNUMBER_TRACKING, MERGE_TRACKING, REBOOT_TRACKING
from apps.gcd.views.covers import get_image_tag

register = template.Library()

STATE_CSS_NAME = {
    states.UNRESERVED: 'available',
    states.BASELINE: 'baseline',
    states.OPEN: 'editing',
    states.PENDING: 'pending',
    states.DISCUSSED: 'discussed',
    states.REVIEWING: 'reviewing',
    states.APPROVED: 'approved',
    states.DISCARDED: 'discarded',
}


@register.simple_tag(takes_context=True)
def back_url(context):
    """
    Where the Go Back button of indexer/error.html leads.

    The page the user came from, when the referrer is a page of this site;
    a redirect keeps the referrer, so after render_error it is still the
    page before the error. Else the back_url the view puts in the context
    (e.g. the edit page of a change for a refused submit), when it is a
    page of this site too. Else, and without a request, the home page.
    So the button never opens a page of another site.
    """
    home = urlresolvers.reverse('home')
    request = context.get('request')
    if request is None:
        return home
    for url in (request.META.get('HTTP_REFERER', ''),
                context.get('back_url', '')):
        if url_has_allowed_host_and_scheme(
           url, allowed_hosts={request.get_host()},
           require_https=request.is_secure()):
            return url
    return home


@register.filter(name='split')
def split(value):
    if value:
        return value.split(';')
    else:
        return ''


@register.filter
def absolute_url(item, popup=None, descriptor=''):
    if item is not None and hasattr(item, 'get_absolute_url'):
        if descriptor == '':
            descriptor = esc(item)
        if popup and not settings.FAKE_IMAGES:
            image_link = '<span class="image_popup opacity-0 ease-in-out ' \
                         'delay-100 duration-300 absolute transition-opacity' \
                         ' group-hover:opacity-100 pointer-events-none"> '\
                         '<img src="%s"></span>' \
                         % popup.thumbnail_url
            return mark_safe('<a href="%s" class="group">%s%s</a>' %
                             (item.get_absolute_url(), descriptor, image_link))
        else:
            return mark_safe('<a href="%s">%s</a>' %
                             (item.get_absolute_url(), descriptor))
    return ''


@register.filter
def cover_image_tag(cover, size_alt_text):
    size, alt_text = size_alt_text.split(',')
    return get_image_tag(cover, alt_text, int(size))


@register.filter
def show_story_short(story, no_number=False, markup=True):
    """
    The short line of a sequence: number, title, feature, type and page
    count, as the lists of sequences on the pages of a change and the name
    of a sequence show it. The words for a missing title, feature or page
    count follow the language of the page.
    """
    if no_number:
        story_line = ''
    else:
        story_line = '%s.' % story.sequence_number

    if story.title or story.first_line:
        title = story.show_title(True)
    else:
        if markup:
            title = mark_safe('<span class="italic">%s</span>'
                              % esc(gettext('no title')))
        else:
            title = gettext('no title')
    if story.has_feature():
        if markup:
            story_line = '%s %s (%s)' % (esc(story_line), esc(title),
                                         esc(story.show_feature()))
        else:
            story_line = '%s %s (%s)' % (story_line, title,
                                         story.show_feature_as_text())
    else:
        if markup:
            story_line = '%s %s (%s)' % (
              esc(story_line),
              title,
              '<span class="italic">%s</span>' % esc(gettext('no feature')))
        else:
            story_line = '%s %s (%s)' % (esc(story_line), title,
                                         gettext('no feature'))

    story_line = '%s %s' % (story_line, story.type)
    page_count = show_page_count(story)
    if page_count:
        story_line += ', %sp' % page_count
    else:
        if markup:
            story_line += '<span class="italic"> %s</span>' % esc(
              gettext('no page count'))
        else:
            story_line += gettext('no page count')
    if markup:
        return mark_safe(story_line)
    else:
        return story_line


@register.filter
def show_volume(issue):
    if issue.no_volume:
        return ''
    if issue.volume == '':
        return '?'
    if issue.volume_not_printed:
        return '[%s]' % issue.volume
    return issue.volume


@register.filter
def show_issue_number(issue_number):
    """
    Return issue number.
    """
    return mark_safe('<span class="issue_number">' + esc(issue_number) +
                     '</span>')


def show_one_barcode(_barcode):
    """
    display barcode, if two parts display separated.
    """

    # remove space and hyphens
    try:
        barcode = str(_barcode).replace('-', '').replace(' ', '')
        int(barcode)
    except ValueError:
        return _barcode

    if len(barcode) > 16:
        # if extra 5 digits remove them (EAN 5)
        first = barcode[:-5]
        if stdean.is_valid(first):
            return '%s %s' % (first, barcode[-5:])
    elif len(barcode) > 13:
        # if extra 2 digits remove them (EAN 2)
        first = barcode[:-2]
        if stdean.is_valid(first):
            return '%s %s' % (first, barcode[-2:])

    return barcode


@register.filter
def show_barcode(_barcode):
    barcode = ''
    for code in _barcode.split(';'):
        barcode += show_one_barcode(code) + '; '
    if barcode:
        # chop trailing '; '
        return barcode[:-2]


@register.filter
def show_isbn(_isbn):
    isbn = ''
    for code in _isbn.split(';'):
        if stdisbn.is_valid(code):
            isbn += stdisbn.format(code) + '; '
        else:
            isbn += code + '; '
    if isbn:
        # chop trailing '; '
        return isbn[:-2]


@register.filter
def show_issue(issue):
    return issue.show_series_and_issue_link()


@register.filter
def show_series_tracking(series):
    """
    The lines of the Tracking block of a series page, one for each bond
    of numbering, merge or reboot, in the language of the page: "numbering
    continues in Cowboy Comics", "merges after 12 into Cowboy Comics #13".
    The texts of the series and issues at the other end are links, and a
    note of a bond follows its line.
    """
    tracking_line = ""
    if not series.has_series_bonds():
        return mark_safe(tracking_line)

    srbonds = series.series_relative_bonds(bond_type__id__in=BOND_TRACKING)
    srbonds.sort()

    # See if we have any notes between links, because we'll format differently
    # for that.  However, if only the last link has a note, we don't care
    # because there's no following note for it to crowd up against.
    has_interior_notes = False
    for srbond in srbonds[0:-1]:
        if srbond.bond.notes:
            has_interior_notes = True
            break

    for srbond in srbonds:
        # Each text is one whole message, so that a translator can put the
        # words in the order of the language.
        if series == srbond.bond.target:
            near_issue_text = gettext('with %(number)s')
            far_issue_text = gettext('from %(issue)s')
            far_series_text = gettext('from %(series)s')
        elif series == srbond.bond.origin:
            near_issue_text = gettext('after %(number)s')
            if srbond.bond.bond_type.id in MERGE_TRACKING:
                far_issue_text = gettext('into %(issue)s')
                far_series_text = gettext('into %(series)s')
            else:
                far_issue_text = gettext('with %(issue)s')
                far_series_text = gettext('in %(series)s')
        else:
            # Wait, why are we here?  Should we assert on this?
            continue

        if srbond.bond.bond_type.id == SUBNUMBER_TRACKING:
            kind = gettext('subnumbering continues')
        elif srbond.bond.bond_type.id in MERGE_TRACKING:
            kind = gettext('merges')
        elif srbond.bond.bond_type.id in REBOOT_TRACKING:
            kind = gettext('reboots')
        else:
            kind = gettext('numbering continues')
        tracking_line += '<li> %s ' % esc(kind)
        if (srbond.near_issue != srbond.near_issue_default):
            tracking_line += '%s ' % (esc(near_issue_text) % {
                'number': srbond.near_issue.display_number})
        if srbond.has_explicit_far_issue:
            tracking_line += esc(far_issue_text) % {
                'issue': srbond.far_issue.full_name_with_link()}
        else:
            tracking_line += esc(far_series_text) % {
                'series': srbond.far_series.full_name_with_link()}

        if srbond.bond.notes:
            tracking_line += (
                '<dl class="bond_notes"><dt>%s</dt><dd>%s</dd></dl>' %
                (esc(gettext('Note:')), esc(srbond.bond.notes)))
        elif has_interior_notes:
            # Put in a blank dl to make the spacing uniform.
            tracking_line += '<dl></dl>'

    return mark_safe(tracking_line)


@register.filter
def show_indicia_pub(issue):
    if issue.indicia_publisher is None:
        if issue.indicia_pub_not_printed:
            ip_url = '[none printed]'
        else:
            ip_url = '?'
    else:
        ip_url = '<a href=\"%s\">%s</a>' % \
          (issue.indicia_publisher.get_absolute_url(), issue.indicia_publisher)
        if issue.indicia_pub_not_printed:
            ip_url += ' [not printed on item]'
    return mark_safe(ip_url)


@register.filter
def index_status_color(issue):
    """
    Color for issue indexing status. If clauses arranged in order of most
    likely case to least.
    """
    if hasattr(issue, '_series_detail_active_revision_state'):
        revision_state = issue._series_detail_active_revision_state
    else:
        from apps.oi.templatetags.editing import is_locked

        revision_state = None
        if is_locked(issue):
            active = issue.revisions.get(changeset__state__in=states.ACTIVE)
            revision_state = active.changeset.state

    if revision_state is not None:
        if revision_state == states.OPEN:
            return 'bg-red-400'
        else:
            return 'bg-yellow-400'
    elif issue.is_indexed == INDEXED['full']:
        return 'bg-green-600'
    elif issue.is_indexed in [INDEXED['partial'], INDEXED['ten_percent']]:
        return 'bg-green-400'
    elif issue.is_indexed == INDEXED['some_data']:
        return 'bg-green-200'
    else:
        return ''


@register.filter
def issue_image_status_color(issue):
    """
    Color for issue image resources status.
    """
    if issue.sum_scans_code == 1:
        return 'bg-indigo-200'
    elif issue.sum_scans_code is None:
        return ''
    elif issue.sum_scans_code == 2:
        return 'bg-cyan-400'
    else:
        return 'bg-green-600'


# TODO: move to an oi-templatetags file
@register.filter
def show_revision_type(cover):
    """
    The tag of an uploaded cover in the pending covers, in the language
    of the page: what the upload does to the covers of its issue.
    """
    if cover.deleted:
        return gettext('[DELETED]')
    if cover.cover:
        if cover.cover.marked:
            return gettext('[REPLACEMENT]')
        else:
            return gettext('[SUGGESTED REPLACEMENT]')
    if cover.changeset.issuerevisions.count():
        return gettext('[VARIANT]')
    if cover.issue.has_covers():
        return gettext('[ADDITIONAL]')
    return gettext('[ADDED]')


# The line of the change history for an added record, by the name that
# the revisions give to its kind: one sentence for each kind, so that each
# language can say it in its own words.
ADDED_TEXTS = {
    'issue': gettext_lazy('Issue added'),
    'series': gettext_lazy('Series added'),
    'series_bond': gettext_lazy('Series Bond added'),
    'publisher': gettext_lazy('Publisher added'),
    'brand': gettext_lazy('Brand added'),
    'brand_group': gettext_lazy('Brand Group added'),
    'indicia_publisher': gettext_lazy('Indicia Publisher added'),
    'printer': gettext_lazy('Printer added'),
    'indicia_printer': gettext_lazy('Indicia Printer added'),
    'story_arc': gettext_lazy('Story Arc added'),
    'feature': gettext_lazy('Feature added'),
    'feature_logo': gettext_lazy('Feature Logo added'),
    'universe': gettext_lazy('Universe added'),
    'character': gettext_lazy('Character added'),
    'group': gettext_lazy('Group added'),
    'character_relation': gettext_lazy('Character Relation added'),
    'group_relation': gettext_lazy('Group Relation added'),
    'group_membership': gettext_lazy('Group Membership added'),
    'award': gettext_lazy('Award added'),
    'received_award': gettext_lazy('Received Award added'),
    'creator': gettext_lazy('Creator added'),
    'creator_membership': gettext_lazy('Creator Membership added'),
    'creator_art_influence': gettext_lazy('Creator Art Influence added'),
    'creator_degree': gettext_lazy('Creator Degree added'),
    'creator_non_comic_work': gettext_lazy('Creator Non Comic Work added'),
    'creator_relation': gettext_lazy('Creator Relation added'),
    'creator_school': gettext_lazy('Creator School added'),
    'creator_signature': gettext_lazy('Creator Signature added'),
}

# The line of the change history for a deleted record, by kind.
DELETED_TEXTS = {
    'issue': gettext_lazy('Issue deleted'),
    'series': gettext_lazy('Series deleted'),
    'series_bond': gettext_lazy('Series Bond deleted'),
    'publisher': gettext_lazy('Publisher deleted'),
    'brand': gettext_lazy('Brand deleted'),
    'brand_group': gettext_lazy('Brand Group deleted'),
    'indicia_publisher': gettext_lazy('Indicia Publisher deleted'),
    'printer': gettext_lazy('Printer deleted'),
    'indicia_printer': gettext_lazy('Indicia Printer deleted'),
    'story_arc': gettext_lazy('Story Arc deleted'),
    'feature': gettext_lazy('Feature deleted'),
    'feature_logo': gettext_lazy('Feature Logo deleted'),
    'universe': gettext_lazy('Universe deleted'),
    'character': gettext_lazy('Character deleted'),
    'group': gettext_lazy('Group deleted'),
    'character_relation': gettext_lazy('Character Relation deleted'),
    'group_relation': gettext_lazy('Group Relation deleted'),
    'group_membership': gettext_lazy('Group Membership deleted'),
    'award': gettext_lazy('Award deleted'),
    'received_award': gettext_lazy('Received Award deleted'),
    'creator': gettext_lazy('Creator deleted'),
    'creator_membership': gettext_lazy('Creator Membership deleted'),
    'creator_art_influence': gettext_lazy('Creator Art Influence deleted'),
    'creator_degree': gettext_lazy('Creator Degree deleted'),
    'creator_non_comic_work': gettext_lazy('Creator Non Comic Work deleted'),
    'creator_relation': gettext_lazy('Creator Relation deleted'),
    'creator_school': gettext_lazy('Creator School deleted'),
    'creator_signature': gettext_lazy('Creator Signature deleted'),
}

# The label of each field of a revision on the compare page and in the
# change history, by the name of the field. The label of the editor
# credit takes the context of the credit, as on the issue and story
# pages, so it is not the menu entry Editing.
FIELD_LABELS = {
    'abstract': gettext_lazy('Abstract'),
    'after': gettext_lazy('Add Issue After'),
    'award': gettext_lazy('Award'),
    'award_name': gettext_lazy('Award Name'),
    'award_year': gettext_lazy('Award Year'),
    'award_year_uncertain': gettext_lazy('Award Year Uncertain'),
    'barcode': gettext_lazy('Barcode'),
    'binding': gettext_lazy('Binding'),
    'bio': gettext_lazy('Bio'),
    'birth_city': gettext_lazy('Birth City'),
    'birth_city_uncertain': gettext_lazy('Birth City Uncertain'),
    'birth_country': gettext_lazy('Birth Country'),
    'birth_country_uncertain': gettext_lazy('Birth Country Uncertain'),
    'birth_date': gettext_lazy('Birth Date'),
    'birth_province': gettext_lazy('Birth Province'),
    'birth_province_uncertain': gettext_lazy('Birth Province Uncertain'),
    'bond_type': gettext_lazy('Bond Type'),
    'brand_emblem': gettext_lazy('Brand Emblem'),
    'character': gettext_lazy('Character'),
    'characters': gettext_lazy('Characters'),
    'color': gettext_lazy('Color'),
    'colors': gettext_lazy('Colors'),
    'country': gettext_lazy('Country'),
    'creator': gettext_lazy('Creator'),
    'creator_name': gettext_lazy('Creator Name'),
    'credit_name': gettext_lazy('Credit Name'),
    'credit_type': gettext_lazy('Credit Type'),
    'credited_as': gettext_lazy('Credited As'),
    'day_on_sale': gettext_lazy('Day On Sale'),
    'death_city': gettext_lazy('Death City'),
    'death_city_uncertain': gettext_lazy('Death City Uncertain'),
    'death_country': gettext_lazy('Death Country'),
    'death_country_uncertain': gettext_lazy('Death Country Uncertain'),
    'death_date': gettext_lazy('Death Date'),
    'death_province': gettext_lazy('Death Province'),
    'death_province_uncertain': gettext_lazy('Death Province Uncertain'),
    'degree': gettext_lazy('Degree'),
    'degree_year': gettext_lazy('Degree Year'),
    'degree_year_uncertain': gettext_lazy('Degree Year Uncertain'),
    'description': gettext_lazy('Description'),
    'designation': gettext_lazy('Designation'),
    'dimensions': gettext_lazy('Dimensions'),
    'disambiguation': gettext_lazy('Disambiguation'),
    'display_volume_with_number': gettext_lazy('Display Volume With Number'),
    'doi': gettext_lazy('Doi'),
    'editing': pgettext_lazy('credit', 'Editing'),
    'employer_name': gettext_lazy('Employer Name'),
    'family_name': gettext_lazy('Family Name'),
    'feature': gettext_lazy('Feature'),
    'feature_logo': gettext_lazy('Feature Logo'),
    'feature_name': gettext_lazy('Feature Name'),
    'feature_type': gettext_lazy('Feature Type'),
    'first_line': gettext_lazy('First Line'),
    'format': gettext_lazy('Format'),
    'from_character': gettext_lazy('From Character'),
    'from_creator': gettext_lazy('From Creator'),
    'from_feature': gettext_lazy('From Feature'),
    'from_group': gettext_lazy('From Group'),
    'from_story_arc': gettext_lazy('From Story Arc'),
    'generic': gettext_lazy('Generic'),
    'genre': gettext_lazy('Genre'),
    'given_name': gettext_lazy('Given Name'),
    'group': gettext_lazy('Group'),
    'group_name': gettext_lazy('Group Name'),
    'group_universe': gettext_lazy('Group Universe'),
    'has_about_comics': gettext_lazy('Has About Comics'),
    'has_barcode': gettext_lazy('Has Barcode'),
    'has_indicia_frequency': gettext_lazy('Has Indicia Frequency'),
    'has_indicia_printer': gettext_lazy('Has Indicia Printer'),
    'has_isbn': gettext_lazy('Has Isbn'),
    'has_issue_title': gettext_lazy('Has Issue Title'),
    'has_publisher_code_number': gettext_lazy('Has Publisher Code Number'),
    'has_rating': gettext_lazy('Has Rating'),
    'has_volume': gettext_lazy('Has Volume'),
    'imprint': gettext_lazy('Imprint'),
    'in_script': gettext_lazy('In Script'),
    'indicia_frequency': gettext_lazy('Indicia Frequency'),
    'indicia_printer': gettext_lazy('Indicia Printer'),
    'indicia_printer_not_printed': gettext_lazy('Indicia Printer Not Printed'),
    'indicia_printer_sourced_by': gettext_lazy('Indicia Printer Sourced By'),
    'indicia_pub_not_printed': gettext_lazy('Indicia Publisher Not Printed'),
    'indicia_publisher': gettext_lazy('Indicia Publisher'),
    'influence_link': gettext_lazy('Influence Link'),
    'influence_name': gettext_lazy('Influence Name'),
    'inks': gettext_lazy('Inks'),
    'is_comics_publication': gettext_lazy('Is Comics Publication'),
    'is_credited': gettext_lazy('Is Credited'),
    'is_current': gettext_lazy('Current?'),
    'is_death': gettext_lazy('Is Death'),
    'is_flashback': gettext_lazy('Is Flashback'),
    'is_master': gettext_lazy('Is Master'),
    'is_official_name': gettext_lazy('Is Official Name'),
    'is_origin': gettext_lazy('Is Origin'),
    'is_signed': gettext_lazy('Is Signed'),
    'is_singleton': gettext_lazy('Is Singleton'),
    'is_sourced': gettext_lazy('Is Sourced'),
    'is_surrogate': gettext_lazy('Surrogate?'),
    'isbn': gettext_lazy('ISBN'),
    'job_number': gettext_lazy('Job Number'),
    'key_date': gettext_lazy('Key Date'),
    'keywords': gettext_lazy('Keywords'),
    'language': gettext_lazy('Language'),
    'leading_article': gettext_lazy('Leading Article'),
    'letters': gettext_lazy('Letters'),
    'link': gettext_lazy('Link'),
    'membership_type': gettext_lazy('Membership Type'),
    'membership_year_began': gettext_lazy('Membership Year Began'),
    'membership_year_began_uncertain':
        gettext_lazy('Membership Year Began Uncertain'),
    'membership_year_ended': gettext_lazy('Membership Year Ended'),
    'membership_year_ended_uncertain':
        gettext_lazy('Membership Year Ended Uncertain'),
    'month_on_sale': gettext_lazy('Month On Sale'),
    'multiverse': gettext_lazy('Multiverse'),
    'name': gettext_lazy('Name'),
    'no_award_name': gettext_lazy('No Award Name'),
    'no_barcode': gettext_lazy('No Barcode'),
    'no_brand': gettext_lazy('No Brand'),
    'no_colors': gettext_lazy('No Colors'),
    'no_editing': gettext_lazy('No Editing'),
    'no_indicia_frequency': gettext_lazy('No Indicia Frequency'),
    'no_inks': gettext_lazy('No Inks'),
    'no_isbn': gettext_lazy('No Isbn'),
    'no_letters': gettext_lazy('No Letters'),
    'no_pencils': gettext_lazy('No Pencils'),
    'no_rating': gettext_lazy('No Rating'),
    'no_script': gettext_lazy('No Script'),
    'no_title': gettext_lazy('No Title'),
    'no_volume': gettext_lazy('No Volume'),
    'notes': gettext_lazy('Notes'),
    'number': gettext_lazy('Number'),
    'number_type': gettext_lazy('Number Type'),
    'on_sale_date_uncertain': gettext_lazy('On Sale Date Uncertain'),
    'organization_name': gettext_lazy('Organization Name'),
    'origin': gettext_lazy('Origin'),
    'origin_issue': gettext_lazy('Origin Issue'),
    'origin_revision': gettext_lazy('Origin Revision'),
    'page_began': gettext_lazy('Page Began'),
    'page_count': gettext_lazy('Page Count'),
    'page_count_uncertain': gettext_lazy('Page Count Uncertain'),
    'page_ended': gettext_lazy('Page Ended'),
    'paper_stock': gettext_lazy('Paper Stock'),
    'parent': gettext_lazy('Parent'),
    'pencils': gettext_lazy('Pencils'),
    'price': gettext_lazy('Price'),
    'publication_date': gettext_lazy('Publication Date'),
    'publication_notes': gettext_lazy('Publication Notes'),
    'publication_title': gettext_lazy('Publication Title'),
    'publication_type': gettext_lazy('Publication Type'),
    'publisher': gettext_lazy('Publisher'),
    'publishing_format': gettext_lazy('Publishing Format'),
    'rating': gettext_lazy('Rating'),
    'relation_type': gettext_lazy('Relation Type'),
    'reprint_notes': gettext_lazy('Reprint Notes'),
    'role': gettext_lazy('Role'),
    'school': gettext_lazy('School'),
    'school_year_began': gettext_lazy('School Year Began'),
    'school_year_began_uncertain': gettext_lazy('School Year Began Uncertain'),
    'school_year_ended': gettext_lazy('School Year Ended'),
    'school_year_ended_uncertain': gettext_lazy('School Year Ended Uncertain'),
    'script': gettext_lazy('Script'),
    'sequence_number': gettext_lazy('Sequence Number'),
    'series': gettext_lazy('Series'),
    'signature': gettext_lazy('Signature'),
    'signed_as': gettext_lazy('Signed As'),
    'site': gettext_lazy('Site'),
    'sort_name': gettext_lazy('Sort Name'),
    'source_description': gettext_lazy('Source Description'),
    'source_type': gettext_lazy('Source Type'),
    'sourced_by': gettext_lazy('Sourced By'),
    'story_arc': gettext_lazy('Story Arc'),
    'synopsis': gettext_lazy('Synopsis'),
    'target': gettext_lazy('Target'),
    'target_issue': gettext_lazy('Target Issue'),
    'target_revision': gettext_lazy('Target Revision'),
    'title': gettext_lazy('Title'),
    'title_inferred': gettext_lazy('Unofficial Title?'),
    'to_character': gettext_lazy('To Character'),
    'to_creator': gettext_lazy('To Creator'),
    'to_feature': gettext_lazy('To Feature'),
    'to_group': gettext_lazy('To Group'),
    'to_story_arc': gettext_lazy('To Story Arc'),
    'tracking_notes': gettext_lazy('Tracking Notes'),
    'type': gettext_lazy('Type'),
    'uncertain': gettext_lazy('Uncertain'),
    'universe': gettext_lazy('Universe'),
    'url': gettext_lazy('URL'),
    'variant_cover_status': gettext_lazy('Variant Cover Status'),
    'variant_name': gettext_lazy('Variant Name'),
    'verse': gettext_lazy('Verse'),
    'volume': gettext_lazy('Volume'),
    'volume_not_printed': gettext_lazy('Volume Not Printed'),
    'whos_who': gettext_lazy('Whos Who'),
    'work_role': gettext_lazy('Work Role'),
    'work_title': gettext_lazy('Work Title'),
    'work_type': gettext_lazy('Work Type'),
    'work_urls': gettext_lazy('Work Urls'),
    'work_years': gettext_lazy('Work Years'),
    'year_began': gettext_lazy('Year Began'),
    'year_began_uncertain': gettext_lazy('Year Began Uncertain'),
    'year_ended': gettext_lazy('Year Ended'),
    'year_ended_uncertain': gettext_lazy('Year Ended Uncertain'),
    'year_first_published': gettext_lazy('Year First Published'),
    'year_first_published_uncertain':
        gettext_lazy('Year First Published Uncertain'),
    'year_joined': gettext_lazy('Year Joined'),
    'year_joined_uncertain': gettext_lazy('Year Joined Uncertain'),
    'year_left': gettext_lazy('Year Left'),
    'year_left_uncertain': gettext_lazy('Year Left Uncertain'),
    'year_on_sale': gettext_lazy('Year On Sale'),
    'year_overall_began': gettext_lazy('Year Overall Began'),
    'year_overall_began_uncertain':
        gettext_lazy('Year Overall Began Uncertain'),
    'year_overall_ended': gettext_lazy('Year Overall Ended'),
    'year_overall_ended_uncertain':
        gettext_lazy('Year Overall Ended Uncertain'),
}


@register.filter
def changed_fields(changeset, object):
    """
    get a human readable list of fields changed in a given approved changeset
    """
    object_class = type(object)
    if object_class is Issue:
        revision = changeset.issuerevisions.get(issue=object.id)
    elif object_class is Series:
        revision = changeset.seriesrevisions.get(series=object.id)
    elif object_class is SeriesBond:
        revision = changeset.seriesbondrevisions.get(series_bond=object.id)
    elif object_class is Publisher:
        revision = changeset.publisherrevisions.get(publisher=object.id)
    elif object_class is Brand:
        revision = changeset.brandrevisions.get(brand=object.id)
    elif object_class is BrandGroup:
        revision = changeset.brandgrouprevisions.get(brand_group=object.id)
    elif object_class is IndiciaPublisher:
        revision = changeset.indiciapublisherrevisions.all()\
                            .get(indicia_publisher=object.id)
    elif object_class is Printer:
        revision = changeset.printerrevisions.all()\
                            .get(printer=object.id)
    elif object_class is IndiciaPrinter:
        revision = changeset.indiciaprinterrevisions.all()\
                            .get(indicia_printer=object.id)
    elif object_class is StoryArc:
        revision = changeset.storyarcrevisions.get(story_arc=object.id)
    elif object_class is Feature:
        revision = changeset.featurerevisions.get(feature=object.id)
    elif object_class is FeatureLogo:
        revision = changeset.featurelogorevisions.get(feature_logo=object.id)
    elif object_class is Universe:
        revision = changeset.universerevisions.get(universe=object.id)
    elif object_class is Character:
        revision = changeset.characterrevisions.get(character=object.id)
    elif object_class is Group:
        revision = changeset.grouprevisions.get(group=object.id)
    elif object_class is CharacterRelation:
        revision = changeset.characterrelationrevisions\
                            .get(character_relation=object.id)
    elif object_class is GroupRelation:
        revision = changeset.grouprelationrevisions\
                            .get(group_relation=object.id)
    elif object_class is GroupMembership:
        revision = changeset.groupmembershiprevisions\
                            .get(group_membership=object.id)
    elif object_class is Award:
        revision = changeset.awardrevisions.get(award=object.id)
    elif object_class is ReceivedAward:
        revision = changeset.receivedawardrevisions\
                            .get(received_award=object.id)
    elif object_class is Creator:
        revision = changeset.creatorrevisions.get(creator=object.id)
    elif object_class is CreatorMembership:
        revision = changeset.creatormembershiprevisions\
                            .get(creator_membership=object.id)
    elif object_class is CreatorArtInfluence:
        revision = changeset.creatorartinfluencerevisions\
                            .get(creator_art_influence=object.id)
    elif object_class is CreatorDegree:
        revision = changeset.creatordegreerevisions\
                            .get(creator_degree=object.id)
    elif object_class is CreatorNonComicWork:
        revision = changeset.creatornoncomicworkrevisions\
                            .get(creator_non_comic_work=object.id)
    elif object_class is CreatorRelation:
        revision = changeset.creatorrelationrevisions\
                            .get(creator_relation=object.id)
    elif object_class is CreatorSchool:
        revision = changeset.creatorschoolrevisions\
                            .get(creator_school=object.id)
    elif object_class is CreatorSignature:
        revision = changeset.creatorsignaturerevisions\
                            .get(creator_signature=object.id)
    elif object_class in [Cover, Image]:
        return ""

    changed_list = []
    if revision.added:
        # Only list the initial add of the object.
        # Otherwise too many fields to list.
        changed_list = [str(ADDED_TEXTS[revision.source_name])]
    elif revision.deleted:
        changed_list = [str(DELETED_TEXTS[revision.source_name])]
    else:
        revision.compare_changes()
        for field in revision._field_list():
            if revision.changed[field]:
                changed_list.append(field_name(field))
    return ", ".join(changed_list)


@register.filter
def changed_story_list(changeset):
    """
    get a bulleted list of changes at the sequence level
    """
    if changeset.issuerevisions.count() and \
       changeset.change_type not in [CTYPES['series'],
                                     CTYPES['issue_bulk']]:
        # only relevant for single issue changesets
        story_revisions = changeset.storyrevisions.all()\
                                   .order_by('sequence_number')
    else:
        return ''

    output = ''
    if story_revisions.count() > 0:
        for story_revision in story_revisions:
            story_changed_list = []
            if story_revision.added:
                story_changed_list = [gettext('Sequence added')]
            elif story_revision.deleted:
                story_changed_list = [gettext('Sequence deleted')]
            else:
                story_revision.compare_changes()
                for field in story_revision._field_list():
                    if story_revision.changed[field]:
                        story_changed_list.append(field_name(field))
            if story_changed_list:
                output += '<li>' + gettext(
                  'Sequence %(number)s : %(changes)s') % {
                    'number': story_revision.sequence_number,
                    'changes': ", ".join(story_changed_list)}
        if output != '':
            output = '<ul class="object-page-link-list">%s</ul>' % output
    return mark_safe(output)


def sum_page_counts(stories):
    """
    Return the sum of the story page counts.
    """
    count = Decimal(0)
    for story in stories:
        if story.page_count and not story.deleted:
            count += story.page_count
    return count


@register.filter
def field_name(field):
    """
    The label of a field of a revision on the compare page and in the
    change history, in the language of the page. A field that has no
    label in FIELD_LABELS shows its name with capitals.
    """
    if field in FIELD_LABELS:
        return str(FIELD_LABELS[field])
    return title(field.replace('_', ' '))


@register.filter
def uncertain_year(object, field_name):
    """
    display year with uncertain information
    """
    year = object.__dict__[field_name] if object.__dict__[field_name] else ''
    if object.__dict__[field_name + '_uncertain']:
        year = '%s ?' % (year)
    return year


@register.filter
def key(d, key_name):
    try:
        value = d[key_name]
    except KeyError:
        from django.conf import settings

        value = settings.TEMPLATE_STRING_IF_INVALID

    return value


@register.filter
def str_encl(string, bracket):
    if string:
        if bracket == '(':
            return '(' + string + ')'
        elif bracket == '[':
            return '[' + string + ']'
        elif bracket == '{':
            return '{' + string + '}'
    return string


@register.filter
def object_filter(search_result):
    if hasattr(search_result, 'object'):
        return search_result.object
    else:
        return search_result


@register.filter
def current_search(selected, search):
    if selected:
        if search == selected:
            return mark_safe('"%s" selected' % search)
    else:
        if search == 'haystack':
            return mark_safe('"%s" selected' % search)
    return mark_safe('"%s"' % search)


@register.filter
def short_pub_type(publication_type):
    if publication_type:
        return '[' + publication_type.name[0] + ']'
    else:
        return ''


@register.filter
def pre_process_relation(relation, object):
    return relation.pre_process_relation(object)


@register.filter
def character_for_universe(character, universe):
    if character.active_specifications().filter(
       to_character__universe=universe).count() == 1:
        to_character = character.active_specifications()\
          .get(to_character__universe=universe).to_character
        return mark_safe(absolute_url(to_character,
                                      descriptor=to_character.descriptor(
                                        disambiguation=False)))
    else:
        return ''


@register.filter
def group_for_universe(group, universe):
    if group.active_specifications().filter(
       to_group__universe=universe).count() == 1:
        to_group = group.active_specifications()\
          .get(to_group__universe=universe).to_group
        return mark_safe(absolute_url(to_group,
                                      descriptor=to_group.descriptor(
                                        disambiguation=False)))
    else:
        return ''
