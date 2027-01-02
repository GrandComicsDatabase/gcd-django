# -*- coding: utf-8 -*-

from django import forms
from django.forms.models import inlineformset_factory

from collections import OrderedDict
from functools import cached_property

from dal import autocomplete, forward
from taggit.models import Tag

from apps.gcd.models import Character, Group, CharacterRelationType, \
                            GroupMembership, GroupRelationType, Universe, \
                            StoryCharacter
from apps.stddata.models import Language

from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Field
from .custom_layout_object import Formset, BaseField

from apps.oi.models import (CharacterRevision, CharacterNameDetailRevision,
                            CharacterRelationRevision, GroupRevision,
                            GroupNameDetailRevision,
                            GroupMembershipRevision, GroupRelationRevision,
                            UniverseRevision, TopicRevision,
                            TopicNameDetailRevision, topic_keyword_problems,
                            topic_name_from_keyword, topic_name_problem)

from .support import (_get_comments_form_field, HiddenInputWithHelp, BaseForm,
                      GENERIC_ERROR_MESSAGE, CharacterBaseForm,
                      combine_reverse_relations, CHARACTER_HELP_LINKS,
                      GROUP_HELP_LINKS, OFFICIAL_NAME_MESSAGE,
                      OfficialNameFormSetMixin)


def get_universe_revision_form(revision=None, user=None):
    class RuntimeUniverseRevisionForm(UniverseRevisionForm):
        def __init__(self, *args, **kwargs):
            super(RuntimeUniverseRevisionForm, self).__init__(*args, **kwargs)

    return RuntimeUniverseRevisionForm


class UniverseRevisionForm(CharacterBaseForm):
    class Meta:
        model = UniverseRevision
        fields = model._base_field_list
        help_texts = {
            'multiverse':
                'The name of the multiverse the universe belongs to, '
                'e.g. DC or Marvel.',
            'name':
                'A description or common name for the universe, '
                'e.g. mainstream, Ultimate, Absolute, MC2',
            'designation':
                'The designation of the universe, e.g. Earth-1610, '
                'Earth 1, Earth-982'
        }

    def clean(self):
        cd = self.cleaned_data
        if not cd['name'] and not cd['designation']:
            raise forms.ValidationError(
              ['Either a name or a designation needs to be entered']
            )

        return cd


class CharacterNameDetailRevisionForm(forms.ModelForm):
    class Meta:
        model = CharacterNameDetailRevision
        fields = model._base_field_list
        widgets = {
            'name': forms.TextInput(attrs={'autofocus': ''}),
            }

    def __init__(self, *args, **kwargs):
        super(CharacterNameDetailRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.layout = Layout(*(f for f in self.fields))
        self.fields['sort_name'].help_text = "In the Western culture usually "\
                                             " 'family name, given name'."

        if self.instance.character_name_detail:
            if self.instance.character_name_detail.storycharacter_set\
                                                  .filter(deleted=False)\
                                                  .count():
                self.no_delete = True
                self.fields['name'].help_text = \
                    'Character names with existing credits cannot be removed.'
            if self.instance.character_name_detail.is_official_name:
                self.no_delete = True


class CharacterInlineFormSet(OfficialNameFormSetMixin,
                             forms.BaseInlineFormSet):
    def _should_delete_form(self, form):
        # TODO workaround, better to not allow the removal, see above
        if form.instance.character_name_detail:
            if form.instance.character_name_detail.storycharacter_set\
                            .filter(deleted=False).count():
                form.cleaned_data['DELETE'] = False
                return False
        if form.instance.character_name_detail:
            if form.instance.character_name_detail.is_official_name:
                form.cleaned_data['DELETE'] = False
                return False
        return super(CharacterInlineFormSet, self)._should_delete_form(form)

    def clean(self):
        super(CharacterInlineFormSet, self).clean()
        gcd_official_count = 0
        for form in self.forms:
            cd = form.cleaned_data
            if 'is_official_name' in cd and cd['is_official_name'] and \
               not cd['DELETE']:
                gcd_official_count += 1
        if gcd_official_count != 1:
            raise forms.ValidationError(OFFICIAL_NAME_MESSAGE)


CharacterRevisionFormSet = inlineformset_factory(
    CharacterRevision, CharacterNameDetailRevision,
    form=CharacterNameDetailRevisionForm, can_delete=True, extra=1,
    formset=CharacterInlineFormSet)


def get_character_revision_form(revision=None, user=None):
    class RuntimeCharacterRevisionForm(CharacterRevisionForm):
        def as_table(self):
            # if not user or user.indexer.show_wiki_links:
            # _set_help_labels(self, FEATURE_HELP_LINKS)
            return super(CharacterRevisionForm, self).as_table()

    return RuntimeCharacterRevisionForm


class CharacterRevisionForm(CharacterBaseForm):
    class Meta:
        model = CharacterRevision
        fields = model._base_field_list

    def __init__(self, *args, **kwargs):
        super(CharacterRevisionForm, self).__init__(*args, **kwargs)

        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-md-3 create-label'
        self.helper.field_class = 'col-md-9'
        self.helper.form_tag = False
        if self.instance.universe_id:
            self.fields['universe'].help_text = (
                'This field is deprecated. The universe should be set per '
                'appearance in sequences. Please remove this value if this '
                'is the only version of this character. If a specialization '
                'with no universe exists for this character, then transfer '
                'notes to that and remove this character.'
            )
        else:
            self.fields.pop('universe')
        ordering = list(self.fields)
        # in django 1.9 there is Form.order_fields
        new_fields = OrderedDict([(f, self.fields[f]) for f in ordering])
        self.fields = new_fields
        fields = list(self.fields)
        field_list = [BaseField(Field('additional_names_help',
                                      template='oi/bits/uni_field.html'))]
        field_list.append(Formset('character_names_formset'))
        description_pos = fields.index('description')
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[:description_pos]])
        field_list.append(Formset('external_link_formset'))
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[description_pos:-1]])
        self.helper.layout = Layout(*(f for f in field_list))
        self.helper.doc_links = CHARACTER_HELP_LINKS

    additional_names_help = forms.CharField(
        widget=HiddenInputWithHelp,
        required=False,
        help_text="Several names for the character can be entered "
                  "(for example a common name vs. a formal full name, "
                  "or a maiden vs. a married name). One name is marked "
                  "as the official name.",
        label='')

    universe = forms.ModelChoiceField(
      queryset=Universe.objects.all(),
      widget=autocomplete.ModelSelect2(
                          url='universe_autocomplete',
                          attrs={'class': 'w-full lg:w-4/5', }),
      required=False,
      help_text='Select the universe, if any, from which the character '
                'originates.'
    )


class GroupNameDetailRevisionForm(forms.ModelForm):
    class Meta:
        model = GroupNameDetailRevision
        fields = model._base_field_list
        widgets = {
            'name': forms.TextInput(attrs={'autofocus': ''}),
            }

    def __init__(self, *args, **kwargs):
        super(GroupNameDetailRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.layout = Layout(*(f for f in self.fields))
        self.fields['sort_name'].help_text = "In the Western culture usually "\
                                             " 'family name, given name'."

        if self.instance.group_name_detail:
            if self.instance.group_name_detail.storygroup_set\
                                                  .filter(deleted=False)\
                                                  .count():
                self.no_delete = True
                self.fields['name'].help_text = \
                    'Group names with existing credits cannot be removed.'
            if self.instance.group_name_detail.is_official_name:
                self.no_delete = True


class GroupInlineFormSet(OfficialNameFormSetMixin, forms.BaseInlineFormSet):
    def _should_delete_form(self, form):
        # TODO workaround, better to not allow the removal, see above
        if form.instance.group_name_detail:
            if form.instance.group_name_detail.storygroup_set\
                            .filter(deleted=False).count():
                form.cleaned_data['DELETE'] = False
                return False
        if form.instance.group_name_detail:
            if form.instance.group_name_detail.is_official_name:
                form.cleaned_data['DELETE'] = False
                return False
        return super(GroupInlineFormSet, self)._should_delete_form(form)

    def clean(self):
        super(GroupInlineFormSet, self).clean()
        gcd_official_count = 0
        for form in self.forms:
            cd = form.cleaned_data
            if 'is_official_name' in cd and cd['is_official_name'] and \
               not cd['DELETE']:
                gcd_official_count += 1
        if gcd_official_count != 1:
            raise forms.ValidationError(OFFICIAL_NAME_MESSAGE)


GroupRevisionFormSet = inlineformset_factory(
    GroupRevision, GroupNameDetailRevision,
    form=GroupNameDetailRevisionForm, can_delete=True, extra=1,
    formset=GroupInlineFormSet)


def get_group_revision_form(revision=None, user=None):
    class RuntimeGroupRevisionForm(GroupRevisionForm):
        def as_table(self):
            # if not user or user.indexer.show_wiki_links:
            # _set_help_labels(self, FEATURE_HELP_LINKS)
            return super(GroupRevisionForm, self).as_table()

    return RuntimeGroupRevisionForm


class GroupRevisionForm(CharacterRevisionForm):
    class Meta:
        model = GroupRevision
        fields = model._base_field_list

    def __init__(self, *args, **kwargs):
        super(GroupRevisionForm, self).__init__(*args, **kwargs)

        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-md-3 create-label'
        self.helper.field_class = 'col-md-9'
        self.helper.form_tag = False
        if 'universe' in self.fields:
            self.fields['universe'].help_text = (
                'This field is deprecated. The universe should be set per '
                'appearance in sequences. Please remove this value if this '
                'is the only version of this group. If a specialization '
                'with no universe exists for this group, then transfer '
                'notes to that and remove this group.'
            )
        ordering = list(self.fields)
        # in django 1.9 there is Form.order_fields
        new_fields = OrderedDict([(f, self.fields[f]) for f in ordering])
        self.fields = new_fields
        fields = list(self.fields)
        field_list = [BaseField(Field('additional_names_help',
                                      template='oi/bits/uni_field.html'))]
        field_list.append(Formset('group_names_formset'))
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[:-1]])
        self.helper.layout = Layout(*(f for f in field_list))
        self.helper.doc_links = GROUP_HELP_LINKS

    additional_names_help = forms.CharField(
        widget=HiddenInputWithHelp,
        required=False,
        help_text="Several names for the group can be entered "
                  "(for example a common name vs. a formal name, "
                  "or different translations). One name is marked "
                  "as the official name.",
        label='')


def get_group_membership_revision_form(revision=None, user=None):
    if revision is not None:
        code = revision.character.language.code
    else:
        code = None

    class RuntimeGroupMembershipRevisionForm(GroupMembershipRevisionForm):
        def __init__(self, *args, **kwargs):
            super(RuntimeGroupMembershipRevisionForm, self).__init__(*args,
                                                                     **kwargs)
            if self.instance.group_membership:
                character = self.instance.group_membership.character
                group = self.instance.group_membership.group
                if StoryCharacter.objects.filter(
                  character__character=character,
                  group_name__group=group,
                  deleted=False).exists():
                    self.fields['character'].queryset = \
                        Character.objects.filter(id=character.id)
                    self.fields['character'].widget = forms.Select(
                      choices=[(character.id, character)])
                    self.fields['group'].queryset = \
                        Group.objects.filter(id=group.id)
                    self.fields['group'].widget = forms.Select(
                      choices=[(group.id, group)])
                    self.fields['group'].help_text = 'The above cannot be ' \
                        'changed, character appearances with this group exist.'
                    # nothing to choose, so nothing to narrow
                    del self.fields['character_language']
                    del self.fields['group_language']

        language_code = forms.CharField(widget=forms.HiddenInput,
                                        initial=code)

        def as_table(self):
            # if not user or user.indexer.show_wiki_links:
            #     _set_help_labels(self, CREATOR_MEMBERSHIP_HELP_LINKS)
            return super(GroupMembershipRevisionForm, self).as_table()

    return RuntimeGroupMembershipRevisionForm


class GroupMembershipRevisionForm(forms.ModelForm):
    class Meta:
        model = GroupMembershipRevision
        fields = model._base_field_list
        # help_texts = CREATOR_MEMBERSHIP_HELP_TEXTS

    field_order = ['character_language', 'character', 'group_language',
                   'group']

    comments = _get_comments_form_field()

    # only narrows the list of Character, it is not saved
    character_language = forms.ModelChoiceField(
        queryset=Language.objects.filter(
          id__in=Character.objects.filter(deleted=False).values('language')),
        to_field_name='code',
        required=False,
        empty_label='All languages',
        label='Character language',
        help_text='Character lists only the characters of this language.'
    )

    character = forms.ModelChoiceField(
        queryset=Character.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='character_autocomplete',
                                         forward=['language_code',
                                                  forward.Field(
                                                    'character_language',
                                                    'language')],
                                         attrs={'style': 'min-width: 45em'}),
    )

    # only narrows the list of Group, it is not saved
    group_language = forms.ModelChoiceField(
        queryset=Language.objects.filter(
          id__in=Group.objects.filter(deleted=False).values('language')),
        to_field_name='code',
        required=False,
        empty_label='All languages',
        label='Group language',
        help_text='Group lists only the groups of this language.'
    )

    group = forms.ModelChoiceField(
        queryset=Group.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='group_autocomplete',
                                         forward=['language_code',
                                                  forward.Field(
                                                    'group_language',
                                                    'language')],
                                         attrs={'style': 'min-width: 45em'}),
    )

    def clean(self):
        if self._errors:
            raise forms.ValidationError(GENERIC_ERROR_MESSAGE)
        cd = self.cleaned_data
        memberships = GroupMembership.objects.filter(
          **{field: cd[field] for field in self._meta.fields})
        if self.instance.group_membership_id:
            memberships = memberships.exclude(
              id=self.instance.group_membership_id)
        if memberships.exists() and not self.instance.group_membership_id:
            raise forms.ValidationError(
              'An identical membership of this character in this group '
              'already exists.')


def get_character_relation_revision_form(revision=None, user=None):
    if revision is not None:
        code = revision.from_character.language.code
    else:
        code = None

    class RuntimeCharacterRelationRevisionForm(CharacterRelationRevisionForm):
        language_code = forms.CharField(widget=forms.HiddenInput,
                                        initial=code)
        choices = list(CharacterRelationType.objects.values_list('id', 'type'))
        additional_choices = CharacterRelationType.objects.exclude(id__in=[3,
                                                                           4])\
                                                  .values_list('id',
                                                               'reverse_type')
        choices = combine_reverse_relations(choices, additional_choices)
        relation_type = forms.ChoiceField(choices=choices)

        def as_table(self):
            # if not user or user.indexer.show_wiki_links:
            # _set_help_labels(self, CREATOR_RELATION_HELP_LINKS)
            return super(CharacterRelationRevisionForm, self).as_table()

    return RuntimeCharacterRelationRevisionForm


class CharacterRelationRevisionForm(forms.ModelForm):
    class Meta:
        model = CharacterRelationRevision
        fields = model._base_field_list
        # help_texts = FEATURE_RELATION_HELP_TEXTS
        labels = {'relation_type': 'Relation', }

    field_order = ['from_character', 'relation_type', 'to_character_language',
                   'to_character']

    from_character = forms.ModelChoiceField(
        queryset=Character.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='character_autocomplete',
                                         attrs={'style': 'min-width: 45em'}),
        label='Character A'
    )

    # only narrows the list of Character B, it is not saved
    to_character_language = forms.ModelChoiceField(
        queryset=Language.objects.filter(
          id__in=Character.objects.filter(deleted=False).values('language')),
        to_field_name='code',
        required=False,
        empty_label='All languages',
        label='Language of B',
        help_text='Character B lists only the characters of this language.'
    )

    to_character = forms.ModelChoiceField(
        queryset=Character.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='character_autocomplete',
                                         forward=['language_code',
                                                  'relation_type',
                                                  forward.Field(
                                                    'to_character_language',
                                                    'language')],
                                         attrs={'style': 'min-width: 45em'}),
        label='Character B'
    )

    comments = _get_comments_form_field()

    def clean(self):
        cd = self.cleaned_data

        type = int(cd['relation_type'])
        if type < 0:
            stash = cd['from_character']
            cd['from_character'] = cd['to_character']
            cd['to_character'] = stash
            cd['relation_type'] = CharacterRelationType.objects.get(id=-type)
        else:
            cd['relation_type'] = CharacterRelationType.objects.get(id=type)

        if 'from_character' in cd and 'to_character' in cd and \
              cd['from_character'] == cd['to_character']:
            raise forms.ValidationError(
              'Character A and Character B cannot be the same character.')
        if cd['from_character'].language != cd['to_character'].language:
            if cd['relation_type'].id != 1:
                raise forms.ValidationError(
                  "Characters have a different language.")
        else:
            if cd['relation_type'].id == 1:
                raise forms.ValidationError(
                  "Characters have the same language.")
        return cd


def get_group_relation_revision_form(revision=None, user=None):
    if revision is not None:
        code = revision.from_group.language.code
    else:
        code = None

    class RuntimeGroupRelationRevisionForm(GroupRelationRevisionForm):
        language_code = forms.CharField(widget=forms.HiddenInput,
                                        initial=code)
        choices = list(GroupRelationType.objects.values_list('id', 'type'))
        additional_choices = GroupRelationType.objects.exclude(id=2)\
                                              .values_list('id',
                                                           'reverse_type')
        choices = combine_reverse_relations(choices, additional_choices)
        relation_type = forms.ChoiceField(choices=choices)

        def as_table(self):
            # if not user or user.indexer.show_wiki_links:
            # _set_help_labels(self, CREATOR_RELATION_HELP_LINKS)
            return super(GroupRelationRevisionForm, self).as_table()

    return RuntimeGroupRelationRevisionForm


class GroupRelationRevisionForm(forms.ModelForm):
    class Meta:
        model = GroupRelationRevision
        fields = model._base_field_list
        # help_texts = FEATURE_RELATION_HELP_TEXTS
        labels = {'relation_type': 'Relation', }

    field_order = ['from_group', 'relation_type', 'to_group_language',
                   'to_group']

    from_group = forms.ModelChoiceField(
        queryset=Group.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='group_autocomplete',
                                         attrs={'style': 'min-width: 45em'}),
        label='Group A'
    )

    # only narrows the list of Group B, it is not saved
    to_group_language = forms.ModelChoiceField(
        queryset=Language.objects.filter(
          id__in=Group.objects.filter(deleted=False).values('language')),
        to_field_name='code',
        required=False,
        empty_label='All languages',
        label='Language of B',
        help_text='Group B lists only the groups of this language.'
    )

    to_group = forms.ModelChoiceField(
        queryset=Group.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='group_autocomplete',
                                         forward=['language_code',
                                                  'relation_type',
                                                  forward.Field(
                                                    'to_group_language',
                                                    'language')],
                                         attrs={'style': 'min-width: 45em'}),
        label='Group B'
    )

    comments = _get_comments_form_field()

    def clean(self):
        cd = self.cleaned_data

        type = int(cd['relation_type'])
        if type < 0:
            stash = cd['from_group']
            cd['from_group'] = cd['to_group']
            cd['to_group'] = stash
            cd['relation_type'] = GroupRelationType.objects.get(id=-type)
        else:
            cd['relation_type'] = GroupRelationType.objects.get(id=type)

        if 'from_group' in cd and 'to_group' in cd and \
              cd['from_group'] == cd['to_group']:
            raise forms.ValidationError(
              'Group A and Group B cannot be the same group.')
        if cd['from_group'].language != cd['to_group'].language:
            if cd['relation_type'].id != 1:
                raise forms.ValidationError(
                  "Groups have a different language.")
        else:
            if cd['relation_type'].id == 1:
                raise forms.ValidationError(
                  "Groups have the same language.")
        return cd


# The checks of the names of a topic, as that of the names of a character
OFFICIAL_NAME_COUNT = ('Exactly one name needs to be selected as the '
                       'official name.')
OFFICIAL_NAME_TEMPLATE = 'oi/bits/topic_official_name_formset.html'
ADDITIONAL_NAMES_TEMPLATE = 'oi/bits/topic_additional_names_formset.html'


class TopicNameChoiceField(forms.ModelChoiceField):
    """
    The keyword or the language of a name of a topic, chosen among the
    records that the formset of the names reads once for all its rows
    (TopicInlineFormSet.choice_records), so that the queries of the page
    and of its submission do not grow with the names.
    """
    records = {}

    def set_records(self, records):
        """
        Sets the records by id; the menu offers them all, the widget of
        the keywords shows only the chosen one.
        """
        self.records = records
        choices = [(record.id, str(record)) for record in records.values()]
        if self.empty_label is not None:
            choices.insert(0, ('', self.empty_label))
        self.choices = choices

    def to_python(self, value):
        """
        Returns the record with the posted id, without a query.
        """
        if value in self.empty_values:
            return None
        try:
            return self.records[int(value)]
        except (KeyError, TypeError, ValueError):
            raise forms.ValidationError(self.error_messages['invalid_choice'],
                                        code='invalid_choice')


class TopicNameDetailRevisionForm(forms.ModelForm):
    """
    Form for one name of a topic: a keyword chosen from the menu, which
    never creates one, its language and whether it is the official name.
    """

    class Meta:
        """
        Model and fields of the name form, a new list: the inline formset
        adds its key to it.
        """
        model = TopicNameDetailRevision
        fields = list(model._base_field_list)

    keyword = TopicNameChoiceField(
      queryset=Tag.objects.none(),
      widget=autocomplete.ListSelect2(
        url='topic_keyword_autocomplete',
        attrs={'class': 'w-full lg:w-4/5'}),
      help_text='By entering (any part of) a keyword select it as the '
                'indexers wrote it. Keywords are not added or changed '
                'here.')
    language = TopicNameChoiceField(
      queryset=Language.objects.none(), required=False,
      help_text='Leave empty if the keyword is a name of the topic in '
                'every language.')

    def __init__(self, *args, keywords=None, languages=None,
                 starts_topic=False, **kwargs):
        """
        Sets the choices of the keyword and of the language from the
        records of the formset. The name on top of Add Topic, from which
        the topic is born, has no Remove Above.
        """
        super(TopicNameDetailRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.layout = Layout(*(f for f in self.fields))
        self.fields['keyword'].set_records(keywords or {})
        self.fields['language'].set_records(languages or {})
        self.starts_topic = starts_topic
        if starts_topic:
            self.no_delete = True

    def _get_validation_exclusions(self):
        """
        Leaves the keyword and the language out of the checks of the
        model, which read each chosen record again: they come from the
        records of the formset, so they exist.
        """
        exclusions = super(TopicNameDetailRevisionForm,
                           self)._get_validation_exclusions()
        return exclusions | {'keyword', 'language'}


class TopicInlineFormSet(forms.BaseInlineFormSet):
    """
    Formset for the names of a topic, the official name first.
    """

    @cached_property
    def choice_records(self):
        """
        Returns the keywords and the languages that the rows show or get,
        each by id: the keywords of the saved names and the posted ones,
        and all the languages. Two queries for all the rows.
        """
        keywords = {name.keyword_id: name.keyword
                    for name in self.get_queryset()}
        if self.is_bound:
            posted = set()
            for number in range(self.total_form_count()):
                value = self.data.get('%s-keyword' % self.add_prefix(number))
                if value and str(value).isdecimal():
                    posted.add(int(value))
            keywords.update(Tag.objects.in_bulk(posted - set(keywords)))
        return keywords, {language.id: language
                          for language in Language.objects.all()}

    def get_form_kwargs(self, index):
        """
        Gives each row the keywords and the languages of the formset.
        """
        kwargs = super(TopicInlineFormSet, self).get_form_kwargs(index)
        kwargs['keywords'], kwargs['languages'] = self.choice_records
        return kwargs

    def add_fields(self, form, index):
        """
        Adds the fields of the formset; the id of a saved name is taken
        from the names already read, without a query for each row.
        """
        super(TopicInlineFormSet, self).add_fields(form, index)
        pk_field = form.fields[self._pk_field.name]
        form.fields[self._pk_field.name] = field = TopicNameChoiceField(
          queryset=pk_field.queryset, required=False,
          widget=pk_field.widget, initial=pk_field.initial)
        field.set_records({name.pk: name for name in self.get_queryset()})

    def _kept_forms(self):
        """
        Returns the rows that are names after the submission: filled and
        not removed.
        """
        return [form for form in self.forms if form.cleaned_data and
                not self._should_delete_form(form)]

    def official_keyword(self):
        """
        Returns the keyword of the official name, from which the topic
        takes its name, after a successful validation.
        """
        for form in self._kept_forms():
            if form.cleaned_data['is_official_name']:
                return form.cleaned_data['keyword']

    def clean(self):
        """
        Checks the names, each message on its row, the most restrictive
        first: exactly one official name; a keyword entered twice with one
        language, or with and without a language; a new keyword that no
        record uses or that another topic has; then the official name with
        the posted disambiguation, unless its keyword was refused, as a
        disambiguation would not solve it. The topic form and the names
        are posted together, so the disambiguation is read from the posted
        data, as StoryRevisionForm.clean reads the credits. The queries do
        not grow with the names.
        """
        super(TopicInlineFormSet, self).clean()
        if any(self.errors):
            return
        kept_forms = self._kept_forms()
        official_forms = [form for form in kept_forms
                          if form.cleaned_data['is_official_name']]
        if len(official_forms) != 1:
            raise forms.ValidationError(OFFICIAL_NAME_COUNT)
        official_keyword = official_forms[0].cleaned_data['keyword']
        pairs = {}
        for form in kept_forms:
            keyword = form.cleaned_data['keyword']
            language = form.cleaned_data['language']
            pair = (keyword.id, language.id if language else None)
            if pair in pairs:
                form.add_error('keyword', 'The keyword "%s" is entered '
                               'twice with this language.' % keyword.name)
            pairs[pair] = form
        for (keyword_id, language_id), form in pairs.items():
            if language_id and (keyword_id, None) in pairs:
                form.add_error('language', 'Without a language the '
                               'keyword is already a name in every '
                               'language.')
        if any(self.errors):
            return
        topic = self.instance.topic
        new_forms = [form for form in kept_forms
                     if form.instance.topic_name_detail is None or
                     form.instance.topic_name_detail.keyword_id !=
                     form.cleaned_data['keyword'].id]
        problems = topic_keyword_problems(
          [form.cleaned_data['keyword'] for form in new_forms], topic)
        for form in new_forms:
            problem = problems.get(form.cleaned_data['keyword'].id)
            if problem:
                form.add_error('keyword', problem)
        if any(self.errors):
            return
        problem = topic_name_problem(
          topic_name_from_keyword(official_keyword.name),
          str(self.data.get('disambiguation', '')).strip(), topic)
        if problem:
            official_forms[0].add_error('keyword', problem)


class AddTopicInlineFormSet(TopicInlineFormSet):
    """
    Formset for the names of a new topic. The name on top is the official
    name from which the topic is born: it has no Remove Above, as the
    official name of a character, and the check moves to another name.
    """

    def get_form_kwargs(self, index):
        """
        Marks the first row as the name that starts the topic.
        """
        kwargs = super(AddTopicInlineFormSet, self).get_form_kwargs(index)
        kwargs['starts_topic'] = index == 0
        return kwargs

    def _should_delete_form(self, form):
        """
        Never removes the name on top: a removal posted for it by hand is
        ignored, as the removal of the official name of a character.
        """
        if form.starts_topic:
            if form.cleaned_data.get('DELETE'):
                form.cleaned_data['DELETE'] = False
            return False
        return super(AddTopicInlineFormSet, self)._should_delete_form(form)


TopicRevisionFormSet = inlineformset_factory(
    TopicRevision, TopicNameDetailRevision,
    form=TopicNameDetailRevisionForm, can_delete=True, extra=1,
    formset=TopicInlineFormSet)

# the name on top starts checked, the empty row after it is copied by
# Add Another
AddTopicRevisionFormSet = inlineformset_factory(
    TopicRevision, TopicNameDetailRevision,
    form=TopicNameDetailRevisionForm, can_delete=True, extra=2,
    formset=AddTopicInlineFormSet)


def get_topic_revision_form(revision=None, user=None):
    """
    Returns the form class for adding or editing a topic.
    """
    return TopicRevisionForm


class TopicRevisionForm(BaseForm):
    """
    Form for a topic; its names are in TopicRevisionFormSet. The official
    name is on top, then the disambiguation and the type, then the other
    names, rows of the same formset, then the notes. The topic has no
    field Name: it takes the name of the keyword of its official name.
    """

    class Meta:
        """
        Model, fields, labels and help of the topic form.
        """
        model = TopicRevision
        fields = model._base_field_list
        labels = {'topic_type': 'Type'}
        help_texts = {
            'disambiguation':
                'A short phrase that tells apart two topics with the same '
                'name, such as planet or element for Krypton.',
            'topic_type': 'Leave empty until the type is decided.',
        }

    def __init__(self, *args, **kwargs):
        """
        Sets the layout: the official name, the disambiguation and the
        type, the other names, the notes and the comments.
        """
        super(TopicRevisionForm, self).__init__(*args, **kwargs)
        self.fields['notes'].help_text = (
          'A public note on what the topic includes and what it does not. '
          'Working notes go in the comments.')
        self.helper = FormHelper()
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-md-3 create-label'
        self.helper.field_class = 'col-md-9'
        self.helper.form_tag = False
        field_list = [BaseField(Field(field,
                                      template='oi/bits/uni_field.html'))
                      for field in ('official_name_help', 'disambiguation',
                                    'topic_type', 'additional_names_help',
                                    'notes', 'comments')]
        field_list.insert(1, Formset('topic_names_formset',
                                     template=OFFICIAL_NAME_TEMPLATE))
        field_list.insert(5, Formset('topic_names_formset',
                                     template=ADDITIONAL_NAMES_TEMPLATE))
        self.helper.layout = Layout(*field_list)

    official_name_help = forms.CharField(
        widget=HiddenInputWithHelp, required=False, label='Official name',
        help_text='The checked keyword is the official name: it is the '
                  'name of the topic, without a final part in parentheses.')

    additional_names_help = forms.CharField(
        widget=HiddenInputWithHelp, required=False,
        label='Additional Names',
        help_text='The other names of the topic are keywords as the '
                  'indexers wrote them, such as Bat-Cave and Batcaverna '
                  'for Batcave; the records keep their keywords. To change '
                  'the official name, check another name.')
