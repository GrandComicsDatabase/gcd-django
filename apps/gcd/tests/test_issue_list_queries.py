# -*- coding: utf-8 -*-
"""
The issue lists of a character, a group, a feature, a creator, a
character in a feature and the issues of a series with text credits to
migrate run as many queries for many rows as for few rows, as a list
and as a grid of covers, and each row still shows the country of its
publisher, the name of an unnamed variant with its publisher code
number and, in the grid, the active cover of the issue or of its base
issue.
"""
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CharacterNameDetail, CreditType,
                             GroupNameDetail, Issue, Publisher, Series,
                             Story, StoryCharacter, StoryCredit,
                             StoryGroup, StoryType)
from apps.gcd.models.character import Character, Group
from apps.gcd.models.cover import ZOOM_MEDIUM, Cover
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
from apps.gcd.models.issue import CodeNumberType, PublisherCodeNumber
from apps.gcd.views.covers import get_image_tag
from apps.stddata.models import Country, Date, Language, Script

FEW_GROUPS = 1
MANY_GROUPS = 4
SCRIPT = 1
# the pages that show the publisher of each row, by URL name
PUBLISHER_PAGES = ['character_issues', 'group_issues', 'feature_issues',
                   'creator_issues', 'character_issues_per_feature']
PAGES = PUBLISHER_PAGES + ['series_migrate']
DISPLAYS = ['list', 'grid']


def _issue_rows(label, rows, shared_series=False):
    """
    Create `rows` groups of issues under one character, one group, one
    feature and one creator, and return the addresses of their pages and
    what each group shows.

    Each group has its own country, publisher and series (one series for
    all groups with shared_series, as the page of the issues to migrate
    shows one series), a base issue with an active and a deleted cover,
    and an unnamed variant of it that shows the cover of the base issue,
    with one active and one deleted type-1 publisher code number. Both
    issues have a comic sequence with the character, the group and the
    feature, credited to the creator and with a text script credit.
    """
    language = Language.objects.create(code='q%s' % label[0].lower(),
                                       name='Language %s' % label)
    character = Character.objects.create(
        name='Character %s' % label, sort_name='Character %s' % label,
        language=language)
    character_name = CharacterNameDetail.objects.create(
        name=character.name, sort_name=character.name, character=character)
    group = Group.objects.create(name='Group %s' % label,
                                 sort_name='Group %s' % label,
                                 language=language)
    group_name = GroupNameDetail.objects.create(
        name=group.name, sort_name=group.name, group=group)
    feature = Feature.objects.create(
        name='Feature %s' % label, sort_name='Feature %s' % label,
        genre='', language=language, notes='',
        feature_type=FeatureType.objects.create(
            name='Feature Type %s' % label))
    feature_name = FeatureNameDetail.objects.create(
        feature=feature, name=feature.name, sort_name=feature.name,
        is_official_name=True)
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK, defaults={'code': 'Latn',
                                      'number': Script.LATIN_PK,
                                      'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name='Creator %s' % label,
        sort_name='Creator %s' % label,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    creator_name = CreatorNameDetail.objects.create(
        name=creator.gcd_official_name, creator=creator, in_script=script,
        is_official_name=True)
    credit_type = CreditType.objects.get_or_create(
        id=SCRIPT, defaults={'name': 'script', 'sort_code': SCRIPT})[0]
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Test Code'})[0]
    comic_story = StoryType.objects.get(name='comic story')

    groups = []
    series = None
    for row in range(rows):
        row_label = '%s %d' % (label, row)
        country = Country.objects.create(
            code='%s%d' % (label[0].lower(), row),
            name='Country %s' % row_label)
        if series is None or not shared_series:
            publisher = Publisher.objects.create(
                name='Publisher %s' % row_label, country=country,
                year_began=1950)
            series = Series.objects.create(
                name='Series %s' % row_label,
                sort_name='Series %s' % row_label, year_began=1950,
                country=country, language=language, publisher=publisher,
                is_comics_publication=True, has_gallery=False,
                publication_dates='1950')
        base_issue = Issue.objects.create(
            number=str(row + 1), series=series, sort_code=2 * row,
            publication_date='1950', key_date='1950-01-00')
        # the deleted cover comes first in the order of the covers, so a
        # page that does not leave it out shows it
        deleted_cover = Cover.objects.create(issue=base_issue, deleted=True)
        cover = Cover.objects.create(issue=base_issue)
        # an unnamed variant without an image of its own: it shows the
        # cover of its base issue
        variant = Issue.objects.create(
            number=str(row + 1), series=series, sort_code=2 * row + 1,
            variant_of=base_issue, variant_cover_status=1,
            publication_date='1950', key_date='1950-01-00')
        PublisherCodeNumber.objects.create(
            issue=variant, number_type=code_type, number='C-%s' % row_label)
        PublisherCodeNumber.objects.create(
            issue=variant, number_type=code_type,
            number='Old %s' % row_label, deleted=True)
        for issue in [base_issue, variant]:
            story = Story.objects.create(
                issue=issue, sequence_number=0, type=comic_story,
                title='Story %s' % row_label,
                script='Text Writer %s' % row_label)
            story.feature_name.add(feature_name)
            StoryCharacter.objects.create(story=story,
                                          character=character_name)
            StoryGroup.objects.create(story=story, group_name=group_name)
            StoryCredit.objects.create(creator=creator_name, story=story,
                                       credit_type=credit_type)
        groups.append({'country': country.name,
                       'code': '[unnamed variant] (C-%s)' % row_label,
                       'deleted_code': 'Old %s' % row_label,
                       'cover': cover, 'deleted_cover': deleted_cover})
    urls = {
        'character_issues': reverse('character_issues', kwargs={
          'character_id': character.id}),
        'group_issues': reverse('group_issues', kwargs={
          'group_id': group.id}),
        'feature_issues': reverse('feature_issues', kwargs={
          'feature_id': feature.id}),
        'creator_issues': reverse('creator_issues', kwargs={
          'creator_id': creator.id}),
        'character_issues_per_feature': reverse(
          'character_issues_per_feature', kwargs={
            'character_id': character.id, 'feature_id': feature.id}),
        'series_migrate': reverse('series_migrate', kwargs={
          'series_id': series.id}),
    }
    return urls, groups


@pytest.fixture
def issue_sets(db):
    """
    Return the pages and groups of a set with one group of issues and of
    a set with several, for each page; the page of the issues to migrate
    reads sets whose groups share one series.
    """
    few = _issue_rows('Few', FEW_GROUPS)
    many = _issue_rows('Many', MANY_GROUPS)
    few_migrate = _issue_rows('Xfew', FEW_GROUPS, shared_series=True)
    many_migrate = _issue_rows('Ymany', MANY_GROUPS, shared_series=True)

    def pages(page):
        """Return the few and the many set of the page."""
        if page == 'series_migrate':
            sets = [few_migrate, many_migrate]
        else:
            sets = [few, many]
        return [(urls[page], groups) for urls, groups in sets]
    return pages


def _get(client, url, display):
    """Return the text of the page as list or grid and its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, {'display': display})
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def _cover_src(cover):
    """Return the image address the grid gives to the cover."""
    tag = get_image_tag(cover, alt_text='', zoom_level=ZOOM_MEDIUM)
    return re.search(r'src="([^"]+)"', tag).group(1)


@pytest.mark.parametrize('display', DISPLAYS)
@pytest.mark.parametrize('page', PAGES)
def test_issue_list_queries_do_not_grow_with_rows(client, issue_sets, page,
                                                  display):
    """
    The page with several groups of issues runs as many queries as the
    page with one group.
    """
    (few_url, _), (many_url, _) = issue_sets(page)
    # the first page of the run also fills the caches of Django, with
    # queries that no later page makes
    _get(client, few_url, display)
    _, few_queries = _get(client, few_url, display)
    _, many_queries = _get(client, many_url, display)

    assert many_queries == few_queries


@pytest.mark.parametrize('display', DISPLAYS)
@pytest.mark.parametrize('page', PAGES)
def test_issue_list_shows_every_row(client, settings, issue_sets, page,
                                    display):
    """
    Every row shows the country of its publisher where the page has the
    Publisher column, the unnamed variant with its active publisher code
    number and never the deleted one, and in the grid the active cover
    of the base issue for the base issue and for its variant, never the
    deleted cover.
    """
    settings.FAKE_IMAGES = False
    for url, groups in issue_sets(page):
        content, _ = _get(client, url, display)
        for group in groups:
            if page in PUBLISHER_PAGES:
                assert 'title="%s"' % group['country'] in content
            assert group['code'] in content
            assert group['deleted_code'] not in content
            if display == 'grid':
                assert content.count(_cover_src(group['cover'])) == 2
                assert '/%d.jpg' % group['deleted_cover'].id \
                    not in content


@pytest.mark.parametrize('display', DISPLAYS)
@pytest.mark.parametrize('page', PAGES)
def test_issue_list_other_code_type_and_cover_order(client, settings, db,
                                                    page, display):
    """
    A code number of another type does not hide the one type-1 code
    number of the unnamed variant, and the grid shows the cover of the
    base issue with the lowest position, for the base issue and its
    variant, even when it was made after the other cover.
    """
    settings.FAKE_IMAGES = False
    urls, groups = _issue_rows('Other', 1, shared_series=True)
    group = groups[0]
    base_issue = group['cover'].issue
    variant = Issue.objects.get(variant_of=base_issue)
    other_type = CodeNumberType.objects.get_or_create(
        id=2, defaults={'name': 'Other Test Code'})[0]
    PublisherCodeNumber.objects.create(issue=variant, number_type=other_type,
                                       number='Other type code')
    # the cover made later comes first by its position
    Cover.objects.filter(id=group['cover'].id).update(position=1)
    first_cover = Cover.objects.create(issue=base_issue, position=0)

    content, _ = _get(client, urls[page], display)

    assert group['code'] in content
    if display == 'grid':
        # the grid shows the first cover of the issue, for the base
        # issue and for its variant
        assert content.count(_cover_src(first_cover)) == 2
        assert '/%d.jpg' % group['cover'].id not in content
