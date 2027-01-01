# -*- coding: utf-8 -*-

from datetime import date

from django.contrib import admin
from django.contrib.admin.utils import NestedObjects
from django.contrib.auth import get_permission_codename
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.db.models import Exists, F, OuterRef, prefetch_related_objects
from django.urls import reverse
from django.utils.html import format_html
from django.utils.text import capfirst
from taggit.models import TaggedItem

from apps.indexer.models import Indexer, ImpGrant
from apps.mycomics.models import Collection, CollectionItem
from apps.stddata.models import Date

# The foreign keys of the rows that are deleted with an account: its own
# user, indexer and My Comics rows. A row that points to the account by any
# other key, also one of a model added later, keeps the account.
OWN_ROWS = {
    'auth.User_groups.user',
    'auth.User_user_permissions.user',
    'indexer.Indexer.user',
    'indexer.Indexer_languages.indexer',
    'indexer.Indexer_no_show_sequences.indexer',
    'mycomics.Collector.user',
}


class IndexerAdmin(admin.ModelAdmin):
    search_fields = ('user__first_name', 'user__last_name',
                     'user__username', 'user__email')
    readonly_fields = ('registration_key',)
    list_display = ('id', 'user', 'registration_expires', 'registration_key')
    list_display_links = ('id', 'user')
    list_filter = ('is_new', 'registration_expires')
    list_editable = ('registration_expires',)
    fieldsets = (
        (None, {
            'fields': ('user', 'is_banned',
                       'registration_key', 'registration_expires'),
        }),
        ('Indexing', {
            'fields': ('mentor', 'is_new', 'max_reservations', 'max_ongoing',
                       'is_away'),
        }),
        ('Profile', {
            'fields': ('country', 'languages', 'interests', 'deceased'),
        }),
        ('Preferences', {
            'fields': ('notify_on_approve', 'collapse_compare_view'),
        }),
    )
    # With a list of all the accounts the browser hangs for seconds.
    raw_id_fields = ('user',)
    filter_horizontal = ('languages',)

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        # Users who may only view the page get no mentor field.
        if 'mentor' in form.base_fields:
            mentors = User.objects.with_perm(
              'indexer.can_mentor', include_superusers=False,
              backend='django.contrib.auth.backends.ModelBackend')
            # The current mentor may no longer be an editor.
            if obj and obj.mentor_id:
                mentors |= User.objects.filter(pk=obj.mentor_id)
            form.base_fields['mentor'].queryset = mentors
        return form

    def get_queryset(self, request):
        """
        Leave the points out of what a save here writes: a change closed
        while the page is being saved has just added some to them.
        """
        return super().get_queryset(request).defer('imps')

    def save_model(self, request, obj, form, change):
        """
        Take the changes from an editor who is set as away here, as their
        own profile page does.
        """
        if 'is_away' in form.changed_data and obj.is_away:
            obj.release_reviews()
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        """
        Refuse the delete of an indexer profile, for superusers too (#991).

        The profile is part of the account and is deleted only with its
        user, at /admin/auth/user/: no Delete link or delete action at
        /admin/indexer/indexer/, the delete URL answers 403, and a Country
        with indexers stays too.
        """
        return False


class ImpGrantAdmin(admin.ModelAdmin):
    raw_id_fields = ('indexer',)


class ConfirmationFilter(admin.SimpleListFilter):
    """
    The filter "By confirmation" of the user list, to find the accounts that
    were registered and never confirmed (#190). It only lists them.

    A registration sets the date registration_expires and the confirmation
    clears it, so an account that was closed later has no date. An
    administrator can type a date again: an account that logged in or that
    got its collector from the confirmation is left out in any case. An
    account with history can be listed: the delete refuses it.
    """
    title = 'confirmation'
    parameter_name = 'confirmation'

    def lookups(self, request, model_admin):
        """Offer one choice beside "All"."""
        return [('never', 'Never confirmed')]

    def queryset(self, request, queryset):
        """
        Keep the accounts whose key is out of date, as confirm_account tells
        it. A banned one is left out: its row refuses a new registration.
        """
        if self.value() != 'never':
            return queryset
        # A new user has no last login or, before Django 1.8, the time of
        # its creation. A collector proves the confirmation only of the
        # first kind: in 2013 each user got one, confirmed or not.
        return queryset.filter(
          is_active=False, indexer__is_banned=False,
          indexer__registration_expires__lt=date.today()).exclude(
          last_login__gt=F('date_joined')).exclude(
          last_login=None, collector__isnull=False)


class AccountUserAdmin(UserAdmin):
    """
    Django's own user admin at /admin/auth/user/, which deletes only the
    accounts with no history (#991).

    An account has history when a row that is not in OWN_ROWS points to it,
    for example a change, a comment or a vote. It is closed with the Active
    box instead, so that its history stays tied to it.
    """
    list_filter = (*UserAdmin.list_filter, ConfirmationFilter)

    def _history(self, user_ids):
        """
        Return a line for each user and each kind of row that keeps it, as
        "username: changesets (indexer)", for the delete page.

        One query asks for each foreign key to a user or an indexer whether
        a row exists. The rows are not loaded, however many there are.
        """
        relations = [
          (relation, relation.field.name + path)
          for model, path in ((User, ''), (Indexer, '__user'))
          for relation in model._meta.get_fields(include_hidden=True)
          if relation.auto_created and not relation.concrete
          and (relation.one_to_one or relation.one_to_many)
          and str(relation.field) not in OWN_ROWS]
        users = User.objects.filter(pk__in=user_ids).order_by('pk')
        rows = users.values_list('username', *(
          Exists(relation.related_model._base_manager.filter(
            **{lookup: OuterRef('pk')}))
          for relation, lookup in relations))
        kinds = []
        for relation, _ in relations:
            field, table = relation.field, relation.related_model
            if table._meta.auto_created:
                # A row of a many-to-many field, such as "along with" of a
                # changeset, has the name of that field.
                field = next(
                  many for many in table._meta.auto_created._meta.many_to_many
                  if many.remote_field.through is table)
            kinds.append('%s (%s)' % (field.model._meta.verbose_name_plural,
                                      field.verbose_name))
        return ['%s: %s' % (username, kind)
                for username, *found in rows
                for kind, exists in zip(kinds, found) if exists]

    def _items(self, user_ids):
        """
        Return the items that are only in collections of these users. They
        go with the users, but no foreign key says so: an item is tied to
        its collections by a many-to-many field.
        """
        return CollectionItem.objects.filter(
          collections__collector__user__in=user_ids).exclude(
          collections__in=Collection.objects.exclude(
            collector__user__in=user_ids)).order_by().distinct()

    def _item_rows(self, user_ids):
        """
        Return the rows that go with the items of these users: the ids of
        the items, their keywords and the ids of their dates. The page that
        asks to confirm counts these rows and delete_queryset deletes them,
        so that the page names each row that the delete removes.
        """
        found = list(self._items(user_ids).values_list(
          'pk', 'acquisition_date', 'sell_date'))
        items = [pk for pk, *_ in found]
        dates = {date for _, *pair in found for date in pair if date}
        keywords = TaggedItem.objects.filter(
          content_type=ContentType.objects.get_for_model(CollectionItem),
          object_id__in=items)
        return items, keywords, dates

    def _own_rows(self, users, request):
        """
        Return the rows that go with these users, for the page that asks to
        confirm: the lines, the count of each kind and the kinds that this
        admin may not delete.

        The lines are those of Django's own get_deleted_objects, which runs
        two queries for each keyword of a collection; here all are read
        together. The permission is asked of the admin, not of IndexerAdmin,
        which refuses the delete of a profile without its user.
        """
        collector = NestedObjects(using=User.objects.db, origin=users)
        collector.collect(users)
        prefetch_related_objects(
          list(collector.model_objs.get(TaggedItem, ())),
          'content_object', 'tag')
        perms_needed = set()

        def line(row):
            """The kind and name of a row, with a link to its admin page."""
            meta = row._meta
            if not self.admin_site.is_registered(type(row)):
                return '%s: %s' % (capfirst(meta.verbose_name), row)
            if not request.user.has_perm('%s.%s' % (
                  meta.app_label, get_permission_codename('delete', meta))):
                perms_needed.add(meta.verbose_name)
            url = reverse('%s:%s_%s_change' % (
              self.admin_site.name, meta.app_label, meta.model_name),
              args=(row.pk,))
            return format_html('{}: <a href="{}">{}</a>',
                               capfirst(meta.verbose_name), url, row)

        lines = collector.nested(line)
        rows = {model: len(found)
                for model, found in collector.model_objs.items()}
        # The items, their keywords and their dates are not in the lines: no
        # foreign key ties them to the users. Their counts are added, the
        # keywords to those of the collections.
        items, keywords, dates = self._item_rows([user.pk for user in users])
        if items:
            for model, count in ((CollectionItem, len(items)),
                                 (TaggedItem, keywords.count()),
                                 (Date, len(dates))):
                if count:
                    rows[model] = rows.get(model, 0) + count
        counts = {model._meta.verbose_name_plural: count
                  for model, count in rows.items()}
        return lines, counts, perms_needed

    def get_deleted_objects(self, objs, request):
        """
        Refuse the delete of users with history: Django calls this for the
        delete page and for "Delete selected users", before it deletes, and
        deletes nothing when the last value returned is not empty.
        """
        user_ids = [user.pk for user in objs]
        # A new row that points to a locked user or indexer waits, so none
        # is added between the look for history and the delete.
        list(User.objects.select_for_update().select_related('indexer')
             .filter(pk__in=user_ids))
        history = self._history(user_ids)
        if history:
            return [], {}, set(), history
        return *self._own_rows(objs, request), []

    def delete_model(self, request, obj):
        """
        Delete the user of the delete page, as "Delete selected users" does.
        """
        self.delete_queryset(request, User.objects.filter(pk=obj.pk))

    def delete_queryset(self, request, queryset):
        """
        Delete the users, and the items of their collections with them.

        QuerySet.delete() sends a query for each 100 items. After the links
        to the collections, which go with the users, and the keywords, no
        row points to the items, and then none to their dates, so each kind
        is deleted with one query.
        """
        items, keywords, dates = self._item_rows(
          queryset.values_list('pk', flat=True))
        super().delete_queryset(request, queryset)
        keywords.delete()
        for model, ids in ((CollectionItem, items), (Date, dates)):
            rows = model.objects.filter(pk__in=ids)
            rows._raw_delete(rows.db)


admin.site.register(Indexer, IndexerAdmin)
admin.site.register(ImpGrant, ImpGrantAdmin)
admin.site.unregister(User)
admin.site.register(User, AccountUserAdmin)
