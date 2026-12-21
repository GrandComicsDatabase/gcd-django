# -*- coding: utf-8 -*-
"""The noun of the items of a list, in the language of the page."""

from django import template
from django.template.defaultfilters import pluralize
from django.utils.translation import npgettext, npgettext_lazy

register = template.Library()

# The nouns that the list views give in English as item_name with
# plural_suffix. They reach npgettext through variables, so they are named
# here for the message files. The context keeps them apart from the same
# words with another sense, as "series" among the statistics.
ITEM_NOUNS = (
    npgettext_lazy('items of a list', 'award', 'awards'),
    npgettext_lazy('items of a list', 'brand emblem', 'brand emblems'),
    npgettext_lazy('items of a list', 'brand group', 'brand groups'),
    npgettext_lazy('items of a list', 'character', 'characters'),
    npgettext_lazy('items of a list', 'cover', 'covers'),
    npgettext_lazy('items of a list', 'cover for issues',
                   'covers for issues'),
    npgettext_lazy('items of a list', 'creator', 'creators'),
    npgettext_lazy('items of a list', 'feature', 'features'),
    npgettext_lazy('items of a list', 'group', 'groups'),
    npgettext_lazy('items of a list', 'indicia / colophon publisher',
                   'indicia / colophon publishers'),
    npgettext_lazy('items of a list', 'indicia publisher',
                   'indicia publishers'),
    npgettext_lazy('items of a list', 'issue', 'issues'),
    npgettext_lazy('items of a list', 'keyword', 'keywords'),
    npgettext_lazy('items of a list', 'object', 'objects'),
    npgettext_lazy('items of a list', 'printer', 'printers'),
    npgettext_lazy('items of a list', 'publisher', 'publishers'),
    npgettext_lazy('items of a list', "publisher's brand emblem",
                   "publisher's brand emblems"),
    npgettext_lazy('items of a list', "publisher's brand group",
                   "publisher's brand groups"),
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
