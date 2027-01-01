"""
The dates of an issue as GCD writes them.

The publication date is a text written as it is printed on the issue,
from a written form such as '{month} {year}' and the month names of the
series. The key date is YYYY-MM-DD, with 00 for the month or the day when
the publication date does not give it.
"""

import icu

from django.utils.translation import gettext as _

# The years a key date can have (the validator of IssueRevision.key_date).
FIRST_YEAR, LAST_YEAR = 1700, 2099

# The precision of a written date: what a key date keeps of the day.
YEAR, MONTH, DAY = 'year', 'month', 'day'

_PLACEHOLDERS = ('{day}', '{month}', '{year}')

# The languages whose month names are read in the dates of every series.
MONTHS_READ_EVERYWHERE = ('da', 'de', 'en', 'es', 'fr', 'it', 'nl', 'no',
                          'pt', 'sv')
# More words read as a month in every series: short names, the
# seasons that have one month (spring, summer and fall, in the languages
# above, Finnish and Bulgarian), the Christmas issues, and the Sami names as
# the catalog spells them.
WORDS_READ_AS_MONTH = (
  'jan,oddajagemánu', 'feb,guovvamánu', 'mar,njukčamánu',
  'apr,cuoŋománu,spring,vår,våren,forår,foråret,frühling,frühjahr,'
  'printemps,primavera,voorjaar,lente,kevät,пролет',
  'miessemánu', 'jun,geassemánu',
  'jul,suoidnemánu,summer,sommar,sommaren,sommer,sommeren,été,estate,'
  'verano,verão,zomer,kesä,лято',
  'aug,borgemánu', 'sep,sept,čakčamánu',
  'oct,okt,golggotmánu,fall,autumn,høst,høsten,höst,hösten,efterår,'
  'efteråret,herbst,automne,otoño,autunno,outono,najaar,herfst,syksy,есен',
  'nov,skábmamánu', 'dec,juovlamánu,jula,julen,christmas,noël')
# Genitives in the dates of these languages that ICU does not have, as in
# "20 jula 1935".
GENITIVE_LANGUAGES = {'bs', 'hr', 'sr'}
GENITIVES = ('januara', 'februara', 'marta', 'aprila', 'maja', 'juna', 'jula',
             'augusta,avgusta', 'septembra', 'oktobra', 'novembra,studenog',
             'decembra')


def pattern_error(pattern):
    """
    Return '' if a written form can be used, else the reason it cannot.

    A form must hold {year}; {day} needs {month}; no brace may be left
    once {day}, {month} and {year} are taken out. The form is split at
    them, not shortened, so that two pieces never join into a placeholder.
    """
    if '{year}' not in pattern:
        return _('Include {year}.')
    if '{day}' in pattern and '{month}' not in pattern:
        return _('Include {month} when {day} is used.')
    pieces = [pattern]
    for placeholder in _PLACEHOLDERS:
        pieces = [part for piece in pieces
                  for part in piece.split(placeholder)]
    if any('{' in piece or '}' in piece for piece in pieces):
        return _('Only {day}, {month} and {year} can be written in '
                 'braces.')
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


def _month_names(locales, words):
    """
    Return the words and the month names of the locales, as text.

    The twelve months are divided by '|', the names of a month by ','.
    They are the names alone and after a day.
    """
    months = [set(names.split(',')) for names in words]
    for locale in locales:
        symbols = icu.DateFormatSymbols(locale)
        for form in (symbols.STANDALONE, symbols.FORMAT):
            for names, name in zip(
              months, symbols.getMonths(form, symbols.WIDE)):
                names.add(name)
    return '|'.join(','.join(sorted(names)) for names in months)


def month_names_read(language_code):
    """
    Return the month names to read in the dates of a language, as text.

    First the twelve months that are read in every series, then those of
    the language, which win: the names of all the countries and alphabets
    that ICU has for it. Serbo-Croatian has the Serbian and the Croatian
    names. A language that ICU does not know has only the first twelve.
    """
    languages = ({'sr', 'hr'} if language_code == 'sh' else
                 {icu.Locale.createCanonical(language_code).getLanguage()})
    own = [locale for locale in icu.Locale.getAvailableLocales().values()
           if locale.getLanguage() in languages]
    names = _month_names(map(icu.Locale, MONTHS_READ_EVERYWHERE),
                         WORDS_READ_AS_MONTH)
    words = GENITIVES if languages & GENITIVE_LANGUAGES else [''] * 12
    return names + '|' + _month_names(own, words) if own else names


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


def typed_precision(text):
    """Return DAY for YYYY-MM-DD, MONTH for YYYY-MM, YEAR for YYYY."""
    return (YEAR, MONTH, DAY)[text.count('-')]


def partial_date(day, precision):
    """Return a day as YYYY-MM-DD, YYYY-MM or YYYY, as the precision says."""
    return key_date(day, precision).replace('-00', '')
