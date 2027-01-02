# -*- coding: utf-8 -*-

import re
from calendar import monthrange
from collections import OrderedDict
from datetime import date
from math import log10

from django import forms
from django.forms.widgets import HiddenInput
from django.forms.models import inlineformset_factory
from django.forms.utils import flatatt
from django.utils.dates import WEEKDAYS_ABBR
from django.utils.html import format_html
from django.utils.translation import gettext as _, gettext_lazy

from dal import autocomplete

from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Field, HTML

from .custom_layout_object import Formset, BaseField
from .support import (GENERIC_ERROR_MESSAGE, ISSUE_HELP_LINKS,
                      VARIANT_NAME_HELP_TEXT, VARIANT_COVER_STATUS_HELP_TEXT,
                      ISSUE_LABELS, ISSUE_HELP_TEXTS, CREDIT_NAME_LABEL,
                      KeywordBaseForm,
                      _set_help_labels, _init_no_isbn, _init_no_barcode,
                      _get_comments_form_field, _clean_keywords,
                      _strip_list, _set_title_case_button,
                      HiddenInputWithHelp, PageCountInput)

from apps.oi.models import CTYPES, IssueRevision, IssueCreditRevision, \
                           PublisherCodeNumberRevision, get_issue_field_list
from apps.gcd.models import Issue, Brand, IndiciaPublisher, CreditType, \
                            CreatorNameDetail, IndiciaPrinter

from apps.stddata import frequency, gcddates

# With dates, at most this many issues are added at a time; the list of
# their dates has at most this many rows, the dates left out included.
MAX_DATED_ISSUES = 400
MAX_DATE_ROWS = 800

# What a first date can be, for the publication and the on-sale dates.
FIRST_DATE_FORMATS = ['%Y-%m-%d', '%Y-%m']

# The first year an on-sale date can have.
FIRST_ON_SALE_YEAR = 1800

# What the form of one issue and a row of the list of new issues say about
# a wrong date, at its box.
KEY_DATE_WRONG = gettext_lazy(
  'The key date "%(value)s" is not valid: the day must exist, in a year '
  'from 1700 to 2099. Enter it as YYYY-MM-DD, with 00 for an unknown month '
  'or day.')
ENTER_KEY_DATE = gettext_lazy(
  'Enter the key date as YYYY-MM-DD, with 00 for an unknown month or day.')
FIRST_DATE_WRONG = gettext_lazy(
  'The date "%(value)s" is not valid: the month and the day must exist.')
ON_SALE_WRONG = gettext_lazy(
  'The on-sale date "%(value)s" is not valid: the day must exist, in a '
  'year from %(first)d to %(last)d.')
ON_SALE_YEARS = {'first': FIRST_ON_SALE_YEAR, 'last': gcddates.LAST_YEAR}

# How the forms name the formats of a date to an editor.
FORMAT_NAMES = {'%Y-%m-%d': gettext_lazy('YYYY-MM-DD'),
                '%Y-%m': gettext_lazy('YYYY-MM'),
                '%Y': gettext_lazy('YYYY')}


def _clean_key_date(cd, typed_now=True):
    """
    Return the key date with dashes, also when it was typed with dots.

    One in another form, or of a day that does not exist, is refused. A
    saved day that does not exist stays, if nobody typed it now.
    """
    typed = cd['key_date']
    if not typed:
        return typed
    key_date = typed.replace('.', '-')
    try:
        IssueRevision._meta.get_field('key_date').run_validators(typed)
        if typed_now:
            year, month, day = map(int, key_date.split('-'))
            # The months 00 and 13 stand for one that is not known.
            date(year, month if 1 <= month <= 12 else 1, day or 1)
    except (forms.ValidationError, ValueError):
        raise forms.ValidationError(KEY_DATE_WRONG, params={'value': typed})
    return key_date


def _check_key_date_present(form, on_sale):
    """Refuse a publication or an on-sale date without a key date."""
    cd = form.cleaned_data
    if cd.get('key_date') != '':
        return
    if cd.get('publication_date'):
        reason = _('The key date is empty: the page writes it only from a '
                   'publication date that it can read.')
    elif on_sale:
        reason = _('The key date is empty, but there is an on-sale date.')
    else:
        return
    form.add_error('key_date', f'{reason} {ENTER_KEY_DATE}')


class FirstDateField(forms.DateField):
    """A first date; the error of a wrong one names it and its form."""

    wrong = FIRST_DATE_WRONG

    def to_python(self, value):
        """Return the date, refuse one that does not exist."""
        try:
            return super().to_python(value)
        except forms.ValidationError:
            raise self._error(value)

    def _error(self, value):
        """Return the error of a wrong date."""
        formats = f" {_('or')} ".join(
          str(FORMAT_NAMES[name]) for name in self.input_formats)
        return forms.ValidationError(
          f"{self.wrong} {_('Enter it as %(formats)s.')}", code='invalid',
          params={'value': value, 'formats': formats, **ON_SALE_YEARS})


class OnSaleDateField(FirstDateField):
    """An on-sale date, in the years of comics."""

    wrong = ON_SALE_WRONG

    def to_python(self, value):
        """Return the date, refuse also one that is not in these years."""
        day = super().to_python(value)
        if day is None or \
           FIRST_ON_SALE_YEAR <= day.year <= gcddates.LAST_YEAR:
            return day
        raise self._error(value)


def _common_clean(cd, data):
    if 'volume' in cd and cd['volume'] != "" and cd['no_volume']:
        raise forms.ValidationError(
          'You cannot specify a volume and check "no volume" at the same time')

    if cd['no_editing']:
        if 'issue_credit_revisions-TOTAL_FORMS' in data:
            nr_credit_forms = data['issue_credit_revisions-TOTAL_FORMS']
            seq_type_found = False
            for i in range(int(nr_credit_forms)):
                delete_i = 'issue_credit_revisions-%d-DELETE' % i
                form_deleted = False
                if delete_i in data:
                    if data[delete_i]:
                        form_deleted = True
                if not form_deleted:
                    credit_type = \
                        data['issue_credit_revisions-%d-credit_type' % i]
                    if credit_type == '6' and data[
                      'issue_credit_revisions-%d-creator' % i]:
                        seq_type_found = True
                    elif credit_type != '6':
                        raise forms.ValidationError(
                            ['Unsupported credit type.'])
        else:
            seq_type_found = False

        # no_editing is present, no need to check here again
        if cd['editing'] != "" or seq_type_found:
            raise forms.ValidationError(
                ['%s field and No %s checkbox cannot both be filled'
                    ' in.' % ("Editing", "Editing")])

    if cd['no_brand'] and cd['brand_emblem'].exists():
        raise forms.ValidationError(
            'You cannot specify a brand emblem and check '
            '"no brand emblem" at the same time.')

    if cd['no_indicia_frequency'] and cd['indicia_frequency']:
        raise forms.ValidationError(
            'You cannot specify an indicia frequency and check '
            '"no indicia frequency" at the same time.')

    if cd['indicia_printer_not_printed'] and cd['indicia_printer'] and not \
       cd['indicia_printer_sourced_by']:
        raise forms.ValidationError(
            'When you specify that the indicia printer data is not printed, '
            'you need to enter a source for the information.')

    if cd['indicia_printer_not_printed'] and not cd['indicia_printer'] and \
       cd['indicia_printer_sourced_by']:
        raise forms.ValidationError(
            'You cannot specify that no indicia printer data is present '
            'and give a source for the indicia printer at the same time.')

    if cd['indicia_printer_sourced_by'] and not \
       cd['indicia_printer_not_printed']:
        cd['indicia_printer_sourced_by'] = ''

    if cd['no_rating'] and cd['rating']:
        raise forms.ValidationError(
            "You cannot specify a publisher's age guideline and check "
            " no publisher's age guideline at the same time.")

    return cd


def get_issue_revision_form(publisher, series=None, revision=None,
                            variant_of=None, user=None, edit_with_base=False):
    if series is None and revision is not None:
        series = revision.series
    if revision is not None and revision.variant_of:
        variant_of = revision.variant_of

    class RuntimeIssueRevisionForm(IssueRevisionForm):
        class Meta(IssueRevisionForm.Meta):
            pass

        def __init__(self, *args, **kwargs):
            super(RuntimeIssueRevisionForm, self).__init__(*args, **kwargs)
            _set_title_case_button(self, series.language)
            # The key date that the page writes reads these names.
            self.fields['publication_date'].widget.attrs[
              'data-month-names'] = gcddates.month_names_read(
                series.language.code)
            # The saved dates, also after errors: the page goes back to
            # this key date when it has this publication date.
            for name in ('publication_date', 'key_date'):
                self.fields[name].widget.attrs['data-saved'] = \
                    self.initial.get(name) or ''
            self.fields['indicia_publisher'].queryset = \
                series.publisher.active_indicia_publishers_no_pending()
            position = self.helper['editing'].slice[0].positions[0]
            if revision and revision.old_credits():
                disabled = ''
                css_class = 'class="m-0 btn-blue-editing inline"'
            else:
                disabled = 'disabled'
                css_class = 'class="btn-blue-disabled m-0 py-1 px-2 inline"'
            self.helper.layout[position].append(
              HTML('<th></th><td><input type="submit" name="save_migrate"'
                   ' value="Save And Migrate Editing" %s %s/></td>' % (
                    css_class, disabled)))

            issue_year = None
            if revision and revision.key_date:
                issue_year = int(revision.key_date[:4])
            elif revision and revision.year_on_sale and \
                    int(log10(revision.year_on_sale)) + 1 == 4:
                issue_year = revision.year_on_sale
            if issue_year:
                self.fields['indicia_publisher'].queryset = \
                    self.fields['indicia_publisher'].queryset\
                    .exclude(year_ended__lt=issue_year)
                self.fields['indicia_publisher'].queryset = \
                    self.fields['indicia_publisher'].queryset\
                    .exclude(year_began__gt=issue_year)
            else:
                if series.year_began:
                    self.fields['indicia_publisher'].queryset = \
                        self.fields['indicia_publisher'].queryset \
                            .exclude(year_ended__lt=series.year_began)
                if series.year_ended:
                    self.fields['indicia_publisher'].queryset = \
                        self.fields['indicia_publisher'].queryset \
                            .exclude(year_began__gt=series.year_ended)
            if revision:
                if revision.indicia_publisher and \
                        revision.indicia_publisher not in \
                        self.fields['indicia_publisher'].queryset:
                    self.fields['indicia_publisher'].queryset = (
                        self.fields['indicia_publisher'].queryset |
                        IndiciaPublisher.objects.filter(
                            id=revision.indicia_publisher.id))

            self.fields['no_isbn'].initial = _init_no_isbn(series, None)
            self.fields['no_barcode'].initial = _init_no_barcode(series, None)

        turned_off_list = ''

        publisher_id = forms.CharField(widget=forms.HiddenInput,
                                       initial=series.publisher.id)
        issue_year = None
        if revision and revision.key_date:
            issue_year = int(revision.key_date[:4])
        elif revision and revision.year_on_sale and \
                int(log10(revision.year_on_sale)) + 1 == 4:
            issue_year = revision.year_on_sale
        if issue_year:
            year_began = issue_year
            year_ended = issue_year
        else:
            if series.year_began:
                year_began = series.year_began
            else:
                year_began = None
            if series.year_ended:
                year_ended = series.year_ended
            else:
                year_ended = None
        if year_began:
            year_began = forms.CharField(widget=forms.HiddenInput,
                                         required=False,
                                         initial=year_began)
        if year_ended:
            year_ended = forms.CharField(widget=forms.HiddenInput,
                                         required=False,
                                         initial=year_ended)
        if not series.has_issue_title:
            no_title = forms.BooleanField(widget=forms.HiddenInput,
                                          required=False)
            title = forms.CharField(widget=HiddenInput, required=False)
            turned_off_list += 'title, '

        if not series.has_volume:
            no_volume = forms.BooleanField(widget=forms.HiddenInput,
                                           required=False)
            display_volume_with_number = forms.BooleanField(
                widget=forms.HiddenInput, required=False)
            volume = forms.CharField(widget=HiddenInput, required=False)
            volume_not_printed = forms.BooleanField(widget=forms.HiddenInput,
                                                    required=False)
            turned_off_list += 'volume, '

        if not series.has_indicia_frequency:
            no_indicia_frequency = forms.BooleanField(widget=forms.HiddenInput,
                                                      required=False)
            indicia_frequency = forms.CharField(widget=HiddenInput,
                                                required=False)
            turned_off_list += 'indicia_frequency, '

        if not series.has_indicia_printer:
            indicia_printer_not_printed = forms.BooleanField(
              widget=forms.HiddenInput, required=False)
            indicia_printer_sourced_by = forms.CharField(widget=HiddenInput,
                                                         required=False)
            indicia_printer = forms.ModelMultipleChoiceField(
              widget=forms.MultipleHiddenInput,
              queryset=IndiciaPrinter.objects.all(),
              required=False)
            turned_off_list += 'indicia_printer, '

        if not series.has_isbn:
            no_isbn = forms.BooleanField(widget=forms.HiddenInput,
                                         required=False)
            isbn = forms.CharField(widget=HiddenInput, required=False)
            turned_off_list += 'isbn, '

        if not series.has_barcode:
            no_barcode = forms.BooleanField(widget=forms.HiddenInput,
                                            required=False)
            barcode = forms.CharField(widget=HiddenInput, required=False)
            turned_off_list += 'barcode, '

        if not series.has_rating:
            no_rating = forms.BooleanField(widget=forms.HiddenInput,
                                           required=False)
            rating = forms.CharField(widget=HiddenInput, required=False)
            turned_off_list += 'publisher age guidelines'

        if turned_off_list:
            turned_off_help = forms.CharField(
                widget=HiddenInputWithHelp,
                required=False,
                label='Deactivated fields',
                help_text='The fields <i>%s</i> are deactivated for this '
                          'series. To enter a value for one of these the '
                          'corresponding series setting has to be changed.' %
                          turned_off_list)

        def clean_year_on_sale(self):
            year_on_sale = self.cleaned_data['year_on_sale']
            year_string = str(year_on_sale)[:2]
            if year_on_sale is not None and (year_string < '18' or
                                             year_string > '20' or
                                             len(str(year_on_sale)) > 4):
                raise forms.ValidationError(
                    _('The on-sale year "%(value)s" is not valid. Enter a '
                      'year from %(first)d to %(last)d, or its first three '
                      'digits for a decade.'),
                    params={'value': year_on_sale, **ON_SALE_YEARS})
            return year_on_sale

        def clean_month_on_sale(self):
            month_on_sale = self.cleaned_data['month_on_sale']

            if month_on_sale is not None and \
               month_on_sale not in list(range(1, 13)):
                raise forms.ValidationError(
                    'If entered, month needs to be between 1 and 12.')
            return month_on_sale

        def clean_day_on_sale(self):
            day_on_sale = self.cleaned_data['day_on_sale']

            if day_on_sale is not None and \
               day_on_sale not in list(range(1, 32)):
                raise forms.ValidationError(
                    'If entered, day needs to be between 1 and 31.')
            return day_on_sale

        def clean_key_date(self):
            return _clean_key_date(self.cleaned_data,
                                   'key_date' in self.changed_data)

        def clean_keywords(self):
            return _clean_keywords(self.cleaned_data)

        def _check_dates(self):
            """Refuse dates without a key date and a new day that is none."""
            cd = self.cleaned_data
            boxes = ('year_on_sale', 'month_on_sale', 'day_on_sale')
            year, month, day = (cd.get(name) for name in boxes)
            # A year of three digits is a decade. A saved day stays.
            if not set(boxes).isdisjoint(self.changed_data) and \
               month and day and (year or 0) > 999 and \
               day > monthrange(year, month)[1]:
                self.add_error('day_on_sale', forms.ValidationError(
                  ON_SALE_WRONG,
                  params={'value': f'{year}-{month:02}-{day:02}',
                          **ON_SALE_YEARS}))
            _check_key_date_present(self, cd.get('on_sale_date') or year)

        def clean(self):
            cd = self.cleaned_data

            self._check_dates()
            if self._errors:
                raise forms.ValidationError(GENERIC_ERROR_MESSAGE)

            cd['number'] = cd['number'].strip()
            cd['volume'] = cd['volume'].strip()
            cd['publication_date'] = cd['publication_date'].strip()
            cd['key_date'] = cd['key_date'].strip()
            cd['indicia_frequency'] = cd['indicia_frequency'].strip()
            cd['price'] = _strip_list(cd['price'])
            cd['editing'] = _strip_list(cd['editing'])
            cd['notes'] = cd['notes'].strip()
            cd['comments'] = cd['comments'].strip()
            cd['isbn'] = _strip_list(cd['isbn'])
            cd['rating'] = cd['rating'].strip()

            cd = _common_clean(cd, self.data)

            if 'variant_name' in cd:
                cd['variant_name'] = cd['variant_name'].strip()

            if 'variant_cover_status' in cd and revision:
                if cd['variant_cover_status'] < 3:
                    if revision.changeset.storyrevisions.filter(
                      issue=revision.issue, deleted=False).exists():
                        raise forms.ValidationError(
                            'A cover sequence exists for this variant. Before '
                            'changing the variant cover status please first '
                            'mark it for delete or remove it.')

                if cd['variant_cover_status'] == 1:
                    if revision.issue and revision.issue.cover_set\
                                                  .exclude(deleted=True)\
                                                  .exists():
                        raise forms.ValidationError(
                            'A cover scan exists for this variant. Before '
                            'changing the variant cover status please first '
                            'delete the cover scan in a separate change.')

                    if revision.changeset.change_type == CTYPES['variant_add']:
                        if revision.changeset.coverrevisions.filter(
                          issue=revision.variant_of, deleted=False).exists():
                            raise forms.ValidationError(
                              'A cover move exists for this variant. Before '
                              'setting the variant cover status to "No '
                              'Difference" please first undo the cover move.')

            if cd['no_title'] and cd['title']:
                raise forms.ValidationError(
                    'You cannot specify a title and check "no title" at the '
                    'same time.')

            if cd['no_isbn'] and cd['isbn']:
                raise forms.ValidationError(
                    'You cannot specify an isbn and check "no isbn" at the '
                    'same time.')

            if cd['on_sale_date'] and (cd['year_on_sale'] or
                                       cd['month_on_sale'] or
                                       cd['day_on_sale']):
                raise forms.ValidationError(
                    'You can only use either the on-sale date-field or the '
                    'three separate date fields, not both data entering '
                    'options.')
            elif cd['on_sale_date']:
                # only full dates can be entered this way
                cd['year_on_sale'] = cd['on_sale_date'].year
                cd['month_on_sale'] = cd['on_sale_date'].month
                cd['day_on_sale'] = cd['on_sale_date'].day

            if cd['page_count_uncertain'] and not cd['page_count']:
                raise forms.ValidationError(
                    'You cannot check page count '
                    'uncertain without a page count.')

            if cd['no_barcode'] and cd['barcode']:
                raise forms.ValidationError(
                    'You cannot specify a barcode and check "no barcode" at '
                    'the same time.')

            if cd['barcode']:
                cd['barcode'] = _strip_list(
                  cd['barcode'].replace('-', '').replace(' ', ''))
                cd['barcode'] = cd['barcode'].replace(';', '; ')

            return cd

        def as_table(self):
            if not user or user.indexer.show_wiki_links:
                _set_help_labels(self, ISSUE_HELP_LINKS)
            return super(RuntimeIssueRevisionForm, self).as_table()

    if variant_of:
        class RuntimeAddVariantIssueRevisionForm(RuntimeIssueRevisionForm):
            class Meta(RuntimeIssueRevisionForm.Meta):
                fields = RuntimeIssueRevisionForm.Meta.fields
                fields = fields[0:1] + ['variant_name'] \
                                     + ['variant_cover_status'] + fields[1:]

                widgets = RuntimeIssueRevisionForm.Meta.widgets
                widgets['variant_name'] = \
                    forms.TextInput(attrs={'class': 'w-full lg:w-4/5'})
                help_texts = RuntimeIssueRevisionForm.Meta.help_texts
                help_texts['variant_name'] = VARIANT_NAME_HELP_TEXT
                help_texts['variant_cover_status'] = \
                    VARIANT_COVER_STATUS_HELP_TEXT

                labels = RuntimeIssueRevisionForm.Meta.labels

                if revision is None or revision.source is None:
                    fields = ['after'] + fields
                    labels['after'] = 'Add this issue after'

                    if not edit_with_base:
                        fields = ['reservation_requested'] + fields

                        help_texts = RuntimeIssueRevisionForm.Meta.help_texts
                        help_texts.update(
                          reservation_requested='Check this box to have this '
                                                'issue reserved to you '
                                                'automatically when it is '
                                                'approved, unless someone '
                                                "has acquired the series' "
                                                'ongoing reservation before '
                                                'then.')

            def __init__(self, *args, **kwargs):
                super(RuntimeAddVariantIssueRevisionForm,
                      self).__init__(*args, **kwargs)
                # can add after one of the variants
                if 'after' in self.fields:
                    self.fields['after'].queryset = (
                        variant_of.active_variants() |
                        Issue.objects.filter(id=variant_of.id))
                    self.fields['after'].empty_label = None

        return RuntimeAddVariantIssueRevisionForm

    if revision is None or revision.source is None:
        class RuntimeAddIssueRevisionForm(RuntimeIssueRevisionForm):
            class Meta(RuntimeIssueRevisionForm.Meta):
                fields = RuntimeIssueRevisionForm.Meta.fields
                fields = ['after'] + fields
                widgets = RuntimeIssueRevisionForm.Meta.widgets
                labels = RuntimeIssueRevisionForm.Meta.labels
                labels['after'] = 'Add this issue after'

                if series.get_ongoing_reservation() is None:
                    fields = ['reservation_requested'] + fields

                    help_texts = RuntimeIssueRevisionForm.Meta.help_texts
                    help_texts.update(
                        reservation_requested='Check this box to have this '
                                              'issue reserved to you '
                                              'automatically when it is '
                                              'approved, unless someone '
                                              "has acquired the series' "
                                              'ongoing reservation before '
                                              'then.')

            def __init__(self, *args, **kwargs):
                super(RuntimeAddIssueRevisionForm,
                      self).__init__(*args, **kwargs)
                self.fields['after'].queryset = series.active_issues()
                self.fields['after'].empty_label = '[add as first issue]'

        return RuntimeAddIssueRevisionForm

    # the other issuerevision from 'variant_add' was taken care of above
    if (revision.changeset.change_type == CTYPES['variant_add']) or \
            revision.issue.active_variants().exists() or revision.variant_name:
        class RuntimeBaseIssueRevisionForm(RuntimeIssueRevisionForm):
            class Meta(RuntimeIssueRevisionForm.Meta):
                fields = RuntimeIssueRevisionForm.Meta.fields
                fields = fields[0:1] + ['variant_name'] + fields[1:]

                widgets = RuntimeIssueRevisionForm.Meta.widgets
                widgets['variant_name'] = \
                    forms.TextInput(attrs={'class': 'w-full lg:w-4/5'})
                help_texts = RuntimeIssueRevisionForm.Meta.help_texts
                help_texts['variant_name'] = VARIANT_NAME_HELP_TEXT
        return RuntimeBaseIssueRevisionForm

    return RuntimeIssueRevisionForm


class IssueCreditRevisionForm(forms.ModelForm):
    class Meta:
        model = IssueCreditRevision
        fields = ['creator', 'credit_type', 'is_credited', 'credited_as',
                  'uncertain', 'is_sourced', 'sourced_by', 'credit_name']
        help_texts = {
            'credit_name':
                'Enter here additional specifications for the credit, for '
                'example <i>associate editor</i>, or <i>design</i>.',
            'is_credited':
                'Check in case the creator is credited. If the credited name '
                'is not the selected creator name, enter the credited name'
                ' in the unfolded credited as field.',
            'credited_as':
                'Enter a name if the credited name is unusual and '
                'therefore not a creator name record.',
            'is_sourced':
                'Check in case the entered credit has external sources.',
            'sourced_by':
                'A concise and clear description of the external source of '
                'the credit.'
        }
        labels = {'credit_name': CREDIT_NAME_LABEL}

    def __init__(self, *args, **kwargs):
        super(IssueCreditRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.layout = Layout(*(f for f in self.fields))
        self.fields['credit_type'].queryset = CreditType.objects \
            .filter(id=6)
        # so far, only editing is valid credit_type on the issue level,
        # we can make it default and in clean remove it if no data in form
        self.fields['credit_type'].empty_label = None

    creator = forms.ModelChoiceField(
      queryset=CreatorNameDetail.objects.all(),
      widget=autocomplete.ModelSelect2(
          url='creator_name_autocomplete',
          attrs={
              'class': 'w-full lg:w-4/5',
              'data-placeholder': 'select a creator',
          }),
      required=True,
      help_text='By entering (any part of) a name select a creator from the'
                ' database.'
    )

    def clean(self):
        cd = self.cleaned_data
        if 'creator' not in cd and 'credit_name' not in cd:
            cd.pop('credit_type')
            cd['DELETE'] = True

        if cd['credited_as'] and not cd['is_credited']:
            raise forms.ValidationError(
              ['Is credited needs to be selected when entering a name as '
               'credited.'])

        if cd['credited_as'] and 'creator' in cd and \
           cd['credited_as'] == cd['creator'].name:
            raise forms.ValidationError(
              ['Name entered as "credited as" is identical to creator name.']
            )

        if cd['sourced_by'] and not cd['is_sourced']:
            cd['sourced_by'] = ""

        return cd

    # The fields that a browser posts with a value also for a row left
    # untouched: the credit type, whose list has no empty choice, and the
    # hidden link to the change. The hidden id is posted empty for a new
    # row and with a value for an existing credit.
    UNTOUCHED_ROW_VALUES = ('credit_type', 'issue_revision')

    def _is_untouched(self):
        """
        Return whether nothing was typed or ticked in the row: every field
        is posted empty but the ones that a browser fills in by itself.
        """
        return not any(self[name].data for name in self.fields
                       if name not in self.UNTOUCHED_ROW_VALUES)

    def full_clean(self):
        """
        Check the row, and keep no errors on a row left untouched.

        The list of credit types has one choice and no empty one, so a
        browser posts it also for a row left untouched, and the row is
        checked. clean() drops that row and the formset leaves it out, but
        its errors would show when the page comes back for an error
        elsewhere. A row with anything typed in it keeps its errors.
        """
        super(IssueCreditRevisionForm, self).full_clean()
        cd = getattr(self, 'cleaned_data', {})
        if cd.get('DELETE') and self._is_untouched():
            self._errors.clear()


IssueRevisionFormSet = inlineformset_factory(
    IssueRevision, IssueCreditRevision, form=IssueCreditRevisionForm,
    can_delete=True, extra=1)


# not sure why we need this, the docs say that extra would be on top
# of the number of forms initialized, but that doesn't work, or is
# meant differently
def get_issue_revision_form_set_extra(extra=1):
    return inlineformset_factory(
        IssueRevision, IssueCreditRevision, form=IssueCreditRevisionForm,
        can_delete=True, extra=extra)


class PublisherCodeNumberRevisionForm(forms.ModelForm):
    class Meta:
        model = PublisherCodeNumberRevision
        fields = ['number', 'number_type']

    def __init__(self, *args, **kwargs):
        super(PublisherCodeNumberRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.layout = Layout(*(f for f in self.fields))
        if self.instance.id:
            self.fields['number_type'].empty_label = None


PublisherCodeNumberFormSet = inlineformset_factory(
    IssueRevision, PublisherCodeNumberRevision,
    form=PublisherCodeNumberRevisionForm,
    can_delete=True, extra=1)


class IssueRevisionForm(KeywordBaseForm):
    class Meta:
        model = IssueRevision
        fields = get_issue_field_list()
        fields.insert(fields.index('editing'), 'creator_help')
        fields.insert(fields.index('year_on_sale'), 'on_sale_date')
        fields.insert(fields.index('year_on_sale'), 'on_sale_date_help')
        fields.insert(fields.index('keywords') + 1, 'turned_off_help')
        widgets = {
            'number': forms.TextInput(attrs={'class': 'w-full lg:w-4/5',
                                             'autofocus': ''}),
            'title': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'volume': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'publication_date': forms.TextInput(attrs={'class':
                                                       'w-full lg:w-4/5'}),
            'key_date': forms.TextInput(attrs={'class': 'key_date'}),
            'indicia_frequency': forms.TextInput(attrs={'class':
                                                        'w-full lg:w-4/5'}),
            'indicia_printer_sourced_by': forms.TextInput(attrs={'class':
                                                          'w-full lg:w-4/5'}),
            'price': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'editing': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'isbn': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'barcode': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'rating': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'page_count': PageCountInput,
        }
        labels = ISSUE_LABELS
        help_texts = ISSUE_HELP_TEXTS

    class Media:
        js = ('js/oi/title_case.js',)

    def __init__(self, *args, **kwargs):
        super(IssueRevisionForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-md-3 create-label'
        self.helper.field_class = 'col-md-9'
        self.helper.form_tag = False
        fields = list(self.fields)
        credit_start = fields.index('editing')
        field_list = [BaseField(Field(field,
                                      template='oi/bits/uni_field.html'))
                      for field in fields[:credit_start]]
        field_list.append(Formset('credits_formset'))
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[credit_start:-4]])
        field_list.append(Formset('code_number_formset'))
        field_list.append(Formset('external_link_formset'))
        field_list.extend([BaseField(Field(field,
                                           template='oi/bits/uni_field.html'))
                           for field in fields[-4:]])
        self.helper.layout = Layout(*(f for f in field_list))
        self.helper.doc_links = ISSUE_HELP_LINKS

    brand_emblem = forms.ModelMultipleChoiceField(
        queryset=Brand.objects.all(),
        label=ISSUE_LABELS['brand_emblem'],
        help_text=ISSUE_HELP_TEXTS['brand_emblem'],
        widget=autocomplete.ModelSelect2Multiple(
            url='brand_emblem_autocomplete',
            forward=['publisher_id', 'year_began', 'year_ended'],
            attrs={'data-html': True,
                   'class': 'w-full lg:w-4/5',
                   'data-placeholder': 'select a brand emblem'}),
        required=False,
    )

    indicia_printer = forms.ModelMultipleChoiceField(
        queryset=IndiciaPrinter.objects.all(),
        widget=autocomplete.ModelSelect2Multiple(
            url='indicia_printer_autocomplete',
            attrs={'class': 'w-full lg:w-4/5',
                   'data-placeholder': 'select an indicia printer'}),
        required=False,
        help_text='The exact printer listed in the indicia or colophon, '
                  'if any.'
    )

    comments = _get_comments_form_field()
    turned_off_help = forms.CharField(widget=HiddenInputWithHelp,
                                      required=False)
    on_sale_date_help = forms.CharField(
        widget=HiddenInputWithHelp, required=False, label='',
        help_text='The on-sale (shipping) date can be entered in two ways: '
                  'Either in the above field as YYYY-MM-DD, where all parts '
                  'need to be entered, or using the following three fields. '
                  'If only partial information is known you need to use the '
                  'second option and enter the part of the date which is '
                  'known. If you only know the decade you can enter the '
                  'first three digits, e.g. 199 for the decade 1990-1999.')
    on_sale_date = OnSaleDateField(required=False, input_formats=['%Y-%m-%d'])

    creator_help = forms.CharField(
        widget=HiddenInputWithHelp,
        required=False,
        help_text='The editor and any similar credits for the whole issue. '
                  ' If no overall editor is known put a question mark in '
                  'the text field below.',
        label='')


def get_bulk_issue_revision_form(series, method, user=None):
    if method == 'number':
        base = WholeNumberIssueRevisionForm
    elif method == 'volume':
        base = PerVolumeIssueRevisionForm
    elif method == 'year':
        base = PerYearIssueRevisionForm
    elif method == 'year_volume':
        base = PerYearVolumeIssueRevisionForm
    elif method == 'bulk_edit':
        base = BulkEditIssueRevisionForm
    else:
        # TODO: render_error and request are not in scope in this module,
        #       nor were they in the single-file forms module.
        #       Marking this line noqa for flake8 for now.
        return render_error(request,                             # noqa
                            'Unknown method of adding issues.')

    class RuntimeBulkIssueRevisionForm(base):
        class Meta(base.Meta):
            pass

        def __init__(self, *args, **kwargs):
            super(RuntimeBulkIssueRevisionForm, self).__init__(*args, **kwargs)
            indicia_publishers = \
                series.publisher.active_indicia_publishers_no_pending()
            if method != 'bulk_edit':
                if series.year_began:
                    indicia_publishers = indicia_publishers.exclude(
                        year_ended__lt=series.year_began)
                if series.year_ended:
                    indicia_publishers = indicia_publishers.exclude(
                        year_began__gt=series.year_ended)
            self.fields['indicia_publisher'].queryset = indicia_publishers
            self.fields['no_isbn'].initial = _init_no_isbn(series, None)
            self.fields['no_barcode'].initial = _init_no_barcode(series, None)
            if 'date_month_names' in self.fields:
                self._propose_month_names(series.language.code)

        if method != 'bulk_edit':
            if not series.has_indicia_frequency:
                indicia_frequency = forms.CharField(
                    widget=forms.HiddenInput, required=False)
                no_indicia_frequency = forms.BooleanField(
                    widget=forms.HiddenInput, required=False)
            if not series.has_volume:
                volume = forms.CharField(
                    widget=forms.HiddenInput, required=False)
                no_volume = forms.BooleanField(
                    widget=forms.HiddenInput, required=False)
                display_volume_with_number = forms.BooleanField(
                    widget=forms.HiddenInput, required=False)
                volume_not_printed = forms.BooleanField(
                    widget=forms.HiddenInput, required=False)
            if not series.has_isbn:
                no_isbn = forms.BooleanField(
                    widget=forms.HiddenInput, required=False)
            if not series.has_barcode:
                no_barcode = forms.BooleanField(
                    widget=forms.HiddenInput, required=False)
            if not series.has_rating:
                rating = forms.CharField(
                    widget=forms.HiddenInput, required=False)
                no_rating = forms.BooleanField(
                    widget=forms.HiddenInput, required=False)
            if not series.has_indicia_printer:
                indicia_printer = forms.CharField(
                    widget=forms.HiddenInput, required=False)
                indicia_printer_not_printed = forms.BooleanField(
                    widget=forms.HiddenInput, required=False)
            if series.year_ended:
                year_ended = forms.CharField(widget=forms.HiddenInput,
                                             required=False,
                                             initial=series.year_ended)
        publisher_id = forms.CharField(widget=forms.HiddenInput,
                                       initial=series.publisher.id)
        if series.year_began:
            year_began = forms.CharField(widget=forms.HiddenInput,
                                         required=False,
                                         initial=series.year_began)

        after = forms.ModelChoiceField(
            required=False,
            queryset=Issue.objects.exclude(deleted=True)
                                  .filter(series=series)
                                  .order_by('sort_code'),
            empty_label="[add as initial issues]",
            label="Add these issues after",
            widget=forms.Select(attrs={
              'class': 'max-w-[calc(100vw-0.5rem)]'}))

        def as_table(self):
            if not user or user.indexer.show_wiki_links:
                _set_help_labels(self, ISSUE_HELP_LINKS)
            return super(base, self).as_table()

    return RuntimeBulkIssueRevisionForm


class BulkIssueRevisionForm(forms.ModelForm):
    first_number = forms.IntegerField(
        required=False,
        help_text='If blank, starts with the number after the issue specified '
                  'in the "Add issues after" field, or "1" if '
                  'inserting issues at the beginning')

    number_of_issues = forms.IntegerField(
        min_value=1,
        widget=forms.TextInput(attrs={'autofocus': ''}))

    brand_emblem = forms.ModelMultipleChoiceField(
        queryset=Brand.objects.all(),
        label=ISSUE_LABELS['brand_emblem'],
        help_text=ISSUE_HELP_TEXTS['brand_emblem'],
        widget=autocomplete.ModelSelect2Multiple(
            url='brand_emblem_autocomplete',
            forward=['publisher_id', 'year_began', 'year_ended'],
            attrs={'data-html': True,
                   'class': 'w-full lg:w-4/5',
                   'data-placeholder': 'select a brand emblem'}),
        required=False,
    )

    indicia_printer = forms.ModelMultipleChoiceField(
        queryset=IndiciaPrinter.objects.all(),
        widget=autocomplete.ModelSelect2Multiple(
            url='indicia_printer_autocomplete',
            attrs={'class': 'w-full lg:w-4/5',
                   'data-placeholder': 'select an indicia printer'}),
        required=False,
        help_text='The exact printer listed in the indicia or colophon, '
                  'if any.'
    )

    comments = _get_comments_form_field()

    class Meta:
        model = IssueRevision
        fields = get_issue_field_list()
        exclude = ['number']
        widgets = {
            'indicia_frequency': forms.TextInput(attrs={'class':
                                                        'w-full lg:w-4/5'}),
            'editing': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'page_count': PageCountInput,
            'publication_date': forms.TextInput(attrs={'class':
                                                       'w-full lg:w-4/5'}),
            'key_date': forms.TextInput(attrs={'class': 'key_date'}),
            'price': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'rating': forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
            'indicia_printer_sourced_by': forms.TextInput(attrs={'class':
                                                          'w-full lg:w-4/5'}),
        }
        labels = ISSUE_LABELS
        help_texts = ISSUE_HELP_TEXTS

    def _shared_key_order(self):
        # A series without an end year has no year_ended field.
        year_ended = ['year_ended'] if 'year_ended' in self.fields else []
        return ['indicia_publisher', 'indicia_pub_not_printed',
                'brand_emblem', 'no_brand',
                'indicia_frequency', 'no_indicia_frequency',
                'price', 'page_count', 'page_count_uncertain',
                'editing', 'no_editing',
                'indicia_printer', 'indicia_printer_not_printed',
                'indicia_printer_sourced_by',
                'no_isbn', 'no_barcode',
                'rating', 'no_rating', 'comments',
                'publisher_id', 'year_began'] + year_ended

    def _init_creator_editors(self, templates={}, last=()):
        """
        Lay the form out: its fields, the credits before "editing".

        templates has the template of a field that does not use the usual
        one, None for a field without a row; last is shown at the end.
        """
        self.helper = FormHelper()
        self.helper.form_tag = True
        self.helper.form_class = 'form-horizontal'
        self.helper.label_class = 'col-md-3 create-label'
        self.helper.field_class = 'col-md-9'
        self.helper.form_tag = False
        rows = []
        for name in self.fields:
            if name == 'editing':
                rows.append(Formset('credits_formset'))
            template = templates.get(name, 'oi/bits/uni_field.html')
            if template:
                rows.append(BaseField(Field(name, template=template)))
        self.helper.layout = Layout(*rows, *last)
        self.helper.doc_links = ISSUE_HELP_LINKS

    def clean(self):
        cd = self.cleaned_data

        if self._errors:
            raise forms.ValidationError(GENERIC_ERROR_MESSAGE)

        cd['indicia_frequency'] = cd['indicia_frequency'].strip()
        cd['price'] = cd['price'].strip()
        cd['editing'] = cd['editing'].strip()
        cd['comments'] = cd['comments'].strip()
        if 'volume' in cd:
            cd['volume'] = cd['volume'].strip()
        cd['rating'] = cd['rating'].strip()

        cd = _common_clean(cd, self.data)

        return cd


class BulkEditIssueRevisionForm(BulkIssueRevisionForm):
    def __init__(self, *args, **kwargs):
        super(BulkEditIssueRevisionForm, self).__init__(*args, **kwargs)
        ordering = ['no_title', 'volume', 'display_volume_with_number',
                    'no_volume', 'volume_not_printed']
        ordering.extend(self._shared_key_order())
        ordering.insert(ordering.index('price'), 'publication_date')
        ordering.insert(ordering.index('price'), 'key_date')
        new_fields = OrderedDict([(f, self.fields[f]) for f in ordering])
        self.fields = new_fields

        self._init_creator_editors()


class BulkAddIssueRevisionForm(BulkIssueRevisionForm):
    """
    The base of the forms that add several issues at once.

    It carries the block of the dates, which the bulk edit does not have:
    the issues it changes have their own dates.
    """

    dates_help = forms.CharField(
        widget=HiddenInputWithHelp, required=False,
        label=gettext_lazy('Dates'),
        help_text=gettext_lazy(
          'Optional. To give each new issue its dates, enter the '
          'first publication date, the first on-sale date or both, '
          'and how often the series comes out. Leave both empty to '
          'add the issues without dates.'))
    first_date = FirstDateField(
        required=False, input_formats=FIRST_DATE_FORMATS,
        label=gettext_lazy('First publication date'),
        help_text=gettext_lazy(
          'The date of the first new issue, as YYYY-MM-DD. For '
          'months, YYYY-MM is enough: the day is used only when '
          'the date is written with {day}.'))
    first_on_sale_date = FirstDateField(
        required=False, input_formats=FIRST_DATE_FORMATS,
        label=gettext_lazy('First on-sale date'),
        help_text=gettext_lazy(
          'The day the first new issue went on sale, as YYYY-MM-DD, '
          'or YYYY-MM for months. For months a day is repeated in '
          'every month: enter YYYY-MM when it changes, and add the '
          'days you know in the list. Without a publication date, '
          'the key date is made from this date.'))
    date_interval = forms.IntegerField(
        required=False, min_value=1, initial=1,
        label=gettext_lazy('Repeat every'))
    date_unit = forms.ChoiceField(
        required=False, initial=frequency.MONTHS, label='',
        choices=[(frequency.DAYS, gettext_lazy('days')),
                 (frequency.WEEKS, gettext_lazy('weeks')),
                 (frequency.MONTHS, gettext_lazy('months'))],
        widget=forms.Select(attrs={
          'aria-label': gettext_lazy('Unit of the interval')}),
        help_text=gettext_lazy('For weeks, tick the weekdays below.'))
    date_weekdays = forms.MultipleChoiceField(
        required=False, label=gettext_lazy('On weekdays'),
        choices=list(WEEKDAYS_ABBR.items()),
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy(
          'Only for weeks. With none ticked, the weekday of the '
          'first date is used. The on-sale dates keep their distance '
          'from these days.'))
    date_pattern = forms.CharField(
        required=False, max_length=100, initial='{month} {year}',
        label=gettext_lazy('Written as'),
        widget=forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
        help_text=gettext_lazy(
          'How the publication date is printed. {day}, {month} and '
          '{year} are replaced, the rest is kept: {month} {year}, '
          '{day} {month} {year}, {month} {day}, {year}. Without '
          '{day} the key date ends in 00, unless an on-sale date '
          'of the same month or year has the day.'))
    date_month_names = forms.CharField(
        required=False, max_length=400,
        label=gettext_lazy('Month names'),
        widget=forms.TextInput(attrs={'class': 'w-full lg:w-4/5'}),
        help_text=gettext_lazy(
          'The twelve month names as printed, January first, '
          'separated by commas.'))
    # The names that the page proposed, to know if the editor changed them.
    date_names_proposed = forms.CharField(
        required=False, widget=forms.HiddenInput)

    # The fields of the block of the dates, in their order.
    date_keys = ['dates_help', 'first_date', 'first_on_sale_date',
                 'on_sale_date_uncertain', 'date_interval', 'date_unit',
                 'date_weekdays', 'date_pattern', 'date_month_names',
                 'date_names_proposed']

    def _propose_month_names(self, language_code):
        """
        Propose the month names of a language, as the written form needs.

        Some languages have another name after a day. Posted names that
        the editor did not change follow the written form. The page also
        gets all the names of the language, for the key dates it writes.
        """
        self.fields['date_month_names'].widget.attrs[
          'data-month-names'] = gcddates.month_names_read(language_code)
        names = ('date_month_names', 'date_names_proposed')
        pattern = self['date_pattern'].value() or ''
        proposed = ', '.join(gcddates.month_names(
          language_code, gcddates.pattern_precision(pattern) == gcddates.DAY))
        unchanged = (self.is_bound and
                     self[names[0]].value() == self[names[1]].value())
        if unchanged:
            self.data = self.data.copy()
        for name in names:
            self.fields[name].initial = proposed
            if unchanged:
                self.data[name] = proposed

    def _shared_key_order(self):
        """Put the block of the dates before the shared fields."""
        return self.date_keys + super()._shared_key_order()

    def _init_creator_editors(self):
        """Lay the form out, with the list of the dates at the end."""
        # The unit of "Repeat every" is shown in the row of its number.
        super()._init_creator_editors(
          templates={'date_interval': 'oi/bits/date_interval_field.html',
                     'date_unit': None},
          last=[Formset('dates_formset',
                        template='oi/bits/issue_dates_preview.html')])

    def clean(self):
        """Check the block of the dates after the other fields."""
        self._ignore_empty_dates()
        cd = super().clean()
        return self._clean_dates(cd)

    def _ignore_empty_dates(self):
        """
        Leave out what the first dates of the block do not use.

        Without any first date this is the whole block; without a first
        publication date, how it is written. Its errors are dropped, and
        a field with an error goes back to its default.
        """
        published, on_sale = [
          self.cleaned_data.get(name) or name in self._errors
          for name in ('first_date', 'first_on_sale_date')]
        unused = []
        if not published:
            unused = (['date_pattern', 'date_month_names'] if on_sale
                      else self.date_keys)
        for name in unused:
            if self._errors.pop(name, None):
                self.cleaned_data[name] = self.fields[name].initial

    def _clean_dates(self, cd):
        """
        Check the block of the dates, when it has a first date.

        Each error goes to its field. The month names and the weekdays go
        back in cd as lists: the twelve names, the weekday numbers.
        """
        if not (cd.get('first_date') or cd.get('first_on_sale_date')):
            return cd
        for name in ('date_interval', 'date_unit'):
            if not cd.get(name):
                self.add_error(
                  name, forms.Field.default_error_messages['required'])
        cd['date_weekdays'] = [int(day) for day in cd['date_weekdays']]
        by_days = cd.get('date_unit') != frequency.MONTHS
        ticked = (cd['date_weekdays']
                  if cd.get('date_unit') == frequency.WEEKS else [])
        if cd.get('first_date'):
            pattern = cd['date_pattern']
            self._check_first_date(
              'first_date', gcddates.FIRST_YEAR,
              by_days or
              gcddates.pattern_precision(pattern) == gcddates.DAY, ticked)
            self._clean_written_form(cd)
            # The weekdays are those of the publication dates.
            ticked = []
        if cd.get('first_on_sale_date'):
            self._check_first_date(
              'first_on_sale_date', FIRST_ON_SALE_YEAR, by_days, ticked)
        if cd['number_of_issues'] > MAX_DATED_ISSUES:
            self.add_error('number_of_issues', _(
              'With dates, at most %d issues can be added at a time.')
                           % MAX_DATED_ISSUES)
        return cd

    def _clean_written_form(self, cd):
        """Check how the publication date is written: form and months."""
        pattern = cd['date_pattern']
        pattern_error = gcddates.pattern_error(pattern)
        if pattern_error:
            self.add_error('date_pattern', pattern_error)
        names = [name.strip() for name in cd['date_month_names'].split(',')]
        if len(names) == 12 and all(names):
            cd['date_month_names'] = names
        elif '{month}' not in pattern:
            cd['date_month_names'] = [''] * 12
        else:
            self.add_error('date_month_names', _(
              'Enter the twelve month names, separated by commas.'))

    def first_precision(self, name):
        """Return how much of a first date was typed: a month or a day."""
        return gcddates.typed_precision(self[name].value())

    def _check_first_date(self, name, first_year, day_used, ticked):
        """
        Check the years of a first date, and its day when it is used.

        With weekdays ticked, the day must be one of them.
        """
        day = self.cleaned_data[name]
        if day_used and self.first_precision(name) != gcddates.DAY:
            self.add_error(name, _('Enter the day too, as YYYY-MM-DD: '
                                   'the dates need it.'))
        elif ticked and day.weekday() not in ticked:
            self.add_error(name, _('The weekday of this date (%s) is not '
                                   'ticked in On weekdays.')
                           % WEEKDAYS_ABBR[day.weekday()])
        if not first_year <= day.year <= gcddates.LAST_YEAR:
            message = (
              _('The first publication date must be in the years %(first)d '
                'to %(last)d.') if name == 'first_date' else
              _('The first on-sale date must be in the years %(first)d '
                'to %(last)d.'))
            self.add_error(name, message % {'first': first_year,
                                            'last': gcddates.LAST_YEAR})


class WholeNumberIssueRevisionForm(BulkAddIssueRevisionForm):

    def __init__(self, *args, **kwargs):
        super(WholeNumberIssueRevisionForm, self).__init__(*args, **kwargs)
        ordering = ['after', 'number_of_issues', 'first_number',
                    'volume', 'display_volume_with_number', 'no_volume']
        ordering.extend(self._shared_key_order())
        new_fields = OrderedDict([(f, self.fields[f]) for f in ordering])
        self.fields = new_fields
        self._init_creator_editors()

    def clean(self):
        cd = super(WholeNumberIssueRevisionForm, self).clean()

        if cd['first_number'] is None and cd['after'] is not None:
            try:
                cd['first_number'] = int(cd['after'].number) + 1
            except ValueError:
                raise forms.ValidationError(
                    'When adding new issues following  an '
                    'existing issue, the issue after which you are adding the '
                    'new issues must have a whole number as the issue number')
        elif cd['first_number'] is None:
            cd['first_number'] = 1

        return cd


class PerVolumeIssueRevisionForm(BulkAddIssueRevisionForm):
    first_volume = forms.IntegerField(
        required=False,
        help_text='If blank, first volume is calculated from the issue '
                  'specified in the "Add issues after" field, or "1" if '
                  'inserting at the beginning. Only numeric volumes allowed.')

    issues_per_volume = forms.IntegerField(
        min_value=1, initial=12,
        help_text='Number of issues in each volume')

    def __init__(self, *args, **kwargs):
        super(PerVolumeIssueRevisionForm, self).__init__(*args, **kwargs)
        ordering = ['after', 'number_of_issues', 'first_number',
                    'first_volume', 'issues_per_volume']
        ordering.extend(self._shared_key_order())
        new_fields = OrderedDict([(f, self.fields[f]) for f in ordering])
        self.fields = new_fields
        self._init_creator_editors()

    def clean(self):
        cd = super(PerVolumeIssueRevisionForm, self).clean()

        if self._errors:
            raise forms.ValidationError(GENERIC_ERROR_MESSAGE)

        basics = (cd['first_number'], cd['first_volume'])
        if None in basics and cd['after'] is not None:
            if [x for x in basics if x is not None]:
                raise forms.ValidationError(
                    'When adding issues following an existing issue, both '
                    'of "first number" and "first volume" must be specified, '
                    'or both must be left blank.')

        if cd['first_number'] is None and cd['after'] is not None:
            try:
                cd['first_number'] = ((int(cd['after'].number) + 1) %
                                      cd['issues_per_volume'])
                if cd['first_number'] == 0:
                    cd['first_number'] = cd['issues_per_volume']
            except ValueError:
                raise forms.ValidationError(
                    'When adding issues following an existing issue, the '
                    'issue after which you are inserting the new issues must '
                    'have a whole number for the issue number (even if it '
                    'displays like "v1#1")')

            try:
                cd['first_volume'] = int(cd['after'].volume)
            except ValueError:
                raise forms.ValidationError(
                    'When adding issues following an existing issue, the '
                    'issue after which you are inserting the new issues '
                    'must have a whole number as volume.')
            if cd['first_number'] == 1:
                cd['first_volume'] += 1

        elif cd['after'] is None:
            if cd['first_number'] is None:
                cd['first_number'] = 1
            if cd['first_volume'] is None:
                cd['first_volume'] = 1

        return cd


class PerYearIssueRevisionForm(BulkAddIssueRevisionForm):
    first_number = forms.IntegerField(
        required=False,
        help_text='First issue number (the portion before the "/").  '
                  'If blank, starts with the number after the issue '
                  'specified in the "Add issues after" field, or "1" if '
                  'inserting issues at the beginning.')
    first_year = forms.IntegerField(
        required=False,
        help_text='If blank, first year is calculated from the issue '
                  'specified in the "Add issues after" field.  If '
                  'inserting at the beginning of the series, this field '
                  'is required')

    issues_per_year = forms.IntegerField(
        min_value=1, initial=12,
        help_text='Number of issues in each year')

    def __init__(self, *args, **kwargs):
        super(PerYearIssueRevisionForm, self).__init__(*args, **kwargs)
        ordering = ['after', 'number_of_issues',
                    'first_number', 'first_year', 'issues_per_year',
                    'volume', 'display_volume_with_number', 'no_volume']
        ordering.extend(self._shared_key_order())
        new_fields = OrderedDict([(f, self.fields[f]) for f in ordering])
        self.fields = new_fields
        self._init_creator_editors()

    def clean(self):
        cd = super(PerYearIssueRevisionForm, self).clean()

        if self._errors:
            raise forms.ValidationError(GENERIC_ERROR_MESSAGE)

        basics = (cd['first_number'], cd['first_year'])
        if None in basics and cd['after'] is not None:
            if [x for x in basics if x is not None]:
                raise forms.ValidationError(
                    'When adding issues following an existing issue, '
                    'both of "first number" and "first year" must be '
                    'specified, or both must be left blank.')

        if cd['after'] is None and cd['first_year'] is None:
            raise forms.ValidationError(
                'When inserting issues at the beginning '
                'of a series, the first year must be specified.')

        if cd['first_number'] is None and cd['after'] is not None:
            cd = self._parse_year_and_number(cd, cd['issues_per_year'])
        elif cd['first_number'] is None:
            cd['first_number'] = 1

        return cd

    def _parse_year_and_number(self, cd, issues_per):
        previous = cd['after'].number
        m = re.match(r'(?P<number>\d+)/(?P<year>\d+)', previous)
        if m is None:
            raise forms.ValidationError(
                'When adding based on the number of a previous issue, '
                'the issue must start with a number, then a forward slash, '
                'then a year, with no spaces: 1/1975')
        cd['first_number'] = ((int(m.group('number')) + 1) %
                              issues_per)
        if cd['first_number'] == 0:
            cd['first_number'] = issues_per

        cd['first_year'] = int(m.group('year'))
        if cd['first_number'] == 1:
            cd['first_year'] += 1
        return cd


class PerYearVolumeIssueRevisionForm(PerYearIssueRevisionForm):
    first_volume = forms.IntegerField(
        required=False,
        help_text='If blank, first volume is calculated from the issue '
                  'specified in the "Add issues after" field, or "1" if '
                  'inserting at the beginning. Only numeric volumes allowed.')

    issues_per_cycle = forms.IntegerField(
        min_value=1, initial=12,
        help_text='Number of issues in each year/volume')

    def __init__(self, *args, **kwargs):
        super(PerYearIssueRevisionForm, self).__init__(*args, **kwargs)
        ordering = ['after', 'number_of_issues',
                    'first_number', 'first_year', 'first_volume',
                    'issues_per_cycle', 'display_volume_with_number']
        ordering.extend(self._shared_key_order())
        new_fields = OrderedDict([(f, self.fields[f]) for f in ordering])
        self.fields = new_fields
        self._init_creator_editors()

    def clean(self):
        cd = super(PerYearIssueRevisionForm, self).clean()

        if self._errors:
            raise forms.ValidationError(GENERIC_ERROR_MESSAGE)

        basics = (cd['first_number'], cd['first_volume'], cd['first_year'])
        if None in basics and cd['after'] is not None:
            if [x for x in basics if x is not None]:
                raise forms.ValidationError(
                    'When adding issues following an existing issue, all '
                    'of "first number", "first volume" and "first year" must '
                    'be specified, or all must be left blank.')
        if cd['after'] is None and cd['first_year'] is None:
            raise forms.ValidationError(
                'When inserting issues at the beginning '
                'of a series, the first year must be specified.')

        if cd['first_number'] is None and cd['after'] is not None:
            cd = self._parse_year_and_number(cd, cd['issues_per_cycle'])
            try:
                cd['first_volume'] = int(cd['after'].volume)
            except ValueError:
                raise forms.ValidationError(
                    'When adding issues following an existing issue, '
                    'the issue after which you are inserting '
                    'the new issues must have a whole number as volume.')
            if cd['first_number'] == 1:
                cd['first_volume'] += 1

        elif cd['after'] is None:
            if cd['first_number'] is None:
                cd['first_number'] = 1
            if cd['first_volume'] is None:
                cd['first_volume'] = 1

        return cd


class DateTextInput(forms.TextInput):
    """
    A box for a date in a row of the list of the dates of new issues.

    The same HTML as that of TextInput, written without its template: a
    list of 400 issues has 1200 of these boxes.
    """

    def render(self, name, value, attrs=None, renderer=None):
        """Return the HTML of the box."""
        widget = self.get_context(name, value, attrs)['widget']
        text = ('' if widget['value'] is None else
                format_html(' value="{}"', widget['value']))
        return format_html('<input type="{}" name="{}"{}{}>', widget['type'],
                           widget['name'], text, flatatt(widget['attrs']))


class IssueDateRowForm(forms.Form):
    """
    A row of the list of the dates of new issues.

    The day comes from the rule of the add form; the dates of its issue
    can be corrected; "No issue" leaves the day out.

    The other hidden fields let a posted list be shown again without the
    rule: the volume and number of the issue of the row, and the dates as
    the rule wrote them, which tell a date corrected by hand. Those are one
    field, as a long list is near the number of fields a post can have. It
    ends with marks. The name of a date: typed by hand, though the rule now
    writes the same; it stays when the rule changes again. "filled": the
    page wrote the key date from the other two dates (rowKeyDate() in
    static/js/oi/issuerevision_form_utils.js).
    """

    # The dates of an issue, in the order of the list.
    DATES = ('publication_date', 'key_date', 'on_sale_date')

    # From 640 to 1023 pixels the two dates of ten characters are no wider
    # than their text needs, so that the publication date can be read too.
    TEN_CHARACTERS = 'sm:w-36 lg:w-auto'

    # What the page says of a date of the rule that the editor emptied.
    EMPTIED = {'publication_date': gettext_lazy('No publication date'),
               'key_date': gettext_lazy('No keydate'),
               'on_sale_date': gettext_lazy('No on-sale date')}

    day = forms.CharField(widget=forms.HiddenInput)
    volume = forms.CharField(required=False, widget=forms.HiddenInput)
    number = forms.CharField(required=False, widget=forms.HiddenInput)
    by_rule = forms.CharField(required=False, widget=forms.HiddenInput)
    publication_date = forms.CharField(
        max_length=255, required=False,
        label=gettext_lazy('Publication date'),
        widget=DateTextInput(attrs={'class': 'w-full sm:min-w-44'}))
    key_date = forms.CharField(
        required=False, label=gettext_lazy('Keydate'),
        widget=DateTextInput(attrs={'class': TEN_CHARACTERS}))
    on_sale_date = OnSaleDateField(
        required=False, input_formats=FIRST_DATE_FORMATS + ['%Y'],
        label=gettext_lazy('On-sale date'),
        widget=DateTextInput(attrs={'class': TEN_CHARACTERS}))
    skip = forms.BooleanField(required=False)

    @classmethod
    def joined(cls, by_rule, corrected):
        """
        Return the dates as the rule writes them as one text.

        After them stand the names of the dates in corrected that are the
        same as in by_rule.
        """
        same = [name for name in cls.DATES
                if corrected.get(name) == by_rule[name]]
        return '|'.join([by_rule[name] for name in cls.DATES] +
                        [' '.join(same)])

    @classmethod
    def split(cls, by_rule):
        """Return the dates in a text that joined() made, as a dict."""
        # Only the publication date, the first one, can have the sign.
        return dict(zip(cls.DATES, (by_rule or '').rsplit(
          '|', len(cls.DATES))))

    def dates_by_rule(self):
        """Return the dates as the rule wrote them, as a dict."""
        return self.split(self['by_rule'].value())

    def corrected(self):
        """Return a dict of the dates that were corrected by hand."""
        by_rule = self.dates_by_rule()
        marks = (self['by_rule'].value() or '').split('|')[-1].split()
        dates = {name: self[name].value() for name in self.DATES
                 if name in marks or self[name].value() != by_rule.get(name)}
        if 'filled' in marks:
            dates.pop('key_date', None)
        return dates

    @classmethod
    def shown(cls, data, prefix):
        """
        Return what a row of the list says besides the dates typed in it.

        Read from data, what was posted or a new list would have, for the
        row with this prefix: to compare two lists needs no form of a row.
        Two lists with the same rows save the same issues and dates. The
        tick is not in it: a new list takes the ticks of the posted one, and
        a changed tick changes the numbers.
        """
        day, volume, number, by_rule = [
          data.get('%s-%s' % (prefix, name))
          for name in ('day', 'volume', 'number', 'by_rule')]
        return day, volume, number, cls.split(by_rule)

    def date_fields(self):
        """Return the fields of the dates, one for each column."""
        return [self[name] for name in self.DATES]

    def clean_key_date(self):
        """Check the key date as the form of an issue does."""
        return _clean_key_date(self.cleaned_data)

    def clean_on_sale_date(self):
        """Return the on-sale date as typed: a day, a month or a year."""
        day = self.cleaned_data['on_sale_date']
        if day is None:
            return ''
        return gcddates.partial_date(
          day, gcddates.typed_precision(self['on_sale_date'].value()))

    def clean(self):
        """
        Refuse dates without a key date, as the form of an issue does.
        The texts of a row ticked "No issue" are not saved, so they are
        not checked.
        """
        cd = super().clean()
        if cd.get('skip'):
            for name in self.DATES:
                self._errors.pop(name, None)
        else:
            _check_key_date_present(self, cd.get('on_sale_date'))
        return cd


IssueDateRowFormSet = forms.formset_factory(IssueDateRowForm, extra=0)
