# -*- coding: utf-8 -*-
import pytest

from apps.oi.interchange import (
    LIST_RESERVED, REF_RESERVED, NotationError, Ref, escape,
    keywords_of, parse_items, parse_ref, render_ref,
    split_free_text, split_items, tokens_of)


def text_of(tokens):
    """The characters of the tokens."""
    return ''.join(token[0] for token in tokens)


def plain(tokens):
    """True if no token is escaped."""
    return not any(token[1] for token in tokens)


@pytest.mark.parametrize('text', [
    'Doe; Jane', 'a^b', '(The) [Team] {x}', '@home', '&Ben', '=cameo',
    '!death', '#1 Fan', ' leading', 'trailing ', ';;', '  ',
    'two\r\nlines\ttab'])
def test_escaped_name_and_note(text):
    """An escaped text reads back as the same name and note."""
    item, = parse_items('%s (%s)' % (escape(text), escape(text)))
    assert item.name.label == text
    (kind, value, position), = item.qualifiers
    assert (kind, text_of(value)) == ('text', text)


@pytest.mark.parametrize('note, escaped', [
    ('cameo', '^cameo'), ('flashback, death', '^flashback, death'),
    ('napping', 'n^apping'), ('a (b)', 'a ^(b^)')])
def test_note_read_as_keyword_has_an_escape(note, escaped):
    """A note which reads as a keyword gets an escape and stays a note."""
    assert escape(note, keyword=True) == escaped
    item, = parse_items('A (%s)' % escaped)
    (kind, value, position), = item.qualifiers
    assert text_of(value) == note
    assert not plain(value)


@pytest.mark.parametrize('text, keywords', [
    ('Cameo', ('cameo', [])), ('Origin,Death', (None, ['origin', 'death'])),
    ('villain, death', ('villain', ['death'])),
    ('cameo flashback', ('cameo', ['flashback'])),
    ('cameo, villain', None), ('death, death', None), ('Corpse, 2', None),
    ('villain, introduction', None), (' ', None)])
def test_role_and_flags_share_a_qualifier(text, keywords):
    """A qualifier holds flags and at most one role, else it is a note."""
    assert keywords_of(text, {'cameo': 'cameo', 'villain': 'villain'}) == \
        keywords


@pytest.mark.parametrize('name, disambiguation, written', [
    ('DC [circle and serifs]', '', 'DC [circle and serifs]'),
    ('12 Evergreens (trees)', '', '12 Evergreens (trees)'),
    ('@#*!', '', '@#*!'),
    ('Salleck Publications; édition B.D.', '',
     'Salleck Publications^; édition B.D.'),
    ('Royal', 'U. S. Royal; adventure (co',
     'Royal {U. S. Royal^; adventure (co}'),
    ('a^b {c}', '', 'a^^b ^{c^}')])
def test_lists_of_linked_objects_escape_little(name, disambiguation,
                                                written):
    """A list of linked objects escapes only ^ ; { } and reads back."""
    assert render_ref(name, disambiguation, reserved=LIST_RESERVED) == \
        written
    item, = split_items(tokens_of(written), brackets={'{': '}'})
    ref = parse_ref(item, 0, reserved=LIST_RESERVED)
    assert (ref.label, ref.disambiguation or '') == (name, disambiguation)


def test_single_linked_object_keeps_semicolons():
    """A single linked object escapes no semicolon and reads back."""
    written = render_ref('A Seita C.R.L.; Geomais, Lda. (x)',
                         reserved=REF_RESERVED)
    assert written == 'A Seita C.R.L.; Geomais, Lda. (x)'
    assert parse_ref(tokens_of(written), 0, reserved=REF_RESERVED).label == \
        'A Seita C.R.L.; Geomais, Lda. (x)'


def test_anchor_id_and_disambiguation():
    """An anchor of # and digits is an id, any other a disambiguation."""
    items = parse_items('A {#711}; B {711}; C {^#711}; D {^{x^}}; E {}')
    assert [(item.name.id, item.name.disambiguation) for item in items] == [
        (711, None), (None, '711'), (None, '#711'), (None, '{x}'), (None, '')]


def test_qualifier_sigils():
    """The sigil of a qualifier gives its kind, without one it is text."""
    item, = parse_items(
      'A (@Marvel: mainstream) (&The ^(Team^) {#5}) (&&Team {^#1}) '
      '(&@Test: Earth-2^; ^[alt^]) (flashback, death) (cameo) '
      '(as ^[guests^])')
    kinds = [kind for kind, value, position in item.qualifiers]
    assert kinds == ['universe', 'group', 'group_name', 'group_universe',
                     'text', 'text', 'text']
    universe, group, group_name, group_universe = [
      value for kind, value, position in item.qualifiers[:4]]
    assert universe == Ref('Marvel: mainstream', position=4)
    assert (group.label, group.id) == ('The (Team)', 5)
    assert (group_name.label, group_name.disambiguation) == ('Team', '#1')
    assert group_universe.label == 'Test: Earth-2; [alt]'
    assert [text_of(value) for kind, value, position
            in item.qualifiers[4:]] == ['flashback, death', 'cameo',
                                        'as [guests]']


def test_empty_sigils():
    """A sigil without a name is read with the value None."""
    item, = parse_items('A (@) (&@)')
    assert [(kind, value) for kind, value, position in item.qualifiers] == [
        ('universe', None), ('group_universe', None)]
    group, = parse_items('&G (&) (&&)')
    assert group.sigil == '&'
    assert [(kind, value) for kind, value, position in group.qualifiers] == [
        ('group', None), ('group_name', None)]


def test_tree():
    """Universes, groups and characters nest in square brackets."""
    universe, spider = parse_items(
      '@Marvel: mainstream [&The ^(Team^) {^#1} (as ^[guests^]) '
      '[Jane (cameo); Ben (@)]; Logan]; Spider-Man [Peter Parker]')
    assert (universe.sigil, universe.name.label) == ('@', 'Marvel: mainstream')
    team, logan = universe.children
    assert (team.sigil, team.name.label, team.name.disambiguation) == (
      '&', 'The (Team)', '#1')
    assert [member.name.label for member in team.children] == ['Jane', 'Ben']
    assert logan.children is None
    assert spider.children[0].name.label == 'Peter Parker'


@pytest.mark.parametrize('text, free_text, count', [
    (';; Ben Parker (Flashback; Cameo)', 'Ben Parker (Flashback; Cameo)', 0),
    ('A ;; Ben Parker (Flashback; Cameo)', 'Ben Parker (Flashback; Cameo)',
     1),
    ('A ;; x ;; y', 'x ;; y', 1),
    ('A;;x', 'x', 1),
    (';;  two spaces', ' two spaces', 0),
    ('A; B', None, 2),
    ('', None, 0)])
def test_free_text(text, free_text, count):
    """The first ';;' outside brackets starts the free text."""
    tokens, found = split_free_text(tokens_of(text))
    assert found == free_text
    assert len(split_items(tokens)) == count


def test_free_text_escapes_only_caret_and_controls():
    """In the free text only ^ and the control characters are escaped."""
    tokens, free_text = split_free_text(tokens_of(';; a ( ;; [ ^^ ^n'))
    assert free_text == 'a ( ;; [ ^ \n'


@pytest.mark.parametrize('text, position, token', [
    ('Ben Parker (Flashback; Cameo)', 21, ';'),
    ('A (x', 4, ''),
    ('A (x)) ', 5, ')'),
    ('A^', 1, ''),
    ('A ()', 3, ''),
    ('A {#x}', 3, '#x'),
    ('A; ; B', 3, ''),
    ('A;', 2, ''),
    ('A [B] [C]', 6, '[C]'),
    ('A [B; ]', 6, ''),
    ('A (x) B', 6, 'B'),
    ('A (x) {y}', 6, '{y}'),
    ('A {x} y', 6, 'y'),
    ('A [B (x]', 7, ']'),
    ('@', 1, ''),
    ('A (& {x})', 4, '')])
def test_syntax_errors(text, position, token):
    """A syntax error gives the position and the token where it is."""
    with pytest.raises(NotationError) as error:
        parse_items(text)
    assert error.value.kind == 'syntax'
    assert (error.value.position, error.value.token) == (position, token)


def test_second_anchor_names_the_owner():
    """A second anchor names the owner, a third or an empty one is wrong."""
    item, = parse_items('Warlock {Marvel} {Adam Warlock} (cameo)')
    assert (item.name.label, item.name.disambiguation, item.name.owner) == (
      'Warlock', 'Marvel', 'Adam Warlock')
    item, = parse_items('X {} {A}')
    assert (item.name.disambiguation, item.name.owner) == ('', 'A')
    for text, message in (('A {x} {y} {z}', 'more than two anchors'),
                          ('A {x} {}', 'empty anchor')):
        with pytest.raises(NotationError) as error:
            parse_items(text)
        assert error.value.message == message


def test_empty_disambiguation_before_the_second_anchor():
    """An owner without disambiguation follows an empty first anchor."""
    from apps.oi.interchange import render_ref
    assert escape('') == ''
    text = render_ref('X', '', owner='@A')
    assert text == 'X {} {^@A}'
    item, = parse_items(text)
    assert (item.name.disambiguation, item.name.owner) == ('', '@A')


def test_a_lookup_read_but_not_cached_is_an_error(monkeypatch):
    """
    A lookup which read_pending has read and which is still not cached is
    an error at once, so that the rounds of a download always end: a
    reader which forgets to cache would note the same lookup in every
    round until the request fails at its time limit.
    """
    from apps.oi.interchange import Resolver
    resolver = Resolver()
    resolver.start_rounds()
    assert resolver.identities({1, 2}) == set()
    # a reader which reads nothing and caches nothing
    monkeypatch.setattr(Resolver, '_read_identities',
                        lambda self, requests: None)
    assert resolver.read_pending()

    with pytest.raises(RuntimeError):
        resolver.identities({1, 2})


def test_civilian_identities_are_found_in_reads_linear_in_the_appearances():
    """
    The civilian identities of the appearances of a sequence are looked up
    by the character of each appearance, so that the reads of the rows
    grow as the appearances, not as their square (CLAUDE.md, Speed: the
    work of a request constant in the items, never proportional to them;
    1.88 million reads of the rows, 0.46 s, for the 1056 appearances of
    issue 2779173). Each hero keeps its own civilian identity, written as
    on the issue page, 'Hero [Civilian]'.
    """
    from types import SimpleNamespace
    from apps.oi.interchange import _identities
    universe = SimpleNamespace(id=1)

    class Row:
        """An appearance whose character and universe count their reads."""
        reads = 0

        def __init__(self, character_id):
            self._character = SimpleNamespace(character_id=character_id)

        @property
        def character(self):
            """The name of the character, a read counted."""
            Row.reads += 1
            return self._character

        @property
        def universe(self):
            """The universe of the appearance, a read counted."""
            Row.reads += 1
            return universe

    class Resolver:
        """The civilian identity of each hero 2k is the character 2k + 1."""

        def identities(self, ids):
            """The pairs of a hero and its civilian identity among ids."""
            return {(id, id + 1) for id in ids
                    if id % 2 == 0 and id + 1 in ids}

    def reads(heroes):
        """The reads of the rows of the heroes and their identities."""
        Row.reads = 0
        rows = [Row(number) for number in range(2 * heroes)]
        assert _identities(rows, set(), Resolver()) == {
          number: [number + 1] for number in range(0, 2 * heroes, 2)}
        return Row.reads

    few = reads(20)
    assert reads(40) <= 2 * few


def test_civilian_identities_of_a_hero_are_in_its_universe_and_in_order():
    """
    The civilian identities of a hero are its aliases which appear in its
    universe, in the order of the appearances, as the issue page shows
    them (apps/gcd/models/story.py, _build_character_identity_cache); a
    civilian identity which is a member of a group stays in its group.
    Here the hero, character 10, has the civilian identities 7, 5, 3 and
    9: 7 and 3 appear in its universe in that order, though 3 is the
    lower id; 5 appears in another universe and 9 is a member.
    """
    from types import SimpleNamespace
    from apps.oi.interchange import _identities
    universe, other_universe = SimpleNamespace(id=1), SimpleNamespace(id=2)

    def row(character_id, row_universe):
        """An appearance of the character in the universe."""
        return SimpleNamespace(
          character=SimpleNamespace(character_id=character_id),
          universe=row_universe)

    class Resolver:
        """Characters 7, 5, 3 and 9 are civilian identities of 10."""

        def identities(self, ids):
            """The pairs of a hero and its civilian identity among ids."""
            return {(10, civilian) for civilian in (7, 5, 3, 9)
                    if 10 in ids and civilian in ids}

    rows = [row(10, universe), row(7, universe), row(5, other_universe),
            row(3, universe), row(9, universe)]

    assert _identities(rows, {4}, Resolver()) == {0: [1, 3]}
