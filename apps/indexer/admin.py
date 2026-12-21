# -*- coding: utf-8 -*-


from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from django.db.models import Exists, OuterRef

from apps.indexer.models import Indexer, ImpGrant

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
            'fields': ('mentor', 'is_new', 'max_reservations', 'max_ongoing'),
        }),
        ('Profile', {
            'fields': ('country', 'languages', 'interests', 'deceased'),
        }),
        ('Preferences', {
            'fields': ('notify_on_approve', 'collapse_compare_view'),
        }),
    )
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


class AccountUserAdmin(UserAdmin):
    """
    Django's own user admin at /admin/auth/user/, which deletes only the
    accounts with no history (#991).

    An account has history when a row that is not in OWN_ROWS points to it,
    for example a change, a comment or a vote. It is closed with the Active
    box instead, so that its history stays tied to it.
    """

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

    def get_deleted_objects(self, objs, request):
        """
        Refuse the delete of users with history: Django calls this for the
        delete page and for "Delete selected users", before it deletes, and
        deletes nothing when the last value returned is not empty.
        """
        user_ids = [user.pk for user in objs]
        # A new row that points to a locked user waits, so none is added
        # between the look for history and the delete.
        list(User.objects.select_for_update().filter(pk__in=user_ids))
        history = self._history(user_ids)
        if history:
            return [], {}, set(), history
        deleted, counts, perms_needed, protected = \
            super().get_deleted_objects(objs, request)
        # IndexerAdmin refuses the delete of a profile alone; here the
        # profile goes with its user.
        if request.user.has_perm('indexer.delete_indexer'):
            perms_needed.discard(Indexer._meta.verbose_name)
        return deleted, counts, perms_needed, protected


admin.site.register(Indexer, IndexerAdmin)
admin.site.register(ImpGrant, ImpGrantAdmin)
admin.site.unregister(User)
admin.site.register(User, AccountUserAdmin)
