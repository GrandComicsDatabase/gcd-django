"""The parts of the front page keep the language that the reader asks."""

import copy
import re

import polib
import pytest
from django.core.cache import cache
from django.utils import translation
from django.utils.formats import reset_format_cache

from apps.stats.models import CountStats

PAGES = ('front_page_title', 'front_page_main', 'front_page_lower',
         'fb_feed')
BANNERS = ('special_banner', 'front_page_notice', 'survey_banner')


@pytest.fixture(autouse=True)
def _active_language_back_after_the_test():
    """The language a request activates does not reach the next tests."""
    with translation.override(translation.get_language()):
        yield


@pytest.fixture
def managed_pages(settings, tmp_path):
    """
    Turn templatesadmin on, with a temporary managed page for each part of
    the front page in each of its languages.
    """
    templates = copy.deepcopy(settings.TEMPLATES)
    templates[0]['DIRS'] = [str(tmp_path)] + templates[0]['DIRS']
    settings.TEMPLATES = templates
    settings.USE_TEMPLATESADMIN = True
    texts = {'messages/%s' % name: '' for name in BANNERS}
    for code in settings.FRONT_PAGE_LANGUAGES:
        for name in PAGES:
            texts['%s/%s' % (code, name)] = '<p>%s %s</p>' % (name, code)
    for name, text in texts.items():
        path = tmp_path / 'managed_content' / 'gcd' / (name + '.html')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    cache.clear()
    yield
    cache.clear()


def _front_page(client, language):
    """The front page in the language, with its white space collapsed."""
    response = client.get('/', {'lang': language})
    assert response.status_code == 200
    return ' '.join(response.content.decode().split())


@pytest.mark.django_db
@pytest.mark.parametrize('language', ['nl', 'fr'])
def test_birthday_box_takes_the_language_of_the_page(
      client, managed_pages, language):
    """The birthday box is asked in the language of the front page."""
    page = _front_page(client, language)

    assert re.findall(r'<iframe[^>]* src="([^"]*)"', page) == [
        '/daily_creators/?lang=%s' % language]


@pytest.mark.django_db
@pytest.mark.parametrize('language, managed', [('nl', 'nl'), ('fr', 'en')])
def test_managed_pages_state_their_own_language(
      client, managed_pages, language, managed):
    """
    Each managed page states the language it is written in: that of the
    front page, or English when the language has no managed pages.
    """
    page = _front_page(client, language)

    for name in ('front_page_main', 'front_page_lower'):
        assert re.findall(r'<div[^>]* lang="(\w+)"> <p>%s (\w+)</p>' % name,
                          page) == [(managed, managed)]


@pytest.fixture
def compiled_languages(settings, tmp_path):
    """
    A compiled message file, without texts, for Chinese and Tagalog: a
    fresh checkout holds none, and Django reads the formats of a language
    only when it finds one.
    """
    for language in ('zh', 'tl'):
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        polib.POFile().save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    reset_format_cache()
    yield
    reset_format_cache()


@pytest.mark.django_db
@pytest.mark.parametrize('language', ['en', 'zh', 'tl'])
def test_counts_of_the_front_page_have_separators(
      client, compiled_languages, language):
    """The digits of a count are grouped by three, as in English."""
    CountStats.objects.create(name='issues', count=4645514)

    assert '4,645,514' in _front_page(client, language)
