# -*- coding: utf-8 -*-
from rest_framework import serializers
from apps.gcd.models import Series, Publisher, Issue, Story
from apps.gcd.templatetags.credits import show_creator_credit, \
                                          show_keywords_as_text


class StorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Story
        fields = ['type', 'title', 'feature', 'sequence_number', 'page_count',
                  'script', 'pencils', 'inks', 'colors', 'letters', 'editing',
                  'job_number', 'genre', 'first_line', 'characters',
                  'synopsis', 'notes', 'keywords']

    type = serializers.StringRelatedField(read_only=True)

    script = serializers.SerializerMethodField()

    def _get_credit(self, obj, credit_type) -> str:
        if getattr(obj, f'no_{credit_type}', True):
            return "None"
        return (show_creator_credit(obj, credit_type, url=False))

    def get_script(self, obj) -> str:
        return (self._get_credit(obj, 'script'))

    pencils = serializers.SerializerMethodField()

    def get_pencils(self, obj) -> str:
        return (self._get_credit(obj, 'pencils'))

    inks = serializers.SerializerMethodField()

    def get_inks(self, obj) -> str:
        return (self._get_credit(obj, 'inks'))

    colors = serializers.SerializerMethodField()

    def get_colors(self, obj) -> str:
        return (self._get_credit(obj, 'colors'))

    letters = serializers.SerializerMethodField()

    def get_letters(self, obj) -> str:
        return (self._get_credit(obj, 'letters'))

    editing = serializers.SerializerMethodField()

    def get_editing(self, obj) -> str:
        return (self._get_credit(obj, 'editing'))

    feature = serializers.SerializerMethodField()

    def get_feature(self, obj) -> str:
        return (obj.show_feature_as_text())

    characters = serializers.SerializerMethodField()

    def get_characters(self, obj) -> str:
        return (obj.show_characters_as_text())

    keywords = serializers.SerializerMethodField()

    def get_keywords(self, obj) -> str:
        return (show_keywords_as_text(obj))


class IssueSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Issue
        fields = ['api_url', 'series_name', 'descriptor', 'number', 'volume',
                  'variant_name', 'title', 'publication_date', 'key_date',
                  'price', 'page_count', 'editing', 'indicia_publisher',
                  'brand_emblem', 'isbn', 'barcode', 'rating', 'on_sale_date',
                  'indicia_frequency', 'notes', 'variant_of',
                  'relation_type', 'series',
                  'indicia_printer', 'keywords', 'story_set', 'cover']

    story_set = StorySerializer(many=True, read_only=True)

    descriptor = serializers.SerializerMethodField()

    def get_descriptor(self, obj) -> str:
        return (obj.full_descriptor)

    indicia_publisher = serializers.StringRelatedField(read_only=True)
    brand_emblem = serializers.SerializerMethodField()
    def get_brand_emblem(self, obj) -> str:
        emblem_string = ''
        for brand_emblem in obj.brand_emblem.all():
            if emblem_string != '':
                emblem_string += '; '
            emblem_string += brand_emblem.name
        return (emblem_string)

    indicia_printer = serializers.SerializerMethodField()
    def get_indicia_printer(self, obj) -> str:
        printer_string = ''
        if obj.series.has_indicia_printer:
            for indicia_printer in obj.indicia_printer.all():
                if printer_string != '':
                    printer_string += '; '
                printer_string += indicia_printer.name
        return (printer_string)

    editing = serializers.SerializerMethodField()

    def get_editing(self, obj) -> str:
        return (show_creator_credit(obj, 'editing', url=False))

    keywords = serializers.SerializerMethodField()

    def get_keywords(self, obj) -> str:
        return (show_keywords_as_text(obj))

    cover = serializers.SerializerMethodField()

    def get_cover(self, obj) -> str:
        covers = obj.active_covers()
        if covers:
            cover_links = covers[0].get_base_url() + ("/w400/%d.jpg" %
                                                      covers[0].id)
        else:
            cover_links = ''
        return (cover_links)

    series_name = serializers.StringRelatedField(read_only=True,
                                                 source="series")

    relation_type = serializers.SerializerMethodField()

    def get_relation_type(self, obj) -> str | None:
        """Return what the issue is to variant_of: "variant" or "also known
        as", None without one."""
        if obj.variant_of_id is None:
            return None
        return obj.get_relation_type_display()

    def to_representation(self, issue):
        """
        An also known as record has the data of the issue it names (#1179),
        under its own address, series and number.
        """
        data = super().to_representation(issue.indexed_issue)
        if issue.is_also_known_as:
            own = super().to_representation(issue)
            data.update((field, own[field]) for field in (
              'api_url', 'series_name', 'descriptor', 'number', 'volume',
              'series', 'variant_of', 'relation_type') if field in own)
        return data


class IssueOnlySerializer(IssueSerializer):
    class Meta:
        model = Issue
        fields = ['api_url', 'series_name', 'descriptor', 'publication_date',
                  'price', 'page_count', 'variant_of', 'relation_type',
                  'series',]


class SeriesOverviewItemSerializer(serializers.ModelSerializer):
    """
    Serializes one row of the Cover and Main Story Overview table
    (/series/<id>/overview/) as structured JSON.

    Fields mirror what the HTML view renders per issue:
    - cover_url: direct image link (empty string if no scan exists)
    - longest_story: the longest comic-story sequence (type 19) for the issue,
      or null if none exists.  Variant issues fall back to their parent's story,
      matching the HTML table behaviour.

    An also known as record keeps its id, number and descriptor; its dates,
    cover and longest story are those of the issue it names (#1179).
    """

    class Meta:
        model = Issue
        fields = [
            'issue_id', 'descriptor', 'number', 'publication_date',
            'on_sale_date', 'key_date', 'cover_url', 'longest_story',
        ]

    issue_id = serializers.IntegerField(source='id')
    publication_date = serializers.CharField(
        source='indexed_issue.publication_date')
    on_sale_date = serializers.CharField(source='indexed_issue.on_sale_date')
    key_date = serializers.CharField(source='indexed_issue.key_date')

    descriptor = serializers.SerializerMethodField()

    def get_descriptor(self, obj) -> str:
        return obj.full_descriptor

    cover_url = serializers.SerializerMethodField()

    def get_cover_url(self, obj) -> str:
        covers = getattr(obj.indexed_issue, 'active_covers_list', [])
        if covers:
            cover = covers[0]
            return cover.get_base_url() + ("/w400/%d.jpg" % cover.id)
        return ""

    longest_story = serializers.SerializerMethodField()

    def get_longest_story(self, obj):
        stories = getattr(obj.indexed_issue, 'longest_story_list', [])
        if stories:
            return StorySerializer(stories[0]).data
        return None


class SeriesSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Series
        fields = ['api_url', 'name', 'country', 'language',
                  'active_issues', 'issue_descriptors',
                  'color', 'dimensions', 'paper_stock', 'binding',
                  'publishing_format', 'notes', 'year_began', 'year_ended',
                  "publisher"]

    country = serializers.SlugRelatedField(read_only=True, slug_field='code')
    language = serializers.SlugRelatedField(read_only=True, slug_field='code')

    active_issues = serializers.HyperlinkedRelatedField(
      many=True, read_only=True, view_name='issue-detail')

    issue_descriptors = serializers.SerializerMethodField()

    def get_issue_descriptors(self, obj) -> list:
        return [issue.full_descriptor for issue in obj.active_issues()]


class PublisherSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Publisher
        exclude = ['created', 'deleted', 'external_link']

    country = serializers.SlugRelatedField(read_only=True, slug_field='code')


# class BrandSerializer(serializers.HyperlinkedModelSerializer):
#     class Meta:
#         model = Brand
#         exclude = ['created', 'deleted', ]


# class BrandGroupSerializer(serializers.HyperlinkedModelSerializer):
#     class Meta:
#         model = BrandGroup
#         exclude = ['created', 'deleted', ]


# class IndiciaPublisherSerializer(serializers.HyperlinkedModelSerializer):
#     class Meta:
#         model = IndiciaPublisher
#         exclude = ['created', 'deleted', ]

#     country = serializers.PrimaryKeyRelatedField(read_only=True)
