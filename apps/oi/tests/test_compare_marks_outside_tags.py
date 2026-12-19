"""The marks of the fields with links on the Compare Changes page.

The added and deleted marks of a credit or Characters field go around
whole tags and entities, never into a tag, a link address or an entity:
each side of the page still shows its links and names, and the text
without the marks is the old or the new field.
"""
import re
from types import SimpleNamespace

from apps.gcd.models import CREDIT_TYPES
from apps.oi.templatetags.compare import diff_list, show_diff

MARK = re.compile(r"<span class='(?:added|deleted)'>|</span>")
MARKED = re.compile(r"<span class='(?:added|deleted)'>(.*?)</span>",
                    re.DOTALL)
TAG_OR_ENTITY = re.compile(r'<[^>]*>|&[#\w]+;')

CHARACTER = '<a href="/character/%d/">%s</a>'
GROUP = '<a href="/group/%d/"><b>%s</b></a>: '
CREATOR = '<a href="/creator/%d/">%s</a>'
SIGNATURE = '<a href="/creator_signature/%d/">%s</a>'


def _characters(html):
    """A sequence revision whose Characters field is html."""
    return SimpleNamespace(
      characters='',
      show_characters=lambda css_style, compare: html)


def _script(*links):
    """A sequence revision whose script credits are the links."""
    credits = [SimpleNamespace(
      credit_type_id=CREDIT_TYPES['script'], deleted=False,
      creator=SimpleNamespace(
        display_credit=lambda credit, link=link, **parts: link))
      for link in links]
    return SimpleNamespace(
      script='', story_credit_revisions=SimpleNamespace(
        all=lambda: credits))


def _cells(old, new, field):
    """The old and the new cell of the compare page for the field."""
    diff = diff_list(old, new, field)
    return str(show_diff(diff, 'orig')), str(show_diff(diff, 'new'))


def _cuts(cell):
    """The places of the marks of cell that stand in a tag or an entity."""
    plain = MARK.sub('', cell)
    places = []
    length = 0
    last = 0
    for found in MARK.finditer(cell):
        length += found.start() - last
        places.append(length)
        last = found.end()
    spans = [(found.start(), found.end())
             for found in TAG_OR_ENTITY.finditer(plain)]
    return [place for place in places
            if any(start < place < end for start, end in spans)]


def _check_cells(old_text, new_text, old_cell, new_cell):
    """Each cell is its field with whole marks around whole tags."""
    assert MARK.sub('', old_cell) == old_text
    assert MARK.sub('', new_cell) == new_text
    assert _cuts(old_cell) == []
    assert _cuts(new_cell) == []
    for cell in (old_cell, new_cell):
        assert cell.count('<span') == cell.count('</span>')


def test_signature_link_before_the_same_creator_is_marked_whole():
    """
    A signature credit goes away and the next credit of the same creator
    gets another name: no mark goes into the address of a link.
    """
    old_links = (SIGNATURE % (107, 'Name A'), CREATOR % (108, 'Name B'))
    new_links = (CREATOR % (108, 'Name C'),)

    old_cell, new_cell = _cells(_script(*old_links), _script(*new_links),
                                'script')

    _check_cells('; '.join(old_links), '; '.join(new_links),
                 old_cell, new_cell)


def test_removed_character_before_a_group_is_marked_whole():
    """
    A character of a group goes away, before the next group: the deleted
    mark holds its whole link and the line break after it.
    """
    removed = CHARACTER % (407, 'Hero C') + '<br>'
    kept = GROUP % (205, 'Team D') + CHARACTER % (409, 'Hero D') + '<br>'
    old_text = GROUP % (204, 'Team C') + removed + kept
    new_text = GROUP % (204, 'Team C') + kept

    old_cell, new_cell = _cells(_characters(old_text),
                                _characters(new_text), 'characters')

    _check_cells(old_text, new_text, old_cell, new_cell)
    assert ''.join(MARKED.findall(old_cell)) == removed
    assert MARKED.findall(new_cell) == []


def test_group_that_becomes_a_character_is_marked_whole():
    """
    A group link becomes a character link with the same id and name: the
    marks go around the whole links, not into the addresses.
    """
    rest = CHARACTER % (107, 'Hero A') + '<br>' + CHARACTER % (148, 'Solo A')
    old_text = GROUP % (108, 'Team A') + rest
    new_text = CHARACTER % (108, 'Team A') + ': ' + rest

    old_cell, new_cell = _cells(_characters(old_text),
                                _characters(new_text), 'characters')

    _check_cells(old_text, new_text, old_cell, new_cell)


def test_other_entity_in_a_name_is_marked_whole():
    """
    A name has another escaped character: the mark goes around the whole
    entity, not into it.
    """
    rest = '; ' + CHARACTER % (102, 'Solo B')
    old_text = CHARACTER % (101, 'Tom &amp; Jo') + rest
    new_text = CHARACTER % (101, 'Tom &#x27;Jo') + rest

    old_cell, new_cell = _cells(_characters(old_text),
                                _characters(new_text), 'characters')

    _check_cells(old_text, new_text, old_cell, new_cell)


def test_same_name_of_another_record_shows_no_marks():
    """
    A character is replaced by another one with the same name: as on beta,
    the cells show the two fields without marks, the links whole.
    """
    rest = '; ' + CHARACTER % (150, 'Solo B')
    old_text = CHARACTER % (107, 'Solo A') + rest
    new_text = CHARACTER % (155, 'Solo A') + rest

    old_cell, new_cell = _cells(_characters(old_text),
                                _characters(new_text), 'characters')

    assert (old_cell, new_cell) == (old_text, new_text)


def test_character_added_between_close_ids_is_marked_whole():
    """
    A character is added between two links whose ids start alike: the
    added mark holds its whole link.
    """
    added = CHARACTER % (19, 'Solo N')
    old_text = CHARACTER % (15, 'Solo A') + '; ' + CHARACTER % (16, 'Solo B')
    new_text = old_text.replace('; ', '; %s; ' % added)

    old_cell, new_cell = _cells(_characters(old_text),
                                _characters(new_text), 'characters')

    _check_cells(old_text, new_text, old_cell, new_cell)
    assert added in ''.join(MARKED.findall(new_cell))
    assert MARKED.findall(old_cell) == []


def _marked_letters(cell):
    """The text that the marks of cell show, without its tags."""
    return TAG_OR_ENTITY.sub('', ''.join(MARKED.findall(cell)))


def test_characters_after_a_group_that_becomes_a_character_have_no_mark():
    """
    A group link becomes a character link: the characters after it do not
    change, and they show no mark.
    """
    rest = CHARACTER % (107, 'Hero A') + '<br>' + CHARACTER % (148, 'Solo A')
    old_text = GROUP % (108, 'Team 12 A') + rest
    new_text = CHARACTER % (108, 'Team 15 A') + ': ' + rest

    old_cell, new_cell = _cells(_characters(old_text),
                                _characters(new_text), 'characters')

    _check_cells(old_text, new_text, old_cell, new_cell)
    assert old_cell.endswith(': ' + rest)
    assert new_cell.endswith(': ' + rest)


def test_signature_that_becomes_a_creator_marks_the_changed_letters():
    """
    A signature credit becomes a credit of the creator, and one letter of
    the name changes: the marks show that letter, not the letters that the
    two names share.
    """
    old_text = SIGNATURE % (101, 'Kit 12 Sr')
    new_text = CREATOR % (101, 'Kit 15 Sr')

    old_cell, new_cell = _cells(_script(old_text), _script(new_text),
                                'script')

    _check_cells(old_text, new_text, old_cell, new_cell)
    assert _marked_letters(old_cell) == '2'
    assert _marked_letters(new_cell) == '5'


def test_same_name_of_another_signature_shows_no_marks():
    """
    A signature credit is replaced by another signature with the same
    name: as for a character, the cells show the two fields without
    marks, so no mark closes inside the link and leaves its name out.
    """
    rest = CREATOR % (30, 'Name B')
    old_links = (SIGNATURE % (224, 'Name A'), rest)
    new_links = (SIGNATURE % (253, 'Name A'), rest)

    old_cell, new_cell = _cells(_script(*old_links), _script(*new_links),
                                'script')

    assert (old_cell, new_cell) == ('; '.join(old_links),
                                    '; '.join(new_links))


def test_name_with_an_entity_and_one_more_letter_marks_that_letter():
    """
    A name with an escaped '&' gets one more letter at its end: the added
    mark holds only that letter, and the old cell has no mark. The ';' of
    the entity ends it, so the letters after it are outside the entity.
    """
    rest = '; ' + CHARACTER % (138, 'Solo B')
    old_text = CHARACTER % (243, 'Tom &amp; Jo') + rest
    new_text = CHARACTER % (243, 'Tom &amp; Jox') + rest

    old_cell, new_cell = _cells(_characters(old_text),
                                _characters(new_text), 'characters')

    _check_cells(old_text, new_text, old_cell, new_cell)
    assert MARKED.findall(old_cell) == []
    assert _marked_letters(new_cell) == 'x'


def test_group_that_moves_after_a_character_is_the_only_marked_item():
    """
    A group moves after the character next to it: the marks hold the
    whole group link, and the character link, which both fields have,
    stays outside the marks on each side.
    """
    first = CHARACTER % (349, 'Solo C') + '; '
    group = GROUP % (193, 'Team E')
    moved = CHARACTER % (192, 'Hero E')
    old_text = first + group + '; ' + moved + ' (note 3)'
    new_text = first + moved + ' (note 3); ' + group

    old_cell, new_cell = _cells(_characters(old_text),
                                _characters(new_text), 'characters')

    _check_cells(old_text, new_text, old_cell, new_cell)
    for cell in (old_cell, new_cell):
        marked = ''.join(MARKED.findall(cell))
        assert group in marked
        assert moved not in marked
