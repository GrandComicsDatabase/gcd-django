"""Read the VALUES portion of a public GCD mysqldump INSERT."""

import re
from functools import cache

# Consume runs of plain text without backtracking on unterminated strings.
_STRING = r"'(?:[^'\\\r\n\0]++|\\.)*+'"
_FIELD = r"(NULL|-?[0-9]++(?:\.[0-9]++)?|" + _STRING + ")"
_ESCAPE = re.compile(r'\\(.)')
# The SQLite download keeps MySQL's \Z escape as text, not ASCII SUB.
_ESCAPES = {
    "'": "'", '"': '"', '\\': '\\', '0': '\0', 'Z': r'\Z',
    'b': '\b', 'n': '\n', 'r': '\r', 't': '\t',
}


@cache
def _row_pattern(width):
    if width < 1:
        raise ValueError('Expected a positive column count')
    # All approved tables start with their integer key. Binding NULL to
    # that column would silently allocate a new row ID.
    fields = [r'(-?[0-9]++)'] + [_FIELD] * (width - 1)
    return re.compile(r'\(' + ','.join(fields) + r'\)(?:,|;\Z)')


def _unescape(match):
    replacement = _ESCAPES.get(match[1])
    if replacement is None:
        raise ValueError('Unknown MySQL string escape')
    return replacement


def _decode(field):
    if field == 'NULL':
        return None
    if field[0] != "'":
        return field
    text = field[1:-1]
    if '\\' not in text:
        return text
    # Fold CRLF after decoding so literal backslashes stay literal.
    return _ESCAPE.sub(_unescape, text).replace('\r\n', '\n')


def rows(values: str, width: int):
    """Yield SQLite parameters from one VALUES list, including its semicolon.

    Leave validated numbers as strings for SQLite column affinity to convert.
    """
    pattern = _row_pattern(width)
    pos = 0
    while True:
        match = pattern.match(values, pos)
        if not match:
            raise ValueError(f'Invalid MySQL VALUES row at offset {pos}')
        yield tuple(map(_decode, match.groups()))
        pos = match.end()
        if values[pos - 1] == ';':
            return
