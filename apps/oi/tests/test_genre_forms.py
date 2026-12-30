# -*- coding: utf-8 -*-
"""
The genres in the forms, the import and the previews of the editing part:
the same choices, labels and saved texts as with the lists that the
program held before the genre tables.
"""

import re
from html import unescape

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.tests.test_genre_tables import (CODES, OLD_GENRES,
                                              offered_genres)
from apps.oi.forms.feature import get_feature_revision_form
from apps.oi.forms.story import get_story_revision_form
from apps.oi.import_export import _process_sequence_data
from apps.oi.models import CTYPES, FeatureRevision, IssueRevision
from apps.stddata.models import Language

from .test_trailing_semicolons import _post_data

LANGUAGES = ['en', 'sv', *sorted(set(OLD_GENRES) - {'en'})]


def old_choices(language_code):
    """Return the (code, label) that a form offered from the old lists."""
    labels = list(CODES)
    labels[CODES.index('fantasy')] = 'fantasy-supernatural'
    if language_code != 'en' and language_code in OLD_GENRES:
        labels = ['%s / %s' % pair
                  for pair in zip(labels, OLD_GENRES[language_code])]
    return list(zip(CODES, labels))


def shown_genres(response):
    """Return the genre text of each sequence on a page."""
    assert response.status_code == 200
    return [unescape(text) for text in re.findall(
      r'Genre:</span>([^<]*)<', response.content.decode())]


@pytest.fixture
def indexer_client(client, any_indexer):
    """The browser of an indexer who may edit."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    return client


@pytest.fixture
def story_revision(any_edit_story_rev):
    """A sequence in a change to its issue."""
    changeset = any_edit_story_rev.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    return any_edit_story_rev


def set_language(story_revision, code):
    """Give the series of the sequence the language."""
    series = story_revision.issue.series
    series.language = Language.objects.get(code=code)
    series.save()


@pytest.mark.django_db
@pytest.mark.parametrize('language', LANGUAGES)
def test_sequence_form_offers_the_old_choices(indexer_client, story_revision,
                                              language):
    """
    Adding a sequence offers the codes with the names of the language;
    editing one offers its unknown genres in front too.
    """
    set_language(story_revision, language)
    changeset = story_revision.changeset
    issue_revision = IssueRevision.objects.get(changeset=changeset)

    page = indexer_client.get(reverse('add_story', kwargs={
      'issue_revision_id': issue_revision.id,
      'changeset_id': changeset.id}), {'added_sequence_number': 2})
    assert offered_genres(page) == old_choices(language)

    story_revision.genre = 'war; first thing; second thing'
    story_revision.save()
    page = indexer_client.get(reverse('edit_revision', kwargs={
      'model_name': 'story', 'id': story_revision.id}))
    assert offered_genres(page) == [
      ('first thing', 'first thing (deprecated)'),
      ('second thing', 'second thing (deprecated)')] + old_choices(language)


@pytest.mark.django_db
@pytest.mark.parametrize('language', [None, *LANGUAGES])
def test_feature_form_offers_the_old_choices(any_editing_changeset, language):
    """A feature offers them in its language, English without one."""
    revision = None
    if language:
        revision = FeatureRevision(
          changeset=any_editing_changeset, genre='war',
          language=Language.objects.get(code=language))

    form = get_feature_revision_form(revision=revision)()

    assert [tuple(choice) for choice in form.fields['genre'].choices] == \
        old_choices(language or 'en')


@pytest.mark.django_db
@pytest.mark.parametrize('chosen, saved', [
    (['war', 'fantasy', 'adventure'], 'adventure; fantasy; war'),
    (['western-frontier'], 'western-frontier'),
    ([], ''),
    (['war', 'first thing', 'adventure', 'second thing'],
     'second thing; adventure; war'),
    (['animal', 'humor', 'non-fiction'], 'humor; non-fiction; animal'),
])
def test_saved_genres_keep_the_order_of_the_list(
        any_indexer, any_edit_story_rev, chosen, saved):
    """
    The saved text has the order of the list. Of several unknown genres
    only the last is kept, in front, as before.
    """
    any_edit_story_rev.genre = 'first thing; second thing'
    form_class = get_story_revision_form(revision=any_edit_story_rev,
                                         user=any_indexer)
    data = _post_data(form_class(instance=any_edit_story_rev))
    data['story_credit_revisions-TOTAL_FORMS'] = '0'
    data.setlist('genre', chosen)

    form = form_class(data, instance=any_edit_story_rev)

    assert form.is_valid(), form.errors
    assert form.cleaned_data['genre'] == saved


@pytest.mark.django_db
def test_saved_feature_genres_keep_the_order_of_the_list(
        any_editing_changeset):
    """The genres of a feature are saved in the order of the list."""
    revision = FeatureRevision(changeset=any_editing_changeset,
                               language=Language.objects.get(code='it'))
    form_class = get_feature_revision_form(revision=revision)

    form = form_class({'genre': ['animal', 'humor']}, instance=revision)

    form.is_valid()
    assert form.cleaned_data['genre'] == 'humor; animal'


@pytest.mark.django_db
@pytest.mark.parametrize('text, kept', [
    ('war; nonsense;fantasy', 'war;fantasy'),
    ('fantasy-supernatural; War', ''),
    ('guerra; ' + '; '.join(CODES), ' ' + '; '.join(CODES)),
    ('', ''),
])
def test_import_keeps_only_the_genres_of_the_list(any_editing_changeset,
                                                  text, kept):
    """An imported sequence keeps the codes, not names nor other words."""
    parsed, failure = _process_sequence_data(
      None, {'type': 'comic story', 'genre': text}, any_editing_changeset)

    assert not failure
    assert parsed['genre'] == kept


@pytest.mark.django_db
@pytest.mark.parametrize('language, text, shown', [
    ('it', 'war; western-frontier', 'guerra (war); western-frontier'),
    ('de', 'fantasy', 'Fantasy (fantasy-supernatural)'),
    ('en', 'fantasy', 'fantasy-supernatural'),
])
def test_a_shown_sequence_names_its_genres(indexer_client, story_revision,
                                           language, text, shown):
    """The page that asks before a sequence is removed names its genres."""
    set_language(story_revision, language)
    story_revision.genre = text
    story_revision.story = None
    story_revision.save()

    page = indexer_client.get(reverse('remove_story_revision',
                                      args=[story_revision.id]))

    assert shown_genres(page) == [shown]
