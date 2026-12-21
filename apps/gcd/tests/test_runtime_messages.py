"""makemessages keeps the messages that the site looks up at run time.

The pages translate these messages through a variable: the names of the
statistics with CountStats.name_for_count(), the credit labels with
_(field.title()), and Rosetta the names of settings.LANGUAGES.
makemessages reads only literal texts, so a message that the code does
not mark goes obsolete ("#~") in every message file at its next run.

The tests read the marked texts as makemessages does, but without the
GNU gettext programs that it needs, which not every machine has.
"""
import ast
import re
from pathlib import Path
from types import SimpleNamespace

import django
import polib
import pytest
from django.utils import translation

from apps.gcd.templatetags.credits import show_credit
from apps.stats.models import CountStats
from apps.stddata.models import Language

ROOT = Path(__file__).resolve().parents[3]

# Languages with different plural rules: one form (ja), the singular
# also for 0 (fr), three forms (sr).
LANGUAGES = ['it', 'de', 'fr', 'es', 'sr', 'ja']

# The calls that makemessages reads in Python code, with the meaning of
# their first arguments.
PLAIN = ('msgid',)
PLURAL = ('msgid', 'plural')
MARKS = {
    '_': PLAIN, 'gettext': PLAIN, 'gettext_lazy': PLAIN,
    'gettext_noop': PLAIN, 'ngettext': PLURAL, 'ngettext_lazy': PLURAL,
    'pgettext': ('context',) + PLAIN,
    'pgettext_lazy': ('context',) + PLAIN,
    'npgettext': ('context',) + PLURAL,
    'npgettext_lazy': ('context',) + PLURAL,
}

RUNTIME_MESSAGES = [
    # The labels of the credits template tags.
    'Script', 'Pencils', 'Inks', 'Colors', 'Letters', 'Characters',
    'Feature', 'Genre', 'Pages', 'Keywords', 'Synopsis', 'Title', 'Isbn',
    'Barcode',
    # The names of settings.LANGUAGES.
    'German', 'English', 'Dutch', 'Portuguese', 'Italian', 'Swedish',
]

# The names of the statistics, singular and plural, with their context.
STAT_CONTEXT = 'statistics'
STAT_NAMES = [
    ('publisher', 'publishers'), ('brand', 'brands'),
    ('indicia publisher', 'indicia publishers'), ('series', 'series'),
    ('issue', 'issues'), ('variant issue', 'variant issues'),
    ('issue index', 'issue indexes'), ('cover', 'covers'),
    ('story', 'stories'), ('creator', 'creators'),
]

# Test texts for "issue" and "issues" by language, one for each plural
# form, and the text that the front page must show for each count.
PLURAL_CASES = {
    'it': (['numero', 'numeri'],
           {0: 'numeri', 1: 'numero', 2: 'numeri', 5: 'numeri'}),
    'de': (['Heft', 'Hefte'], {0: 'Hefte', 1: 'Heft', 2: 'Hefte'}),
    'fr': (['numéro', 'numéros'],
           {0: 'numéro', 1: 'numéro', 2: 'numéros'}),
    'es': (['número', 'números'],
           {0: 'números', 1: 'número', 2: 'números'}),
    'sr': (['sveska', 'sveske', 'svezaka'],
           {1: 'sveska', 2: 'sveske', 4: 'sveske', 5: 'svezaka',
            11: 'svezaka', 21: 'sveska', 22: 'sveske'}),
    'ja': (['号'], {0: '号', 1: '号', 2: '号'}),
}

# The editor credit has its own context: the front page uses "Editing"
# for the link to the editing of the database.
EDITOR_ENTRY = ('credit', 'Editing', None)


@pytest.fixture(scope='module')
def marked():
    """The entries that makemessages finds in the Python code of the site.

    Each entry is its context, its text and its plural, with None for a
    context or a plural that the call does not have. As in makemessages,
    a call whose text is not a literal gives no entry.
    """
    entries = set()
    for path in [ROOT / 'settings.py', *(ROOT / 'apps').rglob('*.py')]:
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, 'attr', getattr(node.func, 'id', None))
            parts = MARKS.get(name, ())
            texts = [arg.value for arg in node.args[:len(parts)]
                     if isinstance(arg, ast.Constant)
                     and isinstance(arg.value, str)]
            if parts and len(texts) == len(parts):
                entry = dict(zip(parts, texts))
                entries.add((entry.get('context'), entry['msgid'],
                             entry.get('plural')))
    return entries


def compile_catalog(language, translations, settings, folder):
    """Make the message file of LANGUAGE in FOLDER and let the site use it.

    TRANSLATIONS gives the forms of each entry, a (context, text, plural).
    The plural rule is the one of Django for the language, which
    makemessages copies too; the last form fills the forms beyond.
    """
    rule = polib.pofile(str(
        Path(django.__file__).parent / 'conf' / 'locale' / language /
        'LC_MESSAGES' / 'django.po')).metadata['Plural-Forms']
    nplurals = int(re.search(r'nplurals=(\d+)', rule).group(1))
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                        'Plural-Forms': rule}
    for (context, msgid, plural), forms in translations.items():
        entry = polib.POEntry(msgctxt=context, msgid=msgid)
        if plural is None:
            entry.msgstr = forms[0]
        else:
            entry.msgid_plural = plural
            entry.msgstr_plural = {n: forms[min(n, len(forms) - 1)]
                                   for n in range(nplurals)}
        catalog.append(entry)
    messages = folder / language / 'LC_MESSAGES'
    messages.mkdir(parents=True)
    catalog.save_as_mofile(str(messages / 'django.mo'))
    settings.LOCALE_PATHS = [str(folder)]


def test_makemessages_finds_the_runtime_messages(marked):
    """Each message that the site looks up at run time has an entry."""
    plain = {msgid for context, msgid, plural in marked if context is None}

    assert [msgid for msgid in RUNTIME_MESSAGES if msgid not in plain] == []
    assert [names for names in STAT_NAMES
            if (STAT_CONTEXT, *names) not in marked] == []
    assert EDITOR_ENTRY in marked


@pytest.mark.django_db
def test_front_page_statistics_in_english_by_count(client, settings):
    """In English a statistic of 1 has the singular, others the plural."""
    settings.USE_TEMPLATESADMIN = False
    CountStats.objects.create(name='covers', count=1)
    CountStats.objects.create(name='issues', count=2)

    response = client.get('/')

    assert response.status_code == 200
    assert '1 cover<br>' in response.content.decode()
    assert '2 issues<br>' in response.content.decode()


@pytest.mark.django_db
def test_international_statistics_in_english_by_count(client, settings):
    """The statistics by language page shows the singular for 1.

    The page lists the statistics rows of each language, in the order of
    the "issue indexes" row (the default choice of the page).
    """
    settings.USE_TEMPLATESADMIN = False
    language = Language.objects.create(code='zz', name='Test Language')
    CountStats.objects.create(name='issue indexes', count=1,
                              language=language)
    CountStats.objects.create(name='covers', count=2, language=language)

    response = client.get('/international_stats_language/')

    assert response.status_code == 200
    assert '1 issue index<br>' in response.content.decode()
    assert '2 covers<br>' in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('language', LANGUAGES)
def test_front_page_statistics_by_count(marked, client, settings,
                                        tmp_path, language):
    """The front page shows the form of its entry that the count needs."""
    forms, expected = PLURAL_CASES[language]
    settings.USE_TEMPLATESADMIN = False
    entry = (STAT_CONTEXT, 'issue', 'issues')
    assert entry in marked
    compile_catalog(language, {entry: forms}, settings, tmp_path)
    # The page must show only the row of this test: the apps/oi conftest
    # commits statistics rows once a session, and a reused test database
    # keeps them.
    CountStats.objects.all().delete()
    stat = CountStats.objects.create(name='issues', count=0)

    shown = {}
    for count in expected:
        stat.count = count
        stat.save()
        page = client.get('/?lang=%s' % language).content.decode()
        shown[count] = re.search(r'^\s*%d ([^<\n]*)<br>$' % count, page,
                                 re.MULTILINE).group(1)

    assert shown == expected


@pytest.mark.django_db
def test_statistics_name_apart_from_a_plain_entry(marked, client,
                                                  settings, tmp_path):
    """A plain entry of the same word keeps its own text.

    The story type "cover" is such an entry once the code marks it.
    Without the context the two entries are one, and one of the two texts
    is lost.
    """
    settings.USE_TEMPLATESADMIN = False
    entry = (STAT_CONTEXT, 'cover', 'covers')
    assert entry in marked
    compile_catalog('it', {entry: ['copertina', 'copertine'],
                           (None, 'cover', None): ['Copertina (tipo)']},
                    settings, tmp_path)
    CountStats.objects.create(name='covers', count=2)

    page = client.get('/?lang=it').content.decode()
    # A variable, not a literal: makemessages would take a literal into
    # the message files of the site.
    word = 'cover'
    with translation.override('it'):
        story_type = translation.gettext(word)

    assert '2 copertine<br>' in page
    assert story_type == 'Copertina (tipo)'


def test_editor_credit_label_from_the_credit_context(marked, settings,
                                                     tmp_path):
    """The editor credit shows the entry of the credit context."""
    assert EDITOR_ENTRY in marked
    compile_catalog('it', {EDITOR_ENTRY: ['Cura'],
                           (None, 'Editing', None): ['Inserisci / modifica']},
                    settings, tmp_path)
    story = SimpleNamespace(editing='Some Editor',
                            credits=SimpleNamespace(all=list))

    with translation.override('it'):
        label = show_credit(story, 'editing', tailwind=True)

    assert label == ('<span class="field-name-label">Cura:</span>'
                     'Some Editor')
