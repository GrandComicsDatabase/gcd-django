from django.contrib import admin

from .models import (MembershipType, NameType, NonComicWorkRole, CreditType,
                     NonComicWorkType, RelationType, School, SeriesBondType,
                     SourceType, FeatureType, FeatureRelationType, StoryType,
                     Degree, CodeNumberType, CharacterRelationType,
                     CharacterOrderType, StoryArcRelationType,
                     GroupRelationType, Multiverse, CharacterRole,
                     ExternalSite, Genre, GenreName)


class StoryTypeAdmin(admin.ModelAdmin):
    list_display = ('sort_code', 'name')
    list_display_links = ('name',)
    list_editable = ('sort_code',)


class SeriesBondTypeAdmin(admin.ModelAdmin):
    list_display = ('name',)


class ImpGrantAdmin(admin.ModelAdmin):
    raw_id_fields = ('indexer',)


class ViewOnlyMixin:
    """
    Show the records and refuse every change: these are kept by fixtures
    and migrations.
    """
    def has_add_permission(self, request, obj=None):
        """Nobody adds a record."""
        return False

    def has_change_permission(self, request, obj=None):
        """Nobody changes a record."""
        return False

    def has_delete_permission(self, request, obj=None):
        """Nobody deletes a record."""
        return False


class GenreNameInline(ViewOnlyMixin, admin.TabularInline):
    """The names of a genre."""
    model = GenreName

    def get_queryset(self, request):
        """Read the names with their languages, for their genre's page."""
        return super().get_queryset(request).select_related('language')


class GenreAdmin(ViewOnlyMixin, admin.ModelAdmin):
    """The genres, each with its names per language."""
    list_display = ('sort_code', 'code', 'parent')
    list_display_links = ('code',)
    list_select_related = ('parent',)
    inlines = [GenreNameInline]


# register models without editing to admin panel
admin.site.register(StoryType, StoryTypeAdmin)
admin.site.register(Multiverse)
admin.site.register(CharacterRole)
admin.site.register(SeriesBondType, SeriesBondTypeAdmin)
admin.site.register(NameType)
admin.site.register(SourceType)
admin.site.register(CharacterOrderType)
admin.site.register(CreditType)
admin.site.register(CodeNumberType)
admin.site.register(FeatureType)
admin.site.register(FeatureRelationType)
admin.site.register(StoryArcRelationType)
admin.site.register(RelationType)
admin.site.register(MembershipType)
admin.site.register(NonComicWorkType)
admin.site.register(NonComicWorkRole)
admin.site.register(School)
admin.site.register(Degree)
admin.site.register(CharacterRelationType)
admin.site.register(GroupRelationType)
admin.site.register(ExternalSite)
admin.site.register(Genre, GenreAdmin)
