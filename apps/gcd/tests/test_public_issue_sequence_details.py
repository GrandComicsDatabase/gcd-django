"""Read the details of the sequences of a public Issue page once.

The details are the keywords, the awards, the genre of the features, the
character orders and the check for linked characters. The page must read
each of them in a fixed number of queries, whatever the number of
sequences, and show the same HTML as the reads per sequence did. The
page reads the appearances for all sequences together, so every read of
them counts here too, in any SQL form (COUNT, EXISTS or rows).
"""

import re
from itertools import count
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.db.models import Max
from django.urls import reverse
from django.utils.html import escape
from taggit.models import Tag

from apps.gcd.models import (
    Award, Character, CharacterNameDetail, CharacterOrder,
    CharacterOrderType, Feature, FeatureNameDetail, FeatureType, Group,
    GroupNameDetail, Issue, Publisher, ReceivedAward, Reprint, Series, Story,
    StoryCharacter, StoryGroup, StoryType,
)
from apps.gcd.models.story import CharacterThroughOrder, STORY_TYPES
from apps.gcd.views import details
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision, StoryRevision
from apps.stddata.models import Country, Language


pytestmark = pytest.mark.django_db

# Tables of the sequence details and of the appearances.
DETAIL_TABLES = (
    'taggit_taggeditem', 'taggit_tag', 'gcd_received_award', 'gcd_award',
    'gcd_feature', 'gcd_character_order', 'gcd_character_order_type',
    'gcd_character_through_order', 'gcd_story_character',
    'gcd_group_character',
)


@pytest.fixture
def catalog():
    """Return a maker of sequences with every detail of this module."""
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Sequence detail test country'})
    language, _ = Language.objects.get_or_create(
        code='xsd', defaults={'name': 'Sequence detail test language'})
    publisher = Publisher.objects.create(
        name='Sequence detail test publisher', country=country,
        year_began=1940)
    series = Series.objects.create(
        name='Sequence detail test series',
        sort_name='Sequence detail test series',
        publisher=publisher, country=country, language=language,
        year_began=1940, is_comics_publication=True)
    issue = Issue.objects.create(series=series, number='1', sort_code=1,
                                 key_date='1950-01-00')
    story_type, _ = StoryType.objects.get_or_create(
        pk=STORY_TYPES['comic story'],
        defaults={'name': 'comic story', 'sort_code': 1019})
    # The tag made first sorts last, so an order by id is visible.
    zebra = Tag.objects.create(name='Zebra detail keyword')
    aardvark = Tag.objects.create(name='Aardvark detail keyword')
    award = Award.objects.create(name='Sequence detail award', notes='')
    feature_type = FeatureType.objects.create(name='Sequence detail type')
    feature = Feature.objects.create(
        name='Sequence detail feature', sort_name='Sequence detail feature',
        genre='western', language=language, feature_type=feature_type,
        notes='', description='')
    feature_name = FeatureNameDetail.objects.create(
        feature=feature, name='Sequence detail feature',
        sort_name='Sequence detail feature', is_official_name=True)
    appearance_order, _ = CharacterOrderType.objects.get_or_create(
        pk=1, defaults={'name': 'appearance'})
    importance_order, _ = CharacterOrderType.objects.get_or_create(
        pk=2, defaults={'name': 'importance'})
    sequences = count(1)
    names = count(1)

    def received_award(sequence, name, *, deleted=False):
        return ReceivedAward.objects.create(
            content_type=ContentType.objects.get_for_model(Story),
            object_id=sequence.pk, award=award, award_name=name,
            award_year=1990, notes='', deleted=deleted)

    def appearance(sequence, *, deleted=False):
        number = next(names)
        character = Character.objects.create(
            name=f'Detail character {number}',
            sort_name=f'Detail character {number}', language=language)
        name = CharacterNameDetail.objects.create(
            name=character.name, sort_name=character.name,
            character=character)
        return StoryCharacter.objects.create(story=sequence, character=name,
                                             deleted=deleted)

    def story(title, *, full=True, characters=''):
        sequence = Story.objects.create(
            issue=issue, title=title, type=story_type, page_count=1,
            sequence_number=next(sequences), characters=characters)
        if full:
            sequence.keywords.add(zebra, aardvark)
            received_award(sequence, f'Active award of {title}')
            received_award(sequence, f'Deleted award of {title}',
                           deleted=True)
            sequence.feature_name.add(feature_name)
            shown = appearance(sequence)
            for order_type in (appearance_order, importance_order):
                order = CharacterOrder.objects.create(story=sequence,
                                                      type=order_type)
                CharacterThroughOrder.objects.create(
                    order=order, story_character=shown)
        return sequence

    helpers = {'issue': issue, 'story': story, 'appearance': appearance,
               'received_award': received_award, 'zebra': zebra,
               'aardvark': aardvark, 'importance_order': importance_order,
               'appearance_order': appearance_order}
    return helpers


def _published(client, issue, detail=2):
    """Return the HTML of the public page and its queries."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('show_issue', args=[issue.pk]),
                              {'issue_detail': detail})
    assert response.status_code == 200
    html = re.sub(
        rb'(name="csrfmiddlewaretoken"\s+value="|"X-CSRFToken"\s*:\s*")[^"]+',
        rb'\1TOKEN', response.content)
    return html, list(queries)


def _legacy(client, issue, detail=2):
    """Return the page as the reads per sequence give it."""
    with patch.object(details, '_load_public_story_details',
                      return_value=None, create=True), \
            patch.object(details, '_mark_empty_public_character_panels',
                         return_value=None):
        return _published(client, issue, detail)


def _detail_reads(queries):
    """Return every SELECT that reads a table of DETAIL_TABLES."""
    reads = []
    for query in queries:
        sql = query['sql']
        if not sql.lstrip().upper().startswith('SELECT'):
            continue
        if any(f'`{table}`' in sql for table in DETAIL_TABLES):
            reads.append(sql)
    return reads


def _modal(client, sequence):
    """Return the HTML of the sequence modal (show_story_modal)."""
    response = client.get(reverse('show_story_modal', args=[sequence.pk]))
    assert response.status_code == 200
    return response.content


def _group_appearance(sequence, *, deleted=False):
    """Link a new group to the sequence, deleted or not."""
    name = f'Detail group of sequence {sequence.pk}'
    group = Group.objects.create(
        name=name, sort_name=name, disambiguation='',
        language=sequence.issue.series.language, description='', notes='')
    group_name = GroupNameDetail.objects.create(
        name=name, sort_name=name, group=group, is_official_name=True)
    return StoryGroup.objects.create(story=sequence, group_name=group_name,
                                     notes='', deleted=deleted)


def _section(html, sequence):
    """Return the part of the page that shows one sequence."""
    start = html.index(f'id="character-tabs-{sequence.pk}"'.encode())
    end = html.find(b'id="character-tabs-', start + 1)
    return html[start:] if end == -1 else html[start:end]


def test_detail_reads_do_not_grow_with_the_sequences(client, catalog):
    """Two and four full sequences read the details in the same queries.

    Each sequence has a character and a group, so a check per sequence
    of its appearances, also an exists(), makes the reads grow.
    """
    story = catalog['story']
    for title in ('First full sequence', 'Second full sequence'):
        _group_appearance(story(title))
    _, small = _published(client, catalog['issue'])
    for title in ('Third full sequence', 'Fourth full sequence'):
        _group_appearance(story(title))
    _, large = _published(client, catalog['issue'])

    assert len(_detail_reads(large)) == len(_detail_reads(small))


def _lengths_of_id_lists(sql):
    """Return how many ids each IN list of the statement names."""
    return [ids.count(',') + 1
            for ids in re.findall(r' IN \(([\d, ]+)\)', sql)]


def test_details_of_many_sequences_are_read_for_250_at_a_time(client,
                                                              catalog):
    """An Issue with 251 sequences reads each detail in two statements.

    None names more than 250 sequences, and the last sequence of the
    first part and the only one of the second show their details.
    """
    issue, story = catalog['issue'], catalog['story']
    first = story('Sequence number 0', full=False)
    Story.objects.bulk_create([
        Story(issue=issue, title=f'Sequence number {number}',
              type=first.type, page_count=1, sequence_number=number + 1)
        for number in range(1, 249)])
    last = []
    for number in (250, 251):
        sequence = story(f'Full sequence {number}')
        Story.objects.filter(pk=sequence.pk).update(sequence_number=number)
        _group_appearance(sequence)
        last.append(sequence)

    html, queries = _published(client, issue)

    for sequence in last:
        panel = _section(html, sequence)
        assert f'Detail group of sequence {sequence.pk}'.encode() in panel
        assert f'Active award of {sequence.title}'.encode() in html
    assert html.count(b'Zebra detail keyword') == 2
    for table, ids in (('taggit_taggeditem', [250, 1]),
                       ('gcd_received_award', [250, 1]),
                       ('gcd_character_order', [250, 1]),
                       # by the ids of the two orders of each full sequence
                       ('gcd_character_through_order', [2, 2]),
                       ('gcd_story_character', [250, 1]),
                       ('gcd_group_character', [250, 1])):
        reads = [query['sql'] for query in queries
                 if f'FROM `{table}`' in query['sql']
                 and max(_lengths_of_id_lists(query['sql']), default=0)]
        lengths = [max(_lengths_of_id_lists(sql)) for sql in reads]
        assert lengths == ids, (table, lengths)


def test_each_order_lists_the_characters_of_its_own_sequence(client,
                                                             catalog):
    """
    The orders read together keep their own rows: in each of two
    sequences the order by appearance is the reverse of the order by
    name, and the order by importance puts the second name first.
    """
    story, appearance = catalog['story'], catalog['appearance']
    expected = {}
    for title in ('First ordered sequence', 'Second ordered sequence'):
        sequence = story(title, full=False)
        shown = [appearance(sequence) for _ in range(3)]
        for order_type, order in ((catalog['appearance_order'], (2, 1, 0)),
                                  (catalog['importance_order'], (1, 0, 2))):
            character_order = CharacterOrder.objects.create(
                story=sequence, type=order_type)
            for code, position in enumerate(order):
                CharacterThroughOrder.objects.create(
                    order=character_order, order_code=code,
                    story_character=shown[position])
        names = [name.character.name for name in shown]
        expected[sequence] = [
            names[position] for order in ((0, 1, 2), (2, 1, 0), (1, 0, 2))
            for position in order]

    html, _ = _published(client, catalog['issue'])

    for sequence, names in expected.items():
        assert re.findall(r'<a href="/character/\d+/">([^<]+)</a>',
                          _section(html, sequence).decode()) == names


def test_page_reads_do_not_grow_without_appearances(client, catalog):
    """Sequences with no appearances: the whole page is constant."""
    story = catalog['story']
    for number in range(2):
        sequence = story(f'Plain sequence {number}', full=False)
        sequence.keywords.add(catalog['zebra'])
        catalog['received_award'](sequence, f'Plain award {number}')
    _, small = _published(client, catalog['issue'])
    for number in range(2, 4):
        sequence = story(f'Plain sequence {number}', full=False)
        sequence.keywords.add(catalog['zebra'])
        catalog['received_award'](sequence, f'Plain award {number}')
    _, large = _published(client, catalog['issue'])

    assert len(large) == len(small)


def test_details_show_as_the_reads_per_sequence(client, catalog):
    """The loaded details give the same HTML as the old reads."""
    story = catalog['story']
    full = [story('First full sequence'), story('Second full sequence')]
    keyword_only = story('Sequence with only a keyword', full=False)
    keyword_only.keywords.add(catalog['aardvark'])
    deleted_award = story('Sequence with only a deleted award', full=False)
    catalog['received_award'](deleted_award, 'Only deleted award',
                              deleted=True)
    importance_only = story('Sequence with only an importance order',
                            full=False, characters='Text characters')
    CharacterOrder.objects.create(story=importance_only,
                                  type=catalog['importance_order'])

    html, _ = _published(client, catalog['issue'])
    legacy, _ = _legacy(client, catalog['issue'])

    assert html == legacy
    for sequence in full:
        assert f'Active award of {sequence.title}'.encode() in html
        assert f'Deleted award of {sequence.title}'.encode() not in html
        panel = _section(html, sequence)
        assert f'character-tab-2-{sequence.pk}'.encode() in panel
        assert f'character-tab-3-{sequence.pk}'.encode() in panel
    assert html.count(b'Awards:') == len(full)
    assert b'Only deleted award' not in html
    assert html.count(b'western') == len(full)
    first = html.index(b'Aardvark detail keyword')
    assert first < html.index(b'Zebra detail keyword')
    assert html.count(b'Aardvark detail keyword') == len(full) + 1
    panel = _section(html, importance_only)
    assert f'character-tab-2-{importance_only.pk}'.encode() not in panel
    assert f'character-tab-3-{importance_only.pk}'.encode() in panel


def test_deleted_appearances_show_no_characters_label(client, catalog):
    """Deleted appearances alone do not open the Characters panel."""
    story = catalog['story']
    shown = story('Sequence with an appearance', full=False)
    catalog['appearance'](shown)
    hidden = story('Sequence with a deleted appearance', full=False)
    catalog['appearance'](hidden, deleted=True)
    hidden.synopsis = 'Synopsis keeps the content block'
    hidden.save()

    html, _ = _published(client, catalog['issue'])

    assert f'id="character-tabs-{shown.pk}"'.encode() in html
    assert f'id="character-tabs-{hidden.pk}"'.encode() not in html
    assert b'Synopsis keeps the content block' in html


def test_deleted_group_shows_no_characters_label(client, catalog):
    """A deleted group alone does not open the Characters panel.

    Guard: the issue page leaves the deleted groups out already; the
    sequence modal is checked by the test below.
    """
    story = catalog['story']
    shown = story('Sequence with a group', full=False)
    _group_appearance(shown)
    hidden = story('Sequence with a deleted group', full=False)
    _group_appearance(hidden, deleted=True)
    hidden.synopsis = 'Synopsis keeps the content block'
    hidden.save()

    html, _ = _published(client, catalog['issue'])

    assert f'id="character-tabs-{shown.pk}"'.encode() in html
    assert f'Detail group of sequence {shown.pk}'.encode() in html
    assert f'id="character-tabs-{hidden.pk}"'.encode() not in html
    assert f'Detail group of sequence {hidden.pk}'.encode() not in html
    assert b'Synopsis keeps the content block' in html


@pytest.mark.parametrize('kind', ['character', 'group'])
def test_modal_shows_no_characters_label_for_deleted_ones(client, catalog,
                                                          kind):
    """The sequence modal leaves deleted appearances out, as the issue page.

    An editor who removes every character or group of a sequence soft
    deletes the rows (deleted=True); the preview of the change and the
    issue page then show no Characters label, and the modal must agree
    (the maintainer: "filter for deleted=False in all relevant places",
    #1112 r4759430289). A sequence with a live appearance still shows
    the label, so the check cannot pass on a broken modal.
    """
    link = catalog['appearance'] if kind == 'character' else \
        _group_appearance
    story = catalog['story']
    shown = story(f'Sequence with a live {kind}', full=False)
    link(shown)
    hidden = story(f'Sequence with only a deleted {kind}', full=False)
    link(hidden, deleted=True)
    hidden.synopsis = 'Synopsis of the sequence without appearances'
    hidden.save()

    shown_modal = _modal(client, shown)
    hidden_modal = _modal(client, hidden)

    assert f'id="character-tabs-{shown.pk}"'.encode() in shown_modal
    assert b'Characters:' in shown_modal
    assert f'id="character-tabs-{hidden.pk}"'.encode() not in hidden_modal
    assert b'Characters:' not in hidden_modal
    assert b'Synopsis of the sequence without appearances' in hidden_modal


def _keyword_link(name):
    """Return the link of a sequence keyword as the issue page shows it."""
    url = reverse('show_keyword', kwargs={'keyword': name})
    return f'<a href="{url}story/">{escape(name)}</a>'.encode()


def test_issue_keyword_does_not_show_on_a_sequence_of_the_same_id(
        client, catalog):
    """A keyword of an Issue is not read as one of a sequence.

    Guard: the keywords of all sequences are read at once by object id;
    an Issue whose id equals the id of a sequence of the page keeps its
    keyword to itself.
    """
    issue = catalog['issue']
    first_free = 1 + max(
        Issue.objects.aggregate(top=Max('id'))['top'] or 0,
        Story.objects.aggregate(top=Max('id'))['top'] or 0)
    other_issue = Issue.objects.create(
        pk=first_free, series=issue.series, number='2', sort_code=2,
        key_date='1950-02-00')
    other_issue.keywords.add('Issue only keyword')
    sequence = Story.objects.create(
        pk=first_free, issue=issue, title='Sequence of the same id',
        type=StoryType.objects.get(pk=STORY_TYPES['comic story']),
        page_count=1, sequence_number=1)
    sequence.keywords.add('Sequence own keyword')

    html, _ = _published(client, issue)

    assert _keyword_link('Sequence own keyword') in html
    assert b'Issue only keyword' not in html


def test_keywords_keep_the_name_order_with_case_ties(client, catalog):
    """Keywords come in name order; equal names keep the order of creation.

    Guard: the tags are made in an order unlike the name order, so the
    tie of "dog" and "Dog" shows the order by tag id.
    """
    sequence = catalog['story']('Sequence with keywords', full=False)
    tags = {name: Tag.objects.create(name=name, slug=f'detail-tie-{number}')
            for number, name in enumerate(('Zebra', 'dog', 'apple', 'Dog'))}
    for name in ('Dog', 'Zebra', 'dog', 'apple'):
        sequence.keywords.add(tags[name])

    html, _ = _published(client, catalog['issue'])

    positions = [html.index(_keyword_link(name))
                 for name in ('apple', 'dog', 'Dog', 'Zebra')]
    assert positions == sorted(positions)


def test_awards_show_active_ones_in_year_order(client, catalog):
    """Awards of a sequence come by year; a deleted one is not shown.

    Guard: the awards are made out of year order, so the page order is
    the order of the years.
    """
    sequence = catalog['story']('Sequence with awards', full=False)
    award = Award.objects.create(name='Sequence year award', notes='')

    def received(name, year, deleted=False):
        return ReceivedAward.objects.create(
            content_type=ContentType.objects.get_for_model(Story),
            object_id=sequence.pk, award=award, award_name=name,
            award_year=year, notes='', deleted=deleted)

    later = received('Later prize', 2001)
    earlier = received('Earlier prize', 1999)
    received('Deleted prize', 2000, deleted=True)

    html, _ = _published(client, catalog['issue'])

    assert html.count(b'Awards:') == 1
    assert b'Deleted prize' not in html
    positions = [html.index(f'href="{entry.get_absolute_url()}"'.encode())
                 for entry in (earlier, later)]
    assert positions == sorted(positions)


def test_modal_shows_active_awards_in_year_order(client, catalog):
    """The sequence modal, which reads the awards of its sequence itself,
    shows them by year, as the Issue page; a deleted one is not shown.

    Guard: the awards are made out of year order, so the modal order is
    the order of the years.
    """
    sequence = catalog['story']('Modal sequence with awards', full=False)
    award = Award.objects.create(name='Modal year award', notes='')

    def received(name, year, deleted=False):
        return ReceivedAward.objects.create(
            content_type=ContentType.objects.get_for_model(Story),
            object_id=sequence.pk, award=award, award_name=name,
            award_year=year, notes='', deleted=deleted)

    later = received('Later modal prize', 2001)
    earlier = received('Earlier modal prize', 1999)
    received('Deleted modal prize', 2000, deleted=True)

    html = _modal(client, sequence)

    assert html.count(b'Awards:') == 1
    assert b'Deleted modal prize' not in html
    positions = [html.index(f'href="{entry.get_absolute_url()}"'.encode())
                 for entry in (earlier, later)]
    assert positions == sorted(positions)


def test_issue_preview_does_not_load_the_details(client, catalog):
    """The OI preview keeps its own reads of the staged sequences."""
    sequence = catalog['story']('Published sequence')
    issue = catalog['issue']
    editor = get_user_model().objects.create_user('sequence-detail-editor')
    Indexer.objects.create(user=editor, country=issue.series.country,
                           seen_privacy_policy=True)
    change = Changeset.objects.create(
        state=states.OPEN, indexer=editor, change_type=CTYPES['issue'])
    revision = IssueRevision.objects.create(
        changeset=change, issue=issue, series=issue.series,
        number=issue.number, key_date=issue.key_date)
    StoryRevision.objects.create(
        changeset=change, issue=issue, story=sequence, type=sequence.type,
        title=sequence.title, sequence_number=sequence.sequence_number,
        page_count=sequence.page_count, synopsis='Staged synopsis')
    client.force_login(editor)
    url = reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': revision.pk,
    })

    with patch.object(details, '_load_public_story_details',
                      create=True) as load:
        response = client.get(url)

    load.assert_not_called()
    assert response.status_code == 200
    assert b'Staged synopsis' in response.content


@pytest.mark.parametrize('field', ['job_number', 'genre'])
def test_content_check_stops_at_a_filled_first_field(
        catalog, field, django_assert_num_queries):
    """
    Outside the public Issue page, a sequence with a job number or a
    genre has content without a query: the check stops at the first
    filled field, as on beta, before the genres of its features.
    """
    sequence = catalog['story']('Filled field', full=False)
    Story.objects.filter(pk=sequence.pk).update(**{field: 'J1'})
    sequence = Story.objects.get(pk=sequence.pk)
    with django_assert_num_queries(0):
        assert sequence.has_content()


def test_content_check_uses_the_genres_read_for_the_page(catalog):
    """
    A sequence whose feature genres the public Issue page read has
    content from that read, without a query on the features, when no
    earlier field is filled.
    """
    sequence = Story.objects.get(
        pk=catalog['story']('Page read', full=False).pk)
    sequence._public_has_feature_genre = True
    with CaptureQueriesContext(connection) as queries:
        assert sequence.has_content()
    assert not [query for query in queries.captured_queries
                if 'gcd_feature' in query['sql']]


def test_content_check_reads_the_feature_genres_elsewhere(catalog):
    """
    Outside the public Issue page, a sequence with only a feature that
    has a genre has content: the check still reads the feature genres.
    """
    sequence = catalog['story']('Feature only', full=False)
    sequence.feature_name.add(catalog['story']('Full').feature_name.get())
    assert Story.objects.get(pk=sequence.pk).has_content()


def test_a_feature_without_a_genre_is_no_content(client, catalog):
    """A sequence with only a feature without a genre has no content.

    The page shows it as the reads per sequence did; the page and the
    check outside it agree that it has nothing to show.
    """
    language = catalog['issue'].series.language
    feature = Feature.objects.create(
        name='Feature without genre', sort_name='Feature without genre',
        genre='', language=language, notes='', description='',
        feature_type=FeatureType.objects.get(name='Sequence detail type'))
    sequence = catalog['story']('Feature without genre', full=False)
    sequence.feature_name.add(FeatureNameDetail.objects.create(
        feature=feature, name='Feature without genre',
        sort_name='Feature without genre', is_official_name=True))

    assert not Story.objects.get(pk=sequence.pk).has_content()
    loaded = Story.objects.get(pk=sequence.pk)
    details._load_public_story_details([loaded])
    assert not loaded.has_content()
    html, _ = _published(client, catalog['issue'])
    assert html == _legacy(client, catalog['issue'])[0]
    assert b'Feature without genre' in html
    assert b'<hr></hr>' not in html


@pytest.mark.parametrize('page', ['issue', 'modal'])
def test_awards_of_one_year_show_in_the_order_they_were_added(
        client, catalog, page):
    """Awards of the same year come by their id, on both pages."""
    sequence = catalog['story']('Sequence with tied awards', full=False)
    awards = [catalog['received_award'](sequence, f'Tied award {number}')
              for number in range(3)]

    if page == 'issue':
        html, _ = _published(client, catalog['issue'])
    else:
        html = _modal(client, sequence)

    positions = [html.index(f'href="{entry.get_absolute_url()}"'.encode())
                 for entry in awards]
    assert positions == sorted(positions)


def test_variant_with_its_own_cover_reads_the_features_together(
        client, catalog):
    """
    The page of a variant shows its own cover sequence and the other
    sequences of its base issue. It reads the features of all of them
    together: five more sequences, each with its own feature, and two
    more features of the cover need no more queries.
    """
    base = catalog['issue']
    cover_type, _ = StoryType.objects.get_or_create(
        pk=STORY_TYPES['cover'], defaults={'name': 'cover',
                                           'sort_code': 1006})
    variant = Issue.objects.create(
        series=base.series, number='1', sort_code=2, variant_of=base,
        variant_name='Variant', variant_cover_status=3,
        key_date='1950-01-00')
    used = Feature.objects.get(name='Sequence detail feature')

    def featured(sequence, name):
        """Give the sequence a new feature with a genre."""
        feature = Feature.objects.create(
            name=name, sort_name=name, genre='western',
            language=used.language, feature_type=used.feature_type,
            notes='', description='')
        sequence.feature_name.add(FeatureNameDetail.objects.create(
            feature=feature, name=name, sort_name=name,
            is_official_name=True))

    cover = catalog['story']('Variant cover', full=False)
    Story.objects.filter(pk=cover.pk).update(issue=variant, type=cover_type)
    featured(cover, 'Feature of the cover')
    featured(catalog['story']('First', full=False), 'First feature')
    _, few = _published(client, variant)
    for number in range(5):
        featured(catalog['story'](f'More {number}', full=False),
                 f'More feature {number}')
    for number in range(2):
        featured(cover, f'Cover feature {number}')

    html, many = _published(client, variant)

    assert html == _legacy(client, variant)[0]
    assert b'Feature of the cover' in html
    assert b'Cover feature 1' in html
    assert b'More feature 4' in html
    reads = [sum('FROM `gcd_feature`' in query['sql'] for query in queries)
             for queries in (few, many)]
    assert reads[0] == reads[1]


@pytest.fixture
def indexer_hiding(client, catalog):
    """Sign in an indexer who hides the covers and the letters pages."""
    hidden = [StoryType.objects.get_or_create(
        pk=STORY_TYPES[name],
        defaults={'name': name, 'sort_code': 1000 + STORY_TYPES[name]})[0]
        for name in ('cover', 'letters_page')]
    StoryType.objects.get_or_create(
        pk=STORY_TYPES['ad'], defaults={'name': 'ad', 'sort_code': 1002})
    user = get_user_model().objects.create_user('sequence-detail-reader')
    indexer = Indexer.objects.create(
        user=user, country=catalog['issue'].series.country,
        seen_privacy_policy=True)
    indexer.no_show_sequences.set(hidden)
    client.force_login(user)
    return hidden


def _issue_with_hidden_sequences(catalog, hidden, number):
    """
    Give the issue a cover, a comic story, an ad and then number letters
    pages, each with every detail, a group and a reprint; return them.
    """
    cover, letters = hidden
    ad = StoryType.objects.get(pk=STORY_TYPES['ad'])
    other_issue = Issue.objects.create(
        series=catalog['issue'].series, number='2', sort_code=2,
        key_date='1960-01-00')
    sequences = [catalog['story'](f'Sequence {name}')
                 for name in ['zero', 'one', 'two'] +
                 ['hidden'] * number]
    for sequence, kind in zip(sequences,
                              [cover, None, ad] + [letters] * number):
        if kind:
            sequence.type = kind
            sequence.save()
        _group_appearance(sequence)
        Reprint.objects.create(origin=sequence, notes='',
                               target_issue=other_issue)
    return sequences


def test_nothing_is_read_for_the_sequences_that_the_indexer_hides(
        client, catalog, indexer_hiding):
    """
    The page shows no details of the sequences whose type the signed-in
    indexer hides, so it reads none; the table of contents lists them,
    with a link to the page with all details. The cover shows with its
    details although the indexer hides covers. An ad shows without its
    details, so the page reads none for it either. The page with all
    details reads and shows every sequence.
    """
    cover, comic, ad, *pages = _issue_with_hidden_sequences(
        catalog, indexer_hiding, 2)
    issue = catalog['issue']

    html, queries = _published(client, issue, detail=1)

    assert html == _legacy(client, issue, detail=1)[0]
    shown = re.findall(rb'id="character-tabs-(\d+)"', html)
    assert [int(pk) for pk in shown] == [cover.pk, comic.pk]
    for sequence in (cover, comic):
        assert f'Active award of {sequence.title}'.encode() in html
    links = dict(re.findall(
        rb'<a name="toc_(\d+)" href="([^"]*)"', html))
    for page in pages:
        assert links[str(page.pk).encode()].startswith(b'?issue_detail=2#')
    for sequence in (comic, ad):
        assert links[str(sequence.pk).encode()] == \
            f'#{sequence.pk}'.encode()
    # The table of contents shows the features of every sequence.
    asked = [ids for query in queries
             if '`gcd_story_feature_name`' not in query['sql']
             for ids in re.findall(
                 r'(?:`(?:story|object|origin|target)_id` '
                 r'|`gcd_story`.`id` )IN \(([\d, ]+)\)', query['sql'])
             if '`gcd_reprint`' in query['sql']
             or '`gcd_universe`' in query['sql']
             or '`gcd_story_arc`' in query['sql']
             or any(f'`{table}`' in query['sql'] for table in DETAIL_TABLES)]
    read = {int(pk) for ids in asked for pk in ids.split(',')}
    assert {cover.pk, comic.pk} <= read
    assert not read & {sequence.pk for sequence in (ad, *pages)}

    everything, _ = _published(client, issue)
    assert everything == _legacy(client, issue)[0]
    for sequence in (cover, comic, ad, *pages):
        assert f'id="character-tabs-{sequence.pk}"'.encode() in everything
    for page in pages:
        assert (f'<a name="toc_{page.pk}" href="?issue_detail=2#{page.pk}"'
                .encode() in everything)


def test_the_types_that_the_indexer_hides_are_read_once(
        client, catalog, indexer_hiding):
    """
    The body and the table of contents use one read of the hidden types,
    for any number of sequences and hidden ones; an issue without
    sequences, or a reader who is not signed in, needs none.
    """
    def reads():
        """Return how often the page reads the types the indexer hides."""
        _, queries = _published(client, catalog['issue'], detail=1)
        return sum('`gcd_indexer_no_show_sequences`' in query['sql']
                   for query in queries)

    assert reads() == 0
    _issue_with_hidden_sequences(catalog, indexer_hiding, 3)
    assert reads() == 1
    client.logout()
    assert reads() == 0
