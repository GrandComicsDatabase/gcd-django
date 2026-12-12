"""The language boxes of the group membership form and their pickers.

The pages "Add Group Membership" (from a character) and "Add Group
Member" (from a group) have two pickers, the character and the group,
that list the names holding the typed text in all languages. A language
box above each picker narrows its list to one language; left empty, the
list stays as it was. The boxes only narrow the lists and are not saved.
"""
import json
from html.parser import HTMLParser

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail, Group,
                             GroupMembership, GroupMembershipType,
                             GroupNameDetail, StoryCharacter)
from apps.oi.forms.character import get_group_membership_revision_form
from apps.oi.models import GroupMembershipRevision
from apps.stddata.models import Language

HERO = 'Test Hero'
TEAM = 'Test Team'
LANGUAGES = [('en', 'English'), ('de', 'German'), ('it', 'Italian'),
             ('fi', 'Finnish')]

pytestmark = pytest.mark.django_db


@pytest.fixture
def languages(db):
    """English, German, Italian and Finnish, by their codes."""
    return {code: Language.objects.get_or_create(
              code=code, defaults={'name': name})[0]
            for code, name in LANGUAGES}


@pytest.fixture
def heroes(languages):
    """Characters of one name in English, German and Italian.

    A deleted Finnish character of the same name is made too: Finnish is
    not a language of characters.
    """
    found = [Character.objects.create(
               name=HERO, sort_name=HERO, disambiguation=str(number),
               description='', notes='', year_first_published=1960 + number,
               language=languages[code])
             for number, code in enumerate(['en', 'de', 'it', 'en'])]
    Character.objects.create(
      name=HERO, sort_name=HERO, disambiguation='gone', description='',
      notes='', year_first_published=1990, language=languages['fi'],
      deleted=True)
    return found


@pytest.fixture
def teams(languages):
    """Groups of one name in English, Italian and Finnish.

    A deleted German group of the same name is made too: German is not a
    language of groups.
    """
    found = [Group.objects.create(
               name=TEAM, sort_name=TEAM, disambiguation=str(number),
               description='', notes='', year_first_published=1960 + number,
               language=languages[code])
             for number, code in enumerate(['en', 'it', 'fi', 'it'])]
    Group.objects.create(
      name=TEAM, sort_name=TEAM, disambiguation='gone', description='',
      notes='', year_first_published=1990, language=languages['de'],
      deleted=True)
    return found


@pytest.fixture
def membership_type(db):
    """A type of membership of a character in a group."""
    return GroupMembershipType.objects.create(type='Test Member',
                                              reverse_type='Test Members')


@pytest.fixture
def reserving_indexer(any_indexer):
    """The indexer, allowed to reserve, so the add pages open."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    return any_indexer


class FormControls(HTMLParser):
    """Collect the controls of the editing form of a page, in page order.

    Each control is a dict with its tag, name, type, value, the options of
    a select as (value, selected) pairs, and if a checkbox is checked.
    """

    def __init__(self, action):
        """Start with no controls, outside the form sent to action."""
        super().__init__()
        self.action = action
        self.controls = []
        self.in_form = False
        self.select = None
        self.textarea = None

    def handle_starttag(self, tag, attrs):
        """Note a control, an option of a select, or the form's start."""
        attrs = dict(attrs)
        if tag == 'form' and attrs.get('action') == self.action:
            self.in_form = True
        if not self.in_form:
            return
        if tag == 'input':
            self.controls.append({
              'tag': tag, 'name': attrs.get('name'),
              'type': attrs.get('type', 'text'),
              'value': attrs.get('value', ''),
              'checked': 'checked' in attrs})
        elif tag == 'select':
            self.select = {'tag': tag, 'name': attrs.get('name'),
                           'options': []}
            self.controls.append(self.select)
        elif tag == 'option' and self.select is not None:
            self.select['options'].append((attrs.get('value', ''),
                                           'selected' in attrs))
        elif tag == 'textarea':
            self.textarea = {'tag': tag, 'name': attrs.get('name'),
                             'value': ''}
            self.controls.append(self.textarea)

    def handle_data(self, data):
        """Keep the text of a textarea as its value."""
        if self.textarea is not None:
            self.textarea['value'] += data

    def handle_endtag(self, tag):
        """Close a select, a textarea or the form."""
        if tag == 'select':
            self.select = None
        elif tag == 'textarea':
            self.textarea = None
        elif tag == 'form':
            self.in_form = False


def _controls(response, url):
    """Return the controls of the page's form sent to url, in page order."""
    parser = FormControls(url)
    parser.feed(response.content.decode())
    return parser.controls


def _names(controls):
    """Return the names of the controls, in page order."""
    return [control['name'] for control in controls]


def _by_name(controls, name):
    """Return the control of the given name."""
    return [control for control in controls if control['name'] == name][0]


def _sent_data(controls):
    """Return what a browser sends for the form as the page renders it.

    A select sends its selected option, else its first; a checkbox only
    when checked; buttons are not sent.
    """
    data = {}
    for control in controls:
        if not control['name']:
            continue
        if control['tag'] == 'select':
            chosen = [value for value, selected in control['options']
                      if selected]
            values = chosen or [value for value, selected
                                in control['options']][:1]
            if values:
                data[control['name']] = values[0]
        elif control['tag'] == 'textarea':
            data[control['name']] = control['value']
        elif control['type'] in ('submit', 'button', 'image', 'reset'):
            continue
        elif control['type'] in ('checkbox', 'radio'):
            if control['checked']:
                data[control['name']] = control['value'] or 'on'
        else:
            data[control['name']] = control['value']
    return data


def _forwarded(field):
    """Return the (source, destination) of the fields a picker forwards.

    A field forwarded under its own name is given as (name, name).
    """
    return [(item, item) if isinstance(item, str) else (item.src, item.dst)
            for item in field.widget.forward]


def _destination(form, box, picker):
    """Return the key under which the picker receives the language box."""
    forwarded = dict(_forwarded(form.fields[picker]))
    assert box in forwarded, (picker, _forwarded(form.fields[picker]))
    return forwarded[box]


def _list(client, url_name, name, forwarded):
    """Return the ids that a picker lists for the name, in all pages."""
    found, page, more = [], 1, True
    while more:
        data = client.get(reverse(url_name),
                          {'q': name, 'page': page,
                           'forward': json.dumps(forwarded)}).json()
        found += [int(result['id']) for result in data['results']]
        more = data['pagination']['more']
        page += 1
    return found


def _ids(objects, codes):
    """Return the sorted ids of the objects of the given languages."""
    return sorted(item.id for item in objects
                  if item.language.code in codes)


@pytest.mark.parametrize(('box', 'picker', 'label', 'codes'), (
    ('character_language', 'character', 'Character language',
     ['en', 'de', 'it']),
    ('group_language', 'group', 'Group language', ['en', 'fi', 'it']),
))
def test_box_offers_the_languages_of_its_records(heroes, teams, box,
                                                 picker, label, codes):
    """Each box offers all languages first, then those of its records.

    The character box offers the languages that have a character, the
    group box those that have a group; deleted records do not count. The
    box sits right above its picker, is not required and has its label.
    """
    form = get_group_membership_revision_form()()

    assert box in form.fields, list(form.fields)
    field = form.fields[box]
    names = {code: name for code, name in LANGUAGES}
    assert [(str(value), label_) for value, label_ in field.choices] == \
        [('', 'All languages')] + [(code, names[code]) for code in codes]
    assert not field.required
    assert field.label == label
    assert list(form.fields).index(box) == \
        list(form.fields).index(picker) - 1


@pytest.mark.parametrize(('box', 'picker'), (
    ('character_language', 'character'),
    ('group_language', 'group'),
))
def test_box_is_forwarded_to_its_picker(heroes, teams, box, picker):
    """Each picker receives its box as 'language', and the old key too."""
    form = get_group_membership_revision_form()()

    assert (box, 'language') in _forwarded(form.fields[picker])
    assert ('language_code', 'language_code') in \
        _forwarded(form.fields[picker])


@pytest.mark.parametrize(('box', 'picker', 'url_name', 'name', 'code'), (
    ('character_language', 'character', 'character_autocomplete', HERO,
     'it'),
    ('group_language', 'group', 'group_autocomplete', TEAM, 'it'),
))
def test_chosen_language_lists_only_its_records(client, reserving_indexer,
                                                heroes, teams, box, picker,
                                                url_name, name, code):
    """With Italian chosen in a box, its picker lists only Italian ones.

    The key is the one the form's picker forwards the box under; the
    language of the page's record is forwarded as on the page.
    """
    client.force_login(reserving_indexer)
    records = heroes if picker == 'character' else teams
    form = get_group_membership_revision_form()()
    key = _destination(form, box, picker)

    found = _list(client, url_name, name,
                  {'language_code': 'en', key: code})

    assert sorted(found) == _ids(records, [code])


@pytest.mark.parametrize(('box', 'picker', 'url_name', 'name', 'codes'), (
    ('character_language', 'character', 'character_autocomplete', HERO,
     ['en', 'de', 'it']),
    ('group_language', 'group', 'group_autocomplete', TEAM,
     ['en', 'fi', 'it']),
))
def test_empty_box_lists_all_languages(client, reserving_indexer, heroes,
                                       teams, box, picker, url_name, name,
                                       codes):
    """With a box left empty, its picker lists all languages, as before."""
    client.force_login(reserving_indexer)
    records = heroes if picker == 'character' else teams

    found = _list(client, url_name, name,
                  {'language_code': 'en', 'language': ''})

    assert sorted(found) == _ids(records, codes)


def _add_page(page, heroes, teams):
    """Return the url of an add page, opened from the English record."""
    if page == 'add_group_membership':
        return reverse(page, kwargs={'character_id': heroes[0].id})
    return reverse(page, kwargs={'group_id': teams[0].id})


@pytest.mark.parametrize('page', ('add_group_membership',
                                  'add_group_member'))
def test_add_page_shows_the_boxes_above_the_pickers(client,
                                                    reserving_indexer,
                                                    heroes, teams, page):
    """The add page shows each box right above its picker, none chosen."""
    client.force_login(reserving_indexer)

    url = _add_page(page, heroes, teams)

    response = client.get(url)

    assert response.status_code == 200
    controls = _controls(response, url)
    names = _names(controls)
    assert {'character', 'group', 'membership_type'} <= set(names), names
    for box, picker in (('character_language', 'character'),
                        ('group_language', 'group')):
        assert box in names, names
        assert names.index(box) == names.index(picker) - 1, names
        options = _by_name(controls, box)['options']
        assert options[0][0] == ''
        assert [value for value, selected in options if selected] in \
            ([], [''])


@pytest.mark.parametrize('page', ('add_group_membership',
                                  'add_group_member'))
def test_add_page_sent_with_boxes_set_saves_the_membership(
      client, reserving_indexer, heroes, teams, membership_type, page):
    """The add page, sent with both boxes set, adds the membership.

    The form is sent as the page renders it, with an Italian character
    and an Italian group chosen and Italian in both boxes. The
    membership is saved as before; the boxes are not part of it.
    """
    client.force_login(reserving_indexer)
    url = _add_page(page, heroes, teams)
    controls = _controls(client.get(url), url)
    names = _names(controls)
    assert {'character', 'group', 'membership_type'} <= set(names), names
    assert 'character_language' in names, names
    assert 'group_language' in names, names
    for box in ('character_language', 'group_language'):
        assert 'it' in [value for value, selected
                        in _by_name(controls, box)['options']]
    data = _sent_data(controls)
    data.update({'character_language': 'it', 'group_language': 'it',
                 'character': str(heroes[2].id),
                 'group': str(teams[1].id),
                 'membership_type': str(membership_type.id),
                 'comments': 'Test comment', 'add': ''})

    response = client.post(url, data)

    assert response.status_code == 302, response.content.decode()[:2000]
    revision = GroupMembershipRevision.objects.get(character=heroes[2],
                                                   group=teams[1])
    assert revision.membership_type == membership_type
    assert revision.year_joined is None
    assert revision.notes == ''


def test_form_with_boxes_set_is_valid(heroes, teams, membership_type):
    """A membership sent with both boxes set is valid as before."""
    form_class = get_group_membership_revision_form()
    form = form_class(data={
      'language_code': 'it',
      'character_language': 'it', 'group_language': 'fi',
      'character': heroes[2].id, 'group': teams[2].id,
      'membership_type': membership_type.id, 'notes': '',
      'comments': ''})

    assert 'character_language' in form.fields, list(form.fields)
    assert 'group_language' in form.fields, list(form.fields)
    assert form.is_valid(), form.errors
    assert form.cleaned_data['character_language'] is not None
    assert form.cleaned_data['group_language'] is not None
    revision = form.save(commit=False)
    assert revision.character == heroes[2]
    assert revision.group == teams[2]


def test_locked_edit_form_has_no_boxes(any_added_story,
                                       any_editing_changeset, heroes,
                                       teams, membership_type):
    """The edit form of a membership with appearances has no boxes.

    Before an appearance of the character with the group exists, the
    edit form has both boxes. Once one exists, the character and the
    group cannot be changed, and the boxes are not shown.
    """
    membership = GroupMembership.objects.create(
      character=heroes[0], group=teams[0],
      membership_type=membership_type, notes='')
    revision = GroupMembershipRevision.objects.create(
      changeset=any_editing_changeset, group_membership=membership,
      character=heroes[0], group=teams[0],
      membership_type=membership_type, notes='')
    form_class = get_group_membership_revision_form(revision=revision)

    open_form = form_class(instance=revision)

    assert 'character_language' in open_form.fields, list(open_form.fields)
    assert 'group_language' in open_form.fields, list(open_form.fields)

    hero_name = CharacterNameDetail.objects.create(
      name=HERO, sort_name=HERO, character=heroes[0],
      is_official_name=True)
    team_name = GroupNameDetail.objects.create(
      name=TEAM, sort_name=TEAM, group=teams[0], is_official_name=True)
    appearance = StoryCharacter.objects.create(
      character=hero_name, story=any_added_story, notes='')
    appearance.group_name.add(team_name)

    locked_form = form_class(instance=revision)

    assert list(locked_form.fields['character'].queryset) == [heroes[0]]
    assert list(locked_form.fields['group'].queryset) == [teams[0]]
    assert 'character_language' not in locked_form.fields
    assert 'group_language' not in locked_form.fields
