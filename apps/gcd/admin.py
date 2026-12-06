from django.contrib import admin
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet

from .models import (MembershipType, NameType, NonComicWorkRole, CreditType,
                     NonComicWorkType, RelationType, School, SeriesBondType,
                     SourceType, FeatureType, FeatureRelationType, StoryType,
                     Degree, CodeNumberType, CharacterRelationType,
                     CharacterOrderType, StoryArcRelationType,
                     GroupRelationType, Multiverse, CharacterRole,
                     ExternalSite, Topic, TopicNameDetail, TopicType)
from .models.character import keyword_is_used, topics_with_keyword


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


class TopicNameFormSet(BaseInlineFormSet):
    """
    Checks the names of a topic before the admin saves them.
    """

    def clean(self):
        """
        Refuses a keyword that tags no record, a keyword that is a name of
        another topic, the same keyword twice with the same language, and
        a topic without exactly one official name.
        """
        super().clean()
        if any(self.errors):
            return
        pairs = set()
        official_names = 0
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get('DELETE'):
                continue
            keyword = form.cleaned_data['keyword']
            pair = (keyword, form.cleaned_data['language'])
            if not keyword_is_used(keyword):
                form.add_error('keyword', 'The keyword tags no record.')
            elif topics_with_keyword(keyword).exclude(
                    id=self.instance.id).exists():
                form.add_error('keyword',
                               'The keyword is a name of another topic.')
            elif pair in pairs:
                form.add_error('keyword',
                               'The keyword is already a name in this '
                               'language.')
            pairs.add(pair)
            official_names += form.cleaned_data['is_official_name']
        if official_names != 1:
            raise ValidationError('A topic has exactly one official name.')


class TopicNameDetailInline(admin.TabularInline):
    """
    Edits the active names of a topic; a removed name is marked deleted.
    """
    model = TopicNameDetail
    formset = TopicNameFormSet
    fields = ('keyword', 'language', 'is_official_name')
    raw_id_fields = ('keyword',)
    extra = 1

    def get_queryset(self, request):
        """
        Returns the names that are not deleted, the ones the topic page
        shows.
        """
        return super().get_queryset(request).filter(deleted=False)


class TopicAdmin(admin.ModelAdmin):
    """
    Lists, enters and changes the topics with their names.
    """
    list_display = ('name', 'disambiguation', 'topic_type')
    list_filter = ('topic_type',)
    search_fields = ('name',)
    fields = ('name', 'disambiguation', 'topic_type', 'notes')
    inlines = (TopicNameDetailInline,)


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
admin.site.register(Topic, TopicAdmin)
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
