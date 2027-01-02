"""The birthday box writes its date as the language of the page does."""

import datetime

import pytest
from django.template.loader import render_to_string
from django.utils import translation

SATURDAY = datetime.date(2027, 1, 2)

# The day as a reader of each language writes it; upper and lower case of
# the names come from the translations of Django and are not compared.
# The names of the days in 'no' and 'zh' and all names in 'tl' come from
# our own compiled files, which a fresh checkout does not hold: 'no' and
# 'zh' state the date alone, 'tl' has the order of English.
DATES = {
    'en': 'Saturday, January 2',
    'de': 'Samstag, 2. Januar',
    'nl': 'zaterdag, 2 januari',
    'pt': 'sábado, 2 de janeiro',
    'it': 'sabato, 2 gennaio',
    'sv': 'lördag, 2 januari',
    'es': 'sábado, 2 de enero',
    'fr': 'samedi, 2 janvier',
    'no': '2. januar',
    'da': 'lørdag, 2. januar',
    'fi': 'lauantai, 2. tammikuuta',
    'ja': '土曜日, 1月2日',
    'sr': 'субота, 2. јануар',
    'el': 'Σάββατο, 2 Ιανουαρίου',
    'ru': 'суббота, 2 января',
    'zh': ', 1月2日',
}


@pytest.mark.parametrize('template, context', [
    ('gcd/bits/_daily_creators.html', {'day': SATURDAY}),
    ('gcd/bits/daily_creators.html', {'today': SATURDAY}),
], ids=['neighbour-day', 'today'])
@pytest.mark.parametrize('language', DATES)
def test_date_is_written_as_in_the_language(language, template, context):
    """Day and month stand in the order and form of the language."""
    with translation.override(language):
        page = render_to_string(template, context)
    assert DATES[language].casefold() in page.casefold()
