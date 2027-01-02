"""The birthday box writes its date as the language of the page does."""

import datetime
import re
from pathlib import Path

import polib
import pytest
from django.conf import settings as site_settings
from django.template.loader import render_to_string
from django.utils import translation

SATURDAY = datetime.date(2027, 1, 2)

# The day as the birthday box writes it in each language of the site.
DATES = {
    'en': 'Saturday, January 2',
    'de': 'Samstag, 2. Januar',
    'nl': 'zaterdag, 2 januari',
    'pt': 'Sábado, 2 de Janeiro',
    'it': 'Sabato, 2 Gennaio',
    'sv': 'lördag, 2 januari',
    'es': 'sábado, 2 de enero',
    'fr': 'samedi, 2 janvier',
    'no': 'lørdag, 2. januar',
    'da': 'lørdag, 2. januar',
    'fi': 'lauantai, 2. tammikuuta',
    'tl': 'Sabado, Enero 2',
    'ja': '土曜日, 1月2日',
    'sr': 'субота, 2. јануар',
    'el': 'Σάββατο, 2 Ιανουαρίου',
    'ru': 'Суббота, 2 января',
    'zh': '星期六, 1月2日',
}


@pytest.fixture(scope='module')
def compiled_folders(tmp_path_factory):
    """
    Compiled copies of the message files of each folder of LOCALE_PATHS,
    in the order of the setting: a fresh checkout holds no compiled file.
    """
    copies = []
    for number, folder in enumerate(site_settings.LOCALE_PATHS):
        copy = tmp_path_factory.mktemp('locale%d' % number)
        for source in Path(folder).glob('*/LC_MESSAGES/django.po'):
            target = copy / source.relative_to(folder).with_suffix('.mo')
            target.parent.mkdir(parents=True)
            polib.pofile(str(source)).save_as_mofile(str(target))
        copies.append(str(copy))
    return copies


def test_each_language_of_the_site_has_its_date():
    """No language of the site is without an expected date."""
    assert set(DATES) == set(dict(site_settings.LANGUAGES))


@pytest.mark.parametrize('template, context', [
    ('gcd/bits/_daily_creators.html', {'day': SATURDAY}),
    ('gcd/bits/daily_creators.html', {'today': SATURDAY}),
], ids=['neighbour-day', 'today'])
@pytest.mark.parametrize('language', DATES)
def test_date_is_written_as_in_the_language(
      settings, compiled_folders, language, template, context):
    """Names, order and form of the date are those of the language."""
    settings.LOCALE_PATHS = compiled_folders
    with translation.override(language):
        page = render_to_string(template, context)
    assert DATES[language] in re.findall(r'<b>(.*?)</b>', page)
