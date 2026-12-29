# -*- coding: utf-8 -*-
"""
Interchange representation of an issue with its sequences.

CSV, TSV, JSON and YAML carry the same record: the fields of the issue and
of its sequences, each value in the same text form in all four formats.
JSON and YAML only add their own booleans, CSV and TSV escape ^ and the
control characters of the text fields, so that every cell fits on a line.
Linked objects are written by name and disambiguation, as a person writes
them; an id is accepted, but never needed nor written.

The characters, the credits and the lists of linked objects use one
notation:

  items     := item ('; ' item)*
  item      := [sigil] name [anchor [anchor]] qualifier* [' [' items ']']
  anchor    := ' {' disambiguation '}'           ' {#id}' for an id
  qualifier := ' (' text ')'

A second anchor holds the official name of the character, group, creator
or feature whose name it is.

A reference is resolved in the context of the series: by its id, its
second anchor, its disambiguation (without one preferably an object
without disambiguation), then by preferences, in order: those of the
field, such as the brands of the publisher of the series, the language
of the series, the name which is the official name of its owner, the
names used in the series. A reference is written as the shortest one
which resolves back to the object: the name alone if no other object of
the name is in the scope and the language of the series, else name and
disambiguation, else with the second anchor too, so that writing what was
read gives the same text.

Escapes: '^' before ^ ; ( ) [ ] { }, before a leading @ or &, before
spaces at the start or the end, and ^n ^t ^r for newline, tab and carriage
return. A qualifier is recognized by its sigil or as a keyword, a
qualifier with an escape is never a keyword. The fields which are lists of
linked objects, such as brands or features, have no qualifiers and
members: there only ^ ; { } are escaped, in a single linked object only
^ { }.

The characters of a sequence are a tree written as text, universe -> group
-> character, followed by the free text of the field:

  characters := items [' ;; ' free_text] | ';; ' free_text
  universe   := '@' multiverse ': ' universe ' [' groups, characters ']'
  group      := '&' name [anchor] qualifier* [' [' members ']']
  character  := name [anchor] qualifier* [' [' characters ']']

Qualifiers of a character: '@' universe, '&' group, '&&' group name, '&@'
universe of the group, the flags 'flashback, origin, death', a role such
as 'cameo', and a note. Flags and at most one role may share a qualifier,
separated by commas or spaces, as in '(villain, death)'; any other text
is a note. Of a group: '@' universe, a note, and '&' or '&&'
if its members are linked to the group or to both group and group name,
instead of the group name alone.

Values are inherited down the tree: an item has the universe of its
universe, a member the universe of its group and is a member in the
universe of the group, characters inside a character share its universe.
'(@)' is no universe, '(&@)' a group universe equal to the universe. The
free text escapes only ^ and the control characters.
"""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import partial, reduce

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db.models import (IntegerField, Prefetch, Q, Value,
                              prefetch_related_objects)

from apps.gcd.models import (Brand, CharacterNameDetail, CharacterRelation,
                             CharacterRole, CreatorNameDetail,
                             CreatorSignature, Feature,
                             FeatureLogo, FeatureNameDetail, Group,
                             GroupNameDetail, IndiciaPrinter,
                             IndiciaPublisher, Issue, StoryArc, Universe)
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
from apps.gcd.models.support import GENRES

RESERVED = '^;()[]{}'
# a list of linked objects has no qualifiers and members, only the escape,
# the anchors and the separator are reserved, a single linked object has no
# separator either
LIST_RESERVED = '^;{}'
REF_RESERVED = '^{}'
SIGILS = '@&'
FLAGS = ('flashback', 'origin', 'death')
FREE_TEXT_SEPARATOR = ';;'
# escaped as ^n, ^t, ^r
CONTROLS = {'\n': 'n', '\t': 't', '\r': 'r'}
UNCONTROLS = {code: char for char, code in CONTROLS.items()}
BRACKETS = {'(': ')', '[': ']', '{': '}'}
# how members are linked to their group, by default to the group name
LINKS = ('group', 'group_name')
DEFAULT_LINKS = ('group_name',)
LINK_PATTERNS = [DEFAULT_LINKS, ('group',), LINKS]
# '(&@)': the universe of the group is the universe of the character
SAME = 'same'
# 'alias of' and 'secret identity of', shown by GCD in square brackets
IDENTITY_RELATION = 2


class NotationError(Exception):
    """
    An error in a notation or in its resolution: its kind ('syntax',
    'invalid', 'ambiguous' or 'not_found'), the message, where it is, the
    token and the candidates of an ambiguous or unknown name. The message
    of a name not found quotes the name itself, worded as the import of
    format 1.0 did: 'story type "comic" does not exist'.
    """
    def __init__(self, kind, message, position=None, token='',
                 candidates=()):
        """
        Keeps the parts, the text of the exception is the one of __str__.
        """
        self.kind = kind
        self.message = message
        self.position = position
        self.token = token
        self.candidates = list(candidates)
        super().__init__(str(self))

    def __str__(self):
        """
        The message with the token, the position (counted from one, or a
        path such as a field name) and the candidates, as one sentence
        ending with a period.
        """
        text = self.message
        if self.token and self.kind != 'not_found':
            text += ' "%s"' % self.token
        if self.position is not None:
            if isinstance(self.position, int):
                text = 'at position %d: %s' % (self.position + 1, text)
            else:
                text = 'at %s: %s' % (self.position, text)
        if self.candidates:
            text += ', candidates: %s' % ' | '.join(self.candidates)
        # the errors which _raise_all joins end with their own period
        if not text.endswith('.'):
            text += '.'
        return text


def _syntax_error(message, position, token=''):
    """
    A NotationError of kind 'syntax'.
    """
    return NotationError('syntax', message, position, token)


@dataclass
class Ref:
    """
    A reference to a linked object as written: its name, the id or the
    disambiguation of its anchor, where it is, the official name of the
    owner of the name of its second anchor.
    """
    label: str
    id: int = None
    # None means that no disambiguation was given
    disambiguation: str = None
    position: object = None
    # the official name of the owner of the name
    owner: str = None


@dataclass
class GroupEntry:
    """
    A group of the characters of a sequence as read: the group name, its
    universe, its note and where it is.
    """
    name: Ref
    universe: Ref = None
    notes: str = ''
    position: object = None


@dataclass
class AppearanceEntry:
    """
    A character of the characters of a sequence as read: the values of its
    appearance, the group it is a member of and the names around it.
    """
    name: Ref
    universe: Ref = None
    groups: list = field(default_factory=list)
    group_names: list = field(default_factory=list)
    # a Ref, None or SAME
    group_universe: object = None
    role: str = None
    flags: list = field(default_factory=list)
    notes: str = ''
    position: object = None
    # the group name of the enclosing group and how the member is linked
    member_of: Ref = None
    member_links: tuple = ()
    # the names of the characters inside or around, such as the civilian
    # identity, preferably related characters
    related: list = field(default_factory=list)


@dataclass
class Characters:
    """
    The characters of a sequence as read: the groups, the appearances and
    the free text.
    """
    groups: list = field(default_factory=list)
    appearances: list = field(default_factory=list)
    free_text: str = ''


def universe_label(universe):
    """
    The universe as written in the notation, 'multiverse: universe'.
    """
    return '%s: %s' % (universe.multiverse, universe.universe_name())


def _sorted(objects):
    """
    The objects in the order of their ids.
    """
    return sorted(objects, key=lambda related: related.id)


def _flags(appearance):
    """
    The flags set on the appearance, in the order of FLAGS.
    """
    return [flag for flag in FLAGS if getattr(appearance, 'is_' + flag)]


# notation

def _escaped(char):
    """
    The escape of a character, ^n ^t ^r for the control characters.
    """
    return '^' + CONTROLS.get(char, char)


def escape(text, keyword=False, reserved=RESERVED):
    """
    Escapes a name or a note. A keyword is a note which would read as a
    keyword, such as a role, it gets an escape.
    """
    chars = [_escaped(char) if char in reserved or char in CONTROLS
             else char for char in text]
    # the parser trims spaces and reads a leading @ or & as sigil
    start = len(text) - len(text.lstrip())
    end = len(text.rstrip())
    for index in list(range(start)) + list(range(max(end, start),
                                                 len(text))):
        chars[index] = _escaped(text[index])
    if text and text[0] in SIGILS and reserved == RESERVED:
        chars[0] = _escaped(text[0])
    if keyword and all(len(char) == 1 for char in chars):
        for index, char in enumerate(text):
            if char not in UNCONTROLS:
                chars[index] = _escaped(char)
                break
    return ''.join(chars)


def escape_text(text):
    """
    Escapes a text cell of a flat file or the free text: ^ and the control
    characters.
    """
    return ''.join(_escaped(char) if char == '^' or char in CONTROLS
                   else char for char in text)


def unescape_text(raw, position=None):
    """
    The text with its escapes undone, a syntax error at position for a ^
    at the end.
    """
    text = ''
    index = 0
    while index < len(raw):
        if raw[index] == '^':
            if index + 1 == len(raw):
                raise _syntax_error('dangling escape', position)
            text += UNCONTROLS.get(raw[index + 1], raw[index + 1])
            index += 2
            continue
        text += raw[index]
        index += 1
    return text


def render_ref(label, disambiguation='', object_id=None, owner=None,
               reserved=RESERVED):
    """
    Writes a name with its anchors: the id, else the disambiguation, then
    the official name of the owner.
    """
    text = escape(label, reserved=reserved)
    if object_id is not None:
        text += ' {#%d}' % object_id
    elif disambiguation or owner:
        disambiguation = escape(disambiguation or '', reserved=reserved)
        if disambiguation.startswith('#'):
            disambiguation = '^' + disambiguation
        text += ' {%s}' % disambiguation
    if owner:
        text += ' {%s}' % escape(owner, reserved=reserved)
    return text


# A notation is read as tokens (char, escaped, position), so that only
# unescaped characters have a meaning.

def tokens_of(text, offset=0):
    """
    The tokens of the text, their positions counted from offset; a syntax
    error for a ^ at the end.
    """
    tokens = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == '^':
            if index + 1 < len(text):
                code = text[index + 1]
                tokens.append((UNCONTROLS.get(code, code), True,
                               offset + index))
                index += 2
                continue
            raise _syntax_error('dangling escape', offset + index)
        tokens.append((char, False, offset + index))
        index += 1
    return tokens


def _text(tokens):
    """
    The characters of the tokens, the escapes undone.
    """
    return ''.join(token[0] for token in tokens)


def _end(tokens):
    """
    The position after the tokens in the written text.
    """
    if not tokens:
        return 0
    return tokens[-1][2] + (2 if tokens[-1][1] else 1)


def _is(token, chars):
    """
    True if the token is one of the chars, not escaped.
    """
    return not token[1] and token[0] in chars


def _is_space(token):
    """
    True if the token is a space, not escaped.
    """
    return not token[1] and token[0].isspace()


def _plain(tokens):
    """
    Written without escapes, which a keyword must be.
    """
    return not any(token[1] for token in tokens)


def _strip(tokens):
    """
    The tokens without the spaces, not escaped, at both ends.
    """
    start, end = 0, len(tokens)
    while start < end and _is_space(tokens[start]):
        start += 1
    while end > start and _is_space(tokens[end - 1]):
        end -= 1
    return tokens[start:end]


def _brackets(reserved):
    """
    The brackets with a meaning, the others are text.
    """
    return {opening: closing for opening, closing in BRACKETS.items()
            if opening in reserved}


def _closing(tokens, start, brackets=BRACKETS):
    """
    The index of the bracket closing the one at start, -1 if none.
    """
    stack = []
    for index in range(start, len(tokens)):
        token = tokens[index]
        if _is(token, brackets):
            stack.append(brackets[token[0]])
        elif _is(token, brackets.values()):
            if stack.pop() != token[0]:
                return -1
            if not stack:
                return index
    return -1


def split_items(tokens, brackets=BRACKETS):
    """
    Splits at the semicolons outside brackets, returns the stripped items.
    """
    items = []
    stack = []
    start = 0
    for index, token in enumerate(tokens):
        if _is(token, brackets):
            stack.append(brackets[token[0]])
        elif _is(token, brackets.values()):
            if stack and stack[-1] == token[0]:
                stack.pop()
            else:
                raise _syntax_error('unbalanced bracket', token[2], token[0])
        elif _is(token, ';') and not stack:
            items.append((tokens[start:index], token[2]))
            start = index + 1
    if stack:
        raise _syntax_error('unbalanced bracket', _end(tokens))
    items.append((tokens[start:], _end(tokens)))
    result = []
    for item, end in items:
        item = _strip(item)
        if item:
            result.append(item)
        elif len(items) > 1:
            raise _syntax_error('empty item', end)
    return result


def _free_text_index(tokens):
    """
    The index of the ';;' starting the free text, -1 if there is none.
    """
    depth = 0
    for index, token in enumerate(tokens):
        if _is(token, BRACKETS):
            depth += 1
        elif _is(token, ')]}'):
            depth = max(depth - 1, 0)
        elif depth == 0 and _is(token, ';') and index + 1 < len(tokens) \
                and _is(tokens[index + 1], ';'):
            return index
    return -1


def split_free_text(tokens):
    """
    Returns the tokens of the items and the free text, None without.
    """
    index = _free_text_index(tokens)
    if index < 0:
        return tokens, None
    rest = tokens[index + 2:]
    if rest and _is(rest[0], ' '):
        rest = rest[1:]
    return tokens[:index], _text(rest)


@dataclass
class Item:
    """
    An item of a notation as parsed: its sigil, its name, its qualifiers
    and the items in its square brackets.
    """
    sigil: str
    name: Ref
    # (kind, value, position): kind is a sigil kind with a Ref or None, or
    # 'text' with the tokens of the text
    qualifiers: list = field(default_factory=list)
    # the items in square brackets, None without brackets, and the number
    # of qualifiers before them
    children: list = None
    position: int = 0
    children_at: int = 0


QUALIFIER_SIGILS = (('&@', 'group_universe'), ('&&', 'group_name'),
                    ('&', 'group'), ('@', 'universe'))


def _check_escaped(tokens, reserved=RESERVED):
    """
    A syntax error at the first reserved character which is not escaped.
    """
    for token in tokens:
        if _is(token, reserved):
            raise _syntax_error('unescaped reserved character', token[2],
                                token[0])


def _anchors_end(tokens, start, brackets=BRACKETS):
    """
    The index after the anchors starting at start.
    """
    end = start
    while end < len(tokens) and _is(tokens[end], '{'):
        close = _closing(tokens, end, brackets)
        if close < 0:
            raise _syntax_error('unbalanced bracket', tokens[end][2], '{')
        end = following = close + 1
        while following < len(tokens) and _is_space(tokens[following]):
            following += 1
        if following < len(tokens) and _is(tokens[following], '{'):
            end = following
    return end


def parse_ref(tokens, position, empty=False, reserved=RESERVED):
    """
    A name with its anchors, None for no name if empty is allowed. Only
    the reserved characters need an escape.
    """
    tokens = _strip(tokens)
    brackets = _brackets(reserved)
    brace = next((index for index, token in enumerate(tokens)
                  if _is(token, '{')), -1)
    anchors = []
    if brace >= 0:
        if _anchors_end(tokens, brace, brackets) != len(tokens):
            raise _syntax_error('the anchor {...} must end the name',
                                tokens[brace][2], _text(tokens[brace:]))
        index = brace
        while index < len(tokens):
            if _is(tokens[index], '{'):
                close = _closing(tokens, index, brackets)
                anchors.append(tokens[index + 1:close])
                _check_escaped(anchors[-1], reserved)
                index = close
            index += 1
        if len(anchors) > 2:
            raise _syntax_error('more than two anchors', tokens[brace][2],
                                _text(tokens[brace:]))
        tokens = _strip(tokens[:brace])
    _check_escaped(tokens, reserved)
    label = _text(tokens)
    if not label:
        if empty and not anchors:
            return None
        raise _syntax_error('missing name', position)
    ref = Ref(label, position=tokens[0][2])
    if anchors:
        anchor = anchors[0]
        if anchor and _is(anchor[0], '#'):
            digits = _text(anchor[1:])
            if not digits.isdecimal():
                raise _syntax_error('invalid id', anchor[0][2],
                                    _text(anchor))
            ref.id = int(digits)
        else:
            ref.disambiguation = _text(anchor)
    if len(anchors) == 2:
        ref.owner = _text(anchors[1])
        if not ref.owner:
            raise _syntax_error('empty anchor', position)
    return ref


def _qualifier(tokens, position, sigils):
    """
    The kind and value of the text in round brackets: the kind of its
    sigil with its Ref, None for no name, or 'text' with the tokens.
    """
    tokens = _strip(tokens)
    if not tokens:
        raise _syntax_error('empty qualifier', position)
    for sigil, kind in QUALIFIER_SIGILS if sigils else ():
        if len(tokens) >= len(sigil) and all(
                _is(token, char) for token, char in zip(tokens, sigil)):
            return kind, parse_ref(tokens[len(sigil):],
                                   tokens[0][2] + len(sigil), empty=True)
    _check_escaped(tokens)
    return 'text', tokens


def parse_item(tokens, sigils=True):
    """
    Parses an item, the tokens are stripped and not empty.
    """
    position = tokens[0][2]
    sigil = ''
    if sigils and _is(tokens[0], SIGILS):
        sigil = tokens[0][0]
        tokens = tokens[1:]
    end = _anchors_end(tokens, next(
      (index for index, token in enumerate(tokens)
       if _is(token, '()[]{}')), len(tokens)))
    item = Item(sigil, parse_ref(tokens[:end], position + len(sigil)),
                position=position)
    index = end
    while index < len(tokens):
        token = tokens[index]
        if _is_space(token):
            index += 1
            continue
        if _is(token, '(['):
            close = _closing(tokens, index)
            if close < 0:
                raise _syntax_error('unbalanced bracket', token[2], token[0])
            inner = tokens[index + 1:close]
            if token[0] == '(':
                kind, value = _qualifier(inner, token[2] + 1, sigils)
                item.qualifiers.append((kind, value, token[2] + 1))
            else:
                if item.children is not None:
                    raise _syntax_error('second square bracket', token[2],
                                        _text(tokens[index:close + 1]))
                item.children = [parse_item(child, sigils)
                                 for child in split_items(inner)]
                item.children_at = len(item.qualifiers)
                if not item.children:
                    raise _syntax_error('empty square bracket', token[2])
            index = close + 1
            continue
        if _is(token, ')]}'):
            raise _syntax_error('unbalanced bracket', token[2], token[0])
        if _is(token, '{'):
            raise _syntax_error('the anchor {...} must follow the name',
                                token[2], _text(tokens[index:]))
        raise _syntax_error('text after the brackets', token[2],
                            _text(tokens[index:]))
    return item


def parse_items(text, sigils=True):
    """
    The items of the text, sigils read as such only if sigils is set.
    """
    return [parse_item(item, sigils)
            for item in split_items(tokens_of(text))]


def _render_parsed(ref):
    """
    Writes a parsed reference back as text.
    """
    return render_ref(ref.label, ref.disambiguation, ref.id, ref.owner)


def _render_qualifier(kind, value):
    """
    Writes a parsed qualifier back as text, a note written with an escape
    keeps one.
    """
    if kind == 'text':
        return escape(_text(value), keyword=not _plain(value))
    sigil = {kind: sigil for sigil, kind in QUALIFIER_SIGILS}[kind]
    return sigil if value is None else sigil + _render_parsed(value)


# resolution

# models whose name belongs to another object with disambiguation and
# language
OWNERS = {CharacterNameDetail: 'character', GroupNameDetail: 'group',
          CreatorNameDetail: 'creator', FeatureNameDetail: 'feature'}


def _field_names(model):
    """
    The names of the fields of the model.
    """
    return {field.name for field in model._meta.get_fields()}


def _owner_model(model):
    """
    The model of the owner of a name, the model itself if not a name.
    """
    if model in OWNERS:
        return model._meta.get_field(OWNERS[model]).related_model
    return model


def _owner_object(model, related):
    """
    The owner of a name, the object itself if not a name.
    """
    return getattr(related, OWNERS[model]) if model in OWNERS else related


def label_of(model, related):
    """
    The name of the object as written, of a universe as universe_label.
    """
    if model is Universe:
        return universe_label(related)
    return related.name


def disambiguation_of(model, related):
    """
    The disambiguation of the object or of the owner of the name, '' for
    a model without one.
    """
    return getattr(_owner_object(model, related), 'disambiguation', '')


# the official name of the owner of a name
OFFICIAL_NAMES = {CharacterNameDetail: 'name', GroupNameDetail: 'name',
                  CreatorNameDetail: 'gcd_official_name',
                  FeatureNameDetail: 'name'}


def official_name(model, related):
    """
    The official name of the owner of the name.
    """
    return getattr(_owner_object(model, related), OFFICIAL_NAMES[model])


def _with_disambiguation(name, owner):
    """
    The name as an error shows it, with the disambiguation of its owner.
    """
    if getattr(owner, 'disambiguation', ''):
        return '%s {%s}' % (name, owner.disambiguation)
    return name


def _describe(model, candidate):
    """
    A candidate as an error lists it: name, disambiguation, the language
    of the owner if it has one, and the id.
    """
    owner = _owner_object(model, candidate)
    text = _with_disambiguation(label_of(model, candidate), owner)
    details = ['#%d' % candidate.id]
    if 'language' in _field_names(type(owner)):
        details.insert(0, owner.language.code)
    return '%s (%s)' % (text, ', '.join(details))


def _raise_all(errors):
    """
    Raises the errors as one, each message once, of the kind of the first:
    their sentences one after the other.
    """
    unique = []
    for error in errors:
        if str(error) not in [str(known) for known in unique]:
            unique.append(error)
    if len(unique) == 1:
        raise unique[0]
    raise NotationError(unique[0].kind, ' '.join(
      str(error) for error in unique))


# objects used in the issues or sequences of a series
SERIES_SCOPES = {
  CharacterNameDetail: 'storycharacter__story__issue',
  GroupNameDetail: 'storygroup__story__issue',
  CreatorNameDetail: ('storycredit__story__issue', 'issuecredit__issue'),
  CreatorSignature: 'credits__story__issue',
  Brand: 'issue', IndiciaPublisher: 'issue', IndiciaPrinter: 'issue',
  Feature: 'story__issue', FeatureNameDetail: 'story__issue',
  FeatureLogo: 'story__issue', StoryArc: 'story__issue'}


def _series_links(model, series):
    """
    The links of the objects to the series, a credit, an appearance, a
    sequence or an issue, each as its model, the name of its field of the
    object and the filters of an active link of the series.
    """
    paths = SERIES_SCOPES[model]
    links = []
    for path in (paths,) if isinstance(paths, str) else paths:
        link, *rest = path.split('__')
        relation = model._meta.get_field(link)
        links.append((relation.related_model, relation.field.name,
                      {'__'.join(rest + ['series']): series,
                       'deleted': False}))
    return links


def feature_types(story_type):
    """
    The types of the features GCD allows for a type of sequence.
    """
    if story_type.id == STORY_TYPES['letters_page']:
        return [2]
    if story_type.id == STORY_TYPES['in-house column']:
        return [4]
    if story_type.id in (STORY_TYPES['ad'], STORY_TYPES['comics-form ad']):
        return [1, 3]
    return [1]


# The preferences of the fields, the same for reading and writing; the
# reader of a file uploaded into an issue also prefers the indicia
# publisher and brands that issue already has.

def issue_scopes(series, revision=None):
    """
    The indicia publishers and brands of the publisher of the series, used
    by RecordImporter.issue to read and by the writer of the records. With
    the revision of an issue a file of format 2.0 is uploaded into, the
    records of that revision come first, so that a name the issue's record
    shares with a record of the publisher reads back as the issue's, as
    the issue form keeps the issue's own indicia publisher in its list;
    the writer passes none.
    """
    publisher = series.publisher
    if revision is None:
        return {'indicia_publisher': {'parent': publisher},
                'brand_emblem': {'in_use__publisher': publisher}}
    return {'indicia_publisher': [{'issue_revisions': revision},
                                  {'parent': publisher}],
            'brand_emblem': [{'issue_revisions': revision},
                             {'in_use__publisher': publisher}]}


def story_scopes(story_type, feature_names=()):
    """
    The features of the types GCD allows for the type of the sequence, the
    logos of its features.
    """
    scopes = {}
    if story_type:
        types = feature_types(story_type)
        scopes = {'feature_object': {'feature_type__in': types},
                  'feature_name': {'feature__feature_type__in': types},
                  'feature_logo': [
                    {'feature_name__feature__feature_type__in': types}]}
    if feature_names:
        scopes.setdefault('feature_logo', []).insert(
          0, {'feature_name__in': list(feature_names)})
    return scopes


def signature_scope(creator, generic):
    """
    The signatures of the creator of the credit, generic or not.
    """
    scope = [{'generic': generic}]
    if creator:
        scope.insert(0, {'creator': creator.creator})
    return scope


def membership_scope(group_name):
    """
    The characters which are members of the group.
    """
    return {'character__memberships__group': group_name.group}


def _scope_key(scope):
    """
    The filters of a scope as a key of the caches of the Resolver, of
    _in_scope for one dict and of reference for a dict or a list of
    dicts: the items of each dict sorted by name, lists of values as
    tuples, so that equal filters give equal keys.
    """
    if isinstance(scope, dict):
        return tuple(sorted((name, tuple(value) if isinstance(value, list)
                             else value) for name, value in scope.items()))
    return tuple(_scope_key(filters) for filters in scope)


def _keyed_values(lookups):
    """
    For each (queryset, field name) of lookups, the values of the field in
    the rows of the queryset as a set, in the order of lookups, read in
    one query: the querysets, of any models, joined by UNION ALL, each row
    marked with the number of its lookup, so that each queryset matches
    its rows as it does alone.
    """
    marked = [queryset.order_by().annotate(
                lookup_number=Value(number, output_field=IntegerField()))
              .values_list(name, 'lookup_number')
              for number, (queryset, name) in enumerate(lookups)]
    values = [set() for lookup in lookups]
    if marked:
        rows = marked[0].union(*marked[1:], all=True) if len(marked) > 1 \
               else marked[0]
        for value, number in rows:
            values[number].add(value)
    return values


class Resolver:
    """
    Resolves references, given by name and disambiguation, to database
    objects. Without disambiguation the object without one is taken, or
    the only object of that name. Preferences narrow ambiguous candidates
    down, in order: scopes, filters such as the brands of the publisher,
    the language of the series, the name which is the official name of its
    owner, the names used in the series. Lookups are cached.

    In rounds, as the RecordWriter uses it, a lookup which is not cached
    is noted instead of read, and gives what no object gives; read_pending
    then reads the lookups of the round, each kind in one query.
    """
    def __init__(self, language=None, series=None):
        """
        Resolves for the language and the series, objects or ids; without
        them no language and no series count.
        """
        self.language_id = getattr(language, 'id', language)
        self.series_id = getattr(series, 'id', series)
        self._by_id = defaultdict(dict)
        self._by_label = defaultdict(dict)
        self._roles = None
        self._universes = None
        self._scopes = {}
        # the lookups noted in a round by kind and key, None out of rounds
        self._pending = None
        # the (kind, key) of every lookup read_pending has read, so that
        # _wait tells a lookup read but not cached
        self._read_keys = set()
        # how many lookups _wait has noted, and texts of the round reference
        # has given, so that reference and RecordWriter.issue tell a text or
        # a record worked out from cached lookups alone
        self.noted = 0
        # the texts of reference by object, scope and reserved characters:
        # final ones, worked out from cached lookups alone, and those of the
        # round, worked out while a lookup was noted, which read_pending
        # drops
        self._texts = {}
        self._round_texts = {}

    def start_rounds(self):
        """
        From now on a lookup which is not cached is noted for read_pending,
        not read.
        """
        self._pending = defaultdict(dict)

    def _wait(self, kind, key, request):
        """
        In rounds, notes the request of the lookup of the kind and key for
        read_pending and returns True, the caller gives what no object
        gives; out of rounds returns False, the caller reads it. Callers
        ask only for a lookup which is not cached: one which read_pending
        has already read raises RuntimeError, as noting it again would
        repeat the rounds of RecordWriter.issue without end.
        """
        if self._pending is None:
            return False
        if (kind, key) in self._read_keys:
            raise RuntimeError('the lookup %s %r was read but not cached'
                               % (kind, key))
        self._pending[kind][key] = request
        self.noted += 1
        return True

    def read_ahead(self, objects, character_ids):
        """
        In rounds, before the first one, reads the lookups which
        RecordWriter.issue takes from the rows alone, in the queries of one
        round: the candidates of the name of each (model, object) of
        objects, and the civilian identities among each set of character
        ids of character_ids, those of a sequence. Unread, the first round
        notes them and writes final only the records without names; read
        ahead, it writes final every record whose names need no further
        lookup and notes only the lookups which depend on them, such as
        the identities of a civilian identity: every record is written one
        round less, the 1263 records of the largest issue once, not twice.
        A lookup already cached is not read again.
        """
        for model, related in objects:
            self._candidates(model, label_of(model, related))
        for ids in character_ids:
            self.identities(ids)
        if any(self._pending.values()):
            self.read_pending()

    def read_pending(self):
        """
        Reads the lookups which the last round noted, each kind in one
        query (the candidates one for each model), and returns True;
        with none noted, the round read everything from the cache: ends
        the rounds and returns False. Each lookup is read once: _wait
        refuses one read before, so every round notes only new lookups,
        the lookups of a record are finite and the rounds end.
        """
        pending, self._pending = self._pending, defaultdict(dict)
        # a text worked out while a lookup was noted may change once it is
        # read
        self._round_texts = {}
        if not any(pending.values()):
            self._pending = None
            return False
        self._read_keys.update((kind, key) for kind, keys in pending.items()
                               for key in keys)
        self._read_candidates(pending['candidates'])
        self._read_scopes(pending['scopes'])
        self._read_links(pending['links'])
        self._read_related(pending['related'])
        self._read_identities(pending['identities'])
        return True

    def _read_candidates(self, requests):
        """
        Caches the objects of each (model, label) of the requests, in one
        query for each model: the objects of all its labels, each object
        given to the labels equal to its name in lower case. The database
        comparison ignores case and accents, so the query returns every
        object which _candidates takes for a label, of the name as written
        or, with ignore_case, in another case; one which differs only in
        accents _candidates never takes, and no label gets it. One query of
        a few names for each model, not a UNION of a branch for each name,
        whose time grew faster than the names (0.9 s for 3200 names).
        """
        labels = defaultdict(set)
        for model, label in requests.values():
            labels[model].add(label)
        for model, names in labels.items():
            by_lower = defaultdict(list)
            for label in names:
                by_lower[label.lower()].append(label)
                self._by_label[model][label] = []
            for related in self._queryset(model).filter(
                  name__in=list(names)):
                for label in by_lower[related.name.lower()]:
                    self._by_label[model][label].append(related)

    def _queryset(self, model):
        """
        The objects of the model which are not deleted, a name only of an
        owner which is not deleted, with the owner and language selected.
        """
        queryset = model.objects.all()
        if 'deleted' in _field_names(model):
            queryset = queryset.filter(deleted=False)
        prefix = ''
        if model in OWNERS:
            prefix = OWNERS[model] + '__'
            queryset = queryset.filter(**{prefix + 'deleted': False})
            queryset = queryset.select_related(OWNERS[model])
        if 'language' in _field_names(_owner_model(model)):
            queryset = queryset.select_related(prefix + 'language')
        return queryset

    def _universe_index(self):
        """
        The universes which are not deleted by label, read once, which also
        fills the cache by id.
        """
        if self._universes is None:
            self._universes = defaultdict(list)
            for universe in Universe.objects.filter(deleted=False):
                self._universes[universe_label(universe)].append(universe)
                self._by_id[Universe][universe.id] = universe
        return self._universes

    def _by_object_id(self, model, object_id):
        """
        The object of the model with the id, None if there is none or it is
        deleted; cached.
        """
        if model is Universe:
            self._universe_index()
        if object_id not in self._by_id[model]:
            self._by_id[model][object_id] = self._queryset(model).filter(
              id=object_id).first()
        return self._by_id[model][object_id]

    def _candidates(self, model, label, ignore_case=False):
        """
        The objects of the name, with ignore_case, for text written by hand
        and files of format 1.0, those of the name in another case if none
        has it as written.
        """
        if model is Universe:
            return self._universe_index().get(label, [])
        if label not in self._by_label[model]:
            if self._wait('candidates', (model, label), (model, label)):
                return []
            # the database comparison ignores case and accents
            self._by_label[model][label] = list(
              self._queryset(model).filter(name=label))
        found = self._by_label[model][label]
        exact = [related for related in found if related.name == label]
        if exact or not ignore_case:
            return exact
        return [related for related in found
                if related.name.lower() == label.lower()]

    def _in_scope(self, model, found, scope):
        """
        The objects of found which match the filters of scope, the query
        cached.
        """
        key = (model, tuple(related.id for related in found),
               _scope_key(scope))
        if key not in self._scopes:
            request = (model, [related.id for related in found], scope)
            if self._wait('scopes', key, request):
                return []
            self._read_scopes({key: request})
        return [related for related in found if related.id in
                self._scopes[key]]

    def _read_scopes(self, requests):
        """
        Caches the ids of each (model, ids, scope) of the requests which
        match the filters of scope, in one query with one branch for each
        model and scope: the ids of all its requests, the matching ones
        then given to each request among its own ids. The filters of a
        scope match each object alone, whatever ids are asked with it, so
        the split gives each request what its own branch gave. The
        branches no longer grow with the names: 2 instead of 800 for an
        issue of 400 sequences, 465 instead of 588 for the slowest real
        issue, 138 instead of 263 for another.
        """
        merged = {}
        for model, ids, scope in requests.values():
            merged.setdefault((model, _scope_key(scope)),
                              (model, scope, set()))[2].update(ids)
        matched = dict(zip(merged, _keyed_values(
          [(self._queryset(model).filter(id__in=sorted(ids), **scope), 'id')
           for model, scope, ids in merged.values()])))
        for key, (model, ids, scope) in requests.items():
            self._scopes[key] = matched[model, _scope_key(scope)] & set(ids)

    def _linked(self, model, found, link, name, filters):
        """
        The objects with an active link to the series, queried from the
        links, which is much faster than from the objects.
        """
        key = (model, tuple(related.id for related in found), link, name)
        if key not in self._scopes:
            request = (link, name, [related.id for related in found],
                       filters)
            if self._wait('links', key, request):
                return []
            self._read_links({key: request})
        return [related for related in found if related.id in
                self._scopes[key]]

    def _read_links(self, requests):
        """
        Caches the ids of each (link, name, ids, filters) of the requests
        which have a link with the filters, in one query.
        """
        keys = list(requests)
        for key, ids in zip(keys, _keyed_values(
              [(link.objects.filter(**{name + '__in': ids}, **filters), name)
               for link, name, ids, filters in requests.values()])):
            self._scopes[key] = ids

    def roles(self):
        """
        The roles by lower case name, keywords of the notation, read once.
        """
        if self._roles is None:
            self._roles = {role.name.lower(): role
                           for role in CharacterRole.objects.all()}
        return self._roles

    def role_named(self, text):
        """
        The role of the text in any case, None if there is none.
        """
        return self.roles().get(text.strip().lower())

    def role(self, name, position):
        """
        The role of the name, an 'invalid' error with the roles if none.
        """
        role = self.role_named(name)
        if role is None:
            raise NotationError('invalid', 'unknown role', position, name,
                                sorted(self.roles()))
        return role

    def resolve_ref(self, model, ref, any_disambiguation=False, scope=(),
                    all_preferences=True):
        """
        any_disambiguation is set for the names of files of format 1.0,
        which may also differ in case. Without all_preferences the official
        name and the names used in the series do not count.
        """
        if ref is None:
            return None
        ignore_case = any_disambiguation
        has_disambiguation = 'disambiguation' in _field_names(
          _owner_model(model))
        if not has_disambiguation and ref.disambiguation:
            raise _syntax_error('no disambiguation for a %s' %
                                model._meta.verbose_name, ref.position,
                                ref.disambiguation)
        if ref.id is not None:
            related = self._by_object_id(model, ref.id)
            if related:
                return related
            # no valid id, use the name without disambiguation
            any_disambiguation = ref.disambiguation is None
        candidates = self._candidates(model, ref.label, ignore_case)
        found = candidates
        if ref.owner is not None:
            if model not in OWNERS:
                raise _syntax_error('no second anchor for a %s' %
                                    model._meta.verbose_name, ref.position,
                                    ref.owner)
            found = [related for related in found
                     if official_name(model, related) == ref.owner]
        if has_disambiguation and not any_disambiguation:
            if ref.disambiguation is None:
                found = [related for related in found
                         if not disambiguation_of(model, related)] or found
            else:
                found = [related for related in found
                         if disambiguation_of(model, related) ==
                         ref.disambiguation]
        for filters in [scope] if isinstance(scope, dict) else scope:
            if len(found) > 1:
                found = self._in_scope(model, found, filters) or found
        if len(found) > 1 and self.language_id:
            found = [related for related in found
                     if getattr(_owner_object(model, related), 'language_id',
                                None) == self.language_id] or found
        if all_preferences and ref.owner is None and model in OWNERS and \
           len(found) > 1:
            # preferably the name which is the official name of its owner
            found = [related for related in found
                     if official_name(model, related) == ref.label] or found
        if all_preferences and self.series_id and model in SERIES_SCOPES:
            for link, name, filters in _series_links(model, self.series_id):
                if len(found) > 1:
                    found = self._linked(model, found, link, name,
                                         filters) or found
        if len(found) == 1:
            return found[0]
        if found:
            raise NotationError(
              'ambiguous', 'ambiguous %s' % model._meta.verbose_name,
              ref.position, ref.label,
              [_describe(model, related) for related in found])
        raise NotationError(
          'not_found', '%s "%s" does not exist' % (
            model._meta.verbose_name, ref.label), ref.position,
          ref.label, [_describe(model, related) for related in candidates])

    def reference(self, model, related, scope=(), reserved=RESERVED):
        """
        The shortest reference which resolves back to the object, worked
        out once for each object, scope and reserved characters: the
        RecordWriter asks it for every credit and appearance, 12412 credits
        of 323 creators in the largest issue. The cached lookups do not
        change, so a text worked out from them alone is final; one worked
        out while a lookup was noted holds until read_pending reads it, and
        counts as a noted lookup wherever it is used: a record with such a
        text is not final either.
        """
        key = (model, related.id, _scope_key(scope), reserved)
        if key in self._texts:
            return self._texts[key]
        if key in self._round_texts:
            self.noted += 1
            return self._round_texts[key]
        noted = self.noted
        text = self._reference(model, related, scope, reserved)
        if self.noted == noted:
            self._texts[key] = text
        else:
            self._round_texts[key] = text
        return text

    def _reference(self, model, related, scope, reserved):
        """
        For reference, the shortest reference which resolves back to the
        object: its name alone, as GCD shows it, if no other object of the
        name is in the scope and the language of the series, else with its
        disambiguation, else also with the official name of its owner. A
        duplicate which no name tells apart gets the first.
        """
        label = label_of(model, related)
        disambiguation = disambiguation_of(model, related)
        texts = [render_ref(label, disambiguation, reserved=reserved)]
        if model in OWNERS:
            texts.append(render_ref(label, disambiguation,
                                    owner=official_name(model, related),
                                    reserved=reserved))
        tries = [(text, True) for text in texts]
        if disambiguation:
            # a namesake of the same language needs the disambiguation, even
            # if the official name or the names used in the series tell
            # them apart
            tries.insert(0, (render_ref(label, reserved=reserved), False))
        for text, all_preferences in tries:
            try:
                if self.resolve_ref(model, parse_ref(tokens_of(text), 0,
                                                     reserved=reserved),
                                    scope=scope,
                                    all_preferences=all_preferences) == \
                   related:
                    return text
            except NotationError:
                pass
        return texts[0]

    def resolve_group(self, entry):
        """
        The values of a group of a sequence for the entry: its group name,
        universe and note.
        """
        # universe -> group
        universe = self.resolve_ref(Universe, entry.universe)
        return {
          'group_name': self.resolve_ref(GroupNameDetail, entry.name),
          'universe': universe,
          'notes': entry.notes}

    def related_scope(self, labels):
        """
        The names of the characters which are an identity of a character of
        one of the names, as GCD shows them in square brackets, such as
        Two-Face [Harvey Dent].
        """
        key = ('related', tuple(sorted(labels)))
        if key not in self._scopes:
            if self._wait('related', key, key[1]):
                return {'character__in': []}
            self._read_related({key: key[1]})
        return self._scopes[key]

    def _read_related(self, requests):
        """
        Caches the scope of each set of names of the requests, in two
        queries: the characters of the names, then their identities.
        """
        if not requests:
            return
        keys = list(requests)
        named = _keyed_values(
          [(self._queryset(CharacterNameDetail).filter(name__in=labels),
            'character_id') for labels in requests.values()])
        everyone = set().union(*named)
        pairs = list(CharacterRelation.objects.filter(
          Q(from_character__in=everyone) | Q(to_character__in=everyone),
          relation_type_id=IDENTITY_RELATION)
          .values_list('from_character_id', 'to_character_id'))
        for key, characters in zip(keys, named):
            related = set()
            for first, second in pairs:
                # both, if both are named, as D-Man [Demolition-Man; Dennis
                # Dunphy], two names of D-Man and his identity
                if first in characters:
                    related.add(second)
                if second in characters:
                    related.add(first)
            self._scopes[key] = {'character__in': sorted(related)}

    def identities(self, ids):
        """
        The pairs of a character and its civilian identity among the
        characters of the ids, which GCD shows in square brackets, such as
        Batman [Bruce Wayne]; cached.
        """
        key = ('identities', frozenset(ids))
        if key not in self._scopes:
            if self._wait('identities', key, key[1]):
                return set()
            self._read_identities({key: key[1]})
        return self._scopes[key]

    def _read_identities(self, requests):
        """
        Caches the pairs of each set of ids of the requests, in one query
        for all of them.
        """
        if not requests:
            return
        everyone = set().union(*requests.values())
        pairs = list(CharacterRelation.objects.filter(
          relation_type_id=IDENTITY_RELATION, from_character__in=everyone,
          to_character__in=everyone).values_list('from_character_id',
                                                 'to_character_id'))
        for key, ids in requests.items():
            self._scopes[key] = {(first, second) for first, second in pairs
                                 if first in ids and second in ids}

    def resolve_appearance(self, entry):
        """
        The values of an appearance of a sequence for the entry. A member
        is also linked to its group as the entry says, and is looked for
        among the members of the group; a character with names around it
        among their identities.
        """
        # universe -> group -> character
        universe = self.resolve_ref(Universe, entry.universe)
        if entry.group_universe is SAME:
            group_universe = universe
        else:
            group_universe = self.resolve_ref(Universe, entry.group_universe)
        groups = [self.resolve_ref(Group, ref) for ref in entry.groups]
        group_names = [self.resolve_ref(GroupNameDetail, ref)
                       for ref in entry.group_names]
        scope = []
        if entry.member_of:
            group_name = self.resolve_ref(GroupNameDetail, entry.member_of)
            if 'group' in entry.member_links:
                groups.insert(0, group_name.group)
            if 'group_name' in entry.member_links:
                group_names.insert(0, group_name)
            scope.append(membership_scope(group_name))
        if entry.related:
            scope.append(self.related_scope(entry.related))
        return {
          'character': self.resolve_ref(CharacterNameDetail, entry.name,
                                        scope=scope),
          'universe': universe,
          'group': groups,
          'group_name': group_names,
          'group_universe': group_universe,
          'role': self.role(entry.role, entry.position)
          if entry.role else None,
          'is_flashback': 'flashback' in entry.flags,
          'is_origin': 'origin' in entry.flags,
          'is_death': 'death' in entry.flags,
          'notes': entry.notes}

    def resolve(self, characters):
        """
        Returns the resolved groups and appearances, raises a NotationError
        with all failed references.
        """
        groups, appearances, errors = [], [], []
        for entry in characters.groups:
            try:
                groups.append(self.resolve_group(entry))
            except NotationError as error:
                errors.append(error)
        for entry in characters.appearances:
            try:
                appearances.append(self.resolve_appearance(entry))
            except NotationError as error:
                errors.append(error)
        if errors:
            _raise_all(errors)
        return groups, appearances


# characters

class CharactersReader:
    """
    Reads parsed characters into the entries of the groups and appearances,
    inheriting the values down the tree. Groups are marked with '&',
    universes with '@', and a missing universe is no universe.
    """
    def __init__(self, resolver):
        """
        Reads with the roles of the resolver.
        """
        self.resolver = resolver

    def read(self, items, characters=None):
        """
        Adds the entries of the items to characters, a new Characters if
        None, and returns it.
        """
        characters = characters or Characters()
        for item in items:
            self._item(item, None, characters, top=True)
        return characters

    def _item(self, item, universe, characters, top=False):
        """
        Reads an item in the universe: a universe, only at the top, a group
        or a character.
        """
        if item.sigil == '@':
            if not top or item.children is None or item.qualifiers or \
               item.name.disambiguation is not None or item.name.id:
                raise _syntax_error('a universe is written as '
                                    '"@multiverse: universe [...]" at the '
                                    'top', item.position, item.name.label)
            self._universe(item, Ref(item.name.label,
                                     position=item.name.position), characters)
            return
        if item.sigil == '&':
            self._group(item, universe, characters)
        else:
            self._appearance(item, universe, characters)

    def _universe(self, item, ref, characters):
        """
        Reads the items of a universe in the universe of ref, a syntax error
        for a universe among them.
        """
        for child in item.children:
            if child.sigil == '@':
                raise _syntax_error('a universe in a universe',
                                    child.position, child.name.label)
            self._item(child, ref, characters)

    def _classify(self, kind, value, position, is_group):
        """
        The kinds and values of a qualifier, a role and flags may share one.
        """
        if kind != 'text':
            if kind == 'group_universe' and value is None:
                value = SAME
            return [(kind, value)]
        text, plain = _text(value), _plain(value)
        if plain and not is_group:
            keywords = keywords_of(text, self.resolver.roles())
            if keywords:
                role, flags = keywords
                return ([('role', role.name)] if role else []) + \
                    ([('flags', flags)] if flags else [])
        return [('notes', text)]

    def _qualifiers(self, item, is_group):
        """
        The values of the qualifiers of the item by kind, the groups and
        group names of a character as lists; a syntax error for a kind not
        for a group or a character, or a repeated one.
        """
        values = {}
        kinds = ('universe', 'group', 'group_name', 'notes') if is_group \
            else ('universe', 'group', 'group_name', 'group_universe',
                  'flags', 'role', 'notes')
        for qualifier_kind, qualifier, position in item.qualifiers:
            raw = _render_qualifier(qualifier_kind, qualifier)
            for kind, value in self._classify(qualifier_kind, qualifier,
                                              position, is_group):
                if kind not in kinds:
                    raise _syntax_error('qualifier not for a %s' % (
                                        'group' if is_group else 'character'),
                                        position, raw)
                if kind in ('group', 'group_name'):
                    if is_group != (value is None):
                        raise _syntax_error(
                          'a group links its members with "&" or "&&", a '
                          'character names its groups', position, raw)
                    if not is_group:
                        values.setdefault(kind + 's', []).append(value)
                        continue
                if kind in values:
                    raise _syntax_error('repeated qualifier', position, raw)
                values[kind] = value
        return values

    def _group(self, item, universe, characters):
        """
        Reads a group and its members. A member has the universe of the
        group as universe and as group universe, and is linked to the group
        as the qualifiers '&' and '&&' of the group say.
        """
        values = self._qualifiers(item, is_group=True)
        group_universe = values.get('universe', universe)
        links = tuple(link for link in LINKS if link in values)
        if links == ('group_name',):
            links = DEFAULT_LINKS
        characters.groups.append(GroupEntry(
          item.name, group_universe, values.get('notes', ''), item.position))
        for child in item.children or []:
            if child.sigil:
                raise _syntax_error('a group has only characters as '
                                    'members', child.position,
                                    child.sigil + child.name.label)
            member = self._appearance(child, group_universe, characters,
                                      group_universe)
            member.member_of = item.name
            member.member_links = links or DEFAULT_LINKS

    def _appearance(self, item, universe, characters, group_universe=None):
        """
        Reads a character and the characters inside it, which have its
        universe and are related to it by name; returns its entry.
        """
        values = self._qualifiers(item, is_group=False)
        entry = AppearanceEntry(
          item.name, universe=values.get('universe', universe),
          groups=values.get('groups', []),
          group_names=values.get('group_names', []),
          group_universe=values.get('group_universe', group_universe),
          role=values.get('role'), flags=values.get('flags', []),
          notes=values.get('notes', ''), position=item.position)
        characters.appearances.append(entry)
        # characters inside a character, e.g. its civilian identity
        for child in item.children or []:
            if child.sigil:
                raise _syntax_error('only characters inside a character',
                                    child.position,
                                    child.sigil + child.name.label)
            inside = self._appearance(child, entry.universe, characters)
            entry.related.append(child.name.label)
            inside.related.append(item.name.label)
        return entry


def read_characters(text, resolver):
    """
    Reads the characters of a file, raises NotationError.
    """
    tokens, free_text = split_free_text(tokens_of(text))
    items = [parse_item(item) for item in split_items(tokens)]
    characters = CharactersReader(resolver).read(items)
    characters.free_text = free_text or ''
    return characters


def _same(first, second):
    """
    True if both are the same object by id, or both are None.
    """
    return (first.id if first else None) == (second.id if second else None)


@dataclass
class GroupRow:
    """
    A group of a sequence as stored: group name, universe and note.
    """
    group_name: object
    universe: object
    notes: str


@dataclass
class AppearanceRow:
    """
    An appearance of a sequence as stored, its values with the groups and
    group names in the order of their ids.
    """
    character: object
    universe: object
    groups: list
    group_names: list
    group_universe: object
    role: object
    flags: list
    notes: str


# the attributes in which the groups and the group names of an appearance
# are read as lists (appearance_prefetches), and those in which RecordWriter
# reads the groups and the appearances of a sequence or of its revision
APPEARANCE_GROUPS = 'groups_of_the_file'
APPEARANCE_GROUP_NAMES = 'group_names_of_the_file'
STORY_GROUPS = 'sequence_groups_of_the_file'
STORY_APPEARANCES = 'appearances_of_the_file'


def appearance_prefetches():
    """
    The prefetches of the groups and the group names of appearances, of a
    sequence or of its revision, each read as a list in its attribute
    APPEARANCE_GROUPS or APPEARANCE_GROUP_NAMES for all the appearances
    together: story_rows reads the lists without a related manager and a
    queryset for each appearance, 2 for each of the 2978 appearances of
    issue 2386191 in a download of format 2.0.
    """
    return (Prefetch('group', to_attr=APPEARANCE_GROUPS),
            Prefetch('group_name',
                     queryset=GroupNameDetail.objects.select_related('group'),
                     to_attr=APPEARANCE_GROUP_NAMES))


def story_rows(story, groups=None, appearances=None):
    """
    The groups and appearances of a sequence or of its revision, in the
    order of their creation; groups and appearances, if given, its active
    ones already read with what this reads of them, the groups and group
    names of each appearance with appearance_prefetches.
    """
    if groups is None:
        groups = story.active_groups.select_related('group_name__group',
                                                    'universe')
    if appearances is None:
        appearances = story.active_characters.select_related(
          'character__character', 'universe', 'group_universe', 'role') \
          .prefetch_related(*appearance_prefetches())
    groups = [GroupRow(group.group_name, group.universe, group.notes)
              for group in _sorted(groups)]
    appearances = [
      AppearanceRow(appearance.character, appearance.universe,
                    _sorted(getattr(appearance, APPEARANCE_GROUPS)),
                    _sorted(getattr(appearance, APPEARANCE_GROUP_NAMES)),
                    appearance.group_universe, appearance.role,
                    _flags(appearance), appearance.notes)
      for appearance in _sorted(appearances)]
    return groups, appearances


def _links(group, row):
    """
    How the appearance of the row is linked to the group: 'group',
    'group_name', both or none.
    """
    links = []
    if any(related.id == group.group_name.group_id for related in row.groups):
        links.append('group')
    if any(related.id == group.group_name.id for related in row.group_names):
        links.append('group_name')
    return tuple(links)


def _members(group_rows, appearance_rows):
    """
    The members of each group of the sequence, the appearances linked to
    the group in the universe of the group, and how they are linked: as
    most of them are, with the others linked in more ways.
    """
    assigned = set()
    members = []
    for group in group_rows:
        candidates = [(number, _links(group, row))
                      for number, row in enumerate(appearance_rows)
                      if number not in assigned and
                      _same(row.group_universe, group.universe)]
        candidates = [(number, links) for number, links in candidates
                      if links]
        counts = Counter(links for number, links in candidates)
        links = max(LINK_PATTERNS, key=lambda pattern: (
          counts[pattern], -LINK_PATTERNS.index(pattern)))
        numbers = [number for number, found in candidates
                   if set(links) <= set(found)]
        assigned.update(numbers)
        members.append((links, numbers))
    return members


def keywords_of(text, roles):
    """
    The role and the flags of a qualifier written with keywords only, such
    as 'cameo', 'origin, death' or 'villain death', None for a note.
    """
    text = text.strip().lower()
    if text in roles:
        return roles[text], []
    words = [word for word in re.split(r'[\s,]+', text) if word]
    found = [roles[word] for word in words if word in roles]
    flags = [word for word in words if word in FLAGS]
    if not words or len(found) + len(flags) != len(words) or \
       len(found) > 1 or len(set(flags)) != len(flags):
        return None
    return (found[0] if found else None), flags


def _reads_as_keyword(text, roles):
    """
    True if the text, as a qualifier, would be read as a role or flags.
    """
    return keywords_of(text, roles) is not None


def _render_universe(universe):
    """
    The universe as written, escaped, '' for no universe.
    """
    return escape(universe_label(universe)) if universe else ''


def _identities(appearance_rows, assigned, resolver):
    """
    The civilian identities of each appearance, which GCD shows in square
    brackets after it: the appearances, in its universe, of the characters
    it is an alias of. Each appearance is written once: a member stays in
    its group, an identity of several appearances goes to the first, and an
    appearance with identities is not one itself. The appearances which
    may be identities of one are looked up by their characters, in the
    order of the appearances, so that the work grows as the appearances
    and not as their square (1056 appearances in issue 2779173).
    """
    characters = [row.character.character_id for row in appearance_rows]
    civilians_of = defaultdict(set)
    for character, civilian in resolver.identities(set(characters)):
        civilians_of[character].add(civilian)
    numbers_of = defaultdict(list)
    for number, character in enumerate(characters):
        numbers_of[character].append(number)
    identities, nested = {}, set()
    for number, row in enumerate(appearance_rows):
        if number in nested:
            continue
        candidates = sorted(
          other for civilian in civilians_of.get(characters[number], ())
          for other in numbers_of.get(civilian, ()))
        civilians = [
          other for other in candidates
          if other != number and other not in assigned and
          other not in nested and other not in identities and
          _same(appearance_rows[other].universe, row.universe)]
        if civilians:
            identities[number] = civilians
            nested.update(civilians)
    return identities


def _render_appearance(row, universe, resolver, membership=None,
                       civilians=(), identity_of=None):
    """
    The civilian identities follow the name in square brackets, the names
    are those which the reader, with the same scopes, resolves back.
    """
    qualifiers = []
    if not _same(row.universe, universe):
        qualifiers.append('@' + _render_universe(row.universe))
    groups, group_names = row.groups, row.group_names
    if membership:
        group, links = membership
        if 'group' in links:
            groups = [related for related in groups
                      if related.id != group.group_name.group_id]
        if 'group_name' in links:
            group_names = [related for related in group_names
                           if related.id != group.group_name.id]
    qualifiers += ['&' + resolver.reference(Group, related)
                   for related in groups]
    qualifiers += ['&&' + resolver.reference(GroupNameDetail, related)
                   for related in group_names]
    if membership is None and row.group_universe:
        qualifiers.append('&@' + ('' if _same(row.group_universe,
                                              row.universe)
                                  else _render_universe(row.group_universe)))
    if row.flags:
        qualifiers.append(', '.join(row.flags))
    if row.role:
        qualifiers.append(row.role.name)
    if row.notes:
        qualifiers.append(escape(row.notes, keyword=_reads_as_keyword(
          row.notes, resolver.roles())))
    scope = []
    if membership:
        scope.append(membership_scope(membership[0].group_name))
    if civilians:
        scope.append(resolver.related_scope(
          [civilian.character.name for civilian in civilians]))
    if identity_of:
        scope.append(resolver.related_scope([identity_of.character.name]))
    text = resolver.reference(CharacterNameDetail, row.character, scope)
    if civilians:
        text += ' [%s]' % '; '.join(
          _render_appearance(civilian, row.universe, resolver,
                             identity_of=row) for civilian in civilians)
    return text + ''.join(' (%s)' % qualifier for qualifier in qualifiers)


def _render_group(group, links, members, resolver):
    """
    The group as text: its name, how its members are linked if not to the
    group name alone, its note, and its members with their civilian
    identities.
    """
    text = '&' + resolver.reference(GroupNameDetail, group.group_name)
    if 'group' in links:
        text += ' (&)'
    if links == LINKS:
        text += ' (&&)'
    if group.notes:
        text += ' (%s)' % escape(group.notes)
    if members:
        text += ' [%s]' % '; '.join(
          _render_appearance(row, group.universe, resolver, (group, links),
                             civilians)
          for row, civilians in members)
    return text


def _universe_key(universe):
    """
    The universe as it sorts, '' for no universe.
    """
    return universe_label(universe) if universe else ''


def _group_key(row):
    """
    The sort key of a group: its sort name, then its other values.
    """
    name = row.group_name
    return (name.sort_name, name.name, name.group.disambiguation,
            name.group.name, _universe_key(row.universe), row.notes)


def _appearance_key(row):
    """
    The sort key of an appearance: the sort name of the character, then
    its other values.
    """
    name = row.character
    return (name.sort_name, name.name, name.character.disambiguation,
            name.character.name, _universe_key(row.universe),
            _universe_key(row.group_universe),
            [(related.name, related.disambiguation) for related in row.groups],
            [(related.name, related.group.disambiguation)
             for related in row.group_names],
            row.role.name if row.role else '', row.flags, row.notes)


def render_characters(resolver, group_rows, appearance_rows, free_text=''):
    """
    The characters as text: the items of each universe, groups with their
    members and then the other characters, each by sort name and with its
    civilian identities as GCD shows them. The order depends only on the
    data, not on the order of creation, so that the same data gives the
    same text. The names are the shortest ones which the resolver, of the
    series, reads back.
    """
    group_rows = sorted(group_rows, key=_group_key)
    appearance_rows = sorted(appearance_rows, key=_appearance_key)
    members = _members(group_rows, appearance_rows)
    assigned = {number for links, numbers in members for number in numbers}
    identities = _identities(appearance_rows, assigned, resolver)
    nested = {number for numbers in identities.values() for number in numbers}

    def with_civilians(number):
        """
        The appearance of the number and those of its civilian identities.
        """
        return appearance_rows[number], [appearance_rows[other] for other in
                                         identities.get(number, [])]

    blocks = defaultdict(list)
    universes = {}
    for group, (links, numbers) in zip(group_rows, members):
        key = group.universe.id if group.universe else None
        universes[key] = group.universe
        blocks[key].append(_render_group(
          group, links, [with_civilians(number) for number in numbers],
          resolver))
    for number, row in enumerate(appearance_rows):
        if number not in assigned and number not in nested:
            key = row.universe.id if row.universe else None
            universes[key] = row.universe
            row, civilians = with_civilians(number)
            blocks[key].append(_render_appearance(row, row.universe, resolver,
                                                  civilians=civilians))
    items = []
    for key in sorted(blocks, key=lambda key: (
          key is not None, universe_label(universes[key]) if key else '',
          key or 0)):
        if key is None:
            items += blocks[key]
        else:
            items.append('@%s [%s]' % (_render_universe(universes[key]),
                                       '; '.join(blocks[key])))
    text = '; '.join(items)
    if free_text:
        text += (' ' if text else '') + FREE_TEXT_SEPARATOR + ' ' + \
                escape_text(free_text)
    return text


def characters_text(story, resolver=None):
    """
    The characters of a sequence as text: the linked characters in the
    notation, the characters typed as text as free text.
    """
    if resolver is None:
        series = story.issue.series
        resolver = Resolver(series.language, series)
    return render_characters(resolver, *story_rows(story), story.characters)


def create_revisions(story_revision, groups, appearances):
    """
    Creates the revisions of the groups and appearances of the sequence
    revision from their resolved values.
    """
    from apps.oi.models import StoryCharacterRevision, StoryGroupRevision
    for values in groups:
        StoryGroupRevision.objects.create(
          changeset=story_revision.changeset, story_revision=story_revision,
          **values)
    for values in appearances:
        values = dict(values)
        group = values.pop('group')
        group_name = values.pop('group_name')
        revision = StoryCharacterRevision.objects.create(
          changeset=story_revision.changeset, story_revision=story_revision,
          **values)
        revision.group.set(group)
        revision.group_name.set(group_name)


# issue records
#
# An issue with its sequences is a record with the same fields in all four
# formats: CSV and TSV write it as rows below a header row, one row for the
# issue and one for each sequence, JSON and YAML as a mapping with the
# sequences in story_set. Empty values are left out.
#
# A credit is written as
#
#   creator [anchor] (credit type) (credited, signed, uncertain, sourced)
#     (as: name) (signed as: name) (signature: name) (source: text)
#     (credit name)
#
# the credit type and the flags as keywords, the others by their key, a
# generic signature as (generic signature: name).

ISSUE_FIELDS = [
  'number', 'title', 'no_title', 'volume', 'no_volume', 'volume_not_printed',
  'display_volume_with_number', 'variant_of', 'variant_name',
  'variant_cover_status', 'isbn', 'no_isbn', 'barcode', 'no_barcode',
  'rating', 'no_rating', 'publication_date', 'key_date', 'on_sale_date',
  'on_sale_date_uncertain', 'indicia_frequency', 'no_indicia_frequency',
  'price', 'page_count', 'page_count_uncertain', 'editing', 'no_editing',
  'indicia_publisher', 'indicia_pub_not_printed', 'brand_emblem', 'no_brand',
  'indicia_printer', 'indicia_printer_not_printed',
  'indicia_printer_sourced_by', 'notes', 'keywords', 'credits']
STORY_FIELDS = [
  'title', 'title_inferred', 'first_line', 'type', 'feature',
  'feature_object', 'feature_name', 'feature_logo', 'page_count',
  'page_count_uncertain', 'script', 'pencils', 'inks', 'colors', 'letters',
  'editing', 'no_script', 'no_pencils', 'no_inks', 'no_colors',
  'no_letters', 'no_editing', 'job_number', 'genre', 'story_arc',
  'universe', 'characters', 'synopsis', 'reprint_notes', 'notes',
  'keywords', 'credits']
RECORD = 'record'
COLUMNS = [RECORD] + ISSUE_FIELDS + [name for name in STORY_FIELDS
                                     if name not in ISSUE_FIELDS]
CREDIT_FIELDS = ['creator', 'credit_type', 'is_credited', 'is_signed',
                 'signature', 'uncertain', 'credited_as', 'signed_as',
                 'is_sourced', 'sourced_by', 'credit_name']
ISSUE_CREDIT_FIELDS = [name for name in CREDIT_FIELDS
                       if name not in ('is_signed', 'signature', 'signed_as')]
CREDIT_FLAGS = {'credited': 'is_credited', 'signed': 'is_signed',
                'uncertain': 'uncertain', 'sourced': 'is_sourced'}
CREDIT_KEYS = {'as: ': 'credited_as', 'signed as: ': 'signed_as',
               'signature: ': 'signature', 'generic signature: ': 'signature',
               'source: ': 'sourced_by'}
GENERIC_SIGNATURE = 'generic signature: '
# the only credit type which the issue form offers
ISSUE_CREDIT_TYPE = 'editing'
# the name which GCD shows for the genre fantasy
SHOWN_GENRES = {'fantasy-supernatural': 'fantasy'}
YES = 'yes'
DEFAULT_VARIANT_COVER_STATUS = 'ARTWORK_DIFFERENCE'


def _ref_models():
    """
    The model of each field which holds references.
    """
    from apps.gcd.models import (Brand, CreatorSignature, CreditType, Feature,
                                 FeatureLogo, IndiciaPrinter,
                                 IndiciaPublisher, StoryArc, StoryType)
    return {'indicia_publisher': IndiciaPublisher, 'brand_emblem': Brand,
            'indicia_printer': IndiciaPrinter, 'type': StoryType,
            'feature_object': Feature, 'feature_name': FeatureNameDetail,
            'feature_logo': FeatureLogo, 'story_arc': StoryArc,
            'universe': Universe, 'creator': CreatorNameDetail,
            'credit_type': CreditType, 'signature': CreatorSignature}


SINGLE_REFS = {'indicia_publisher', 'type'}
MULTI_REFS = {'brand_emblem', 'indicia_printer', 'feature_object',
              'feature_name', 'feature_logo', 'story_arc', 'universe'}
# values in the notation, the same text in all formats
NOTATION_FIELDS = SINGLE_REFS | MULTI_REFS | {'credits', 'characters'}


def _reserved(name):
    """
    The reserved characters of the references of a field.
    """
    if name in MULTI_REFS:
        return LIST_RESERVED
    if name in SINGLE_REFS:
        return REF_RESERVED
    return RESERVED


def _boolean_fields():
    """
    The names of the boolean fields of the issue and sequence revisions,
    and of the credit flags.
    """
    from apps.oi.models import IssueRevision, StoryRevision
    from django.db.models import BooleanField
    return {name for revision_class in (IssueRevision, StoryRevision)
            for name, field in
            revision_class._get_single_value_fields().items()
            if isinstance(field, BooleanField)} | set(CREDIT_FLAGS.values())


def _decimal_text(value):
    """
    The decimal as text, without trailing zeros or exponent, None for None.
    """
    return None if value is None else '{:f}'.format(value.normalize())


def _genres_of(text):
    """
    The genres of the text of a genre field, in lower case as the sequence
    form saves them, without empty ones. RecordWriter._record writes them,
    RecordDecoder._genres checks them.
    """
    return [genre.strip().lower() for genre in text.split(';')
            if genre.strip()]


def _credit_types():
    """
    The names of the credit types by lower case name, only the six of the
    sequence form: the form splits a combined one, such as 'pencils and
    inks', when it is saved.
    """
    from apps.gcd.models import CreditType
    return {name.lower(): name
            for name in CreditType.objects.filter(
              name__in=CREDIT_TYPES).values_list('name', flat=True)}


def _reads_as_credit_keyword(text, credit_types):
    """
    True if the text, as a qualifier of a credit, would be read as a
    credit type, as flags or as a keyed value.
    """
    flags = [flag.strip().lower() for flag in text.split(',')]
    return text.strip().lower() in credit_types or \
        (all(flag in CREDIT_FLAGS for flag in flags) and
         len(set(flags)) == len(flags)) or text.startswith(tuple(CREDIT_KEYS))


def unused_fields(series):
    """
    The issue fields which the series does not use, GCD neither shows nor
    saves them.
    """
    from apps.oi.models import IssueRevision
    return {name for name, path in
            IssueRevision._get_conditional_field_tuple_mapping().items()
            if not reduce(getattr, path[1:], series)}


def _sparse(data):
    """
    Leaves out empty values, a missing key stands for the empty value.
    """
    for key in [key for key, value in data.items()
                if value is None or value is False or value in ('', [], {})]:
        del data[key]
    return data


class CreditRow:
    """
    A credit of an issue or of a sequence as RecordWriter._credit reads
    it: the values of its fields by name, with its creator name, credit
    type and signature set by RecordWriter._set_credit_objects. Read as
    values, which cost less than a model object each for the 12412 credits
    of the largest issue.
    """
    def __init__(self, **values):
        """The credit with the values of its fields by name."""
        self.__dict__.update(values)


def _credit_rows(credits, fields, *more):
    """
    The credits of the queryset as CreditRow, with the values of the fields
    of the format, the ids for the creator, the credit type and the
    signature, and the more fields named, in one query in the order of
    their ids.
    """
    names = [name + '_id' if name in ('creator', 'credit_type', 'signature')
             else name for name in fields] + list(more)
    return [CreditRow(**dict(zip(names, values)))
            for values in credits.order_by('id').values_list(*names)]


class RecordWriter:
    """
    Writes the records of the issues of a series, values as in a JSON or
    YAML file. Each reference is the shortest one which the RecordImporter
    of the series resolves back to the object.
    """
    def __init__(self, series):
        """
        Writes with a resolver of the language and the series.
        """
        self.series = series
        self.resolver = Resolver(series.language, series)
        self.models = _ref_models()
        self._credit_types = None
        # read by _read for the record of an issue
        self._characters = {}
        self._keywords = {}

    def credit_types(self):
        """
        The names of the credit types by lower case name, read once.
        """
        if self._credit_types is None:
            self._credit_types = _credit_types()
        return self._credit_types

    def _ref(self, name, related, scope=()):
        """
        The shortest reference to the object of the field name, with the
        reserved characters of the field.
        """
        return self.resolver.reference(self.models[name], related, scope,
                                       _reserved(name))

    def _credit(self, credit, fields):
        """
        The credit as text: the creator, then the credit type, the flags,
        the keyed values and the credit name, only those of the fields.
        """
        qualifiers = [credit.credit_type.name]
        flags = [flag for flag, name in CREDIT_FLAGS.items()
                 if name in fields and getattr(credit, name)]
        if flags:
            qualifiers.append(', '.join(flags))
        for key, name in CREDIT_KEYS.items():
            value = getattr(credit, name, None) if name in fields else None
            if name == 'signature' and value:
                if value.generic != (key == GENERIC_SIGNATURE):
                    continue
                value = value.name
            if value:
                qualifiers.append(key + escape(value))
        if credit.credit_name:
            qualifiers.append(escape(credit.credit_name,
                                     keyword=_reads_as_credit_keyword(
                                       credit.credit_name,
                                       self.credit_types())))
        return self._ref('creator', credit.creator) + \
            ''.join(' (%s)' % qualifier for qualifier in qualifiers)

    def _record(self, data_object, fields, credits, credit_fields, revision,
                scopes, unused=()):
        """
        The record of an issue or a sequence, or of its revision: the
        values of the fields, the unused fields and empty values left out.
        """
        from apps.oi.models import on_sale_date_as_string
        record = {}
        for name in fields:
            if name in unused:
                continue
            if name == 'credits':
                # as GCD shows them, by credit type, and in an order which
                # depends only on the data
                value = '; '.join(text for sort_code, text in sorted(
                  (credit.credit_type.sort_code,
                   self._credit(credit, credit_fields))
                  for credit in credits))
            elif name == 'characters':
                value = render_characters(self.resolver,
                                          *self._characters[data_object],
                                          data_object.characters)
            elif name == 'keywords':
                value = data_object.keywords if revision \
                        else self._keywords[data_object]
            elif name == 'on_sale_date':
                value = on_sale_date_as_string(data_object) if revision \
                        else data_object.on_sale_date
            elif name == 'variant_of':
                value = data_object.variant_of.number \
                        if data_object.variant_of else None
            elif name == 'variant_cover_status':
                from apps.gcd.models import VCS_Codes
                value = VCS_Codes(data_object.variant_cover_status).name
                if value == DEFAULT_VARIANT_COVER_STATUS:
                    value = None
            elif name in MULTI_REFS:
                value = '; '.join(
                  self._ref(name, related, scopes.get(name, ()))
                  for related in _sorted(getattr(data_object, name).all()))
            elif name in SINGLE_REFS:
                related = getattr(data_object, name)
                value = self._ref(name, related, scopes.get(name, ())) \
                    if related else None
            elif name == 'page_count':
                value = _decimal_text(data_object.page_count)
            elif name == 'genre':
                # as the upload saves it; a genre which is not in the list
                # stays in the file
                value = '; '.join(_genres_of(data_object.genre))
            else:
                value = getattr(data_object, name)
            record[name] = value
        return _sparse(record)

    def _referenced(self, data_object, fields, credits, unused=()):
        """
        The (model, object) of each reference which _record writes in the
        record of data_object: the objects of its reference fields, the
        creators of its credits, and the group names, characters, groups
        and group names of the groups and appearances of a sequence. For
        Resolver.read_ahead, which reads their names before the first
        round of issue.
        """
        for name in fields:
            if name in unused:
                continue
            if name in MULTI_REFS:
                for related in getattr(data_object, name).all():
                    yield self.models[name], related
            elif name in SINGLE_REFS:
                related = getattr(data_object, name)
                if related:
                    yield self.models[name], related
            elif name == 'credits':
                for credit in credits:
                    yield self.models['creator'], credit.creator
            elif name == 'characters':
                group_rows, appearance_rows = self._characters[data_object]
                for row in group_rows:
                    yield GroupNameDetail, row.group_name
                for row in appearance_rows:
                    yield CharacterNameDetail, row.character
                    for related in row.groups:
                        yield Group, related
                    for related in row.group_names:
                        yield GroupNameDetail, related

    def _keywords_of(self, stories):
        """
        The keywords of each sequence as get_keywords gives them, by name
        in the order of the database, for the keywords field of each
        sequence of the file. They are read as names in one query of the
        tagged items of all the sequences, without a taggit manager and a
        tag object for each sequence, which cost 0.165 s for the 1262
        sequences of issue 2215941. The id after the name makes the order
        unique: 'Bar' and 'bar' are equal for the collation.
        """
        from apps.gcd.models import Story
        names = defaultdict(list)
        if stories:
            tagged_items = Story._meta.get_field('keywords').through
            for story_id, name in tagged_items.objects.filter(
                  content_type=ContentType.objects.get_for_model(Story),
                  object_id__in=[story.id for story in stories]) \
                    .order_by('tag__name', 'tag__id') \
                    .values_list('object_id', 'tag__name'):
                names[story_id].append(name)
        return {story: '; '.join(names[story.id]) for story in stories}

    @staticmethod
    def _set_credit_objects(credits):
        """
        Sets on each CreditRow its creator name with its creator, its credit
        type and its signature, for _credit, each read once for the ids of
        all the credits: a creator credited 1000 times is one object, not
        1000 as with select_related, and the credits of the largest issue
        (12412 of 323 creators) take three queries of a few hundred rows.
        """
        from apps.gcd.models import CreditType
        for name, queryset in (
              ('creator', CreatorNameDetail.objects.select_related('creator')),
              ('credit_type', CreditType.objects.all()),
              ('signature', CreatorSignature.objects.all())):
            # a credit of an issue has no signature
            ids = {getattr(credit, name + '_id', None) for credit in credits}
            ids.discard(None)
            if not ids:
                continue
            objects = queryset.in_bulk(ids)
            for credit in credits:
                object_id = getattr(credit, name + '_id', None)
                if object_id is not None:
                    setattr(credit, name, objects[object_id])

    def _read(self, issue, revision):
        """
        The credits of the issue, and its sequences each with its credits,
        read once for all the sequences with what the record reads of them:
        the characters of each sequence go to self._characters, the
        keywords of the issue and of each sequence to self._keywords. The
        credits are read as CreditRow in one query for all the sequences,
        without their creators, which _set_credit_objects reads once for
        all of them.
        """
        from apps.gcd.models import StoryCharacter, StoryCredit, StoryGroup
        from apps.oi.models import (StoryCharacterRevision,
                                    StoryCreditRevision, StoryRevision,
                                    StoryGroupRevision)
        prefetch_related_objects([issue], 'brand_emblem', 'indicia_printer')
        if revision:
            credits = issue.issue_credit_revisions.filter(deleted=False)
            names = ('story_group_revisions', 'story_character_revisions')
            models = (StoryGroupRevision, StoryCharacterRevision)
            story_credits, link = StoryCreditRevision, 'story_revision'
            # without the prefetches of active_stories, the credits with
            # their creators and previous revisions, which the file does
            # not need
            stories = issue.active_stories().prefetch_related(None) \
                .prefetch_related(
                  'feature_object',
                  *StoryRevision.many_to_many_prefetches(previous=False))
        else:
            credits = issue.active_credits
            names = ('appearing_groups', 'appearing_characters')
            models = (StoryGroup, StoryCharacter)
            story_credits, link = StoryCredit, 'story'
            stories = issue.active_stories().select_related('type') \
                .prefetch_related(
                  'feature_object', 'feature_logo', 'story_arc', 'universe',
                  Prefetch('feature_name', queryset=FeatureNameDetail
                           .objects.select_related('feature'))) \
                .order_by('sequence_number')
        # the groups and appearances as lists, without a related manager
        # for each sequence
        stories = list(stories.prefetch_related(
          Prefetch(names[0], queryset=models[0].objects.select_related(
            'group_name__group', 'universe'), to_attr=STORY_GROUPS),
          Prefetch(names[1], queryset=models[1].objects.select_related(
            'character__character', 'universe', 'group_universe', 'role'),
            to_attr=STORY_APPEARANCES)))

        def active(story, attribute):
            """The rows read in the attribute which are not deleted."""
            return [row for row in getattr(story, attribute)
                    if not row.deleted]

        groups = {story: active(story, STORY_GROUPS) for story in stories}
        appearances = {story: active(story, STORY_APPEARANCES)
                       for story in stories}
        # read for the appearances of all the sequences at once, not in the
        # queryset of their Prefetch: Django evaluates that queryset with
        # its own prefetches, then follows them again from the sequences,
        # through a related manager for each appearance
        prefetch_related_objects(
          [row for rows in appearances.values() for row in rows],
          *appearance_prefetches())
        self._characters = {story: story_rows(story, groups[story],
                                              appearances[story])
                            for story in stories}
        if not revision:
            from apps.oi.models import get_keywords
            self._keywords = self._keywords_of(stories)
            self._keywords[issue] = get_keywords(issue)
        credits = _credit_rows(credits, ISSUE_CREDIT_FIELDS)
        by_story = defaultdict(list)
        rows = _credit_rows(story_credits.objects.filter(
                              deleted=False, **{link + '__in': [
                                story.id for story in stories]}),
                            CREDIT_FIELDS, link + '_id')
        for row in rows:
            by_story[getattr(row, link + '_id')].append(row)
        self._set_credit_objects(credits + rows)
        return credits, [(story, by_story[story.id]) for story in stories]

    def issue(self, issue, revision=False):
        """
        The record of the issue with its sequences. The rows are read first
        for all the sequences together, and with them the names and the
        civilian identities which they give (Resolver.read_ahead); then the
        record is written in rounds of the resolver: the first round which
        misses no lookup is the record. Each round reads what it missed in
        a few queries; a lookup is read once (Resolver._wait raises on one
        read but not cached), so the rounds end; their number depends on
        how many
        lookups follow one another, not on the number of sequences or
        names. The record of the issue or of a sequence written without a
        noted lookup is final, the cached lookups do not change, and is not
        written again in the next rounds: the work grows with the
        sequences, not with the sequences times the rounds.
        """
        credits, stories = self._read(issue, revision)
        scopes, unused = issue_scopes(self.series), unused_fields(self.series)
        writes = [partial(self._record, issue, ISSUE_FIELDS, credits,
                          ISSUE_CREDIT_FIELDS, revision, scopes, unused)]
        writes += [partial(self._record, story, STORY_FIELDS, story_credits,
                           CREDIT_FIELDS, revision,
                           story_scopes(story.type,
                                        story.feature_name.all()))
                   for story, story_credits in stories]
        # the final records by position, 0 the issue, n sequence n
        final = {}
        self.resolver.start_rounds()
        referenced = list(self._referenced(issue, ISSUE_FIELDS, credits,
                                           unused))
        for story, story_credits in stories:
            referenced += self._referenced(story, STORY_FIELDS,
                                           story_credits)
        self.resolver.read_ahead(
          referenced, [{row.character.character_id
                        for row in self._characters[story][1]}
                       for story, story_credits in stories])
        while True:
            records = []
            for position, write in enumerate(writes):
                if position in final:
                    records.append(final[position])
                    continue
                noted = self.resolver.noted
                records.append(write())
                if self.resolver.noted == noted:
                    final[position] = records[-1]
            if not self.resolver.read_pending():
                break
        # the record tells this format from format 1.0 in JSON and YAML
        record = {RECORD: 'issue', **records[0]}
        record['story_set'] = records[1:]
        return record


def issue_record(issue, revision=False):
    """
    The issue with its sequences, values as in a JSON or YAML file.
    """
    return RecordWriter(issue.series).issue(issue, revision)


def _cell(name, value):
    """
    A value of the record as a CSV or TSV cell: 'yes' for true, the
    notation and the page count as they are, other values escaped.
    """
    if value is True:
        return YES
    if name in NOTATION_FIELDS or name == 'page_count':
        return value
    return escape_text(str(value))


def flat_rows(record):
    """
    Header row and rows of an issue for CSV and TSV, only with the columns
    in use.
    """
    records = [('issue', record)] + [('sequence', story)
                                     for story in record['story_set']]
    columns = [column for column in COLUMNS[1:]
               if any(column in values for kind, values in records)]
    return [[RECORD] + columns] + [
      [kind] + [_cell(column, values[column]) if column in values else ''
                for column in columns]
      for kind, values in records]


# decoding of records, values are checked and references parsed, the
# resolution happens when the revisions are created

@dataclass
class CreditEntry:
    """
    A credit as read: the creator, the credit type, the flags and keyed
    values, the signature, where it is and whether it is generic.
    """
    creator: Ref
    credit_type: Ref
    values: dict
    signature: Ref = None
    position: object = None
    generic_signature: bool = False


def _expect(value, kinds, path):
    """
    The value if it is of the kinds, else a syntax error at path.
    """
    if not isinstance(value, kinds):
        raise _syntax_error('unexpected value', path, repr(value))
    return value


def _at(path, offset):
    """
    The place of the offset in the value of path, as an error shows it.
    """
    # positions inside a value are offsets, counted from 1 for people
    return '%s, position %d' % (path, (offset or 0) + 1)


def _located(ref, path):
    """
    The ref, its position made a place in the value of path unless it is
    one already.
    """
    if ref is not None and not isinstance(ref.position, str):
        ref.position = _at(path, ref.position)
    return ref


def _relocate(characters, path):
    """
    Makes the positions of the entries of the characters and of their
    references places in the value of path.
    """
    for entry in characters.groups + characters.appearances:
        refs = [entry, entry.name, entry.universe]
        if isinstance(entry, AppearanceEntry):
            refs += entry.groups + entry.group_names + [entry.member_of]
            if entry.group_universe is not SAME:
                refs.append(entry.group_universe)
        for ref in refs:
            _located(ref, path)


class RecordDecoder:
    """
    Turns the raw values of a record into checked values and references.
    CSV and TSV cells are text, JSON and YAML values text or booleans.
    """
    def __init__(self, flat):
        """
        Decodes the cells of a CSV or TSV file if flat, else the values of
        a JSON or YAML file.
        """
        self.flat = flat
        self.booleans = _boolean_fields()
        self.models = _ref_models()
        # roles and credit types are keywords of the notation
        self.resolver = Resolver()
        self.credit_types = _credit_types()
        self.genres = GENRES['en']

    def _boolean(self, value, path):
        """
        True for true or a word of YAML for it ('yes', 'true', 'on'), in
        any case, False for false, 'no', 'false', 'off' or empty, else an
        'invalid' error.
        """
        word = value.lower() if isinstance(value, str) else value
        if word in (None, '', 'no', 'false', 'off', False):
            return False
        if word in (YES, 'true', 'on', True):
            return True
        raise NotationError('invalid', 'expected "yes", "no" or empty',
                            path, str(value))

    def _string(self, value, path):
        """
        The value as text, '' for none: a number of JSON or YAML as text,
        a cell of a flat file unescaped.
        """
        if value is None:
            return ''
        if not self.flat and isinstance(value, (int, float)) and \
           not isinstance(value, bool):
            return str(value)
        value = _expect(value, str, path)
        return unescape_text(value, path) if self.flat else value

    def _refs(self, value):
        """
        The references of a list of linked objects.
        """
        return [parse_ref(item, item[0][2], reserved=LIST_RESERVED)
                for item in split_items(tokens_of(value),
                                        brackets=_brackets(LIST_RESERVED))]

    def _genres(self, text, path):
        """
        The genres of the text as the field genre holds them; an error with
        the genres of the official list for one which is not in the list.
        """
        genres = [SHOWN_GENRES.get(genre, genre)
                  for genre in _genres_of(text)]
        for genre in genres:
            if genre not in self.genres:
                raise NotationError('not_found',
                                    'genre "%s" does not exist' % genre,
                                    path, genre, self.genres)
        return '; '.join(genres)

    def _credit(self, tokens, credit_types):
        """
        The entry of a credit from its tokens; a syntax error for a value
        given twice, an 'invalid' one without credit type or with one which
        is not in credit_types, the names which the credit may have.
        """
        item = parse_item(tokens, sigils=False)
        if item.children is not None:
            raise _syntax_error('a credit has no square brackets',
                                item.position)
        entry = CreditEntry(item.name, None, {}, position=item.position)
        for kind, value, position in item.qualifiers:
            text, plain = _text(value), _plain(value)
            flags = [flag.strip().lower() for flag in text.split(',')]
            name = None
            if plain and text.strip().lower() in self.credit_types:
                if entry.credit_type:
                    raise _syntax_error('repeated credit type', position,
                                        text)
                credit_type = self.credit_types[text.strip().lower()]
                if credit_type not in credit_types:
                    raise NotationError('invalid', 'not for this credit',
                                        position, text, sorted(credit_types))
                entry.credit_type = Ref(credit_type, position=position)
                continue
            if plain and all(flag in CREDIT_FLAGS for flag in flags):
                for flag in flags:
                    if CREDIT_FLAGS[flag] in entry.values:
                        raise _syntax_error('repeated flag', position, flag)
                    entry.values[CREDIT_FLAGS[flag]] = True
                continue
            for key, key_name in CREDIT_KEYS.items():
                if len(value) > len(key) and all(
                     _is(token, char) for token, char in zip(value, key)):
                    name, text = key_name, _text(value[len(key):])
                    break
            else:
                name = 'credit_name'
            if name in entry.values or (name == 'signature' and
                                        entry.signature):
                raise _syntax_error('repeated qualifier', position, text)
            if name == 'signature':
                entry.signature = Ref(text, position=position + len(key))
                entry.generic_signature = key == GENERIC_SIGNATURE
            else:
                entry.values[name] = text
        if not entry.credit_type:
            raise NotationError('invalid', 'missing credit type',
                                entry.position, item.name.label,
                                sorted(credit_types))
        return entry

    def _credits(self, value, fields, path):
        """
        The entries of the credits of the value, placed in path; an
        'invalid' error for a value which is not one of the fields, and for
        a credit of an issue which is not ISSUE_CREDIT_TYPE.
        """
        credit_types = [ISSUE_CREDIT_TYPE] if fields == ISSUE_CREDIT_FIELDS \
            else self.credit_types.values()
        entries = []
        for item in split_items(tokens_of(value)):
            entry = self._credit(item, credit_types)
            for ref in (entry.creator, entry.credit_type, entry.signature):
                _located(ref, path)
            for name in entry.values:
                if name not in fields:
                    raise NotationError('invalid', 'not for this credit',
                                        path, name)
            if entry.signature and 'signature' not in fields:
                raise NotationError('invalid', 'not for this credit', path,
                                    'signature')
            entry.position = _at(path, item[0][2])
            entries.append(entry)
        return entries

    def decode(self, raw, fields, credit_fields, path):
        """
        Raw values of a record, keyed by field name.
        """
        if not self.flat:
            _expect(raw, dict, path)
            unknown = set(raw) - set(fields + ['story_set'])
            if unknown:
                raise _syntax_error('unknown key', path,
                                    ', '.join(sorted(unknown)))
        values = {}
        for name in fields:
            value = raw.get(name)
            field_path = '%s, column %s' % (path, name) if self.flat \
                else '%s.%s' % (path, name)
            try:
                values[name] = self._value(name, value, credit_fields,
                                           field_path)
            except NotationError as error:
                if not isinstance(error.position, str):
                    error.position = _at(field_path, error.position)
                raise
        return values

    def _value(self, name, value, credit_fields, path):
        """
        The decoded value of the field name: a boolean, credit entries,
        characters, references, a decimal or a text; a key date which is
        not empty is checked to be YYYY-MM-DD, as on the issue page, and a
        genre to be in the official list, for files of both formats.
        """
        if name in self.booleans:
            return self._boolean(value, path)
        if name in NOTATION_FIELDS:
            value = _expect('' if value is None else value, str, path)
        if name == 'credits':
            return self._credits(value, credit_fields, path)
        if name == 'characters':
            characters = read_characters(value, self.resolver)
            _relocate(characters, path)
            return characters
        if name in MULTI_REFS:
            return [_located(ref, path) for ref in self._refs(value)]
        if name in SINGLE_REFS:
            if not value:
                # the type of a sequence is required: an empty name, which
                # is not found and reported at its place
                return Ref('', position=path) if name == 'type' else None
            return _located(parse_ref(tokens_of(value), 0,
                                      reserved=REF_RESERVED), path)
        if name == 'page_count':
            return _decimal(value, path)
        text = self._string(value, path)
        if name == 'genre':
            return self._genres(text, path)
        if name == 'key_date' and text:
            from apps.gcd.views.details import KEY_DATE_REGEXP
            if not KEY_DATE_REGEXP.search(text):
                # worded as the import of format 1.0 did
                raise NotationError(
                  'invalid', "key_date '%s' is invalid" % text, path)
        return text


def _decimal(value, path):
    """
    The page count as a Decimal, None if empty, an 'invalid' error if it is
    no number or the field, the same for an issue and a sequence, cannot
    hold it.
    """
    if value in (None, ''):
        return None
    text = str(_expect(value, (str, int, float), path))
    try:
        return Issue._meta.get_field('page_count').clean(text, None)
    except ValidationError as error:
        raise NotationError('invalid', ' '.join(error.messages), path)


# Format 1.0, the files of GCD before this record. legacy_values gives their
# values as raw values of this record, which are then checked as those.
# Flat files have no header row and their columns in this order, JSON and
# YAML the same names, an issue without the key 'record'. Credits, feature
# and characters are text, 'None' marks a missing value, a title in square
# brackets is inferred, a '?' marks an uncertain page count or on-sale date.

LEGACY_ISSUE_FIELDS = [
  'number', 'volume', 'indicia_publisher', 'brand_emblem',
  'publication_date', 'key_date', 'indicia_frequency', 'price', 'page_count',
  'editing', 'isbn', 'notes', 'barcode', 'on_sale_date', 'title',
  'indicia_printer', 'rating', 'reprint_notes', 'keywords', 'variant_name',
  'variant_cover_status']
LEGACY_STORY_FIELDS = [
  'title', 'type', 'feature', 'page_count', 'script', 'pencils', 'inks',
  'colors', 'letters', 'editing', 'genre', 'characters', 'job_number',
  'reprint_notes', 'synopsis', 'notes', 'keywords', 'first_line']
# the other keys of the JSON of the API, which the issue page offered for
# download, GCD read it as format 1.0 and ignored them
LEGACY_API_ISSUE_FIELDS = ['api_url', 'series_name', 'descriptor',
                           'variant_of', 'series', 'cover']
LEGACY_API_STORY_FIELDS = ['sequence_number']
LEGACY_CREDITS = ['script', 'pencils', 'inks', 'colors', 'letters',
                  'editing']
# the number of cells of a row, a variant in a series has two more
LEGACY_CELLS = {'issue': tuple(range(10, 20)),
                'sequence': tuple(range(10, 19))}
LEGACY_VARIANT_CELLS = (21,)
# the values of an issue which a file of format 1.0 sets
LEGACY_ISSUE_VALUES = {
  'number', 'volume', 'no_volume', 'indicia_publisher',
  'indicia_pub_not_printed', 'no_brand', 'publication_date', 'key_date',
  'indicia_frequency', 'no_indicia_frequency', 'price', 'page_count',
  'page_count_uncertain', 'editing', 'no_editing', 'isbn', 'no_isbn',
  'notes', 'barcode', 'no_barcode', 'year_on_sale', 'month_on_sale',
  'day_on_sale', 'on_sale_date_uncertain', 'title', 'no_title',
  'indicia_printer_not_printed', 'rating', 'no_rating', 'keywords'}


def _legacy_page_count(text):
    """
    The page count and whether it is uncertain.
    """
    uncertain = '?' in text
    text = text.split('?')[0].strip()
    try:
        Decimal(text)
    except InvalidOperation:
        return '', True
    return text, uncertain


def is_legacy(issue, stories):
    """
    Whether an issue of a JSON or YAML file is of format 1.0, also as the
    API gives it.
    """
    return RECORD not in issue and \
        set(issue) <= set(LEGACY_ISSUE_FIELDS + LEGACY_API_ISSUE_FIELDS +
                          ['story_set']) and \
        all(isinstance(story, dict) and
            set(story) <= set(LEGACY_STORY_FIELDS + LEGACY_API_STORY_FIELDS)
            for story in stories)


def is_legacy_rows(rows):
    """
    Whether the rows of a CSV or TSV file are of format 1.0, without header
    row.
    """
    return bool(rows and rows[0] and rows[0][0] != RECORD)


def legacy_values(raw, kind, flat):
    """
    The values of an issue or a sequence of format 1.0 as raw values of
    this record, those of a flat file as its cells.
    """
    raw = {name: '' if value is None else str(value).strip()
           for name, value in raw.items()}
    yes = YES if flat else True
    text = escape_text if flat else str
    values = {}

    def missing(name, value):
        """
        True if the value is 'None', which sets the flag no_ of the field.
        """
        if value.lower() == 'none':
            values['no_' + name] = yes
            return True
        return False

    page_count, uncertain = _legacy_page_count(raw.get('page_count', ''))
    values['page_count'] = page_count
    if kind == 'issue':
        for name in ('number', 'publication_date', 'price', 'notes',
                     'keywords', 'volume'):
            values[name] = text(raw.get(name, ''))
        if not raw.get('volume'):
            values['no_volume'] = yes
        for name in ('indicia_frequency', 'editing', 'isbn', 'barcode',
                     'rating', 'title'):
            if not missing(name, raw.get(name, '')):
                values[name] = text(raw.get(name, ''))
        publisher = raw.get('indicia_publisher', '')
        if publisher.lower() == 'none':
            values['indicia_pub_not_printed'] = yes
        else:
            values['indicia_publisher'] = escape(publisher,
                                                 reserved=REF_RESERVED)
        for name, flag in (('brand_emblem', 'no_brand'),
                           ('indicia_printer', 'indicia_printer_not_printed')):
            names = raw.get(name, '')
            if names.lower() == 'none':
                values[flag] = yes
            else:
                values[name] = '; '.join(
                  escape(item.strip(), reserved=LIST_RESERVED)
                  for item in names.split(';') if item.strip())
        values['key_date'] = text(raw.get('key_date', '').replace('.', '-'))
        on_sale_date = raw.get('on_sale_date', '')
        if on_sale_date.endswith('?'):
            values['on_sale_date_uncertain'] = yes
            on_sale_date = on_sale_date[:-1].strip()
        values['on_sale_date'] = text(on_sale_date)
        if uncertain and page_count:
            values['page_count_uncertain'] = yes
        if raw.get('variant_name'):
            values['variant_of'] = text(raw.get('number', ''))
            values['variant_name'] = text(raw['variant_name'])
            values['variant_cover_status'] = raw.get(
              'variant_cover_status', '').upper().replace(' ', '_')
    else:
        title = raw.get('title', '')
        if title.startswith('[') and title.endswith(']'):
            title = title[1:-1]
            values['title_inferred'] = yes
        values['title'] = text(title)
        values['type'] = escape(raw.get('type', ''), reserved=REF_RESERVED)
        for name in ('feature', 'genre', 'job_number', 'reprint_notes',
                     'synopsis', 'notes', 'keywords', 'first_line'):
            values[name] = text(raw.get(name, ''))
        if uncertain:
            values['page_count_uncertain'] = yes
        for name in LEGACY_CREDITS:
            if not missing(name, raw.get(name, '')):
                values[name] = text(raw.get(name, ''))
        empty = [name for name in LEGACY_CREDITS if not values.get(name)]
        cover = raw.get('type', '').lower() == 'cover'
        for name in ('script', 'letters') if cover else ():
            if name in empty:
                values['no_' + name] = yes
        if 'editing' in empty:
            values['no_editing'] = yes
        if raw.get('characters'):
            values['characters'] = ';; ' + escape_text(raw['characters'])
    return {name: value for name, value in values.items() if value}


def _check_legacy_cells(row, number, sequences_only, series, after_issue):
    """
    Raises the error of format 1.0 for a row of a flat file without header
    row whose number of cells is not that of its kind, worded as GCD said
    it before and quoting the row; legacy_rows checks each row with it,
    number is its line. In a series every row is counted as an issue row,
    the cover of a variant too, and a variant row has LEGACY_VARIANT_CELLS.
    """
    size = len(row)
    if sequences_only or (after_issue and not series):
        kind, cells = 'sequence', LEGACY_CELLS['sequence']
    else:
        kind, cells = 'issue', LEGACY_CELLS['issue']
        if series and size in LEGACY_VARIANT_CELLS:
            return
        if series and cells[-1] < size < LEGACY_VARIANT_CELLS[0]:
            raise _syntax_error(
              'issue line %s has %d fields, but for variants it must have '
              '%d fields' % (row, size, LEGACY_VARIANT_CELLS[0]),
              'line %d' % number)
    if size not in cells:
        raise _syntax_error(
          '%s line %s has %d fields, it must have at least %d and not more '
          'than %d' % (kind, row, size, cells[0], cells[-1]),
          'line %d' % number)


def legacy_rows(rows, sequences_only=False, series=False):
    """
    The rows of a flat file of format 1.0 as rows of this record, a header
    row and a row for each row, empty rows stay empty. The first row is the
    issue, the others its sequences; in a series each row is an issue, a
    variant may be followed by its cover sequence.
    """
    records = []
    variant = False
    for number, row in enumerate(rows, 1):
        if not any(row):
            records.append(None)
            continue
        _check_legacy_cells(row, number, sequences_only, series,
                            any(records))
        if sequences_only:
            kind = 'sequence'
        elif series:
            kind = 'sequence' if variant and len(row) > 1 and \
                row[1].strip().lower() == 'cover' else 'issue'
        else:
            kind = 'sequence' if any(records) else 'issue'
        raw = dict(zip(LEGACY_ISSUE_FIELDS if kind == 'issue'
                       else LEGACY_STORY_FIELDS, row))
        records.append((kind, legacy_values(raw, kind, flat=True)))
        variant = kind == 'issue' and bool(raw.get('variant_name'))
    columns = [column for column in COLUMNS[1:]
               if any(column in record[1] for record in records if record)]
    return [[RECORD] + columns] + [
      [record[0]] + [record[1].get(column, '') for column in columns]
      if record else [] for record in records]


def read_flat_records(rows, sequences_only=False, series=False):
    """
    Rows of a flat file with a header row, returns the raw records with
    their sequences, as dicts of text cells. Columns can be left out.
    With sequences_only the issue rows are ignored and not needed. A file
    without header row is of format 1.0, as are its line numbers.
    """
    first = 2
    if is_legacy_rows(rows):
        rows, first = legacy_rows(rows, sequences_only, series), 1
    if not rows or not rows[0] or rows[0][0] != RECORD:
        raise _syntax_error('the first row must be the header row, starting '
                            'with "%s"' % RECORD, 'line 1')
    header = rows[0]
    unknown = [column for column in header if column not in COLUMNS]
    if unknown or len(set(header)) != len(header):
        raise _syntax_error('unknown or repeated column', 'line 1',
                            ', '.join(unknown))
    records = []
    for number, row in enumerate(rows[1:], first):
        if not any(row):
            continue
        if len(row) != len(header):
            raise _syntax_error('the row has %d cells, the header %d' % (
                                len(row), len(header)), 'line %d' % number)
        cells = dict(zip(header, row))
        kind = cells.pop(RECORD)
        allowed = ISSUE_FIELDS if kind == 'issue' else STORY_FIELDS
        if kind not in ('issue', 'sequence'):
            raise _syntax_error('the record must be "issue" or "sequence"',
                                'line %d' % number, kind)
        for column, value in cells.items():
            if value and column not in allowed:
                raise _syntax_error('column not used for a %s' % kind,
                                    'line %d' % number, column)
        if kind == 'issue':
            records.append((None if sequences_only else cells, number, []))
        elif not records and sequences_only:
            records.append((None, number, [(cells, number)]))
        elif not records:
            raise _syntax_error('a sequence needs an issue before it',
                                'line %d' % number)
        else:
            records[-1][2].append((cells, number))
    return records


class RecordImporter:
    """
    Resolves the decoded records of a series and creates the revisions,
    all references are resolved by name and disambiguation.
    """
    def __init__(self, series, revision=None):
        """
        Resolves with a resolver of the language and the series, the errors
        are collected. revision is the issue revision a file is uploaded
        into, None for new issues and sequences: issue_scopes then prefers
        its indicia publisher and brands for a file of format 2.0.
        """
        self.series = series
        self.revision = revision
        self.resolver = Resolver(series.language, series)
        self.models = _ref_models()
        self.errors = []

    def _resolve(self, name, ref, scope=(), legacy=False):
        """
        The object of the reference of the field name, None with the error
        collected.
        """
        # GCD found the names of format 1.0 in any case
        try:
            return self.resolver.resolve_ref(self.models[name], ref,
                                             any_disambiguation=legacy,
                                             scope=scope)
        except NotationError as error:
            self.errors.append(error)

    def _credits(self, entries):
        """
        The values of the credits, their creator, credit type and signature
        resolved; the signature of another creator is an error, as in the
        sequence form.
        """
        credits = []
        for entry in entries:
            values = dict(entry.values)
            values['creator'] = self._resolve('creator', entry.creator)
            values['credit_type'] = self._resolve('credit_type',
                                                  entry.credit_type)
            if entry.signature:
                values['signature'] = self._resolve(
                  'signature', entry.signature, signature_scope(
                    values['creator'], entry.generic_signature))
                self._check_signature(values['signature'], values['creator'],
                                      entry.signature.position)
            credits.append(values)
        return credits

    def _check_signature(self, signature, creator_name, position):
        """
        Collects an error at the position if the signature belongs to
        another creator than the one of the name. One of the two which is
        not found, None, has its own error.
        """
        if signature and creator_name and not signature.is_of(creator_name):
            owner = signature.creator
            self.errors.append(NotationError(
              'invalid',
              'signature "%s" belongs to the creator %s, not to %s' % (
                signature.name,
                _with_disambiguation(owner.gcd_official_name, owner),
                _with_disambiguation(creator_name.name,
                                     creator_name.creator)), position))

    def _multi(self, values, names, scopes, legacy=False):
        """
        The resolved objects of each field of names, taken out of values.
        """
        return {name: [self._resolve(name, ref, scopes.get(name, ()), legacy)
                       for ref in values.pop(name)]
                for name in names}

    def check(self):
        """
        Raises the collected errors as one, and clears them.
        """
        if self.errors:
            errors, self.errors = self.errors, []
            _raise_all(errors)

    def issue(self, values, legacy=False):
        """
        Returns field values, many-to-many values and credits of an issue.
        An issue of format 1.0 leaves out the fields which the series does
        not use, GCD read them unseen, and its names are found in any case;
        it reads the indicia publisher and brands first among those of the
        publisher, as GCD did, then any other by its name; a file of format
        2.0 first among those of the revision it is uploaded into.
        """
        from apps.gcd.models import VCS_Codes
        from apps.oi.models import on_sale_date_fields
        values = dict(values)
        for name in unused_fields(self.series):
            if not values.get(name):
                continue
            if legacy:
                values[name] = type(values[name])()
            else:
                self.errors.append(NotationError(
                  'invalid', 'the series does not use this field', name))
        scopes = issue_scopes(self.series,
                              None if legacy else self.revision)
        values.pop('variant_of')
        credits = self._credits(values.pop('credits'))
        values['indicia_publisher'] = self._resolve(
          'indicia_publisher', values['indicia_publisher'],
          scopes['indicia_publisher'], legacy)
        multi = self._multi(values, ['brand_emblem', 'indicia_printer'],
                            scopes, legacy)
        status = values.pop('variant_cover_status') or \
            DEFAULT_VARIANT_COVER_STATUS
        # both errors are worded as the import of format 1.0 did; a file
        # of format 2.0 also lists the names it may use, a row of format
        # 1.0 ends at 'is invalid.' as on beta
        if status not in VCS_Codes.__members__:
            self.errors.append(NotationError(
              'invalid', "variant_cover_status '%s' is invalid" % status,
              'variant_cover_status',
              candidates=() if legacy else VCS_Codes.__members__))
        else:
            values['variant_cover_status'] = VCS_Codes[status]
        on_sale_date = values.pop('on_sale_date')
        try:
            year, month, day = on_sale_date_fields(on_sale_date)
            # a date which does not exist, such as month 13, is invalid as
            # for the import of format 1.0; an unknown part, '?', is not
            # checked, an unknown year counts as a leap year
            date(year or 2000, month or 1, day or 1)
            (values['year_on_sale'], values['month_on_sale'],
             values['day_on_sale']) = year, month, day
        except ValueError:
            self.errors.append(NotationError(
              'invalid', "on-sale_date '%s' is invalid" % on_sale_date,
              'on_sale_date'))
        return values, multi, credits

    def story(self, values, legacy=False):
        """
        Returns field values, many-to-many values, credits and characters
        of a sequence. The type of a sequence of format 1.0 is found in any
        case.
        """
        values = dict(values)
        credits = self._credits(values.pop('credits'))
        values['type'] = self._resolve('type', values['type'],
                                       legacy=legacy)
        multi = self._multi(values, ['feature_object', 'feature_name',
                                     'story_arc', 'universe'],
                            story_scopes(values['type']))
        multi.update(self._multi(values, ['feature_logo'], story_scopes(
          values['type'], [name for name in multi['feature_name'] if name])))
        characters = values.pop('characters')
        groups, appearances = [], []
        try:
            groups, appearances = self.resolver.resolve(characters)
        except NotationError as error:
            self.errors.append(error)
        values['characters'] = characters.free_text
        return values, multi, credits, (groups, appearances)


def create_credits(revision_class, credits, **kwargs):
    """
    Creates a credit revision of the class for the values of each credit,
    with kwargs.
    """
    for values in credits:
        revision_class.objects.create(**kwargs, **values)


def set_multi(revision, multi):
    """
    Sets the many-to-many values of the revision.
    """
    for name, objects in multi.items():
        getattr(revision, name).set(objects)
