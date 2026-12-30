"""Tests for the dates written as GCD writes them (apps.stddata.gcddates)."""

from datetime import date

import icu
import pytest

from apps.oi.models import IssueRevision
from apps.stddata import gcddates

ENGLISH = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
           'August', 'September', 'October', 'November', 'December']
ITALIAN = ['Gennaio', 'Febbraio', 'Marzo', 'Aprile', 'Maggio', 'Giugno',
           'Luglio', 'Agosto', 'Settembre', 'Ottobre', 'Novembre',
           'Dicembre']
FORMS = ['{day} {month} {year}', '{month} {day}, {year}',
         '[{month} {year}]', '{year}']
DAY_1945 = date(1945, 1, 7)


def test_month_and_year():
    """C1: {month} {year} writes the month name and the year."""
    texts = [gcddates.publication_date(date(1990, month, 1),
                                       '{month} {year}', ENGLISH)
             for month in range(1, 13)]

    assert texts[0] == 'January 1990'
    assert texts == [name + ' 1990' for name in ENGLISH]


def test_key_dates_of_a_monthly():
    """C2: with MONTH precision the key date ends in 00."""
    keys = [gcddates.key_date(date(1990, month, 1), gcddates.MONTH)
            for month in range(1, 13)]

    assert keys[0] == '1990-01-00'
    assert keys == ['1990-%02d-00' % month for month in range(1, 13)]


def test_key_date_precisions():
    """C3: DAY keeps the day, MONTH and YEAR write 00 for what they drop."""
    day = date(1990, 1, 3)

    assert gcddates.key_date(day) == '1990-01-03'
    assert gcddates.key_date(day, gcddates.DAY) == '1990-01-03'
    assert gcddates.key_date(day, gcddates.MONTH) == '1990-01-00'
    assert gcddates.key_date(day, gcddates.YEAR) == '1990-00-00'


@pytest.mark.parametrize('pattern, names, text', [
    ('{day} {month} {year}', ITALIAN, '7 Gennaio 1945'),
    ('{month} {day}, {year}', ENGLISH, 'January 7, 1945'),
    ('[{month} {year}]', ENGLISH, '[January 1945]'),
    ('{year}', ENGLISH, '1945'),
])
def test_written_forms(pattern, names, text):
    """C4: each form gives the text as printed, the day without a 0."""
    assert gcddates.publication_date(DAY_1945, pattern, names) == text


@pytest.mark.parametrize('pattern, names, text', [
    ('{year.real}', ENGLISH, '{year.real}'),
    ('{year} {', ENGLISH, '1945 {'),
    ('{{year}}', ENGLISH, '{1945}'),
    ('{month} {year}', ['{year}{day}'] + ENGLISH[1:], '{year}{day} 1945'),
])
def test_typed_braces_are_kept(pattern, names, text):
    """C4: only the three placeholders are replaced; typed text is kept."""
    assert gcddates.publication_date(DAY_1945, pattern, names) == text


def test_precision_of_the_written_forms():
    """C5: {day} gives DAY, else {month} gives MONTH, else YEAR."""
    precisions = [gcddates.pattern_precision(form) for form in FORMS]

    assert precisions == [gcddates.DAY, gcddates.DAY, gcddates.MONTH,
                          gcddates.YEAR]


def test_usable_written_forms():
    """C6: the forms of C4 can be used."""
    assert [gcddates.pattern_error(form) for form in FORMS] == [''] * 4


@pytest.mark.parametrize('pattern', [
    '', '{month}', '{day} {year}', '{week} {year}', '{year.real}',
    '{year} {', '{year} }',
])
def test_unusable_written_forms(pattern):
    """C6: no {year}, {day} without {month} or a stray brace: a reason."""
    reason = gcddates.pattern_error(pattern)

    assert isinstance(reason, str)
    assert reason


@pytest.mark.parametrize('pattern', [
    '{ye{month}ar}{year}', '{month} {year} {mon{day}th}',
])
def test_a_placeholder_made_of_two_pieces_is_refused(pattern):
    """C6: braces left around a placeholder would be printed: a reason."""
    assert '{' in gcddates.publication_date(DAY_1945, pattern, ENGLISH)
    assert gcddates.pattern_error(pattern)


def test_every_key_date_from_1700_to_2099_is_valid():
    """C7: every day of 1700-2099 gives key dates that the model accepts."""
    validators = IssueRevision._meta.get_field('key_date').validators
    first = date(1700, 1, 1).toordinal()
    last = date(2099, 12, 31).toordinal()
    for ordinal in range(first, last + 1):
        day = date.fromordinal(ordinal)
        by_day = gcddates.key_date(day, gcddates.DAY)
        by_month = gcddates.key_date(day, gcddates.MONTH)
        by_year = gcddates.key_date(day, gcddates.YEAR)
        for text in (by_day, by_month, by_year):
            for validator in validators:
                validator(text)
        assert date.fromisoformat(by_day) == day
        assert by_month == by_day[:7] + '-00'
        assert by_year == by_day[:4] + '-00-00'


@pytest.mark.parametrize('day', [date(1699, 12, 31), date(2100, 1, 1)])
def test_key_date_outside_the_years_of_gcd(day):
    """C8: a key date before 1700 or after 2099 raises ValueError."""
    with pytest.raises(ValueError):
        gcddates.key_date(day)


def test_key_date_of_an_unknown_precision():
    """C8: a precision other than YEAR, MONTH and DAY raises ValueError."""
    with pytest.raises(ValueError):
        gcddates.key_date(date(1990, 1, 3), 'week')


@pytest.mark.parametrize('text', ['1990-01-31', '1990-01', '1990'])
def test_partial_date_is_written_as_it_was_typed(text):
    """The precision read from a typed date writes the same text."""
    precision = gcddates.typed_precision(text)

    assert gcddates.partial_date(date(1990, 1, 31), precision) == text


@pytest.mark.parametrize('code, january, with_day', [
  ('en', 'January', 'January'), ('hr', 'siječanj', 'siječnja'),
  ('ru', 'январь', 'января'), ('pl', 'styczeń', 'stycznia'),
  ('cs', 'leden', 'ledna'), ('ca', 'gener', 'de gener'),
  ('fi', 'tammikuu', 'tammikuuta'), ('no', 'januar', 'januar'),
  ('zh', '一月', '一月'), ('zh-tw', '1月', '1月'),
  # Two codes that ICU has under another one, two that it has only under
  # their present code.
  ('sh', 'januar', 'januar'), ('tl', 'Enero', 'Enero'),
  ('ji', 'יאַנואַר', 'יאַנואַר'), ('jw', 'Januari', 'Januari')])
def test_month_names(code, january, with_day):
    """The names of a language, alone and after a day."""
    alone = gcddates.month_names(code, with_day=False)
    after_a_day = gcddates.month_names(code, with_day=True)

    assert (len(alone), len(after_a_day)) == (12, 12)
    assert (alone[0], after_a_day[0]) == (january, with_day)


@pytest.mark.parametrize('default', ['en_US', 'fr_FR'])
@pytest.mark.parametrize('code', ['zxx', 'la', 'und', 'mul', 'XZZ', ''])
def test_no_month_names_for_an_unknown_language(code, default):
    """ICU answers an unknown language with the names of the language of
    the server: they are never given as those of the series."""
    before = icu.Locale.getDefault()
    icu.Locale.setDefault(icu.Locale(default))
    try:
        assert gcddates.month_names(code, with_day=False) == []
        assert gcddates.month_names(code, with_day=True) == []
        assert len(gcddates.month_names('fr', with_day=False)) == 12
    finally:
        icu.Locale.setDefault(before)


@pytest.mark.parametrize('code, month, names', [
  # The name alone and the name after a day.
  ('pl', 9, {'wrzesień', 'września'}), ('en', 5, {'May'}),
  # Every country and both alphabets.
  ('de', 1, {'Januar', 'Jänner'}), ('sr', 8, {'август', 'avgust'}),
  # Serbo-Croatian has the Serbian and the Croatian names.
  ('sh', 10, {'октобар', 'oktobar', 'listopad', 'listopada'}),
  ('hr', 10, {'listopad', 'listopada'}),
  # A code that ICU has under another one.
  ('in', 12, {'Desember'})])
def test_month_names_to_read(code, month, names):
    """The names read in a date are all those that ICU has for the
    language: twelve months divided by '|', the names of one by ','. They
    stand after the twelve months read in every series."""
    months = gcddates.month_names_read(code).split('|')

    assert len(months) == 24
    assert names <= set(months[11 + month].split(','))


@pytest.mark.parametrize('code', ['bs', 'hr', 'sh', 'sr'])
def test_month_names_to_read_have_the_genitives(code):
    """The dates of these languages are also written with genitives that
    ICU does not have: "20 jula 1935" is July, not Christmas ("jula")."""
    months = gcddates.month_names_read(code).split('|')[12:]

    for month, name in zip(months, (
      'januara', 'februara', 'marta', 'aprila', 'maja', 'juna', 'jula',
      'avgusta', 'septembra', 'oktobra', 'novembra', 'decembra')):
        assert name in month.split(',')
    assert 'augusta' in months[7].split(',')
    assert 'studenog' in months[10].split(',')


def test_month_names_to_read_have_no_other_language():
    """Croatian does not have the Serbian names: listopad is October in
    it, and November in Polish."""
    croatian = gcddates.month_names_read('hr')

    assert 'oktobar' not in croatian
    assert 'listopad' in gcddates.month_names_read('pl').split('|')[22]


@pytest.mark.parametrize('default', ['en_US', 'fr_FR'])
@pytest.mark.parametrize('code', ['zxx', 'la', 'und', 'mul', 'XZZ', ''])
def test_unknown_language_reads_only_the_names_of_every_series(
      code, default):
    """An unknown language has the twelve months read in every series:
    the names of ten languages, short ones, seasons and Christmas."""
    everywhere = gcddates.month_names_read('pl').split('|')[:12]
    before = icu.Locale.getDefault()
    icu.Locale.setDefault(icu.Locale(default))
    try:
        assert gcddates.month_names_read(code).split('|') == everywhere
    finally:
        icu.Locale.setDefault(before)
    assert {'March', 'mar', 'mars', 'März', 'marzo'} <= set(
      everywhere[2].split(','))
    assert {'July', 'summer', 'juillet', 'kesä'} <= set(
      everywhere[6].split(','))
    assert {'October', 'okt', 'fall', 'autumn', 'есен'} <= set(
      everywhere[9].split(','))
    assert {'December', 'dec', 'julen'} <= set(everywhere[11].split(','))
