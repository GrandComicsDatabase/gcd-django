# -*- coding: utf-8 -*-
"""The noun of the items of a list, in the language of the page."""

from django import template
from django.template.defaultfilters import pluralize
from django.utils.translation import (npgettext, npgettext_lazy, pgettext,
                                      pgettext_lazy)

register = template.Library()

# The nouns that the list views give in English as item_name with
# plural_suffix. They reach npgettext through variables, so they are named
# here for the message files. The views of creator memberships, received
# awards, art influences and non-comic works give the name of their model
# class, so their nouns read as one word in English. The context keeps
# them apart from the same words with another sense, as "series" among
# the statistics.
ITEM_NOUNS = (
    npgettext_lazy('items of a list', 'award', 'awards'),
    npgettext_lazy('items of a list', 'brand emblem', 'brand emblems'),
    npgettext_lazy('items of a list', 'brand group', 'brand groups'),
    npgettext_lazy('items of a list', 'character', 'characters'),
    npgettext_lazy('items of a list', 'cover', 'covers'),
    npgettext_lazy('items of a list', 'covers for issue',
                   'covers for issues'),
    npgettext_lazy('items of a list', 'creator', 'creators'),
    npgettext_lazy('items of a list', 'creatorartinfluence',
                   'creatorartinfluences'),
    npgettext_lazy('items of a list', 'creatormembership',
                   'creatormemberships'),
    npgettext_lazy('items of a list', 'creatornoncomicwork',
                   'creatornoncomicworks'),
    npgettext_lazy('items of a list', 'feature', 'features'),
    npgettext_lazy('items of a list', 'group', 'groups'),
    npgettext_lazy('items of a list', 'indicia / colophon publisher',
                   'indicia / colophon publishers'),
    npgettext_lazy('items of a list', 'indicia publisher',
                   'indicia publishers'),
    npgettext_lazy('items of a list', 'issue', 'issues'),
    npgettext_lazy('items of a list', 'keyword', 'keywords'),
    npgettext_lazy('items of a list', 'object', 'objects'),
    # the list of objects to select reads 'objects' for any number
    npgettext_lazy('items of a list', 'objects', 'objects'),
    npgettext_lazy('items of a list', 'printer', 'printers'),
    npgettext_lazy('items of a list', 'publisher', 'publishers'),
    npgettext_lazy('items of a list', "publisher's brand emblem",
                   "publisher's brand emblems"),
    npgettext_lazy('items of a list', "publisher's brand group",
                   "publisher's brand groups"),
    npgettext_lazy('items of a list', 'receivedaward', 'receivedawards'),
    npgettext_lazy('items of a list', 'sequence', 'sequences'),
    npgettext_lazy('items of a list', 'series', 'series'),
    npgettext_lazy('items of a list', 'story', 'stories'),
    npgettext_lazy('items of a list', 'story arc', 'story arcs'),
    npgettext_lazy('items of a list', 'universe', 'universes'),
)


@register.simple_tag
def item_noun(item_name, plural_suffix, count):
    """
    Returns the noun of the items of a list for a count of them.

    The singular and the plural are the English ones that the pluralize
    filter makes of item_name and plural_suffix. A noun that the message
    file of the language does not hold stays as the view gave it.
    """
    singular = '%s%s' % (item_name, pluralize(1, plural_suffix))
    plural = '%s%s' % (item_name, pluralize(2, plural_suffix))
    return npgettext('items of a list', singular, plural, count)


# The kinds of records that the search of everything finds, as the search
# index names them (facet_model_name) and as the list of the kinds of the
# results shows them in English. They reach pgettext through a variable,
# so they are named here for the message files.
RECORD_KINDS = (
    pgettext_lazy('kind of record', 'award'),
    pgettext_lazy('kind of record', 'brand emblem'),
    pgettext_lazy('kind of record', 'brand group'),
    pgettext_lazy('kind of record', 'character'),
    pgettext_lazy('kind of record', 'creator'),
    pgettext_lazy('kind of record', 'creator art influence'),
    pgettext_lazy('kind of record', 'creator membership'),
    pgettext_lazy('kind of record', 'creator non comic work'),
    pgettext_lazy('kind of record', 'feature'),
    pgettext_lazy('kind of record', 'group'),
    pgettext_lazy('kind of record', 'indicia printer'),
    pgettext_lazy('kind of record', 'indicia publisher'),
    pgettext_lazy('kind of record', 'issue'),
    pgettext_lazy('kind of record', 'printer'),
    pgettext_lazy('kind of record', 'publisher'),
    pgettext_lazy('kind of record', 'received award'),
    pgettext_lazy('kind of record', 'school'),
    pgettext_lazy('kind of record', 'series'),
    pgettext_lazy('kind of record', 'story'),
    pgettext_lazy('kind of record', 'story_arc'),
    pgettext_lazy('kind of record', 'universe'),
)


@register.filter
def record_kind(kind):
    """
    Returns the name of a kind of record in the language of the page.

    The kind is the name that the search index gives (facet_model_name or
    model_name of a result), as "issue" or "brand emblem"; the page uses
    it also as the value of its links and forms, so only the shown name
    changes. A kind that the message file does not hold stays as it is.
    """
    return pgettext('kind of record', kind)
