"""
This script produces an issue-centric name-value pair export of the database.
This format is useful for some clients of GCD data, but is not intended to
be a general-purpose format.  It folds some data from series, publishers, etc.
into the issue-centric view, and results in story-specific data fields simply
appearing multiple times per issue with different values and no indication of
which field values are grouped on a particular story.
"""

import sys
import logging
import itertools
from django.db import connection, models
from django.db.models import (Exists, OuterRef, Prefetch, Q,
                              prefetch_related_objects)
from apps.gcd.models import Brand, BrandGroup, Cover, Issue, Story
from apps.gcd.models.issue import INDEXED, VCS_Codes
from apps.gcd.models.story import show_feature, character_notes
from apps.gcd.templatetags.credits import show_creator_credit


def _brand_emblem_names(issue):
    """
    The field "brand name" of the issues file: the names of the brand
    emblems of the issue in name order, separated by "; " as on the issue
    page and in the API. The emblems come from ISSUE_PREFETCH.
    """
    return '; '.join(emblem.name for emblem in issue.brand_emblem.all())


def _brand_group_names(issue):
    """
    The field "brand group names" of the issues file: the brand groups of
    the emblems of the issue, those of the first emblem first, each group
    once, separated by ", " as when an issue had one brand. The emblems
    and their groups come from ISSUE_PREFETCH.
    """
    seen = set()
    names = []
    for emblem in issue.brand_emblem.all():
        for group in emblem.group.all():
            if group.id not in seen:
                seen.add(group.id)
                names.append(group.name)
    return ', '.join(names)


# Map moderately human-friendly field names to functions producing the data
# from an issue record.
ISSUE_FIELDS = {
    'series name': lambda i: i.series.name or '',
    'issue number': lambda i: i.number,
    'volume': lambda i: i.volume,
    'no volume': lambda i: i.no_volume,
    'display number': lambda i: i.display_number,
    'variant name': lambda i: i.variant_name if i.variant_name else '',
    'variant_of': lambda i: i.variant_of_id or '',
    'price': lambda i: i.price or '',
    'issue page count': lambda i: i.page_count if i.page_count else '',
    'issue page count uncertain': lambda i: i.page_count_uncertain,
    'publication date': lambda i: i.publication_date or '',
    'key date': lambda i: i.key_date or '',
    'publisher name': lambda i: i.series.publisher.name,
    'brand name': _brand_emblem_names,
    'brand group names': _brand_group_names,
    'indicia publisher name': lambda i: i.indicia_publisher.name if
                                        i.indicia_publisher else '',
    'format': lambda i: i.series.format,
    'language code': lambda i: i.series.language.code,
    'series country code': lambda i: i.series.country.code,
    'publisher country code': lambda i: i.series.publisher.country.code,
    'isbn': lambda i: i.isbn if i.isbn else '',
    'barcode': lambda i: i.barcode if i.barcode else ''
}

# The brand emblems of each issue and the brand groups of each emblem, in
# a unique order, read by _brand_emblem_names and _brand_group_names and
# fetched for a chunk of issues together by main when it dumps the issues.
ISSUE_PREFETCH = (
    Prefetch('brand_emblem', queryset=Brand.objects.order_by('name', 'id')),
    Prefetch('brand_emblem__group',
             queryset=BrandGroup.objects.order_by('name', 'id')))


def _show_genre(story):
    """
    The genre of a sequence for the field "genre" of the dump: its own
    genre, then each genre of its features that it does not have already.
    A genre is compared with each whole genre already given, so "animal"
    is given beside "anthropomorphic-funny animals"; an empty genre adds
    nothing. The features are those of the names in the field "feature"
    (Story.feature_name, fetched with STORY_PREFETCH).
    """
    genres = story.genre.lower()
    given = [genre.strip() for genre in genres.split(';')]
    for name in story.feature_name.all():
        for genre in name.feature.genre.split(';'):
            genre = genre.strip()
            if genre and genre not in given:
                given.append(genre)
                if genres == '':
                    genres = genre
                else:
                    genres += '; %s' % genre
    return genres


def _show_characters(story):
    first = True
    characters = ''

    for character in story.appearing_characters.all():
        if not character.deleted:
            if first:
                first = False
            else:
                characters += '; '
            characters += '%s' % character.character.name
            characters += character_notes(character)
    if story.characters:
        text_characters = story.characters
        if characters:
            characters += '; %s' % text_characters
        else:
            characters = text_characters

    return characters


# Map moderately human-friendly field names to functions producing the data
# from a story record.
STORY_FIELDS = {'sequence_number': lambda s: s.sequence_number,
                'title': lambda s: s.title,
                'title by gcd': lambda s: s.title_inferred,
                'feature': lambda s: show_feature(s, url=False),
                'script': lambda s: show_creator_credit(s, 'script',
                                                        url=False),
                'pencils': lambda s: show_creator_credit(s, 'pencils',
                                                         url=False),
                'inks': lambda s: show_creator_credit(s, 'inks', url=False),
                'colors': lambda s: show_creator_credit(s, 'colors',
                                                        url=False),
                'letters': lambda s: show_creator_credit(s, 'letters',
                                                         url=False),
                'genre': lambda s: _show_genre(s),
                'type': lambda s: s.type.name,
                'characters': lambda s: _show_characters(s)}

# The related records that STORY_FIELDS read for each sequence, fetched
# for a chunk of sequences together by main when it dumps the sequences.
STORY_PREFETCH = ('feature_name__feature', 'credits__creator__creator',
                  'credits__creator__type',
                  'appearing_characters__character')


# The story types to include in the data.  This is intended to pick up various
# sorts of illustrations that may provide an interesting art credit.
# "filler" is included due to it being used very inconsistently, sometimes for
# two or larger page stories, sometimes for up to half of an issue.
# Character profiles are included as our data includes some comics that contain
# nothing but character profiles.
STORY_TYPES = ('comic story',
               'photo story',
               'cover',
               'cover reprint',
               'cartoon',
               'illustration',
               'filler',
               'character profile')


def _shown_cover(issue):
    """
    The cover that the issue page shows first, for the covers file of the
    Name-Value dump: the active cover of lowest position, then id. A
    variant with the status "No Difference" shows the cover of its base
    issue (wiki page Variant_Cover_Status). The covers come from
    COVER_PREFETCH; main selects only issues that have such a cover, yet
    a cover deleted between that query and the fetch leaves the list
    empty: then None, and the issue gets no line.
    """
    if issue.variant_of_id and \
       issue.variant_cover_status == VCS_Codes.NO_DIFFERENCE:
        covers = issue.variant_of.cover_set.all()
    else:
        covers = issue.cover_set.all()
    if not covers:
        return None
    return covers[0]


def _get_cover_image_url(issue):
    """
    The field "image_url" of the covers file: the address of the 400 pixel
    wide scan of the cover shown first; empty, so no line, with no cover.
    """
    cover = _shown_cover(issue)
    if cover is None:
        return ''
    return cover.get_base_url() + ("/w400/%d.jpg" % (cover.id))


def _get_cover_last_upload(issue):
    """
    The field "last_upload" of the covers file; a cover with no upload date
    gets no line, as the dump leaves out every empty value, and so does an
    issue with no cover.
    """
    cover = _shown_cover(issue)
    if cover is None or cover.last_upload is None:
        return ''
    return "%s" % cover.last_upload


def _is_wraparound(issue):
    """
    The field "is_wraparound" of the covers file: "True" for a wraparound
    cover shown first; empty, so no line, for any other cover or none.
    """
    cover = _shown_cover(issue)
    if cover is not None and cover.is_wraparound:
        return "True"
    else:
        return ""


# Map moderately human-friendly field names to functions producing the data
# from an issue cover record.
COVER_FIELDS = {'image_url': lambda s: _get_cover_image_url(s),
                'last_upload': lambda s: _get_cover_last_upload(s),
                'is_wraparound': lambda s: _is_wraparound(s),
                }

# The active covers of each issue and of the base issue of a variant, in
# the order that the issue page and API v2 show them, read by _shown_cover
# for the covers file and fetched for a chunk of issues together by main.
COVER_PREFETCH = tuple(
    Prefetch(lookup, queryset=Cover.objects.filter(deleted=False)
                                           .order_by('position', 'id'))
    for lookup in ('cover_set', 'variant_of__cover_set'))

DELTA = 10000


def _next_range(old_end, max):
    """
    This manages pushing the query window along for the large queries that
    need to be done in chunks to keep from using too much memory.
    """
    if old_end == max:
        return None, None

    end = old_end + DELTA
    if max < end:
        end = max

    # The range operator is inclusive, don't double up on the old end value.
    return old_end + 1, end


def _fix_value(value):
    """
    NULL and empty string values should not be present in the output at all,
    so ensure that both are flagged as None.  Supply consistent quotes for
    everything else.
    """
    if value is None or value == '':
        return None
    return '"' + value + '"'


def prefetch_related_iterator(queryset, *related_lookups, chunk_size=1000):
    iterator = queryset.iterator(chunk_size=chunk_size)
    while True:
        chunk = list(itertools.islice(iterator, chunk_size))
        if not chunk:
            return
        prefetch_related_objects(chunk, *related_lookups)
        yield from chunk


def _dump_table(dumpfile, objects, max, fields, get_id, *related_lookups):
    """
    Dump records from a table a chunk at a time, selecting particular fields.
    Fields with a NULL or empty string value are omitted.
    """
    start = 0
    end = start + DELTA
    had_error = False
    while start is not None:
        logging.info("Dumping object rows %d through %d (out of %d)" %
                     (start, end, max))
        try:
            for object in prefetch_related_iterator(objects.filter(
                                                    id__range=(start, end)),
                                                    *related_lookups):
                for name, func in list(fields.items()):
                    value = str(func(object)).replace('"', '""')
                    value = _fix_value(value)
                    if value is not None:
                        if isinstance(object, Story):
                            record = '"%d"\t"%d"\t"%s"\t%s\n' % (
                              get_id(object), object.sequence_number,
                              name, value)
                        else:
                            record = '"%d"\t"%s"\t%s\n' % (get_id(object),
                                                           name, value)
                        dumpfile.write(record.encode('utf-8'))
        except IndexError:
            # Somehow our count was wrong and we ran off the end.  That's OK
            # because it just means we tried to select extra rows that aren't
            # there.
            # Unless we're seeing it again, in which case our code is in error
            # and we'll probably be stuck in a loop if we don't let this go.
            if had_error:
                raise
            had_error = True

        start, end = _next_range(end, max)


def main(*args):
    """
    Dump public data in chunks, manually establishing a transaction to ensure
    a consistent view.  The BEGIN statement must be issued manually because
    django transaction objects will only initiate a transaction when writes
    are involved.
    """

    logging.basicConfig(level=logging.NOTSET,
                        stream=sys.stdout,
                        format='%(asctime)s %(levelname)s: %(message)s',
                        force=True)

    if len(args) != 1:
        logging.error("Usage:  name-value.py <output-file>")
        # sys.exit(-1)

    filename = args[0]
    try:
        dumpfile_issues = open(filename + '_issues.tsv', 'wb')
    except (IOError, OSError) as e:
        logging.error("Error opening output file '%s': %s" % (filename,
                                                              e.strerror))
        sys.exit(-1)
    try:
        dumpfile_sequences = open(filename + '_sequences.tsv', 'wb')
    except (IOError, OSError) as e:
        logging.error("Error opening output file '%s': %s" % (filename,
                                                              e.strerror))
        sys.exit(-1)
    try:
        dumpfile_covers = open(filename + '_covers.tsv', 'wb')
    except (IOError, OSError) as e:
        logging.error("Error opening output file '%s': %s" % (filename,
                                                              e.strerror))
        sys.exit(-1)

    cursor = connection.cursor()
    cursor.execute('BEGIN')

    try:
        # Note: count() is relatively expensive with InnoDB, so don't call it
        # more than we absolutely have to.  Since this is being done within a
        # transaction, the count should never change.
        issues = Issue.objects \
                      .filter(deleted=False) \
                      .order_by() \
                      .select_related('series',
                                      'series__publisher',
                                      'indicia_publisher',
                                      'series__language',
                                      'series__country',
                                      'series__publisher__country')
        max = issues.aggregate(models.Max('id'))['id__max']

        _dump_table(dumpfile_issues, issues, max, ISSUE_FIELDS,
                    lambda i: i.id, *ISSUE_PREFETCH)

        stories = Story.objects.filter(type__name__in=STORY_TYPES,
                                       deleted=False) \
                               .order_by('issue_id', 'sequence_number') \
                               .select_related('type')
        max = stories.aggregate(models.Max('id'))['id__max']

        # to be able to do prefetching for credits and characters we need to
        # filter in python
        _dump_table(dumpfile_sequences, stories, max, STORY_FIELDS,
                    lambda s: s.issue_id, *STORY_PREFETCH)

        # The issues for which the issue page shows a cover: an active
        # cover of their own, or for a variant with the status "No
        # Difference" an active cover of its base issue. The page shows
        # the covers of an issue only when Issue.can_have_cover allows
        # them: a comics series, or an issue indexed fully or at ten
        # percent; for a "No Difference" variant it asks the base issue
        # (Issue.active_covers).
        shared = Q(variant_of__isnull=False,
                   variant_cover_status=VCS_Codes.NO_DIFFERENCE)
        shown = [INDEXED['full'], INDEXED['ten_percent']]
        own = Exists(Cover.objects.filter(issue=OuterRef('pk'),
                                          deleted=False)) & \
            (Q(series__is_comics_publication=True) |
             Q(is_indexed__in=shown))
        base = Exists(Cover.objects.filter(issue=OuterRef('variant_of_id'),
                                           deleted=False)) & \
            (Q(variant_of__series__is_comics_publication=True) |
             Q(variant_of__is_indexed__in=shown))
        covers = Issue.objects \
                      .filter(deleted=False) \
                      .filter((~shared & own) | (shared & base)) \
                      .select_related('variant_of') \
                      .order_by()
        max = covers.aggregate(models.Max('id'))['id__max']

        _dump_table(dumpfile_covers, covers, max, COVER_FIELDS,
                    lambda i: i.id, *COVER_PREFETCH)

    finally:
        # We shouldn't have anything to commit or roll back, so just to be
        # safe, use a rollback to end the transaction.
        cursor.execute('ROLLBACK')


def run(*args):
    main(*args)


if __name__ == '__main__':
    main()
