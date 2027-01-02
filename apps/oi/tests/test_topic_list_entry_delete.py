# -*- coding: utf-8 -*-
"""
Tests of what happens to the topics when the staff delete an entry of a
list in the admin: a topic type, or a language.

The type of a topic is optional, so a deleted type leaves the topics,
their names and their revisions in place with an empty type. An empty
language of a name means every language, so a language that a name or
a revision of a name uses cannot be deleted: the admin refuses it, as
it refuses to delete the keyword of a name.
"""

import pytest

from django.contrib.auth.models import Permission, User
from django.db.migrations.loader import MigrationLoader
from django.db.models import PROTECT, SET_NULL, ProtectedError
from django.urls import reverse

from taggit.models import Tag

from apps.gcd.models import (Publisher, Topic, TopicNameDetail,
                             TopicQuestion, TopicType)
from apps.indexer.models import Indexer
from apps.oi.models import (Changeset, TopicNameDetailRevision,
                            TopicRevision)
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db

PREFIX = 'topic_name_revisions'


def _country():
    """
    Returns the country of the test indexers and publisher.
    """
    return Country.objects.get_or_create(
        code='zz', defaults={'name': 'Topic test country'})[0]


def _make_user(username, approver=False):
    """
    Creates an indexer who can reserve, and approve if asked.
    """
    user = User.objects.create_user(username, password=username)
    Indexer.objects.create(user=user, country=_country(),
                           max_reservations=10)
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
    return _make_user('list-delete-author')


@pytest.fixture
def editor(db):
    """
    The editor, not the author, who approves the topics.
    """
    return _make_user('list-delete-editor', approver=True)


@pytest.fixture
def staff(db):
    """
    A member of the staff who uses the admin.
    """
    return User.objects.create_superuser(
        'list-delete-staff', 'staff@example.com', 'list-delete-staff')


@pytest.fixture
def places(db):
    """
    A topic type made for the test, so that no other record uses it.
    """
    return TopicType.objects.create(name='Test places',
                                    question=TopicQuestion.PLACE)


@pytest.fixture
def island_tongue(db):
    """
    A language made for the test, so that no other record uses it.
    """
    return Language.objects.create(code='zx', name='Island tongue')


def _keywords(*names):
    """
    Returns the keywords with the names, each used by a publisher, as the
    records of the GCD use them.
    """
    publisher = Publisher.objects.create(name='Topic test publisher',
                                         country=_country(),
                                         year_began=1939)
    publisher.keywords.add(*names)
    return [Tag.objects.get(name=name) for name in names]


def _data(names, topic_type):
    """
    Returns the POST data of Add Topic: names are pairs (keyword,
    language or None for every language); the first name is official.
    """
    data = {'disambiguation': '', 'notes': '', 'comments': '',
            'topic_type': str(topic_type.id) if topic_type else '',
            '%s-TOTAL_FORMS' % PREFIX: str(len(names)),
            '%s-INITIAL_FORMS' % PREFIX: '0'}
    for number, (keyword, language) in enumerate(names):
        row = '%s-%d-' % (PREFIX, number)
        data[row + 'keyword'] = str(keyword.id)
        data[row + 'language'] = str(language.id) if language else ''
        if number == 0:
            data[row + 'is_official_name'] = 'on'
    return data


def _propose(client, author, names, topic_type=None):
    """
    Submits a new topic as the author and returns its changeset.
    """
    client.force_login(author)
    response = client.post(reverse('add_topic'),
                           _data(names, topic_type))
    assert response.status_code == 302
    return Changeset.objects.filter(indexer=author).latest('id')


def _approve(client, editor, changeset):
    """
    Assigns the changeset to the editor and approves it.
    """
    client.force_login(editor)
    url = reverse('process', kwargs={'id': changeset.id})
    assert client.post(url, {'assign': 'Assign', 'comments': ''}) \
        .status_code == 302
    assert client.post(url, {'approve': 'Approve', 'comments': ''}) \
        .status_code == 302


def _approved_topic(client, author, editor, names, topic_type=None):
    """
    Adds the topic with the names, approves it and returns it.
    """
    changeset = _propose(client, author, names, topic_type)
    _approve(client, editor, changeset)
    return changeset.topicrevisions.get().topic


def test_deleted_type_leaves_its_topics_with_an_empty_type(
      client, author, editor, places):
    """
    Deleting a type keeps its topics, their names and the revisions of
    both; the type of the topics and of their revisions becomes empty.
    """
    batcave, cave = _keywords('Batcave', 'Bat cave')
    topic = _approved_topic(client, author, editor,
                            [(batcave, None), (cave, None)], places)
    name_ids = set(topic.topic_names.values_list('id', flat=True))
    revision_ids = set(topic.revisions.values_list('id', flat=True))
    name_revision_ids = set(TopicNameDetailRevision.objects.filter(
        topic=topic).values_list('id', flat=True))
    assert topic.topic_type == places
    assert len(name_ids) == 2 and revision_ids and len(name_revision_ids) == 2

    places.delete()

    assert Topic.objects.filter(id=topic.id).exists()
    topic.refresh_from_db()
    assert topic.topic_type is None
    assert set(TopicNameDetail.objects.filter(topic=topic).values_list(
        'id', flat=True)) == name_ids
    revisions = TopicRevision.objects.filter(id__in=revision_ids)
    assert set(revisions.values_list('id', flat=True)) == revision_ids
    assert set(revisions.values_list('topic_type', flat=True)) == {None}
    assert set(TopicNameDetailRevision.objects.filter(
        id__in=name_revision_ids).values_list('id', flat=True)) \
        == name_revision_ids


def test_deleted_type_leaves_an_open_change_with_an_empty_type(
      client, author, places):
    """
    A topic still waiting in the queue keeps its change and its names
    when its type is deleted; the change then has no type.
    """
    lair, = _keywords('Lair')
    changeset = _propose(client, author, [(lair, None)], places)
    revision = changeset.topicrevisions.get()

    places.delete()

    assert TopicRevision.objects.filter(id=revision.id).exists()
    revision.refresh_from_db()
    assert revision.topic_type is None
    assert revision.topic_name_revisions.count() == 1


def test_admin_delete_of_a_type_lists_only_the_type(client, author, editor,
                                                    staff, places):
    """
    The confirmation page of the admin lists the type alone: the topics
    of the type and their names are not deleted with it.
    """
    batcave, = _keywords('Batcave')
    topic = _approved_topic(client, author, editor, [(batcave, None)],
                            places)
    client.force_login(staff)
    url = reverse('admin:gcd_topictype_delete', args=[places.id])

    page = client.get(url)

    assert page.status_code == 200
    assert dict(page.context['model_count']) == {
        str(TopicType._meta.verbose_name_plural): 1}
    assert client.post(url, {'post': 'yes'}).status_code == 302
    assert not TopicType.objects.filter(id=places.id).exists()
    topic.refresh_from_db()
    assert topic.topic_type is None
    assert topic.topic_names.count() == 1


def test_language_of_a_name_cannot_be_deleted(client, author, editor,
                                              island_tongue):
    """
    A language that a name of a topic uses cannot be deleted: an empty
    language would make the name a name in every language.
    """
    reef, = _keywords('Reef')
    topic = _approved_topic(client, author, editor,
                            [(reef, island_tongue)])

    with pytest.raises(ProtectedError):
        island_tongue.delete()

    name = topic.topic_names.get()
    assert name.language == island_tongue
    assert TopicNameDetailRevision.objects.get(
        topic_name_detail=name).language == island_tongue


def test_language_of_a_name_without_revision_cannot_be_deleted(
      island_tongue):
    """
    The name itself keeps its language, also when no revision of it
    exists, as for a name loaded by a script.
    """
    reef, = _keywords('Reef')
    topic = Topic.objects.create(name='Reef')
    name = TopicNameDetail.objects.create(topic=topic, keyword=reef,
                                          language=island_tongue,
                                          is_official_name=True)

    with pytest.raises(ProtectedError):
        island_tongue.delete()

    name.refresh_from_db()
    assert name.language == island_tongue


def test_language_of_an_open_change_cannot_be_deleted(client, author,
                                                      island_tongue):
    """
    A language that a name waiting in the queue uses cannot be deleted
    either: the change keeps the language the indexer chose.
    """
    reef, = _keywords('Reef')
    changeset = _propose(client, author, [(reef, island_tongue)])

    with pytest.raises(ProtectedError):
        island_tongue.delete()

    revision = changeset.topicrevisions.get()
    assert revision.topic_name_revisions.get().language == island_tongue


def test_admin_refuses_to_delete_the_language_of_a_name(
      client, author, editor, staff, island_tongue):
    """
    The confirmation page of the admin names the name that keeps the
    language, and a confirmed delete leaves language and name in place.
    """
    reef, = _keywords('Reef')
    topic = _approved_topic(client, author, editor,
                            [(reef, island_tongue)])
    client.force_login(staff)
    url = reverse('admin:stddata_language_delete', args=[island_tongue.id])

    page = client.get(url)

    assert page.status_code == 200
    assert page.context['protected']
    client.post(url, {'post': 'yes'})
    assert Language.objects.filter(id=island_tongue.id).exists()
    assert topic.topic_names.get().language == island_tongue


@pytest.mark.parametrize('app_label, model_name, field_name, on_delete', [
    ('gcd', 'topic', 'topic_type', SET_NULL),
    ('gcd', 'topicnamedetail', 'language', PROTECT),
    ('oi', 'topicrevision', 'topic_type', SET_NULL),
    ('oi', 'topicnamedetailrevision', 'language', PROTECT),
])
def test_migrations_keep_the_topics_of_a_deleted_entry(
      app_label, model_name, field_name, on_delete):
    """
    The migrations give the type and the language of the topics, their
    names and their revisions the same on_delete as the models: an empty
    type for a deleted type, a refused delete for a language in use.
    on_delete is not part of the tables, so the tests above, which run on
    the models, cannot see a migration left on CASCADE; the state that
    the migrations build shows it.
    """
    state = MigrationLoader(None, ignore_no_migrations=True).project_state()
    field = state.models[app_label, model_name].fields[field_name]

    assert field.remote_field.on_delete is on_delete
