# -*- coding: utf-8 -*-
"""The feature that a feature logo gives to a sequence, through the forms.

The help text of Feature logo says: "The feature corresponding to the
selected feature logos will be added automatically." So no sequence has a
logo without a feature name. The logo of a translated feature holds one
name for each language; the sequence takes that of its series.
"""

import re

import pytest
from django.contrib.auth.models import Permission
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (
    Feature, FeatureLogo, FeatureNameDetail, FeatureType, Series, StoryType)
from apps.oi.models import CTYPES, StoryRevision
from apps.stddata.models import Language

pytestmark = pytest.mark.django_db


@pytest.fixture
def issue_revision(client, any_edit_story_rev):
    """Return a reserved issue; the client is the holder.

    An exception in a view answers with status 500, as on the site.
    """
    changeset = any_edit_story_rev.changeset
    # the pages of a change name what it edits
    changeset.change_type = CTYPES['issue']
    changeset.save()
    changeset.indexer.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_reserve'))
    client.force_login(changeset.indexer)
    client.raise_request_exception = False
    return changeset.issuerevisions.get()


def language(code):
    """Return the language of the code."""
    return Language.objects.get_or_create(
      code=code, defaults={'name': 'Language ' + code})[0]


def make_logo(*codes):
    """Return a logo with the name of one feature for each language code.

    It holds only the names, as every logo made with the logo form.
    """
    feature_type = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'feature'})[0]
    logo = FeatureLogo.objects.create(name='Test Logo', sort_name='Test Logo',
                                      generic=True)
    for code in codes:
        feature = Feature.objects.create(
          name='Feature ' + code, sort_name='Feature ' + code, genre='',
          notes='', language=language(code), feature_type=feature_type)
        logo.feature_name.add(FeatureNameDetail.objects.create(
          feature=feature, name='Name ' + code, sort_name='Name ' + code,
          is_official_name=True))
    return logo


def post_data(logo, code):
    """Return a valid sequence with the logo in a series of the language."""
    data = {'sequence_number': '2',
            'language_code': code,
            'type': StoryType.objects.get(name='comic story').id,
            'title': 'New Sequence',
            'page_count': '8',
            'feature_logo': [logo.id],
            'save': 'Save'}
    for credit in ('script', 'pencils', 'inks', 'colors', 'letters',
                   'editing'):
        data['no_' + credit] = 'on'
    for prefix in ('story_credit_revisions', 'story_character_revisions',
                   'story_group_revisions'):
        data[prefix + '-TOTAL_FORMS'] = '0'
        data[prefix + '-INITIAL_FORMS'] = '0'
    return data


def set_language(series, code):
    """Give the series the language of the code."""
    series.language = language(code)
    series.save()


def names_after_add(client, issue_revision, logo):
    """Add a sequence with the logo; return its names of features."""
    code = issue_revision.series.language.code
    response = client.post(
      reverse('add_story', kwargs={
        'issue_revision_id': issue_revision.id,
        'changeset_id': issue_revision.changeset_id}),
      post_data(logo, code))

    assert response.status_code == 302
    added = issue_revision.changeset.storyrevisions.get(title='New Sequence')
    assert list(added.feature_logo.all()) == [logo]
    return sorted(added.feature_name.values_list('name', flat=True))


def names_after_edit(client, issue_revision, logo):
    """Choose the logo in a sequence that exists; return its names."""
    story = issue_revision.changeset.storyrevisions.get()
    response = client.post(
      reverse('process_revision', kwargs={'model_name': 'story',
                                          'id': story.id}),
      post_data(logo, issue_revision.series.language.code))

    assert response.status_code == 302
    assert list(story.feature_logo.all()) == [logo]
    return sorted(story.feature_name.values_list('name', flat=True))


both_forms = pytest.mark.parametrize('names_after', [
  names_after_add, names_after_edit])


@both_forms
@pytest.mark.parametrize('series, logo, names', [
  # the logo gives the name of its feature
  ('en', ['en'], ['Name en']),
  # of a translated logo, only the name of the language of the series
  ('en', ['de', 'en'], ['Name en']),
  # the list of logos also offers features without a language
  ('en', ['zxx'], ['Name zxx']),
  # a series without a language offers the logos of every language
  ('zxx', ['en'], ['Name en']),
  ('und', ['en'], ['Name en']),
])
def test_logo_gives_its_feature(client, issue_revision, names_after, series,
                                logo, names):
    """The sequence is saved with the name of the feature of the logo."""
    set_language(issue_revision.series, series)

    assert names_after(client, issue_revision, make_logo(*logo)) == names


@both_forms
def test_logo_in_an_issue_moved_to_another_language(
      client, issue_revision, names_after):
    """The new series counts when the same change moves the issue."""
    set_language(issue_revision.series, 'en')
    series = Series.objects.get(pk=issue_revision.series_id)
    series.pk = None
    set_language(series, 'de')
    issue_revision.series = series
    issue_revision.save()

    assert names_after(client, issue_revision,
                       make_logo('de', 'en')) == ['Name de']


@both_forms
def test_logo_of_several_languages_needs_the_feature(
      client, issue_revision, names_after):
    """No language of the series tells which feature of the logo to take.

    The form asks for it, and saves the one that the user selects.
    """
    set_language(issue_revision.series, 'zxx')
    logo = make_logo('de', 'en')
    if names_after is names_after_add:
        url = reverse('add_story', kwargs={
          'issue_revision_id': issue_revision.id,
          'changeset_id': issue_revision.changeset_id})
    else:
        url = reverse('process_revision', kwargs={
          'model_name': 'story',
          'id': issue_revision.changeset.storyrevisions.get().id})
    data = post_data(logo, 'zxx')
    response = client.post(url, data)

    assert response.status_code == 200
    assert response.context['form'].non_field_errors() == [
      'The feature logo "Test Logo" has features in several languages, '
      'select the feature as well.']
    assert not logo.storyrevision_set.exists()

    name = logo.feature_name.get(name='Name en')
    response = client.post(url, dict(data, feature_name=[name.id]))

    assert response.status_code == 302
    assert list(logo.storyrevision_set.get().feature_name.all()) == [name]


@both_forms
def test_issue_moved_while_the_form_is_open_needs_the_feature(
      client, issue_revision, names_after):
    """The check of the logo takes the series that the save takes.

    The form is open on an Italian series; in another tab the same change
    moves the issue to an English series (Move Issue). The page still
    sends the Italian code. The logo has an Italian and a German name, no
    English one, so the save would add no name: the form asks for it.
    """
    set_language(issue_revision.series, 'it')
    if names_after is names_after_add:
        url = reverse('add_story', kwargs={
          'issue_revision_id': issue_revision.id,
          'changeset_id': issue_revision.changeset_id})
        page = client.get(url, {'added_sequence_number': '2'})
    else:
        story = issue_revision.changeset.storyrevisions.get()
        url = reverse('process_revision', kwargs={'model_name': 'story',
                                                  'id': story.id})
        page = client.get(reverse('edit_revision', kwargs={
          'model_name': 'story', 'id': story.id}))
    rendered = re.search(r'name="language_code" value="([^"]*)"',
                         page.content.decode())
    assert rendered.group(1) == 'it'
    series = Series.objects.get(pk=issue_revision.series_id)
    series.pk = None
    set_language(series, 'en')
    issue_revision.series = series
    issue_revision.save()
    logo = make_logo('de', 'it')

    response = client.post(url, post_data(logo, rendered.group(1)))

    assert response.status_code == 200
    assert response.context['form'].non_field_errors() == [
      'The feature logo "Test Logo" has features in several languages, '
      'select the feature as well.']
    assert not logo.storyrevision_set.exists()


def test_edit_form_of_a_moved_issue_lists_the_new_language(
      client, issue_revision):
    """Edit Sequence offers the logos of the new series, as Add Sequence."""
    set_language(issue_revision.series, 'en')
    series = Series.objects.get(pk=issue_revision.series_id)
    series.pk = None
    set_language(series, 'de')
    issue_revision.series = series
    issue_revision.save()
    story = issue_revision.changeset.storyrevisions.get()
    add = client.get(
      reverse('add_story', kwargs={
        'issue_revision_id': issue_revision.id,
        'changeset_id': issue_revision.changeset_id}),
      {'added_sequence_number': '2'})
    edit = client.get(reverse('edit_revision', kwargs={
      'model_name': 'story', 'id': story.id}))

    assert [page.status_code for page in (add, edit)] == [200, 200]
    assert [page.context['form'].fields['language_code'].initial
            for page in (add, edit)] == ['de', 'de']


LETTERS = 'Select the correct feature logo for a letters page.'
COLUMN = 'Select the correct feature logo for an in-house column.'
WRONG = 'Incorrect feature logo for this sequence.'


@pytest.mark.parametrize('sequence, feature_type, error', [
  ('comic story', 1, None),
  ('comic story', 2, WRONG),
  ('comic story', 3, WRONG),
  ('comic story', 4, WRONG),
  ('letters page', 2, None),
  ('letters page', 1, LETTERS),
  ('in-house column', 4, None),
  ('in-house column', 1, COLUMN),
  ('advertisement', 3, None),
  ('advertisement', 2, WRONG),
])
def test_logo_fits_the_type_of_the_sequence(client, issue_revision, sequence,
                                            feature_type, error):
    """A letters page or a column takes only its logos, and no other type
    takes them; the logo of an advertisement goes only there."""
    logo = make_logo('en')
    Feature.objects.filter(feature_names__featurelogo=logo).update(
      feature_type=FeatureType.objects.get_or_create(
        id=feature_type, defaults={'name': 'type %d' % feature_type})[0])
    set_language(issue_revision.series, 'en')
    data = dict(post_data(logo, 'en'),
                type=StoryType.objects.get(name__startswith=sequence).id)

    response = client.post(reverse('add_story', kwargs={
      'issue_revision_id': issue_revision.id,
      'changeset_id': issue_revision.changeset_id}), data)

    if error:
        assert response.status_code == 200
        assert error in response.context['form'].non_field_errors()
    else:
        assert response.status_code == 302, response.context['form'].errors


@both_forms
def test_queries_do_not_grow_with_the_logos(client, issue_revision,
                                            names_after):
    """Four logos take as many queries as two, also with more languages."""
    set_language(issue_revision.series, 'en')
    if names_after is names_after_add:
        url = reverse('add_story', kwargs={
          'issue_revision_id': issue_revision.id,
          'changeset_id': issue_revision.changeset_id})
    else:
        url = reverse('process_revision', kwargs={
          'model_name': 'story',
          'id': issue_revision.changeset.storyrevisions.get().id})
    counts = []
    # the first request also fills the caches of the site
    for number, codes in ((2, 'en de'), (2, 'en de'), (4, 'en de fr it')):
        logos = [make_logo(*codes.split()) for _ in range(number)]
        data = dict(post_data(logos[0], 'en'),
                    feature_logo=[logo.id for logo in logos])
        before = transaction.savepoint()
        with CaptureQueriesContext(connection) as queries:
            response = client.post(url, data)
        # each sequence of the issue takes a query when one is added
        transaction.savepoint_rollback(before)
        assert response.status_code == 302, response.context['form'].errors
        counts.append(len(queries))

    assert counts[1] == counts[2]


def test_submit_queries_do_not_grow_with_the_feature_names(
      client, issue_revision):
    """Submit of a sequence with four logos takes as many queries as two.

    Each logo gives the sequence one feature name, so Submit checks four
    names instead of two. Every request within 1 s on production, the
    queries few and constant in the items (regole-maintainer D7).
    """
    set_language(issue_revision.series, 'en')
    story = issue_revision.changeset.storyrevisions.get()
    url = reverse('submit', kwargs={'id': issue_revision.changeset_id})
    counts = []
    # the first request also fills the caches of the site
    for number in (2, 2, 4):
        before = transaction.savepoint()
        logos = [make_logo('en', 'de') for _ in range(number)]
        # the sequence as Edit saves it: the logos and their names in the
        # language of the series, no text feature
        story.feature = ''
        story.save()
        story.feature_logo.set(logos)
        story.feature_name.set(FeatureNameDetail.objects.filter(
          featurelogo__in=logos, feature__language__code='en'))
        with CaptureQueriesContext(connection) as queries:
            response = client.post(url, {'comments': 'Submit'})
        transaction.savepoint_rollback(before)
        assert response.status_code == 302
        counts.append(len(queries))

    assert counts[1] == counts[2]


def test_submit_reads_the_issue_revision_once(client, issue_revision):
    """Submit reads the issue revision one time for all sequences.

    The form of each changed sequence takes its series from the issue
    revision of the change (get_story_revision_form), and Submit checks
    each changed sequence with its form (validate_changeset_revisions).
    Four changed sequences read the issue revisions as often as two. Every
    request within 1 s on production, the queries few and constant in the
    items (regole-maintainer D7).
    """
    set_language(issue_revision.series, 'en')
    story = issue_revision.changeset.storyrevisions.get()
    # a change of the sequence, so that Submit checks it
    story.feature = ''
    story.save()
    url = reverse('submit', kwargs={'id': issue_revision.changeset_id})
    counts = []
    # the first request also fills the caches of the site
    for number in (2, 2, 4):
        before = transaction.savepoint()
        for added in range(1, number):
            # an added sequence of the same issue, as Add Sequence saves it
            sequence = StoryRevision.objects.get(id=story.id)
            sequence.id = sequence.pk = None
            sequence.story = sequence.previous_revision = None
            sequence.sequence_number = story.sequence_number + added
            sequence.save()
        with CaptureQueriesContext(connection) as queries:
            response = client.post(url, {'comments': 'Submit'})
        transaction.savepoint_rollback(before)
        assert response.status_code == 302
        counts.append(sum('FROM `oi_issue_revision`' in query['sql']
                          for query in queries))

    assert counts[1] == counts[2]
