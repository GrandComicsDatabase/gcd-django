"""
The copy of several cached sequences runs the same number of statements for
one or many sequences, its preview the same for one or many items of a
sequence, and the renumbering of the sequences already in the issue the
same for one or many of them (speed rule: queries constant in the
items). The copies hold the values of their sources, as one copy per
sequence did.
"""
from datetime import timedelta
from html.parser import HTMLParser
from unittest.mock import patch

import pytest

from django.contrib.auth.models import Permission
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from apps.gcd.models import (
    CREDIT_TYPES, STORY_TYPES, BiblioEntry, Creator, CreatorNameDetail,
    CreditType, FeatureLogo, FeatureNameDetail, Issue, NameType, Series,
    Story, StoryCharacter, StoryCredit, StoryGroup, StoryType)
from apps.gcd.models.character import Universe
from apps.oi import states
from apps.oi.models import (
    CTYPES, BiblioEntryRevision, Changeset, IssueRevision, StoryRevision,
    get_keywords)
from apps.oi.tests import test_copy_sequence_queries as copy_sequence
from apps.oi.tests.test_copy_sequence_queries import (
    SIZES, SOURCED_BLANK, WARM_UP, _assert_copied, _sequence, _statements)
from apps.oi.tests.test_copy_story_arc_translation import new_arc
from apps.oi.tests.test_translation_in_feature import linked
from apps.oi.tests.test_translation_in_feature import new as new_feature
from apps.stddata.models import Date, Language

# the single value fields a copy takes from its source unchanged
KEPT_FIELDS = ('title', 'title_inferred', 'feature', 'page_count',
               'page_count_uncertain', 'script', 'pencils', 'inks', 'colors',
               'letters', 'editing', 'no_script', 'no_pencils', 'no_inks',
               'no_colors', 'no_letters', 'no_editing', 'job_number', 'genre',
               'characters', 'synopsis', 'reprint_notes', 'notes',
               'first_line')
MANY_TO_MANY = ('feature_object', 'feature_name', 'feature_logo',
                'story_arc', 'universe')
BIBLIO_FIELDS = ('page_began', 'page_ended', 'abstract', 'doi')

# the creators, characters, groups and other rows a sequence refers to
parts = copy_sequence.parts


class FormFields(HTMLParser):
    """
    The action and the fields one form of a page submits as the page
    renders it: hidden inputs, checked checkboxes and the submit input
    named submit, the one the user clicks; with all_boxes every
    checkbox of the form, as a user who ticks them all.
    """

    def __init__(self, form_id, all_boxes=False, submit=None):
        """
        Read the form with the id form_id; all_boxes ticks every checkbox,
        submit is the name of the submit input that _form sends.
        """
        super().__init__()
        self.form_id, self.all_boxes = form_id, all_boxes
        self.submit = submit
        self.inside, self.action, self.fields = False, None, []

    def handle_starttag(self, tag, attrs):
        """
        Note the start of the form and its action; inside it, keep the
        name and value of each input the browser would submit.
        """
        attrs = dict(attrs)
        if tag == 'form':
            self.inside = attrs.get('id') == self.form_id
            if self.inside:
                self.action = attrs.get('action')
        elif tag == 'input' and self.inside and attrs.get('name'):
            kind = attrs.get('type', 'text')
            if kind == 'checkbox' and not (
                  self.all_boxes or 'checked' in attrs):
                return
            if kind == 'submit' and attrs['name'] != self.submit:
                return
            if kind in ('hidden', 'checkbox', 'text', 'submit'):
                self.fields.append((attrs['name'], attrs.get('value', '')))

    def handle_endtag(self, tag):
        """Stop keeping inputs at the end of a form."""
        if tag == 'form':
            self.inside = False


def _form(response, form_id, all_boxes=False, submit=None):
    """Return the action and the POST data of a form of the response."""
    assert response.status_code == 200
    parser = FormFields(form_id, all_boxes, submit)
    parser.feed(response.content.decode())
    assert parser.action, 'no form %s on the page' % form_id
    data = {}
    for name, value in parser.fields:
        data.setdefault(name, []).append(value)
    return parser.action, data


@pytest.fixture
def editor(client, any_indexer):
    """The holder of the changes, logged in, who may reserve."""
    any_indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    client.force_login(any_indexer)
    return any_indexer


def _target(issue, indexer):
    """
    Return the revision of the issue in a new open change of it; the
    revisions of earlier changes of the test give up the approved one, so
    that each round of a test copies into an issue revision of its own.
    """
    IssueRevision.objects.filter(
      issue=issue, changeset__state=states.OPEN).update(
      previous_revision=None)
    changeset = Changeset.objects.create(indexer=indexer, state=states.OPEN,
                                         change_type=CTYPES['issue'])
    return IssueRevision.clone(issue, changeset)


def _story_type(name):
    """Return the sequence type with the name."""
    return StoryType.objects.get(id=STORY_TYPES[name])


def _features(story, number, language):
    """
    Give the story two feature names, a logo of the first feature, a story
    arc, a universe and two keywords, each its own.
    """
    features = [new_feature('Feature %d %s' % (number, letter), language)
                for letter in 'ab']
    story.feature_object.add(features[0])
    story.feature_name.add(*[feature.official_name()
                             for feature in features])
    logo = FeatureLogo.objects.create(name='Logo %d' % number,
                                      sort_name='Logo %d' % number, notes='')
    logo.feature.add(features[0])
    story.feature_logo.add(logo)
    story.story_arc.add(new_arc('Arc %d' % number, language))
    story.universe.add(Universe.objects.create(
      multiverse='Test', name='Universe %d' % number, designation='1',
      description='', notes=''))
    story.keywords.add('keyword %d b' % number, 'keyword %d a' % number)


def _source(base, parts, type_name='comic story', n=3):
    """
    Return a new sequence of the type in the issue of base, with n credits,
    characters and groups and its own features, and the rows written into
    its credits, characters and groups.
    """
    story, written = _sequence(base, n, parts)
    story.type = _story_type(type_name)
    story.first_line = 'First line %d' % story.id
    story.save()
    _features(story, story.id, parts.language)
    if type_name == 'about comics':
        entry = BiblioEntry(story_ptr=story)
        entry.__dict__.update(story.__dict__)
        entry.page_began, entry.page_ended = 3, 7
        entry.abstract, entry.doi = 'Some abstract', '10.1000/test'
        entry.save()
    return Story.objects.get(id=story.id), written


def _elsewhere(story):
    """
    Return a copy of the story in a copy of its issue in a copy of its
    series, so that sequences made from it are not in the issue of the
    story: the sources of a copy into that issue.
    """
    series = Series.objects.get(id=story.issue.series_id)
    series.pk = None
    series.save()
    issue = Issue.objects.get(id=story.issue_id)
    issue.pk = None
    issue.series = series
    issue.number = '2'
    issue.save()
    story = Story.objects.get(id=story.id)
    story.pk = None
    story.issue = issue
    story.save()
    return story


def _select_key(client, issue_revision, position):
    """
    Open the selection of sequences to copy into the issue revision from
    the Copy Sequence button of the change, at the position; return the
    address of the selection.
    """
    response = client.get(
      reverse('add_story', kwargs={
        'issue_revision_id': issue_revision.id,
        'changeset_id': issue_revision.changeset_id}),
      {'copy': 'Copy Sequence', 'added_sequence_number': position})
    assert response.status_code == 302
    return response.url


def _selection(client, issue_revision, stories, cover=None, position=None):
    """
    Cache the stories and the cover; return the address of the selection
    and the POST data that ticks them with the copy of credits and
    characters, which asks for the preview.
    """
    url = _select_key(client, issue_revision,
                      issue_revision.next_sequence_number()
                      if position is None else position)
    session = client.session
    session['cached_stories'] = [story.id for story in stories]
    session['cached_covers'] = [cover.id] if cover else []
    session.save()
    data = {'copy_selected_cached_objects': 'story',
            'cached_objects': ['story_%d' % story.id for story in stories],
            'copy_credit_info': 'on', 'copy_characters': 'on'}
    if cover:
        data['selected_covers'] = ['cover_%d' % cover.id]
    return url, data


def _preview(client, issue_revision, stories, cover=None, position=None):
    """Return the preview of the copy of the stories and the cover."""
    return client.post(*_selection(client, issue_revision, stories, cover,
                                   position))


def _confirm(client, preview):
    """Submit the confirmation form of the preview as the page renders it."""
    action, data = _form(preview, 'confirm-bulk-copy')
    return client.post(action, data)


def _copies(issue_revision):
    """Return the sequence revisions of the change in their order."""
    return list(issue_revision.changeset.storyrevisions.order_by(
      'sequence_number', 'id'))


@pytest.mark.django_db
def test_copy_of_cached_sequences_runs_the_same_statements(
      client, editor, parts, any_added_story):
    """
    The confirmation of the copy of a cover, an about comics sequence and
    1, 5 or 50 other cached sequences, each with credits, characters,
    groups, features and keywords, runs the same number of statements.
    """
    issue = any_added_story.issue
    Series.objects.filter(id=issue.series_id).update(has_about_comics=True)
    counts = []
    for n in (WARM_UP,) + SIZES:
        target = _target(issue, editor)
        cover, _ = _source(any_added_story, parts, 'cover')
        about, _ = _source(any_added_story, parts, 'about comics')
        stories = [about] + [_source(any_added_story, parts)[0]
                             for _ in range(n)]
        preview = _preview(client, target, stories, cover)

        response, count = _statements(lambda: _confirm(client, preview))

        assert response.status_code == 302
        assert len(_copies(target)) == n + 2
        counts.append(count)

    assert counts[1:] == [counts[1]] * len(SIZES)


@pytest.mark.django_db
def test_copy_of_cached_sequences_stores_the_values_of_each_source(
      client, editor, parts, any_added_story):
    """
    Each copy holds the values, many to many values, keywords, credits,
    characters, groups and bibliographic fields of its source, with the
    sequence numbers from 0 in the order of the preview: the main cover
    first, then the stories in the order of the cache.
    """
    issue = any_added_story.issue
    Series.objects.filter(id=issue.series_id).update(has_about_comics=True)
    target = _target(issue, editor)
    base = _elsewhere(any_added_story)
    cover, cover_rows = _source(base, parts, 'cover')
    about, about_rows = _source(base, parts, 'about comics')
    sources = [_source(base, parts) for _ in range(3)]
    stories = [sources[1][0], about, sources[0][0], sources[2][0]]
    written = {cover.id: cover_rows, about.id: about_rows,
               **{story.id: rows for story, rows in sources}}
    preview = _preview(client, target, stories, cover)

    response = _confirm(client, preview)

    assert response.status_code == 302
    copies = _copies(target)
    assert [copy.sequence_number for copy in copies] == list(range(5))
    for copy, source in zip(copies, [cover] + stories):
        assert copy.type_id == source.type_id
        assert copy.issue_id == issue.id
        assert (copy.source, copy.previous_revision, copy.deleted) == (
          None, None, False)
        for field in KEPT_FIELDS:
            assert getattr(copy, field) == getattr(source, field), field
        for field in MANY_TO_MANY:
            assert set(getattr(copy, field).all()) == set(
              getattr(source, field).all()), field
        assert copy.keywords == get_keywords(source) != ''
        _assert_copied(copy, target.changeset, written[source.id],
                       SOURCED_BLANK)
    entry = BiblioEntryRevision.objects.get(id=copies[2].id)
    for field in BIBLIO_FIELDS:
        assert getattr(entry, field) == getattr(about.biblioentry, field)
    assert not BiblioEntryRevision.objects.filter(
      id__in=[copy.id for copy in copies if copy.id != entry.id]).exists()


@pytest.mark.django_db
def test_copy_of_cached_sequences_to_another_language(
      client, editor, parts, any_added_story):
    """
    In one copy into an issue in another language, the sequences of that
    language keep their title, letters credits, features and story arcs,
    and the others lose them, as one copy per sequence did; the options
    to leave out the story details apply to each sequence alone.
    """
    english_base = _elsewhere(any_added_story)
    german = Language.objects.create(code='XZG', name='Test German')
    Series.objects.filter(id=any_added_story.issue.series_id).update(
      language=german)
    target = _target(any_added_story.issue, editor)
    english = [_source(english_base, parts)[0] for _ in range(2)]
    same = _source(any_added_story, parts)[0]
    letterer = Creator.objects.create(
      gcd_official_name='Some Letterer', birth_date=Date.objects.create(),
      death_date=Date.objects.create())
    letters = {'creator': CreatorNameDetail.objects.create(
                 name='Some Letterer', sort_name='Letterer, Some',
                 creator=letterer, in_script=parts.names[0].in_script,
                 is_official_name=True),
               'credit_type': CreditType.objects.get_or_create(
                 id=CREDIT_TYPES['letters'],
                 defaults={'name': 'letters', 'sort_code': 5})[0]}
    for story in english + [same]:
        story.credits.create(**letters)
    preview = _preview(client, target, english + [same])
    action, data = _form(preview, 'confirm-bulk-copy', all_boxes=True)
    data['omit_story_details_ids'] = [str(english[1].id)]

    response = client.post(action, data)

    assert response.status_code == 302
    copies = _copies(target)
    assert [copy.title for copy in copies] == ['', '', same.title]
    assert [copy.first_line for copy in copies] == ['', '', same.first_line]
    assert [copy.letters for copy in copies] == [
      '?', '?', same.letters]
    assert [copy.story_credit_revisions.filter(
              credit_type_id=CREDIT_TYPES['letters']).count()
            for copy in copies] == [0, 0, 1]
    assert [copy.feature_name.count() for copy in copies] == [0, 0, 2]
    assert [copy.feature_logo.count() for copy in copies] == [0, 0, 1]
    assert [copy.story_arc.count() for copy in copies] == [0, 0, 1]
    assert [copy.universe.count() for copy in copies] == [1, 1, 1]
    assert [copy.keywords for copy in copies] == [
      get_keywords(english[0]), '', get_keywords(same)]


@pytest.mark.django_db
def test_copy_of_cached_sequences_that_misses_a_row_writes_nothing(
      client, editor, parts, any_added_story):
    """
    When the new sequence revisions read back are fewer than the sequences
    copied, the copy stops with an error and leaves no row behind: no
    sequence, credit, character or group revision of the change.
    """
    target = _target(any_added_story.issue, editor)
    stories = [_source(any_added_story, parts)[0] for _ in range(3)]
    preview = _preview(client, target, stories)
    insert = StoryRevision.objects.bulk_create

    def insert_all_but_last(revisions, *args, **kwargs):
        """Insert the sequence revisions without the last one."""
        return insert(list(revisions)[:-1], *args, **kwargs)

    with patch.object(StoryRevision.objects, 'bulk_create',
                      side_effect=insert_all_but_last), \
            pytest.raises(IntegrityError):
        _confirm(client, preview)

    assert not target.changeset.storyrevisions.exists()
    for related in ('storycreditrevisions', 'storycharacterrevisions',
                    'storygrouprevisions'):
        assert not getattr(target.changeset, related).exists(), related


@pytest.mark.django_db
def test_preview_runs_the_same_statements_for_1_5_and_50_items(
      client, editor, parts, any_added_story):
    """
    The preview of the copy of a cached sequence with 50 credits, feature
    names, logos, story arcs and universes runs as many statements as with
    one. Each story also has two universes of its own: with one or two
    universes the page reads no characters for the reference universe,
    with more it reads them once, so 1, 5 and 50 items take the same way.
    """
    target = _target(any_added_story.issue, editor)
    counts = []
    for n in (WARM_UP,) + SIZES:
        story, _ = _sequence(any_added_story, n, parts, ('credits',))
        story.universe.add(*parts.universes)
        for _ in range(n):
            _features(story, next(parts.numbers), parts.language)

        url, data = _selection(client, target, [story])

        response, count = _statements(lambda: client.post(url, data))

        assert response.status_code == 200
        assert b'confirm-bulk-copy' in response.content
        counts.append(count)

    assert counts[1:] == [counts[1]] * len(SIZES)


@pytest.mark.django_db
def test_preview_reads_the_types_of_the_credited_names_once(
      client, editor, parts, any_added_story):
    """
    The preview of the copy of a cached sequence whose 1, 5 or 50 credits
    each name a creator under a name of its own with a type (every second
    one a house name) runs the same number of statements and shows each
    house name as such.
    """
    house = NameType.objects.get_or_create(
      id=5, defaults={'type': 'house'})[0]
    other = NameType.objects.get_or_create(
      id=11, defaults={'type': 'other'})[0]
    target = _target(any_added_story.issue, editor)
    counts = []
    for n in (WARM_UP,) + SIZES:
        story, _ = _sequence(any_added_story, n, parts, ('credits',))
        for index, credit in enumerate(story.credits.order_by('id')):
            creator = Creator.objects.create(
              gcd_official_name='Typed %d' % index,
              birth_date=Date.objects.create(),
              death_date=Date.objects.create())
            credit.creator = CreatorNameDetail.objects.create(
              name='Typed %d' % index, sort_name='Typed %d' % index,
              creator=creator, is_official_name=True,
              type=house if index % 2 else other)
            credit.save()

        url, data = _selection(client, target, [story])

        response, count = _statements(lambda: client.post(url, data))

        assert response.status_code == 200
        assert response.content.count(b'house name') == n // 2
        counts.append(count)

    assert counts[1:] == [counts[1]] * len(SIZES)


def _existing(issue_revision, e):
    """Give the issue revision e sequences of its change, numbered 0..e-1."""
    for number in range(e):
        StoryRevision.objects.create(
          changeset=issue_revision.changeset, issue=issue_revision.issue,
          type=_story_type('comic story'), sequence_number=number,
          title='Existing %d' % number)


@pytest.mark.django_db
def test_copy_at_the_start_renumbers_with_the_same_statements(
      client, editor, parts, any_added_story):
    """
    The copy of a cached sequence before the 1, 5 or 50 sequences already
    in the issue runs the same number of statements, puts the copy at 0
    and moves the others after it in their order.
    """
    story, _ = _source(any_added_story, parts, n=1)
    counts = []
    for e in (WARM_UP,) + SIZES:
        target = _target(any_added_story.issue, editor)
        _existing(target, e)
        preview = _preview(client, target, [story], position=-1)

        response, count = _statements(lambda: _confirm(client, preview))

        assert response.status_code == 302
        assert [(copy.sequence_number, copy.title)
                for copy in _copies(target)] == \
            [(0, story.title)] + [(number + 1, 'Existing %d' % number)
                                  for number in range(e)]
        counts.append(count)

    assert counts[1:] == [counts[1]] * len(SIZES)


@pytest.mark.django_db
def test_copy_of_a_main_cover_renumbers_with_the_same_statements(
      client, editor, parts, any_added_story):
    """
    The copy of one cover, chosen in the selection, into an issue without
    a cover and with 1, 5 or 50 sequences runs the same number of
    statements, puts the cover at 0 and moves the others after it.
    """
    cover, _ = _source(_elsewhere(any_added_story), parts, 'cover', n=1)
    counts = []
    for e in (WARM_UP,) + SIZES:
        target = _target(any_added_story.issue, editor)
        _existing(target, e)
        url = _select_key(client, target, target.next_sequence_number())
        page = client.post(url, {'search_select': '1',
                                 'object_choice': 'story_%d' % cover.id})
        action, data = _form(page, 'confirm', submit='confirm')
        assert 'cover_plan' in data

        response, count = _statements(lambda: client.post(action, data))

        assert response.status_code == 302
        assert [(copy.sequence_number, copy.type_id)
                for copy in _copies(target)] == \
            [(0, STORY_TYPES['cover'])] + [
              (number + 1, STORY_TYPES['comic story'])
              for number in range(e)]
        counts.append(count)

    assert counts[1:] == [counts[1]] * len(SIZES)


@pytest.mark.django_db
@pytest.mark.parametrize('existing_cover', [False, True],
                         ids=['no cover in the change',
                              'a cover in the change'])
def test_copied_covers_after_the_first_become_cover_reprints(
      existing_cover, any_indexer, parts, any_added_story):
    """
    Of the covers that one copy (copied_revisions) adds to an issue, the
    first stays a cover and the later ones become cover reprints (on
    interior page); when the change already has a cover of the issue, all
    of them do, as one copy per cover did. A story keeps its type.
    """
    target = _target(any_added_story.issue, any_indexer)
    if existing_cover:
        StoryRevision.objects.create(
          changeset=target.changeset, issue=target.issue,
          type=_story_type('cover'), sequence_number=0,
          title='Existing cover')
    base = _elsewhere(any_added_story)
    stories = [_source(base, parts, type_name, n=1)[0]
               for type_name in ('cover', 'comic story', 'cover')]

    copies = StoryRevision.copied_revisions(stories, target.changeset,
                                            target)

    reprint = STORY_TYPES['cover reprint (on interior page)']
    assert [StoryRevision.objects.get(id=copy.id).type_id
            for copy in copies] == [
      reprint if existing_cover else STORY_TYPES['cover'],
      STORY_TYPES['comic story'], reprint]


@pytest.mark.django_db
def test_copy_keeps_the_characters_text_only_with_copy_characters(
      any_indexer, parts, any_added_story):
    """
    A copy takes the characters text of its source only when the options
    of its own sequence ask for copy_characters; without it the text
    stays empty, as one copy per sequence did.
    """
    target = _target(any_added_story.issue, any_indexer)
    base = _elsewhere(any_added_story)
    ids = [_source(base, parts, n=1)[0].id for _ in range(2)]
    Story.objects.filter(id__in=ids).update(
      characters='Some Hero; Other Hero')
    stories = [Story.objects.get(id=story_id) for story_id in ids]

    copies = StoryRevision.copied_revisions(
      stories, target.changeset, target,
      {ids[0]: {'copy_characters': True}})

    assert [StoryRevision.objects.get(id=copy.id).characters
            for copy in copies] == ['Some Hero; Other Hero', '']


@pytest.mark.django_db
def test_copy_to_another_language_adds_a_translated_name_once(
      any_indexer, any_language, any_added_story):
    """
    A sequence with two names of one feature, copied into an issue in
    another language where the feature has a translation, gets the name
    of that translation once, as add() of the same name twice adds one.
    """
    german = Language.objects.create(code='XZG', name='Test German')
    spider = linked([('Spider', 'Spinne')], any_language, german)
    any_added_story.feature_name.add(
      spider.official_name(),
      FeatureNameDetail.objects.create(feature=spider, name='The Spider',
                                       sort_name='Spider, The'))
    story = _elsewhere(any_added_story)
    story.feature_name.set(any_added_story.feature_name.all())
    Series.objects.filter(id=any_added_story.issue.series_id).update(
      language=german)
    # read again, with the series in its new language
    target = IssueRevision.objects.get(
      id=_target(any_added_story.issue, any_indexer).id)

    [copy] = StoryRevision.copied_revisions([story], target.changeset,
                                            target)

    assert [name.name for name in copy.feature_name.all()] == ['Spinne']


@pytest.mark.django_db
def test_copy_at_the_start_gives_the_moved_sequences_the_time(
      client, editor, parts, any_added_story):
    """
    The sequences of the change that a copy before them moves get the time
    of that change as modified, as the reordering of the sequences of a
    change saves it with their new numbers (_save_sort_field).
    """
    story, _ = _source(any_added_story, parts, n=1)
    target = _target(any_added_story.issue, editor)
    _existing(target, 2)
    old = timezone.now() - timedelta(days=30)
    target.changeset.storyrevisions.update(modified=old)
    preview = _preview(client, target, [story], position=-1)

    response = _confirm(client, preview)

    assert response.status_code == 302
    moved = _copies(target)[1:]
    assert [(copy.sequence_number, copy.title) for copy in moved] == [
      (1, 'Existing 0'), (2, 'Existing 1')]
    assert [copy.modified > old for copy in moved] == [True, True]


@pytest.mark.django_db
def test_copy_leaves_out_the_story_arc_only_with_omit_story_details(
      any_indexer, parts, any_added_story):
    """
    Of two sequences copied in one copy into an issue in their language,
    the one whose options ask for omit_story_details has no story arc and
    the other keeps the story arc of its source, as one copy per sequence
    did: story_arc is one of the STORY_DETAIL_FIELDS.
    """
    target = _target(any_added_story.issue, any_indexer)
    base = _elsewhere(any_added_story)
    stories = [_source(base, parts, n=1)[0] for _ in range(2)]

    copies = StoryRevision.copied_revisions(
      stories, target.changeset, target,
      {stories[1].id: {'omit_story_details': True}})

    assert [list(copy.story_arc.all()) for copy in copies] == [
      list(stories[0].story_arc.all()), []]
    assert stories[1].story_arc.exists()


@pytest.mark.django_db
def test_copy_gives_each_about_comics_sequence_its_own_bibliography(
      any_indexer, parts, any_added_story):
    """
    Two about comics sequences with different bibliographic entries,
    copied in one copy, each give their copy the pages, abstract and DOI
    of their own entry.
    """
    Series.objects.filter(id=any_added_story.issue.series_id).update(
      has_about_comics=True)
    target = _target(any_added_story.issue, any_indexer)
    base = _elsewhere(any_added_story)
    stories = [_source(base, parts, 'about comics', n=1)[0]
               for _ in range(2)]
    BiblioEntry.objects.filter(id=stories[1].id).update(
      page_began=12, page_ended=19, abstract='Other abstract',
      doi='10.1000/other')

    copies = StoryRevision.copied_revisions(stories, target.changeset,
                                            target)

    assert [tuple(getattr(BiblioEntryRevision.objects.get(id=copy.id),
                          field) for field in BIBLIO_FIELDS)
            for copy in copies] == [
      (3, 7, 'Some abstract', '10.1000/test'),
      (12, 19, 'Other abstract', '10.1000/other')]


@pytest.mark.django_db
@pytest.mark.parametrize('kind, model', [
    ('credits', StoryCredit), ('characters', StoryCharacter),
    ('groups', StoryGroup)], ids=['credit', 'character', 'group'])
def test_copy_leaves_out_the_deleted_items_of_its_source(
      kind, model, any_indexer, parts, any_added_story):
    """
    A sequence with two credits, characters and groups, one of the kind
    deleted, gives its copy the items that are not deleted only, as one
    copy per sequence did: deleted rows are filtered out.
    """
    target = _target(any_added_story.issue, any_indexer)
    story, written = _sequence(_elsewhere(any_added_story), 2, parts)
    last = model.objects.filter(story=story).latest('id')
    model.objects.filter(id=last.id).update(deleted=True)
    setattr(written, kind, getattr(written, kind)[:-1])

    [copy] = StoryRevision.copied_revisions(
      [story], target.changeset, target,
      {story.id: {'copy_credit_info': True, 'copy_characters': True}})

    _assert_copied(copy, target.changeset, written, SOURCED_BLANK)
