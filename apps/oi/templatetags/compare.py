from django import template
from django.db.models import Count, Q, Sum
from diff_match_patch import diff_match_patch
from django.conf import settings
from django.template.defaultfilters import yesno, linebreaksbr, urlize, \
                                           pluralize
from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc, format_html, \
                              format_html_join
from django.utils.translation import gettext as _

from stdnum import ean as stdean

from apps.gcd.templatetags.display import absolute_url, show_barcode, \
                                          show_isbn
from apps.gcd.templatetags.credits import format_page_count, \
                                          split_reprint_string

from apps.gcd.markdown_extension import render_markdown
from apps.gcd.views import ResponsePaginator

from apps.oi import states
from apps.oi.models import remove_leading_article, validated_isbn, CTYPES, \
                           ReprintRevision, StoryRevision, IssueRevision, \
                           IssueCreditRevision, publisher_year_side
from apps.gcd.models import CREDIT_TYPES, Publisher, VARIANT_COVER_STATUS
from apps.oi.templatetags.editing import is_locked

register = template.Library()

MARKDOWN_FIELDS = {'notes', 'description', 'bio', 'tracking_notes'}
COMPARE_SEQUENCES_PER_PAGE = 100


def valid_barcode(barcode):
    '''
    validates a barcode with stdnum
    '''

    # remove space and hyphens
    try:
        barcode = str(barcode).replace('-', '').replace(' ', '')
        int(barcode)
    except ValueError:
        return False

    if len(barcode) > 16:
        # if extra 5 digits remove them (EAN 5)
        barcode = barcode[:-5]
    elif len(barcode) > 13:
        # if extra 2 digits remove them (EAN 2)
        barcode = barcode[:-2]

    return stdean.is_valid(barcode)


def key_date_years_note(revision, item, label):
    '''
    Note when the key date of an issue revision is outside the years of
    its indicia publisher or brand emblem. A missing or uncertain year
    cannot show a problem, so that side is not compared.
    '''
    year = getattr(revision, 'key_date', '')[:4]
    if not item or not year.isdecimal() or int(year) < 1000:
        return ''
    year = int(year)
    if item.year_began and not item.year_began_uncertain \
       and year < item.year_began:
        return '<br><br>Note: %s "%s" used in %d, before its first year ' \
               '%d.' % (label, esc(item), year, item.year_began)
    if item.year_ended and not item.year_ended_uncertain \
       and year > item.year_ended:
        return '<br><br>Note: %s "%s" used in %d, after its last year ' \
               '%d.' % (label, esc(item), year, item.year_ended)
    return ''


def _year_outside_note(where, year, publisher=None):
    '''
    The note on a year that is before the first year or after the last
    year (where) of a publisher, year being that year of the publisher,
    with the name of the publisher when one is given. Each note is one
    phrase to translate. Used by publisher_years_note.
    '''
    if publisher:
        phrases = {
          'before': _('(note: before the first year %(year)d of the '
                      'publisher %(publisher)s)'),
          'after': _('(note: after the last year %(year)d of the publisher '
                     '%(publisher)s)')}
    else:
        phrases = {
          'before': _('(note: before the first year %(year)d of the '
                      'publisher)'),
          'after': _('(note: after the last year %(year)d of the '
                     'publisher)')}
    return ' ' + phrases[where] % {'year': year, 'publisher': publisher}


def publisher_years_note(revision, field):
    '''
    Note when a year of an indicia publisher, brand group, brand use,
    series or added brand emblem revision is outside the years of its
    publisher. The year is compared with both years of the publisher. A
    missing or uncertain year cannot show a problem, so that side is not
    compared. The years of a publisher are those of its comics, so a
    non-comics series is not compared. The approval of an added emblem
    writes its years into a brand use at the publisher of each of its
    groups, so its years are compared until then. With several of them,
    each publisher whose years leave the year out has a note that names
    it. A change of an emblem leaves its brand uses alone.
    '''
    if revision.source_name == 'brand':
        publishers = Publisher.objects.filter(
          brandgroup__in=revision.group.all()).distinct().order_by('id') \
          if revision.added and revision.open else []
    elif revision.source_name == 'series':
        publishers = [revision.publisher] \
          if revision.is_comics_publication else []
    elif revision.source_name == 'brand_use':
        publishers = [revision.publisher]
    else:
        publishers = [revision.parent]
    notes = []
    for publisher in publishers:
        side = publisher_year_side(publisher, getattr(revision, field),
                                   getattr(revision, field + '_uncertain'))
        if side:
            notes.append(_year_outside_note(
              *side, publisher if len(publishers) > 1 else None))
    return ''.join(notes)


def children_years_note(revision, field):
    '''
    Note how many records of the publisher of a publisher revision, its
    indicia publishers, brand groups, brand uses and comics series
    together, have a year before the first year or after the last year of
    the revision. A missing (blank or 0) or uncertain year cannot show a
    problem, so it is not compared.
    '''
    year = getattr(revision, field)
    publisher = revision.publisher
    if not year or not publisher or getattr(revision, field + '_uncertain'):
        return ''
    if field == 'year_began':
        years = (1, year - 1)
        text = _('(note: indicia publishers, brand groups, brand uses and '
                 'comics series with a year before %(year)d: %(total)d)')
    else:
        years = (year + 1, 9999)
        text = _('(note: indicia publishers, brand groups, brand uses and '
                 'comics series with a year after %(year)d: %(total)d)')
    outside = Q(year_began__range=years, year_began_uncertain=False) | \
        Q(year_ended__range=years, year_ended_uncertain=False)
    # The condition on deleted goes into the count: in the filter, MySQL reads
    # the index of deleted for the whole table, four times the time.
    series = publisher.series_set.aggregate(outside=Count(
      'id', filter=outside & Q(deleted=False, is_comics_publication=True)))
    total = (publisher.active_indicia_publishers().filter(outside).count() +
             publisher.active_brand_groups().filter(outside).count() +
             publisher.branduse_set.filter(outside).count() +
             series['outside'])
    if not total:
        return ''
    return ' ' + text % {'year': year, 'total': total}


# check to return True for yellow css compare highlighting
@register.filter
def check_changed(changed, field):
    if changed:
        return changed[field]
    return False


def _sum_page_counts(sequences):
    """
    The sum of the page counts of the sequences that are not deleted, as
    sum_page_counts gives it, in one statement that reads no sequence.
    """
    return sequences.filter(deleted=False).aggregate(
      total=Sum('page_count'))['total'] or 0


@register.filter
def cell_value(revision, field):
    """
    The value of a field as its cell of the compare page shows it: by
    field_value, but nothing for a year, a month or a day that is missing,
    None or 0. The flag of a year stays. Used by compare_field.html.
    """
    value = field_value(revision, field)
    if not value and ('year' in field or field.endswith('_on_sale')) \
       and not field.endswith('_uncertain'):
        return ''
    return value


# display certain similar fields' data in the same way
@register.filter
def field_value(revision, field):
    value = getattr(revision, field)
    if field in ['script', 'pencils', 'inks', 'colors', 'letters', 'editing']:
        value = esc(value)

        if type(revision).__name__ == 'IssueRevision':
            if revision.changeset.change_type == CTYPES['issue_bulk']:
                if not revision.changeset.issuecreditrevisions.exists():
                    if revision.issue.active_credits:
                        credits = revision.issue.active_credits
                    else:
                        credits = IssueCreditRevision.objects.none()
                else:
                    credits = revision.issue_credit_revisions.filter(
                        credit_type__id=CREDIT_TYPES[field],
                        deleted=False)
            else:
                credits = revision.issue_credit_revisions.filter(
                    credit_type__id=CREDIT_TYPES[field],
                    deleted=False)
        else:
            # .all() uses the credits prefetched with the sequences
            credits = [credit for credit in
                       revision.story_credit_revisions.all()
                       if credit.credit_type_id == CREDIT_TYPES[field] and
                       not credit.deleted]
        if value and credits:
            value += '; '
        for credit in credits:
            value += credit.creator.display_credit(credit, url=True,
                                                   compare=True,
                                                   show_sources=True) + '; '
        if credits:
            value = value[:-2]
        return mark_safe(value)
    if field == 'characters':
        return mark_safe(revision.show_characters(css_style=False,
                                                  compare=True))
    if field in ['is_surrogate', 'no_volume', 'display_volume_with_number',
                 'no_brand', 'page_count_uncertain', 'title_inferred',
                 'no_barcode', 'no_indicia_frequency', 'no_isbn',
                 'year_began_uncertain', 'year_overall_began_uncertain',
                 'year_ended_uncertain', 'year_overall_ended_uncertain',
                 'on_sale_date_uncertain', 'is_comics_publication',
                 'no_indicia_printer', 'has_indicia_printer',
                 'has_about_comics', 'has_publisher_code_number']:
        return yesno(value, 'Yes,No')
    elif field in ['is_current']:
        res_holder_display = ''
        if revision.previous():
            reservation = revision.source.get_ongoing_reservation()
            if revision.previous().is_current and not value and reservation:
                res_holder = reservation.indexer
                res_holder_display = ' (ongoing reservation held by %s %s)' % \
                                     (res_holder.first_name,
                                      res_holder.last_name)
        return yesno(value, 'Yes,No') + res_holder_display
    elif field in ['year_began', 'year_ended'] and \
            revision.source_name in ['indicia_publisher', 'brand_group',
                                     'brand', 'brand_use', 'series',
                                     'publisher']:
        if revision.source_name == 'publisher':
            note = children_years_note(revision, field)
        else:
            note = publisher_years_note(revision, field)
        if note:
            return '%d%s' % (value, note)
    elif field == 'indicia_publisher':
        return mark_safe(absolute_url(value) + key_date_years_note(
          revision, value, 'Indicia publisher'))
    elif field in ['publisher', 'series',
                   'origin_issue', 'target_issue', 'award',
                   'from_feature', 'to_feature', 'character',
                   'from_group', 'to_group', 'from_character', 'to_character']:
        return absolute_url(value)
    elif field in ['origin', 'target']:
        return value.full_name_with_link()
    elif field == 'brand':
        if value and value.emblem:
            if settings.FAKE_IMAGES:
                return absolute_url(value)
            else:
                return mark_safe('<img class="inline" src="' +
                                 value.emblem.icon_url + '"> '
                                 + absolute_url(value))
        return absolute_url(value)
    elif field == 'brand_emblem':
        brand_emblems = ''
        notes = ''
        for brand_emblem in value.all():
            notes += key_date_years_note(revision, brand_emblem,
                                         'Brand emblem')
            if settings.FAKE_IMAGES or not brand_emblem.emblem:
                brand_emblems += absolute_url(brand_emblem) + '; '
            else:
                brand_emblems += mark_safe('<img class="inline" src="' +
                                           brand_emblem.emblem.icon_url + '"> '
                                           + absolute_url(brand_emblem)) + '; '
        if brand_emblems:
            brand_emblems = brand_emblems[:-2]
        return mark_safe(brand_emblems + notes)
    elif (field in ['feature', 'feature_name'] and
          revision._meta.model_name == 'featurelogorevision'):
        features = ''
        for feature in value.all():
            features += absolute_url(feature) + '; '
        if features:
            features = features[:-2]
        return mark_safe(features)
    elif field in ['feature_object', 'feature_name', 'feature_logo']:
        first = True
        features = ''
        for feature in value.all():
            if first:
                first = False
            else:
                features += '; '
            if field in ['feature_object', 'feature_name']:
                features += '<a href="%s">%s</a>' % (
                  feature.get_absolute_url(),
                  esc(feature.name_with_disambiguation()))
            else:
                features += absolute_url(feature, feature.logo)
        return mark_safe(features)
    elif field == 'story_arc':
        first = True
        story_arcs = ''
        for story_arc in value.all():
            if first:
                first = False
            else:
                story_arcs += '; '
            story_arcs += '<a href="%s">%s</a>' % (
                story_arc.get_absolute_url(),
                esc(story_arc.name))
        return mark_safe(story_arcs)
    elif field == 'publication_notes':
        return linebreaksbr(value)
    elif field == 'reprint_notes':
        reprint = ''
        if value.strip() != '':
            for string in split_reprint_string(value):
                string = string.strip()
                reprint += '<li> ' + esc(string) + ' </li>'
            if reprint != '':
                reprint = '<ul>' + reprint + '</ul>'
        return mark_safe(reprint)
    elif field in ['url']:
        return urlize(value)
    elif field in ['indicia_pub_not_printed']:
        return yesno(value, 'Not Printed,Printed')
    elif field == 'group':
        if revision.source_name == 'brand':
            brand_groups = ''
            for brand in value.all():
                brand_groups += absolute_url(brand) + '; '
            if brand_groups:
                brand_groups = brand_groups[:-2]
            return mark_safe(brand_groups)
        else:
            return absolute_url(value)
    elif field == 'indicia_printer':
        printers = ''
        for printer in value.all():
            printers += absolute_url(printer) + '; '
        if printers:
            printers = printers[:-2]
        return mark_safe(printers)
    elif field == 'universe':
        if type(revision).__name__ in ['CharacterRevision', 'GroupRevision']:
            return mark_safe(absolute_url(value))
        universes = ''
        for universe in value.all():
            universes += absolute_url(universe) + '; '
        if universes:
            universes = universes[:-2]
            if type(revision).__name__ == 'StoryRevision' and revision.issue:
                key_date = revision.issue.key_date
            else:
                key_date = ''
        if universes and key_date:
            for universe in value.all():
                universes += universe.early_use_note(key_date)
        return mark_safe(universes)
    elif field in ['no_editing', 'no_script', 'no_pencils', 'no_inks',
                   'no_colors', 'no_letters']:
        return yesno(value, 'X, ')
    elif field in ['page_count']:
        if revision.source_name == 'issue' and \
           revision.changeset.storyrevisions.count():
            # only calculate total sum for issue not sequences
            total_pages = _sum_page_counts(revision.active_stories())
            if revision.variant_of:
                if revision.changeset.issuerevisions.count() > 1:
                    stories = revision.changeset.storyrevisions\
                                      .exclude(issue=revision.issue)
                else:
                    stories = revision.variant_of.active_stories()
                if revision.active_stories().count():
                    # variant has cover sequence, add page counts without cover
                    stories = stories.exclude(sequence_number=0)
                    total_pages += _sum_page_counts(stories)
                else:
                    # variant has no extra cover sequence
                    total_pages = _sum_page_counts(stories)
            sum_story_pages = format_page_count(total_pages)

            return '%s (note: total sum of story page counts is %s)' % \
                   (format_page_count(value), sum_story_pages)
        return format_page_count(value)
    elif field == 'isbn':
        if value:
            if validated_isbn(value):
                return '%s (note: valid ISBN)' % show_isbn(value)
            elif len(value.split(';')) > 1:
                return_val = show_isbn(value) + ' (note: '
                for isbn in value.split(';'):
                    return_val = return_val + '%s; ' % (
                      "valid ISBN" if validated_isbn(isbn) else "invalid ISBN")
                return return_val + 'ISBNs are inequal)'
            elif value:
                return '%s (note: invalid ISBN)' % value
    elif field == 'barcode':
        if value:
            barcodes = value.split(';')
            return_val = show_barcode(value) + ' (note: '
            for barcode in barcodes:
                return_val = return_val + '%s; ' % (
                  "valid UPC/EAN part" if valid_barcode(barcode)
                  else "invalid UPC/EAN part or non-standard")
            return return_val[:-2] + ')'
    elif field == 'leading_article':
        if value is True:
            return 'Yes (sorted as: %s)' % remove_leading_article(
              revision.name)
        else:
            return 'No'
    elif field in ['has_barcode', 'has_isbn', 'has_issue_title',
                   'has_indicia_frequency', 'has_volume', 'has_rating']:
        if hasattr(revision, 'changed'):
            if revision.changed[field] and value is False:
                kwargs = {field[4:]: ''}
                if field[4:] == 'issue_title':
                    kwargs = {'title': ''}
                if revision.series:
                    value_count = revision.series.active_issues()\
                                                 .exclude(**kwargs).count()
                    if value_count:
                        return 'No (note: %d issues have a non-empty %s '\
                               'value)' % (value_count, field[4:])
        return yesno(value, 'Yes,No')
    elif field == 'is_singleton':
        if hasattr(revision, 'changed'):
            if revision.changed[field] and value is True:
                if revision.series:
                    value_count = revision.series.active_base_issues().count()
                    if value_count != 1:
                        return 'Yes (note: the series has %d issue%s)' % \
                               (value_count, pluralize(value_count))
                    elif revision.series.active_issues()\
                                 .exclude(indicia_frequency='').count():
                        return 'Yes (note: the issue has an indicia frequency)'
        return yesno(value, 'Yes,No')
    elif field == 'after' and not hasattr(revision, 'changed'):
        # for previous revision (no attr changed) display empty string
        return ''
    elif field == 'cr_creator_names':
        creator_names = ", ".join(value.all().values_list('name', flat=True))
        return creator_names
    elif field == 'creator_name':
        creator_names = "; ".join(value.all().values_list('name', flat=True))
        return creator_names
    elif (field == 'name' and
          revision._meta.model_name == 'creatorsignaturerevision'):
        if revision.source:
            return absolute_url(revision.source, descriptor=value)
    elif field == 'variant_cover_status':
        return VARIANT_COVER_STATUS[value]
    elif field == 'genre' and revision.source_name == 'story':
        return _compare_string_genre(revision)
    return value


def _compare_string_genre(revision):
    """
    Compares the genres of a story_revision with the genres of its
    associated features.

    Args:
        revision (object): An object representing a revision, which has
                           a 'genre' attribute and a 'feature_object' attribute
                           that is a queryset of features.

    Returns:
        str: A string of genres in lowercase. If there are genres in the
             features that are not in the revision's genres, they are
             appended in the format ' (from feature: genre1; genre2; ...)'.
    """
    genres = getattr(revision, "genre").lower()
    from_feature = ''
    # .all() uses the feature names prefetched with the sequences
    for feature in revision.feature_name.all():
        if feature.deleted:
            continue
        for genre in feature.feature.genre.split(';'):
            genre = genre.strip()
            if genre not in genres and genre not in from_feature:
                if from_feature == '':
                    from_feature = genre
                else:
                    from_feature += '; %s' % genre
    if from_feature:
        genres += ' (from feature: %s)' % from_feature
    return genres


@register.simple_tag
def diff_list(prev_rev, revision, field):
    """
    Generates an array which describes the change in text fields.

    Uses the diff-match-patch library to compute differences between field
    values of a previous revision and a current revision.

    diff_match_patch() returns an instance of the DiffMatchPatch class from
    the diff-match-patch library. This class provides methods for computing
    differences between two strings:
        - diff_main(text1, text2): Returns list of tuples (op, text), with op:
            -1 (DIFF_DELETE): text was removed
             0 (DIFF_EQUAL): text is unchanged
             1 (DIFF_INSERT): text was added
        - diff_cleanupSemantic(diffs): Post-processes the diff list in-place to
          produce more human-readable results by merging small equalities into
          surrounding edits.

        The op codes used in the returned diff list are further extended in
        this implementation to handle cases where the diff boundary falls
        inside an HTML link tag, resulting in split HTML across diff segments.
        The extended op codes are as follows:
            -1: deleted text (from diff_match_patch)
             0: unchanged text (from diff_match_patch)
             1: inserted text (from diff_match_patch)
            -2: text preceding a split HTML link in a deleted segment
             2: text preceding a split HTML link in an inserted segment
            -3: text inside a split HTML link in a deleted segment
             3: text inside a split HTML link in an inserted segment
        Op codes 2, 3, -2, and -3 arise when a diff boundary falls inside
        an <a href="..."> tag (e.g. for creator or character links), splitting
        the HTML across multiple diff tuples. These extended codes allow the
        template to render the link HTML without escaping while still marking
        the visible link text as added or deleted.

    Args:
        prev_rev: The previous revision object containing old field values.
        revision: The current revision object containing new field values.
        field (str): The name of the field to compare between revisions.

    Returns:
        list of tuples or None:
            - For creator/character-linked fields ('script', 'pencils', 'inks',
              'colors', 'letters', 'editing', 'characters'): Returns a list of
              (op, text) tuples with extended op codes (2, -2, 3, -3) to handle
              HTML links that were split across diff segments, with
              added/deleted spans marked safe for template rendering.
            - For plain text fields ('notes', 'synopsis', 'bio', etc.):Returns
              the raw diff list of (op, text) tuples from diff_match_patch.
            - For 'genre': Returns a diff list using field_value() instead.
            - For unrecognized fields: Returns None.
    """
    if field in ['script', 'pencils', 'inks', 'colors', 'letters', 'editing',
                 'characters']:
        diff = diff_match_patch().diff_main(field_value(prev_rev, field),
                                            field_value(revision, field))
        diff_match_patch().diff_cleanupSemantic(diff)
        new_diff = []
        splitted_link = False
        splitted_signature_link = False
        for di in diff:
            if splitted_link or splitted_signature_link:
                if di[1].find('/">') >= 0 and di[0] != 0:
                    pos = di[1].find('/">') + len('/">')
                    if di[0] == 1:
                        di = (2, di[1][:pos] + "<span class='added'>"
                              + di[1][pos:])
                        splitted_link = False
                        splitted_signature_link = False
                    else:
                        di = (-2, di[1][:pos] + "<span class='deleted'>"
                              + di[1][pos:])
                elif di[1].find('/">') >= 0 and di[0] == 0:
                    splitted_link = False
                    splitted_signature_link = False
                else:
                    di = (3 * di[0], di[1])
            if di[1].find('<a href="/creator/') >= 0 and \
               di[1].find('/">', di[1].rfind('<a href="/creator/')) < 0:
                splitted_link = True
            elif (di[1].find('<a href="/creator_signature/') >= 0 and
                  di[1].rfind('/">',
                              di[1].rfind('<a href="/creator_signature/'))
                  < 0):
                splitted_signature_link = True
            elif (di[1].find('<a href="/character/') >= 0 and
                  di[1].find('/">', di[1].rfind('<a href="/character/')) < 0):
                splitted_link = True
            new_diff.append((di[0], mark_safe(di[1])))
        return new_diff
    if field in ['notes', 'tracking_notes', 'publication_notes',
                 'synopsis', 'title', 'first_line', 'keywords', 'description',
                 'format', 'color', 'dimensions', 'paper_stock', 'binding',
                 'publishing_format', 'format', 'name', 'sort_name',
                 'price', 'indicia_frequency', 'variant_name',
                 'source_description', 'gcd_official_name', 'bio']:
        diff = diff_match_patch().diff_main(getattr(prev_rev, field),
                                            getattr(revision, field))
        diff_match_patch().diff_cleanupSemantic(diff)
        return diff
    if field == 'genre':
        diff = diff_match_patch().diff_main(field_value(prev_rev, field),
                                            field_value(revision, field))
        diff_match_patch().diff_cleanupSemantic(diff)
        return diff
    else:
        return None


@register.filter
def is_markdown_field(field):
    """Check if a field should be rendered as markdown."""
    return field in MARKDOWN_FIELDS


@register.filter
def show_diff(diff_list, change):
    """show changes in diff with markings for add/delete"""
    compare_string = ""
    span_tag = "<span class='%s'>%s</span>"
    if change == "orig":
        for op, data in diff_list:
            if op == 0:
                compare_string += esc(data)
            elif op == -1:
                compare_string += span_tag % ("deleted", esc(data))
            elif op == -2:
                compare_string += esc(data) + '</span>'
            elif op == -3:
                compare_string += esc(data)
    else:
        for op, data in diff_list:
            if op == 0:
                compare_string += esc(data)
            elif op == 1:
                compare_string += span_tag % ("added", esc(data))
            elif op == 2:
                compare_string += esc(data) + '</span>'
            elif op == 3:
                compare_string += esc(data)
    return mark_safe(compare_string)


@register.filter
def show_diff_markdown(diff_list, change):
    """
    Show changes for markdown fields with inline diff marks on the raw
    markdown source and a rendered markdown preview below.

    The raw markdown is diffed (preserving structural meaning like headings,
    lists, emphasis), then displayed with <span> tags for highlighting.  A
    collapsible rendered preview shows the final result for this side.
    """
    highlighted_parts = []
    plain_parts = []

    if change == "orig":
        for op, data in diff_list:
            if op == 0:
                highlighted_parts.append(esc(data))
                plain_parts.append(data)
            elif op == -1:
                highlighted_parts.append(
                    "<span class='deleted'>%s</span>" % esc(data))
                plain_parts.append(data)
            elif op in (-2, -3):
                highlighted_parts.append(esc(data))
                plain_parts.append(data)
    else:
        for op, data in diff_list:
            if op == 0:
                highlighted_parts.append(esc(data))
                plain_parts.append(data)
            elif op == 1:
                highlighted_parts.append(
                    "<span class='added'>%s</span>" % esc(data))
                plain_parts.append(data)
            elif op in (2, 3):
                highlighted_parts.append(esc(data))
                plain_parts.append(data)

    inline_diff = ''.join(highlighted_parts)
    rendered = render_markdown(''.join(plain_parts))

    if rendered:
        rendered = '<details class="mt-1">' \
                   '<summary style="cursor:pointer; color:#666; ' \
                   'font-style:italic;">Rendered Preview</summary>' \
                   '<div>%s</div></details>' % (rendered)
    result = '<div style="white-space:pre-wrap;">%s</div>%s' \
             % (inline_diff, rendered)
    return mark_safe(result)


@register.filter
def compare_current_reprints(object_type, changeset):
    """process reprint_links and parse into readable format for compare view"""
    if object_type.changeset_id != changeset.id:
        if not object_type.source:
            return ''
        active = ReprintRevision.objects.filter(
          next_revision__in=changeset.reprintrevisions.all())
        if type(object_type) is StoryRevision:
            active_origin = active.filter(origin=object_type.source)
            active_target = active.filter(target=object_type.source)
        else:
            active_origin = active.filter(origin_issue=object_type.source,
                                          origin=None)
            active_target = active.filter(target_issue=object_type.source,
                                          target=None)
    else:
        if not object_type.source:
            active_origin = object_type.origin_reprint_revisions\
                                       .filter(changeset=changeset)
            active_target = object_type.target_reprint_revisions\
                                       .filter(changeset=changeset)
        else:
            active_origin = object_type.source.origin_reprint_revisions\
                .filter(changeset=changeset)
            active_target = object_type.source.target_reprint_revisions\
                .filter(changeset=changeset)
            if type(object_type) is StoryRevision:
                # moved sequence: linked by origin_/target_revision only,
                # see move_story_revision
                active_origin |= object_type.origin_reprint_revisions\
                    .filter(changeset=changeset)
                active_target |= object_type.target_reprint_revisions\
                    .filter(changeset=changeset)
    if type(object_type) is IssueRevision:
        active_origin = active_origin.filter(origin=None, origin_revision=None)
        active_target = active_target.filter(target=None, target_revision=None)

    if not object_type.source:
        kept_origin = ReprintRevision.objects.none()
        kept_target = ReprintRevision.objects.none()
    else:
        kept_origin = object_type.source.origin_reprint_revisions\
          .filter(changeset__modified__lte=changeset.modified)\
          .exclude(changeset=changeset)\
          .filter(changeset__state=states.APPROVED)\
          .exclude(deleted=True)

        kept_target = (
            object_type.source.target_reprint_revisions
            .filter(changeset__modified__lte=changeset.modified)
            .exclude(changeset=changeset)
            .filter(changeset__state=states.APPROVED)
            .exclude(deleted=True))
        if type(object_type) is IssueRevision:
            kept_origin = kept_origin.filter(origin=None, origin_revision=None)
            kept_target = kept_target.filter(target=None, target_revision=None)

    if active_origin.exists() or active_target.exists():
        reprint_string = 'The following reprint links are edited in '
        if object_type.changeset_id != changeset.id:
            reprint_string += 'the compared changeset.'
        else:
            reprint_string += ' this changeset.'
        reprint_string += '<ul class="list-disc list-outside ps-8">'

        active_target = active_target.select_related(
                        'origin_issue__series__publisher',
                        'origin_revision__issue__series__publisher',
                        'target_issue',
                        'target_revision__issue')
        active_target = active_target.order_by('origin_issue__key_date')

        active_origin = active_origin.select_related(
                        'target_issue__series__publisher',
                        'target_revision__issue__series__publisher',
                        'origin_issue',
                        'origin_revision__issue')
        active_origin = active_origin.order_by('target_issue__key_date')

        for reprint in (active_origin | active_target):
            if object_type.changeset_id != changeset.id:
                do_compare = False
                action = ''
            else:
                do_compare = True
                if reprint.previous_revision is None:
                    action = " <span class='added'>[ADDED]</span>"
                elif reprint.deleted:
                    action = " <span class='deleted'>[DELETED]</span>"
                else:
                    action = ""
            reprint_string = '%s<li>%s%s</li>' % (
              reprint_string,
              reprint.get_compare_string(object_type.issue,
                                         do_compare=do_compare),
              action)
        reprint_string += '</ul>'
    else:
        reprint_string = ''

    if kept_origin.exists() or kept_target.exists():
        kept_string = ''
        kept_target = kept_target.order_by('origin_issue__key_date')
        kept_origin = kept_origin.order_by('target_issue__key_date')

        for reprint in kept_origin.union(kept_target):
            # the checks for nex_revision.changeset seemingly cannot be done
            # in the filter/exclude process above. next_revision does not need
            # to exists and makes problems in that.
            if not hasattr(reprint, 'next_revision') or \
              (reprint.next_revision.changeset != changeset and not
                (reprint.next_revision.changeset.state == states.APPROVED and
                 reprint.next_revision.changeset.modified <=
                 changeset.modified)):
                kept_string = '%s<li>%s' % (
                  kept_string, reprint.get_compare_string(object_type.issue))
                if reprint.source and is_locked(reprint.source):
                    kept_string += '<br>reserved in a different changeset'
                kept_string += '</li>'
        if kept_string != '':
            reprint_string += '</ul>The following reprint links are not part' \
                              ' of this change.<ul class='\
                              '"list-disc list-outside ps-8">' + kept_string

    return mark_safe(reprint_string)


@register.filter
def show_credit_status(story):
    """
    Display a set of letters indicating which of the required credit fields
    have been filled out.  Technically, the editing field is not required but
    it has historically been displayed as well.  The required editing field
    is now directly on the issue record.
    """
    status = []
    required_remaining = 5
    # the types of the credits that are not deleted; .all() uses the
    # credits prefetched with the sequences
    credit_types = {credit.credit_type_id
                    for credit in story.story_credit_revisions.all()
                    if not credit.deleted}

    if story.script or story.no_script or \
       CREDIT_TYPES['script'] in credit_types:
        if story.no_script:
            status.append(
              '<span style="margin-top:-3px; background: linear-gradient('
              'to bottom, white 17.5%, #E5E7E9 17.5%, #E5E7E9 98%, white 98%);'
              '">S</span>')
        else:
            status.append('S')
        required_remaining -= 1

    if story.pencils or story.no_pencils or \
       CREDIT_TYPES['pencils'] in credit_types:
        if story.no_pencils:
            status.append(
              '<span style="margin-top:-3px; background: linear-gradient('
              'to bottom, white 17.5%, #E5E7E9 17.5%, #E5E7E9 98%, white 98%);'
              '">P</span>')
        else:
            status.append('P')
        required_remaining -= 1

    if story.inks or story.no_inks or \
       CREDIT_TYPES['inks'] in credit_types:
        if story.no_inks:
            status.append(
              '<span style="margin-top:-3px; background: linear-gradient('
              'to bottom, white 17.5%, #E5E7E9 17.5%, #E5E7E9 98%, white 98%);'
              '">I</span>')
        else:
            status.append('I')
        required_remaining -= 1

    if story.colors or story.no_colors or \
       CREDIT_TYPES['colors'] in credit_types:
        if story.no_colors:
            status.append(
              '<span style="margin-top:-3px; background: linear-gradient('
              'to bottom, white 17.5%, #E5E7E9 17.5%, #E5E7E9 98%, white 98%);'
              '">C</span>')
        else:
            status.append('C')
        required_remaining -= 1

    if story.letters or story.no_letters or \
       CREDIT_TYPES['letters'] in credit_types:
        if story.no_letters:
            status.append(
              '<span style="margin-top:-3px; background: linear-gradient('
              'to bottom, white 17.5%, #E5E7E9 17.5%, #E5E7E9 98%, white 98%);'
              '">L</span>')
        else:
            status.append('L')
        required_remaining -= 1

    if story.editing or story.no_editing or \
       CREDIT_TYPES['editing'] in credit_types:
        if story.no_editing:
            status.append(
              '<span style="margin-top:-3px; background: linear-gradient('
              'to bottom, white 17.5%, #E5E7E9 17.5%, #E5E7E9 98%, white 98%);'
              '">E</span>')
        else:
            status.append('E')

    completion = 'text-green-500'
    if required_remaining:
        completion = 'text-red-500'
    snippet = '[<span class="%s">' % completion
    snippet += ' '.join(status)
    snippet += '</span>]'
    return mark_safe(snippet)


@register.simple_tag(takes_context=True)
def sequences_page(context, revision):
    '''
    The page of sequences of an issue revision asked for in the request,
    for gcd/bits/tw_pagination_bar.html.
    Comparing several hundred sequences at once does not fit in one request.
    The many-to-many fields that the page compares are read for its own
    sequences only.
    '''
    sequences = revision.ordered_story_revisions().prefetch_related(
      *StoryRevision.many_to_many_prefetches())
    paginator = ResponsePaginator(sequences,
                                  per_page=COMPARE_SEQUENCES_PER_PAGE)
    return paginator.paginate(context['request'])


@register.filter
def get_source_revisions(changeset, field):
    revisions = changeset.datasourcerevisions.filter(field=field)
    for revision in revisions:
        revision.compare_changes()
    return revisions


@register.filter
def lookup(d, key):
    return d[key]


@register.filter
def is_in(value, sources):
    for source in sources:
        if str(source) == str(value):
            return True
    return False


@register.filter
def is_equal(value, relation_obj):
    for relation in relation_obj:
        if relation.rel_type:
            if str(relation.rel_type.type) == str(value):
                return True
    return False


@register.filter
def relation_source_is_in(value, relation_objs):
    for relation_obj in relation_objs:
        for source in relation_obj.rel_source.all():
            if str(source.type) == str(value):
                return True
    return False


@register.simple_tag
def objects_to_compare(revision):
    '''
    The objects that the type of the revision lists on its compare page,
    such as the possible duplicates of an added object, each linked and
    followed by its note or else by its thumbnail.
    '''
    heading, rows = revision.objects_to_compare()
    if not rows:
        return ''
    items = []
    for url, name, image, note in rows:
        if note:
            shown = format_html(' [{}]', note)
        elif image:
            shown = format_html(' <img class="inline" src="{}" alt="{}">',
                                image.thumbnail_url, name)
        else:
            shown = ''
        items.append((url, name, shown))
    return format_html(
      '<h3>{}:</h3><ol class="object-page-numbered-list">{}</ol>', heading,
      format_html_join('', '<li><a href="{}">{}</a>{}</li>', items))
