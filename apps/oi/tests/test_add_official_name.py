# -*- coding: utf-8 -*-
"""Tests of the "Is official name" box on the forms that add a record.

A character, group, creator or feature needs exactly one official name
(wiki Creator_Names: "one and only one name must be selected as the
official name"; Character_Appearances: "All character records have a
primary name, marked as "official name""). The forms are sent as the
add page renders them, with only the values a user types or picks.
"""

from html.parser import HTMLParser

import pytest

from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import FeatureType
from apps.oi.models import (CharacterNameDetailRevision, CharacterRevision,
                            CreatorNameDetailRevision,
                            FeatureNameDetailRevision,
                            GroupNameDetailRevision)
from apps.stddata.models import Script

MESSAGE = "Exactly one name needs to be marked with 'Is official name'."


class _RenderedForm(HTMLParser):
    """Collects what a browser sends for the POST form of a page.

    Text, hidden and number inputs send their value, a checkbox only when
    it is checked, a select its selected option (or its first option),
    a textarea its text. Buttons are left out: the test names the one it
    presses.
    """

    def __init__(self):
        """Starts outside any form, with nothing collected."""
        super().__init__()
        self.data = {}
        self.in_form = False
        self.select = None
        self.first_option = None
        self.textarea = None

    def handle_starttag(self, tag, attrs):
        """Keeps the value of each field of the POST form."""
        attrs = dict(attrs)
        if tag == 'form' and attrs.get('method', '').upper() == 'POST':
            self.in_form = True
        if not self.in_form or 'name' not in attrs and tag != 'option':
            return
        if tag == 'input':
            kind = attrs.get('type', 'text')
            if kind in ('submit', 'button', 'file'):
                return
            if kind in ('checkbox', 'radio'):
                if 'checked' in attrs:
                    self.data[attrs['name']] = attrs.get('value', 'on')
                return
            self.data[attrs['name']] = attrs.get('value') or ''
        elif tag == 'select':
            self.select = attrs['name']
            self.first_option = None
        elif tag == 'option' and self.select:
            value = attrs.get('value', '')
            if self.first_option is None:
                self.first_option = value
            if 'selected' in attrs:
                self.data[self.select] = value
        elif tag == 'textarea':
            self.textarea = attrs['name']
            self.data[self.textarea] = ''

    def handle_data(self, data):
        """Keeps the text of a textarea."""
        if self.textarea:
            self.data[self.textarea] += data

    def handle_endtag(self, tag):
        """Closes a select, a textarea or the form."""
        if tag == 'select' and self.select:
            if self.select not in self.data and self.first_option:
                self.data[self.select] = self.first_option
            self.select = None
        elif tag == 'textarea':
            self.textarea = None
        elif tag == 'form':
            self.in_form = False


def rendered_form(response):
    """Return what a browser sends for the POST form of the response."""
    parser = _RenderedForm()
    parser.feed(response.content.decode())
    return parser.data


def name_field(data, row, field):
    """Return the html name of a field of a row of the names formset."""
    suffix = '-%d-%s' % (row, field)
    names = [name for name in data
             if name.endswith(suffix) and 'external_link' not in name]
    assert len(names) == 1, names
    return names[0]


def official_box(response, row):
    """Return the html name of the "Is official name" box of a row."""
    names = [name for name in rendered_names(response)
             if name.endswith('-%d-is_official_name' % row)]
    assert len(names) == 1, names
    return names[0]


class _FieldNames(HTMLParser):
    """Collects the names of all inputs of a page, checked or not."""

    def __init__(self):
        """Starts with no names."""
        super().__init__()
        self.names = []

    def handle_starttag(self, tag, attrs):
        """Keeps the name of each input."""
        attrs = dict(attrs)
        if tag == 'input' and 'name' in attrs:
            self.names.append(attrs['name'])


def rendered_names(response):
    """Return the names of all inputs of the page of the response."""
    parser = _FieldNames()
    parser.feed(response.content.decode())
    return parser.names


@pytest.fixture
def adder(client, any_indexer):
    """A logged-in user who may add records.

    The Latin script, the default of a creator name, and a feature type
    exist, as on the site, so the selects of the add pages offer them.
    """
    Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    FeatureType.objects.get_or_create(id=1, defaults={'name': 'feature'})
    any_indexer.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_reserve'))
    client.force_login(any_indexer)
    return any_indexer


def form_errors(response):
    """Return the errors of the forms of a page that was shown again."""
    if response.context is None:
        return 'no page'
    errors = []
    for key in ('form', 'character_names_formset', 'group_names_formset',
                'feature_names_formset', 'creator_names_formset',
                'birth_date_form', 'death_date_form',
                'external_link_formset'):
        if key in response.context:
            form = response.context[key]
            errors.append((key, form.errors))
            if hasattr(form, 'non_form_errors'):
                errors.append((key, form.non_form_errors()))
    return errors


def typed_values(data, any_language, **fields):
    """Fill what a user types: one name, its sort name, the language."""
    data[name_field(data, 0, 'name')] = 'Some Name'
    sort_name = [name for name in data if name.endswith('-0-sort_name')]
    for name in sort_name:
        data[name] = 'Name, Some'
    data['language'] = str(any_language.id)
    data.update(fields)
    data['add'] = 'Submit'
    return data


ADD_PAGES = [
  ('add_character', CharacterNameDetailRevision, {}),
  ('add_group', GroupNameDetailRevision, {}),
  ('add_feature', FeatureNameDetailRevision, {'feature_type': '1'}),
  ('add_creator', CreatorNameDetailRevision, {}),
]


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_one_name_as_rendered_is_saved(client, adder, any_language, page,
                                       name_model, fields):
    """One typed name, the form otherwise as rendered, adds the record."""
    data = typed_values(rendered_form(client.get(reverse(page))),
                        any_language, **fields)

    response = client.post(reverse(page), data)

    assert response.status_code == 302, form_errors(response)
    saved = name_model.objects.get(name='Some Name')
    assert saved.is_official_name


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_first_name_box_is_unticked_on_add(client, adder, page,
                                           name_model, fields):
    """The add page shows the box of the first name unticked.

    Issue #1295: the box of the first name, ticked on the add page, can
    be wrong when several names are added; a single name is set to
    official on save instead.
    """
    response = client.get(reverse(page))

    assert official_box(response, 0) not in rendered_form(response)


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_one_unticked_name_is_saved_as_official(client, adder,
                                                any_language, page,
                                                name_model, fields):
    """One name with its box unticked is saved as the official name.

    Issue #1295: "if only one name is added, it should be set to
    official on save".
    """
    response = client.get(reverse(page))
    data = typed_values(rendered_form(response), any_language, **fields)
    data.pop(official_box(response, 0), None)

    response = client.post(reverse(page), data)

    assert response.status_code == 302, form_errors(response)
    assert name_model.objects.get(name='Some Name').is_official_name


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_unticked_name_shows_a_clear_message(client, adder, any_language,
                                             page, name_model, fields):
    """Two names with their boxes unticked are refused with the box's
    label: with several names the user picks the official one."""
    response = client.get(reverse(page))
    data = typed_values(rendered_form(response), any_language, **fields)
    data.pop(official_box(response, 0), None)
    add_another(data, names_prefix(response),
                **first_row_choices(response, name='Other Name',
                                    sort_name='Name, Other'))

    response = client.post(reverse(page), data)

    assert response.status_code == 200
    assert MESSAGE in response.content.decode().replace('&#x27;', "'")
    assert not name_model.objects.filter(name='Some Name').exists()


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_two_names_as_rendered_are_refused(client, adder, any_language,
                                           page, name_model, fields):
    """Two names sent as the add page shows them, no box touched, are
    refused: the user picks which one is official.

    Issue #1295: setting the first added name as official "can be wrong
    if several are added". No name is saved, not even the first one.
    """
    response = client.get(reverse(page))
    data = typed_values(rendered_form(response), any_language, **fields)
    add_another(data, names_prefix(response),
                **first_row_choices(response, name='Other Name',
                                    sort_name='Name, Other'))

    response = client.post(reverse(page), data)

    assert response.status_code == 200, (
      name_model.objects.filter(is_official_name=True)
      .values_list('name', flat=True))
    assert MESSAGE in response.content.decode().replace('&#x27;', "'")
    assert not name_model.objects.exists()


def add_another(data, prefix, **values):
    """Add a name row as 'Add Another' does: empty, box unticked."""
    total = '%s-TOTAL_FORMS' % prefix
    row = int(data[total])
    data[total] = str(row + 1)
    for field in ('name', 'sort_name', 'id', 'character'):
        data['%s-%d-%s' % (prefix, row, field)] = ''
    for field, value in values.items():
        data['%s-%d-%s' % (prefix, row, field)] = value


@pytest.mark.django_db
def test_empty_added_row_is_left_out(client, adder, any_language):
    """A name row added and left empty does not stop the save."""
    response = client.get(reverse('add_character'))
    data = typed_values(rendered_form(response), any_language)
    add_another(data, 'character_name_revisions')

    response = client.post(reverse('add_character'), data)

    assert response.status_code == 302, form_errors(response)
    assert CharacterNameDetailRevision.objects.get(
      name='Some Name').is_official_name


@pytest.mark.django_db
def test_two_ticked_names_are_refused(client, adder, any_language):
    """A second name ticked next to the first one is refused."""
    response = client.get(reverse('add_character'))
    data = typed_values(rendered_form(response), any_language)
    data[official_box(response, 0)] = 'on'
    add_another(data, 'character_name_revisions', name='Other Name',
                sort_name='Name, Other', is_official_name='on')

    response = client.post(reverse('add_character'), data)

    assert response.status_code == 200
    assert MESSAGE in response.content.decode().replace('&#x27;', "'")
    assert not CharacterNameDetailRevision.objects.exists()


@pytest.mark.django_db
def test_only_the_official_name_is_ticked_on_edit(client, adder,
                                                  any_language):
    """After a retract only the official name is ticked.

    The wiki (Character_Table) says a new character can be submitted,
    then retracted to add more names. Here the official name is the
    second of two; the first row and the empty row for one more name
    stay unticked.
    """
    response = client.get(reverse('add_character'))
    data = typed_values(rendered_form(response), any_language)
    prefix = 'character_name_revisions'
    data['%s-0-name' % prefix] = 'A Name'
    data['%s-0-sort_name' % prefix] = 'A Name'
    data.pop(official_box(response, 0), None)
    add_another(data, prefix, name='Some Name', sort_name='Name, Some',
                is_official_name='on')
    client.post(reverse('add_character'), data)
    revision = CharacterRevision.objects.get(
      character_name_revisions__name='Some Name')
    client.post(reverse('retract', kwargs={'id': revision.changeset_id}),
                {'comments': ''})

    response = client.get(reverse('edit_revision', kwargs={
      'model_name': 'character', 'id': revision.id}))

    data = rendered_form(response)
    ticked = [name[:-len('is_official_name')] for name in data
              if name.endswith('-is_official_name')]
    assert [data[row + 'name'] for row in ticked] == ['Some Name']
    assert official_box(response, 2) not in data


def names_prefix(response):
    """Return the prefix of the names formset of an add page."""
    return official_box(response, 0)[:-len('-0-is_official_name')]


def first_row_choices(response, **values):
    """Return the values of a row added with 'Add Another'.

    The added row takes the choices of the first row as rendered (name
    type, script), then the given values.
    """
    data = rendered_form(response)
    first = '%s-0-' % names_prefix(response)
    choices = {name[len(first):]: value for name, value in data.items()
               if name.startswith(first)}
    for field in ('id', 'DELETE', 'is_official_name', 'name', 'sort_name'):
        choices.pop(field, None)
    choices.update(values)
    return choices


def name_in_second_row(response, any_language, fields):
    """Return the POST of a name typed in a row added with 'Add Another'.

    The first row stays empty, as rendered. The added row has the
    choices of the first row, the typed name and its box ticked.
    """
    data = rendered_form(response)
    data['language'] = str(any_language.id)
    data.update(fields)
    data['add'] = 'Submit'
    add_another(data, names_prefix(response),
                **first_row_choices(response, name='Some Name',
                                    sort_name='Name, Some',
                                    is_official_name='on'))
    return data


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_second_ticked_name_is_the_official_one(client, adder,
                                                any_language, page,
                                                name_model, fields):
    """Of two names, the one the user ticks is the official name.

    Issue #1295: setting the first added name as official "can be wrong
    if several are added". The form is sent as rendered, with a second
    name added and its box ticked.
    """
    response = client.get(reverse(page))
    data = typed_values(rendered_form(response), any_language, **fields)
    add_another(data, names_prefix(response),
                **first_row_choices(response, name='Other Name',
                                    sort_name='Name, Other',
                                    is_official_name='on'))

    response = client.post(reverse(page), data)

    assert response.status_code == 302, form_errors(response)
    assert name_model.objects.get(name='Other Name').is_official_name
    assert not name_model.objects.get(name='Some Name').is_official_name


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_name_in_added_row_is_saved(client, adder, any_language, page,
                                    name_model, fields):
    """A name typed only in an added row adds the record.

    The empty first row, as the page shows it, is left out.
    """
    response = client.get(reverse(page))
    data = name_in_second_row(response, any_language, fields)

    response = client.post(reverse(page), data)

    assert response.status_code == 302, form_errors(response)
    saved = name_model.objects.get(name='Some Name')
    assert saved.is_official_name
    assert name_model.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_empty_ticked_row_alone_is_refused(client, adder, any_language,
                                           page, name_model, fields):
    """The first row left empty as rendered, with no other name, is
    refused with the box's label, as on beta an empty row is."""
    response = client.get(reverse(page))
    data = rendered_form(response)
    data['language'] = str(any_language.id)
    data.update(fields)
    data['add'] = 'Submit'

    response = client.post(reverse(page), data)

    assert response.status_code == 200
    assert MESSAGE in response.content.decode().replace('&#x27;', "'")
    assert not name_model.objects.exists()


NAMES_FORMSETS = ('character_names_formset', 'group_names_formset',
                  'feature_names_formset', 'creator_names_formset')


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_ticked_empty_added_row_is_refused(client, adder, any_language,
                                           page, name_model, fields):
    """A row added with 'Add Another', its box ticked and no name typed,
    is refused, as on beta: only the first row of a new record is left
    out when it is empty, so the added row asks for its name."""
    response = client.get(reverse(page))
    data = typed_values(rendered_form(response), any_language, **fields)
    add_another(data, names_prefix(response), is_official_name='on')

    response = client.post(reverse(page), data)

    assert response.status_code == 200
    assert not name_model.objects.exists()
    formset = [response.context[key] for key in NAMES_FORMSETS
               if key in response.context][0]
    assert 'name' in formset.forms[1].errors


@pytest.mark.django_db
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_one_name_left_after_a_removal_is_saved_as_official(
  client, adder, any_language, page, name_model, fields):
    """Two names typed, one removed: the other name is the only one
    added, so it is saved as official (issue #1295), its box unticked.
    """
    response = client.get(reverse(page))
    data = typed_values(rendered_form(response), any_language, **fields)
    data.pop(official_box(response, 0), None)
    remove = [name for name in rendered_names(response)
              if name == '%s-0-DELETE' % names_prefix(response)]
    assert len(remove) == 1, remove
    data[remove[0]] = 'on'
    add_another(data, names_prefix(response),
                **first_row_choices(response, name='Other Name',
                                    sort_name='Name, Other'))

    response = client.post(reverse(page), data)

    assert response.status_code == 302, form_errors(response)
    assert name_model.objects.get(name='Other Name').is_official_name
    assert not name_model.objects.filter(name='Some Name').exists()


@pytest.mark.django_db
@pytest.mark.parametrize('removed', [False, True])
@pytest.mark.parametrize('page, name_model, fields', ADD_PAGES)
def test_only_name_left_on_edit_is_saved_as_official(
  client, adder, any_language, page, name_model, fields, removed):
    """The edit page saves its only name as official, the box unticked.

    The names of characters, groups, creators and features have the same
    form on the add page and on the edit page. A new record is retracted
    and edited, either with its single name, or with two names of which
    the official one is removed.
    """
    response = client.get(reverse(page))
    data = typed_values(rendered_form(response), any_language, **fields)
    data[official_box(response, 0)] = 'on'
    if removed:
        add_another(data, names_prefix(response),
                    **first_row_choices(response, name='Other Name',
                                        sort_name='Name, Other'))
    client.post(reverse(page), data)
    changeset = name_model.objects.get(name='Some Name').changeset
    client.post(reverse('retract', kwargs={'id': changeset.id}),
                {'comments': ''})
    kwargs = {'model_name': page[len('add_'):],
              'id': changeset.inline_revision().id}
    response = client.get(reverse('edit_revision', kwargs=kwargs))
    data = rendered_form(response)
    row = next(number for number in (0, 1)
               if data.get(name_field(data, number, 'name')) == 'Some Name')
    data.pop(official_box(response, row))
    if removed:
        data['%s-%d-DELETE' % (names_prefix(response), row)] = 'on'
    data['save'] = 'Save'

    response = client.post(reverse('process_revision', kwargs=kwargs), data)

    assert response.status_code == 302, form_errors(response)
    assert list(name_model.objects.values_list(
      'name', 'is_official_name')) == [
        ('Other Name' if removed else 'Some Name', True)]
