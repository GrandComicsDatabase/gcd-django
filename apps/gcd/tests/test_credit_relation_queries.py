# -*- coding: utf-8 -*-
"""
A credit to a studio, ghost, house or joint name shows the creator that
the relation of the name leads to, as before PR #1293: "of <creator>",
"ghosted for <creator>", "under house name <name>", "under joint name
<name>". The pages that load the names of their credits at once load
these relations with them, so a page runs as many queries with many such
credits as with few.

The speed rule: every request within 1 s on production, the queries of a
request few and constant in the items, never proportional to them.
"""

import re
from html import unescape

import pytest
from django.db import connection
from django.db.models import prefetch_related_objects
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CreditType, Issue, Story, StoryCredit,
                             StoryType)
from apps.gcd.models.creator import (NAME_TYPES, CreatorNameDetail,
                                     CreatorRelation, RelationType)
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
from apps.gcd.templatetags.credits import show_credit
from apps.gcd.tests.test_cover_checklist_queries import _group_covers
from apps.gcd.tests.test_creator_latin_name import (_creator, _credit,
                                                    _editing_credit, _latin,
                                                    _matched_search_queries,
                                                    _name, _name_type,
                                                    _story)
from apps.gcd.tests.test_creator_script_names import _variant_cover
from apps.gcd.tests.test_on_sale_queries import (  # noqa: F401
    _add_issues, catalog)

pytestmark = pytest.mark.django_db


def _relate(name, creator, deleted=False):
    """Relate name to creator, as the edit page of a relation does."""
    relation = CreatorRelation.objects.create(
        from_creator=name.creator, to_creator=creator, deleted=deleted,
        relation_type=RelationType.objects.get_or_create(
            type='Test Relation', reverse_type='Test Reverse')[0])
    relation.creator_name.add(name)


def _related(kind, name, related_names):
    """
    Create a creator 'Writer <name>' with name as name of the kind, and
    the creator the relation of the name leads to, with related_names,
    the first the official one. Return the name of the kind.
    """
    official = _creator('Writer %s' % name, _latin(),
                        [(name, _latin(), NAME_TYPES[kind], False)])
    related = _creator(related_names[0], _latin(), [
        (other, _latin(), None, False) for other in related_names[1:]])
    kind_name = _name(official, name)
    _relate(kind_name, related.creator)
    return kind_name


def related_names(number):
    """
    Create a name of each kind that has a relation, with number in the
    texts. Return each name with the text of an uncredited credit to it.
    """
    n = number
    return [
        (_related('studio', 'Studio %d' % n, ['Boss %d' % n]),
         'Writer Studio %d of Boss %d (as Studio %d)' % (n, n, n)),
        (_related('ghost', 'Ghost %d' % n, ['Star %d' % n]),
         'Writer Ghost %d (ghosted for Star %d as Ghost %d)' % (n, n, n)),
        (_related('house', 'House %d' % n, ['Firm %d' % n, 'House %d' % n]),
         'Writer House %d (under house name House %d)' % (n, n)),
        (_related('house', 'Home %d' % n, ['Owner %d' % n]),
         'Writer Home %d (under house name Owner %d)' % (n, n)),
        (_related('joint', 'Joint %d' % n, ['Pair %d' % n]),
         'Writer Joint %d (under joint name Pair %d)' % (n, n))]


def page_text(html):
    """Return the text of html, each run of blanks as one blank."""
    return ' '.join(unescape(re.sub(r'<[^>]+>', '', html)).split())


def page_and_count(client, url):
    """
    Return the text of the page at url and the number of its queries,
    after a first request that fills the caches of the site.
    """
    client.get(url, HTTP_ACCEPT_LANGUAGE='en')
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, HTTP_ACCEPT_LANGUAGE='en')
    assert response.status_code == 200
    return page_text(response.content.decode()), len(queries)


def assert_constant(client, url, add_credit):
    """
    Assert that the page at url shows the text of each credit, and runs
    as many queries with four credits to names of each kind as with one.
    add_credit(name) adds a credit to name to the page.
    """
    texts, counts = [], []
    for numbers in (range(1), range(1, 4)):
        for number in numbers:
            for name, text in related_names(number):
                add_credit(name)
                texts.append(text)
        content, count = page_and_count(client, url)
        counts.append(count)
        for text in texts:
            assert text in content
    assert counts[1] == counts[0]


@pytest.mark.parametrize('display', ['list', 'grid'])
@pytest.mark.parametrize('variant', [False, True])
def test_the_issue_page_reads_the_relations_at_once(client, variant,
                                                    display):
    """The issue page, in both views, for the credits of a sequence and
    for those of the own cover of a variant."""
    story = _variant_cover(_story()) if variant else _story()

    assert_constant(
        client,
        reverse('show_issue', args=[story.issue_id]) + '?display=' + display,
        lambda name: _credit(name, story=story))


@pytest.mark.parametrize('variant', [False, True])
def test_the_window_of_an_issue_reads_no_names(client, variant):
    """The window of an issue shows the titles and features of its
    sequences, no credit, so it reads no credit and no name, with and
    without an own cover of a variant."""
    story = _variant_cover(_story()) if variant else _story()
    _credit(_related('studio', 'Studio', ['Boss']), story=story)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(
            reverse('show_issue_modal', args=[story.issue_id]))

    assert response.status_code == 200
    assert 'toc_%d' % story.id in response.content.decode()
    assert [query['sql'] for query in queries
            if 'gcd_story_credit' in query['sql'] or
            'gcd_creator' in query['sql']] == []


def test_the_issue_page_reads_the_relations_of_the_editors_at_once(client):
    """The issue page, for the editing credits of the issue."""
    issue = _story().issue

    assert_constant(client, reverse('show_issue', args=[issue.pk]),
                    lambda name: _editing_credit(name, issue))


def test_the_sequence_modal_reads_the_relations_at_once(client):
    """The window of a sequence."""
    story = _story()

    assert_constant(client, reverse('show_story_modal', args=[story.pk]),
                    lambda name: _credit(name, story=story))


def test_the_sequence_modal_reads_the_relations_of_all_roles_at_once(client):
    """The window of a sequence runs as many queries when its credits to
    names with a relation have four roles as when they have one."""
    counts = []
    for roles in (['pencils'], ['script', 'pencils', 'inks', 'colors']):
        story = _story()
        texts = []
        for number, role in enumerate(roles):
            credit_type, _ = CreditType.objects.get_or_create(
                id=CREDIT_TYPES[role],
                defaults={'name': role, 'sort_code': CREDIT_TYPES[role]})
            for name, text in related_names(number + 10 * len(roles)):
                StoryCredit.objects.create(creator=name, story=story,
                                           credit_type=credit_type)
                texts.append(text)
        content, count = page_and_count(
            client, reverse('show_story_modal', args=[story.pk]))
        counts.append(count)
        for text in texts:
            assert text in content

    assert counts[1] == counts[0]


def test_a_cover_checklist_reads_the_relations_at_once(
        client, catalog):  # noqa: F811
    """The cover checklist of a group runs as many queries for covers of
    four issues as for one, each cover with a credit to a name of each
    kind, and shows these credits."""
    url, add_to_cover = _group_covers(catalog)
    texts, counts = [], []
    for numbers in (range(1), range(1, 4)):
        for number in numbers:
            known = set(Issue.objects.values_list('id', flat=True))
            _add_issues(catalog, 1)
            cover = Story.objects.exclude(issue__in=known).get(
                type=catalog['cover'])
            add_to_cover(cover)
            for name, text in related_names(number):
                StoryCredit.objects.create(creator=name, story=cover,
                                           credit_type=catalog['pencils'])
                texts.append(text)
        content, count = page_and_count(client, url)
        counts.append(count)
        for text in texts:
            assert text in content

    assert counts[1] == counts[0]


@pytest.mark.parametrize('target', ['pencils', 'editing_search:Writer'])
def test_the_matched_search_reads_the_relations_at_once(target):
    """The column Matched Search of the search results, for the credits of
    the sequences and for the editing credits of their issues."""
    counts = []
    for numbers in (range(1), range(1, 5)):
        texts, stories = {}, []
        for number in numbers:
            story = _story()
            stories.append(story)
            texts[story.pk] = []
            for name, text in related_names(number):
                if target == 'pencils':
                    _credit(name, story=story)
                else:
                    _editing_credit(name, story.issue)
                texts[story.pk].append(text)
        cells, count = _matched_search_queries(target, stories)
        counts.append(count)
        for pk, expected in texts.items():
            for text in expected:
                assert text in page_text(cells[pk])

    assert counts[1] == counts[0]


def test_the_names_of_credits_load_in_three_queries(
        django_assert_num_queries):
    """The names of the credits load in three queries: the active names of
    the creators, the relations with the creators they lead to, and the
    active names of these creators."""
    story = _story()
    for name, _ in related_names(1) + related_names(2):
        _credit(name, story=story)
    credits = list(StoryCredit.objects.filter(story=story)
                   .select_related('creator__creator'))

    with django_assert_num_queries(3):
        prefetch_related_objects(
            credits, *CreatorNameDetail.credit_name_prefetches('creator'))


def _shown(name, load):
    """
    Return the text of an uncredited credit to name, read anew, on a page
    that loads the names of its credits at once (load) or not.
    """
    story = _credit(name, story=_story()).story
    [story] = Story.objects.filter(pk=story.pk)
    if load:
        prefetch_related_objects([story], *Issue.story_credit_prefetches())
    [credit] = story.credits.all()
    return page_text(credit.creator.display_credit(credit))


@pytest.mark.parametrize('display', ['list', 'grid'])
def test_the_issue_page_loads_the_names_once(client, monkeypatch, display):
    """The issue page asks for the names of credits as many times with
    four sequences as with one: the credits of a sequence do not ask for
    the names that the page has loaded. On an issue with 1262 sequences
    asking again took 3 seconds, without a query."""
    asked = []
    prefetches = CreatorNameDetail.credit_name_prefetches
    monkeypatch.setattr(CreatorNameDetail, 'credit_name_prefetches',
                        lambda path: asked.append(path) or prefetches(path))
    name = _related('studio', 'Studio', ['Boss'])
    story = _story()
    _credit(name, story=story)
    url = reverse('show_issue', args=[story.issue_id]) + '?display=' + display
    counts = []
    for sequences in (1, 4):
        while story.issue.story_set.count() < sequences:
            _credit(name, story=Story.objects.create(
                issue=story.issue, type=story.type,
                sequence_number=story.issue.story_set.count() + 1))
        asked.clear()
        content, _ = page_and_count(client, url)
        assert content.count('Writer Studio of Boss') >= sequences
        counts.append(len(asked))

    assert counts[1] == counts[0]


def test_the_credits_of_a_sequence_loaded_alone_read_their_names_at_once():
    """The credits of a sequence that no page has loaded read their names
    in as many queries with four credits as with one: the credits, the
    names, the creators, the name types, the active names, the relations
    and the names of the related creators."""
    story = _story()
    counts = []
    for number in (1, 2, 3, 4):
        _credit(_related('studio', 'Studio %d' % number, ['Boss']),
                story=story)
        [alone] = Story.objects.filter(pk=story.pk)
        with CaptureQueriesContext(connection) as queries:
            text = page_text(show_credit(alone, 'pencils'))
        assert text.count(' of Boss') == number
        counts.append(len(queries))

    assert counts == [7] * 4


def test_a_cover_sequence_reads_the_names_of_all_roles_at_once():
    """The cover sequence that Issue.get_cover_sequence reads has its
    credits loaded, but not their names. It shows a credit in each of the
    five roles in as many queries as one credit."""
    story = _story()
    story.type, _ = StoryType.objects.get_or_create(
        id=STORY_TYPES['cover'], defaults={'name': 'cover', 'sort_code': 6})
    story.save()
    roles = ['script', 'pencils', 'inks', 'colors', 'letters']
    counts = []
    for added in (roles[:1], roles[1:]):
        for role in added:
            credit_type, _ = CreditType.objects.get_or_create(
                id=CREDIT_TYPES[role],
                defaults={'name': role, 'sort_code': CREDIT_TYPES[role]})
            StoryCredit.objects.create(
                creator=_related('studio', 'Studio %s' % role, ['Boss']),
                story=story, credit_type=credit_type)
        cover = Issue.objects.get(pk=story.issue_id).get_cover_sequence()
        with CaptureQueriesContext(connection) as queries:
            text = ' '.join(page_text(show_credit(cover, role))
                            for role in roles)
        counts.append(len(queries))

    assert text.count(' of Boss') == 5
    assert counts[1] == counts[0]


@pytest.mark.parametrize('load', [False, True])
@pytest.mark.parametrize('spelling', ['THE HOUSE', 'The Hóuse'])
def test_a_house_name_finds_the_name_the_database_holds_equal(spelling,
                                                              load):
    """The name of the related creator that is the house name but for
    capitals or accents is shown in its own spelling, as on beta, where
    the database compares the two."""
    name = _related('house', 'The House', ['Firm', spelling, 'The Houses'])

    assert _shown(name, load) == \
        'Writer The House (under house name %s)' % spelling


@pytest.mark.parametrize('load', [False, True])
def test_of_two_equal_house_names_the_first_sorted_is_shown(load):
    """Of two names of the related creator that equal the house name, the
    first by sort name is shown, as on beta."""
    name = _related('house', 'The House', ['Firm', 'THE HOUSE', 'the house'])
    related = name.creator_relation.get().to_creator
    for spelling, sort_name in (('THE HOUSE', 'b'), ('the house', 'a')):
        # one of the two by its exact letters: the database holds both equal
        [other] = [other for other in related.creator_names.all()
                   if other.name == spelling]
        other.sort_name = sort_name
        other.save()

    assert _shown(name, load) == \
        'Writer The House (under house name the house)'


@pytest.mark.parametrize('load', [False, True])
def test_a_deleted_name_is_no_house_name_of_the_related_creator(load):
    """A deleted name of the related creator that equals the house name
    does not count: the official name of that creator is shown."""
    name = _related('house', 'The House', ['Firm', 'The House'])
    related = name.creator_relation.get().to_creator
    related.creator_names.filter(is_official_name=False).update(deleted=True)

    assert _shown(name, load) == 'Writer The House (under house name Firm)'


@pytest.mark.parametrize('load', [False, True])
@pytest.mark.parametrize('kind, text', [
    ('studio', 'Writer Alias (as Alias)'),
    ('ghost', 'Writer Alias (ghosted for Alias)'),
    ('house', 'Alias (house name)'),
    ('joint', 'Writer Alias (under joint name Alias)')])
def test_a_name_without_relation_shows_itself(kind, text, load):
    """A studio, ghost, house or joint name without a relation shows no
    other creator, as on beta."""
    name = _name(_creator('Writer Alias', _latin(), [
        ('Alias', _latin(), NAME_TYPES[kind], False)]), 'Alias')

    assert _shown(name, load) == text


@pytest.mark.parametrize('load', [False, True])
@pytest.mark.parametrize('kind, text', [
    ('studio', 'Writer Alias of Boss (as Alias)'),
    ('ghost', 'Writer Alias (ghosted for Boss as Alias)'),
    ('house', 'Writer Alias (under house name Boss)'),
    ('joint', 'Writer Alias (under joint name Boss)')])
def test_a_deleted_relation_does_not_count(kind, text, load):
    """A name with a deleted relation beside its active one shows the
    creator of the active one."""
    name = _related(kind, 'Alias', ['Boss'])
    _relate(name, _creator('Former Boss', _latin()).creator, deleted=True)

    assert _shown(name, load) == text


@pytest.mark.parametrize('load', [False, True])
def test_a_ghost_name_with_a_deleted_relation_alone_shows_itself(load):
    """A ghost name whose only relation is deleted has no relation."""
    name = _name(_creator('Writer Alias', _latin(), [
        ('Alias', _latin(), NAME_TYPES['ghost'], False)]), 'Alias')
    _relate(name, _creator('Former Star', _latin()).creator, deleted=True)

    assert _shown(name, load) == 'Writer Alias (ghosted for Alias)'


@pytest.mark.parametrize('load', [False, True])
def test_an_official_name_with_two_relations_shows_itself(load):
    """An official name of the type Joint Name with two active relations,
    as name 52494 of the catalog, is shown alone, as on beta."""
    name = _creator('Joint Pen', _latin())
    name.type = _name_type(NAME_TYPES['joint'])
    name.save()
    for other in ('First Half', 'Second Half'):
        _relate(name, _creator(other, _latin()).creator)

    assert _shown(name, load) == 'Joint Pen (joint name)'


@pytest.mark.parametrize('load', [False, True])
@pytest.mark.parametrize('kind', ['studio', 'ghost', 'house', 'joint'])
def test_two_relations_of_another_name_stay_an_error(kind, load):
    """A name that is not official with two active relations is an error,
    as on beta: nothing says which of the two creators to show."""
    name = _related(kind, 'Alias', ['Boss'])
    _relate(name, _creator('Second Boss', _latin()).creator)

    with pytest.raises(CreatorRelation.MultipleObjectsReturned):
        _shown(name, load)
