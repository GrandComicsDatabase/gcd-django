from django.utils.html import conditional_escape as esc
from django.utils.safestring import mark_safe

from django import template
from django.conf import settings
from django.template.defaultfilters import pluralize
from apps.gcd.views.covers import get_image_tag, get_image_tags_per_issue
from apps.gcd.models.cover import ZOOM_SMALL, ZOOM_MEDIUM
from apps.gcd.templatetags.display import _STATUS_CELL, _issue_url_parts
from apps.mycomics.models import Collection

register = template.Library()


@register.filter
def subscribed(series, user):
    return series.subscription_set.filter(collection__collector__user=user)


@register.filter
def show_have_want(issue, user):
    have_count = issue.collectionitem_set.filter(
      own=True,
      collections__collector__user=user).distinct().count()
    want_count = issue.collectionitem_set.filter(
      own=False,
      collections__collector__user=user).distinct().count()

    if have_count:
        text = 'I own {} cop{} of this comic.'.format(have_count,
                                                      pluralize(have_count,
                                                                "y,ies"))
    else:
        text = ''

    if want_count:
        if text != '':
            text += '<br>'
        text += 'This comic is on my want list.'

    return mark_safe(text)


@register.filter
def item_collections(issue, user):
    items = issue.collectionitem_set.filter(collections__collector__user=user)\
                                    .distinct()
    return items


@register.filter
def collection_count(issue):
    """
    The number of collections, of any user, that hold a copy of the
    issue. Copies in the same collection count once.
    """
    return Collection.objects.filter(items__issue=issue).distinct().count()


@register.filter
def item_url(item, collection):
    """
    The address of the page of the item in the collection. On
    www.comics.org it is the page on my.comics.org.
    """
    url = item.get_absolute_url(collection)
    if not settings.MYCOMICS:
        url = 'https://my.comics.org' + url
    return url


@register.filter
def show_cover_tag(issue, zoom_level=ZOOM_SMALL):
    if issue:
        return get_image_tags_per_issue(issue, alt_text='',
                                        zoom_level=zoom_level)
    else:
        return ""


@register.filter
def show_cover_tag_medium(issue):
    return show_cover_tag(issue, zoom_level=ZOOM_MEDIUM)


@register.filter
def show_series_cover_tag(series):
    """
    Shows the first cover of the first issue of a series, as a medium cover
    on the grid of the series page. A cover with a limited display may only
    be shown small, so it is.
    """
    issue = series.first_issue
    if not issue or not issue.active_covers().exists():
        issue = (series.active_issues().filter(cover__deleted=False)
                 .order_by('sort_code', 'id').first())
    if not issue:
        return ''
    covers = issue.active_covers()
    cover = covers[0] if covers else None
    zoom_level = ZOOM_SMALL if cover and cover.limit_display else ZOOM_MEDIUM
    return get_image_tag(cover, zoom_level=zoom_level,
                         alt_text='Cover for %s' % issue.full_name(),
                         can_have_cover=issue.can_have_cover())


@register.filter
def is_default_collection(collection):
    return (collection == collection.collector.default_want_collection) or (
      collection == collection.collector.default_have_collection)


@register.filter
def collection_status(issue, user):
    """
    Return the color class of an issue in Collection Status.

    The series page of my.comics.org colors each issue by its items in
    the collections of the user: owned, wanted, both, in a collection
    with neither answer, or in none. show_series() reads the items of
    all its issues with one query and gives each issue its own; an issue
    from another read gets them here.
    """
    items = getattr(issue, '_series_detail_collection_items', None)
    if items is None:
        items = list(item_collections(issue, user))
    if not items:
        return ""
    if len({item.own for item in items if item.own is not None}) == 2:
        return "bg-yellow-400"
    if items[0].own:
        return "bg-green-600"
    if items[0].own is False:
        return "bg-red-400"
    return "bg-indigo-200"


@register.simple_tag(takes_context=True)
def collection_status_cells(context, issues):
    """
    Return the cells of the Collection Status grid, one for each issue.

    Used by mycomics/bits/series_collection_status.html on the series page
    of my.comics.org instead of one template loop step per cell: the cell
    links to the issue, shows its full descriptor and has the color of
    collection_status() for the user of the request; its width is the
    issue_status_width of the page.
    """
    user = context['request'].user
    head, tail = _issue_url_parts('show_issue')
    width = esc(context.get('issue_status_width', ''))
    return mark_safe(''.join(
      _STATUS_CELL % (esc(collection_status(issue, user)), width,
                      '%s%d%s' % (head, issue.id, tail),
                      esc(issue.full_descriptor)) + '  '
      for issue in issues))


@register.filter
def issue_in_collection(series, collection):
    items = series.active_issues()\
                  .filter(collectionitem__collections__id=collection.id)
    return items.count()


@register.filter
def for_sale(issue):
    return issue.collectionitem_set.filter(for_sale=True).count()
