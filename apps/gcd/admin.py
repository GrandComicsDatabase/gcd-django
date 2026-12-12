from django.contrib import admin

from .models import (MembershipType, NameType, NonComicWorkRole, CreditType,
                     NonComicWorkType, RelationType, School, SeriesBondType,
                     SourceType, FeatureType, FeatureRelationType, StoryType,
                     Degree, CodeNumberType, CharacterRelationType,
                     CharacterOrderType, StoryArcRelationType,
                     GroupRelationType, Multiverse, CharacterRole,
                     ExternalSite, TopicType)


class StoryTypeAdmin(admin.ModelAdmin):
    list_display = ('sort_code', 'name')
    list_display_links = ('name',)
    list_editable = ('sort_code',)


class SeriesBondTypeAdmin(admin.ModelAdmin):
    list_display = ('name',)


class ImpGrantAdmin(admin.ModelAdmin):
    raw_id_fields = ('indexer',)


class TopicTypeAdmin(admin.ModelAdmin):
    """
    Lists the topic types with the question that their topics answer.
    """
    list_display = ('name', 'question')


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
admin.site.register(TopicType, TopicTypeAdmin)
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
