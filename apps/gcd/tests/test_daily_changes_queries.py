# -*- coding: utf-8 -*-
"""
The page of the changes of a day runs as many queries for many changed
features, characters and groups as for one of each, and shows each of
them with its name and its language.
"""
from datetime import date, datetime, time

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.gcd.models import Publisher
from apps.gcd.models.feature import FeatureType
from apps.gcd.tests.test_character_list_queries import FEW, MANY, \
                                                      MANY_ROWS, _character, \
                                                      _feature, _group
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, CharacterRevision, \
                           FeatureRevision, GroupRevision, PublisherRevision
from apps.stddata.models import Country

# the day of the changes of each set
DAYS = {FEW: date(2025, 3, 14), MANY: date(2025, 3, 15)}


def _change(editor, day, revision_class, change_type, **fields):
    """
    Create a changeset of the editor with one revision of revision_class
    on the given fields, and mark it approved at noon of the day.
    """
    change = Changeset.objects.create(state=states.OPEN, indexer=editor,
                                      change_type=CTYPES[change_type])
    revision_class.objects.create(changeset=change, **fields)
    Changeset.objects.filter(id=change.id).update(
        state=states.APPROVED,
        modified=timezone.make_aware(datetime.combine(day, time(12))))


def build_day(set_name, rows, editor):
    """
    Create one publisher and `rows` features, characters and groups, each
    with its own language (each feature also with its own feature type),
    and for each of them a changeset of the editor approved on the day of
    the set. The publisher puts the list of publishers on the page too,
    so that its queries count as well. Return the rows.
    """
    day = DAYS[set_name]
    country = Country.objects.create(code='r%s' % set_name[0].lower(),
                                     name='Country Day %s' % set_name)
    publisher = Publisher.objects.create(
        name='Publisher Day %s' % set_name, country=country,
        year_began=1950)
    _change(editor, day, PublisherRevision, 'publisher',
            publisher=publisher, name=publisher.name, country=country)
    shown = []
    for row in range(rows):
        label = 'Day %s %d' % (set_name, row)
        feature, _ = _feature(
            label, FeatureType.objects.create(name='Type %s' % label))
        character, _ = _character(label)
        group, _ = _group(label)
        _change(editor, day, FeatureRevision, 'feature', feature=feature,
                name=feature.name, language=feature.language, genre='',
                feature_type=feature.feature_type)
        _change(editor, day, CharacterRevision, 'character',
                character=character, name=character.name,
                language=character.language)
        _change(editor, day, GroupRevision, 'group', group=group,
                name=group.name, language=group.language)
        shown.append({'feature': feature, 'character': character,
                      'group': group})
    return shown


@pytest.fixture
def days(db):
    """
    A day with one changed row of each kind and a day with several.
    """
    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    editor = User.objects.create_user('daily_editor')
    return {FEW: build_day(FEW, 1, editor),
            MANY: build_day(MANY, MANY_ROWS, editor)}


def get_day(client, set_name):
    """Return the text of the changes page of the set's day and queries."""
    url = reverse('changes_by_date',
                  kwargs={'show_date': DAYS[set_name].isoformat()})
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def test_daily_changes_queries_do_not_grow_with_rows(client, days):
    """
    The day with several changed features, characters and groups runs as
    many queries as the day with one of each.
    """
    # the first page of the run also fills the caches of the site, with
    # queries that no later page makes
    get_day(client, FEW)
    _, few_queries = get_day(client, FEW)
    _, many_queries = get_day(client, MANY)

    assert many_queries == few_queries


def test_daily_changes_shows_every_row(client, days):
    """
    Each changed feature is listed with its name, the name of its
    language and the first letter of its feature type, as the feature
    type is not the first one; each changed character and group with its
    name and, after it, the name of its language.
    """
    content, _ = get_day(client, MANY)

    for row in days[MANY]:
        feature = row['feature']
        assert '>%s (%s) [%s]</a>' % (feature.name, feature.language.name,
                                      feature.feature_type.name[0]) \
            in content
        for kind in ('character', 'group'):
            record = row[kind]
            assert '%s</a> (%s)' % (record.name, record.language.name) \
                in content


def test_daily_changes_shows_features_without_publishers(client, db):
    """
    On a day with a changed feature and no changed publisher, the page
    shows its list of features, which the link "Features (1)" at the top
    points to, with the name of the feature. The feature type with id 1
    is made first, so that the type of the feature is not the first one
    also when this test runs alone on a new test database.
    """
    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    editor = User.objects.create_user('daily_feature_editor')
    day = date(2025, 3, 16)
    FeatureType.objects.get_or_create(id=1, defaults={'name': 'Feature'})
    feature, _ = _feature('Day Alone', FeatureType.objects.create(
        name='Type Day Alone'))
    _change(editor, day, FeatureRevision, 'feature', feature=feature,
            name=feature.name, language=feature.language, genre='',
            feature_type=feature.feature_type)

    response = client.get(reverse('changes_by_date',
                                  kwargs={'show_date': day.isoformat()}))

    assert response.status_code == 200
    content = response.content.decode()
    assert 'href="#Features"' in content
    assert '<a id="Features"></a>' in content
    assert '>%s (%s) [%s]</a>' % (feature.name, feature.language.name,
                                  feature.feature_type.name[0]) in content
    assert '<a id="Publishers"></a>' not in content
