"""A feature goes to another language by its translation."""
import pytest

from apps.gcd.models import (
    Feature, FeatureNameDetail, FeatureRelation, FeatureRelationType,
    FeatureType, Series)
from apps.oi.models import StoryRevision
from apps.stddata.models import Language

LINKS = pytest.mark.parametrize('links, expected', [
    ([('Spider', 'Spinne')], 'Spinne'),
    ([('Spinne', 'Spider')], 'Spinne'),
    ([('Araignee', 'Spider'), ('Araignee', 'Spinne')], 'Spinne'),
    ([('Spinne', 'Araignee'), ('Araignee', 'Spider')], 'Spinne'),
    ([('Spider', 'Spinne'), ('Other', 'Spider')], 'Spinne'),
    ([('Spider', 'Araignee')], None),
    ([('Spider', 'Spinne'), ('Spider', 'Other')], None),
], ids=['translation', 'source', 'other translation of the source',
        'source of the source', 'translation before source', 'none', 'two'])


@pytest.fixture
def german():
    """Return the language of the translations."""
    return Language.objects.create(code='XZG', name='Test German')


@pytest.fixture
def german_rev(any_added_variant_rev, german):
    """Return the revision of an issue added to a series in German."""
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()
    return any_added_variant_rev


def new(name, language):
    """Return a new feature with its official name."""
    kind = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'feature'})[0]
    feature = Feature.objects.create(
      name=name, sort_name=name, genre='', language=language,
      feature_type=kind, notes='')
    FeatureNameDetail.objects.create(
      feature=feature, name=name, sort_name=name, is_official_name=True)
    return feature


def linked(links, language, german):
    """Create the features, link the pairs as translations, return Spider."""
    french = Language.objects.create(code='XZF', name='Test French')
    items = {'Spider': new('Spider', language),
             'Araignee': new('Araignee', french),
             'Spinne': new('Spinne', german),
             'Other': new('Other', german)}
    kind = FeatureRelationType.objects.get_or_create(
      id=1, defaults={'name': 'translation', 'description': '',
                      'reverse_description': ''})[0]
    for source, target in links:
        FeatureRelation.objects.create(
          from_feature=items[source], to_feature=items[target],
          relation_type=kind, notes='')
    return items['Spider']


@pytest.mark.django_db
@LINKS
def test_translation_in(links, expected, any_language, german):
    """The one feature in German is found; with none or two, nothing."""
    found = linked(links, any_language, german).translation_in(german)

    assert getattr(found, 'name', None) == expected


@pytest.mark.django_db
@LINKS
def test_copy_takes_the_translation(links, expected, any_added_story,
                                    any_language, german, german_rev):
    """A sequence copied to German gets the German feature, if there is."""
    item = linked(links, any_language, german)
    any_added_story.feature_name.add(item.official_name())

    revision = StoryRevision.copied_revision(
      any_added_story, german_rev.changeset, issue_revision=german_rev)

    assert [name.name for name in revision.feature_name.all()] == (
      [expected] if expected else [])


@pytest.mark.django_db
@LINKS
def test_migration_takes_the_translation(links, expected, any_language,
                                         german, german_rev,
                                         story_add_values):
    """A feature text of another language becomes the German feature."""
    linked(links, any_language, german)
    revision = StoryRevision.objects.create(
      changeset=german_rev.changeset,
      **dict(story_add_values, issue=None, feature='Spider'))

    revision.migrate_feature()

    assert [name.name for name in revision.feature_name.all()] == (
      [expected] if expected else [])
    assert revision.feature == ('' if expected else 'Spider')
