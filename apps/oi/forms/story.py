# -*- coding: utf-8 -*-

from django import forms
from django.conf import settings
from django.db.models import Prefetch, prefetch_related_objects
from django.forms.models import ModelChoiceIterator, inlineformset_factory

from dal import autocomplete, forward

from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Field, HTML
from crispy_forms.utils import render_field
from crispy_forms.bootstrap import (
    Tab,
)
from markdownx.widgets import MarkdownxWidget
from taggit.models import Tag

from apps.oi.models import (
    get_reprint_field_list, get_story_field_list, remove_leading_article,
    BiblioEntryRevision, ReprintRevision, StoryRevision, StoryArcRevision,
    StoryArcRelationRevision, StoryCreditRevision, StoryCharacterRevision,
    StoryGroupRevision)


from apps.gcd.models import CreatorNameDetail, CreatorSignature, StoryType, \
                            FeatureLogo, FeatureNameDetail, \
                            CharacterNameDetail, \
                            GroupNameDetail, CharacterRole, StoryArc, \
                            StoryArcRelationType, Universe, \
                            STORY_TYPES, NON_OPTIONAL_TYPES, \
                            OLD_TYPES, CREDIT_TYPES, INDEXED
from apps.gcd.models.support import GENRES
from apps.gcd.models.story import NO_FEATURE_TYPES, NO_GENRE_TYPES

from .custom_layout_object import Formset, FormsetTabHolder
from .support import (
    _get_comments_form_field, _set_help_labels, _clean_keywords,
    _strip_list, _set_title_case_button,
    combine_reverse_relations, GENERIC_ERROR_MESSAGE, NO_CREATOR_CREDIT_HELP,
    KEYWORDS_HELP, BaseForm, SEQUENCE_HELP_LINKS, CREDIT_NAME_LABEL,
    BIBLIOGRAPHIC_ENTRY_HELP_LINKS, KeywordBaseForm,
    BIBLIOGRAPHIC_ENTRY_HELP_TEXT, HiddenInputWithHelp, PageCountInput)


def get_reprint_revision_form(revision=None, user=None):
    class RuntimeReprintRevisionForm(ReprintRevisionForm):
        def as_table(self):
            # TODO: Why is there commented-out code?
            # if not user or user.indexer.show_wiki_links:
            #   _set_help_labels(self, REPRINT_HELP_LINKS)
            return super(RuntimeReprintRevisionForm, self).as_table()
    return RuntimeReprintRevisionForm


class ReprintRevisionForm(forms.ModelForm):
    class Meta:
        model = ReprintRevision
        fields = get_reprint_field_list()


class GenreCheckboxSelectMultiple(forms.CheckboxSelectMultiple):
    option_template_name = 'forms/widgets/checkbox_option.html'


def _genre_choices(language=None, additional_genres=None):
    fantasy_id = GENRES['en'].index('fantasy')
    if language and language.code != 'en' and language.code in GENRES:
        choices = [[g, g + ' / ' + h]
                   for g, h in zip(GENRES['en'], GENRES[language.code])]
        choices[fantasy_id] = [
            'fantasy',
            ('fantasy-supernatural / %s' %
             GENRES[language.code][fantasy_id])
        ]
    else:
        choices = [[g, g] for g in GENRES['en']]
        choices[fantasy_id] = ['fantasy', 'fantasy-supernatural']
    if additional_genres:
        additional_genres.reverse()
        for genre in additional_genres:
            choices.insert(0, [genre, genre + ' (deprecated)'])
    return forms.MultipleChoiceField(
        required=False,
        widget=GenreCheckboxSelectMultiple(attrs={
          'class': 'overflow-y-auto max-h-60 border border-gray-400 '
                   'px-1 inline-block rounded'}),
        choices=choices)


def non_comics_sequence_types(series, issue):
    """
    Return the sequence types offered for a new sequence in the issue of a
    series which is not a comics publication.
    """
    sequence_filter = ['comic story', 'photo story', 'cartoon',
                       'cover reprint (on interior page)',
                       'comics-form advertising',
                       'preview (from the publisher)']
    if series.has_about_comics is True:
        sequence_filter.append('about comics')
        if issue.is_indexed == INDEXED['full']:
            sequence_filter.extend(['cover',
                                    'illustration'])
        elif issue.is_indexed >= INDEXED['ten_percent']:
            sequence_filter.extend(['cover',])
    return StoryType.objects.filter(name__in=sequence_filter)


def get_story_revision_form(revision=None, user=None,
                            issue_revision=None):
    extra = {}
    additional_genres = []
    selected_genres = []
    current_type_not_allowed_id = None
    # either there is a revision (editing a sequence) or
    # an issue_revision (adding a sequence)
    if revision is not None:
        changeset = revision.changeset
        # Don't allow blanking out the type field.  However, when its a
        # new story make indexers consciously choose a type by allowing
        # an empty initial value.  So only set None if there is an existing
        # story revision.
        extra['empty_label'] = None
        if revision.issue:
            issue = revision.issue
            series = issue.series
        else:
            # stories for variants in variant-add next to issue have issue
            if getattr(revision.my_issue_revision, 'other_issue_revision'):
                issue = revision.my_issue_revision.other_issue_revision.issue
            else:
                issue = revision.my_issue_revision.variant_of
            # as when adding the sequence, the series of the variant
            series = revision.my_issue_revision.series
        if revision.genre:
            genres = revision.genre.split(';')
            for genre in genres:
                genre = genre.strip().lower()
                if genre not in GENRES['en']:
                    additional_genres.append(genre)
                selected_genres.append(genre)
            revision.genre = selected_genres
    else:
        issue = issue_revision.issue
        series = issue_revision.series
        changeset = issue_revision.changeset
    is_comics_publication = series.is_comics_publication
    has_about_comics = series.has_about_comics
    language = series.language
    issue_year = issue.key_date[:4] if issue else None
    if issue_year and not issue_year.isnumeric():
        issue_year = None

    # for variants we can only have cover sequences (for now)
    if (revision and (revision.issue is None or revision.issue.variant_of))\
       or (revision is None and (issue_revision.issue is None
                                 or issue_revision.variant_of)):
        queryset = StoryType.objects.filter(name='cover')
        # an added story can have a different type, do not overwrite
        if revision and revision.type not in queryset:
            current_type_not_allowed_id = revision.type.id
            queryset = queryset | StoryType.objects.filter(id=revision.type.id)
    elif not is_comics_publication:
        queryset = non_comics_sequence_types(series, issue)
        # an added story can have a different type, do not overwrite
        if revision and revision.type not in queryset:
            current_type_not_allowed_id = revision.type.id
            queryset = queryset | StoryType.objects.filter(id=revision.type.id)
    else:
        special_types = ['filler', ]
        if has_about_comics is False:
            special_types.append('about comics')
        special_types.extend([i for i in OLD_TYPES])
        queryset = StoryType.objects.all()
        if revision is None or (revision is not None and
                                revision.type.name not in special_types):
            queryset = queryset.exclude(name__in=special_types)
        else:
            queryset = queryset.exclude(name__in=OLD_TYPES)

    class RuntimeStoryRevisionForm(StoryRevisionForm):
        type = forms.ModelChoiceField(queryset=queryset, **extra)
        genre = _genre_choices(language=language,
                               additional_genres=additional_genres)
        language_code = forms.CharField(widget=forms.HiddenInput,
                                        initial=language.code)
        year = forms.CharField(widget=forms.HiddenInput,
                               initial=issue_year, required=False)

        def __init__(self, *args, **kwargs):
            kwargs['user'] = user
            super(RuntimeStoryRevisionForm, self).__init__(*args, **kwargs)
            _set_title_case_button(self, language)
            if revision and revision.feature != '':
                self.fields['feature'].label = \
                  '<btn class="btn-blue-editing inline">' \
                  '<input type="submit" name="save_migrate_feature"' \
                  ' value="Migrate"></btn></td> Feature'

        def save(self, commit=True):
            instance = super(RuntimeStoryRevisionForm,
                             self).save(commit=commit)
            if instance.id:
                self.save_characters(instance)
            return instance

        def save_characters(self, instance):
            appearing_characters = self.cleaned_data['appearing_characters']
            if self.cleaned_data['use_universe'] and \
               self.cleaned_data['universe'].count() == 1:
                universe = self.cleaned_data['universe'].get()
            else:
                universe = None
            if appearing_characters:
                additional_information = self.cleaned_data[
                  'appearing_characters_additional_information']
                if additional_information:
                    role = self.cleaned_data['appearing_characters_role']
                    flashback = self.cleaned_data[
                      'appearing_characters_flashback']
                    origin = self.cleaned_data['appearing_characters_origin']
                    death = self.cleaned_data['appearing_characters_death']
                    notes = self.cleaned_data['appearing_characters_notes']
                else:
                    role = None
                    flashback = False
                    origin = False
                    death = False
                    notes = ''
                for character in appearing_characters:
                    story_character = StoryCharacterRevision(
                      character=character,
                      universe=universe,
                      role=role,
                      is_flashback=flashback,
                      is_origin=origin,
                      is_death=death,
                      notes=notes,
                      story_revision=instance,
                      changeset=changeset)
                    story_character.save()
            group_name = self.cleaned_data['group_name']
            if group_name:
                group_members = self.cleaned_data['group_members']
                story_group = StoryGroupRevision(group_name=group_name,
                                                 universe=universe,
                                                 story_revision=instance,
                                                 changeset=changeset)
                story_group.save()
                additional_information = self.cleaned_data[
                  'group_members_additional_information']
                if additional_information:
                    role = self.cleaned_data['group_members_role']
                    flashback = self.cleaned_data['group_members_flashback']
                    origin = self.cleaned_data['group_members_origin']
                    death = self.cleaned_data['group_members_death']
                    notes = self.cleaned_data['group_members_notes']
                else:
                    role = None
                    flashback = False
                    origin = False
                    death = False
                    notes = ''
                for member in group_members:
                    story_character = StoryCharacterRevision(
                      character=member,
                      role=role,
                      is_flashback=flashback,
                      is_origin=origin,
                      is_death=death,
                      notes=notes,
                      universe=universe,
                      group_universe=universe,
                      story_revision=instance,
                      changeset=changeset)
                    story_character.save()
                    story_character.group_name.add(group_name)

        def clean_type(self):
            if queryset:
                type = self.cleaned_data['type']
                sequence_queryset = queryset.exclude(
                  id=current_type_not_allowed_id)
                if type not in sequence_queryset:
                    raise forms.ValidationError(
                      ['Sequence type not allowed for this issue or series.'])
            return type
    return RuntimeStoryRevisionForm


class StoryCreditRevisionForm(forms.ModelForm):
    class Meta:
        model = StoryCreditRevision
        fields = ['creator', 'credit_type', 'is_credited', 'credited_as',
                  'is_signed', 'signature', 'signed_as', 'uncertain',
                  'is_sourced', 'sourced_by', 'credit_name']
        help_texts = {
            'credit_type':
                'Selecting multi-credit entries such as <i>pencil and inks</i>'
                ', or <i>pencils, inks, and colors</i>, will after saving '
                'create credit entries for the different credit types. '
                'Selecting <i>painting</i> will add also a credit '
                'description.',
            'credit_name':
                'Enter here additional specifications for the credit, for '
                'example <i>finishes</i>, <i>flats</i>, or <i>pages 1-3</i>.',
            'is_credited':
                'Check in case the creator is credited. The credited name '
                'shall correspond to the selected name. You can also enter '
                'the credited name in the unfolded <i>credited as</i> field.',
            'credited_as':
                'You can enter here the credited name. If the entered text '
                'matches an existing name for the selected creator a database '
                'link will be generated on approval. '
                'Unusual or one-off credited names do not get a name record.',
            'is_signed':
                'Check in case the creator did sign.',
            'signed_as':
                'If the signature is not available you can enter a '
                'transcription of the text of the signature here, without any '
                'description of the visual, added years, etc. On approval'
                ' a generic textual signature will be auto-created. If '
                ' you want to record the visuals of the signature, you first '
                'have to upload an image in a separate signature change.',
            'uncertain':
                'Check in case the credit is uncertain.',
            'is_sourced':
                'Check in case the entered credit has external sources.',
            'sourced_by':
                'A concise and clear description of the external source of '
                'the credit.'
        }
        labels = {'credit_name': CREDIT_NAME_LABEL}
        widgets = {
            'sourced_by': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
        }

    def __init__(self, *args, **kwargs):
        super(StoryCreditRevisionForm, self).__init__(*args, **kwargs)
        # If we want to use the helper, need to change formset.html to
        # use crispy. Need to investigate the interplay with dynamic
        # formset if one does more than simple layout changes in the helper.
        # For example, 'add another' clears entries in the form, so one
        # would need IDs in it ?!
        # The helper is currently not used !
        self.helper = FormHelper()
        self.helper.form_tag = False
        # self.helper.disable_csrf = True
        self.formset_helper = StoryFormSetHelper()
        self.fields['creator'].label_suffix = ''
        self.fields['credit_name'].label_suffix = ''
        fields = list(self.fields)
        fields.append('id')
        field_list = [BaseField(Field(field,
                                      template='oi/bits/uni_field.html'))
                      for field in fields]
        self.helper.layout = Layout(*(f for f in field_list))
        if self.instance.id:
            self.fields['credit_type'].empty_label = None
            self.fields['credit_type'].help_text = ''

    creator = forms.ModelChoiceField(
      queryset=CreatorNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2(url='creator_name_autocomplete',
                                       attrs={'class': 'w-full'},
                                       forward=['year']),
      required=True,
      help_text='By entering (any part of) a name select a creator from the'
                ' database. Search for the name of the ghosted creator for '
                'ghost work.',
      label='Creator: <br class="max-sm:hidden">'
            '<button hx-get="/select/creator/by_detail/" type="button" '
            'hx-vals="js:{\'name_detail_id\': getSelectValue(event)}" '
            'hx-on:htmx:after-request="setSelectValue(event)" '
            'hx-swap="none" class="mx-0 btn-blue-editing inline">To Official'
            '</button>'
    )

    signature = forms.ModelChoiceField(
      queryset=CreatorSignature.objects.all(),
      widget=autocomplete.ModelSelect2(url='creator_signature_autocomplete',
                                       attrs={'data-html': True,
                                              'class': 'w-full'},
                                       forward=['creator']),
      help_text='Select an existing signature for the creator.',
      required=False,
    )

    def clean(self):
        cd = self.cleaned_data
        if cd['credited_as'] and not cd['is_credited']:
            cd['credited_as'] = ""

        if cd['credited_as'] and 'creator' not in cd:
            raise forms.ValidationError(
              ['Name entered in "credited as" without selecting creator.']
            )

        if cd['credited_as'] and cd['credited_as'] == cd['creator'].name:
            raise forms.ValidationError(
              ['Name entered as "credited as" is identical to the creator '
               'name.']
            )

        if cd['signed_as'] and not cd['is_signed']:
            cd['signed_as'] = ""

        if cd['signature'] and not cd['is_signed']:
            cd['signature'] = None

        if cd['signature'] and cd['signed_as']:
            raise forms.ValidationError(
              ['Either select a signature or enter a transcription of the '
               'text of the signature, but not both']
            )

        if cd['signature'] and 'creator' in cd:
            if cd['signature'].creator != cd['creator'].creator:
                raise forms.ValidationError(
                  ['Creator of selected signature differs from selected '
                   'creator.']
                )

        if cd['sourced_by'] and not cd['is_sourced']:
            cd['sourced_by'] = ""

        if cd['credit_name']:
            if cd['credit_name'].strip() == "credited":
                raise forms.ValidationError(
                    ['"Credit description" cannot be "credited". Please tick '
                     '"Is credited" instead.']
                )

            elif cd['credit_name'].strip().endswith("(credited"):
                raise forms.ValidationError(
                    ['"Credit description" cannot end with "(credited". '
                     'Please tick "Is credited" instead.']
                )

            elif cd['credit_name'].strip().endswith(", credited"):
                raise forms.ValidationError(
                    ['"Credit description" cannot end with ", credited". '
                     'Please tick "Is credited" instead.']
                )

            elif cd['credit_name'].strip().startswith("credited as"):
                raise forms.ValidationError(
                    ['"Credit description" cannot start with "credited as". '
                     'Please use the "credited as" field and '
                     'tick "Is credited" instead.']
                )

class StoryFormSetHelper(FormHelper):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.form_tag = False
        self.disable_csrf = True


StoryRevisionFormSet = inlineformset_factory(
    StoryRevision, StoryCreditRevision, form=StoryCreditRevisionForm,
    can_delete=True, extra=1)


class _SelectedChoices(ModelChoiceIterator):
    """Render a GET widget's initial objects without querying them again.

    DAL normally filters the widget's queryset to its selected IDs. These
    objects are already in display order on the formset's loaded instance.
    Keep the field's own choices and validation queryset unchanged.
    """

    def __init__(self, field, objects):
        super().__init__(field)
        self.objects = objects

    def __iter__(self):
        if self.field.empty_label is not None:
            yield '', self.field.empty_label
        for obj in self.objects:
            yield self.choice(obj)

    def __len__(self):
        return len(self.objects) + int(self.field.empty_label is not None)

    def __bool__(self):
        return bool(len(self))


def _use_loaded_selects(form, *names):
    for name in names:
        field = form.fields[name]
        obj = getattr(form.instance, name)
        field.widget.choices = _SelectedChoices(field, [obj] if obj else [])


class _StoryRowChoice(forms.ModelChoiceField):
    """Reuse only an exact primary key fetched for this validation pass."""

    loaded = None

    def to_python(self, value):
        if self.loaded is not None and value == str(self.loaded.pk):
            return self.loaded
        return super().to_python(value)


class _StoryGroupChoices(forms.ModelMultipleChoiceField):
    """Validate identical group selections once; still run every validator."""

    checked = None

    def _check_values(self, value):
        if self.checked is None or not all(isinstance(v, str) for v in value):
            return super()._check_values(value)
        key = tuple(value)
        if key not in self.checked:
            self.checked[key] = super()._check_values(value)
        return self.checked[key]


class StoryCharacterRevisionForm(forms.ModelForm):
    class Meta:
        model = StoryCharacterRevision
        fields = ['character', 'additional_information', 'role', 'universe',
                  'group_name', 'group_universe',
                  'is_flashback', 'is_origin', 'is_death', 'notes']
        help_texts = {
            'role':
                'You can enter what role the character played in the story',
            'group_name':
                'Character is appearing as a member of these groups.',
        }
        labels = {'is_flashback': 'Flashback',
                  'is_origin': 'Origin',
                  'is_death': 'Death'}
        widgets = {
            'notes': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
        }

    def __init__(self, *args, **kwargs):
        super(StoryCharacterRevisionForm, self).__init__(*args, **kwargs)
        # The helper is currently not used !
        # See comments above for the StoryCreditRevisionForm
        self.helper = FormHelper()
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        self.formset_helper = StoryFormSetHelper()
        fields = list(self.fields)
        fields.append('id')
        field_list = [BaseField(Field(field,
                                      template='oi/bits/uni_field.html'))
                      for field in fields]
        self.helper.layout = Layout(*(f for f in field_list))
        instance = kwargs.get('instance', None)
        if instance:
            if instance.role or instance.group_name.exists() or \
               instance.universe or \
               instance.is_flashback or instance.is_origin or \
               instance.is_death or instance.notes:
                self.fields['additional_information'].initial = True
            if instance.characterorderrevision_set.exists():
                self.no_delete = True
                self.fields['character'].help_text = \
                    'Characters that are part of a character order cannot be '\
                    'removed.'
                if self.instance and self.instance.character:
                    self.fields['character'].widget.forward = [
                        forward.Const(self.instance.character.id,
                                      'current_character_id')
                    ]

    character = _StoryRowChoice(
      queryset=CharacterNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2(url='character_name_autocomplete',
                                       forward=['language_code', 'group_name'],
                                       attrs={'class': 'w-full'}),
      required=True,
      help_text='By entering (any part of) a name select a character from the'
                ' database.'
    )

    group_name = _StoryGroupChoices(
      queryset=GroupNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2Multiple(
        url='group_name_autocomplete',
        attrs={'class': 'w-full'},
        forward=[forward.Field('character', 'character_name'),
                 'language_code']),
      help_text='Select a group the character is appearing as a member of.',
      required=False,
    )

    additional_information = forms.BooleanField(
      required=False,
      help_text='Click to enter role, group, flashback, origin, death, or '
                'notes.')

    universe = forms.ModelChoiceField(
      queryset=Universe.objects.all(),
      widget=autocomplete.ModelSelect2(
                          url='universe_autocomplete',
                          attrs={'class': 'w-full'}),
      required=False,
      help_text='Select the universe, if any, from which the character '
                'originates. Use "mainstream" for the principal universe '
                'of a publisher.'
    )

    group_universe = forms.ModelChoiceField(
      queryset=Universe.objects.all(),
      widget=autocomplete.ModelSelect2(
                          url='universe_autocomplete',
                          attrs={'class': 'w-full'}),
      required=False,
      help_text='Select the universe, if any, for the group of the character. '
                'If left empty, the value will default to the selected '
                'universe for the character.'
    )

    def clean(self):
        """
        Check the group fields of a character row against each other and
        against the group memberships of the character. A field that
        failed its own check (e.g. a group no longer in the database) is
        not in cleaned_data and already shows its error, so the checks
        that need it are left out.
        """
        cd = self.cleaned_data
        if cd.get('group_universe') and 'group_name' in cd and \
           not cd['group_name']:
            raise forms.ValidationError(
              ['Cannot select a group universe without a group.'])

        if cd.get('group_name') and 'character' in cd and cd['character']:
            memberships = cd['character'].character.active_memberships()
            character_groups = {m.group_id for m in memberships}
            for group in cd['group_name']:
                if group.group_id not in character_groups:
                    raise forms.ValidationError(
                      ['%s is not member of the group %s' % (
                        cd['character'].character, group.group)]
                    )


class BaseStoryCharacterRevisionFormSet(forms.models.BaseInlineFormSet):
    def __init__(self, *args, editor_load=False, **kwargs):
        super().__init__(*args, **kwargs)
        if editor_load and not self.is_bound:
            self._load_editor_choices()
        elif self.is_bound:
            # Only batch the initial values. Submitted choices must still
            # go through the fields' normal querysets and validators.
            self.queryset = self.queryset.select_related(
                'character', 'role', 'universe',
            ).prefetch_related('group_name', 'characterorderrevision_set')
        queryset = kwargs.get('queryset')
        if queryset:
            order_map = queryset.order_map
            for form in self.forms:
                form.order = order_map.get(form.instance.id, 99999)
            if self.queryset:
                self.forms.sort(key=lambda form: form.order)

    def add_fields(self, form, index):
        super().add_fields(form, index)
        if self.is_bound and index is not None:
            # Django adds the hidden revision key when building the formset.
            field = form.fields['id']
            form.fields['id'] = _StoryRowChoice(
                field.queryset, widget=field.widget, initial=field.initial,
                required=field.required)

    def full_clean(self):
        if not self.is_bound or not self.management_form.is_valid():
            return super().full_clean()
        if len(self.forms) < 2:
            return super().full_clean()
        # Row-specific restrictions must be evaluated by the actual field.
        if any(form.fields[name].queryset.query.has_filters()
               for form in self.forms
               for name in ('character', 'id', 'group_name')):
            return super().full_clean()

        try:
            self._load_submitted_choices()
            super().full_clean()
        finally:
            for form in self.forms:
                form.fields['character'].loaded = None
                form.fields['id'].loaded = None
                form.fields['group_name'].checked = None

    def _load_submitted_choices(self):
        # Only batch ordinary posted keys. Leave malformed or missing values
        # to Django, including the model's independent foreign key checks.
        ids = []
        for form in self.forms:
            value = form['character'].data
            if (isinstance(value, str) and len(value) <= 18 and
                    value.isascii() and value.isdecimal()):
                ids.append(int(value))
            else:
                ids.append(None)
        names = self.forms[0].fields['character'].queryset.select_related(
            'character').in_bulk(set(ids) - {None})
        # Re-read the hidden IDs rather than validating against mutable
        # model instances constructed when the formset was initialized.
        revisions = self.forms[0].fields['id'].queryset.in_bulk(
            {form.instance.pk for form in self.initial_forms
             if form.instance.pk is not None})
        grouped = []
        checked = {}
        for form, pk in zip(self.forms, ids):
            name = names.get(pk)
            form.fields['character'].loaded = name
            form.fields['id'].loaded = revisions.get(form.instance.pk)
            form.fields['group_name'].checked = checked
            if name and form['group_name'].data:
                grouped.append(name.character)
        prefetch_related_objects(grouped, 'memberships')

    def _load_editor_choices(self):
        # Load on the inline queryset before constructing the forms, not
        # on the queryset used separately to order civilian identities.
        groups = GroupNameDetail.objects.select_related(
            'group__language', 'group__universe')
        self.queryset = self.queryset.select_related(
            'character__character__language',
            'character__character__universe', 'role',
            'universe__verse', 'group_universe__verse',
        ).prefetch_related(
            'characterorderrevision_set',
            Prefetch('group_name', queryset=groups))
        if not self.initial_forms:
            return

        roles = [choice for choice in self.forms[0].fields['role'].choices]
        for form in self.forms:
            form.fields['role'].widget.choices = roles
        for form in self.initial_forms:
            _use_loaded_selects(form, 'character', 'universe',
                                'group_universe')
            field = form.fields['group_name']
            field.widget.choices = _SelectedChoices(
                field, form.instance.group_name.all())


StoryCharacterRevisionFormSet = inlineformset_factory(
    StoryRevision, StoryCharacterRevision,
    form=StoryCharacterRevisionForm,
    formset=BaseStoryCharacterRevisionFormSet,
    can_delete=True, extra=1)


class StoryGroupRevisionForm(forms.ModelForm):
    class Meta:
        model = StoryGroupRevision
        fields = ['group_name', 'universe', 'notes']
        widgets = {
            'notes': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
        }

    def __init__(self, *args, **kwargs):
        super(StoryGroupRevisionForm, self).__init__(*args, **kwargs)
        # The helper is currently not used !
        # See comments above for the StoryCreditRevisionForm
        self.helper = FormHelper()
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        self.formset_helper = StoryFormSetHelper()
        fields = list(self.fields)
        fields.append('id')
        field_list = [BaseField(Field(field,
                                      template='oi/bits/uni_field.html'))
                      for field in fields]
        self.helper.layout = Layout(*(f for f in field_list))

    group_name = forms.ModelChoiceField(
      queryset=GroupNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2(url='group_name_autocomplete',
                                       forward=['language_code'],
                                       attrs={'class': 'w-full'}),
      required=True,
      help_text='By entering (any part of) a name select a group from the'
                ' database.'
    )

    universe = forms.ModelChoiceField(
      queryset=Universe.objects.all(),
      widget=autocomplete.ModelSelect2(
                          url='universe_autocomplete',
                          attrs={'class': 'w-full'}),
      required=False,
      help_text='Select the universe, if any, from which the group '
                'originates. Use "mainstream" for the principal universe '
                'of a publisher.'
    )


class BaseStoryGroupRevisionFormSet(forms.models.BaseInlineFormSet):
    def __init__(self, *args, editor_load=False, **kwargs):
        super().__init__(*args, **kwargs)
        if editor_load and not self.is_bound:
            self.queryset = self.queryset.select_related(
                'group_name__group__language', 'group_name__group__universe',
                'universe__verse')
            for form in self.initial_forms:
                _use_loaded_selects(form, 'group_name', 'universe')


StoryGroupRevisionFormSet = inlineformset_factory(
    StoryRevision, StoryGroupRevision, form=StoryGroupRevisionForm,
    formset=BaseStoryGroupRevisionFormSet,
    can_delete=True, extra=1)


# TODO check with crispy 2.0, why here and in custom_layout ?
class BaseField(Field):
    def render(self, form, context, renderer=None,
               template_pack=None):
        fields = ''
        for field in self.fields:
            fields += render_field(field, form, context,
                                   template_pack=template_pack)
        return fields


class StoryRevisionForm(KeywordBaseForm):
    class Meta:
        model = StoryRevision
        fields = get_story_field_list()
        sequence_type_list = ['script', 'pencils', 'inks', 'colors',
                              'letters', 'editing']
        sequence_type_list.reverse()
        for seq_type in sequence_type_list:
            fields.pop(fields.index('no_%s' % seq_type))
            fields.insert(fields.index('page_count_uncertain')+1,
                          'no_%s' % seq_type)

        fields.insert(fields.index('no_script'), 'no_creator_help')
        fields.insert(fields.index('script'), 'creator_help')
        fields.insert(fields.index('characters'), 'character_help')
        fields.insert(fields.index('characters'), 'universe')
        fields.insert(fields.index('characters'), 'use_universe')
        fields.insert(fields.index('characters'), 'appearing_characters')
        fields.insert(fields.index('characters'),
                      'appearing_characters_additional_information')
        fields.insert(fields.index('characters'), 'appearing_characters_role')
        fields.insert(fields.index('characters'),
                      'appearing_characters_flashback')
        fields.insert(fields.index('characters'),
                      'appearing_characters_origin')
        fields.insert(fields.index('characters'), 'appearing_characters_death')
        fields.insert(fields.index('characters'), 'appearing_characters_notes')
        fields.insert(fields.index('characters'), 'group_name')
        fields.insert(fields.index('group_name')+1, 'group_members')
        fields.insert(fields.index('characters'),
                      'group_members_additional_information')
        fields.insert(fields.index('characters'), 'group_members_role')
        fields.insert(fields.index('characters'), 'group_members_flashback')
        fields.insert(fields.index('characters'), 'group_members_origin')
        fields.insert(fields.index('characters'), 'group_members_death')
        fields.insert(fields.index('characters'), 'group_members_notes')
        fields.insert(fields.index('characters'), 'one_character_help')
        fields.insert(fields.index('keywords') + 1, 'keyword_objects')
        widgets = {
            'feature': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
        }
        help_texts = {
            'keywords':
                KEYWORDS_HELP,
        }

    class Media:
        js = ('js/oi/title_case.js',)

    def __init__(self, *args, **kwargs):
        """
        Initialize the StoryRevisionForm with custom layout and field
        organization.

        This form constructor creates a complex layout with multiple sections
        for story revision, including sequence details, creator credits, and
        character information. The layout can be organized either as a single
        form or with tabs based on user preferences.

        Args:
            *args: Variable length argument list passed to parent form.
            **kwargs: Arbitrary keyword arguments. Must include:
                user: The user object with indexer preferences (use_tabs flag).

        The form includes:
            - sequence details section with genre information
            - creator credits section with formset support
            - characters section with universe assignment and formsets
            - dynamic HTML elements for genre display
            - dynamic HTML elements for character universe management
            - conditional buttons for character appearance order
            - tab-based or linear layout based on user preferences
            - custom field templates and Bootstrap horizontal form styling

        Layout Organization:
            - If use_tabs is False: All fields are displayed linearly
            - If use_tabs is True: Fields are organized into three tabs:
            1. Sequence Details: Main story information and remaining fields
            2. Creator Credits: Creator formset and related fields
            3. Characters: Character formsets, groups, and universe management
        """
        user = kwargs.pop('user')
        super(StoryRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-md-3 create-label'
        self.helper.field_class = 'col-md-9'
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        self.fields['characters'].label = 'd) Characters'
        fields = list(self.fields)
        genres = fields.index('genre')
        field_list = [BaseField(Field(field,
                                      template='oi/bits/uni_field.html'))
                      for field in fields[:genres]]
        field_list.append(HTML(
            '<tr class="mb-2"><th>Genre from Feature:</th>'
            '<td><div id="feature-genres"></div></td></tr>'))
        field_list.append(HTML(
          '<tr class="mb-2"><th>Selected Genre:</th>'
          '<td id="selected-genres"></td></tr>'))

        credits_start = fields.index('creator_help')
        field_list.extend([BaseField(Field(field,
                                     template='oi/bits/uni_field.html'))
                           for field in fields[genres:credits_start-7]])
        field_list.append(HTML(
          '<tr><th><hr style="height:2px; background-color:#000;">&nbsp;'
          '<strong>Creator Credits:</strong></th>'
          '<td class="align-top">'
          '<hr style="height:2px; background-color:#000;"></td></tr>'))
        field_list.extend([BaseField(Field(field,
                                     template='oi/bits/uni_field.html'))
                           for field in fields[credits_start-7:credits_start]])
        field_list.append(Formset('credits_formset'))
        credits_end = len(field_list)
        characters_start = fields.index('characters')
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[credits_start:
                                               characters_start-19]])
        field_list.append(HTML(
          '<tr><th><hr style="height:2px; background-color:#000;">&nbsp;'
          '<strong>Characters:</strong></th>'
          '<td class="align-top">'
          '<hr style="height:2px; background-color:#000;"></td></tr>'))
        field_list.append(Field(fields[characters_start-19],
                                template='oi/bits/uni_field.html'))
        has_appearance_order = False
        has_importance_order = False
        if 'instance' in kwargs and kwargs['instance'] and \
           kwargs['instance'].id:
            if kwargs['instance'].character_order_revisions.filter(type__id=1):
                has_appearance_order = True
            if kwargs['instance'].character_order_revisions.filter(type__id=2):
                has_importance_order = True
        if has_appearance_order or has_importance_order:
            field_list.append(HTML(
              '<tr><th></th><td>Character orders exist. To edit an order, '
              'click on the corresponding "Save And Edit Order" button below. '
              '</td></tr>'))
            field_list.append(HTML(
               '<tr><th></th><td>Characters listed above the line labeled '
               '"--- characters below will be ordered alphabetically ---" '
               'on either the Appearance Order or the Importance Order '
               'cannot be removed.</td></tr>'))
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[characters_start-18:
                                               characters_start-1]])
        field_list.append(HTML(
          '<tr><th><input type="submit" name="save_and_set_universe"'
          ' class="mx-0 btn-blue-editing inline"'
          ' value="Set Character Universe"></th>'
          '<td>Set the above universe for the characters below that '
          'do not already have an assigned universe.</td></tr>'))
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[characters_start-1:
                                               characters_start]])
        field_list.append(Formset('characters_formset'))
        field_list.append(Field(fields[characters_start],
                                template='oi/bits/uni_field.html'))
        field_list.append(Formset('groups_formset'))
        character_order_html = '<th></th><td>'
        if has_appearance_order:
            character_order_html += '<input type="submit" ' \
              'name="edit_appearance_order"' \
              ' value="Save And Edit Appearance Order" ' \
              'class="m-0 btn-blue-editing inline"/>'
        else:
            character_order_html += '<input type="submit" ' \
              'name="create_appearance_order"' \
              ' value="Save And Create Appearance Order" ' \
              'class="m-0 btn-blue-editing inline"/>'
        if has_importance_order:
            character_order_html += '<input type="submit" ' \
              'name="edit_importance_order"' \
              ' value="Save And Edit Importance Order" ' \
              'class="m-0 btn-blue-editing inline"/>'
        else:
            character_order_html += '<input type="submit" ' \
              'name="create_importance_order"' \
              ' value="Save And Create Importance Order" ' \
              'class="m-0 btn-blue-editing inline"/>'
        field_list.append(HTML(character_order_html + '</td>'))
        characters_end = len(field_list)
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[characters_start+1:]])
        if not user.indexer.use_tabs:
            self.helper.layout = Layout(*(f for f in field_list))
        else:
            # The layout is organized into tabs for better user experience.
            # When counting the fields, we need to account for the added
            # hidden fields and formsets that are included in the field_list.
            self.helper.layout = Layout(FormsetTabHolder(
              Tab('Sequence Details',
                  *(f for f in field_list[:credits_start-5]),
                  *(f for f in field_list[characters_end:-3]),
                  template='oi/bits/tab.html',
                  ),
              Tab('Creator Credits',
                  *(f for f in field_list[credits_start-4:credits_end+7]),
                  template='oi/bits/tab.html',
                  ),
              Tab('Characters',
                  *(f for f in field_list[credits_end+8:characters_end]),
                  template='oi/bits/tab.html',
                  ),
              template='oi/bits/tab-bar.html',
            ),
              HTML('<table class="editing w-full">'),
              *(f for f in field_list[-3:]),
              HTML('</table>'))
        self.helper.doc_links = SEQUENCE_HELP_LINKS
    # The sequence number can only be changed through the reorder form, but
    # for new stories we add it through the initial value of a hidden field.
    sequence_number = forms.IntegerField(widget=forms.HiddenInput)

    title = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'w-full lg:w-4/5',
                                      'autofocus': ''}),
        required=False,
        help_text='If no title can be determined from a story, our '
                  'documentation gives a list of possible choices.')
    title_inferred = forms.BooleanField(
        required=False, label='Unofficial title', help_text='')

    first_line = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'w-full lg:w-4/5',
                                      'autofocus': ''}),
        required=False,
        help_text='First line of text/dialogue in the first panel of the '
                  ' story, ignoring reoccurring blurbs or promotional text.')

    page_count = forms.DecimalField(widget=PageCountInput, required=False,
                                    max_digits=10, decimal_places=3)

    feature_name = forms.ModelMultipleChoiceField(
      queryset=FeatureNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2Multiple(
                          url='feature_name_autocomplete',
                          forward=['language_code', 'type'],
                          attrs={'class': 'w-full'}),
      required=False,
      help_text='Only features for the series language can be selected. Enter '
                '"&lt;space&gt;[&lt;text&gt;" to search the disambiguation. '
                '[l] marks letter page features, [i] stands for in-house '
                'columns, [a] stands for ad features.'
     )

    feature_logo = forms.ModelMultipleChoiceField(
      queryset=FeatureLogo.objects.all(),
      widget=autocomplete.ModelSelect2Multiple(
                          url='feature_logo_autocomplete',
                          forward=['language_code', 'type'],
                          attrs={'data-html': True, 'class': 'w-full'}),
      required=False,
      help_text='Only select a feature logo if it is present <b>directly</b> '
                'on the sequence. The feature corresponding to the selected '
                'feature logos will be added automatically.'
      )

    story_arc = forms.ModelMultipleChoiceField(
      queryset=StoryArc.objects.all(),
      widget=autocomplete.ModelSelect2Multiple(
                          url='story_arc_autocomplete',
                          forward=['language_code', 'type'],
                          attrs={'class': 'w-full'}),
      required=False,
      help_text='Only story arcs for the series language can be selected. '
                'Enter "&lt;space&gt;[&lt;text&gt;" to search the '
                'disambiguation.'
     )

    keyword_objects = forms.ModelMultipleChoiceField(
      queryset=Tag.objects.all(),
      widget=autocomplete.ModelSelect2Multiple(
                          url='keyword_autocomplete',
                          attrs={'class': 'w-full'}),
      required=False,
      label='Keywords',
      help_text='Select existing keywords that apply to this story.'
     )

    no_creator_help = forms.CharField(
      widget=HiddenInputWithHelp,
      required=False,
      help_text='For sequence types with non-optional fields the '
                'corresponding no-field is to be checked in case the type '
                'of credit does not apply.<br>If a credit field is not '
                'required for a sequence type it can be left unset or blank.',
      label='')

    creator_help = forms.CharField(
        widget=HiddenInputWithHelp,
        required=False,
        help_text='Text credits can be used for creators not currently in '
                  'the database or for special credit entries. Otherwise, '
                  'please use the above autocomplete to link to the creator '
                  'records. If needed, you can enter the relevant creator '
                  'credits in the following fields, where multiple credits '
                  'are separated by semi-colons.<br>If the credit applies to a'
                  ' sequence type, but the creator is unknown enter a question'
                  ' mark.<p>Existing text credits should be migrated, either '
                  'using the migrate button on the issue change overview page'
                  ' or by editing on this page.',
        label='')

    character_help = forms.CharField(
        widget=HiddenInputWithHelp,
        required=False,
        help_text='Characters can be entered in several ways:'
                  '<ul class="list-[lower-alpha] list-outside ps-4">'
                  '<li>select several characters in the first autocomplete '
                  '<i>Appearing characters</i>, each without additional '
                  'details about the appearance,</li>'
                  '<li>select a group in the second autocomplete <i>Group</i>'
                  ' with the appearing group members in the third autocomplete'
                  ' <i>Group members</i>, again '
                  'without additional details about the appearance,</li>'
                  '<li>each character (with its groups) separately, where '
                  'additional details about the appearance can be entered.'
                  '</li><li>the old text field for characters,</li></ul>'
                  'For a selected superhero the linked civilian identity will '
                  'be added automatically. In the later character display both'
                  ' are shown together as <i>Superhero [Civilian Name]</i>, '
                  'but they appear as two entries in this editing form. '
                  'You can also select an alternative civilian name, if '
                  'needed.<br>Note that data from a) and'
                  ' b) will appear in section c) after a save.',
        label='')

    one_character_help = forms.CharField(
        widget=HiddenInputWithHelp,
        required=False,
        label_suffix='',
        label='c)')

    universe = forms.ModelMultipleChoiceField(
      queryset=Universe.objects.all(),
      widget=autocomplete.ModelSelect2Multiple(
                          url='universe_autocomplete',
                          attrs={'class': 'w-full'}),
      required=False,
      help_text='Select the universes, if any, in which the story takes place.'
                ' Use "mainstream" for the principal universe of a publisher.'
    )

    use_universe = forms.BooleanField(
        required=False,
        initial=True,
        help_text='The selected universe is the universe the characters and '
                  'groups entered under a) and b) originate from. '
                  'If more than one universe is selected above, this '
                  'flag has no effect.')

    script = forms.CharField(widget=forms.TextInput(attrs={'class':
                                                           'w-full lg:w-4/5'}),
                             required=False,
                             help_text='')
    pencils = forms.CharField(widget=forms.TextInput(attrs={
      'class': 'w-full lg:w-4/5'}),
                              required=False,
                              help_text='')
    inks = forms.CharField(widget=forms.TextInput(attrs={'class':
                                                         'w-full lg:w-4/5'}),
                           required=False,
                           help_text='')
    colors = forms.CharField(widget=forms.TextInput(attrs={'class':
                                                           'w-full lg:w-4/5'}),
                             required=False,
                             help_text='')
    letters = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
        required=False,
        help_text='If the lettering is produced as normal printed text rather '
                  'than comic-style lettering, enter the word "typeset" here.')
    editing = forms.CharField(widget=forms.TextInput(attrs={
      'class': 'w-full lg:w-4/5'}),
                              required=False,
                              help_text='')

    no_script = forms.BooleanField(
        required=False,
        help_text=NO_CREATOR_CREDIT_HELP % (
            'script or plot',
            ', e.g. for a cover or single-page illustration,',
            'script'))
    no_pencils = forms.BooleanField(
        required=False,
        help_text=NO_CREATOR_CREDIT_HELP % (
            'pencils',
            ', e.g. for an unillustrated text article,',
            'pencils'))
    no_inks = forms.BooleanField(
        required=False,
        help_text=NO_CREATOR_CREDIT_HELP % (
            'inks',
            ', e.g. for a '
            'story colored straight from pencils,',
            'inks'))
    no_colors = forms.BooleanField(
        required=False,
        help_text=NO_CREATOR_CREDIT_HELP % (
            'colors',
            ', e.g. for '
            'a black-and-white comic,',
            'colors'))
    no_letters = forms.BooleanField(
        required=False,
        help_text=NO_CREATOR_CREDIT_HELP % ('letters', '', 'letters'))
    no_editing = forms.BooleanField(
        required=False,
        help_text='Check this box if there is no separate editor for this '
                  'sequence. This is common when there is an editor for the '
                  'whole issue.<br><br>'
                  'If a creator cannot be found in the creator box, '
                  'the corresponding credit field can also be used. '
                  '<br>Creator and credit type are required fields '
                  'for each individual credit.')

    characters = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'w-full lg:w-4/5',
                                     'rows': 6}),
        required=False,
        )

    reprint_notes = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'w-full lg:w-4/5',
                                     'rows': 4}),
        required=False,
        help_text='Textual reprint notes can be used for comic material that '
                  'is not in our database, either because the issue is not '
                  'indexed at all or because it cannot such as newspaper '
                  'strips.<br>For newspaper strips the format is '
                  '<i>from &lt;comic strip&gt; (&lt;syndicate name&gt;) '
                  '&lt;date&gt;</i>, example:<br> '
                  '<i>from Calvin and Hobbes daily (Universal Press Syndicate)'
                  ' 1985-11-18 - 1988-10-01</i>.'

        )

    synopsis = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'w-full lg:w-4/5',
                                     'rows': 6}),
        required=False,
        help_text='A brief description of the contents. Do not use any text '
                  'that may be copyrighted, such as solicitation or other '
                  'promotional text.')

    group_name = forms.ModelChoiceField(
      queryset=GroupNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2(
        url='group_name_autocomplete',
        attrs={'class': 'w-full'},
        forward=['language_code']),
      help_text='Select a group and enter its characters.',
      label='b) Group',
      required=False,
    )

    group_members = forms.ModelMultipleChoiceField(
      queryset=CharacterNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2Multiple(
        url='character_name_autocomplete',
        attrs={'class': 'w-full'},
        forward=['language_code', 'group_name']),
      help_text='Select the appearing members of the group.',
      required=False,
    )

    appearing_characters = forms.ModelMultipleChoiceField(
      queryset=CharacterNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2Multiple(
        url='character_name_autocomplete',
        attrs={'class': 'w-full', 'data-minimum-input-length': 1},
        forward=['language_code', ]),
      help_text='Select one or more appearing characters without additional '
                'details.',
      label='a) Appearing characters',
      required=False,
    )

    appearing_characters_additional_information = forms.BooleanField(
      required=False,
      help_text='Click to enter role, flashback, origin, death, or '
                'notes for all appearing characters.')
    appearing_characters_role = forms.ModelChoiceField(
      queryset=CharacterRole.objects.all(),
      required=False)
    appearing_characters_flashback = forms.BooleanField(
        required=False)
    appearing_characters_origin = forms.BooleanField(
        required=False)
    appearing_characters_death = forms.BooleanField(
        required=False)
    appearing_characters_notes = forms.CharField(required=False)

    group_members_additional_information = forms.BooleanField(
      required=False,
      help_text='Click to enter role, flashback, origin, death, or '
                'notes for all group members.')
    group_members_role = forms.ModelChoiceField(
      queryset=CharacterRole.objects.all(),
      required=False)
    group_members_flashback = forms.BooleanField(
        required=False)
    group_members_origin = forms.BooleanField(
        required=False)
    group_members_death = forms.BooleanField(
        required=False)
    group_members_notes = forms.CharField(required=False)

    comments = _get_comments_form_field()

    def clean_keywords(self):
        return _clean_keywords(self.cleaned_data)

    def clean_keyword_objects(self):
        for keyword in self.cleaned_data['keyword_objects']:
            for c in ['<', '>', '{', '}', ':', '/', '\\', '|', '@', ',', '\n',
                      '’']:
                if c in keyword.name:
                    raise forms.ValidationError(
                      'The following characters are not allowed in a keyword: '
                      '< > { } : / \\ | @ , ’')
        return self.cleaned_data['keyword_objects']

    def clean_genre(self):
        genre = self.cleaned_data['genre']
        if len(genre) > 10:
            raise forms.ValidationError(['Up to 10 genres can be selected.'])
        return genre

    def clean(self):
        cd = self.cleaned_data

        if self._errors:
            raise forms.ValidationError(GENERIC_ERROR_MESSAGE)

        cd['title'] = cd['title'].strip()
        cd['feature'] = _strip_list(cd['feature'])
        cd['script'] = _strip_list(cd['script'])
        cd['pencils'] = _strip_list(cd['pencils'])
        cd['inks'] = _strip_list(cd['inks'])
        cd['colors'] = _strip_list(cd['colors'])
        cd['letters'] = _strip_list(cd['letters'])
        cd['editing'] = _strip_list(cd['editing'])
        cd['characters'] = _strip_list(cd['characters'])
        cd['job_number'] = cd['job_number'].strip()
        cd['reprint_notes'] = _strip_list(cd['reprint_notes'])
        cd['synopsis'] = cd['synopsis'].strip()
        cd['notes'] = cd['notes'].strip()
        cd['comments'] = cd['comments'].strip()

        if cd['genre']:
            if len(cd['genre']) == 1:
                genres = cd['genre'][0]
            else:
                genre_dict = {}
                for genre in cd['genre']:
                    genre = genre.strip()
                    if genre in GENRES['en']:
                        genre_dict[GENRES['en'].index(genre)] = genre
                    else:
                        genre_dict[-1] = genre
                genres = ''
                for order in sorted(genre_dict):
                    genres += genre_dict[order] + '; '
                genres = genres[:-2]
            cd['genre'] = genres
        else:
            cd['genre'] = ''

        if cd['title_inferred'] and cd['title'] == "":
            raise forms.ValidationError(
                ['Empty titles cannot be unofficial.'])

        if cd['title'].startswith('[') and cd['title'].endswith(']'):
            raise forms.ValidationError(
                ['Do not use [] around unofficial story titles, check the '
                 'unofficial checkbox instead.'])

        if (cd['feature'] or cd['feature_name'] or cd['feature_logo']) and \
           cd['type'].id in NO_FEATURE_TYPES:
            raise forms.ValidationError(
                ['The sequence type cannot have a feature.'])

        if cd['story_arc'] and cd['type'].id != STORY_TYPES['comic story']:
            raise forms.ValidationError(
                ['The sequence type cannot have a story arc.'])

        if cd['genre'] and cd['type'].id in NO_GENRE_TYPES:
            raise forms.ValidationError(
                ['The sequence type cannot have a genre.'])

        if cd['feature'] and (cd['feature_name'] or cd['feature_logo']):
            raise forms.ValidationError(
                ['Either use the text feature field or the database objects.'])

        if cd['feature_name']:
            for feature_name in cd['feature_name']:
                if cd['type'].id == STORY_TYPES['letters_page']:
                    if not feature_name.feature.feature_type.id == 2:
                        raise forms.ValidationError(
                          ['Select the correct feature for a letters page.'])
                elif cd['type'].id == STORY_TYPES['in-house column']:
                    if not feature_name.feature.feature_type.id == 4:
                        raise forms.ValidationError(
                          ['Select the correct feature for an in-house '
                           'column.'])
                elif feature_name.feature.feature_type.id == 3:
                    if not cd['type'].id in [STORY_TYPES['ad'],
                                             STORY_TYPES['comics-form ad']]:
                        raise forms.ValidationError(
                          ['Incorrect feature for this sequence.'])
                elif feature_name.feature.feature_type.id in [2, 4]:
                    raise forms.ValidationError(
                      ['Incorrect feature for this sequence.'])

        if cd['feature_logo']:
            if cd['type'].id == STORY_TYPES['cover']:
                raise forms.ValidationError(
                  ['No feature logos for cover sequences.'])
            for feature_logo in cd['feature_logo']:
                if cd['type'].id == STORY_TYPES['letters_page']:
                    if not feature_logo.feature_name\
                                       .filter(feature__feature_type__id=2)\
                                       .exists():
                        raise forms.ValidationError(
                          ['Select the correct feature logo for a '
                           'letters page.'])
                elif cd['type'].id == STORY_TYPES['in-house column']:
                    if not feature_logo.feature_name\
                                       .filter(feature__feature_type__id=4)\
                                       .exists():
                        raise forms.ValidationError(
                          ['Select the correct feature logo for an '
                           'in-house column.'])
                elif feature_logo.feature_name\
                                 .filter(feature__feature_type__id=3).exists():
                    if not cd['type'].id in [STORY_TYPES['ad'],
                                             STORY_TYPES['comics-form ad']]:
                        raise forms.ValidationError(
                          ['Incorrect feature logo for this sequence.'])
                elif feature_logo.feature_name\
                                 .filter(feature__feature_type_id__in=[2, 4])\
                                 .exists():
                    raise forms.ValidationError(
                      ['Incorrect feature logo for this sequence.'])

        if cd['keyword_objects']:
            for keyword in cd['keyword_objects']:
                if cd['keywords']:
                    cd['keywords'] += '; '
                cd['keywords'] += keyword.name

        for seq_type in ['script', 'pencils', 'inks', 'colors', 'letters',
                         'editing']:
            nr_credit_forms = self.data['story_credit_revisions-TOTAL_FORMS']
            seq_type_found = False
            for i in range(int(nr_credit_forms)):
                delete_i = 'story_credit_revisions-%d-DELETE' % i
                form_deleted = False
                if delete_i in self.data:
                    if self.data[delete_i]:
                        form_deleted = True
                if not form_deleted and \
                   'story_credit_revisions-%d-credit_type' % i in self.data:
                    credit_type = \
                      self.data['story_credit_revisions-%d-credit_type' % i]
                    if credit_type == str(CREDIT_TYPES[seq_type]):
                        seq_type_found = True
                    elif seq_type == 'script' and credit_type in ['10', '11',
                                                                  '12', '13']:
                        seq_type_found = True
                    elif (seq_type in ['pencils', 'inks'] and
                          credit_type in ['7', '8', '9', '10',
                                          '11', '12', '13', '14']):
                        seq_type_found = True
                    elif seq_type == 'colors' and credit_type in ['8', '9',
                                                                  '11', '13']:
                        seq_type_found = True
                    elif seq_type == 'letters' and credit_type in ['12', '13',
                                                                   '14']:
                        seq_type_found = True

            # the tabbed view opens the tab of the fields named for an error
            if cd['type'].id in NON_OPTIONAL_TYPES:
                if not cd['no_%s' % seq_type] and cd[seq_type] == "" \
                   and not seq_type_found:
                    self.form_error_fields = [seq_type, 'no_%s' % seq_type]
                    raise forms.ValidationError(
                        ['%s field or No %s checkbox must be filled in.' %
                         (seq_type.capitalize(), seq_type.capitalize())])

            if cd['no_%s' % seq_type] and (cd[seq_type] != "" or
                                           seq_type_found):
                self.form_error_fields = [seq_type, 'no_%s' % seq_type]
                raise forms.ValidationError(
                    ['%s field and No %s checkbox cannot both be filled in.' %
                     (seq_type.capitalize(), seq_type.capitalize())])

        synopsis_length = len(' '.join(cd['synopsis'].split()))
        if (synopsis_length > settings.LIMIT_SYNOPSIS_LENGTH and
                (self.instance is None or
                 self.instance.synopsis.strip() != cd['synopsis'])):

            raise forms.ValidationError(
                ['The synopsis field may not be longer than %d characters.' %
                 settings.LIMIT_SYNOPSIS_LENGTH])

        if (cd['page_count'] is None and not cd['page_count_uncertain'] and
                cd['type'].id != STORY_TYPES['insert']):
            raise forms.ValidationError(
                ['Page count uncertain must be checked if the page count '
                 'is not filled in.'])

        return cd


def get_biblio_revision_form(revision=None, user=None):
    class RuntimeBiblioRevisionForm(BiblioRevisionForm):
        def as_table(self):
            if not user or user.indexer.show_wiki_links:
                _set_help_labels(self, BIBLIOGRAPHIC_ENTRY_HELP_LINKS)
            return super(BiblioRevisionForm, self).as_table()

    return RuntimeBiblioRevisionForm


class BiblioRevisionForm(forms.ModelForm):
    class Meta:
        model = BiblioEntryRevision
        fields = ['page_began', 'page_ended', 'abstract', 'doi']
        help_texts = BIBLIOGRAPHIC_ENTRY_HELP_TEXT

    doi = forms.CharField(widget=forms.TextInput(attrs={'class':
                                                        'w-full lg:w-4/5'}),
                          required=False, label='DOI',
                          help_text=BIBLIOGRAPHIC_ENTRY_HELP_TEXT['doi'])

    def clean(self):
        cd = self.cleaned_data

        if cd['page_ended'] and not cd['page_began']:
            raise forms.ValidationError(
              ["Page ended can only be entered with Page began."])
        elif cd['page_ended'] and cd['page_began']:
            if cd['page_ended'] < cd['page_began']:
                raise forms.ValidationError(
                  ["Page ended must be larger than Page began."])


def get_story_arc_revision_form(revision=None, user=None):
    class RuntimeStoryArcRevisionForm(StoryArcRevisionForm):
        pass

    return RuntimeStoryArcRevisionForm


class StoryArcRevisionForm(BaseForm):
    class Meta:
        model = StoryArcRevision
        fields = model._base_field_list

    description = forms.CharField(widget=MarkdownxWidget(
      attrs={'class': 'w-full lg:w-4/5', 'rows': 7}), required=False,
      help_text='A concise description. '
                'For visual structure, one can use the '
                '<a href="https://commonmark.org/help/">markdown syntax</a>. '
                'See below after notes for more information.')

    def clean(self):
        cd = self.cleaned_data
        if 'name' in cd:
            cd['name'] = cd['name'].strip()
            if (cd['leading_article'] and
                    cd['name'] == remove_leading_article(cd['name'])):
                raise forms.ValidationError(
                    'The name is only one word, you cannot specify '
                    'a leading article in this case.')
        return cd


def get_story_arc_relation_revision_form(revision=None, user=None):
    class RuntimeStoryArcRelationRevisionForm(StoryArcRelationRevisionForm):
        choices = list(StoryArcRelationType.objects.values_list('id',
                                                                'description'))
        additional_choices = StoryArcRelationType.objects.values_list(
                             'id', 'reverse_description')
        choices = combine_reverse_relations(choices, additional_choices)
        relation_type = forms.ChoiceField(choices=choices)

        def as_table(self):
            # if not user or user.indexer.show_wiki_links:
            #     _set_help_labels(self, CREATOR_RELATION_HELP_LINKS)
            return super(RuntimeStoryArcRelationRevisionForm, self).as_table()

    return RuntimeStoryArcRelationRevisionForm


class StoryArcRelationRevisionForm(forms.ModelForm):
    class Meta:
        model = StoryArcRelationRevision
        fields = model._base_field_list
        # help_texts = STORY_ARC_RELATION_HELP_TEXTS
        labels = {'from_story_arc': 'Story Arc A', 'relation_type': 'Relation',
                  'to_story_arc': 'Story Arc B'}

    from_story_arc = forms.ModelChoiceField(
        queryset=StoryArc.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='story_arc_autocomplete',
                                         attrs={'style': 'min-width: 45em'})
    )

    to_story_arc = forms.ModelChoiceField(
        queryset=StoryArc.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='story_arc_autocomplete',
                                         attrs={'style': 'min-width: 45em'})
    )

    comments = _get_comments_form_field()

    def clean(self):
        cd = self.cleaned_data
        type = int(cd['relation_type'])
        if type < 0:
            stash = cd['from_story_arc']
            cd['from_story_arc'] = cd['to_story_arc']
            cd['to_story_arc'] = stash
            cd['relation_type'] = StoryArcRelationType.objects.get(id=-type)
        else:
            cd['relation_type'] = StoryArcRelationType.objects.get(id=type)
        if 'from_story_arc' in cd and 'to_story_arc' in cd and \
           cd['from_story_arc'] == cd['to_story_arc']:
            raise forms.ValidationError(
              'Story Arc A and Story Arc B cannot be the same story arc.')
        return cd
