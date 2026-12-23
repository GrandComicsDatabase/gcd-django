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
from django.contrib.auth.models import User
from django.utils import translation

from apps.gcd.models import (
    Feature, FeatureLogo, FeatureType, Issue, Publisher, Series, Story,
    StoryArc, StoryType,
)
from apps.gcd.templatetags.credits import show_credit
from apps.stats.models import CountStats
from apps.stddata.models import Country, Language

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
    'Feature', 'Genre', 'Pages', 'Keywords', 'Synopsis',
    # The names of settings.LANGUAGES.
    'German', 'English', 'Dutch', 'Portuguese', 'Italian', 'Swedish',
]

# The names of the statistics, singular and plural, with their context.
STAT_CONTEXT = 'statistics'
STAT_NAMES = [
    ('publisher', 'publishers'), ('series', 'series'),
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


# The choices of the order on the international statistics pages.
ORDER_CONTEXT = 'ordered by number of'
ORDERS = ['publishers', 'indicia publishers', 'series', 'issues',
          'variant issues', 'issues indexed', 'covers', 'stories']


@pytest.fixture
def italian(db, settings):
    """The Italian language and the pages without the managed content.

    The page must show only the statistics rows of its test: the apps/oi
    conftest commits rows once a session, and a reused test database
    keeps them.
    """
    settings.USE_TEMPLATESADMIN = False
    CountStats.objects.all().delete()
    return Language.objects.get_or_create(
        code='it', defaults={'name': 'Italian'})[0]


@pytest.fixture
def sequence(italian):
    """A sequence of an issue with a text in each field with a label."""
    country, _ = Country.objects.get_or_create(
        code='xy', defaults={'name': 'Label test country'})
    publisher = Publisher.objects.create(
        name='Label test publisher', country=country, year_began=1940)
    series = Series.objects.create(
        name='Label test series', sort_name='Label test series',
        publisher=publisher, country=country, language=italian,
        year_began=1940, is_comics_publication=True)
    issue = Issue.objects.create(
        series=series, number='1', sort_code=1, key_date='1950-01-00',
        editing='Jo Editing')
    story_type, _ = StoryType.objects.get_or_create(
        name='comic story', defaults={'sort_code': 19})
    story = Story.objects.create(
        issue=issue, title='Label test sequence', type=story_type,
        sequence_number=1, page_count=1, editing='Jo Editing',
        genre='humor', job_number='J-1', first_line='Hello',
        synopsis='A test.')
    story.keywords.add('robot')
    feature = Feature.objects.create(
        name='Label test feature', sort_name='Label test feature',
        genre='humor', language=italian,
        feature_type=FeatureType.objects.get_or_create(name='test type')[0])
    logo = FeatureLogo.objects.create(name='Label test logo',
                                      sort_name='Label test logo')
    logo.feature.add(feature)
    story.feature_logo.add(logo)
    story.story_arc.add(StoryArc.objects.create(
        name='Label test arc', sort_name='Label test arc',
        language=italian))
    return story


def statistics_lines(html):
    """The statistics lines of a page, with one space between the words."""
    return [' '.join(line.split()) for line in
            re.findall(r'^\s*([\d,.]+ [^<\n]+)<br>$', html, re.MULTILINE)]


def translate_statistics(marked, settings, folder):
    """Give each statistics name an Italian singular and plural.

    Returns the lines that a page must show for two rows of each name,
    the first with a count of 1 and the second with a count of 2.
    """
    entries = {(STAT_CONTEXT, *names): ['uno %d' % n, 'molti %d' % n]
               for n, names in enumerate(STAT_NAMES)}
    assert set(entries) <= marked
    compile_catalog('it', entries, settings, folder)
    return sorted('%d %s' % (count, form) for forms in entries.values()
                  for count, form in enumerate(forms, 1))


@pytest.mark.parametrize('box', ['site', 'language'])
def test_front_page_shows_each_statistics_name(marked, client, italian,
                                               settings, tmp_path, box):
    """Both boxes of the start page translate every name, for 1 and 2.

    The rows of the site and the rows of the language of the page are in
    two boxes, each with its own line in the template.
    """
    expected = translate_statistics(marked, settings, tmp_path)
    for _, name in STAT_NAMES:
        for count in (1, 2):
            CountStats.objects.create(
                name=name, count=count,
                language=italian if box == 'language' else None)

    page = client.get('/?lang=it').content.decode()

    assert sorted(statistics_lines(page)) == expected


@pytest.mark.parametrize('by', ['language', 'country'])
def test_international_pages_show_each_statistics_name(
        marked, client, italian, settings, tmp_path, by):
    """The pages by language and by country translate every name."""
    expected = translate_statistics(marked, settings, tmp_path)
    rows_of = italian if by == 'language' else Country.objects.create(
        code='zy', name='Test Country')
    for _, name in STAT_NAMES:
        for count in (1, 2):
            # Two rows with the name of the order show the box two times.
            if (name, count) != ('issue indexes', 1):
                CountStats.objects.create(name=name, count=count,
                                          **{by: rows_of})
    expected.remove('1 uno %d' % [name for _, name in STAT_NAMES].index(
        'issue indexes'))

    page = client.get('/international_stats_%s/?lang=it' % by)

    assert sorted(statistics_lines(page.content.decode())) == expected


def test_statistics_names_of_the_site_have_an_entry(italian):
    """Each name that the site counts is one of the tested names."""
    CountStats.objects.init_stats()

    names = set(CountStats.objects.values_list('name', flat=True))

    assert names and names <= {name for _, name in STAT_NAMES}


@pytest.mark.parametrize('by, orders', [('language', ORDERS[2:]),
                                        ('country', ORDERS)])
def test_international_pages_translate_the_orders(
        marked, client, italian, settings, tmp_path, by, orders):
    """Each choice of the order shows its entry and keeps its value."""
    entries = {(ORDER_CONTEXT, order, None): ['per ' + order]
               for order in ORDERS}
    assert set(entries) <= marked
    compile_catalog('it', entries, settings, tmp_path)
    url = '/international_stats_%s/' % by

    def choices(address):
        """The values and texts of the select of the order."""
        page = client.get(address).content.decode()
        select = re.search(r'<select name="object_choice".*?</select>', page,
                           re.DOTALL).group()
        return re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)</option>',
                          select)

    english = choices(url)
    shown = choices(url + '?lang=it')

    assert [text for value, text in english] == orders
    assert shown == [(value, 'per ' + text) for value, text in english]


@pytest.mark.parametrize('by', ['language', 'country'])
def test_each_order_puts_its_highest_count_first(client, italian, by):
    """Each choice sorts the boxes by the count that it names."""
    model = Language if by == 'language' else Country
    few, many = [model.objects.create(code=code, name=name) for code, name
                 in [('zx', 'Aa Few'), ('zy', 'Zz Many')]]
    url = '/international_stats_%s/' % by
    values = re.findall(r'<option value="([^"]*)"', re.search(
        r'<select name="object_choice".*?</select>',
        client.get(url).content.decode(), re.DOTALL).group())
    order = {}
    for value in values:
        CountStats.objects.all().delete()
        for name in values:
            counts = (1, 9) if name == value else (9, 1)
            for rows_of, count in zip((few, many), counts):
                CountStats.objects.create(name=name, count=count,
                                          **{by: rows_of})
        page = client.get(url, {'object_choice': value, 'submit': 'Reorder'})
        order[value] = re.findall(r'&%s=(z[xy])"' % by,
                                  page.content.decode())

    assert values and order == {value: ['zy', 'zx'] for value in values}


@pytest.mark.parametrize('by', ['language', 'country'])
def test_each_order_lists_the_statistics_that_the_site_makes(client,
                                                             italian, by):
    """Each choice of the order lists the boxes that init_stats makes.

    The site makes the statistics rows of a language or a country with
    CountStats.objects.init_stats; a choice with no such row gives a page
    with no box.
    """
    model = Language if by == 'language' else Country
    CountStats.objects.init_stats(
        **{by: model.objects.create(code='zx', name='Aa Stats')})
    url = '/international_stats_%s/' % by
    values = re.findall(r'<option value="([^"]*)"', re.search(
        r'<select name="object_choice".*?</select>',
        client.get(url).content.decode(), re.DOTALL).group())

    listed = {value: re.findall(r'&%s=(zx)"' % by, client.get(
        url, {'object_choice': value, 'submit': 'Reorder'}
    ).content.decode()) for value in values}

    assert values and listed == {value: ['zx'] for value in values}


def test_issue_page_translates_the_credit_labels(marked, client, sequence,
                                                 settings, tmp_path):
    """The labels of a sequence on its issue page show their entries."""
    labels = ['Genre', 'Job Number', 'Story Arc', 'Feature Logo',
              'First Line of Dialogue or Text', 'Keywords', 'Synopsis']
    entries = {(None, label, None): ['it-' + label] for label in labels}
    assert set(entries) <= marked
    compile_catalog('it', entries, settings, tmp_path)
    url = '/issue/%d/?issue_detail=2' % sequence.issue_id
    label = re.compile(r'field-name-label">([^<:]*):')

    english = label.findall(client.get(url).content.decode())
    shown = label.findall(client.get(url + '&lang=it').content.decode())

    assert set(labels) <= set(english)
    assert shown == ['it-' + text if text in labels else text
                     for text in english]


@pytest.mark.parametrize('search', ['/editor/name/Jo/', '/credit/name/Jo/'])
def test_matched_search_tells_the_two_editors_apart(
        marked, client, sequence, settings, tmp_path, search):
    """The editor of the sequence and of the issue have their own labels.

    The name of the editor holds the English word of the label, which a
    change of the label must leave as it is.
    """
    settings.USE_ELASTICSEARCH = False
    story = 'Story Editing' if 'editor' in search else 'Editing'
    entries = {(None, 'Story Editing', None): ['Cura della storia'],
               (None, 'Issue Editing', None): ['Cura del numero'],
               EDITOR_ENTRY: ['Cura']}
    assert set(entries) <= marked
    compile_catalog('it', entries, settings, tmp_path)
    credit = re.compile(r'field-name-label">([^<]*):</span>([^<]*)')

    english = credit.findall(client.get(search).content.decode())
    shown = credit.findall(client.get(search + '?lang=it').content.decode())

    assert english == [(story, 'Jo Editing'),
                       ('Issue Editing', 'Jo Editing')]
    assert shown == [
        ('Cura della storia' if 'editor' in search else 'Cura',
         'Jo Editing'), ('Cura del numero', 'Jo Editing')]


def test_rosetta_translates_the_language_names(marked, client, italian,
                                               settings, tmp_path):
    """The list of Rosetta shows the entry of each language name.

    Rosetta does not list English, the language of the source texts.
    """
    names = RUNTIME_MESSAGES[-6:]
    entries = {(None, name, None): ['lingua ' + name] for name in names}
    assert set(entries) <= marked
    compile_catalog('it', entries, settings, tmp_path)
    client.force_login(User.objects.create_superuser('label-test'))

    page = client.get('/rosetta/files/project/?lang=it')

    assert page.status_code == 200
    assert re.findall(r'<h2>([^<]*)</h2>', page.content.decode()) == [
        'lingua ' + name for name in names if name != 'English']


def test_front_page_description_is_translated(client, italian, settings,
                                              tmp_path):
    """The description for search engines has an entry of its own."""
    find = re.compile(r'<meta name="description"\s+content="([^"]*)"')
    text = find.search(client.get('/').content.decode()).group(1)
    compile_catalog('it', {(None, text, None): ['Descrizione']},
                    settings, tmp_path)

    page = client.get('/?lang=it').content.decode()

    assert text.startswith('The GCD is building the most comprehensive ')
    assert find.search(page).group(1) == 'Descrizione'
