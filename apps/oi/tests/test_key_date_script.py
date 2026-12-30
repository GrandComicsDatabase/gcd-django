"""The script of the issue forms reads a date whole, or asks for its key
date: static/js/oi/issuerevision_form_utils.js."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from django.conf import settings

from apps.stddata.gcddates import month_names_read

SCRIPT = Path(settings.STATICFILES_DIRS[0], 'js', 'oi',
              'issuerevision_form_utils.js')
NODE = shutil.which('node')
pytestmark = pytest.mark.skipif(NODE is None,
                                reason='the script runs in Node.js')
# Loads the script with a jQuery that does nothing, reads a row of the list
# of new issues from stdin and prints what ROW or BESIDE gives for it.
RUN_SCRIPT = (
    "const fs = require('fs');"
    "const nothing = new Proxy(function () {}, {get: () => nothing,"
    "  apply: () => nothing, set: () => true});"
    "globalThis.$ = nothing; globalThis.document = {};"
    "require('vm').runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));"
    "const row = JSON.parse(fs.readFileSync(0, 'utf8'));"
    "const months = monthTable(row.names, row.typed);"
    "console.log(JSON.stringify(")
ROW = ("rowKeyDate(row.text, row.on_sale, row.rule_text, row.rule_key,"
       "  months)))")
# What the form of one issue shows beside the box of the key date.
BESIDE = ("keyDate(parsePubDate(row.text, months),"
          "  {year: '', month: '', day: ''}).indicator || ''))")
TWELVE = 'm1, m2, %s, m4, m5, m6, m7, m8, m9, m10, m11, m12'
SEASONS = ', '.join(['Winter'] * 3 + ['Spring'] * 3 + ['Summer'] * 3 +
                    ['Fall'] * 3)


def _key_date(language, text, on_sale='', rule=('', '1980-04-00'), typed='',
              result=ROW):
    """Return the key date that the page writes, '' when it asks for it."""
    row = {'names': month_names_read(language), 'typed': typed, 'text': text,
           'on_sale': on_sale, 'rule_text': rule[0], 'rule_key': rule[1]}
    run = subprocess.run([NODE, '-e', RUN_SCRIPT + result, str(SCRIPT)],
                         input=json.dumps(row), capture_output=True,
                         encoding='utf-8', check=True)
    return json.loads(run.stdout)


@pytest.mark.parametrize('language, text, key_date', [
  # one date, in each order
  ('en', 'March 1990', '1990-03-00'),
  ('en', 'Mar 1990', '1990-03-00'),
  ('en', '1990', '1990-00-00'),
  ('en', '5 March 1990', '1990-03-05'),
  ('en', 'March 5, 1990', '1990-03-05'),
  ('en', '1990 March 5', '1990-03-05'),
  ('en', '2009, 25th January', '2009-01-25'),
  ('en', '1990 March', '1990-03-00'),
  ('en', 'May 1st 1990', '1990-05-01'),
  ('fr', '1er mai 1990', '1990-05-01'),
  ('es', '11 de febrero de 1941', '1941-02-11'),
  ('en', '[circa 1960s]', '1960-00-00'),
  ('en', 'Mid-May 1990', '1990-05-00'),
  ('en', '[March?] 1990', '1990-03-00'),
  # the first of more dates
  ('en', 'February-March 1990', '1990-02-00'),
  ('en', 'December 1989-January 1990', '1989-12-00'),
  ('en', '1989/January 1990', '1989-00-00'),
  ('en', 'December 1989 - 5 January 1990', '1989-12-00'),
  ('en', '28 April-4 May 1990', '1990-04-28'),
  ('en', '30 September - October 6 1998', '1998-09-30'),
  ('en', 'May 5-12 1990', '1990-05-05'),
  ('pl', '1 maja i 15 maja 1990', ''),
  # an unofficial date in brackets
  ('en', '1954 [September 1955]', '1955-09-00'),
  ('en', 'January 2016 [January 2017]', '2017-01-00'),
  ('en', 'March 9007 [March 2007]', '2007-03-00'),
  ('en', '2005 [February 2006]', '2006-02-00'),
  ('en', '1993 [1994]', '1994-00-00'),
  ('en', 'November 2008 [January 14, 2009]', '2009-01-14'),
  ('en', 'March [1990]', '1990-03-00'),
  ('en', '[January 1983] 1982', '1983-01-00'),
  ('nl', '[24 november 1978], [1 december 1978]', '1978-11-24'),
  # names of the language of the series
  ('pl', '15 września 1990', '1990-09-15'),
  ('pl', 'WRZESIEŃ 1990', '1990-09-00'),
  ('pl', 'wrzesien 1990', '1990-09-00'),
  ('pl', 'listopad 1990', '1990-11-00'),
  ('hr', 'listopad 1990', '1990-10-00'),
  ('hr', '25. studenoga 2025', '2025-11-25'),
  ('pl', 'March 1990', '1990-03-00'),
  ('ru', 'Май 1990', '1990-05-00'),
  ('ru', '5 мая 1990', '1990-05-05'),
  ('ru', 'март/апрель 1990', '1990-03-00'),
  ('bg', 'Юни 2008', '2008-06-00'),
  ('cs', 'červen 1990', '1990-06-00'),
  ('cs', '3. července 1990', '1990-07-03'),
  ('el', '5 Μαρτίου 1990', '1990-03-05'),
  ('fi', 'marraskuu 1990', '1990-11-00'),
  ('tr', 'KASIM 1990', '1990-11-00'),
  ('se', 'cuoŋománu 19. 1988', '1988-04-19'),
  ('sv', '1maj 1990', '1990-05-01'),
  ('sh', 'Lipanj 1991.', '1991-06-00'),
  ('ko', '1990년 11월', '1990-11-00'),
  ('ja', '1990年1月5日', '1990-01-05'),
  ('ja', '昭和55年4月', '1980-04-00'),
  ('zxx', 'March 1990', '1990-03-00'),
  # seasons that have one month, and Christmas
  ('en', 'Summer 1990', '1990-07-00'),
  ('no', '[julen] 2006', '2006-12-00'),
  # one word, two months: the language of the series wins
  ('no', 'jula 2002', '2002-12-00'),
  ('sk', '5. júla 1990', '1990-07-05'),
  # a week is no month and no day
  ('no', 'uke 27 1980', '1980-00-00'),
  ('no', 'uke 26 22. juni 2009', '2009-06-22'),
  ('no', 'uke 31 august 2011', '2011-08-00'),
  ('no', 'uke 32/2023', '2023-00-00'),
  ('no', 'uke 50/51 desember 2011', '2011-12-00'),
  # genitives in the Croatian and Serbian series
  ('hr', '25. studenog 2025', '2025-11-25'),
  ('hr', '20 jula 1935', '1935-07-20'),
  ('hr', '21 decembra 1935', '1935-12-21'),
  ('sh', 'Januara 1973', '1973-01-00'),
  ('sr', '5. jula 1990', '1990-07-05'),
  # each part of what the script reads
  ('ln', '5 sanza ya zomi na mɔkɔ 1990', '1990-11-05'),
  ('en', 'Early May 1990', '1990-05-00'),
  ('en', 'Late May 1990', '1990-05-00'),
  ('en', 'ca. 1990', '1990-00-00'),
  ('en', '5 of May 1990', '1990-05-05'),
  ('es', '5 de mayo del 1990', '1990-05-05'),
  ('en', '2nd May 1990', '1990-05-02'),
  ('en', '3rd May 1990', '1990-05-03'),
  ('pt', '1o de maio de 1990', '1990-05-01'),
  ('pt', '1º de maio de 1990', '1990-05-01'),
  ('ko', '1990년 1월 5일', '1990-01-05'),
  ('en', '1990 April/May', '1990-04-00'),
  ('en', '1989-1990', '1989-00-00'),
  ('en', '5-12 May 1990', '1990-05-05'),
  ('en', 'April 28 - May 4 1990', '1990-04-28'),
  ('da', 'uge 27 1980', '1980-00-00'),
  ('sv', 'vecka 27 1980', '1980-00-00'),
  ('en', 'Week 27 1980', '1980-00-00'),
  ('no', 'uke 27 - uke 28 1980', '1980-00-00'),
  ('en', 'May 1899', '1899-05-00'),
  ('en', '05 May 1990', '1990-05-05'),
  ('en', '0 May 1990', ''),
  ('ja', '1990年1月5・6', ''),
  ('ja', '1990年春', ''),
  ('ja', '1979 [1980年4月]', '1980-04-00'),
  ('en', 'December 1989-January [1990]', '1989-12-00'),
  ('en', '1945 [March]', '1945-03-00'),
  ('en', 'o\u0308 May 1990', ''),
  ('ja', '1979年 [1980年4月]', '1980-04-00'),
  ('en', 'May5 1990', '1990-05-05'),
  ('hi', 'जनवरी 1990', '1990-01-00'),
  ('en', 'constructor 1990', ''),
  ('vi', 'tháng 11 1990', '1990-11-00'),
  ('vi', 'tháng 1 1990', '1990-01-00'),
  ('sr', 'ЈУН 1990', '1990-06-00'),
  ('sr', 'jун 1990', '1990-06-00'),
  ('fr', 'Aout 1990', '1990-08-00'),
  # a word that is not known: the editor writes the key date
  ('en', 'Winter 1990', ''),
  ('en', 'no date', ''),
  ('no', 'Julaften 1990', ''),
  ('fi', 'Kesä 2012', ''),
  ('es', 'martes 11 de febrero de 1941', ''),
  ('en', 'Marvel, May 1990', ''),
  ('en', 'Feburary 2018', ''),
  ('fr', '2e trimestre 1990', ''),
  ('it', 'II trimestre 1990', ''),
  ('en', 'listopad 1990', ''),
  ('pl', 'Май 1990', ''),
  ('gn', 'jasyapy 1990', ''),
  ('pl', '1 i 15 maja 1990', ''),
  ('sh', '1. i 15. maj 1978', ''),
  ('ca', '1 i 15 de juny 1990', ''),
  ('en', 'No. 5 X March 1990', ''),
  ('en', '#5 March 1990', ''),
  ('en', '10c March 1990', ''),
  ('sh', '28.VI.1978.', ''),
  ('ja', '1995年十月20日', ''),
  ('ja', '1990年1月・2月', ''),
  # a number that is not known, or whose place says nothing
  ('en', '16.01.1980', ''),
  ('en', '01/1980', ''),
  ('en', '1980-01', ''),
  ('en', '1980-01-16', ''),
  ('en', '5 1990', ''),
  ('en', 'May 90', ''),
  ('en', 'May 198?', ''),
  ('en', 'May 32 1990', ''),
  ('en', 'December-January 1950-1', ''),
  ('en', 'April/May 5 1990', ''),
  ('en', 'May - 5 June 1990', ''),
  # no year
  ('en', 'May', '')])
def test_key_date_of_a_typed_text(language, text, key_date):
    """A text gives a key date only if each word and number is known."""
    assert _key_date(language, text) == key_date


@pytest.mark.parametrize('text, on_sale, key_date', [
  ('January 1990', '1990-01-20', '1990-01-20'),
  ('January 1990', '1990-1-20', '1990-01-20'),
  ('January 1990', '1989-01-20', '1990-01-00'),
  ('January 1990', '1990-02-20', '1990-01-00'),
  ('January 1990', '1990', '1990-01-00'),
  ('3 January 1990', '1990-01-20', '1990-01-03'),
  ('1990', '1990-01-20', '1990-01-20'),
  ('1990', '1990-01', '1990-01-00'),
  ('1990', '1989-12-28', '1990-00-00'),
  ('uke 27 1980', '1980-07-01', '1980-07-01'),
  ('Winter 1990', '1990-01-20', ''),
  ('no date', '1990-01-20', ''),
  ('', '1990-02-18', '1990-02-18'),
  ('', '1990-02', '1990-02-00'),
  ('', '', ''),
  # no date: its own error is on the row
  ('', 'abc', ''),
  ('', '18-02-1990', ''),
  ('', '1990.02.18', ''),
  ('', '1990-13', ''),
  ('', '1990-02-18 ', '1990-02-18'),
  ('January 1990', 'abc', '1990-01-00'),
  ('', '1990', '1990-00-00'),
  ('', '1990-02-99', ''),
  ('', '1990-2-5', '1990-02-05'),
  ('', '1990-01-31', '1990-01-31')])
def test_key_date_with_an_on_sale_date(text, on_sale, key_date):
    """A sure on-sale date of the same year or month adds what is missing."""
    assert _key_date('en', text, on_sale) == key_date


@pytest.mark.parametrize('rule, on_sale, key_date', [
  (('1975 1980', '1980-00-00'), '', '1980-00-00'),
  (('15.01.1980', '1980-01-15'), '', '1980-01-15'),
  (('Winter 1990', '1990-00-00'), '', '1990-00-00'),
  (('Winter 1990', '1990-01-00'), '1990-01-20', '1990-01-20'),
  (('Summer 1990', '1990-00-00'), '', '1990-07-00'),
  (('December 1990', '1990-00-00'), '', '1990-12-00'),
  (('No. 3, January 1990', '1990-01-00'), '1990-01-20', '1990-01-20'),
  (('January 1990', '1990-01-00'), '1989-01-20', '1990-01-00')])
def test_key_date_of_an_untouched_text(rule, on_sale, key_date):
    """The text that the form wrote keeps the date the form knows."""
    assert _key_date('en', rule[0], on_sale, rule) == key_date


@pytest.mark.parametrize('rule, text, key_date', [
  (('12 May 1990', '1990-05-12'), '1-2 May 1990', '1990-05-01'),
  (('No. 3, January 1990', '1990-01-00'), 'no 3 january 1990', '1990-01-00'),
  (('1 June 1990', '1990-06-00'), '1 June 1990', '1990-06-00')])
def test_key_date_of_a_text_like_the_one_of_the_rule(rule, text, key_date):
    """Capitals and marks do not count, a space between numbers does."""
    assert _key_date('en', text, rule=rule) == key_date


@pytest.mark.parametrize('text, beside', [
  ('Winter 1990', ' Possible keydate: 1990-00-00 - please verify and copy '
                  'in field manually'),
  ('Winter', ''), ('May', ''),
  ('May 1990', ' Auto-set from publication date')])
def test_text_beside_the_key_date_of_one_issue(text, beside):
    """An unsure date with a year is only proposed, beside the box."""
    assert _key_date('en', text, result=BESIDE) == beside


@pytest.mark.parametrize('typed, text, key_date', [
  (TWELVE % 'jasyapy', '5 jasyapy 1990', '1990-03-05'),
  (TWELVE % 'May', 'May 1990', '1990-03-00'),
  # fewer than twelve names are not read
  ('jasyapy', 'jasyapy 1990', ''),
  # a name of more than one month tells no month of its own
  (SEASONS, '[Spring] 1980', '1980-04-00'),
  (SEASONS, '[Winter] 1980', '')])
def test_typed_month_names_are_read(typed, text, key_date):
    """The twelve names typed in the form win over those of the language."""
    assert _key_date('gn', text, typed=typed) == key_date
