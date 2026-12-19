"""
The compare page, the preview and the edit page of an issue change read
the characters, groups and character orders of its sequences together,
not once for each sequence, and show the same text as before, as do the
issue page and the text of the characters of an approved sequence. A
compare page reads those of its own sequences only, and the total of the
page counts, which walks all the sequences of the change, reads none of
them.
"""

import re
from html import unescape

import pytest

from django.contrib.auth.models import Group as UserGroup
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, CharacterNameDetail,
                             CharacterOrderType, CharacterRelation,
                             CharacterRelationType, CharacterRole, Group,
                             GroupNameDetail, Multiverse, StoryType,
                             Universe)
from apps.oi import states
from apps.oi.models import (Changeset, CharacterOrderRevision,
                            CharacterThroughOrderRevision, CTYPES,
                            IssueRevision, PreviewStory,
                            StoryCharacterRevision, StoryGroupRevision,
                            StoryRevision)
from apps.oi.templatetags.compare import field_value

PAGES = ('compare', 'preview', 'edit page')
PAGE_SIZE = 'apps.oi.templatetags.compare.COMPARE_SEQUENCES_PER_PAGE'
# the appearances of characters and groups, the table that ties a
# character to the group it appears in, the names, characters and groups
# they show, the relations between characters, the roles, the universes
# and their multiverses, and the orders of the characters
CHARACTER_TABLES = ('oi_story_character_revision',
                    'oi_story_character_revision_group_name',
                    'oi_story_group_revision', 'gcd_character_name_detail',
                    'gcd_character', 'gcd_character_relation',
                    'gcd_group_name_detail', 'gcd_group',
                    'gcd_character_role', 'gcd_universe', 'gcd_multiverse',
                    'oi_character_order_revision',
                    'oi_character_through_order',
                    'gcd_character_order_type')
ORDER_TABLES = ('oi_character_order_revision', 'oi_character_through_order',
                'gcd_character_order_type')
APPEARANCE_TABLES = ('oi_story_character_revision',
                     'oi_story_group_revision')
SHOWN = ('compare', 'preview')
CHANGES = re.compile(r'There are\s+(<u>no</u>\s+)?changes\s+to this (\w+)')
ROW = re.compile(r'<tr class="([^"]*)">\s*<td[^>]*>\s*([^<]*?)\s*</td>'
                 r'(.*?)</tr>', re.DOTALL)
CELL = re.compile(r'<td class="pe-1">(.*?)</td>', re.DOTALL)
PANEL = re.compile(r'<div id="character-tabs-\d+">(.*?)<dl>', re.DOTALL)
TAG = re.compile(r'<[^>]+>')
# the ids in the links, which the marks of the changes on the compare page
# can cut out of their tags
LINK_ID = re.compile(r'/(character|group)/\d+/')
NAMED = re.compile(r'`story_revision_id` (?:= (\d+)|IN \(([^)]*)\))')


def _text(html):
    """
    The text of a part of a page, without tags and the ids of its links,
    its spaces collapsed.
    """
    html = LINK_ID.sub(lambda link: '/%s/id/' % link.group(1), html)
    return ' '.join(unescape(TAG.sub(' ', html)).split())


def _character_cells(response, page):
    """
    On the compare page the characters cells, after the mark of their
    row, and whether each sequence and the issue have changes; on the
    preview and the issue page the characters of each sequence.
    """
    content = response.content.decode()
    if page != 'compare':
        return [_text(panel) for panel in PANEL.findall(content)]
    cells = [tuple([' '.join(mark for mark in ('added', 'changed', 'deleted')
                             if mark in row[0].split())] +
                   [_text(cell) for cell in CELL.findall(row[2])])
             for row in ROW.findall(content) if row[1] == 'Characters']
    cells.extend('%schanges to the %s' % ('no ' if no else '', what)
                 for no, what in CHANGES.findall(content))
    return cells


@pytest.fixture
def editor(any_indexer):
    """An editor who can reserve, approve and look at every page."""
    # promotions of the indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        UserGroup.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    return any_indexer


class Cast:
    """
    A hero with the character of his civilian identity, a team with two
    members, a character of a second universe and a new character; the
    first universe belongs to a multiverse, and both universes are first
    published after the issue. The order of the characters by appearance.
    """

    def __init__(self, language):
        """
        Create the characters, the groups, the universes and the relations
        in the given language, as attributes of the cast.
        """
        alias = CharacterRelationType.objects.get_or_create(
          id=2, defaults={'type': 'alias of',
                          'reverse_type': 'secret identity of'})[0]
        version = CharacterRelationType.objects.get_or_create(
          id=3, defaults={'type': 'alternate universe version of',
                          'reverse_type': 'alternate universe version of'})[0]
        for attribute, name, disambiguation in (
          ('hero', 'Some Hero', 'golden age'),
          ('person', 'Some Person', ''), ('first', 'First Member', ''),
          ('second', 'Second Member', ''), ('other', 'Other Hero', ''),
          ('new', 'New Character', '')):
            character = Character.objects.create(
              name=name, sort_name=name, disambiguation=disambiguation,
              language=language, description='', notes='')
            setattr(self, attribute, CharacterNameDetail.objects.create(
              name=name, sort_name=name, character=character,
              is_official_name=True))
        CharacterRelation.objects.create(
          from_character=self.hero.character,
          to_character=self.person.character, relation_type=alias, notes='')
        CharacterRelation.objects.create(
          from_character=self.hero.character,
          to_character=self.other.character, relation_type=version,
          notes='')
        group = Group.objects.create(
          name='Some Team', sort_name='Some Team', disambiguation='',
          language=language, description='', notes='')
        self.team = GroupNameDetail.objects.create(
          name='Some Team', sort_name='Some Team', group=group,
          is_official_name=True)
        self.role = CharacterRole.objects.get_or_create(
          name='Some Role', defaults={'sort_code': 99})[0]
        self.universe = Universe.objects.create(
          name='Some Universe', designation='', year_first_published=1950,
          description='', notes='')
        self.universe.verse = Multiverse.objects.create(
          name='Some Multiverse', mainstream=self.universe)
        self.universe.save()
        self.other_universe = Universe.objects.create(
          name='Other Universe', designation='Earth-2',
          year_first_published=1960, description='', notes='')
        self.by_appearance = CharacterOrderType.objects.get_or_create(
          id=1, defaults={'name': 'appearance'})[0]
        self.by_importance = CharacterOrderType.objects.get_or_create(
          id=2, defaults={'name': 'importance'})[0]


@pytest.fixture
def cast(any_language):
    """The characters, groups and universes of the sequences."""
    return Cast(any_language)


def _reserve(client, editor, issue):
    """The change of issue that the editor reserves on the site."""
    client.force_login(editor)
    response = client.post(reverse('reserve_revision',
                                   kwargs={'model_name': 'issue',
                                           'id': issue.id}))
    assert response.status_code == 302
    return Changeset.objects.get(issuerevisions__issue=issue,
                                 state=states.OPEN)


def _appear(revision, name, universe, **values):
    """The appearance of the character name in the sequence revision."""
    return StoryCharacterRevision.objects.create(
      changeset=revision.changeset, story_revision=revision, character=name,
      universe=universe, **values)


def _add(client, editor, issue, n, cast):
    """
    Reserve issue and add n sequences with the cast: the hero and his
    civilian identity, the team with its two members, the second with a
    role and notes, and the character of the second universe. The first
    sequence names its universe, has a text of characters and orders the
    hero before the character of the second universe, against their names.
    """
    changeset = _reserve(client, editor, issue)
    comic = StoryType.objects.get(name='comic story')
    for number in range(n):
        revision = StoryRevision.objects.create(
          changeset=changeset, issue=issue, type=comic,
          sequence_number=number, page_count=1, no_colors=True,
          no_editing=True, characters='a crowd' if number == 0 else '')
        if number == 0:
            revision.universe.set([cast.universe])
        hero = _appear(revision, cast.hero, cast.universe)
        _appear(revision, cast.person, cast.universe)
        for name, values in ((cast.first, {}),
                             (cast.second, {'role': cast.role,
                                            'notes': 'A note.',
                                            'is_flashback': True})):
            member = _appear(revision, name, cast.universe,
                             group_universe=cast.universe, **values)
            member.group_name.set([cast.team])
        StoryGroupRevision.objects.create(
          changeset=changeset, story_revision=revision,
          group_name=cast.team, universe=cast.universe,
          notes='A team note.' if number == 0 else '')
        other = _appear(revision, cast.other, cast.other_universe)
        if number == 0:
            order = CharacterOrderRevision.objects.create(
              changeset=changeset, story_revision=revision,
              type=cast.by_appearance)
            for code, appearance in enumerate((hero, other)):
                CharacterThroughOrderRevision.objects.create(
                  order=order, story_character=appearance, order_code=code)
    return changeset


def _edit(client, editor, changeset, cast):
    """
    Approve the added sequences and reserve the issue again. Then the
    first sequence loses the character of the second universe, and the
    second member loses his role; the second sequence gets the new
    character and another note on its team.
    """
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=editor, notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')
    issue = changeset.issuerevisions.get().issue
    changeset = _reserve(client, editor, issue)
    first, second = changeset.storyrevisions.order_by('sequence_number')[:2]
    first.story_character_revisions.filter(character=cast.other)\
         .update(deleted=True)
    first.story_character_revisions.filter(character=cast.second)\
         .update(role=None, notes='Another note.')
    _appear(second, cast.new, cast.other_universe)
    second.story_group_revisions.update(notes='Another team note.')
    return changeset


def _page(client, editor, changeset, page, query=''):
    """One of PAGES of changeset, as the editor sees it."""
    client.force_login(editor)
    if page == 'compare':
        response = client.get(reverse('compare',
                                      kwargs={'id': changeset.id}) + query)
    elif page == 'preview':
        response = client.get(reverse(
          'preview_revision',
          kwargs={'model_name': 'issue',
                  'id': changeset.issuerevisions.get().id}))
    else:
        response = client.get(reverse('edit', kwargs={'id': changeset.id}))
    assert response.status_code == 200
    return response


def _tables(queries):
    """The table that each of the statements of queries reads from."""
    found = [re.search(r'\bFROM `(\w+)`', query['sql'])
             for query in queries.captured_queries]
    return [table.group(1) for table in found if table]


def _character_reads(client, editor, changeset):
    """For each page, the statements on each table of the characters."""
    reads = {}
    for page in PAGES:
        with CaptureQueriesContext(connection) as queries:
            _page(client, editor, changeset, page)
        tables = _tables(queries)
        reads[page] = {table: tables.count(table)
                       for table in CHARACTER_TABLES}
    return reads


def _another_issue(editor, issue):
    """A second issue of the series of issue, as approved on the site."""
    changeset = Changeset.objects.create(state=states.OPEN, indexer=editor,
                                         change_type=CTYPES['issue_add'])
    revision = IssueRevision.objects.create(
      changeset=changeset, series=issue.series, after=issue, number='43',
      indicia_publisher=issue.indicia_publisher, no_title=True,
      no_volume=True, no_isbn=True, no_barcode=True, no_rating=True,
      indicia_frequency='monthly', page_count=8, key_date=issue.key_date)
    revision.brand_emblem.set(issue.brand_emblem.all())
    revision.indicia_printer.set(issue.indicia_printer.all())
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return revision.issue


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_character_reads_do_not_grow_with_the_sequences(
      client, editor, cast, any_added_issue, kind):
    """
    The pages of a change with 5 sequences read the tables of the
    characters and groups as often as those of a change with 2.
    """
    reads = []
    for issue, n in ((any_added_issue, 2),
                     (_another_issue(editor, any_added_issue), 5)):
        changeset = _add(client, editor, issue, n, cast)
        if kind == 'edit':
            changeset = _edit(client, editor, changeset, cast)
        reads.append(_character_reads(client, editor, changeset))
    assert reads[0] == reads[1]


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_compare_page_reads_its_own_sequences(
      client, editor, cast, any_added_issue, monkeypatch, kind):
    """
    On a compare page of 2 sequences of a change of 5 the statements on
    the appearances of characters and groups are as many as on the last
    page, of 1 sequence, and they name the sequences of the page only, or
    their previous revisions.
    """
    monkeypatch.setattr(PAGE_SIZE, 2)
    changeset = _add(client, editor, any_added_issue, 5, cast)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset, cast)
    revisions = list(changeset.storyrevisions.order_by('sequence_number',
                                                       'id'))
    counts = []
    for page in (1, 3):
        shown = revisions[(page - 1) * 2:page * 2]
        ids = {revision.id for revision in shown} | {
          revision.previous_revision_id for revision in shown}
        with CaptureQueriesContext(connection) as queries:
            _page(client, editor, changeset, 'compare', '?page=%d' % page)
        statements = [query['sql'] for query in queries.captured_queries
                      if re.search(r'\bFROM `(%s)`' % '|'.join(
                        APPEARANCE_TABLES), query['sql'])]
        named = {int(number) for statement in statements
                 for one, many in NAMED.findall(statement)
                 for number in (one or many).split(',')}
        assert named and named <= ids
        counts.append(len(statements))
    assert counts[0] == counts[1]


def _shown_cells(client, editor, changeset, kind):
    """
    The characters on the compare page and the preview of changeset, and
    for an edit those of the approved sequences on the issue page and as
    text, plain and linked.
    """
    cells = {page: _character_cells(_page(client, editor, changeset, page),
                                    page)
             for page in SHOWN}
    if kind == 'edit':
        issue = changeset.issuerevisions.get().issue
        cells['issue page'] = _character_cells(
          client.get(issue.get_absolute_url()), 'issue page')
        cells['text'] = [
          (story.show_characters_as_text(),
           _text(story.show_characters(css_style=False)))
          for story in issue.active_stories().order_by('sequence_number')]
    return cells


# The characters as the pages showed them before they were read together.
COMPARED = ('Some Team : First Member ; Second Member (flashback) (Some Role) '
            '(A note.) Other Hero (Other Universe - Earth-2) ; Some Hero [ '
            'Some Person ] For information, linked characters with '
            'disambiguation and universe: Some Team - Some Universe: First '
            'Member - Some Multiverse : Some Universe Second Member - Some '
            'Multiverse : Some Universe Other Hero - Other Universe - Earth-2 '
            'Some Hero [golden age] [Some Person] - Some Multiverse : Some '
            'Universe Note: Universe "Some Multiverse : Some Universe" used '
            'before its year first published 1950. Note: Universe "Other '
            'Universe - Earth-2" used before its year first published 1960.')
PANEL_FIRST = ('Characters: Ordered by: Name Appearance Some Team (A team '
               'note.) First Member Second Member (flashback) (Some Role) (A '
               'note.) Other Hero (Other Universe - Earth-2) Some Hero [ Some '
               'Person ] Some Team (A team note.) First Member Second Member '
               '(flashback) (Some Role) (A note.) Some Hero [ Some Person ] '
               'Other Hero (Other Universe - Earth-2) a crowd')
PANEL_PLAIN = ('Characters: Some Team First Member Second Member (flashback) '
               '(Some Role) (A note.) Other Hero (Other Universe - Earth-2) '
               'Some Hero [ Some Person ]')
TEXT = ('Some Team [First Member; Second Member (flashback) (Some Role) (A '
        'note.)]; Other Hero (Other Universe - Earth-2); Some Hero [Some '
        'Person]')
LINKED = ('Some Team : First Member ; Second Member (flashback) (Some Role) (A'
          ' note.) Other Hero (Other Universe - Earth-2) ; Some Hero [ Some '
          'Person ]')
EXPECTED_CELLS = {
  'add': {
    'compare': [
      ('added',
       ('Some Team (A team note.): First Member ; Second Member (flashback) '
        '(Some Role) (A note.) Other Hero (Other Universe - Earth-2) ; Some '
        'Hero [ Some Person ]; a crowd For information, linked characters with'
        ' disambiguation and universe: Some Team - Some Universe: First Member'
        ' - Some Multiverse : Some Universe Second Member - Some Multiverse : '
        'Some Universe Other Hero - Other Universe - Earth-2 Some Hero [golden'
        ' age] [Some Person] - Some Multiverse : Some Universe Note: Universe '
        '"Some Multiverse : Some Universe" used before its year first '
        'published 1950. Note: Universe "Other Universe - Earth-2" used before'
        ' its year first published 1960.')),
      ('added', COMPARED),
      ('added', COMPARED),
      'no changes to the issue',
      'changes to the sequence',
      'changes to the sequence',
      'changes to the sequence',
    ],
    'preview': [
      PANEL_FIRST,
      PANEL_PLAIN,
      PANEL_PLAIN,
    ],
  },
  'edit': {
    'compare': [
      ('changed',
       ('Some Team (A team note.): First Member ; Second Member (flashback) ( '
        'Some Role) (A note.) Other Hero (Other Universe - Earth-2) ; Some '
        'Hero [ Some Person ]; a crowd For information, linked characters with'
        ' disambiguation and universe: Some Team - Some Universe: First Member'
        ' - Some Multiverse : Some Universe Second Member - Some Multiverse : '
        'Some Universe Other Hero - Other Universe - Earth-2 Some Hero [golden'
        ' age] [Some Person] - Some Multiverse : Some Universe Note: Universe '
        '"Some Multiverse : Some Universe" used before its year first '
        'published 1950. Note: Universe "Other Universe - Earth-2" used before'
        ' its year first published 1960.'),
       ('Some Team (A team note.): First Member ; Second Member (flashback) ( '
        'Another note.) Some Hero [ Some Person ]; a crowd For information, '
        'linked characters with disambiguation and universe: Some Team - Some '
        'Universe: First Member - Some Multiverse : Some Universe Second '
        'Member - Some Multiverse : Some Universe Some Hero [golden age] [Some'
        ' Person] - Some Multiverse : Some Universe Note: Universe "Some '
        'Multiverse : Some Universe" used before its year first published '
        '1950.')),
      ('changed',
       COMPARED,
       # beta cuts the link tags of New Character and Other Hero here and
       # shows 'href="/character/id/">' as text: no mark cuts a tag now
       ('Some Team (Another team note.) : First Member ; Second Member '
        '(flashback) (Some Role) (A note.) New Character (Other Universe - '
        'Earth-2) ; Other Hero (Other Universe - Earth-2) ; Some Hero [ Some '
        'Person ] For information, '
        'linked characters with disambiguation and universe: Some Team - Some '
        'Universe: First Member - Some Multiverse : Some Universe Second '
        'Member - Some Multiverse : Some Universe New Character - Other '
        'Universe - Earth-2 Other Hero - Other Universe - Earth-2 Some Hero '
        '[golden age] [Some Person] - Some Multiverse : Some Universe Note: '
        'Universe "Some Multiverse : Some Universe" used before its year first'
        ' published 1950. Note: Universe "Other Universe - Earth-2" used '
        'before its year first published 1960.')),
      ('', COMPARED, COMPARED),
      'no changes to the issue',
      'changes to the sequence',
      'changes to the sequence',
      'no changes to the sequence',
    ],
    'preview': [
      ('Characters: Ordered by: Name Appearance Some Team (A team note.) First'
       ' Member Second Member (flashback) (Another note.) Some Hero [ Some '
       'Person ] Some Team (A team note.) First Member Second Member '
       '(flashback) (Another note.) Some Hero [ Some Person ] a crowd'),
      ('Characters: Some Team (Another team note.) First Member Second Member '
       '(flashback) (Some Role) (A note.) New Character (Other Universe - '
       'Earth-2) Other Hero (Other Universe - Earth-2) Some Hero [ Some Person'
       ' ]'),
      PANEL_PLAIN,
    ],
    'issue page': [
      PANEL_FIRST,
      PANEL_PLAIN,
      PANEL_PLAIN,
    ],
    'text': [
      (('Some Team (A team note.) [First Member; Second Member (flashback) '
        '(Some Role) (A note.)]; Other Hero (Other Universe - Earth-2); Some '
        'Hero [Some Person]; a crowd'),
       ('Some Team (A team note.): First Member ; Second Member (flashback) '
        '(Some Role) (A note.) Other Hero (Other Universe - Earth-2) ; Some '
        'Hero [ Some Person ]; a crowd')),
      (TEXT, LINKED),
      (TEXT, LINKED),
    ],
  },
}


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_character_cells_are_unchanged(client, editor, cast, any_added_issue,
                                       kind):
    """The characters on the pages of a change of 3 sequences, as on beta."""
    changeset = _add(client, editor, any_added_issue, 3, cast)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset, cast)
    assert _shown_cells(client, editor, changeset, kind) == \
        EXPECTED_CELLS[kind]


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['add', 'edit'])
def test_page_count_reads_no_character(client, editor, cast,
                                       any_added_issue, kind):
    """
    The total of the page counts on the compare page, which covers all
    the sequences of the change, reads none of their characters.
    """
    changeset = _add(client, editor, any_added_issue, 3, cast)
    if kind == 'edit':
        changeset = _edit(client, editor, changeset, cast)
    with CaptureQueriesContext(connection) as queries:
        text = field_value(changeset.issuerevisions.get(), 'page_count')
    assert text.endswith('total sum of story page counts is 3)')
    assert set(_tables(queries)).isdisjoint(CHARACTER_TABLES)


@pytest.mark.django_db
def test_characters_of_a_page_still_order_and_count(client, editor, cast,
                                                    any_added_issue):
    """
    With the characters that came with the list of a page, an order of
    the characters still lists those of its sequence by id, and the
    characters of the sequence and of its preview still count.
    """
    changeset = _add(client, editor, any_added_issue, 1, cast)
    revision = StoryRevision.objects.prefetch_related(
      *StoryRevision.character_prefetches(previous=False),
      'character_order_revisions').get(changeset=changeset)
    order = revision.character_order_revisions.all()[0]
    assert order.story_revision is revision
    assert isinstance(revision.active_characters, list)
    names = [character.character.name if character else None
             for character, code in order.story_characters()]
    assert names == ['Some Hero', 'Other Hero', None, 'First Member',
                     'Second Member']
    assert revision.appearing_characters.count() == 5
    assert PreviewStory.init(revision).appearing_characters.count() == 5


def _delete_group(first, second, cast):
    """The team of the second sequence is deleted."""
    second.story_group_revisions.update(deleted=True)


def _delete_order(first, second, cast):
    """The order of the characters of the first sequence is deleted."""
    first.character_order_revisions.update(deleted=True)


def _without_universe(first, second, cast):
    """
    The first sequence names no universe, and the hero and his civilian
    identity appear in it without one.
    """
    first.universe.clear()
    first.story_character_revisions.filter(
      character__in=(cast.hero, cast.person)).update(universe=None)


def _second_order(first, second, cast):
    """
    A second order of the characters of the first sequence, by importance:
    the second member before the hero.
    """
    order = CharacterOrderRevision.objects.create(
      changeset=first.changeset, story_revision=first,
      type=cast.by_importance)
    for code, name in enumerate((cast.second, cast.hero)):
        CharacterThroughOrderRevision.objects.create(
          order=order, order_code=code,
          story_character=first.story_character_revisions.get(character=name))


VARIANTS = {'deleted group': _delete_group, 'deleted order': _delete_order,
            'without a universe': _without_universe,
            'second order': _second_order}
EDITED = EXPECTED_CELLS['edit']
FIRST, SECOND = EDITED['compare'][:2]
TAIL = ['no changes to the issue', 'changes to the sequence',
        'changes to the sequence']
WITHOUT_GROUP = (
  'New Character (Other Universe - Earth-2) ; Other Hero (Other Universe - '
  'Earth-2) ; Some Hero [ Some Person ] For information, linked characters '
  'with disambiguation and universe: New Character - Other Universe - '
  'Earth-2 Other Hero - Other Universe - Earth-2 Some Hero [golden age] '
  '[Some Person] - Some Multiverse : Some Universe Note: Universe "Some '
  'Multiverse : Some Universe" used before its year first published 1950. '
  'Note: Universe "Other Universe - Earth-2" used before its year first '
  'published 1960.')
WITHOUT_UNIVERSE = (
  'Some Team (A team note.): First Member ; Second Member (flashback) ( '
  'Another note.) Some Hero [ Some Person ]; a crowd For information, '
  'linked characters with disambiguation and universe: Some Team - Some '
  'Universe: First Member - Some Multiverse : Some Universe Second Member - '
  'Some Multiverse : Some Universe Some Hero [golden age] [Some Person] '
  'Note: Universe "Some Multiverse : Some Universe" used before its year '
  'first published 1950.')
TEAM_FIRST = ('Some Team (A team note.) First Member Second Member '
              '(flashback) (Another note.) Some Hero [ Some Person ]')
EXPECTED_VARIANTS = {
  'deleted group': {
    'compare': [FIRST, ('changed', COMPARED, WITHOUT_GROUP)] + TAIL,
    'preview': [
      EDITED['preview'][0],
      ('Characters: First Member New Character (Other Universe - Earth-2) '
       'Other Hero (Other Universe - Earth-2) Second Member (flashback) '
       '(Some Role) (A note.) Some Hero [ Some Person ]')],
  },
  'deleted order': {
    'compare': [FIRST, SECOND] + TAIL,
    'preview': ['Characters: %s a crowd' % TEAM_FIRST, EDITED['preview'][1]],
  },
  'second order': {
    'compare': [FIRST, SECOND] + TAIL,
    'preview': [
      ('Characters: Ordered by: Name Appearance Importance %s %s Some Team '
       '(A team note.) Second Member (flashback) (Another note.) First '
       'Member Some Hero [ Some Person ] a crowd' % (TEAM_FIRST, TEAM_FIRST)),
      EDITED['preview'][1]],
  },
  'without a universe': {
    'compare': [('changed', FIRST[1], WITHOUT_UNIVERSE), SECOND] + TAIL,
    'preview': [
      ('Characters: Ordered by: Name Appearance %s (without a universe) %s '
       '(without a universe) a crowd' % (TEAM_FIRST, TEAM_FIRST)),
      EDITED['preview'][1]],
  },
}


def _edited(client, editor, cast, issue, variant):
    """
    The edit of 2 sequences of issue, as _edit leaves it, with the change
    of variant in VARIANTS.
    """
    changeset = _add(client, editor, issue, 2, cast)
    changeset = _edit(client, editor, changeset, cast)
    first, second = changeset.storyrevisions.order_by('sequence_number')[:2]
    VARIANTS[variant](first, second, cast)
    return changeset


@pytest.mark.django_db
@pytest.mark.parametrize('variant', sorted(VARIANTS))
def test_character_cells_of_variants(client, editor, cast, any_added_issue,
                                     variant):
    """
    The characters on the compare page and the preview, as on beta, for
    an edit with a deleted group, with a deleted order, with characters
    without a universe in a sequence without one, and with a second order.
    """
    changeset = _edited(client, editor, cast, any_added_issue, variant)
    cells = {page: _character_cells(_page(client, editor, changeset, page),
                                    page)
             for page in SHOWN}
    assert cells == EXPECTED_VARIANTS[variant]


@pytest.mark.django_db
def test_a_second_order_reads_the_orders_only(client, editor, cast,
                                              any_added_issue):
    """
    A second order of the characters of a sequence adds statements on
    the tables of the orders only, on the preview: its type and its rows.
    This growth, per order, is left.
    """
    changeset = _add(client, editor, any_added_issue, 2, cast)
    changeset = _edit(client, editor, changeset, cast)
    before = _character_reads(client, editor, changeset)
    first = changeset.storyrevisions.order_by('sequence_number')[0]
    _second_order(first, None, cast)
    after = _character_reads(client, editor, changeset)
    growth = {page: {table: after[page][table] - before[page][table]
                     for table in CHARACTER_TABLES
                     if after[page][table] != before[page][table]}
              for page in PAGES}
    assert all(set(grown) <= set(ORDER_TABLES) for grown in growth.values())
    assert growth == {'compare': {}, 'edit page': {},
                      'preview': {'gcd_character_order_type': 1,
                                  'oi_character_through_order': 1}}
