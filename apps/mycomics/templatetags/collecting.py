from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _, ngettext

from django import template
from django.conf import settings
from apps.gcd.views.covers import get_image_tag, get_image_tags_per_issue
from apps.gcd.models.cover import ZOOM_SMALL, ZOOM_MEDIUM
from apps.mycomics.models import Collection

register = template.Library()


class CaptureNode(template.Node):
    """Keeps the output of its block in a variable of the template."""
    def __init__(self, nodelist, name):
        self.nodelist = nodelist
        self.name = name

    def render(self, context):
        context[self.name] = self.nodelist.render(context)
        return ''


@register.tag
def capture(parser, token):
    """
    {% capture name %} ... {% endcapture %} shows nothing and keeps the
    block as the variable name. A blocktrans can hold no other tag, so a
    button or a list of choices inside a sentence is kept this way first
    and is then a placeholder of the sentence.
    """
    tag, name = token.split_contents()
    nodelist = parser.parse(('endcapture',))
    parser.delete_first_token()
    return CaptureNode(nodelist, name)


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
        text = ngettext('I own %(count)d copy of this comic.',
                        'I own %(count)d copies of this comic.',
                        have_count) % {'count': have_count}
    else:
        text = ''

    if want_count:
        if text != '':
            text += '<br>'
        text += _('This comic is on my want list.')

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
    alt_text = _('Cover for %(issue)s') % {'issue': issue.full_name()}
    return get_image_tag(cover, zoom_level=zoom_level,
                         alt_text=alt_text,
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
