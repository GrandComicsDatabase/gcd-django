from django.utils.safestring import mark_safe

from django import template
from django.conf import settings
from django.db.models import Q
from django.template.defaultfilters import pluralize
from apps.gcd.views.covers import get_image_tag, get_image_tags_per_issue
from apps.gcd.models.cover import ZOOM_SMALL, ZOOM_MEDIUM
from apps.gcd.models.issue import IssueRelationType
from apps.mycomics.models import Collection, CollectionItem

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
    """
    The copies of the issue in the collections of the user; for an also
    known as record those of the issue it names (#1179), found by its id.
    """
    issue_id = issue.variant_of_id if issue.is_also_known_as else issue.id
    return CollectionItem.objects.filter(
      issue_id=issue_id, collections__collector__user=user).distinct()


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
    """
    The cover of the issue, for the subscriptions, reading lists and items
    of My Comics; for an also known as record the cover of the issue it
    names, since a record has none of its own (#1179).
    """
    if issue:
        return get_image_tags_per_issue(issue.indexed_issue, alt_text='',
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
    be shown small, so it is. An also known as record that comes first shows
    the cover of the issue it names (#1179). When the first issue has no
    cover, the first issue with one is shown; a later record counts with
    the cover of the issue it names, as on the series page.
    """
    issue = series.first_issue
    if issue:
        issue = issue.indexed_issue
    if not issue or not issue.active_covers().exists():
        issue = (series.active_issues()
                 .filter(Q(cover__deleted=False)
                         | Q(relation_type=IssueRelationType.ALSO_KNOWN_AS,
                             variant_of__cover__deleted=False))
                 .select_related('variant_of')
                 .order_by('sort_code', 'id').first())
        if issue:
            issue = issue.indexed_issue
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
    items = item_collections(issue, user)
    if items.count() == 0:
        return ""
    if items.count() >= 2:
        if len(set(items.values_list('own',
                                     flat=True).exclude(own=None))) == 2:
            return "bg-yellow-400"
    if items[0].own:
        return "bg-green-600"
    if items[0].own is False:
        return "bg-red-400"
    return "bg-indigo-200"


@register.filter
def issue_in_collection(series, collection):
    items = series.active_issues()\
                  .filter(collectionitem__collections__id=collection.id)
    return items.count()


@register.filter
def for_sale(issue):
    return issue.collectionitem_set.filter(for_sale=True).count()
