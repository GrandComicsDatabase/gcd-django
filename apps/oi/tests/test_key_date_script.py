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
SEND_ONCE = SCRIPT.with_name('submit_once.js')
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
# Runs the page itself on boxes made here: reads from stdin the boxes, as
# [id or name, value, attributes, value at the load if another one], and
# what the editor types, as [id or
# name, value] and the event when it is not the typing; prints the boxes
# after the load and after each of these.
RUN_PAGE = '''
const fs = require('fs');
const page = JSON.parse(fs.readFileSync(0, 'utf8'));
const boxes = page.boxes.map(([name, value, attributes, loaded]) => (
  {name, value, defaultValue: loaded || value, attributes: attributes || {},
   listeners: []}));
const added = [];  // the texts that the script puts beside the boxes
function find(what) {
  if (typeof what != 'string') return [what];
  if (what == '<span>') {
    added.push({attributes: {}, listeners: []});
    return added.slice(-1);
  }
  if (what.includes('$="-key_date"')) {
    return boxes.filter(box => /^dates-.*-key_date$/.test(box.name));
  }
  const names = what.split(', ').map(
    one => one.replace(/^#id_|^\\[name="|"\\]$/g, ''));
  return boxes.filter(box => names.includes(box.name));
}
function wrap(found) {
  const bind = (type, listener) => {
    found.forEach(box => box.listeners.push([type, listener]));
    return wrapped;
  };
  const known = {
    0: found[0], length: found.length, bind, on: bind,
    change: listener => bind('change', listener),
    each: visit => { found.forEach(box => visit.call(box)); return wrapped; },
    add: more => wrap(found.concat(more[0])),
    attr: name => found.length ? found[0].attributes[name] : undefined,
    find: what => wrap(find(what)),
    prop: (name, value) => {
      found.forEach(box => { box[name] = value; });
      return wrapped;
    },
    val: (...value) => {
      if (!value.length) return found.length ? found[0].value : undefined;
      found.forEach(box => { box.value = value[0]; });
      return wrapped;
    },
    text: value => { found.forEach(b => { b.text = value; });
                     return wrapped; },
    show: () => { found.forEach(b => { b.shown = true; }); return wrapped; },
    hide: () => { found.forEach(b => { b.shown = false; }); return wrapped; }};
  const wrapped = new Proxy(known, {
    get: (own, name) => name in own ? own[name] : () => wrapped});
  return wrapped;
}
globalThis.document = {listeners: []};
globalThis.window = boxes.find(box => box.name == 'window') ||
  {listeners: []};
boxes.concat(window).forEach(box => {
  box.form = boxes.find(one => one.name == 'number_of_issues');
  box.addEventListener = (...one) => { box.listeners.push(one); };
});
globalThis.$ = what => typeof what == 'function' ? what() : wrap(find(what));
$.fn = {};
process.argv.slice(1).forEach(
  file => require('vm').runInThisContext(fs.readFileSync(file, 'utf8')));
const state = () => Object.assign(
  Object.fromEntries(boxes.map(box => [box.name, box.value])),
  {beside: added[0].shown ? added[0].text : '',
   off: boxes.filter(box => box.disabled).map(box => box.name)});
const states = [state()];
page.typed.forEach(([name, value, event]) => {
  const box = boxes.find(one => one.name == name);
  box.value = value;
  box.listeners.forEach(([type, listener]) => {
    if (type == (event || (/key_date$/.test(name) ? 'change' : 'input'))) {
      listener.call(box, {preventDefault() {}});
    }
  });
  states.push(state());
});
console.log(JSON.stringify(states));
'''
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
  # the examples of the wiki pages Keydate and Publication_Date
  ('en', 'February 1980', '1980-02-00'),
  ('en', 'January 1945', '1945-01-00'),
  ('en', 'June 9, 2002', '2002-06-09'),
  ('en', '9 June 2002', '2002-06-09'),
  ('en', '1960s', '1960-00-00'),
  ('en', 'April-June 1953', '1953-04-00'),
  ('en', 'January-February 1955', '1955-01-00'),
  ('en', 'December 1968-January 1969', '1968-12-00'),
  ('en', 'Spring 1941', '1941-04-00'),
  ('en', 'Summer 1941', '1941-07-00'),
  ('en', 'Fall 1941', '1941-10-00'),
  ('en', 'Autumn 1941', '1941-10-00'),
  ('en', '1960', '1960-00-00'),
  ('en', '[circa 1960]', '1960-00-00'),
  ('en', '1945', '1945-00-00'),
  ('en', 'January 7, 1945', '1945-01-07'),
  ('it', '7 Gennaio 1945', '1945-01-07'),
  ('en', 'Late January 1945', '1945-01-00'),
  ('en', 'January-February 1945', '1945-01-00'),
  ('en', 'December 1945-January 1946', '1945-12-00'),
  ('en', 'Spring 1945', '1945-04-00'),
  ('en', 'Winter 1945-1946', ''),
  ('en', 'Holiday 1945-1946', ''),
  ('en', '[1945]', '1945-00-00'),
  ('en', '[January 1945]', '1945-01-00'),
  ('en', '[January 7, 1945]', '1945-01-07'),
  ('en', '[January] 1945', '1945-01-00'),
  ('en', '[1945?]', '1945-00-00'),
  # an unofficial date in brackets
  ('en', 'January [February] 1963', '1963-02-00'),
  ('en', 'January [February 1963]', '1963-02-00'),
  ('nl', '13 [3] augustus 2012', '2012-08-03'),
  ('en', 'Winter [February] 1950', '1950-02-00'),
  ('en', 'No Date [June 17, 1945]', '1945-06-17'),
  ('en', 'No Date [1945]', ''),
  ('en', 'Winter 1993 [1992]', ''),
  ('fr', 'Vacances 1993 [1992]', ''),
  ('en', '2015 [30 February 2015]', ''),
  ('en', 'December 1989 [December-January 1990]', ''),
  ('en', '1973 [c. 1979]', '1979-00-00'),
  ('de', 'Oktober 2000 [2001]', '2001-00-00'),
  ('de', '[Januar] 2010 [2011]', '2011-00-00'),
  ('en', 'May-July [June] 1961', '1961-05-00'),
  # a bracket with a day or a month that does not fit a whole date
  ('en', 'March 5 [6], 1990', ''),
  ('en', '1990 March 5 [6]', ''),
  ('en', '1990 March [April]', ''),
  ('en', 'March [5], 1990', '1990-03-05'),
  ('en', 'May [-June] 1990', '1990-05-00'),
  ('sv', '[4:e februari] 1993', '1993-02-04'),
  ('sv', '1:a maj 1990', '1990-05-01'),
  ('ja', '[circa 昭和54年1月]', '1979-01-00'),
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
  ('ja', '平成2年5月', '1990-05-00'),
  ('ja', '大正9年5月', '1920-05-00'),
  ('ja', '明治40年5月', '1907-05-00'),
  ('ja', '1990年10月', '1990-10-00'),
  ('ja', '1990年11月', '1990-11-00'),
  ('ja', '1990年12月5日', '1990-12-05'),
  ('zxx', 'March 1990', '1990-03-00'),
  # seasons that have one month, and Christmas
  ('en', 'Summer 1990', '1990-07-00'),
  ('no', 'sommer 2004', '2004-07-00'),
  ('fr', 'Été 1990', '1990-07-00'),
  ('nl', 'voorjaar 1990', '1990-04-00'),
  ('de', 'Herbst 1990', '1990-10-00'),
  ('fi', 'Kesä 2012', '2012-07-00'),
  ('bg', 'Есен 1990', '1990-10-00'),
  ('en', 'Christmas 1954', '1954-12-00'),
  ('en', 'Fall-Winter 1979', '1979-10-00'),
  ('no', '[julen] 2006', '2006-12-00'),
  # one word, two months: the language of the series wins
  ('no', 'jula 2002', '2002-12-00'),
  ('sk', '5. júla 1990', '1990-07-05'),
  # a week is no month and no day
  ('no', 'uke 27 1980', '1980-00-00'),
  ('no', 'uke 26 22. juni 2009', '2009-06-22'),
  ('no', 'uke 31 august 2011', '2011-08-00'),
  ('no', 'uke 32/2023', '2023-00-00'),
  ('no', 'uke 5 1970', '1970-00-00'),
  ('no', 'uke 5/6 1970', '1970-00-00'),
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
  ('en', '1990 December-January', '1990-12-00'),
  ('en', '1989-1990', '1989-00-00'),
  ('en', '5-12 May 1990', '1990-05-05'),
  ('en', 'April 28 - May 4 1990', '1990-04-28'),
  ('da', 'uge 27 1980', '1980-00-00'),
  ('sv', 'vecka 27 1980', '1980-00-00'),
  ('en', 'Week 27 1980', '1980-00-00'),
  ('no', 'uke 27 - uke 28 1980', '1980-00-00'),
  ('en', 'May 1899', '1899-05-00'),
  ('en', '05 May 1990', '1990-05-05'),
  ('en', '7 January 1784', '1784-01-07'),
  ('de', '5 Okt 1990', '1990-10-05'),
  ('en', '29 February 1992', '1992-02-29'),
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
  # a quarter tells its year, no month
  ('en', 'First Quarter 1956', '1956-00-00'),
  ('en', 'Second quarter 1956', '1956-00-00'),
  ('en', 'Third Quarter of 1956', '1956-00-00'),
  ('en', 'Fourth Quarter, 1956', '1956-00-00'),
  ('en', '1956, 4th Quarter', '1956-00-00'),
  ('fr', '1er trimestre 1990', '1990-00-00'),
  ('fr', '2e trimestre 1990', '1990-00-00'),
  ('fr', '2ème trimestre1990', '1990-00-00'),
  ('fr', '3ième. trimestre 1990', '1990-00-00'),
  ('fr', '4º Trimestre de 1990', '1990-00-00'),
  ('fr', 'premier trimestre 1990', '1990-00-00'),
  ('fr', 'Deuxième trimestre 1990', '1990-00-00'),
  ('fr', 'second trimestre 1990', '1990-00-00'),
  ('fr', 'troisième trimestre 1990', '1990-00-00'),
  ('fr', 'quatrième trimestre 1990', '1990-00-00'),
  ('fr', 'premer trimestre 1990', '1990-00-00'),
  ('fr', '4ème trim. 1990', '1990-00-00'),
  ('fr', '1er trim. 1990 [janvier]', '1990-01-00'),
  ('it', 'II trimestre 1990', '1990-00-00'),
  ('it', 'primo trimestre 1990', '1990-00-00'),
  ('it', 'secondo trimestre 1990', '1990-00-00'),
  ('it', 'terzo trimestre 1990', '1990-00-00'),
  ('it', '[quarto trimestre]1990', '1990-00-00'),
  ('fr', '4e trimestre 1990 [Novembre]', '1990-11-00'),
  ('fr', '1er trimestre', ''),
  ('vi', 'tháng 1 1990', '1990-01-00'),
  ('sr', 'ЈУН 1990', '1990-06-00'),
  ('sr', 'jун 1990', '1990-06-00'),
  ('fr', 'Aout 1990', '1990-08-00'),
  # a word that is not known: the editor writes the key date
  ('en', 'Winter 1990', ''),
  ('en', 'no date', ''),
  ('no', 'Julaften 1990', ''),
  ('es', 'martes 11 de febrero de 1941', ''),
  ('en', 'Marvel, May 1990', ''),
  ('en', 'Feburary 2018', ''),
  ('en', 'Quarter 1990', ''),
  ('en', '5th Quarter 1990', ''),
  ('en', 'First Quarterly 1990', ''),
  ('fr', '1941 trimestre', ''),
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
  # a day or a month that does not exist
  ('it', '29 Febbraio 1993', ''),
  ('es', 'septiembre 31 de 1975', ''),
  ('ja', '1990年2月45日', ''),
  ('ja', '1992年19月8日', ''),
  # over New Year with one year: which of the two is not said
  ('en', 'November - January 1953', ''),
  ('en', 'December 28 - January 3, 1987', ''),
  ('en', 'December-January 1953-1954', '1953-12-00'),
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
  ('2e trimestre 1990', '1990-05-07', '1990-05-07'),
  ('2e trimestre 1990', '1990-05', '1990-05-00'),
  ('2e trimestre 1990', '1989-12-28', '1990-00-00'),
  ('2004年4月', '2004-04-10', '2004-04-10'),
  # winter: by when the issue came out, as the wiki page Keydate says
  ('Winter 1940-1941', '1941', '1941-01-00'),
  ('Holiday 1940-1941', '1941', '1941-01-00'),
  ('Winter 1941-1942', '1941', '1941-12-00'),
  ('Holiday 1941-1942', '1941', '1941-12-00'),
  ('Winter 1941-1942', '1943', ''),
  ('Winter 1990', '1990-01-20', '1990-01-20'),
  ('Winter 1990', '1990-03-20', '1990-01-00'),
  ('Winter 1990', '1990-04-20', ''),
  ('Winter 1990', '1990-08-20', ''),
  ('Winter 1990', '1990-09-20', '1990-12-00'),
  ('[Vinter] 1990', '1990-12-07', '1990-12-07'),
  ('Vinteren 1990', '1990-12-07', '1990-12-07'),
  ('Vintern 1990', '1990-12-07', '1990-12-07'),
  ('Hiver 1990', '1990-12-07', '1990-12-07'),
  ('Invierno 1990', '1990-12-07', '1990-12-07'),
  ('Inverno 1990', '1990-12-07', '1990-12-07'),
  ('Talvi 1990', '1990-12-07', '1990-12-07'),
  ('Зима 1990', '1990-12-07', '1990-12-07'),
  ('Winter 1990', '1990', ''),
  ('Winter 1990', '1989-12-07', ''),
  ('1989 [Winter 1990]', '1990-12-07', '1990-12-07'),
  ('Winter 1993 [1992]', '1992-10-06', ''),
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
  ('', '1990-01-35', ''),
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
  (('Winter 1990', '1990-00-00'), '1990-10-07', '1990-12-00'),
  (('Winter 1990', '1990-00-00'), '1989-12-07', '1990-00-00'),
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


def _run_page(boxes, typed):
    """Return the boxes after the page is loaded and after each typing."""
    run = subprocess.run([NODE, '-e', RUN_PAGE, str(SEND_ONCE), str(SCRIPT)],
                         input=json.dumps({'boxes': boxes, 'typed': typed}),
                         capture_output=True, encoding='utf-8', check=True)
    return json.loads(run.stdout)


def _one_issue(typed, key='', text='', on_sale='', saved='',
               three=('', '', ''), saved_text=None):
    """Return the key date of the form of one issue after each typing.

    The text is the saved one, except on a page with errors."""
    boxes = [['key_date', key, {'data-saved': saved}],
             ['publication_date', text,
              {'data-month-names': month_names_read('en'),
               'data-saved': text if saved_text is None else saved_text}],
             ['on_sale_date', on_sale], ['year_on_sale', three[0]],
             ['month_on_sale', three[1]], ['day_on_sale', three[2]]]
    return [state['key_date'] for state in _run_page(boxes, typed)]


@pytest.mark.parametrize('form, typed, key_dates', [
  # the key date follows the two dates
  ({}, [('publication_date', 'May 1990'), ('on_sale_date', '1990-05-20'),
        ('on_sale_date', '1990-0'), ('on_sale_date', '')],
   ['', '1990-05-00', '1990-05-20', '1990-05-00', '1990-05-00']),
  ({}, [('on_sale_date', '1990-05-20'), ('on_sale_date', '1991-06')],
   ['', '1990-05-20', '1991-06-00']),
  ({'text': '1990', 'key': '1990-00-00', 'saved': '1990-00-00'},
   [('year_on_sale', '1990'), ('month_on_sale', '5'), ('day_on_sale', '7')],
   ['1990-00-00', '1990-00-00', '1990-05-00', '1990-05-07']),
  ({'text': 'May 1990', 'key': '1990-05-20', 'saved': '1990-05-20',
    'three': ('1990', '5', '20')},
   [('day_on_sale', ''), ('publication_date', 'June 1990')],
   ['1990-05-20', '1990-05-00', '1990-06-00']),
  # without a sure date, back to the one that is saved only with its text
  ({'text': 'May 1990', 'key': '1990-05-00', 'saved': '1990-05-00'},
   [('publication_date', 'June 1990'), ('publication_date', 'Juni? of'),
    ('publication_date', 'Winter 1995'), ('publication_date', 'May 1990')],
   ['1990-05-00', '1990-06-00', '', '', '1990-05-00']),
  ({'text': 'Winter 1990', 'key': '1990-12-00', 'saved': '1990-12-00'},
   [('publication_date', 'Winter 1995'), ('publication_date', 'Winter 1990'),
    ('on_sale_date', '1990-02-05'), ('on_sale_date', '')],
   ['1990-12-00', '', '1990-12-00', '1990-01-00',
    '1990-12-00']),
  ({'text': 'Winter 1995', 'saved': '1990-02-00',
    'saved_text': 'February 1990'},
   [('on_sale_date', '1995-05-02'), ('publication_date', 'February 1990')],
   ['', '', '1990-02-00']),
  ({'text': 'May 1990', 'key': '1990-05-00', 'saved': '1990-05-00'},
   [('publication_date', 'June 95'), ('publication_date', 'Jnue 1995'),
    ('publication_date', '2e trimestre 1995')],
   ['1990-05-00', '', '', '1995-00-00']),
  ({'key': '1990-05-00', 'saved': '1990-05-00'},
   [('on_sale_date', '1990-06-07'), ('on_sale_date', '')],
   ['1990-05-00', '1990-06-07', '1990-05-00']),
  # a key date typed by hand stays, until its box is emptied
  ({}, [('key_date', '1960-13-00'), ('publication_date', 'May 1990'),
        ('key_date', ''), ('publication_date', 'June 1990')],
   ['', '1960-13-00', '1960-13-00', '', '1990-06-00']),
  ({'text': '1960', 'key': '1960-13-00', 'saved': '1960-13-00'},
   [('on_sale_date', '1961-01-05')], ['1960-13-00', '1960-13-00']),
  # a saved key date that the text does not give follows a new text
  ({'text': 'May 1990', 'key': '1990-05-15', 'saved': '1990-05-15'},
   [('publication_date', 'June 1990')], ['1990-05-15', '1990-06-00']),
  ({'text': 'May 1990', 'key': '', 'saved': '1990-05-00'},
   [('publication_date', 'June 1990')], ['', '1990-06-00']),
  # after a page with errors: what the script wrote is not kept for
  # another text, what was typed by hand stays
  ({'text': 'May 1990', 'key': '1990-05-00'},
   [('publication_date', 'Winter 1991')], ['1990-05-00', '']),
  ({'text': 'May 1990', 'key': '1990-05-20', 'on_sale': '1990-05-20'},
   [('on_sale_date', '')], ['1990-05-20', '1990-05-00']),
  ({'text': 'May 1990', 'key': '1990-05-15'},
   [('publication_date', 'June 1991')], ['1990-05-15', '1990-05-15'])])
def test_boxes_of_the_form_of_one_issue(form, typed, key_dates):
    """The box of the key date after the load and after each typing."""
    assert _one_issue(typed, **form) == key_dates


def test_text_beside_the_box_of_one_issue():
    """The text beside the box says where the key date comes from; it goes
    when the date is typed by hand."""
    states = _run_page(
      [['key_date', '', {'data-saved': ''}],
       ['publication_date', '', {'data-month-names': month_names_read('en')}],
       ['on_sale_date', '']],
      [('publication_date', 'May 1990'), ('publication_date', ''),
       ('publication_date', 'Winter 1990'), ('on_sale_date', '1990-02-05'),
       ('key_date', '1990-13-00')])

    assert [state['beside'] for state in states] == [
      '', ' Auto-set from publication date', '',
      ' Possible keydate: 1990-00-00 - please verify and copy in field '
      'manually', ' Auto-set from publication and on-sale dates', '']


MAY = 'May 1990|1990-05-00||'


@pytest.mark.parametrize('row, typed, key_dates', [
  # a new row, then one that comes back in a page with errors
  (('May 1990', '1990-05-00', '', MAY),
   [('publication_date', 'June 1990'), ('publication_date', 'no date')],
   [('1990-05-00', 'filled'), ('1990-06-00', 'filled'), ('', 'filled')]),
  (('June 1990', '1990-06-00', '', MAY + 'filled'),
   [('on_sale_date', '1990-06-07')],
   [('1990-06-00', 'filled'), ('1990-06-07', 'filled')]),
  # a key date typed by hand stays, until its box is emptied
  (('May 1990', '1990-05-00', '', MAY),
   [('key_date', '1990-13-00'), ('publication_date', 'June 1990'),
    ('key_date', '')],
   [('1990-05-00', 'filled'), ('1990-13-00', 'key_date'),
    ('1990-13-00', 'key_date'), ('1990-06-00', 'filled')]),
  (('June 1990', '1990-05-15', '', MAY + 'key_date'),
   [('publication_date', 'July 1990')],
   [('1990-05-15', 'key_date'), ('1990-05-15', 'key_date')]),
  (('June 1990', '1990-05-00', '', MAY + 'key_date'),
   [('publication_date', 'July 1990')],
   [('1990-05-00', 'key_date'), ('1990-05-00', 'key_date')]),
  # the words that the rule wrote keep the date of the rule
  (('Winter 1990', '1990-00-00', '', 'Winter 1990|1990-00-00||'),
   [('on_sale_date', '1990-02')],
   [('1990-00-00', 'filled'), ('1990-01-00', 'filled')]),
  (('A | Winter 1990', '1990-00-00', '', 'A | Winter 1990|1990-00-00||'),
   [('on_sale_date', '1990-02')],
   [('1990-00-00', 'filled'), ('1990-01-00', 'filled')]),
  # the other marks of the row stay
  (('May 1990', '1990-05-00', '', MAY + 'on_sale filled'),
   [('key_date', '1990-05-02')],
   [('1990-05-00', 'on_sale filled'), ('1990-05-02', 'on_sale key_date')])])
def test_boxes_of_a_row_in_the_list(row, typed, key_dates):
    """The key date of a row of new issues and the last part of by_rule,
    which tells the server who wrote it."""
    names = ('publication_date', 'key_date', 'on_sale_date', 'by_rule')
    boxes = [['dates-0-' + name, value] for name, value in zip(names, row)]
    boxes.append(['date_month_names', '',
                  {'data-month-names': month_names_read('en')}])
    states = _run_page(boxes, [('dates-0-' + name, value)
                               for name, value in typed])

    assert [(state['dates-0-key_date'],
             state['dates-0-by_rule'].split('|')[-1])
            for state in states] == key_dates
    assert {state['dates-0-by_rule'].rpartition('|')[0]
            for state in states} == {row[3].rpartition('|')[0]}


@pytest.mark.parametrize('key, key_dates', [
  ('1990-06-00', ['1990-06-00', '1990-07-00']),
  ('1990-13-00', ['1990-13-00', '1990-13-00'])])
def test_row_of_the_list_after_a_step_back(key, key_dates):
    """The browser gives the boxes as they were left, not by_rule: only a
    key date that the script does not write was typed by hand."""
    states = _run_page(
      [['dates-0-publication_date', 'June 1990'],
       ['dates-0-key_date', key, {}, '1990-05-00'],
       ['dates-0-on_sale_date', ''], ['dates-0-by_rule', MAY],
       ['date_month_names', '', {'data-month-names': month_names_read('en')}]],
      [('dates-0-publication_date', 'July 1990')])

    assert [state['dates-0-key_date'] for state in states] == key_dates


def test_second_click_on_submit_finds_the_button_off():
    """The button that adds the issues is off once the form is sent, and on
    again when the browser comes back to the page."""
    states = _run_page(
      [['number_of_issues', '2'], ['add', ''], ['preview', ''],
       ['window', '']],
      [('number_of_issues', '2', 'submit'), ('window', '', 'pageshow')])

    assert [state['off'] for state in states] == [[], ['add'], []]
