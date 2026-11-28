"""
The cover and story overview of a series shows its column headings, its
title and the texts of its JSON download in the language of the page, as
its message file translates them.
"""
import re

import polib
import pytest
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.stddata.models import Country, Language

# The marked texts and their test translations.
ITALIAN = {
  'Cover': 'Copertina',
  'Issue': 'Numero',
  'Longest Story': 'Storia piu lunga',
  'Publication Date': 'Data di pubblicazione',
  'On-sale': 'In vendita',
  'with covers and longest comic story for series %(series)s':
    'con copertine e storia a fumetti piu lunga della serie %(series)s',
  'Download: (JSON)': 'Scarica: (JSON)',
  'Login required to download the JSON file.':
    'Accesso richiesto per scaricare il file JSON.',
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


def _overview(client, series, lang):
    """
    Return the column headings, the title and the text of the overview of
    the series asked in the language by a visitor.
    """
    url = reverse('series_overview', kwargs={'series_id': series.id})
    response = client.get(url, {'lang': lang})
    assert response.status_code == 200
    content = response.content.decode()
    # A sorted column ends its heading with an arrow.
    headings = [_text(cell).rstrip(' ▲▼') for cell in
                re.findall(r'<th\b[^>]*>(.*?)</th>', content, re.DOTALL)]
    title = _text(re.search(r'<title>(.*?)</title>', content,
                            re.DOTALL).group(1))
    return headings, title, _text(content)


@pytest.mark.parametrize('lang, texts', [
  ('it', ITALIAN),
  ('en', {msgid: msgid for msgid in ITALIAN})])
def test_overview_texts_in_the_language(italian, series, client, lang,
                                        texts):
    """The headings, the title and the download texts are translated."""
    headings, title, text = _overview(client, series, lang)

    assert headings == [texts[msgid] for msgid in (
      'Cover', 'Issue', 'Longest Story', 'Publication Date', 'On-sale')]
    heading = texts['with covers and longest comic story for series '
                    '%(series)s'] % {'series': series}
    assert title == 'GCD :: %s' % heading
    assert heading in text
    assert texts['Download: (JSON)'] in text
    assert texts['Login required to download the JSON file.'] in text
