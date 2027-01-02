"""The labels of a title and an ISBN are in the language of the page."""

import polib
import pytest
from django.utils import translation

from apps.gcd.models import Issue, Story
from apps.gcd.templatetags.credits import show_credit_description_list


@pytest.fixture
def italian(settings, tmp_path):
    """The Italian message file holds a test translation of each label."""
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    for text in ('Title', 'Isbn'):
        catalog.append(polib.POEntry(msgid=text, msgstr='[it] ' + text))
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


@pytest.mark.parametrize('language, mark', [('it', '[it] '), ('en', '')])
@pytest.mark.parametrize('record, field, label, value', [
    (Story(title='Some Title'), 'title', 'Title', 'Some Title'),
    (Issue(isbn='978-1-4012-0000-0'), 'isbn', 'Isbn', '978-1-4012-0000-0'),
], ids=['title', 'isbn'])
def test_label_is_translated(
      italian, language, mark, record, field, label, value):
    """The label is translated, the value of the record stays."""
    with translation.override(language):
        shown = show_credit_description_list(record, field)

    assert shown == ('<dt class="field-name-label">%s%s:</dt><dd>%s</dd>'
                     % (mark, label, value))
