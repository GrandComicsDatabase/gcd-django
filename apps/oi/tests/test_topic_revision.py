# -*- coding: utf-8 -*-
"""
Tests of the topics in the queue: Add Topic, Edit and Delete as changes
that another editor approves, the checks of the names on submission and
again on approval, the compare page, and the queries of the form, of the
compare page and of the checks, which do not grow with the names.
"""

import re

import pytest

from django.contrib.auth.models import Permission, User
from django.db import connection
from django.http import QueryDict
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from taggit.models import Tag

from apps.gcd.models import Publisher, Topic, TopicType
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.forms import (AddTopicRevisionFormSet, TopicRevisionFormSet,
                           get_revision_form)
from apps.oi.models import (CTYPES, CTYPES_INLINE, Changeset, TopicRevision,
                            topic_name_from_keyword)
from apps.oi.templatetags.compare import field_value
from apps.oi.templatetags.editing import header_link
from apps.oi.views import (DISPLAY_CLASSES, REVISION_CLASSES, _add_form_data,
                           _add_formset_data, _do_reserve)
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db

PREFIX = 'topic_name_revisions'
BATCAVE_TAKEN = ('The topic "Batcave" already exists. A disambiguation can '
                 'tell two topics with the same name apart.')


@pytest.fixture(autouse=True)
def locmem_email(settings):
    """
    Keeps the emails of the workflow in memory.
    """
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'


def _make_user(username, approver=False):
    """
    Creates an indexer who can reserve, and approve if asked.
    """
    country, _ = Country.objects.get_or_create(
        code='zz', defaults={'name': 'Topic test country'})
    user = User.objects.create_user(username, password=username)
    Indexer.objects.create(user=user, country=country, max_reservations=10)
    codenames = ['can_reserve'] + (['can_approve'] if approver else [])
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(
            codename=codename, content_type__app_label='indexer'))
    return user


@pytest.fixture
def author(db):
    """
    The indexer who proposes the topics.
    """
    return _make_user('topic-author')


@pytest.fixture
def editor(db):
    """
    The editor, not the author, who approves the topics.
    """
    return _make_user('topic-editor', approver=True)


def _keywords(*names):
    """
    Returns the keywords with the names, each used by a publisher, as the
    records of the GCD use them.
    """
    country, _ = Country.objects.get_or_create(
        code='zz', defaults={'name': 'Topic test country'})
    publisher = Publisher.objects.create(name='Topic test publisher',
                                         country=country, year_began=1939)
    publisher.keywords.add(*names)
    return [Tag.objects.get(name=name) for name in names]


def _data(names, disambiguation='', topic_type=None, official=0):
    """
    Returns the POST data of Add Topic: names are pairs (keyword, language
    code or None for every language); the name with the number official
    is checked.
    """
    data = {'disambiguation': disambiguation, 'notes': '', 'comments': '',
            'topic_type': str(topic_type.id) if topic_type else '',
            '%s-TOTAL_FORMS' % PREFIX: str(len(names)),
            '%s-INITIAL_FORMS' % PREFIX: '0'}
    for number, (keyword, code) in enumerate(names):
        row = '%s-%d-' % (PREFIX, number)
        data[row + 'keyword'] = str(keyword.id)
        data[row + 'language'] = (
          str(Language.objects.get(code=code).id) if code else '')
        if number == official:
            data[row + 'is_official_name'] = 'on'
    return data


def _query(data):
    """
    Returns the data as a QueryDict, as a view gets them.
    """
    query = QueryDict('', mutable=True)
    for key, value in data.items():
        query.setlist(key, value if isinstance(value, list) else [value])
    return query


def _add_formset(data):
    """
    Returns the bound names formset of Add Topic, validated.
    """
    formset = AddTopicRevisionFormSet(_query(data))
    formset.is_valid()
    return formset


def _propose(client, author, data):
    """
    Submits a new topic as the author and returns its changeset.
    """
    client.force_login(author)
    response = client.post(reverse('add_topic'), data)
    assert response.status_code == 302
    return Changeset.objects.filter(indexer=author).latest('id')


def _approve(client, editor, changeset):
    """
    Assigns the changeset to the editor and approves it; returns the
    response of the approval.
    """
    client.force_login(editor)
    url = reverse('process', kwargs={'id': changeset.id})
    assert client.post(url, {'assign': 'Assign', 'comments': ''}) \
        .status_code == 302
    return client.post(url, {'approve': 'Approve', 'comments': ''})


def _approved_topic(client, author, editor, names, **kwargs):
    """
    Adds the topic with the names and approves it; returns the topic.
    """
    changeset = _propose(client, author, _data(names, **kwargs))
    assert _approve(client, editor, changeset).status_code == 302
    return changeset.topicrevisions.get().topic


def _edit_data(revision):
    """
    Returns the POST data of the edit of a saved topic revision, as the
    browser posts the unchanged page.
    """
    data = QueryDict('', mutable=True)
    _add_form_data(data, get_revision_form(revision)(instance=revision))
    _add_formset_data(data, revision.extra_forms(
      RequestFactory().get('/'))['topic_names_formset'])
    return {key: data.getlist(key) for key in data}


def _names(topic):
    """
    Returns the active names of the topic as (keyword, language code,
    official) triples.
    """
    return {(name.keyword.name, name.language.code if name.language else
             None, name.is_official_name)
            for name in topic.active_names()}


@pytest.mark.parametrize(('keyword', 'name'), [
    ('Batmobile (car)', 'Batmobile'),
    ('Bat-Signal', 'Bat-Signal'),
])
def test_topic_takes_its_name_from_the_official_keyword(keyword, name):
    """The topic name is the keyword without a final part in brackets."""
    assert topic_name_from_keyword(keyword) == name


def test_topic_is_registered_in_the_editing_flow():
    """The change type, the classes of the views and the Add route."""
    assert CTYPES['topic'] == 40
    assert CTYPES['topic'] in CTYPES_INLINE
    assert REVISION_CLASSES['topic'] is TopicRevision
    assert DISPLAY_CLASSES['topic'] is Topic
    assert reverse('add_topic') == '/topic/add/'


def test_add_topic_is_approved_by_another_editor(client, author, editor):
    """Add Topic goes to the queue and only another editor approves it."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    locations = TopicType.objects.get(name='Locations')
    changeset = _propose(client, author, _data(
      [(batcave, None), (bat_cave, 'de')], topic_type=locations))
    assert changeset.state == states.PENDING
    assert changeset.change_type == CTYPES['topic']
    assert 'Batcave' in header_link(changeset)
    assert changeset.queue_name() == 'Batcave (Locations)'

    # the author cannot approve the own change
    client.force_login(author)
    client.post(reverse('process', kwargs={'id': changeset.id}),
                {'assign': 'Assign', 'comments': ''})
    changeset.refresh_from_db()
    assert changeset.approver is None

    assert _approve(client, editor, changeset).status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    topic = changeset.topicrevisions.get().topic
    assert (topic.name, topic.topic_type) == ('Batcave', locations)
    assert _names(topic) == {('Batcave', None, True),
                             ('Bat-Cave', 'de', False)}
    response = client.get(reverse('compare', kwargs={'id': changeset.id}))
    assert response.status_code == 200


def test_names_need_exactly_one_official_name():
    """The names formset refuses no official name and two of them."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    formset = _add_formset(_data([(batcave, None), (bat_cave, None)],
                                 official=None))
    assert formset.non_form_errors() == [
      'Exactly one name needs to be selected as the official name.']
    data = _data([(batcave, None), (bat_cave, None)])
    data['%s-1-is_official_name' % PREFIX] = 'on'
    assert not _add_formset(data).is_valid()


def test_keyword_entered_twice_or_with_and_without_language():
    """A keyword is a name once per language, or once for every one."""
    batcave, = _keywords('Batcave')
    formset = _add_formset(_data([(batcave, 'de'), (batcave, 'de')]))
    assert formset.errors[1]['keyword'] == [
      'The keyword "Batcave" is entered twice with this language.']
    formset = _add_formset(_data([(batcave, None), (batcave, 'de')]))
    assert formset.errors[1]['language'] == [
      'Without a language the keyword is already a name in every '
      'language.']
    assert _add_formset(_data([(batcave, 'de'), (batcave, 'it')])).is_valid()


def test_keyword_not_used_is_refused_on_its_row():
    """A keyword that no record uses gets the error on its own row."""
    batcave, = _keywords('Batcave')
    unused = Tag.objects.create(name='Bat Cave', slug='bat-cave')
    formset = _add_formset(_data([(batcave, None), (unused, None)]))
    assert formset.errors[1]['keyword'] == [
      'The keyword "Bat Cave" is not used by any record.']
    assert not formset.errors[0]


def test_keyword_of_another_topic_comes_before_the_taken_name(
      client, author, editor):
    """A keyword of another topic is the only error of the names."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    _approved_topic(client, author, editor, [(batcave, None)])
    formset = _add_formset(_data([(batcave, None), (bat_cave, None)]))
    # the keyword of the official name is refused, and the official name
    # is not checked, as a disambiguation would not solve it
    assert formset.errors[0]['keyword'] == [
      'The keyword "Batcave" is already a name of the topic "Batcave".']


def test_official_name_with_disambiguation_is_unique(client, author,
                                                     editor):
    """A taken name is refused unless a disambiguation sets it apart."""
    batcave, batcave_small = _keywords('Batcave', 'batcave (cave)')
    _approved_topic(client, author, editor, [(batcave, None)])
    formset = _add_formset(_data([(batcave_small, None)]))
    assert formset.errors[0]['keyword'] == [BATCAVE_TAKEN]
    assert _add_formset(_data([(batcave_small, None)],
                              disambiguation='cave')).is_valid()


def test_approval_stops_when_another_change_took_the_keyword(
      client, author, editor):
    """Approving an added topic whose keyword became taken is stopped."""
    batcave, = _keywords('Batcave')
    first = _propose(client, author, _data([(batcave, None)]))
    second = _propose(client, author, _data([(batcave, None)],
                                            disambiguation='cave'))
    assert _approve(client, editor, first).status_code == 302
    response = _approve(client, editor, second)
    assert 'is already a name of the topic' in response.content.decode()
    second.refresh_from_db()
    assert second.state == states.REVIEWING
    assert Topic.objects.count() == 1


def test_approval_of_an_edit_stops_when_another_change_took_the_keyword(
      client, author, editor):
    """Approving an edit whose new keyword became taken is stopped."""
    batcave, batcaverna = _keywords('Batcave', 'Batcaverna')
    topic = _approved_topic(client, author, editor, [(batcave, None)])
    changeset = _do_reserve(author, topic, 'topic')
    data = _edit_data(changeset.topicrevisions.get())
    data['%s-1-keyword' % PREFIX] = [str(batcaverna.id)]
    data['submit'] = ['Submit']
    client.force_login(author)
    assert client.post(reverse('process', kwargs={'id': changeset.id}),
                       data).status_code == 302
    _approved_topic(client, author, editor, [(batcaverna, None)])
    response = _approve(client, editor, changeset)
    assert 'is already a name of the topic' in response.content.decode()
    changeset.refresh_from_db()
    assert changeset.state == states.REVIEWING
    assert _names(topic) == {('Batcave', None, True)}


def test_approval_stops_when_the_name_is_taken(client, author, editor):
    """Approving a topic whose name became taken meanwhile is stopped."""
    batcave, batcave_small = _keywords('Batcave', 'Batcave (dark)')
    first = _propose(client, author, _data([(batcave, None)]))
    second = _propose(client, author, _data([(batcave_small, None)]))
    assert _approve(client, editor, first).status_code == 302
    response = _approve(client, editor, second)
    assert BATCAVE_TAKEN.replace('"', '&quot;') in \
        response.content.decode()
    assert Topic.objects.count() == 1


def test_approval_stops_when_the_keyword_is_no_longer_used(
      client, author, editor):
    """Approving a topic whose keyword lost its records is stopped."""
    batcave, = _keywords('Batcave')
    changeset = _propose(client, author, _data([(batcave, None)]))
    Publisher.objects.update(deleted=True)
    response = _approve(client, editor, changeset)
    assert 'is not used by any record' in response.content.decode()
    assert not Topic.objects.exists()


def test_edit_moves_the_check_and_adds_a_name(client, author, editor):
    """Edit adds a name, moves the official check, and is approved."""
    bat_cave, batcave, batcaverna = _keywords('Bat-Cave', 'Batcave',
                                              'Batcaverna')
    topic = _approved_topic(client, author, editor, [(bat_cave, None)])
    changeset = _do_reserve(author, topic, 'topic')
    revision = changeset.topicrevisions.get()
    data = _edit_data(revision)
    data['%s-0-is_official_name' % PREFIX] = []
    row = '%s-1-' % PREFIX
    data[row + 'keyword'] = [str(batcave.id)]
    data[row + 'is_official_name'] = ['on']
    data['submit'] = ['Submit']
    client.force_login(author)
    response = client.get(reverse('edit', kwargs={'id': changeset.id}))
    assert response.status_code == 200
    assert client.post(reverse('process', kwargs={'id': changeset.id}),
                       data).status_code == 302
    assert _approve(client, editor, changeset).status_code == 302
    topic.refresh_from_db()
    assert topic.name == 'Batcave'
    assert _names(topic) == {('Bat-Cave', None, False),
                             ('Batcave', None, True)}

    # a name of another topic is refused in the edit too
    other = _approved_topic(client, author, editor, [(batcaverna, 'it')])
    changeset = _do_reserve(author, other, 'topic')
    revision = changeset.topicrevisions.get()
    data = _edit_data(revision)
    data['%s-1-keyword' % PREFIX] = [str(bat_cave.id)]
    formset = TopicRevisionFormSet(_query(data), instance=revision)
    assert not formset.is_valid()
    assert formset.errors[1]['keyword'] == [
      'The keyword "Bat-Cave" is already a name of the topic "Batcave".']


def test_delete_deletes_the_names_and_frees_the_keyword(client, author,
                                                        editor):
    """Delete deletes the names, so the keyword can name a new topic."""
    batcave, = _keywords('Batcave')
    topic = _approved_topic(client, author, editor, [(batcave, None)])
    client.force_login(author)
    response = client.post(reverse('delete_revision',
                                   kwargs={'model_name': 'topic',
                                           'id': topic.id}),
                           {'comments': 'Duplicate of another topic.'})
    assert response.status_code == 302
    changeset = Changeset.objects.filter(indexer=author).latest('id')
    assert _approve(client, editor, changeset).status_code == 302
    topic.refresh_from_db()
    assert topic.deleted
    assert not topic.active_names().exists()
    assert _add_formset(_data([(batcave, None)])).is_valid()


def test_approval_with_a_taken_keyword_does_not_check_the_name(
      client, author, editor):
    """A taken official keyword stops the approval with its error only."""
    batcave, = _keywords('Batcave')
    first = _propose(client, author, _data([(batcave, None)]))
    second = _propose(client, author, _data([(batcave, None)]))
    assert _approve(client, editor, first).status_code == 302
    content = _approve(client, editor, second).content.decode()
    # the name Batcave is taken too, but a disambiguation would not
    # free the keyword, so only the error of the keyword is shown
    assert 'is already a name of the topic' in content
    assert BATCAVE_TAKEN.replace('"', '&quot;') not in content
    assert Topic.objects.count() == 1


def test_edit_removes_a_name_and_adds_its_keyword_again(client, author,
                                                        editor):
    """A keyword of the topic itself can come back in a new row."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    topic = _approved_topic(client, author, editor,
                            [(batcave, None), (bat_cave, None)])
    changeset = _do_reserve(author, topic, 'topic')
    data = _edit_data(changeset.topicrevisions.get())
    # the name for every language becomes a name for the German comics
    data['%s-1-DELETE' % PREFIX] = ['on']
    data['%s-2-keyword' % PREFIX] = [str(bat_cave.id)]
    data['%s-2-language' % PREFIX] = [
      str(Language.objects.get(code='de').id)]
    data['submit'] = ['Submit']
    client.force_login(author)
    response = client.post(reverse('process', kwargs={'id': changeset.id}),
                           data)
    assert response.status_code == 302
    assert _approve(client, editor, changeset).status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    assert _names(topic) == {('Batcave', None, True),
                             ('Bat-Cave', 'de', False)}


def test_approval_keeps_a_name_whose_keyword_is_no_longer_used(
      client, author, editor):
    """An unchanged name stays when its keyword lost its records."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    topic = _approved_topic(client, author, editor,
                            [(batcave, None), (bat_cave, None)])
    Publisher.objects.get().keywords.remove('Bat-Cave')
    changeset = _do_reserve(author, topic, 'topic')
    data = _edit_data(changeset.topicrevisions.get())
    data['notes'] = ['The base of Batman under Wayne Manor.']
    data['submit'] = ['Submit']
    client.force_login(author)
    assert client.post(reverse('process', kwargs={'id': changeset.id}),
                       data).status_code == 302
    assert _approve(client, editor, changeset).status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    topic.refresh_from_db()
    assert topic.notes == 'The base of Batman under Wayne Manor.'
    assert _names(topic) == {('Batcave', None, True),
                             ('Bat-Cave', None, False)}


def _topic_with_names(client, author, editor, count):
    """
    Returns an approved topic with count names and an open edit of it.
    """
    keywords = _keywords(*['Batcave %d-%d' % (count, number)
                           for number in range(count)])
    topic = _approved_topic(client, author, editor,
                            [(keyword, None) for keyword in keywords])
    return topic, _do_reserve(author, topic, 'topic')


def _queries(function):
    """
    Returns the number of queries that the function makes.
    """
    with CaptureQueriesContext(connection) as context:
        function()
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_names(client, author, editor):
    """Checks, edit page and compare page run alike with 1 and 10 names."""
    counts = []
    for count in (1, 10):
        keywords = _keywords(*['Cave %d-%d' % (count, number)
                               for number in range(count)])
        data = _data([(keyword, None) for keyword in keywords])
        add_checks = _queries(lambda: _add_formset(data))
        topic, changeset = _topic_with_names(client, author, editor, count)
        revision = changeset.topicrevisions.get()
        request = RequestFactory().post('/', _edit_data(revision))
        edit_checks = _queries(lambda: revision.extra_forms(request)[
          'topic_names_formset'].is_valid())
        client.force_login(author)
        edit_page = _queries(lambda: client.get(
          reverse('edit', kwargs={'id': changeset.id})))
        compare_page = _queries(lambda: client.get(
          reverse('compare', kwargs={'id': changeset.id})))
        approval_checks = _queries(revision._pre_commit_check)
        counts.append((add_checks, edit_checks, edit_page, compare_page,
                       approval_checks))
    assert counts[0] == counts[1], counts


def _submit(client, author, changeset, data):
    """
    Submits the edit of the changeset with the data as the author.
    """
    data['submit'] = ['Submit']
    client.force_login(author)
    response = client.post(reverse('process', kwargs={'id': changeset.id}),
                           data)
    assert response.status_code == 302


def _row_tags(content, field):
    """
    Returns the input tags of the field in the rows of the names, by row.
    """
    return re.findall(r'<input[^>]*name="%s-\d+-%s"[^>]*>' % (PREFIX, field),
                      content)


def test_approval_checks_of_an_added_topic_do_not_grow_with_the_names(
      client, author):
    """Approving Add Topic checks 1 and 10 new names with equal queries."""
    counts = []
    for count in (1, 10):
        keywords = _keywords(*['Lair %d-%d' % (count, number)
                               for number in range(count)])
        changeset = _propose(client, author, _data(
          [(keyword, None) for keyword in keywords]))
        revision = changeset.topicrevisions.get()
        counts.append(_queries(revision._pre_commit_check))
    assert counts[0] == counts[1], counts


def test_imps_of_an_edit_do_not_grow_with_the_changed_names(
      client, author, editor):
    """The IMPs of 1 and 10 changed names are counted with equal queries."""
    german = Language.objects.get(code='de')
    counts = []
    for count in (1, 10):
        topic, changeset = _topic_with_names(client, author, editor, count)
        data = _edit_data(changeset.topicrevisions.get())
        for number in range(count):
            data['%s-%d-language' % (PREFIX, number)] = [str(german.id)]
        _submit(client, author, changeset, data)
        changeset = Changeset.objects.get(id=changeset.id)
        # one IMP for the new language of each name
        assert changeset.imps == count
        counts.append(_queries(changeset.calculate_imps))
        assert changeset.imps == count
    assert counts[0] == counts[1], counts


def test_add_topic_keeps_the_name_on_top_when_its_removal_is_posted(
      client, author):
    """A removal posted by hand for the name on top of Add is ignored."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    data = _data([(batcave, None), (bat_cave, None)])
    data['%s-0-DELETE' % PREFIX] = 'on'
    client.force_login(author)
    response = client.post(reverse('add_topic'), data)
    assert response.status_code == 302
    revision = Changeset.objects.get(indexer=author).topicrevisions.get()
    assert revision.name == 'Batcave'
    assert {(name.keyword.name, name.is_official_name) for name in
            revision.topic_name_revisions.filter(deleted=False)} == {
      ('Batcave', True), ('Bat-Cave', False)}


def test_add_topic_offers_no_removal_of_the_name_on_top(client, author):
    """On Add Topic only the name on top has no Remove Above."""
    client.force_login(author)
    content = client.get(reverse('add_topic')).content.decode()
    rows = re.findall(r'<tr class="([^"]*formset_row-%s[^"]*)"' % PREFIX,
                      content)
    assert [('no_delete' in row.split()) for row in rows] == [True, False]


def test_add_topic_opens_with_the_name_on_top_checked_as_official(
      client, author):
    """Add Topic opens with the first name checked, the next one not."""
    client.force_login(author)
    content = client.get(reverse('add_topic')).content.decode()
    first, second = _row_tags(content, 'is_official_name')
    assert ' checked' in first
    assert ' checked' not in second


def test_cancel_of_add_topic_goes_back_to_the_add_page(client, author):
    """Cancel on Add Topic returns to the Add page and saves nothing."""
    batcave, = _keywords('Batcave')
    data = _data([(batcave, None)])
    data['cancel'] = 'Cancel'
    client.force_login(author)
    response = client.post(reverse('add_topic'), data)
    assert response.status_code == 302
    assert response.url == reverse('add')
    assert not Changeset.objects.exists()


def test_add_topic_refuses_an_indexer_at_the_change_limit(client, author,
                                                          editor):
    """An indexer with all the open changes allowed cannot add a topic."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    topic = _approved_topic(client, author, editor, [(batcave, None)])
    _do_reserve(author, topic, 'topic')
    Indexer.objects.filter(user=author).update(max_reservations=1)
    client.force_login(author)
    limit = 'You have reached your limit of open changes.'
    response = client.get(reverse('add_topic'), follow=True)
    assert limit in response.content.decode()
    response = client.post(reverse('add_topic'),
                           _data([(bat_cave, None)]), follow=True)
    assert limit in response.content.decode()
    # the Add Topic of Batcave and its edit, no third change
    assert Changeset.objects.filter(indexer=author).count() == 2


def test_revision_shows_the_disambiguation_in_square_brackets():
    """A topic revision reads as its name and [disambiguation]."""
    assert str(TopicRevision(name='Krypton', disambiguation='planet')) == \
        'Krypton [planet]'
    assert str(TopicRevision(name='Batcave')) == 'Batcave'


def test_edit_gives_one_imp_for_each_changed_field(client, author, editor):
    """Disambiguation, type and notes changed give the indexer 3 IMPs."""
    batcave, = _keywords('Batcave')
    topic = _approved_topic(client, author, editor, [(batcave, None)])
    locations = TopicType.objects.get(name='Locations')
    changeset = _do_reserve(author, topic, 'topic')
    data = _edit_data(changeset.topicrevisions.get())
    data['disambiguation'] = ['cave']
    data['topic_type'] = [str(locations.id)]
    data['notes'] = ['The base of Batman under Wayne Manor.']
    _submit(client, author, changeset, data)
    changeset.refresh_from_db()
    assert changeset.imps == 3
    imps = Indexer.objects.get(user=author).imps
    assert _approve(client, editor, changeset).status_code == 302
    assert Indexer.objects.get(user=author).imps == imps + 3


def test_removed_name_counts_one_imp_besides_the_changed_fields(
      client, author, editor):
    """An edit that changes the notes and removes a name gives 2 IMPs."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    topic = _approved_topic(client, author, editor,
                            [(batcave, None), (bat_cave, None)])
    changeset = _do_reserve(author, topic, 'topic')
    data = _edit_data(changeset.topicrevisions.get())
    data['notes'] = ['The base of Batman under Wayne Manor.']
    data['%s-1-DELETE' % PREFIX] = ['on']
    _submit(client, author, changeset, data)
    changeset.refresh_from_db()
    # one for the notes, one for the removal of Bat-Cave
    assert changeset.imps == 2


def test_new_topic_without_disambiguation_counts_only_its_name(client,
                                                               author):
    """A new topic with no disambiguation, type or notes: only its name."""
    batcave, = _keywords('Batcave')
    changeset = _propose(client, author, _data([(batcave, None)]))
    revision = changeset.topicrevisions.get()
    revision.compare_changes()
    assert revision.changed == {'disambiguation': False,
                                'topic_type': False, 'notes': False}
    # the keyword of the name and its official check
    assert changeset.imps == 2


def test_compare_shows_an_empty_language_and_type(client, author):
    """A name in every language and a topic without type show no None."""
    batcave, = _keywords('Batcave')
    changeset = _propose(client, author, _data([(batcave, None)]))
    assert field_value(changeset.topicnamedetailrevisions.get(),
                       'language') == ''
    assert field_value(changeset.topicrevisions.get(), 'topic_type') == ''


def test_link_of_a_new_topic_leads_to_its_preview(client, author):
    """The queue links a new topic to the preview of its revision."""
    batcave, = _keywords('Batcave')
    changeset = _propose(client, author, _data([(batcave, None)]))
    revision = changeset.topicrevisions.get()
    url = '/topic/revision/%d/preview' % revision.id
    assert revision.get_absolute_url() == url
    assert 'href="%s"' % url in header_link(changeset)
    response = client.get(url, follow=True)
    assert response.status_code == 200
    assert 'Batcave' in response.content.decode()


def test_preview_of_an_edit_leaves_out_a_removed_name(client, author,
                                                      editor):
    """The preview of an edit that removes a name does not show it."""
    batcave, bat_cave = _keywords('Batcave', 'Bat-Cave')
    topic = _approved_topic(client, author, editor,
                            [(batcave, None), (bat_cave, None)])
    changeset = _do_reserve(author, topic, 'topic')
    revision = changeset.topicrevisions.get()
    data = _edit_data(revision)
    data['%s-1-DELETE' % PREFIX] = ['on']
    _submit(client, author, changeset, data)
    response = client.get(reverse('preview_revision',
                                  kwargs={'model_name': 'topic',
                                          'id': revision.id}))
    assert response.status_code == 200
    content = response.content.decode()
    assert 'Batcave' in content
    assert 'Bat-Cave' not in content
