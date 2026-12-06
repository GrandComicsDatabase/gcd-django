"""
Tests of the topic models, their keyword queries and their admin.

Each test creates its records; the topic types come from the migration.
"""

import importlib

import pytest
from django.apps import apps
from django.contrib import admin
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import transaction
from django.db.models import ProtectedError

from taggit.models import Tag

from apps.gcd.admin import TopicAdmin, TopicNameDetailInline, TopicTypeAdmin
from apps.gcd.models import (Brand, BrandGroup, Character, Feature,
                             FeatureType, Group, IndiciaPrinter,
                             IndiciaPublisher, Issue, Printer, Publisher,
                             Series, Story, StoryType, Topic,
                             TopicNameDetail, TopicQuestion, TopicType)
from apps.gcd.models.character import keyword_is_used, topics_with_keyword
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.stddata.models import Country, Language

TYPE_NAMES = [
    'Objects', 'Vehicles', 'Peoples and species', 'Roles and occupations',
    'Organizations', 'Events', 'Activities and sciences', 'Themes and ideas',
    'Other', 'Locations', 'Periods', 'Audiences', 'Collecting terms']

ADD_URL = '/admin/gcd/topic/add/'
CHANGE_URL = '/admin/gcd/topic/%d/change/'

RECORDS = ['story', 'issue', 'series', 'feature', 'character', 'group',
           'publisher', 'indicia_publisher', 'brand_group', 'brand',
           'printer', 'indicia_printer']


@pytest.fixture
def topic_types(db):
    """
    Returns the topic types by name.

    A transactional test leaves the tables of the migrations empty, so the
    types are restored first, as the native reset does.
    """
    call_command('restore_development_reference_data', verbosity=0)
    return {topic_type.name: topic_type
            for topic_type in TopicType.objects.all()}


@pytest.fixture
def catalog(db):
    """
    Creates one record of each kind that can carry keywords.
    """
    country = Country.objects.get_or_create(
        code='zz', defaults={'name': 'Test country'})[0]
    language = Language.objects.get_or_create(
        code='en', defaults={'name': 'English'})[0]
    publisher = Publisher.objects.create(
        name='Topic test publisher', country=country, year_began=1939)
    series = Series.objects.create(
        name='Topic test series', sort_name='Topic test series',
        publisher=publisher, country=country, language=language,
        year_began=1939)
    issue = Issue.objects.create(series=series, number='1', sort_code=1)
    story_type = StoryType.objects.get_or_create(
        name='topic-test', defaults={'sort_code': 99070})[0]
    story = Story.objects.create(issue=issue, type=story_type,
                                 sequence_number=0)
    character = Character.objects.create(
        name='Topic test character', sort_name='Topic test character',
        language=language)
    group = Group.objects.create(
        name='Topic test group', sort_name='Topic test group',
        language=language)
    feature = Feature.objects.create(
        name='Topic test feature', sort_name='Topic test feature',
        language=language,
        feature_type=FeatureType.objects.create(name='topic-test'))
    printer = Printer.objects.create(name='Topic test printer',
                                     country=country)
    return {
        'story': story, 'issue': issue, 'series': series,
        'feature': feature, 'character': character, 'group': group,
        'publisher': publisher,
        'indicia_publisher': IndiciaPublisher.objects.create(
            name='Topic test indicia publisher', parent=publisher,
            country=country),
        'brand_group': BrandGroup.objects.create(
            name='Topic test brand group', parent=publisher),
        'brand': Brand.objects.create(name='Topic test brand'),
        'printer': printer,
        'indicia_printer': IndiciaPrinter.objects.create(
            name='Topic test indicia printer', parent=printer,
            country=country)}


def _tag(record, *keywords):
    """
    Tags the record with the keywords and returns their tags by name.
    """
    record.keywords.add(*keywords)
    return {tag.name: tag for tag in Tag.objects.filter(name__in=keywords)}


def _language(code):
    """
    Returns the language with the code, created if the table lacks it.
    """
    return Language.objects.get_or_create(code=code,
                                          defaults={'name': code})[0]


def _name_pairs(topic):
    """
    Returns the pairs (keyword, language code) of the active names, None
    for every language.
    """
    return {(name.keyword.name,
             name.language.code if name.language else None)
            for name in topic.active_names()}


def _admin_data(names, topic=None, initial=0, **fields):
    """
    Returns the POST data of the admin form of a topic with its names.

    Each name is a tuple (keyword, language, official) and, for a name
    already saved, its id as a fourth item.
    """
    data = {'name': 'Kryptonians', 'disambiguation': '', 'topic_type': '',
            'notes': '', '_save': 'Save',
            'topic_names-TOTAL_FORMS': len(names),
            'topic_names-INITIAL_FORMS': initial,
            'topic_names-MIN_NUM_FORMS': 0,
            'topic_names-MAX_NUM_FORMS': 1000}
    data.update(fields)
    for index, name in enumerate(names):
        prefix = 'topic_names-%d-' % index
        keyword, language, official = name[:3]
        data[prefix + 'keyword'] = keyword.id
        data[prefix + 'language'] = language.id if language else ''
        if official:
            data[prefix + 'is_official_name'] = 'on'
        if len(name) > 3:
            data[prefix + 'id'] = name[3].id
            data[prefix + 'topic'] = topic.id
    return data


def _form_errors(response):
    """
    Returns the errors of the topic names shown by the admin form.
    """
    formset = response.context['inline_admin_formsets'][0].formset
    return ([error for errors in formset.errors
             for error in errors.get('keyword', [])],
            formset.non_form_errors())


def test_migration_loads_the_topic_types(db):
    """
    The migration loads the thirteen types into an empty table and leaves
    a table with rows as it is.
    """
    migration = importlib.import_module('apps.gcd.migrations.0077_add_topic')
    TopicType.objects.all().delete()

    migration.load_topic_types(apps, None)
    assert [topic_type.name
            for topic_type in TopicType.objects.all()] == TYPE_NAMES
    TopicType.objects.filter(name='Other').delete()
    migration.load_topic_types(apps, None)
    assert TopicType.objects.count() == 12


def test_types_answer_their_question(topic_types):
    """
    Locations, Periods, Audiences and Collecting terms each answer a
    question of their own; the other types say what the story is about.
    """
    assert list(topic_types) == TYPE_NAMES
    questions = {name: topic_type.get_question_display()
                 for name, topic_type in topic_types.items()}
    assert questions.pop('Locations') == 'Where is the story set?'
    assert questions.pop('Periods') == 'When is the story set?'
    assert questions.pop('Audiences') == 'Who is the comic for?'
    assert questions.pop('Collecting terms') == 'What kind of comic is it?'
    assert set(questions.values()) == {'What is the story about?'}
    assert topic_types['Locations'].question == TopicQuestion.PLACE
    assert str(topic_types['Locations']) == 'Locations'


def test_names_in_every_language_and_in_one(topic_types, catalog):
    """
    Kryptonians has two English names for every language and one name
    each for the German and the Italian comics; deleted names are not
    active.
    """
    tags = _tag(catalog['story'], 'Kryptonians', 'Kryptonian', 'Kryptonier',
                'kryptoniani', 'Kryptonains')
    kryptonians = Topic.objects.create(
        name='Kryptonians', topic_type=topic_types['Peoples and species'])
    for keyword, code in (('Kryptonians', None), ('Kryptonian', None),
                          ('Kryptonier', 'de'), ('kryptoniani', 'it')):
        TopicNameDetail.objects.create(
            topic=kryptonians, keyword=tags[keyword],
            language=_language(code) if code else None)
    TopicNameDetail.objects.create(topic=kryptonians, deleted=True,
                                   keyword=tags['Kryptonains'])

    assert _name_pairs(kryptonians) == {
        ('Kryptonians', None), ('Kryptonian', None), ('Kryptonier', 'de'),
        ('kryptoniani', 'it')}
    # the collation of the database ignores case
    assert [name.keyword.name for name in kryptonians.active_names()] == [
        'Kryptonian', 'kryptoniani', 'Kryptonians', 'Kryptonier']
    name = kryptonians.active_names().get(keyword=tags['Kryptonier'])
    assert str(name) == 'Kryptonians - Kryptonier'


def test_page_name_and_str(db):
    """
    The header of the topic page shows the name, the admin shows the
    disambiguation too.
    """
    planet = Topic.objects.create(name='Krypton', disambiguation='planet')
    kree = Topic.objects.create(name='Kree')

    assert planet.object_page_name() == 'Krypton'
    assert str(planet) == 'Krypton [planet]'
    assert str(kree) == 'Kree'


@pytest.mark.parametrize('record', RECORDS)
def test_keyword_on_each_kind_of_record_is_used(catalog, record):
    """
    A keyword on a record that is not deleted is used, for each of the
    twelve kinds of records with keywords.
    """
    tag = _tag(catalog[record], 'Kree')['Kree']

    assert keyword_is_used(tag)


def test_keyword_only_on_a_deleted_record_is_not_used(catalog):
    """
    A keyword whose only record is deleted is not used.
    """
    story = catalog['story']
    tag = _tag(story, 'Kree')['Kree']
    story.deleted = True
    story.save()

    assert not keyword_is_used(tag)


def test_keyword_of_a_collection_only_is_not_used(catalog):
    """
    A keyword used only as a label of a my.comics collection, or on no
    record at all, is not used.
    """
    user = User.objects.create_user('topic_test_collector')
    Collector.objects.create_collector(
        user, grade_system=ConditionGradeScale.objects.create(
            name='Topic test scale'),
        default_language=catalog['series'].language)
    collection = user.collector.default_have_collection
    collection.keywords.add('my label')

    assert not keyword_is_used(Tag.objects.get(name='my label'))
    assert not keyword_is_used(Tag.objects.create(name='never used'))


def test_topics_with_keyword_skips_deleted_names_and_topics(catalog):
    """
    Only an active name of a topic that is not deleted keeps a keyword; a
    keyword in two languages of one topic gives the topic once.
    """
    tags = _tag(catalog['story'], 'Kree', 'Kree Empire', 'Skrulls')
    kree = Topic.objects.create(name='Kree')
    TopicNameDetail.objects.create(topic=kree, keyword=tags['Kree'])
    TopicNameDetail.objects.create(topic=kree, keyword=tags['Kree'],
                                   language=_language('it'))
    TopicNameDetail.objects.create(topic=kree, keyword=tags['Kree Empire'],
                                   deleted=True)
    skrulls = Topic.objects.create(name='Skrulls', deleted=True)
    TopicNameDetail.objects.create(topic=skrulls, keyword=tags['Skrulls'])

    assert list(topics_with_keyword(tags['Kree'])) == [kree]
    assert not topics_with_keyword(tags['Kree Empire']).exists()
    assert not topics_with_keyword(tags['Skrulls']).exists()


@pytest.mark.parametrize('deleted', [False, True])
def test_keyword_of_a_name_cannot_be_deleted(catalog, deleted):
    """
    The keyword of a name, active or deleted, cannot be deleted.
    """
    tag = _tag(catalog['story'], 'Kree')['Kree']
    TopicNameDetail.objects.create(topic=Topic.objects.create(name='Kree'),
                                   keyword=tag, deleted=deleted)

    with pytest.raises(ProtectedError):
        with transaction.atomic():
            tag.delete()
    assert Tag.objects.filter(id=tag.id).exists()


def test_topics_and_types_are_in_the_admin():
    """
    The staff edit the types and the topics in the admin, the names of a
    topic in its own form.
    """
    assert isinstance(admin.site._registry[TopicType], TopicTypeAdmin)
    topic_admin = admin.site._registry[Topic]
    assert isinstance(topic_admin, TopicAdmin)
    assert topic_admin.inlines == (TopicNameDetailInline,)


def test_admin_adds_a_topic_with_its_names(admin_client, topic_types,
                                           catalog):
    """
    The add page shows the form, and a topic with one official name and
    names in two languages is saved.
    """
    tags = _tag(catalog['character'], 'Kryptonians', 'Kryptonier')
    german = _language('de')

    assert admin_client.get(ADD_URL).status_code == 200
    response = admin_client.post(ADD_URL, _admin_data(
        [(tags['Kryptonians'], None, True), (tags['Kryptonier'], german,
                                             False)],
        topic_type=topic_types['Peoples and species'].id))

    assert response.status_code == 302
    topic = Topic.objects.get(name='Kryptonians')
    assert topic.topic_type.name == 'Peoples and species'
    assert topic.active_names().get(is_official_name=True).keyword == \
        tags['Kryptonians']
    assert _name_pairs(topic) == {('Kryptonians', None),
                                  ('Kryptonier', 'de')}


def test_admin_refuses_an_unused_keyword(admin_client, catalog):
    """
    A keyword that tags no record is not a name.
    """
    tag = Tag.objects.create(name='Kryptonians')

    response = admin_client.post(ADD_URL,
                                 _admin_data([(tag, None, True)]))

    assert response.status_code == 200
    assert _form_errors(response)[0] == ['The keyword tags no record.']
    assert not Topic.objects.exists()


def test_admin_refuses_a_keyword_of_another_topic(admin_client, catalog):
    """
    A keyword that is an active name of another topic is refused, also in
    another language.
    """
    tag = _tag(catalog['story'], 'Kree')['Kree']
    TopicNameDetail.objects.create(topic=Topic.objects.create(name='Kree'),
                                   keyword=tag)

    response = admin_client.post(ADD_URL, _admin_data(
        [(tag, _language('it'), True)], name='Kree [aliens]'))

    assert response.status_code == 200
    assert _form_errors(response)[0] == [
        'The keyword is a name of another topic.']
    assert Topic.objects.count() == 1


def test_admin_refuses_a_keyword_twice_in_one_language(admin_client,
                                                       catalog):
    """
    The same keyword twice with the same language is refused.
    """
    tag = _tag(catalog['story'], 'Kree')['Kree']

    response = admin_client.post(ADD_URL, _admin_data(
        [(tag, None, True), (tag, None, False)], name='Kree'))

    assert response.status_code == 200
    assert _form_errors(response)[0] == [
        'The keyword is already a name in this language.']


@pytest.mark.parametrize('official', [(False, False), (True, True)])
def test_admin_wants_one_official_name(admin_client, catalog, official):
    """
    A topic with no official name, or with two, is refused.
    """
    tags = _tag(catalog['story'], 'Kree', 'Kree Empire')

    response = admin_client.post(ADD_URL, _admin_data(
        [(tags['Kree'], None, official[0]),
         (tags['Kree Empire'], None, official[1])], name='Kree'))

    assert response.status_code == 200
    assert list(_form_errors(response)[1]) == [
        'A topic has exactly one official name.']
    assert not Topic.objects.exists()


def test_admin_marks_a_removed_name_deleted(admin_client, catalog):
    """
    A name removed in the admin stays as a deleted name, the change page
    no longer shows it, and its keyword is free for another topic.
    """
    tags = _tag(catalog['story'], 'Kree', 'Kree Empire')
    kree = Topic.objects.create(name='Kree')
    official = TopicNameDetail.objects.create(
        topic=kree, keyword=tags['Kree'], is_official_name=True)
    empire = TopicNameDetail.objects.create(topic=kree,
                                            keyword=tags['Kree Empire'])
    data = _admin_data([(tags['Kree'], None, True, official),
                        (tags['Kree Empire'], None, False, empire)],
                       topic=kree, initial=2, name='Kree')
    data['topic_names-1-DELETE'] = 'on'

    response = admin_client.post(CHANGE_URL % kree.id, data)

    assert response.status_code == 302
    empire.refresh_from_db()
    assert empire.deleted
    assert list(kree.active_names()) == [official]
    assert not topics_with_keyword(tags['Kree Empire']).exists()
    response = admin_client.get(CHANGE_URL % kree.id)
    formset = response.context['inline_admin_formsets'][0].formset
    assert [form.instance for form in formset.initial_forms] == [official]
