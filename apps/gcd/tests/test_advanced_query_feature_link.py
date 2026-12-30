"""
Checks that the Feature and the Genre fields of an Advanced Query find
the sequences linked to a feature through its names.

Since the feature names (#741) the sequence form links a sequence to a
name of a feature (Story.feature_name); nothing writes the older link
to the feature itself (Story.feature_object) any more. The Feature
field matches the linked name or the name of its feature, so a second
name of a feature and the feature's own name both find the sequence.
The Genre field matches the genre of the sequence or of its linked
feature (the wiki, Feature: the genre may stand on the feature).

The expected values come from the fixture data below, not from the code
under test.
"""

import pytest
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series, Story, StoryType
from apps.gcd.models.feature import Feature, FeatureNameDetail, FeatureType
from apps.gcd.models.support import whole_genre_q
from apps.stddata.models import Country, Language

PROCESS = reverse('process_advanced_search')
QUERY = {'method': 'icontains', 'logic': 'False'}


@pytest.fixture
def country(db):
    """A country for the publisher and the series."""
    return Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Q'})[0]


@pytest.fixture
def language(db):
    """A language for the series and the features."""
    return Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Q'})[0]


@pytest.fixture
def series(country, language):
    """One series for the issues of the tests."""
    publisher = Publisher.objects.create(
        name='Feature Test Publisher', country=country, year_began=1950)
    return Series.objects.create(
        name='Feature Test Series', sort_name='Feature Test Series',
        year_began=1960, country=country, language=language,
        publisher=publisher, is_comics_publication=True,
        has_gallery=False, publication_dates='1960')


@pytest.fixture
def story_type(db):
    """The type of the sequences of the tests."""
    return StoryType.objects.get_or_create(
        name='Feature Test Story Type', defaults={'sort_code': 99071})[0]


@pytest.fixture
def make_feature(language):
    """
    Return a maker of a feature with its official name, the same as the
    name of the feature, and optional further names; it returns the
    feature and its names in the order given.
    """
    feature_type = FeatureType.objects.get_or_create(
        name='Feature Test Type')[0]

    def make(name, *other_names, genre=''):
        feature = Feature.objects.create(
            name=name, sort_name=name, genre=genre, language=language,
            feature_type=feature_type, description='', notes='')
        names = [FeatureNameDetail.objects.create(
            feature=feature, name=name, sort_name=name,
            is_official_name=True)]
        for other in other_names:
            names.append(FeatureNameDetail.objects.create(
                feature=feature, name=other, sort_name=other))
        return feature, names
    return make


@pytest.fixture
def make_story(series, story_type):
    """
    Return a maker of a sequence in a new issue of the series, with a
    text feature, a genre and linked feature names; a given issue holds
    the sequence instead of a new one.
    """
    counter = iter(range(1, 1000))

    def make(text_feature='', genre='', names=(), issue=None):
        number = next(counter)
        if issue is None:
            issue = Issue.objects.create(
                series=series, number=str(number), sort_code=number)
        story = Story.objects.create(
            issue=issue, type=story_type, sequence_number=number,
            title='Feature Test Tale %d' % number, feature=text_feature,
            genre=genre)
        story.feature_name.add(*names)
        return story
    return make


def _search(client, **terms):
    """Run the Advanced Query of terms; return the count and shown ids."""
    response = client.get(PROCESS, dict(QUERY, **terms))
    assert response.status_code == 200
    shown = [row.record.pk
             for row in response.context['table'].paginated_rows]
    return response.context['page'].paginator.count, shown


@pytest.mark.django_db
def test_linked_feature_name_finds_the_sequence(client, make_feature,
                                                make_story):
    """
    Feature with linked features only finds a sequence linked to the
    feature name, without a text feature; an unlinked one stays out.
    """
    __, names = make_feature('Moonfang Rider')
    linked = make_story(names=names)
    make_story(text_feature='Other Rider')

    assert _search(client, target='sequence', feature='Moonfang',
                   feature_is_linked='True') == (1, [linked.pk])


@pytest.mark.django_db
def test_linked_or_text_feature_finds_both(client, make_feature,
                                           make_story):
    """
    Feature with both linked and text features finds the linked sequence
    and the one with the text feature only.
    """
    __, names = make_feature('Moonfang Rider')
    linked = make_story(names=names)
    text = make_story(text_feature='Moonfang Rider')
    make_story(text_feature='Other Rider')

    assert _search(client, target='sequence', feature='Moonfang') == (
        2, [linked.pk, text.pk])


@pytest.mark.django_db
def test_text_feature_only_leaves_out_the_linked_sequence(
        client, make_feature, make_story):
    """Feature with text features only finds the text feature only."""
    __, names = make_feature('Moonfang Rider')
    make_story(names=names)
    text = make_story(text_feature='Moonfang Rider')

    assert _search(client, target='sequence', feature='Moonfang',
                   feature_is_linked='False') == (1, [text.pk])


@pytest.mark.django_db
@pytest.mark.parametrize('term', ['Jinete Lunar', 'Moonfang'],
                         ids=['second-name', 'feature-name'])
def test_second_name_and_feature_name_both_find_it(
        client, make_feature, make_story, term):
    """
    A sequence linked to a second name of a feature is found by that
    name and by the name of its feature, as the old link to the feature
    was found by the feature's name.
    """
    __, names = make_feature('Moonfang Rider', 'Jinete Lunar')
    linked = make_story(names=[names[1]])

    assert _search(client, target='sequence', feature=term,
                   feature_is_linked='True') == (1, [linked.pk])


@pytest.mark.django_db
def test_linked_feature_finds_the_issue(client, make_feature, make_story):
    """The Issues target finds the issue of a linked sequence."""
    __, names = make_feature('Moonfang Rider')
    linked = make_story(names=names)
    make_story(text_feature='Other Rider')

    assert _search(client, target='issue', feature='Moonfang',
                   feature_is_linked='True') == (1, [linked.issue_id])


@pytest.mark.django_db
@pytest.mark.parametrize('target', ['sequence', 'issue'])
def test_every_matching_name_finds_its_sequences(client, make_feature,
                                                 make_story, target):
    """
    Each name that matches finds the sequences linked to it: the names
    of two features, and the second name of one of them, each with a
    sequence of its own in an issue of its own.
    """
    __, first = make_feature('Moonfang Rider', 'Jinete Lunar')
    __, second = make_feature('Moonfang Kid')
    stories = [make_story(names=[first[0]]), make_story(names=[first[1]]),
               make_story(names=second)]

    found = sorted(story.pk if target == 'sequence' else story.issue_id
                   for story in stories)
    count, shown = _search(client, target=target, feature='Moonfang',
                           feature_is_linked='True')
    assert (count, sorted(shown)) == (3, found)


@pytest.mark.django_db
@pytest.mark.parametrize('target', ['sequence', 'issue'])
def test_two_matching_features_give_one_row(client, make_feature,
                                            make_story, target):
    """
    A sequence linked to two features whose names both match, and a
    second such sequence in the same issue, give one row each for the
    sequences and one row for their issue, also in the count.
    """
    __, first = make_feature('Moonfang Rider')
    __, second = make_feature('Moonfang Kid')
    story = make_story(names=first + second)
    other = make_story(names=first + second, issue=story.issue)

    expected = ((2, [story.pk, other.pk]) if target == 'sequence'
                else (1, [story.issue_id]))
    assert _search(client, target=target, feature='Moonfang',
                   feature_is_linked='True') == expected


@pytest.mark.django_db
def test_no_matching_feature_name_finds_nothing(client, make_feature,
                                                make_story):
    """
    A feature that no name matches gives an empty list, linked only and
    linked or text; the text feature still counts in the second.
    """
    __, names = make_feature('Moonfang Rider')
    make_story(names=names)
    text = make_story(text_feature='Zebrastripe')

    assert _search(client, target='sequence', feature='Zebrastripe',
                   feature_is_linked='True') == (0, [])
    assert _search(client, target='sequence',
                   feature='Zebrastripe') == (1, [text.pk])


@pytest.mark.django_db
def test_no_matching_feature_name_finds_no_issue(client, make_feature,
                                                 make_story):
    """
    On the Issues target a feature that no name matches gives an empty
    list for linked features only; with linked or text features the
    issue of the text feature still counts.
    """
    __, names = make_feature('Moonfang Rider')
    make_story(names=names)
    text = make_story(text_feature='Zebrastripe')

    assert _search(client, target='issue', feature='Zebrastripe',
                   feature_is_linked='True') == (0, [])
    assert _search(client, target='issue',
                   feature='Zebrastripe') == (1, [text.issue.pk])


@pytest.mark.django_db
@pytest.mark.parametrize('target', ['sequence', 'issue'])
def test_genre_only_on_the_linked_feature(client, make_feature, make_story,
                                          target):
    """
    Genre finds a sequence with an empty genre whose linked feature has
    that genre, and leaves out a sequence of a feature of another genre.
    """
    __, names = make_feature('Moonfang Rider', genre='martial arts')
    __, others = make_feature('Quiet Days', genre='humor')
    linked = make_story(names=names)
    make_story(names=others)

    expected = linked.pk if target == 'sequence' else linked.issue_id
    assert _search(client, target=target, genre='martial arts') == (
        1, [expected])


@pytest.mark.django_db
def test_genre_on_sequence_and_feature_gives_one_row(client, make_feature,
                                                     make_story):
    """
    A sequence with its own genre and a linked feature of the same genre
    counts and shows once; a sequence with only its own genre is found.
    """
    __, names = make_feature('Moonfang Rider', 'Jinete Lunar',
                             genre='martial arts')
    both = make_story(genre='martial arts', names=names)
    own = make_story(genre='martial arts')

    assert _search(client, target='sequence', genre='martial arts') == (
        2, [both.pk, own.pk])


# Genres are one text separated by semicolons (the wiki, Genre: "A
# sequence can belong to multiple genres, which should be separated by
# semi-colons"), and the Genre field is a list of the official genres,
# where "animal" and "anthropomorphic-funny animals" are two genres (the
# wiki, Official Genres List). Ticking one finds that whole genre only.


@pytest.mark.django_db
def test_genre_matches_the_whole_own_genre(client, make_story):
    """
    Genre animal finds a sequence whose own genres hold animal, and
    leaves out one whose own genre is anthropomorphic-funny animals.
    """
    make_story(genre='anthropomorphic-funny animals')
    animal = make_story(genre='humor; animal')

    assert _search(client, target='sequence', genre='animal') == (
        1, [animal.pk])


@pytest.mark.django_db
def test_genre_matches_the_whole_feature_genre(client, make_feature,
                                               make_story):
    """
    Genre animal leaves out a sequence with no genre of its own whose
    linked feature is of anthropomorphic-funny animals, and finds a
    humor sequence whose linked feature is of the genre animal.
    """
    __, funny = make_feature('Quacker Duck',
                             genre='humor; anthropomorphic-funny animals')
    __, real = make_feature('Brave Hound', genre='animal')
    make_story(names=funny)
    animal = make_story(genre='humor', names=real)

    assert _search(client, target='sequence', genre='animal') == (
        1, [animal.pk])


@pytest.mark.django_db
def test_genre_matches_the_whole_genre_for_issues(client, make_feature,
                                                  make_story):
    """
    On the Issues target Genre animal leaves out the issue whose only
    sequence is of anthropomorphic-funny animals, own or by its feature,
    and finds the issue of an animal sequence.
    """
    __, funny = make_feature('Quacker Duck',
                             genre='anthropomorphic-funny animals')
    funny_issue = make_story(genre='anthropomorphic-funny animals').issue
    make_story(names=funny, issue=funny_issue)
    animal = make_story(genre='animal')

    assert _search(client, target='issue', genre='animal') == (
        1, [animal.issue_id])


@pytest.mark.django_db
def test_two_genres_need_both_whole_genres(client, make_feature,
                                           make_story):
    """
    Genres animal and humor find the sequences that have both whole
    genres, own or from a linked feature, and leave out a humor sequence
    of anthropomorphic-funny animals and an animal sequence alone.
    """
    __, real = make_feature('Brave Hound', genre='animal')
    own = make_story(genre='humor; animal')
    by_feature = make_story(genre='humor', names=real)
    make_story(genre='humor; anthropomorphic-funny animals')
    make_story(genre='animal')

    assert _search(client, target='sequence',
                   genre=['animal', 'humor']) == (
        2, [own.pk, by_feature.pk])


@pytest.mark.django_db
@pytest.mark.parametrize('deleted', ['name', 'feature'])
def test_genre_of_a_deleted_feature_is_not_matched(
        client, make_feature, make_story, deleted):
    """
    Genre leaves out a sequence linked only to a deleted feature name,
    or to a name of a deleted feature, of that genre.
    """
    feature, names = make_feature('Brave Hound', genre='animal')
    make_story(names=names)
    gone = names[0] if deleted == 'name' else feature
    gone.deleted = True
    gone.save()
    own = make_story(genre='animal')

    assert _search(client, target='sequence', genre='animal') == (
        1, [own.pk])


@pytest.mark.django_db
@pytest.mark.parametrize('stored, genre', [
    ('Adventure;Humor ', 'humor'),
    ('Superhero', 'superhero'),
    (' crime', 'crime'),
    ('humor; teen;  math & science', 'math & science'),
], ids=['no-space-and-trailing', 'capitalized', 'leading-space',
        'double-space'])
def test_genre_matches_old_spellings(client, make_story, stored, genre):
    """
    Genres written by old imports, capitalized or with other spaces
    around the semicolons, are still found by their genre.
    """
    old = make_story(genre=stored)
    make_story(genre='western-frontier')

    assert _search(client, target='sequence', genre=genre) == (
        1, [old.pk])


@pytest.mark.django_db
def test_two_features_of_the_genre_give_one_row(client, make_feature,
                                                make_story):
    """
    A sequence linked to two features of the genre counts and shows once.
    """
    __, first = make_feature('Brave Hound', genre='animal')
    __, second = make_feature('Wild Mare', genre='nature; animal')
    story = make_story(names=first + second)

    assert _search(client, target='sequence', genre='animal') == (
        1, [story.pk])


@pytest.mark.django_db
@pytest.mark.parametrize('stored, genre, found', [
    ('super.ero parody; superhero', 'super.ero', False),
    ('horror (gothic)', 'horror (gothic)', True),
], ids=['dot-is-a-dot', 'parentheses'])
def test_whole_genre_reads_the_genre_as_text(make_story, stored, genre,
                                             found):
    """
    The signs of a regular expression in a genre are plain text: the
    whole genre "superhero" is not "super.ero", also where another genre
    of the same sequence holds that text, and a genre with parentheses
    is found by its name. No official genre holds such a sign; this is
    for other callers than the Genre checkboxes.
    """
    make_story(genre=stored)

    assert Story.objects.filter(
        whole_genre_q('genre', genre)).exists() is found


@pytest.mark.django_db
def test_whole_genre_tests_the_plain_text_first():
    """
    The SQL of a whole genre holds the plain text test (LIKE) before the
    regular expression, which is slower and so runs only on the texts
    that hold the genre.
    """
    sql = str(Story.objects.filter(whole_genre_q('genre', 'animal')).query)

    assert 'REGEXP' in sql
    assert ' LIKE ' in sql.partition('REGEXP')[0], sql
