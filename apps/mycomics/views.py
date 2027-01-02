import os
import secrets
import tempfile
import chardet

from datetime import datetime
from functools import wraps
from urllib.parse import urlsplit

from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.contrib import messages
from django.shortcuts import render, get_object_or_404, redirect
import django.urls as urlresolvers
from django.http import HttpResponseRedirect, Http404, HttpResponse
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch, Q
from django.conf import settings
from django.middleware import csrf
from django.utils.cache import patch_vary_headers
from django.utils.html import conditional_escape as esc
from django.utils.html import mark_safe, format_html, format_html_join
from django.views.decorators.vary import vary_on_headers

from django_tables2 import RequestConfig
from djqscsv import render_to_csv_response
import csv

from apps.indexer.views import render_error, ErrorWithMessage
from apps.gcd.models import Issue, Series, StoryArc
from apps.gcd.models.issue import PublisherCodeNumber
from apps.gcd.views import ResponsePaginator, paginate_response
from apps.gcd.views.details import TW_SORT_GRID_TEMPLATE
from apps.gcd.views.details import configure_table
from apps.gcd.views.search_haystack import PaginatedFacetedSearchView, \
    GcdSearchQuerySet

from apps.select.views import store_select_data

from apps.mycomics.forms import CollectionForm, CollectionItemForm, \
                                CollectionItemsForm, \
                                CollectionSelectForm, CollectorForm, \
                                LocationForm, PurchaseLocationForm, \
                                ReadingOrderForm, ReadingOrderItemForm
from apps.stddata.models import Date
from apps.stddata.forms import DateForm
from apps.mycomics.models import Collection, CollectionItem, Subscription, \
                                 Location, PurchaseLocation, \
                                 ReadingOrder, ReadingOrderItem, \
                                 CollectionItemFilter, ConditionGrade, \
                                 CollectionItemCoverTable, \
                                 ReadingOrderItemCoverTable
from django.utils.translation import gettext as _

INDEX_TEMPLATE = 'mycomics/index.html'
COLLECTION_TEMPLATE = 'mycomics/tw_collection.html'
COLLECTION_GRID_TEMPLATE = 'mycomics/bits/tw_collection_grid.html'
COLLECTION_SERIES_TEMPLATE = 'mycomics/tw_collection_series.html'
COLLECTION_LIST_TEMPLATE = 'mycomics/collections.html'
TW_GENERIC_FORM_TEMPLATE = 'mycomics/tw_generic_edit_form.html'
TW_GENERIC_FORM_MODAL_TEMPLATE = 'mycomics/bits/tw_generic_form_modal.html'
COLLECTION_ITEM_TEMPLATE = 'mycomics/collection_item.html'
COLLECTION_ITEM_EDIT_TEMPLATE = 'mycomics/tw_collection_item_edit.html'
COLLECTION_ITEM_EDIT_DIALOG_TEMPLATE = \
    'mycomics/bits/tw_collection_item_edit_modal.html'
COLLECTION_ITEM_MOVE_DIALOG_TEMPLATE = \
    'mycomics/bits/tw_collection_item_move_modal.html'
COLLECTION_ITEM_DELETE_DIALOG_TEMPLATE = \
    'mycomics/bits/tw_collection_item_delete_modal.html'
COLLECTION_ITEMS_DIALOG_TEMPLATE = \
    'mycomics/bits/tw_collection_items_modal.html'
COLLECTION_SUBSCRIPTIONS_TEMPLATE = 'mycomics/collection_subscriptions.html'
READING_ORDER_TEMPLATE = 'mycomics/tw_reading_order.html'
READING_ORDER_LIST_TEMPLATE = 'mycomics/reading_orders.html'
READING_ORDER_ITEM_TEMPLATE = 'mycomics/reading_order_item.html'
MESSAGE_TEMPLATE = 'mycomics/message.html'
SETTINGS_TEMPLATE = 'mycomics/settings.html'
DEFAULT_PER_PAGE = 25

EXPORT_OWN_VALUES = {
    None: '',
    True: 'I own',
    False: 'I want',
}


def get_default_per_page(request):
    if request.user.is_authenticated and \
      request.user.indexer.items_per_page > 0:
        return request.user.indexer.items_per_page
    return DEFAULT_PER_PAGE


def htmx_redirect(view):
    """
    Lets a request sent by htmx follow the redirect of the view: htmx gets
    the address in the HX-Redirect header and loads that page in full.
    """
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        """Calls the view and hands its redirect to htmx in HX-Redirect."""
        response = view(request, *args, **kwargs)
        if request.headers.get('HX-Request') and \
           isinstance(response, HttpResponseRedirect):
            htmx_response = HttpResponse()
            htmx_response['HX-Redirect'] = response['Location']
            return htmx_response
        return response
    return wrapper


def generic_form_template(request):
    """
    The template of the Tailwind form of My Comics: the page, or the same
    form in a modal when a button of another page asks for it with htmx.
    """
    if request.headers.get('HX-Request'):
        return TW_GENERIC_FORM_MODAL_TEMPLATE
    return TW_GENERIC_FORM_TEMPLATE


def index(request):
    """Generates the front index page."""
    if request.user:
        return HttpResponseRedirect(urlresolvers.reverse('collections_list'))
    vars = {'next': urlresolvers.reverse('collections_list')}
    return render(request, INDEX_TEMPLATE, vars)


@login_required
def display_message(request):
    """Generates a page displaying only a message set in messages framework."""
    return render(request, MESSAGE_TEMPLATE, {})


def get_share_key(request, collection):
    """
    Returns the key given in the request when it opens the secret link of
    the collection. A wrong or withdrawn key gives a 404.
    """
    key = request.GET['key']
    if not collection.share_key or not secrets.compare_digest(
      key.encode(), collection.share_key.encode()):
        raise Http404
    return key


def address_without_key(request):
    """
    Returns the address of the page without the parameter key. The pages
    of a collection and of its items send the owner, and the readers of a
    public collection, there: they need no key, so no link may carry it.
    """
    query = request.GET.copy()
    del query['key']
    return request.path + ('?' + query.urlencode() if query else '')


@login_required
def collections_list(request):
    def_have = request.user.collector.default_have_collection
    def_want = request.user.collector.default_want_collection
    collection_list = request.user.collector.collections.exclude(
      id=def_have.id).exclude(id=def_want.id).order_by('name')
    vars = {'collection_list': collection_list}

    return render(request, COLLECTION_LIST_TEMPLATE, vars)


def filter_items(request, collection, items, **choices):
    """
    The filter of the items of a collection by the values of the request,
    for its page and the pages of its items, so that both read an address
    in the same way. The owner may only filter by own locations. A reader
    with the secret link has no own/want filter, since the item pages do
    not show that status to this reader.
    """
    is_owner = request.user.is_authenticated and \
        collection.collector == request.user.collector
    if is_owner:
        collector = request.user.collector
        choices['locations'] = collector.location_set.all()
        choices['purchase_locations'] = collector.purchaselocation_set.all()
    else:
        # only the owner sees locations; None would list those of all users
        choices['locations'] = Location.objects.none()
        choices['purchase_locations'] = PurchaseLocation.objects.none()
    found = CollectionItemFilter(request.GET, queryset=items,
                                 collection=collection, **choices)
    if not is_owner and collection.public is not True:
        found.filters.pop('own', None)
    return found


def view_collection(request, collection_id):
    collection = get_object_or_404(Collection, id=collection_id)
    share_key, share_url = '', ''
    if request.user.is_authenticated and \
       collection.collector == request.user.collector:
        collection_list = request.user.collector.ordered_collections()
        if collection.share_key:
            share_url = request.build_absolute_uri(
              '%s?key=%s' % (collection.get_absolute_url(),
                             collection.share_key))
    elif collection.public is True:
        collection_list = Collection.objects.none()
    elif 'key' in request.GET:
        share_key = get_share_key(request, collection)
        collection_list = Collection.objects.none()
    elif not request.user.is_authenticated:
        return redirect('%s?next=%s' % (settings.LOGIN_URL, request.path))
    else:
        raise PermissionDenied
    if 'key' in request.GET and not share_key:
        return redirect(address_without_key(request))

    items = collection.items.all().select_related('issue__series')
    base_url = urlresolvers.reverse('view_collection',
                                    kwargs={'collection_id': collection_id})
    needed_covers_url = urlresolvers.reverse(
        "process_advanced_search") + \
        "?target=issue&method=iexact&logic=False" \
        "&cover_needed=on&in_collection=%s" \
        "&in_selected_collection=on" \
        "&order1=series&order2=date" % collection_id
    unindexed_issues_url = urlresolvers.reverse(
        "process_advanced_search") + \
        "?target=issue&method=iexact&logic=False" \
        "&is_indexed=False&in_collection=%s" \
        "&in_selected_collection=on" \
        "&order1=series&order2=date" % collection_id
    vars = {'collection': collection,
            'collection_list': collection_list,
            'base_url': base_url,
            'deleted_items': items.filter(issue__deleted=True)
                                  .select_related('issue__series__publisher')
                                  .prefetch_related(
                                    *CollectionItemCoverTable.name_lookups()),
            'needed_covers_url': needed_covers_url,
            'unindexed_issues_url': unindexed_issues_url}
    # the ids of the publishers and series of the items, for the choices
    # of the filter, which keep their own order: no sort of the items
    publishers = list(items.values_list('issue__series__publisher',
                                        flat=True).order_by().distinct())
    series = list(items.values_list('issue__series',
                                    flat=True).order_by().distinct())
    if request.user.is_authenticated and \
       collection.collector == request.user.collector:
        csrf_token = csrf.get_token(request)
    else:
        csrf_token = None
    f = filter_items(request, collection, items, publishers=publishers,
                     series=series)
    vars['filter'] = f
    vars['share_key'] = share_key
    vars['share_url'] = share_url
    paginator = ResponsePaginator(f.qs, vars=vars,
                                  per_page=get_default_per_page(request),
                                  # the letters follow the order of names
                                  alpha=request.GET.get('sort', '') in
                                  ('', 'issue'))
    page = paginator.paginate(request)
    get_copy = request.GET.copy()
    get_copy.pop('page', None)
    if get_copy:
        extra_query_string = '&%s' % get_copy.urlencode()
    else:
        extra_query_string = ''
    vars['extra_query_string'] = extra_query_string
    vars['query_string'] = get_copy.urlencode()
    # the links to the items keep the sort and the filters: the item page
    # steps through the same list and finds the page of the item in it. A
    # reader with the secret link keeps its key in the same way.
    vars['item_query'] = '?' + get_copy.urlencode() if get_copy else ''
    vars['search_inside_url'] = urlresolvers.reverse(
        "advanced_search") + \
        "?target=issue&in_collection=%s" \
        "&in_selected_collection=on" % collection_id
    table = CollectionItemCoverTable(f.qs,
                                     template_name=COLLECTION_GRID_TEMPLATE,
                                     collection=collection,
                                     csrf_token=csrf_token,
                                     item_query=vars['item_query'],
                                     order_by=('issue'))
    configure_table(request, table, page)
    f.load_added_variants([row.record for row in table.paginated_rows])
    vars['table'] = table

    return render(request, COLLECTION_TEMPLATE, vars)


def view_collection_series(request, collection_id):
    collection = get_object_or_404(Collection, id=collection_id)
    if request.user.is_authenticated and \
       collection.collector == request.user.collector:
        collection_list = request.user.collector.ordered_collections()
    elif collection.public is True:
        collection_list = Collection.objects.none()
    elif not request.user.is_authenticated:
        return redirect('%s?next=%s' % (settings.LOGIN_URL, request.path))
    else:
        raise PermissionDenied

    items = collection.items.all().select_related('issue__series')
    series_ids = items.values_list('issue__series__id', flat=True)\
                      .order_by('issue__series__id')\
                      .distinct()
    series_list = Series.objects.filter(id__in=series_ids)
    needed_covers_url = urlresolvers.reverse(
        "process_advanced_search") + \
        "?target=issue&method=iexact&logic=False" \
        "&cover_needed=on&in_collection=%s" \
        "&in_selected_collection=on" \
        "&order1=series&order2=date" % collection_id
    unindexed_issues_url = urlresolvers.reverse(
        "process_advanced_search") + \
        "?target=issue&method=iexact&logic=False" \
        "&is_indexed=False&in_collection=%s" \
        "&in_selected_collection=on" \
        "&order1=series&order2=date" % collection_id
    vars = {'collection': collection,
            'collection_list': collection_list,
            'needed_covers_url': needed_covers_url,
            'unindexed_issues_url': unindexed_issues_url}
    paginator = ResponsePaginator(series_list, vars=vars,
                                  per_page=get_default_per_page(request),
                                  alpha=True)
    paginator.paginate(request)
    return render(request, COLLECTION_SERIES_TEMPLATE, vars)


@login_required
@vary_on_headers('HX-Request')
def edit_collection(request, collection_id=None):
    """
    View for editing and adding of collections. First request comes as GET,
    which results in displaying page with form. Second request with POST saves
    this form. The Edit button of the collection page asks it with htmx for
    the form in a modal.
    """
    if collection_id:
        collection = get_object_or_404(Collection, id=collection_id,
                                       collector=request.user.collector)
    else:
        collection = Collection(collector=request.user.collector)

    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse('collections_list'))
    if request.method == 'POST':
        form = CollectionForm(request.POST, instance=collection)
        if form.is_valid():
            form.save()
            messages.success(request, _('Collection saved.'))
            return HttpResponseRedirect(
                urlresolvers.reverse('collections_list'))

    else:
        form = CollectionForm(instance=collection)

    return render(request, generic_form_template(request),
                  {'form': form, 'heading': 'Editing Collection'})


@login_required
def delete_collection(request, collection_id):
    collection = get_object_or_404(Collection, id=collection_id,
                                   collector=request.user.collector)
    collection.delete()
    # Since above command doesn't delete any CollectionItems I just delete here
    # all collection items not belonging now to any collection.
    CollectionItem.objects.filter(collections=None).delete()
    messages.success(
      request,
      mark_safe(_('Collection <b>%s</b> deleted.') % esc(collection.name)))
    return HttpResponseRedirect(urlresolvers.reverse('collections_list'))


@login_required
def export_collection(request, collection_id):
    """
    Export of collections in csv-format. Only used fields are exported;
    grade, locations, tags and rating as text, as the item page shows
    them.
    """
    collection = get_object_or_404(Collection, id=collection_id,
                                   collector=request.user.collector)
    filename = str(collection).replace('.', '')

    export_data = ["issue__series__name", "issue__series__publisher__name",
                   "issue__series__year_began",
                   "issue"]
    field_header_map = {"issue__series__name": "series",
                        "issue__series__publisher__name": "publisher",
                        "issue__series__year_began": "series year",
                        "notes": "description",
                        "id": "tags"}
    items = collection.items.all()

    # The issues, keywords and dates of all the items are read here, in a
    # few queries for any number of items, not in queries per item. Tags
    # whose names compare equal in the database ('b tag', 'B tag') come
    # older tag first, as the export wrote them before.
    # Only the columns that full_descriptor reads come with the issues and
    # their series, not the long notes of the rows; of the issue a variant
    # is of, only whether it exists (Issue._descriptor_addon). The issues
    # go to a dict, so they are read in no order.
    publisher_codes = PublisherCodeNumber.objects.filter(
      number_type_id=1, deleted=False).only('issue_id', 'number')
    issue_columns = ['number', 'title', 'volume', 'volume_not_printed',
                     'display_volume_with_number', 'variant_name',
                     'variant_of_id', 'series__is_singleton',
                     'series__has_issue_title']
    issues = Issue.objects.filter(id__in=items.values('issue_id')) \
                          .select_related('series').only(*issue_columns) \
                          .order_by().prefetch_related(
      Prefetch('variant_of',
               queryset=Issue.objects.only('id').order_by()),
      Prefetch('code_number', queryset=publisher_codes,
               to_attr='_story_search_publisher_codes'))
    descriptors = {issue.id: issue.full_descriptor for issue in issues}
    tags = {}
    for tagged in CollectionItem.keywords.through.objects.filter(
      content_type=ContentType.objects.get_for_model(CollectionItem),
      object_id__in=items.values('id')).select_related('tag') \
                                       .order_by('tag__name', 'tag_id'):
        tags.setdefault(tagged.object_id, []).append(tagged.tag)
    dates = {}
    for date_field in ['acquisition_date', 'sell_date']:
        if getattr(collection, date_field + '_used'):
            dates.update((date.id, date) for date in Date.objects.filter(
              id__in=items.values(date_field)))

    field_serializer_map = {'issue':
                            (lambda x: "%s" % descriptors[x]),
                            'id':
                            (lambda x:
                             ", ".join(str(tag) for tag in tags.get(x, []))),
                            "own":
                            (lambda x:
                             "%s" % EXPORT_OWN_VALUES[x]),
                            "acquisition_date":
                            (lambda x: "%s" % dates[x]),
                            "sell_date":
                            (lambda x: "%s" % dates[x]),
                            "rating":
                            (lambda x:
                             "%s" % CollectionItem.RATINGS[x]), }
    # The grade and the locations are written by name, as the item page
    # shows them, not as the ids of their rows: one query each for all
    # the items, only when the collection uses the field.
    for field, model, used in [
      ('grade', ConditionGrade, collection.condition_used),
      ('location', Location, collection.location_used),
      ('purchase_location', PurchaseLocation,
       collection.purchase_location_used)]:
        if used:
            names = {row.id: str(row) for row in model.objects.filter(
              id__in=items.values(field))}
            field_serializer_map[field] = names.__getitem__
    if collection.condition_used:
        export_data.append("grade")
    if collection.own_used:
        export_data.append("own")
    if collection.acquisition_date_used:
        export_data.append("acquisition_date")
    if collection.sell_date_used:
        export_data.append("sell_date")
    if collection.location_used:
        export_data.append("location")
    if collection.purchase_location_used:
        export_data.append("purchase_location")
    if collection.was_read_used:
        export_data.append("was_read")
    if collection.for_sale_used:
        export_data.append("for_sale")
    if collection.signed_used:
        export_data.append("signed")
    if collection.price_paid_used:
        export_data.append("price_paid")
        export_data.append("price_paid_currency__code")
        field_header_map["price_paid_currency__code"] = ""
    if collection.market_value_used:
        export_data.append("market_value")
        export_data.append("market_value_currency__code")
        field_header_map["market_value_currency__code"] = ""
    if collection.sell_price_used:
        export_data.append("sell_price")
        export_data.append("sell_price_currency__code")
        field_header_map["sell_price_currency__code"] = ""
    export_data.append("notes")
    export_data.append("id")
    export_data.append("issue__isbn")
    field_header_map["issue__isbn"] = "isbn"
    export_data.append("issue__barcode")
    field_header_map["issue__barcode"] = "barcode"
    if collection.digital_used:
        export_data.append("is_digital")
    if collection.rating_used:
        export_data.append("rating")

    return render_to_csv_response(
      items.values(*export_data),
      append_datestamp=True,
      field_serializer_map=field_serializer_map,
      field_header_map=field_header_map,
      filename=filename)


def get_item_for_collector(item_id, collector):
    item = get_object_or_404(CollectionItem, id=item_id)
    # checking if this user can see this item
    if item.collections.all()[0].collector != collector:
        raise PermissionDenied
    return item


def check_item_is_in_collection(request, item, collection):
    if not collection.items.filter(id=item.id).exists():
        raise ErrorWithMessage("This item doesn't belong to given collection.")


def check_item_is_not_in_collection(request, item, collection):
    if collection.items.filter(id=item.id).exists():
        raise ErrorWithMessage("This item already does belong to given "
                               "collection.")


def get_collection_for_owner(request, collection_id):
    collection = get_object_or_404(Collection, id=collection_id)
    if collection.collector.user != request.user:
        return None, render_error(
          request, 'Only the owner of a collection can add issues to it.',
          redirect=False)
    return collection, None


def remove_items_from_collection(items, collection):
    """
    Removes the items from the collection and deletes those that are in
    no other collection, with their acquisition and sell dates. The
    statements are the same few for any number of items. Returns the ids
    of the deleted items.
    """
    collection.items.remove(*items)
    rows = list(CollectionItem.objects.filter(
      id__in=[item.id for item in items], collections=None).order_by()
      .values_list('id', 'acquisition_date', 'sell_date'))
    deleted = [row[0] for row in rows]
    CollectionItem.objects.filter(id__in=deleted).delete()
    Date.objects.filter(id__in=[date for row in rows for date in row[1:]
                                if date]).delete()
    return deleted


def shown_collection_url(request, collection):
    """
    The address, on this site, of the page of the collection whose card
    sent the request with htmx; empty for a request from another page.
    """
    shown = urlsplit(request.headers.get('HX-Current-URL', ''))
    if shown.path != urlresolvers.reverse(
      'view_collection', kwargs={'collection_id': collection.id}):
        return ''
    return shown._replace(scheme='', netloc='', fragment='').geturl()


def place_in_collection(request, item, collection, share_key=''):
    """
    Returns the ids of the items before and after the item, None at the
    ends, and the address of the page of the collection that shows it: in
    the list of view_collection with the filters and the sort of the
    request. An item that left the filter with an edit keeps its place.
    Reads the ids alone. Used for the arrows and the way back of the page
    of the item. The last value says whether the address has a sort or a
    filter; other values of the request, and refused ones, are left out.
    The address keeps the share_key of a reader with the secret link.
    """
    found = filter_items(request, collection, collection.items.all())
    items = collection.items.filter(
      Q(id=item.id) | Q(id__in=found.qs.order_by().values('id')))
    table = CollectionItemCoverTable(items, collection=collection,
                                     csrf_token=None, item_query='')
    RequestConfig(request, paginate=False).configure(table)
    ids = list(table.data.data.values_list('id', flat=True))
    place = ids.index(item.id)
    query = found.used_values()
    if table.order_by:
        query['sort'] = table.order_by
    in_list = bool(query)
    query['page'] = place // get_default_per_page(request) + 1
    if share_key:
        query['key'] = share_key
    return (ids[place - 1] if place else None,
            ids[place + 1] if place + 1 < len(ids) else None,
            urlresolvers.reverse('view_collection',
                                 kwargs={'collection_id': collection.id},
                                 query=query), in_list)


@login_required
@htmx_redirect
def delete_item(request, item_id, collection_id):
    if request.method != 'POST':
        if request.headers.get('HX-Request'):
            # Delete from collection of the item page asks for the dialog
            # that posts here.
            collection = get_object_or_404(Collection, id=collection_id)
            item = get_item_for_collector(item_id, request.user.collector)
            check_item_is_in_collection(request, item, collection)
            response = render(request, COLLECTION_ITEM_DELETE_DIALOG_TEMPLATE,
                              {'item': item, 'collection': collection})
            patch_vary_headers(response, ['HX-Request'])
            return response
        raise ErrorWithMessage("This page may only be accessed through the "
                               "proper form.")

    collection = get_object_or_404(Collection, id=collection_id)
    item = get_item_for_collector(item_id, request.user.collector)

    check_item_is_in_collection(request, item, collection)

    card_url = shown_collection_url(request, collection)
    # the place is read before the item leaves it
    url, in_list = (card_url, True) if card_url else \
        place_in_collection(request, item, collection)[2:]
    messages.success(
      request,
      mark_safe(_("Item <b>%s</b> removed from %s") % (
                  esc(item.issue.full_name()),
                  esc(collection))))
    deleted = remove_items_from_collection([item], collection)
    if not (deleted or in_list):
        url = urlresolvers.reverse(
          'view_item',
          kwargs={'item_id': item.id,
                  'collection_id': item.collections.all()[0].id})
    return HttpResponseRedirect(url)


@login_required
@vary_on_headers('HX-Request')
def move_item(request, item_id, collection_id):
    """Copies or moves an item to another collection of its owner. The
    To other collection button of the item page asks it with htmx for the
    dialog that does it."""
    if request.method != 'POST' and not request.headers.get('HX-Request'):
        raise ErrorWithMessage("This page may only be accessed through the "
                               "proper form.")
    from_collection = get_object_or_404(Collection, id=collection_id)
    item = get_item_for_collector(item_id, request.user.collector)
    check_item_is_in_collection(request, item, from_collection)
    if request.method != 'POST':
        collection_form = CollectionSelectForm(
          request.user.collector, excluded_collections=item.collections.all())
        return render(request, COLLECTION_ITEM_MOVE_DIALOG_TEMPLATE,
                      {'item': item, 'collection': from_collection,
                       'collection_form': collection_form})
    collection_form = CollectionSelectForm(request.user.collector, None,
                                           request.POST)
    if collection_form.is_valid():
        to_collection_id = collection_form.cleaned_data['collection']
        to_collection = get_object_or_404(Collection, id=to_collection_id)

        check_item_is_not_in_collection(request, item, to_collection)
        if 'move' in request.POST:
            from_collection.items.remove(item)
            item.collections.add(to_collection)
            messages.success(request, _("Item moved between collections"))
            if to_collection.own_used and to_collection.own_default is not None:
                if to_collection.own_default != item.own:
                    item.own = to_collection.own_default
                    item.save()
                    messages.warning(
                      request,
                      mark_safe(_("Item status for own/want differed from"
                                  " default of new collection <b>%s</b> and "
                                  "was changed.") % esc(to_collection.name)))
            if to_collection.for_sale_used and \
               to_collection.for_sale_default is True:
                if to_collection.for_sale_default != item.for_sale:
                    item.for_sale = to_collection.for_sale_default
                    item.save()
                    messages.warning(
                      request,
                      mark_safe(_("Item status is set to for sale due to "
                                  "default of new collection <b>%s</b>.")
                                % esc(to_collection.name)))
            return HttpResponseRedirect(
              urlresolvers.reverse('view_item',
                                   kwargs={'item_id': item_id,
                                           'collection_id': to_collection_id}))
        elif 'copy' in request.POST:
            item.collections.add(to_collection)
            messages.success(request, _("Item copied between collections"))
            if to_collection.own_used and \
               to_collection.own_default is not None:
                if to_collection.own_default != item.own:
                    messages.warning(request, _("Own/want default for new "
                                     "collection differs from item status."))
            if to_collection.for_sale_used and \
               to_collection.for_sale_default is True:
                if to_collection.for_sale_default != item.for_sale:
                    item.for_sale = to_collection.for_sale_default
                    item.save()
                    messages.warning(
                      request,
                      mark_safe(_("Item status is set to for sale due to "
                                  "default of new collection <b>%s</b>.")
                                % esc(to_collection.name)))

        else:
            messages.error(request, _("Item unchanged"))
    else:
        messages.error(request, _("Item unchanged"))

    return HttpResponseRedirect(urlresolvers.reverse('view_item',
                                kwargs={'item_id': item_id,
                                        'collection_id': collection_id},
                                query=request.GET))


@login_required
@vary_on_headers('HX-Request')
def move_or_delete_items(request, collection_id):
    """
    Moves the selected items of a collection to another collection of its
    owner, or removes them from it. Move Selected and Remove Selected of
    the collection page ask it with htmx for the dialog that posts the
    selection here; the page and filter of the collection page come back.
    """
    dialog = request.method != 'POST'
    if dialog and (not request.headers.get('HX-Request') or
                   request.GET.get('action') not in ('move', 'delete')):
        raise ErrorWithMessage("This page may only be accessed through the "
                               "proper form.")
    collection = get_object_or_404(Collection, id=collection_id,
                                   collector=request.user.collector)
    data = request.GET if dialog else request.POST
    ids = [i for i in data.getlist('items') if i.isascii() and i.isdigit()]
    items = list(collection.items.filter(id__in=ids))
    if dialog:
        query = request.GET.copy()
        for key in ('action', 'items'):
            query.pop(key, None)
        return render(request, COLLECTION_ITEMS_DIALOG_TEMPLATE,
                      {'action': request.GET['action'],
                       'collection': collection, 'items': items,
                       'query': query.urlencode(),
                       'collection_form': CollectionSelectForm(
                         request.user.collector, [collection])})
    collection_form = CollectionSelectForm(request.user.collector,
                                           [collection], request.POST)
    if not items:
        messages.error(request, _("No items were selected."))
    elif request.POST.get('action') == 'delete':
        remove_items_from_collection(items, collection)
        messages.success(request, mark_safe(_(
          "Items removed from <b>%s</b>: %d") % (esc(collection), len(items))))
    elif request.POST.get('action') == 'move' and collection_form.is_valid():
        to_collection = request.user.collector.collections.get(
          id=collection_form.cleaned_data['collection'])
        # new rows in the order of the old ones, which Added sorts by
        links = CollectionItem.collections.through.objects
        added = list(links.filter(
          collection=collection, collectionitem__in=items).order_by('id')
          .values_list('collectionitem_id', flat=True))
        collection.items.remove(*items)
        links.bulk_create(
          [links.model(collection=to_collection, collectionitem_id=item_id)
           for item_id in added], ignore_conflicts=True)
        messages.success(request, mark_safe(_(
          "Items moved to <b>%s</b>: %d") % (esc(to_collection), len(items))))
        moved = CollectionItem.objects.filter(id__in=[i.id for i in items])
        own_default = to_collection.own_default
        if to_collection.own_used and own_default is not None and \
           moved.exclude(own=own_default).update(own=own_default):
            messages.warning(request, mark_safe(_(
              "The own/want status of some items differed from the default "
              "of <b>%s</b> and was changed.") % esc(to_collection)))
        if to_collection.for_sale_used and to_collection.for_sale_default \
           and moved.filter(for_sale=False).update(for_sale=True):
            messages.warning(request, mark_safe(_(
              "Some items are set to for sale due to the default of "
              "<b>%s</b>.") % esc(to_collection)))
    else:
        messages.error(request, _("Items unchanged"))
    query = request.GET.urlencode()
    return HttpResponseRedirect(urlresolvers.reverse(
      'view_collection', kwargs={'collection_id': collection.id}) +
      ('?' + query if query else ''))


def view_item(request, item_id, collection_id):
    collection = get_object_or_404(Collection, id=collection_id)
    collector = collection.collector
    is_owner = request.user.is_authenticated and \
        collector == request.user.collector
    share_key = ''
    # the owner, a public collection and the secret link show the item
    if not is_owner and collection.public is not True:
        if 'key' in request.GET:
            share_key = get_share_key(request, collection)
        elif not request.user.is_authenticated:
            return redirect('%s?next=%s' % (settings.LOGIN_URL,
                                            request.path))
        else:
            raise PermissionDenied
    if 'key' in request.GET and not share_key:
        return redirect(address_without_key(request))
    item = get_item_for_collector(item_id, collector)

    check_item_is_in_collection(request, item, collection)

    if is_owner:
        collection_form = CollectionSelectForm(
          collector, excluded_collections=item.collections.all())
        other_collections = item.collections.exclude(id=collection.id)
    else:
        collection_form = None
        other_collections = ()

    item_before, item_after, collection_url = \
        place_in_collection(request, item, collection, share_key)[:3]
    # each link goes whole into the sentence that says where the item is
    link = '<a href="{}">{}</a>'
    collection_link = format_html(link, collection_url, collection.name)
    other_links = format_html_join(
      ' / ', link,
      ((urlresolvers.reverse('view_item',
                             kwargs={'item_id': item.id,
                                     'collection_id': other.id}), other.name)
       for other in other_collections))
    return render(request, COLLECTION_ITEM_TEMPLATE,
                  {'item': item,
                   'item_before': item_before,
                   'item_after': item_after,
                   'collection_link': collection_link,
                   'collection': collection,
                   'other_links': other_links,
                   'collection_form': collection_form})


def get_item_edit_forms(collector, item, data=None):
    """The item form and the date forms in use, for the edit page."""
    initial = {}
    if collector.default_currency:
        if not item.price_paid_currency:
            initial['price_paid_currency'] = collector.default_currency
        if not item.sell_price_currency:
            initial['sell_price_currency'] = collector.default_currency
        if not item.market_value_currency:
            initial['market_value_currency'] = collector.default_currency
    item_form = CollectionItemForm(collector, data, instance=item,
                                   initial=initial)
    sell_date_form = None
    acquisition_date_form = None
    if item.collections.filter(sell_date_used=True).exists():
        sell_date_form = DateForm(data, instance=item.sell_date,
                                  prefix='sell_date')
        sell_date_form.fields['date'].label = _('Sell date')
    if item.collections.filter(acquisition_date_used=True).exists():
        acquisition_date_form = DateForm(data, instance=item.acquisition_date,
                                         prefix='acquisition_date')
        acquisition_date_form.fields['date'].label = _('Acquisition date')
    return item_form, sell_date_form, acquisition_date_form


@login_required
@vary_on_headers('HX-Request')
def edit_item(request, item_id, collection_id):
    """The edit page of an item in a collection; a valid POST saves it.
    The Edit button of the item page asks it with htmx for the same form
    in a dialog."""
    collection = get_object_or_404(Collection, id=collection_id)
    item = get_item_for_collector(item_id, request.user.collector)
    check_item_is_in_collection(request, item, collection)
    item_url = urlresolvers.reverse('view_item',
                                    kwargs={'item_id': item_id,
                                            'collection_id': collection_id},
                                    query=request.GET)
    if 'cancel' in request.POST:
        return HttpResponseRedirect(item_url)

    data = request.POST if request.method == 'POST' else None
    item_form, sell_date_form, acquisition_date_form = \
        get_item_edit_forms(request.user.collector, item, data)
    if data is not None:
        date_forms = [form for form in (sell_date_form, acquisition_date_form)
                      if form]
        if not item_form.is_valid():
            messages.error(request, _('Some data was entered incorrectly.'))
        elif not all([form.is_valid() for form in date_forms]):
            messages.error(request, _('Date was entered in wrong format.'))
        else:
            item = item_form.save(commit=False)
            # A date whose field no collection of the item shows has no
            # form and keeps its value, as the other hidden fields do.
            if sell_date_form:
                item.sell_date = sell_date_form.save()
            if acquisition_date_form:
                item.acquisition_date = acquisition_date_form.save()
            item.save()
            item_form.save_m2m()

            messages.success(request, _('Item saved.'))
            return HttpResponseRedirect(item_url)

    if request.headers.get('HX-Request'):
        template = COLLECTION_ITEM_EDIT_DIALOG_TEMPLATE
    else:
        template = COLLECTION_ITEM_EDIT_TEMPLATE
    return render(request, template,
                  {'item': item, 'item_form': item_form,
                   'collection': collection,
                   'collection_link': format_html(
                     '<a href="{}">{}</a>', item_url, collection.name),
                   'sell_date_form': sell_date_form,
                   'acquisition_date_form': acquisition_date_form})


@login_required
def save_item(request, item_id, collection_id):
    """Saves an item posted to the address of the old dialog, which has
    no page of its own."""
    if request.method != 'POST':
        raise Http404
    return edit_item(request, item_id, collection_id)


@login_required
@vary_on_headers('HX-Request')
def edit_collection_items(request, collection_id):
    """
    Sets the values of the form on all the items that the collection page
    shows with the same filter; Edit Shown Items of that page asks it with
    htmx for the form in a modal.
    """
    collection = get_object_or_404(Collection, id=collection_id)
    if collection.collector != request.user.collector:
        raise PermissionDenied

    collector = collection.collector

    items = collection.items.all().select_related('issue__series')
    # filter by GET parameters to access selected items
    f = CollectionItemFilter(request.GET, queryset=items,
                             collection=collection)
    items = f.qs

    get_copy = request.GET.copy()
    get_copy.pop('page', None)
    if get_copy:
        extra_query_string = '&%s' % get_copy.urlencode()
    else:
        extra_query_string = ''

    collection_url = '%s?page=1%s' % (
      urlresolvers.reverse('view_collection',
                           kwargs={'collection_id': collection_id}),
      extra_query_string)
    if 'cancel' in request.POST:
        return HttpResponseRedirect(collection_url)
    if request.method == 'POST':
        edit_form = CollectionItemsForm(collector,
                                        request.POST,
                                        collection=collection,
                                        items=items)
        edit_form_valid = edit_form.is_valid()

        if edit_form_valid:
            cd = edit_form.cleaned_data
            # set field if no value for the item
            # or override common value for all items of field
            for field in cd:
                # check initial on foreign key fields specially
                if hasattr(cd[field], 'id') and cd[field] is not None:
                    if edit_form.fields[field].initial:
                        if cd[field].id != edit_form.fields[field].initial:
                            for item in items:
                                setattr(item, field, cd[field])
                    else:
                        if cd[field]:
                            for item in items:
                                if not getattr(item, field):
                                    setattr(item, field, cd[field])
                # handle regular fields
                else:
                    if edit_form.fields[field].initial:
                        if cd[field] != edit_form.fields[field].initial:
                            for item in items:
                                setattr(item, field, cd[field])
                    else:
                        if cd[field]:
                            for item in items:
                                if not getattr(item, field):
                                    setattr(item, field, cd[field])
            for item in items:
                item.save()

            messages.success(request, _('Items saved.'))
            return HttpResponseRedirect(collection_url)
        else:
            messages.error(request, _('Some data was entered incorrectly.'))
    else:
        edit_form = CollectionItemsForm(collector, collection=collection,
                                        items=items)

    help_text = '<h3>This is new functionality being <b>TESTED</b>.</h3>' \
                'You can edit the selected %d items from the collection %s. ' \
                'You can change the values of the fields and save them. ' \
                '</p><p>Values already set for an item will not be changed. ' \
                '<br><b>Only</b> if all items have the <b>same value</b> ' \
                'for a field, the value of that field is pre-filled, and ' \
                'changing it will <b>override</b> the value for all ' \
                'selected items.' % (items.count(), esc(collection.name))

    return render(request, generic_form_template(request),
                  {'form': edit_form,
                   'help_text': help_text,
                   'heading': 'Editing Collection Items'})


def create_collection_item(issue, collection):
    collected = CollectionItem.objects.create(issue=issue)
    collected.collections.add(collection)
    if collection.own_used:
        collected.own = collection.own_default
        collected.save()
    if collection.location_used:
        collected.location = collection.location_default
        collected.save()
    if collection.purchase_location_used:
        collected.purchase_location = collection.purchase_location_default
        collected.save()
    return collected


def add_issues_to_collection(request, collection_id, issues, redirect,
                             post_process_selection=None):
    collection, error_return = get_collection_for_owner(request,
                                                        collection_id)
    if not collection:
        return error_return
    for issue in issues:
        collected = create_collection_item(issue, collection)
        if post_process_selection:
            globals()[post_process_selection](collected)
    request.session['collection_id'] = collection_id
    return HttpResponseRedirect(redirect)


@login_required
def add_single_issue_to_collection(request, issue_id):
    if not request.POST:
        raise ErrorWithMessage("No collection was selected.")
    issue = get_object_or_404(Issue, id=issue_id)
    collection, error_return = get_collection_for_owner(
      request, collection_id=int(request.POST['collection_id']))
    if not collection:
        return error_return
    collected = create_collection_item(issue, collection)
    link = collected.get_absolute_url(collection)
    if not settings.MYCOMICS:
        link = 'https://my.comics.org' + link
    messages.success(
      request,
      mark_safe("Issue <a href='%s'>%s</a> was added to your <b>%s</b> "
                "collection." % (link, esc(issue), esc(collection.name))))
    request.session['collection_id'] = collection.id
    return HttpResponseRedirect(urlresolvers.reverse('show_issue',
                                kwargs={'issue_id': issue_id}))


@login_required
def add_selected_issues_to_collection(request, data):
    selections = data['selections']
    issues = Issue.objects.filter(id__in=selections['issue'])
    if 'story' in selections:
        issues |= Issue.objects.filter(story__id__in=selections['story'])
    issues = issues.distinct()
    if not issues.count():
        raise ErrorWithMessage("No issues were selected.")

    post_process_selection = data.get('post_process_selection', None)
    if 'confirm_selection' in request.POST:
        collection_id = int(request.POST['collection_id'])
        return add_issues_to_collection(
          request, collection_id, issues,
          urlresolvers.reverse('view_collection',
                               kwargs={'collection_id': collection_id}),
          post_process_selection=post_process_selection)
    else:
        if 'collection_id_list' in data:
            collection_id_list = data['collection_id_list']
            collection_list = Collection.objects.filter(
              id__in=collection_id_list,
              collector=request.user.collector)
        else:
            collection_list = request.user.collector.ordered_collections()
        context = {
                'item_name': 'issue',
                'plural_suffix': 's',
                'no_bulk_edit': True,
                'heading': 'Issues',
                'confirm_selection': True,
                'collection_list': collection_list
            }
        return paginate_response(request, issues,
                                 'gcd/search/issue_list.html', context,
                                 per_page=issues.count())


@login_required
def select_issues_from_preselection(request, issues, cancel,
                                    post_process_selection=None,
                                    collection_id_list=None,
                                    not_found=None):
    if not issues.exists():
        raise ErrorWithMessage("No issues to select from.")
    data = {'issue': True,
            'allowed_selects': ['issue', ],
            'return': 'add_selected_issues_to_collection',
            'cancel': cancel}
    if post_process_selection:
        data['post_process_selection'] = post_process_selection
    if collection_id_list:
        data['collection_id_list'] = collection_id_list
    select_key = store_select_data(request, None, data)
    context = {'select_key': select_key,
               'multiple_selects': True,
               'item_name': 'issue',
               'plural_suffix': 's',
               'no_bulk_edit': True,
               'all_pre_selected': True,
               'heading': 'found that can be selected for import.',
               'not_found': not_found
               }
    return paginate_response(request, issues,
                             'gcd/search/issue_list.html', context,
                             per_page=issues.count())


def file_len(fname):
    with open(fname, 'rb') as f:
        for i, l in enumerate(f):
            pass
    return i + 1


@login_required
def import_items(request):
    if 'import_my_issues' in request.FILES:
        # real file to be able to use pythons Universal Newline Support
        tmpfile_handle, tmpfile_name = tempfile.mkstemp(".mycomics_import")
        for chunk in request.FILES['import_my_issues'].chunks():
            os.write(tmpfile_handle, chunk)
        os.close(tmpfile_handle)

        number_of_lines = file_len(tmpfile_name)
        if number_of_lines > 501:
            messages.error(request, _('More than 500 lines. Please split'
                                      ' the import file into smaller chunks.'))
            return HttpResponseRedirect(urlresolvers.reverse(
                                        'collections_list'))
        rawdata = open(tmpfile_name, 'rb').read()
        result = chardet.detect(rawdata)
        encoding = result['encoding']

        tmpfile = open(tmpfile_name, encoding=encoding)
        upload = csv.reader(tmpfile)
        issues = Issue.objects.none()
        line = next(upload)
        not_found = ""
        if line[0] == 'Title' and line[1] == 'Issue Number':
            comicbookdb = True
            publisher_col = -1
            for i in range(2, len(line)):
                if line[i] == 'Publisher':
                    publisher_col = i
            if publisher_col < 0:
                raise ErrorWithMessage("We cannot find 'Publisher' in the "
                                       "list of columns")
        else:
            comicbookdb = False
            # The first line is a line to import: read it again.
            tmpfile.seek(0)
            upload = csv.reader(tmpfile)
        for line in upload:
            if len(line) == 0:
                break
            issue = Issue.objects.none()
            if comicbookdb:
                if line[0][-1] == ')' and line[0][-6] == '(':
                    series = line[0][:-6].strip()
                else:
                    raise ErrorWithMessage("Cannot find '(year)')")
                try:
                    number = line[1].strip().lstrip('#')
                    publisher = line[publisher_col].strip()
                except IndexError:
                    raise ErrorWithMessage("Not enough columns")
                if publisher == "Image Comics Inc.":
                    publisher = "Image"
                elif publisher == "DC Comics":
                    publisher = "DC"
                elif publisher == "Valiant Entertainment LLC":
                    publisher = "Valiant Entertainment"
                elif publisher == "Archie Comic Publications Inc.":
                    publisher = "Archie"
                elif publisher == "IDW Publishing":
                    publisher = "IDW"
                issue = Issue.objects.filter(
                    series__name=series,
                    number=number,
                    series__publisher__name=publisher,
                    deleted=False)
            else:
                if len(line) >= 2:
                    series = line[0].strip()
                    number = line[1].strip().lstrip('#')
                    if series != '' and number != '':
                        issue = Issue.objects.filter(
                                              series__name__icontains=series,
                                              number=number,
                                              deleted=False)
                    else:
                        issue = Issue.objects.none()
                if len(line) >= 3:
                    publisher = line[2].strip()
                    if publisher != '':
                        issue = issue.filter(
                                series__publisher__name__icontains=publisher)
                if len(line) >= 4:
                    language_code = line[3].strip()
                    if language_code != '':
                        issue = issue.filter(
                                series__language__code__iexact=language_code)
            if issue.count() == 0:
                not_found += '","'.join(line) + '\n'
            else:
                issues = issues | issue
        if 'import_my_issues_base_only' in request.POST:
            issues = issues.filter(variant_of=None)
        issues = issues.distinct()
        tmpfile.close()
        os.remove(tmpfile_name)
        cancel = urlresolvers.reverse('collections_list')
        return select_issues_from_preselection(request, issues, cancel,
                                               not_found=not_found)


@login_required
def add_series_issues_to_collection(request, series_id):
    series = get_object_or_404(Series, id=series_id)
    if 'confirm_selection' in request.POST:
        issues = series.active_base_issues()
        # add all issues (without variants) to the selected collection
        collection_id = int(request.POST['collection_id'])
        collection = get_object_or_404(Collection, id=collection_id)
        item_before = collection.items.filter(
          issue__series__sort_name__lt=series.sort_name).reverse()

        if item_before:
            page = "?page=%d" % (item_before.count() /
                                 get_default_per_page(request) + 1)
        else:
            page = ""
        messages.success(
          request,
          mark_safe("All issues added to your <a href='%s%s%s'>%s</a> "
                    "collection." % ('' if settings.MYCOMICS else
                                     'https://my.comics.org',
                                     collection.get_absolute_url(), page,
                                     esc(collection.name))))
        return add_issues_to_collection(
          request, collection_id, issues,
          urlresolvers.reverse('show_series', kwargs={'series_id': series_id}))
    else:
        issues = None
        if 'import_my_issues_to_series' in request.FILES:
            # real file to be able to use pythons Universal Newline Support
            tmpfile_handle, tmpfile_name = tempfile.mkstemp(".mycomics_import")
            for chunk in request.FILES['import_my_issues_to_series'].chunks():
                os.write(tmpfile_handle, chunk)
            os.close(tmpfile_handle)
            with open(tmpfile_name, 'rb') as rawfile:
                encoding = chardet.detect(rawfile.read())['encoding']
            tmpfile = open(tmpfile_name, encoding=encoding)
            issue_numbers = []
            try:
                for line in tmpfile:
                    issue_numbers.append(line.strip(' \n').lstrip('#'))
            except UnicodeDecodeError:
                messages.error(request, _('The file could not be read. Please'
                                          ' upload a text file with one'
                                          ' issue number per line.'))
                return HttpResponseRedirect(urlresolvers.reverse(
                  'show_series', kwargs={'series_id': series_id}))
            finally:
                tmpfile.close()
                os.remove(tmpfile_name)
            issues = Issue.objects.filter(series__id=series_id,
                                          number__in=issue_numbers)
            issues = issues.distinct()
        elif 'which_issues' in request.GET:
            # allow user to choose which issues to add to selected collection
            if request.GET['which_issues'] == 'base_issues':
                issues = series.active_base_issues()
            elif request.GET['which_issues'] == 'all_issues':
                issues = series.active_issues()
            elif request.GET['which_issues'] == 'variant_issues':
                issues = series.active_issues().exclude(variant_of=None)
        return_url = urlresolvers.reverse('show_series',
                                          kwargs={'series_id': series_id})
        if issues:
            return select_issues_from_preselection(request, issues, return_url)
        else:
            messages.warning(request, 'no corresponding issues found')
            return HttpResponseRedirect(return_url)


def post_process_subscription(item):
    # set last_pulled of a subscription to today for those series
    # for which at least one issue was added to the collection
    subscription = item.issue.series.subscription_set\
                                    .get(collection=item.collections.get())
    subscription.last_pulled = datetime.today()
    subscription.save()


@login_required
def subscriptions_collection(request, collection_id):
    collection, error_return = get_collection_for_owner(
      request, collection_id=collection_id)
    if not collection:
        return error_return
    subscriptions = collection.subscriptions.order_by('series__sort_name')
    return render(request, COLLECTION_SUBSCRIPTIONS_TEMPLATE,
                  {'collection': collection,
                   'subscriptions': subscriptions,
                   'collection_list': request.user.collector
                                             .ordered_collections()})


@login_required
def subscribed_into_collection(request, collection_id):
    collection, error_return = get_collection_for_owner(
      request, collection_id=collection_id)
    if not collection:
        return error_return
    issues = Issue.objects.none()
    for subscription in collection.subscriptions.all():
        new_issues = subscription.series.active_issues()\
          .filter(created__gte=subscription.last_pulled)\
          .exclude(collectionitem__collections=collection)
        issues |= new_issues
    return_url = urlresolvers.reverse('subscriptions_collection',
                                      kwargs={'collection_id': collection_id})
    if issues:
        return select_issues_from_preselection(
          request, issues, return_url,
          post_process_selection='post_process_subscription',
          collection_id_list=[collection.id])
    else:
        messages.warning(request, 'No new issues for subscribed series found.')
        return HttpResponseRedirect(return_url)


@login_required
def subscribe_series(request, series_id):
    series = get_object_or_404(Series, id=series_id)
    collection_id = int(request.POST['collection_id'])
    collection, error_return = get_collection_for_owner(
      request, collection_id=collection_id)
    if not collection:
        return error_return
    subscription = Subscription.objects.filter(series=series,
                                               collection=collection)
    if subscription.exists():
        messages.error(
          request, mark_safe(_('%s is already subscribed for the '
                             'collection %s.') % (esc(series),
                                                  esc(collection))))
    elif series.is_current:
        Subscription.objects.create(series=series,
                                    collection=collection,
                                    last_pulled=datetime.today())
        messages.success(
          request, mark_safe(_('Series %s is now subscribed for the '
                             'collection %s.') % (esc(series),
                                                  esc(collection))))
    else:
        messages.error(request, _('Selected series is not ongoing.'))

    return HttpResponseRedirect(urlresolvers.reverse('show_series',
                                kwargs={'series_id': series_id}))


@login_required
def unsubscribe_series(request, subscription_id):
    subscription = get_object_or_404(Subscription, id=subscription_id)
    if subscription.collection.collector.user != request.user:
        return render_error(
          request, 'Only the owner of a collection can unsubscribe series.',
          redirect=False)
    subscription.delete()
    return HttpResponseRedirect(
             urlresolvers.reverse('subscriptions_collection',
                                  kwargs={'collection_id':
                                          subscription.collection.id}))


@login_required
def mycomics_search(request):
    sqs = GcdSearchQuerySet().facet('facet_model_name').facet('country') \
                             .facet('language').facet('publisher')

    allowed_selects = ['issue', 'story']
    data = {'issue': True,
            'story': True,
            'allowed_selects': allowed_selects,
            'return': 'add_selected_issues_to_collection',
            'cancel': urlresolvers.reverse('collections_list')}
    select_key = store_select_data(request, None, data)
    context = {'select_key': select_key,
               'multiple_selects': True,
               'allowed_selects': allowed_selects}
    return PaginatedFacetedSearchView(searchqueryset=sqs,
                                      template='search/tw_search.html')(
                                        request, context=context)


@login_required
def reading_orders_list(request):
    reading_order_list = request.user.collector.reading_orders.order_by('name')
    vars = {'reading_order_list': reading_order_list}

    return render(request, READING_ORDER_LIST_TEMPLATE, vars)


@login_required
def edit_reading_order(request, reading_order_id=None):
    """
    View for editing and adding of reading orders. First request comes as GET,
    which results in displaying page with form. Second request with POST saves
    this form.
    """
    if reading_order_id:
        reading_order = get_object_or_404(ReadingOrder, id=reading_order_id,
                                          collector=request.user.collector)
    else:
        reading_order = ReadingOrder(collector=request.user.collector)

    if request.method == 'POST':
        form = ReadingOrderForm(request.POST, instance=reading_order)
        if form.is_valid() and 'cancel' not in request.POST:
            form.save()
            messages.success(request, _('Reading order saved.'))
            from apps.oi.views import _process_reorder_form, _reorder_children
            item_order = _process_reorder_form(request, None,
                                               'sequence_number',
                                               'item', ReadingOrderItem)
            _reorder_children(request, None, item_order,
                              'sequence_number', None,
                              commit=True, unique=False)

        if form.is_valid() or 'cancel' in request.POST:
            if reading_order_id:
                return HttpResponseRedirect(
                  urlresolvers.reverse('view_reading_order',
                                       kwargs={'reading_order_id':
                                               reading_order.id}))
            else:
                return HttpResponseRedirect(
                  urlresolvers.reverse('reading_orders_list'))
    else:
        form = ReadingOrderForm(instance=reading_order)

    return render(request, TW_GENERIC_FORM_TEMPLATE,
                  {'form': form,
                   'reading_order': reading_order,
                   'heading': 'Editing Reading List: %s' % reading_order.name})


@login_required
def delete_reading_order(request, reading_order_id):
    reading_order = get_object_or_404(ReadingOrder, id=reading_order_id,
                                      collector=request.user.collector)
    reading_order.delete()
    # delete also deletes items due to delete cascade
    messages.success(
      request,
      mark_safe(_('Reading Order <b>%s</b> deleted.')
                % esc(reading_order.name)))
    return HttpResponseRedirect(urlresolvers.reverse('reading_orders_list'))


def view_reading_order(request, reading_order_id):
    reading_order = get_object_or_404(ReadingOrder, id=reading_order_id)
    if request.user.is_authenticated and \
       reading_order.collector == request.user.collector:
        pass
    elif reading_order.public is not True:
        raise PermissionDenied

    items = reading_order.items.all().select_related('issue__series')
    base_url = urlresolvers.reverse('view_reading_order',
                                    kwargs={'reading_order_id':
                                            reading_order_id})
    vars = {'reading_order': reading_order,
            'base_url': base_url}
    if request.user.is_authenticated and \
       request.user.collector == reading_order.collector:
        csrf_token = csrf.get_token(request)
    else:
        csrf_token = None

    table = ReadingOrderItemCoverTable(
      items,
      template_name=TW_SORT_GRID_TEMPLATE,
      reading_order=reading_order,
      csrf_token=csrf_token)
    vars['table'] = table
    paginator = ResponsePaginator(items,
                                  per_page=get_default_per_page(request),
                                  vars=vars)
    configure_table(request, table, paginator.paginate(request))

    return render(request, READING_ORDER_TEMPLATE, vars)


def get_reading_order_for_owner(request, reading_order_id):
    reading_order = get_object_or_404(ReadingOrder, id=reading_order_id)
    if reading_order.collector.user != request.user:
        return None, render_error(
          request, 'Only the owner of a reading order can add issues to it.',
          redirect=False)
    return reading_order, None


def get_reading_order_item_for_collector(item_id, collector):
    item = get_object_or_404(ReadingOrderItem, id=item_id)
    # checking if this user can see this item
    if item.reading_order.collector != collector:
        raise PermissionDenied
    return item


def check_item_is_in_reading_order(request, item, reading_order):
    if item not in reading_order.items.all():
        raise ErrorWithMessage("This item doesn't belong to given "
                               "reading order.")


@login_required
def copy_reading_order(request, reading_order_id):
    reading_order = get_object_or_404(ReadingOrder, id=reading_order_id)
    if not reading_order.items.exists():
        raise ErrorWithMessage("No items in this reading order.")
    new_reading_order = ReadingOrder.objects.create(
      name="Copy of %s" % reading_order.name,
      collector=request.user.collector,
      public=False)
    sequence_number = 1
    for item in reading_order.items.all():
        ReadingOrderItem.objects.create(issue=item.issue,
                                        story=item.story,
                                        reading_order=new_reading_order,
                                        sequence_number=sequence_number)
        sequence_number += 1
    link = reading_order.get_absolute_url()
    link_new = new_reading_order.get_absolute_url()
    if not settings.MYCOMICS:
        link = 'https://my.comics.org' + link
        link_new = 'https://my.comics.org' + link_new
    messages.success(
      request,
      mark_safe("Copy of Reading List <a href='%s'>%s</a> was added as "
                "<a href='%s'>%s</a> "
                "reading order." % (link, esc(reading_order),
                                    link_new, esc(new_reading_order.name))))
    request.session['reading_order_id'] = new_reading_order.id
    return HttpResponseRedirect(urlresolvers.reverse('view_reading_order',
                                kwargs={'reading_order_id':
                                        new_reading_order.id}))


@login_required
def add_story_arc_to_reading_order(request, story_arc_id):
    story_arc = get_object_or_404(StoryArc, id=story_arc_id)
    stories, _ = story_arc.stories()
    if not stories.count():
        raise ErrorWithMessage("No stories in this story arc.")
    reading_order, error_return = get_reading_order_for_owner(
      request, reading_order_id=int(request.POST['reading_order_id']))
    if not reading_order:
        return error_return
    if reading_order.items.exists():
        sequence_number = reading_order.items.last().sequence_number + 1
    else:
        sequence_number = 1
    for story in stories:
        ReadingOrderItem.objects.create(issue=story.issue,
                                        story=story,
                                        reading_order=reading_order,
                                        sequence_number=sequence_number)
        sequence_number += 1
    link = story_arc.get_absolute_url()
    if not settings.MYCOMICS:
        link = 'https://my.comics.org' + link
    messages.success(
      request,
      mark_safe("Story Arc <a href='%s'>%s</a> was added to your "
                "<a href='%s'>%s</a> "
                "reading order." % (link, esc(story_arc),
                                    reading_order.get_absolute_url(),
                                    esc(reading_order.name))))
    request.session['reading_order_id'] = reading_order.id
    return HttpResponseRedirect(urlresolvers.reverse('show_story_arc',
                                kwargs={'story_arc_id': story_arc_id}))


@login_required
def add_single_issue_to_reading_order(request, issue_id):
    if not request.POST:
        raise ErrorWithMessage("No reading order was selected.")
    if 'reading_order_id' not in request.POST:
        raise ErrorWithMessage("No reading order was selected.")
    issue = get_object_or_404(Issue, id=issue_id)
    reading_order, error_return = get_reading_order_for_owner(
      request, reading_order_id=int(request.POST['reading_order_id']))
    if not reading_order:
        return error_return
    if reading_order.items.exists():
        sequence_number = reading_order.items.last().sequence_number + 1
    else:
        sequence_number = 1
    ro_item = ReadingOrderItem.objects.create(issue=issue,
                                              reading_order=reading_order,
                                              sequence_number=sequence_number)
    link = ro_item.get_absolute_url(reading_order)
    if not settings.MYCOMICS:
        link = 'https://my.comics.org' + link
    messages.success(
      request,
      mark_safe("Issue <a href='%s'>%s</a> was added to your "
                "<a href='%s'>%s</a> "
                "reading order." % (link, esc(issue),
                                    reading_order.get_absolute_url(),
                                    esc(reading_order.name))))
    request.session['reading_order_id'] = reading_order.id
    return HttpResponseRedirect(urlresolvers.reverse('show_issue',
                                kwargs={'issue_id': issue_id}))


def view_reading_order_item(request, item_id, reading_order_id):
    reading_order = get_object_or_404(ReadingOrder, id=reading_order_id)
    collector = reading_order.collector
    if request.user.is_authenticated and \
       collector == request.user.collector:
        item = get_reading_order_item_for_collector(item_id,
                                                    request.user.collector)
    elif reading_order.public is True:
        item = get_reading_order_item_for_collector(item_id,
                                                    collector)
    elif not request.user.is_authenticated:
        return redirect('%s?next=%s' % (settings.LOGIN_URL, request.path))
    else:
        raise PermissionDenied

    check_item_is_in_reading_order(request, item, reading_order)

    item_before = reading_order.items.filter(
      sequence_number__lt=item.sequence_number).last()

    item_after = reading_order.items.filter(
      sequence_number__gt=item.sequence_number).first()

    item_form = ReadingOrderItemForm(instance=item)

    if request.user.is_authenticated and \
       collector == request.user.collector:
        other_reading_orders = item.issue.readingorderitem_set\
                                   .filter(reading_order__collector=collector)\
                                   .exclude(reading_order__id=reading_order.id)
    else:
        other_reading_orders = None

    return render(request, READING_ORDER_ITEM_TEMPLATE,
                  {'item': item,
                   'item_form': item_form,
                   'item_before': item_before,
                   'item_after': item_after,
                   'page': 1,
                   'reading_order': reading_order,
                   'other_reading_orders': other_reading_orders, })


@login_required
def save_reading_order_item(request, item_id, reading_order_id):
    reading_order = get_object_or_404(ReadingOrder, id=reading_order_id)
    collector = reading_order.collector
    if request.user.is_authenticated and \
       collector == request.user.collector:
        item = get_reading_order_item_for_collector(item_id,
                                                    request.user.collector)
    else:
        raise PermissionDenied
    item = get_reading_order_item_for_collector(item_id,
                                                request.user.collector)

    check_item_is_in_reading_order(request, item, reading_order)

    item_form = ReadingOrderItemForm(request.POST or None, instance=item)
    if request.method == 'POST':
        if 'cancel' in request.POST:
            return HttpResponseRedirect(
              urlresolvers.reverse('view_reading_order',
                                   kwargs={'reading_order_id':
                                           reading_order_id}))
        item_form_valid = item_form.is_valid()

        if not item_form_valid:
            messages.error(request, _('Some data was entered incorrectly.'))
            return render(request, READING_ORDER_ITEM_TEMPLATE,
                          {'item': item, 'item_form': item_form,
                           'reading_order': reading_order})
        item = item_form.save(commit=False)
        item.save()
        messages.success(request, _('Item %s saved.') %
                         esc(item.issue.full_name()))

        return HttpResponseRedirect(
            urlresolvers.reverse('view_reading_order',
                                 kwargs={'reading_order_id':
                                         reading_order_id}))
    else:
        return render(request, TW_GENERIC_FORM_TEMPLATE,
                      {'form': item_form,
                       'heading': 'Editing Reading List Item: %s' %
                                  item.issue.full_name()})


@login_required
def delete_reading_order_item(request, item_id, reading_order_id):
    if request.method != 'POST':
        raise ErrorWithMessage("This page may only be accessed through the "
                               "proper form.")

    reading_order = get_object_or_404(ReadingOrder, id=reading_order_id)
    item = get_reading_order_item_for_collector(item_id,
                                                request.user.collector)

    check_item_is_in_reading_order(request, item, reading_order)

    item.delete()
    messages.success(
      request,
      mark_safe(_("Item <b>%s</b> removed from Reading List %s") % (
                  esc(item.issue.full_name()),
                  esc(reading_order))))
    response = HttpResponse(urlresolvers.reverse('view_reading_order',
                            kwargs={'reading_order_id': reading_order.id}))
    response['HX-Refresh'] = 'true'
    return response


@login_required
def mycomics_settings(request):
    """
    View for editing user settings. First request comes as GET,
    which results in displaying page with form. Second request with POST saves
    this form.
    """
    if request.method == 'POST':
        settings_form = CollectorForm(request.user.collector, request.POST)
        if settings_form.is_valid():
            settings_form.save()
            messages.success(request, _('Settings saved.'))
            return HttpResponseRedirect(
                urlresolvers.reverse('mycomics_settings'))
    else:
        settings_form = CollectorForm(request.user.collector)

    location_form = LocationForm(
      instance=Location(user=request.user.collector))
    purchase_location_form = PurchaseLocationForm(
        instance=PurchaseLocation(user=request.user.collector))
    locations = Location.objects.filter(user=request.user.collector)
    purchase_locations = PurchaseLocation.objects.filter(
        user=request.user.collector)

    return render(request, SETTINGS_TEMPLATE,
                  {'settings_form': settings_form,
                   'location_form': location_form,
                   'purchase_location_form': purchase_location_form,
                   'locations': locations,
                   'purchase_locations': purchase_locations})


def _edit_location(request, location_class, location_form_class, location_id):
    if location_id:
        location = get_object_or_404(location_class, id=location_id,
                                     user=request.user.collector)
    else:
        location = location_class(user=request.user.collector)
    form = location_form_class(request.POST, instance=location)
    if form.is_valid():
        form.save()
        messages.success(request, _('Location saved.'))
    else:
        # Since there is no real validation, this should't happen anyway
        messages.error(_('Entered data was incorrect.'))

    return HttpResponseRedirect(urlresolvers.reverse('mycomics_settings'))


@login_required
def edit_location(request, id=None):
    return _edit_location(request, Location, LocationForm, id)


@login_required
def edit_purchase_location(request, id=None):
    return _edit_location(request, PurchaseLocation, PurchaseLocationForm, id)


def _delete_location(request, location_class, location_id):
    location = get_object_or_404(location_class, id=location_id,
                                 user=request.user.collector)
    location.delete()
    messages.success(request, _('Location deleted.'))
    return HttpResponseRedirect(urlresolvers.reverse('mycomics_settings'))


@login_required
def delete_location(request, location_id):
    return _delete_location(request, Location, location_id)


@login_required
def delete_purchase_location(request, location_id):
    return _delete_location(request, PurchaseLocation, location_id)


def page_on_my_comics(request, **kwargs):
    """
    Sends the visitor to the same address on my.comics.org.

    The url patterns of www.comics.org name some pages of my.comics.org,
    with the paths they have there, for the links of www.comics.org. Their
    templates use url names that only my.comics.org has, so www.comics.org
    cannot show them.
    """
    return HttpResponseRedirect('https://my.comics.org' +
                                request.get_full_path())
