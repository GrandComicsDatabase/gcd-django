"""A story arc goes to another language by its translation."""
import pytest

from apps.gcd.models import (Series, StoryArc, StoryArcRelation,
                             StoryArcRelationType)
from apps.oi.models import StoryRevision
from apps.stddata.models import Language

SUB_ARC, TRANSLATION = 1, 2


def new_arc(name, language):
    """Return a new story arc in the language."""
    return StoryArc.objects.create(name=name, sort_name=name,
                                   language=language, description='',
                                   notes='')


def relate(source, target, type_id):
    """Link two story arcs with a relation of a type."""
    kind = StoryArcRelationType.objects.get_or_create(
      id=type_id, defaults={'name': 'Test', 'description': 'Test',
                            'reverse_description': 'Test'})[0]
    StoryArcRelation.objects.create(from_story_arc=source,
                                    to_story_arc=target,
                                    relation_type=kind, notes='')


@pytest.mark.django_db
@pytest.mark.parametrize('links, expected', [
    ([('Arc', 'Bogen', TRANSLATION)], ['Bogen']),
    ([('Bogen', 'Arc', TRANSLATION)], ['Bogen']),
    ([('Arco', 'Arc', TRANSLATION), ('Arco', 'Bogen', TRANSLATION)],
     ['Bogen']),
    ([], []),
    ([('Arc', 'Arco', TRANSLATION)], []),
    ([('Arc', 'Bogen', TRANSLATION), ('Arc', 'Other', TRANSLATION)], []),
    ([('Arc', 'Bogen', SUB_ARC), ('Arco', 'Bogen', TRANSLATION)], []),
    ([('Bogen', 'Arc', SUB_ARC), ('Bogen', 'Arco', TRANSLATION)], []),
], ids=['translation', 'source', 'other translation of the source', 'none',
        'none in the language', 'two', 'sub arc', 'main arc'])
def test_copy_to_another_language(links, expected, any_added_story,
                                  any_added_variant_rev, any_language):
    """A copy to German keeps the one German story arc, else none."""
    german = Language.objects.create(code='XZG', name='Test German')
    french = Language.objects.create(code='XZF', name='Test French')
    arcs = {'Arc': new_arc('Arc', any_language),
            'Arco': new_arc('Arco', french),
            'Bogen': new_arc('Bogen', german),
            'Other': new_arc('Other', german)}
    for source, target, type_id in links:
        relate(arcs[source], arcs[target], type_id)
    any_added_story.story_arc.add(arcs['Arc'])
    series = Series.objects.get(id=any_added_variant_rev.series_id)
    series.pk = None
    series.language = german
    series.save()
    any_added_variant_rev.series = series
    any_added_variant_rev.save()

    revision = StoryRevision.copied_revision(
      any_added_story, any_added_variant_rev.changeset,
      issue_revision=any_added_variant_rev)

    assert [arc.name for arc in revision.story_arc.all()] == expected
