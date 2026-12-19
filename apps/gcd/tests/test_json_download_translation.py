"""
The JSON download under the overview of a series shows its button and its
login note in the language of the page, as its message file translates
them.
"""
import re

import polib
import pytest
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.stddata.models import Country, Language

# The marked texts and their test translations.
ITALIAN = {
  'Download: (JSON)': 'Scarica: (JSON)',
  'Login required to download the JSON file.': (
    'Accesso richiesto per scaricare il file JSON.'),
}


@pytest.fixture
def italian(settings, tmp_path):
    """The Italian message file holds the test translations."""
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                        'Plural-Forms': 'nplurals=2; plural=(n != 1);'}
    for msgid, msgstr in ITALIAN.items():
        catalog.append(polib.POEntry(msgid=msgid, msgstr=msgstr))
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


@pytest.fixture
def series(db):
    """A test series with one issue."""
    country = Country.objects.get_or_create(
      id=944, defaults={'code': 'n8', 'name': 'Testland V'})[0]
    language = Language.objects.get_or_create(
      id=944, defaults={'code': 'n8', 'name': 'Testish V'})[0]
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      publication_dates='1990',
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990))
    Issue.objects.create(number='1', series=series, sort_code=1,
                         publication_date='1990', key_date='1990-01-00')
    return series


def _text(html):
    """Return the html without its tags, with each run of spaces as one."""
    return ' '.join(re.sub(r'<[^>]+>', ' ', html).split())


@pytest.mark.parametrize('lang, texts', [
  ('it', ITALIAN),
  ('en', {msgid: msgid for msgid in ITALIAN})])
def test_download_texts_in_the_language(italian, series, client, lang,
                                        texts):
    """A visitor reads the button and the login note in the language."""
    url = reverse('series_overview', kwargs={'series_id': series.id})
    response = client.get(url, {'lang': lang})

    assert response.status_code == 200
    text = _text(response.content.decode())
    assert texts['Download: (JSON)'] in text
    assert texts['Login required to download the JSON file.'] in text
