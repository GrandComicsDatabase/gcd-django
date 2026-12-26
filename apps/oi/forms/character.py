# -*- coding: utf-8 -*-

from django import forms
from django.forms.models import inlineformset_factory
from django.utils.translation import gettext_lazy as _

from collections import OrderedDict

from dal import autocomplete, forward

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
                            UniverseRevision)

from .support import (_get_comments_form_field, HiddenInputWithHelp,
                      GENERIC_ERROR_MESSAGE, CharacterBaseForm,
                      combine_reverse_relations, CHARACTER_HELP_LINKS,
                      GROUP_HELP_LINKS, OFFICIAL_NAME_MESSAGE,
                      OfficialNameFormSetMixin)

# The labels that Django makes from the names of the model fields, with
# the same texts, marked for translation.
FIELD_LABELS = {
    'multiverse': _('Multiverse'),
    'verse': _('Verse'),
    'name': _('Name'),
    'designation': _('Designation'),
    'sort_name': _('Sort name'),
    'is_official_name': _('Is official name'),
    'disambiguation': _('Disambiguation'),
    'year_first_published': _('Year first published'),
    'year_first_published_uncertain': _('Year first published uncertain'),
    'language': _('Language'),
    'membership_type': _('Membership type'),
    'year_joined': _('Year joined'),
    'year_joined_uncertain': _('Year joined uncertain'),
    'year_left': _('Year left'),
    'year_left_uncertain': _('Year left uncertain'),
    'notes': _('Notes'),
}

# The help text that the models of characters and groups give, marked for
# translation.
HELP_TEXTS = {
    'disambiguation': _('if needed add a short phrase for disambiguation'),
}


def get_universe_revision_form(revision=None, user=None):
    class RuntimeUniverseRevisionForm(UniverseRevisionForm):
        def __init__(self, *args, **kwargs):
            super(RuntimeUniverseRevisionForm, self).__init__(*args, **kwargs)

    return RuntimeUniverseRevisionForm


class UniverseRevisionForm(CharacterBaseForm):
    class Meta:
        model = UniverseRevision
        fields = model._base_field_list
        labels = FIELD_LABELS
        help_texts = {
            'multiverse':
                _('The name of the multiverse the universe belongs to, '
                  'e.g. DC or Marvel.'),
            'name':
                _('A description or common name for the universe, '
                  'e.g. mainstream, Ultimate, Absolute, MC2'),
            'designation':
                _('The designation of the universe, e.g. Earth-1610, '
                  'Earth 1, Earth-982')
        }

    def clean(self):
        cd = self.cleaned_data
        if not cd['name'] and not cd['designation']:
            raise forms.ValidationError(
              [_('Either a name or a designation needs to be entered')]
            )

        return cd


class CharacterNameDetailRevisionForm(forms.ModelForm):
    class Meta:
        model = CharacterNameDetailRevision
        fields = model._base_field_list
        labels = FIELD_LABELS
        widgets = {
            'name': forms.TextInput(attrs={'autofocus': ''}),
            }

    def __init__(self, *args, **kwargs):
        super(CharacterNameDetailRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.layout = Layout(*(f for f in self.fields))
        self.fields['sort_name'].help_text = _(
            "In the Western culture usually "
            " 'family name, given name'.")

        if self.instance.character_name_detail:
            if self.instance.character_name_detail.storycharacter_set\
                                                  .filter(deleted=False)\
                                                  .count():
                self.no_delete = True
                self.fields['name'].help_text = _(
                    'Character names with existing credits cannot be removed.')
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
        labels = FIELD_LABELS
        help_texts = HELP_TEXTS

    def __init__(self, *args, **kwargs):
        super(CharacterRevisionForm, self).__init__(*args, **kwargs)

        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-md-3 create-label'
        self.helper.field_class = 'col-md-9'
        self.helper.form_tag = False
        if self.instance.universe_id:
            self.fields['universe'].help_text = _(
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
        help_text=_("Several names for the character can be entered "
                    "(for example a common name vs. a formal full name, "
                    "or a maiden vs. a married name). One name is marked "
                    "as the official name."),
        label='')

    universe = forms.ModelChoiceField(
      queryset=Universe.objects.all(),
      widget=autocomplete.ModelSelect2(
                          url='universe_autocomplete',
                          attrs={'class': 'w-full lg:w-4/5', }),
      required=False,
      label=_('Universe'),
      help_text=_('Select the universe, if any, from which the character '
                  'originates.')
    )


class GroupNameDetailRevisionForm(forms.ModelForm):
    class Meta:
        model = GroupNameDetailRevision
        fields = model._base_field_list
        labels = FIELD_LABELS
        widgets = {
            'name': forms.TextInput(attrs={'autofocus': ''}),
            }

    def __init__(self, *args, **kwargs):
        super(GroupNameDetailRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.layout = Layout(*(f for f in self.fields))
        self.fields['sort_name'].help_text = _(
            "In the Western culture usually "
            " 'family name, given name'.")

        if self.instance.group_name_detail:
            if self.instance.group_name_detail.storygroup_set\
                                                  .filter(deleted=False)\
                                                  .count():
                self.no_delete = True
                self.fields['name'].help_text = _(
                    'Group names with existing credits cannot be removed.')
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
        labels = FIELD_LABELS
        help_texts = HELP_TEXTS

    def __init__(self, *args, **kwargs):
        super(GroupRevisionForm, self).__init__(*args, **kwargs)

        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-md-3 create-label'
        self.helper.field_class = 'col-md-9'
        self.helper.form_tag = False
        if 'universe' in self.fields:
            self.fields['universe'].help_text = _(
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
        help_text=_("Several names for the group can be entered "
                    "(for example a common name vs. a formal name, "
                    "or different translations). One name is marked "
                    "as the official name."),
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
                    self.fields['group'].help_text = _(
                        'The above cannot be changed, character appearances '
                        'with this group exist.')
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
        labels = FIELD_LABELS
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
        empty_label=_('All languages'),
        label=_('Character language'),
        help_text=_('Character lists only the characters of this language.')
    )

    character = forms.ModelChoiceField(
        queryset=Character.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='character_autocomplete',
                                         forward=['language_code',
                                                  forward.Field(
                                                    'character_language',
                                                    'language')],
                                         attrs={'style': 'min-width: 45em'}),
        label=_('Character'),
    )

    # only narrows the list of Group, it is not saved
    group_language = forms.ModelChoiceField(
        queryset=Language.objects.filter(
          id__in=Group.objects.filter(deleted=False).values('language')),
        to_field_name='code',
        required=False,
        empty_label=_('All languages'),
        label=_('Group language'),
        help_text=_('Group lists only the groups of this language.')
    )

    group = forms.ModelChoiceField(
        queryset=Group.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='group_autocomplete',
                                         forward=['language_code',
                                                  forward.Field(
                                                    'group_language',
                                                    'language')],
                                         attrs={'style': 'min-width: 45em'}),
        label=_('Group'),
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
        if memberships.exists():
            raise forms.ValidationError(_(
              'An identical membership of this character in this group '
              'already exists.'))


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
        relation_type = forms.ChoiceField(choices=choices,
                                          label=_('Relation type'))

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
        labels = {'relation_type': 'Relation', 'notes': _('Notes')}

    field_order = ['from_character', 'relation_type', 'to_character_language',
                   'to_character']

    from_character = forms.ModelChoiceField(
        queryset=Character.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='character_autocomplete',
                                         attrs={'style': 'min-width: 45em'}),
        label=_('Character A')
    )

    # only narrows the list of Character B, it is not saved
    to_character_language = forms.ModelChoiceField(
        queryset=Language.objects.filter(
          id__in=Character.objects.filter(deleted=False).values('language')),
        to_field_name='code',
        required=False,
        empty_label=_('All languages'),
        label=_('Language of B'),
        help_text=_('Character B lists only the characters of this language.')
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
        label=_('Character B')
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
            raise forms.ValidationError(_(
              'Character A and Character B cannot be the same character.'))
        if cd['from_character'].language != cd['to_character'].language:
            if cd['relation_type'].id != 1:
                raise forms.ValidationError(_(
                  "Characters have a different language."))
        else:
            if cd['relation_type'].id == 1:
                raise forms.ValidationError(_(
                  "Characters have the same language."))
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
        relation_type = forms.ChoiceField(choices=choices,
                                          label=_('Relation type'))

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
        labels = {'relation_type': 'Relation', 'notes': _('Notes')}

    field_order = ['from_group', 'relation_type', 'to_group_language',
                   'to_group']

    from_group = forms.ModelChoiceField(
        queryset=Group.objects.filter(deleted=False),
        widget=autocomplete.ModelSelect2(url='group_autocomplete',
                                         attrs={'style': 'min-width: 45em'}),
        label=_('Group A')
    )

    # only narrows the list of Group B, it is not saved
    to_group_language = forms.ModelChoiceField(
        queryset=Language.objects.filter(
          id__in=Group.objects.filter(deleted=False).values('language')),
        to_field_name='code',
        required=False,
        empty_label=_('All languages'),
        label=_('Language of B'),
        help_text=_('Group B lists only the groups of this language.')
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
        label=_('Group B')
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
            raise forms.ValidationError(_(
              'Group A and Group B cannot be the same group.'))
        if cd['from_group'].language != cd['to_group'].language:
            if cd['relation_type'].id != 1:
                raise forms.ValidationError(_(
                  "Groups have a different language."))
        else:
            if cd['relation_type'].id == 1:
                raise forms.ValidationError(_(
                  "Groups have the same language."))
        return cd
