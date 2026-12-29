"""
The dates of an issue as GCD writes them.

The publication date is a text written as it is printed on the issue,
from a written form such as '{month} {year}' and the month names of the
series. The key date is YYYY-MM-DD, with 00 for the month or the day when
the publication date does not give it.
"""

import icu

# The years a key date can have (the validator of IssueRevision.key_date).
FIRST_YEAR, LAST_YEAR = 1700, 2099

# The precision of a written date: what a key date keeps of the day.
YEAR, MONTH, DAY = 'year', 'month', 'day'

_PLACEHOLDERS = ('{day}', '{month}', '{year}')


def pattern_error(pattern):
    """
    Return '' if a written form can be used, else the reason it cannot.

    A form must hold {year}; {day} needs {month}; no brace may be left
    once {day}, {month} and {year} are taken out. The form is split at
    them, not shortened, so that two pieces never join into a placeholder.
    """
    if '{year}' not in pattern:
        return 'Include {year}.'
    if '{day}' in pattern and '{month}' not in pattern:
        return 'Include {month} when {day} is used.'
    pieces = [pattern]
    for placeholder in _PLACEHOLDERS:
        pieces = [part for piece in pieces
                  for part in piece.split(placeholder)]
    if any('{' in piece or '}' in piece for piece in pieces):
        return 'Only {day}, {month} and {year} can be written in braces.'
    return ''


def pattern_precision(pattern):
    """Return DAY for a form with {day}, else MONTH with {month}, else YEAR."""
    if '{day}' in pattern:
        return DAY
    if '{month}' in pattern:
        return MONTH
    return YEAR


def month_names(language_code, with_day):
    """
    Return the twelve month names of a language, January first.

    They are those of ICU: with_day the names as written after a day,
    which are others in some languages, else the names alone. The list is
    empty for a language that ICU does not know: ICU gives the names of
    the language of the server then.
    """
    locale = icu.Locale.createCanonical(language_code)
    symbols = icu.DateFormatSymbols(locale)
    found = symbols.getLocale(icu.ULocDataLocaleType.VALID_LOCALE)
    if not (locale.getLanguage() and
            found.getLanguage() == locale.getLanguage()):
        return []
    return list(symbols.getMonths(
      symbols.FORMAT if with_day else symbols.STANDALONE, symbols.WIDE))


def publication_date(day, pattern, month_names):
    """
    Write the publication date of a day in a written form.

    {day} becomes the day without a leading zero, {month} the name of the
    month in month_names (twelve names, January first) and {year} the
    year; the rest of the form is kept as typed. The form is typed by a
    user, so it is never run through str.format. The month name goes in
    last: a name is typed too and is never searched for placeholders.
    """
    text = pattern.replace('{day}', str(day.day))
    text = text.replace('{year}', str(day.year))
    return text.replace('{month}', month_names[day.month - 1])


def key_date(day, precision=DAY):
    """
    Return the key date of a day: YYYY-MM-DD, YYYY-MM-00 or YYYY-00-00.

    The precision says what is kept of the day. Raise ValueError for a
    year outside FIRST_YEAR-LAST_YEAR or an unknown precision.
    """
    if not FIRST_YEAR <= day.year <= LAST_YEAR:
        raise ValueError('A key date must be in the years %d-%d.'
                         % (FIRST_YEAR, LAST_YEAR))
    if precision == DAY:
        return '%04d-%02d-%02d' % (day.year, day.month, day.day)
    if precision == MONTH:
        return '%04d-%02d-00' % (day.year, day.month)
    if precision == YEAR:
        return '%04d-00-00' % day.year
    raise ValueError('Unknown precision: %r' % (precision,))


def key_date_with_on_sale(key, on_sale):
    """
    Return a key date with the month or day it lacks from the on-sale date.

    on_sale is YYYY-MM-DD, YYYY-MM or YYYY. It counts only when it agrees
    with all that the key date says: 1990-00-00 on sale 1990-01-20 gives
    1990-01-20, 1990-03-00 stays; an empty key date takes all of it. The
    form of one issue does the same in keyDate(),
    static/js/oi/issuerevision_form_utils.js.
    """
    if on_sale.startswith(key.replace('-00', '')):
        return (on_sale + '-00-00')[:10]
    return key


def typed_precision(text):
    """Return DAY for YYYY-MM-DD, MONTH for YYYY-MM, YEAR for YYYY."""
    return (YEAR, MONTH, DAY)[text.count('-')]


def partial_date(day, precision):
    """Return a day as YYYY-MM-DD, YYYY-MM or YYYY, as the precision says."""
    return key_date(day, precision).replace('-00', '')
